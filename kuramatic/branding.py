"""Your own logo: drop logo.svg, logo.png or logo.webp in <data>/branding/ (restart not needed).

It replaces Kuramatic's in the header, the sign-in pages, the favicon and the installable app.
The name comes from KURAMATIC_SITE_NAME.
"""
from __future__ import annotations

from pathlib import Path

from .config import get_settings

KINDS = {'.svg': 'image/svg+xml', '.png': 'image/png', '.webp': 'image/webp'}
DEFAULT = '/static/img/logo.svg'


def custom_logo() -> Path | None:
    d = get_settings().data_dir / 'branding'
    for ext in KINDS:
        p = d / f'logo{ext}'
        if p.is_file() and 0 < p.stat().st_size <= 2 * 1024 * 1024:
            return p
    return None


def logo_url() -> str:
    """Link to the logo in use; it changes with the file, so browsers never show a stale one."""
    p = custom_logo()
    if p is None:
        return DEFAULT
    st = p.stat()
    return f'/branding/logo{p.suffix}?v={st.st_mtime_ns:x}{st.st_size:x}'
