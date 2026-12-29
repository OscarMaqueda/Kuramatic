"""Minecraft knowledge bundled with Kuramatic (no game files, no network).

* block_names.json.gz  official name history (1.13 Flattening + later renames),
                       extracted from Minecraft's own DataFixer by tools/mcdata.
* blocks.json.gz       average colours, opacity and box shapes per block.
* versions.json        releases with their DataVersion and the blocks each one added.

Everything is loaded lazily and cached: a fresh container that never sees an old
schematic never reads the Flattening table.
"""
from __future__ import annotations

import gzip
import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).parent / 'data'
FLATTENING_DATA_VERSION = 1451      # 17w47a: block ids -> namespaced block states
AIR = frozenset({'minecraft:air', 'minecraft:cave_air', 'minecraft:void_air'})


def _load(name: str):
    path = DATA / name
    opener = gzip.open if name.endswith('.gz') else open
    with opener(path, 'rt', encoding='utf-8') as f:
        return json.load(f)


@lru_cache(maxsize=None)
def names() -> dict:
    return _load('block_names.json.gz')


@lru_cache(maxsize=None)
def appearance_table() -> dict:
    return _load('blocks.json.gz')


@lru_cache(maxsize=None)
def defaults() -> dict:
    return _load('block_defaults.json.gz')


@lru_cache(maxsize=None)
def versions() -> dict:
    return _load('versions.json')


# ------------------------------------------------------------------ block states

def parse_state(s: str) -> tuple[str, dict[str, str]]:
    """'minecraft:oak_stairs[facing=east,half=top]' -> (name, props)."""
    name, _, rest = s.partition('[')
    props = {}
    if rest:
        for kv in rest.rstrip(']').split(','):
            k, _, v = kv.partition('=')
            if k:
                props[k.strip()] = v.strip()
    name = name.strip().lower()
    if ':' not in name:
        name = 'minecraft:' + name
    return name, props


def state_string(name: str, props: dict[str, str]) -> str:
    if not props:
        return name
    return name + '[' + ','.join(f'{k}={props[k]}' for k in sorted(props)) + ']'


SKULL = 144


def _skull(facing: str) -> str:
    """Mojang's table leaves old skulls to the block entity (%%FILTER_ME%%): the skull type lives
    there. Without it, a skeleton skull on the floor or on that wall is the closest guess."""
    if facing in ('north', 'south', 'east', 'west'):
        return f'minecraft:skeleton_wall_skull[facing={facing}]'
    return 'minecraft:skeleton_skull[rotation=0]'


def legacy_numeric(block_id: int, data: int) -> str:
    """Pre-1.13 numeric id + data (MCEdit .schematic) -> 1.13 block state string. An id that
    vanilla never had (a mod's block) comes back as `unknown:<id>`, so it is not taken for air."""
    if block_id == 0:
        return 'minecraft:air'
    if block_id == SKULL:
        return _skull({2: 'north', 3: 'south', 4: 'west', 5: 'east'}.get(data & 7, 'up'))
    table = names()['flattening']['numeric']
    return (table.get(str(block_id * 16 + (data & 15)))
            or table.get(str(block_id * 16))
            or f'unknown:id_{block_id}')


def legacy_named(name: str, props: dict[str, str]) -> str:
    """A 1.12 block state ('minecraft:red_flower[type=poppy]') -> its 1.13 state."""
    if name == 'minecraft:skull':
        return _skull(props.get('facing', 'up'))
    table = names()['flattening']['named']
    exact = table.get(state_string(name, props))
    if exact:
        return exact
    # Unknown property combination: same block with the closest listed state.
    best, best_score = None, -1
    prefix = name + '['
    for old, new in table.items():
        if old == name or old.startswith(prefix):
            _, p = parse_state(old)
            score = sum(1 for k, v in props.items() if p.get(k) == v)
            if score > best_score:
                best, best_score = new, score
    return best or name


@lru_cache(maxsize=None)
def _renames_after(data_version: int) -> tuple[tuple[str, str], ...]:
    return tuple((old, new) for v, old, new in sorted(names()['renames'], key=lambda r: r[0])
                 if v is not None and v > data_version)


def modernize(state: str, data_version: int | None) -> str:
    """Upgrade a block state saved with `data_version` to today's name, the same way
    Minecraft's DataFixer does when it loads an old structure. Properties the file does not
    have get the block's default value, as in the game."""
    name, props = parse_state(state)
    dv = data_version if data_version is not None else FLATTENING_DATA_VERSION
    if dv < FLATTENING_DATA_VERSION:
        name, props = parse_state(legacy_named(name, props))
        dv = FLATTENING_DATA_VERSION
    for old, new in _renames_after(dv):
        if name == old:
            name = new
    return state_string(name, defaults().get(name.removeprefix('minecraft:'), {}) | props)


# ------------------------------------------------------------------ appearance

@dataclass(frozen=True)
class Look:
    """How a block state is drawn in the 3D preview and in material icons."""
    top: int                   # average colours (icons, cards)
    side: int
    bottom: int
    alpha: int                 # 0-255
    kind: str                  # 'b' box, 'x' crossed planes, 'f' fluid, 'n' invisible
    box: tuple[int, ...]       # x0, y0, z0, x1, y1, z1 in 1/16ths
    occludes: bool             # full opaque cube: hides the faces of its neighbours
    known: bool                # False for modded / unknown blocks (colour is invented)
    tones: tuple[int, ...] = ()  # top main, top second, top share 0-255, side main, side second, side share
    cover: int = 255           # 0-255: how much of a cut-out cube (leaves) is not a hole
    band: bool = False         # side has a band on top (grass block)

    def tone_values(self) -> tuple[int, ...]:
        return self.tones or (self.top, self.top, 0, self.side, self.side, 0)


FULL = (0, 0, 0, 16, 16, 16)


def _rgb(h: str) -> int:
    return int(h, 16)


def _guess_colour(name: str) -> int:
    """Stable pleasant colour for blocks we know nothing about (mods)."""
    h = hashlib.md5(name.encode()).digest()
    r, g, b = 90 + h[0] % 120, 90 + h[1] % 120, 90 + h[2] % 120
    return (r << 16) | (g << 8) | b


def _matches(cond, props: dict[str, str]) -> bool:
    if cond is None:
        return True
    if 'OR' in cond:
        return any(_matches(c, props) for c in cond['OR'])
    if 'AND' in cond:
        return all(_matches(c, props) for c in cond['AND'])
    for k, v in cond.items():
        if str(props.get(k, '')).lower() not in str(v).lower().split('|'):
            return False
    return True


def _variant_box(entry: dict, props: dict[str, str]) -> tuple[int, ...]:
    boxes = [tuple(b) for b in entry.get('s', [FULL])]
    if 'v' in entry:
        for key, idx in entry['v'].items():
            want = dict(kv.split('=', 1) for kv in key.split(',') if kv)
            if all(props.get(k) == v for k, v in want.items()):
                return boxes[idx]
        return boxes[0]
    if 'm' in entry:
        chosen = [boxes[idx] for cond, idx in entry['m'] if _matches(cond, props)] or boxes[:1]
        return (min(b[0] for b in chosen), min(b[1] for b in chosen), min(b[2] for b in chosen),
                max(b[3] for b in chosen), max(b[4] for b in chosen), max(b[5] for b in chosen))
    return boxes[0]


@lru_cache(maxsize=8192)
def look(state: str) -> Look:
    """Appearance of a *modern* block state string."""
    name, props = parse_state(state)
    ns, _, short = name.partition(':')
    entry = appearance_table()['blocks'].get(short) if ns == 'minecraft' else None
    if entry is None:
        if name in AIR:
            return Look(0, 0, 0, 0, 'n', FULL, False, True)
        c = _guess_colour(name)
        return Look(c, c, c, 255, 'b', FULL, True, False)
    cols = entry['c'] if isinstance(entry['c'], list) else [entry['c']] * 3
    kind = entry.get('k', 'b')
    box = _variant_box(entry, props)
    if kind == 'f':
        level = int(props.get('level', '0') or 0)
        top = 14 if level == 0 else (16 if level >= 8 else max(2, 14 - level * 2))
        box = (0, 0, 0, 16, top, 16)
    alpha = entry.get('a', 255)
    occludes = entry.get('o', 1) == 1 and box == FULL and alpha == 255 and kind == 'b'
    q = entry.get('q')
    tones = (_rgb(q[0]), _rgb(q[1]), round(q[2] * 2.55), _rgb(q[3]), _rgb(q[4]), round(q[5] * 2.55)) if q else ()
    return Look(_rgb(cols[0]), _rgb(cols[1]), _rgb(cols[2]), alpha, kind, box, occludes, True,
                tones, round(entry.get('cv', 100) * 2.55), bool(entry.get('pt')))


def item_colour(item: str) -> int | None:
    """Colour of a 2D item (redstone, buckets...) for material icons, if known."""
    ns, _, short = item.partition(':')
    if ns != 'minecraft':
        return None
    c = appearance_table()['items'].get(short)
    return _rgb(c) if c else None


def display_name(item: str) -> str:
    """'minecraft:purple_stained_glass_pane' -> 'Purple Stained Glass Pane'."""
    ns, _, short = item.partition(':')
    words = short.replace('_', ' ').split()
    small = {'of', 'and', 'the', 'on', 'a', 'with'}
    special = {'tnt': 'TNT'}
    out = [special.get(w, w if (i and w in small) else w.capitalize()) for i, w in enumerate(words)]
    text = ' '.join(out)
    return text if ns == 'minecraft' else f'{text} ({ns})'
