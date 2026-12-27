"""Upload checks, rate limiting and size errors, with SECURE_MODE on and off."""
import io
import pytest
from PIL import Image
from werkzeug.datastructures import FileStorage
from app.core.custom_crypto.totp import CustomTOTP
from app.core.rate_limiter import RateLimiter
from app.core.validators import validate_upload
from tests.helpers import make_jpeg, make_png

JSON = {'Accept': 'application/json'}
PROGRAM = b'MZ\x90\x00 this is a program, not a photo'

def _login(client, username='uploader'):
    secret = client.post('/auth/register', json={
        'username': username, 'email': f'{username}@example.com', 'password': 'Password123!'
    }).get_json()['totp_secret']
    assert client.post('/auth/setup-2fa', json={'code': CustomTOTP(secret).now()}).status_code == 200

def _upload(client, data, name, headers=JSON):
    return client.post('/media/upload', data={'file': (io.BytesIO(data), name)}, headers=headers)

def _verify(client, data, name, cert_id='no-such-id', headers=JSON):
    return client.post('/verify', data={'cert_id': cert_id, 'file': (io.BytesIO(data), name)}, headers=headers)

def _check(data, name, **kwargs):
    storage = FileStorage(stream=io.BytesIO(data), filename=name)
    result = validate_upload(storage, **kwargs)
    assert storage.tell() == 0
    return result

# Real image check

@pytest.mark.parametrize('data,name', [
    (b'\xff\xd8\xff<script>evil()</script>', 'photo.jpg'),
    (b'\x89PNG\r\n\x1a\n' + b'not a picture', 'photo.png'),
    (make_png()[:-30], 'cut_short.png'),
])
def test_fake_or_damaged_images_are_refused(data, name):
    is_valid, message, _ = _check(data, name)
    assert not is_valid
    assert 'not a readable image' in message

def test_oversized_pixel_count_is_refused(monkeypatch):
    monkeypatch.setattr(Image, 'MAX_IMAGE_PIXELS', 100)
    assert not _check(make_png(), 'bomb.png')[0]

def test_multi_picture_jpeg_is_accepted():
    """Phones and cameras save these as ordinary .jpg files."""
    buffer = io.BytesIO()
    frames = [Image.new('RGB', (32, 32), c) for c in ('red', 'blue')]
    frames[0].save(buffer, format='MPO', save_all=True, append_images=frames[1:])
    assert _check(buffer.getvalue(), 'camera.jpg') == (True, '', 'image/jpeg')

# Public verification page

@pytest.mark.parametrize('data,name', [(PROGRAM, 'virus.exe'), (PROGRAM, 'photo.jpg')])
def test_verify_refuses_non_media_files(client, data, name):
    res = _verify(client, data, name)
    assert res.status_code == 400
    assert 'verdict' not in res.get_json()

def test_verify_refusal_shows_the_form_again_in_a_browser(client):
    res = _verify(client, PROGRAM, 'photo.jpg', cert_id='my-id', headers={})
    assert res.status_code == 400
    assert 'does not match supported formats' in res.text and 'my-id' in res.text

def test_verify_still_reports_a_damaged_copy_as_modified(client):
    _login(client)
    media_id = _upload(client, make_png(), 'photo.png').get_json()['media_id']
    assert _verify(client, make_png()[:-30], 'photo.png', media_id).get_json()['verdict'] == 'MODIFIED'

# Rate limiting

def test_verify_is_rate_limited(client, app):
    limit = app.config['RATE_LIMIT_MAX']
    assert [_verify(client, make_png(), 'a.png').status_code for _ in range(limit)] == [200] * limit
    res = _verify(client, make_png(), 'a.png')
    assert res.status_code == 429
    assert 0 < int(res.headers['Retry-After']) <= app.config['RATE_LIMIT_WINDOW']
    assert 'Try again in' in _verify(client, make_png(), 'a.png', headers={}).text
    # Other clients and ordinary page views are unaffected
    assert client.get('/verify').status_code == 200
    other = client.post('/verify', data={}, headers=JSON, environ_overrides={'REMOTE_ADDR': '10.0.0.9'})
    assert other.status_code == 400

def test_login_guessing_across_many_usernames_is_rate_limited(client, app):
    """Lockout is per account; the rate limit also stops one client trying many accounts."""
    codes = [client.post('/auth/login', json={'username': f'user{i}', 'password': 'guess'}).status_code
             for i in range(app.config['RATE_LIMIT_MAX'] + 1)]
    assert codes == [401] * app.config['RATE_LIMIT_MAX'] + [429]

def test_every_configured_endpoint_exists(app):
    assert app.config['RATE_LIMITED_ENDPOINTS'] <= set(app.view_functions)

def test_limiter_allows_requests_again_and_forgets_idle_clients():
    now = [0.0]
    limiter = RateLimiter(clock=lambda: now[0])
    assert [limiter.check('a', 2, 60) for _ in range(3)] == [0, 0, 60]
    now[0] = 60
    assert limiter.check('b', 2, 60) == 0
    assert set(limiter._hits) == {'b'}
    assert limiter.check('a', 2, 60) == 0

# Size limit

def test_too_large_file_gets_a_clear_error(client, app):
    _login(client)
    app.config['MAX_CONTENT_LENGTH'] = 1024 * 1024
    big = make_jpeg() + b'0' * (1024 * 1024)
    for send in (_upload, _verify):
        res = send(client, big, 'big.jpg')
        assert res.status_code == 413
        assert 'maximum size is 1 MB' in res.get_json()['message']
        assert 'maximum size is 1 MB' in send(client, big, 'big.jpg', headers={}).text

# Before / after demonstration

def test_secure_mode_off_shows_the_weaknesses(client, app):
    _login(client)
    assert _upload(client, PROGRAM, 'photo.jpg').status_code == 400
    app.config['SECURE_MODE'] = False
    assert _upload(client, PROGRAM, 'photo.jpg').status_code == 201
    assert _verify(client, PROGRAM, 'virus.exe').status_code == 200
    assert client.post('/media/upload', data={}, headers=JSON).status_code == 400
    codes = {_verify(client, PROGRAM, 'virus.exe').status_code for _ in range(app.config['RATE_LIMIT_MAX'] + 2)}
    assert codes == {200}
