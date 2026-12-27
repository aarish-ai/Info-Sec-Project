from datetime import datetime, timezone
from flask import Blueprint, request, jsonify, session, render_template, flash, redirect, url_for, current_app
from app.database.db import get_db
from app.routes.auth import login_required
from app.core.court_cosign import (
    load_pinned_court_public_key,
    verify_court_signature,
    verify_manifest_column_binding,
)
from app.core.audit_chain import append_audit_log

court_bp = Blueprint("court", __name__, url_prefix="/court")


def _wants_json() -> bool:
    return (
        request.is_json
        or request.path.startswith("/api/")
        or "application/json" in request.headers.get("Accept", "")
    )


@court_bp.route("", methods=["GET"])
@court_bp.route("/", methods=["GET"])
@login_required
def cosign_portal():
    """Court Authority Co-Signing Portal: lists assets awaiting or holding Two-Person Lock."""
    db = get_db()
    rows = db.execute(
        """
        SELECT m.media_id, m.original_filename, m.sha256_hash, m.registration_manifest,
               m.cosign_status, m.court_signed_at, m.registration_timestamp, u.username AS owner_username
        FROM media m
        JOIN users u ON m.owner_id = u.user_id
        ORDER BY m.registration_timestamp DESC
        """
    ).fetchall()
    assets = [dict(r) for r in rows]

    if _wants_json():
        return jsonify({"assets": assets}), 200

    return render_template("court/cosign.html", assets=assets)


@court_bp.route("/<media_id>/manifest", methods=["GET"])
@login_required
def get_manifest(media_id: str):
    """Returns the exact canonical manifest string for offline signing by the Court Authority."""
    db = get_db()
    row = db.execute(
        "SELECT media_id, original_filename, registration_manifest, cosign_status FROM media WHERE media_id = ?",
        (media_id,),
    ).fetchone()
    if not row:
        return jsonify({"error": "Media asset not found"}), 404

    return jsonify(dict(row)), 200


@court_bp.route("/<media_id>/cosign", methods=["POST"])
@login_required
def submit_cosign(media_id: str):
    """
    Validates an externally produced domain-separated Court RSA-PSS signature against
    the pinned Court public key and seals the Two-Person Lock.
    """
    db = get_db()
    row = db.execute(
        "SELECT media_id, original_filename, sha256_hash, registration_manifest, cosign_status FROM media WHERE media_id = ?",
        (media_id,),
    ).fetchone()
    if not row:
        if _wants_json():
            return jsonify({"error": "Media asset not found"}), 404
        flash("Media asset not found.", "danger")
        return redirect(url_for("court.cosign_portal"))

    binding_ok, _ = verify_manifest_column_binding(dict(row))
    if not binding_ok:
        if _wants_json():
            return jsonify({"error": "Manifest does not match database record; refusing to co-sign"}), 400
        flash("Manifest integrity check failed against database record.", "danger")
        return redirect(url_for("court.cosign_portal"))

    payload = request.get_json(silent=True) or {}
    sig_hex = (payload.get("court_signature_hex") or request.form.get("court_signature_hex") or "").strip()

    try:
        sig_bytes = bytes.fromhex(sig_hex)
    except ValueError:
        sig_bytes = b""

    try:
        court_pub_pem = load_pinned_court_public_key(current_app.config["COURT_PUBLIC_KEY_PATH"])
    except FileNotFoundError as exc:
        if _wants_json():
            return jsonify({"error": str(exc)}), 500
        flash("Pinned Court public key is missing on server.", "danger")
        return redirect(url_for("court.cosign_portal"))

    if not verify_court_signature(row["registration_manifest"], sig_bytes, court_pub_pem):
        if _wants_json():
            return jsonify({"error": "Invalid Court RSA-PSS signature for this canonical manifest"}), 400
        flash("Court co-signature verification failed against pinned Court public key.", "danger")
        return redirect(url_for("court.cosign_portal"))

    signed_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    db.execute(
        """
        UPDATE media
        SET court_signature = ?, court_signed_at = ?, cosign_status = 'CO_SIGNED'
        WHERE media_id = ?
        """,
        (sig_bytes, signed_at, media_id),
    )
    append_audit_log(
        user_id=session.get("user_id"),
        action="COURT_COSIGN",
        details=f"Two-Person Lock sealed for {row['original_filename']} (ID: {media_id})",
        ip_address=request.remote_addr or "127.0.0.1",
    )

    if _wants_json():
        return jsonify({
            "success": True,
            "media_id": media_id,
            "cosign_status": "CO_SIGNED",
            "court_signed_at": signed_at,
        }), 200

    flash(f"Two-Person Lock sealed! Court co-signature verified for '{row['original_filename']}'.", "success")
    return redirect(url_for("court.cosign_portal"))
