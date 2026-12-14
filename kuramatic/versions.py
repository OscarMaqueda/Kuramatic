"""Minecraft versions: ordering, DataVersion lookup and "minimum version" detection.

The minimum version is decided by the blocks: a build that uses pale oak cannot be
pasted before 1.21.4, whatever version it was saved with. Old names count as the
block they became (a 1.16 `grass_path` is today's `dirt_path`, available since 1.13).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

from . import mcdata

VERSION_RE = re.compile(r'^\d+(?:\.\d+){1,2}$')


def key(version: str | None) -> int | None:
    """Sortable integer: 1.21.4 -> 1021004, 26.3 -> 26003000."""
    if not version or not VERSION_RE.match(version.strip()):
        return None
    parts = [int(p) for p in version.strip().split('.')] + [0, 0]
    return parts[0] * 1_000_000 + parts[1] * 1_000 + parts[2]


def normalize(version: str | None) -> str | None:
    """Accept '1.21.4', '1.21.4+' or ' 1.21 ' and return the clean version or None."""
    if not version:
        return None
    v = version.strip().rstrip('+').strip()
    return v if VERSION_RE.match(v) else None


def label(vmin: str | None, vmax: str | None) -> str:
    """'1.21.4+', '1.20 - 1.21.1', '1.21.9' or ''."""
    if vmin and vmax:
        return vmin if vmin == vmax else f'{vmin} – {vmax}'
    if vmin:
        return f'{vmin}+'
    if vmax:
        return f'≤ {vmax}'
    return ''


@lru_cache(maxsize=None)
def releases() -> list[tuple[str, int]]:
    return [tuple(r) for r in mcdata.versions()['releases']]


@lru_cache(maxsize=None)
def known_versions() -> list[str]:
    """Every release we know, newest first (for pickers)."""
    allv = [v for v, _ in mcdata.versions()['legacy']] + [v for v, _ in releases()]
    return sorted(set(allv), key=key, reverse=True)


def saved_with(data_version: int | None) -> dict | None:
    """Which game version wrote a file, from its DataVersion."""
    if data_version is None:
        return None
    table = sorted(mcdata.versions()['legacy'] + mcdata.versions()['releases'], key=lambda r: r[1])
    before = [v for v, dv in table if dv <= data_version]
    if not before:
        return {'version': None, 'exact': False, 'data_version': data_version, 'newer': False}
    exact = any(dv == data_version for _, dv in table)
    newer = data_version > table[-1][1]
    return {'version': before[-1], 'exact': exact, 'data_version': data_version, 'newer': newer}


@lru_cache(maxsize=None)
def _block_index():
    d = mcdata.versions()
    since = {b: v for v, bs in d['added'].items() for b in bs}
    experimental = {b: v for v, bs in d['experimental'].items() for b in bs}
    order = {v: i for i, (v, _) in enumerate(releases())}
    # A renamed block existed (under its old name) since the old name appeared.
    earliest = dict(since)
    for _, old, new in mcdata.names()['renames']:
        o, n = old.split(':', 1)[1], new.split(':', 1)[1]
        if o in since and n in since and order[since[o]] < order[earliest.get(n, since[n])]:
            earliest[n] = since[o]
    return earliest, experimental, order


@dataclass
class MinVersion:
    version: str | None = None            # earliest release where every block exists
    by: list[str] = field(default_factory=list)          # blocks that force that version
    levels: list[tuple[str, list[str]]] = field(default_factory=list)  # next versions down
    experimental: list[tuple[str, list[str]]] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)     # vanilla names we cannot place
    mods: list[tuple[str, int]] = field(default_factory=list)          # namespace, blocks
    pre_flattening: bool = False          # the file was written by 1.12 or older

    def as_dict(self) -> dict:
        return {'version': self.version, 'by': self.by, 'levels': self.levels,
                'experimental': self.experimental, 'unknown': self.unknown, 'mods': self.mods,
                'pre_flattening': self.pre_flattening}


def minimum(block_counts: dict[str, int], pre_flattening: bool = False) -> MinVersion:
    """`block_counts`: modern block names ('minecraft:stone') -> how many."""
    earliest, experimental, order = _block_index()
    by_version: dict[str, list[str]] = {}
    out = MinVersion(pre_flattening=pre_flattening)
    mods: dict[str, int] = {}
    for full, n in block_counts.items():
        ns, _, b = full.partition(':')
        if ns != 'minecraft':
            mods[ns] = mods.get(ns, 0) + n
            continue
        if full in mcdata.AIR:
            continue
        v = earliest.get(b)
        if v is None:
            out.unknown.append(b)
        else:
            by_version.setdefault(v, []).append(b)
    levels = sorted(by_version, key=order.get, reverse=True)
    if levels:
        out.version = levels[0]
        out.by = sorted(by_version[levels[0]])
        out.levels = [(v, sorted(by_version[v])) for v in levels[1:4]]
        exp: dict[str, list[str]] = {}
        for b in out.by:
            if b in experimental:
                exp.setdefault(experimental[b], []).append(b)
        out.experimental = sorted(((v, sorted(bs)) for v, bs in exp.items()), key=lambda x: order[x[0]])
    out.unknown.sort()
    out.mods = sorted(mods.items(), key=lambda x: -x[1])
    return out


FILENAME_VERSION = re.compile(r'\{(\d+(?:\.\d+){1,2})(\+?)\}')


def from_filename(filename: str) -> tuple[str | None, str | None]:
    """'{1.21.4+} Portal.nbt' -> ('1.21.4', None); '{1.21.9} Castle.nbt' -> ('1.21.9', '1.21.9')."""
    m = FILENAME_VERSION.search(filename)
    if not m:
        return None, None
    return (m.group(1), None) if m.group(2) else (m.group(1), m.group(1))
