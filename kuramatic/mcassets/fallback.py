"""What the 3D view draws for a block without imported textures: blocks from mods that
were not imported, or every block when no client.jar has been imported at all.

The shapes and colours come from Kuramatic's own colour table (kuramatic/data/blocks.json.gz):
plain coloured textures with a darker 1-pixel edge, so neighbouring blocks stay tellable apart.
"""
from __future__ import annotations

import hashlib
from functools import lru_cache

import numpy as np
from PIL import Image

from .. import mcdata
from .blocks import RenderModel
from .geometry import element_quads

PREFIX = 'kuramatic:synth/'


def _hash_grid(seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.random((16, 16))


@lru_cache(maxsize=4096)
def texture(key: str) -> Image.Image:
    """Builds the texture named by a 'kuramatic:synth/...' id (see _key)."""
    parts = key.removeprefix(PREFIX).split('-')
    kind = parts[0]
    main, second = int(parts[1], 16), int(parts[2], 16)
    share, alpha, cover = int(parts[3]), int(parts[4]), int(parts[5])
    seed = int(hashlib.md5(key.encode()).hexdigest()[:8], 16)
    noise = _hash_grid(seed)
    pick = _hash_grid(seed + 1)
    rgb = np.zeros((16, 16, 3), dtype=np.float32)
    a, b = _rgb(main), _rgb(second)
    if kind == 'band':                           # grass-like sides: a band of the top colour
        use_b = np.arange(16)[:, None] < (3 + (pick[0] * 2.5).astype(int))[None, :]
    else:
        use_b = pick < share / 255
    rgb[:] = np.where(use_b[..., None], b, a)
    rgb *= (0.94 + 0.12 * noise)[..., None]
    out_a = np.full((16, 16), alpha, dtype=np.float32)
    if kind == 'plant':
        # upright blades on a transparent background
        xs = np.arange(16)[None, :]
        ys = np.arange(16)[:, None]
        blade = (np.abs(((xs + (ys // 5)) % 5) - 2) <= 0) & (ys >= (pick[0] * 6).astype(int)[None, :])
        out_a = np.where(blade, 255, 0).astype(np.float32)
    else:
        if cover < 255:
            out_a = np.where(_hash_grid(seed + 2) * 255 > cover, 0, out_a)
        edge = np.zeros((16, 16), dtype=bool)
        edge[0, :] = edge[-1, :] = edge[:, 0] = edge[:, -1] = True
        rgb[edge] *= 0.8
    data = np.dstack([rgb.clip(0, 255), out_a]).astype(np.uint8)
    return Image.fromarray(data, 'RGBA')


def _rgb(c: int) -> np.ndarray:
    return np.array([(c >> 16) & 255, (c >> 8) & 255, c & 255], dtype=np.float32)


def _key(kind: str, main: int, second: int, share: int, alpha: int, cover: int = 255) -> str:
    return f'{PREFIX}{kind}-{main:06x}-{second:06x}-{share}-{alpha}-{cover}'


def model(state: str) -> RenderModel | None:
    """A RenderModel from the colour table, or None for blocks that are not drawn."""
    look = mcdata.look(state)
    if look.kind == 'n':
        return None
    t1, t2, ts, s1, s2, ss = look.tone_values()
    if look.kind == 'x':
        tex = _key('plant', s1, s2 if ss else s1, ss, 255)
        quads = []
        for frm, to in (((0.8, 0, 8), (15.2, 16, 8)), ((8, 0, 0.8), (8, 16, 15.2))):
            el = {'from': list(frm), 'to': list(to), 'shade': False,
                  'rotation': {'origin': [8, 8, 8], 'axis': 'y', 'angle': 45, 'rescale': True},
                  'faces': {f: {'texture': '#t'} for f in (('north', 'south') if frm[2] == 8 else ('west', 'east'))}}
            quads += element_quads(el, lambda r, t=tex: t, np.eye(3), False, lambda i: None)
        return RenderModel(quads, 0, False, False, look.known, False)
    x0, y0, z0, x1, y1, z1 = look.box
    top = _key('block', t1, t2, ts, look.alpha, look.cover)
    side = _key('band' if look.band else 'block', s1, s2 if (ss or look.band) else s1,
                ss, look.alpha, look.cover)
    bottom = _key('block', look.bottom, look.bottom, 0, look.alpha, look.cover)
    touches = {'west': x0 == 0, 'east': x1 == 16, 'down': y0 == 0, 'up': y1 == 16, 'north': z0 == 0, 'south': z1 == 16}
    faces = {}
    for f in ('down', 'up', 'north', 'south', 'west', 'east'):
        faces[f] = {'texture': {'up': top, 'down': bottom}.get(f, side)}
        if touches[f]:
            faces[f]['cullface'] = f
    el = {'from': [x0, y0, z0], 'to': [x1, y1, z1], 'faces': faces}
    quads = element_quads(el, lambda r: r, np.eye(3), False, lambda i: None)
    full = look.occludes
    glassy = look.kind == 'f' or (look.alpha < 255 and look.box == mcdata.FULL)
    return RenderModel(quads, 0b111111 if full else 0, look.kind == 'b', glassy, look.known, full)


def texture_info(key: str) -> tuple[int, bool]:
    im = texture(key)
    alpha = np.asarray(im.getchannel('A'))
    if alpha.min() == 255:
        return 0, True
    partial = ((alpha > 8) & (alpha < 247)).sum()
    return (2 if partial > alpha.size * 0.02 else 1), False
