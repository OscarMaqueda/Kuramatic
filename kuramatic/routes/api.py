"""Read-only JSON API (same permissions as the pages). Interactive docs at /docs."""
from __future__ import annotations

import math

from fastapi import APIRouter, Depends, HTTPException, Query as Param
from sqlalchemy.orm import Session, selectinload

from .. import versions
from ..auth import Viewer, require_view
from ..db import get_db
from ..models import Schematic
from ..services import FORMATS, PAGE_SIZE, Query, SORTS, all_tags, clean_tag_filters, search, summary_json

router = APIRouter(prefix='/api', tags=['schematics'])


@router.get('/schematics')
def list_schematics(q: str = '', tag: list[str] = Param(default=[]), version: str = '', format: str = '',
                    sort: str = 'new', page: int = 1, viewer: Viewer = Depends(require_view),
                    db: Session = Depends(get_db)):
    """Search the vault. `version` keeps schematics that work in that Minecraft version; `tag` can be
    repeated (?tag=a&tag=b) and keeps the schematics that have all of them. A tag includes its sub-tags: `farm` also finds `farm/bone`."""
    query = Query(q=q[:100], tags=clean_tag_filters(tag), version=version[:16], format=format if format in FORMATS else '',
                  sort=sort if sort in SORTS else 'new', page=max(1, min(page, 10_000)))
    rows, total = search(db, query)
    return {'total': total, 'page': query.page, 'pages': max(1, math.ceil(total / PAGE_SIZE)),
            'items': [summary_json(s) for s in rows]}


@router.get('/schematics/{sid}')
def get_schematic(sid: int, viewer: Viewer = Depends(require_view), db: Session = Depends(get_db)):
    """One schematic, with everything found inside the file (materials, minimum version...)."""
    s = db.get(Schematic, sid, options=[selectinload(Schematic.photos), selectinload(Schematic.tags),
                                         selectinload(Schematic.owner)])
    if s is None:
        raise HTTPException(404)
    return summary_json(s) | {'analysis': s.analysis}


@router.get('/tags')
def tags(viewer: Viewer = Depends(require_view), db: Session = Depends(get_db)) -> list[str]:
    return all_tags(db)


@router.get('/versions')
def known_versions(viewer: Viewer = Depends(require_view)) -> list[str]:
    """Minecraft releases Kuramatic knows about, newest first."""
    return versions.known_versions()
