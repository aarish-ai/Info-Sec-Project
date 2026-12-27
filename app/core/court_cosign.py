import json
from pathlib import Path
from typing import Optional, Tuple, Union
from app.core.signatures import verify_manifest_signature

COURT_APPROVAL_DOMAIN = "MEDIAGUARD-COURT-APPROVAL-v1\n"


def build_court_approval_payload(canonical_manifest: str) -> str:
    """Domain-separated payload signed by the external Court Authority."""
    return COURT_APPROVAL_DOMAIN + canonical_manifest


def load_pinned_court_public_key(public_key_path: Union[str, Path]) -> bytes:
    """
    Loads the pinned external Court Authority public signing key from disk (outside SQLite).
    Raises FileNotFoundError if the trust anchor is missing.
    """
    path = Path(public_key_path)
    if not path.is_file():
        raise FileNotFoundError(f"Pinned Court public key not found at: {path}")
    return path.read_bytes()


def verify_court_signature(
    canonical_manifest: str,
    court_signature: Optional[bytes],
    public_key_pem: Union[str, bytes],
) -> bool:
    """
    Verifies the Court Authority's domain-separated RSA-PSS co-signature over
    the canonical manifest using the pinned external public key.
    """
    if not canonical_manifest or not court_signature or not public_key_pem:
        return False
    payload = build_court_approval_payload(canonical_manifest)
    return verify_manifest_signature(payload, court_signature, public_key_pem)


def verify_manifest_column_binding(record: dict) -> Tuple[bool, Optional[str]]:
    """
    Ensures the standalone DB columns (media_id, sha256_hash) match the exact values
    signed inside registration_manifest, blocking DB-column-only tampering.
    """
    try:
        manifest_data = json.loads(record["registration_manifest"])
    except (KeyError, TypeError, json.JSONDecodeError):
        return False, None

    if not isinstance(manifest_data, dict):
        return False, None

    manifest_media_id = str(manifest_data.get("media_id", ""))
    manifest_sha256 = str(manifest_data.get("sha256_hash", "")).lower()
    col_media_id = str(record.get("media_id", ""))
    col_sha256 = str(record.get("sha256_hash", "")).lower()

    if not manifest_sha256 or manifest_media_id != col_media_id or manifest_sha256 != col_sha256:
        return False, None

    return True, manifest_sha256
