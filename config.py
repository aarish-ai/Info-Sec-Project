import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY', 'mediaguard-dev-secret-key-change-in-prod')
    DATABASE_PATH = BASE_DIR / 'app' / 'database' / 'mediaguard.db'
    ENCRYPTED_MEDIA_DIR = BASE_DIR / 'storage' / 'encrypted_media'
    KEY_STORAGE_DIR = BASE_DIR / 'storage' / 'key_storage'
    MAX_CONTENT_LENGTH = 50 * 1024 * 1024  # 50 MB Cap
    ALLOWED_EXTENSIONS = {'jpg', 'jpeg', 'png', 'mp4', 'mov'}
    ALLOWED_MIME_TYPES = {
        'image/jpeg', 'image/png', 'video/mp4', 'video/quicktime'
    }
    # Per client address and endpoint: at most RATE_LIMIT_MAX POSTs every RATE_LIMIT_WINDOW seconds
    RATE_LIMIT_MAX = 10
    RATE_LIMIT_WINDOW = 60
    RATE_LIMITED_ENDPOINTS = {
        'auth.login', 'auth.register', 'auth.setup_2fa', 'media.upload', 'verify.verify', 'court.submit_cosign'
    }
    # External Two-Person Lock (Court Authority) Trust Anchor (pinned outside SQLite)
    COURT_PUBLIC_KEY_PATH = Path(
        os.environ.get('COURT_PUBLIC_KEY_PATH', str(BASE_DIR / 'court_authority' / 'court_public.pem'))
    )
    REQUIRE_COURT_COSIGN = True
    # Dynamic demonstration switch for OWASP Top 10 Before/After viva demo
    SECURE_MODE = True
