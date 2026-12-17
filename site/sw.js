// Offline reading (docs/architecture/site.md#offline). Registered by app.js. Pages, data.json and the CVE and edition files
// are asked of the network first, so they're never stale while online, and come from the cache only when the network
// fails. Hashed scripts (?v=) and the fonts never change at an address, so they come from the cache first. Every article
// the Worker answers with its stored text (/api/read) is kept: the stories opened, plus Read later's, which the page lists.
const VERSION = 1;  // a change of what's cached, or how: the old caches go on activate
const SHELL = `upshot-${VERSION}`, ARTICLES = `upshot-articles-${VERSION}`, DATA = `upshot-data-${VERSION}`, ICONS = `upshot-icons-${VERSION}`;
const MAX_ARTICLES = 300, MAX_DATA = 200, MAX_ICONS = 200;
// Sync, sign-in, links opened from an article and Exposure's feed are live answers: never cached, never answered here.
const NEVER = /^\/(?:api\/(?:sync|auth|link)|stack-feed)/;

// The cached entries to delete: the oldest (keys come in the order cached) past `max`, never one `keep` holds on to.
function evictable(keys, keep, max) {
  let over = keys.length - max;
  return keys.filter(k => over > 0 && !keep(k) && over--);
}
const storyOf = k => new URL(k).searchParams.get('url');  // an article's key, /api/read?url=…
const isData = k => new URL(k).pathname === '/data.json';  // the list itself: one entry, never evicted
async function trim(name, max, keep = () => false) {
  const cache = await caches.open(name);
  for (const k of evictable((await cache.keys()).map(r => r.url), keep, max)) await cache.delete(k);
}

async function networkFirst(req, name, max) {
  let res;
  try {
    res = await fetch(req);
  } catch {
    const hit = await (await caches.open(name)).match(req);
    if (!hit) return null;
    const headers = new Headers(hit.headers);
    headers.set('X-From-Cache', '1');  // the page says it's offline (app.js, load)
    return new Response(hit.body, { status: hit.status, statusText: hit.statusText, headers });
  }
  // The Worker marks an answer that may be an article later (pending) no-store. A cache that can't take it (full) doesn't
  // make the network's answer wrong: it's still the one given.
  if (res.ok && res.type === 'basic' && !/no-store/.test(res.headers.get('Cache-Control') || '')) {
    try {
      await (await caches.open(name)).put(req, res.clone());
      if (max) await trim(name, max, name === DATA ? isData : undefined);
    } catch {}
  }
  return res;
}

// A script the Worker sends no-store isn't the version asked for (worker.js, script): used, never kept.
const noStore = res => /no-store/.test(res.headers.get('Cache-Control') || '');
async function cacheFirst(req) {
  const cache = await caches.open(SHELL), hit = await cache.match(req);
  if (hit) return hit;
  const res = await fetch(req);
  if (res.ok && !noStore(res)) await cache.put(req, res.clone()).catch(() => {});  // not kept, but loaded all the same
  return res;
}

// A page becomes the offline shell (every page is the same page, site/_redirects, kept as /) only once each ?v= script it
// asks for is cached, so the shell never names a script that isn't there. A fetch that fails keeps the shell before.
// The old versions of its scripts go then.
async function keepShell(res) {
  const cache = await caches.open(SHELL), html = await res.clone().text();
  const scripts = [...html.matchAll(/<script src="(\/[^"]+\?v=[^"]+)"/g)].map(m => new URL(m[1], location.origin).href);
  for (const s of scripts) { const r = await cacheFirst(new Request(s)); if (!r.ok || noStore(r)) return; }
  await cache.put('/', res);
  // Only the shell's own scripts: app.js loads readability.js?v= itself, and its version isn't in the page.
  const names = new Set(scripts.map(s => new URL(s).pathname));
  for (const k of await cache.keys()) if (names.has(new URL(k.url).pathname) && !scripts.includes(k.url)) await cache.delete(k);
}
async function page(req, wait) {
  try {
    const res = await fetch(req);
    if (res.ok && res.type === 'basic') wait(keepShell(res.clone()).catch(() => {}));
    return res;
  } catch {
    return (await (await caches.open(SHELL)).match('/')) || Response.error();
  }
}

async function respond(req, wait = p => p) {
  const url = new URL(req.url);
  if (req.mode === 'navigate') return page(req, wait);
  if (url.searchParams.has('v') || url.pathname.startsWith('/fonts/licensed/')) return cacheFirst(req);
  // An article not kept: the answer the Worker gives one without text, so the reader shows its summary and upshot.
  if (url.pathname === '/api/read') return (await networkFirst(req, ARTICLES)) || Response.json({ url: storyOf(req.url), reason: 'offline' });
  // A source's icon not kept, offline: a blank one, rather than a failed load in the console.
  if (url.pathname.startsWith('/icons/')) return (await networkFirst(req, ICONS, MAX_ICONS)) || new Response(BLANK, { headers: { 'Content-Type': 'image/svg+xml' } });
  // A CVE's or an edition's file not kept, offline: null, which the page takes as "not here", rather than a failed load in
  // the console (a story opened offline asks for its CVEs' pages ahead of a click).
  const data = await networkFirst(req, DATA, MAX_DATA);
  if (data) return data;
  return /^\/(cves|weeks)\/[^/]+\.json$/.test(url.pathname) ? Response.json(null, { headers: { 'X-From-Cache': '1' } }) : Response.error();
}
const BLANK = '<svg xmlns="http://www.w3.org/2000/svg"/>';

const ours = url => url.origin === location.origin && !NEVER.test(url.pathname);

self.addEventListener('install', e => { self.skipWaiting(); e.waitUntil(fetch('/').then(res => res.ok && keepShell(res)).catch(() => {})); });
self.addEventListener('activate', e => e.waitUntil(caches.keys()
  .then(keys => Promise.all(keys.filter(k => k.startsWith('upshot-') && ![SHELL, ARTICLES, DATA, ICONS].includes(k)).map(k => caches.delete(k))))
  .then(() => self.clients.claim())));
self.addEventListener('fetch', e => {
  if (e.request.method === 'GET' && ours(new URL(e.request.url))) e.respondWith(respond(e.request, p => e.waitUntil(p)));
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
  const keep = new Set(saved);
  await trim(ARTICLES, MAX_ARTICLES, k => keep.has(storyOf(k)));
})()));
