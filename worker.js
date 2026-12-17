import './site/stack.js';  // globalThis.Stack: Exposure's matching, shared with the page

// The Worker behind upshot.me. Files come straight from site/; this runs only for the reader's /api/read and /api/link,
// for read-state sync's /api/sync and /api/auth/* (passed to sync/), and for pages (run_worker_first in wrangler.jsonc).
// Nothing is parsed here, because parsing a page costs far more CPU than a request is allowed: stories are extracted in
// the build (extract.mjs), and a page opened from a link in one is parsed in the browser.

// The build's User-Agent (extract.mjs; tests/read.test.js keeps the two the same). Not exported: Workers takes every export
// of this file as an entrypoint, and fails to start on one that isn't a function or handler.
const UA = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36';
export async function keyFor(url) {
  const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(url));
  return [...new Uint8Array(hash)].map(b => b.toString(16).padStart(2, '0')).join('');
}

async function read(request, env) {
  const url = new URL(request.url).searchParams.get('url');
  // Passed through unparsed, to stay cheap; the metadata the build writes says whether it's an article.
  const { value: stored, metadata } = (url && env.ARTICLES && await env.ARTICLES.getWithMetadata(await keyFor(url))) || {};
  // An article is kept a day: it changes only when the extractor's version does. Anything else (pending, or blocked this
  // time) may be an article after the next build, so it's never kept.
  const cache = stored && metadata?.reason === 'ok' ? 'private, max-age=86400' : 'no-store';
  return new Response(stored || JSON.stringify({ url, reason: 'pending' }), {
    headers: { 'Content-Type': 'application/json', 'Cache-Control': cache },
  });
}

// A link in a stored article, opened in the page's own reader (app.js, openLink). The page is fetched here, since a
// browser can't read another site's page, and parsed in the browser. Waiting on the network costs no CPU and the body
// streams through unread, so this stays well inside the free plan's limit. Only an address the build stored as a link in
// that article is fetched, so this can't be used to fetch anything else, and the page comes back as plain text in a
// sandbox: it never runs as a page of this site.
const MAX_LINK_HTML = 3_000_000;  // extract.mjs's MAX_HTML
// A page sent without Content-Length (chunked), or compressed, is held to it as it streams: past it, the stream fails,
// and the page says the page can't be shown.
export const capped = (body, max) => {
  let n = 0;
  return body.pipeThrough(new TransformStream({ transform(chunk, out) { (n += chunk.byteLength) > max ? out.error(new Error('too large')) : out.enqueue(chunk); } }));
};
async function link(request, env) {
  const params = new URL(request.url).searchParams, from = params.get('from'), url = params.get('url');
  const stored = (from && url && /^https?:\/\//.test(url) && env.ARTICLES && await env.ARTICLES.get(await keyFor(from))) || '';
  // The record is JSON holding the article's HTML, whose links extract.mjs's clean() wrote as absolute, as the frame reads them.
  if (!stored.includes(JSON.stringify(`href="${url}"`).slice(1, -1))) return Response.json({ reason: 'unknown' }, { status: 404 });
  const res = await fetch(url, { headers: { 'User-Agent': UA, Accept: 'text/html,application/xhtml+xml' }, signal: AbortSignal.timeout(15000) }).catch(() => null);
  const type = res?.headers.get('Content-Type') || '';
  if (!res?.ok || !/html/i.test(type) || +res.headers.get('Content-Length') > MAX_LINK_HTML) {
    return Response.json({ reason: !res ? 'timeout' : !res.ok ? 'error' : /html/i.test(type) ? 'too_large' : 'not_html' }, { status: 502 });
  }
  return new Response(capped(res.body, MAX_LINK_HTML), {
    headers: {
      'Content-Type': `text/plain; charset=${/charset=([\w-]+)/i.exec(type)?.[1] || 'utf-8'}`,
      'X-Content-Type-Options': 'nosniff', 'Content-Security-Policy': "sandbox; default-src 'none'",
      'Cache-Control': 'private, max-age=3600',
      'X-Url': res.url,  // after redirects: the page's relative links resolve against it
      // The page's site keeps its files to itself (Cross-Origin-Resource-Policy): its own pictures would fail in the frame,
      // so the page leaves them out (extract.mjs's noEmbed, for a stored article).
      ...(/^same-(origin|site)$/i.test((res.headers.get('Cross-Origin-Resource-Policy') || '').trim()) && { 'X-No-Embed': new URL(res.url).origin }),
    },
  });
}

// Read-state sync lives in its own Worker, upshot-sync (sync/), reached over a service binding. Every page load asks
// /api/sync whether it's signed in; without a session cookie the answer is no, given here so that visitors who never
// sign in never start that Worker.
function toSync(request, env) {
  const signedOut = !/(?:^|;\s*)upshot_session=/.test(request.headers.get('Cookie') || '');
  if (new URL(request.url).pathname === '/api/sync' && request.method === 'POST' && signedOut) return Response.json({ signedIn: false }, { headers: { 'Cache-Control': 'no-store' } });
  return env.SYNC ? env.SYNC.fetch(request) : Response.json({ error: 'sync is off' }, { status: 503 });  // a fork without it
}

// The site's fonts: Söhne and Domaine are licensed, so they can't be in this public repo with the rest of site/, and Literata
// and Atkinson Hyperlegible Next, though open, sit beside them so no font request leaves the site. They live in a private R2 bucket (upshot-fonts; docs/setup/configuration.md) and are served from here, on the site's
// own origin. Cached for a year, so a changed font needs a new name (docs/setup/configuration.md). The URLs have
// no extension, so the Worker runs for them (run_worker_first in wrangler.jsonc); the bucket's keys are the file names,
// with .woff2.
const FONT_PREFIX = '/fonts/licensed/';
// The licenses ask that the fonts serve only to style text: no hotlinking (the CORS header below) and no direct download.
// Browsers say what a request is for, so a font opened as a page, from the address bar or a link, gets nothing; the
// page's @font-face and preload ask for a font, and its fetch for the reader frame for nothing in particular ("empty").
// A client that doesn't say (curl, older browsers) is let through: refusing it would stop no one and break the fonts.
const FONT_USES = new Set(['font', 'empty']);
async function font(request, path, env) {
  const dest = request.headers.get('Sec-Fetch-Dest');
  if (dest && !FONT_USES.has(dest)) return new Response('Forbidden', { status: 403 });
  const obj = env.FONTS && await env.FONTS.get(path.slice(FONT_PREFIX.length) + '.woff2');
  if (!obj) return new Response('Not found', { status: 404 });
  return new Response(obj.body, {
    headers: {
      // A year, never rechecked: a changed font gets a new name (docs/setup/configuration.md), so a URL's file never changes.
      'Content-Type': 'font/woff2', ETag: obj.httpEtag, 'Cache-Control': 'public, max-age=31536000, immutable',
      // The reader frame is sandboxed, so its requests carry Origin: null. Allowing only that, rather than *, serves the
      // frame (and the page itself, which needs no CORS) while other sites' pages can't use the fonts.
      'Access-Control-Allow-Origin': 'null',
    },
  });
}

// Cloudflare's Bot Fight Mode injects an inline script into pages, and tags it with the CSP's nonce if there is one.
// Our own inline scripts are allowed by hash (site/_headers); the fresh nonce is only for Cloudflare's.
function withNonce(res) {
  const csp = res.headers.get('Content-Security-Policy');
  if (!csp || !res.headers.get('Content-Type')?.startsWith('text/html')) return res;
  const nonce = btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(16))));
  const out = new Response(res.body, res);
  out.headers.set('Content-Security-Policy', csp.replace('script-src ', `script-src 'nonce-${nonce}' `));
  out.headers.delete('ETag');  // index.html's, which no rewritten page or nonce matches (fetch below)
  return out;
}

// data.json, parsed once per isolate and again only when a build changes it (its ETag), so a page doesn't parse megabytes
// of JSON on every request. Asked with If-None-Match, the asset comes back as an empty 304 while it's unchanged.
let parsed = { etag: null, data: null };
export async function siteData(env, url) {
  const res = await env.ASSETS.fetch(new Request(new URL('/data.json', url), { headers: parsed.etag ? { 'If-None-Match': parsed.etag } : {} })).catch(() => null);
  const etag = res?.headers.get('ETag');
  if (res?.status === 304 || (etag && etag === parsed.etag)) { res.body?.cancel(); return parsed.data; }
  const data = res?.ok ? await res.json().catch(() => null) : null;
  if (data) parsed = { etag, data };
  return data;
}

// Reader links (/read/<slug>) serve the home page (site/_redirects), so a shared link would unfurl as the site. This names
// the story instead: its headline and summary in the title, description and link-preview tags. The slug rules are
// app.js's; tests/read.test.js keeps the two in step.
const slugBase = t => t.toLowerCase().normalize('NFKD').replace(/[̀-ͯ'’]/g, '').replace(/[^a-z0-9]+/g, ' ')
  .trim().split(' ').slice(0, 8).join('-').slice(0, 60).replace(/-+$/, '');
const shortHash = s => { let h = 5381; for (const c of s) h = (h * 33 + c.charCodeAt(0)) >>> 0; return h.toString(36).slice(0, 5); };
// app.js's storyBySlug: a link with a hash, or the earliest story with the headline's words.
export const storyFor = (items, slug) => items.find(i => [slugBase(i.title), shortHash(i.url)].filter(Boolean).join('-') === slug)
  ?? items.filter(i => slugBase(i.title) === slug).sort((a, b) => Date.parse(a.published || a.date) - Date.parse(b.published || b.date))[0];
async function storyPage(request, env, res) {
  const url = new URL(request.url);
  let slug;
  try { slug = decodeURIComponent(url.pathname.slice('/read/'.length)); } catch { return gone(res, url, GONE.story); }
  const data = await siteData(env, url);
  if (!data) return res;
  const item = storyFor(data.items || [], slug);
  return item ? named(res, url, item.title, item.summary) : gone(res, url, GONE.story);
}
// CVE pages (/cve/<ID>) likewise: the CVE and its name, with its scores as the description.
export const cveText = (id, c) => ({
  title: c.name ? `${id}: ${c.name}` : id,
  description: [c.cvss && `CVSS ${Number(c.cvss.score).toFixed(1)} ${c.cvss.severity}`, c.kev && 'On CISA\u2019s KEV list', c.epss && `EPSS ${(c.epss.score * 100).toFixed(c.epss.score >= .1 ? 0 : 1)}%`]
    .filter(Boolean).join(' · ') || 'A vulnerability in the week\u2019s tech news',
});
// One no story names still opens, with NVD's record, so it's named too; only an address that isn't a CVE ID is gone.
async function cvePage(request, env, res) {
  const url = new URL(request.url), id = url.pathname.slice('/cve/'.length).toUpperCase();
  if (!/^CVE-\d{4}-\d{4,}$/.test(id)) return gone(res, url, GONE.cve);
  const data = await siteData(env, url);
  if (!data) return res;
  const c = data.cves?.[id];
  if (!c) return named(res, url, id, 'No story on Upshot names this CVE.');
  const { title, description } = cveText(id, c);
  return named(res, url, title, description);
}
// The Weekly Upshot's editions (/week/<monday>): its headline, and its first upshot bullet as the description. The edition's
// lead image, when it has one, is the card's; the list in data.json doesn't carry it, so the edition's file is read for it.
export const weekText = e => ({ title: `${e.headline} \u00b7 The Weekly Upshot`, description: e.lead });
async function weekPage(request, env, res) {
  const url = new URL(request.url), week = url.pathname.slice('/week/'.length);
  if (!/^\d{4}-\d\d-\d\d$/.test(week)) return gone(res, url, GONE.week);
  const data = await siteData(env, url);
  if (!data) return res;
  const e = data.editions?.find(x => x.week === week);
  if (!e) return gone(res, url, GONE.week);
  const ed = await env.ASSETS.fetch(new URL(`/weeks/${week}.json`, url)).then(r => r.json()).catch(() => null);
  const { title, description } = weekText(e);
  return named(res, url, title, description, ed?.image?.src);
}
// About (/about) is named as app.js draws it: its lede is the description.
const ABOUT_LEDE = 'Every hour, stories from trusted sources are read, and only those that count are kept.';
// A story, edition or CVE address the site doesn't have (it has left, or never was): the page still loads, and app.js says
// so. It stays a 200, since browsers log a 404 page as a console error, but it's named as gone and kept out of search
// engines, so link previews and crawlers don't take it for the home page.
const GONE = {
  story: ['Story no longer on Upshot', 'This story has left Upshot, which keeps stories for 90 days.'],
  week: ['Edition not found', 'This edition isn\u2019t on Upshot, which keeps editions for 90 days.'],
  cve: ['CVE not found', 'This address isn\u2019t a CVE ID.'],
};
const gone = (res, url, [title, description]) => named(res, url, title, description, null, true);
// og:image's address carries a version, because Slack and iMessage cache link previews by URL for days. index.html names
// plain /og.png; a page gets ?v= and a hash of og.png's ETag. Each env.ASSETS (an isolate's) asks once: a deploy, the only
// thing that changes the image, starts new isolates.
export const ogVersioned = (content, etag) => (etag && /\/og\.png$/.test(content) ? `${content}?v=${shortHash(etag)}` : content);
const ogTags = new WeakMap();
async function withOgVersion(res, env, url) {
  if (!res.headers.get('Content-Type')?.startsWith('text/html')) return res;
  if (!ogTags.has(env.ASSETS)) {
    ogTags.set(env.ASSETS, env.ASSETS.fetch(new Request(new URL('/og.png', url), { method: 'HEAD' }))
      .then(r => (r.ok && r.headers.get('ETag')) || null).catch(() => null));
  }
  const etag = await ogTags.get(env.ASSETS);
  if (!etag) { ogTags.delete(env.ASSETS); return res; }  // asked again next page: a failed check mustn't stick
  return new HTMLRewriter()
    .on('meta[property="og:image"]', { element: el => el.setAttribute('content', ogVersioned(el.getAttribute('content'), etag)) })
    .transform(res);
}
function named(res, url, title, description, image, noindex = false) {
  if (!res.headers.get('Content-Type')?.startsWith('text/html')) return res;
  const content = v => ({ element: el => el.setAttribute('content', v) });
  const here = attr => ({ element: el => el.setAttribute(attr, new URL(url.pathname, el.getAttribute(attr)).href) });  // the site's own address, read from the page
  return new HTMLRewriter()
    .on('head', { element: el => noindex && el.append('<meta name="robots" content="noindex">', { html: true }) })
    .on('title', { element: el => el.setInnerContent(`${title} · Upshot`) })
    .on('meta[name="description"]', content(description))
    .on('meta[property="og:type"]', content('article'))
    .on('meta[property="og:title"]', content(title))
    .on('meta[property="og:description"]', content(description))
    .on('meta[property="og:url"]', here('content'))
    .on('link[rel="canonical"]', here('href'))
    // The site's card shows the week's #1, not this story; an edition's shows its own lead image.
    .on('meta[property^="og:image"]', { element: el => (image && el.getAttribute('property') === 'og:image' ? el.setAttribute('content', image) : el.remove()) })
    .on('meta[name="twitter:card"]', content(image ? 'summary_large_image' : 'summary'))
    .transform(res);
}

// GitHub's own scheduler starts the build late or skips it under load; Cloudflare's cron (wrangler.jsonc) fires on
// time, so it starts the build instead, and the GitHub schedule stays as a fallback. A fork without the token skips it.
export async function dispatchBuild(env) {
  if (!env.GITHUB_DISPATCH_TOKEN) return;
  const res = await fetch(`https://api.github.com/repos/${env.BUILD_REPO}/actions/workflows/build.yml/dispatches`, {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${env.GITHUB_DISPATCH_TOKEN}`,
      Accept: 'application/vnd.github+json',
      'User-Agent': 'upshot-worker',  // GitHub rejects requests without one
    },
    body: JSON.stringify({ ref: 'main' }),
  });
  if (!res.ok) throw new Error(`build dispatch failed: ${res.status} ${await res.text()}`);  // lands in Workers Logs
}

// Exposure as a feed: /stack-feed?t=Fortinet,Ivanti&x=FortiManager&s=exploited (Stack.toQuery in site/stack.js), the security
// stories that fit, newest first, written as the site's own feed writes them. The stack is the address, so nothing is stored;
// names spelled several ways match by stack-names.json's aliases, as on the page.
const xml = s => String(s ?? '').replace(/[<>&'"]/g, c => ({ '<': '&lt;', '>': '&gt;', '&': '&amp;', "'": '&apos;', '"': '&quot;' })[c]);
// Answers are kept at the edge for 15 minutes under the stack as read (names in order, each once), so readers polling the
// same feed don't each parse data.json against the free plan's CPU limit.
const FEED_QUERY_MAX = 8192;
async function stackFeed(request, env, ctx) {
  const url = new URL(request.url);
  if (url.search.length > FEED_QUERY_MAX) return new Response('That stack is too long for a feed address.', { status: 414 });
  const st = Stack.fromQuery(url.search), edge = typeof caches === 'undefined' ? null : caches.default;
  const key = new Request(`${url.origin}/stack-feed?${Stack.toQuery(st)}`);
  const hit = edge && await edge.match(key);
  if (hit) return hit;
  const [data, names] = await Promise.all([siteData(env, url), env.ASSETS.fetch(new URL('/stack-names.json', url)).then(r => (r.ok ? r.json() : null)).catch(() => null)]);
  if (!data) return new Response('The stories are unavailable right now.', { status: 503 });
  const ix = Stack.aliasIndex(names?.aliases), cves = data.cves || {}, csOf = i => (i.cves || []).map(c => cves[c]).filter(Boolean);
  const set = st.terms.length + st.not.length + st.signals.length > 0;
  const when = i => i.published || i.added || `${i.date}T12:00:00Z`;
  const fit = set ? data.items.filter(i => Stack.matches(i, csOf(i), st, ix)).sort((a, b) => Date.parse(when(b)) - Date.parse(when(a))) : [];
  const says = [st.terms.join(' or ') || 'All security stories', st.not.length && `but not ${st.not.join(' or ')}`, ...st.signals.map(k => Stack.SIGNALS[k].says)].filter(Boolean).join(', ');
  const item = i => {
    const h = Stack.hay(i, csOf(i)), why = [...new Set(Stack.matched(h, st.terms, ix).map(t => Stack.why(h, t, ix)).filter(Boolean).map(x => x.full + (x.via ? ` via ${x.via}` : '')))].join(', ');
    const body = `${why ? `<p>Affects ${xml(why)}</p>` : ''}<p>${xml(i.summary)}</p>${i.tldr?.length ? `<ul>${i.tldr.map(t => `<li>${xml(t)}</li>`).join('')}</ul>` : ''}`;
    return `<item><title>${xml(i.title)}</title><link>${xml(i.url)}</link><guid>${xml(i.url)}</guid><description>${xml(body)}</description><category>${xml(i.category)}</category><pubDate>${new Date(when(i)).toUTCString().replace('GMT', '+0000')}</pubDate></item>`;
  };
  const site = `${url.origin}/`;
  const body = `<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>Upshot: Exposure</title><link>${xml(site)}</link><description>${xml(says)}</description>${fit.map(item).join('')}</channel></rss>`;
  const res = new Response(body, { headers: { 'Content-Type': 'application/rss+xml; charset=utf-8', 'Cache-Control': 'public, max-age=900' } });
  if (edge) ctx?.waitUntil(edge.put(key, res.clone()));
  return res;
}

// Scripts are loaded as /<name>.js?v=<the first 10 hex digits of their SHA-256> and kept a year (site/_headers,
// tests/assets.test.js). While a deploy spreads, a page from the new version can reach the old one for its script, which
// would answer with its own file, kept a year under the new address. So a script that isn't the one asked for is sent
// no-store: run once, then asked for again. Each file is hashed once per isolate, by its ETag.
const scriptHashes = new Map();
export async function script(request, env) {
  const v = new URL(request.url).searchParams.get('v');
  const res = await env.ASSETS.fetch(new Request(request.url));  // whole: a 304 has nothing to hash
  if (!v || !res.ok) return res;
  const etag = res.headers.get('ETag');
  let hash = etag && scriptHashes.get(etag);
  if (!hash) {
    hash = [...new Uint8Array(await crypto.subtle.digest('SHA-256', await res.clone().arrayBuffer()))].map(b => b.toString(16).padStart(2, '0')).join('').slice(0, 10);
    if (etag) scriptHashes.set(etag, hash);
  }
  if (hash === v) return res;
  const out = new Response(res.body, res);
  out.headers.set('Cache-Control', 'no-store');
  return out;
}

export default {
  async fetch(request, env, ctx) {
    const path = new URL(request.url).pathname;
    if (path.endsWith('.js')) return script(request, env);
    if (path === '/api/read') return read(request, env);
    if (path === '/api/link') return link(request, env);
    if (path === '/api/sync' || path.startsWith('/api/auth/')) return toSync(request, env);
    if (path.startsWith(FONT_PREFIX)) return font(request, path, env);
    if (path === '/stack-feed') return stackFeed(request, env, ctx);
    // Every page is index.html (or 404.html) rewritten per request, with a fresh nonce. Answered by the asset's ETag, a
    // revalidation would be an empty 304 carrying the new nonce for the old page, blocking the script tagged with the old
    // one, and keeping a page's old title and description. So a page is always sent whole.
    const page = new Request(request);
    page.headers.delete('If-None-Match');
    page.headers.delete('If-Modified-Since');
    const res = await withOgVersion(await env.ASSETS.fetch(page), env, request.url);
    return withNonce(path.startsWith('/read/') ? await storyPage(request, env, res) : path.startsWith('/cve/') ? await cvePage(request, env, res)
      : path.startsWith('/week/') ? await weekPage(request, env, res)
      : path === '/about' ? named(res, new URL(request.url), 'About', ABOUT_LEDE) : res);
  },
  async scheduled(event, env) {
    await dispatchBuild(env);
  },
};
