import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readdirSync, readFileSync } from 'node:fs';

const read = p => readFileSync(new URL(`../${p}`, import.meta.url));

// Browsers keep app.js for a year (site/_headers), so the page must ask for it by a URL that changes with its contents.
// Edit app.js and this fails until index.html carries the new version.
test('index.html loads app.js by the hash of its contents', () => {
  const v = createHash('sha256').update(read('site/app.js')).digest('hex').slice(0, 10);
  const html = read('site/index.html').toString();
  assert.ok(html.includes(`<script src="/app.js?v=${v}"></script>`), `site/index.html must load /app.js?v=${v}`);
  assert.equal(html.match(/<script[^>]*\ssrc="[^"]*app\.js/g).length, 1, 'app.js is loaded in one place');
});

// stack.js (Exposure's matching, shared with the Worker) is cached the same way, and loads before app.js, which uses it.
test('index.html loads stack.js by the hash of its contents, before app.js', () => {
  const v = createHash('sha256').update(read('site/stack.js')).digest('hex').slice(0, 10);
  const html = read('site/index.html').toString();
  assert.ok(html.includes(`<script src="/stack.js?v=${v}"></script>`), `site/index.html must load /stack.js?v=${v}`);
  assert.ok(html.indexOf('/stack.js?v=') < html.indexOf('/app.js?v='), 'stack.js loads first');
});

// edition.js (the Weekly Upshot's body, shared with audio.mjs) likewise, before app.js, which draws editions with it.
test('index.html loads edition.js by the hash of its contents, before app.js', () => {
  const v = createHash('sha256').update(read('site/edition.js')).digest('hex').slice(0, 10);
  const html = read('site/index.html').toString();
  assert.ok(html.includes(`<script src="/edition.js?v=${v}"></script>`), `site/index.html must load /edition.js?v=${v}`);
  assert.ok(html.indexOf('/edition.js?v=') < html.indexOf('/app.js?v='), 'edition.js loads first');
});

// A script loaded by its hash is only worth versioning if browsers keep it: each needs its year in site/_headers, or every
// visit revalidates a script that blocks the page.
test('every script index.html loads by hash is kept a year', () => {
  const headers = read('site/_headers').toString();
  const names = [...read('site/index.html').toString().matchAll(/<script src="\/([\w.-]+)\?v=/g)].map(m => m[1]);
  assert.ok(names.length >= 3);
  for (const n of names) assert.ok(headers.includes(`\n/${n}\n  Cache-Control: public, max-age=31536000, immutable\n`), `site/_headers must keep /${n} a year`);
});

// Readability, loaded by app.js on the first link opened from an article, likewise, and kept a year.
test('app.js loads readability.js by the hash of its contents, and it is kept a year', () => {
  const v = createHash('sha256').update(read('site/readability.js')).digest('hex').slice(0, 10);
  const app = read('site/app.js').toString();
  assert.ok(app.includes(`src: '/readability.js?v=${v}'`), `site/app.js must load /readability.js?v=${v}`);
  assert.equal(app.match(/readability\.js/g).length, 1, 'readability.js is loaded in one place');
  assert.ok(read('site/_headers').toString().includes('\n/readability.js\n  Cache-Control: public, max-age=31536000, immutable\n'), 'site/_headers must keep /readability.js a year');
});

// The sync server turns down a whole request over one URL it won't take, and the page then drops that batch, so the page
// must hold back exactly what the server refuses.
test('the page sends sync only URLs the server accepts', () => {
  const server = read('sync/account.js').toString().match(/MAX_URL = (\d+)/)[1];
  const page = read('site/app.js').toString().match(/const sendable = .*u\.length <= (\d+)/)[1];
  assert.equal(page, server, 'site/app.js sendable and sync/account.js MAX_URL must agree');
});

// The same for every other limit the page enforces on what it syncs. A 400 clears everything pending on that device
// (app.js, syncNow), not just the part over the limit, as #392 found with mutes. The sync Worker deploys on its own and
// can't import the page's code, so each limit is written twice and this keeps them in step.
test('the page holds what it syncs to the server\'s limits', async () => {
  const server = read('sync/account.js').toString(), page = read('site/app.js').toString(), stack = read('site/stack.js').toString();
  const num = (src, re, what) => { const m = src.match(re); assert.ok(m, `can't find ${what}`); return Number(m[1]); };
  const limit = name => num(server, new RegExp(`\\b${name} = (\\d+)`), `sync/account.js ${name}`);
  assert.equal(num(stack, /\bMAX = (\d+)/, 'Stack.MAX'), limit('MAX_STACK'), 'Stack.MAX and MAX_STACK must agree');
  assert.equal(num(stack, /\bMAX_TERM = (\d+)/, 'Stack.MAX_TERM'), limit('MAX_TERM'), 'Stack.MAX_TERM and MAX_TERM must agree');
  assert.equal(num(page, /const MAX_MUTES = (\d+)/, 'app.js MAX_MUTES'), limit('MAX_MUTES'), 'the two MAX_MUTES must agree');
  assert.equal(num(page, /JSON\.stringify\(c\)\.length > (\d+) && c\.u\.length/, 'the card trim'), limit('MAX_CARD'), "a Read later card's trim and MAX_CARD must agree");
  assert.ok(num(page, /SYNC_BATCH = (\d+)/, 'SYNC_BATCH') <= limit('MAX_BATCH'), 'SYNC_BATCH must fit MAX_BATCH');
  assert.ok(num(page, /SYNC_BYTES = ([\d.e]+)/, 'SYNC_BYTES') < 128 * 1024 && /MAX_BODY = 128 \* 1024/.test(server), 'SYNC_BYTES must stay under MAX_BODY');
  // Joining sends every preference at once, and Exposure can hold every signal.
  const prefs = page.slice(page.indexOf('const PREFS = {'), page.indexOf('\n};', page.indexOf('const PREFS = {'))).match(/^ {2}\w+: \{/gm);
  assert.ok(prefs.length <= limit('MAX_PREFS'), `${prefs.length} preferences must fit MAX_PREFS`);
  await import('../site/stack.js');
  const signals = Object.keys(globalThis.Stack.SIGNALS).length;
  assert.ok(signals <= limit('MAX_SIGNALS'), `${signals} Exposure signals must fit MAX_SIGNALS`);
});

// The page loads Readability from site/ for pages opened from links (app.js, openLink); it must be the version the build
// extracts with. After Renovate bumps @mozilla/readability, copy node_modules/@mozilla/readability/Readability.js over it,
// then app.js's ?v= (the test above names the value).
test('site/readability.js is the installed Readability', () => {
  assert.ok(read('site/readability.js').equals(read('node_modules/@mozilla/readability/Readability.js')),
    'copy node_modules/@mozilla/readability/Readability.js to site/readability.js');
});

// The Worker checks every script's ?v= (worker.js, script), so it runs for .js; every other type of file in site/ is a free
// static asset, which wrangler.jsonc must exclude by name, since "/*" covers what it doesn't.
test('the Worker runs for scripts, and every other type of file in site/ is excluded from it', () => {
  const rules = JSON.parse(read('wrangler.jsonc').toString().match(/"run_worker_first": (\[.*\])/)[1]);
  const types = new Set();
  const walk = dir => { for (const e of readdirSync(new URL(`../${dir}`, import.meta.url), { withFileTypes: true })) {
    if (e.isDirectory()) walk(`${dir}/${e.name}`); else if (/^[^._][^/]*\.(\w+)$/.test(e.name)) types.add(e.name.split('.').pop()); } };
  walk('site');
  assert.ok(types.has('js') && rules.includes('/*'));
  for (const t of types) assert.equal(rules.includes(`!/*.${t}`), t !== 'js', `wrangler.jsonc run_worker_first: ${t === 'js' ? 'scripts must reach the Worker' : `add "!/*.${t}"`}`);
});
