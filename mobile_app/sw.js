/* JobRadar service worker
   - app shell: network-first for the page (fast updates), cache-first for static assets
   - feed (data/jobs.json, data/jd.json): network-first, falls back to the last saved copy offline
   - no push notifications (removed in 2.2.1)
   Bump VERSION whenever index.html / app.css / icons change so phones pick up the update. */
const VERSION = '2.4.1';
const SHELL_CACHE = `jr-shell-${VERSION}`;
const DATA_CACHE = 'jr-data-v1';
const SHELL = ['./', './index.html', './manifest.json', './app.css',
  './icons/icon-192.png', './icons/icon-512.png', './icons/maskable-512.png', './icons/badge-96.png'];

self.addEventListener('install', event => {
  event.waitUntil(caches.open(SHELL_CACHE).then(c => c.addAll(SHELL)));
  // No skipWaiting here: the page shows "Reload" and sends SKIP_WAITING when you tap it.
});

self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    for (const key of await caches.keys()) {
      if (key.startsWith('jr-shell-') && key !== SHELL_CACHE) await caches.delete(key);
    }
    await self.clients.claim();
  })());
});

self.addEventListener('message', event => {
  if (event.data?.type === 'SKIP_WAITING') self.skipWaiting();
});

async function networkFirstData(request) {
  const url = new URL(request.url);
  const cacheKey = url.origin + url.pathname;          // ignore ?t= cache-busters
  const cache = await caches.open(DATA_CACHE);
  try {
    const res = await fetch(request);
    if (res.ok) await cache.put(cacheKey, res.clone());
    return res;
  } catch (err) {
    const cached = await cache.match(cacheKey);
    if (!cached) throw err;
    const headers = new Headers(cached.headers);
    headers.set('x-jr-cache', '1');                     // lets the page say "offline"
    return new Response(await cached.blob(), { status: 200, headers });
  }
}

async function networkFirstPage(request) {
  const cache = await caches.open(SHELL_CACHE);
  try {
    const res = await fetch(request);
    if (res.ok) await cache.put('./index.html', res.clone());
    return res;
  } catch {
    return (await cache.match('./index.html')) || (await cache.match('./')) || Response.error();
  }
}

async function cacheFirst(request) {
  const cached = await caches.match(request, { ignoreSearch: true });
  if (cached) return cached;
  const res = await fetch(request);
  if (res.ok && request.method === 'GET') (await caches.open(SHELL_CACHE)).put(request, res.clone());
  return res;
}

self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;     // GitHub API, AI providers etc. go straight to network
  if (url.pathname.endsWith('.user.js')) return;       // userscript installs/updates must always be fresh
  if (url.pathname.includes('/data/')) return event.respondWith(networkFirstData(req));
  if (req.mode === 'navigate') return event.respondWith(networkFirstPage(req));
  event.respondWith(cacheFirst(req));
});
