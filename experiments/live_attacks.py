"""
End-to-end attacks against a throwaway copy of the real application.

Each attack starts MediaGuard with its own temporary database and folders, so nothing
here touches real accounts or evidence. The status comes from what the app actually did:
it reads VULNERABLE until the weakness is fixed, then BLOCKED with no change to this file.
"""
import hashlib
import io
import sqlite3
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict

from PIL import Image

from app.core.custom_crypto.totp import CustomTOTP

JSON = {'Accept': 'application/json'}
PASSWORD = 'Demo-Password-2026'


@contextmanager
def temporary_app():
    from app import create_app
    from app.database.db import init_db

    with tempfile.TemporaryDirectory(prefix='mediaguard_attack_') as folder:
        root = Path(folder)
        app = create_app({
            'TESTING': True,
            'SECURE_MODE': True,
            'SECRET_KEY': 'temporary-attack-demo',
            'DATABASE_PATH': root / 'demo.db',
            'ENCRYPTED_MEDIA_DIR': root / 'media',
            'KEY_STORAGE_DIR': root / 'keys',
        })
        with app.app_context():
            init_db()
        yield app


def _expect(response, status: int) -> Dict[str, Any]:
    """Stops the demo if a setup step fails, so a broken demo never looks like a blocked attack."""
    if response.status_code != status:
        raise RuntimeError(f'Demo setup failed: {response.status_code} {response.get_data(as_text=True)}')
    return response.get_json()


def _register(client, username: str, role: str = 'User') -> Dict[str, Any]:
    return _expect(client.post('/auth/register', json={
        'username': username, 'email': f'{username}@example.com', 'password': PASSWORD, 'role': role
    }), 201)


def _photo(color) -> bytes:
    buffer = io.BytesIO()
    Image.new('RGB', (64, 64), color).save(buffer, format='PNG')
    return buffer.getvalue()


def database_swap() -> Dict[str, Any]:
    """A dishonest admin changes the stored fingerprint to match a fake photo."""
    with temporary_app() as app:
        owner = app.test_client()
        account = _register(owner, 'owner')
        _expect(owner.post('/auth/setup-2fa', json={'code': CustomTOTP(account['totp_secret']).now()}), 200)
        real, fake = _photo((200, 30, 30)), _photo((30, 30, 200))
        media_id = _expect(owner.post(
            '/media/upload', data={'file': (io.BytesIO(real), 'scene.png')}, headers=JSON
        ), 201)['media_id']

        def verdict(photo: bytes) -> str:
            return _expect(app.test_client().post(
                '/verify', data={'cert_id': media_id, 'file': (io.BytesIO(photo), 'scene.png')}, headers=JSON
            ), 200)['verdict']

        before = verdict(fake)
        db = sqlite3.connect(app.config['DATABASE_PATH'])
        db.execute('UPDATE media SET sha256_hash = ? WHERE media_id = ?',
                   (hashlib.sha256(fake).hexdigest(), media_id))
        db.commit()
        db.close()
        after = verdict(fake)

    blocked = after != 'AUTHENTIC'
    return {
        'status': 'BLOCKED' if blocked else 'VULNERABLE',
        'cryptographic_defense': (
            'Stored fingerprint is checked against the signed record' if blocked else
            'None yet: /verify does not compare the stored fingerprint with the signed one'
        ),
        'details': {'fake_verdict_before': before, 'fake_verdict_after': after},
        'diagnostic_log': (
            f'[SIMULATION] Real photo registered in a temporary copy of the app.\n'
            f'[SIMULATION] Fake photo checked before the attack: {before}\n'
            f'[ATTACK] Changed one database value: media.sha256_hash\n'
            f'[RESULT] Fake photo checked after the attack: {after}'
        ),
    }


def two_factor_takeover() -> Dict[str, Any]:
    """An attacker finishes 2FA setup with their own code but the victim's user ID."""
    with temporary_app() as app:
        victim = _register(app.test_client(), 'victim')
        attacker = app.test_client()
        own = _register(attacker, 'attacker')
        response = attacker.post('/auth/setup-2fa', json={
            'code': CustomTOTP(own['totp_secret']).now(), 'user_id': victim['user_id']
        })
        me = attacker.get('/auth/me', headers=JSON)
        logged_in_as = me.get_json()['username'] if me.status_code == 200 else None

    blocked = logged_in_as != 'victim'
    return {
        'status': 'BLOCKED' if blocked else 'VULNERABLE',
        'cryptographic_defense': (
            '2FA setup is tied to the account that is registering' if blocked else
            'None yet: /auth/setup-2fa trusts the user ID sent by the browser'
        ),
        'details': {'response_status': response.status_code, 'logged_in_as': logged_in_as},
        'diagnostic_log': (
            f'[SIMULATION] Victim and attacker registered in a temporary copy of the app.\n'
            f"[ATTACK] Sent the attacker's own 2FA code with the victim's user ID.\n"
            f'[RESULT] Server answered {response.status_code}; attacker is logged in as: {logged_in_as or "nobody"}'
        ),
    }


LIVE_ATTACKS = {
    'database_swap': database_swap,
    'two_factor_takeover': two_factor_takeover,
}
