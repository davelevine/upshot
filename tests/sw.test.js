// The service worker's cache bounds (site/sw.js): the oldest past the limit go, never a story in Read later, nor data.json.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const sandbox = { self: { addEventListener() {} }, URL, location: { origin: 'https://upshot.me' } };
vm.runInNewContext(readFileSync(new URL('../site/sw.js', import.meta.url), 'utf8'), sandbox);
const { evictable, storyOf, isData, networkFirst, cacheFirst, MAX_ARTICLES, MAX_DATA } = vm.runInNewContext('({ evictable, storyOf, isData, networkFirst, cacheFirst, MAX_ARTICLES, MAX_DATA })', sandbox);

const key = n => `https://upshot.me/api/read?url=${encodeURIComponent(`https://example.com/${n}`)}`;
const keys = n => Array.from({ length: n }, (_, i) => key(i));
const savedOf = (...ns) => { const s = new Set(ns.map(n => `https://example.com/${n}`)); return k => s.has(storyOf(k)); };

test('nothing goes up to the limit', () => {
  assert.deepEqual(evictable(keys(MAX_ARTICLES), savedOf(), MAX_ARTICLES), []);
});

test('the oldest go past the limit', () => {
  assert.deepEqual(evictable(keys(5), savedOf(), 3), [key(0), key(1)]);
});

test('a saved story is never evicted, and the next oldest goes in its place', () => {
  assert.deepEqual(evictable(keys(5), savedOf(0), 3), [key(1), key(2)]);
});

test('saves alone can exceed the limit', () => {
  assert.deepEqual(evictable(keys(5), savedOf(0, 1, 2, 3, 4), 3), []);
});

test('data files are capped, but data.json stays however old', () => {
  const data = ['https://upshot.me/data.json', ...Array.from({ length: MAX_DATA + 1 }, (_, i) => `https://upshot.me/cves/CVE-2026-${i}.json`)];
  assert.deepEqual(evictable(data, isData, MAX_DATA), [data[1], data[2]]);
});

test('a cache that can\'t take a fresh answer (full) still gives it, never the stale copy as if offline', async () => {
  const stale = new Response('old', { headers: { 'Content-Type': 'application/json' } });
  const full = { match: async () => stale.clone(), put: async () => { throw new DOMException('full', 'QuotaExceededError'); }, keys: async () => [], delete: async () => {} };
  Object.assign(sandbox, { caches: { open: async () => full }, Response, Headers, fetch: async () => { const r = new Response('new'); Object.defineProperty(r, 'type', { value: 'basic' }); return r; } });
  const res = await networkFirst(new Request('https://upshot.me/data.json'), 'upshot-data-1', MAX_DATA);
  assert.equal(await res.text(), 'new');
  assert.equal(res.headers.get('X-From-Cache'), null);
  assert.equal(await (await cacheFirst(new Request('https://upshot.me/app.js?v=1'))).text(), 'old', 'a hit is a hit');
  full.match = async () => undefined;
  assert.equal(await (await cacheFirst(new Request('https://upshot.me/app.js?v=2'))).text(), 'new', 'loaded, though not kept');
  let kept = 0;
  full.put = async () => { kept++; };
  sandbox.fetch = async () => new Response('other version', { headers: { 'Cache-Control': 'no-store' } });
  assert.equal(await (await cacheFirst(new Request('https://upshot.me/app.js?v=3'))).text(), 'other version');
  assert.equal(kept, 0, 'a script sent no-store (worker.js, script) is used, never kept');
  sandbox.fetch = async () => { throw new TypeError('offline'); };
  full.match = async () => stale.clone();
  const off = await networkFirst(new Request('https://upshot.me/data.json'), 'upshot-data-1', MAX_DATA);
  assert.equal(off.headers.get('X-From-Cache'), '1', 'offline: the cached copy, marked');
});
