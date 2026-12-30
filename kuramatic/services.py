"""Use cases shared by the HTML pages and the JSON API."""
from __future__ import annotations

import json
import re
import shutil
import unicodedata
from dataclasses import dataclass, field
from urllib.parse import urlparse

from sqlalchemy import Select, and_, delete, func, insert, or_, select, update
from sqlalchemy.orm import Session, selectinload

from . import images, models, storage, versions
from .models import (FILE_COLUMNS, Comment, Favorite, Photo, Rating, Schematic, SchematicFile, StoredFile, Tag, User,
                     schematic_tags)
from .schematic.analyze import Analysis

PAGE_SIZE = 24
SORTS = {
    'new': (Schematic.created_at.desc(),),
    'old': (Schematic.created_at.asc(),),
    'name': (func.lower(Schematic.name).asc(),),
    'name_desc': (func.lower(Schematic.name).desc(),),
    'downloads': (Schematic.downloads.desc(), Schematic.created_at.desc()),
    'blocks': (Schematic.block_count.desc(),),
    'small': (Schematic.block_count.asc(),),
    'updated': (Schematic.updated_at.desc(),),
    'rating': (Schematic.rating_avg.desc().nulls_last(), Schematic.rating_count.desc(), Schematic.created_at.desc()),
}
COMMENT_MAX = 2000
TAG_MAX = 40                # each tag of a chain: 'farm/bone/…' can be as long as you like
TAG_LEVELS = 100            # nobody gets there: it keeps a made-up tag from taking all the memory
MAX_FILES = 20              # files in one schematic
FORMATS = ('litematic', 'schem', 'schematic', 'nbt')


def fold(text: str) -> str:
    """Lowercase without accents: 'Decoración' -> 'decoracion'."""
    nfkd = unicodedata.normalize('NFKD', text or '')
    return ''.join(c for c in nfkd if not unicodedata.combining(c)).lower()


def slugify(text: str) -> str:
    s = re.sub(r'[^a-z0-9]+', '-', fold(text)).strip('-')
    return s[:120] or 'schematic'


def clean_list(raw: str | list[str] | None, max_items: int = 20) -> list[str]:
    """'farm, Redstone,farm , farm / bone' -> ['farm', 'Redstone', 'farm/bone'] (deduplicated case-insensitively)."""
    if raw is None:
        return []
    parts = raw if isinstance(raw, list) else re.split(r'[,\n]', raw)
    out, seen = [], set()
    for p in parts:
        p = re.sub(r'\s+', ' ', str(p)).strip().lstrip('#')
        p = '/'.join([x.strip()[:TAG_MAX].rstrip() for x in p.split('/') if x.strip()][:TAG_LEVELS])
        if p and fold(p) not in seen:
            seen.add(fold(p))
            out.append(p)
    return out[:max_items]


def valid_url(url: str) -> bool:
    try:
        u = urlparse(url)
    except ValueError:
        return False
    return u.scheme in ('http', 'https') and bool(u.netloc)


@dataclass
class Fields:
    name: str = ''
    description: str = ''
    author: str = ''
    source_url: str = ''
    video_url: str = ''
    version_min: str = ''
    version_max: str = ''
    tags: list[str] = field(default_factory=list)

    def validate(self) -> dict[str, str]:
        """Field -> translation key of the problem."""
        errors = {}
        self.name = self.name.strip()[:120]
        self.author = self.author.strip()[:120]
        self.description = self.description.strip()[:20000]
        self.source_url = self.source_url.strip()[:500]
        self.video_url = self.video_url.strip()[:500]
        if not self.name:
            errors['name'] = 'error.required'
        for f in ('source_url', 'video_url'):
            if getattr(self, f) and not valid_url(getattr(self, f)):
                errors[f] = 'error.url'
        vmin = versions.normalize(self.version_min) if self.version_min.strip() else None
        vmax = versions.normalize(self.version_max) if self.version_max.strip() else None
        if not self.version_min.strip():
            errors['version_min'] = 'error.required'
        elif not vmin:
            errors['version_min'] = 'error.version'
        if self.version_max.strip() and not vmax:
            errors['version_max'] = 'error.version'
        if vmin and vmax and versions.key(vmin) > versions.key(vmax):
            errors['version_max'] = 'error.version_order'
        self.version_min, self.version_max = vmin or '', vmax or ''
        return errors


def _upsert(db: Session, model, names: list[str]):
    out = []
    for n in names:
        obj = db.scalar(select(model).where(model.name == n))
        if obj is None:
            obj = model(name=n)
            db.add(obj)
            db.flush()
        out.append(obj)
    return out


def apply_fields(db: Session, s: Schematic, f: Fields) -> None:
    s.updated_at = models.utcnow()
    s.name, s.slug = f.name, slugify(f.name)
    s.description, s.author = f.description, f.author
    s.source_url, s.video_url = f.source_url, f.video_url
    s.version_min, s.version_max = f.version_min or None, f.version_max or None
    s.version_min_key, s.version_max_key = versions.key(f.version_min), versions.key(f.version_max)
    s.tags = _upsert(db, Tag, f.tags)
    index_text(s)


def index_text(s: Schematic) -> None:
    """What the search looks at. To be called whenever any of it changes."""
    s.search_text = fold(' '.join([s.name, s.author, s.description[:2000], *(t.name for t in s.tags),
                                   *(f'{x.file_label} {x.file_name}' for x in s.files)]))


def stage_upload(data: bytes, filename: str, result: Analysis, uid: int | None) -> str:
    """Keep an analysed file as a pending upload; returns its token (see attach_file)."""
    token, d = storage.new_pending()
    (d / 'schematic.bin').write_bytes(data)
    if result.preview:
        (d / 'preview.krv.gz').write_bytes(result.preview)
    if result.thumbnail_png:
        (d / 'thumbnail.png').write_bytes(result.thumbnail_png)
    meta = {'filename': filename, 'size': len(data), 'info': result.info, 'uid': uid,
            'thumbnail': result.thumbnail_png is not None}
    (d / 'meta.json').write_text(json.dumps(meta, separators=(',', ':')))
    return token


def same_file(db: Session, sha256: str) -> dict | None:
    """The schematic that already has this very file, if any: {'name', 'url'}."""
    s = db.scalar(select(Schematic).where(or_(
        Schematic.file_sha256 == sha256, Schematic.extra_files.any(SchematicFile.file_sha256 == sha256))).limit(1))
    return {'name': s.name, 'url': f'/s/{s.id}-{s.slug}'} if s else None


def attach_file(f: StoredFile, token: str) -> None:
    """Move a pending upload (file + preview + analysis) onto a schematic or one of its other files."""
    meta = storage.read_pending(token)
    d = storage.pending_dir(token)
    if not meta or not d:
        raise FileNotFoundError(token)
    info = meta['info']
    stored = storage.new_id()
    shutil.move(str(d / 'schematic.bin'), storage.files_dir() / stored)
    f.file_stored = stored
    f.file_name = meta['filename']
    f.file_format = info['format']
    f.file_size = meta['size']
    f.file_sha256 = info['sha256']
    f.data_version = info.get('data_version')
    f.size_x, f.size_y, f.size_z = info['size']
    f.block_count = info['blocks']
    f.detected_version = (info.get('min_version') or {}).get('version')
    f.analysis_json = json.dumps(info, separators=(',', ':'))
    f.has_preview = (d / 'preview.krv.gz').exists()
    if f.has_preview:
        shutil.move(str(d / 'preview.krv.gz'), storage.preview_path(stored))


def set_files(s: Schematic, wanted: list[tuple[str, str]]) -> list[str]:
    """Leave a schematic with these files and no others, in this order (the first is the main one). Each
    is (source, label): 'e:<stored>' for one it already has, or the token of a pending upload. Returns the
    stored names it stops using, for the caller to delete once the change is saved."""
    have = {f'e:{f.file_stored}': {c: getattr(f, c) for c in FILE_COLUMNS} for f in s.files if f.file_stored}
    slots = [*s.files, *(SchematicFile() for _ in wanted)][:len(wanted)]
    for i, (f, (source, label)) in enumerate(zip(slots, wanted)):
        if source in have:
            for column, value in have[source].items():
                setattr(f, column, value)
        else:
            attach_file(f, source)
        f.file_label = label.strip()[:60]
        if i:
            f.position = i
    s.extra_files = slots[1:]
    used = {f.file_stored for f in slots}
    return [stored for stored in (key[2:] for key in have) if stored not in used]


def add_photos(db: Session, s: Schematic, blobs: list[bytes]) -> list[Photo | None]:
    """Store images after the current ones. Returns the new photos in the same order as
    `blobs`, with None for any that could not be read."""
    added: list[Photo | None] = []
    pos = max((p.position for p in s.photos), default=-1) + 1
    for data in blobs:
        try:
            stored, w, h = images.save_photo(data)
        except images.PhotoError:
            added.append(None)
            continue
        photo = Photo(stored=stored, width=w, height=h, position=pos)
        s.photos.append(photo)
        added.append(photo)
        pos += 1
    return added


def order_photos(s: Schematic, added: list[Photo | None], order: str) -> None:
    """Positions from the form's photo_order: 'e:<id>' is a photo already saved, 'n:<k>' the
    k-th new one (plain ids, from forms without JavaScript, count as saved ones). The first
    one is the cover; photos the order does not mention keep their place at the end."""
    saved = {p.id: p for p in s.photos if p.id is not None}
    ranked: list[Photo] = []
    for token in order.split(','):
        kind, _, value = token.strip().rpartition(':')
        if not value.isdigit():
            continue
        k = int(value)
        p = added[k] if kind == 'n' and k < len(added) else saved.get(k) if kind in ('', 'e') else None
        if p is not None and p in s.photos and p not in ranked:
            ranked.append(p)
    rest = [p for p in sorted(s.photos, key=lambda p: p.position) if p not in ranked]
    for i, p in enumerate(ranked + rest):
        p.position = i


def delete_schematic(db: Session, s: Schematic) -> None:
    photos = [p.stored for p in s.photos]
    files = [f.file_stored for f in s.files]
    db.delete(s)
    db.commit()                                 # the files go only once the entry is really gone
    for stored in photos:
        images.delete_photo(stored)
    for stored in files:
        storage.delete_file(stored)


# ---------------------------------------------------------------- browsing

MAX_TAG_FILTERS = 10


def clean_tag_filters(raw: list[str]) -> list[str]:
    """The tags asked for in a search: trimmed, without repeats (whatever the case), at most 10."""
    out: list[str] = []
    for t in raw:
        t = '/'.join(t.strip().split('/')[:TAG_LEVELS])
        if t and t.lower() not in {o.lower() for o in out}:
            out.append(t)
    return out[:MAX_TAG_FILTERS]


@dataclass
class Query:
    q: str = ''
    tags: list[str] = field(default_factory=list)       # all of them (each one narrows the results), with their sub-tags
    version: str = ''
    format: str = ''
    favorites_of: int = 0                               # only the favorites of this account
    sort: str = 'new'
    page: int = 1

    def statement(self) -> Select:
        stmt = select(Schematic)
        for term in fold(self.q).split()[:8]:
            stmt = stmt.where(Schematic.search_text.contains(term, autoescape=True))
        for tag in self.tags[:MAX_TAG_FILTERS]:
            stmt = stmt.where(Schematic.id.in_(
                select(schematic_tags.c.schematic_id).join(Tag)
                .where(or_(Tag.name == tag, Tag.name.startswith(tag + '/', autoescape=True)))))
        if self.format in FORMATS:
            stmt = stmt.where(or_(Schematic.file_format == self.format,
                                  Schematic.extra_files.any(SchematicFile.file_format == self.format)))
        if self.favorites_of:
            stmt = stmt.where(Schematic.id.in_(select(Favorite.schematic_id).where(Favorite.user_id == self.favorites_of)))
        k = versions.key(self.version)
        if k:
            stmt = stmt.where(and_(Schematic.version_min_key.is_not(None), Schematic.version_min_key <= k,
                                   or_(Schematic.version_max_key.is_(None), Schematic.version_max_key >= k)))
        return stmt


def search(db: Session, query: Query) -> tuple[list[Schematic], int]:
    stmt = query.statement()
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    order = SORTS.get(query.sort, SORTS['new'])
    page = max(1, query.page)
    rows = db.scalars(stmt.options(selectinload(Schematic.photos), selectinload(Schematic.tags),
                                   selectinload(Schematic.owner), selectinload(Schematic.extra_files))
                      .order_by(*order).offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)).all()
    return list(rows), total


def tag_path(name: str) -> list[str]:
    """'farm/bone' -> ['farm', 'farm/bone']: the tags it is inside of, and itself."""
    parts = name.split('/')
    return ['/'.join(parts[:i]) for i in range(1, len(parts) + 1)]


def tag_inside(name: str, parent: str) -> bool:
    """Whether a tag is `parent` or one of its sub-tags."""
    return (name.lower() + '/').startswith(parent.lower() + '/')


def tag_bars(db: Session, chosen: list[str], limit: int = 30) -> list[tuple[str, list[tuple[str, int]]]]:
    """(parent, its most used tags with how many schematics each has): first the top level (parent ''),
    then what is inside each chosen tag. A tag counts the schematics of its sub-tags too."""
    found: dict[str, tuple[str, set[int]]] = {}
    for name, sid in db.execute(select(Tag.name, schematic_tags.c.schematic_id).join(schematic_tags).order_by(Tag.name)):
        for path in tag_path(name):
            found.setdefault(path.lower(), (path, set()))[1].add(sid)
    bars = []
    for parent in dict.fromkeys(['', *(p.lower() for t in chosen for p in tag_path(t))]):
        inside = [(path, len(sids)) for key, (path, sids) in found.items() if key.rpartition('/')[0] == parent]
        if inside:
            bars.append((found[parent][0] if parent else '', sorted(inside, key=lambda x: (-x[1], x[0].lower()))[:limit]))
    return bars


def all_tags(db: Session) -> list[str]:
    return list(db.scalars(select(Tag.name).order_by(func.lower(Tag.name))).all())


def prune_unused(db: Session) -> None:
    """Forget tags no schematic uses any more."""
    db.execute(Tag.__table__.delete().where(~Tag.id.in_(select(schematic_tags.c.tag_id))))
    db.commit()


def parse_ids(raw: str) -> list[int]:
    """'3,8,12' -> [3, 8, 12], without anything that cannot be an id."""
    return [int(i) for i in raw.split(',') if i.isdecimal() and len(i) < 19]


def edit_tags(db: Session, ids: list[int], add: list[str], remove: list[str]) -> None:
    """Add and take out tags in many schematics at once. Like rename_tag, it does not count as editing them."""
    gone = {t.lower() for t in remove}
    _retag(db, Schematic.id.in_(ids), lambda names: [n for n in names if n.lower() not in gone] + add)


def rename_tag(db: Session, old: str, new: str) -> None:
    """Give a tag another name in the whole vault, together with the tags inside it: 'farm' to 'mob' also makes
    'farm/bone' 'mob/bone'. If the new name exists, both become one."""
    names = {n: new + n[len(old):] for n in all_tags(db) if tag_inside(n, old)}
    _retag(db, Schematic.tags.any(Tag.name.in_(list(names))), lambda tags: [names.get(n, n) for n in tags])
    for name in names.values():                 # only its capitals changed: it is still the same row
        db.execute(update(Tag).where(Tag.name == name).values(name=name))
    db.commit()


def _retag(db: Session, which, change) -> None:
    for s in db.scalars(select(Schematic).where(which).options(selectinload(Schematic.tags),
                                                               selectinload(Schematic.extra_files))).all():
        s.tags = _upsert(db, Tag, clean_list(change([t.name for t in s.tags])))
        index_text(s)
    db.commit()
    prune_unused(db)


def summary_json(s: Schematic) -> dict:
    """Public JSON representation used by the API."""
    a = s.analysis
    return {
        'id': s.id, 'name': s.name, 'slug': s.slug, 'url': f'/s/{s.id}-{s.slug}',
        'author': s.author or None, 'description': s.description or None,
        'tags': [t.name for t in s.tags], 'uploaded_by': s.owner.username if s.owner else None,
        'version_min': s.version_min, 'version_max': s.version_max,
        'source_url': s.source_url or None, 'video_url': s.video_url or None,
        'format': s.file_format, 'file_name': s.file_name, 'file_size': s.file_size,
        'size': [s.size_x, s.size_y, s.size_z], 'blocks': s.block_count,
        'detected_min_version': s.detected_version,
        'saved_with': (a.get('saved_with') or {}).get('version'),
        'downloads': s.downloads,
        'rating': round(s.rating_avg, 2) if s.rating_avg is not None else None, 'rating_count': s.rating_count,
        'photos': [f'/photos/{p.stored}.webp' for p in s.photos],
        # all of them, the main one (the one above) first; /s/<id>/download?file=<key> gets each one
        'files': [{'key': f.file_key, 'label': f.file_label or None, 'format': f.file_format, 'file_name': f.file_name,
                   'file_size': f.file_size, 'size': [f.size_x, f.size_y, f.size_z], 'blocks': f.block_count,
                   'detected_min_version': f.detected_version} for f in s.files],
        'created_at': s.created_at.isoformat() + 'Z', 'updated_at': s.updated_at.isoformat() + 'Z',
    }


# ---------------------------------------------------------------- ratings & comments

def can_rate(user: User | None, s: Schematic) -> bool:
    """Any account may rate, except the one that uploaded it."""
    return user is not None and s.owner_id != user.id


def user_rating(db: Session, user: User | None, s: Schematic) -> int:
    if user is None:
        return 0
    r = db.get(Rating, (s.id, user.id))
    return r.stars if r else 0


def rate(db: Session, user: User, s: Schematic, stars: int) -> None:
    """Set (1-5) or clear (0) this user's rating, then refresh the schematic's average."""
    r = db.get(Rating, (s.id, user.id))
    if stars == 0:
        if r is not None:
            db.delete(r)
    elif r is None:
        db.add(Rating(schematic_id=s.id, user_id=user.id, stars=stars))
    else:
        r.stars = stars
    db.flush()
    refresh_rating(db, s)
    db.commit()


def refresh_rating(db: Session, s: Schematic) -> None:
    """Recompute the schematic's stored average from its ratings."""
    avg, n = db.execute(select(func.avg(Rating.stars), func.count()).where(Rating.schematic_id == s.id)).one()
    s.rating_avg, s.rating_count = (float(avg) if n else None), int(n)


def favorites(db: Session, user: User | None) -> set[int]:
    """Ids of the schematics this account has as favorites."""
    return set(db.scalars(select(Favorite.schematic_id).where(Favorite.user_id == user.id))) if user else set()


def set_favorite(db: Session, user: User, s: Schematic, on: bool) -> None:
    if on:
        db.execute(insert(Favorite).prefix_with('OR IGNORE').values(user_id=user.id, schematic_id=s.id))
    else:
        db.execute(delete(Favorite).where(Favorite.user_id == user.id, Favorite.schematic_id == s.id))
    db.commit()


def delete_user(db: Session, user: User) -> None:
    """Remove an account. Their schematics and comments stay (without owner); their ratings go,
    so the averages of what they rated are computed again."""
    rated = db.scalars(select(Schematic).join(Rating).where(Rating.user_id == user.id)).all()
    db.execute(Rating.__table__.delete().where(Rating.user_id == user.id))
    db.delete(user)
    db.flush()
    for s in rated:
        refresh_rating(db, s)
    db.commit()


def add_comment(db: Session, user: User, s: Schematic, body: str, parent_id: int | None = None) -> Comment | None:
    body = re.sub(r'\n{3,}', '\n\n', (body or '').replace('\r\n', '\n')).strip()[:COMMENT_MAX]
    if not body:
        return None
    if parent_id is not None:
        parent = db.get(Comment, parent_id)
        if parent is None or parent.schematic_id != s.id:
            return None
    c = Comment(schematic_id=s.id, user_id=user.id, body=body, parent_id=parent_id)
    db.add(c)
    db.commit()
    return c


def can_delete_comment(user: User | None, c: Comment) -> bool:
    return user is not None and not c.deleted and (user.is_admin or c.user_id == user.id)


def delete_comment(db: Session, c: Comment) -> None:
    """With replies the comment is only blanked, so the thread keeps its place; without them it
    goes, and so do blanked parents left with nothing under them."""
    has_replies = db.scalar(select(func.count()).where(Comment.parent_id == c.id))
    if has_replies:
        c.deleted, c.body, c.user_id = True, '', None
        db.commit()
        return
    parent_id = c.parent_id
    db.delete(c)
    db.flush()
    while parent_id is not None:
        p = db.get(Comment, parent_id)
        if p is None or not p.deleted or db.scalar(select(func.count()).where(Comment.parent_id == p.id)):
            break
        parent_id = p.parent_id
        db.delete(p)
        db.flush()
    db.commit()


COMMENT_MAX_DEPTH = 6        # levels shown nested; deeper threads continue on their own view


def comment_tree(comments: list[Comment]) -> tuple[list[Comment], dict[int, list[Comment]], dict[int, int], int]:
    """Top-level comments, replies by parent id (both oldest first), how many replies hang below
    each comment (all levels) and how many comments are not deleted."""
    replies: dict[int, list[Comment]] = {}
    top = []
    ordered = sorted(comments, key=lambda c: (c.created_at, c.id))
    for c in ordered:
        (replies.setdefault(c.parent_id, []) if c.parent_id else top).append(c)
    # a reply always comes after its parent: going backwards, each comment's total is complete
    # before it is added to its parent's (no recursion: a chain of thousands of replies is fine)
    below: dict[int, int] = {}
    for c in reversed(ordered):
        below.setdefault(c.id, 0)
        if c.parent_id:
            below[c.parent_id] = below.get(c.parent_id, 0) + (0 if c.deleted else 1) + below[c.id]
    return top, replies, below, sum(1 for c in comments if not c.deleted)
