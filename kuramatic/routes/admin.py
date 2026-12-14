"""Administration of the Minecraft textures (see mcassets/store.py) and the item icons."""
from __future__ import annotations

import os
import tempfile
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse, Response

from ..auth import Viewer, require_admin, require_csrf, require_view
from ..config import get_settings
from ..mcassets import store
from ..templating import render

router = APIRouter()
MAX_JAR = 256 * 1024 * 1024
UPLOAD_PATH = '/admin/textures/upload'


@router.get('/admin/textures')
def textures_page(request: Request, welcome: str = '', done: str = '', error: str = '',
                  viewer: Viewer = Depends(require_admin)):
    info = store.status()
    if info:
        try:
            info['imported'] = datetime.fromisoformat(info['imported'])
        except (KeyError, TypeError, ValueError):
            info['imported'] = None
    from ..i18n import languages
    from ..mcassets.names import installed, minecraft_code
    have = set(installed())
    name_langs = [(label, minecraft_code(code) in have) for code, label in languages()]
    return render(request, 'admin_textures.html', status_info=info, job=store.job.snapshot(),
                  name_langs=name_langs, names_missing=bool(store.missing_languages()), names_any=bool(have),
                  welcome=welcome == '1', done=done if done in ('imported', 'removed', 'names', 'names_removed') else '',
                  error=error if error.startswith('assets.') else '',
                  eula_url=store.EULA_URL)


def _back(welcome: str, **params) -> RedirectResponse:
    from urllib.parse import urlencode
    q = {k: v for k, v in params.items() if v}
    if welcome == '1':
        q['welcome'] = '1'
    return RedirectResponse('/admin/textures' + (('?' + urlencode(q)) if q else ''), 303)


@router.post(UPLOAD_PATH, dependencies=[Depends(require_csrf)])
async def textures_upload(request: Request, viewer: Viewer = Depends(require_admin)):
    form = await request.form()
    welcome = str(form.get('welcome', ''))
    up = form.get('jar')
    if not hasattr(up, 'read') or not getattr(up, 'filename', ''):
        return _back(welcome, error='assets.error_no_file')
    tmp_dir = get_settings().data_dir / 'tmp'
    tmp_dir.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=tmp_dir, prefix='upload-', suffix='.jar')
    tmp = Path(name)
    try:
        size = 0
        with os.fdopen(fd, 'wb') as out:
            while chunk := await up.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_JAR:
                    return _back(welcome, error='assets.error_not_client')
                out.write(chunk)
        try:
            await run_in_threadpool(store.import_jar, tmp, 'upload')
        except store.AssetError as e:
            return _back(welcome, error=str(e))
    finally:
        tmp.unlink(missing_ok=True)
    return _back(welcome, done='imported')


@router.post('/admin/textures/download', dependencies=[Depends(require_csrf)])
async def textures_download(request: Request, viewer: Viewer = Depends(require_admin)):
    form = await request.form()
    welcome = str(form.get('welcome', ''))
    wants_json = 'application/json' in request.headers.get('accept', '')
    if form.get('eula') != '1':
        if wants_json:
            from ..i18n import translator
            return JSONResponse({'error': 'assets.error_eula', 'message': translator(request)('assets.error_eula')},
                                status_code=400)
        return _back(welcome, error='assets.error_eula')
    store.start_download()
    if wants_json:
        return JSONResponse({'job': store.job.snapshot()})
    return _back(welcome)


@router.post('/admin/textures/names', dependencies=[Depends(require_csrf)])
async def textures_names(request: Request, viewer: Viewer = Depends(require_admin)):
    """Translated block names only, for textures that came from an uploaded jar."""
    form = await request.form()
    store.start_names_download()
    if 'application/json' in request.headers.get('accept', ''):
        return JSONResponse({'job': store.job.snapshot()})
    return _back(str(form.get('welcome', '')))


@router.get('/admin/textures/status')
def textures_status(request: Request, viewer: Viewer = Depends(require_admin)):
    from ..i18n import translator
    job = store.job.snapshot()
    message = translator(request)(job['error']) if job['error'] else ''
    return JSONResponse({'job': job, 'message': message, 'imported': store.status()},
                        headers={'Cache-Control': 'no-store'})


@router.post('/admin/textures/remove', dependencies=[Depends(require_csrf)])
async def textures_remove(request: Request, viewer: Viewer = Depends(require_admin)):
    form = await request.form()
    store.remove()
    return _back(str(form.get('welcome', '')), done='removed')


@router.post('/admin/textures/names/remove', dependencies=[Depends(require_csrf)])
async def names_remove(request: Request, viewer: Viewer = Depends(require_admin)):
    form = await request.form()
    store.remove_names()
    return _back(str(form.get('welcome', '')), done='names_removed')


@router.get('/icons/{namespace}/{name}.png')
def icon(namespace: str, name: str, viewer: Viewer = Depends(require_view)):
    from ..mcassets.items import icons
    renderer = icons()
    if renderer is None:
        raise HTTPException(404)
    data = renderer.png(f'{namespace}:{name}')
    if data is None:
        raise HTTPException(404)
    return Response(data, media_type='image/png',
                    headers={'Cache-Control': 'private, max-age=31536000, immutable'})
