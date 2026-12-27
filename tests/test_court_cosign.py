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
