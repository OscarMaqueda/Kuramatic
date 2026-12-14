"""Block states -> textured quads, resolved the way Minecraft's model system does it:
blockstate variants / multipart -> models with parents -> elements -> faces."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field

import numpy as np

from .. import mcdata
from . import special
from .geometry import Quad, blockstate_rotation, element_quads
from .store import Assets

MAX_ALTERNATIVES = 4

# Biome-coloured blocks, as the game's BlockColors registers them (plains biome colours)
GRASS_TINTED = {'grass_block', 'short_grass', 'tall_grass', 'fern', 'large_fern', 'potted_fern', 'sugar_cane',
                'pink_petals', 'wildflowers', 'bush'}
FOLIAGE_TINTED = {'oak_leaves', 'jungle_leaves', 'acacia_leaves', 'dark_oak_leaves', 'vine', 'mangrove_leaves'}
CONSTANT_TINT = {'spruce_leaves': 0x619961, 'birch_leaves': 0x80A755, 'lily_pad': 0x208030,
                 'attached_melon_stem': 0xE0C71C, 'attached_pumpkin_stem': 0xE0C71C}
WATER_TINTED = {'water', 'bubble_column', 'water_cauldron'}
WATER = 0x3F76E4


def norm_ref(ref: str) -> str:
    ref = ref.strip()
    return ref if ':' in ref else 'minecraft:' + ref


def model_path(ref: str) -> str:
    ns, _, path = norm_ref(ref).partition(':')
    return f'assets/{ns}/models/{path}.json'


def is_builtin(ref: str) -> bool:
    return norm_ref(ref).partition(':')[2].startswith('builtin/')


@dataclass
class RenderModel:
    quads: list[Quad]
    occludes: int = 0          # bit d set: this block hides a neighbour's face on side d
    ao: bool = True
    glassy: bool = False       # faces against the same block are hidden (glass, ice...)
    known: bool = True         # resolved from the imported assets
    full: bool = False         # a full, opaque cube (darkens neighbours' corners)
    extra: dict = field(default_factory=dict)


class Colormaps:
    def __init__(self, assets: Assets):
        self.a = assets
        self._cache: dict = {}

    def sample(self, name: str, temperature: float, downfall: float, default: int) -> int:
        key = (name, round(temperature, 3), round(downfall, 3))
        if key in self._cache:
            return self._cache[key]
        im = self.a.texture(f'minecraft:colormap/{name}')
        colour = default
        if im is not None and im.width >= 256 and im.height >= 256:
            t = min(1.0, max(0.0, temperature))
            d = min(1.0, max(0.0, downfall)) * t
            x, y = int((1 - t) * 255), int((1 - d) * 255)
            r, g, b, _ = im.getpixel((x, y))
            colour = (r << 16) | (g << 8) | b
        self._cache[key] = colour
        return colour

    def grass(self, temperature=0.8, downfall=0.4) -> int:
        return self.sample('grass', temperature, downfall, 0x91BD59)

    def foliage(self, temperature=0.8, downfall=0.4) -> int:
        return self.sample('foliage', temperature, downfall, 0x77AB2F)

    def dry_foliage(self, temperature=0.8, downfall=0.4) -> int:
        return self.sample('dry_foliage', temperature, downfall, 0xA0B05E)


def block_tint(name: str, props: dict, colours: Colormaps) -> int | None:
    """The colour multiplier of tinted faces (tintindex) for a block, or None."""
    short = name.partition(':')[2] if name.startswith('minecraft:') else None
    if short is None:
        if 'leaves' in name:
            return colours.foliage()
        if 'grass' in name:
            return colours.grass()
        return None
    if short in GRASS_TINTED:
        return colours.grass()
    if short in FOLIAGE_TINTED:
        return colours.foliage()
    if short == 'leaf_litter':
        return colours.dry_foliage()
    if short in CONSTANT_TINT:
        return CONSTANT_TINT[short]
    if short in WATER_TINTED:
        return WATER
    if short == 'redstone_wire':
        power = int(props.get('power', '0') or 0) / 15
        r = power * 0.6 + (0.4 if power > 0 else 0.3)
        g = max(0.0, min(1.0, power * power * 0.7 - 0.5))
        b = max(0.0, min(1.0, power * power * 0.6 - 0.7))
        return (int(r * 255) << 16) | (int(g * 255) << 8) | int(b * 255)
    if short in ('melon_stem', 'pumpkin_stem'):
        age = int(props.get('age', '0') or 0)
        return (min(255, age * 32) << 16) | ((255 - age * 8) << 8) | (age * 4)
    return None


def _matches(cond, props: dict) -> bool:
    if not isinstance(cond, dict):
        return True
    if 'OR' in cond:
        return any(_matches(c, props) for c in cond['OR'])
    if 'AND' in cond:
        return all(_matches(c, props) for c in cond['AND'])
    for k, v in cond.items():
        allowed = str(v).lower().split('|')
        if str(props.get(k, '')).lower() not in allowed:
            return False
    return True


def _variant_matches(key: str, props: dict) -> bool:
    if key in ('', 'normal'):
        return True
    for cond in key.split(','):
        k, _, v = cond.partition('=')
        if str(props.get(k.strip(), '')).lower() != v.strip().lower():
            return False
    return True


class Blocks:
    """Resolves block states against the imported assets (one instance per asset pack)."""

    def __init__(self, assets: Assets):
        self.a = assets
        self.colours = Colormaps(assets)
        self._models: dict[str, dict | None] = {}
        self._alts: dict[str, list] = {}
        self._tex_info: dict[str, tuple] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------ models
    def model(self, ref: str) -> dict | None:
        """A model with its parents merged: textures, elements, ambient occlusion, display."""
        ref = norm_ref(ref)
        if ref in self._models:
            return self._models[ref]
        chain, cur, generated = [], ref, False
        seen = set()
        while cur and cur not in seen and len(chain) < 40:
            seen.add(cur)
            if is_builtin(cur):
                generated = generated or cur.endswith('builtin/generated')
                break
            data = self.a.json(model_path(cur))
            if not isinstance(data, dict):
                break
            chain.append(data)
            parent = data.get('parent')
            cur = norm_ref(parent) if isinstance(parent, str) and parent else None
        if not chain:
            self._models[ref] = None
            return None
        textures: dict = {}
        display: dict = {}
        for m in reversed(chain):
            if isinstance(m.get('textures'), dict):
                textures.update(m['textures'])
            if isinstance(m.get('display'), dict):
                display.update(m['display'])
        out = {
            'textures': textures,
            'elements': next((m['elements'] for m in chain if isinstance(m.get('elements'), list)), None),
            'ao': bool(next((m['ambientocclusion'] for m in chain if 'ambientocclusion' in m), True)),
            'display': display,
            'gui_light': next((m['gui_light'] for m in chain if 'gui_light' in m), 'side'),
            'generated': generated,
        }
        self._models[ref] = out
        return out

    @staticmethod
    def texture_ref(textures: dict, ref) -> str | None:
        for _ in range(16):
            if isinstance(ref, dict):
                ref = ref.get('sprite')
            if not isinstance(ref, str) or not ref:
                return None
            if ref.startswith('#'):
                ref = textures.get(ref[1:])
                continue
            return norm_ref(ref)
        return None

    def texture_info(self, ref: str) -> tuple[int, bool]:
        """(mode, fully opaque) of a texture: mode 0 opaque, 1 cut-out, 2 translucent, -1 missing."""
        if ref in self._tex_info:
            return self._tex_info[ref]
        im = self.a.texture(ref)
        if im is None:
            info = (-1, False)
        else:
            alpha = np.asarray(im.getchannel('A'))
            lo = int(alpha.min())
            if lo == 255:
                info = (0, True)
            else:
                partial = int(((alpha > 8) & (alpha < 247)).sum())
                info = (2 if partial > alpha.size * 0.02 else 1, False)
        self._tex_info[ref] = info
        return info

    def model_quads(self, ref: str, x: int, y: int, uvlock: bool, tint: int | None) -> tuple[list[Quad], bool]:
        m = self.model(ref)
        if not m or not m['elements']:
            return [], True
        rot = blockstate_rotation(x, y)
        textures = m['textures']
        quads: list[Quad] = []
        for el in m['elements']:
            if not isinstance(el, dict):
                continue
            quads += element_quads(el, lambda r: self.texture_ref(textures, r), rot, uvlock,
                                   lambda i: tint)
        return quads, m['ao']

    # ------------------------------------------------------------ block states
    def alternatives(self, state: str) -> list[tuple[int, RenderModel]]:
        """[(weight, model)] for a block state; more than one when the game picks a random
        variant per position (stone, grass, sand rotations...)."""
        with self._lock:
            hit = self._alts.get(state)
        if hit is not None:
            return hit
        out = self._resolve(state)
        with self._lock:
            self._alts[state] = out
        return out

    def _resolve(self, state: str) -> list[tuple[int, RenderModel]]:
        name, props = mcdata.parse_state(state)
        ns, _, path = name.partition(':')
        tint = block_tint(name, props, self.colours)
        made = special.build(self, name, props)
        if made is not None:
            return [(1, self._finish(name, made, True))]
        bs = self.a.json(f'assets/{ns}/blockstates/{path}.json')
        if not isinstance(bs, dict):
            return [(1, RenderModel([], known=False))]
        if isinstance(bs.get('variants'), dict):
            chosen = None
            for key, val in bs['variants'].items():
                if _variant_matches(key, props):
                    chosen = val
                    break
            if chosen is None and bs['variants']:
                chosen = next(iter(bs['variants'].values()))
            options = chosen if isinstance(chosen, list) else [chosen]
            options = [o for o in options if isinstance(o, dict) and o.get('model')][:MAX_ALTERNATIVES]
            if not options:
                return [(1, RenderModel([], known=True))]
            out = []
            more = special.extra(self, name, props)
            for o in options:
                quads, ao = self.model_quads(o['model'], int(o.get('x', 0)), int(o.get('y', 0)),
                                             bool(o.get('uvlock')), tint)
                out.append((max(1, int(o.get('weight', 1))), self._finish(name, (quads + more, ao), True)))
            return out
        if isinstance(bs.get('multipart'), list):
            quads, ao = [], True
            for part in bs['multipart']:
                if not isinstance(part, dict) or not _matches(part.get('when'), props):
                    continue
                apply = part.get('apply')
                apply = apply[0] if isinstance(apply, list) and apply else apply
                if not isinstance(apply, dict) or not apply.get('model'):
                    continue
                q, a = self.model_quads(apply['model'], int(apply.get('x', 0)), int(apply.get('y', 0)),
                                        bool(apply.get('uvlock')), tint)
                quads += q
                ao = ao and a
            return [(1, self._finish(name, (quads, ao), True))]
        return [(1, RenderModel([], known=False))]

    def _finish(self, name: str, made, known: bool) -> RenderModel:
        quads, ao = made
        occludes = 0
        transparent = False
        for q in quads:
            mode, opaque = self.texture_info(q.texture)
            if mode > 0:
                transparent = True
            if q.cull is None or not opaque:
                continue
            if _covers_face(q):
                occludes |= 1 << q.cull
        full = occludes == 0b111111
        short = name.partition(':')[2]
        glassy = (transparent and bool(quads) and not short.endswith('leaves') and _is_cube(quads)) or \
            short in ('water', 'lava', 'bubble_column')
        return RenderModel(quads, occludes, ao, glassy, known, full)


def _covers_face(q: Quad) -> bool:
    """Whether a quad fills a whole side of the block (so the neighbour's face is hidden)."""
    p = np.array(q.pos)
    axis = {0: 0, 1: 0, 2: 1, 3: 1, 4: 2, 5: 2}[q.cull]
    plane = 0.0 if q.cull in (0, 2, 4) else 1.0
    if not np.allclose(p[:, axis], plane, atol=1e-4):
        return False
    others = [i for i in range(3) if i != axis]
    lo, hi = p[:, others].min(axis=0), p[:, others].max(axis=0)
    return bool(np.all(lo <= 1e-4) and np.all(hi >= 1 - 1e-4))


def _is_cube(quads) -> bool:
    culls = {q.cull for q in quads if q.cull is not None}
    return len(culls) >= 4


_blocks: Blocks | None = None
_blocks_lock = threading.Lock()


def blocks_for(assets: Assets) -> Blocks:
    """One shared resolver per imported pack (its caches are reused by every request)."""
    global _blocks
    with _blocks_lock:
        if _blocks is None or _blocks.a is not assets:
            _blocks = Blocks(assets)
        return _blocks
