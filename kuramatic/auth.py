"""Who is looking, and what they may do.

KURAMATIC_AUTH=false     no accounts at all: whoever reaches the site can upload, edit and
                         delete (meant for a LAN or for sites already behind a login).
KURAMATIC_AUTH=true      accounts; uploads need a login. Owners edit their own entries,
                         admins everything.
KURAMATIC_PUBLIC         also let logged-out visitors browse and download.
KURAMATIC_REGISTRATION   let visitors create their own (non-admin) account.
"""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote

from fastapi import Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import security
from .config import get_settings
from .db import get_db
from .models import Schematic, User, utcnow


class LoginRequired(Exception):
    """Raised by page dependencies; turned into a redirect to /login."""

    def __init__(self, next_url: str = '/'):
        self.next_url = next_url


@dataclass
class Viewer:
    user: User | None
    auth: bool

    @property
    def logged_in(self) -> bool:
        return self.user is not None

    @property
    def is_admin(self) -> bool:
        return not self.auth or bool(self.user and self.user.is_admin)

    @property
    def can_view(self) -> bool:
        return not self.auth or get_settings().public or self.logged_in

    @property
    def can_upload(self) -> bool:
        return not self.auth or self.logged_in

    def can_edit(self, s: Schematic) -> bool:
        if not self.auth:
            return True
        return bool(self.user and (self.user.is_admin or s.owner_id == self.user.id))


def get_viewer(request: Request, db: Session = Depends(get_db)) -> Viewer:
    if hasattr(request.state, 'viewer'):
        return request.state.viewer
    settings = get_settings()
    user = None
    if settings.auth:
        uid = request.session.get('uid')
        if isinstance(uid, int):
            u = db.get(User, uid)
            # the id alone is not enough: SQLite can give a deleted user's id to the next account,
            # so the cookie also names when that account was created
            if u is not None and request.session.get('epoch') == u.session_epoch \
                    and request.session.get('born') == _born(u):
                user = u
            else:
                request.session.pop('uid', None)
    viewer = Viewer(user=user, auth=settings.auth)
    request.state.viewer = viewer
    return viewer


def _next(request: Request) -> str:
    url = request.url.path
    if request.url.query:
        url += '?' + request.url.query
    return url


def require_view(request: Request, viewer: Viewer = Depends(get_viewer)) -> Viewer:
    if not viewer.can_view:
        raise LoginRequired(_next(request))
    return viewer


def require_upload(request: Request, viewer: Viewer = Depends(get_viewer)) -> Viewer:
    if not viewer.can_upload:
        raise LoginRequired(_next(request))
    return viewer


def require_admin(request: Request, viewer: Viewer = Depends(get_viewer)) -> Viewer:
    if not viewer.logged_in and viewer.auth:
        raise LoginRequired(_next(request))
    if not viewer.is_admin:
        raise HTTPException(403)
    return viewer


def login_url(next_url: str) -> str:
    return '/login?next=' + quote(next_url, safe='/')


def safe_next(url: str | None) -> str:
    """Only allow local redirects after login."""
    if not url or not url.startswith('/') or url.startswith('//') or '\\' in url:
        return '/'
    return url


def _born(user: User) -> str:
    return user.created_at.isoformat() if user.created_at else ''


def log_in(request: Request, db: Session, user: User) -> None:
    db.flush()                                   # a new account: its id and creation time
    request.session.clear()                      # new session id content: no fixation
    request.session['uid'] = user.id
    request.session['epoch'] = user.session_epoch
    request.session['born'] = _born(user)
    request.session['csrf'] = security.new_csrf_token()
    user.last_login_at = utcnow()
    db.commit()


def log_out(request: Request) -> None:
    lang = request.session.get('lang')
    request.session.clear()
    if lang:
        request.session['lang'] = lang


def csrf_token(request: Request) -> str:
    tok = request.session.get('csrf')
    if not tok:
        tok = request.session['csrf'] = security.new_csrf_token()
    return tok


async def require_csrf(request: Request) -> None:
    """For every state-changing request: header (fetch) or hidden form field."""
    expected = request.session.get('csrf')
    sent = request.headers.get('x-csrf-token')
    if not sent:
        ctype = request.headers.get('content-type', '')
        if 'form' in ctype:
            # the first read of the form is the one Starlette keeps: its limits are the ones that count
            form = await request.form(max_files=get_settings().max_photos + 4, max_fields=100)
            sent = form.get('csrf_token')
    if not security.same_token(expected, sent):
        raise HTTPException(403, 'csrf')


def user_count(db: Session) -> int:
    return db.scalar(select(func.count(User.id))) or 0


def needs_setup(db: Session) -> bool:
    return get_settings().auth and user_count(db) == 0


def ensure_env_admin(db: Session) -> None:
    """Create the admin given by KURAMATIC_ADMIN_USER/PASSWORD if it does not exist. Its password is
    only put back to the one in the environment with KURAMATIC_ADMIN_RESET=true (a forgotten
    password): otherwise a password changed in the app would be undone at every restart."""
    s = get_settings()
    if not (s.auth and s.admin_user and s.admin_password):
        return
    user = db.scalar(select(User).where(User.username == s.admin_user))
    if user is None:
        db.add(User(username=s.admin_user, password_hash=security.hash_password(s.admin_password),
                    is_admin=True))
    elif s.admin_reset:
        if not security.verify_password(s.admin_password, user.password_hash):
            user.password_hash = security.hash_password(s.admin_password)
            user.session_epoch += 1
        user.is_admin = True
    db.commit()
