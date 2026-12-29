# Updating Kuramatic's Minecraft data

Kuramatic ships four small files in `kuramatic/data/` so that the app never needs a game jar nor an internet
connection. When a new Minecraft release comes out, regenerate them from that release's **client** jar.
These scripts run on the maintainer's machine only; nothing here is part of the Docker image.

1. Get the client jar of the new release from Mojang's official manifest
   (`https://piston-meta.mojang.com/mc/game/version_manifest_v2.json` → the release → `downloads.client.url`),
   and check its SHA-1. Delete it when you are done: only derived numbers go into the repository.

2. Run, from the repository root (needs Pillow, and a JDK for `javap`):

   ```bash
   python3 tools/mcdata/update_versions.py client.jar   # adds the release, its DataVersion and new blocks
   python3 tools/mcdata/extract_names.py   client.jar   # official rename history (DataFixer)
   python3 tools/mcdata/extract_blocks.py  client.jar   # colours, opacity and shapes per block
   ```

3. The default properties come from the report that the **server** jar of the same release writes (needs the Java
   version the game asks for):

   ```bash
   java -DbundlerMainClass=net.minecraft.data.Main -jar server.jar --reports
   python3 tools/mcdata/extract_defaults.py generated/reports/blocks.json
   ```

4. Run the tests (`python -m pytest`) and look at a few builds in the 3D view.

## How the name history is extracted

Current releases (26.x) are distributed without obfuscation. Its DataFixer describes the 1.13 Flattening
(`BlockStateData`, ~1,700 `register(...)` calls) and every later block rename (`DataFixers.addFixers`,
`LegacyBlockRenameFix.create(schema, "...", createRenamer(...))`) as straight-line bytecode.
`jvm.py` reads `javap -c -v` output and *runs* that code: constants, locals, arrays, `Map.of`,
`ImmutableMap` builders and the few calls above are emulated, everything else is an opaque value.
The result is exactly the table the game itself uses to load old worlds and structures.

## How the colours are computed

For every blockstate file: the first variant's model is resolved through its parents; the textures of the
largest element's up / side / down faces are averaged (alpha-weighted, first frame of animated textures);
tinted faces get the plains biome colour from the jar's own colormaps (or the fixed spruce / birch / lily pad /
water colours). Shapes are the union box of each variant's elements, rotated like the blockstate; multipart
blocks (fences, walls, panes, redstone) keep one box per part and the app joins the parts that apply.
