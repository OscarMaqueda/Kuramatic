"""HTML pages: browse, view, upload, edit, delete, downloads and media."""
from __future__ import annotations

import math
import os
import tempfile
import zipfile
from typing import BinaryIO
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
from ..models import Comment, Photo, Schematic, StoredFile
from ..services import (FORMATS, MAX_FILES, PAGE_SIZE, SORTS, TAG_MAX, Fields, Query, add_photos, all_tags, apply_fields, order_photos,
                        COMMENT_MAX, COMMENT_MAX_DEPTH, add_comment, can_delete_comment, can_rate, clean_list, clean_tag_filters, comment_tree,
                        delete_comment as remove_comment, delete_schematic, favorites, prune_unused, rate,
                        same_file, search, set_favorite, set_files, tag_bars, tag_inside, user_rating)
from ..templating import render
from .transfer import zip_response
from .uploads import analyze_upload, upload_owner_ok

router = APIRouter()


def _load(db: Session, sid: int) -> Schematic:
    s = db.get(Schematic, sid, options=[selectinload(Schematic.photos), selectinload(Schematic.tags),
                                         selectinload(Schematic.owner), selectinload(Schematic.extra_files),
                                         selectinload(Schematic.comments).selectinload(Comment.user)])
    if s is None:
        raise HTTPException(404)
    return s


def _file(s: Schematic, key: str) -> StoredFile:
    """The file a link asks for (?file=...); without it, the main one."""
    f = next((f for f in s.files if not key or f.file_key == key), None)
    if f is None:
        raise HTTPException(404)
    return f


@router.get('/')
def browse(request: Request, q: str = '', tag: list[str] = Param(default=[]), version: str = '', format: str = '',
           fav: str = '', sort: str = 'new', page: int = 1,
           viewer: Viewer = Depends(require_view), db: Session = Depends(get_db)):
    query = Query(q=q.strip()[:100], tags=clean_tag_filters(tag), version=version.strip()[:16],
                  format=format if format in FORMATS else '',
                  favorites_of=viewer.user.id if fav and viewer.user else 0,
                  sort=sort if sort in SORTS else 'new',
                  page=max(1, min(page, 10_000)))
    rows, total = search(db, query)
    pages = max(1, math.ceil(total / PAGE_SIZE))
    if query.page > pages:                      # the last page is gone: its schematics changed or were deleted
        query.page = pages
        rows, total = search(db, query)
    # the search as (key, value) pairs: `tag` can appear several times
    params = [(k, v) for k, v in (('q', query.q), *(('tag', t) for t in query.tags), ('version', query.version),
                                  ('format', query.format), ('fav', '1' if query.favorites_of else ''),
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

    filtered = any(k in ('q', 'tag', 'version', 'format', 'fav') for k, _ in params)
    pills = ([('q', '“' + query.q + '”', drop_url('q'))] if query.q else []) \
        + [('tag', '#' + t, drop_url('tag', t)) for t in query.tags] \
        + ([('version', query.version, drop_url('version'))] if query.version else []) \
        + ([('format', '.' + query.format, drop_url('format'))] if query.format else []) \
        + ([('fav', '', drop_url('fav'))] if query.favorites_of else [])
    fav_url = drop_url('fav') if query.favorites_of else url(params + [('fav', '1')])
    # the tag that can be renamed, and how long its new name can be: the tags inside it have to fit too
    tags = all_tags(db) if viewer.is_admin else []
    rename = query.tags[0] if len(query.tags) == 1 and any(tag_inside(t, query.tags[0]) for t in tags) else ''
    rename_max = TAG_MAX - max((len(t) - len(rename) for t in tags if tag_inside(t, rename)), default=0)
    export_url = '/export' + url([(k, v) for k, v in params if k != 'sort'])[1:]
    return render(request, 'browse.html', export_url=export_url, rows=rows, total=total, query=query, pages=pages,
                  params=params, page_url=page_url, tag_url=tag_url, tag_on=tag_on, pills=pills, tagless_url=drop_url('tag'),
                  fav_url=fav_url, favorites=favorites(db, viewer.user),
                  tag_bars=tag_bars(db, query.tags), all_tags=tags, rename=rename, rename_max=rename_max,
                  versions=versions.known_versions(), filtered=filtered)


@router.get('/s/{sid:int}')
@router.get('/s/{sid:int}-{slug}')
def detail(request: Request, sid: int, slug: str = '', file: str = '', reply: int = 0, thread: int = 0,
           viewer: Viewer = Depends(require_view), db: Session = Depends(get_db)):
    s = _load(db, sid)
    if slug != s.slug:
        return RedirectResponse(f'/s/{s.id}-{s.slug}' + (f'?{urlencode({"file": file})}' if file else ''), 301)
    f = _file(s, file)
    # the schematic works from the version of its oldest variant on; the others may need a newer one
    newer = s.extra_files and (versions.key(f.detected_version) or 0) > (s.version_min_key or 0)
    return render(request, 'detail.html', s=s, file=f, a=f.analysis, can_edit=viewer.can_edit(s),
                  version_min=f.detected_version if newer else s.version_min,
                  comments_on=viewer.auth, can_rate=can_rate(viewer.user, s), favorites=favorites(db, viewer.user),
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


@router.post('/s/{sid}/favorite', dependencies=[Depends(require_csrf)])
async def favorite(request: Request, sid: int, viewer: Viewer = Depends(require_view), db: Session = Depends(get_db)):
    _member(request, viewer)
    s = _load(db, sid)
    on = (await request.form()).get('on') == '1'
    set_favorite(db, viewer.user, s, on)
    if 'application/json' in request.headers.get('accept', ''):
        return {'on': on}
    return RedirectResponse(f'/s/{s.id}-{s.slug}', 303)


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
def download(sid: int, file: str = '', viewer: Viewer = Depends(require_view), db: Session = Depends(get_db)):
    s = _load(db, sid)
    f = _file(s, file)
    path = storage.files_dir() / f.file_stored
    if not path.exists():
        raise HTTPException(404)
    _count_download(db, s)
    return FileResponse(path, media_type='application/octet-stream', filename=f.file_name,
                        headers={'Cache-Control': 'private, no-store'})


@router.get('/s/{sid}/files.zip')
def download_all(sid: int, viewer: Viewer = Depends(require_view), db: Session = Depends(get_db)):
    """All the files of a schematic; the ones with the same name are told apart by their number in the list."""
    s = _load(db, sid)
    names = [f.file_name.lower() for f in s.files]
    entries = [(storage.files_dir() / f.file_stored, f.file_name if names.count(f.file_name.lower()) == 1 else f'{n}-{f.file_name}')
               for n, f in enumerate(s.files, 1)]
    if not all(path.exists() for path, _ in entries):
        raise HTTPException(404)

    def write(out: BinaryIO) -> None:
        with zipfile.ZipFile(out, 'w') as z:    # not deflated: schematics are already compressed
            for path, name in entries:
                z.write(path, name)
    _count_download(db, s)
    return zip_response(s.slug, write)


def _count_download(db: Session, s: Schematic) -> None:
    # counted in the database itself: downloads at the same time all count
    db.execute(update(Schematic).where(Schematic.id == s.id).values(downloads=Schematic.downloads + 1))
    db.commit()


@router.get('/s/{sid}/preview.krv')
def preview_data(request: Request, sid: int, file: str = '', viewer: Viewer = Depends(require_view),
                 db: Session = Depends(get_db)):
    f = _file(_load(db, sid), file)
    path = storage.preview_path(f.file_stored)
    if not path.exists():
        # made by an older Kuramatic, or before the textures changed: build it again
        src = storage.files_dir() / f.file_stored
        if not f.has_preview or not src.exists():
            raise HTTPException(404)
        from ..schematic.analyze import analyze
        result = analyze(src.read_bytes(), f.file_name)
        if not result.preview:
            raise HTTPException(404)
        # a temporary name of its own: two visitors may be building it at the same time
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix='.tmp')
        with os.fdopen(fd, 'wb') as fh:
            fh.write(result.preview)
        os.replace(tmp, path)
        storage.safe_unlink(*storage.old_previews(f.file_stored))
    # the link carries the format, the textures and the file: a browser may keep it for good,
    # and any change gives a new link (so no stale copy is ever shown)
    tag = f'{storage.preview_key()}-{f.file_key}'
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
               errors: dict | None = None, rows: list[dict] | None = None, status: int = 200):
    if fields is None:
        fields = Fields()
        if s is not None:
            fields = Fields(name=s.name, description=s.description, author=s.author,
                            source_url=s.source_url, video_url=s.video_url,
                            version_min=s.version_min or '', version_max=s.version_max or '',
                            tags=[t.name for t in s.tags])
    settings = get_settings()
    if rows is None:
        rows = [_saved_row(x) for x in s.files] if s else []
    return render(request, 'form.html', status=status, s=s, f=fields, errors=errors or {},
                  rows=rows, max_files=MAX_FILES, all_tags=all_tags(db),
                  versions=versions.known_versions(), max_upload_mb=settings.max_upload_mb,
                  max_photos=settings.max_photos, max_photo_mb=settings.max_photo_mb)


@router.get('/upload')
def upload_form(request: Request, viewer: Viewer = Depends(require_upload), db: Session = Depends(get_db)):
    return _form_page(request, db, None)


async def _read_form(request: Request):
    settings = get_settings()
    form = await request.form(max_files=settings.max_photos + MAX_FILES + 4, max_fields=300)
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


def _saved_row(f: StoredFile) -> dict:
    return {'key': f'e:{f.file_stored}', 'label': f.file_label, 'name': f.file_name,
            'size': [f.size_x, f.size_y, f.size_z], 'version': f.detected_version, 'thumbnail': False, 'removed': False}


def _pending_row(db: Session, token: str, meta: dict) -> dict:
    info = meta['info']
    return {'key': token, 'label': '', 'name': meta['filename'], 'size': info['size'],
            'version': (info.get('filename_version') or [None])[0] or (info.get('min_version') or {}).get('version'),
            'thumbnail': bool(meta.get('thumbnail')), 'removed': False, 'duplicate': same_file(db, info['sha256'])}


async def _files_from_form(db: Session, form, viewer: Viewer, s: Schematic | None) -> tuple[list[dict], dict]:
    """The rows of the file list, in the order of the form, and the errors in them. Each row sends its key
    (`token`: 'e:<stored>' for a saved file, or the token of an analysed upload), its `file_label` and,
    to take it out, a `file_delete`. A plain `file` field (no JavaScript) adds more."""
    saved = {row['key']: row for row in map(_saved_row, s.files)} if s else {}
    labels, removed = form.getlist('file_label'), form.getlist('file_delete')
    rows: dict[str, dict] = {}
    errors = {}
    for i, key in enumerate(str(k) for k in form.getlist('token')):
        row = saved.get(key)
        if row is None and key and not key.startswith('e:'):
            meta = storage.read_pending(key)
            if meta and upload_owner_ok(meta, viewer):
                row = _pending_row(db, key, meta)
            else:                               # gone after 24 h, or the same form sent twice
                errors['file'] = 'error.file_required'
        if row:
            rows[key] = row | {'label': str(labels[i]).strip()[:60] if i < len(labels) else '',
                               'removed': key in removed}
    # a saved file is only taken out when it is ticked, never because the form did not know about it
    rows |= {key: row for key, row in saved.items() if key not in rows}
    for up in form.getlist('file'):
        if hasattr(up, 'read') and getattr(up, 'filename', ''):
            result = await analyze_upload(up, viewer)
            if 'error' in result:
                errors |= {'file': result['error'], 'file_detail': result.get('detail', '')}
            else:
                rows[result['token']] = _pending_row(db, result['token'], storage.read_pending(result['token']))
    kept = [r for r in rows.values() if not r['removed']]
    if not kept:
        errors.setdefault('file', 'error.file_required')
    elif len(kept) > MAX_FILES:
        errors['file'] = 'form.max_files'
    return list(rows.values()), errors


def _wanted(rows: list[dict]) -> list[tuple[str, str]]:
    return [(r['key'], r['label']) for r in rows if not r['removed']]


@router.post('/upload', dependencies=[Depends(require_csrf)])
async def upload_submit(request: Request, viewer: Viewer = Depends(require_upload),
                        db: Session = Depends(get_db)):
    form, f, photos = await _read_form(request)
    rows, file_errors = await _files_from_form(db, form, viewer, None)
    errors = f.validate() | file_errors
    thumbs = [storage.tmp_dir() / r['key'] / 'thumbnail.png' for r in rows if r['thumbnail'] and not r['removed']]
    if not photos and thumbs and form.get('use_thumbnail'):
        photos = [thumbs[0].read_bytes()]
    if not photos:
        errors['photos'] = 'error.photo_required'
    if errors:
        return _form_page(request, db, None, f, errors, rows, status=422)
    s = Schematic(owner_id=viewer.user.id if viewer.user else None)
    try:
        set_files(s, _wanted(rows))
    except FileNotFoundError:                   # the same form sent twice: the first one took the files
        return _form_page(request, db, None, f, {'file': 'error.file_required'}, [], status=422)
    apply_fields(db, s, f)
    db.add(s)
    db.flush()
    added = await run_in_threadpool(add_photos, db, s, photos)
    db.flush()
    order_photos(s, added, str(form.get('photo_order', '')))
    db.commit()
    for r in rows:
        storage.remove_pending(r['key'])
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
    rows, file_errors = await _files_from_form(db, form, viewer, s)
    errors = f.validate() | file_errors
    delete_ids = {int(x) for x in form.getlist('photo_delete') if str(x).isdigit()}
    if not photos and all(p.id in delete_ids for p in s.photos):
        errors['photos'] = 'error.photo_required'
    if errors:
        return _form_page(request, db, s, f, errors, rows, status=422)
    # photos: drop the ticked ones, add the new ones, then follow the order the user chose
    gone = []                                   # files are removed only once the change is saved
    for p in list(s.photos):
        if p.id in delete_ids:
            gone.append(p.stored)
            s.photos.remove(p)
    try:
        old_files = set_files(s, _wanted(rows))
    except FileNotFoundError:                   # the same form sent twice
        db.rollback()
        return RedirectResponse(f'/s/{s.id}-{s.slug}', 303)
    apply_fields(db, s, f)
    added = await run_in_threadpool(add_photos, db, s, photos[:max(0, get_settings().max_photos - len(s.photos))])
    db.flush()
    order_photos(s, added, str(form.get('photo_order', '')))
    db.commit()
    for stored in gone:
        images.delete_photo(stored)
    for stored in old_files:
        storage.delete_file(stored)
    for r in rows:
        storage.remove_pending(r['key'])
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
