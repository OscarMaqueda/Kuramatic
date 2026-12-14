"""Settings, read once from environment variables (see .env.example)."""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

TRUE = {'1', 'true', 'yes', 'on'}
FALSE = {'0', 'false', 'no', 'off'}


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name, '').strip().lower()
    if v in TRUE:
        return True
    if v in FALSE:
        return False
    return default


def _int(name: str, default: int, lo: int = 1, hi: int = 10**9) -> int:
    try:
        return max(lo, min(hi, int(os.environ.get(name, default))))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    site_name: str
    auth: bool                  # accounts and login; off = anyone who reaches the site can do anything
    registration: bool          # visitors may create their own account
    public: bool                # visitors who are not logged in may browse and download
    admin_user: str | None      # optional admin created at startup if missing
    admin_password: str | None
    admin_reset: bool           # put that admin's password back to admin_password (forgotten password)
    secret_key: str
    max_upload_mb: int
    max_photo_mb: int
    max_photos: int
    default_language: str       # 'auto' or a language code (see kuramatic/locales)
    secure_cookies: bool
    home_title: str | None      # heading of the home page ("Vault" by default, translated)
    api_docs: bool              # expose /docs and /openapi.json to administrators

    @property
    def db_url(self) -> str:
        return f"sqlite:///{self.data_dir / 'kuramatic.db'}"


def _secret(data_dir: Path) -> str:
    """KURAMATIC_SECRET_KEY, or a random key generated once and kept in the data folder."""
    env = os.environ.get('KURAMATIC_SECRET_KEY', '').strip()
    if env:
        return env
    path = data_dir / 'secret.key'
    if path.exists():
        return path.read_text().strip()
    key = secrets.token_urlsafe(48)
    path.write_text(key)
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return key


class DataDirError(RuntimeError):
    pass


def _check_writable(data_dir: Path) -> None:
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        probe = data_dir / '.write-test'
        probe.write_text('ok')
        probe.unlink()
    except OSError as e:
        uid = os.getuid() if hasattr(os, 'getuid') else '?'
        gid = os.getgid() if hasattr(os, 'getgid') else '?'
        raise DataDirError(
            f'The data folder {data_dir} is not writable by this container (uid {uid}, gid {gid}): {e}. '
            f'On the host, give that folder to that user, e.g.  sudo chown -R {uid}:{gid} ./data') from None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    data_dir = Path(os.environ.get('KURAMATIC_DATA_DIR', '/data')).resolve()
    _check_writable(data_dir)
    lang = os.environ.get('KURAMATIC_LANGUAGE', 'auto').strip().lower() or 'auto'
    return Settings(
        data_dir=data_dir,
        site_name=os.environ.get('KURAMATIC_SITE_NAME', 'Kuramatic').strip() or 'Kuramatic',
        auth=_bool('KURAMATIC_AUTH', True),
        registration=_bool('KURAMATIC_REGISTRATION', False),
        public=_bool('KURAMATIC_PUBLIC', False),
        admin_user=os.environ.get('KURAMATIC_ADMIN_USER', '').strip() or None,
        admin_password=os.environ.get('KURAMATIC_ADMIN_PASSWORD') or None,
        admin_reset=_bool('KURAMATIC_ADMIN_RESET', False),
        secret_key=_secret(data_dir),
        max_upload_mb=_int('KURAMATIC_MAX_UPLOAD_MB', 100, 1, 4096),
        max_photo_mb=_int('KURAMATIC_MAX_PHOTO_MB', 15, 1, 200),
        max_photos=_int('KURAMATIC_MAX_PHOTOS', 12, 1, 100),
        default_language=lang,
        secure_cookies=_bool('KURAMATIC_SECURE_COOKIES', False),
        home_title=os.environ.get('KURAMATIC_HOME_TITLE', '').strip() or None,
        api_docs=_bool('KURAMATIC_API_DOCS', False),
    )
