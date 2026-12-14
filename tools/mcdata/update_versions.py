#!/usr/bin/env python3
"""Add a new Minecraft release to kuramatic/data/versions.json.

Give it the client (or server) jar of the new release. It compares the block list of
that jar (assets/minecraft/blockstates, or data/minecraft/loot_table/blocks for a
server jar) with everything already known and records which blocks were added,
removed or are only available behind an experiment.

    python3 tools/mcdata/update_versions.py path/to/26.4.jar
"""
from __future__ import annotations

import json
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PATH = os.path.join(ROOT, 'kuramatic', 'data', 'versions.json')


def blocks_in(jar: zipfile.ZipFile) -> tuple[set[str], set[str]]:
    """(all blocks, blocks only present in an experimental datapack)."""
    names = jar.namelist()
    blocks = {n.rsplit('/', 1)[1][:-5] for n in names
              if n.startswith('assets/minecraft/blockstates/') and n.endswith('.json')}
    vanilla_loot = {n.rsplit('/', 1)[1][:-5] for n in names
                    if re.match(r'data/minecraft/loot_tables?/blocks/[^/]+\.json$', n)}
    experimental_loot = {n.rsplit('/', 1)[1][:-5] for n in names
                         if re.match(r'data/minecraft/datapacks/[^/]+/data/minecraft/loot_tables?/blocks/', n)}
    experimental = set()
    for b in blocks:
        base = b.replace('_wall_', '_')          # wall variants share the standing block's loot
        if (b in experimental_loot or base in experimental_loot) and b not in vanilla_loot \
                and base not in vanilla_loot:
            experimental.add(b)
    return blocks, experimental


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    jar = zipfile.ZipFile(sys.argv[1])
    info = json.loads(jar.read('version.json'))
    name, dv = info['name'], info['world_version']
    data = json.load(open(PATH, encoding='utf-8'))
    if any(v == name for v, _ in data['releases']):
        sys.exit(f'{name} is already in versions.json')
    known = set()
    for v, _ in data['releases']:
        known |= set(data['added'].get(v, []))
        known -= set(data['removed'].get(v, []))
    blocks, experimental = blocks_in(jar)
    stable = blocks - experimental
    added = sorted(stable - known)
    removed = sorted(known - blocks)
    exp_new = sorted(experimental - known)
    data['releases'].append([name, dv])
    if added:
        data['added'][name] = added
    if removed:
        data['removed'][name] = removed
    if exp_new:
        data['experimental'][name] = exp_new
    with open(PATH, 'w', encoding='utf-8') as f:
        json.dump(data, f, separators=(',', ':'))
    print(f'{name} (DataVersion {dv}): +{len(added)} blocks, -{len(removed)}, {len(exp_new)} experimental')


if __name__ == '__main__':
    main()
