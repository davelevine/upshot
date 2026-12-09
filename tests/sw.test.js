// The service worker's article bound (site/sw.js): the oldest past the limit go, never one in Read later.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const sandbox = { self: { addEventListener() {} }, URL, location: { origin: 'https://upshot.me' } };
vm.runInNewContext(readFileSync(new URL('../site/sw.js', import.meta.url), 'utf8'), sandbox);
const { evictable, MAX_ARTICLES } = vm.runInNewContext('({ evictable, MAX_ARTICLES })', sandbox);

const key = n => `https://upshot.me/api/read?url=${encodeURIComponent(`https://example.com/${n}`)}`;
const keys = n => Array.from({ length: n }, (_, i) => key(i));

test('nothing goes up to the limit', () => {
  assert.deepEqual(evictable(keys(MAX_ARTICLES), new Set()), []);
});

test('the oldest go past the limit', () => {
  assert.deepEqual(evictable(keys(5), new Set(), 3), [key(0), key(1)]);
});

test('a saved story is never evicted, and the next oldest goes in its place', () => {
  assert.deepEqual(evictable(keys(5), new Set(['https://example.com/0']), 3), [key(1), key(2)]);
});

test('saves alone can exceed the limit', () => {
  const saved = new Set(Array.from({ length: 5 }, (_, i) => `https://example.com/${i}`));
  assert.deepEqual(evictable(keys(5), saved, 3), []);
});
