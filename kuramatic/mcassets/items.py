"""Item icons, drawn the way the game's inventory draws them, from the imported assets.

Flat items are their 16x16 sprite (layers and tints included), scaled up with crisp
pixels. Blocks and block-like items are rendered in 3D through the model's own "gui"
display transform (Minecraft's 30 deg / 225 deg view), with the inventory's lighting.
"""
from __future__ import annotations

import io
import os
import re
import tempfile
import threading

import numpy as np
from PIL import Image

from . import special, store
from .blocks import Blocks, Colormaps, norm_ref
from .geometry import element_quads, euler_xyz

SIZE = 64            # icon size in pixels (shown at 32 CSS px, sharp on 2x screens)
SUPERSAMPLE = 4
NAME_RE = re.compile(r'^[a-z0-9_.-]+:[a-z0-9_./-]+$')
BLOCK_GUI = {'rotation': [30, 225, 0], 'translation': [0, 0, 0], 'scale': [0.625, 0.625, 0.625]}


def _pick(node) -> list[dict]:
    """The model(s) the inventory shows when nothing special is going on."""
    if not isinstance(node, dict):
        return []
    t = str(node.get('type', '')).removeprefix('minecraft:')
    if t in ('model', 'special'):
        return [node]
    if t == 'composite':
        return [m for sub in node.get('models') or [] for m in _pick(sub)]
    if t == 'condition':
        return _pick(node.get('on_false') or node.get('on_true'))
    if t == 'select':
        cases = node.get('cases') or []
        return _pick(node.get('fallback') or (cases[0].get('model') if cases else None))
    if t == 'range_dispatch':
        entries = node.get('entries') or []
        return _pick(node.get('fallback') or (entries[0].get('model') if entries else None))
    return []


def item_tint(t: dict, colours: Colormaps) -> int | None:
    if not isinstance(t, dict):
        return None
    kind = str(t.get('type', '')).removeprefix('minecraft:')
    if kind == 'constant':
        return int(t.get('value', -1)) & 0xFFFFFF
    if kind == 'grass':
        return colours.grass(float(t.get('temperature', 0.5)), float(t.get('downfall', 1.0)))
    if 'default' in t:
        return int(t['default']) & 0xFFFFFF
    return None


class Icons:
    def __init__(self, blocks: Blocks):
        self.b = blocks
        self.a = blocks.a
        self._lock = threading.Lock()
        self._missing: set[str] = set()

    # ------------------------------------------------------------ public
    def png(self, item: str) -> bytes | None:
        """PNG bytes of an item's icon (cached on disk), or None when it has none."""
        item = norm_ref(item)
        if not NAME_RE.match(item) or item in self._missing:
            return None
        cache = store.icon_cache_dir(self.a) / (item.replace(':', '__').replace('/', '_') + '.png')
        if cache.exists():
            return cache.read_bytes()
        im = self.render(item)
        if im is None:
            self._missing.add(item)
            return None
        buf = io.BytesIO()
        im.save(buf, 'PNG', optimize=True)
        data = buf.getvalue()
        # a temporary name of its own: the same icon may be asked for twice at once
        fd, tmp = tempfile.mkstemp(dir=cache.parent, suffix='.tmp')
        with os.fdopen(fd, 'wb') as fh:
            fh.write(data)
        os.replace(tmp, cache)
        return data

    def render(self, item: str) -> Image.Image | None:
        ns, _, path = item.partition(':')
        definition = self.a.json(f'assets/{ns}/items/{path}.json')
        if isinstance(definition, dict) and 'model' in definition:
            nodes = _pick(definition['model'])
        elif self.a.has(f'assets/{ns}/models/item/{path}.json'):           # mods made before 1.21.4
            nodes = [{'type': 'minecraft:model', 'model': f'{ns}:item/{path}'}]
        else:
            return None
        flat_layers, quads, display, light = [], [], None, 'side'
        for node in nodes:
            t = str(node.get('type', '')).removeprefix('minecraft:')
            if t == 'special':
                q = special.item_quads(self.b, node.get('model') or {})
                base = self.b.model(node.get('base', 'minecraft:item/generated')) or {}
                if q:
                    quads += q
                    display = display or (base.get('display') or {}).get('gui')
                    light = base.get('gui_light', 'side')
                continue
            ref = node.get('model')
            if not isinstance(ref, str):
                continue
            m = self.b.model(ref)
            if not m:
                continue
            tints = [item_tint(t, self.b.colours) for t in node.get('tints') or []]
            tint_of = (lambda i, tints=tints: tints[i] if 0 <= i < len(tints) else None)
            if m['generated']:
                for i in range(5):
                    tex = self.b.texture_ref(m['textures'], f'#layer{i}')
                    if tex:
                        flat_layers.append((tex, tint_of(i)))
                continue
            if m['elements']:
                textures = m['textures']
                for el in m['elements']:
                    if isinstance(el, dict):
                        quads += element_quads(el, lambda r, tx=textures: self.b.texture_ref(tx, r),
                                               np.eye(3), False, tint_of)
                display = display or m['display'].get('gui')
                light = m.get('gui_light', 'side')
        if quads:
            return self._render_3d(quads, display or BLOCK_GUI, light)
        if flat_layers:
            return self._render_flat(flat_layers)
        return None

    # ------------------------------------------------------------ drawing
    def _texture(self, ref: str) -> np.ndarray | None:
        im = self.a.texture(ref)
        return None if im is None else np.asarray(im, dtype=np.uint8)

    def _render_flat(self, layers) -> Image.Image | None:
        out = None
        for ref, tint in layers:
            im = self.a.texture(ref)
            if im is None:
                continue
            if im.size != (16, 16):
                im = im.resize((16, 16), Image.NEAREST)
            if tint is not None:
                arr = np.asarray(im, dtype=np.float32).copy()
                arr[..., 0] *= ((tint >> 16) & 255) / 255
                arr[..., 1] *= ((tint >> 8) & 255) / 255
                arr[..., 2] *= (tint & 255) / 255
                im = Image.fromarray(arr.clip(0, 255).astype(np.uint8), 'RGBA')
            out = im if out is None else Image.alpha_composite(out, im)
        if out is None:
            return None
        return out.resize((SIZE, SIZE), Image.NEAREST)

    def _render_3d(self, quads, display: dict, gui_light: str) -> Image.Image | None:
        rot = euler_xyz(*[float(v) for v in (display.get('rotation') or (0, 0, 0))])
        scale = np.array([float(v) for v in (display.get('scale') or (1, 1, 1))])
        move = np.array([float(v) for v in (display.get('translation') or (0, 0, 0))]) / 16
        w = SIZE * SUPERSAMPLE
        colour = np.zeros((w, w, 4), dtype=np.float32)
        depth = np.full((w, w), -1e9, dtype=np.float32)
        later = []
        textures: dict[str, np.ndarray | None] = {}
        for q in quads:
            if q.texture not in textures:
                textures[q.texture] = self._texture(q.texture)
            tex = textures[q.texture]
            if tex is None:
                continue
            pts = (np.array(q.pos) - 0.5) * scale @ rot.T + move
            e1, e3 = pts[1] - pts[0], pts[3] - pts[0]
            normal = np.cross(e3, e1)
            nl = np.linalg.norm(normal)
            if nl < 1e-9:
                continue
            normal /= nl
            # face the viewer either way (double-sided, like the game's GUI for flat parts)
            light = 1.0
            if gui_light != 'front' and q.shade:
                n = normal if normal[2] >= 0 else -normal
                light = float(np.clip(0.787 - 0.1414 * n[0] + 0.246 * n[1], 0.45, 1.0))
            mode, _ = self.b.texture_info(q.texture)
            item = (pts, q, tex, light)
            if mode == 2:
                later.append(item)
            else:
                self._raster(colour, depth, *item, blend=False)
        later.sort(key=lambda it: it[0][:, 2].mean())
        for item in later:
            self._raster(colour, depth, *item, blend=True)
        img = Image.fromarray(colour.clip(0, 255).astype(np.uint8), 'RGBA')
        if img.getbbox() is None:
            return None
        return img.convert('RGBa').resize((SIZE, SIZE), Image.BOX).convert('RGBA')

    @staticmethod
    def _raster(colour, depth, pts, q, tex, light, blend: bool):
        w = colour.shape[0]
        sx = (0.5 + pts[:, 0]) * w
        sy = (0.5 - pts[:, 1]) * w
        sz = pts[:, 2]
        p0 = np.array([sx[0], sy[0]])
        e1 = np.array([sx[1] - sx[0], sy[1] - sy[0]])
        e3 = np.array([sx[3] - sx[0], sy[3] - sy[0]])
        det = e3[0] * e1[1] - e3[1] * e1[0]
        if abs(det) < 1e-6:
            return
        x0, x1 = max(0, int(np.floor(sx.min()))), min(w, int(np.ceil(sx.max())))
        y0, y1 = max(0, int(np.floor(sy.min()))), min(w, int(np.ceil(sy.max())))
        if x0 >= x1 or y0 >= y1:
            return
        xs, ys = np.meshgrid(np.arange(x0, x1) + 0.5, np.arange(y0, y1) + 0.5)
        dx, dy = xs - p0[0], ys - p0[1]
        s = (dx * e1[1] - dy * e1[0]) / det
        t = (e3[0] * dy - e3[1] * dx) / det
        inside = (s >= -1e-4) & (s <= 1 + 1e-4) & (t >= -1e-4) & (t <= 1 + 1e-4)
        if not inside.any():
            return
        uv = np.array(q.uv)
        u = uv[0, 0] + s * (uv[3, 0] - uv[0, 0]) + t * (uv[1, 0] - uv[0, 0])
        v = uv[0, 1] + s * (uv[3, 1] - uv[0, 1]) + t * (uv[1, 1] - uv[0, 1])
        th, tw = tex.shape[:2]
        ui = np.clip(np.floor(u * tw - 1e-4 * np.sign(uv[3, 0] - uv[0, 0])), 0, tw - 1).astype(np.int32)
        vi = np.clip(np.floor(v * th - 1e-4 * np.sign(uv[1, 1] - uv[0, 1])), 0, th - 1).astype(np.int32)
        texel = tex[vi, ui].astype(np.float32)
        z = sz[0] + s * (sz[3] - sz[0]) + t * (sz[1] - sz[0])
        region = depth[y0:y1, x0:x1]
        target = colour[y0:y1, x0:x1]
        rgb = texel[..., :3] * light
        if q.tint is not None:
            rgb *= np.array([(q.tint >> 16) & 255, (q.tint >> 8) & 255, q.tint & 255], dtype=np.float32) / 255
        a = texel[..., 3]
        if not blend:
            ok = inside & (a >= 128) & (z > region)
            target[ok, :3] = rgb[ok]
            target[ok, 3] = 255
            region[ok] = z[ok]
        else:
            ok = inside & (a > 0) & (z > region)
            k = (a[ok] / 255)[:, None]
            old = target[ok]
            new_a = k[:, 0] * 255 + old[:, 3] * (1 - k[:, 0])
            target[ok, :3] = rgb[ok] * k + old[:, :3] * (1 - k)
            target[ok, 3] = new_a


_icons: Icons | None = None
_icons_lock = threading.Lock()


def icons() -> Icons | None:
    """The icon renderer for the imported assets, or None without them."""
    global _icons
    a = store.current()
    if a is None:
        return None
    with _icons_lock:
        if _icons is None or _icons.a is not a:
            from .blocks import blocks_for
            _icons = Icons(blocks_for(a))
        return _icons
