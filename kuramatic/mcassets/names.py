"""Block and item names in the reader's language, from Minecraft's own translation files.

The English file (en_us.json) is inside every client.jar and is kept when the jar is imported.
The other languages are not in the jar: Mojang serves them as separate assets, and Kuramatic
downloads the ones its interface speaks only when the administrator asks (store.py). Only the
"block.minecraft.*" and "item.minecraft.*" entries are kept, in <data>/assets/lang/<code>.json.
Without them, names are made from the block id ('purple_stained_glass_pane' ->
'Purple Stained Glass Pane').
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from .. import mcdata

LANG_CODE = re.compile(r'^[a-z]{2,3}_[a-z0-9]{2,8}$')
_cache: dict[str, tuple[int, dict[str, str]]] = {}
_lock = threading.Lock()


def lang_dir() -> Path:
    from .store import assets_dir
    return assets_dir() / 'lang'


def minecraft_code(ui_lang: str) -> str:
    """Kuramatic's language code -> Minecraft's: the locale file's _meta.minecraft, else a guess
    ('de' -> 'de_de', 'pt-br' -> 'pt_br')."""
    from ..i18n import catalogs
    meta = catalogs().get(ui_lang, {}).get('_meta', {})
    code = str(meta.get('minecraft') or '').lower()
    if LANG_CODE.match(code):
        return code
    c = ui_lang.lower().replace('-', '_')
    return c if '_' in c else f'{c}_{c}'


def keep(entries: dict) -> dict[str, str]:
    """Only the plain block and item names of a Minecraft language file."""
    return {k: v for k, v in entries.items()
            if isinstance(v, str) and k.count('.') == 2 and k.startswith(('block.minecraft.', 'item.minecraft.'))}


def save(code: str, entries: dict) -> int:
    d = lang_dir()
    d.mkdir(parents=True, exist_ok=True)
    kept = keep(entries)
    tmp = d / f'.{code}.json.tmp'
    tmp.write_text(json.dumps(kept, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    tmp.replace(d / f'{code}.json')
    return len(kept)


def installed() -> list[str]:
    d = lang_dir()
    return sorted(p.stem for p in d.glob('*.json')) if d.is_dir() else []


def _table(code: str) -> dict[str, str]:
    path = lang_dir() / f'{code}.json'
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return {}
    with _lock:
        hit = _cache.get(code)
        if hit and hit[0] == stamp:
            return hit[1]
    try:
        table = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        table = {}
    with _lock:
        _cache[code] = (stamp, table)
    return table


def name(ident: str, ui_lang: str = 'en', prefer: str = 'item') -> str:
    """'minecraft:iron_chain' (or 'iron_chain') -> 'Cadena de hierro' / 'Iron Chain'."""
    full = ident if ':' in ident else f'minecraft:{ident}'
    ns, _, short = full.partition(':')
    if ns == 'minecraft':
        order = ('item', 'block') if prefer == 'item' else ('block', 'item')
        for code in dict.fromkeys((minecraft_code(ui_lang), 'en_us')):
            table = _table(code)
            for kind in order:
                text = table.get(f'{kind}.minecraft.{short}')
                if text:
                    return text
    return mcdata.display_name(full)
