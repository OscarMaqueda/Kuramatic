"""HTML pages: browse, view, upload, edit, delete, downloads and media."""
from __future__ import annotations

import math
import os
import tempfile
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, HTTPException, Query as Param, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import update
from sqlalchemy.orm import Session, selectinload

from .. import images, storage, versions
from ..auth import Viewer, require_csrf, require_upload, require_view
from ..config import get_settings
from ..db import get_db
from ..models import Comment, Photo, Schematic
from ..services import (FORMATS, PAGE_SIZE, SORTS, Fields, Query, add_photos, all_tags, apply_fields, order_photos,
                        COMMENT_MAX, COMMENT_MAX_DEPTH, add_comment, attach_file, can_delete_comment, can_rate, clean_list, clean_tag_filters, comment_tree,
                        delete_comment as remove_comment, delete_schematic, place_preview, prune_unused, rate,
                        search, tag_bars, tag_inside, user_rating)
from ..templating import render
from .uploads import analyze_upload, upload_owner_ok

router = APIRouter()


def _load(db: Session, sid: int) -> Schematic:
    s = db.get(Schematic, sid, options=[selectinload(Schematic.photos), selectinload(Schematic.tags),
                                         selectinload(Schematic.owner),
                                         selectinload(Schematic.comments).selectinload(Comment.user)])
    if s is None:
        raise HTTPException(404)
    return s


@router.get('/')
def browse(request: Request, q: str = '', tag: list[str] = Param(default=[]), version: str = '', format: str = '',
           sort: str = 'new', page: int = 1,
           viewer: Viewer = Depends(require_view), db: Session = Depends(get_db)):
    query = Query(q=q.strip()[:100], tags=clean_tag_filters(tag), version=version.strip()[:16],
                  format=format if format in FORMATS else '',
                  sort=sort if sort in SORTS else 'new',
                  page=max(1, min(page, 10_000)))
    rows, total = search(db, query)
    pages = max(1, math.ceil(total / PAGE_SIZE))
    # the search as (key, value) pairs: `tag` can appear several times
    params = [(k, v) for k, v in (('q', query.q), *(('tag', t) for t in query.tags), ('version', query.version),
                                  ('format', query.format),
                                  ('sort', query.sort if query.sort != 'new' else '')) if v]

    def url(p: list[tuple[str, str]]) -> str:
        return '/' + ('?' + urlencode(p) if p else '')

    def page_url(n: int) -> str:
        return url(params + ([('page', n)] if n > 1 else []))

    def tag_on(name: str) -> bool:
        return any(tag_inside(t, name) for t in query.tags)

    def tag_url(name: str) -> str:
        """A tag chip adds that tag to the search instead of the ones it is inside of or has inside; if
        it was already in, it goes back to the tag it is inside of (or takes it out)."""
        rest = [t for t in query.tags if t.lower() != name.lower()]
        if len(rest) == len(query.tags):
            rest = [t for t in rest if not tag_inside(t, name) and not tag_inside(name, t)] + [name]
        else:
            parent = name.rpartition('/')[0]
            if parent and not any(tag_inside(t, parent) for t in rest):
                rest.append(parent)
        return url([(k, v) for k, v in params if k == 'q'] + [('tag', t) for t in rest]
                   + [(k, v) for k, v in params if k not in ('q', 'tag')])

    def drop_url(key: str, value: str | None = None) -> str:
        """This page without one filter (the × on its pill); for tags, only that one."""
        return url([(k, v) for k, v in params
                    if not (k == key and (value is None or v.lower() == value.lower()))])

    filtered = any(k in ('q', 'tag', 'version', 'format') for k, _ in params)
    pills = ([('q', '“' + query.q + '”', drop_url('q'))] if query.q else []) \
        + [('tag', '#' + t, drop_url('tag', t)) for t in query.tags] \
        + ([('version', query.version, drop_url('version'))] if query.version else []) \
        + ([('format', '.' + query.format, drop_url('format'))] if query.format else [])
    export_url = '/export' + url([(k, v) for k, v in params if k != 'sort'])[1:]
    return render(request, 'browse.html', export_url=export_url, rows=rows, total=total, query=query, pages=pages,
                  page_url=page_url, tag_url=tag_url, tag_on=tag_on, pills=pills, tagless_url=drop_url('tag'),
                  tag_bars=tag_bars(db, query.tags),
                  versions=versions.known_versions(), filtered=filtered)


@router.get('/s/{sid:int}')
@router.get('/s/{sid:int}-{slug}')
def detail(request: Request, sid: int, slug: str = '', reply: int = 0, thread: int = 0,
           viewer: Viewer = Depends(require_view), db: Session = Depends(get_db)):
    s = _load(db, sid)
    if slug != s.slug:
        return RedirectResponse(f'/s/{s.id}-{s.slug}', 301)
    return render(request, 'detail.html', s=s, a=s.analysis, can_edit=viewer.can_edit(s),
                  comments_on=viewer.auth, can_rate=can_rate(viewer.user, s),
                  my_rating=user_rating(db, viewer.user, s), **_comments_ctx(s, reply, thread))


def _comments_ctx(s: Schematic, reply_to: int = 0, thread: int = 0) -> dict:
    top, replies, below, count = comment_tree(s.comments)
    root = next((c for c in s.comments if c.id == thread), None) if thread else None
    return dict(top_comments=top, replies=replies, below=below, comment_count=count, reply_to=reply_to,
                thread_root=root, max_depth=COMMENT_MAX_DEPTH,
                can_delete_comment=can_delete_comment, comment_max=COMMENT_MAX)


def _comments_response(request: Request, s: Schematic, focus: str, thread: int = 0):
    """JSON callers get the comment section again (swapped in place); forms go back to the page."""
    if 'application/json' not in request.headers.get('accept', ''):
        q = f'?thread={thread}' if thread else ''
        return RedirectResponse(f'/s/{s.id}-{s.slug}{q}#{focus}', 303)
    html = render(request, 'partials/comments.html', s=s, **_comments_ctx(s, thread=thread)).body.decode()
    return JSONResponse({'html': html, 'focus': focus})


def _after_comment(request: Request, db: Session, viewer: Viewer, sid: int, focus: str, thread: int = 0):
    db.expire_all()
    s = _load(db, sid)
    if thread and not any(c.id == thread for c in s.comments):
        thread = 0                                  # the opened thread is gone: back to all
    return _comments_response(request, s, focus, thread)


@router.get('/s/{sid:int}/comments')
def comments_section(request: Request, sid: int, thread: int = 0, viewer: Viewer = Depends(require_view),
                     db: Session = Depends(get_db)):
    """The comment section alone: all of it, or one thread opened on its own."""
    if not viewer.auth:
        raise HTTPException(404)
    s = _load(db, sid)
    return _comments_response(request, s, f'c{thread}' if thread else 'comments', thread)


# ---------------------------------------------------------------- ratings & comments

def _member(request: Request, viewer: Viewer) -> None:
    """Rating and commenting need an account (and accounts switched on)."""
    if viewer.user is None:
        from ..auth import LoginRequired
        if viewer.auth:
            raise LoginRequired(f'{request.url.path.rsplit("/", 1)[0]}#comments')
        raise HTTPException(403)


@router.post('/s/{sid}/rate', dependencies=[Depends(require_csrf)])
async def rate_schematic(request: Request, sid: int, viewer: Viewer = Depends(require_view),
                         db: Session = Depends(get_db)):
    _member(request, viewer)
    s = _load(db, sid)
    if not can_rate(viewer.user, s):
        raise HTTPException(403)
    form = await request.form()
    raw = str(form.get('stars', ''))
    if not raw.isdigit() or not 0 <= int(raw) <= 5:
        raise HTTPException(400)
    rate(db, viewer.user, s, int(raw))
    if 'application/json' in request.headers.get('accept', ''):
        from ..templating import stars_html
        from ..i18n import translator
        t = translator(request)
        n = s.rating_count
        return {'stars': int(raw), 'avg': s.rating_avg, 'count': n,
                'avg_text': t.number(round(s.rating_avg, 1)) if s.rating_avg is not None else '',
                'count_text': (t('rating.count', n=t.number(n)) if n != 1 else t('rating.count_one')) if n else '',
                'stars_html': str(stars_html(s.rating_avg))}
    return RedirectResponse(f'/s/{s.id}-{s.slug}#comments', 303)


@router.post('/s/{sid}/comments', dependencies=[Depends(require_csrf)])
async def comment(request: Request, sid: int, viewer: Viewer = Depends(require_view),
                  db: Session = Depends(get_db)):
    _member(request, viewer)
    s = _load(db, sid)
    form = await request.form()
    raw_parent = str(form.get('parent_id', '') or '')
    c = add_comment(db, viewer.user, s, str(form.get('body', '')), int(raw_parent) if raw_parent.isdigit() else None)
    raw_thread = str(form.get('thread', '') or '')
    return _after_comment(request, db, viewer, sid, f'c{c.id}' if c else 'comments',
                          int(raw_thread) if raw_thread.isdigit() else 0)


@router.post('/s/{sid}/comments/{cid}/delete', dependencies=[Depends(require_csrf)])
async def delete_comment(request: Request, sid: int, cid: int, viewer: Viewer = Depends(require_view),
                         db: Session = Depends(get_db)):
    _member(request, viewer)
    c = db.get(Comment, cid)
    if c is None or c.schematic_id != sid:
        raise HTTPException(404)
    if not can_delete_comment(viewer.user, c):
        raise HTTPException(403)
    parent = c.parent_id
    form = await request.form()
    raw_thread = str(form.get('thread', '') or '')
    remove_comment(db, c)
    return _after_comment(request, db, viewer, sid, f'c{parent}' if parent else 'comments',
                          int(raw_thread) if raw_thread.isdigit() else 0)


@router.get('/s/{sid}/download')
def download(sid: int, viewer: Viewer = Depends(require_view), db: Session = Depends(get_db)):
    s = _load(db, sid)
    path = storage.files_dir() / s.file_stored
    if not path.exists():
        raise HTTPException(404)
    # counted in the database itself: downloads at the same time all count
    db.execute(update(Schematic).where(Schematic.id == s.id).values(downloads=Schematic.downloads + 1))
    db.commit()
    return FileResponse(path, media_type='application/octet-stream', filename=s.file_name,
                        headers={'Cache-Control': 'private, no-store'})


@router.get('/s/{sid}/preview.krv')
def preview_data(request: Request, sid: int, viewer: Viewer = Depends(require_view), db: Session = Depends(get_db)):
    s = _load(db, sid)
    path = storage.preview_path(s.id)
    if not path.exists():
        # made by an older Kuramatic, or before the textures changed: build it again
        src = storage.files_dir() / s.file_stored
        if not s.has_preview or not src.exists():
            raise HTTPException(404)
        from ..schematic.analyze import analyze
        result = analyze(src.read_bytes(), s.file_name)
        if not result.preview:
            raise HTTPException(404)
        # a temporary name of its own: two visitors may be building it at the same time
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix='.tmp')
        with os.fdopen(fd, 'wb') as fh:
            fh.write(result.preview)
        os.replace(tmp, path)
        storage.safe_unlink(*storage.old_previews(s.id))
    # the link carries the format, the textures and the file: a browser may keep it for good,
    # and any change gives a new link (so no stale copy is ever shown)
    tag = f'{storage.preview_key()}-{(s.file_sha256 or "")[:8]}'
    cache = 'private, max-age=31536000, immutable' if request.query_params.get('v') == tag else 'private, no-cache'
    return Response(path.read_bytes(), media_type='application/octet-stream',
                    headers={'Content-Encoding': 'gzip', 'Cache-Control': cache, 'ETag': f'"{tag}"'})


@router.get('/photos/{name}')
def photo(name: str, viewer: Viewer = Depends(require_view)):
    stem = name.removesuffix('.webp')
    stored, thumb = (stem[:-6], True) if stem.endswith('-thumb') else (stem, False)
    if not storage.TOKEN_RE.match(stored):
        raise HTTPException(404)
    full_path, thumb_path = storage.photo_paths(stored)
    path = thumb_path if thumb else full_path
    if not path.exists():
        raise HTTPException(404)
    return FileResponse(path, media_type='image/webp',
                        headers={'Cache-Control': 'private, max-age=31536000, immutable'})


# ---------------------------------------------------------------- upload & edit

def _form_page(request: Request, db: Session, s: Schematic | None, fields: Fields | None = None,
               errors: dict | None = None, token: str = '', pending: dict | None = None, status: int = 200):
    if fields is None:
        fields = Fields()
        if s is not None:
            fields = Fields(name=s.name, description=s.description, author=s.author,
                            source_url=s.source_url, video_url=s.video_url,
                            version_min=s.version_min or '', version_max=s.version_max or '',
                            tags=[t.name for t in s.tags])
    settings = get_settings()
    return render(request, 'form.html', status=status, s=s, f=fields, errors=errors or {},
                  token=token, pending=pending, all_tags=all_tags(db),
                  versions=versions.known_versions(), max_upload_mb=settings.max_upload_mb,
                  max_photos=settings.max_photos, max_photo_mb=settings.max_photo_mb)


@router.get('/upload')
def upload_form(request: Request, viewer: Viewer = Depends(require_upload), db: Session = Depends(get_db)):
    return _form_page(request, db, None)


async def _read_form(request: Request):
    settings = get_settings()
    form = await request.form(max_files=settings.max_photos + 4, max_fields=100)
    f = Fields(
        name=str(form.get('name', '')), description=str(form.get('description', '')),
        author=str(form.get('author', '')), source_url=str(form.get('source_url', '')),
        video_url=str(form.get('video_url', '')), version_min=str(form.get('version_min', '')),
        version_max=str(form.get('version_max', '')),
        tags=clean_list(str(form.get('tags', ''))),
    )
    photos = []
    for up in form.getlist('photos'):
        if hasattr(up, 'read') and getattr(up, 'filename', ''):
            data = await up.read(settings.max_photo_mb * 1024 * 1024 + 1)
            # files that are not a readable image do not count as a photo (one is required)
            if data and len(data) <= settings.max_photo_mb * 1024 * 1024 and images.readable(data):
                photos.append(data)
    capture = form.get('capture')               # PNG of the 3D view, made in the browser
    if hasattr(capture, 'read') and len(photos) < settings.max_photos:
        data = await capture.read(settings.max_photo_mb * 1024 * 1024 + 1)
        if data:
            photos.append(data)
    return form, f, photos[:settings.max_photos]


async def _token_from_form(request: Request, form, viewer: Viewer) -> tuple[str, dict | None, dict | None]:
    """The pending upload for this form: an analysed token, or a plain file field (no JS)."""
    token = str(form.get('token', '') or '')
    if token:
        meta = storage.read_pending(token)
        if meta and upload_owner_ok(meta, viewer):
            return token, meta, None
        token = ''
    up = form.get('file')
    if hasattr(up, 'read') and getattr(up, 'filename', ''):
        result = await analyze_upload(up, viewer)
        if 'error' in result:
            return '', None, result
        return result['token'], storage.read_pending(result['token']), None
    return '', None, None


@router.post('/upload', dependencies=[Depends(require_csrf)])
async def upload_submit(request: Request, viewer: Viewer = Depends(require_upload),
                        db: Session = Depends(get_db)):
    form, f, photos = await _read_form(request)
    token, meta, file_error = await _token_from_form(request, form, viewer)
    errors = f.validate()
    if file_error:
        errors['file'], errors['file_detail'] = file_error['error'], file_error.get('detail', '')
    elif not token:
        errors['file'] = 'error.file_required'
    d = storage.pending_dir(token) if token else None
    thumb = d / 'thumbnail.png' if d else None
    if not photos and thumb is not None and thumb.exists() and form.get('use_thumbnail'):
        photos = [thumb.read_bytes()]
    if not photos:
        errors['photos'] = 'error.photo_required'
    if errors:
        return _form_page(request, db, None, f, errors, token, meta, status=422)
    s = Schematic(owner_id=viewer.user.id if viewer.user else None)
    try:
        attach_file(s, token)
    except FileNotFoundError:                   # the same form sent twice: the first one took the file
        return _form_page(request, db, None, f, {'file': 'error.file_required'}, '', None, status=422)
    apply_fields(db, s, f)
    db.add(s)
    db.flush()
    place_preview(s, token)
    added = await run_in_threadpool(add_photos, db, s, photos)
    db.flush()
    order_photos(s, added, str(form.get('photo_order', '')))
    db.commit()
    storage.remove_pending(token)
    return RedirectResponse(f'/s/{s.id}-{s.slug}', 303)


@router.get('/s/{sid}/edit')
def edit_form(request: Request, sid: int, viewer: Viewer = Depends(require_upload),
              db: Session = Depends(get_db)):
    s = _load(db, sid)
    if not viewer.can_edit(s):
        raise HTTPException(403)
    return _form_page(request, db, s)


@router.post('/s/{sid}/edit', dependencies=[Depends(require_csrf)])
async def edit_submit(request: Request, sid: int, viewer: Viewer = Depends(require_upload),
                      db: Session = Depends(get_db)):
    s = _load(db, sid)
    if not viewer.can_edit(s):
        raise HTTPException(403)
    form, f, photos = await _read_form(request)
    token, meta, file_error = await _token_from_form(request, form, viewer)
    errors = f.validate()
    if file_error:
        errors['file'], errors['file_detail'] = file_error['error'], file_error.get('detail', '')
    delete_ids = {int(x) for x in form.getlist('photo_delete') if str(x).isdigit()}
    if not photos and all(p.id in delete_ids for p in s.photos):
        errors['photos'] = 'error.photo_required'
    if errors:
        return _form_page(request, db, s, f, errors, token, meta, status=422)
    # photos: drop the ticked ones, add the new ones, then follow the order the user chose
    gone = []                                   # files are removed only once the change is saved
    for p in list(s.photos):
        if p.id in delete_ids:
            gone.append(p.stored)
            s.photos.remove(p)
    old_file = None
    if token:
        try:
            old_file = attach_file(s, token)
        except FileNotFoundError:               # the same form sent twice
            db.rollback()
            return RedirectResponse(f'/s/{s.id}-{s.slug}', 303)
        place_preview(s, token)
    apply_fields(db, s, f)
    added = await run_in_threadpool(add_photos, db, s, photos[:max(0, get_settings().max_photos - len(s.photos))])
    db.flush()
    order_photos(s, added, str(form.get('photo_order', '')))
    db.commit()
    for stored in gone:
        images.delete_photo(stored)
    if old_file:
        storage.safe_unlink(storage.files_dir() / old_file)
    if token:
        storage.remove_pending(token)
    prune_unused(db)
    return RedirectResponse(f'/s/{s.id}-{s.slug}', 303)


@router.post('/s/{sid}/delete', dependencies=[Depends(require_csrf)])
def delete(sid: int, viewer: Viewer = Depends(require_upload), db: Session = Depends(get_db)):
    s = _load(db, sid)
    if not viewer.can_edit(s):
        raise HTTPException(403)
    delete_schematic(db, s)
    prune_unused(db)
    return RedirectResponse('/?deleted=1', 303)


@router.get('/lang/{code}')
def set_language(request: Request, code: str, next: str = '/'):
    from ..auth import safe_next
    from ..i18n import _match
    found = _match(code)
    if found:
        request.session['lang'] = found
    return RedirectResponse(safe_next(next), 303)


def photo_url(p: Photo, thumb: bool = False) -> str:
    return f"/photos/{p.stored}{'-thumb' if thumb else ''}.webp"


def quote_path(s: str) -> str:
    return quote(s)
