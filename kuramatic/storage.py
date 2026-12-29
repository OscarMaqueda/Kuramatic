"""Where files live inside the data folder.

    /data/kuramatic.db                  database
    /data/secret.key                    session signing key (if not given by env)
    /data/files/<stored>                schematic files (random names, original name in the DB)
    /data/previews/<stored>.v<N>-<A>.krv.gz   3D viewer data of a file (N = preview.VERSION, A = imported
                                        textures; rebuilt when either changes)
    /data/assets/                       Minecraft models and textures (see mcassets/store.py)
    /data/photos/<stored>.webp          photos (max 2048 px) and <stored>-thumb.webp (640 px)
    /data/tmp/<token>/                  uploads being filled in, removed after 24 h
"""
from __future__ import annotations

import json
import re
import secrets
import shutil
import time
from pathlib import Path

from .config import get_settings

TOKEN_RE = re.compile(r'^[A-Za-z0-9_-]{16,64}$')
TMP_TTL = 24 * 3600


def root() -> Path:
    return get_settings().data_dir


def _dir(name: str) -> Path:
    d = root() / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def files_dir() -> Path:
    return _dir('files')


def photos_dir() -> Path:
    return _dir('photos')


def previews_dir() -> Path:
    return _dir('previews')


def tmp_dir() -> Path:
    return _dir('tmp')


def new_id() -> str:
    return secrets.token_urlsafe(18)


def preview_key() -> str:
    """Changes whenever previews must be rebuilt: new format or other imported textures."""
    from .mcassets.store import current_id
    from .schematic.preview import VERSION
    return f'v{VERSION}-{current_id()}'


def preview_path(stored: str) -> Path:
    return previews_dir() / f'{stored}.{preview_key()}.krv.gz'


def old_previews(stored: str) -> list[Path]:
    current = preview_path(stored)
    return [p for p in previews_dir().glob(f'{stored}.*krv.gz') if p != current]


def delete_file(stored: str) -> None:
    """A schematic file and its 3D view."""
    safe_unlink(files_dir() / stored, preview_path(stored), *old_previews(stored))


def photo_paths(stored: str) -> tuple[Path, Path]:
    d = photos_dir()
    return d / f'{stored}.webp', d / f'{stored}-thumb.webp'


# ---------------------------------------------------------------- pending uploads

def pending_dir(token: str) -> Path | None:
    if not TOKEN_RE.match(token or ''):
        return None
    d = tmp_dir() / token
    return d if d.is_dir() else None


def new_pending() -> tuple[str, Path]:
    token = new_id()
    d = tmp_dir() / token
    d.mkdir(parents=True)
    return token, d


def read_pending(token: str) -> dict | None:
    d = pending_dir(token)
    if not d or not (d / 'meta.json').exists():
        return None
    return json.loads((d / 'meta.json').read_text())


def remove_pending(token: str) -> None:
    d = pending_dir(token)
    if d:
        shutil.rmtree(d, ignore_errors=True)


def clean_tmp() -> int:
    """Drop abandoned uploads older than a day. Returns how many were removed."""
    removed = 0
    now = time.time()
    for d in tmp_dir().iterdir():
        try:
            if now - d.stat().st_mtime > TMP_TTL:
                shutil.rmtree(d, ignore_errors=True) if d.is_dir() else d.unlink()
                removed += 1
        except OSError:
            pass
    return removed


def safe_unlink(*paths: Path) -> None:
    for p in paths:
        try:
            p.unlink()
        except FileNotFoundError:
            pass
