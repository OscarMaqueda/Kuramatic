"""Turning Minecraft model elements into textured quads.

Coordinates are in model pixels (a block is 0-16) until the very end. Everything follows
the game's own conventions (FaceInfo vertex order, BlockElement default UVs, BlockFaceUV
rotation, BlockModelRotation for blockstate x/y and ModelPart.Cube for entity models), so
textures land exactly where Minecraft puts them.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

# direction indices shared with the preview builder and the viewer
WEST, EAST, DOWN, UP, NORTH, SOUTH = range(6)
DIR_INDEX = {'west': WEST, 'east': EAST, 'down': DOWN, 'up': UP, 'north': NORTH, 'south': SOUTH}
DIR_VEC = np.array([(-1, 0, 0), (1, 0, 0), (0, -1, 0), (0, 1, 0), (0, 0, -1), (0, 0, 1)], dtype=float)
OPPOSITE = [EAST, WEST, UP, DOWN, SOUTH, NORTH]
# Minecraft's directional shading of block faces
WORLD_SHADE = [0.6, 0.6, 0.5, 1.0, 0.8, 0.8]


@dataclass(frozen=True)
class Quad:
    pos: tuple        # 4 corners (x, y, z) in block units (0-1), in Minecraft's vertex order
    uv: tuple         # 4 corners (u, v), 0-1 across the whole texture
    texture: str      # resource id, e.g. 'minecraft:block/stone'
    tint: int | None  # RGB multiplier
    shade: bool       # receives directional shading
    cull: int | None  # hidden when the neighbour on that side covers it
    face: int         # nearest axis of the normal (for shading and ambient occlusion)


def direction_of(normal) -> int:
    n = np.asarray(normal, dtype=float)
    a = int(np.argmax(np.abs(n)))
    return (WEST, DOWN, NORTH)[a] if n[a] < 0 else (EAST, UP, SOUTH)[a]


def is_axis_aligned(normal, tol=1e-4) -> bool:
    n = np.abs(np.asarray(normal, dtype=float))
    return float(n.max()) > 1 - tol


# ---------------------------------------------------------------- rotations

def rot_x(deg: float) -> np.ndarray:
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])


def rot_y(deg: float) -> np.ndarray:
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def rot_z(deg: float) -> np.ndarray:
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


def snap(m: np.ndarray) -> np.ndarray:
    """Remove float noise from multiples of 90 degrees."""
    r = np.round(m)
    return np.where(np.abs(m - r) < 1e-9, r, m)


def blockstate_rotation(x: int, y: int) -> np.ndarray:
    """'x' then 'y' of a blockstate variant: clockwise, as BlockModelRotation does."""
    return snap(rot_y(-y) @ rot_x(-x))


def euler_xyz(rx: float, ry: float, rz: float) -> np.ndarray:
    """JOML rotationXYZ (display transforms): Z first, then Y, then X."""
    return rot_x(rx) @ rot_y(ry) @ rot_z(rz)


# ---------------------------------------------------------------- block model elements

def _face_corners(f, t):
    """FaceInfo: the 4 corners of each face of a box, in the game's vertex order."""
    (x0, y0, z0), (x1, y1, z1) = f, t
    return {
        'down': [(x0, y0, z1), (x0, y0, z0), (x1, y0, z0), (x1, y0, z1)],
        'up': [(x0, y1, z0), (x0, y1, z1), (x1, y1, z1), (x1, y1, z0)],
        'north': [(x1, y1, z0), (x1, y0, z0), (x0, y0, z0), (x0, y1, z0)],
        'south': [(x0, y1, z1), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1)],
        'west': [(x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1)],
        'east': [(x1, y1, z1), (x1, y0, z1), (x1, y0, z0), (x1, y1, z0)],
    }


def default_uv(face: str, f, t):
    """BlockElement.uvsByFace: the UV rectangle used when a face gives none."""
    (x0, y0, z0), (x1, y1, z1) = f, t
    return {
        'down': (x0, 16 - z1, x1, 16 - z0),
        'up': (x0, z0, x1, z1),
        'north': (16 - x1, 16 - y1, 16 - x0, 16 - y0),
        'south': (x0, 16 - y1, x1, 16 - y0),
        'west': (z0, 16 - y1, z1, 16 - y0),
        'east': (16 - z1, 16 - y1, 16 - z0, 16 - y0),
    }[face]


def world_uv(face: int, p) -> tuple[float, float]:
    """UV of a point for a face pointing `face`, as if the texture were pinned to the world
    (used for uvlock)."""
    x, y, z = p
    return [(z, 16 - y), (16 - z, 16 - y), (x, 16 - z), (x, z), (16 - x, 16 - y), (x, 16 - y)][face]


def corner_uvs(uv, rotation: int):
    """BlockFaceUV: UV of each vertex of a face, with the face's own 0/90/180/270 rotation."""
    u0, v0, u1, v1 = uv
    out = []
    shift = (rotation // 90) % 4
    for i in range(4):
        s = (i + shift) % 4
        out.append((u0 if s in (0, 1) else u1, v0 if s in (0, 3) else v1))
    return out


def element_rotation(rot: dict | None):
    """Matrix, origin and rescale of an element's own rotation (one axis or x/y/z angles)."""
    if not rot:
        return None
    origin = np.array(rot.get('origin', (8, 8, 8)), dtype=float)
    if 'axis' in rot:
        angle = float(rot.get('angle', 0))
        axis = rot['axis']
        m = {'x': rot_x, 'y': rot_y, 'z': rot_z}.get(axis, rot_y)(angle)
        scale = np.ones(3)
        if rot.get('rescale') and angle:
            k = 1 / math.cos(math.radians(abs(angle)))
            scale = np.array([1.0 if axis == 'x' else k, 1.0 if axis == 'y' else k, 1.0 if axis == 'z' else k])
        return m, origin, scale
    angles = [float(rot.get(a, 0)) for a in 'xyz']
    if not any(angles):
        return None
    return euler_xyz(*angles), origin, np.ones(3)


def element_quads(el: dict, resolve_texture, block_rot: np.ndarray, uvlock: bool, tint_for, shade_default=True):
    """Quads of one model element. `resolve_texture('#side')` gives a resource id or None,
    `tint_for(tintindex)` an RGB or None."""
    f = tuple(float(v) for v in el.get('from', (0, 0, 0)))
    t = tuple(float(v) for v in el.get('to', (16, 16, 16)))
    corners = _face_corners(f, t)
    erot = element_rotation(el.get('rotation'))
    shade = bool(el.get('shade', shade_default))
    centre = np.array([8.0, 8.0, 8.0])
    out = []
    for fname, face in (el.get('faces') or {}).items():
        if fname not in DIR_INDEX or not isinstance(face, dict):
            continue
        tex = resolve_texture(face.get('texture', ''))
        if not tex:
            continue
        pts = np.array(corners[fname], dtype=float)
        normal = DIR_VEC[DIR_INDEX[fname]].copy()
        if erot is not None:
            m, origin, scale = erot
            pts = (pts - origin) @ m.T * scale + origin
            normal = m @ normal
        pts = (pts - centre) @ block_rot.T + centre
        normal = block_rot @ normal
        face_dir = direction_of(normal)
        if uvlock and is_axis_aligned(normal):
            uvs = [world_uv(face_dir, p) for p in pts]
        else:
            uv = face.get('uv') or default_uv(fname, f, t)
            uvs = corner_uvs(tuple(float(v) for v in uv), int(face.get('rotation', 0) or 0))
        cull = face.get('cullface')
        cull_dir = None
        if cull in DIR_INDEX:
            cull_dir = direction_of(block_rot @ DIR_VEC[DIR_INDEX[cull]])
        ti = face.get('tintindex')
        tint = tint_for(int(ti)) if ti is not None else None
        out.append(Quad(tuple(tuple(round(float(c) / 16, 6) for c in p) for p in pts),
                        tuple((float(u) / 16, float(v) / 16) for u, v in uvs), tex, tint, shade, cull_dir, face_dir))
    return out


# ---------------------------------------------------------------- entity models (ModelPart.Cube)

def cube_faces(origin, size, tex_off, inflate: float = 0.0, mirror: bool = False):
    """The 6 faces of an entity-model box, exactly as ModelPart.Cube builds them:
    [(direction, 4 corners in model pixels, 4 UVs in texture pixels)]."""
    x, y, z = origin
    w, h, d = size
    u, v = tex_off
    x0, y0, z0 = x - inflate, y - inflate, z - inflate
    x1, y1, z1 = x + w + inflate, y + h + inflate, z + d + inflate
    if mirror:
        x0, x1 = x1, x0
    p000, p100, p110, p010 = (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0)
    p001, p101, p111, p011 = (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)
    l, m, n, o = u, u + d, u + d + w, u + d + w + w
    p, q = u + d + w + d, u + d + w + d + w
    r, s, tt = v, v + d, v + d + h
    faces = [
        (DOWN, [p101, p001, p000, p100], (m, r, n, s)),
        (UP, [p110, p010, p011, p111], (n, s, o, r)),
        (WEST, [p000, p001, p011, p010], (l, s, m, tt)),
        (NORTH, [p100, p000, p010, p110], (m, s, n, tt)),
        (EAST, [p101, p100, p110, p111], (n, s, p, tt)),
        (SOUTH, [p001, p101, p111, p011], (p, s, q, tt)),
    ]
    out = []
    for direction, pts, (u1, v1, u2, v2) in faces:
        uvs = [(u2, v1), (u1, v1), (u1, v2), (u2, v2)]
        if mirror:
            uvs = [(u1, v1), (u2, v1), (u2, v2), (u1, v2)]
            if direction in (WEST, EAST):
                direction = EAST if direction == WEST else WEST
        out.append((direction, pts, uvs))
    return out


def entity_quads(boxes, texture: str, tex_size, transform, tint=None, shade=True):
    """Quads of entity-model boxes. `transform(points Nx3 in model pixels)` -> block pixels.
    boxes: [(origin, size, tex_off, inflate)]"""
    out = []
    for box in boxes:
        origin, size, tex_off = box[0], box[1], box[2]
        inflate = box[3] if len(box) > 3 else 0.0
        centre_model = np.array(origin, dtype=float) + np.array(size, dtype=float) / 2
        centre = transform(centre_model[None, :])[0]
        for direction, pts, uvs in cube_faces(origin, size, tex_off, inflate):
            if 0 in (size[0], size[1], size[2]) and direction in _flat_hidden(size):
                continue
            wp = transform(np.array(pts, dtype=float))
            face_centre = wp.mean(axis=0)
            normal = face_centre - centre
            if not np.any(np.abs(normal) > 1e-6):
                # a flat box: use the plane's normal
                n = np.cross(wp[1] - wp[0], wp[3] - wp[0])
                normal = n if np.linalg.norm(n) > 1e-9 else DIR_VEC[direction]
            out.append(Quad(tuple(tuple(round(float(c) / 16, 6) for c in pt) for pt in wp),
                            tuple((float(a) / tex_size[0], float(b) / tex_size[1]) for a, b in uvs),
                            texture, tint, shade, None, direction_of(normal)))
    return out


def _flat_hidden(size):
    """Faces with no area on a zero-thickness box."""
    w, h, d = size
    hidden = set()
    if w == 0:
        hidden |= {DOWN, UP, NORTH, SOUTH}
    if h == 0:
        hidden |= {WEST, EAST, NORTH, SOUTH}
    if d == 0:
        hidden |= {DOWN, UP, WEST, EAST}
    return hidden
