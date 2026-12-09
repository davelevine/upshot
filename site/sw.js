// Offline reading (docs/architecture/site.md#offline). Registered by app.js. Pages, data.json and the CVE and edition files
// are asked of the network first, so they're never stale while online, and come from the cache only when the network
// fails. Hashed scripts (?v=) and the fonts never change at an address, so they come from the cache first. Every article
// the Worker answers with its stored text (/api/read) is kept: the stories opened, plus Read later's, which the page lists.
const VERSION = 1;  // a change of what's cached, or how: the old caches go on activate
const SHELL = `upshot-${VERSION}`, ARTICLES = `upshot-articles-${VERSION}`;
const MAX_ARTICLES = 300;
// Sync, sign-in, links opened from an article and Exposure's feed are live answers: never cached, never answered here.
const NEVER = /^\/(?:api\/(?:sync|auth|link)|stack-feed)/;

// The cached articles to delete: the oldest (keys come in the order cached) past `max`, never one in Read later.
function evictable(keys, saved, max = MAX_ARTICLES) {
  let over = keys.length - max;
  return keys.filter(k => over > 0 && !saved.has(new URL(k).searchParams.get('url')) && over--);
}

async function networkFirst(req, name, key = req) {
  try {
    const res = await fetch(req);
    // The Worker marks an answer that may be an article later (pending) no-store.
    if (res.ok && res.type === 'basic' && !/no-store/.test(res.headers.get('Cache-Control') || '')) await (await caches.open(name)).put(key, res.clone());
    return res;
  } catch {
    const hit = await (await caches.open(name)).match(key);
    if (!hit) return null;
    const headers = new Headers(hit.headers);
    headers.set('X-From-Cache', '1');  // the page says it's offline (app.js, load)
    return new Response(hit.body, { status: hit.status, statusText: hit.statusText, headers });
  }
}

async function cacheFirst(req) {
  const cache = await caches.open(SHELL), hit = await cache.match(req);
  if (hit) return hit;
  const res = await fetch(req), url = new URL(req.url);
  if (res.ok) {
    // A new ?v= replaces the script's last version, which the cached page no longer asks for.
    if (url.searchParams.has('v')) for (const k of await cache.keys()) if (new URL(k.url).pathname === url.pathname) await cache.delete(k);
    await cache.put(req, res.clone());
  }
  return res;
}

async function respond(req) {
  const url = new URL(req.url);
  // Every page is the same page (site/_redirects), kept as / whichever address it came from.
  if (req.mode === 'navigate') return (await networkFirst(req, SHELL, '/')) || Response.error();
  if (url.searchParams.has('v') || url.pathname.startsWith('/fonts/licensed/')) return cacheFirst(req);
  // An article not kept: the answer the Worker gives one without text, so the reader shows its summary and upshot.
  if (url.pathname === '/api/read') return (await networkFirst(req, ARTICLES)) || Response.json({ url: url.searchParams.get('url'), reason: 'offline' });
  // A source's icon not kept, offline: a blank one, rather than a failed load in the console.
  return (await networkFirst(req, SHELL)) || (req.destination === 'image' ? new Response(BLANK, { headers: { 'Content-Type': 'image/svg+xml' } }) : Response.error());
}
const BLANK = '<svg xmlns="http://www.w3.org/2000/svg"/>';

const ours = url => url.origin === location.origin && !NEVER.test(url.pathname);

self.addEventListener('install', e => { self.skipWaiting(); e.waitUntil(caches.open(SHELL).then(c => c.add('/'))); });
self.addEventListener('activate', e => e.waitUntil(caches.keys()
  .then(keys => Promise.all(keys.filter(k => k.startsWith('upshot-') && k !== SHELL && k !== ARTICLES).map(k => caches.delete(k))))
  .then(() => self.clients.claim())));
self.addEventListener('fetch', e => {
  if (e.request.method === 'GET' && ours(new URL(e.request.url))) e.respondWith(respond(e.request));
});

// From the page (app.js, keepOffline): `saved`, every story in Read later, which is never evicted; `fetch`, those still on
// the site, whose text is fetched if it isn't kept yet; `warm`, what a page loaded before this worker took it over.
self.addEventListener('message', e => e.waitUntil((async () => {
  const { saved = [], fetch: wanted = [], warm = [] } = e.data || {};
  for (const u of warm) if (ours(new URL(u))) await respond(new Request(u)).catch(() => {});
  const cache = await caches.open(ARTICLES), have = new Set((await cache.keys()).map(k => k.url));
  for (const u of wanted) {
    const req = new Request(`/api/read?url=${encodeURIComponent(u)}`);
    if (!have.has(req.url)) await networkFirst(req, ARTICLES).catch(() => {});
  }
  for (const k of evictable((await cache.keys()).map(k => k.url), new Set(saved))) await cache.delete(k);
})()));
