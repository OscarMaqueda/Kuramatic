"""Minecraft textures imported from a client.jar: import, model resolution, icons, textured
previews, the admin page and the download from Mojang (against a local fake server).
Everything runs on a tiny home-made jar (builders.fake_client_jar), never on Mojang's files."""
import gzip
import os
import hashlib
import http.server
import io
import json
import re
import threading
import zipfile

import numpy as np
import pytest
from PIL import Image

from kuramatic.mcassets import store
from kuramatic.mcassets.blocks import Blocks
from kuramatic.mcassets.items import Icons
from kuramatic.schematic import preview

from . import builders as b
from .conftest import csrf_of, setup_admin
from .test_web import upload


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    from kuramatic.config import get_settings
    monkeypatch.setenv('KURAMATIC_DATA_DIR', str(tmp_path / 'data'))
    get_settings.cache_clear()
    yield tmp_path / 'data'
    get_settings.cache_clear()


def _import(tmp_path, **kw):
    jar = tmp_path / 'client.jar'
    jar.write_bytes(b.fake_client_jar(**kw))
    return store.import_jar(jar, 'upload')


def test_import_keeps_only_models_and_textures(data_dir, tmp_path):
    meta = _import(tmp_path)
    assert meta['version'] == 'test-1' and meta['data_version'] == 4189
    kept = zipfile.ZipFile(data_dir / 'assets' / meta['file']).namelist()
    assert 'assets/minecraft/textures/block/stone.png' in kept
    assert not any(n.endswith('.class') or n.endswith('sounds.json') for n in kept)
    a = store.current()
    assert a is not None and a.version == 'test-1' and a.texture('minecraft:block/stone').size == (16, 16)
    store.remove()
    assert store.current() is None and not list((data_dir / 'assets').glob('*.zip'))


def test_other_files_are_refused(data_dir, tmp_path):
    bad = tmp_path / 'x.jar'
    bad.write_bytes(b'not a zip')
    with pytest.raises(store.AssetError, match='error_not_jar'):
        store.import_jar(bad, 'upload')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr('assets/somemod/textures/block/a.png', b'')
    bad.write_bytes(buf.getvalue())
    with pytest.raises(store.AssetError, match='error_not_client'):
        store.import_jar(bad, 'upload')
    assert store.current() is None


def test_models_resolve_like_the_game(data_dir, tmp_path):
    _import(tmp_path)
    blocks = Blocks(store.current())
    stone = blocks.alternatives('minecraft:stone')
    assert len(stone) == 2                                      # random rotations, like in game
    rm = stone[0][1]
    assert len(rm.quads) == 6 and rm.occludes == 0b111111 and rm.full and not rm.glassy
    glass = blocks.alternatives('minecraft:glass')[0][1]
    assert glass.glassy and glass.occludes == 0                 # see-through: hides nothing
    slab = blocks.alternatives('minecraft:oak_slab[type=bottom,waterlogged=false]')[0][1]
    assert slab.occludes == 1 << 2                              # only its bottom is a full face
    up = [q for q in slab.quads if q.face == 3][0]
    assert {p[1] for p in up.pos} == {0.5} and up.cull is None
    assert not blocks.alternatives('somemod:machine')[0][1].known


def test_textured_preview(data_dir, tmp_path):
    _import(tmp_path)
    blocks = Blocks(store.current())
    keys = np.array([0, 1], dtype=np.int64)                     # stone next to glass
    data = preview.build((2, 1, 1), keys, np.array([0, 1], np.int32), ['minecraft:stone', 'minecraft:glass'], blocks)
    head = preview.stats(data)
    # stone shows all 6 faces (glass hides nothing); glass loses the face against the stone
    assert head['textured'] and head['count'] == 11
    raw = gzip.decompress(data)
    atlas = Image.open(io.BytesIO(raw[len(raw) - head['atlas']['bytes']:]))
    assert atlas.mode == 'RGBA' and atlas.width >= 18


def test_icons_are_rendered_from_the_models(data_dir, tmp_path):
    _import(tmp_path)
    icons = Icons(Blocks(store.current()))
    cube = icons.render('minecraft:stone')
    assert cube.size == (64, 64)
    assert cube.getpixel((32, 32))[3] == 255 and cube.getpixel((1, 1))[3] == 0      # a box, transparent around
    stick = icons.render('minecraft:stick')
    px = stick.load()
    assert px[0, 0][3] == 255 and px[63, 0][3] == 0                                 # the 16x16 sprite, 4x, crisp
    assert icons.render('minecraft:nothing_like_this') is None
    assert icons.png('minecraft:stone')[:8] == b'\x89PNG\r\n\x1a\n'


def test_admin_imports_from_the_web(make_client):
    c = make_client()
    setup_admin(c)
    page = c.get('/admin/textures?welcome=1')
    assert page.status_code == 200 and 'client.jar' in page.text
    token = csrf_of(page.text)
    r = c.post('/admin/textures/upload', data={'csrf_token': token, 'welcome': '1'},
               files={'jar': ('client.jar', b.fake_client_jar(), 'application/java-archive')})
    assert r.status_code == 303 and 'done=imported' in r.headers['location']
    assert 'test-1' in c.get('/admin/textures').text
    loc, _ = upload(c, data=b.structure((1, 1, 1), ['minecraft:stone'], [((0, 0, 0), 0)]))
    detail = c.get(loc).text
    assert re.search(r'<img class="mi" src="/icons/minecraft/stone\.png\?v=\w+"', detail)
    icon = c.get('/icons/minecraft/stone.png')
    assert icon.status_code == 200 and icon.headers['content-type'] == 'image/png'
    sid = int(loc.split('/')[2].split('-')[0])
    assert preview.stats(gzip.compress(c.get(f'/s/{sid}/preview.krv').content))['textured']
    r = c.post('/admin/textures/remove', data={'csrf_token': token})
    assert r.status_code == 303 and c.get('/icons/minecraft/stone.png').status_code == 404
    assert '<img class="mi"' not in c.get(loc).text


def test_textures_page_is_for_admins(make_client):
    c = make_client(KURAMATIC_REGISTRATION='true')
    setup_admin(c)
    c.post('/logout', data={'csrf_token': csrf_of(c.get('/').text)})
    page = c.get('/register')
    c.post('/register', data={'csrf_token': csrf_of(page.text), 'username': 'member', 'password': 'p' * 10,
                              'confirm': 'p' * 10})
    assert c.get('/admin/textures').status_code == 403
    token = csrf_of(c.get('/').text)
    r = c.post('/admin/textures/upload', data={'csrf_token': token},
               files={'jar': ('client.jar', b.fake_client_jar(), 'application/java-archive')})
    assert r.status_code == 403 and store.current() is None


class _FakeMojang(http.server.BaseHTTPRequestHandler):
    files: dict = {}

    def do_GET(self):                                          # noqa: N802
        body = self.files.get(self.path)
        if body is None:
            self.send_error(404)
            return
        rng = self.headers.get('Range', '')
        if rng.startswith('bytes='):                           # partial requests, like Mojang's CDN
            a, _, b = rng[6:].partition('-')
            part = body[int(a):int(b) + 1]
            self.send_response(206)
            self.send_header('Content-Range', f'bytes {a}-{int(a) + len(part) - 1}/{len(body)}')
            self.send_header('Content-Length', str(len(part)))
            self.end_headers()
            self.wfile.write(part)
            self.server.ranges = getattr(self.server, 'ranges', 0) + len(part)
            return
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.mark.parametrize('good_checksum', [True, False])
def test_download_from_mojang(data_dir, monkeypatch, good_checksum):
    jar = b.fake_client_jar(version='26.9')
    es = json.dumps({'block.minecraft.stone': 'Piedra', 'menu.quit': 'Salir'}).encode()
    es_hash = hashlib.sha1(es).hexdigest()
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _FakeMojang)
    base = f'http://127.0.0.1:{server.server_port}/'
    _FakeMojang.files = {
        '/manifest.json': json.dumps({'latest': {'release': '26.9'},
                                      'versions': [{'id': '26.9', 'url': base + 'v.json'}]}).encode(),
        '/v.json': json.dumps({'assetIndex': {'url': base + 'index.json'}, 'downloads': {'client': {
            'url': base + 'client.jar', 'size': len(jar),
            'sha1': hashlib.sha1(jar).hexdigest() if good_checksum else '0' * 40}}}).encode(),
        '/client.jar': jar,
        '/index.json': json.dumps({'objects': {'minecraft/lang/es_es.json': {'hash': es_hash, 'size': len(es)}}}).encode(),
        f'/{es_hash[:2]}/{es_hash}': es,
    }
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(store, 'MANIFEST', base + 'manifest.json')
    monkeypatch.setattr(store, 'MOJANG_HOSTS', (base,))
    monkeypatch.setattr(store, 'RESOURCES', base)
    try:
        store.job.update(state='running', error='')
        store._run(store._download_latest)
    finally:
        server.shutdown()
    snap = store.job.snapshot()
    if good_checksum:
        assert snap['state'] == 'done' and store.current().version == '26.9'
        from kuramatic.mcassets import names
        assert names.installed() == []                                  # textures never bring names
        assert names.name('minecraft:purple_wool', 'es') == 'Purple Wool'  # not in any file: from the id
    else:
        assert snap['state'] == 'error' and snap['error'] == 'assets.error_checksum' and store.current() is None
    assert not list((data_dir / 'tmp').glob('client-*.jar'))           # the jar never stays


def test_only_mojang_hosts_are_contacted(data_dir):
    with pytest.raises(store.AssetError):
        store._open('https://example.com/client.jar')


def test_names_download_needs_no_jar(data_dir, monkeypatch):
    from kuramatic.mcassets import names
    jar = b.fake_client_jar(extra={'filler.bin': os.urandom(2_000_000)})     # English is in here
    es = json.dumps({'block.minecraft.stone': 'Piedra'}).encode()
    h = hashlib.sha1(es).hexdigest()
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _FakeMojang)
    base = f'http://127.0.0.1:{server.server_port}/'
    _FakeMojang.files = {
        '/manifest.json': json.dumps({'latest': {'release': '26.9'}, 'versions': [{'id': '26.9', 'url': base + 'v.json'}]}).encode(),
        '/v.json': json.dumps({'assetIndex': {'url': base + 'index.json'},
                               'downloads': {'client': {'url': base + 'client.jar', 'size': len(jar)}}}).encode(),
        '/client.jar': jar,
        '/index.json': json.dumps({'objects': {'minecraft/lang/es_es.json': {'hash': h, 'size': len(es)}}}).encode(),
        f'/{h[:2]}/{h}': es,
    }
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(store, 'MANIFEST', base + 'manifest.json')
    monkeypatch.setattr(store, 'MOJANG_HOSTS', (base,))
    monkeypatch.setattr(store, 'RESOURCES', base)
    try:
        assert store.current() is None
        store.job.update(state='running', error='')
        store._run(store._download_names)
    finally:
        server.shutdown()
    assert store.job.snapshot()['state'] == 'done', store.job.snapshot()
    assert store.current() is None                                  # no textures involved
    assert names.installed() == ['en_us', 'es_es'] and names.name('minecraft:stone', 'es') == 'Piedra'
    assert names.name('minecraft:stick', 'en') == 'Stick'          # official English, from the jar
    assert server.ranges < 100_000 < len(jar)                       # only bits of the jar were read
    assert store.missing_languages() == []
    store.remove_names()
    assert names.installed() == [] and store.missing_languages() == ['en_us', 'es_es']
