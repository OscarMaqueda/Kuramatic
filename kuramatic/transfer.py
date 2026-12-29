"""Export and import whole entries: a .zip with posts.json plus each schematic file and its photos.

    posts.json                      {"version": 1, "posts": [{...}, ...]}
    <id>-<slug>/<file name>         the schematic, as it was uploaded
    <id>-<slug>/2/<file name> ...   its other files, if it has several
    <id>-<slug>/photos/1.webp ...   its photos in order (the first one is the cover)

What a file says about itself (size, blocks, materials, 3D view) is worked out again when importing, so
in posts.json only `name` and `file` are needed (or `files`, a list of {`file`, `label`}, the main one first): a
hand-written one works too.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import select, update
from sqlalchemy.orm import Session, load_only, selectinload

from . import images, storage, versions
from .config import get_settings
from .db import get_db
from .models import Comment, Photo, Rating, Schematic, SchematicFile, User, utcnow
from .schematic.analyze import NotVanilla, SchematicError, analyze
from .services import (COMMENT_MAX, Fields, apply_fields, clean_list, prune_unused, refresh_rating, set_files,
                       stage_upload, summary_json)

log = logging.getLogger('kuramatic')
VERSION = 1
INDEX = 'posts.json'
MAX_INDEX = 64 * 1024 * 1024
TEXTS = ('name', 'description', 'author', 'source_url', 'video_url', 'version_min', 'version_max')
LOAD = (selectinload(Schematic.photos), selectinload(Schematic.extra_files), selectinload(Schematic.tags), selectinload(Schematic.owner),
        selectinload(Schematic.comments).selectinload(Comment.user))


# ---------------------------------------------------------------- export

def export_posts(db: Session, posts: list[Schematic], out: BinaryIO) -> None:
    index = []
    # stored, not deflated: schematics and WebP photos are already compressed
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_STORED) as z:
        for s in posts:
            folder = f'{s.id}-{s.slug}'
            entry = summary_json(s) | {'photos': [], 'files': []}
            for n, f in enumerate(s.files, 1):
                # a folder each: two of them may have the same name
                name = f'{folder}/{n}/{f.file_name}' if n > 1 else f'{folder}/{f.file_name}'
                source = storage.files_dir() / f.file_stored
                if source.exists():
                    z.write(source, name)
                entry['files'].append({'file': name if source.exists() else None, 'label': f.file_label})
            entry['file'] = entry['files'][0]['file']      # also on its own, for versions that read one file per post
            for n, p in enumerate(s.photos, 1):
                full = storage.photo_paths(p.stored)[0]
                if full.exists():
                    entry['photos'].append(f'{folder}/photos/{n}.webp')
                    z.write(full, entry['photos'][-1])
            entry['ratings'] = [{'user': name, 'stars': stars} for name, stars in db.execute(
                select(User.username, Rating.stars).join(Rating, Rating.user_id == User.id)
                .where(Rating.schematic_id == s.id).order_by(User.username))]
            # by id: a comment always comes after the one it answers
            entry['comments'] = [{'id': c.id, 'parent': c.parent_id, 'user': c.user.username if c.user else None,
                                  'created_at': c.created_at.isoformat() + 'Z', 'deleted': c.deleted, 'body': c.body}
                                 for c in sorted(s.comments, key=lambda c: c.id)]
            index.append(entry)
        z.writestr(INDEX, json.dumps({'version': VERSION, 'posts': index}, ensure_ascii=False, indent=2),
                   zipfile.ZIP_DEFLATED)


# ---------------------------------------------------------------- import

class ImportProblem(ValueError):
    """`key` is a translation key; `detail` says which file, field or mod it is about."""

    def __init__(self, key: str, detail: str = ''):
        super().__init__(key)
        self.key, self.detail = key, detail


@dataclass
class Job:
    running: bool = False
    done: int = 0
    total: int = 0
    added: list[tuple[int, str]] = field(default_factory=list)            # id, name
    skipped: list[str] = field(default_factory=list)                      # already in the vault
    failed: list[tuple[str, str, str]] = field(default_factory=list)      # name, translation key, detail
    unknown_users: set[str] = field(default_factory=set)


job = Job()
_starting = threading.Lock()


def _read(z: zipfile.ZipFile, name: str, limit: int) -> bytes:
    try:
        with z.open(name) as fh:
            data = fh.read(limit + 1)             # what it really unpacks to, whatever its header says
    except KeyError:
        raise ImportProblem('transfer.error_missing', name) from None
    if len(data) > limit:
        raise ImportProblem('error.too_big', name)
    return data


def _open_index(path: Path) -> tuple[str, list[dict]]:
    """The folder posts.json is in (the .zip may have been unpacked, edited and packed again) and its posts."""
    try:
        with zipfile.ZipFile(path) as z:
            index = min((n for n in z.namelist() if n.rsplit('/', 1)[-1] == INDEX), key=len)
            data = json.loads(_read(z, index, MAX_INDEX))
        posts = data['posts']
        if data.get('version', VERSION) != VERSION or not isinstance(posts, list) or not posts \
                or not all(isinstance(p, dict) for p in posts):
            raise ValueError(INDEX)
    except Exception as e:                        # not a .zip, damaged, encrypted, not ours...
        raise ImportProblem('transfer.error_not_export') from e
    return index[:-len(INDEX)], posts


def start_import(path: Path, importer_id: int | None) -> None:
    """Check the .zip and import it in the background (see `job`). Takes over `path`: deleted when done."""
    global job
    try:
        base, posts = _open_index(path)
        with _starting:
            if job.running:
                raise ImportProblem('transfer.error_running')
            job = Job(running=True, total=len(posts))
    except ImportProblem:
        path.unlink(missing_ok=True)
        raise
    threading.Thread(target=_run, args=(job, path, base, posts, importer_id), name='kuramatic-import',
                     daemon=True).start()


def _run(job: Job, path: Path, base: str, posts: list[dict], importer_id: int | None) -> None:
    try:
        with zipfile.ZipFile(path) as z, next(get_db()) as db:
            users = {name.lower(): uid for name, uid in db.execute(select(User.username, User.id))}
            # only what was there before: two equal posts in the same .zip are both kept
            known = {(s.name, *(f.file_sha256 for f in s.files)) for s in db.scalars(select(Schematic).options(
                load_only(Schematic.name, Schematic.file_sha256),
                selectinload(Schematic.extra_files).load_only(SchematicFile.position, SchematicFile.file_sha256)))}
            for p in posts:
                name = str(p.get('name') or p.get('file') or '?')[:120]
                try:
                    s = _import_post(db, z, base, p, users, known, importer_id, job.unknown_users)
                    if s is None:
                        job.skipped.append(name)
                    else:
                        job.added.append((s.id, s.name))
                except ImportProblem as e:
                    job.failed.append((name, e.key, e.detail))
                except Exception:                 # one bad post never stops the others
                    log.exception('import failed for %s', name)
                    job.failed.append((name, 'transfer.error_post', ''))
                db.rollback()                     # nothing left over from a post that failed
                db.expunge_all()
                job.done += 1
            prune_unused(db)
    except Exception:
        log.exception('import stopped')
        job.failed.append((path.name, 'transfer.error_post', ''))
    finally:
        path.unlink(missing_ok=True)
        job.running = False


def _date(raw: object) -> datetime:
    if not raw:
        return utcnow()
    d = datetime.fromisoformat(str(raw))
    return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d


def _import_post(db: Session, z: zipfile.ZipFile, base: str, p: dict, users: dict[str, int],
                 known: set[tuple[str, ...]], importer_id: int | None, unknown: set[str]) -> Schematic | None:
    """Add one post, or None if the vault already has it (same name and same files)."""
    settings = get_settings()

    def account(name: object) -> int | None:
        uid = users.get(str(name).lower()) if name else None
        if name and uid is None:
            unknown.add(str(name)[:40])
        return uid

    files = p.get('files') or [{'file': p.get('file'), 'file_name': p.get('file_name')}]
    if not all(x.get('file') for x in files):
        raise ImportProblem('error.file_required')
    blobs = [_read(z, base + str(x['file']), settings.max_upload_mb * 1024 * 1024) for x in files]
    if (str(p.get('name') or '').strip()[:120], *(hashlib.sha256(data).hexdigest() for data in blobs)) in known:
        return None
    names = [str(x.get('file_name') or x['file']).replace('\\', '/').split('/')[-1][:200] for x in files]
    try:
        results = [analyze(data, name) for data, name in zip(blobs, names)]
    except NotVanilla as e:
        raise ImportProblem('transfer.error_mods', ', '.join(e.namespaces)) from e
    except SchematicError as e:
        raise ImportProblem('error.bad_schematic', str(e)) from e

    f = Fields(**{k: str(p.get(k) or '') for k in TEXTS}, tags=clean_list([str(t) for t in p.get('tags') or []]))
    needed = [v for r in results if (v := (r.info['min_version'] or {}).get('version'))]
    f.version_min = f.version_min or min(needed, key=versions.key, default='')
    for name, key in f.validate().items():
        raise ImportProblem(key, name)

    s = Schematic(owner_id=account(p.get('uploaded_by')) or importer_id, downloads=max(0, int(p.get('downloads') or 0)),
                  created_at=_date(p.get('created_at')))
    updated_at = _date(p.get('updated_at') or p.get('created_at'))
    photos: list[str] = []
    tokens: list[str] = []
    try:
        for i, name in enumerate(p.get('photos') or []):
            raw = _read(z, base + str(name), settings.max_photo_mb * 1024 * 1024)
            try:
                stored, w, h = images.save_photo(raw, keep_webp=True)
            except images.PhotoError:
                raise ImportProblem('transfer.error_photo', str(name)) from None
            photos.append(stored)
            s.photos.append(Photo(stored=stored, width=w, height=h, position=i))
        for data, name, result in zip(blobs, names, results):
            tokens.append(stage_upload(data, name, result, importer_id))
        set_files(s, [(token, str(x.get('label') or '')) for token, x in zip(tokens, files)])
        apply_fields(db, s, f)
        db.add(s)
        db.flush()

        stars = {}
        for r in p.get('ratings') or []:
            uid = account(r['user'])
            if uid is not None and uid != s.owner_id:          # nobody rates their own
                stars[uid] = int(r['stars'])
        db.add_all(Rating(schematic_id=s.id, user_id=uid, stars=n) for uid, n in stars.items())
        ids: dict = {}
        for c in p.get('comments') or []:
            parent = c.get('parent')
            row = Comment(schematic_id=s.id, user_id=account(c.get('user')), body=str(c.get('body') or '')[:COMMENT_MAX],
                          deleted=bool(c.get('deleted')), created_at=_date(c.get('created_at')),
                          parent_id=ids.get(parent) if parent is not None else None)
            db.add(row)
            db.flush()
            ids[c.get('id')] = row.id
        db.flush()
        refresh_rating(db, s)
        db.flush()
        # last and by hand: every other change to the row sets it to now
        db.execute(update(Schematic).where(Schematic.id == s.id).values(updated_at=updated_at))
        db.commit()
    except Exception:
        for stored in photos:
            images.delete_photo(stored)
        for x in s.files:
            if x.file_stored:
                storage.delete_file(x.file_stored)
        raise
    finally:
        for token in tokens:
            storage.remove_pending(token)
    return s
