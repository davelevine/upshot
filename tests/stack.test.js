import { test } from 'node:test';
import assert from 'node:assert/strict';
import worker from '../worker.js';  // imports site/stack.js, which sets globalThis.Stack

const { Stack } = globalThis;
const story = (title, extra = {}) => ({ title, url: `https://x.test/${encodeURIComponent(title)}`, category: 'security', date: '2026-12-01', summary: 'S.', ...extra });
const ix = Stack.aliasIndex({ 'NetScaler ADC': ['Citrix ADC'] });
const fits = (i, cs, st) => Stack.matches(i, cs, { terms: [], not: [], signals: [], ...st }, ix);

test('a term is a whole word or phrase, in either case, with any punctuation around it', () => {
  for (const [text, term, want] of [['fortinet fortios flaw', 'fortios', true], ['(php)', 'php', true], ['phpmailer', 'php', false],
    ['node.js', 'node.js', true], ['c++ and rust', 'c++', true], ['ivanti connect secure', 'connect secure', true], ['x', '', false], ['café', 'caf', false]])
    assert.equal(Stack.hasWord(text, term), want, `${term} in ${text}`);
});

test('a story fits by its headline or its CVEs’ products, never a non-security story', () => {
  const sys = [{ sys: ['Siemens / RUGGEDCOM APE1808 Firmware', 'Palo Alto Networks / PAN-OS'] }];
  assert.ok(fits(story('PAN-OS flaw exploited'), sys, { terms: ['Siemens'] }), 'a product of its CVE');
  assert.ok(fits(story('Siemens patches'), [], { terms: ['siemens'] }), 'its headline');
  assert.ok(!fits(story('Siemens patches', { category: 'ai' }), [], { terms: ['Siemens'] }), 'not security');
  assert.ok(fits(story('Siemens patches', { category: 'ai', exploited: { kind: 'flaw' } }), [], { terms: ['Siemens'] }), 'flagged exploited counts as security');
  assert.ok(fits(story('Citrix ADC hit'), [], { terms: ['NetScaler ADC'] }), 'by an alias');
  assert.ok(fits(story('NetScaler ADC hit'), [], { terms: ['citrix adc'] }), 'and back');
});

test('exclusions drop a story; signals must all hold; with no terms, every security story is a candidate', () => {
  const cs = [{ sys: ['Fortinet / FortiManager'], kev: { added: '2026-11-01', ransomware: true }, cvss: { score: 9.8 }, epss: { score: 0.2 } }];
  const i = story('FortiManager flaw');
  assert.ok(!fits(i, cs, { terms: ['Fortinet'], not: ['FortiManager'] }));
  assert.ok(fits(i, cs, { terms: ['Fortinet'], signals: ['exploited', 'ransomware', 'cvss9', 'epss10'] }));
  assert.ok(!fits(i, cs, { terms: ['Fortinet'], signals: ['exploited', 'poc'] }), 'no exploit code');
  assert.ok(fits(i, cs, { signals: ['exploited'] }), 'signals alone');
  assert.ok(!fits(i, cs, { signals: ['epss50'] }));
  assert.ok(fits(story('Zero-day'), [], { signals: ['exploited'] }) === false && fits(story('Zero-day', { exploited: { kind: 'flaw' } }), [], { signals: ['exploited'] }), 'the story’s own flag');
});

test('why: nothing when the headline says it; else the product, short, and the software it carries for another vendor’s flaw', () => {
  const pan = { name: 'Palo Alto Networks PAN-OS Authentication Bypass', sys: ['Siemens / RUGGEDCOM APE1808 Firmware', 'Palo Alto Networks / PAN-OS'] };
  const h = Stack.hay(story('Firewall flaw exploited'), [pan]);
  assert.deepEqual(Stack.why(h, 'Siemens', ix), { product: 'RUGGEDCOM APE1808', via: 'PAN-OS', full: 'Siemens RUGGEDCOM APE1808' });
  assert.deepEqual(Stack.why(h, 'Palo Alto Networks', ix), { product: 'PAN-OS', via: '', full: 'Palo Alto Networks PAN-OS' }, 'the CVE’s own vendor');
  assert.equal(Stack.why(Stack.hay(story('PAN-OS flaw exploited'), [pan]), 'PAN-OS', ix), null, 'in the headline');
  const chrome = Stack.hay(story('Browser zero-day patched'), [{ name: 'Google Chromium V8 Type Confusion', sys: ['Google / Chromium'] }]);
  assert.equal(Stack.why(chrome, 'Google', ix).product, 'Chromium');
  const php = Stack.hay(story('Gateway attacks'), [{ name: 'PHP Memory Corruption', sys: ['PHP / PHP', 'Siemens / Amis TS'] }]);
  assert.equal(Stack.why(php, 'PHP', ix).product, 'PHP');
  assert.deepEqual([Stack.why(php, 'Siemens', ix).product, Stack.why(php, 'Siemens', ix).via], ['Amis TS', 'PHP']);
  const plc = Stack.hay(story('Kernel flaw'), [{ name: 'Linux Kernel Flaw', sys: ['Siemens / SIMATIC S7-1500 CPU 1518-4 PN/DP MFP Firmware', 'Linux / Linux Kernel'] }]);
  assert.deepEqual(Stack.why(plc, 'Siemens', ix), { product: 'SIMATIC S7-1500', via: 'Linux Kernel', full: 'Siemens SIMATIC S7-1500 CPU 1518-4 PN/DP MFP' }, 'up to the model family');
});

test('an escalation is CISA listing the flaw or exploit code appearing after the story, in the last week', () => {
  const now = Date.parse('2026-12-07T12:00:00Z'), i = story('Old story', { date: '2026-11-20' });
  assert.equal(Stack.escalation(i, [{ kev: { added: '2026-12-05' } }], now), 'Now exploited');
  assert.equal(Stack.escalation(i, [{ poc: '2026-12-06' }], now), 'Exploit code out');
  assert.equal(Stack.escalation(i, [{ kev: { added: '2026-11-15' } }], now), '', 'listed before the story');
  assert.equal(Stack.escalation(i, [{ kev: { added: '2026-11-25' } }], now), '', 'more than a week ago');
});

test('a stack goes into an address and back: a comma stays in its name, each once, bounded, unknown signals dropped', () => {
  const st = { terms: ['Palo Alto Networks', 'C++', 'Cisco, Inc.'], not: ['Edge'], signals: ['exploited', 'cvss9'] };
  assert.deepEqual(Stack.fromQuery(Stack.toQuery(st)), st);
  assert.deepEqual(Stack.fromQuery(`t=${'x'.repeat(100)}&t=Go&t=go&s=exploited&s=nope&s=constructor`), { terms: ['x'.repeat(80), 'Go'], not: [], signals: ['exploited'] });
});

test('a key every object has is no signal, so it can never throw', () => {
  assert.equal(Stack.isSignal('constructor'), false);
  assert.equal(fits(story('x'), [], { signals: ['constructor'] }), false);
});

test('the feed lists the stories that fit, newest first, saying why, escaped', async () => {
  const data = { items: [story('Old Siemens <b>news</b>', { published: '2026-12-01T10:00:00Z' }), story('New PAN-OS flaw', { published: '2026-12-03T10:00:00Z', cves: ['CVE-1'] }), story('Other', { category: 'ai' })],
    cves: { 'CVE-1': { sys: ['Siemens / RUGGEDCOM APE1808 Firmware'], kev: { added: '2026-12-02' } } } };
  const ASSETS = { fetch: async req => new URL(req.url ?? req).pathname === '/data.json' ? Response.json(data) : new Response('', { status: 404 }) };
  const res = await worker.fetch(new Request('https://site.test/stack-feed?t=Siemens&s=exploited'), { ASSETS });
  assert.equal(res.headers.get('Content-Type'), 'application/rss+xml; charset=utf-8');
  const xml = await res.text();
  assert.deepEqual([...xml.matchAll(/<item><title>(.*?)<\/title>/g)].map(m => m[1]), ['New PAN-OS flaw'], 'only the exploited one');
  assert.match(xml, /Affects Siemens RUGGEDCOM APE1808/);
  assert.match(xml, /<description>Siemens, exploited<\/description>/);
  const all = await (await worker.fetch(new Request('https://site.test/stack-feed?t=Siemens'), { ASSETS })).text();
  assert.deepEqual([...all.matchAll(/<item><title>(.*?)<\/title>/g)].map(m => m[1]), ['New PAN-OS flaw', 'Old Siemens &lt;b&gt;news&lt;/b&gt;']);
  assert.doesNotMatch(await (await worker.fetch(new Request('https://site.test/stack-feed'), { ASSETS })).text(), /<item>/, 'an empty stack lists nothing');
  assert.equal((await worker.fetch(new Request('https://site.test/stack-feed?t=Siemens&s=toString'), { ASSETS })).status, 200, 'a made-up signal is dropped, not thrown on');
  assert.equal((await worker.fetch(new Request(`https://site.test/stack-feed?t=${'x'.repeat(9000)}`), { ASSETS })).status, 414);
});
