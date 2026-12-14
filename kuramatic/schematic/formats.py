"""Readers for the schematic formats people actually share.

    .litematic   Litematica (any version, multi-region)
    .schem       Sponge schematic v1, v2 and v3 (WorldEdit 7+, FAWE, Axiom export...)
    .schematic   MCEdit / Schematica / WorldEdit 6 (pre-1.13 numeric ids)
    .nbt         vanilla structure block files (also Create mod schematics)

Every reader returns a `Parsed`: the palette as block-state strings exactly as saved,
plus two parallel numpy arrays with the position and palette index of every block
that is not air. Positions are linear indices `(y * size_z + z) * size_x + x`,
which keeps a 45-million-block bounding box down to the few hundred thousand
blocks that really exist.

Formats are detected from the content, not from the file extension.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .. import mcdata
from . import nbt

CHUNK = 1 << 22      # decode packed arrays 4M entries at a time to bound memory


class SchematicError(ValueError):
    """The file is not a schematic we can read (message is shown to the user)."""


@dataclass
class Parsed:
    format: str                       # litematic | schem | schematic | nbt
    size: tuple[int, int, int]        # x, y, z
    palette: list[str]                # block states as saved (old names included)
    keys: np.ndarray                  # int64 linear positions of non-air blocks
    states: np.ndarray                # int32 index into palette
    data_version: int | None = None
    legacy_ids: bool = False          # palette came from numeric ids (already 1.13 names)
    name: str | None = None
    author: str | None = None
    description: str | None = None
    regions: int = 1
    block_entities: int = 0
    entities: int = 0
    format_version: str | None = None
    required_mods: list[str] = field(default_factory=list)
    preview_argb: np.ndarray | None = None     # Litematica's embedded thumbnail

    @property
    def volume(self) -> int:
        return self.size[0] * self.size[1] * self.size[2]


def _state_from_compound(c: dict) -> str:
    name = str(c.get('Name', 'minecraft:air'))
    props = {str(k): str(v) for k, v in (c.get('Properties') or {}).items()}
    if ':' not in name:
        name = 'minecraft:' + name
    return mcdata.state_string(name.lower(), props)


def _air_mask(palette: list[str]) -> np.ndarray:
    return np.array([mcdata.parse_state(s)[0] in mcdata.AIR for s in palette] or [False], dtype=bool)


def _text(v) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return s or None


# ------------------------------------------------------------------ litematic

def _unpack_tight(longs: np.ndarray, bits: int, count: int) -> np.ndarray:
    """Litematica's bit array: entries may straddle two longs."""
    words = longs.view(np.uint64) if longs.dtype == np.int64 else longs.astype(np.int64).view(np.uint64)
    words = np.concatenate([words, np.zeros(1, dtype=np.uint64)])
    out = np.empty(count, dtype=np.uint32)
    mask = np.uint64((1 << bits) - 1)
    for start in range(0, count, CHUNK):
        idx = np.arange(start, min(count, start + CHUNK), dtype=np.int64)
        bit = idx * bits
        word = bit >> 6
        shift = (bit & 63).astype(np.uint64)
        lo = words[word] >> shift
        # (64 - shift) is 64 when shift == 0: numpy shifts by 64 are undefined, so mask those.
        hi_shift = (np.uint64(64) - shift) & np.uint64(63)
        hi = np.where(shift == 0, np.uint64(0), words[word + 1] << hi_shift)
        out[start:start + len(idx)] = ((lo | hi) & mask).astype(np.uint32)
    return out


def read_litematic(root: dict) -> Parsed:
    regions = root.get('Regions') or {}
    if not regions:
        raise SchematicError('This Litematica file has no regions.')
    meta = root.get('Metadata') or {}
    boxes = []
    for r in regions.values():
        p, s = r['Position'], r['Size']
        lo, hi = [], []
        for a in 'xyz':
            pos, size = int(p[a]), int(s[a])
            if size == 0:
                raise SchematicError('A region of this Litematica file has size 0.')
            a0 = pos + size + 1 if size < 0 else pos
            lo.append(a0)
            hi.append(a0 + abs(size) - 1)
        boxes.append((lo, hi))
    g0 = [min(b[0][i] for b in boxes) for i in range(3)]
    g1 = [max(b[1][i] for b in boxes) for i in range(3)]
    gx, gy, gz = (g1[i] - g0[i] + 1 for i in range(3))
    # regions very far apart would need positions numpy cannot hold: no real build is like that
    if max(gx, gy, gz) > 1_000_000 or gx * gy * gz > 2 ** 46:
        raise SchematicError('The regions of this Litematica file are too far apart.')
    palette: list[str] = []
    index: dict[str, int] = {}
    all_keys, all_states = [], []
    block_entities = entities = 0
    for (lo, hi), r in zip(boxes, regions.values()):
        pal = [_state_from_compound(c) for c in r.get('BlockStatePalette') or []]
        if not pal:
            continue
        remap = np.array([index.setdefault(s, len(index)) for s in pal], dtype=np.int32)
        for s in pal:
            if index[s] == len(palette):
                palette.append(s)
        sx, sy, sz = (hi[i] - lo[i] + 1 for i in range(3))
        n = sx * sy * sz
        bits = max(2, (len(pal) - 1).bit_length())
        longs = r.get('BlockStates')
        if longs is None or len(longs) * 64 < n * bits:
            raise SchematicError('A region of this Litematica file is truncated.')
        local = _unpack_tight(np.asarray(longs), bits, n)
        local = np.minimum(local, len(pal) - 1)
        air = _air_mask(pal)
        keep = np.nonzero(~air[local])[0]
        li = keep.astype(np.int64)
        x, z, y = li % sx, (li // sx) % sz, li // (sx * sz)
        X, Y, Z = x + (lo[0] - g0[0]), y + (lo[1] - g0[1]), z + (lo[2] - g0[2])
        all_keys.append((Y * gz + Z) * gx + X)
        all_states.append(remap[local[keep]])
        block_entities += len(r.get('TileEntities') or [])
        entities += len(r.get('Entities') or [])
    keys = np.concatenate(all_keys) if all_keys else np.zeros(0, np.int64)
    states = np.concatenate(all_states) if all_states else np.zeros(0, np.int32)
    if len(all_keys) > 1:
        # regions that overlap share cells: each block once (the later region wins, like pasting)
        keys, first = np.unique(keys[::-1], return_index=True)
        states = states[::-1][first]
    preview = meta.get('PreviewImageData')
    return Parsed(
        format='litematic', size=(gx, gy, gz), palette=palette, keys=keys, states=states,
        data_version=root.get('MinecraftDataVersion'), name=_text(meta.get('Name')),
        author=_text(meta.get('Author')), description=_text(meta.get('Description')),
        regions=len(regions), block_entities=block_entities, entities=entities,
        format_version=f"v{root.get('Version')}" if root.get('Version') is not None else None,
        preview_argb=np.asarray(preview) if preview is not None and len(preview) else None,
    )


# ------------------------------------------------------------------ sponge .schem

def _varints(raw: np.ndarray, count: int) -> np.ndarray:
    b = raw.view(np.uint8) if raw.dtype == np.int8 else raw.astype(np.uint8)
    if b.size == count and not (b & 0x80).any():          # every index < 128: one byte each
        return b.astype(np.uint32)
    ends = np.nonzero((b & 0x80) == 0)[0]
    if ends.size < count:
        raise SchematicError('The block data of this .schem file is truncated.')
    ends = ends[:count]                                   # anything after the last one is ignored
    starts = np.empty(count, np.int64)
    starts[0] = 0
    starts[1:] = ends[:-1] + 1
    length = ends - starts + 1
    if length.max(initial=1) > 5:                         # more than 32 bits: not a palette index
        raise SchematicError('The block data of this .schem file is corrupt.')
    # byte by byte (at most 5 rounds), on integers: a few bytes per block, whatever the palette
    vals = np.zeros(count, np.uint32)
    for k in range(int(length.max(initial=1))):
        at = np.nonzero(length > k)[0]
        vals[at] |= (b[starts[at] + k] & 0x7F).astype(np.uint32) << np.uint32(7 * k)
    return vals


def read_schem(root: dict) -> Parsed:
    v3 = isinstance(root.get('Schematic'), dict)
    s = root['Schematic'] if v3 else root
    # stored as signed shorts, but they are sizes: up to 65535 (like WorldEdit reads them)
    sx, sy, sz = (int(s.get(k, 0)) & 0xFFFF for k in ('Width', 'Height', 'Length'))
    if min(sx, sy, sz) <= 0:
        raise SchematicError('This .schem file has an empty size.')
    blocks = (s.get('Blocks') or {}) if v3 else s
    pal_map = blocks.get('Palette') or {}
    data = blocks.get('Data') if v3 else blocks.get('BlockData')
    if not pal_map or data is None:
        raise SchematicError('This .schem file has no blocks.')
    ids = [int(i) for i in pal_map.values()]
    # palette numbers go 0..n-1; a number far beyond that would only make a huge, empty list
    if min(ids) < 0 or max(ids) >= len(ids) + 4096:
        raise SchematicError('The palette of this .schem file is corrupt.')
    palette = [''] * (max(ids) + 1)
    for state, i in pal_map.items():
        name, props = mcdata.parse_state(state)
        palette[int(i)] = mcdata.state_string(name, props)
    palette = [p or 'minecraft:air' for p in palette]
    n = sx * sy * sz
    idx = _varints(np.asarray(data), n)
    idx = np.minimum(idx, len(palette) - 1)
    keep = np.nonzero(~_air_mask(palette)[idx])[0]
    meta = s.get('Metadata') or {}
    we = meta.get('WorldEdit') or {}
    return Parsed(
        format='schem', size=(sx, sy, sz), palette=palette, keys=keep.astype(np.int64),
        states=idx[keep].astype(np.int32), data_version=s.get('DataVersion'),
        name=_text(meta.get('Name')), author=_text(meta.get('Author')),
        block_entities=len(blocks.get('BlockEntities') or s.get('TileEntities') or []),
        entities=len(s.get('Entities') or []),
        format_version=f"Sponge v{s.get('Version', 1 if not v3 else 3)}",
        required_mods=[str(m) for m in (meta.get('RequiredMods') or we.get('RequiredMods') or [])],
    )


# ------------------------------------------------------------------ MCEdit .schematic

def read_mcedit(root: dict) -> Parsed:
    sx, sy, sz = int(root.get('Width', 0)), int(root.get('Height', 0)), int(root.get('Length', 0))
    n = sx * sy * sz
    if n <= 0:
        raise SchematicError('This .schematic file has an empty size.')
    if str(root.get('Materials', 'Alpha')) != 'Alpha':
        raise SchematicError('Only Java Edition ("Alpha") .schematic files are supported.')
    blocks = np.asarray(root.get('Blocks', np.zeros(0, np.int8)))
    if blocks.size < n:                             # the size promises more blocks than there are
        raise SchematicError('The blocks of this .schematic file are truncated.')
    ids = blocks.view(np.uint8)[:n].astype(np.int32)
    data = np.asarray(root.get('Data', np.zeros(0, np.int8))).view(np.uint8)[:n].astype(np.int32) & 15
    if data.size < n:                               # missing or short: the rest is data 0
        data = np.concatenate([data, np.zeros(n - data.size, np.int32)])
    add = root.get('AddBlocks')
    if add is not None and len(add):
        # Two 4-bit "add" values per byte; like WorldEdit, even blocks use the low nibble.
        nib = np.asarray(add).view(np.uint8)
        pair = np.repeat(nib, 2)[:n]
        if pair.size < n:
            pair = np.concatenate([pair, np.zeros(n - pair.size, np.uint8)])
        hi = np.where(np.arange(n) % 2 == 0, pair & 15, pair >> 4).astype(np.int32)
        ids |= hi << 8
    mapping = root.get('SchematicaMapping')        # Schematica: id -> name for modded worlds
    by_id = {int(v): str(k) for k, v in mapping.items()} if isinstance(mapping, dict) else {}
    combo = ids * 16 + data
    uniq, inv = np.unique(combo, return_inverse=True)
    palette = []
    for c in uniq.tolist():
        bid, meta = divmod(c, 16)
        name = by_id.get(bid)
        if name and not name.startswith('minecraft:'):
            palette.append(name)                     # modded: keep the name, ignore metadata
        else:
            palette.append(mcdata.legacy_numeric(bid, meta))
    keep = np.nonzero(~_air_mask(palette)[inv])[0]
    return Parsed(
        format='schematic', size=(sx, sy, sz), palette=palette, keys=keep.astype(np.int64),
        states=inv[keep].astype(np.int32), data_version=None, legacy_ids=True,
        block_entities=len(root.get('TileEntities') or []), entities=len(root.get('Entities') or []),
        format_version='MCEdit',
    )


# ------------------------------------------------------------------ vanilla structure .nbt

def read_structure(root: dict) -> Parsed:
    size = [int(v) for v in root.get('size', [0, 0, 0])]
    sx, sy, sz = size
    pal_list = root.get('palette')
    if pal_list is None:
        pal_list = (root.get('palettes') or [[]])[0]
    palette = [_state_from_compound(c) for c in pal_list] or ['minecraft:air']
    blocks = root.get('blocks')
    if isinstance(blocks, nbt.BlockList):
        pos, st, with_nbt = blocks.pos, blocks.state, blocks.with_nbt
    else:                                       # tiny files read without the fast path
        blocks = blocks or []
        pos = np.array([b['pos'] for b in blocks], dtype=np.int32).reshape(-1, 3)
        st = np.array([b['state'] for b in blocks], dtype=np.int32)
        with_nbt = sum(1 for b in blocks if 'nbt' in b)
    if min(sx, sy, sz) <= 0 and len(pos):
        sx, sy, sz = (int(pos[:, i].max()) + 1 for i in range(3))
    inside = (pos >= 0).all(axis=1) & (pos[:, 0] < sx) & (pos[:, 1] < sy) & (pos[:, 2] < sz) \
        & (st >= 0) & (st < len(palette))
    pos, st = pos[inside], st[inside]
    keep = ~_air_mask(palette)[st]
    pos, st = pos[keep].astype(np.int64), st[keep]
    keys = (pos[:, 1] * sz + pos[:, 2]) * sx + pos[:, 0]
    order = np.argsort(keys, kind='stable')
    return Parsed(
        format='nbt', size=(sx, sy, sz), palette=palette, keys=keys[order], states=st[order],
        data_version=root.get('DataVersion'), author=_text(root.get('author')),
        block_entities=int(with_nbt), entities=len(root.get('entities') or []),
        format_version='Structure',
    )


def read(data: bytes) -> Parsed:
    try:
        _, root = nbt.read(data)
    except nbt.NBTError as e:
        raise SchematicError('This file is not a Java Edition schematic (it is not valid NBT). '
                             'Bedrock .mcstructure files are not supported.') from e
    if 'Regions' in root:
        p = read_litematic(root)
    elif isinstance(root.get('Schematic'), dict) or ('BlockData' in root and 'Palette' in root):
        p = read_schem(root)
    elif 'Blocks' in root and 'Width' in root:
        p = read_mcedit(root)
    elif 'blocks' in root and 'size' in root:
        p = read_structure(root)
    else:
        raise SchematicError('Unknown schematic format. Supported: .litematic, .schem, '
                             '.schematic and structure .nbt files.')
    if p.keys.size and int(p.keys.max()) >= p.volume:
        raise SchematicError('The blocks of this schematic fall outside of its size.')
    return p
