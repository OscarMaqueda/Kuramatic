"""Readers for .litematic, .schem, .schematic and .nbt, on hand-built files."""
import struct

import numpy as np
import pytest

from kuramatic.schematic import formats, nbt
from kuramatic.schematic.analyze import analyze

from . import builders as b


def blocks_by_pos(p: formats.Parsed) -> dict[tuple[int, int, int], str]:
    sx, _, sz = p.size
    out = {}
    for k, s in zip(p.keys.tolist(), p.states.tolist()):
        out[(k % sx, k // (sx * sz), (k // sx) % sz)] = p.palette[s]
    return out


def test_nbt_roundtrip_and_fast_block_list():
    data = b.structure((2, 1, 1), ['minecraft:stone', 'minecraft:chest[facing=north]'],
                       [((0, 0, 0), 0), ((1, 0, 0), 1)], with_nbt={1})
    _, root = nbt.read(data)
    assert isinstance(root['blocks'], nbt.BlockList)
    assert root['blocks'].pos.tolist() == [[0, 0, 0], [1, 0, 0]]
    assert root['blocks'].with_nbt == 1
    _, slow = nbt.read(data, fast_blocks=False)
    assert slow['blocks'][1]['nbt']['id'] == 'minecraft:chest'


def test_litematic_bits_straddle_longs():
    # 7 states -> 3 bits per entry; entry 21 uses bits 63..65 and spans two longs
    pal = ['minecraft:air', 'minecraft:stone', 'minecraft:dirt', 'minecraft:oak_planks',
           'minecraft:glass', 'minecraft:gold_block', 'minecraft:diamond_block']
    cells = [(i % 6) + 1 for i in range(25)]
    p = formats.read(b.litematic([{'pos': (0, 0, 0), 'size': (5, 1, 5), 'palette': pal, 'blocks': cells}]))
    assert p.format == 'litematic' and p.size == (5, 1, 5)
    got = blocks_by_pos(p)
    for i, v in enumerate(cells):
        x, z = i % 5, i // 5
        assert got[(x, 0, z)] == pal[v], i
    assert p.name == 'Test' and p.author == 'Alex' and p.data_version == 4189


def test_litematic_regions_and_negative_size():
    a = {'pos': (0, 0, 0), 'size': (2, 1, 1), 'palette': ['minecraft:air', 'minecraft:stone'], 'blocks': [1, 1]}
    # negative size: the region grows towards -x from x=5, i.e. covers x = 4 and 5
    c = {'pos': (5, 0, 0), 'size': (-2, 1, 1), 'palette': ['minecraft:air', 'minecraft:glass'], 'blocks': [1, 0]}
    p = formats.read(b.litematic([a, c]))
    assert p.size == (6, 1, 1) and p.regions == 2
    got = blocks_by_pos(p)
    assert got == {(0, 0, 0): 'minecraft:stone', (1, 0, 0): 'minecraft:stone', (4, 0, 0): 'minecraft:glass'}


def test_sponge_v2_multibyte_varints():
    pal = ['minecraft:air'] + [f'minecraft:redstone_wire[power={i % 16},north={i}]' for i in range(1, 140)]
    cells = list(range(140))
    p = formats.read(b.schem_v2((140, 1, 1), pal, cells))
    assert p.format == 'schem' and p.size == (140, 1, 1)
    got = blocks_by_pos(p)
    assert len(got) == 139                                   # index 0 is air
    assert got[(130, 0, 0)].startswith('minecraft:redstone_wire[north=130')   # 2-byte varint
    assert p.name == 'Sponge test' and p.data_version == 3465


def test_sponge_v3_nested():
    p = formats.read(b.schem_v3((2, 2, 1), ['minecraft:air', 'minecraft:oak_log[axis=y]'], [1, 0, 0, 1]))
    assert p.format_version == 'Sponge v3'
    assert blocks_by_pos(p) == {(0, 0, 0): 'minecraft:oak_log[axis=y]', (1, 1, 0): 'minecraft:oak_log[axis=y]'}


def test_mcedit_numeric_ids_become_modern_blocks():
    # poppy (38:0), red wool (35:14), grass block (2), tall grass (31:1), air (0)
    ids, data = [38, 35, 2, 31, 0], [0, 14, 0, 1, 0]
    a = analyze(b.mcedit((5, 1, 1), ids, data))
    names = {m['item'] for m in a.info['materials']}
    assert {'minecraft:poppy', 'minecraft:red_wool', 'minecraft:grass_block', 'minecraft:short_grass'} <= names
    assert a.info['pre_flattening'] is True


def test_mcedit_addblocks_nibble_order_and_mod_mapping():
    # block 0 is id 300 (= 0x12C: low byte 0x2C + add nibble 1), block 1 is plain stone
    data = b.mcedit((2, 1, 1), [300, 1], [0, 0], add=[0x01], mapping={'mymod:widget': 300, 'minecraft:stone': 1})
    p = formats.read(data)
    assert sorted(blocks_by_pos(p).values()) == ['minecraft:stone', 'mymod:widget']


def test_structure_from_1_12_uses_flattening_table():
    pal = ['minecraft:red_flower[type=poppy]', 'minecraft:grass[snowy=false]', 'minecraft:wool[color=red]',
           'minecraft:air']
    data = b.structure((4, 1, 1), pal, [((0, 0, 0), 0), ((1, 0, 0), 1), ((2, 0, 0), 2), ((3, 0, 0), 3)],
                       data_version=1343)
    a = analyze(data)
    items = {m['item'] for m in a.info['materials']}
    assert items == {'minecraft:poppy', 'minecraft:grass_block', 'minecraft:red_wool'}
    assert a.info['blocks'] == 3                 # air is not a block


def test_post_flattening_renames_depend_on_data_version():
    pal = ['minecraft:grass', 'minecraft:grass_path', 'minecraft:chain[axis=y]']
    blocks = [((0, 0, 0), 0), ((1, 0, 0), 1), ((2, 0, 0), 2)]
    a = analyze(b.structure((3, 1, 1), pal, blocks, data_version=2586))      # 1.16.5
    items = {m['item'] for m in a.info['materials']}
    assert items == {'minecraft:short_grass', 'minecraft:dirt_path', 'minecraft:iron_chain'}
    # chain existed (as "chain") since 1.16, so the build is not 1.21.9+
    assert a.info['min_version']['version'] == '1.16'


def test_modded_blocks_are_refused():
    from kuramatic.schematic.analyze import NotVanilla
    data = b.structure((2, 1, 1), ['minecraft:stone', 'create:shaft'], [((0, 0, 0), 0), ((1, 0, 0), 1)])
    with pytest.raises(NotVanilla) as e:
        analyze(data)
    assert e.value.namespaces == ['create']


def test_not_a_schematic():
    with pytest.raises(formats.SchematicError):
        formats.read(b'hello world')
    with pytest.raises(formats.SchematicError):
        formats.read(nbt.write({'Something': 'else'}))


def test_corrupt_litematic_is_rejected():
    good = b.litematic([{'pos': (0, 0, 0), 'size': (4, 4, 4), 'palette': ['minecraft:air', 'minecraft:stone'],
                         'blocks': [1] * 64}])
    _, root = nbt.read(good, fast_blocks=False)
    root['Regions']['region0']['BlockStates'] = np.zeros(1, np.int64)    # far too short
    with pytest.raises(formats.SchematicError):
        formats.read_litematic(root)


def test_litematica_embedded_preview_becomes_png():
    from PIL import Image
    import io
    data = b.litematic([{'pos': (0, 0, 0), 'size': (1, 1, 1), 'palette': ['minecraft:air', 'minecraft:stone'],
                         'blocks': [1]}])
    _, root = nbt.read(data, fast_blocks=False)
    argb = np.full(16, np.int32(np.uint32(0xFF20C080).view(np.int32)), dtype=np.int32)   # 4x4 opaque green
    root['Metadata']['PreviewImageData'] = nbt.IntArray(argb)
    a = analyze(nbt.write(root))
    img = Image.open(io.BytesIO(a.thumbnail_png))
    assert img.size == (4, 4) and img.getpixel((0, 0)) == (0x20, 0xC0, 0x80, 255)


# ------------------------------------------------------------------ hostile or odd files

def _s(x: str) -> bytes:
    b = x.encode()
    return struct.pack('>H', len(b)) + b


def _rejects_quickly(data: bytes):
    import time
    t = time.monotonic()
    with pytest.raises(Exception):
        formats.read(data)
    assert time.monotonic() - t < 3


def test_negative_lengths_do_not_hang_or_allocate():
    nbt_ = formats.nbt
    size = bytes([9]) + _s('size') + bytes([3]) + struct.pack('>i', 3) + struct.pack('>3i', 1, 1, 1)
    # a block whose byte array claims -8 bytes used to send the reader backwards forever
    blk = bytes([nbt_.BYTE_ARRAY]) + _s('x') + struct.pack('>i', -8)
    _rejects_quickly(bytes([10]) + _s('') + size + bytes([9]) + _s('blocks') + bytes([10])
                     + struct.pack('>i', 1) + blk + b'\x00\x00')
    # a list of 2^31 bytes in a 20-byte file
    _rejects_quickly(bytes([10]) + _s('') + bytes([9]) + _s('a') + bytes([1]) + struct.pack('>i', 2 ** 31 - 1) + b'\x00')
    _rejects_quickly(bytes([10]) + _s('') + bytes([9]) + _s('blocks') + bytes([10]) + struct.pack('>i', -1) + b'\x00')


def test_gzip_bombs_stop_at_the_limit(monkeypatch):
    import gzip
    monkeypatch.setattr(formats.nbt, 'MAX_UNCOMPRESSED', 1024 * 1024)
    with pytest.raises(formats.nbt.NBTError):
        formats.nbt.decompress(gzip.compress(b'\x0a' + b'\x00' * (5 * 1024 * 1024)))


def test_schem_palette_numbers_far_away_are_refused():
    data = b.schem_v2((1, 1, 1), ['minecraft:air', 'minecraft:stone'], [1])
    root = formats.nbt.read(data)[1]
    root['Palette']['minecraft:stone'] = 300_000_000
    with pytest.raises(formats.SchematicError):
        formats.read_schem(root)


def test_schem_varints_ignore_trailing_bytes():
    values = [1, 200, 3, 70000]
    raw = np.frombuffer(b.varints(values) + b'\x80', dtype=np.int8)
    assert formats._varints(raw, 4).tolist() == values


def test_old_skulls_and_unknown_ids():
    from kuramatic.schematic.analyze import NotVanilla, analyze
    info = analyze(b.mcedit((2, 1, 1), [144, 144], [1, 3]), 'skulls.schematic').info
    assert 'filter' not in str(info).lower() and 'skeleton' in str(info)
    with pytest.raises(NotVanilla):
        analyze(b.mcedit((2, 1, 1), [44, 44], [0, 0], add=[0x11]), 'modded.schematic')
