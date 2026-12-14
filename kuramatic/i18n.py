"""UI languages: one JSON file per language.

Built-in files live in kuramatic/locales/. More languages (or corrections to the built-in
ones) can be dropped as JSON files in KURAMATIC_LOCALES_DIR (default: <data>/locales/),
without rebuilding the image; restart the container to load them. A file only needs the
keys it translates: anything missing falls back to English.

Every file has a "_meta" entry: {"name": "Español", "months": [...12 short names...],
"thousands": ".", "decimal": ",", "date": "{d} {m} {y}"}.
"""
from __future__ import annotations

import json
import logging
import os
import re
from functools import lru_cache
from pathlib import Path

from fastapi import Request

from .config import get_settings

log = logging.getLogger('kuramatic')
BUILTIN = Path(__file__).parent / 'locales'
CODE = re.compile(r'^[a-z]{2,3}(-[a-z0-9]{2,8})?$')
DEFAULT_META = {'name': 'English', 'months': 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(),
                'thousands': ',', 'decimal': '.', 'date': '{m} {d}, {y}'}


def _extra_dir() -> Path:
    env = os.environ.get('KURAMATIC_LOCALES_DIR', '').strip()
    return Path(env) if env else get_settings().data_dir / 'locales'


@lru_cache(maxsize=1)
def catalogs() -> dict[str, dict]:
    """code -> merged messages. Built-in files first, then the extra folder on top."""
    out: dict[str, dict] = {}
    for folder in (BUILTIN, _extra_dir()):
        if not folder.is_dir():
            continue
        for f in sorted(folder.glob('*.json')):
            code = f.stem.lower()
            if not CODE.match(code):
                continue
            try:
                data = json.loads(f.read_text(encoding='utf-8'))
            except (OSError, ValueError) as e:
                log.warning('ignoring language file %s: %s', f, e)
                continue
            if isinstance(data, dict):
                merged = out.setdefault(code, {})
                meta = {**merged.get('_meta', {}), **data.get('_meta', {})}
                merged.update(data)
                merged['_meta'] = meta
    return out


def languages() -> list[tuple[str, str]]:
    """[(code, native name)] sorted by name, for the language menu."""
    return sorted(((c, d.get('_meta', {}).get('name', c)) for c, d in catalogs().items()), key=lambda x: x[1].lower())


def _match(code: str) -> str | None:
    cats = catalogs()
    code = code.strip().lower().replace('_', '-')
    if code in cats:
        return code
    base = code.split('-')[0]
    if base in cats:
        return base
    return next((c for c in cats if c.split('-')[0] == base), None)


def language(request: Request) -> str:
    chosen = request.session.get('lang') if 'session' in request.scope else None
    if chosen and _match(chosen):
        return _match(chosen)
    default = get_settings().default_language
    if default != 'auto' and _match(default):
        return _match(default)
    prefs = []
    for i, part in enumerate(request.headers.get('accept-language', '').split(',')):
        bits = part.split(';q=')
        try:
            q = float(bits[1]) if len(bits) > 1 else 1.0
        except ValueError:
            q = 0.0
        prefs.append((-q, i, bits[0]))
    for _, _, code in sorted(prefs):
        found = _match(code) if code.strip() else None
        if found:
            return found
    return 'en' if 'en' in catalogs() else next(iter(catalogs()), 'en')


class Translator:
    def __init__(self, lang: str):
        cats = catalogs()
        self.lang = lang
        self._own = cats.get(lang, {})
        self._en = cats.get('en', {})
        self.meta = {**DEFAULT_META, **self._en.get('_meta', {}), **self._own.get('_meta', {})}

    def __call__(self, key: str, **kw) -> str:
        text = self._own.get(key) or self._en.get(key) or key
        if '{site}' in text and 'site' not in kw:          # the name set with KURAMATIC_SITE_NAME
            kw['site'] = get_settings().site_name
        if kw:
            from markupsafe import Markup
            try:
                if any(isinstance(v, Markup) for v in kw.values()):
                    # a value is already HTML (a <time>, a link): escape the text and the plain
                    # values, keep that one, and hand back HTML so the template does not escape it again
                    return Markup.escape(text).format(**kw)
                text = text.format(**kw)
            except (KeyError, IndexError, ValueError):
                pass
        return text

    def number(self, n: int | float) -> str:
        """1234567 -> '1,234,567' (en) / '1.234.567' (es); 1.5 -> '1.5' / '1,5'."""
        s = f'{n:,.1f}' if isinstance(n, float) and not n.is_integer() else f'{int(n):,}'
        return s.replace(',', '\0').replace('.', self.meta['decimal']).replace('\0', self.meta['thousands'])

    def date(self, d) -> str:
        if not d:
            return ''
        return self.meta['date'].format(d=d.day, m=self.meta['months'][d.month - 1], y=d.year)

    def local(self, d, time: bool = False):
        """<time> with the date (and time) in the server's zone; the browser rewrites it in the
        reader's own zone, so a visitor elsewhere sees their own day and hour (app.js, localTimes)."""
        from markupsafe import Markup, escape
        if not d:
            return ''
        if isinstance(d, str):
            from datetime import datetime as _dt
            try:
                d = _dt.fromisoformat(d)
            except ValueError:
                return escape(d)
        from datetime import timezone
        utc = (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
        text = self.datetime(d) if time else self.date(_to_local(d))
        kind = 'datetime' if time else 'date'
        return Markup(f'<time datetime="{utc:%Y-%m-%dT%H:%M:%SZ}" data-local="{kind}">{escape(text)}</time>')

    def datetime(self, d) -> str:
        """A stored UTC time as '14:05 - 24 nov 2026' in the server's time zone (TZ). The page's
        script rewrites it in the reader's own zone (see app.js, localTimes)."""
        if not d:
            return ''
        local = _to_local(d)
        return self.datetime_pattern().replace('{t}', f'{local:%H:%M}').format(
            d=local.day, m=self.meta['months'][local.month - 1], y=local.year)

    def datetime_pattern(self) -> str:
        """'{t} - {d} {m} {y}': the language's date pattern with the time in front (or its own)."""
        return self.meta.get('datetime', '{t} - {date}').replace('{date}', self.meta['date'])


def _to_local(d):
    from datetime import timezone
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    try:
        zone = ZoneInfo(os.environ.get('TZ', '').strip() or 'UTC')
    except (ZoneInfoNotFoundError, ValueError):
        zone = timezone.utc
    return d.astimezone(zone)


def translator(request: Request) -> Translator:
    t = getattr(request.state, 'translator', None)
    if t is None:
        t = request.state.translator = Translator(language(request))
    return t
