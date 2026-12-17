import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { dns, isPublic, MAX_WRITES, UA, classify, clean, extract, imageSize, kvClient, leadCandidate, linkShare, readArticle, readCapped, run, tidy } from '../extract.mjs';
import { readFileSync } from 'node:fs';
import worker, { capped, cveText, dispatchBuild, keyFor, ogVersioned, script, siteData, storyFor, weekText } from '../worker.js';

dns.lookup = async () => [{ address: '203.0.113.1', family: 4 }];  // every test host is public (a documentation address); no network

test('clean strips active content and makes links absolute', () => {
  const out = clean(`<p onclick="x()" style="color:red">Hi<script>alert(1)</script></p>
    <a href="javascript:alert(1)">bad</a><a href="/post">rel</a><img data-src="i.png"><iframe src="https://x"></iframe><span></span>`,
    'https://example.com/a/');
  assert.doesNotMatch(out, /script|onclick|style=|javascript:|iframe|/);
  const link = /<a[^>]*href="https:\/\/example.com\/post"[^>]*>/.exec(out)?.[0] ?? '';
  assert.match(link, /target="_blank"/);
  assert.match(link, /rel="noopener noreferrer"/);
  assert.match(out, /<img[^>]+src="https:\/\/example.com\/a\/i.png"/);
  // A <title>'s text is written back unescaped, so escaped markup inside one would come out live.
  assert.doesNotMatch(clean('<p>Hi</p><title>&lt;/title&gt;&lt;img src=x onerror=alert(1)&gt;</title>', 'https://example.com/'), /onerror|<img/);
  // A publisher's classes would take on the reader frame's own (.todo, .meta), and hidden text isn't shown, so isn't read.
  assert.equal(clean('<p class="meta">Filed</p><div class="todo">Do</div><span hidden>x</span>', 'https://example.com/'), '<p>Filed</p><div>Do</div>');
});

test('clean drops markup a browser would read differently, and checks every URL', () => {
  const base = 'https://example.com/';
  // linkedom reads these elements' contents as text, a browser as markup: a live link or refresh would come out of them.
  for (const tag of ['noembed', 'noframes', 'xmp', 'textarea', 'template']) {
    assert.doesNotMatch(clean(`<${tag}><p title="</${tag}><a href=javascript:alert(1)>c</a><meta http-equiv=refresh content=0>">x</p></${tag}>`, base), /javascript:|<meta|refresh/i, tag);
  }
  assert.doesNotMatch(clean('<base href="https://evil.test/"><p>x</p>', base), /<base/);
  const out = clean('<img data-src="javascript:alert(1)"><video poster="javascript:1"></video><a ping="https://t.test" href="/a">a</a><math><mi xlink:href="javascript:1">x</mi></math>', base);
  assert.doesNotMatch(out, / (?:src|href|poster)="javascript:|ping=/);  // data-src is inert once checked as src
});

test('clean keeps adjacent metadata spans apart, but not code tokens', () => {
  const out = clean('<p><span><span>Nov 04, 2026</span></span><span>Cloud Security</span></p><pre><span>a</span><span>b</span></pre>', 'https://x.test/');
  assert.match(out, /2026<\/span><\/span> <span>Cloud/);
  assert.match(out, /<span>a<\/span><span>b<\/span>/);
});

const page = (status, headers, body = '') => new Response(body, { status, headers: { 'content-type': 'text/html', ...headers } });
const words = n => 'word '.repeat(n);

test('classify recognizes blocks by status and header, not by what an article says', () => {
  assert.equal(classify(page(403, {}), ''), 'challenge');
  assert.equal(classify(page(202, {}), ''), 'challenge');
  assert.equal(classify(page(200, { 'cf-mitigated': 'challenge' }), ''), 'challenge');
  assert.equal(classify(page(500, {}), ''), 'error');
  assert.equal(classify(page(200, { 'content-type': 'application/pdf' }), ''), 'not_html');
  assert.equal(classify(page(200, {}), '<p>Just a moment...</p>'), 'challenge');
  // A long article that discusses these things is an article.
  assert.equal(classify(page(200, {}), `<p>Access Denied and CAPTCHA bypass. ${words(800)}</p>`), null);
});

const article = `<html><body><article><h1>T</h1><p>${'A proper sentence of the article. '.repeat(80)}</p></article></body></html>`;

async function withFetch(routes, fn) {
  const real = globalThis.fetch;
  globalThis.fetch = async u => { const r = routes[u]; if (r instanceof Error) throw r; return r ?? new Response('', { status: 404 }); };
  try { return await fn(); } finally { globalThis.fetch = real; }
}
const read = (routes, body) => withFetch(routes, () => readArticle({ url: 'https://x.test/a', publisher: 'P' }, body));

test('readArticle gives a reason for every outcome', async () => {
  let r = await read({ 'https://x.test/a': page(200, {}, article) });
  assert.equal(r.reason, 'ok'); assert.ok(r.content);

  r = await read({ 'https://x.test/a': page(403, {}, 'blocked') });
  assert.equal(r.reason, 'challenge'); assert.equal(r.content, undefined);

  r = await read({ 'https://x.test/a': page(200, {}, '<div id="__next"></div>') });
  assert.equal(r.reason, 'shell'); assert.equal(r.content, undefined);

  r = await read({ 'https://x.test/a': Object.assign(new Error('slow'), { name: 'TimeoutError' }) });
  assert.equal(r.reason, 'timeout');

  r = await read({ 'https://x.test/a': new Error('boom') });
  assert.equal(r.reason, 'error');
});

const wholeArticle = `<script>x()</script><p>${words(400)}</p>`;

test('readArticle fetches only public addresses, at every redirect', async () => {
  const to = (where, status = 301) => new Response(null, { status, headers: { location: where } });
  let r = await read({ 'https://x.test/a': to('/b', 302), 'https://x.test/b': page(200, {}, article.replace('<p>', '<p><a href="c">c</a>')) });
  assert.equal(r.reason, 'ok');
  assert.match(r.content, /href="https:\/\/x\.test\/c"/, 'links made absolute against where it ended up');

  const seen = [];
  r = await withFetch({ 'https://x.test/a': to('http://169.254.169.254/latest/meta-data/') }, async () => {
    const f = globalThis.fetch;
    globalThis.fetch = (u, init) => (seen.push(u), f(u, init));
    return readArticle({ url: 'https://x.test/a', publisher: 'P' });
  });
  assert.equal(r.reason, 'error');
  assert.deepEqual(seen, ['https://x.test/a'], 'the redirect to the metadata address is never followed');

  const looped = Object.fromEntries(Array.from({ length: 12 }, (_, i) => [`https://x.test/${i}`, to(`/${i + 1}`)]));
  assert.equal((await withFetch(looped, () => readArticle({ url: 'https://x.test/0', publisher: 'P' }))).reason, 'error');

  for (const url of ['http://127.0.0.1/', 'http://[::1]/', 'http://[::ffff:10.0.0.1]/', 'http://192.168.1.1/', 'file:///etc/passwd']) {
    assert.equal(await isPublic(url), false, url);
  }
  const real = dns.lookup;
  dns.lookup = async () => [{ address: '203.0.113.1', family: 4 }, { address: '10.1.2.3', family: 4 }];
  try { assert.equal(await isPublic('https://inside.test/'), false, 'a name with any private address'); } finally { dns.lookup = real; }
  assert.equal(await isPublic('https://x.test/'), true);
});

test('readCapped stops reading a page at its limit', async () => {
  let pulled = 0;
  const endless = new ReadableStream({ pull(c) { pulled++; c.enqueue(new Uint8Array(1000).fill(97)); } });
  const text = await readCapped(new Response(endless), 2500);
  assert.equal(text, 'a'.repeat(2500));
  assert.ok(pulled < 10, 'and stops asking for more');
});

test('readArticle takes a whole-article feed first, cleaned the same way, without fetching the page', async () => {
  const r = await read({ 'https://x.test/a': new Error('the page was fetched') }, `${wholeArticle}<img src="/fig.png">`);
  assert.equal(r.reason, 'ok'); assert.equal(r.source, 'feed');
  assert.doesNotMatch(r.content, /script/);
  // Longer than the text handed to the build: the check reads the real ending, not where that cap falls.
  assert.equal((await read({}, `<p>${words(9000)}</p><p>The end.</p>`)).source, 'feed');
  // WordPress follows every post with its own line, which says nothing about whether the post was cut.
  assert.equal((await read({}, `<p>${words(400)}</p><p>The post T appeared first on Site.</p>`)).source, 'feed');
});

test('readArticle reads the page when a whole feed entry has no pictures, and takes it only if it has them and the text', async () => {
  const pictured = `<html><body><article><h1>T</h1><p>${words(400)}</p><figure><img src="/fig.png"><figcaption>A figure</figcaption></figure></article></body></html>`;
  const plain = `<p>${words(400)}</p>`;
  const r = await read({ 'https://x.test/a': page(200, {}, pictured) }, plain);
  assert.equal(r.source, undefined);  // the page's article, pictures and all
  assert.match(r.content, /<img [^>]*src="https:\/\/x\.test\/fig\.png"/);
  // The page without pictures, with much less text, or unreadable: the feed's entry stands.
  assert.equal((await read({ 'https://x.test/a': page(200, {}, article) }, plain)).source, 'feed');
  const thin = pictured.replace(words(400), words(300));
  assert.equal((await read({ 'https://x.test/a': page(200, {}, thin) }, plain)).source, 'feed');
  assert.equal((await read({ 'https://x.test/a': page(403, {}, 'blocked') }, plain)).source, 'feed');
  assert.equal((await read({ 'https://x.test/a': new Error('down') }, plain)).source, 'feed');
});

test('readArticle names the origin of a page whose site keeps its files to itself', async () => {
  const pictured = `<html><body><article><h1>T</h1><p>${words(400)}</p><img src="/fig.png"></article></body></html>`;
  for (const policy of ['same-origin', 'same-site']) {
    const r = await read({ 'https://x.test/a': page(200, { 'cross-origin-resource-policy': policy }, pictured) });
    assert.equal(r.noEmbed, 'https://x.test', policy);
  }
  for (const headers of [{}, { 'cross-origin-resource-policy': 'cross-origin' }]) assert.equal((await read({ 'https://x.test/a': page(200, headers, pictured) })).noEmbed, undefined);
});

const PARA = 'The first real paragraph of the article, long enough to count as its start.';
const leadPage = (head, rest = '') => `<html><head>${head}</head><body><header><h1>T</h1>${rest}</header><article><p>${PARA}</p><img src="/in-body.png" width="900"></article></body></html>`;
const lead = (html, content = `<p>${PARA}</p>`) => leadCandidate(html, 'https://x.test/a', content);

test('leadCandidate takes the first big picture before the article, and a share image only if the page shows it', () => {
  assert.deepEqual(lead(leadPage('', '<img src="/hero.png" width="1200" alt="A hero">')), { src: 'https://x.test/hero.png', alt: 'A hero' });
  // A resizing service's address stands for its original.
  assert.equal(lead(leadPage('', '<img src="/_image?href=https%3A%2F%2Fx.test%2Fmedia%2Fh.png&w=1999&h=1125">')).src, 'https://x.test/media/h.png');
  // Logos, avatars, small or unsized pictures, ads linking elsewhere, and anything after the article starts: none is a lead.
  for (const rest of ['<img src="/logo.png" width="1200">', '<img src="/a.png" class="author-avatar" width="1200">', '<img src="/s.png" width="300">',
    '<img src="/n.png">', '<a href="https://ads.test/"><img src="/ad.png" width="970"></a>']) assert.equal(lead(leadPage('', rest)), null, rest);
  assert.equal(lead(leadPage('')), null, 'the article\'s own pictures are its own');
  // The share image: used when the page shows it, not when it was made only for link previews.
  const og = '<meta property="og:image" content="https://cdn.test/share-picture-1200x630.jpg">';
  assert.equal(lead(leadPage(og, '<img src="https://cdn.test/share-picture.jpg">')).src, 'https://cdn.test/share-picture-1200x630.jpg');
  assert.equal(lead(leadPage(og)), null);
  const logo = '<meta property="og:image" content="https://cdn.test/site-logo-card.jpg">';
  assert.equal(lead(leadPage(logo, '<img src="https://cdn.test/site-logo-card.jpg">')), null, 'a logo as the share image is still a logo');
});

test('imageSize reads PNG, GIF, JPEG and WebP sizes from their first bytes', () => {
  const png = Buffer.alloc(24); png.set([0x89, 0x50, 0x4e, 0x47]); png.writeUInt32BE(1200, 16); png.writeUInt32BE(630, 20);
  const gif = Buffer.from('GIF89a\x00\x00\x00\x00', 'binary'); gif.writeUInt16LE(640, 6); gif.writeUInt16LE(480, 8);
  const jpg = Buffer.from([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x04, 0, 0, 0xff, 0xc0, 0x00, 0x11, 0x08, 0x02, 0x58, 0x03, 0x20, 0, 0, 0]);
  const webp = Buffer.alloc(30); webp.write('RIFF', 0); webp.write('WEBP', 8); webp.write('VP8X', 12); webp.writeUIntLE(1999, 24, 3); webp.writeUIntLE(1124, 27, 3);
  assert.deepEqual(imageSize(png), { w: 1200, h: 630 });
  assert.deepEqual(imageSize(gif), { w: 640, h: 480 });
  assert.deepEqual(imageSize(jpg), { w: 800, h: 600 });
  assert.deepEqual(imageSize(webp), { w: 2000, h: 1125 });
  assert.equal(imageSize(Buffer.from('<svg/>')), null);
});

test('readArticle stores a lead only after fetching it: big enough, not a banner, shareable, and not in the article already', async () => {
  const png = (w, h) => { const b = Buffer.alloc(24); b.set([0x89, 0x50, 0x4e, 0x47]); b.writeUInt32BE(w, 16); b.writeUInt32BE(h, 20); return b; };
  const image = (w, h, headers = {}) => new Response(png(w, h), { headers: { 'content-type': 'image/png', ...headers } });
  const pageWith = (src, body = '') => page(200, {}, `<html><body><header><h1>T</h1><img src="${src}" width="1200"></header><article><p>${PARA} ${words(400)}</p>${body}</article></body></html>`);
  const at = (src, body) => ({ 'https://x.test/a': pageWith(src, body), 'https://x.test/h.png': image(1200, 630), 'https://x.test/small.png': image(400, 300),
    'https://x.test/strip.png': image(1600, 200), 'https://x.test/kept.png': image(1200, 630, { 'cross-origin-resource-policy': 'same-origin' }) });
  assert.deepEqual((await read(at('/h.png'))).lead, { src: 'https://x.test/h.png', alt: '', w: 1200, h: 630 });
  for (const src of ['/small.png', '/strip.png', '/kept.png', '/missing.png']) assert.equal((await read(at(src))).lead, undefined, src);
  assert.equal((await read(at('/h.png', '<p><img src="/h.png"></p>'))).lead, undefined, 'the article shows it already');
});

test('readArticle reads the page when a long feed entry looks cut off, and falls back to the entry if it must', async () => {
  for (const end of ['…', '[…]', '[...]', 'and so on...', '<a href="/a">Read more</a>', 'Continue reading →', 'Read the full report on our site.',
    '[…]</p><p>The post T appeared first on Site.']) {
    const cut = `<p>${words(400)} ${end}</p>`;
    const r = await read({ 'https://x.test/a': page(200, {}, article) }, cut);
    assert.equal(r.source, undefined, end);  // the page's article
    assert.match(r.content, /A proper sentence/, end);
    assert.equal((await read({ 'https://x.test/a': page(403, {}, 'blocked') }, cut)).source, 'feed', end);  // blocked: the entry beats a link
  }
});

function fakeKv(initial = []) {
  const keys = new Map(initial);
  const kv = { puts: [], list: async () => new Map(keys), put: async entries => { kv.puts.push(...entries); } };
  return kv;
}

test('run skips stored articles, and stores new ones with an expiry and a word count', async () => {
  const kv = fakeKv([[await keyFor('https://x.test/done'), { reason: 'ok', words: 900 }]]);
  const items = [{ url: 'https://x.test/done', publisher: 'P' }, { url: 'https://x.test/a', publisher: 'P' }];
  const out = await withFetch({ 'https://x.test/a': page(200, {}, article) }, () => run({ items, feeds: {} }, kv));
  assert.equal(out.words['https://x.test/done'], 900);
  assert.ok(out.words['https://x.test/a'] > 400);
  assert.equal(kv.puts.length, 1);
  const [entry] = kv.puts;
  assert.equal(entry.key, await keyFor('https://x.test/a'));
  assert.equal(entry.metadata.reason, 'ok');
  assert.ok(entry.expiration_ttl > 90 * 86400);
  assert.equal(JSON.parse(entry.value).reason, 'ok');
});

test('run gives no story a lead another story already uses, and records each lead it stores', async () => {
  const png = () => { const b = Buffer.alloc(24); b.set([0x89, 0x50, 0x4e, 0x47]); b.writeUInt32BE(1200, 16); b.writeUInt32BE(630, 20); return b; };
  const pageWith = src => page(200, {}, `<html><body><header><h1>T</h1><img src="${src}" width="1200"></header><article><p>${PARA} ${words(400)}</p></article></body></html>`);
  const routes = () => ({ 'https://x.test/a': pageWith('/banner.png'), 'https://x.test/b': pageWith('/banner.png'), 'https://x.test/c': pageWith('/own.png'),
    'https://x.test/banner.png': new Response(png(), { headers: { 'content-type': 'image/png' } }), 'https://x.test/own.png': new Response(png(), { headers: { 'content-type': 'image/png' } }) });
  const leads = async kv => Object.fromEntries(await Promise.all(kv.puts.map(async e => [e.key, [JSON.parse(e.value).lead?.src, e.metadata.lead]])));
  // Already on a stored story: a new one with the same picture gets none.
  let kv = fakeKv([[await keyFor('https://x.test/old'), { reason: 'ok', words: 900, v: 9, lead: 'https://x.test/banner.png' }]]);
  await withFetch(routes(), () => run({ items: [{ url: 'https://x.test/a', publisher: 'P' }, { url: 'https://x.test/c', publisher: 'P' }] }, kv));
  let got = await leads(kv);
  assert.deepEqual(got[await keyFor('https://x.test/a')], [undefined, undefined]);
  assert.deepEqual(got[await keyFor('https://x.test/c')], ['https://x.test/own.png', 'https://x.test/own.png']);
  // Two new stories sharing one picture: the first keeps it, the second doesn't.
  kv = fakeKv();
  await withFetch(routes(), () => run({ items: [{ url: 'https://x.test/a', publisher: 'P' }, { url: 'https://x.test/b', publisher: 'P' }] }, kv));
  got = Object.values(await leads(kv)).map(([src]) => src);
  assert.deepEqual(got.filter(Boolean), ['https://x.test/banner.png']);
});

test('run fetches a refetch story again though it is stored, and hands back its text', async () => {
  const items = [{ url: 'https://x.test/a', publisher: 'P' }];
  const current = async () => fakeKv([[await keyFor('https://x.test/a'), { reason: 'ok', words: 300, v: 9 }]]);
  let kv = await current();
  await withFetch({ 'https://x.test/a': new Error('should not be fetched') }, () => run({ items, feeds: {} }, kv));
  assert.equal(kv.puts.length, 0);  // stored and current: left alone
  kv = await current();
  const out = await withFetch({ 'https://x.test/a': page(200, {}, article) }, () => run({ items, feeds: {}, refetch: ['https://x.test/a'] }, kv));
  assert.equal(kv.puts.length, 1);  // read again, and the reader gets the article as it is now
  assert.match(out.texts['https://x.test/a'], /\w/);
});

test('run retries blocked stories, but only writes when something changed', async () => {
  const items = [{ url: 'https://x.test/a', publisher: 'P' }];
  const blocked = [[await keyFor('https://x.test/a'), { reason: 'challenge', words: 0 }]];
  let kv = fakeKv(blocked);
  let out = await withFetch({ 'https://x.test/a': page(403, {}, 'blocked') }, () => run({ items, feeds: {} }, kv));
  assert.equal(out.words['https://x.test/a'], 0);
  assert.equal(kv.puts.length, 0);

  kv = fakeKv(blocked);
  out = await withFetch({ 'https://x.test/a': page(200, {}, article) }, () => run({ items, feeds: {} }, kv));
  assert.equal(kv.puts[0].metadata.reason, 'ok');  // the block lifted
});

test('run redoes articles from an older version, but a block on the redo keeps what it has', async () => {
  const items = [{ url: 'https://x.test/a', publisher: 'P' }];
  const old = [[await keyFor('https://x.test/a'), { reason: 'ok', words: 300 }]];  // no version: stored before this one
  let kv = fakeKv(old);
  await withFetch({ 'https://x.test/a': page(200, {}, article) }, () => run({ items, feeds: {} }, kv));
  assert.equal(kv.puts.length, 1);
  const { v } = kv.puts[0].metadata;
  assert.ok(v);

  kv = fakeKv(old);
  const out = await withFetch({ 'https://x.test/a': page(403, {}, 'blocked') }, () => run({ items, feeds: {} }, kv));
  assert.equal(kv.puts.length, 0);
  assert.equal(out.words['https://x.test/a'], 300);

  kv = fakeKv([[old[0][0], { reason: 'ok', words: 300, v }]]);
  await withFetch({ 'https://x.test/a': new Error('should not be fetched') }, () => run({ items, feeds: {} }, kv));
  assert.equal(kv.puts.length, 0);
});

test('tidy removes furniture by what it is, and leaves the article', () => {
  const prose = 'A real sentence of the article, with enough words to count as prose. '.repeat(6);
  const content = `<div><ul><li>Kush Pandya</li></ul><p><time>Nov 6, 2026</time> <span>|</span> <span>12 min read</span></p>
    <h1>The Title</h1><h2>Table of Contents</h2><ul><li><a href="#one">One</a></li><li><a href="#two">Two</a></li></ul>
    <p>${prose}<a href="#one">a jump</a> and <a href="https://x.test/other">a real link</a>.</p><p></p>
    <p><img src="https://x.test/i.png"></p><h2 id="one">One</h2><p>${prose}</p>
    <pre>print\n12 min read\n</pre><table><tr><td>Nov 6, 2026</td></tr></table>
    <p>Share</p><h2>Related posts</h2><ul><li><a href="https://x.test/p">Another story</a></li></ul></div>`;
  const { content: out, skipped } = tidy({ content, title: 'The Title', byline: 'Kush Pandya', publishedTime: '2026-11-06T17:00:00Z' }, 'https://x.test/a');
  assert.equal(skipped, false);
  for (const gone of ['Kush Pandya', 'min read</span>', 'Table of Contents', 'href="#', 'Related posts', 'Another story', '<h1', '>Share<', 'The Title']) assert.ok(!out.includes(gone), gone);
  for (const kept of ['a jump', 'a real link', 'print', '<td>Nov 6, 2026</td>', '<figure>', 'id="one"']) assert.ok(out.includes(kept), kept);
});

test('tidy drops a newsletter pitch and whatever follows it', () => {
  const prose = 'A real sentence of the article, with enough words to count as prose. '.repeat(6);
  const { content: out } = tidy({ content: `<div><p>${prose}</p><p>${prose}</p><h2>Subscribe to our developer newsletter</h2><p>Discover tips in our biweekly letter.</p></div>`, title: 'T' }, 'https://x.test/a');
  assert.ok(!out.includes('newsletter')); assert.ok(!out.includes('biweekly'));
});

test('tidy drops what follows the article, labeled as a heading or not', () => {
  const prose = 'A real sentence of the article, with enough words to count as prose. '.repeat(6);
  const after = [
    '<div>Keep Reading</div><p>Another story</p>', '<h2>About the Author</h2><p>A bio of them.</p>', '<h2>Written by</h2><p>A bio of them.</p>',
    '<p>Back to top</p>', '<p>89 Comments</p>', '<p>Found this article interesting? Follow us for more.</p>',
    '<p>Related: Some other story with a longer headline than chrome usually has in it at all</p>',
    '<h2>Get the latest news in your inbox</h2><p>Sign up now.</p>',
  ];
  for (const tail of after) {
    const { content: out } = tidy({ content: `<div><p>${prose}</p><p>${prose}</p>${tail}</div>`, title: 'T' }, 'https://x.test/a');
    assert.equal(out.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim(), `${prose}${prose}`.replace(/\s+/g, ' ').trim(), tail);
  }
  // A sentence that mentions these isn't the label.
  const { content: kept } = tidy({ content: `<div><p>${prose}</p><p>Keep reading the logs until the error stops appearing in them.</p></div>`, title: 'T' }, 'https://x.test/a');
  assert.ok(kept.includes('Keep reading the logs'));
});

test('tidy removes paid placements by their tracking codes, and only them', () => {
  const prose = 'A real sentence of the article, with enough words to count as prose. '.repeat(6);
  const ad = 'https://ads.test/lp?utm_source=x&utm_medium=paid_display&utm_campaign=y';
  const content = `<div><p>${prose}</p>
    <p><a href="https://ads.test/lp?utm_medium=display"><img src="https://x.test/banner.jpg"></a></p>
    <p>${prose} See the <a href="https://vendor.test/advisory">advisory</a> and the <a href="${ad}">sponsor</a>.</p>
    <div><p><a href="${ad}"><img src="https://x.test/ad.jpg"></a></p><div><h2><a href="${ad}">Uncover threats.</a></h2>
      <p>Their agents analyse email intent and context.</p><p><a href="${ad}">Start your free scan.</a></p></div></div>
    <p>Read the <a href="https://x.test/news?utm_medium=email">newsletter version</a> of this story.</p></div>`;
  const { content: out } = tidy({ content, title: 'T' }, 'https://x.test/a');
  for (const gone of ['banner.jpg', 'ad.jpg', 'Uncover threats', 'analyse email intent', 'free scan']) assert.ok(!out.includes(gone), gone);
  for (const kept of ['advisory', 'See the', 'newsletter version']) assert.ok(out.includes(kept), kept);  // article text, and a non-ad utm link
});

test('tidy removes banners: a lone linked image that leads off both the site and the image host', () => {
  const prose = 'A real sentence of the article, with enough words to count as prose. '.repeat(6);
  const content = `<div><p>${prose}</p>
    <div><p><a href="https://promo.example/landing"><img src="https://cdn.test/banner.jpg"></a></p></div>
    <p><a href="https://cdn.test/full.png"><img src="https://cdn.test/diagram.png"></a></p>
    <p><a href="https://x.test/author/jane"><img src="https://img.test/jane.jpg"></a></p>
    <figure><a href="https://elsewhere.test/tool"><img src="https://cdn.test/screenshot.png"></a><figcaption>The tool.</figcaption></figure>
    <p>${prose} <a href="https://elsewhere.test/source"><img src="https://cdn.test/inline.png"> with text</a></p></div>`;
  const { content: out } = tidy({ content, title: 'T' }, 'https://x.test/a');
  assert.ok(!out.includes('banner.jpg'));
  for (const kept of ['diagram.png', 'jane.jpg', 'screenshot.png', 'inline.png']) assert.ok(out.includes(kept), kept);
});

test('tidy keeps prose and real sections that only look like chrome', () => {
  const prose = 'A real sentence of the article, with enough words to count as prose. '.repeat(6);
  const content = `<div><p>${prose}</p><p>To try it, <a href="https://x.test/s">sign up for the beta</a> today.</p><h2>Related Published CVEs</h2><p>${prose}</p><p>Share this idea with the wider community of readers who care.</p></div>`;
  const { content: out } = tidy({ content, title: 'T' }, 'https://x.test/a');
  for (const kept of ['sign up for the beta', 'Related Published CVEs', 'Share this idea']) assert.ok(out.includes(kept), kept);
});

test('tidy keeps line breaks that have text between them', () => {
  const prose = 'A real sentence of the article, with enough words to count as prose. '.repeat(6);
  const { content: out } = tidy({ content: `<div><p>${prose}</p><p>one<br>two<br>three<br><br>four</p></div>`, title: 'T' }, 'https://x.test/a');
  assert.ok(out.includes('one<br>two<br>three<br>four') || out.includes('one<br>two<br>three<br/>four'));
});

test('an unbalanced closing tag in a feed\'s article loses none of it', async () => {
  const p = n => `<p>Paragraph ${n} of the article, with enough words in it to count as prose for the reader. </p>`.repeat(6);
  const body = `${p(1)}${p(2)}</div>${p(3)}${p(4)}</section></body>${p(5)}${p(6)}`;
  const count = html => html.replace(/<[^>]+>/g, ' ').split(/\s+/).filter(Boolean).length;
  const tidied = tidy({ content: body, title: 'T' }, 'https://x.test/a');
  assert.equal(count(tidied.content), count(body));
  assert.equal(tidied.loss, 0);
  assert.equal(count(clean(body, 'https://x.test/a')), count(body));
  const r = await readArticle({ url: 'https://x.test/a', title: 'T' }, body);  // the whole path a feed's article takes
  assert.equal(r.source, 'feed');
  assert.equal(count(r.content), count(body));
});

test('tidy gives the article back untouched if it would remove too much', () => {
  const content = `<div><nav>${'word '.repeat(300)}</nav><p>${'A real sentence of the article. '.repeat(10)}</p></div>`;
  const r = tidy({ content, title: 'T' }, 'https://x.test/a');
  assert.equal(r.skipped, true);
  assert.equal(r.content, content);
});

test('a page that was mostly furniture is short, not an article', async () => {
  const shell = `<html><head><title>T</title></head><body><article><p>Kush Pandya</p><h2>Table of Contents</h2><nav>${'<a href="/x">A link to something</a> '.repeat(90)}</nav><p>${'Word '.repeat(95)}</p></article></body></html>`;
  const r = await read({ 'https://x.test/a': page(200, {}, shell) });
  assert.notEqual(r.reason, 'ok');
});

test('run stores nothing on a transient failure, so the next run tries again', async () => {
  const kv = fakeKv();
  const out = await withFetch({ 'https://x.test/a': new Error('boom') }, () => run({ items: [{ url: 'https://x.test/a', publisher: 'P' }], feeds: {} }, kv));
  assert.deepEqual(out.words, {});
  assert.equal(kv.puts.length, 0);
});

test('run stores the rest of the batch when one story throws', async () => {
  const kv = fakeKv();
  const deep = '<div>'.repeat(20000) + `<p>${'word '.repeat(400)}</p>` + '</div>'.repeat(20000);  // deeper than the stack
  const items = [{ url: 'https://x.test/deep', publisher: 'P' }, { url: 'https://x.test/a', publisher: 'P' }];
  const out = await withFetch({ 'https://x.test/a': page(200, {}, article) }, () => run({ items, feeds: { 'https://x.test/deep': deep } }, kv));
  assert.equal(out.error, undefined);
  assert.deepEqual(kv.puts.map(p => JSON.parse(p.value).url), ['https://x.test/a']);
});

test('run without a store only fetches stories missing a reading time', async () => {
  const items = [{ url: 'https://x.test/done', publisher: 'P', minutes: 4 }, { url: 'https://x.test/a', publisher: 'P' }];
  const out = await withFetch({ 'https://x.test/a': page(200, {}, article) }, () => run({ items, feeds: {} }, null));
  assert.deepEqual(Object.keys(out.words), ['https://x.test/a']);
});

test('kvClient reports keys the bulk write rejected, even on a 200', async () => {
  const kv = kvClient({ CF_API_TOKEN: 't', CF_ACCOUNT_ID: 'a', CF_KV_NAMESPACE_ID: 'n' });
  const real = globalThis.fetch;
  globalThis.fetch = async () => new Response(JSON.stringify({ success: true, result: { successful_key_count: 1, unsuccessful_keys: ['k2'] } }));
  try {
    await assert.rejects(kv.put([{ key: 'k1' }, { key: 'k2' }]), /rejected 1 of 2/);
  } finally { globalThis.fetch = real; }
  assert.equal(kvClient({}), null);
});

test('run writes at most MAX_WRITES articles a build, newest first', async () => {
  const items = Array.from({ length: MAX_WRITES + 20 }, (_, n) => ({ url: `https://x.test/${n}`, publisher: 'P' }));
  const routes = Object.fromEntries(items.map(i => [i.url, page(200, {}, article)]));
  const kv = fakeKv();
  const out = await withFetch(routes, () => run({ items, feeds: {} }, kv));
  assert.equal(kv.puts.length, MAX_WRITES);
  assert.equal(out.deferred, 20);
  const written = new Set(kv.puts.map(e => e.key));
  assert.ok(written.has(await keyFor(items[0].url)) && !written.has(await keyFor(items.at(-1).url)));  // newest kept
});

test('the reader function stays a lookup: no libraries, so no parsing against the CPU limit', async () => {
  const { readFileSync } = await import('node:fs');
  const code = readFileSync(new URL('../worker.js', import.meta.url), 'utf8');
  const imports = code.match(/^\s*import\s.*$/gm) || [];  // the site's own Exposure matching (site/stack.js) is no library
  assert.deepEqual(imports.filter(l => !l.includes("'./site/stack.js'")), [], 'worker.js imports a library; parse in extract.mjs instead');
});

test('run hands back article text for TL;DRs: fresh, from the store, and none when blocked', async () => {
  const items = [{ url: 'https://x.test/new', publisher: 'P' }, { url: 'https://x.test/old', publisher: 'P' }, { url: 'https://x.test/blocked', publisher: 'P' }];
  const oldKey = await keyFor('https://x.test/old');
  const kv = fakeKv([[oldKey, { reason: 'ok', words: 500, v: 999 }]]);
  kv.get = async key => (key === oldKey ? { reason: 'ok', content: '<p>Stored article.</p><p>Second paragraph.</p>' } : null);
  const routes = { 'https://x.test/new': page(200, {}, article), 'https://x.test/blocked': page(403, {}, 'blocked') };
  const out = await withFetch(routes, () => run({ items, feeds: {}, textFor: items.map(i => i.url) }, kv));
  assert.match(out.texts['https://x.test/new'], /A proper sentence of the article/);
  assert.equal(out.texts['https://x.test/old'], 'Stored article. Second paragraph.');
  assert.equal(out.texts['https://x.test/blocked'], undefined);
});

test('/api/read returns what the build stored, and pending otherwise; only an article may be kept', async () => {
  const url = 'https://x.test/a', blocked = 'https://x.test/blocked';
  const ask = async (env, u = url) => {
    const res = await worker.fetch(new Request('https://site.test/api/read?url=' + encodeURIComponent(u)), env);
    return [res.status, await res.json(), res.headers.get('cache-control')];
  };
  const [k, kb] = [await keyFor(url), await keyFor(blocked)];
  const kv = {
    [k]: { value: JSON.stringify({ url, reason: 'ok', content: '<p>x</p>' }), metadata: { reason: 'ok', words: 1, v: 1 } },
    [kb]: { value: JSON.stringify({ url: blocked, reason: 'challenge' }), metadata: { reason: 'challenge', words: 0, v: 1 } },
  };
  const env = { ARTICLES: { getWithMetadata: async wanted => kv[wanted] || { value: null, metadata: null } } };
  let [status, r, cache] = await ask(env);
  assert.equal(status, 200); assert.equal(r.content, '<p>x</p>'); assert.equal(cache, 'private, max-age=86400');
  [, r, cache] = await ask(env, blocked);
  assert.equal(r.reason, 'challenge'); assert.equal(cache, 'no-store');  // may be an article after the next build
  [, r, cache] = await ask(env, 'https://elsewhere.test/not-stored');
  assert.equal(r.reason, 'pending'); assert.equal(r.content, undefined); assert.equal(cache, 'no-store');
  [, r, cache] = await ask({});  // no binding
  assert.equal(r.reason, 'pending'); assert.equal(cache, 'no-store');
  kv[k].metadata = null;  // an entry without metadata isn't trusted to be an article
  [, r, cache] = await ask(env);
  assert.equal(r.content, '<p>x</p>'); assert.equal(cache, 'no-store');
});

test('/api/link fetches only links the stored article holds, and passes the page back as inert text', async () => {
  const story = 'https://x.test/a', linked = 'https://y.test/post?a=1&b=2';
  const content = clean(`<p>See <a href="${linked}">this</a>.</p>`, story);  // written as the build writes it
  const kv = { [await keyFor(story)]: JSON.stringify({ url: story, reason: 'ok', content }) };
  const env = { ARTICLES: { get: async k => kv[k] ?? null } };
  const fetched = [];
  const realFetch = globalThis.fetch;
  globalThis.fetch = async (u, init) => {
    fetched.push([u, init.headers['User-Agent']]);
    if (u.includes('pdf')) return new Response('%PDF', { headers: { 'Content-Type': 'application/pdf' } });
    const res = new Response('<h1>Hi</h1>', { headers: { 'Content-Type': 'text/html; charset=ISO-8859-1', ...(u.includes('own') && { 'Cross-Origin-Resource-Policy': 'same-origin' }) } });
    Object.defineProperty(res, 'url', { value: 'https://y.test/final' });
    return res;
  };
  const ask = (url, from = story) => worker.fetch(new Request(`https://site.test/api/link?from=${encodeURIComponent(from)}&url=${encodeURIComponent(url)}`), env);
  try {
    const res = await ask(linked);
    assert.equal(res.status, 200);
    assert.equal(await res.text(), '<h1>Hi</h1>');
    assert.equal(res.headers.get('Content-Type'), 'text/plain; charset=ISO-8859-1');  // never a page of this site
    assert.equal(res.headers.get('X-Content-Type-Options'), 'nosniff');
    assert.match(res.headers.get('Content-Security-Policy'), /^sandbox/);
    assert.equal(res.headers.get('X-Url'), 'https://y.test/final');
    assert.equal(res.headers.get('X-No-Embed'), null);
    assert.deepEqual(fetched, [[linked, UA]]);
    // Not in the article, a prefix of one that is, from a story not stored, or not http(s): nothing is fetched.
    for (const [url, from] of [['https://evil.test/', story], ['https://y.test/post', story], [linked, 'https://x.test/other'], ['file:///etc/passwd', story]]) {
      const r = await ask(url, from);
      assert.equal(r.status, 404, url);
      assert.equal((await r.json()).reason, 'unknown');
    }
    assert.equal(fetched.length, 1);
    kv[await keyFor(story)] = JSON.stringify({ url: story, reason: 'ok', content: '<a href="https://y.test/doc.pdf">pdf</a>' });
    const pdf = await ask('https://y.test/doc.pdf');
    assert.equal(pdf.status, 502); assert.equal((await pdf.json()).reason, 'not_html');
    // A site that keeps its files to itself: the page says whose pictures to leave out.
    kv[await keyFor(story)] = JSON.stringify({ url: story, reason: 'ok', content: '<a href="https://y.test/own">own</a>' });
    assert.equal((await ask('https://y.test/own')).headers.get('X-No-Embed'), 'https://y.test');
  } finally { globalThis.fetch = realFetch; }
});

test('a linked page without Content-Length is held to the size cap as it streams', async () => {
  const chunks = n => new ReadableStream({ start(c) { for (let k = 0; k < n; k++) c.enqueue(new Uint8Array(1000)); c.close(); } });
  assert.equal((await new Response(capped(chunks(3), 3000)).arrayBuffer()).byteLength, 3000, 'up to the cap: whole');
  await assert.rejects(new Response(capped(chunks(4), 3000)).arrayBuffer(), /too large/);
});

test('linkShare tells prose from a list of links', () => {
  assert.equal(linkShare('<ul><li><a href="/a">Another story</a></li></ul>'), 1);
  assert.ok(linkShare(`<p>${words(100)}<a href="/a">a link</a></p>`) < 0.1);
});

test('extract keeps the story when a related-posts list outscores it', () => {
  const related = n => `<ul>${Array.from({ length: n }, (_, k) => `<li><a href="/p${k}"><p>Related story number ${k}, with a description long enough, to score well, and commas, for Readability.</p><span>Read now</span></a></li>`).join('')}</ul>`;
  const story = '<div><p>The real story begins here, in a plain paragraph of prose.</p>' + `<p>${'A sentence of the actual article, with some commas, like this. '.repeat(40)}</p>`.repeat(4) + '</div>';
  const a = extract(`<html><head><title>T</title></head><body>${related(40)}${story}${related(40)}</body></html>`);
  assert.match(a.textContent, /The real story begins here/);
  assert.doesNotMatch(a.textContent, /Read now/);
});

test('extract joins a short article split into same-class blocks around an ad, and leaves alike blocks it already has', () => {
  const para = k => `<p>Paragraph ${k} of the article, with some commas, a clause or two, and enough words to read as prose.</p>`;
  // The outer wrappers differ, as on the page this comes from: Readability already joins siblings that share a class.
  const block = (from, n, wrap = 'my') => `<div class="${wrap}"><div class="col"><div class="post-content">${Array.from({ length: n }, (_, k) => para(from + k)).join('')}</div></div></div>`;
  const ad = '<div class="ad-wrapper"><div class="ad"></div></div>';
  const page = body => `<html><head><title>T</title></head><body><main><article>${body}</article></main></body></html>`;
  const a = extract(page(block(1, 7) + ad + block(8, 4, 'mt')));
  for (const k of [1, 7, 8, 11]) assert.match(a.textContent, new RegExp(`Paragraph ${k} of`));
  assert.ok(a.textContent.indexOf('Paragraph 7 of') < a.textContent.indexOf('Paragraph 8 of'), 'in page order');
  const whole = extract(page(block(1, 6) + ad + block(7, 6) + ad + block(13, 6, 'mt')));
  assert.equal(whole.textContent.match(/Paragraph \d+ of/g).length, 18, 'nothing repeated when all blocks were already kept');
});

test('extract leaves alone a short post with a few links, and gives up on a page of only links', () => {
  const post = `<article><p>${'A short post, but a real one, with a sentence or two. '.repeat(14)}<a href="/x">one link</a></p></article>`;
  assert.match(extract(`<html><head><title>T</title></head><body>${post}</body></html>`).textContent, /one link/);
  const only = `<div>${Array.from({ length: 30 }, (_, k) => `<p><a href="/p${k}">A link to another story, number ${k}, in a long list of them.</a></p>`).join('')}</div>`;
  assert.equal(extract(`<html><head><title>T</title></head><body>${only}</body></html>`), null);
});

test('tidy keeps a lead picture wrapped in a paragraph or a link, but not the byline before it', () => {
  const prose = 'Attackers are exploiting the flaw to bypass multi-factor authentication on exposed appliances, the vendor said.';
  for (const lead of ['<p><img src="https://x.test/lead.jpg" alt="Lead"></p>', '<p><a href="https://x.test/big.jpg"><img src="https://x.test/lead.jpg" alt="Lead"></a></p>']) {
    const { content: out } = tidy({ content: `<div><p>By Ada Lovelace</p>${lead}<p>${prose}</p><p>${prose}</p></div>`, title: 'T', byline: 'Ada Lovelace' }, 'https://x.test/a');
    assert.match(out, /lead\.jpg/);
    assert.doesNotMatch(out, /Ada Lovelace/);
  }
  const avatar = '<p><a href="/ada"><img src="https://x.test/ada.png" width="32" height="32" alt="Ada"></a></p>';
  assert.doesNotMatch(tidy({ content: `<div>${avatar}<p>${prose}</p><p>${prose}</p></div>`, title: 'T' }, 'https://x.test/a').content, /ada\.png/);
});


test('pages get a fresh CSP nonce for Cloudflare\'s injected script; files and the reader are untouched', async () => {
  const CSP = "default-src 'self'; script-src 'self' 'sha256-abc='; object-src 'none'";
  const ASSETS = { fetch: async req => new URL(req.url).pathname.endsWith('.json')
    ? new Response('{}', { headers: { 'Content-Type': 'application/json', 'Content-Security-Policy': CSP } })
    : new Response('<p>page</p>', { status: 200, headers: { 'Content-Type': 'text/html; charset=utf-8', 'Content-Security-Policy': CSP } }) };
  const get = path => worker.fetch(new Request('https://site.test' + path), { ASSETS });
  const [a, b] = [await get('/'), await get('/')];
  const nonceOf = res => res.headers.get('Content-Security-Policy').match(/script-src 'nonce-([^']+)' 'self' 'sha256-abc='/)?.[1];
  assert.ok(nonceOf(a) && nonceOf(b) && nonceOf(a) !== nonceOf(b));  // the hashes stay, and each response gets its own
  assert.equal(await a.text(), '<p>page</p>');
  assert.equal((await get('/data.json')).headers.get('Content-Security-Policy'), CSP);
  assert.equal((await (await get('/api/read?url=x')).json()).reason, 'pending');
});

test('a script that isn\'t the version asked for is sent no-store, so a deploy in progress never gets it kept a year', async () => {
  const body = 'console.log(1)', v = createHash('sha256').update(body).digest('hex').slice(0, 10);
  let asked;
  const ASSETS = { fetch: async req => { asked = req; return new Response(body, { headers: { ETag: '"s1"', 'Cache-Control': 'public, max-age=31536000, immutable' } }); } };
  const get = q => worker.fetch(new Request(`https://site.test/app.js${q}`, { headers: { 'If-None-Match': '"s1"' } }), { ASSETS });
  const right = await get(`?v=${v}`);
  assert.equal(right.headers.get('Cache-Control'), 'public, max-age=31536000, immutable');
  assert.equal(await right.text(), body);
  assert.equal(asked.headers.get('If-None-Match'), null, 'asked for whole, to hash');
  const wrong = await get('?v=0123456789');
  assert.equal(wrong.headers.get('Cache-Control'), 'no-store', 'another version: used once, not kept');
  assert.equal(await wrong.text(), body, 'but still the script, so the page runs');
  assert.equal((await get('')).headers.get('Cache-Control'), 'public, max-age=31536000, immutable', 'without ?v=, as it is');
  const missing = await script(new Request('https://site.test/gone.js?v=1'), { ASSETS: { fetch: async () => new Response('', { status: 404 }) } });
  assert.equal(missing.status, 404);
});

test('the Worker parses data.json again only when its ETag changes', async () => {
  let etag = '"v1"', parses = 0, honors304 = true;
  class Counted extends Response { json() { parses++; return super.json(); } }
  const env = { ASSETS: { fetch: async req => (honors304 && req.headers.get('If-None-Match') === etag ? new Response(null, { status: 304, headers: { ETag: etag } })
    : new Counted(JSON.stringify({ items: [], v: etag }), { headers: { ETag: etag, 'Content-Type': 'application/json' } })) } };
  const url = new URL('https://site.test/read/x');
  assert.equal((await siteData(env, url)).v, '"v1"');
  assert.equal((await siteData(env, url)).v, '"v1"');
  assert.equal(parses, 1, 'a 304 reuses the parsed copy');
  honors304 = false;
  assert.equal((await siteData(env, url)).v, '"v1"');
  assert.equal(parses, 1, 'so does a 200 with the same ETag');
  etag = '"v2"';
  assert.equal((await siteData(env, url)).v, '"v2"');
  assert.equal(parses, 2, 'a new build is parsed once');
  assert.equal(await siteData({ ASSETS: { fetch: async () => new Response('', { status: 500 }) } }, url), null);
});

test('a story, edition or CVE address the site doesn\'t have is named as gone, with noindex, and stays a 200', async () => {
  const real = globalThis.HTMLRewriter;
  // Node has no HTMLRewriter: this one runs the title and head handlers on stand-ins, and writes the title and what's appended.
  globalThis.HTMLRewriter = class {
    handlers = [];
    on(sel, h) { this.handlers.push([sel, h]); return this; }
    transform(res) {
      let title = '', added = '';
      for (const [sel, h] of this.handlers) {
        if (sel === 'title') h.element({ setInnerContent: t => { title = t; } });
        if (sel === 'head') h.element({ append: html => { added += html; } });
      }
      return new Response(`${title}|${added}`, res);
    }
  };
  const data = { items: [{ title: 'A story here', url: 'https://x.test/a', summary: 'S' }], cves: { 'CVE-2026-1234': {} }, editions: [{ week: '2026-11-30', headline: 'H', lead: 'L' }] };
  const ASSETS = { fetch: async req => (new URL(req.url).pathname.endsWith('.json') ? Response.json(data)
    : new Response('<p>page</p>', { headers: { 'Content-Type': 'text/html; charset=utf-8' } })) };
  const get = async path => { const res = await worker.fetch(new Request('https://site.test' + path), { ASSETS }); assert.equal(res.status, 200, path); return res.text(); };
  const noindex = '<meta name="robots" content="noindex">';
  try {
    for (const path of ['/read/no-such-story', '/read/%E0%A4%A']) assert.equal(await get(path), `Story no longer on Upshot · Upshot|${noindex}`, path);
    for (const path of ['/week/2025-01-06', '/week/nope']) assert.equal(await get(path), `Edition not found · Upshot|${noindex}`, path);
    assert.equal(await get('/cve/not-a-cve'), `CVE not found · Upshot|${noindex}`);
    // A well-formed ID no story names still opens (the page shows NVD's record), so it's named for the CVE and indexed.
    assert.equal(await get('/cve/CVE-2099-0001'), 'CVE-2099-0001 · Upshot|');
    assert.equal(await get('/read/a-story-here'), 'A story here · Upshot|');
    assert.equal(await get('/cve/CVE-2026-1234'), 'CVE-2026-1234 · Upshot|');
    assert.equal(await get('/week/2026-11-30'), 'H · The Weekly Upshot · Upshot|');
  } finally { globalThis.HTMLRewriter = real; }
});

test('a page\'s og:image gets a version from og.png\'s ETag, asked for once per ASSETS', async () => {
  assert.equal(ogVersioned('https://upshot.me/og.png', '"abc"'), `https://upshot.me/og.png?v=${ogVersioned('x/og.png', '"abc"').split('?v=')[1]}`);
  assert.notEqual(ogVersioned('https://upshot.me/og.png', '"abc"'), ogVersioned('https://upshot.me/og.png', '"abd"'));
  assert.equal(ogVersioned('https://upshot.me/og.png', null), 'https://upshot.me/og.png', 'no ETag (no og.png yet): left plain');
  assert.equal(ogVersioned('https://x.test/weeks/lead.jpg', '"abc"'), 'https://x.test/weeks/lead.jpg', 'an edition\'s own image is left alone');
  // HTMLRewriter is the Workers runtime's; this stand-in runs the handler on each og:image tag.
  const real = globalThis.HTMLRewriter;
  globalThis.HTMLRewriter = class {
    on(selector, handler) { assert.equal(selector, 'meta[property="og:image"]'); this.handler = handler; return this; }
    async transform(res) {
      const html = (await res.text()).replace(/(<meta property="og:image" content=")([^"]*)/g, (_, open, content) => {
        let out = content;
        this.handler.element({ getAttribute: () => content, setAttribute: (_, v) => { out = v; } });
        return open + out;
      });
      return new Response(html, res);
    }
  };
  try {
    const heads = [];
    const ASSETS = { fetch: async req => {
      const path = new URL(req.url).pathname;
      if (path === '/og.png') { heads.push(req.method); return new Response(null, { headers: { ETag: '"0123abcd"' } }); }
      return path === '/data.json' ? Response.json({})
        : new Response('<meta property="og:image" content="https://upshot.me/og.png">', { headers: { 'Content-Type': 'text/html' } });
    } };
    const env = { ASSETS };
    const page = await (await worker.fetch(new Request('https://site.test/'), env)).text();
    assert.equal(page, `<meta property="og:image" content="${ogVersioned('https://upshot.me/og.png', '"0123abcd"')}">`);
    assert.match(page, /og\.png\?v=\w+"/);
    await worker.fetch(new Request('https://site.test/settings'), env);
    assert.deepEqual(await (await worker.fetch(new Request('https://site.test/data.json'), env)).json(), {}, 'a file is untouched');
    assert.deepEqual(heads, ['HEAD'], 'one HEAD for og.png, then the ETag is kept');
  } finally {
    globalThis.HTMLRewriter = real;
  }
});

test('a page is always sent whole, without an ETag, so a revalidation never pairs a new nonce with an old page', async () => {
  const seen = [];
  const ASSETS = { fetch: async req => {
    const r = new Request(req);
    if (new URL(r.url).pathname === '/og.png') return new Response(null, { status: 404 });  // no og.png: the page is left as is
    seen.push(r.headers.get('If-None-Match'));
    return r.headers.get('If-None-Match') === '"idx"' ? new Response(null, { status: 304, headers: { ETag: '"idx"', 'Content-Type': 'text/html', 'Content-Security-Policy': "script-src 'self'" } })
      : new Response('<p>page</p>', { headers: { ETag: '"idx"', 'Content-Type': 'text/html', 'Content-Security-Policy': "script-src 'self'" } });
  } };
  const res = await worker.fetch(new Request('https://site.test/', { headers: { 'If-None-Match': '"idx"', 'If-Modified-Since': 'Sat, 12 Dec 2026 00:00:00 GMT' } }), { ASSETS });
  assert.equal(res.status, 200);
  assert.equal(await res.text(), '<p>page</p>');
  assert.equal(res.headers.get('ETag'), null);
  assert.match(res.headers.get('Content-Security-Policy'), /script-src 'nonce-[^']+' 'self'/);
  assert.deepEqual(seen, [null], 'the asset is asked for unconditionally');
});

test('the cron dispatches the Build workflow on main, skips without a token, and throws on a refusal', async () => {
  const real = globalThis.fetch, calls = [];
  let status = 204;
  globalThis.fetch = async (url, init) => { calls.push({ url, init }); return new Response(status === 204 ? null : 'nope', { status }); };
  try {
    await worker.scheduled({}, {});
    assert.equal(calls.length, 0);
    const env = { GITHUB_DISPATCH_TOKEN: 't0k', BUILD_REPO: 'me/upshot' };
    await worker.scheduled({}, env);
    assert.equal(calls[0].url, 'https://api.github.com/repos/me/upshot/actions/workflows/build.yml/dispatches');
    assert.equal(calls[0].init.headers.Authorization, 'Bearer t0k');
    assert.ok(calls[0].init.headers['User-Agent']);
    assert.deepEqual(JSON.parse(calls[0].init.body), { ref: 'main' });
    status = 401;
    await assert.rejects(dispatchBuild(env), /401/);
  } finally { globalThis.fetch = real; }
});

test('the licensed fonts come from R2, only as .woff2, and only to the site and its reader frame', async () => {
  const asked = [];
  const env = { FONTS: { get: async key => (asked.push(key), key === 'Domaine-TextRegular.woff2' ? { body: 'FONT', httpEtag: '"e1"' } : null) } };
  const get = path => worker.fetch(new Request('https://site.test' + path), env);
  const res = await get('/fonts/licensed/Domaine-TextRegular');
  assert.equal(res.status, 200);
  assert.equal(await res.text(), 'FONT');
  assert.equal(res.headers.get('content-type'), 'font/woff2');
  assert.equal(res.headers.get('etag'), '"e1"');
  assert.equal(res.headers.get('access-control-allow-origin'), 'null');  // the sandboxed frame, not every site
  assert.equal(res.headers.get('cache-control'), 'public, max-age=31536000, immutable');
  assert.equal((await get('/fonts/licensed/Missing')).status, 404);
  assert.deepEqual(asked, ['Domaine-TextRegular.woff2', 'Missing.woff2']);  // nothing but .woff2 can be read from the bucket
  // Only to style text: a font opened as a page (the address bar, a link) is refused; the page's own requests aren't.
  const as = dest => worker.fetch(new Request('https://site.test/fonts/licensed/Domaine-TextRegular', { headers: { 'Sec-Fetch-Dest': dest } }), env);
  assert.equal((await as('document')).status, 403);
  assert.equal((await as('iframe')).status, 403);
  assert.equal((await as('font')).status, 200);  // @font-face and the preload
  assert.equal((await as('empty')).status, 200);  // the fetch that inlines fonts into the reader frame
  const unbound = await worker.fetch(new Request('https://site.test/fonts/licensed/Domaine-TextRegular'), {});
  assert.equal(unbound.status, 404);  // a fork without the bucket: the reader falls back to the system serif
});

test('the Worker finds a reader link\'s story by the same slugs as app.js', () => {
  // app.js isn't a module: its slug code is read from the source and run as written.
  const src = readFileSync(new URL('../site/app.js', import.meta.url), 'utf8');
  const grab = re => src.match(re)[0] + '\n';
  const appSlugs = new Function('items', 'slug', grab(/^const slugBase = [\s\S]*?;$(?=\nconst shortHash)/m) + grab(/^const shortHash = .*;$/m)
    + 'let slugs;\n' + grab(/^function indexSlugs\(\) \{[\s\S]*?\n\}/m) + grab(/^const storyBySlug = [\s\S]*?;$/m)
    + 'indexSlugs(); return [slugs, storyBySlug(slug)];');
  const twins = [{ title: 'Same words here', url: 'https://b.test/news/2', published: '2026-11-19T10:00:00+00:00' },
                 { title: 'Same words here', url: 'https://a.test/first-post', published: '2026-11-18T10:00:00+00:00' }];
  const site = JSON.parse(readFileSync(new URL('../site/data.json', import.meta.url), 'utf8')).items;
  for (const items of [site, twins]) {
    const [slugs] = appSlugs(items);
    assert.equal(slugs.size, items.length);
    for (const [slug, url] of slugs) {
      assert.equal(storyFor(items, slug)?.url, url, slug);
      assert.equal(appSlugs(items, slug)[1]?.url, url, slug);
    }
  }
  // A link shared before the clash, by the words alone, still finds the earlier story, which had them then.
  assert.equal(storyFor(twins, 'same-words-here').url, 'https://a.test/first-post');
  assert.equal(appSlugs(twins, 'same-words-here')[1].url, 'https://a.test/first-post');
  // And one shared during it, with a hash, still finds its story once the other has left.
  const [hashed] = [...appSlugs(twins)[0]].find(([, u]) => u === 'https://b.test/news/2');
  assert.equal(storyFor(twins.slice(0, 1), hashed)?.url, 'https://b.test/news/2');
  assert.equal(storyFor(site, 'no-such-story'), undefined);
});

test('a CVE page link unfurls as the CVE, its name and its scores', () => {
  assert.deepEqual(cveText('CVE-2026-1234', { name: 'Widget Use-After-Free', cvss: { score: 9.8, severity: 'Critical' }, kev: { added: '2026-01-03' }, epss: { score: 0.4321 } }),
    { title: 'CVE-2026-1234: Widget Use-After-Free', description: 'CVSS 9.8 Critical · On CISA’s KEV list · EPSS 43%' });
  assert.deepEqual(cveText('CVE-2026-1', { epss: { score: 0.004 } }), { title: 'CVE-2026-1', description: 'EPSS 0.4%' });
  assert.equal(cveText('CVE-2026-1', {}).description, 'A vulnerability in the week’s tech news');
});

// An edition's shared link (/week/<monday>) names it: its headline, and its first upshot bullet as the description.
test('an edition is named by its headline and first bullet', () => {
  assert.deepEqual(weekText({ headline: 'Drupal core flaws under active exploitation', lead: 'Update Drupal now.' }),
    { title: 'Drupal core flaws under active exploitation \u00b7 The Weekly Upshot', description: 'Update Drupal now.' });
});

test('text wanted only for scoring is never stored', () => {
  // With credentials set, anything but store: false would list the KV namespace and report the failure.
  const out = execFileSync('node', [new URL('../extract.mjs', import.meta.url).pathname], {
    input: JSON.stringify({ items: [], store: false }),
    env: { PATH: process.env.PATH, CF_API_TOKEN: 'x', CF_ACCOUNT_ID: 'x', CF_KV_NAMESPACE_ID: 'x' },
  });
  assert.deepEqual(JSON.parse(out), { words: {}, texts: {} });
});
