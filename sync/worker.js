// upshot-sync: read-state sync's devices and storage (docs/architecture/sync.md). The site's Worker forwards
// /api/auth/* and /api/sync here over a service binding; account.js answers them, keeping each reader's state in a Durable
// Object below. It's a Worker of its own because Cloudflare makes no preview URLs for a Worker that defines a Durable
// Object, and the site's Worker needs them for PRs.
import { DurableObject } from 'cloudflare:workers';
import { account } from './account.js';

const DAY = 864e5;
const KEEP = 120 * DAY;  // stories leave the site after 90 days (build.py KEEP_DAYS); a mark untouched this long is for one that's gone
const MAX_MARKS = 2000;  // the site holds about 450 stories at once; this bounds what one reader can store
const MAX_PREFS = 16;  // display preferences: the page has a handful, and this bounds the row whatever a client sends
// Stories saved for later, and tracked CVEs. A save is never dropped: it stays until it's removed. Removals make room, and
// at the cap with none left a new save is turned down (the page says so first: LATER_MAX in site/app.js). Anyone can start
// a reader, so there is a cap; 5,000 saves of 2 KB is 10 MB.
const MAX_LATER = 5000;
// Which rows lapse after KEEP untouched, and which go first past the cap: only removals, which are just for the other
// devices. later_lapses indexes exactly these, so the alarm's oldest and the pruning never read the saves.
const LAPSES = { marks: '1', later: 'saved = 0' };
const LATER_LAPSES = `CREATE INDEX IF NOT EXISTS later_lapses ON later (touched) WHERE ${LAPSES.later}`;
const IDLE = 400 * DAY;  // as long as a session cookie lasts unused

// One reader: their devices and their marks. A Durable Object handles one call at a time, so
// each merge sees the last one's result; no change is lost to a race, as one could be with KV. Each method that acts for a
// device takes its session's hash and checks it in the same call, so a request costs one Durable Object request, not two.
//
// It also tells the reader's open pages when something changes, over WebSockets it holds with Cloudflare's hibernation API:
// while they're quiet the object sleeps and isn't billed, opening one is a request, and messages it sends are free. Each
// socket is tagged with its device's session hash: a device isn't told of its own changes. A device that stops syncing,
// for whatever reason, is told so and its sockets close.
export class Reader extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.sql = ctx.storage.sql;
    // A reader stored before saves had cards gets the column. The tables only exist once a device has joined (#made).
    // One stored before saves at all has no `later` table: it gets the whole schema.
    const cols = this.#made() ? this.sql.exec('PRAGMA table_info(later)').toArray() : null;
    if (cols && !cols.length) this.#schema();
    else if (cols && !cols.some(c => c.name === 'card')) {
      this.sql.exec('ALTER TABLE later ADD COLUMN card TEXT');
      this.sql.exec(LATER_LAPSES);
    }
  }
  // The tables are made when the reader's first device joins, not when the object is: any request with a well-formed
  // cookie reaches an object (account.js), and one for a reader that doesn't exist must store nothing.
  #made() { return this.sql.exec("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sessions'").toArray().length > 0; }
  #schema() {
    this.sql.exec(`
      CREATE TABLE IF NOT EXISTS sessions (hash TEXT PRIMARY KEY, label TEXT NOT NULL, seen INTEGER NOT NULL);
      CREATE TABLE IF NOT EXISTS marks (url TEXT PRIMARY KEY, read INTEGER NOT NULL, at INTEGER NOT NULL, opened INTEGER NOT NULL, seq INTEGER NOT NULL, touched INTEGER NOT NULL);
      CREATE TABLE IF NOT EXISTS later (url TEXT PRIMARY KEY, saved INTEGER NOT NULL, at INTEGER NOT NULL, seq INTEGER NOT NULL, touched INTEGER NOT NULL, card TEXT);
      CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v);
      CREATE INDEX IF NOT EXISTS marks_seq ON marks (seq);
      CREATE INDEX IF NOT EXISTS marks_touched ON marks (touched);
      CREATE INDEX IF NOT EXISTS marks_at ON marks (at);
      CREATE INDEX IF NOT EXISTS later_seq ON later (seq);
      CREATE INDEX IF NOT EXISTS later_touched ON later (touched);
      CREATE INDEX IF NOT EXISTS later_at ON later (at);
      ${LATER_LAPSES};`);
  }
  // Each sync reads only the rows it needs: the indexes spare it a scan of every mark (billed per row read), and the mark
  // count is kept here rather than counted. Set once for a reader stored before it was kept.
  #rows(table) {
    return this.#get(table === 'marks' ? 'n' : 'nl') ?? this.sql.exec(`SELECT COUNT(*) AS n FROM ${table}`).one().n;
  }
  #dropRows(table, where, ...args) { return this.sql.exec(`DELETE FROM ${table} WHERE ${where} RETURNING url`, ...args).toArray().length; }
  // Rows that lapse go once untouched for as long as they're kept; past the cap, the oldest that lapse go, sparing those this
  // sync wrote, so a removal isn't dropped as it arrives. Then, for marks only, the oldest: saves are never dropped (merge
  // turns new ones down instead). The new count is kept in meta.
  #prune(table, n, max, now) {
    const lapses = LAPSES[table];
    n -= this.#dropRows(table, `touched <= ? AND ${lapses}`, now - KEEP);
    if (n > max) n -= this.#dropRows(table, `url IN (SELECT url FROM ${table} WHERE ${lapses} AND touched < ? ORDER BY at LIMIT ?)`, now, n - max);
    if (n > max && table === 'marks') n -= this.#dropRows(table, `url IN (SELECT url FROM ${table} ORDER BY at LIMIT ?)`, n - max);
    this.#set(table === 'marks' ? 'n' : 'nl', n);
  }
  // The alarm: when the reader's last device has gone unused as long as a cookie lasts (then the reader goes), or its
  // oldest row that lapses has gone untouched as long as rows are kept (then those go), whichever comes first. So a reader nobody
  // syncs any more doesn't hold its marks for 400 days.
  #arm() {
    const seen = this.sql.exec('SELECT MAX(seen) AS t FROM sessions').one().t;
    if (seen == null) return;
    const oldest = this.sql.exec(`SELECT MIN(t) AS t FROM (SELECT MIN(touched) AS t FROM marks UNION ALL SELECT MIN(touched) FROM later WHERE ${LAPSES.later})`).one().t;
    this.ctx.storage.setAlarm(Math.min(seen + IDLE, oldest == null ? Infinity : oldest + KEEP));
  }
  #get(k) { return this.sql.exec('SELECT v FROM meta WHERE k = ?', k).toArray()[0]?.v ?? null; }
  #set(k, v) { this.sql.exec('INSERT INTO meta VALUES (?, ?) ON CONFLICT (k) DO UPDATE SET v = excluded.v', k, v); }

  #tell(what, except) {
    for (const ws of this.ctx.getWebSockets()) if (this.ctx.getTags(ws)[0] !== except) try { ws.send(JSON.stringify({ t: what })); } catch {}
  }
  // Tells a device's pages (or every page) that they've stopped syncing, then closes their sockets. The message comes first
  // because a page can be left waiting on the close itself (seen when the sync's storage was deleted straight after).
  #drop(hash) {
    for (const ws of hash ? this.ctx.getWebSockets(hash) : this.ctx.getWebSockets()) {
      try { ws.send(JSON.stringify({ t: 'ended' })); } catch {}
      try { ws.close(4001); } catch {}
    }
  }
  // A page's live connection (site/app.js, connectLive), for a valid session only.
  fetch(request) {
    const hash = request.headers.get('X-Session');
    if (request.headers.get('Upgrade') !== 'websocket' || !this.checkSession(hash)) return new Response(null, { status: 401 });
    const [page, here] = Object.values(new WebSocketPair());
    this.ctx.acceptWebSocket(here, [hash]);
    return new Response(null, { status: 101, webSocket: page });
  }
  // Pages send nothing, and each message in is billed (at 20 to a request), so a socket that sends one isn't a page: closed.
  webSocketMessage(ws) { try { ws.close(1008, 'no messages'); } catch {} }
  webSocketClose(ws, code, reason) { try { ws.close(code, reason); } catch {} }

  #count() { return this.sql.exec('SELECT COUNT(*) AS n FROM sessions').one().n; }
  // A device joins. `joining`: by a code, which only works for a sync that still has a device (checked in this same call, so
  // the sync can't end between the check and the join).
  addSession(hash, label, joining = false) {
    if (joining && !(this.#made() && this.#count())) return false;
    this.#schema();
    const now = Date.now();
    this.sql.exec('INSERT INTO sessions VALUES (?, ?, ?)', hash, label, now);
    this.#arm();
    this.#tell('devices', hash);
    return true;
  }
  // Whether a session is valid, noting when it was last used (at most hourly, to spare writes; sync() notes every sync).
  checkSession(hash) {
    if (!this.#made()) return false;
    const row = this.sql.exec('SELECT seen FROM sessions WHERE hash = ?', hash).toArray()[0];
    if (!row) return false;
    const now = Date.now();
    if (now - row.seen > DAY / 24) {
      this.sql.exec('UPDATE sessions SET seen = ? WHERE hash = ?', now, hash);
      this.#arm();
    }
    return true;
  }
  // The reader's devices, for a device that's one of them (null otherwise). A device unused for as long as a cookie lasts
  // can't sync again (its cookie has expired), so it leaves the list.
  devices(hash) {
    if (!this.checkSession(hash)) return null;
    this.sql.exec('DELETE FROM sessions WHERE seen < ?', Date.now() - IDLE);
    return this.sql.exec('SELECT hash, label, seen FROM sessions ORDER BY seen DESC').toArray();
  }
  // A sync needs two devices. With none left nothing could reach its data again (there's no account to sign back in to),
  // and one alone has nothing to sync with, so either way the sync ends: the device keeps its read list, and a new sync
  // code later uploads it again. Returns whether the sync carries on.
  async removeSession(hash) {
    if (!this.sql.exec('DELETE FROM sessions WHERE hash = ? RETURNING hash', hash).toArray().length) return true;  // already gone: nothing changes
    this.#drop(hash);
    if (this.#count() > 1) { this.#tell('devices'); return true; }
    await this.deleteAll();
    return false;
  }
  // Removing a device, asked by one of the reader's devices: whether any is left, or null for a device that isn't one.
  async revoke(hash, id) {
    return this.checkSession(hash) ? this.removeSession(id) : null;
  }

  // Takes a device's changes, keeping each story's newest, and returns what the device hasn't seen: every row changed since
  // its cursor, plus this store's version of any change it turned down, so a device whose clock is off still ends up
  // agreeing. `seq` numbers changes as they arrive here, kept apart from the rows so pruning never reuses a number, and
  // shared by both tables, so one cursor covers marks and stories saved for later.
  // `since`: the earliest first-visit cutoff of the reader's devices (site/app.js), so all of them count the same older
  // stories as read.
  // `prefs`: display preferences, {key: [value, when]}, each key's newest kept. A handful at most, so they're one row of
  // meta and the whole set goes back with every answer: no cursor needed.
  // `stack`: the reader's Exposure, [terms, when, { not, signals }] ([terms, when] from an older page, which keeps the
  // exclusions and signals already here), the newest edit kept, the same way; null until one is sent.
  // `mute`: the reader's muted words and publishers, [words, publishers, when], kept the same way; null until one is sent.
  sync(hash, changes, cursor, since, later = {}, prefs = {}, stack = undefined, mute = undefined) {
    if (!this.checkSession(hash)) return null;
    const now = Date.now();
    this.sql.exec('UPDATE sessions SET seen = ? WHERE hash = ?', now, hash);  // every sync, for the device list's "Last synced"
    const was = this.#get('seq') ?? 0;
    if (cursor > was) cursor = 0;  // a cursor from before the reader's data was deleted: start over
    let seq = was;
    // Keeps whichever is newer, the stored row or the device's; `write` stores the device's. Returns the urls turned down.
    // `fills`, given the stored row, says whether a change as old as it may still go in: it adds to it, changing nothing.
    // `keeps`: rows here are never dropped for room, so at the cap a new one goes in only if an old removal can make way.
    const merge = (table, rows, max, write, fills, keeps = false) => {
      const refused = [];
      let n = this.#rows(table);
      for (const [url, row] of Object.entries(rows)) {
        const t = Math.min(row[1], now);  // a clock running ahead can't win every future change
        const had = this.sql.exec(`SELECT ${fills ? 'at, saved, card IS NULL AS bare' : 'at'} FROM ${table} WHERE url = ?`, url).toArray()[0];
        if (had && had.at >= t && !(had.at === t && fills?.(had, row))) { refused.push(url); continue; }
        if (!had && keeps && n >= max && row[0] === 1) {
          n -= this.#dropRows(table, `url IN (SELECT url FROM ${table} WHERE ${LAPSES[table]} AND touched < ? ORDER BY at LIMIT 1)`, now);
          if (n >= max) { refused.push(url); continue; }  // full of saves: turned down, and none dropped
        }
        if (!had) n++;
        write(url, row, t, ++seq);
      }
      this.#prune(table, n, max, now);
      return refused;
    };
    const refusedMarks = merge('marks', changes, MAX_MARKS, (url, [read, , opened], t, s) => this.sql.exec(`INSERT INTO marks VALUES (?, ?, ?, ?, ?, ?)
      ON CONFLICT (url) DO UPDATE SET read = excluded.read, at = excluded.at, opened = excluded.opened, seq = excluded.seq, touched = excluded.touched`,
      url, read, t, opened, s, now));
    // A save without a card (from an older page) keeps the card already here; an unsave drops it.
    const refusedLater = merge('later', later, MAX_LATER, (url, [saved, , card], t, s) => this.sql.exec(`INSERT INTO later VALUES (?, ?, ?, ?, ?, ?)
      ON CONFLICT (url) DO UPDATE SET saved = excluded.saved, at = excluded.at, seq = excluded.seq, touched = excluded.touched,
        card = CASE WHEN excluded.saved = 0 THEN NULL ELSE COALESCE(excluded.card, card) END`,
      url, saved, t, s, now, card ? JSON.stringify(card) : null),
      // A card for a save made before saves had them, sent with the save's own time: a removal made since still wins.
      (had, [saved, , card]) => !!card && saved === 1 && had.saved === 1 && had.bare === 1, true);
    const settings = JSON.parse(this.#get('prefs') ?? '{}');
    let prefsChanged = false;
    for (const [k, [v, at]] of Object.entries(prefs)) {
      const t = Math.min(at, now), had = Object.hasOwn(settings, k);  // as above: a clock running ahead can't win every future change
      if (had ? settings[k][1] >= t : Object.keys(settings).length >= MAX_PREFS) continue;  // a new key once full: turned down
      settings[k] = [v, t]; prefsChanged = true;
    }
    if (prefsChanged) this.#set('prefs', JSON.stringify(settings));
    let mine = JSON.parse(this.#get('stack') ?? 'null'), stackChanged = false;
    if (stack && (!mine || mine[1] < Math.min(stack[1], now))) {  // as above: a clock running ahead can't win every future change
      // Exclusions and signals as sent, or as kept when an older page sends the names alone; only the fields this knows.
      const more = stack[2] ?? mine?.[2], kept = more && Object.fromEntries(['not', 'signals'].filter(k => Array.isArray(more[k])).map(k => [k, more[k]]));
      mine = [stack[0], Math.min(stack[1], now), ...(kept ? [kept] : [])]; this.#set('stack', JSON.stringify(mine)); stackChanged = true;
    }
    let muted = JSON.parse(this.#get('mute') ?? 'null'), muteChanged = false;
    if (mute && (!muted || muted[2] < Math.min(mute[2], now))) { muted = [mute[0], mute[1], Math.min(mute[2], now)]; this.#set('mute', JSON.stringify(muted)); muteChanged = true; }
    if (seq !== was || prefsChanged || stackChanged || muteChanged) this.#tell('marks', hash);  // the other devices' pages pull
    this.#set('seq', seq);
    this.#arm();
    const kept = this.#get('since');
    if (since && (!kept || since < kept)) this.#set('since', since);
    const unseen = (cols, table, refused) => {  // what the device has not seen: changed since its cursor, or turned down
      const rows = this.sql.exec(`SELECT ${cols} FROM ${table} WHERE seq > ? ORDER BY seq`, cursor).toArray();
      for (const url of refused) rows.push(...this.sql.exec(`SELECT ${cols} FROM ${table} WHERE url = ?`, url).toArray());
      return rows;
    };
    return {
      marks: Object.fromEntries(unseen('url, read, at, opened', 'marks', refusedMarks).map(r => [r.url, [r.read, r.at, r.opened]])),
      later: Object.fromEntries(unseen('url, saved, at, card', 'later', refusedLater).map(r => [r.url, r.card ? [r.saved, r.at, JSON.parse(r.card)] : [r.saved, r.at]])),
      cursor: seq, since: this.#get('since'), prefs: settings, stack: mine, mute: muted,
    };
  }

  // The tables go too. This instance can outlive its data: checkSession then finds no reader, and addSession makes the
  // tables again.
  async deleteAll() {
    this.#drop();  // every open page hears it's no longer syncing
    await this.ctx.storage.deleteAll();  // the alarm too
  }
  // No device has used sync for as long as a cookie lasts: every cookie has expired, so the reader goes. Otherwise it's marks
  // and saves untouched for as long as they're kept (#arm).
  async alarm() {
    const now = Date.now();
    if (!(this.sql.exec('SELECT MAX(seen) AS t FROM sessions').one().t > now - IDLE)) return this.deleteAll();
    for (const t of ['marks', 'later']) this.#prune(t, this.#rows(t), Infinity, now);
    this.#arm();
  }
}

// Codes for adding a device: each names a reader, works once and lasts ten minutes. A Durable Object is consistent
// everywhere, so a code made on one device works at once on another. One instance; it's never busy.
export class Codes extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.sql = ctx.storage.sql;
    this.sql.exec('CREATE TABLE IF NOT EXISTS codes (code TEXT PRIMARY KEY, user TEXT NOT NULL, expires INTEGER NOT NULL)');
  }
  put(code, user, expires) {
    this.sql.exec('DELETE FROM codes WHERE expires < ?', Date.now());
    this.sql.exec('INSERT INTO codes VALUES (?, ?, ?)', code, user, expires);
  }
  take(code) {
    const row = this.sql.exec('SELECT user FROM codes WHERE code = ? AND expires >= ?', code, Date.now()).toArray()[0];
    this.sql.exec('DELETE FROM codes WHERE code = ?', code);
    return row?.user ?? null;
  }
}

export default { fetch: account };  // reached only through the site's Worker: it has no route or workers.dev address
