"""Login, registration, first-run setup, own account and user administration."""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import security
from ..auth import (Viewer, get_viewer, log_in, log_out, needs_setup, require_admin, require_csrf,
                    safe_next, user_count)
from ..config import get_settings
from ..db import get_db
from ..models import Schematic, User
from ..services import delete_user as delete_user_account
from ..templating import render

router = APIRouter()
USERNAME = re.compile(r'^[A-Za-z0-9_.-]{3,32}$')
MIN_PASSWORD = 8


def _check_new_account(db: Session, username: str, password: str, confirm: str) -> dict[str, str]:
    errors = {}
    if not USERNAME.match(username):
        errors['username'] = 'error.username'
    elif db.scalar(select(User).where(User.username == username)):
        errors['username'] = 'error.username_taken'
    if len(password) < MIN_PASSWORD:
        errors['password'] = 'error.password_short'
    elif password != confirm:
        errors['confirm'] = 'error.password_mismatch'
    return errors


def _client(request: Request) -> str:
    return request.client.host if request.client else '?'


@router.get('/login')
def login_page(request: Request, next: str = '/', viewer: Viewer = Depends(get_viewer),
               db: Session = Depends(get_db)):
    if not get_settings().auth:
        return RedirectResponse('/', 303)
    if needs_setup(db):
        return RedirectResponse('/setup', 303)
    if viewer.logged_in:
        return RedirectResponse(safe_next(next), 303)
    return render(request, 'login.html', next=safe_next(next), error=None, username='')


@router.post('/login', dependencies=[Depends(require_csrf)])
def login(request: Request, username: str = Form(''), password: str = Form(''), next: str = Form('/'),
          db: Session = Depends(get_db)):
    if not get_settings().auth:
        return RedirectResponse('/', 303)
    username = username.strip()[:40]
    ip = _client(request)
    keys = (f'ip:{ip}', f'ipuser:{ip}:{username.lower()}')
    account = f'user:{username.lower()}'
    wait = max(security.login_throttle.blocked(*keys), security.user_throttle.blocked(account))
    if wait:
        return render(request, 'login.html', status=429, next=safe_next(next), username=username,
                      error=('error.throttled', {'minutes': max(1, wait // 60)}))
    user = db.scalar(select(User).where(User.username == username))
    ok = security.verify_password(password, user.password_hash if user else security.DUMMY_HASH)
    if not (user and ok):
        security.login_throttle.fail(*keys)
        security.user_throttle.fail(account)
        return render(request, 'login.html', status=401, next=safe_next(next), username=username,
                      error=('error.bad_login', {}))
    security.login_throttle.reset(*keys)
    security.user_throttle.reset(account)
    log_in(request, db, user)
    return RedirectResponse(safe_next(next), 303)


@router.post('/logout', dependencies=[Depends(require_csrf)])
def logout(request: Request):
    log_out(request)
    return RedirectResponse('/', 303)


@router.get('/register')
def register_page(request: Request, viewer: Viewer = Depends(get_viewer)):
    s = get_settings()
    if not (s.auth and s.registration):
        raise HTTPException(404)
    if viewer.logged_in:
        return RedirectResponse('/', 303)
    return render(request, 'register.html', errors={}, username='')


@router.post('/register', dependencies=[Depends(require_csrf)])
def register(request: Request, username: str = Form(''), password: str = Form(''),
             confirm: str = Form(''), db: Session = Depends(get_db)):
    s = get_settings()
    if not (s.auth and s.registration):
        raise HTTPException(404)
    username = username.strip()
    key = f'register:{_client(request)}'
    if security.login_throttle.blocked(key):
        raise HTTPException(429)
    errors = _check_new_account(db, username, password, confirm)
    if errors:
        return render(request, 'register.html', status=422, errors=errors, username=username)
    security.login_throttle.fail(key)          # counts towards a per-IP cap on new accounts
    user = User(username=username, password_hash=security.hash_password(password),
                is_admin=user_count(db) == 0)
    db.add(user)
    db.commit()
    log_in(request, db, user)
    return RedirectResponse('/', 303)


@router.get('/setup')
def setup_page(request: Request, db: Session = Depends(get_db)):
    if not needs_setup(db):
        return RedirectResponse('/', 303)
    return render(request, 'setup.html', errors={}, username='')


@router.post('/setup', dependencies=[Depends(require_csrf)])
def setup(request: Request, username: str = Form(''), password: str = Form(''), confirm: str = Form(''),
          db: Session = Depends(get_db)):
    if not needs_setup(db):
        return RedirectResponse('/', 303)
    username = username.strip()
    errors = _check_new_account(db, username, password, confirm)
    if errors:
        return render(request, 'setup.html', status=422, errors=errors, username=username)
    user = User(username=username, password_hash=security.hash_password(password), is_admin=True)
    db.add(user)
    db.commit()
    log_in(request, db, user)
    return RedirectResponse('/admin/textures?welcome=1', 303)


@router.get('/account')
def account_page(request: Request, viewer: Viewer = Depends(get_viewer)):
    if not viewer.logged_in:
        return RedirectResponse('/login?next=/account', 303)
    return render(request, 'account.html', errors={}, done=request.query_params.get('done'))


@router.post('/account/password', dependencies=[Depends(require_csrf)])
def change_password(request: Request, current: str = Form(''), password: str = Form(''),
                    confirm: str = Form(''), viewer: Viewer = Depends(get_viewer),
                    db: Session = Depends(get_db)):
    if not viewer.logged_in:
        return RedirectResponse('/login?next=/account', 303)
    user = db.get(User, viewer.user.id)
    errors = {}
    if not security.verify_password(current, user.password_hash):
        errors['current'] = 'error.bad_password'
    elif len(password) < MIN_PASSWORD:
        errors['password'] = 'error.password_short'
    elif password != confirm:
        errors['confirm'] = 'error.password_mismatch'
    if errors:
        return render(request, 'account.html', status=422, errors=errors, done=None)
    user.password_hash = security.hash_password(password)
    user.session_epoch += 1                     # every other session is logged out
    db.commit()
    log_in(request, db, user)
    return RedirectResponse('/account?done=password', 303)


# ---------------------------------------------------------------- admin

def accounts_on() -> None:
    """Without accounts (KURAMATIC_AUTH=false) there are no users to manage."""
    if not get_settings().auth:
        raise HTTPException(404)


@router.get('/admin/users')
def users_page(request: Request, viewer: Viewer = Depends(require_admin), db: Session = Depends(get_db)):
    if not get_settings().auth:
        raise HTTPException(404)
    rows = db.execute(select(User, func.count(Schematic.id)).outerjoin(Schematic, Schematic.owner_id == User.id)
                      .group_by(User.id).order_by(func.lower(User.username))).all()
    return render(request, 'admin_users.html', rows=rows, errors={}, username='',
                  done=request.query_params.get('done'))


@router.post('/admin/users', dependencies=[Depends(accounts_on), Depends(require_csrf)])
def create_user(request: Request, username: str = Form(''), password: str = Form(''),
                admin: str = Form(''), viewer: Viewer = Depends(require_admin), db: Session = Depends(get_db)):
    username = username.strip()
    errors = _check_new_account(db, username, password, password)
    if errors:
        rows = db.execute(select(User, func.count(Schematic.id)).outerjoin(Schematic, Schematic.owner_id == User.id)
                          .group_by(User.id).order_by(func.lower(User.username))).all()
        return render(request, 'admin_users.html', status=422, rows=rows, errors=errors, username=username,
                      done=None)
    db.add(User(username=username, password_hash=security.hash_password(password), is_admin=bool(admin)))
    db.commit()
    return RedirectResponse('/admin/users?done=created', 303)


def _other_user(db: Session, viewer: Viewer, uid: int) -> User:
    user = db.get(User, uid)
    if user is None:
        raise HTTPException(404)
    if viewer.user and user.id == viewer.user.id:
        raise HTTPException(400, 'Use your account page to change yourself.')
    return user


@router.post('/admin/users/{uid}/password', dependencies=[Depends(accounts_on), Depends(require_csrf)])
def reset_password(uid: int, password: str = Form(''), viewer: Viewer = Depends(require_admin),
                   db: Session = Depends(get_db)):
    user = _other_user(db, viewer, uid)
    if len(password) < MIN_PASSWORD:
        return RedirectResponse('/admin/users?done=short', 303)
    user.password_hash = security.hash_password(password)
    user.session_epoch += 1
    db.commit()
    return RedirectResponse('/admin/users?done=password', 303)


@router.post('/admin/users/{uid}/role', dependencies=[Depends(accounts_on), Depends(require_csrf)])
def toggle_admin(uid: int, viewer: Viewer = Depends(require_admin), db: Session = Depends(get_db)):
    user = _other_user(db, viewer, uid)
    user.is_admin = not user.is_admin
    user.session_epoch += 1
    db.commit()
    return RedirectResponse('/admin/users?done=role', 303)


@router.post('/admin/users/{uid}/delete', dependencies=[Depends(accounts_on), Depends(require_csrf)])
def delete_user(uid: int, viewer: Viewer = Depends(require_admin), db: Session = Depends(get_db)):
    user = _other_user(db, viewer, uid)
    delete_user_account(db, user)    # their schematics stay, without owner (admins can still edit them)
    return RedirectResponse('/admin/users?done=deleted', 303)
