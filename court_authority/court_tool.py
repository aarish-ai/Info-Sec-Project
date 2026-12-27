"""
Standalone Offline Court Authority CLI Tool.
Generates the Court's external RSA-2048 signing key pair and signs MediaGuard
canonical manifests with a domain-separation prefix completely outside the web
application and SQLite database.
"""
import argparse
import sys
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric import rsa, padding
from cryptography.hazmat.primitives import serialization, hashes

COURT_APPROVAL_DOMAIN = "MEDIAGUARD-COURT-APPROVAL-v1\n"


def generate_court_keypair(
    private_path: Path,
    public_path: Path,
    key_size: int = 2048,
) -> tuple[bytes, bytes]:
    """Generate an independent RSA-2048 key pair for the external Court Authority."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=key_size)
    priv_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )

    private_path = Path(private_path)
    public_path = Path(public_path)
    private_path.parent.mkdir(parents=True, exist_ok=True)
    public_path.parent.mkdir(parents=True, exist_ok=True)
    private_path.write_bytes(priv_pem)
    public_path.write_bytes(pub_pem)
    return priv_pem, pub_pem


def sign_manifest_offline(canonical_manifest: str, private_key_path: Path) -> str:
    """
    Sign a domain-separated canonical manifest string with the offline Court private key.
    Returns hex-encoded RSA-PSS signature.
    """
    priv_pem = Path(private_key_path).read_bytes()
    private_key = serialization.load_pem_private_key(priv_pem, password=None)
    payload = (COURT_APPROVAL_DOMAIN + canonical_manifest).encode("utf-8")
    signature = private_key.sign(
        payload,
        padding.PSS(
            mgf=padding.MGF1(hashes.SHA256()),
            salt_length=padding.PSS.MAX_LENGTH,
        ),
        hashes.SHA256(),
    )
    return signature.hex()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="MediaGuard External Court Authority Signing Tool")
    subparsers = parser.add_subparsers(dest="command", required=True)

    keygen_p = subparsers.add_parser("keygen", help="Generate offline Court RSA-2048 key pair")
    keygen_p.add_argument("--private", default="court_authority/court_private.pem")
    keygen_p.add_argument("--public", default="court_authority/court_public.pem")

    sign_p = subparsers.add_parser("sign", help="Sign a canonical manifest string or JSON file")
    sign_p.add_argument("--key", default="court_authority/court_private.pem")
    group = sign_p.add_mutually_exclusive_group(required=True)
    group.add_argument("--manifest", help="Raw canonical manifest JSON string")
    group.add_argument("--manifest-file", help="Path to file containing canonical manifest JSON")

    args = parser.parse_args(argv)
    if args.command == "keygen":
        generate_court_keypair(Path(args.private), Path(args.public))
        print(f"Court private key saved to: {args.private} (KEEP OFFLINE / NEVER UPLOAD)")
        print(f"Court public key pinned at: {args.public}")
        return 0

    if args.command == "sign":
        manifest_str = (
            Path(args.manifest_file).read_text(encoding="utf-8").strip()
            if args.manifest_file
            else args.manifest.strip()
        )
        print(sign_manifest_offline(manifest_str, Path(args.key)))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
