#!/usr/bin/env python3
"""Extract Minecraft's official block-name history from a client or server jar (26.1+).

Writes kuramatic/data/block_names.json.gz with:
  - "flattening": the 1.13 "Flattening" table (BlockStateData). Every pre-1.13 block,
    both as numeric id/data (MCEdit .schematic) and as 1.12 name + properties
    (old .nbt / .litematic files), mapped to the modern block state.
  - "renames": block renames done after 1.13 (LegacyBlockRenameFix in DataFixers),
    with the DataVersion where each rename happened (e.g. grass -> short_grass).

Requires a JDK (javap). Usage:
    python3 tools/mcdata/extract_names.py path/to/client.jar
"""
from __future__ import annotations

import gzip
import json
import os
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jvm import ClassFile, Lambda, Machine, Opaque, Renamer, Schema  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, 'kuramatic', 'data', 'block_names.json.gz')
PKG = 'net/minecraft/util/datafix'
BSD = f'{PKG}/fixes/BlockStateData'
DF = f'{PKG}/DataFixers'


def load(jar: zipfile.ZipFile, tmp: str, name: str) -> ClassFile:
    path = os.path.join(tmp, name.replace('/', '_') + '.class')
    with open(path, 'wb') as f:
        f.write(jar.read(name + '.class'))
    return ClassFile(path)


def flattening(jar, tmp):
    cls = load(jar, tmp, BSD)
    vm = Machine()
    table = []

    def create(args):
        name = args[0]
        props = args[1] if len(args) > 1 else {}
        if not isinstance(props, dict):
            raise ValueError(f'unresolved properties {props!r}')
        return {'Name': name, 'Properties': dict(props)}

    def register(args):
        legacy_id, new, olds = args
        table.append((legacy_id, new, list(olds)))

    vm.hooks[f'{BSD}.create'] = create
    vm.hooks[f'{BSD}.register'] = register
    for m in cls.methods:
        if m.startswith('bootstrap'):
            vm.hooks[f'{BSD}.{m}'] = (lambda name: lambda args: vm.run(cls, name, BSD))(m)
    vm.run(cls, '<clinit>', BSD)
    return table


def renames(jar, tmp):
    df = load(jar, tmp, DF)
    vm = Machine()
    # Static maps of other fix classes used by DataFixers (e.g. RenamedCoralFix.RENAMED_IDS).
    for op, operands in df.methods['addFixers']:
        if op == 'getstatic' and f'{PKG}/fixes/' in operands:
            owner = operands.split('Field ', 1)[1].split('.')[0]
            if f'{owner}.' not in ''.join(vm.statics):
                try:
                    vm.run(load(jar, tmp, owner), '<clinit>', owner)
                except (KeyError, NotImplementedError) as e:
                    print(f'  ! no pude leer {owner}: {e}', file=sys.stderr)
    found, lambdas = [], []

    def add_schema(args):
        ints = [a for a in args[1:] if isinstance(a, int)]
        return Schema(ints[0], ints[1] if len(ints) > 1 else 0)

    def block_fix(args):
        schema, desc, fn = args
        version = schema.version if isinstance(schema, Schema) else None
        if isinstance(fn, Renamer):
            for old, new in fn.mapping.items():
                found.append((version, old, new, desc))
        else:
            lambdas.append((version, desc, fn))
        return Opaque('fix')

    def renamer(args):
        if len(args) == 2:
            return Renamer({args[0]: args[1]})
        m = args[0]
        return Renamer(dict(m) if isinstance(m, dict) else {})

    vm.hooks['com/mojang/datafixers/DataFixerBuilder.addSchema'] = add_schema
    vm.hooks[f'{DF}.createRenamer'] = renamer
    vm.hooks[f'{PKG}/fixes/LegacyBlockRenameFix.create'] = block_fix
    vm.run(df, 'addFixers', DF)
    return found, lambdas


def state_str(s):
    props = ','.join(f'{k}={v}' for k, v in sorted(s['Properties'].items()))
    return s['Name'] + (f'[{props}]' if props else '')


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    jar = zipfile.ZipFile(sys.argv[1])
    version = json.loads(jar.read('version.json'))
    with tempfile.TemporaryDirectory() as tmp:
        flat = flattening(jar, tmp)
        found, lambdas = renames(jar, tmp)

    numeric, named = {}, {}
    for legacy_id, new, olds in flat:
        numeric[str(legacy_id)] = state_str(new)
        for old in olds:
            named.setdefault(state_str(old), state_str(new))
    print(f'flattening: {len(numeric)} ids numéricos, {len(named)} estados 1.12 con nombre')
    print(f'renombres de bloques: {len(found)}')
    for v, old, new, desc in found:
        print(f'  {v:>5}  {old} -> {new}   ({desc})')
    for v, desc, fn in lambdas:
        print(f'  {v:>5}  [lambda {fn.method if isinstance(fn, Lambda) else fn}]  {desc}')

    data = {
        'source': f"Minecraft {version.get('name')} (DataVersion {version.get('world_version')})",
        'flattening': {'numeric': numeric, 'named': named},
        'renames': [[v, old, new] for v, old, new, _ in found],
    }
    raw = json.dumps(data, ensure_ascii=False, separators=(',', ':'), sort_keys=True).encode()
    with gzip.open(OUT, 'wb', 9) as f:
        f.write(raw)
    print(f'-> {OUT} ({os.path.getsize(OUT) / 1024:.0f} KB)')


if __name__ == '__main__':
    main()
