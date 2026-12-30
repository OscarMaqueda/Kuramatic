<p align="center"><img src="kuramatic/static/img/logo.svg" width="96" alt=""></p>

<h1 align="center">Kuramatic</h1>

<p align="center"><b>A self-hosted vault for your Minecraft schematics.</b><br>
Keep your <code>.litematic</code>, <code>.schem</code>, <code>.schematic</code> and <code>.nbt</code> builds in one place.
<i>Kura</i> (蔵) is the traditional Japanese storehouse.</p>

<p align="center"><a href="README.es.md">Leer en español</a></p>

<p align="center"><img src="docs/screenshots/vault.webp" alt="The vault: every build with its photo, minimum version, author and tags"></p>

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/viewer-3d.webp" alt="3D view of a build"><br><sub>3D view with the real game textures</sub></td>
    <td width="50%"><img src="docs/screenshots/materials.webp" alt="Materials list"><br><sub>Materials, with stacks and shulker boxes</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/vault-light.webp" alt="Vault in light mode"><br><sub>Light mode</sub></td>
    <td width="50%" align="center"><img src="docs/screenshots/mobile.webp" width="200" alt="Build page on a phone"><br><sub>On a phone</sub></td>
  </tr>
</table>

---

## What it does

- **Upload a schematic and it fills itself in.** Kuramatic reads the file and finds its size, block count, author,
  the Minecraft version that exported it and, more useful, the **minimum version its blocks need**
  (a build with pale oak cannot be pasted before 1.21.4). The `{1.21.4+} Name.nbt` naming convention is understood too.
  If that very file is already in the vault, it says where.
- **Several files in one schematic**, for the variants of a build: upload them together, name them, drag them into order. The
  page has a selector, and the 3D view, the size, the materials, the version and the download are those of the chosen one. They can
  also be downloaded all together, in a `.zip`.
- **Material list**: items instead of blocks (beds count once, double slabs twice, water becomes
  buckets…), stacks and shulker boxes, the game's own inventory icons, filter and copy to clipboard. Tick off the ones you
  already have while you gather them; the browser remembers it.
- **3D preview in the browser** with the real block models and textures (stairs, fences, beds, chests, banners,
  heads…), Minecraft's face shading and ambient occlusion. Orbit, pan, and zoom towards the pointer that never gets
  stuck in front of a wall (it keeps going through), walk with <kbd>W</kbd><kbd>A</kbd><kbd>S</kbd><kbd>D</kbd>
  (<kbd>Space</kbd> up, <kbd>Shift</kbd> down, <kbd>E</kbd> faster, or <kbd>Ctrl</kbd> in full screen), fly with <kbd>F</kbd> and the mouse,
  cut the build layer by layer (the cut shows the blocks' tops). Any view can become a photo.
- **Vanilla only**: a file with blocks from mods is refused on upload, naming the mods.
- **Photos, tags, versions, author, source link and video** from YouTube or Bilibili with their official player (other
  video links are shown as a link). Every page says who uploaded it, apart from who built it.
- **Ratings and comments**: 1 to 5 stars per account (not on your own uploads) and plain-text comments that their
  author or an admin can delete. They need accounts (`KURAMATIC_AUTH=true`).
- **Favorites**: the heart keeps a schematic at hand, and the home page can show only those. Each account has its own.
- **Markdown description.** Drag photos to order them; the star picks the cover.
- **Tags inside tags**: `farm/bone` and `farm/sugar` are both in `farm`. Choosing `farm` finds everything inside it and
  shows its sub-tags to narrow it down. Administrators can rename a tag in the whole vault, or add and remove tags in all
  the schematics they select.
- **Search and filters**: text (accent-insensitive), tag, "works in version X" and format; sort by top rated.
- **Export and import**: one schematic from its page; or, from the home page, the ones you pick, everything a search finds
  or the whole vault, as a `.zip` with a readable `posts.json`, the files and the photos. Importing it, here or in another vault,
  brings back every field, date, download count, rating and comment. Administrators only; see below.
- **Accounts are optional**, switched by environment variables: fully open (LAN), private, public read-only, with or
  without self-registration. Owners edit their own entries; admins everything.
- **Your name and logo:** `KURAMATIC_SITE_NAME` sets the name; a `logo.svg`, `logo.png` or `logo.webp` in `./data/branding/` replaces the logo (header, sign-in, favicon and installed app), no restart needed.
- **Installable app (PWA)** on phones and desktops, with its icon and an offline page. Browsers only allow it over HTTPS (behind your reverse proxy, for instance). No pages or data are kept on the device, only the static files.
- **English and Spanish**, and any other language by dropping one JSON file (see below). Dark and light themes,
  works on phones.
- **Light**: ~160 MB image, ~80 MB of RAM, SQLite, no external services, no requests to the internet
  (the only exception is the optional textures download below, and only when an administrator presses it; video
  players are loaded by the visitor's browser).

## Minecraft textures: from your own client.jar

Kuramatic ships **no Mojang asset**: Mojang does not allow redistributing them. Instead, after creating the
administrator (or later, from the user menu → *Minecraft textures*) you can give it the game's `client.jar`:

- **Upload it**: it is a file you already have, `.minecraft/versions/<version>/<version>.jar`
  (Windows: `%APPDATA%\.minecraft\versions`). Any version from 1.13 on works; newer knows more blocks.
- **Or download it from Mojang**: tick that you own Minecraft and accept the
  [Minecraft EULA](https://www.minecraft.net/eula), and Kuramatic fetches the latest release from
  `piston-data.mojang.com`, checks its SHA-1 and imports it.

Either way only what is needed is kept (blockstates, models, item definitions and textures, about 4 MB, in
`/data/assets`) and the jar is deleted at once. From then on the 3D view resolves every block with the game's own
model system (variants, multipart, parents, rotations, uvlock, tints; chests, banners, heads, shulker boxes and
decorated pots are rebuilt from the game's entity models) and the material icons are rendered like the inventory
does. Without textures everything works the same, drawn from Kuramatic's colour table.

**Block names in your language.** The jar has the English names, which the material list uses. Other languages are
not in the jar: Mojang publishes them separately. The download from Mojang fetches them too (for the interface's
languages, from `resources.download.minecraft.net`); if you uploaded your own jar, *Download translated names* does
only that part. Without them, names are in English.

## What is bundled

| | |
|---|---|
| `kuramatic/data/blocks.json.gz` (42 KB) | Average colour (top / side / bottom), opacity and box shape of each of the 1,284 blocks, plus the colour of 759 flat items. Numbers derived from the game, not textures. Used when no textures were imported, and for the minimum-version and material logic. |
| `kuramatic/data/block_names.json.gz` (42 KB) | The official name history: the 1.13 *Flattening* table (old numeric ids like `38:0` and 1.12 names like `red_flower[type=poppy]` → `poppy`) and every later rename with its DataVersion (`grass_path` → `dirt_path`, `grass` → `short_grass`, `chain` → `iron_chain`…). |
| `kuramatic/data/versions.json` (29 KB) | Every release since 1.13, its DataVersion and the blocks it added. |
| `kuramatic/data/block_defaults.json.gz` (6 KB) | The default properties of every block (`oak_log` → `axis=y`), for the files that leave them out. |

All four are generated by the maintainer from an official jar with the scripts in [`tools/mcdata`](tools/mcdata).
The name history is read straight from Minecraft's own DataFixer bytecode by a tiny JVM interpreter
([`tools/mcdata/jvm.py`](tools/mcdata/jvm.py)), so old schematics are upgraded exactly like the game does.

## Quick start

```bash
mkdir kuramatic && cd kuramatic
# copy compose.yaml here (and the source, to build the image)
mkdir data
docker compose up -d --build
```

Open `http://your-server:8098`. The first visit asks you to create the administrator account
(or set `KURAMATIC_ADMIN_USER` / `KURAMATIC_ADMIN_PASSWORD` beforehand).

Forgot the admin password? Set `KURAMATIC_ADMIN_USER`, `KURAMATIC_ADMIN_PASSWORD` and
`KURAMATIC_ADMIN_RESET=true`, restart once, log in, and remove `KURAMATIC_ADMIN_RESET` again.

Kuramatic runs as the user that owns `./data`, so the files stay yours. If Docker creates the folder (owned by
root), it uses 1000:1000. `PUID`/`PGID` pick another user, and the folder is handed to them. It never runs as
root: the container starts as root only to choose the user (with `su-exec`, like the linuxserver images).

## Configuration

| Variable | Default | |
|---|---|---|
| `KURAMATIC_AUTH` | `true` | Accounts and login. `false`: no accounts, anyone who reaches the site can upload, edit and delete. Only for a LAN or behind another login. |
| `KURAMATIC_PUBLIC` | `false` | Logged-out visitors can browse and download. |
| `KURAMATIC_REGISTRATION` | `false` | Visitors can create their own (non-admin) account. |
| `KURAMATIC_ADMIN_USER` / `_PASSWORD` | – | Create (or reset) this admin at startup instead of the first-run page. |
| `KURAMATIC_MAX_UPLOAD_MB` | `100` | Biggest schematic. |
| `KURAMATIC_MAX_PHOTOS` / `_PHOTO_MB` | `12` / `15` | Photos per schematic and size of each. |
| `KURAMATIC_SITE_NAME` | `Kuramatic` | Name in the header and the tab. |
| `KURAMATIC_LANGUAGE` | `auto` | `auto` (browser) or a language code (`en`, `es`…). |
| `KURAMATIC_HOME_TITLE` | `Vault` | Heading of the home page (translated when not set). |
| `KURAMATIC_LOCALES_DIR` | `/data/locales` | Extra or corrected language files, see below. |
| `KURAMATIC_API_DOCS` | `false` | Show the interactive API docs at `/docs` (administrators only; loads Swagger UI from a CDN). |
| `KURAMATIC_SECRET_KEY` | generated | Signs session cookies; kept in `/data/secret.key` if not given. |
| `KURAMATIC_SECURE_COOKIES` | `false` | `true` when the site is only reached over HTTPS. |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | Proxies whose `X-Forwarded-For` is trusted (used for login throttling). |

See [`.env.example`](.env.example) for everything, commented.

### Behind a reverse proxy

- Raise the proxy's maximum request size so big schematics fit (with nginx: `client_max_body_size 300m;`).
  An import goes up in a single request, so a whole vault may need more; or import from your local network, without the proxy.
- Set `KURAMATIC_SECURE_COOKIES=true` if the site is only served over HTTPS.
- Set `FORWARDED_ALLOW_IPS` to the proxy's IP or Docker network (e.g. `172.18.0.0/16`). Without it, every
  visitor looks like the proxy, and a few wrong passwords would block logins for everybody. Use `*` only if
  nothing but the proxy can reach the port.

## Export and import

*Export* and *Import* are on the home page (*Select* picks single ones, across pages and searches; otherwise it follows the current search) and *Export* is also on each schematic's
page. In the `.zip`, `posts.json` lists the posts and points to their files:

```json
{"version": 1, "posts": [{"name": "My farm", "file": "farm.litematic", "photos": ["farm.png"], "tags": ["farm"]}]}
```

Only `name` and `file` are needed, so you can also write one by hand to add many schematics at once; the size, the
materials and the minimum version are read from each file. A post with several files has `files` instead of `file`, the
main one first: `"files": [{"file": "small.litematic", "label": "Small"}, {"file": "big.litematic", "label": "Big"}]`.

- A post with the same name and the same files as one already in the vault is skipped, not updated.
- Ratings, comments and uploaders are matched by username: create the missing accounts before importing. Otherwise
  those comments have no name, those ratings are left out and those posts belong to whoever imports them.
- Accounts, passwords, favorites and settings are not exported: for a full copy, see Backups.

## Backups

Everything lives in `./data`: the database (`kuramatic.db`), the files and the photos. Stop the container and
copy the folder, or, while it runs, copy the database with `sqlite3 data/kuramatic.db ".backup kuramatic.db"`
and the rest of the folder as it is.

## Languages

Each language is one JSON file in [`kuramatic/locales`](kuramatic/locales): `en.json`, `es.json`. To add one,
copy `en.json` to, say, `fr.json`, translate the values and the `_meta` block (name, month names, number
separators, date format), and either rebuild the image or drop the file in `/data/locales/` and restart.
Keys a file does not have fall back to English, so a partial translation works, and a file in `/data/locales/`
with the same name as a built-in one only overrides the texts it contains. The language menu lists every file.

## Supported files

| Format | Tools | Notes |
|---|---|---|
| `.litematic` | Litematica | All versions, several regions, embedded preview image can become the cover. |
| `.schem` | WorldEdit 7+, FastAsyncWorldEdit | Sponge v1, v2 and v3. |
| `.schematic` | MCEdit, Schematica, WorldEdit 6 | Pre-1.13 numeric ids, converted with the official Flattening table. |
| `.nbt` | Structure blocks | Any version; 1.12 names are converted. |

Formats are detected from the content, not the extension. Bedrock `.mcstructure` is not supported.

## Security

The interactive API documentation (`/docs`, `/openapi.json`) is off by default: it only describes the API, but there is no reason to show that map to everyone.

Passwords are hashed with scrypt; sessions are signed cookies invalidated on password change; every form and
upload carries a CSRF token; failed logins are throttled per IP and per user; uploads are size-checked before
being read; photos are re-encoded to WebP without metadata (GPS included); files are stored under random names;
a strict Content-Security-Policy allows no inline scripts and no third-party resources; the container runs
as a non-root user.

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
KURAMATIC_DATA_DIR=./data .venv/bin/python -m kuramatic      # http://127.0.0.1:8000
.venv/bin/python -m pytest                                    # 60 tests (a home-made jar stands in for Mojang's)
```

```
kuramatic/
  schematic/   nbt.py (reader/writer), formats.py (4 formats), analyze.py, materials.py, preview.py
  routes/      pages, uploads, accounts, read-only JSON API (/docs)
  data/        bundled Minecraft data (see above)
  mcassets/    Minecraft textures: import from a client.jar, model resolution, item icons
  static/      CSS and vanilla JS; viewer.js is the WebGL2 renderer
  migrations/  Alembic
tools/mcdata/  maintainer scripts that rebuild kuramatic/data from an official jar
tests/         builders.py writes every format byte by byte for the tests
```

Stack: Python 3.13, FastAPI, SQLAlchemy 2 + Alembic on SQLite, Jinja2, NumPy, Pillow; no front-end framework.

## Updating to a new Minecraft version

See [`tools/mcdata/README.md`](tools/mcdata/README.md): three commands against the new release's client jar.

---

Not affiliated with Mojang or Microsoft. Minecraft is a trademark of Mojang Synergies AB.
