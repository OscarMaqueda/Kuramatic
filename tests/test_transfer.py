"""Export and import: everything a post has must survive the trip."""
import io
import json
import time
import zipfile

from sqlalchemy import select

from kuramatic import db, images, storage, transfer
from kuramatic.models import Schematic

from . import builders as b
from .conftest import csrf_of, setup_admin
from .test_web import BUILD, _register, upload


def login(c, user, password):
    c.cookies.clear()
    r = c.post('/login', data={'csrf_token': csrf_of(c.get('/login').text), 'username': user, 'password': password})
    assert r.status_code == 303, r.text


def sid_of(loc):
    return int(loc.split('/')[2].split('-')[0])


def do_import(c, data):
    r = c.post('/import', data={'csrf_token': csrf_of(c.get('/import').text)}, files={'file': ('x.zip', data)})
    assert r.status_code == 303, r.text
    for _ in range(200):
        if not transfer.job.running:
            break
        time.sleep(0.05)
    assert not transfer.job.running
    return r.headers['location']


def make_zip(posts, files=None, prefix=''):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as z:
        z.writestr(prefix + 'posts.json', json.dumps({'posts': posts}))
        for name, data in (files or {}).items():
            z.writestr(prefix + name, data)
    return out.getvalue()


def unpack(data):
    """posts.json without what changes from one vault to another, and the other files by content."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        posts = json.loads(z.read('posts.json'))['posts']
        for p in posts:
            p['file'], p['photos'] = z.read(p['file']), [z.read(n) for n in p['photos']]
            order = {c['id']: i for i, c in enumerate(p['comments'])}
            for c in p['comments']:
                c['id'], c['parent'] = order[c['id']], order.get(c['parent'])
            del p['id'], p['url']
    return posts


def test_everything_survives_the_round_trip(make_client):
    c = make_client(KURAMATIC_REGISTRATION='true')
    password = setup_admin(c)
    loc, _ = upload(c, name='Casa ñandú', photos=[b.png((200, 10, 10)), b.png((10, 200, 10))], description='**hola**',
                    source_url='https://example.com/a', video_url='https://example.com/v', version_max='1.21.8')
    upload(c, name='Other', tags='Farm')
    sid = sid_of(loc)
    c.cookies.clear()
    _register(c, 'friend')
    token = csrf_of(c.get(loc).text)
    c.post(f'/s/{sid}/rate', data={'csrf_token': token, 'stars': '4'})
    c.post(f'/s/{sid}/comments', data={'csrf_token': token, 'body': 'first'})
    login(c, 'admin', password)
    token = csrf_of(c.get(loc).text)
    with next(db.get_db()) as s:
        first = s.get(Schematic, sid).comments[0].id
    c.post(f'/s/{sid}/comments', data={'csrf_token': token, 'body': 'answer', 'parent_id': str(first)})
    c.post(f'/s/{sid}/comments/{first}/delete', data={'csrf_token': token})
    c.get(f'/s/{sid}/download')

    one, everything = c.get(f'/s/{sid}/export').content, c.get('/export').content
    assert len(unpack(one)) == 1 and len(unpack(everything)) == 2
    assert [p['name'] for p in unpack(c.get('/export?tag=farm').content)] == ['Other']
    assert [p['name'] for p in unpack(c.get(f'/export?ids={sid + 1},999,x').content)] == ['Other']
    assert len(unpack(c.get(f'/export?ids={sid},{sid + 1}').content)) == 2
    assert c.get('/export?ids=999').status_code == 404 and c.get('/export?ids=x').status_code == 404
    before = unpack(everything)
    casa = before[0]
    assert casa['downloads'] == 1 and casa['ratings'] == [{'user': 'friend', 'stars': 4}]
    assert [(x['body'], x['parent'], x['deleted']) for x in casa['comments']] == [('', None, True), ('answer', 0, False)]

    # importing it where it already is adds nothing
    do_import(c, everything)
    assert len(transfer.job.skipped) == 2 and not transfer.job.added and not transfer.job.failed

    for i in (sid, sid + 1):
        assert c.post(f'/s/{i}/delete', data={'csrf_token': token}).status_code == 303
    do_import(c, everything)
    assert len(transfer.job.added) == 2 and not transfer.job.failed and not transfer.job.unknown_users
    assert unpack(c.get('/export').content) == before
    page = c.get('/import?result=1').text
    assert 'Imported: 2' in page and 'Casa ñandú' in page
    new = transfer.job.added[0][0]
    assert c.get(f'/s/{new}/preview.krv').content[:4] == b'KRV3'
    assert not list(storage.tmp_dir().iterdir())


def test_accounts_missing_here_are_reported(make_client):
    c = make_client()
    setup_admin(c)
    do_import(c, make_zip([{'name': 'X', 'file': 'x.nbt', 'uploaded_by': 'ghost', 'ratings': [{'user': 'ghost', 'stars': 5}],
                            'comments': [{'id': 1, 'user': 'ghost', 'body': 'hey'}]}], {'x.nbt': BUILD}))
    assert transfer.job.unknown_users == {'ghost'} and len(transfer.job.added) == 1
    with next(db.get_db()) as s:
        x = s.scalar(select(Schematic))
        assert x.owner.username == 'admin' and x.rating_count == 0 and x.comments[0].body == 'hey'
        assert x.version_min == '1.21.4'                       # not given: the one its blocks need


def test_one_bad_post_does_not_stop_the_rest_or_leave_files(make_client):
    c = make_client()
    setup_admin(c)
    good = {'name': 'Good', 'file': 'a.nbt', 'photos': ['p.png']}
    bad = [{'name': 'No file'}, {'name': 'Lost', 'file': '../../kuramatic.db'}, {'name': 'Junk', 'file': 'p.png'},
           good | {'name': 'Photo', 'photos': ['p.png', 'a.nbt']}, good | {'name': 'Url', 'source_url': 'javascript:alert(1)'},
           good | {'name': 'Stars', 'comments': [{'id': 1, 'body': 'x', 'created_at': 'yesterday'}]},
           good | {'name': 'Types', 'photos': 7}]
    do_import(c, make_zip([*bad, good], {'a.nbt': BUILD, 'p.png': b.png()}, prefix='edited/'))
    assert [n for n, _, _ in transfer.job.failed] == [p['name'] for p in bad]
    assert [n for _, n in transfer.job.added] == ['Good']
    assert len(list(storage.files_dir().iterdir())) == 1 and len(list(storage.photos_dir().iterdir())) == 2
    assert not list(storage.tmp_dir().iterdir())
    assert c.get('/import?result=1').status_code == 200


def test_not_an_export(make_client):
    c = make_client()
    setup_admin(c)
    for data in (b'nope', make_zip([]), make_zip(['x'])):
        assert do_import(c, data).endswith('error=transfer.error_not_export')
    assert not list(storage.tmp_dir().iterdir())


def test_only_administrators(make_client):
    c = make_client(KURAMATIC_REGISTRATION='true')
    setup_admin(c)
    loc, _ = upload(c)
    assert 'card-pick' in c.get('/').text and '/export' in c.get('/').text and '/export' in c.get(loc).text
    c.cookies.clear()
    assert c.get('/export').status_code == 303 and c.post('/import').status_code == 303
    _register(c, 'friend')
    for path in ('/export', f'/s/{sid_of(loc)}/export', '/import'):
        assert c.get(path).status_code == 403
    assert c.post('/import').status_code == 403
    assert 'card-pick' not in c.get('/').text and '/export' not in c.get('/').text and '/export' not in c.get(loc).text


def test_exported_photos_are_not_encoded_again_but_others_are(make_client):
    make_client()
    stored, _, _ = images.save_photo(b.png())
    data = storage.photo_paths(stored)[0].read_bytes()
    again, _, _ = images.save_photo(data, keep_webp=True)
    assert storage.photo_paths(again)[0].read_bytes() == data
    gps, _, _ = images.save_photo(b.png(exif_gps=True), keep_webp=True)
    assert b'EXIF' not in storage.photo_paths(gps)[0].read_bytes()
