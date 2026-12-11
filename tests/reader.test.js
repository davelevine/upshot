// The sync Worker's Durable Objects (sync/worker.js) against a real SQLite (node:sqlite) and a clock the tests move, so
// rules that play out over minutes or months (a lone sync's deadline, the idle alarm) are checked directly.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { register } from 'node:module';
import { DatabaseSync } from 'node:sqlite';

// `cloudflare:workers` exists only in the Workers runtime: a stand-in DurableObject that keeps ctx and env.
register('data:text/javascript,' + encodeURIComponent(`
  export async function resolve(spec, ctx, next) {
    if (spec === 'cloudflare:workers') return { url: 'data:text/javascript,export class DurableObject { constructor(ctx, env) { this.ctx = ctx; this.env = env; } }', shortCircuit: true };
    return next(spec, ctx);
  }`));
const { Reader } = await import('../sync/worker.js');

let now = 1_800_000_000_000;
Date.now = () => now;
const MIN = 60e3, DAY = 864e5;

// Just enough of a Durable Object's state: SQL, one alarm, and hibernatable WebSockets with tags.
function reader() {
  const db = new DatabaseSync(':memory:');
  const sockets = [], queries = [];
  const cursor = rows => ({ toArray: () => rows, one: () => rows[0] });
  const ctx = {
    alarm: null,
    storage: {
      sql: {
        exec(q, ...args) {
          queries.push([q, args]);
          if (!args.length && q.split(';').filter(x => x.trim()).length > 1) { db.exec(q); return cursor([]); }
          const st = db.prepare(q);
          return /^\s*(SELECT|EXPLAIN|PRAGMA)|RETURNING/i.test(q) ? cursor(st.all(...args).map(r => ({ ...r }))) : (st.run(...args), cursor([]));
        },
      },
      setAlarm: t => { ctx.alarm = t; },
      deleteAll: async () => {
        for (const { name } of db.prepare("SELECT name FROM sqlite_master WHERE type = 'table'").all()) db.exec(`DROP TABLE ${name}`);
        ctx.alarm = null;
      },
    },
    getWebSockets: tag => sockets.filter(s => !tag || s.tag === tag),
    getTags: ws => [ws.tag],
  };
  const r = new Reader(ctx, {});
  r.socket = tag => { const s = { tag, sent: [], closed: null, send(m) { this.sent.push(JSON.parse(m).t); }, close(c) { this.closed = c; } }; sockets.push(s); return s; };
  r.ctx = ctx;
  r.queries = queries;
  return r;
}

test('a sync ends after 400 days unused, and each use moves that out', async () => {
  const r = reader(), page = r.socket('a');
  r.addSession('a', 'Firefox on Mac');
  assert.equal(r.ctx.alarm, now + 400 * DAY);
  now += 30 * DAY;
  r.checkSession('a');
  assert.equal(r.ctx.alarm, now + 400 * DAY, 'used: the clock restarts');
  now = r.ctx.alarm;
  await r.alarm();
  assert.equal(r.devices('a'), null, 'gone');
  assert.equal(page.closed, 4001);
  assert.deepEqual(page.sent, ['ended'], 'told before the close');
});

test('joining by code fails once the sync has no device, without bringing it back', () => {
  const r = reader();
  assert.equal(r.addSession('b', 'Chrome on Android', true), false);
  assert.equal(r.devices('b'), null);
});

test('removing a device already gone changes nothing, even with one device left', async () => {
  const r = reader();
  r.addSession('a', 'A');
  assert.equal(await r.revoke('a', 'gone'), true);
  assert.ok(r.devices('a'), 'the sync, and its saves, stay');
});

test('a removal that leaves one device ends the sync for both', async () => {
  const r = reader(), a = r.socket('a'), b = r.socket('b');
  r.addSession('a', 'A'); r.addSession('b', 'B', true);
  assert.equal(await r.revoke('a', 'b'), false, 'nothing left to sync with');
  assert.equal(b.closed, 4001);
  assert.equal(a.closed, 4001);
  assert.equal(r.devices('a'), null);

  const s = reader(), x = s.socket('x');
  s.addSession('x', 'X'); s.addSession('y', 'Y', true); s.addSession('z', 'Z', true);
  assert.equal(await s.revoke('x', 'z'), true, 'three devices: the other two carry on');
  assert.equal(x.closed, null);
  assert.ok(x.sent.includes('devices'));
});

test('sync: the newest change wins, refused changes come back, numbers are never reused, the earliest cutoff is kept', () => {
  const r = reader(), u = 'https://x.test/a', other = r.socket('b');
  r.addSession('a', 'A'); r.addSession('b', 'B', true);
  let res = r.sync('a', { [u]: [1, now - 1000, 1] }, 0, '2026-11-01T00:00:00.000Z');
  assert.deepEqual(res.marks[u], [1, now - 1000, 1]);
  assert.equal(res.since, '2026-11-01T00:00:00.000Z');
  assert.ok(other.sent.includes('marks'), 'the other device is told');
  res = r.sync('b', { [u]: [0, now - 5000, 0] }, 0, '2026-10-01T00:00:00.000Z');  // older: refused
  assert.deepEqual(res.marks[u], [1, now - 1000, 1], "the refused device gets the server's version");
  assert.equal(res.since, '2026-10-01T00:00:00.000Z', 'the earlier cutoff');
  const before = res.cursor;
  now += 121 * DAY;  // past the keep window: the mark is pruned
  res = r.sync('a', { 'https://x.test/b': [1, now, 1] }, before, null);
  assert.ok(res.cursor > before, "a pruned row's number isn't handed out again");
  assert.equal(r.sync('a', {}, 0, null).since, '2026-10-01T00:00:00.000Z');
  assert.equal(r.sync('nobody', {}, 0, null), null, 'only for a device of this sync');
});

test('the device list says when each device last synced, to the minute', () => {
  const r = reader();
  r.addSession('a', 'Firefox on Mac');
  r.addSession('b', 'Safari on iPhone');
  now += 10 * MIN;
  r.sync('b', {}, 0, null);
  now += 5 * MIN;
  r.sync('b', {}, 0, null);  // within the hour checkSession waits between writes
  assert.equal(r.devices('a').find(d => d.hash === 'b').seen, now);
});

test("a reader nobody syncs any more loses its marks when they'd be pruned, not 400 days on", async () => {
  const r = reader(), u = 'https://x.test/a';
  r.addSession('a', 'A'); r.addSession('b', 'B', true);
  r.sync('a', { [u]: [1, now, 1] }, 0, null);
  assert.equal(r.ctx.alarm, now + 120 * DAY, 'the oldest mark comes due first');
  now = r.ctx.alarm;
  await r.alarm();
  assert.ok(r.devices('a'), 'the sync carries on');
  assert.deepEqual(r.sync('a', {}, 0, null).marks, {}, 'its stale mark is gone');
  assert.equal(r.ctx.alarm, now + 400 * DAY, 'no marks left: the idle deadline');
});

test('a reader keeps its newest 2,000 marks, counted without a scan', () => {
  const r = reader();
  r.addSession('a', 'A'); r.addSession('b', 'B', true);
  for (let batch = 0; batch < 7; batch++) {  // 2,100 marks, 300 at a time as the page sends them
    now += 1000;
    r.sync('a', Object.fromEntries(Array.from({ length: 300 }, (_, i) => [`https://x.test/${batch}/${i}`, [1, now, 0]])), 0, null);
  }
  const marks = r.sync('a', {}, 0, null).marks;
  assert.equal(Object.keys(marks).length, 2000);
  assert.ok(!('https://x.test/0/0' in marks) && 'https://x.test/6/299' in marks, 'the oldest went');
});

test('the queries a sync runs never scan every mark', async () => {
  // The Reader's own SQL, as it ran: syncs, the 2,000-mark cap, pruning and the alarm. A full scan is billed per row read.
  const r = reader();
  r.addSession('a', 'A'); r.addSession('b', 'B', true);
  for (let batch = 0; batch < 7; batch++) {
    now += 1000;
    r.sync('a', Object.fromEntries(Array.from({ length: 300 }, (_, i) => [`https://x.test/${batch}/${i}`, [1, now, 0]])), 0, null);
  }
  now += 121 * DAY;
  r.sync('b', { 'https://x.test/new': [1, now, 1] }, 0, null);
  now = r.ctx.alarm;
  await r.alarm();
  const ran = new Map(r.queries.filter(([q]) => /^\s*(SELECT|DELETE|UPDATE)\b/i.test(q) && /\bmarks\b/.test(q)).map(e => [e[0], e[1]]));
  assert.ok(ran.size >= 4, [...ran.keys()].join('\n'));
  for (const [q, args] of ran) {
    const plan = r.ctx.storage.sql.exec(`EXPLAIN QUERY PLAN ${q}`, ...args).toArray().map(p => p.detail);
    assert.ok(!plan.some(d => /^SCAN marks$/.test(d)), `${q}: ${plan.join('; ')}`);
  }
});

const card = t => ({ t, p: 'Publisher', s: 'Summary', u: ['One'], d: '2026-09-01T00:00:00Z', c: 'security' });

test('a save keeps its card: an older page\'s re-save keeps it, an unsave drops it', () => {
  const r = reader(), u = 'https://x.test/a';
  r.addSession('a', 'A'); r.addSession('b', 'B', true);
  r.sync('a', {}, 0, null, { [u]: [1, now, card('A')] });
  assert.deepEqual(r.sync('b', {}, 0, null).later[u], [1, now, card('A')], 'the other device gets the card');
  now += 1000;
  r.sync('a', {}, 0, null, { [u]: [1, now] });
  assert.deepEqual(r.sync('b', {}, 0, null).later[u], [1, now, card('A')], 'a save without a card keeps the one here');
  now += 1000;
  r.sync('a', {}, 0, null, { [u]: [0, now] });
  assert.deepEqual(r.sync('b', {}, 0, null).later[u], [0, now], 'an unsave drops it');
});

test('a card for an older save goes in with the save\'s own time, unless the save changed since', () => {
  const r = reader(), u = 'https://x.test/a', v = 'https://x.test/b', saved = now;
  r.addSession('a', 'A'); r.addSession('b', 'B', true);
  r.sync('a', {}, 0, null, { [u]: [1, saved], [v]: [1, saved] });
  now += 1000;
  r.sync('b', {}, 0, null, { [v]: [0, now] });  // removed on the other device since
  const back = r.sync('a', {}, 0, null, { [u]: [1, saved, card('A')], [v]: [1, saved, card('B')] }).later;
  assert.deepEqual(back[u], [1, saved, card('A')], 'filled in, its time unchanged');
  assert.deepEqual(back[v], [0, now], 'the removal stands, and comes back');
  assert.deepEqual(r.sync('b', {}, 0, null, {}).later[u], [1, saved, card('A')], 'the other device gets the card');
  now += 1000;
  r.sync('a', {}, 0, null, { [u]: [1, saved, card('Again')] });
  assert.deepEqual(r.sync('b', {}, 0, null, {}).later[u], [1, saved, card('A')], 'a card already here isn\'t replaced');
});

test('a save is never dropped: only removals lapse, and the alarm waits for them alone', async () => {
  const r = reader(), kept = 'https://x.test/kept', bare = 'https://x.test/bare', gone = 'https://x.test/gone';
  r.addSession('a', 'A'); r.addSession('b', 'B', true);
  r.sync('a', {}, 0, null, { [kept]: [1, now, card('Kept')], [bare]: [1, now], [gone]: [0, now] });
  assert.equal(r.ctx.alarm, now + 120 * DAY, 'the removal comes due');
  now = r.ctx.alarm;
  await r.alarm();
  assert.deepEqual(Object.keys(r.sync('a', {}, 0, null).later).sort(), [bare, kept], 'saves, with a card or without, stay');
  assert.equal(r.ctx.alarm, now + 400 * DAY, 'only saves left: the idle deadline, not a lapse that never comes');
});

test('at 5,000, a removal makes way for a new save; with none left a new save is turned down, and no save is dropped', () => {
  const r = reader(), saves = n => Object.fromEntries(Array.from({ length: n }, (_, i) => [`https://x.test/${now}/${i}`, [1, now - n + i, card('c')]]));
  r.addSession('a', 'A'); r.addSession('b', 'B', true);
  r.sync('a', {}, 0, null, { 'https://x.test/removed': [0, now - 1e6] });
  for (let k = 0; k < 16; k++) { now += 1000; r.sync('a', {}, 0, null, saves(300)); }
  now += 1000; r.sync('a', {}, 0, null, saves(199));  // 4,999 saves and a removal
  const all = () => r.sync('b', {}, 0, null).later;
  now += 1000;
  r.sync('a', {}, 0, null, { 'https://x.test/one': [1, now, card('One')] });
  assert.ok('https://x.test/one' in all() && !('https://x.test/removed' in all()), 'the removal made way');
  now += 1000;
  const back = r.sync('a', {}, 0, null, { 'https://x.test/two': [1, now, card('Two')] }).later;
  assert.ok(!('https://x.test/two' in all()) && !('https://x.test/two' in back), 'full of saves: turned down');
  assert.equal(Object.values(all()).filter(m => m[0] === 1).length, 5000, 'every save stays');
  now += 1000;
  r.sync('a', {}, 0, null, { 'https://x.test/one': [0, now] });  // removing one is a change to a row here, so it always goes in
  assert.deepEqual(all()['https://x.test/one'], [0, now]);
});

test('a reader stored before saves at all gets the whole table when it next wakes', () => {
  const r = reader();
  r.addSession('a', 'A'); r.addSession('b', 'B', true);
  const sql = r.ctx.storage.sql;
  sql.exec('DROP TABLE later');
  const woken = new Reader(r.ctx, {});
  assert.ok(woken.checkSession('a'));
  now += 1000;
  woken.sync('a', {}, 0, null, { 'https://x.test/a': [1, now, card('A')] });
  assert.deepEqual(woken.sync('b', {}, 0, null).later['https://x.test/a'], [1, now, card('A')]);
});

test('the queries on saves never scan them, with many carded saves', async () => {
  const r = reader();
  r.addSession('a', 'A'); r.addSession('b', 'B', true);
  r.sync('a', {}, 0, null, Object.fromEntries(Array.from({ length: 300 }, (_, i) => [`https://x.test/c${i}`, [1, now, card(`c${i}`)]])));
  r.sync('a', {}, 0, null, Object.fromEntries(Array.from({ length: 250 }, (_, i) => [`https://x.test/n${i}`, [1, now]])));
  now += 121 * DAY;
  r.sync('b', {}, 0, null, { 'https://x.test/new': [0, now] });
  now = r.ctx.alarm;
  await r.alarm();
  const ran = new Map(r.queries.filter(([q]) => /^\s*(SELECT|DELETE|UPDATE)\b/i.test(q) && /\blater\b/.test(q) && !/COUNT\(\*\)/.test(q)).map(e => [e[0], e[1]]));
  assert.ok(ran.size >= 4, [...ran.keys()].join('\n'));
  for (const [q, args] of ran) {
    const plan = r.ctx.storage.sql.exec(`EXPLAIN QUERY PLAN ${q}`, ...args).toArray().map(p => p.detail);
    assert.ok(!plan.some(d => /^SCAN later$/.test(d)), `${q}: ${plan.join('; ')}`);
  }
});

test('a reader stored before saves had cards gets the column and its index when it next wakes', () => {
  const r = reader(), u = 'https://x.test/a';
  r.addSession('a', 'A'); r.addSession('b', 'B', true);
  r.sync('a', {}, 0, null, { [u]: [1, now] });
  const sql = r.ctx.storage.sql;
  sql.exec('DROP INDEX later_lapses'); sql.exec('ALTER TABLE later DROP COLUMN card');  // as main's schema made it
  const woken = new Reader(r.ctx, {});
  assert.ok(sql.exec("SELECT 1 FROM sqlite_master WHERE name = 'later_lapses'").toArray().length, 'the index');
  now += 1000;
  woken.sync('a', {}, 0, null, { [u]: [1, now, card('A')] });
  assert.deepEqual(woken.sync('b', {}, 0, null).later[u], [1, now, card('A')]);
});

test('a socket that sends anything is closed: pages send nothing', () => {
  const r = reader(), s = r.socket('a');
  r.webSocketMessage(s, 'x');
  assert.equal(s.closed, 1008);
});

test('a reader that doesn’t exist stores nothing, whatever asks for it, and neither does one whose sync ended', async () => {
  const r = reader(), stored = () => r.ctx.storage.sql.exec('SELECT COUNT(*) AS n FROM sqlite_master').one().n;
  assert.equal(r.checkSession('x'), false);
  assert.equal(r.devices('x'), null);
  assert.equal(r.sync('x', {}, 0, null), null);
  assert.equal(await r.revoke('x', 'x'), null);
  assert.equal(r.fetch(new Request('https://site.test/api/auth/live', { headers: { Upgrade: 'websocket', 'X-Session': 'x' } })).status, 401);
  assert.equal(stored(), 0, 'no tables for a made-up cookie');
  r.addSession('a', 'Firefox on Mac');
  r.addSession('b', 'Safari on iPhone', true);
  assert.equal(await r.removeSession('b'), false, 'one device left: the sync ends');
  assert.equal(stored(), 0, 'nothing left behind');
  assert.equal(r.checkSession('a'), false);
  r.addSession('c', 'Chrome on Android');
  assert.equal(r.devices('c').length, 1, 'and the same object can start again');
});

test('the stack: none until one is sent, then the newest edit wins and the other devices hear of it', () => {
  const r = reader(), other = r.socket('b');
  r.addSession('a', 'A'); r.addSession('b', 'B', true);
  assert.equal(r.sync('a', {}, 0, null).stack, null);
  let res = r.sync('a', {}, 0, null, {}, {}, [['Fortinet', 'PHP'], now - 1000]);
  assert.deepEqual(res.stack, [['Fortinet', 'PHP'], now - 1000]);
  assert.ok(other.sent.length > 0, 'the other device is told');
  res = r.sync('b', {}, 0, null, {}, {}, [['nginx'], now - 5000]);  // older: kept as it was
  assert.deepEqual(res.stack, [['Fortinet', 'PHP'], now - 1000]);
  res = r.sync('b', {}, 0, null, {}, {}, [[], now + 60 * MIN]);  // a clock running ahead can't win every future edit
  assert.deepEqual(res.stack, [[], now]);
  assert.deepEqual(r.sync('a', {}, 0, null).stack, [[], now], 'and it stays');
});

test('the stack keeps its exclusions and signals', () => {
  const r = reader();
  r.addSession('a', 'A');
  const extra = { not: ['FortiManager'], signals: ['exploited'] };
  assert.deepEqual(r.sync('a', {}, 0, null, {}, {}, [['Fortinet'], now - 1000, extra]).stack, [['Fortinet'], now - 1000, extra]);
  assert.deepEqual(r.sync('a', {}, 0, null).stack, [['Fortinet'], now - 1000, extra], 'kept');
  assert.deepEqual(r.sync('a', {}, 0, null, {}, {}, [['PHP'], now]).stack, [['PHP'], now, extra], 'an older page sends the names alone; the rest stays');
  assert.deepEqual(r.sync('a', {}, 0, null, {}, {}, [['Go'], now + 1, { ...extra, later: 1 }]).stack[2], extra, 'a field it doesn\'t know isn\'t kept');
});
