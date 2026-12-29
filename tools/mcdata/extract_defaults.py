#!/usr/bin/env python3
"""Extract the default properties of every block, from the report the game itself writes.

Writes kuramatic/data/block_defaults.json.gz: {"oak_log": {"axis": "y"}, ...}. Some programs save
blocks without their properties, and the game then reads the default ones.

Usage:
    python3 tools/mcdata/extract_defaults.py path/to/generated/reports/blocks.json
"""
import gzip
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, 'kuramatic', 'data', 'block_defaults.json.gz')

with open(sys.argv[1], encoding='utf-8') as f:
    report = json.load(f)
defaults = {}
for name, block in sorted(report.items()):
    props = next(s for s in block['states'] if s.get('default')).get('properties')
    if props:
        defaults[name.removeprefix('minecraft:')] = props
with open(OUT, 'wb') as f:
    f.write(gzip.compress(json.dumps(defaults, separators=(',', ':')).encode(), 9, mtime=0))
print(f'{len(defaults)} blocks with properties, {os.path.getsize(OUT)} bytes')
