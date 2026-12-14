"""Installable app (PWA): manifest, service worker and the page shown when the server is out of reach.

The service worker keeps only the versioned static files (styles, scripts, icons) and the offline
page. Pages, photos and API answers are never stored: a vault can be private, and what the browser
keeps on a shared device should not outlive the session.
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from .. import branding
from ..config import get_settings
from ..templating import STATIC_VERSION, render

router = APIRouter(include_in_schema=False)
BG = '#0d0f13'


@router.get('/manifest.webmanifest')
def manifest(request: Request):
    from ..i18n import translator
    t = translator(request)
    name = get_settings().site_name
    icons = [
        {'src': f'/static/img/icon-192.png?v={STATIC_VERSION}', 'sizes': '192x192', 'type': 'image/png'},
        {'src': f'/static/img/icon-512.png?v={STATIC_VERSION}', 'sizes': '512x512', 'type': 'image/png'},
        {'src': f'/static/img/icon-maskable-512.png?v={STATIC_VERSION}', 'sizes': '512x512', 'type': 'image/png',
         'purpose': 'maskable'},
    ]
    custom = branding.custom_logo()
    if custom is not None:                      # your logo instead of Kuramatic's
        icons = [{'src': branding.logo_url(), 'sizes': 'any' if custom.suffix == '.svg' else '512x512',
                  'type': branding.KINDS[custom.suffix]}]
    return JSONResponse({
        'name': name, 'short_name': name[:12], 'description': t('foot.note'),
        'lang': t.lang, 'start_url': '/', 'scope': '/', 'id': '/', 'display': 'standalone',
        'background_color': BG, 'theme_color': BG,
        'icons': icons,
    }, media_type='application/manifest+json', headers={'Cache-Control': 'no-cache'})


SW = """// Kuramatic service worker (version %(v)s): static files and the offline page, nothing else.
const CACHE = 'kuramatic-%(v)s';
const OFFLINE = '/offline';
const PRECACHE = [OFFLINE, '/static/css/app.css?v=%(v)s', '/static/js/theme.js?v=%(v)s',
                  '/static/img/logo.svg', '/static/img/favicon.svg'];
self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(PRECACHE)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys()
    .then(keys => Promise.all(keys.filter(k => k.startsWith('kuramatic-') && k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;
  if (req.mode === 'navigate') {                       // pages: always from the server, offline page if unreachable
    e.respondWith(fetch(req).catch(() => caches.match(OFFLINE)));
    return;
  }
  if (url.pathname.startsWith('/static/')) {           // versioned files: cache first
    e.respondWith(caches.open(CACHE).then(async c => {
      const hit = await c.match(req);
      if (hit) return hit;
      const res = await fetch(req);
      if (res.ok) c.put(req, res.clone());
      return res;
    }));
  }
});
"""


@router.get('/sw.js')
def service_worker():
    return Response(SW % {'v': STATIC_VERSION}, media_type='text/javascript',
                    headers={'Cache-Control': 'no-cache', 'Service-Worker-Allowed': '/'})


@router.get('/offline')
def offline(request: Request):
    return render(request, 'offline.html')


@router.get('/branding/logo.{ext}')
def logo(ext: str):
    from fastapi import HTTPException
    from fastapi.responses import FileResponse
    p = branding.custom_logo()
    if p is None or p.suffix != f'.{ext}':
        raise HTTPException(404)
    return FileResponse(p, media_type=branding.KINDS[p.suffix],
                        headers={'Cache-Control': 'public, max-age=31536000, immutable', 'X-Content-Type-Options': 'nosniff'})
