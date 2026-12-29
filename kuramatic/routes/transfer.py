"""Export and import of whole entries (see transfer.py). For administrators: an export names who rated and
commented, and an import can bring entries and comments in the name of any account."""
from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import BinaryIO

from fastapi import APIRouter, Depends, HTTPException, Query as Param, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse, StreamingResponse
from sqlalchemy.orm import Session

from .. import storage, transfer
from ..auth import Viewer, require_admin, require_csrf
from ..db import get_db
from ..models import Schematic
from ..services import Query, clean_tag_filters, parse_ids
from ..templating import render

router = APIRouter()
IMPORT_PATH = '/import'


def zip_response(name: str, write: Callable[[BinaryIO], None]) -> StreamingResponse:
    """<name>.zip, with what `write` puts in it."""
    f = tempfile.TemporaryFile(dir=storage.tmp_dir())       # has no name: it goes away once closed
    write(f)
    size = f.tell()
    f.seek(0)

    def chunks():
        with f:
            while chunk := f.read(1024 * 1024):
                yield chunk
    return StreamingResponse(chunks(), media_type='application/zip', headers={
        'Content-Length': str(size), 'Content-Disposition': f'attachment; filename="{name}.zip"',
        'Cache-Control': 'private, no-store'})


@router.get('/export')
def export_many(ids: str = '', q: str = '', tag: list[str] = Param(default=[]), version: str = '', format: str = '',
                  fav: str = '', viewer: Viewer = Depends(require_admin), db: Session = Depends(get_db)):
    """The posts picked by hand (?ids=3,8,12); or everything a search finds (all its pages); or the whole vault."""
    query = Query(q=q.strip()[:100], tags=clean_tag_filters(tag), version=version.strip()[:16], format=format,
                  favorites_of=viewer.user.id if fav and viewer.user else 0)
    picked = query.statement()
    if ids:
        picked = picked.where(Schematic.id.in_(parse_ids(ids)))
    posts = db.scalars(picked.options(*transfer.LOAD).order_by(Schematic.created_at, Schematic.id)).all()
    if ids and not posts:
        raise HTTPException(404)
    return zip_response(f'kuramatic-{date.today()}', lambda f: transfer.export_posts(db, list(posts), f))


@router.get('/s/{sid}/export')
def export_one(sid: int, viewer: Viewer = Depends(require_admin), db: Session = Depends(get_db)):
    s = db.get(Schematic, sid, options=transfer.LOAD)
    if s is None:
        raise HTTPException(404)
    return zip_response(s.slug, lambda f: transfer.export_posts(db, [s], f))


@router.get(IMPORT_PATH)
def import_page(request: Request, result: str = '', error: str = '', viewer: Viewer = Depends(require_admin)):
    job = transfer.job
    return render(request, 'import.html', job=job, show_result=result == '1' and job.total > 0 and not job.running,
                  error=error if error.startswith('transfer.') else '')


# the administrator is checked before the form is read: nobody else can fill the disk with it
@router.post(IMPORT_PATH, dependencies=[Depends(require_admin), Depends(require_csrf)])
async def import_submit(request: Request, viewer: Viewer = Depends(require_admin)):
    up = (await request.form()).get('file')
    if not hasattr(up, 'read') or not getattr(up, 'filename', ''):
        return RedirectResponse(f'{IMPORT_PATH}?error=transfer.error_no_file', 303)

    def start() -> None:
        with tempfile.NamedTemporaryFile(dir=storage.tmp_dir(), prefix='import-', suffix='.zip', delete=False) as out:
            path = Path(out.name)
            try:
                shutil.copyfileobj(up.file, out, 1024 * 1024)
            except OSError:
                path.unlink(missing_ok=True)
                raise
        transfer.start_import(path, viewer.user.id if viewer.user else None)
    try:
        await run_in_threadpool(start)
    except transfer.ImportProblem as e:
        return RedirectResponse(f'{IMPORT_PATH}?error={e.key}', 303)
    return RedirectResponse(f'{IMPORT_PATH}?result=1', 303)
