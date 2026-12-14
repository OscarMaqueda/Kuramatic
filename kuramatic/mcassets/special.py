"""Blocks the game draws with code instead of a JSON model (chests, shulker boxes, banners,
heads, decorated pots, bells, conduits) and fluids.

The boxes and texture offsets are those of the game's entity models (ChestModel,
ShulkerModel, BannerModel, SkullModel...), and the placement follows each block entity
renderer, so the real textures from the imported jar fit them.
"""
from __future__ import annotations

import numpy as np

from .geometry import DIR_VEC, Quad, direction_of, element_quads, entity_quads, rot_x, rot_y, rot_z

DYES = {
    'white': 0xF9FFFE, 'orange': 0xF9801D, 'magenta': 0xC74EBD, 'light_blue': 0x3AB3DA, 'yellow': 0xFED83D,
    'lime': 0x80C71F, 'pink': 0xF38BAA, 'gray': 0x474F52, 'light_gray': 0x9D9D97, 'cyan': 0x169C9C,
    'purple': 0x8932B8, 'blue': 0x3C44AA, 'brown': 0x835432, 'green': 0x5E7C16, 'red': 0xB02E26, 'black': 0x1D1D21,
}
YAW = {'south': 0, 'west': 90, 'north': 180, 'east': 270}     # clockwise from south, like the game's toYRot
STEP = {'north': (0, -1), 'south': (0, 1), 'west': (-1, 0), 'east': (1, 0)}
CENTRE = np.array([8.0, 8.0, 8.0])


def _turn(points: np.ndarray, degrees: float) -> np.ndarray:
    """Rotate block pixels clockwise (seen from above) around the block's vertical axis."""
    if not degrees % 360:
        return points
    return (points - CENTRE) @ rot_y(-degrees).T + CENTRE


def _tex(assets, ref: str):
    im = assets.texture(ref)
    return (im.width, im.height) if im is not None else None


# ---------------------------------------------------------------- chests

CHESTS = {'chest': 'normal', 'trapped_chest': 'trapped', 'ender_chest': 'ender', 'copper_chest': 'copper',
          'exposed_copper_chest': 'copper_exposed', 'weathered_copper_chest': 'copper_weathered',
          'oxidized_copper_chest': 'copper_oxidized'}


def chest(assets, short: str, props: dict, texture: str | None = None):
    base = texture or CHESTS[short.removeprefix('waxed_')]
    kind = props.get('type', 'single')
    if base == 'ender':
        kind = 'single'
    if kind == 'left':
        boxes = [((1, 0, 1), (15, 10, 14), (0, 19)), ((1, 9, 1), (15, 5, 14), (0, 0)), ((15, 7, 15), (1, 4, 1), (0, 0))]
    elif kind == 'right':
        boxes = [((0, 0, 1), (15, 10, 14), (0, 19)), ((0, 9, 1), (15, 5, 14), (0, 0)), ((0, 7, 15), (1, 4, 1), (0, 0))]
    else:
        boxes = [((1, 0, 1), (14, 10, 14), (0, 19)), ((1, 9, 1), (14, 5, 14), (0, 0)), ((7, 7, 15), (2, 4, 1), (0, 0))]
    ref = f'minecraft:entity/chest/{base}' + ('' if kind == 'single' else f'_{kind}')
    size = _tex(assets, ref)
    if size is None:
        return None
    yaw = YAW.get(props.get('facing', 'south'), 0)
    return entity_quads(boxes, ref, size, lambda p: _turn(p, yaw))


# ---------------------------------------------------------------- shulker boxes

def _facing_matrix(facing: str) -> np.ndarray:
    """Direction.getRotation(): turns 'up' into the given direction."""
    pi2 = 90.0
    return {
        'up': np.eye(3), 'down': rot_x(180),
        'north': rot_x(pi2) @ rot_y(0) @ rot_z(180), 'south': rot_x(pi2),
        'west': rot_x(pi2) @ rot_z(90), 'east': rot_x(pi2) @ rot_z(-90),
    }.get(facing, np.eye(3))


def shulker_box(assets, short: str, props: dict):
    colour = short.removesuffix('shulker_box').rstrip('_')
    ref = 'minecraft:entity/shulker/shulker' + (f'_{colour}' if colour else '')
    size = _tex(assets, ref)
    if size is None:
        return None
    m = _facing_matrix(props.get('facing', 'up'))

    def tr(p):
        q = np.stack([p[:, 0], 16 - p[:, 1], -p[:, 2]], axis=1)
        return q @ m.T + CENTRE
    boxes = [((-8, 8, -8), (16, 12, 16), (0, 0)), ((-8, 16, -8), (16, 8, 16), (0, 28))]
    return entity_quads(boxes, ref, size, tr)


# ---------------------------------------------------------------- banners

def banner(assets, short: str, props: dict):
    wall = short.endswith('_wall_banner')
    colour = short.removesuffix('_wall_banner' if wall else '_banner')
    base_ref = 'minecraft:entity/banner/banner_base'
    flag_ref = 'minecraft:entity/banner/base'
    size, flag_size = _tex(assets, base_ref), _tex(assets, flag_ref)
    if size is None or flag_size is None:
        return None
    k = 2 / 3
    if wall:
        yaw = YAW.get(props.get('facing', 'south'), 0)

        def tr(p):
            q = np.stack([p[:, 0] * k, -p[:, 1] * k - 5, -p[:, 2] * k - 7], axis=1)
            return _turn(q + np.array([8.0, -8 / 3, 8.0]), yaw) if yaw else q + np.array([8.0, -8 / 3, 8.0])
    else:
        yaw = int(props.get('rotation', '0') or 0) * 22.5

        def tr(p):
            q = np.stack([p[:, 0] * k, -p[:, 1] * k, -p[:, 2] * k], axis=1) + CENTRE
            return _turn(q, yaw)
    parts = [((-10, -32, -1), (20, 2, 2), (0, 42))]
    if not wall:
        parts.append(((-1, -30, -1), (2, 42, 2), (44, 0)))
    quads = entity_quads(parts, base_ref, size, tr)
    quads += entity_quads([((-10, -32, -2), (20, 40, 1), (0, 0))], flag_ref, flag_size, tr, tint=DYES.get(colour))
    return quads


# ---------------------------------------------------------------- heads and skulls

HEADS = {
    'skeleton': ('minecraft:entity/skeleton/skeleton', [((-4, -8, -4), (8, 8, 8), (0, 0))]),
    'wither_skeleton': ('minecraft:entity/skeleton/wither_skeleton', [((-4, -8, -4), (8, 8, 8), (0, 0))]),
    'zombie': ('minecraft:entity/zombie/zombie', [((-4, -8, -4), (8, 8, 8), (0, 0)), ((-4, -8, -4), (8, 8, 8), (32, 0), 0.25)]),
    'creeper': ('minecraft:entity/creeper/creeper', [((-4, -8, -4), (8, 8, 8), (0, 0))]),
    'player': ('minecraft:entity/player/wide/steve', [((-4, -8, -4), (8, 8, 8), (0, 0)), ((-4, -8, -4), (8, 8, 8), (32, 0), 0.25)]),
    'piglin': ('minecraft:entity/piglin/piglin', [((-5, -8, -4), (10, 8, 8), (0, 0))]),
}


def head(assets, short: str, props: dict):
    wall = '_wall_' in short
    kind = short.replace('_wall_skull', '').replace('_wall_head', '').replace('_skull', '').replace('_head', '')
    if kind not in HEADS:
        return None
    ref, boxes = HEADS[kind]
    size = _tex(assets, ref)
    if size is None:
        return None
    if wall:
        facing = props.get('facing', 'south')
        dx, dz = STEP.get(facing, (0, 1))
        offset = np.array([8 - dx * 4, 4.0, 8 - dz * 4])
        yaw = YAW.get(facing, 0)
    else:
        offset = np.array([8.0, 0.0, 8.0])
        yaw = int(props.get('rotation', '0') or 0) * 22.5
    turn = rot_y(-yaw) @ rot_y(180)

    def tr(p):
        q = np.stack([-p[:, 0], -p[:, 1], p[:, 2]], axis=1)
        return q @ turn.T + offset
    return entity_quads(boxes, ref, size, tr)


# ---------------------------------------------------------------- decorated pot, conduit, bell

def _posed(pivot, rx=0.0, ry=0.0, rz=0.0):
    """PartPose.offsetAndRotation: rotate (Z·Y·X, angles in degrees) then move to the pivot."""
    m = rot_z(rz) @ rot_y(ry) @ rot_x(rx)
    pivot = np.array(pivot, dtype=float)
    return lambda p: p @ m.T + pivot


def decorated_pot(assets, short: str, props: dict):
    base_ref, side_ref = 'minecraft:entity/decorated_pot/decorated_pot_base', 'minecraft:entity/decorated_pot/decorated_pot_side'
    base_size, side_size = _tex(assets, base_ref), _tex(assets, side_ref)
    if base_size is None or side_size is None:
        return None
    yaw = YAW.get(props.get('facing', 'south'), 0)
    quads = []
    neck = _posed((0, 37, 16), rx=180)
    quads += entity_quads([((4, 17, 4), (8, 3, 8), (0, 0), -0.1), ((5, 20, 5), (6, 1, 6), (0, 5))], base_ref, base_size, neck)
    quads += entity_quads([((0, 0, 0), (14, 0, 14), (-14, 13))], base_ref, base_size, _posed((1, 16, 1)))
    quads += entity_quads([((0, 0, 0), (14, 0, 14), (-14, 13))], base_ref, base_size, _posed((1, 0, 1)))
    for pivot, rot in (((15, 16, 1), (0, 0, 180)), ((1, 16, 1), (0, -90, 180)),
                       ((15, 16, 15), (0, 90, 180)), ((1, 16, 15), (180, 0, 0))):
        quads += entity_quads([((0, 0, 0), (14, 16, 0), (1, 0))], side_ref, side_size, _posed(pivot, *rot))
    if yaw:
        quads = [_turn_quad(q, yaw) for q in quads]
    return quads


def conduit(assets, short: str, props: dict):
    ref = 'minecraft:entity/conduit/base'
    size = _tex(assets, ref)
    if size is None:
        return None
    return entity_quads([((-3, -3, -3), (6, 6, 6), (0, 0))], ref, size, lambda p: p + CENTRE)


def bell_body(assets):
    ref = 'minecraft:entity/bell/bell_body'
    size = _tex(assets, ref)
    if size is None:
        return []
    return entity_quads([((5, 6, 5), (6, 7, 6), (0, 0)), ((4, 4, 4), (8, 2, 8), (0, 13))], ref, size, lambda p: p)


def _turn_quad(q: Quad, yaw: float) -> Quad:
    pts = _turn(np.array(q.pos) * 16, yaw) / 16
    face = direction_of(rot_y(-yaw) @ DIR_VEC[q.face])
    return Quad(tuple(tuple(round(float(c), 6) for c in p) for p in pts), q.uv, q.texture, q.tint, q.shade,
                q.cull, face)


# ---------------------------------------------------------------- fluids

def fluid(assets, short: str, props: dict, tint: int | None):
    still = 'minecraft:block/lava_still' if short == 'lava' else 'minecraft:block/water_still'
    if assets.texture(still) is None:
        return None
    level = int(props.get('level', '0') or 0) if short != 'bubble_column' else 0
    top = 16.0 if level >= 8 else (14.2 if level == 0 else max(2.0, (8 - level) / 9 * 16))
    faces = {d: {'texture': '#t', 'cullface': d} for d in ('down', 'north', 'south', 'west', 'east')}
    faces['up'] = {'texture': '#t', 'cullface': 'up'}
    if short != 'lava':
        for f in faces.values():
            f['tintindex'] = 0
    el = {'from': [0, 0, 0], 'to': [16, top, 16], 'faces': faces}
    return element_quads(el, lambda r: still, np.eye(3), False, lambda i: tint)


# ---------------------------------------------------------------- dispatch

def build(blocks, name: str, props: dict):
    """(quads, ambient occlusion) for blocks drawn by code, or None for normal blocks."""
    ns, _, short = name.partition(':')
    if ns != 'minecraft':
        return None
    a = blocks.a
    quads = None
    if short in ('water', 'lava', 'bubble_column'):
        from .blocks import WATER
        quads = fluid(a, short, props, None if short == 'lava' else WATER)
        if quads is not None:
            return quads, False
        return None
    if short.removeprefix('waxed_') in CHESTS:
        quads = chest(a, short, props)
    elif short.endswith('shulker_box'):
        quads = shulker_box(a, short, props)
    elif short.endswith('_banner'):
        quads = banner(a, short, props)
    elif short.endswith(('_skull', '_head')) and short not in ('piston_head',):
        quads = head(a, short, props)
    elif short == 'decorated_pot':
        quads = decorated_pot(a, short, props)
    elif short == 'conduit':
        quads = conduit(a, short, props)
    if quads is None:
        return None
    return quads, False


def extra(blocks, name: str, props: dict) -> list[Quad]:
    """Parts some JSON-model blocks get from code on top of their model."""
    if name == 'minecraft:bell':
        return bell_body(blocks.a)
    return []


def item_quads(blocks, model_type: dict) -> list[Quad] | None:
    """Quads of a 'minecraft:special' item model (chest, shulker box, banner, head...)."""
    t = str(model_type.get('type', '')).removeprefix('minecraft:')
    a = blocks.a
    if t == 'chest':
        tex = str(model_type.get('texture', 'minecraft:normal')).partition(':')[2] or 'normal'
        return chest(a, 'chest', {}, texture=tex)
    if t == 'shulker_box':
        tex = str(model_type.get('texture', 'minecraft:shulker')).partition(':')[2] or 'shulker'
        colour = tex.removeprefix('shulker').lstrip('_')
        return shulker_box(a, f'{colour}_shulker_box' if colour else 'shulker_box', {})
    if t == 'banner':
        return banner(a, f"{model_type.get('color', 'white')}_banner", {})
    if t == 'head':
        kind = str(model_type.get('kind', 'skeleton'))
        return head(a, f'{kind}_skull', {})
    if t == 'player_head':
        return head(a, 'player_head', {})
    if t == 'decorated_pot':
        return decorated_pot(a, 'decorated_pot', {})
    if t == 'conduit':
        return conduit(a, 'conduit', {})
    return None
