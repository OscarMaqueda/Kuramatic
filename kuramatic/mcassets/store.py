"""Minecraft's own models and textures, taken from a client.jar the administrator provides.

Kuramatic ships without any Mojang asset: Mojang does not allow redistributing them. An
administrator either uploads the client.jar of their own Minecraft installation, or lets
Kuramatic download it from Mojang's servers after accepting the Minecraft EULA. Only what previews and icons need is kept: blockstates, models,
item definitions and block/item/entity textures of the minecraft namespace, about 2 MB, in
<data>/assets, plus the block and item names (see names.py). The jar is
deleted straight away. Without it, Kuramatic falls back to its built-in colour table.

    <data>/assets/pack.json      what was imported (version, source, date, id)
    <data>/assets/minecraft.zip  the kept files, paths unchanged ("assets/minecraft/...")
    <data>/assets/icons/<id>/    item icons rendered on demand (cache)
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from PIL import Image

from .. import __version__
from ..config import get_settings
from . import names as mcnames

log = logging.getLogger('kuramatic.assets')

FORMAT = 2                     # bump when the kept files or their meaning change
KEEP = re.compile(r'^assets/minecraft/(?:blockstates/[^/].*\.json|models/[^/].*\.json|items/[^/].*\.json|'
                  r'textures/(?:block|item|entity|colormap)/[^/].*\.(?:png|mcmeta))$')
REQUIRED = ('assets/minecraft/blockstates/stone.json', 'assets/minecraft/models/block/stone.json',
            'assets/minecraft/textures/block/stone.png')
MAX_KEPT_BYTES = 80 * 1024 * 1024      # a vanilla jar keeps ~4 MB; anything far above is not a jar
MAX_ENTRIES = 40_000

MANIFEST = 'https://piston-meta.mojang.com/mc/game/version_manifest_v2.json'
MOJANG_HOSTS = ('https://piston-meta.mojang.com/', 'https://piston-data.mojang.com/',
                'https://resources.download.minecraft.net/')
RESOURCES = 'https://resources.download.minecraft.net/'
ENGLISH = 'assets/minecraft/lang/en_us.json'
EULA_URL = 'https://www.minecraft.net/eula'


class AssetError(Exception):
    """Raised with a translation key ('assets.error_*')."""


def assets_dir() -> Path:
    d = get_settings().data_dir / 'assets'
    d.mkdir(parents=True, exist_ok=True)
    return d


def _meta_path() -> Path:
    return assets_dir() / 'pack.json'


# ---------------------------------------------------------------- reading


class Assets:
    """Read-only access to the imported files (thread safe)."""

    def __init__(self, zip_path: Path, meta: dict):
        self.meta = meta
        self.id: str = meta['id']
        self.version: str = meta.get('version') or '?'
        self._zip = zipfile.ZipFile(zip_path)
        self._names = set(self._zip.namelist())
        self._lock = threading.Lock()
        self.json = lru_cache(maxsize=8192)(self._json)
        self.image = lru_cache(maxsize=4096)(self._image)

    def has(self, path: str) -> bool:
        return path in self._names

    def _read(self, path: str) -> bytes | None:
        if path not in self._names:
            return None
        with self._lock:
            return self._zip.read(path)

    def _json(self, path: str):
        data = self._read(path)
        if data is None:
            return None
        try:
            return json.loads(data)
        except ValueError:
            return None

    def _image(self, path: str) -> Image.Image | None:
        """An RGBA texture; animated strips give their first frame."""
        data = self._read(path)
        if data is None:
            return None
        try:
            im = Image.open(io.BytesIO(data))
            im.load()
        except Exception:                      # noqa: BLE001 - a broken PNG in a mod jar
            return None
        im = im.convert('RGBA')
        anim = self.json(path + '.mcmeta')
        if isinstance(anim, dict) and 'animation' in anim and im.height > im.width:
            a = anim['animation'] or {}
            w = int(a.get('width', im.width))
            h = int(a.get('height', w))
            frames = a.get('frames') or [0]
            first = frames[0]['index'] if isinstance(frames[0], dict) else frames[0]
            per_row = max(1, im.width // max(1, w))
            fx, fy = (int(first) % per_row) * w, (int(first) // per_row) * h
            if fy + h > im.height:
                fx, fy = 0, 0
            im = im.crop((fx, fy, fx + w, fy + h))
        return im

    def texture(self, ref: str) -> Image.Image | None:
        """'minecraft:block/stone' -> the texture image."""
        ns, _, path = ref.partition(':') if ':' in ref else ('minecraft', '', ref)
        return self.image(f'assets/{ns}/textures/{path}.png')

    def close(self) -> None:
        self._zip.close()


_current: tuple[str, Assets] | None = None
_current_lock = threading.Lock()


def current() -> Assets | None:
    """The imported assets, or None when the administrator has not imported any."""
    global _current
    meta_path = _meta_path()
    try:
        stamp = f'{meta_path}:{meta_path.stat().st_mtime_ns}'
    except FileNotFoundError:
        return None
    with _current_lock:
        if _current and _current[0] == stamp:
            return _current[1]
        try:
            meta = json.loads(meta_path.read_text())
            zip_path = assets_dir() / meta['file']
            assets = Assets(zip_path, meta)
        except (OSError, ValueError, KeyError, zipfile.BadZipFile):
            log.warning('The imported Minecraft assets are unreadable; import them again.')
            return None
        _current = (stamp, assets)
        return assets


def current_id() -> str:
    a = current()
    return a.id if a else 'none'


def status() -> dict | None:
    a = current()
    if not a:
        return None
    return {**a.meta, 'size': (assets_dir() / a.meta['file']).stat().st_size, 'langs': mcnames.installed()}


def missing_languages() -> list[str]:
    """Minecraft codes of the interface languages whose block names are not downloaded yet."""
    from ..i18n import catalogs
    return sorted({mcnames.minecraft_code(c) for c in catalogs()} - set(mcnames.installed()))


# ---------------------------------------------------------------- importing


# one import or removal at a time (an uploaded jar while a download is importing, two admins...):
# each one replaces the pack and deletes the others, so they must not overlap
_import_lock = threading.Lock()


def import_jar(src: Path, source: str) -> dict:
    """Keep what Kuramatic needs from a client.jar. Returns the new pack.json contents."""
    with _import_lock:
        return _import_jar(src, source)


def _import_jar(src: Path, source: str) -> dict:
    try:
        zin = zipfile.ZipFile(src)
    except (zipfile.BadZipFile, OSError) as e:
        raise AssetError('assets.error_not_jar') from e
    with zin:
        infos = [i for i in zin.infolist() if not i.is_dir()]
        names = {i.filename for i in infos}
        if not all(r in names for r in REQUIRED):
            raise AssetError('assets.error_not_client')
        kept = [i for i in infos if KEEP.match(i.filename)]
        if len(kept) > MAX_ENTRIES or sum(i.file_size for i in kept) > MAX_KEPT_BYTES:
            raise AssetError('assets.error_not_client')
        version = {}
        if 'version.json' in names:
            try:
                version = json.loads(zin.read('version.json'))
            except ValueError:
                version = {}
        d = assets_dir()
        for stale in [*d.glob('.import-*.zip'), *d.glob('.pack-*.json')]:   # left by a crash
            stale.unlink(missing_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=d, prefix='.import-', suffix='.zip')
        os.close(fd)
        h = hashlib.sha1(f'kuramatic-assets-{FORMAT}'.encode())
        try:
            with zipfile.ZipFile(tmp_name, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as zout:
                for info in sorted(kept, key=lambda i: i.filename):
                    data = zin.read(info)
                    h.update(info.filename.encode())
                    h.update(hashlib.sha1(data).digest())
                    zi = zipfile.ZipInfo(info.filename, date_time=(2020, 1, 1, 0, 0, 0))
                    zi.compress_type = zipfile.ZIP_DEFLATED
                    zout.writestr(zi, data)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise
    pack_id = h.hexdigest()[:12]
    file_name = f'minecraft-{pack_id}.zip'
    os.replace(tmp_name, d / file_name)
    meta = {
        'id': pack_id, 'format': FORMAT, 'file': file_name,
        'version': str(version.get('id') or version.get('name') or ''),
        'data_version': version.get('world_version'),
        'source': source, 'files': len(kept),
        'imported': datetime.now(timezone.utc).isoformat(timespec='seconds'),
    }
    fd, tmp_meta = tempfile.mkstemp(dir=d, prefix='.pack-', suffix='.json')
    with os.fdopen(fd, 'w') as fh:
        fh.write(json.dumps(meta, indent=2))
    os.replace(tmp_meta, _meta_path())
    for old in d.glob('minecraft-*.zip'):
        if old.name != file_name:
            old.unlink(missing_ok=True)
    shutil.rmtree(d / 'icons', ignore_errors=True)
    log.info('Imported Minecraft %s assets (%d files, id %s) from %s', meta['version'], len(kept), pack_id, source)
    return meta


def remove() -> None:
    with _import_lock:
        _remove()


def _remove() -> None:
    global _current
    d = assets_dir()
    _meta_path().unlink(missing_ok=True)
    with _current_lock:
        _current = None
    for old in d.glob('minecraft-*.zip'):
        old.unlink(missing_ok=True)
    shutil.rmtree(d / 'icons', ignore_errors=True)


def icon_cache_dir(assets: Assets) -> Path:
    d = assets_dir() / 'icons' / assets.id
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------- downloading from Mojang


@dataclass
class Job:
    state: str = 'idle'                    # idle | running | done | error
    step: str = ''                         # manifest | download | import
    done: int = 0
    total: int = 0
    version: str = ''
    error: str = ''
    kind: str = ''                         # textures | names
    started: float = 0.0
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def snapshot(self) -> dict:
        with self.lock:
            return {'state': self.state, 'kind': self.kind, 'step': self.step, 'done': self.done, 'total': self.total,
                    'version': self.version, 'error': self.error}

    def update(self, **kw) -> None:
        with self.lock:
            for k, v in kw.items():
                setattr(self, k, v)


job = Job()


def _open(url: str, timeout: float = 30, headers: dict | None = None, method: str = 'GET'):
    if not url.startswith(MOJANG_HOSTS):
        raise AssetError('assets.error_download')
    req = urllib.request.Request(url, method=method, headers={'User-Agent': f'Kuramatic/{__version__}', **(headers or {})})
    return urllib.request.urlopen(req, timeout=timeout)       # noqa: S310 - fixed Mojang hosts only


def _range(url: str, start: int, end: int) -> bytes:
    """Bytes start..end-1 of a file on Mojang's servers (a partial request)."""
    with _open(url, headers={'Range': f'bytes={start}-{end - 1}'}) as r:
        if r.status != 206:
            raise AssetError('assets.error_download')
        data = r.read(end - start + 1)
    if len(data) != end - start:
        raise AssetError('assets.error_download')
    return data


def _english_from_jar(client: dict) -> dict:
    """en_us.json is only shipped inside the client.jar. Instead of downloading the whole jar (~45 MB),
    read the zip's directory from its end and then just that one file (a few hundred KB), with
    partial requests. Its CRC from the zip directory checks what arrives."""
    import struct
    import zlib
    url, size = client['url'], int(client.get('size') or 0)
    if not size:
        with _open(url, method='HEAD') as r:
            size = int(r.headers.get('Content-Length') or 0)
    if size < 22:
        raise AssetError('assets.error_download')
    tail = _range(url, max(0, size - 65 * 1024), size)
    at = tail.rfind(b'PK\x05\x06')                                # end of central directory
    if at < 0:
        raise AssetError('assets.error_not_client')
    cd_size, cd_offset = struct.unpack('<II', tail[at + 12:at + 20])
    tail_start = size - len(tail)
    cd = tail[cd_offset - tail_start:cd_offset - tail_start + cd_size] if cd_offset >= tail_start \
        else _range(url, cd_offset, cd_offset + cd_size)
    pos, entry = 0, None
    while pos + 46 <= len(cd) and cd[pos:pos + 4] == b'PK\x01\x02':
        method, _, _, crc, csize, usize, nlen, xlen, clen = struct.unpack('<HHHIIIHHH', cd[pos + 10:pos + 34])
        offset = struct.unpack('<I', cd[pos + 42:pos + 46])[0]
        if cd[pos + 46:pos + 46 + nlen] == ENGLISH.encode():
            entry = (method, crc, csize, usize, offset)
            break
        pos += 46 + nlen + xlen + clen
    if entry is None or entry[3] > 16 * 1024 * 1024:
        raise AssetError('assets.error_not_client')
    method, crc, csize, usize, offset = entry
    head = _range(url, offset, offset + 30)
    nlen, xlen = struct.unpack('<HH', head[26:30])
    start = offset + 30 + nlen + xlen
    raw = _range(url, start, start + csize)
    data = zlib.decompress(raw, -15) if method == 8 else raw if method == 0 else None
    if data is None or zlib.crc32(data) != crc:
        raise AssetError('assets.error_checksum')
    return json.loads(data)


def _json(url: str):
    with _open(url) as r:
        return json.loads(r.read(16 * 1024 * 1024))


def _version_json(version_id: str | None = None) -> dict:
    """Mojang's description of a release (the latest one when no id is given)."""
    manifest = _json(MANIFEST)
    wanted = version_id or manifest['latest']['release']
    entry = next((v for v in manifest['versions'] if v['id'] == wanted), None)
    if entry is None:
        raise AssetError('assets.error_lang_version')
    version = _json(entry['url'])
    version.setdefault('id', wanted)
    return version


def _download_languages(version: dict) -> None:
    """Block and item names for the interface languages, from the release's asset index."""
    codes = missing_languages()
    if not codes:
        return
    index = (version.get('assetIndex') or {}).get('url')
    if not index:
        return
    objects = _json(index).get('objects', {})
    job.update(step='lang', done=0, total=len(codes))
    for code in codes:
        if code == 'en_us':                                   # not an asset of its own: inside the jar
            mcnames.save('en_us', _english_from_jar(version['downloads']['client']))
            job.update(done=job.done + 1)
            continue
        obj = objects.get(f'minecraft/lang/{code}.json')
        if obj and re.fullmatch(r'[0-9a-f]{40}', obj.get('hash', '')):
            h = obj['hash']
            with _open(f'{RESOURCES}{h[:2]}/{h}') as r:
                data = r.read(8 * 1024 * 1024)
            if hashlib.sha1(data).hexdigest() != h:
                raise AssetError('assets.error_checksum')
            mcnames.save(code, json.loads(data))
        else:
            log.info('Minecraft has no %s translation; English names are used', code)
        job.update(done=job.done + 1)


def _run(work) -> None:
    try:
        work()
        job.update(state='done')
    except AssetError as e:
        job.update(state='error', error=str(e))
    except Exception as e:                     # noqa: BLE001 - network errors of every kind
        log.warning('Downloading from Mojang failed: %s', e)
        job.update(state='error', error='assets.error_download')


def _download_latest() -> None:
    tmp = None
    try:
        job.update(step='manifest')
        version = _version_json()
        client = version['downloads']['client']
        job.update(step='download', version=version['id'], total=int(client.get('size', 0)), done=0)
        tmp_dir = get_settings().data_dir / 'tmp'
        tmp_dir.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=tmp_dir, prefix='client-', suffix='.jar')
        tmp = Path(name)
        sha1 = hashlib.sha1()
        with os.fdopen(fd, 'wb') as out, _open(client['url'], timeout=60) as r:
            while chunk := r.read(256 * 1024):
                out.write(chunk)
                sha1.update(chunk)
                job.update(done=job.done + len(chunk))
                if job.done > 200 * 1024 * 1024:
                    raise AssetError('assets.error_download')
        if client.get('sha1') and sha1.hexdigest() != client['sha1']:
            raise AssetError('assets.error_checksum')
        job.update(step='import')
        import_jar(tmp, 'mojang')
        tmp.unlink(missing_ok=True)
        tmp = None
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def _download_names() -> None:
    """The block names of the latest release, whatever the textures are (or without any)."""
    job.update(step='manifest')
    version = _version_json()
    job.update(version=version['id'])
    _download_languages(version)


def remove_names() -> None:
    shutil.rmtree(mcnames.lang_dir(), ignore_errors=True)


def _start(work, kind: str) -> bool:
    with job.lock:
        if job.state == 'running':
            return False
        job.state, job.step, job.done, job.total, job.error, job.version = 'running', 'manifest', 0, 0, '', ''
        job.kind = kind
        job.started = time.time()
    threading.Thread(target=_run, args=(work,), name='kuramatic-assets', daemon=True).start()
    return True


def start_names_download() -> bool:
    """Fetch only the translated block names (no jar needed)."""
    return _start(_download_names, 'names')


def start_download() -> bool:
    """Start downloading the latest release in the background. False if one is running."""
    return _start(_download_latest, 'textures')
