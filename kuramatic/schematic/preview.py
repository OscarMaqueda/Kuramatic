"""Build the compact data the browser's 3D viewer draws (format 3, real textures).

Every block state becomes textured quads: from the Minecraft models and textures the
administrator imported (kuramatic/mcassets), otherwise from Kuramatic's colour table.
A quad is dropped when the neighbour on its cull side covers it (a full opaque face, or the
same see-through block, like the inside of a glass wall). Top faces hidden only by the
block above are kept but flagged, so the viewer can show them when the build is cut at
that layer. Blocks the game varies at random (stone, grass, sand rotations) get a
variant per position, like in game.

Faces on the block's boundary get Minecraft-style ambient occlusion: each corner is
darkened by the full blocks around it (0-3), as the game's smooth lighting does.

File layout (little endian, gzip-compressed on disk):
    b'KRV3' | u32 header length | header JSON | padding to 4
    f32 quads[nq * 28]      7 RGBA texels per quad:
                            0-3  corner xyz (block units) + [face direction in texel 0]
                            4    atlas uv (pixels) of corners 0 and 1
                            5    atlas uv of corners 2 and 3
                            6    shade, tint RGB, average colour RGB (packed as floats), mode
    u16 x[n] | u16 y[n] | u16 z[n] | u16 quad[n] | u8 ao[n] | u8 flags[n]
    atlas PNG (header.atlas.bytes)
mode: 0 opaque, 1 cut-out, 2 translucent. flags bit 0: top face only shown when cut there.
ao: 2 bits per corner, in the quad's corner order.
"""
from __future__ import annotations

import gzip
import io
import json
import struct

import numpy as np
from PIL import Image

from ..mcassets import fallback
from ..mcassets.geometry import OPPOSITE, UP, WORLD_SHADE

VERSION = 4                # goes up when the views already stored must be built again
MAX_INSTANCES = 4_000_000
MAX_QUADS = 65_535
COVERED = 1

# per face: normal, tangent for u (with the sign used at u=0, u=1), tangent for v
_X, _Y, _Z = np.array([1, 0, 0]), np.array([0, 1, 0]), np.array([0, 0, 1])
FACES = [
    (-_X, _Z, (-1, 1), _Y, (-1, 1)),
    (_X, _Z, (1, -1), _Y, (-1, 1)),
    (-_Y, _X, (-1, 1), _Z, (1, -1)),
    (_Y, _X, (-1, 1), _Z, (-1, 1)),
    (-_Z, _X, (1, -1), _Y, (-1, 1)),
    (_Z, _X, (-1, 1), _Y, (-1, 1)),
]


class _Grid:
    """Answers "is there a full block at (x, y, z)?" for whole arrays of positions."""

    def __init__(self, size, keys, solid):
        self.sx, self.sy, self.sz = size
        self.keys, self.solid, self.n = keys, solid, keys.size

    def solid_at(self, x, y, z):
        valid = (x >= 0) & (x < self.sx) & (y >= 0) & (y < self.sy) & (z >= 0) & (z < self.sz)
        nk = (y * self.sz + z) * self.sx + x
        pos = np.searchsorted(self.keys, nk)
        pos_c = np.minimum(pos, self.n - 1)
        return valid & (pos < self.n) & (self.keys[pos_c] == nk) & self.solid[pos_c]


def _ambient_occlusion(grid: _Grid, x, y, z, face: int) -> np.ndarray:
    normal, tu, su, tv, sv = FACES[face]
    out = np.zeros(x.size, dtype=np.uint8)
    bx, by, bz = x + normal[0], y + normal[1], z + normal[2]
    for v in (0, 1):
        for u in (0, 1):
            du, dv = tu * su[u], tv * sv[v]
            s1 = grid.solid_at(bx + du[0], by + du[1], bz + du[2])
            s2 = grid.solid_at(bx + dv[0], by + dv[1], bz + dv[2])
            c = grid.solid_at(bx + du[0] + dv[0], by + du[1] + dv[1], bz + du[2] + dv[2])
            dark = np.where(s1 & s2, 3, s1.astype(np.uint8) + s2 + c).astype(np.uint8)
            out |= dark << (2 * (u + 2 * v))
    return out


def _corner_map(q) -> list[int] | None:
    """For a quad lying on a side of the block: which of that side's 4 corners
    (k = u + 2v, as in FACES) each of its vertices sits at."""
    f = q.face
    normal, tu, su, tv, sv = FACES[f]
    axis = int(np.argmax(np.abs(normal)))
    plane = 1.0 if normal[axis] > 0 else 0.0
    out = []
    for p in q.pos:
        if abs(p[axis] - plane) > 1e-3:
            return None
        cu, cv = float(np.dot(p, np.abs(tu))), float(np.dot(p, np.abs(tv)))
        u = su.index(1 if cu > 0.5 else -1)
        v = sv.index(1 if cv > 0.5 else -1)
        out.append(u + 2 * v)
    return out


def _alternatives(state: str, blocks):
    if blocks is not None:
        alts = blocks.alternatives(state)
        if any(rm.quads for _, rm in alts):
            return alts
    fb = fallback.model(state)
    return [(1, fb)]


def _texture(ref: str, blocks) -> Image.Image:
    im = None
    if ref.startswith(fallback.PREFIX):
        im = fallback.texture(ref)
    elif blocks is not None:
        im = blocks.a.texture(ref)
    if im is None:
        im = Image.new('RGBA', (16, 16), (140, 140, 150, 255))
    return im


def _texture_mode(ref: str, blocks) -> int:
    if ref.startswith(fallback.PREFIX):
        return fallback.texture_info(ref)[0]
    if blocks is not None:
        return max(0, blocks.texture_info(ref)[0])
    return 0


class _Atlas:
    """Packs the textures a build uses into one image (1 px extruded border each)."""

    def __init__(self, refs: list[str], blocks):
        self.images = {r: _texture(r, blocks) for r in refs}
        items = sorted(refs, key=lambda r: (-self.images[r].height, -self.images[r].width, r))
        area = sum((im.width + 2) * (im.height + 2) for im in self.images.values())
        width = 256
        while width * width < area * 1.3 and width < 4096:
            width *= 2
        self.place = {}
        x = y = row_h = 0
        for r in items:
            im = self.images[r]
            w, h = im.width + 2, im.height + 2
            if x + w > width:
                x, y, row_h = 0, y + row_h, 0
            self.place[r] = (x + 1, y + 1, im.width, im.height)
            x += w
            row_h = max(row_h, h)
        height = max(1, y + row_h)
        self.size = (width, height)
        canvas = Image.new('RGBA', (width, height), (0, 0, 0, 0))
        for r, (px, py, w, h) in self.place.items():
            im = self.images[r]
            padded = Image.new('RGBA', (w + 2, h + 2))
            padded.paste(im, (1, 1))
            padded.paste(im.crop((0, 0, w, 1)), (1, 0))
            padded.paste(im.crop((0, h - 1, w, h)), (1, h + 1))
            col = padded.crop((1, 0, 2, h + 2))
            padded.paste(col, (0, 0))
            col = padded.crop((w, 0, w + 1, h + 2))
            padded.paste(col, (w + 1, 0))
            canvas.paste(padded, (px - 1, py - 1))
        self.image = canvas
        self.avg = {}
        for r, im in self.images.items():
            a = np.asarray(im, dtype=np.float32)
            wsum = a[..., 3].sum()
            if wsum <= 0:
                self.avg[r] = (128, 128, 128)
            else:
                rgb = (a[..., :3] * a[..., 3:4]).sum(axis=(0, 1)) / wsum
                self.avg[r] = tuple(int(c) for c in rgb)

    def png(self) -> bytes:
        buf = io.BytesIO()
        self.image.save(buf, 'PNG', compress_level=6)
        return buf.getvalue()


def _pack_rgb(c) -> float:
    r, g, b = c
    return float((int(r) << 16) | (int(g) << 8) | int(b))


def build(size: tuple[int, int, int], keys: np.ndarray, states: np.ndarray,
          palette: list[str], blocks=None) -> bytes | None:
    """`palette` holds modern block states and `states` index into it; `blocks` resolves
    them against imported assets (None: colour table only). Returns gzip bytes, or None
    when there is nothing to show or the build is too big for a browser."""
    sx, sy, sz = size
    # far more blocks than a browser can draw: give up before allocating anything for them
    if max(size) > 65535 or keys.size == 0 or keys.size > 8 * MAX_INSTANCES:
        return None
    order = np.argsort(keys, kind='stable')
    keys, states = keys[order], states[order].astype(np.int64)
    n = keys.size
    x = (keys % sx).astype(np.int64)
    z = ((keys // sx) % sz).astype(np.int64)
    y = (keys // (sx * sz)).astype(np.int64)

    # ---- render models: every palette entry, with its random alternatives
    models: list = []
    first = np.zeros(len(palette), dtype=np.int64)
    weights: list[list[int]] = []
    names: dict[str, int] = {}
    model_name: list[int] = []
    for i, st in enumerate(palette):
        alts = _alternatives(st, blocks)
        first[i] = len(models)
        weights.append([w for w, _ in alts])
        nm = names.setdefault(st.partition('[')[0], len(names))
        for _, rm in alts:
            models.append(rm)
            model_name.append(nm)
    rs = first[states].copy()
    pos_hash = ((x * 3129871) ^ (z * 116129781) ^ (y * 2654435761)) & 0x7FFFFFFF
    for i, w in enumerate(weights):
        if len(w) > 1:
            sel = np.nonzero(states == i)[0]
            cum = np.cumsum(w)
            rs[sel] += np.searchsorted(cum, pos_hash[sel] % cum[-1], side='right')
    nm_of = np.array(model_name, dtype=np.int64)
    occ = np.array([rm.occludes if rm else 0 for rm in models], dtype=np.int64)
    full = np.array([bool(rm and rm.full) for rm in models], dtype=bool)
    glassy = np.array([bool(rm and rm.glassy) for rm in models], dtype=bool)

    # ---- neighbours on each side
    layer = sx * sz
    sides = [(x > 0, -1), (x < sx - 1, 1), (y > 0, -layer), (y < sy - 1, layer), (z > 0, -sx), (z < sz - 1, sx)]
    hides = np.zeros((6, n), dtype=bool)
    same = np.zeros((6, n), dtype=bool)
    for d, (valid, delta) in enumerate(sides):
        nk = keys + delta
        pos = np.searchsorted(keys, nk)
        pos_c = np.minimum(pos, n - 1)
        found = valid & (pos < n) & (keys[pos_c] == nk)
        nrs = rs[pos_c]
        hides[d] = found & (((occ[nrs] >> OPPOSITE[d]) & 1) == 1)
        same[d] = found & (nm_of[nrs] == nm_of[rs])
    grid = _Grid(size, keys, full[rs])

    # ---- emit visible quads
    by_model = np.argsort(rs, kind='stable')
    bounds = np.searchsorted(rs[by_model], np.arange(len(models) + 1))
    table: list = []
    chunks = []            # (block indices, quad id, flags, face for AO or -1, corner map)
    need_ao = np.zeros((6, n), dtype=bool)
    total = 0
    for r, rm in enumerate(models):
        idx = by_model[bounds[r]:bounds[r + 1]]
        if idx.size == 0 or rm is None or not rm.quads:
            continue
        for q in rm.quads:
            if len(table) >= MAX_QUADS:
                return None
            qid = len(table)
            table.append(q)
            if q.cull is None:
                vis, covered = idx, idx[:0]
            else:
                hidden = hides[q.cull][idx] | (glassy[r] & same[q.cull][idx])
                vis = idx[~hidden]
                covered = idx[hidden] if q.cull == UP else idx[:0]
            cmap = _corner_map(q) if (rm.ao and q.cull is not None) else None
            if vis.size:
                chunks.append((vis, qid, 0, q.face if cmap else -1, cmap))
                if cmap:
                    need_ao[q.face, vis] = True
            if covered.size:
                chunks.append((covered, qid, COVERED, -1, None))
            total += vis.size + covered.size
            if total > MAX_INSTANCES:
                return None
    if total == 0:
        return None

    face_ao = np.zeros((6, n), dtype=np.uint8)
    for f in range(6):
        idx = np.nonzero(need_ao[f])[0]
        if idx.size:
            face_ao[f, idx] = _ambient_occlusion(grid, x[idx], y[idx], z[idx], f)

    xs, ys, zs, qs, aos, fls = [], [], [], [], [], []
    for idx, qid, flag, f, cmap in chunks:
        xs.append(x[idx])
        ys.append(y[idx])
        zs.append(z[idx])
        qs.append(np.full(idx.size, qid, dtype=np.uint16))
        fls.append(np.full(idx.size, flag, dtype=np.uint8))
        if f >= 0:
            src = face_ao[f, idx].astype(np.uint16)
            ao = np.zeros(idx.size, dtype=np.uint16)
            for i, k in enumerate(cmap):
                ao |= ((src >> (2 * k)) & 3) << (2 * i)
            aos.append(ao.astype(np.uint8))
        else:
            aos.append(np.zeros(idx.size, dtype=np.uint8))

    # ---- textures and the quad table
    refs = sorted({q.texture for q in table})
    atlas = _Atlas(refs, blocks)
    modes = {r: _texture_mode(r, blocks) for r in refs}
    qt = np.zeros((len(table), 28), dtype=np.float32)
    for i, q in enumerate(table):
        for c in range(4):
            qt[i, c * 4:c * 4 + 3] = q.pos[c]
        qt[i, 3] = q.face
        px, py, w, h = atlas.place[q.texture]
        uv = [(px + u * w, py + v * h) for u, v in q.uv]
        qt[i, 16:24] = [uv[0][0], uv[0][1], uv[1][0], uv[1][1], uv[2][0], uv[2][1], uv[3][0], uv[3][1]]
        tint = q.tint if q.tint is not None else 0xFFFFFF
        avg = atlas.avg[q.texture]
        tr, tg, tb = (tint >> 16) & 255, (tint >> 8) & 255, tint & 255
        avg_t = (avg[0] * tr // 255, avg[1] * tg // 255, avg[2] * tb // 255)
        shade = WORLD_SHADE[q.face] if q.shade else 1.0
        qt[i, 24:28] = [shade, _pack_rgb((tr, tg, tb)), _pack_rgb(avg_t), modes[q.texture]]
    png = atlas.png()

    header = json.dumps({
        'v': VERSION, 'size': [sx, sy, sz], 'count': int(total), 'quads': len(table), 'blocks': int(n),
        'textured': blocks is not None, 'atlas': {'w': atlas.size[0], 'h': atlas.size[1], 'bytes': len(png)},
    }, separators=(',', ':')).encode()
    header += b' ' * (-len(header) % 4)
    cat = np.concatenate
    body = b''.join([
        b'KRV3', struct.pack('<I', len(header)), header, qt.astype('<f4').tobytes(),
        cat(xs).astype('<u2').tobytes(), cat(ys).astype('<u2').tobytes(), cat(zs).astype('<u2').tobytes(),
        cat(qs).astype('<u2').tobytes(), cat(aos).astype(np.uint8).tobytes(), cat(fls).astype(np.uint8).tobytes(),
        png,
    ])
    return gzip.compress(body, compresslevel=6, mtime=0)


def stats(data: bytes) -> dict:
    """Header of a built preview (for tests and logs)."""
    raw = gzip.decompress(data)
    hlen = struct.unpack('<I', raw[4:8])[0]
    return json.loads(raw[8:8 + hlen])
