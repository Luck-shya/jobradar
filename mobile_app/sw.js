/* JobRadar service worker
   - app shell: network-first for the page (fast updates), cache-first for static assets
   - feed (data/jobs.json): network-first, falls back to the last saved copy offline
   - Web Push: shows the digest notification and opens the app on tap
   Bump VERSION whenever index.html / app.css / icons change so phones pick up the update. */
const VERSION = '2.2.0';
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

/* ---------------- Web Push ---------------- */
self.addEventListener('push', event => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch { data = { body: event.data?.text() }; }
  const title = data.title || 'JobRadar';
  event.waitUntil((async () => {
    await self.registration.showNotification(title, {
      body: data.body || 'New job matches are in your feed.',
      icon: './icons/icon-192.png',
      badge: './icons/badge-96.png',
      tag: data.tag || 'job-digest',
      renotify: true,
      data: { url: data.url || './?tab=jobs&new=1' }
    });
    if (self.navigator?.setAppBadge) { try { await self.navigator.setAppBadge(); } catch {} }
  })());
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const target = new URL(event.notification.data?.url || './?tab=jobs', self.registration.scope).href;
  event.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const w of wins) {
      if (w.url.startsWith(self.registration.scope)) {
        await w.focus();
        try { return await w.navigate(target); } catch { return w.postMessage({ type: 'OPEN_TAB', tab: 'jobs' }); }
      }
    }
    return self.clients.openWindow(target);
  })());
});

// Chrome can rotate push subscriptions; log it so the next "Enable" in Settings refreshes it.
self.addEventListener('pushsubscriptionchange', () => {
  console.warn('Push subscription changed: open JobRadar > Settings > Enable on this phone, then update the GitHub secret.');
});
