"""Several files in one schematic: the variants of the same build."""
import io
import json
import re
import zipfile

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from kuramatic import db, storage, transfer
from kuramatic.config import get_settings

from . import builders as b
from .conftest import csrf_of, setup_admin
from .test_transfer import do_import, make_zip, sid_of


def build(block, blocks=1):
    return b.structure((blocks, 1, 1), [f'minecraft:{block}'], [((x, 0, 0), 0) for x in range(blocks)], data_version=4189)


STONE, CHERRY, PALE = build('stone'), build('cherry_planks', 2), build('pale_oak_planks', 3)
FIELDS = {'name': 'Swapper', 'version_min': '1.16'}


def pend(c, data, name='farm.nbt'):
    r = c.post('/api/uploads', files={'file': (name, data)}, headers={'X-CSRF-Token': csrf_of(c.get('/upload').text)})
    assert r.status_code == 200, r.text
    return r.json()['token']


def publish(c, files, **fields):
    """files: [(content, label)]; all of them with the same name on disk."""
    form = {'csrf_token': csrf_of(c.get('/upload').text), 'token': [pend(c, data) for data, _ in files],
            'file_label': [label for _, label in files]} | FIELDS | fields
    r = c.post('/upload', data=form, files=[('photos', ('p.png', b.png(), 'image/png'))])
    assert r.status_code == 303, r.text
    return r.headers['location']


def edit(c, sid, **form):
    return c.post(f'/s/{sid}/edit', data={'csrf_token': csrf_of(c.get('/').text)} | FIELDS | form)


def files_of(c, sid):
    return c.get(f'/api/schematics/{sid}').json()['files']


def keys(c, sid):
    return re.findall(r'name="token" value="(e:[^"]+)"', c.get(f'/s/{sid}/edit').text)


def on_disk():
    return len(list(storage.files_dir().iterdir())), len(list(storage.previews_dir().iterdir()))


def test_each_file_has_its_own_view_and_download(make_client):
    c = make_client()
    setup_admin(c)
    loc = publish(c, [(STONE, 'L'), (CHERRY, ''), (PALE, 'L-U-C')])
    sid = sid_of(loc)
    files = files_of(c, sid)
    assert [f['label'] for f in files] == ['L', None, 'L-U-C'] and [f['blocks'] for f in files] == [1, 2, 3]
    assert on_disk() == (3, 3) and not list(storage.tmp_dir().iterdir())

    main, last = c.get(loc).text, c.get(f'{loc}?file={files[2]["key"]}').text
    for page in (main, last):
        assert page.count('data-keep-view') == 3 and '>farm</a>' in page          # no name given: the file's
    assert '1.16+' in main and '1.21.4+' in last                    # each one says what it needs
    assert f'data-materials="{files[2]["key"]}"' in last and last.count('data-material>') == 1        # ticked off apart
    assert 'Stone' in main and 'Pale Oak Planks' in last and 'Pale Oak Planks' not in main
    assert f'/s/{sid}/download?file={files[2]["key"]}"' in last and f'/s/{sid}/download"' in main
    for f, data in zip(files, (STONE, CHERRY, PALE)):
        assert c.get(f'/s/{sid}/download?file={f["key"]}').content == data
    src = re.search(r'data-viewer="([^"]+)"', last).group(1).replace('&amp;', '&')
    r = c.get(src)
    assert r.content[:4] == b'KRV3' and 'immutable' in r.headers['cache-control']
    assert r.content != c.get(f'/s/{sid}/preview.krv').content
    assert c.get(f'{loc}?file=nope').status_code == 404 and c.get(f'/s/{sid}/download?file=nope').status_code == 404
    assert c.get(f'/s/{sid}?file={files[2]["key"]}').headers['location'] == f'{loc}?file={files[2]["key"]}'
    assert '3 files' in c.get('/').text
    assert c.get('/api/schematics?q=l-u-c').json()['total'] == 1

    c.post(f'/s/{sid}/delete', data={'csrf_token': csrf_of(c.get('/').text)})
    assert on_disk() == (0, 0)


def test_download_all_the_files(make_client):
    c = make_client()
    setup_admin(c)
    sid = sid_of(publish(c, [(STONE, 'a'), (CHERRY, 'b')]))                       # both called farm.nbt
    edit(c, sid, token=[*keys(c, sid), pend(c, PALE, 'Other.nbt')], file_label=['a', 'b', ''])
    assert f'href="/s/{sid}/files.zip"' in c.get(f'/s/{sid}', follow_redirects=True).text
    r = c.get(f'/s/{sid}/files.zip')
    assert 'filename="swapper.zip"' in r.headers['content-disposition']
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        assert {n: z.read(n) for n in z.namelist()} == {'1-farm.nbt': STONE, '2-farm.nbt': CHERRY, 'Other.nbt': PALE}
    assert c.get(f'/api/schematics/{sid}').json()['downloads'] == 1
    c.cookies.clear()
    assert c.get(f'/s/{sid}/files.zip').status_code == 303                        # a private vault


def test_one_file_looks_as_always(make_client):
    c = make_client()
    setup_admin(c)
    loc = publish(c, [(PALE, '')])
    page = c.get(loc).text
    assert 'data-keep-view' not in page and 'files.zip' not in page and '?file=' not in page and '1.16+' in page      # the version that was typed
    assert 'badge-files' not in c.get('/').text


def test_reorder_rename_add_and_remove(make_client):
    c = make_client()
    setup_admin(c)
    sid = sid_of(publish(c, [(STONE, 'a'), (CHERRY, 'b'), (PALE, 'c')]))
    links = {f['label']: f['key'] for f in files_of(c, sid)}
    a, bb, cc = keys(c, sid)
    # the last one is now the main one, the first is taken out and there is a new one
    r = edit(c, sid, token=[cc, a, pend(c, build('dirt', 4), 'new.nbt'), bb], file_label=['C', 'a', 'new', 'b'], file_delete=[a])
    assert r.status_code == 303, r.text
    assert [f['label'] for f in files_of(c, sid)] == ['C', 'new', 'b']
    assert c.get(f'/s/{sid}/download').content == PALE
    assert c.get(f'/s/{sid}/download?file={links["b"]}').content == CHERRY       # the old link still gets the same file
    assert c.get(f'/s/{sid}/download?file={links["a"]}').status_code == 404
    assert on_disk() == (3, 3) and not list(storage.tmp_dir().iterdir())

    # a form that does not mention the files (or not all of them) loses none
    assert edit(c, sid).status_code == 303 and len(files_of(c, sid)) == 3
    assert edit(c, sid, token=keys(c, sid)[1:2], file_label=['x']).status_code == 303
    assert [f['label'] for f in files_of(c, sid)] == ['x', 'C', 'b']
    # nor can they all be taken out
    r = edit(c, sid, token=keys(c, sid), file_label=['', '', ''], file_delete=keys(c, sid))
    assert r.status_code == 422 and len(files_of(c, sid)) == 3
    assert edit(c, sid, token=keys(c, sid), file_label=['1', '2', '3'], file_delete=keys(c, sid)[1:]).status_code == 303
    assert [f['label'] for f in files_of(c, sid)] == ['1'] and on_disk() == (1, 1)


def test_an_upload_that_is_gone_is_not_left_out_in_silence(make_client):
    c = make_client()
    setup_admin(c)
    good, gone = pend(c, STONE), pend(c, PALE)
    storage.remove_pending(gone)
    form = {'csrf_token': csrf_of(c.get('/upload').text), 'token': [good, gone], 'file_label': ['good', 'gone']} | FIELDS
    r = c.post('/upload', data=form, files=[('photos', ('p.png', b.png(), 'image/png'))])
    assert r.status_code == 422 and good in r.text and 'value="good"' in r.text
    assert c.get('/api/schematics').json()['total'] == 0


def test_a_file_that_is_already_there_is_pointed_out(make_client):
    c = make_client()
    setup_admin(c)
    loc = publish(c, [(STONE, ''), (CHERRY, 'b')], name='The <first>')

    def ask(data):
        return c.post('/api/uploads', files={'file': ('other name.nbt', data)}, headers={'X-CSRF-Token': csrf_of(c.get('/upload').text)}).json()
    assert ask(PALE)['duplicate'] is None
    for data in (STONE, CHERRY):                                                 # the main file or any other
        assert ask(data)['duplicate'] == {'name': 'The <first>', 'url': loc}
    # a form sent back with errors still says so, and it is only a notice: the file can be uploaded
    form = {'csrf_token': csrf_of(c.get('/upload').text), 'token': [ask(STONE)['token']], 'file_label': ['']} | FIELDS
    r = c.post('/upload', data=form)
    assert r.status_code == 422 and f'href="{loc}" target="_blank">The &lt;first&gt;</a>' in r.text
    assert publish(c, [(STONE, '')], name='Second') != loc


def test_without_javascript(make_client):
    c = make_client()
    setup_admin(c)
    form = {'csrf_token': csrf_of(c.get('/upload').text)} | FIELDS
    r = c.post('/upload', data=form, files=[('file', ('a.nbt', STONE)), ('file', ('b.nbt', PALE)), ('photos', ('p.png', b.png(), 'image/png'))])
    assert r.status_code == 303, r.text
    assert [f['file_name'] for f in files_of(c, sid_of(r.headers['location']))] == ['a.nbt', 'b.nbt']


def test_too_many_files(make_client, monkeypatch):
    monkeypatch.setattr('kuramatic.routes.pages.MAX_FILES', 2)
    c = make_client()
    setup_admin(c)
    sid = sid_of(publish(c, [(STONE, ''), (CHERRY, '')]))
    r = edit(c, sid, token=[*keys(c, sid), pend(c, PALE)])
    assert r.status_code == 422 and 'Up to 2 files.' in r.text and len(files_of(c, sid)) == 2


def test_the_format_filter_looks_at_every_file(make_client):
    c = make_client()
    setup_admin(c)
    publish(c, [(STONE, ''), (b.schem_v2((1, 1, 1), ['minecraft:dirt'], [0]), '')])
    assert [c.get(f'/api/schematics?format={fmt}').json()['total'] for fmt in ('nbt', 'schem', 'litematic')] == [1, 1, 0]


def test_export_and_import_keep_every_file(make_client):
    c = make_client()
    setup_admin(c)
    sid = sid_of(publish(c, [(STONE, 'one'), (PALE, 'two')]))
    data = c.get('/export').content
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert len(set(z.namelist())) == len(z.namelist())                       # same name on disk, both are in
        post = json.loads(z.read('posts.json'))['posts'][0]
        assert z.read(post['file']) == STONE and z.read(post['files'][1]['file']) == PALE
    do_import(c, data)
    assert len(transfer.job.skipped) == 1
    c.post(f'/s/{sid}/delete', data={'csrf_token': csrf_of(c.get('/').text)})
    do_import(c, data)
    assert not transfer.job.failed
    new = transfer.job.added[0][0]
    assert [(f['label'], f['file_name'], f['blocks']) for f in files_of(c, new)] == [('one', 'farm.nbt', 1), ('two', 'farm.nbt', 3)]
    # by hand; same name and main file as the one above, but not the same files: it is another post
    do_import(c, make_zip([{'name': 'Swapper', 'files': [{'file': 'a.nbt'}, {'file': 'b.nbt', 'label': 'B'}]}],
                          {'a.nbt': STONE, 'b.nbt': CHERRY}))
    assert len(transfer.job.added) == 1 and files_of(c, transfer.job.added[0][0])[1]['label'] == 'B'
    # a bad file leaves nothing of its post behind
    before = on_disk()
    do_import(c, make_zip([{'name': 'Bad', 'files': [{'file': 'a.nbt'}, {'file': 'x.nbt'}]}], {'a.nbt': STONE, 'x.nbt': b'x'}))
    assert len(transfer.job.failed) == 1 and on_disk() == before


def test_an_older_vault_keeps_its_files_and_views(make_client):
    c = make_client()
    setup_admin(c)
    loc = publish(c, [(PALE, '')])
    view = c.get(f'/s/{sid_of(loc)}/preview.krv').content
    c.__exit__(None, None, None)
    # back to how the previous version left it: views named after the schematic, no table for more files
    url = get_settings().db_url
    cfg = Config()
    cfg.set_main_option('script_location', 'kuramatic:migrations')
    cfg.set_main_option('sqlalchemy.url', url)
    command.downgrade(cfg, '0002')
    old = next(storage.previews_dir().iterdir())
    old.rename(old.with_name('1.' + old.name.split('.', 1)[1]))
    db.migrate(url)
    engine = sa.create_engine(url)
    with engine.connect() as conn:
        stored, label = conn.execute(sa.text('SELECT file_stored, file_label FROM schematics')).one()
    engine.dispose()
    assert label == '' and storage.preview_path(stored).exists() and on_disk() == (1, 1)
    c2 = make_client()
    assert c2.get('/login').status_code == 200 and view[:4] == b'KRV3'
