from experiments.live_attacks import two_factor_takeover
from app.core.signatures import build_canonical_manifest, sign_manifest
from court_authority.court_tool import generate_court_keypair, sign_manifest_offline
from app.core.court_cosign import (
    COURT_APPROVAL_DOMAIN,
    build_court_approval_payload,
    load_pinned_court_public_key,
    verify_court_signature,
    verify_manifest_column_binding,
)


def test_two_factor_takeover_is_blocked():
    result = two_factor_takeover()
    assert result["status"] == "BLOCKED"
    assert result["details"]["logged_in_as"] is None


def test_offline_court_keygen_domain_separation_and_verification(tmp_path):
    priv_path = tmp_path / "court_private.pem"
    pub_path = tmp_path / "court_public.pem"

    priv_pem, pub_pem = generate_court_keypair(priv_path, pub_path)
    assert priv_path.exists()
    assert pub_path.exists()
    assert b"BEGIN PRIVATE KEY" in priv_pem
    assert b"BEGIN PUBLIC KEY" in pub_pem

    manifest = build_canonical_manifest(
        media_id="media-uuid-001",
        owner_id=1,
        filename="crime_scene.png",
        file_size=4096,
        mime_type="image/png",
        sha256_hash="a" * 64,
        phash="f0f0f0f0f0f0f0f0",
        timestamp_utc="2026-12-27 10:00:00",
    )

    sig_hex = sign_manifest_offline(manifest, priv_path)
    sig_bytes = bytes.fromhex(sig_hex)
    loaded_pub = load_pinned_court_public_key(pub_path)

    # Valid domain-separated Court signature passes
    assert build_court_approval_payload(manifest) == COURT_APPROVAL_DOMAIN + manifest
    assert verify_court_signature(manifest, sig_bytes, loaded_pub) is True

    # Domain separation proof: a raw manifest signature (without prefix) must FAIL as a Court signature
    raw_sig_without_prefix = sign_manifest(manifest, priv_pem)
    assert verify_court_signature(manifest, raw_sig_without_prefix, loaded_pub) is False

    # Tampered manifest or missing signature must FAIL
    tampered_manifest = manifest.replace("a" * 64, "b" * 64)
    assert verify_court_signature(tampered_manifest, sig_bytes, loaded_pub) is False
    assert verify_court_signature(manifest, None, loaded_pub) is False


def test_verify_manifest_column_binding_catches_sha256_desync():
    manifest = build_canonical_manifest(
        media_id="media-uuid-002",
        owner_id=1,
        filename="evidence.png",
        file_size=1024,
        mime_type="image/png",
        sha256_hash="1" * 64,
        phash="0000000000000000",
        timestamp_utc="2026-12-27 10:00:00",
    )

    ok, bound_sha = verify_manifest_column_binding({
        "media_id": "media-uuid-002",
        "sha256_hash": "1" * 64,
        "registration_manifest": manifest,
    })
    assert ok is True
    assert bound_sha == "1" * 64

    # DB admin edits media.sha256_hash without touching registration_manifest
    ok, bound_sha = verify_manifest_column_binding({
        "media_id": "media-uuid-002",
        "sha256_hash": "9" * 64,
        "registration_manifest": manifest,
    })
    assert ok is False
    assert bound_sha is None


def test_media_and_verification_history_have_cosign_columns(app):
    from app.database.db import get_db

    with app.app_context():
        db = get_db()
        media_cols = {row["name"] for row in db.execute("PRAGMA table_info(media)").fetchall()}
        vh_cols = {row["name"] for row in db.execute("PRAGMA table_info(verification_history)").fetchall()}

    assert {"court_signature", "court_signed_at", "cosign_status"}.issubset(media_cols)
    assert "court_signature_valid" in vh_cols


import io
from PIL import Image
from app.core.custom_crypto.totp import CustomTOTP
from app.database.db import get_db


def _valid_png(color=(120, 40, 40)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color).save(buf, format="PNG")
    return buf.getvalue()


def _register_and_login(client, app, username="police_officer", role="User"):
    client.post("/auth/register", json={
        "username": username,
        "email": f"{username}@police.gov",
        "password": "Password123!",
        "role": role,
    })
    with app.app_context():
        db = get_db()
        user = db.execute("SELECT user_id, totp_secret FROM users WHERE username = ?", (username,)).fetchone()
    code = CustomTOTP(user["totp_secret"]).now()
    client.post("/auth/setup-2fa", json={"user_id": user["user_id"], "code": code})
    return user["user_id"]


def test_court_cosign_accepts_valid_external_signature_and_rejects_forged(client, app, court_keys_dir):
    _register_and_login(client, app, "police_cosign_test")
    up = client.post(
        "/media/upload",
        data={"file": (io.BytesIO(_valid_png()), "scene.png")},
        content_type="multipart/form-data",
        headers={"Accept": "application/json"},
    )
    assert up.status_code == 201
    media_id = up.get_json()["media_id"]

    m_res = client.get(f"/court/{media_id}/manifest", headers={"Accept": "application/json"})
    assert m_res.status_code == 200
    canonical_manifest = m_res.get_json()["registration_manifest"]

    # Forged signature must be rejected (400)
    bad_res = client.post(
        f"/court/{media_id}/cosign",
        json={"court_signature_hex": "deadbeef" * 32},
        headers={"Accept": "application/json"},
    )
    assert bad_res.status_code == 400

    # Genuine offline domain-separated Court signature must be accepted (200)
    sig_hex = sign_manifest_offline(canonical_manifest, court_keys_dir["private_path"])
    ok_res = client.post(
        f"/court/{media_id}/cosign",
        json={"court_signature_hex": sig_hex},
        headers={"Accept": "application/json"},
    )
    assert ok_res.status_code == 200
    assert ok_res.get_json()["cosign_status"] == "CO_SIGNED"


def test_bribed_db_admin_photo_and_key_swap_and_downgrade_are_blocked(client, app, court_keys_dir):
    from app.core.key_management import generate_user_key_pairs
    from app.core.hashing import compute_streamed_sha256, compute_phash
    from experiments.live_attacks import database_swap

    app.config["REQUIRE_COURT_COSIGN"] = True
    police_id = _register_and_login(client, app, "police_dept")

    real_photo = _valid_png((200, 30, 30))
    up = client.post(
        "/media/upload",
        data={"file": (io.BytesIO(real_photo), "evidence.png")},
        content_type="multipart/form-data",
        headers={"Accept": "application/json"},
    )
    media_id = up.get_json()["media_id"]

    # Before Court co-signs: MUST NOT return AUTHENTIC
    pre_verify = client.post(
        "/verify",
        data={"cert_id": media_id, "file": (io.BytesIO(real_photo), "evidence.png")},
        content_type="multipart/form-data",
        headers={"Accept": "application/json"},
    ).get_json()
    assert pre_verify["verdict"] == "PENDING_COURT"

    # Court signs offline using external private key and submits signature
    manifest_str = client.get(f"/court/{media_id}/manifest", headers={"Accept": "application/json"}).get_json()["registration_manifest"]
    court_sig_hex = sign_manifest_offline(manifest_str, court_keys_dir["private_path"])
    assert client.post(
        f"/court/{media_id}/cosign",
        json={"court_signature_hex": court_sig_hex},
        headers={"Accept": "application/json"},
    ).status_code == 200

    # Authentic verification now succeeds with Two-Person Lock
    ok_verify = client.post(
        "/verify",
        data={"cert_id": media_id, "file": (io.BytesIO(real_photo), "evidence.png")},
        content_type="multipart/form-data",
        headers={"Accept": "application/json"},
    ).get_json()
    assert ok_verify["verdict"] == "AUTHENTIC"
    assert ok_verify["signature_valid"] is True
    assert ok_verify["court_signature_valid"] is True
    assert ok_verify["two_person_locked"] is True

    # ATTACK: Bribed DB admin swaps photo, manifest, signature, AND police public key!
    fake_photo = _valid_png((30, 30, 200))
    fake_sha = compute_streamed_sha256(io.BytesIO(fake_photo))
    fake_phash = compute_phash(io.BytesIO(fake_photo))
    attacker_keys = generate_user_key_pairs()
    fake_manifest = build_canonical_manifest(
        media_id=media_id,
        owner_id=police_id,
        filename="evidence.png",
        file_size=len(fake_photo),
        mime_type="image/png",
        sha256_hash=fake_sha,
        phash=fake_phash,
        timestamp_utc="2026-12-27 10:00:00",
    )
    attacker_sig = sign_manifest(fake_manifest, attacker_keys["signing_private_pem"])

    with app.app_context():
        db = get_db()
        db.execute("UPDATE users SET public_signing_key = ? WHERE user_id = ?", (attacker_keys["signing_public_pem"].decode("utf-8"), police_id))
        db.execute(
            "UPDATE media SET sha256_hash = ?, phash = ?, registration_manifest = ?, digital_signature = ? WHERE media_id = ?",
            (fake_sha, fake_phash, fake_manifest, attacker_sig, media_id),
        )
        db.commit()

    attack_res = client.post(
        "/verify",
        data={"cert_id": media_id, "file": (io.BytesIO(fake_photo), "evidence.png")},
        content_type="multipart/form-data",
        headers={"Accept": "application/json"},
    ).get_json()
    assert attack_res["signature_valid"] is True
    assert attack_res["court_signature_valid"] is False
    assert attack_res["verdict"] == "INVALID_SIGNATURE"

    # DOWNGRADE ATTACK: DB admin strips court_signature to NULL -> still blocked
    with app.app_context():
        db = get_db()
        db.execute("UPDATE media SET court_signature = NULL, cosign_status = 'PENDING_COURT' WHERE media_id = ?", (media_id,))
        db.commit()

    downgrade_res = client.post(
        "/verify",
        data={"cert_id": media_id, "file": (io.BytesIO(fake_photo), "evidence.png")},
        content_type="multipart/form-data",
        headers={"Accept": "application/json"},
    ).get_json()
    assert downgrade_res["verdict"] == "PENDING_COURT"

    # Moiz's live database_swap attack demo must now automatically report BLOCKED
    assert database_swap()["status"] == "BLOCKED"


def test_court_ui_and_db_admin_attack_simulation(client, app):
    _register_and_login(client, app, "ui_court_tester")
    res = client.get("/court")
    assert res.status_code == 200
    html = res.get_data(as_text=True)
    assert "Two-Person Lock" in html
    assert 'style="' not in html
    assert 'onsubmit="' not in html

    sim_res = client.post("/experiments/run/db_admin_key_swap", headers={"Accept": "application/json"})
    assert sim_res.status_code == 200
    sim_data = sim_res.get_json()
    assert sim_data["status"] == "BLOCKED"


def test_verify_manifest_column_binding_rejects_non_dict_json():
    for bad in ("[]", "null", "123", '"hello"'):
        ok, bound = verify_manifest_column_binding({
            "media_id": "m1",
            "sha256_hash": "a" * 64,
            "registration_manifest": bad,
        })
        assert ok is False
        assert bound is None


def test_pdf_certificate_does_not_trust_cosign_status_flag_alone(app, court_keys_dir):
    import re
    import zlib
    from app.core.certificate import generate_verification_certificate_pdf

    def _pdf_text(pdf_bytes: bytes) -> str:
        import base64
        chunks = []
        for match in re.finditer(rb"stream\r?\n(.*?)\r?\n?endstream", pdf_bytes, re.DOTALL):
            raw = match.group(1)
            for data in (raw,):
                try:
                    decoded = base64.a85decode(data, adobe=True) if data.endswith(b"~>") else data
                    chunks.append(zlib.decompress(decoded).decode("latin-1", errors="ignore"))
                except Exception:
                    try:
                        chunks.append(zlib.decompress(data).decode("latin-1", errors="ignore"))
                    except Exception:
                        chunks.append(data.decode("latin-1", errors="ignore"))
        return "\n".join(chunks)

    manifest = build_canonical_manifest(
        media_id="cert-flag-test",
        owner_id=1,
        filename="evidence.png",
        file_size=100,
        mime_type="image/png",
        sha256_hash="a" * 64,
        phash="0" * 16,
        timestamp_utc="2026-12-27 10:00:00",
    )

    # DB admin flips cosign_status to CO_SIGNED without a real court_signature
    forged_record = {
        "media_id": "cert-flag-test",
        "owner_username": "alice",
        "original_filename": "evidence.png",
        "file_size": 100,
        "file_type": "image/png",
        "sha256_hash": "a" * 64,
        "phash": "0" * 16,
        "registration_timestamp": "2026-12-27 10:00:00",
        "cosign_status": "CO_SIGNED",
        "court_signature": None,
        "registration_manifest": manifest,
    }
    with app.app_context():
        forged_pdf = generate_verification_certificate_pdf(forged_record, "https://example.test")
    assert "PENDING COURT CO-SIGNATURE" in _pdf_text(forged_pdf)
    assert "SEALED" not in _pdf_text(forged_pdf)

    # Genuine Court signature verifies and shows SEALED
    real_sig = bytes.fromhex(sign_manifest_offline(manifest, court_keys_dir["private_path"]))
    forged_record["court_signature"] = real_sig
    with app.app_context():
        valid_pdf = generate_verification_certificate_pdf(forged_record, "https://example.test")
    assert "SEALED" in _pdf_text(valid_pdf)
