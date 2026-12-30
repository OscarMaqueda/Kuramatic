"""The web app end to end: setup, auth modes, uploads, permissions, search, API."""
import gzip
import io
import json
import re
import zipfile

from PIL import Image
from sqlalchemy import select

from kuramatic import db, storage
from kuramatic.models import Favorite

from . import builders as b
from .conftest import csrf_of, setup_admin

BUILD = b.structure((3, 2, 1), ['minecraft:pale_oak_planks', 'minecraft:stone'],
                    [((0, 0, 0), 0), ((1, 0, 0), 1), ((2, 0, 0), 1), ((1, 1, 0), 1)],
                    data_version=4189, author='Builder')


def upload(client, name='My build', data=BUILD, filename='{1.21.4+} build.nbt', photos=None, **fields):
    photos = [b.png()] if photos is None else photos
    page = client.get('/upload')
    assert page.status_code == 200, page.status_code
    token = csrf_of(page.text)
    r = client.post('/api/uploads', files={'file': (filename, data)}, headers={'X-CSRF-Token': token})
    assert r.status_code == 200, r.text
    info = r.json()
    form = {'csrf_token': token, 'token': info['token'], 'name': name, 'version_min': '1.21.4',
            'tags': 'Decoration, Castle', 'author': info.get('author') or ''} | fields
    files = [('photos', (f'p{i}.png', p, 'image/png')) for i, p in enumerate(photos)] or None
    r = client.post('/upload', data=form, files=files)
    assert r.status_code == 303, r.text
    return r.headers['location'], info


def test_first_run_goes_to_setup_and_needs_csrf(make_client):
    c = make_client()
    r = c.get('/')
    assert r.status_code == 303 and r.headers['location'] == '/setup'
    r = c.post('/setup', data={'username': 'admin', 'password': 'x' * 10, 'confirm': 'x' * 10})
    assert r.status_code == 403                        # no CSRF token
    setup_admin(c)
    assert c.get('/').status_code == 200
    assert c.get('/setup').status_code == 303          # only once


def test_private_by_default(make_client):
    c = make_client()
    setup_admin(c)
    c.cookies.clear()
    r = c.get('/')
    assert r.status_code == 303 and r.headers['location'].startswith('/login')
    assert c.get('/api/schematics').status_code == 401


def test_upload_view_download_and_preview(make_client):
    c = make_client()
    setup_admin(c)
    loc, info = upload(c, photos=[b.png()])
    assert info['min_version']['version'] == '1.21.4' and info['author'] == 'Builder'
    page = c.get(loc)
    assert page.status_code == 200
    assert 'My build' in page.text and '1.21.4+' in page.text and 'Pale Oak Planks' in page.text
    sid = int(loc.split('/')[2].split('-')[0])
    d = c.get(f'/s/{sid}/download')
    assert d.status_code == 200 and d.content == BUILD
    assert 'build.nbt' in d.headers['content-disposition']
    p = c.get(f'/s/{sid}/preview.krv')
    assert p.status_code == 200 and p.content[:4] == b'KRV3'     # client already gunzipped it
    api = c.get(f'/api/schematics/{sid}').json()
    assert api['downloads'] == 1 and api['tags'] == ['Castle', 'Decoration']
    assert api['analysis']['materials'][0]['item'] == 'minecraft:stone'
    photo = api['photos'][0]
    assert c.get(photo).status_code == 200
    assert c.get(photo.replace('.webp', '-thumb.webp')).status_code == 200


def test_photos_lose_their_gps_metadata(make_client, tmp_path):
    c = make_client()
    setup_admin(c)
    loc, _ = upload(c, photos=[b.png(exif_gps=True)])
    sid = int(loc.split('/')[2].split('-')[0])
    stored = c.get(f'/api/schematics/{sid}').json()['photos'][0].split('/')[-1][:-5]
    full, _ = storage.photo_paths(stored)
    with Image.open(full) as im:
        assert im.format == 'WEBP'
        assert not im.info.get('exif')


def test_avif_photos(make_client, tmp_path):
    out = io.BytesIO()
    Image.new('RGB', (64, 48), (200, 10, 10)).save(out, 'AVIF')
    c = make_client()
    setup_admin(c)
    upload(c, photos=[out.getvalue()])
    photo = next(p for p in (tmp_path / 'data' / 'photos').iterdir() if 'thumb' not in p.name)
    with Image.open(photo) as img:
        assert img.format == 'WEBP' and img.size == (64, 48) and img.getpixel((30, 20))[0] > 150


def test_public_mode_lets_visitors_browse_but_not_upload(make_client):
    c = make_client(KURAMATIC_PUBLIC='true')
    setup_admin(c)
    loc, _ = upload(c)
    c.cookies.clear()
    assert c.get('/').status_code == 200
    assert c.get(loc).status_code == 200
    r = c.get('/upload')
    assert r.status_code == 303 and r.headers['location'].startswith('/login')


def test_open_mode_has_no_accounts(make_client):
    c = make_client(KURAMATIC_AUTH='false')
    assert c.get('/').status_code == 200
    assert c.get('/login').status_code == 303
    loc, _ = upload(c)
    page = c.get(loc).text
    assert 'Open mode' in page and '/edit' in page


def test_registration_switch(make_client):
    c = make_client()
    setup_admin(c)
    assert c.get('/register').status_code == 404
    c2 = make_client(KURAMATIC_REGISTRATION='true')
    c2.cookies.clear()
    r = c2.get('/register')
    assert r.status_code == 200
    r = c2.post('/register', data={'csrf_token': csrf_of(r.text), 'username': 'friend',
                                   'password': 'longenough', 'confirm': 'longenough'})
    assert r.status_code == 303
    assert c2.get('/admin/users').status_code == 403      # a registered user is not an admin


def test_owners_and_admins(make_client):
    c = make_client(KURAMATIC_REGISTRATION='true')
    setup_admin(c)
    loc, _ = upload(c, name='Admin build')
    sid = loc.split('/')[2].split('-')[0]
    c.cookies.clear()
    r = c.get('/register')
    c.post('/register', data={'csrf_token': csrf_of(r.text), 'username': 'friend',
                              'password': 'longenough', 'confirm': 'longenough'})
    assert c.get(f'/s/{sid}/edit').status_code == 403
    token = csrf_of(c.get('/').text)
    assert c.post(f'/s/{sid}/delete', data={'csrf_token': token}).status_code == 403
    own, _ = upload(c, name='Friend build')
    own_id = own.split('/')[2].split('-')[0]
    assert c.get(f'/s/{own_id}/edit').status_code == 200


def test_edit_and_delete(make_client):
    c = make_client()
    setup_admin(c)
    loc, _ = upload(c, photos=[b.png((200, 30, 30)), b.png((30, 30, 200))])
    sid = loc.split('/')[2].split('-')[0]
    page = c.get(f'/s/{sid}/edit').text
    token = csrf_of(page)
    api = c.get(f'/api/schematics/{sid}').json()
    assert len(api['photos']) == 2
    ids = re.findall(r'name="photo_delete" value="(\d+)"', page)
    r = c.post(f'/s/{sid}/edit', data={'csrf_token': token, 'name': 'Renamed', 'version_min': '1.21.4',
                                       'version_max': '1.21.11', 'tags': 'Farm',
                                       'photo_delete': ids[0], 'photo_order': ','.join(ids[::-1])})
    assert r.status_code == 303 and r.headers['location'].endswith('-renamed')
    api = c.get(f'/api/schematics/{sid}').json()
    assert api['name'] == 'Renamed' and api['tags'] == ['Farm'] and api['uploaded_by'] == 'admin'
    assert len(api['photos']) == 1 and api['version_max'] == '1.21.11'
    assert c.get('/api/tags').json() == ['Farm']           # unused tags are forgotten
    page = c.get(f'/s/{sid}/edit').text
    last = re.findall(r'name="photo_delete" value="(\d+)"', page)
    r = c.post(f'/s/{sid}/edit', data={'csrf_token': token, 'name': 'Renamed', 'version_min': '1.21.4',
                                       'photo_delete': last})
    assert r.status_code == 422                            # the last photo cannot go
    r = c.post(f'/s/{sid}/delete', data={'csrf_token': token})
    assert r.status_code == 303
    assert c.get(f'/s/{sid}').status_code == 404


def test_only_editing_changes_the_edited_date(make_client):
    c = make_client(KURAMATIC_REGISTRATION='true')
    password = setup_admin(c)
    loc, _ = upload(c)
    sid = loc.split('/')[2].split('-')[0]

    def edited():
        return c.get(f'/api/schematics/{sid}').json()['updated_at']
    before = edited()
    c.get(f'/s/{sid}/download')
    c.cookies.clear()
    _register(c, 'friend')
    r = c.post(f'/s/{sid}/rate', data={'csrf_token': csrf_of(c.get(loc).text), 'stars': '5'})
    assert r.status_code == 303 and edited() == before
    c.cookies.clear()
    c.post('/login', data={'csrf_token': csrf_of(c.get('/login').text), 'username': 'admin', 'password': password})
    r = c.post(f'/s/{sid}/edit', data={'csrf_token': csrf_of(c.get(f'/s/{sid}/edit').text), 'name': 'New name',
                                       'version_min': '1.21.4'})
    assert r.status_code == 303 and edited() > before


def test_validation_errors_keep_the_upload(make_client):
    c = make_client()
    setup_admin(c)
    page = c.get('/upload')
    token = csrf_of(page.text)
    info = c.post('/api/uploads', files={'file': ('a.nbt', BUILD)}, headers={'X-CSRF-Token': token}).json()
    r = c.post('/upload', data={'csrf_token': token, 'token': info['token'], 'name': '',
                                'version_min': 'one point twenty', 'source_url': 'javascript:alert(1)'})
    assert r.status_code == 422
    assert info['token'] in r.text                     # the file does not have to be sent again
    assert 'Required.' in r.text and 'http://' in r.text
    assert 'Add at least one photo' in r.text          # a photo is mandatory
    r = c.post('/upload', data={'csrf_token': token, 'token': info['token'], 'name': 'x', 'version_min': ''},
               files=[('photos', ('a.png', b.png(), 'image/png'))])
    assert r.status_code == 422 and 'Required.' in r.text      # so is the minimum version


def test_bad_files_are_refused(make_client):
    c = make_client(KURAMATIC_MAX_UPLOAD_MB='1')
    setup_admin(c)
    token = csrf_of(c.get('/upload').text)
    r = c.post('/api/uploads', files={'file': ('x.nbt', b'not nbt at all')}, headers={'X-CSRF-Token': token})
    assert r.status_code == 422 and r.json()['error'] == 'error.bad_schematic'
    big = gzip.compress(b'\0' * 10) + b'\0' * (2 * 1024 * 1024)
    r = c.post('/api/uploads', files={'file': ('x.nbt', big)}, headers={'X-CSRF-Token': token})
    assert r.status_code == 413
    r = c.post('/api/uploads', files={'file': ('x.nbt', BUILD)})            # no CSRF header
    assert r.status_code == 403


def test_search_filters(make_client):
    c = make_client()
    setup_admin(c)
    upload(c, name='Castillo Japonés', tags='Decoración')
    upload(c, name='Iron farm', tags='Farm', version_min='1.20', version_max='1.20.6')
    names = lambda **q: [s['name'] for s in c.get('/api/schematics', params=q).json()['items']]  # noqa: E731
    assert names(q='japones') == ['Castillo Japonés']            # accents do not matter
    assert names(tag='Farm') == ['Iron farm']
    assert names(version='1.20.4') == ['Iron farm']
    assert names(version='1.21.4') == ['Castillo Japonés']
    assert sorted(names()) == ['Castillo Japonés', 'Iron farm']
    upload(c, name='Granja decorada', tags='Farm, Decoración')
    assert sorted(names(tag='farm')) == ['Granja decorada', 'Iron farm']           # case does not matter
    assert names(tag=['Farm', 'Decoración']) == ['Granja decorada']                 # several tags: all of them
    page = c.get('/?tag=Farm&tag=Decoración').text
    # each chosen tag has its own pill, whose × only takes that one out; a chip toggles its tag
    assert 'href="/?tag=Decoraci%C3%B3n"' in page and 'href="/?tag=Farm"' in page
    assert page.count('aria-current="true"') == 2


def test_sub_tags(make_client):
    c = make_client()
    setup_admin(c)
    upload(c, name='Bone', tags='Farm / bone, , /Redstone/')
    upload(c, name='Sugar', tags='farm/sugar')
    upload(c, name='Both', tags='farm/bone, farm/sugar')
    upload(c, name='Farmhouse', tags='Farmhouse, 100%/bone')

    def names(*tags):
        return sorted(i['name'] for i in c.get('/api/schematics', params={'tag': tags}).json()['items'])
    assert c.get('/api/tags').json() == ['100%/bone', 'Farm/bone', 'farm/sugar', 'Farmhouse', 'Redstone']
    assert names('farm') == ['Bone', 'Both', 'Sugar'] and names('FARM/bone') == ['Bone', 'Both']
    assert names('bone') == [] and names('100%') == ['Farmhouse'] and names('10_%') == []

    def bars(url):                                   # {parent: [(label, count, link, on)]}
        page = c.get(url).text
        return {parent: [(label, int(n), href, 'chip-on' in cls) for cls, href, label, n in re.findall(
                    r'<a class="chip ([^"]*)" href="([^"]*)"[^>]*>([^<]*) <span class="chip-n">(\d+)', nav)]
                for parent, nav in re.findall(r'data-drag-scroll="([^"]*)"(.*?)</nav>', page, re.S)}
    top = bars('/')
    assert list(top) == [''] and top[''][0] == ('Farm', 3, '/?tag=Farm', False)      # each schematic once
    farm = bars('/?tag=Farm')
    assert farm[''][0][2:] == ('/', True)
    assert farm['Farm'] == [('bone', 2, '/?tag=Farm%2Fbone', False), ('sugar', 2, '/?tag=farm%2Fsugar', False)]
    bone = bars('/?tag=Farm/bone')
    assert bone[''][0][2:] == ('/?tag=Farm', True)                                   # back to the whole farm
    assert [x[2:] for x in bone['Farm']] == [('/?tag=Farm', True), ('/?tag=Farm%2Fbone&amp;tag=farm%2Fsugar', False)]
    both = bars('/?tag=Farm/bone&tag=farm/sugar')
    assert list(both) == ['', 'Farm'] and both['Farm'][0][2:] == ('/?tag=farm%2Fsugar', True)


def test_a_chain_of_tags_has_no_limit_only_each_tag(make_client):
    c = make_client()
    setup_admin(c)
    chain = '/'.join(f'A rather long tag, number {i}'.replace(',', '') for i in range(20))
    loc, _ = upload(c, tags=chain + ', ' + 'x' * 50 + '/y')
    assert c.get('/api/tags').json() == [chain, 'x' * 40 + '/y']
    page = c.get('/', params={'tag': chain})
    assert loc in page.text
    c.post('/tags/rename', data={'csrf_token': csrf_of(page.text), 'old': chain, 'new': chain + '/More'})
    assert c.get('/api/tags').json()[0] == chain + '/More'
    assert c.get('/api/schematics', params={'tag': chain + '/More'}).json()['total'] == 1


def test_edit_the_tags_of_several_and_rename_them(make_client):
    c = make_client(KURAMATIC_REGISTRATION='true')
    setup_admin(c)
    ids = [int(upload(c, name=name, tags=tags)[0].split('/')[2].split('-')[0])
           for name, tags in (('A', 'Farm, old'), ('B', 'farm/bone, old'), ('C', 'Mob, Farm/bone, Mob/bone'), ('D', 'Farmhouse'))]
    token = csrf_of(c.get('/').text)

    def post(path, **data):
        return c.post(path, data={'csrf_token': token} | data)

    def tags(**q):
        return {s['name']: s['tags'] for s in c.get('/api/schematics', params={'sort': 'name'} | q).json()['items']}
    before = [s['updated_at'] for s in c.get('/api/schematics').json()['items']]

    r = post('/tags', ids=f'{ids[0]},{ids[1]},x', add='New, farm', remove='OLD, nope', next='/?page=2')
    assert r.status_code == 303 and r.headers['location'] == '/?page=2'
    assert tags() == {'A': ['Farm', 'New'], 'B': ['Farm', 'farm/bone', 'New'], 'C': ['farm/bone', 'Mob', 'Mob/bone'], 'D': ['Farmhouse']}
    assert list(tags(q='new')) == ['A', 'B'] and not tags(q='old')               # the search knows
    assert 'old' not in c.get('/api/tags').json()

    # with what is inside it, and together with the ones that were already there
    r = post('/tags/rename', old='Farm', new='Mob')
    assert r.headers['location'] == '/?tag=Mob'
    assert tags() == {'A': ['Mob', 'New'], 'B': ['Mob', 'Mob/bone', 'New'], 'C': ['Mob', 'Mob/bone'], 'D': ['Farmhouse']}
    post('/tags/rename', old='mob', new='MOB/x')                                  # inside itself
    assert tags()['C'] == ['MOB/x', 'MOB/x/bone'] and list(tags(q='mob')) == ['A', 'B', 'C']
    post('/tags/rename', old='New', new='nEW')                                    # only the capitals
    assert c.get('/api/tags').json() == ['Farmhouse', 'MOB/x', 'MOB/x/bone', 'nEW']
    for new in ('a, b', ' / '):                                                   # not one name
        assert post('/tags/rename', old='MOB/x', new=new).status_code == 400
    assert 'rename-dialog' in c.get('/?tag=MOB/x').text and 'rename-dialog' not in c.get('/?tag=nope').text
    assert [s['updated_at'] for s in c.get('/api/schematics').json()['items']] == before

    c.cookies.clear()
    _register(c, 'friend')
    token = csrf_of(c.get('/upload').text)
    assert post('/tags', ids=str(ids[0]), add='z').status_code == post('/tags/rename', old='nEW', new='z').status_code == 403
    assert 'tags-dialog' not in c.get('/?tag=nEW').text and 'rename-dialog' not in c.get('/?tag=nEW').text


def test_a_page_that_no_longer_exists_shows_the_last_one(make_client):
    c = make_client()
    setup_admin(c)
    upload(c, name='Only one')
    assert 'Only one' in c.get('/?page=9').text
    assert c.get('/api/schematics?page=9').json()['items'] == []                  # the API does not repeat any


def test_login_throttle_and_password_change(make_client):
    c = make_client()
    pw = setup_admin(c)
    c.cookies.clear()
    for _ in range(8):
        r = c.get('/login')
        c.post('/login', data={'csrf_token': csrf_of(r.text), 'username': 'admin', 'password': 'wrong'})
    r = c.get('/login')
    r = c.post('/login', data={'csrf_token': csrf_of(r.text), 'username': 'admin', 'password': pw})
    assert r.status_code == 429


def test_env_admin_and_session_invalidation(make_client):
    c = make_client(KURAMATIC_ADMIN_USER='boss', KURAMATIC_ADMIN_PASSWORD='from-the-env-123')
    assert c.get('/').headers['location'].startswith('/login')      # no setup: the env created the admin
    r = c.get('/login')
    r = c.post('/login', data={'csrf_token': csrf_of(r.text), 'username': 'boss', 'password': 'from-the-env-123'})
    assert r.status_code == 303
    old_cookie = c.cookies.get('kuramatic')
    page = c.get('/account')
    r = c.post('/account/password', data={'csrf_token': csrf_of(page.text), 'current': 'from-the-env-123',
                                          'password': 'brand-new-pass', 'confirm': 'brand-new-pass'})
    assert r.status_code == 303
    c.cookies.clear()
    c.cookies.set('kuramatic', old_cookie)          # a session from before the change...
    assert c.get('/').status_code == 303            # ...no longer works


def test_security_headers_and_path_safety(make_client):
    c = make_client(KURAMATIC_PUBLIC='true')
    setup_admin(c)
    r = c.get('/')
    assert "default-src 'self'" in r.headers['content-security-policy']
    assert r.headers['x-content-type-options'] == 'nosniff'
    assert c.get('/photos/..%2f..%2fkuramatic.db').status_code == 404
    assert c.get('/s/999').status_code == 404


def test_spanish_interface(make_client):
    c = make_client(KURAMATIC_LANGUAGE='es')
    r = c.get('/setup')
    assert 'Bienvenido a Kuramatic' in r.text


def test_api_docs_are_hidden(make_client):
    c = make_client(KURAMATIC_PUBLIC='true')
    setup_admin(c)
    for path in ('/docs', '/redoc', '/openapi.json'):
        assert c.get(path).status_code == 404


def test_api_docs_only_for_admins_when_enabled(make_client):
    c = make_client(KURAMATIC_API_DOCS='true', KURAMATIC_PUBLIC='true')
    setup_admin(c)
    assert c.get('/docs').status_code == 200
    assert '/api/schematics' in c.get('/openapi.json').text
    c.cookies.clear()
    assert c.get('/docs').status_code == 303           # visitors are sent to the login page


def test_extra_language_from_the_data_folder(make_client, tmp_path):
    import json
    folder = tmp_path / 'data' / 'locales'
    folder.mkdir(parents=True)
    (folder / 'fr.json').write_text(json.dumps({'_meta': {'name': 'Français'}, 'nav.upload': 'Téléverser'}))
    from kuramatic import i18n
    i18n.catalogs.cache_clear()
    c = make_client()
    setup_admin(c)
    page = c.get('/').text
    assert 'Français' in page and 'Español' in page            # the language menu lists every file
    c.get('/lang/fr')
    page = c.get('/').text
    assert 'Téléverser' in page                                # translated key
    assert 'My account' in page                                # missing keys fall back to English
    i18n.catalogs.cache_clear()


def test_markdown_preview_is_safe(make_client):
    c = make_client()
    setup_admin(c)
    token = csrf_of(c.get('/upload').text)
    r = c.post('/api/uploads/markdown', json={'text': '**bold** <script>alert(1)</script> [x](javascript:alert(1))'},
               headers={'X-CSRF-Token': token})
    html = r.json()['html']
    assert '<strong>bold</strong>' in html
    assert '<script' not in html and 'href="javascript' not in html      # escaped text, no live link
    assert c.post('/api/uploads/markdown', json={'text': 'x'}).status_code == 403     # CSRF


def test_markdown_keeps_single_line_breaks():
    from kuramatic.templating import render_markdown
    assert render_markdown('Credits:\nFarm: A\n\nEnd') == '<p>Credits:<br />\nFarm: A</p>\n<p>End</p>\n'


def test_unknown_pages_get_a_real_404_page(make_client):
    c = make_client()
    setup_admin(c)
    r = c.get('/no/such/page')
    assert r.status_code == 404 and 'text/html' in r.headers['content-type'] and 'error-code' in r.text
    r = c.get('/api/nothing-here')
    assert r.status_code == 404 and r.headers['content-type'].startswith('application/json')


def test_a_new_photo_can_be_the_cover(make_client):
    c = make_client()
    setup_admin(c)
    loc, _ = upload(c, photos=[b.png((10, 10, 200))])
    sid = int(loc.split('/')[2].split('-')[0])
    old = re.search(r'/photos/([\w-]+)-thumb\.webp', c.get(f'/s/{sid}/edit').text).group(1)
    page = c.get(f'/s/{sid}/edit')
    form = {'csrf_token': csrf_of(page.text), 'name': 'My build', 'version_min': '1.21.4', 'tags': '',
            'author': '', 'photo_order': f'n:0,e:{_photo_id(c, sid)}'}
    r = c.post(f'/s/{sid}/edit', data=form, files=[('photos', ('new.png', b.png((200, 20, 20)), 'image/png'))])
    assert r.status_code == 303
    stored = re.findall(r'/photos/([\w-]+?)(?:-thumb)?\.webp', c.get(loc).text)
    assert stored[0] != old and old in stored                    # the new one is first: the cover


def _photo_id(client, sid):
    return int(re.search(r'name="photo_delete" value="(\d+)"', client.get(f'/s/{sid}/edit').text).group(1))


def test_static_files_and_previews_are_safe_to_cache(make_client):
    c = make_client()
    setup_admin(c)
    loc, _ = upload(c)
    html = c.get(loc).text
    css = re.search(r'href="(/static/css/app\.css\?v=(\w+))"', html)
    assert css and css.group(2) != '0.1.0'                         # a hash of the files, not the version
    assert 'immutable' in c.get(css.group(1)).headers['cache-control']
    assert c.get('/static/css/app.css').headers['cache-control'] == 'no-cache'
    src = re.search(r'data-viewer="([^"]+)"', html).group(1).replace('&amp;', '&')
    assert '?v=v4-' in src
    assert 'immutable' in c.get(src).headers['cache-control']
    sid = loc.split('/')[2].split('-')[0]
    assert c.get(f'/s/{sid}/preview.krv?v=old').headers['cache-control'] == 'private, no-cache'


def test_users_page_does_not_show_env_names(make_client):
    c = make_client()
    setup_admin(c)
    assert 'KURAMATIC_' not in c.get('/admin/users').text


def test_setup_leads_to_the_textures_step(make_client):
    c = make_client()
    r = c.get('/setup')
    r = c.post('/setup', data={'csrf_token': csrf_of(r.text), 'username': 'admin', 'password': 'p' * 12, 'confirm': 'p' * 12})
    assert r.status_code == 303 and r.headers['location'] == '/admin/textures?welcome=1'
    page = c.get(r.headers['location']).text
    assert 'href="/"' in page and 'EULA' in page


def _register(c, name):
    home = c.get('/')
    if 'name="csrf_token"' in home.text:                       # logged in: log out first
        c.post('/logout', data={'csrf_token': csrf_of(home.text)})
    page = c.get('/register')
    r = c.post('/register', data={'csrf_token': csrf_of(page.text), 'username': name, 'password': 'p' * 10,
                                  'confirm': 'p' * 10})
    assert r.status_code == 303, r.text


def test_ratings_and_comments(make_client):
    c = make_client(KURAMATIC_REGISTRATION='true')
    setup_admin(c)
    loc, _ = upload(c)
    sid = loc.split('/')[2].split('-')[0]
    page = c.get(loc).text
    assert 'Uploaded by' in page and 'Your rating' not in page      # the uploader cannot rate it
    token = csrf_of(page)
    assert c.post(f'/s/{sid}/rate', data={'csrf_token': token, 'stars': '5'}).status_code == 403

    _register(c, 'bob')
    token = csrf_of(c.get(loc).text)
    r = c.post(f'/s/{sid}/rate', data={'csrf_token': token, 'stars': '4'}, headers={'Accept': 'application/json'})
    assert r.status_code == 200 and r.json()['avg'] == 4 and r.json()['count'] == 1
    c.post(f'/s/{sid}/rate', data={'csrf_token': token, 'stars': '2'})               # rating again replaces it
    api = c.get(f'/api/schematics/{sid}').json()
    assert api['rating'] == 2 and api['rating_count'] == 1
    assert c.post(f'/s/{sid}/rate', data={'csrf_token': token, 'stars': '9'}).status_code == 400
    assert c.get('/?sort=rating').status_code == 200

    r = c.post(f'/s/{sid}/comments', data={'csrf_token': token, 'body': '  Nice <b>build</b>  '})
    assert r.status_code == 303 and '#c' in r.headers['location']
    page = c.get(loc).text
    assert 'Nice &lt;b&gt;build&lt;/b&gt;' in page                            # shown as plain text
    cid = re.search(r'id="c(\d+)"', page).group(1)

    _register(c, 'eve')                                                  # someone else cannot delete it
    token = csrf_of(c.get(loc).text)
    assert c.post(f'/s/{sid}/comments/{cid}/delete', data={'csrf_token': token}).status_code == 403

    c.post('/logout', data={'csrf_token': token})
    r = c.post(f'/s/{sid}/comments', data={'csrf_token': csrf_of(c.get('/login').text), 'body': 'x'})
    assert r.status_code in (302, 303, 307) and '/login' in r.headers['location']

    c.post('/login', data={'csrf_token': csrf_of(c.get('/login').text), 'username': 'admin',
                           'password': 'correct horse battery'})
    token = csrf_of(c.get(loc).text)
    assert c.post(f'/s/{sid}/comments/{cid}/delete', data={'csrf_token': token}).status_code == 303   # admin can
    assert not re.search(r'id="c\d+"', c.get(loc).text)


def test_video_players():
    from kuramatic.templating import video_embed
    assert video_embed('https://youtu.be/jNQXAC9IVRw')['site'] == 'YouTube'
    v = video_embed('https://www.bilibili.com/video/BV1GJ411x7h7/?p=2&share_source=copy')
    assert v == {'site': 'Bilibili', 'src': 'https://player.bilibili.com/player.html?bvid=BV1GJ411x7h7&p=2&autoplay=0'}
    assert video_embed('https://m.bilibili.com/video/av170001')['src'].endswith('aid=170001&p=1&autoplay=0')
    assert video_embed('https://b23.tv/abc123') is None                 # short links stay plain links
    assert video_embed('https://vimeo.com/1') is None


def test_comment_replies_nest_and_deleting_keeps_the_thread(make_client):
    c = make_client(KURAMATIC_REGISTRATION='true')
    setup_admin(c)
    loc, _ = upload(c)
    sid = loc.split('/')[2].split('-')[0]
    token = csrf_of(c.get(loc).text)
    j = {'Accept': 'application/json'}
    r = c.post(f'/s/{sid}/comments', data={'csrf_token': token, 'body': 'first'}, headers=j)
    assert r.status_code == 200 and 'data-comments' in r.json()['html']
    top = int(r.json()['focus'][1:])
    r = c.post(f'/s/{sid}/comments', data={'csrf_token': token, 'body': 'a reply', 'parent_id': str(top)}, headers=j)
    reply = int(r.json()['focus'][1:])
    r = c.post(f'/s/{sid}/comments', data={'csrf_token': token, 'body': 'deeper', 'parent_id': str(reply)}, headers=j)
    deep = int(r.json()['focus'][1:])
    html = r.json()['html']
    # c<deep> sits inside the replies of c<reply>, which sits inside those of c<top>
    assert html.index(f'id="c{top}"') < html.index(f'id="c{reply}"') < html.index(f'id="c{deep}"')
    assert html.count('class="replies"') == 2
    # a reply to a comment of another schematic is refused
    loc2, _ = upload(c, name='Other')
    sid2 = loc2.split('/')[2].split('-')[0]
    c.post(f'/s/{sid2}/comments', data={'csrf_token': token, 'body': 'x', 'parent_id': str(top)})
    assert 'id="c' not in c.get(loc2).text.split('id="comments"')[1].split('</section>')[0].replace('id="comment-body', '')

    # deleting the middle one blanks it (it has a reply); deleting the last one removes both
    r = c.post(f'/s/{sid}/comments/{reply}/delete', data={'csrf_token': token}, headers=j)
    assert 'Deleted comment' in r.json()['html'] and f'id="c{reply}"' in r.json()['html']
    r = c.post(f'/s/{sid}/comments/{deep}/delete', data={'csrf_token': token}, headers=j)
    html = r.json()['html']
    assert f'id="c{reply}"' not in html and f'id="c{deep}"' not in html and f'id="c{top}"' in html
    assert '<span class="chip-n">1</span>' in html


def test_video_link_without_player_is_a_card(make_client):
    c = make_client()
    setup_admin(c)
    loc, _ = upload(c, video_url='https://www.bilibili.tv/en/play/1')
    page = c.get(loc).text
    assert 'class="video-card"' in page and 'bilibili.tv' in page and '<iframe' not in page


def test_deep_threads_continue_on_their_own_view(make_client):
    from kuramatic.services import COMMENT_MAX_DEPTH
    c = make_client()
    setup_admin(c)
    loc, _ = upload(c)
    sid = loc.split('/')[2].split('-')[0]
    token = csrf_of(c.get(loc).text)
    j = {'Accept': 'application/json'}
    parent, ids = '', []
    for i in range(COMMENT_MAX_DEPTH + 2):                      # a chain deeper than the page shows
        r = c.post(f'/s/{sid}/comments', data={'csrf_token': token, 'body': f'level {i}', 'parent_id': parent}, headers=j)
        parent = r.json()['focus'][1:]
        ids.append(parent)
    page = c.get(loc).text
    last_shown = ids[COMMENT_MAX_DEPTH - 1]
    assert f'id="c{last_shown}"' in page and f'id="c{ids[COMMENT_MAX_DEPTH]}"' not in page
    assert f'?thread={last_shown}' in page and 'Continue this thread (2 replies)' in page
    r = c.get(f'/s/{sid}/comments?thread={last_shown}', headers=j)
    html = r.json()['html']
    assert f'id="c{ids[-1]}"' in html and f'id="c{ids[0]}"' not in html and 'All comments' in html
    # replying inside the opened thread keeps it open
    r = c.post(f'/s/{sid}/comments', data={'csrf_token': token, 'body': 'deeper still', 'parent_id': ids[-1],
                                           'thread': last_shown}, headers=j)
    assert 'data-thread-root="' + last_shown + '"' in r.json()['html'] and 'deeper still' in r.json()['html']
    # the folded label counts every reply below, not just the direct ones
    assert '6 replies' in c.get(f'/s/{sid}/comments?thread={ids[1]}', headers=j).json()['html']


def test_comment_time_is_shown(make_client, monkeypatch):
    from datetime import datetime
    from kuramatic.i18n import Translator
    monkeypatch.setenv('TZ', 'Europe/Madrid')
    assert Translator('es').datetime(datetime(2026, 11, 24, 13, 5)) == '14:05 - 24 nov 2026'
    monkeypatch.setenv('TZ', 'UTC')
    assert Translator('en').datetime(datetime(2026, 7, 1, 23, 59)) == '23:59 - Jul 1, 2026'


def test_public_and_registration_together(make_client):
    c = make_client(KURAMATIC_PUBLIC='true', KURAMATIC_REGISTRATION='true', KURAMATIC_ADMIN_USER='admin',
                    KURAMATIC_ADMIN_PASSWORD='correct horse battery')
    page = c.get('/')
    assert page.status_code == 200
    # empty vault, logged out: no "upload a schematic" text, but the way to an account
    assert 'Upload a .litematic' not in page.text and 'No builds yet' in page.text and 'href="/register"' in page.text
    assert c.get('/upload').status_code in (302, 303, 307)
    _register(c, 'newbie')
    loc, _ = upload(c, name='Mine')
    c.post('/logout', data={'csrf_token': csrf_of(c.get(loc).text)})
    assert c.get(loc).status_code == 200 and 'Mine' in c.get('/').text      # still public


def test_pwa_files_answer_without_login(make_client):
    c = make_client()                                   # private vault, not even set up yet
    m = c.get('/manifest.webmanifest')
    assert m.status_code == 200 and m.headers['content-type'].startswith('application/manifest+json')
    icons = m.json()['icons']
    assert any(i.get('purpose') == 'maskable' for i in icons)
    for i in icons:
        assert c.get(i['src']).status_code == 200
    sw = c.get('/sw.js')
    assert sw.status_code == 200 and 'javascript' in sw.headers['content-type'] and "'/offline'" in sw.text
    assert c.get('/offline').status_code == 200
    setup_admin(c)
    c.post('/logout', data={'csrf_token': csrf_of(c.get('/').text)})
    assert c.get('/').status_code in (302, 303, 307)    # pages stay private
    assert c.get('/manifest.webmanifest').status_code == 200


def test_translations_accept_html_values_without_showing_tags():
    from datetime import datetime
    from markupsafe import Markup
    from kuramatic.i18n import Translator
    t = Translator('es')
    out = t('assets.installed_meta', date=t.local(datetime(2026, 11, 24, 11, 16)), size='<b>3 MB</b>', files='10')
    assert isinstance(out, Markup) and '<time datetime="2026-11-24T11:16:00Z"' in out
    assert '&lt;b&gt;3 MB&lt;/b&gt;' in out                     # plain values are still escaped


def test_pages_are_never_cached(make_client):
    c = make_client()
    setup_admin(c)
    assert c.get('/').headers['cache-control'] == 'no-store'


def test_sort_by_name_both_ways_and_remove_one_filter(make_client):
    c = make_client()
    setup_admin(c)
    for n in ('Beta', 'alpha', 'Gamma'):
        upload(c, name=n)
    names = lambda sort: [i['name'] for i in c.get(f'/api/schematics?sort={sort}').json()['items']]
    assert names('name') == ['alpha', 'Beta', 'Gamma'] and names('name_desc') == ['Gamma', 'Beta', 'alpha']
    page = c.get('/?q=a&tag=Castle&sort=name_desc').text
    # the tag's pill leads to the same search without the tag (sort kept)
    assert 'href="/?q=a&amp;sort=name_desc"' in page and 'href="/?tag=Castle&amp;sort=name_desc"' in page


def test_page_numbers(make_client, monkeypatch):
    for module in ('services', 'routes.pages'):
        monkeypatch.setattr(f'kuramatic.{module}.PAGE_SIZE', 1)
    c = make_client()
    setup_admin(c)
    for i in range(12):
        upload(c, name=f'Tower {i}', tags='Tower')

    def pager(page):
        """What it shows: numbers, [this page], … (a box to jump) and (…) (the same, only on small screens)."""
        nav = re.search(r'<nav class="pager".*?</nav>', c.get(f'/?tag=Tower&page={page}').text, re.S).group(0)
        out = []
        for current, link, n, jump in re.findall(r'aria-current="page">(\d+)<|href="([^"]+)" aria-label="Page \d+ of 12">(\d+)<|<form class="pager-jump ([^"]*)"', nav):
            if n:
                assert link == ('/?tag=Tower' if n == '1' else f'/?tag=Tower&amp;page={n}')
            out.append(f'[{current}]' if current else n or ('(…)' if jump else '…'))
        assert nav.count('name="tag" value="Tower"') == nav.count('max="12"') == nav.count('<form')     # it keeps the search
        assert ('rel="prev"' in nav, 'rel="next"' in nav) == (page > 1, page < 12)
        return ' '.join(out)

    assert pager(1) == '[1] 2 3 4 5 … 12'
    assert pager(2) == '1 [2] 3 4 5 6 … 12'
    assert pager(4) == '1 (…) 2 3 [4] 5 6 7 8 … 12'
    assert pager(7) == '1 … 3 4 5 6 [7] 8 9 10 11 (…) 12'
    assert pager(12) == '1 … 8 9 10 11 [12]'
    monkeypatch.setattr('kuramatic.routes.pages.PAGE_SIZE', 12)
    assert 'class="pager"' not in c.get('/').text


def test_own_logo_from_the_data_folder(make_client, tmp_path):
    c = make_client()
    assert 'src="/static/img/logo.svg"' in c.get('/setup').text
    d = tmp_path / 'data' / 'branding'
    d.mkdir(parents=True)
    (d / 'logo.png').write_bytes(b.png((10, 200, 10)))
    page = c.get('/setup').text
    url = re.search(r'<img class="auth-logo" src="([^"]+)"', page).group(1)
    assert url.startswith('/branding/logo.png?v=') and f'<link rel="icon" href="{url}">' in page
    r = c.get(url)
    assert r.status_code == 200 and r.headers['content-type'] == 'image/png'
    assert c.get('/manifest.webmanifest').json()['icons'][0]['src'] == url
    assert c.get('/branding/logo.svg').status_code == 404


def test_site_name_replaces_kuramatic_in_texts(make_client):
    c = make_client(KURAMATIC_SITE_NAME='My Builds', KURAMATIC_LANGUAGE='es')
    page = c.get('/setup').text
    assert 'Bienvenido a My Builds' in page and 'Bienvenido a Kuramatic' not in page


def test_removing_textures_in_the_wizard_keeps_the_way_out(make_client):
    from kuramatic.mcassets import store
    c = make_client()
    setup_admin(c)
    token = csrf_of(c.get('/admin/textures?welcome=1').text)
    c.post('/admin/textures/upload', data={'csrf_token': token, 'welcome': '1'},
           files={'jar': ('client.jar', b.fake_client_jar(), 'application/java-archive')})
    assert store.current() is not None
    page = c.get('/admin/textures?welcome=1').text
    r = c.post('/admin/textures/remove', data={'csrf_token': csrf_of(page), 'welcome': '1'})
    assert r.status_code == 303 and 'welcome=1' in r.headers['location']
    assert 'href="/">' in c.get(r.headers['location']).text.split('data-tex-part="next"')[1][:300]


def test_session_cookie_only_when_the_session_changes(make_client):
    c = make_client()
    setup_admin(c)
    loc, _ = upload(c)
    page = c.get(loc)                                             # csrf already in the session
    assert 'set-cookie' not in page.headers
    photo = re.search(r'src="(/photos/[^"]+)"', page.text).group(1)
    assert 'set-cookie' not in c.get(photo).headers               # icons, photos, previews: never
    r = c.get('/lang/es?next=/')
    assert 'kuramatic=' in r.headers.get('set-cookie', '')        # a real change: sent


def _register(c, name):
    c.cookies.clear()
    r = c.get('/register')
    r = c.post('/register', data={'csrf_token': csrf_of(r.text), 'username': name,
                                  'password': 'longenough', 'confirm': 'longenough'})
    assert r.status_code == 303
    return c.cookies.get('kuramatic')


def test_a_deleted_users_cookie_does_not_open_the_next_account(make_client):
    admin = make_client(KURAMATIC_REGISTRATION='true')
    setup_admin(admin)
    other = make_client(KURAMATIC_REGISTRATION='true')
    old = _register(other, 'troll')
    page = admin.get('/admin/users')
    uid = re.search(r'/admin/users/(\d+)/delete', page.text).group(1)
    admin.post(f'/admin/users/{uid}/delete', data={'csrf_token': csrf_of(page.text)})
    _register(other, 'victim')                      # SQLite may give it the same id
    other.cookies.clear()
    other.cookies.set('kuramatic', old)
    assert other.get('/account').status_code == 303    # the old cookie is not the new account


def test_deleting_a_user_recomputes_ratings(make_client):
    admin = make_client(KURAMATIC_REGISTRATION='true')
    setup_admin(admin)
    loc, _ = upload(admin)
    sid = loc.split('/')[2].split('-')[0]
    fan = make_client(KURAMATIC_REGISTRATION='true')
    _register(fan, 'fan')
    page = fan.get(loc)
    assert fan.post(f'/s/{sid}/rate', data={'csrf_token': csrf_of(page.text), 'stars': '4'}).status_code in (200, 303)
    assert admin.get(f'/api/schematics/{sid}').json()['rating_count'] == 1
    page = admin.get('/admin/users')
    uid = re.findall(r'/admin/users/(\d+)/delete', page.text)[-1]
    admin.post(f'/admin/users/{uid}/delete', data={'csrf_token': csrf_of(page.text)})
    assert admin.get(f'/api/schematics/{sid}').json()['rating_count'] == 0


def test_favorites(make_client):
    admin = make_client(KURAMATIC_REGISTRATION='true', KURAMATIC_PUBLIC='true')
    setup_admin(admin)
    a, b_ = (upload(admin, name=name, tags='Tower')[0] for name in ('Alpha', 'Beta'))
    fan = make_client(KURAMATIC_REGISTRATION='true', KURAMATIC_PUBLIC='true')
    _register(fan, 'fan')

    def mark(c, loc, on='1', **headers):
        return c.post(f'/s/{loc.split("/")[2].split("-")[0]}/favorite', data={'csrf_token': csrf_of(c.get(loc).text), 'on': on}, headers=headers)

    def shown(c, url='/?fav=1'):
        return re.findall(r'<h2 class="card-title"><a[^>]*>([^<]*)', c.get(url).text)
    assert mark(fan, a, accept='application/json').json() == {'on': True} and mark(fan, a).headers['location'] == a    # twice: the same
    assert shown(fan) == ['Alpha'] and shown(admin) == []                         # each account has its own
    assert shown(fan, '/?fav=1&tag=Tower&q=beta') == [] and len(shown(fan, '/')) == 2
    page = fan.get('/?tag=Tower&fav=1').text
    assert page.count('aria-pressed="true"') == 1 and 'name="fav" value="1"' in page
    assert re.search(r'fav-filter is-on" href="/\?tag=Tower"', page) and '>Favorites<svg' in page
    assert 'aria-pressed="true"' in fan.get(a).text and 'aria-pressed="true"' not in admin.get(a).text
    # "export these results" exports what is shown, not the whole vault
    mark(admin, b_)
    assert 'href="/export?fav=1"' in admin.get('/?fav=1').text
    with zipfile.ZipFile(io.BytesIO(admin.get('/export?fav=1').content)) as z:
        assert [p['name'] for p in json.loads(z.read('posts.json'))['posts']] == ['Beta']
    assert mark(fan, a, on='0', accept='application/json').json() == {'on': False} and shown(fan) == []

    # they go with the schematic and with the account
    mark(fan, a), mark(fan, b_)
    admin.post(f'{a.rsplit("-", 1)[0]}/delete', data={'csrf_token': csrf_of(admin.get('/').text)})
    assert shown(fan) == ['Beta']
    page = admin.get('/admin/users').text
    admin.post(f"/admin/users/{re.findall(r'/admin/users/([0-9]+)/delete', page)[-1]}/delete", data={'csrf_token': csrf_of(page)})
    with next(db.get_db()) as s:
        assert [f.schematic_id for f in s.scalars(select(Favorite))] == [2]        # only the admin's

    visitor = make_client(KURAMATIC_PUBLIC='true')
    assert 'data-fav-form' not in visitor.get('/').text and len(shown(visitor)) == 1    # nobody's favorites: no filter
    r = visitor.post('/s/2/favorite', data={'csrf_token': csrf_of(visitor.get('/login').text), 'on': '1'})
    assert r.status_code == 303 and '/login' in r.headers['location']


def test_user_admin_routes_do_not_exist_without_accounts(make_client):
    c = make_client(KURAMATIC_AUTH='false')
    page = c.get('/upload')
    r = c.post('/admin/users', data={'csrf_token': csrf_of(page.text), 'username': 'sneaky',
                                     'password': 'longenough', 'admin': '1'})
    assert r.status_code == 404


def test_env_admin_password_is_not_reset_unless_asked(make_client):
    c = make_client(KURAMATIC_ADMIN_USER='boss', KURAMATIC_ADMIN_PASSWORD='from-the-env-123')
    r = c.get('/login')
    c.post('/login', data={'csrf_token': csrf_of(r.text), 'username': 'boss', 'password': 'from-the-env-123'})
    page = c.get('/account')
    c.post('/account/password', data={'csrf_token': csrf_of(page.text), 'current': 'from-the-env-123',
                                      'password': 'changed-in-app', 'confirm': 'changed-in-app'})
    for reset, works in (('false', 'changed-in-app'), ('true', 'from-the-env-123')):
        c2 = make_client(KURAMATIC_ADMIN_USER='boss', KURAMATIC_ADMIN_PASSWORD='from-the-env-123',
                         KURAMATIC_ADMIN_RESET=reset)
        c2.cookies.clear()
        r = c2.get('/login')
        r = c2.post('/login', data={'csrf_token': csrf_of(r.text), 'username': 'boss', 'password': works})
        assert r.status_code == 303, reset


def test_an_unreadable_photo_does_not_count(make_client):
    c = make_client()
    setup_admin(c)
    page = c.get('/upload')
    token = csrf_of(page.text)
    info = c.post('/api/uploads', files={'file': ('b.nbt', BUILD)}, headers={'X-CSRF-Token': token}).json()
    r = c.post('/upload', data={'csrf_token': token, 'token': info['token'], 'name': 'x', 'version_min': '1.21.4'},
               files=[('photos', ('p.png', b'not an image', 'image/png'))])
    assert r.status_code == 422


def test_chunked_bodies_are_limited_too(make_client):
    c = make_client(KURAMATIC_MAX_UPLOAD_MB='1')
    setup_admin(c)
    token = csrf_of(c.get('/upload').text)

    def chunks():                                   # no Content-Length: sent in pieces
        yield b'--XX\r\nContent-Disposition: form-data; name="file"; filename="a.nbt"\r\n\r\n'
        for _ in range(60):
            yield b'x' * 100_000
        yield b'\r\n--XX--\r\n'
    r = c.post('/api/uploads', content=chunks(),
               headers={'content-type': 'multipart/form-data; boundary=XX', 'X-CSRF-Token': token})
    assert r.status_code == 413


def test_a_very_long_reply_chain_still_counts():
    from types import SimpleNamespace as N
    from datetime import datetime, timedelta
    from kuramatic.services import comment_tree
    t = datetime(2026, 1, 1)
    chain = [N(id=i, parent_id=i - 1 if i > 1 else None, deleted=False, created_at=t + timedelta(seconds=i))
             for i in range(1, 5001)]
    top, replies, below, count = comment_tree(chain)
    assert below[1] == 4999 and count == 5000
