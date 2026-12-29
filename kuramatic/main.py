"""FastAPI application factory."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from . import __version__, db, storage
from .auth import LoginRequired, ensure_env_admin, get_viewer, login_url, needs_setup
from .config import get_settings
from .routes import accounts, admin, api, pages, pwa, tags, transfer, uploads
from .templating import render

log = logging.getLogger('kuramatic')
STATIC = Path(__file__).parent / 'static'


class BodyLimit:
    """Reject request bodies bigger than any legitimate upload before reading them."""

    def __init__(self, app: ASGIApp, limit: int, overrides: dict[str, int] | None = None):
        self.app, self.limit, self.overrides = app, limit, overrides or {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        limit = self.overrides.get(scope.get('path', ''), self.limit)
        too_big = JSONResponse({'error': 'error.too_big'}, status_code=413)
        for k, v in scope.get('headers', []):
            if k == b'content-length' and v.isdigit() and int(v) > limit:
                return await too_big(scope, receive, send)
        # without Content-Length (chunked) or lying about it: count what really arrives
        seen = 0
        started = False

        async def counted():
            nonlocal seen
            message = await receive()
            if message['type'] == 'http.request':
                seen += len(message.get('body', b''))
                if seen > limit:
                    raise _TooBig()
            return message

        async def tracked(message):
            nonlocal started
            if message['type'] == 'http.response.start':
                started = True
            await send(message)
        try:
            await self.app(scope, counted, tracked)
        except _TooBig:
            if not started:
                await too_big(scope, receive, send)


class _TooBig(StarletteHTTPException):
    """Raised while the body is being read: an HTTPException, so FastAPI answers 413 itself."""

    def __init__(self):
        super().__init__(413, 'error.too_big')


class CachedStatic(StaticFiles):
    """Static files: links carry ?v=<hash of the files>, so browsers may keep them for a year;
    without it they must check again (a new Kuramatic version is picked up at once)."""

    async def get_response(self, path: str, scope: Scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            versioned = b'v=' in scope.get('query_string', b'')
            response.headers['Cache-Control'] = 'public, max-age=31536000, immutable' if versioned else 'no-cache'
        return response


class SecurityHeaders:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        async def send_wrapper(message):
            if message['type'] == 'http.response.start':
                headers = message.setdefault('headers', [])
                # pages depend on the session (language, account): never reuse a stored copy
                names = {k.lower() for k, _ in headers}
                if b'cache-control' not in names and any(k.lower() == b'content-type' and v.startswith(b'text/html') for k, v in headers):
                    headers.append((b'cache-control', b'no-store'))
                headers += [
                    (b'x-content-type-options', b'nosniff'),
                    (b'referrer-policy', b'same-origin'),
                    (b'x-frame-options', b'SAMEORIGIN'),
                    (b'content-security-policy',
                     b"default-src 'self'; img-src 'self' data: blob:; style-src 'self'; style-src-attr 'unsafe-inline'; "
                     b"script-src 'self'; frame-src https://www.youtube-nocookie.com https://player.bilibili.com; "
                     b"connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'"),
                ]
            await send(message)
        if scope['type'] == 'http' and not (get_settings().api_docs and scope['path'] in ('/docs', '/openapi.json')):
            return await self.app(scope, receive, send_wrapper)
        return await self.app(scope, receive, send)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    db.migrate(settings.db_url)
    db.init_engine(settings.db_url)
    with next(db.get_db()) as session:              # noqa: SIM117
        ensure_env_admin(session)
    storage.clean_tmp()
    log.info('Kuramatic %s ready (auth=%s, registration=%s, public=%s, data=%s)', __version__,
             settings.auth, settings.registration, settings.public, settings.data_dir)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    # No public /docs, /redoc or /openapi.json: the API map is only shown to administrators,
    # and only when KURAMATIC_API_DOCS=true (Swagger UI loads its files from a CDN).
    app = FastAPI(title='Kuramatic', version=__version__, lifespan=lifespan,
                  description='Self-hosted vault for Minecraft schematics.',
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(SessionMiddleware, secret_key=settings.secret_key, session_cookie='kuramatic',
                       max_age=30 * 24 * 3600, same_site='lax', https_only=settings.secure_cookies)
    # Starlette only sends the cookie when the session changed: answers that run at the same time
    # (icons, photos, the 3D view) cannot undo a change made by another one (the language, a login)
    app.add_middleware(SecurityHeaders)
    body_limit = (settings.max_upload_mb + settings.max_photos * settings.max_photo_mb + 4) * 1024 * 1024
    app.add_middleware(BodyLimit, limit=body_limit, overrides={
        admin.UPLOAD_PATH: admin.MAX_JAR + 1024 * 1024,
        transfer.IMPORT_PATH: 1 << 50})           # a whole vault; only read for administrators
    app.mount('/static', CachedStatic(directory=STATIC), name='static')
    app.include_router(accounts.router)
    app.include_router(admin.router)
    app.include_router(uploads.router)
    app.include_router(api.router)
    app.include_router(pages.router)
    app.include_router(tags.router)
    app.include_router(transfer.router)
    app.include_router(pwa.router)

    @app.middleware('http')
    async def first_run(request: Request, call_next):
        """With accounts on and no user yet, every page leads to the setup form."""
        path = request.url.path
        if settings.auth and not path.startswith(('/setup', '/static', '/healthz', '/lang', '/manifest.webmanifest', '/sw.js', '/offline', '/branding/')):
            with next(db.get_db()) as session:
                if needs_setup(session):
                    if path.startswith('/api'):
                        return JSONResponse({'error': 'setup required'}, status_code=503)
                    return RedirectResponse('/setup', 303)
        return await call_next(request)

    if settings.api_docs:
        from fastapi.openapi.docs import get_swagger_ui_html
        from fastapi.openapi.utils import get_openapi

        from .auth import require_admin

        @app.get('/openapi.json', include_in_schema=False)
        def openapi_schema(viewer=Depends(require_admin)):
            return JSONResponse(get_openapi(title=app.title, version=app.version, routes=app.routes))

        @app.get('/docs', include_in_schema=False)
        def api_docs(viewer=Depends(require_admin)):
            return get_swagger_ui_html(openapi_url='/openapi.json', title='Kuramatic API')

    @app.get('/favicon.ico', include_in_schema=False)
    def favicon():
        from .branding import logo_url
        return RedirectResponse(logo_url(), 302)

    @app.get('/healthz', include_in_schema=False)
    def healthz():
        return {'status': 'ok', 'version': __version__}

    @app.exception_handler(LoginRequired)
    async def _login_required(request: Request, exc: LoginRequired):
        if request.url.path.startswith('/api'):
            return JSONResponse({'error': 'login required'}, status_code=401)
        return RedirectResponse(login_url(exc.next_url), 303)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):
        if request.url.path.startswith('/api') or request.url.path.startswith('/static'):
            return JSONResponse({'error': exc.detail if isinstance(exc.detail, str) else 'error'},
                                status_code=exc.status_code)
        with next(db.get_db()) as session:
            get_viewer(request, session)
        return render(request, 'error.html', status=exc.status_code, code=exc.status_code)

    return app


app = create_app()
