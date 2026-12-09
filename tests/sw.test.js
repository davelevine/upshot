// The service worker's cache bounds (site/sw.js): the oldest past the limit go, never a story in Read later, nor data.json.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const sandbox = { self: { addEventListener() {} }, URL, location: { origin: 'https://upshot.me' } };
vm.runInNewContext(readFileSync(new URL('../site/sw.js', import.meta.url), 'utf8'), sandbox);
const { evictable, storyOf, isData, MAX_ARTICLES, MAX_DATA } = vm.runInNewContext('({ evictable, storyOf, isData, MAX_ARTICLES, MAX_DATA })', sandbox);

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
