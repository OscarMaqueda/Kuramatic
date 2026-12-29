"""Tidying up the tags of many schematics at once. For administrators."""
from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from ..auth import require_admin, require_csrf, safe_next
from ..db import get_db
from ..services import clean_list, edit_tags, parse_ids, rename_tag

router = APIRouter(dependencies=[Depends(require_admin), Depends(require_csrf)])


@router.post('/tags')
def edit(ids: str = Form(''), add: str = Form(''), remove: str = Form(''), next: str = Form('/'),
         db: Session = Depends(get_db)):
    edit_tags(db, parse_ids(ids), clean_list(add), clean_list(remove))
    return RedirectResponse(safe_next(next), 303)


@router.post('/tags/rename')
def rename(old: str = Form(), new: str = Form(), db: Session = Depends(get_db)):
    names = clean_list(new)
    try:
        if len(names) != 1:
            raise ValueError(new)
        rename_tag(db, old, names[0])
    except ValueError:                          # the form does not let it be sent
        raise HTTPException(400) from None
    return RedirectResponse('/?' + urlencode({'tag': names[0]}), 303)
