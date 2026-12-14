"""Uploading a schematic: it is analysed right away so the form can fill itself in."""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response

from .. import storage
from ..auth import Viewer, require_csrf, require_upload
from ..config import get_settings
from ..i18n import translator
from ..schematic.analyze import NotVanilla, SchematicError, analyze

log = logging.getLogger('kuramatic')
router = APIRouter(prefix='/api/uploads', tags=['uploads'])


def upload_owner_ok(meta: dict, viewer: Viewer) -> bool:
    if not viewer.auth:
        return True
    return viewer.user is not None and meta.get('uid') == viewer.user.id


def _public(info: dict, token: str) -> dict:
    """What the upload form needs (the full material list stays on the server)."""
    keep = ('format', 'format_version', 'size', 'blocks', 'volume', 'regions', 'data_version', 'saved_with',
            'min_version', 'name', 'author', 'description', 'filename_version',
            'pre_flattening', 'preview', 'block_entities', 'entities', 'palette_size')
    out = {k: info.get(k) for k in keep}
    out['materials'] = info.get('materials', [])[:12]
    out['token'] = token
    out['preview_url'] = f'/api/uploads/{token}/preview.krv' if info.get('preview') else None
    return out


async def analyze_upload(up: UploadFile, viewer: Viewer) -> dict:
    """Store + analyse an uploaded schematic. Returns the public info or {'error': key}."""
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = await up.read(limit + 1)
    if len(data) > limit:
        return {'error': 'error.too_big'}
    if not data:
        return {'error': 'error.file_required'}
    filename = (up.filename or 'schematic').replace('\\', '/').split('/')[-1][:200]
    try:
        result = await run_in_threadpool(analyze, data, filename)
    except NotVanilla as e:
        return {'error': 'error.not_vanilla', 'detail': ', '.join(e.namespaces)}
    except SchematicError as e:
        return {'error': 'error.bad_schematic', 'detail': str(e)}
    except Exception:                                  # never let a weird file crash the request
        log.exception('analysis failed for %s', filename)
        return {'error': 'error.bad_schematic', 'detail': 'The file could not be read.'}
    storage.clean_tmp()
    token, d = storage.new_pending()
    (d / 'schematic.bin').write_bytes(data)
    if result.preview:
        (d / 'preview.krv.gz').write_bytes(result.preview)
    if result.thumbnail_png:
        (d / 'thumbnail.png').write_bytes(result.thumbnail_png)
    meta = {'filename': filename, 'size': len(data), 'info': result.info,
            'uid': viewer.user.id if viewer.user else None,
            'thumbnail': result.thumbnail_png is not None}
    (d / 'meta.json').write_text(json.dumps(meta, separators=(',', ':')))
    return _public(result.info, token) | {'thumbnail_url': f'/api/uploads/{token}/thumbnail.png'
                                          if result.thumbnail_png else None, 'filename': filename}


@router.post('', dependencies=[Depends(require_csrf)])
async def upload(file: UploadFile, request: Request, viewer: Viewer = Depends(require_upload)):
    """Analyse a schematic and keep it for 24 h until the form is submitted."""
    result = await analyze_upload(file, viewer)
    if 'error' not in result:
        from ..mcassets.names import name
        lang = translator(request).lang
        result['min_version_names'] = [name(b, lang, 'block') for b in (result.get('min_version') or {}).get('by', [])]
    if result.get('error') == 'error.not_vanilla':
        t = translator(request)
        # `unknown`: numbered blocks (old .schematic) that vanilla never had
        mods = ', '.join(t('error.unknown_ids') if m == 'unknown' else m for m in result['detail'].split(', '))
        result['message'] = t('error.not_vanilla', mods=mods)
    if 'error' in result:
        return JSONResponse(result, status_code=413 if result['error'] == 'error.too_big' else 422)
    return result


def _pending(token: str, viewer: Viewer) -> tuple[dict, object]:
    meta = storage.read_pending(token)
    d = storage.pending_dir(token)
    if not meta or not d or not upload_owner_ok(meta, viewer):
        raise HTTPException(404)
    return meta, d


@router.post('/markdown', dependencies=[Depends(require_csrf)], include_in_schema=False)
async def markdown_preview(request: Request, viewer: Viewer = Depends(require_upload)):
    """Render a description exactly as the schematic page will show it."""
    from ..templating import render_markdown
    body = await request.json()
    text = str(body.get('text', ''))[:20000] if isinstance(body, dict) else ''
    return {'html': str(render_markdown(text))}


@router.get('/{token}/preview.krv')
def pending_preview(token: str, viewer: Viewer = Depends(require_upload)):
    _, d = _pending(token, viewer)
    path = d / 'preview.krv.gz'
    if not path.exists():
        raise HTTPException(404)
    return Response(path.read_bytes(), media_type='application/octet-stream',
                    headers={'Content-Encoding': 'gzip', 'Cache-Control': 'no-store'})


@router.get('/{token}/thumbnail.png')
def pending_thumbnail(token: str, viewer: Viewer = Depends(require_upload)):
    _, d = _pending(token, viewer)
    path = d / 'thumbnail.png'
    if not path.exists():
        raise HTTPException(404)
    return FileResponse(path, media_type='image/png', headers={'Cache-Control': 'no-store'})
