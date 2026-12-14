"""Turn an uploaded schematic into everything the vault shows about it."""
from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass

import numpy as np

from .. import mcdata, versions
from . import formats, materials, preview
from .formats import SchematicError  # noqa: F401  (re-exported for callers)

class NotVanilla(SchematicError):
    """The file uses blocks from mods: Kuramatic is a vault for vanilla builds only."""

    def __init__(self, namespaces: list[str]):
        super().__init__(', '.join(namespaces))
        self.namespaces = namespaces


@dataclass
class Analysis:
    info: dict                      # JSON-able summary stored with the schematic
    preview: bytes | None           # gzip'ed viewer data, see preview.py
    thumbnail_png: bytes | None     # Litematica's embedded preview image, if any


def _thumbnail(argb: np.ndarray | None) -> bytes | None:
    if argb is None or argb.size < 16:
        return None
    side = int(round(argb.size ** 0.5))
    if side * side != argb.size:
        return None
    from PIL import Image
    a = argb.astype(np.int64) & 0xFFFFFFFF
    rgba = np.stack([(a >> 16) & 255, (a >> 8) & 255, a & 255, (a >> 24) & 255], axis=-1)
    img = Image.fromarray(rgba.reshape(side, side, 4).astype(np.uint8), 'RGBA')
    out = io.BytesIO()
    img.save(out, 'PNG')
    return out.getvalue()


def analyze(data: bytes, filename: str = '') -> Analysis:
    p = formats.read(data)
    dv = p.data_version
    pre_flattening = p.legacy_ids or (dv is not None and dv < mcdata.FLATTENING_DATA_VERSION)
    if p.legacy_ids:
        modern = [mcdata.modernize(s, mcdata.FLATTENING_DATA_VERSION) for s in p.palette]
    else:
        modern = [mcdata.modernize(s, dv) for s in p.palette]

    # Several saved states can end up as the same modern state: merge them.
    uniq: dict[str, int] = {}
    remap = np.array([uniq.setdefault(s, len(uniq)) for s in modern] or [0], dtype=np.int32)
    palette = list(uniq)
    states = remap[p.states] if p.states.size else p.states
    counts = np.bincount(states, minlength=len(palette)) if states.size else np.zeros(len(palette), int)
    state_counts = {palette[i]: int(c) for i, c in enumerate(counts) if c}

    block_counts: dict[str, int] = {}
    for s, c in state_counts.items():
        name = mcdata.parse_state(s)[0]
        block_counts[name] = block_counts.get(name, 0) + c
    minv = versions.minimum(block_counts, pre_flattening=pre_flattening)
    if minv.mods:
        raise NotVanilla([ns for ns, _ in minv.mods])
    mats = materials.material_list(state_counts)
    from ..mcassets import store
    from ..mcassets.blocks import blocks_for
    assets = store.current()
    view = preview.build(p.size, p.keys, states.astype(np.int32), palette,
                         blocks_for(assets) if assets else None)
    info = {
        'format': p.format,
        'format_version': p.format_version,
        'size': list(p.size),
        'volume': p.volume,
        'blocks': int(p.keys.size),
        'palette_size': len(palette),
        'regions': p.regions,
        'block_entities': p.block_entities,
        'entities': p.entities,
        'data_version': dv,
        'saved_with': versions.saved_with(dv),
        'pre_flattening': pre_flattening,
        'min_version': minv.as_dict(),
        'materials': mats,
        'name': p.name,
        'author': p.author,
        'description': p.description,
        'filename_version': versions.from_filename(filename),
        'sha256': hashlib.sha256(data).hexdigest(),
        'preview': view is not None,
    }
    return Analysis(info=info, preview=view, thumbnail_png=_thumbnail(p.preview_argb))
