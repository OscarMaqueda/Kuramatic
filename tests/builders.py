"""Build small schematics in every supported format, byte by byte, for the tests."""
from __future__ import annotations

import io

import numpy as np
from PIL import Image

from kuramatic.schematic import nbt


def pack_litematica(values: list[int], bits: int) -> np.ndarray:
    """Litematica's tight bit array (entries may straddle two longs)."""
    words = [0] * ((len(values) * bits + 63) // 64)
    for i, v in enumerate(values):
        bit = i * bits
        w, off = bit >> 6, bit & 63
        words[w] |= (v << off) & 0xFFFFFFFFFFFFFFFF
        if off + bits > 64:
            words[w + 1] |= v >> (64 - off)
    return np.array(words, dtype=np.uint64).view(np.int64)


def compound(state: str) -> dict:
    name, _, rest = state.partition('[')
    props = dict(kv.split('=') for kv in rest.rstrip(']').split(',')) if rest else {}
    return {'Name': name, 'Properties': props} if props else {'Name': name}


def litematic(regions: list[dict], data_version: int = 4189, name='Test', author='Alex') -> bytes:
    """regions: [{'pos': (x,y,z), 'size': (x,y,z), 'palette': [...], 'blocks': [index per cell (y,z,x order)]}]"""
    out = {}
    for i, r in enumerate(regions):
        n = abs(r['size'][0]) * abs(r['size'][1]) * abs(r['size'][2])
        assert len(r['blocks']) == n
        bits = max(2, (len(r['palette']) - 1).bit_length())
        out[f'region{i}'] = {
            'Position': {'x': nbt.Int(r['pos'][0]), 'y': nbt.Int(r['pos'][1]), 'z': nbt.Int(r['pos'][2])},
            'Size': {'x': nbt.Int(r['size'][0]), 'y': nbt.Int(r['size'][1]), 'z': nbt.Int(r['size'][2])},
            'BlockStatePalette': nbt.List(nbt.COMPOUND, [compound(s) for s in r['palette']]),
            'BlockStates': nbt.LongArray(pack_litematica(r['blocks'], bits)),
            'TileEntities': nbt.List(nbt.COMPOUND, []), 'Entities': nbt.List(nbt.COMPOUND, []),
        }
    return nbt.write({
        'MinecraftDataVersion': nbt.Int(data_version), 'Version': nbt.Int(6),
        'Metadata': {'Name': name, 'Author': author, 'Description': 'made by the tests',
                     'RegionCount': nbt.Int(len(regions))},
        'Regions': out,
    })


def varints(values: list[int]) -> bytes:
    out = bytearray()
    for v in values:
        while True:
            b = v & 0x7F
            v >>= 7
            out.append(b | (0x80 if v else 0))
            if not v:
                break
    return bytes(out)


def schem_v2(size, palette: list[str], blocks: list[int], data_version=3465) -> bytes:
    w, h, l = size
    return nbt.write({
        'Version': nbt.Int(2), 'DataVersion': nbt.Int(data_version),
        'Width': nbt.Short(w), 'Height': nbt.Short(h), 'Length': nbt.Short(l),
        'PaletteMax': nbt.Int(len(palette)), 'Palette': {s: nbt.Int(i) for i, s in enumerate(palette)},
        'BlockData': nbt.ByteArray(np.frombuffer(varints(blocks), dtype=np.uint8).view(np.int8)),
        'Metadata': {'Name': 'Sponge test', 'Author': 'Steve'},
    }, name='Schematic')


def schem_v3(size, palette: list[str], blocks: list[int], data_version=4189) -> bytes:
    w, h, l = size
    return nbt.write({'Schematic': {
        'Version': nbt.Int(3), 'DataVersion': nbt.Int(data_version),
        'Width': nbt.Short(w), 'Height': nbt.Short(h), 'Length': nbt.Short(l),
        'Blocks': {'Palette': {s: nbt.Int(i) for i, s in enumerate(palette)},
                   'Data': nbt.ByteArray(np.frombuffer(varints(blocks), dtype=np.uint8).view(np.int8)),
                   'BlockEntities': nbt.List(nbt.COMPOUND, [])},
        'Metadata': {'Name': 'Sponge v3'},
    }})


def mcedit(size, ids: list[int], data: list[int], add: list[int] | None = None, mapping=None) -> bytes:
    w, h, l = size
    root = {'Width': nbt.Short(w), 'Height': nbt.Short(h), 'Length': nbt.Short(l), 'Materials': 'Alpha',
            'Blocks': nbt.ByteArray(np.array([i & 0xFF for i in ids], dtype=np.uint8).view(np.int8)),
            'Data': nbt.ByteArray(np.array(data, dtype=np.uint8).view(np.int8)),
            'TileEntities': nbt.List(nbt.COMPOUND, []), 'Entities': nbt.List(nbt.COMPOUND, [])}
    if add is not None:
        root['AddBlocks'] = nbt.ByteArray(np.array(add, dtype=np.uint8).view(np.int8))
    if mapping:
        root['SchematicaMapping'] = {k: nbt.Short(v) for k, v in mapping.items()}
    return nbt.write(root, name='Schematic')


def structure(size, palette: list[str], blocks: list[tuple[tuple[int, int, int], int]],
              data_version=3465, author=None, with_nbt=()) -> bytes:
    root = {
        'DataVersion': nbt.Int(data_version),
        'size': nbt.List(nbt.INT, [nbt.Int(v) for v in size]),
        'palette': nbt.List(nbt.COMPOUND, [compound(s) for s in palette]),
        'blocks': nbt.List(nbt.COMPOUND, [
            {'pos': nbt.List(nbt.INT, [nbt.Int(c) for c in pos]), 'state': nbt.Int(st),
             **({'nbt': {'id': 'minecraft:chest', 'Items': nbt.List(nbt.COMPOUND, [])}} if i in with_nbt else {})}
            for i, (pos, st) in enumerate(blocks)]),
        'entities': nbt.List(nbt.COMPOUND, []),
    }
    if author:
        root['author'] = author
    return nbt.write(root)


def png(color=(80, 160, 120), size=(64, 48), exif_gps=False) -> bytes:
    img = Image.new('RGB', size, color)
    out = io.BytesIO()
    if exif_gps:
        exif = Image.Exif()
        exif[0x8825] = {1: 'N', 2: (40.0, 26.0, 46.0)}      # GPSInfo
        exif[0x0110] = 'Test Camera'
        img.save(out, 'JPEG', exif=exif)
    else:
        img.save(out, 'PNG')
    return out.getvalue()


def fake_client_jar(extra: dict[str, bytes] | None = None, version='test-1') -> bytes:
    """A tiny stand-in for Minecraft's client.jar: real file layout and JSON formats, home-made
    16x16 textures (the tests never use Mojang's files)."""
    import io as _io
    import json as _json
    import zipfile

    from PIL import Image

    def tex(fill, hole=False):
        im = Image.new('RGBA', (16, 16), fill)
        for x in range(16):
            im.putpixel((x, x), (fill[0] // 2, fill[1] // 2, fill[2] // 2, 255))
        if hole:
            for x in range(4, 12):
                for y in range(4, 12):
                    im.putpixel((x, y), (0, 0, 0, 0))
        buf = _io.BytesIO()
        im.save(buf, 'PNG')
        return buf.getvalue()

    faces = {f: {'texture': f'#{f}', 'cullface': f} for f in ('down', 'up', 'north', 'south', 'west', 'east')}
    side = {'down': '#all', 'up': '#all', 'north': '#all', 'south': '#all', 'west': '#all', 'east': '#all'}
    slab = {'from': [0, 0, 0], 'to': [16, 8, 16], 'faces': {
        'down': {'uv': [0, 0, 16, 16], 'texture': '#bottom', 'cullface': 'down'},
        'up': {'uv': [0, 0, 16, 16], 'texture': '#top'},
        **{f: {'uv': [0, 8, 16, 16], 'texture': '#side', 'cullface': f} for f in ('north', 'south', 'west', 'east')}}}
    files = {
        'version.json': {'id': version, 'world_version': 4189},
        'assets/minecraft/blockstates/stone.json': {'variants': {'': [{'model': 'minecraft:block/stone'},
                                                                      {'model': 'minecraft:block/stone', 'y': 90}]}},
        'assets/minecraft/blockstates/glass.json': {'variants': {'': {'model': 'minecraft:block/glass'}}},
        'assets/minecraft/blockstates/oak_slab.json': {'variants': {
            'type=bottom': {'model': 'minecraft:block/oak_slab'},
            'type=double': {'model': 'minecraft:block/oak_planks'}}},
        'assets/minecraft/models/block/block.json': {'gui_light': 'side', 'display': {'gui': {
            'rotation': [30, 225, 0], 'translation': [0, 0, 0], 'scale': [0.625, 0.625, 0.625]}}},
        'assets/minecraft/models/block/cube.json': {'parent': 'block/block', 'elements': [
            {'from': [0, 0, 0], 'to': [16, 16, 16], 'faces': faces}]},
        'assets/minecraft/models/block/cube_all.json': {'parent': 'block/cube', 'textures': {'particle': '#all', **side}},
        'assets/minecraft/models/block/stone.json': {'parent': 'minecraft:block/cube_all', 'textures': {'all': 'minecraft:block/stone'}},
        'assets/minecraft/models/block/glass.json': {'parent': 'minecraft:block/cube_all', 'textures': {'all': 'minecraft:block/glass'}},
        'assets/minecraft/models/block/oak_planks.json': {'parent': 'minecraft:block/cube_all', 'textures': {'all': 'minecraft:block/oak_planks'}},
        'assets/minecraft/models/block/slab.json': {'parent': 'block/block', 'elements': [slab]},
        'assets/minecraft/models/block/oak_slab.json': {'parent': 'minecraft:block/slab', 'textures': {
            'bottom': 'minecraft:block/oak_planks', 'top': 'minecraft:block/oak_planks', 'side': 'minecraft:block/oak_planks'}},
        'assets/minecraft/models/item/generated.json': {'parent': 'builtin/generated', 'gui_light': 'front'},
        'assets/minecraft/models/item/stick.json': {'parent': 'minecraft:item/generated', 'textures': {'layer0': 'minecraft:item/stick'}},
        'assets/minecraft/items/stone.json': {'model': {'type': 'minecraft:model', 'model': 'minecraft:block/stone'}},
        'assets/minecraft/items/stick.json': {'model': {'type': 'minecraft:model', 'model': 'minecraft:item/stick'}},
        'assets/minecraft/textures/block/stone.png': tex((120, 120, 125, 255)),
        'assets/minecraft/textures/block/glass.png': tex((200, 230, 240, 255), hole=True),
        'assets/minecraft/textures/block/oak_planks.png': tex((160, 120, 70, 255)),
        'assets/minecraft/textures/item/stick.png': tex((0, 0, 0, 0)),
        'net/minecraft/client/Main.class': b'\xca\xfe\xba\xbe',
        'assets/minecraft/sounds.json': {},
        'assets/minecraft/lang/en_us.json': {'block.minecraft.stone': 'Stone', 'block.minecraft.oak_slab': 'Oak Slab',
                                             'item.minecraft.stick': 'Stick', 'menu.quit': 'Quit Game'},
    } | (extra or {})
    buf = _io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data if isinstance(data, bytes) else _json.dumps(data))
    return buf.getvalue()
