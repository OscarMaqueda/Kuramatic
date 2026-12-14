#!/usr/bin/env python3
"""Build Kuramatic's block appearance table from a Minecraft client jar.

The table holds *derived numbers only* (average colours, opacity and simple box
shapes), never textures or models, so it can be shipped with the app while the
app itself never needs a .jar or an internet connection.

For every block it stores:
  c   colour as "rrggbb", or [top, side, bottom]
  a   opacity 0-255 (omitted when 255)
  o   0 when the block is not a full opaque cube (leaves, glass...): never hides neighbours
  k   kind: "x" crossed planes (plants), "f" fluid, "n" invisible; omitted for boxes
  s   boxes [x0, y0, z0, x1, y1, z1] in 1/16ths; omitted for a full cube
  v   {"prop=value,...": box index} for blocks whose box depends on the state (slabs, doors...)
  m   multipart: [[condition, box index], ...] (fences, walls, panes...)
  q   two tones per face: [top main, top second, top share %, side main, side second, side share %]
      (ore specks, flower petals over the stem...). Omitted for one-tone blocks.
  pt  1 when the side has a band on top (grass block, mycelium, nylium)
  cv  % of the texture that is not a hole, for cut-out cubes (leaves)
and for non-block items (redstone, buckets, string...) only their colour.

Usage:
    python3 tools/mcdata/extract_blocks.py path/to/client.jar
"""
from __future__ import annotations

import gzip
import io
import json
import os
import sys
import zipfile
from functools import lru_cache

import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, 'kuramatic', 'data', 'blocks.json.gz')
FULL = (0, 0, 0, 16, 16, 16)
INVISIBLE = {'air', 'cave_air', 'void_air', 'structure_void', 'barrier', 'light',
             'moving_piston', 'end_portal', 'end_gateway', 'nether_portal'}
# Blocks drawn by code (block entities): the model only carries a particle texture.
ENTITY_BOXES = [
    ('chest', (1, 0, 1, 15, 14, 15)), ('shulker_box', FULL), ('_wall_banner', (1, 0, 14, 15, 16, 16)),
    ('_banner', (1, 0, 7, 15, 16, 9)), ('_wall_skull', (4, 4, 8, 12, 12, 16)),
    ('_wall_head', (4, 4, 8, 12, 12, 16)), ('_skull', (4, 0, 4, 12, 8, 12)), ('_head', (4, 0, 4, 12, 8, 12)),
    ('decorated_pot', (1, 0, 1, 15, 16, 15)), ('conduit', (5, 5, 5, 11, 11, 11)),
    ('golem_statue', (3, 0, 3, 13, 14, 13)),
]
ENTITY_TEXTURES = {   # better colour source than the particle texture for a few families
    'chest': 'entity/chest/normal', 'trapped_chest': 'entity/chest/trapped',
    'ender_chest': 'entity/chest/ender', 'skeleton_skull': 'entity/skeleton/skeleton',
    'wither_skeleton_skull': 'entity/skeleton/wither_skeleton', 'zombie_head': 'entity/zombie/zombie',
    'creeper_head': 'entity/creeper/creeper', 'piglin_head': 'entity/piglin/piglin',
    'dragon_head': 'entity/enderdragon/dragon', 'player_head': 'entity/player/wide/steve',
}
DYES = ['white', 'orange', 'magenta', 'light_blue', 'yellow', 'lime', 'pink', 'gray', 'light_gray',
        'cyan', 'purple', 'blue', 'brown', 'green', 'red', 'black']
FLUIDS = {'water': 'block/water_still', 'lava': 'block/lava_still', 'bubble_column': 'block/water_still'}
WATER = (0x3F, 0x76, 0xE4)
SPRUCE, BIRCH, LILY_PAD = (0x61, 0x99, 0x61), (0x80, 0xA7, 0x55), (0x20, 0x80, 0x30)


class Jar:
    def __init__(self, path):
        self.z = zipfile.ZipFile(path)
        self.names = set(self.z.namelist())

    def json(self, path):
        return json.loads(self.z.read(path)) if path in self.names else None

    @lru_cache(maxsize=None)
    def image(self, tex):
        ns, _, p = tex.rpartition(':')
        path = f'assets/{ns or "minecraft"}/textures/{p}.png'
        if path not in self.names:
            return None
        im = Image.open(io.BytesIO(self.z.read(path))).convert('RGBA')
        if im.height > im.width:          # animated strip: first frame only
            im = im.crop((0, 0, im.width, im.width))
        return im


def model_path(ref):
    ns, _, p = ref.rpartition(':')
    return f'assets/{ns or "minecraft"}/models/{p}.json'


@lru_cache(maxsize=None)
def resolve(ref):
    """Merged model: textures (child wins), elements (first found) and parent chain."""
    m = JAR.json(model_path(ref)) or {}
    parent = m.get('parent')
    base = resolve(parent) if parent and not parent.startswith('builtin/') else {
        'textures': {}, 'elements': None, 'chain': ()}
    textures = dict(base['textures'])
    textures.update(m.get('textures', {}))
    return {'textures': textures,
            'elements': m['elements'] if 'elements' in m else base['elements'],
            'chain': (ref.split('/')[-1],) + base['chain'] + ((parent,) if parent and parent.startswith('builtin/') else ())}


def texture_of(textures, ref, depth=0):
    """'#side' -> 'minecraft:block/oak_planks' (+ whether it is forced translucent)."""
    if depth > 10 or ref is None:
        return None, False
    if isinstance(ref, dict):
        return texture_of(textures, ref.get('sprite'), depth + 1)[0], bool(ref.get('force_translucent'))
    if ref.startswith('#'):
        return texture_of(textures, textures.get(ref[1:]), depth + 1)
    return ref, False


def stats(tex, tint=None):
    """Average colour (alpha weighted), share of visible pixels and their mean alpha."""
    im = JAR.image(tex) if tex else None
    if im is None:
        return None
    px = list(im.getdata())
    visible = [p for p in px if p[3] > 0]
    if not visible:
        return None
    w = sum(p[3] for p in visible)
    rgb = [sum(p[i] * p[3] for p in visible) / w for i in range(3)]
    if tint:
        rgb = [c * t / 255 for c, t in zip(rgb, tint)]
    return {'rgb': tuple(round(c) for c in rgb), 'cover': len(visible) / len(px),
            'alpha': w / len(visible) / 255}


def two_tone(tex, tint=None):
    """The two main colours of a texture (2-means on its visible pixels) and the share of
    the second one, e.g. stone + diamond specks, stem + petals. None for unreadable textures."""
    im = JAR.image(tex) if tex else None
    if im is None:
        return None
    a = np.asarray(im, dtype=np.float64).reshape(-1, 4)
    a = a[a[:, 3] > 0]
    if len(a) < 4:
        return None
    rgb, w = a[:, :3], a[:, 3] / 255
    lum = rgb @ np.array([0.299, 0.587, 0.114])
    c = np.stack([rgb[lum.argmin()], rgb[lum.argmax()]])
    for _ in range(12):
        d = ((rgb[:, None, :] - c[None]) ** 2).sum(-1)
        lab = d.argmin(1)
        for k in (0, 1):
            m = lab == k
            if m.any():
                c[k] = (rgb[m] * w[m, None]).sum(0) / w[m].sum()
    share = [w[lab == k].sum() / w.sum() for k in (0, 1)]
    main, second = (0, 1) if share[0] >= share[1] else (1, 0)
    c1, c2, s2 = c[main], c[second], share[second]
    if tint:
        c1, c2 = c1 * np.array(tint) / 255, c2 * np.array(tint) / 255
    if np.sqrt(((c1 - c2) ** 2).sum()) < 22 or s2 < 0.04:      # nearly one colour
        return hexc(c1 * (1 - s2) + c2 * s2), None, 0
    return hexc(c1), hexc(c2), round(s2 * 100)


def top_band(tex):
    """Colour of the top rows of a side texture when they clearly differ (grass block side)."""
    im = JAR.image(tex) if tex else None
    if im is None or im.height < 8:
        return None
    a = np.asarray(im, dtype=np.float64)
    top, rest = a[:4, :, :3].reshape(-1, 3), a[5:, :, :3].reshape(-1, 3)
    if np.sqrt(((top.mean(0) - rest.mean(0)) ** 2).sum()) < 45:
        return None
    return top.mean(0)


def colormap(name, temp=0.8, rain=0.4):
    """Plains colour from the grass/foliage colormap, as Minecraft computes it."""
    im = JAR.image(f'minecraft:colormap/{name}')
    adj_rain = rain * temp
    x, y = int((1 - temp) * 255), int((1 - adj_rain) * 255)
    return im.getpixel((x, y))[:3]


def tint_for(block):
    if block in ('spruce_leaves',):
        return SPRUCE
    if block in ('birch_leaves',):
        return BIRCH
    if block == 'lily_pad':
        return LILY_PAD
    if block in ('water', 'bubble_column', 'water_cauldron'):
        return WATER
    if block.endswith('leaves') or block in ('vine',):
        return FOLIAGE
    if block == 'redstone_wire':
        return (0xB4, 0x00, 0x00)
    if 'stem' in block:
        return (0xB8, 0xB0, 0x30)
    if block in ('leaf_litter',):
        return DRY_FOLIAGE
    return GRASS


def rotate_box(box, rx, ry):
    """Rotate a box around the block centre like a blockstate's x / y rotation."""
    pts = [(x, y, z) for x in (box[0], box[3]) for y in (box[1], box[4]) for z in (box[2], box[5])]
    out = []
    for x, y, z in pts:
        dx, dy, dz = x - 8, y - 8, z - 8
        for _ in range((rx // 90) % 4):      # up -> north
            dy, dz = dz, -dy
        for _ in range((ry // 90) % 4):      # north -> east (clockwise seen from above)
            dx, dz = -dz, dx
        out.append((dx + 8, dy + 8, dz + 8))
    lo = [max(0, min(15, round(min(p[i] for p in out)))) for i in range(3)]
    hi = [min(16, max(lo[i] + 1, round(max(p[i] for p in out)))) for i in range(3)]
    return tuple(lo) + tuple(hi)


def model_box(ref, rx=0, ry=0):
    """(kind, box) for a model: union of its elements, or crossed planes."""
    m = resolve(ref)
    els = m['elements']
    if not els:
        return None
    lo = [min(e['from'][i] for e in els) for i in range(3)]
    hi = [max(e['to'][i] for e in els) for i in range(3)]
    planar = all(any(abs(e['to'][i] - e['from'][i]) < 0.01 for i in range(3)) for e in els)
    rotated = any(e.get('rotation', {}).get('angle') in (45, -45) for e in els)
    vertical = all(abs(e['to'][1] - e['from'][1]) > 0.01 for e in els)
    wide = hi[0] - lo[0] >= 12 and hi[2] - lo[2] >= 12
    if planar and len(els) >= 2 and vertical and wide and (rotated or len(els) >= 4):
        kind = 'x'          # flowers, saplings, crops...: drawn as two crossed planes
    else:
        kind = 'b'
    for i in range(3):                       # flat things still get 1/16 of thickness
        if hi[i] - lo[i] < 1:
            c = (hi[i] + lo[i]) / 2
            lo[i], hi[i] = max(0, min(15, c - 0.5)), min(16, max(1, c + 0.5))
    return kind, rotate_box(tuple(lo) + tuple(hi), rx, ry)


def face_textures(ref):
    """Texture refs for top / side / bottom of a model, and the tinted ones."""
    m = resolve(ref)
    tex = m['textures']
    els = m['elements'] or []
    if els:
        big = max(els, key=lambda e: (e['to'][0] - e['from'][0] + .1) * (e['to'][1] - e['from'][1] + .1)
                  * (e['to'][2] - e['from'][2] + .1))
        faces = big.get('faces', {})
        order = {'top': ['up', 'north', 'south', 'east', 'west', 'down'],
                 'side': ['north', 'south', 'east', 'west', 'up', 'down'],
                 'bottom': ['down', 'north', 'south', 'east', 'west', 'up']}
        out, tinted, forced = {}, set(), False
        for role, prefs in order.items():
            for f in prefs:
                if f in faces:
                    t, ft = texture_of(tex, faces[f]['texture'])
                    out[role] = t
                    forced |= ft
                    if 'tintindex' in faces[f]:
                        tinted.add(role)
                    break
        # grass_block: the green of the sides is an overlay element on top of dirt
        return out, tinted, forced
    t, ft = texture_of(tex, '#particle')
    return {'top': t, 'side': t, 'bottom': t}, set(), ft


def variant_list(bs):
    """[(props dict, model ref, x, y)] for a 'variants' blockstate."""
    out = []
    for key, v in bs['variants'].items():
        v = v[0] if isinstance(v, list) else v
        props = dict(kv.split('=', 1) for kv in key.split(',') if kv)
        out.append((props, v['model'], v.get('x', 0), v.get('y', 0)))
    return out


def minimal_keys(entries):
    """Drop properties that do not change the box: {'facing=east,open=true': idx}."""
    props = sorted({k for p, _ in entries for k in p})
    keep = list(props)
    for k in props:
        trial = [x for x in keep if x != k]
        seen, ok = {}, True
        for p, b in entries:
            key = tuple((x, p.get(x)) for x in trial)
            if seen.setdefault(key, b) != b:
                ok = False
                break
        if ok:
            keep = trial
    out = {}
    for p, b in entries:
        out[','.join(f'{x}={p[x]}' for x in keep if x in p)] = b
    return out


def hexc(rgb):
    return '%02x%02x%02x' % tuple(max(0, min(255, int(c))) for c in rgb)


def block_entry(name, bs):
    first = None
    if 'variants' in bs:
        variants = variant_list(bs)
        first = variants[0][1]
    else:
        parts = bs['multipart']
        a = parts[0]['apply']
        first = (a[0] if isinstance(a, list) else a)['model']
    faces, tinted, forced = face_textures(first)
    entry = {}
    # ---- colour
    roles = {}
    for role in ('top', 'side', 'bottom'):
        tex = faces.get(role)
        if name in ENTITY_TEXTURES:
            tex = 'minecraft:' + ENTITY_TEXTURES[name]
        elif name.endswith('banner') or name.endswith('_bed') and not tex:
            dye = next((d for d in DYES if name.startswith(d + '_')), 'white')
            tex = f'minecraft:block/{dye}_wool'
        elif name in FLUIDS:
            tex = 'minecraft:' + FLUIDS[name]
        st = stats(tex, tint_for(name) if (role in tinted or name in FLUIDS and name != 'lava') else None)
        if st is None and role != 'top' and 'top' in roles:
            st = roles['top']
        roles[role] = st
    if name == 'grass_block':                 # green overlay on the sides, as seen in game
        side = stats('minecraft:block/grass_block_side_overlay', GRASS)
        dirt = roles['side']
        if side and dirt:
            k = side['cover']
            roles['side'] = dict(dirt, rgb=tuple(round(s * k + d * (1 - k)) for s, d in zip(side['rgb'], dirt['rgb'])))
    if not any(roles.values()):
        return None
    base = next(r for r in (roles['top'], roles['side'], roles['bottom']) if r)
    cols = [hexc((roles[r] or base)['rgb']) for r in ('top', 'side', 'bottom')]
    entry['c'] = cols[0] if len(set(cols)) == 1 else cols
    side = roles['side'] or base
    cover, alpha = side['cover'], side['alpha']
    if name in INVISIBLE:
        entry['k'] = 'n'
    elif name in FLUIDS:
        entry['k'] = 'f'
    # ---- second tone, side band, holes
    tones = {}
    for role in ('top', 'side'):
        tex = faces.get(role)
        if name in ENTITY_TEXTURES or name in FLUIDS or tex is None:
            continue
        tint = tint_for(name) if role in tinted else None
        t = two_tone(tex, tint)
        if t:
            tones[role] = t
    if name == 'grass_block':
        dirt = two_tone('minecraft:block/dirt')
        green = stats('minecraft:block/grass_block_side_overlay', GRASS)
        if dirt and green:
            tones['side'] = (dirt[0], hexc(green['rgb']), 25)
            entry['pt'] = 1
    elif faces.get('side') and name not in ENTITY_TEXTURES:
        band = top_band(faces['side'])
        if band is not None and tones.get('side'):
            tint = tint_for(name) if 'side' in tinted else None
            if tint:
                band = band * np.array(tint) / 255
            tones['side'] = (tones['side'][0], hexc(band), 25)
            entry['pt'] = 1
    if any(t[1] for t in tones.values()):
        top_t = tones.get('top') or tones.get('side')
        side_t = tones.get('side') or tones.get('top')
        entry['q'] = [top_t[0], top_t[1] or top_t[0], top_t[2], side_t[0], side_t[1] or side_t[0], side_t[2]]
    # ---- shape
    if name.startswith('potted_'):
        entry['s'] = [[5, 0, 5, 11, 6, 11]]   # just the pot
    elif 'k' not in entry:
        if 'variants' in bs:
            shapes = []
            for props, ref, rx, ry in variants:
                mb = model_box(ref, rx, ry)
                shapes.append((props, mb))
            boxes = [mb for _, mb in shapes if mb]
            if not boxes:
                box = next((b for suffix, b in ENTITY_BOXES if name.endswith(suffix)), FULL)
                if box != FULL:
                    entry['s'] = [list(box)]
                    entry['o'] = 0
            else:
                kinds = {k for k, _ in boxes}
                if 'x' in kinds:
                    entry['k'] = 'x'
                uniq = []
                for _, mb in shapes:
                    b = mb[1] if mb else FULL
                    if b not in uniq:
                        uniq.append(b)
                if uniq != [FULL]:
                    entry['s'] = [list(b) for b in uniq]
                if len(uniq) > 1:
                    entry['v'] = minimal_keys([(p, uniq.index(mb[1] if mb else FULL)) for p, mb in shapes])
                if any(b != FULL for b in uniq):
                    entry['o'] = 0
        else:
            uniq, parts = [], []
            for part in bs['multipart']:
                a = part['apply']
                a = a[0] if isinstance(a, list) else a
                mb = model_box(a['model'], a.get('x', 0), a.get('y', 0))
                if not mb:
                    continue
                if mb[1] not in uniq:
                    uniq.append(mb[1])
                parts.append([part.get('when'), uniq.index(mb[1])])
            if uniq:
                entry['s'] = [list(b) for b in uniq]
                entry['m'] = parts
    # ---- opacity. Holes in a texture are usually the *shape* of the thing (torch, flower,
    # rail): those stay opaque. Only real see-through blocks get an alpha.
    full_cube = 's' not in entry and entry.get('k') is None
    translucent = forced or alpha < 0.95            # stained glass, ice, slime, honey...
    solid_anyway = name.endswith('leaves') or any(p in name for p in ('sculk_sensor', 'stonecutter', 'cauldron'))
    see_through = (translucent or cover < 0.6) and not solid_anyway and (
        full_cube or any(p in name for p in ('glass', 'iron_bars')))
    if name in ('water', 'bubble_column'):
        entry['a'] = 140
    elif see_through and name not in INVISIBLE:
        opacity = (alpha if translucent else 1.0) * (cover if cover < 0.6 else 1.0)
        entry['a'] = max(50, min(230, round(opacity * 255)))
    if not full_cube or 'a' in entry or cover < 0.98:
        entry['o'] = 0          # never hides the faces of its neighbours
    if full_cube and 'a' not in entry and cover < 0.98:
        entry['cv'] = round(cover * 100)
    if entry.get('k') == 'x' and 'q' in entry:
        def greenness(h):
            r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
            return g - max(r, b)
        m, a, share = entry['q'][3], entry['q'][4], entry['q'][5]
        if greenness(a) > greenness(m):
            m, a, share = a, m, 100 - share
        if greenness(m) < 10:           # no green stem (roots, fungi, dead bush): one tone
            entry.pop('q')
        else:
            if greenness(a) > 0:        # both green (grass, ferns): no petals
                a, share = m, 0
            entry['q'] = [m, a, share, m, a, share]
    return entry


def item_colours(blocks):
    """Colour of 2D items (redstone, buckets, string, seeds...) for material icons."""
    out = {}
    for path in sorted(n for n in JAR.names if n.startswith('assets/minecraft/items/') and n.endswith('.json')):
        name = path.rsplit('/', 1)[1][:-5]
        d = JAR.json(path)
        model, ref = d.get('model', {}), None
        for _ in range(10):
            if not isinstance(model, dict):
                break
            if isinstance(model.get('model'), str):        # plain "minecraft:model"
                ref = model['model']
                break
            if isinstance(model.get('base'), str):         # "special" renderers keep a base model
                ref = model['base']
                break
            # select / condition / range_dispatch / composite: take the first usable branch
            model = model.get('fallback') or model.get('on_false') \
                or (model.get('cases') or [{}])[0].get('model') \
                or (model.get('entries') or [{}])[0].get('model') \
                or (model.get('models') or [None])[0]
        if not ref:
            continue
        m = resolve(ref)
        flat = any(p in ('generated', 'handheld', 'item/generated', 'minecraft:item/generated', 'minecraft:item/handheld')
                   or p.endswith('item/generated') or p.endswith('item/handheld') for p in m['chain'])
        if not flat or name in blocks and 'layer0' not in m['textures']:
            continue
        t, _ = texture_of(m['textures'], '#layer0')
        st = stats(t)
        if st:
            out[name] = hexc(st['rgb'])
    return out


def main():
    global JAR, GRASS, FOLIAGE, DRY_FOLIAGE
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    JAR = Jar(sys.argv[1])
    GRASS, FOLIAGE = colormap('grass'), colormap('foliage')
    DRY_FOLIAGE = colormap('dry_foliage') if 'assets/minecraft/textures/colormap/dry_foliage.png' in JAR.names else FOLIAGE
    version = json.loads(JAR.z.read('version.json'))
    blocks = {}
    for path in sorted(JAR.names):
        if path.startswith('assets/minecraft/blockstates/') and path.endswith('.json'):
            name = path.rsplit('/', 1)[1][:-5]
            e = block_entry(name, JAR.json(path))
            if e is not None:
                blocks[name] = e
    items = item_colours(blocks)
    data = {'source': f"Minecraft {version.get('name')} (DataVersion {version.get('world_version')})",
            'blocks': blocks, 'items': items}
    raw = json.dumps(data, separators=(',', ':'), sort_keys=True).encode()
    with gzip.open(OUT, 'wb', 9) as f:
        f.write(raw)
    print(f'{len(blocks)} bloques, {len(items)} objetos 2D -> {OUT}')
    print(f'json {len(raw) / 1024:.0f} KB, gzip {os.path.getsize(OUT) / 1024:.0f} KB')


if __name__ == '__main__':
    main()
