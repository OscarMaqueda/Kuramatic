"""Jinja2 setup: helpers available in every template."""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from fastapi import Request
from fastapi.templating import Jinja2Templates
from jinja2 import pass_context
from markdown_it import MarkdownIt
from markupsafe import Markup, escape

from . import __version__, branding, mcdata, storage, versions
from .schematic.materials import is_creative, stack_size
from .auth import csrf_token
from .config import get_settings
from .i18n import languages, translator

templates = Jinja2Templates(directory=str(Path(__file__).parent / 'templates'))
env = templates.env


def _static_hash() -> str:
    """Changes whenever a static file changes: links carry it so browsers never keep stale copies."""
    import hashlib
    h = hashlib.sha1(__version__.encode())
    root = Path(__file__).parent / 'static'
    for f in sorted(root.rglob('*')):
        if f.is_file():
            h.update(str(f.relative_to(root)).encode())
            h.update(f.read_bytes())
    return h.hexdigest()[:10]


STATIC_VERSION = _static_hash()

_md = MarkdownIt('commonmark', {'html': False, 'linkify': False, 'typographer': True, 'breaks': True}) \
    .enable(['table', 'strikethrough'])
_md.validateLink = lambda url: url.strip().lower().startswith(('http://', 'https://', '/', '#', 'mailto:'))


def render_markdown(text: str) -> Markup:
    html = _md.render(text or '')
    html = html.replace('<a href=', '<a rel="nofollow noopener noreferrer" target="_blank" href=')
    return Markup(html)


def filesize(n: int | None, t=None) -> str:
    sep = t.meta['decimal'] if t is not None else '.'
    if not n:
        return '0 B'
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return (f'{n:.0f} {unit}' if unit == 'B' else f'{n:.1f} {unit}').replace('.', sep)
        n /= 1024
    return str(n)


YOUTUBE = re.compile(r'^[A-Za-z0-9_-]{6,20}$')
BILIBILI_BV = re.compile(r'^BV[A-Za-z0-9]{10}$')


def youtube_id(url: str | None) -> str | None:
    """The video id of youtube.com/watch?v=, youtu.be/ and /shorts/ links."""
    if not url:
        return None
    try:
        u = urlparse(url.strip())
    except ValueError:
        return None
    host = (u.hostname or '').lower().removeprefix('www.').removeprefix('m.')
    vid = None
    if host == 'youtu.be':
        vid = u.path.lstrip('/').split('/')[0]
    elif host in ('youtube.com', 'youtube-nocookie.com', 'music.youtube.com'):
        if u.path == '/watch':
            vid = (parse_qs(u.query).get('v') or [None])[0]
        elif u.path.startswith(('/shorts/', '/embed/', '/live/')):
            vid = u.path.split('/')[2]
    return vid if vid and YOUTUBE.match(vid) else None


def url_host(url: str | None) -> str:
    """'https://www.bilibili.tv/en/play/1' -> 'bilibili.tv'."""
    try:
        return (urlparse((url or '').strip()).hostname or '').removeprefix('www.')
    except ValueError:
        return ''


def video_embed(url: str | None) -> dict | None:
    """The official player of a YouTube or Bilibili link: {'site', 'src'}, or None for any other
    link (shown as a plain link). Bilibili short links (b23.tv) would need a request to resolve."""
    vid = youtube_id(url)
    if vid:
        return {'site': 'YouTube', 'src': f'https://www.youtube-nocookie.com/embed/{quote(vid)}?rel=0'}
    try:
        u = urlparse((url or '').strip())
    except ValueError:
        return None
    host = (u.hostname or '').lower().removeprefix('www.').removeprefix('m.')
    if host != 'bilibili.com':
        return None
    parts = [p for p in u.path.split('/') if p]
    if len(parts) < 2 or parts[0] != 'video':
        return None
    page = (parse_qs(u.query).get('p') or ['1'])[0]
    page = page if page.isdigit() else '1'
    if BILIBILI_BV.match(parts[1]):
        key = f'bvid={parts[1]}'
    elif parts[1].lower().startswith('av') and parts[1][2:].isdigit():
        key = f'aid={parts[1][2:]}'
    else:
        return None
    return {'site': 'Bilibili', 'src': f'https://player.bilibili.com/player.html?{key}&p={page}&autoplay=0'}


def _shade(c: int, k: float) -> str:
    r, g, b = (c >> 16) & 255, (c >> 8) & 255, c & 255
    return '#%02x%02x%02x' % (min(255, int(r * k)), min(255, int(g * k)), min(255, int(b * k)))


def material_icon(item: str, size: int = 32) -> Markup:
    """Icon of a material: the game's own inventory icon when Minecraft textures were imported
    (rendered from them, see mcassets/items.py); otherwise a plain swatch from the colour table."""
    from .mcassets import store
    ns, _, name = item.partition(':')
    assets = store.current()
    if assets is not None:
        src = f'/icons/{escape(ns)}/{escape(name)}.png?v={assets.id}'
        return Markup(f'<img class="mi" src="{src}" width="{size}" height="{size}" alt="" loading="lazy" '
                      f'decoding="async" data-fallback="{_swatch_colour(item)}">')
    block = mcdata.appearance_table()['blocks'].get(name) if ns == 'minecraft' else None
    look = mcdata.look(item) if (block or ns != 'minecraft') else None
    if look is not None and look.kind == 'b':
        return Markup(_iso_box(look.box, look.top, look.side, size))
    return Markup(_swatch(_swatch_colour(item), size))


def _swatch_colour(item: str) -> str:
    c = mcdata.item_colour(item)
    if c is None:
        lk = mcdata.look(item)
        c = lk.side if lk.known else 0x8A8F99
    return '#%06x' % c


def _swatch(colour: str, size: int) -> str:
    return (f'<svg class="mi" width="{size}" height="{size}" viewBox="0 0 16 16" aria-hidden="true">'
            f'<rect x="3" y="3" width="10" height="10" rx="2" fill="{colour}"/></svg>')


def _iso_box(box, top: int, side: int, size: int) -> str:
    """Isometric box like Minecraft's inventory icons (30° tilt, 45° turn)."""
    x0, y0, z0, x1, y1, z1 = box
    w = max(x1 - x0, z1 - z0, 4) / 16          # posts and fences keep a visible width
    h = max(y1 - y0, 2) / 16

    def pt(x, y, z):                          # x, z in [-w/2, w/2], y in [0, h]
        return f'{8 + (x - z) * 7:.2f} {8 + (x + z) * 3.5 - (y - 0.5) * 8.6:.2f}'

    a = w / 2
    topf = f'M{pt(-a, h, -a)} {pt(a, h, -a)} {pt(a, h, a)} {pt(-a, h, a)}z'
    left = f'M{pt(-a, h, a)} {pt(a, h, a)} {pt(a, 0, a)} {pt(-a, 0, a)}z'
    right = f'M{pt(a, h, -a)} {pt(a, h, a)} {pt(a, 0, a)} {pt(a, 0, -a)}z'
    return (f'<svg class="mi" width="{size}" height="{size}" viewBox="0 0 16 16" aria-hidden="true">'
            f'<path d="{topf}" fill="{_shade(top, 1.08)}"/><path d="{left}" fill="{_shade(side, .82)}"/>'
            f'<path d="{right}" fill="{_shade(side, .62)}"/>'
            f'<path d="{topf}{left}{right}" fill="url(#mi-px)" opacity=".5"/></svg>')


def stacks(count: int, stack: int, t) -> str:
    """'42 × 64 + 13' style breakdown shown next to big counts."""
    if count < stack or stack == 1:
        return ''
    full, rest = divmod(count, stack)
    s = f'{full} × {stack}' + (f' + {rest}' if rest else '')
    boxes = count / (stack * 27)
    if boxes >= 1:
        s += ' · ' + t('materials.shulkers', n=t.number(round(boxes, 1)))
    return s


def palette_colours(analysis: dict, n: int = 4) -> list[str]:
    """Main colours of a build (for cards without photos)."""
    out = []
    for m in analysis.get('materials', [])[:12]:
        c = mcdata.item_colour(m['item'])
        if c is None:
            lk = mcdata.look(m['item'])
            if not lk.known:
                continue
            c = lk.side
        h = '#%06x' % c
        if h not in out:
            out.append(h)
        if len(out) >= n:
            break
    return out or ['#3a4150']


def context(request: Request) -> dict:
    t = translator(request)
    settings = get_settings()
    return {
        't': t,
        'lang': t.lang,
        'languages': languages(),
        'home_title': settings.home_title or t('browse.title'),
        'settings': get_settings(),
        'viewer': getattr(request.state, 'viewer', None),
        'csrf': csrf_token(request),
        'version': STATIC_VERSION,
        'app_version': __version__,
        'preview_key': storage.preview_key(),
        'path': request.url.path,
        # the same with its query, for links that come back here (language, log in)
        'path_qs': request.url.path + (f'?{request.url.query}' if request.url.query else ''),
        'logo_url': branding.logo_url(),
    }


@pass_context
def display_name(ctx, item: str) -> str:
    """A material's name as the game shows it in the reader's language (see mcassets/names.py)."""
    from .mcassets import names
    return names.name(item, ctx.get('lang') or 'en', prefer='item')


@pass_context
def block_name(ctx, ident: str) -> str:
    from .mcassets import names
    return names.name(ident, ctx.get('lang') or 'en', prefer='block')


def stars_html(avg: float | None) -> Markup:
    """Five stars filled up to the average (4.3 fills four and a third)."""
    pct = max(0.0, min(100.0, (avg or 0) / 5 * 100))
    star = '<svg class="ic" aria-hidden="true"><use href="#i-star"/></svg>' * 5
    return Markup(f'<span class="stars" aria-hidden="true"><span class="stars-empty">{star}</span>'
                  f'<span class="stars-full" style="width:{pct:.1f}%">{star}</span></span>')


env.globals.update(
    material_icon=material_icon, video_embed=video_embed, url_host=url_host, version_label=versions.label,
    display_name=display_name, palette_colours=palette_colours, stars_html=stars_html,
    is_creative=is_creative, stack_size=stack_size,
)
env.filters.update(markdown=render_markdown, filesize=filesize, block_name=block_name)


def render(request: Request, name: str, status: int = 200, **ctx):
    ctx.update(context(request))
    ctx['stacks'] = lambda count, stack: stacks(count, stack, ctx['t'])
    return templates.TemplateResponse(request, name, ctx, status_code=status)


def escape_attr(s: str) -> str:
    return str(escape(s))
