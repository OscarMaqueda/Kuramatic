import os
import re
import tempfile

import pytest

# The app reads its settings from the environment when it is created.
os.environ.setdefault('KURAMATIC_DATA_DIR', tempfile.mkdtemp(prefix='kuramatic-import-'))

from fastapi.testclient import TestClient  # noqa: E402

from kuramatic import security  # noqa: E402
from kuramatic.config import get_settings  # noqa: E402

ENV_KEYS = ('KURAMATIC_AUTH', 'KURAMATIC_PUBLIC', 'KURAMATIC_REGISTRATION', 'KURAMATIC_ADMIN_USER',
            'KURAMATIC_ADMIN_PASSWORD', 'KURAMATIC_LANGUAGE', 'KURAMATIC_MAX_UPLOAD_MB', 'KURAMATIC_API_DOCS',
            'KURAMATIC_HOME_TITLE')


@pytest.fixture
def make_client(tmp_path, monkeypatch):
    """make_client(KURAMATIC_PUBLIC='true', ...) -> a TestClient on a fresh, empty vault."""
    clients = []

    def make(**env):
        for k in ENV_KEYS:
            monkeypatch.delenv(k, raising=False)
        monkeypatch.setenv('KURAMATIC_DATA_DIR', str(tmp_path / 'data'))
        monkeypatch.setenv('KURAMATIC_LANGUAGE', env.pop('KURAMATIC_LANGUAGE', 'en'))
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        get_settings.cache_clear()
        security.login_throttle = security.Throttle()
        security.user_throttle = security.Throttle(limit=50)
        import kuramatic.routes.accounts as accounts
        accounts.security.login_throttle = security.login_throttle
        from kuramatic.main import create_app
        c = TestClient(create_app(), follow_redirects=False)
        c.__enter__()
        clients.append(c)
        return c

    yield make
    for c in clients:
        c.__exit__(None, None, None)
    get_settings.cache_clear()


def csrf_of(html: str) -> str:
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def setup_admin(client, user='admin', password='correct horse battery'):
    r = client.get('/setup')
    r = client.post('/setup', data={'csrf_token': csrf_of(r.text), 'username': user, 'password': password,
                                    'confirm': password})
    assert r.status_code == 303, r.text
    return password
