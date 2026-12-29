"""Minimum version, materials and the 3D preview data."""
import gzip
import json
import struct

import numpy as np

from kuramatic import mcdata, versions
from kuramatic.schematic import materials, preview
from kuramatic.schematic.analyze import analyze

from . import builders as b


def test_version_keys_and_labels():
    assert versions.key('1.21.4') < versions.key('1.21.10') < versions.key('26.1') < versions.key('26.3')
    assert versions.normalize(' 1.21.4+ ') == '1.21.4'
    assert versions.normalize('abc') is None
    assert versions.label('1.21.4', None) == '1.21.4+'
    assert versions.label('1.21.9', '1.21.9') == '1.21.9'
    assert versions.from_filename('{1.21.4+} Portal.nbt') == ('1.21.4', None)
    assert versions.from_filename('{1.21.9} Castle.nbt') == ('1.21.9', '1.21.9')


def test_saved_with():
    assert versions.saved_with(4189)['version'] == '1.21.4'
    assert versions.saved_with(1343)['version'] == '1.12.2'
    assert versions.saved_with(4190)['exact'] is False


def test_minimum_version_by_blocks():
    m = versions.minimum({'minecraft:stone': 10, 'minecraft:pale_oak_planks': 2, 'create:shaft': 3})
    assert m.version == '1.21.4'
    assert m.by == ['pale_oak_planks']
    assert m.mods == [('create', 3)]           # what makes an upload be refused


def test_modernize():
    assert mcdata.modernize('minecraft:grass', 3000) == 'minecraft:short_grass'
    assert mcdata.modernize('minecraft:grass', 4000) == 'minecraft:grass'        # after the rename: not a plant
    assert mcdata.modernize('minecraft:red_flower[type=poppy]', 1343) == 'minecraft:poppy'
    assert mcdata.legacy_numeric(38, 0) == 'minecraft:poppy'


def test_blocks_saved_without_properties_are_the_default_ones():
    assert mcdata.modernize('minecraft:oak_log', None) == 'minecraft:oak_log[axis=y]'
    assert mcdata.modernize('minecraft:oak_log[axis=x]', None) == 'minecraft:oak_log[axis=x]'
    assert mcdata.modernize('minecraft:stone', None) == 'minecraft:stone'
    stairs = mcdata.parse_state(mcdata.modernize('minecraft:oak_stairs[half=top]', None))[1]
    assert (stairs['half'], stairs['facing'], stairs['shape']) == ('top', 'north', 'straight')
    # made of six thin parts, one per side: none was picked, and it was drawn as a sheet
    assert mcdata.look(mcdata.modernize('minecraft:red_mushroom_block', None)).box == mcdata.FULL


def test_materials_rules():
    counts = {
        'minecraft:red_bed[facing=north,occupied=false,part=foot]': 1,
        'minecraft:red_bed[facing=north,occupied=false,part=head]': 1,
        'minecraft:oak_door[facing=north,half=lower,hinge=left,open=false,powered=false]': 1,
        'minecraft:oak_door[facing=north,half=upper,hinge=left,open=false,powered=false]': 1,
        'minecraft:stone_slab[type=double,waterlogged=false]': 3,
        'minecraft:water[level=0]': 2,
        'minecraft:water[level=3]': 5,
        'minecraft:potted_poppy': 1,
        'minecraft:wall_torch[facing=east]': 4,
        'minecraft:candle[candles=3,lit=false,waterlogged=false]': 1,
        'minecraft:command_block[conditional=false,facing=up]': 1,
    }
    got = {m['item']: m for m in materials.material_list(counts)}
    assert got['minecraft:red_bed']['count'] == 1 and got['minecraft:red_bed']['stack'] == 1
    assert got['minecraft:oak_door']['count'] == 1
    assert got['minecraft:stone_slab']['count'] == 6
    assert got['minecraft:water_bucket']['count'] == 2           # flowing water is not counted
    assert got['minecraft:flower_pot']['count'] == 1 and got['minecraft:poppy']['count'] == 1
    assert got['minecraft:torch']['count'] == 4
    assert got['minecraft:candle']['count'] == 3
    assert got['minecraft:command_block']['creative'] is True


def test_creative_detection_is_exact():
    assert materials.is_creative('minecraft:light') and materials.is_creative('create:creative_fluid_tank')
    assert not materials.is_creative('minecraft:light_blue_stained_glass')
    assert not materials.is_creative('minecraft:lightning_rod')


def _decode(gz: bytes):
    """-> header, quad table (nq x 28 floats), instance arrays x, y, z, quad, ao, flags."""
    raw = gzip.decompress(gz)
    assert raw[:4] == b'KRV3'
    hlen = struct.unpack('<I', raw[4:8])[0]
    header = json.loads(raw[8:8 + hlen])
    off = 8 + hlen
    quads = np.frombuffer(raw, '<f4', header['quads'] * 28, off).reshape(-1, 28)
    off += quads.nbytes
    n = header['count']
    arrs = []
    for dt, size in (('<u2', 2), ('<u2', 2), ('<u2', 2), ('<u2', 2), (np.uint8, 1), (np.uint8, 1)):
        arrs.append(np.frombuffer(raw, dt, n, off))
        off += size * n
    assert raw[off:off + 8] == b'\x89PNG\r\n\x1a\n' and len(raw) - off == header['atlas']['bytes']
    return header, quads, arrs


def _faces(quads, q):
    return quads[q.astype(int), 3].astype(int)


def test_preview_hides_inner_faces():
    # a solid 3x3x3 stone cube: only the 54 outer faces are visible; the tops hidden by the
    # block above are kept, flagged, for when the view is cut at that layer
    keys = np.arange(27, dtype=np.int64)
    states = np.zeros(27, np.int32)
    header, quads, (x, y, z, q, ao, flags) = _decode(preview.build((3, 3, 3), keys, states, ['minecraft:stone']))
    visible = flags == 0
    assert int(visible.sum()) == 54
    covered = flags == preview.COVERED
    assert int(covered.sum()) == 18                                   # layers 0 and 1, 9 blocks each
    assert set(_faces(quads, q[covered]).tolist()) == {3}             # only top faces
    assert not header['textured']


def test_ambient_occlusion_darkens_corners_next_to_walls():
    # a 3x1 floor with one block on top of its left end: the middle floor block's top face
    # is darker on its two corners next to that block, the right one is fully lit
    sx, sy, sz = 3, 2, 1
    keys = np.array([0, 1, 2, sx * sz], dtype=np.int64)
    header, quads, (x, y, z, q, ao, flags) = _decode(
        preview.build((sx, sy, sz), keys, np.zeros(4, np.int32), ['minecraft:stone']))
    tops = {}
    for i in np.nonzero((_faces(quads, q) == 3) & (flags == 0))[0]:
        corner_x = quads[int(q[i]), [0, 4, 8, 12]]                     # x of the quad's 4 corners
        tops[int(x[i])] = {(float(cx), (int(ao[i]) >> (2 * k)) & 3) for k, cx in enumerate(corner_x)}
    assert tops[1] == {(0.0, 1), (1.0, 0)}
    assert tops[2] == {(0.0, 0), (1.0, 0)}


def test_preview_glass_wall_and_plants():
    pal = ['minecraft:glass', 'minecraft:poppy']
    keys = np.array([0, 1, 2], dtype=np.int64)          # glass, glass, poppy in a row
    states = np.array([0, 0, 1], dtype=np.int32)
    header, quads, (x, y, z, q, ao, flags) = _decode(preview.build((3, 1, 1), keys, states, pal))
    faces = {}
    for i in range(header['count']):
        faces.setdefault(int(x[i]), []).append(int(_faces(quads, q[i:i + 1])[0]))
    assert 1 not in faces[0] and 0 not in faces[1]              # glass-glass faces culled
    assert len(faces[2]) == 4                                   # the poppy: two crossed planes, both sides
    glass_modes = {int(quads[int(k), 27]) for k in q[x < 2]}
    assert glass_modes == {2}                                   # glass is see-through


def test_full_analysis_info():
    data = b.structure((2, 2, 1), ['minecraft:pale_oak_planks', 'minecraft:stone'],
                       [((0, 0, 0), 0), ((1, 0, 0), 1), ((0, 1, 0), 1)], data_version=4189, author='Builder')
    a = analyze(data, '{1.21.4+} Test build.nbt')
    i = a.info
    assert i['format'] == 'nbt' and i['size'] == [2, 2, 1] and i['blocks'] == 3
    assert i['min_version']['version'] == '1.21.4'
    assert i['filename_version'] == ('1.21.4', None)
    assert i['author'] == 'Builder'
    assert i['saved_with']['version'] == '1.21.4'
    assert a.preview is not None
