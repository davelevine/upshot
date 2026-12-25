const CATS = { ai: 'AI', infrastructure: 'Infrastructure', engineering: 'Engineering', security: 'Security', regulation: 'Regulation', other: 'Other' };  // in the topics' order
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const cat = c => (c in CATS ? c : 'other');
// Removes a body class two frames on, once the page has painted with it: a change made under it skips its transition.
const nextPaint = cls => requestAnimationFrame(() => requestAnimationFrame(() => document.body.classList.remove(cls)));
const domain = u => { try { return new URL(u).hostname.replace(/^www\./, ''); } catch { return ''; } };
// Who wrote it: an aggregator's links name the site they point to, not the aggregator.
const source = i => (/^Hacker News\b/.test(i.publisher) && domain(i.url)) || i.publisher;
const PAGE = 40;
const STALE_MINUTES = 105;  // builds land every hour (the Worker's cron starts them on time): this is one running 45+ minutes late
// Offline: the browser says so, or data.json came from sw.js's cache because the network failed. Sync, audio and
// prefetches wait for the 'online' event, so nothing fails in the console meanwhile.
let fromCache = false, cachedRetry;
const isOffline = () => !navigator.onLine || fromCache;
// Past phone widths the reader is docked beside the list, as Feedbin does, and the list scrolls on its own; on phones the window scrolls it.
const docked = matchMedia('(min-width: 641px)');
// Below three columns, the topics and the list are two pages of one left pane, scrolled sideways (index.html).
const paged = matchMedia('(min-width: 641px) and (max-width: 1023px)');
const showList = smooth => { if (paged.matches) document.querySelector('.shell').scrollTo({ left: 1e5, behavior: smooth ? 'smooth' : 'instant' }); };
paged.addEventListener('change', () => showList(false));
const scroller = () => (docked.matches ? $('col') : document.scrollingElement);
// The latest entry decides: a batch can hold an older one from before the last redraw, and reading that stopped the feed short of its end.
// Watched against whichever scrolls the list, so the 800px head start applies to it.
let io;
function watchEnd() {
  io?.disconnect();
  io = new IntersectionObserver(es => { if (es.at(-1).isIntersecting && limit < shown.length) showMore(limit + PAGE); },
    { root: docked.matches ? $('col') : null, rootMargin: '800px' });
  io.observe($('sentinel'));
}
watchEnd();
docked.addEventListener('change', watchEnd);
let tz, iconArt = {}, icons = new Set(), items = [], editions = [], cveInfo = {}, filter = 'all', shown = [], limit = PAGE, generatedAt = null, picks = new Map();  // picks: url -> what to do
const NAMES = { all: 'All', weekly: 'The Weekly Upshot', essentials: 'Essentials', exploited: 'Exploited', later: 'Read later', tracked: 'Tracked', stack: 'Exposure', ...CATS };
const label = f => NAMES[f];
const ABOUT = '/about';  // the About page's address, which is also its key in the reader
// Exploited flaws (build.py flags them): marked where they fall in the feed, and listed under the essentials for a week.
const EXPLOITED_DAYS = 7;
const listed = i => !!i.exploited && ageMins(i) < EXPLOITED_DAYS * 1440;
const exists = f => (f === 'weekly' ? editions.length > 0 : f === 'essentials' ? picks.size > 0 : f === 'exploited' ? items.some(listed) : true);  // these three come and go; Tracked and Exposure are always listed, and empty, say how to fill them
const listHas = (i, f) => f === 'all' || (f === 'essentials' ? picks.has(i.url) : f === 'exploited' ? listed(i) : f === 'later' ? isSaved(i.url) : f === 'tracked' ? tracksStory(i) : f === 'stack' ? inStack(i) : cat(i.category) === f);
const inList = (i, f) => listHas(i, f) && !veiledIn(i, f);  // what a list shows: Settings may leave some out
const plural = (n, one, many) => (n === 1 ? one : many);
// What the list showing holds, counted: a topic is where the stories are ("3 stories in Other"), not a word about them ("3 Other stories").
const listNoun = n => query ? plural(n, 'matching story', 'matching stories') : (filter === 'essentials' ? plural(n, 'essential', 'essentials') : filter === 'exploited' ? plural(n, 'story on an exploited flaw', 'stories on exploited flaws')
  : filter === 'later' ? plural(n, 'saved story', 'saved stories') : filter === 'tracked' ? plural(n, 'story on a tracked CVE', 'stories on tracked CVEs') : filter === 'stack' ? plural(n, 'story in Exposure', 'stories in Exposure') : plural(n, 'story', 'stories') + (filter === 'all' ? '' : ` in ${label(filter)}`));
// An exploited flaw and its remedy, in CISA's terms: "Patch available" (the accent), "Mitigation only" (quiet), or "No patch
// yet", the one alarm on a row, a red pill (nothing to apply: watch it); nothing when the story doesn't say. A
// supply-chain attack says "Compromised" instead, as GitHub and OSV keep malware apart from vulnerabilities, in yellow, Carbon's
// "regular warning" (check whether you're affected; there are steps to take), with no patch to report: its steps are in the upshot. A fifth of rows can be flagged in a busy week, so only the alarm is red. The same
// in every list, and the reader.
const FIX_LABEL = { none: '<span class="fix-pill no-patch">No patch yet</span>', mitigation: '<span class="fix-pill mitigation">Mitigation only</span>',
  patch: '<span class="fix-pill patch-out">Patch available</span>' };
const exploitedLabel = x => (x.kind === 'compromise' ? '<span class="exploited"><span class="x-word compromised">Compromised</span></span>'
  : `<span class="exploited"><span class="x-word">Exploited</span>${FIX_LABEL[x.fix] || ''}</span>`);
// One label per row, in one quiet style: Exploited (whether to act), else Essential. Unread needs none (its title is bold),
// and no list repeats its own name on every row.
const label1 = (i, ess) => (i.exploited ? exploitedLabel(i.exploited) : ess && filter !== 'essentials' ? '<span class="ess">Essential</span>' : '');
// Search results carry a story's label too, as every list does: whatever list is open behind the search. On a line of its own.
const searchLabel = i => { const l = i.exploited ? exploitedLabel(i.exploited) : picks.has(i.url) ? '<span class="ess">Essential</span>' : ''; return l && `<div class="p-label">${l}</div>`; };

// Today in the site's time zone (data.json's tz), not the device's: some browsers report UTC for privacy, which
// turned the evening's stories into a day old.
function isoDay(d = new Date()) { return d.toLocaleDateString('en-CA', { timeZone: tz }); }  // en-CA writes YYYY-MM-DD
const dayNumber = iso => Date.UTC(...iso.split('-').map((n, k) => +n - (k === 1))) / 864e5;
// How long ago it was published, as Feedbin shows it: 21m, 5h, 3d, then the date. A calmer list than a count per day.
// Stories from before the build kept the exact time only have a date: whole days, counted in the site's time zone,
// or the time it reached the site when that was on its date (hours late at most), not a later day.
function ageMins(i) {
  const at = i.published || (i.added && isoDay(new Date(i.added)) === i.date && i.added);
  return at ? (Date.now() - Date.parse(at)) / 60e3 : Math.max(0, dayNumber(isoDay()) - dayNumber(i.date)) * 1440;
}
function age(i) {
  const mins = ageMins(i);
  if (mins < 60) return `${Math.max(1, Math.floor(mins))}m`;
  if (mins < 1440) return `${Math.floor(mins / 60)}h`;
  if (mins < 7 * 1440) return `${Math.max(1, dayNumber(isoDay()) - dayNumber(storyDay(i)))}d`;  // calendar days, as the day headings count them
  const d = new Date(i.date + 'T12:00:00Z'), year = i.date.slice(0, 4) !== isoDay().slice(0, 4);
  return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', ...(year && { year: 'numeric' }), timeZone: 'UTC' });
}
// A day as a list heads it, in the site's time zone: Today, Yesterday, a weekday within the week, then the date.
function dayLabel(iso) {
  const days = dayNumber(isoDay()) - dayNumber(iso), d = new Date(`${iso}T12:00:00Z`);
  if (days <= 0) return 'Today';
  if (days === 1) return 'Yesterday';
  if (days < 7) return d.toLocaleDateString('en-US', { weekday: 'long', timeZone: 'UTC' });
  return d.toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric', ...(iso.slice(0, 4) !== isoDay().slice(0, 4) && { year: 'numeric' }), timeZone: 'UTC' });
}
const storyDay = i => (i.published ? isoDay(new Date(i.published)) : i.date);  // the day it was published, here
const ageHtml = i => `<time class="card-age" datetime="${esc(i.published || i.added || i.date)}">${age(i)}</time>`;
// Saved for later: a bookmark beside the age, as Feedbin marks a starred row. Every row has one, shown by the `saved` class, so saving needs no redraw.
// Exposure: the vendors and products a reader runs, narrowed by signals. Which stories fit is site/stack.js (Stack), shared
// with the Worker's feed: a term of the headline or of a product its CVEs affect, none of the exclusions, every signal.
// Exposure's mark: a crosshair, in every list beside a story's age and on the sidebar.
const STACK_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8"/><path d="M12 2v5M12 17v5M2 12h5M17 12h5"/></svg>';
// Kept as `stack` (the terms), `stackNot` and `stackSignals`. With sync on, the stack goes to the reader's other devices whole,
// [terms, when, { not, signals }]: the newest edit wins (`stackAt`; `stackPending`, unsent).
const readList = (key, ok = () => true) => { try { const v = JSON.parse(localStorage.getItem(key) || '[]'); return Array.isArray(v) ? v.filter(t => typeof t === 'string' && ok(t)) : []; } catch { return []; } };
const readStack = () => readList('stack');
let stack = readStack(), stackNot = readList('stackNot'), stackSignals = readList('stackSignals', Stack.isSignal);
let stackAt = +localStorage.getItem('stackAt') || 0, stackPending = !!localStorage.getItem('stackPending');
const saveStack = () => { localStorage.setItem('stack', JSON.stringify(stack)); localStorage.setItem('stackNot', JSON.stringify(stackNot)); localStorage.setItem('stackSignals', JSON.stringify(stackSignals));
  localStorage.setItem('stackAt', stackAt); stackPending ? localStorage.setItem('stackPending', 1) : localStorage.removeItem('stackPending'); };
const stackNow = () => ({ terms: stack, not: stackNot, signals: stackSignals });
// What Settings leaves out: topics and Security's lists turned off (`off`), and muted words and publishers. A topic that's
// off leaves All, Essentials, the counts and the sidebar, but keeps its own list; a muted story leaves every list but
// Read later and Tracked, which the reader filled. Search finds both, labeled. Kept on this device; `off` syncs as one
// preference of one-letter codes, since the sync server takes only short lowercase values.
const OFF_CODE = { ai: 'a', infrastructure: 'i', engineering: 'e', security: 's', regulation: 'r', other: 'o', exploited: 'x', tracked: 't', stack: 'p' };
const offFrom = v => new Set(Object.keys(OFF_CODE).filter(k => (v || '').includes(OFF_CODE[k])));
const offValue = set => Object.keys(OFF_CODE).filter(k => set.has(k)).map(k => OFF_CODE[k]).join('') || '-';
let off = offFrom(localStorage.getItem('off'));
let mutedWords = readList('mutedWords'), mutedPubs = readList('mutedPubs');
// With sync on, the mutes go to the reader's other devices whole, [words, publishers, when], as Exposure does: the newest
// edit wins (`muteAt`; `mutePending`, unsent).
let muteAt = +localStorage.getItem('muteAt') || 0, mutePending = !!localStorage.getItem('mutePending');
const saveMute = () => { localStorage.setItem('mutedWords', JSON.stringify(mutedWords)); localStorage.setItem('mutedPubs', JSON.stringify(mutedPubs));
  localStorage.setItem('muteAt', muteAt); mutePending ? localStorage.setItem('mutePending', 1) : localStorage.removeItem('mutePending'); };
// Reading behaviors Settings can turn off, by letter: r, pick up where you left off; l, links open in the reader; v, the
// last-visit line; p, loading stories ahead. Stored as the letters that are off, and synced so.
const READING = 'rlvp';
let readingOff = [...(localStorage.getItem('readingOff') || '')].filter(c => READING.includes(c)).join('');
const reads = k => !readingOff.includes(k);
// A muted word matches whole words in the headline, in any case ("AI" isn't in "said"); a phrase matches as written.
const wordRes = new Map();
const hasWord = (text, w) => {
  let re = wordRes.get(w);
  if (!re) wordRes.set(w, re = new RegExp(`(^|[^\\p{L}\\p{N}])${w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}(?=$|[^\\p{L}\\p{N}])`, 'iu'));
  return re.test(text);
};
const mutedBy = i => (mutedPubs.includes(i.publisher) ? i.publisher : mutedWords.find(w => hasWord(i.title, w)));
// Why a story is left out, for search's labels: its topic is off ("AI"), or it's muted; '' when it isn't.
const veil = i => (off.has(cat(i.category)) ? CATS[cat(i.category)] : mutedBy(i) ? 'Muted' : '');
// "Show them" at a list's end brings its hidden stories back into that list, until another list draws.
let unveiledFor = null;
const veiledIn = (i, f) => unveiledFor !== f && f !== 'later' && f !== 'tracked'
  && (!!mutedBy(i) || ((f === 'all' || f === 'essentials') && off.has(cat(i.category))));
const stackSet = () => stack.length + stackNot.length + stackSignals.length > 0;
// Names spelled several ways (stack-names.json `aliases`) match each other. The list arrives with the names, fetched when the
// menu first opens, or at the start when the stack has terms.
let aliasIx = null;
const aliases = () => (aliasIx ??= Stack.aliasIndex(stackNames?.aliases));
// With a name or an exclusion in the stack, the names list comes in for its aliases, and the lists are drawn again with them.
const needAliases = () => { if (stack.length + stackNot.length && !stackNames) loadStackNames().then(n => { if (Object.keys(n.aliases || {}).length) { const typing = document.activeElement?.matches('.stack-add input'); stackMemo.clear(); viaMemo.clear(); renderFilters(); renderItems(true); if (typing) keepTyping(); } }); };
const cvesOf = i => (i.cves || []).map(c => cveInfo[c]).filter(Boolean);
const hayMemo = new WeakMap();  // story -> what its terms are matched against; a new data.json brings new stories
const hayOf = i => { let h = hayMemo.get(i); if (!h) hayMemo.set(i, h = Stack.hay(i, cvesOf(i))); return h; };
const stackMemo = new Map();  // url -> whether the story fits; cleared when the stack or the stories change
function fits(i) {
  if (!stackSet()) return false;
  if (!stackMemo.has(i.url)) stackMemo.set(i.url, Stack.matches(i, cvesOf(i), stackNow(), aliases(), hayOf(i)));
  return stackMemo.get(i.url);
}
const inStack = fits;  // Exposure's list
// A story every name reaches only through another vendor's software ("RUGGEDCOM APE1808 via PHP"): listed after the
// direct ones, under "Through components", and not marked elsewhere.
const viaMemo = new Map();
const viaOnly = i => { if (!viaMemo.has(i.url)) { const hits = stackHits(i); viaMemo.set(i.url, hits.length > 0 && hits.every(t => !!Stack.why(hayOf(i), t, aliases())?.via)); } return viaMemo.get(i.url); };
const marked = i => stack.length > 0 && fits(i) && !viaOnly(i);  // the crosshair elsewhere: signals alone would mark every exploited story
const stackHits = i => Stack.matched(hayOf(i), stack, aliases());
// Why a story is here, under it in Exposure, when its headline doesn't say: the products its CVEs affect that matched,
// short, with the software they carry for another vendor's flaw ("Affects RUGGEDCOM APE1808 via PHP"), the full name on
// hover; with signals alone, nothing.
const whyLine = i => {  // each product said once: one another reason names after "via" isn't listed on its own
  const ws = [], seen = new Set();
  for (const t of stackHits(i)) { const w = Stack.why(hayOf(i), t, aliases()); if (w && !seen.has(w.product)) { seen.add(w.product); ws.push(w); } }
  const vias = new Set(ws.map(w => w.via).filter(Boolean));
  const parts = ws.filter(w => w.via || !vias.has(w.product)).map(w => `<b title="${esc(w.full)}">${esc(w.product)}</b>${w.via ? ` via ${esc(w.via)}` : ''}`);
  return parts.length ? `Affects ${parts.join(', ')}` : ''; };
// Under a story in Exposure: why it's here, and a flaw that got worse since the story ("Now exploited").
const stackFoot = i => { const why = whyLine(i), up = Stack.escalation(i, cvesOf(i));
  return `${why ? `<span class="stack-terms">${why}</span>` : ''}${up ? `<span class="stack-up">${up}</span>` : ''}`; };
// A product a CVE page lists, by the stories' rule: one of the names or its aliases, and none of the exclusions.
const sysInStack = name => { const h = { all: name.toLowerCase() }, ix = aliases(); return Stack.matched(h, stack, ix).length > 0 && !Stack.matched(h, stackNot, ix).length; };
// Above the list, the stack as a sentence of chips: "[Cisco] or [Juniper] but not [Edge] · [Exploited] · [CVSS 9+]". A joining
// word stays on the line of the chip after it.
const chip = (name, attr, label) => `<span class="stack-chip">${esc(name)}<button type="button" ${attr} aria-label="${esc(label)}" title="${esc(label)}">×</button></span>`;
const word = w => `<span class="stack-word">${w}</span>`;
const together = (w, c) => `<span class="stack-pair">${word(w)}${c}</span>`;
// A long stack shows its first names and "13 more", so the stories stay in view; exclusions and signals, which narrow the
// list, always show. Opened or folded is kept on this device. A name just added shows too, until another list draws.
const NAMES_SHOWN = 5;
let stackOpen = localStorage.getItem('stackOpen') === '1', stackNewest = null;
function stackSentence() {
  const S = Stack.SIGNALS;
  const long = stack.length > NAMES_SHOWN + 1;  // never folded to hide a single name
  const shown = !long || stackOpen ? stack : stack.filter((t, k) => k < NAMES_SHOWN || t === stackNewest);
  const left = stack.length - shown.length;
  const more = text => `<button type="button" class="sync-link-btn stack-more" aria-expanded="${stackOpen}">${text}</button>`;
  const names = shown.map((t, k) => { const c = chip(t, `data-unstack="${esc(t)}"`, `Remove ${t}`); return k ? together('or', c) : c; }).join('')
    + (!long ? '' : stackOpen ? more('Show fewer') : together('or', more(`${left} more<span class="sr-only"> ${plural(left, 'name', 'names')}</span>`)));
  const not = stackNot.map((t, k) => together(k ? 'or' : 'but not', chip(t, `data-unnot="${esc(t)}"`, `Stop excluding ${t}`).replace('stack-chip', 'stack-chip not'))).join('');
  const sigs = stackSignals.map(k => together('·', chip(S[k].name, `data-unsignal="${k}"`, `Remove the ${S[k].name} filter`).replace('stack-chip', 'stack-chip sig'))).join('');
  const lead = stack.length ? names : stackSet() ? word('All security stories') : '';
  return lead + not + sigs;
}
function stackEditor() {
  const sentence = stackSentence();
  const feed = stackSet() ? `<p class="stack-foot"><button type="button" class="sync-link-btn stack-feed" title="An RSS feed of these stories, for a feed reader">Copy feed link</button></p>` : '';
  return `<div class="stack-edit" role="group" aria-label="Exposure filter">${sentence ? `<p class="stack-chips">${sentence}</p>` : ''}
<form class="stack-add"><div class="stack-field"><input type="text" name="term" maxlength="80" autocomplete="off" spellcheck="false" placeholder="Add a vendor, product or filter" aria-label="Add a vendor, product or filter to Exposure"
role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="stack-suggest"><ul class="stack-suggest" id="stack-suggest" role="listbox" aria-label="Suggestions" hidden></ul></div></form>${stackSet() ? '' : stackStarters()}${feed}</div>`;
}
// With nothing set, three vendors to add in one tap: drawn at random from the vendors with the most security stories that
// are about them directly (not only through a component they ship), once per visit and again when new stories arrive, so
// they don't change under the reader while the page is open.
let starters = null, startersFor = null;
function stackStarters() {
  if (startersFor !== generatedAt) {
    const n = {};
    for (const i of items) if (Stack.security(i)) for (const v of new Set(cvesOf(i).flatMap(c => (c.sys || []).map(x => x.split(' / ')[0])))) {
      const w = Stack.why(hayOf(i), v, aliases());
      if (!w?.via) n[v] = (n[v] || 0) + 1;  // in its headline, or its own product
    }
    const pool = Object.entries(n).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).slice(0, 12);
    for (let k = pool.length - 1; k > 0; k--) { const r = Math.floor(Math.random() * (k + 1)); [pool[k], pool[r]] = [pool[r], pool[k]]; }
    starters = pool.slice(0, 3); startersFor = generatedAt;
  }
  return starters.length ? `<p class="stack-start">${word('Try')}${starters.map(([v, c]) => `<button type="button" class="stack-try" data-try="${esc(v)}" title="${esc(storiesN(c))}">${esc(v)}</button>`).join('')}</p>` : '';
}
// The names the menu offers: every vendor and product with an exploited flaw in CISA's catalog (/stack-names.json, written by
// the build) and the products the site's CVEs affect, merged by spelling. Each counts the stories picking it would show, by
// the same rule as the list, so a count is what picking it shows.
let stackNames = null, stackNamesLoading = null;  // the list, once in; its fetch, once started
const loadStackNames = () => (stackNamesLoading ??= fetch('/stack-names.json').then(r => (r.ok ? r.json() : {})).catch(() => ({})).then(n => { stackNames = n; aliasIx = null; stackPool = null; return n; }));
// "paloaltonetworks" and "Palo Alto Networks" are one; "C++" and "C#" aren't, nor two names in another script.
const nameKey = n => n.toLowerCase().replace(/[\s._-]+/g, '') || n.toLowerCase();
const inUse = name => [...stack, ...stackNot].some(t => nameKey(t) === nameKey(name));
let stackPool = null;  // [{ name, kind, vendor, n }], built when the menu opens
function namePool() {
  const seen = new Map(), add = (name, kind, vendor) => { const key = name && nameKey(name);
    if (!key || inUse(name)) return;
    const had = seen.get(key);
    if (!had) seen.set(key, { name, kind, vendor });
    else if (name !== name.toLowerCase() && had.name === had.name.toLowerCase()) had.name = name; };
  for (const [name] of stackNames?.vendors || []) add(name, 'Vendor', '');
  for (const [name, vendor] of stackNames?.products || []) add(name, 'Product', vendor);
  for (const c of Object.values(cveInfo)) for (const n of c.sys || []) { const [vendor, product] = n.split(' / '); add(vendor, 'Vendor', ''); if (product) add(product, 'Product', vendor); }
  const now = stackNow(), ix = aliases();
  const pool = items.filter(i => Stack.matches(i, cvesOf(i), { ...now, terms: [] }, ix, hayOf(i)));  // the exclusions and signals already set
  return [...seen.values()].map(x => ({ ...x, n: pool.filter(i => Stack.matched(hayOf(i), [x.name], ix).length).length }));
}
const countWith = change => { const st = { ...stackNow(), ...change }, ix = aliases(); return items.filter(i => Stack.matches(i, cvesOf(i), st, ix, hayOf(i))).length; };
const storiesN = n => `${n} ${plural(n, 'story', 'stories')}`;
// A signal added to a set: it replaces one of its own group (one CVSS threshold, one EPSS), and is never there twice.
const withSignalIn = (set, k) => { const g = Stack.SIGNALS[k].group; return [...set.filter(o => o !== k && (!g || Stack.SIGNALS[o].group !== g)), k]; };
const withSignal = k => withSignalIn(stackSignals, k);
const byCount = (a, b) => b.n - a.n || a.name.localeCompare(b.name);
// The menu's items: { kind: 'signal' | 'preset' | 'name' | 'keyword' | 'exclude' | 'open' | 'back' | 'head', ... }. Before
// typing: the presets and signals, then CVSS, EPSS, Vendors and Products to open. Typed: whatever contains it, those
// starting with it first, then the words as typed, to add or to exclude.
const stackMenu = { level: 'root' };
function stackSuggestions(q) {
  stackPool ??= namePool();
  const ql = q.trim().toLowerCase(), S = Stack.SIGNALS;
  const sig = k => ({ kind: 'signal', key: k, name: S[k].menu || S[k].name, n: countWith({ signals: withSignal(k) }) });
  const free = Object.keys(S).filter(k => !stackSignals.includes(k));
  const asName = x => ({ ...x, type: x.kind, kind: 'name' });
  if (ql) {
    const rank = name => (name.toLowerCase().startsWith(ql) ? 2 : name.toLowerCase().includes(ql) ? 1 : 0);
    const typed = q.trim().replace(/\s+/g, ' ').slice(0, Stack.MAX_TERM), same = stackPool.find(x => x.name.toLowerCase() === typed.toLowerCase());
    const word = same?.name || typed, used = inUse(word);
    // Signals and names ranked together, a name first on a tie: "trend" is Trend Micro before Trending.
    const found = [...stackPool.filter(x => rank(x.name)).map(asName), ...free.filter(k => rank(S[k].name)).map(sig)];
    const order = x => (x.kind === 'signal' ? 1 : 0), r = x => rank(x.kind === 'signal' ? S[x.key].name : x.name);
    return [...found.sort((a, b) => r(b) - r(a) || order(a) - order(b) || byCount(a, b)).slice(0, 60),
      ...(same || used ? [] : [{ kind: 'keyword', name: typed, n: countWith({ terms: [typed] }), rule: true }]),
      ...(used ? [] : [{ kind: 'exclude', name: word, n: countWith({ not: [...stackNot, word] }), rule: !!same }])];
  }
  const lv = stackMenu.level, back = { kind: 'back', name: 'Back' };
  if (lv === 'cvss' || lv === 'epss') return [back, ...Object.keys(S).filter(k => S[k].group === lv).map(k => ({ ...sig(k), on: stackSignals.includes(k) }))];
  if (lv === 'Vendor' || lv === 'Product') {
    const all = stackPool.filter(x => x.kind === lv), on = all.filter(x => x.n).sort(byCount), off = all.filter(x => !x.n).sort(byCount);
    return [back, ...(on.length ? [{ kind: 'head', name: 'With stories now' }] : []), ...on.map(asName),
      ...(off.length ? [{ kind: 'head', name: 'No stories now' }] : []), ...off.map(asName)];
  }
  const presets = Stack.PRESETS.filter(p => p.signals.some(k => !stackSignals.includes(k))).map(p => ({ kind: 'preset', key: p.key, name: p.name, sub: p.says, n: countWith({ signals: p.signals.reduce((all, k) => withSignalIn(all, k), stackSignals) }) }));
  return [...presets, ...free.filter(k => !S[k].group).map(sig).map((x, k) => (k === 0 && presets.length ? { ...x, rule: true } : x)),
    { kind: 'open', level: 'cvss', name: 'CVSS', meta: 'Severity' }, { kind: 'open', level: 'epss', name: 'EPSS', meta: 'Likelihood' },
    { kind: 'open', level: 'Vendor', name: 'Vendors', meta: `${stackPool.filter(x => x.kind === 'Vendor').length} vendors`, rule: true },
    { kind: 'open', level: 'Product', name: 'Products', meta: `${stackPool.filter(x => x.kind === 'Product').length} products` }];
}
const stackSuggest = { list: [], at: -1 };
function showSuggestions(input) {
  const ul = $('stack-suggest');
  if (!ul) return;
  if (!stackNames) loadStackNames().then(() => { if (document.activeElement === input) showSuggestions(input); });  // again, with every name
  const q = input.value, ql = q.trim().toLowerCase();
  if (ql) stackMenu.level = 'root';
  stackSuggest.list = stackSuggestions(q); stackSuggest.at = ql ? 0 : -1;  // typed: the best match is chosen, so Enter takes it
  const mark = name => { const i = ql ? name.toLowerCase().indexOf(ql) : -1;
    return i < 0 ? esc(name) : `${esc(name.slice(0, i))}<b>${esc(name.slice(i, i + ql.length))}</b>${esc(name.slice(i + ql.length))}`; };
  // One line each: the name (a product's vendor after it, a typed match's kind), then the stories picking it shows, or where it leads.
  const sub = x => x.kind === 'keyword' ? 'Matches headlines and products' : x.kind === 'exclude' ? 'Hide stories that mention it' : x.kind === 'preset' ? x.sub
    : x.kind === 'signal' ? (ql ? 'Filter' : Stack.SIGNALS[x.key].hint || '') : x.kind === 'name' ? (x.type === 'Product' ? x.vendor : ql ? 'Vendor' : '') : '';
  const label = x => x.kind === 'back' ? `‹ ${esc(x.name)}` : x.kind === 'keyword' ? `Add “${esc(x.name)}”` : x.kind === 'exclude' ? `Exclude “${esc(x.name)}”` : mark(x.name);
  const right = x => x.on ? 'Selected ✓' : x.kind === 'open' ? `${esc(x.meta)}<span class="chev">›</span>` : x.kind === 'back' || x.kind === 'exclude' ? ''
    : x.n ? esc(storiesN(x.n)) : x.kind === 'keyword' || x.kind === 'signal' || x.kind === 'preset' ? 'None now' : '';
  let head = '';  // the heading a row sits under, read with the row ("With stories now")
  ul.innerHTML = stackSuggest.list.map((x, n) => x.kind === 'head' ? `<li class="head" role="presentation" id="${head = `stack-head-${n}`}">${esc(x.name)}</li>`
    : `<li role="option" id="stack-opt-${n}" data-n="${n}"${head ? ` aria-describedby="${head}"` : ''} aria-selected="false" class="${x.kind}${x.rule ? ' rule' : ''}${x.n === 0 ? ' none' : ''}"><span class="nm">${label(x)}${sub(x) ? ` <span class="sub">${esc(sub(x))}</span>` : ''}</span><span class="meta">${right(x)}</span></li>`).join('');
  const open = stackSuggest.list.length > 0;
  ul.hidden = !open; input.setAttribute('aria-expanded', String(open)); input.removeAttribute('aria-activedescendant');
  ul.scrollTop = 0;
  if (stackSuggest.at >= 0 && open) { ul.children[0].setAttribute('aria-selected', 'true'); input.setAttribute('aria-activedescendant', 'stack-opt-0'); }
}
// A picked item goes in (a name, the words typed, a signal, a preset's signals, an exclusion); Vendors, Products, CVSS and
// EPSS open; All goes back.
function pickSuggestion(input, x) {
  if (x.kind === 'open' || x.kind === 'back') { stackMenu.level = x.kind === 'open' ? x.level : 'root'; showSuggestions(input);
    if (x.kind === 'open') chooseSuggestion(input, stackSuggest.list.findIndex(o => o.kind !== 'back' && o.kind !== 'head')); sayQuietly(x.kind === 'open' ? `${x.name}, ${stackSuggest.list.filter(o => o.kind !== 'head' && o.kind !== 'back').length} options` : 'Back'); return; }
  const S = Stack.SIGNALS;
  if (x.kind === 'signal') { const on = stackSignals.includes(x.key); setStack({ signals: on ? stackSignals.filter(k => k !== x.key) : withSignal(x.key) }); say(on ? `Removed the ${S[x.key].name} filter` : `Added the ${S[x.key].name} filter`); }
  else if (x.kind === 'preset') { const p = Stack.PRESETS.find(o => o.key === x.key); setStack({ signals: p.signals.reduce((all, k) => withSignalIn(all, k), stackSignals) }); say(`Added ${p.name}: ${p.says}`); }
  else if (x.kind === 'exclude') { if (stackNot.length >= Stack.MAX) say(`You can exclude up to ${Stack.MAX} names`); else { setStack({ not: [...stackNot, x.name.slice(0, Stack.MAX_TERM)] }); say(`Hiding stories about ${x.name}`); } }
  else addTerms([x.name]);
  focusField();
}
const say = text => { $('status').textContent = text; };
// What #status says is shown for a moment too (#toast), but for a menu's own announcements and copies that confirm in place.
let quietStatus = false;
const sayQuietly = text => { quietStatus = true; $('status').textContent = text; };
// A copy confirms on the control that made it: it reads Copied (or shows a check) for a moment, at its own width. The
// toast would sit under the list, far from the control, and behind Settings, a modal.
function showCopied(b, html = 'Copied') {
  if (b.copied == null) { b.copied = b.innerHTML; b.style.minWidth = `${b.offsetWidth}px`; }
  b.innerHTML = html; b.classList.add('done');
  clearTimeout(b.copiedTimer);
  b.copiedTimer = setTimeout(() => { b.innerHTML = b.copied; b.copied = null; b.style.minWidth = ''; b.classList.remove('done'); }, 1600);
}
let toastTimer;
new MutationObserver(() => {
  if (quietStatus) { quietStatus = false; return; }
  const t = $('toast'), text = $('status').textContent;
  if (!text) return;
  // Centered under the list column on a desktop, not across the list and the reader; a phone's list is the screen.
  const col = $('col').getBoundingClientRect();
  t.style.left = phone.matches ? '' : `${Math.round(col.left + col.width / 2)}px`;
  t.textContent = text; t.hidden = false; requestAnimationFrame(() => t.classList.add('on'));
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.classList.remove('on'); toastTimer = setTimeout(() => { t.hidden = true; }, 200); }, 2500);
}).observe($('status'), { childList: true, characterData: true, subtree: true });
// Names in, each once and as spelled, up to Stack.MAX; says what went in and what didn't fit. Returns those added.
function addTerms(names) {
  const add = [];
  for (const raw of names) { const t = raw.trim().replace(/\s+/g, ' ').slice(0, Stack.MAX_TERM); if (t && !inUse(t) && !add.some(a => nameKey(a) === nameKey(t))) add.push(t); }
  const room = add.slice(0, Math.max(0, Stack.MAX - stack.length)), left = add.length - room.length;
  if (room.length) { stackNewest = room.at(-1); setStack({ terms: [...stack, ...room] }); }
  say([room.length && (room.length === 1 ? `Added ${room[0]} to Exposure` : `Added ${room.length} names to Exposure`),
    left && `${left} more didn\u2019t fit: Exposure can hold up to ${Stack.MAX} names`].filter(Boolean).join('. '));
  return room;
}
// One row chosen, as the arrow keys choose it: the first option of a submenu just opened.
function chooseSuggestion(input, k) {
  const ul = $('stack-suggest');
  if (!ul || k < 0) return;
  stackSuggest.at = k;
  ul.querySelectorAll('li').forEach((li, i) => li.setAttribute('aria-selected', String(i === k)));
  input.setAttribute('aria-activedescendant', `stack-opt-${k}`);
}
function moveSuggestion(input, by) {
  const ul = $('stack-suggest'), n = stackSuggest.list.length;
  if (!ul || ul.hidden || !n) return;
  let next = stackSuggest.at + by;  // past either end: back to the field (-1), then round; headings are skipped
  for (;;) { next = next >= n ? -1 : next < -1 ? n - 1 : next; if (next < 0 || stackSuggest.list[next].kind !== 'head') break; next += by; }
  stackSuggest.at = next;
  ul.querySelectorAll('li').forEach((li, i) => li.setAttribute('aria-selected', String(i === stackSuggest.at)));
  if (stackSuggest.at >= 0) { input.setAttribute('aria-activedescendant', `stack-opt-${stackSuggest.at}`); ul.children[stackSuggest.at].scrollIntoView({ block: 'nearest' }); }
  else input.removeAttribute('aria-activedescendant');
}
// Closed, the menu opens at the top again.
const hideSuggestions = input => { const ul = $('stack-suggest'); if (ul) ul.hidden = true; stackMenu.level = 'root'; input?.setAttribute('aria-expanded', 'false'); input?.removeAttribute('aria-activedescendant'); };
// A change to any part; from: a synced [terms, when, { not, signals }], taken as it is.
function setStack(change, from) {
  ({ terms: stack = stack, not: stackNot = stackNot, signals: stackSignals = stackSignals } = change);
  stackAt = from ? from[1] : Date.now(); stackPool = null; stackMenu.level = 'root';
  if (!from && syncOn) { stackPending = true; queuePush(); }
  saveStack();
  stackMemo.clear(); viaMemo.clear();
  needAliases();
  renderFilters();
  renderItems(true);
  refreshRead();
}
const fromSync = s => ({ terms: s[0], not: s[2]?.not || [], signals: (s[2]?.signals || []).filter(Stack.isSignal) });
$('items').addEventListener('input', e => { if (e.target.matches('.stack-add input')) showSuggestions(e.target); });
// After a pick or a removal, focus goes back to the field with the menu closed: one pick is often all there is. A click on
// the field, typing or the arrow keys open it again.
let quietFocus = false;
const focusField = () => { const input = $('items').querySelector('.stack-add input');
  if (!input) return;
  quietFocus = true; input.focus(); quietFocus = false;
  input.value = ''; hideSuggestions(input);
};
// The field redrawn while the reader types in it: focus back, and the menu for what's there, without the focus opening it.
const keepTyping = () => { const input = $('items').querySelector('.stack-add input');
  if (!input) return;
  quietFocus = true; input.focus(); quietFocus = false;
  if (input.value) showSuggestions(input);
};
$('items').addEventListener('focusin', e => { if (e.target.matches('.stack-add input') && !quietFocus) showSuggestions(e.target); });
$('items').addEventListener('click', e => { if (e.target.matches('.stack-add input') && $('stack-suggest').hidden) showSuggestions(e.target); });
$('items').addEventListener('focusout', e => { if (e.target.matches('.stack-add input')) hideSuggestions(e.target); });
// A pasted list (a line, comma or semicolon between names) adds them all, each spelled as the menu has it where it has it.
$('items').addEventListener('paste', e => {
  if (!e.target.matches('.stack-add input')) return;
  const names = (e.clipboardData?.getData('text') || '').split(/[\n,;]+/).map(s => s.trim()).filter(Boolean);
  if (names.length < 2) return;
  e.preventDefault();
  loadStackNames().then(() => { stackPool ??= namePool(); addTerms(names.map(n => stackPool.find(x => nameKey(x.name) === nameKey(n))?.name || n)); focusField(); });
});
$('items').addEventListener('keydown', e => {
  if (!e.target.matches('.stack-add input')) return;
  const open = !$('stack-suggest').hidden, at = stackSuggest.list[stackSuggest.at];
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault();
    if (!open) showSuggestions(e.target);
    moveSuggestion(e.target, e.key === 'ArrowDown' ? 1 : -1);
  } else if (e.key === 'ArrowRight' && open && at?.kind === 'open') { e.preventDefault(); pickSuggestion(e.target, at); }  // into the list the row's › points to
  else if ((e.key === 'ArrowLeft' || (e.key === 'Backspace' && !e.target.value)) && open && stackMenu.level !== 'root') { e.preventDefault(); pickSuggestion(e.target, { kind: 'back' }); }
  else if (e.key === 'Escape' && open && stackMenu.level !== 'root' && !e.target.value) { e.preventDefault(); e.stopPropagation(); pickSuggestion(e.target, { kind: 'back' }); }  // up a level first
  else if (e.key === 'Escape' && (e.target.value || open)) { e.preventDefault(); e.stopPropagation(); e.target.value = ''; hideSuggestions(e.target); }  // Esc clears what's typed with the menu
  else if (e.key === 'Enter' && stackSuggest.at >= 0 && !$('stack-suggest').hidden) { e.preventDefault(); pickSuggestion(e.target, stackSuggest.list[stackSuggest.at]); }
}, true);
// A row is picked on click, so a finger that starts scrolling the menu doesn't pick the row it lands on; pressing a row
// doesn't take focus from the field.
$('items').addEventListener('pointerdown', e => { if (e.target.closest('#stack-suggest li')) e.preventDefault(); });
$('items').addEventListener('click', e => {
  const li = e.target.closest('#stack-suggest li');
  if (li?.dataset.n) pickSuggestion($('items').querySelector('.stack-add input'), stackSuggest.list[+li.dataset.n]);
});
$('items').addEventListener('submit', e => {  // Enter with nothing chosen: the words as typed
  const form = e.target.closest('.stack-add');
  if (!form) return;
  e.preventDefault();
  addTerms([form.term.value]);
  focusField();
});
// Watch on a CVE page's affected system: added, and the row says so.
document.addEventListener('click', e => {
  const w = e.target.closest('button[data-watch]');
  if (!w) return;
  addTerms([w.dataset.watch]);
  if (!sysInStack(w.dataset.watch)) return;  // full: addTerms said so
  const all = document.querySelectorAll(`button[data-watch="${CSS.escape(w.dataset.watch)}"]`);
  all.forEach(b => b.outerHTML = '<span class="mine" tabindex="-1">In Exposure</span>');
  document.querySelector('.cve-page .mine[tabindex]')?.focus();
});
$('items').addEventListener('click', e => {
  const b = e.target.closest('[data-unstack], [data-unnot], [data-unsignal], [data-try], .stack-feed, .stack-more');
  if (!b) return;
  if (b.matches('.stack-more')) {  // only the sentence is redrawn, so the stories and anything typed stay
    localStorage.setItem('stackOpen', (stackOpen = !stackOpen) ? '1' : '0');
    const p = b.closest('.stack-chips');
    p.innerHTML = stackSentence(); p.querySelector('.stack-more').focus();
    return;
  }
  if (b.dataset.try) { addTerms([b.dataset.try]); focusField(); return; }
  if (b.matches('.stack-feed')) {
    const url = new URL(`/stack-feed?${Stack.toQuery(stackNow())}`, location.href).href;
    // Copied, or, where the browser won't, the link in a field to copy by hand.
    (navigator.clipboard ? navigator.clipboard.writeText(url) : Promise.reject()).then(() => { sayQuietly('Feed link copied'); showCopied(b); }, () => {
      b.closest('.stack-foot').insertAdjacentHTML('beforeend', `<input class="stack-feed-url" readonly aria-label="Feed link" value="${esc(url)}">`);
      const f = b.closest('.stack-foot').querySelector('.stack-feed-url'); f.focus(); f.select(); b.remove(); say('Copy the feed link from the field');
    });
    return;
  }
  if (b.dataset.unstack) { setStack({ terms: stack.filter(t => t !== b.dataset.unstack) }); say(`Removed ${b.dataset.unstack} from Exposure`); }
  else if (b.dataset.unnot) { setStack({ not: stackNot.filter(t => t !== b.dataset.unnot) }); say(`Showing stories about ${b.dataset.unnot} again`); }
  else { setStack({ signals: stackSignals.filter(k => k !== b.dataset.unsignal) }); say(`Removed the ${Stack.SIGNALS[b.dataset.unsignal].name} filter`); }
  focusField();
});
const STACK_MARK = `<span class="card-stack">${STACK_ICON}<span class="sr-only">In Exposure</span></span>`;
const TRACKED_MARK = '<span class="card-tracked"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 4 6v6c0 4.5 3.4 8.3 8 9 4.6-.7 8-4.5 8-9V6z"/></svg><span class="sr-only">On a tracked CVE</span></span>';
const SAVED_MARK = '<span class="card-saved"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 3h12v18l-6-4.5L6 21z"/></svg><span class="sr-only">Saved</span></span>';
// A sync or another tab changes only which stories are read, never which are listed, so the rows stay: rebuilding them would
// abort every icon still loading and fetch it again.
const refreshRead = () => $('items').querySelectorAll('a.card').forEach(a => {
  a.classList.toggle('read', a.dataset.cve ? !cveUnread(a.dataset.cve) : isRead(a.getAttribute('href')));  // Tracked's rows are CVEs, unread by their own rule
  a.classList.toggle('saved', isSaved(a.getAttribute('href')));
  const i = storyOf(a.getAttribute('href'));
  if (i) { a.classList.toggle('tracked', tracksStory(i)); a.classList.toggle('in-stack', marked(i)); }
});
const refreshAges = () => document.querySelectorAll('a.card').forEach(a => {
  const i = storyOf(a.getAttribute('href')), t = a.querySelector('.card-age');
  if (i && t) t.textContent = age(i);
});

function highlight(text, q) {
  if (!q) return esc(text);
  // Split the raw text, then escape each piece, so a <mark> never lands inside an entity like &#39;.
  const re = new RegExp(`(${q.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')})`, 'gi');
  return text.split(re).map((part, n) => n % 2 ? `<mark>${esc(part)}</mark>` : esc(part)).join('');
}

const SEC_LISTS = ['exploited', 'tracked', 'stack'];
const CHEVRON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>';
const EDITION_ICON = '<svg viewBox="0 0 24 24"><path d="M5 4h11a2 2 0 0 1 2 2v13a1 1 0 0 0 2 0V9"/><path d="M5 4v15a1 1 0 0 0 1 1h13"/><path d="M8 8h6M8 12h6M8 16h4"/></svg>';
// Each list's icon: the sidebar's, and above the list's name in the empty pane.
// Each topic's icon (Lucide: sparkles, server, code-xml, lock, scale, circle-ellipsis), in the topic's color: the color says
// which topic, the icon what it covers. A lock for Security, since Tracked has the shield. Security's lists and the lists
// above the topics stay gray: color means a topic. The Weekly Upshot's section headings draw the same icons (topicMask).
const TOPIC_ICONS = {
  ai: '<path d="M11.017 2.814a1 1 0 0 1 1.966 0l1.051 5.558a2 2 0 0 0 1.594 1.594l5.558 1.051a1 1 0 0 1 0 1.966l-5.558 1.051a2 2 0 0 0-1.594 1.594l-1.051 5.558a1 1 0 0 1-1.966 0l-1.051-5.558a2 2 0 0 0-1.594-1.594l-5.558-1.051a1 1 0 0 1 0-1.966l5.558-1.051a2 2 0 0 0 1.594-1.594z"/><path d="M20 2v4"/><path d="M22 4h-4"/><circle cx="4" cy="20" r="2"/>',
  infrastructure: '<rect width="20" height="8" x="2" y="2" rx="2" ry="2"/><rect width="20" height="8" x="2" y="14" rx="2" ry="2"/><path d="M6 6h.01"/><path d="M6 18h.01"/>',
  engineering: '<path d="m18 16 4-4-4-4"/><path d="m6 8-4 4 4 4"/><path d="m14.5 4-5 16"/>',
  security: '<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
  regulation: '<path d="M12 3v18"/><path d="m19 8 3 8a5 5 0 0 1-6 0zV7"/><path d="M3 7h1a17 17 0 0 0 8-2 17 17 0 0 0 8 2h1"/><path d="m5 8 3 8a5 5 0 0 1-6 0zV7"/><path d="M7 21h10"/>',
  other: '<circle cx="12" cy="12" r="10"/><path d="M17 12h.01"/><path d="M12 12h.01"/><path d="M7 12h.01"/>',
};
const topicMark = c => `<svg class="t-ico" viewBox="0 0 24 24" style="color:var(--cat-${c})" aria-hidden="true">${TOPIC_ICONS[c] || TOPIC_ICONS.other}</svg>`;
// The icon as a mask for the frame's CSS, where markup can't change (edition.js draws the headings, and Listen reads them).
const topicMask = c => `url("data:image/svg+xml,${encodeURIComponent(`<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='#000' stroke-width='1.75' stroke-linecap='round' stroke-linejoin='round'>${TOPIC_ICONS[c]}</svg>`)}")`;
const MARKS = {
  all: '<svg viewBox="0 0 24 24"><path d="M4 6h16M4 12h16M4 18h10"/></svg>',
  weekly: EDITION_ICON,
  essentials: '<svg viewBox="0 0 24 24"><path d="m12 3 2.7 5.6 6.1.9-4.4 4.3 1 6.1-5.4-2.9-5.4 2.9 1-6.1-4.4-4.3 6.1-.9z"/></svg>',
  later: '<svg viewBox="0 0 24 24"><path d="M6 3h12v18l-6-4.5L6 21z"/></svg>',
  exploited: '<svg viewBox="0 0 24 24"><path d="M12 4 2.5 20h19z"/><path d="M12 10v4M12 17h.01"/></svg>',
  tracked: '<svg viewBox="0 0 24 24"><path d="M12 3 4 6v6c0 4.5 3.4 8.3 8 9 4.6-.7 8-4.5 8-9V6z"/></svg>',
  stack: STACK_ICON,
};
function renderFilters() {
  // Unread stories, as in a feed reader: the counts go down as you read. Topics with stories stay listed at 0.
  // Each counts what its list shows, so what Settings leaves out isn't counted.
  const counts = {}, unread = {}, unreadAll = items.filter(i => inList(i, 'all') && isUnread(i)).length;
  for (const i of items) {
    counts[cat(i.category)] = (counts[cat(i.category)] || 0) + 1;
    if (isUnread(i) && inList(i, cat(i.category))) unread[cat(i.category)] = (unread[cat(i.category)] || 0) + 1;
  }
  const unreadPicks = items.filter(i => inList(i, 'essentials') && isUnread(i)).length;
  const btn = (f, n, mark, note = '') => `<button class="filter-btn${filter === f ? ' active' : ''}" data-f="${f}" aria-pressed="${filter === f}">` +
    `<span class="f-mark" aria-hidden="true">${mark}</span><span class="f-name">${label(f)}</span>${note || (n ? `<span class="f-count">${n}<span class="sr-only"> unread</span></span>` : '')}</button>`;
  const saved = items.filter(i => isSaved(i.url)).length + goneStories().length;
  const focused = $('filters').contains(document.activeElement) && document.activeElement.dataset.f;  // the buttons are redrawn: focus goes to the new one
  // Security's own lists sit under it, folded away or not as the reader left them, and open while one of them shows.
  // Each can be turned off in Settings, and stays while it shows.
  const shows = f => !off.has(f) || filter === f;
  const secLists = (exists('exploited') && shows('exploited') ? btn('exploited', items.filter(i => inList(i, 'exploited') && isUnread(i)).length, MARKS.exploited) : '') +
    (shows('tracked') ? btn('tracked', trackedIds().filter(cveUnread).length, MARKS.tracked) : '') +
    (shows('stack') ? btn('stack', items.filter(i => inList(i, 'stack') && isUnread(i)).length, MARKS.stack) : '');
  const secOpen = localStorage.getItem('secFold') !== '1' || SEC_LISTS.includes(filter);
  const security = n => `<div class="f-parent">${btn('security', 0, topicMark('security'), n ? `<span class="sr-only">, ${n} unread</span>` : '')}`
    + `<button type="button" class="f-fold" aria-expanded="${secOpen}" aria-controls="f-sec" aria-label="Security’s lists">${CHEVRON}</button>${n ? `<span class="f-count" aria-hidden="true">${n}</span>` : ''}</div>`
    + `<div class="f-sub" id="f-sec" role="group" aria-label="Security’s lists"${secOpen ? '' : ' hidden'}>${secLists}</div>`;
  $('filters').innerHTML = btn('all', unreadAll, MARKS.all) +
    // The Weekly Upshot, under All: the week before, each Monday. Counts editions not yet opened.
    (editions.length ? btn('weekly', editions.filter(e => !isRead(e.url)).length, MARKS.weekly) : '') +
    (picks.size ? btn('essentials', unreadPicks, MARKS.essentials) : '') +
    // Read later counts what's saved, read or not: it empties as stories are unsaved, not as they're read. Always listed:
    // it's the reader's own list, not one the news fills, and the bookmark in the reader is otherwise all that tells of it.
    btn('later', 0, MARKS.later,
      saved ? `<span class="f-count">${saved}<span class="sr-only"> saved</span></span>` : '') +
    // A topic turned off in Settings leaves, unless it's the list showing. With Security off, its lists that are on stand alone.
    '<h2 class="f-head">Topics</h2>' + Object.keys(CATS).filter(c => (counts[c] || filter === c || c === 'security') && (shows(c) || c === 'security'))
      .map(c => c === 'security' ? (shows('security') ? security(unread[c] || 0) : secLists) : btn(c, unread[c] || 0, topicMark(c))).join('');
  if (focused) $('filters').querySelector(`[data-f="${focused}"]`)?.focus();
  $('list-label').textContent = label(filter);  // phones: the list's name above it, so a filter never makes stories look missing
  syncIntro();
  syncReadAll();
  // The unread count in the tab, as mail and feed readers have it: it rises when a build lands while the tab is open.
  setTitle(unreadAll);
  // The same count on an installed app's icon, where the system draws one (Chrome and Edge on a computer); 0 clears it.
  // Elsewhere it does nothing or refuses (iOS without notification permission, which Upshot doesn't ask for).
  navigator.setAppBadge?.(unreadAll).catch(() => {});
  syncTopicUrl();
}
// The list showing is in the address (/?topic=security), so it can be bookmarked and reloaded into. A phone's topics page
// shows no list, so its address has none.
function syncTopicUrl() {
  const search = filter === 'all' || (phone.matches && document.body.classList.contains('home')) ? '' : '?topic=' + filter;
  if (search !== location.search) history.replaceState(history.state, '', location.pathname + search + location.hash);
}

// Hide read stories, a switch in the menu kept on this device, as mail apps and NetNewsWire have it. A story read while the
// list shows stays in it until the list is drawn afresh, so reading never pulls rows out from under you. Read later ignores
// it: a story is saved from the reader, so it's always read.
let hideRead = localStorage.getItem('hideRead') === '1';
const held = new Set();
const hidesRead = () => hideRead && filter !== 'later';
// Phones search in the list itself, as Feedbin does (openSearch): `query` narrows it, within the list showing while
// `scoped` (the chip), or across every story. Read stories stay in: a search is for finding one.
let query = '', scoped = false;
// A search finds words that start with what's typed ("aws" finds AWS, not "flaws"); a CVE finds the stories that name it.
const startsWord = (text, q) => { for (let k = text.indexOf(q); k >= 0; k = text.indexOf(q, k + 1)) if (k === 0 || !/[\p{L}\p{N}]/u.test(text[k - 1])) return true; return false; };
const restText = i => `${i.summary} ${(i.tldr || []).join(' ')} ${i.publisher} ${domain(i.url)} ${(i.cves || []).join(' ')}`.toLowerCase();
const searchHit = (i, ql) => startsWord(i.title.toLowerCase(), ql) || startsWord(restText(i), ql);
// More of the list: the next rows are added under the ones showing.
function showMore(to) { const from = limit; limit = to; renderPage(from); }
function renderItems(keepLimit) {
  if (!keepLimit) { limit = PAGE; held.clear(); barBack(); }
  if (unveiledFor !== filter) unveiledFor = null;  // "Show them" lasts while its list does
  if (filter === 'tracked' && !query) return renderTracked();
  if (filter === 'weekly' && !query) return renderWeekly();
  const ql = query.toLowerCase();
  const pool = filter === 'later' && (!ql || scoped) ? [...items, ...goneStories()] : items;  // saves that left the site: Read later only
  shown = ql ? pool.filter(i => (i.gone || listHas(i, scoped ? filter : 'all')) && searchHit(i, ql))  // search finds what Settings hides, labeled (cardHtml)
    : pool.filter(i => i.gone || (inList(i, filter) && (!hidesRead() || isUnread(i) || held.has(i.url) || i.url === readerFor)));
  if (filter === 'stack' && !ql) shown = [...shown.filter(i => !viaOnly(i)), ...shown.filter(viaOnly)];  // direct matches lead
  renderPage();
}
function setHideRead(on, fromSync = false) {
  hideRead = on;
  localStorage.setItem('hideRead', on ? '1' : '0');
  drawSettings();
  // The first row in view that stays keeps its place on screen, so hiding read stories doesn't lose it.
  const sc = scroller(), top = $('col').getBoundingClientRect().top;
  const kept = [...$('items').querySelectorAll('a.card')].find(a => a.getBoundingClientRect().bottom > Math.max(top, 0) && (!on || !a.classList.contains('read')));
  const href = kept?.getAttribute('href'), was = kept?.getBoundingClientRect().top;
  renderItems();
  const again = href && cardFor(href);
  if (again) sc.scrollTop += again.getBoundingClientRect().top - was;
  if (fromSync) return;
  $('status').textContent = on ? 'Read stories hidden' : 'Read stories shown';
  notePref('hideRead');
}
document.addEventListener('click', e => { if (e.target.closest('.show-read')) setHideRead(false); });
document.addEventListener('click', e => { if (e.target.closest('.show-veiled')) { unveiledFor = filter; renderItems(true); } });

// Renders the first `limit` matches; the sentinel below the list raises it as you scroll. `from`: the rows before it are
// already there and stay (showMore), so the row that has focus keeps it and nothing above moves.
// The CVE page's Highlight events menu closes when the page scrolls, rather than ride under the reader's bar.
document.addEventListener('scroll', e => { if (e.target.classList?.contains('cve-page')) e.target.querySelector('details.hl[open]')?.removeAttribute('open'); }, { capture: true, passive: true });
// Under a story that names a CVE, the latest change in the flaw's standing (cves.py `status`: exploitation, a fix or advisory,
// a score) when it came after the story ("Added to CISA's KEV list"), in the timeline's color, so a flaw that moved on
// since shows without opening it. More coverage isn't a change, and one before the story is in it, so then there's no line.
function cveSince(i) {
  const at = arrived(i);
  const news = (i.cves || []).map(id => cveInfo[id]?.status && { g: cveInfo[id].status[0], t: cveInfo[id].status[1], when: cveInfo[id].status[2] })
    .filter(e => e && Date.parse(e.when.length > 10 ? e.when : `${e.when}T12:00:00Z`) > at).sort((a, b) => b.when.localeCompare(a.when))[0];
  return news ? `<div class="cve-last" data-g="${esc(news.g)}"><span class="cve-dot" aria-hidden="true"></span><span class="cve-what">${esc(news.t)}</span></div>` : '';  // no age of its own: the row has one, the CVE's timeline the rest
}
// A CVE ID kept on one line ("CVE-2026-" / "145693" reads as two things); for text already escaped.
const wholeCves = html => html.replace(/CVE-\d{4}-\d{4,}/g, '<span class="nw">$&</span>');
// A headline's word-final f, given room before the next word: Domaine Display's f reaches 0.11em past its own width, and the font
// has no kerning for f and a space, so "spoof 100" or "of the" all but touch. The gap shows only in Domaine (the frame's .f-gap).
const fGaps = html => html.replace(/f(?=[ \u00a0])/g, 'f<span class="f-gap"></span>');
// A story's row, as every list draws it.
function cardHtml(i) {
  const ess = picks.has(i.url), why = filter === 'essentials' && picks.get(i.url), preview = why || i.summary;
  return `
    <a class="card${isRead(i.url) ? ' read' : ''}${isSaved(i.url) ? ' saved' : ''}${tracksStory(i) ? ' tracked' : ''}${marked(i) ? ' in-stack' : ''}${ess ? ' essential' : ''}" href="${esc(i.url)}" target="_blank" rel="noopener"${i.url === currentUrl() ? ' aria-current="true"' : ''}>
      ${iconHtml(i.publisher)}
      <div class="card-body">
        <div class="card-title">${wholeCves(highlight(i.title, query))}</div>
        <div class="card-meta"><span class="card-src">${esc(source(i))}</span>${label1(i, ess)}</div>
        ${preview ? `<div class="card-sum${why ? ' full' : ''}">${why ? '<b>What to do: </b>' : ''}${wholeCves(esc(preview))}</div>` : ''}
        ${cveSince(i)}
        <div class="card-foot">${ageHtml(i)}${query && !i.gone && veil(i) ? `<span class="card-veil">${veil(i) === 'Muted' ? 'Muted' : `Hidden · ${esc(veil(i))}`}</span>` : ''}${STACK_MARK}${filter === 'stack' && inStack(i) ? stackFoot(i) : ''}${TRACKED_MARK}${SAVED_MARK}</div>
      </div>
    </a>`;
}
function renderPage(from = 0) {
  if (filter !== 'stack') stackNewest = null;
  const viaHead = (i, at) => filter === 'stack' && !query && viaOnly(i) && (at === 0 || !viaOnly(shown[at - 1]))
    ? `${at === 0 ? '<p class="via-none">No stories name these directly right now.</p>' : ''}<h3 class="via-head">Through components<span>Flaws in another vendor’s software these products carry</span></h3>` : '';
  // A heading wherever the publish day changes (and again after Exposure's divider); none in search results.
  const dayHead = (i, at, restart) => { if (query) return ''; const d = dayLabel(storyDay(i)); return restart || at === 0 || dayLabel(storyDay(shown[at - 1])) !== d ? `<h2 class="day-head">${d}</h2>` : ''; };
  // The line under the last story that arrived since the visit before this one, when older ones follow.
  const regrouped = filter === 'stack';  // not in date order: no single place to mark
  const newUpTo = !query && !regrouped && lastVisit && reads('v') ? shown.reduce((n, i, k) => (arrived(i) > lastVisit ? k + 1 : n), 0) : 0;
  const visitLine = at => (newUpTo && at === newUpTo && at < shown.length
    ? `<p class="visit-line"><span>Your last visit</span><time>${esc(new Date(lastVisit).toLocaleString('en-US', { weekday: 'short', hour: 'numeric', minute: '2-digit' }))}</time></p>` : '');
  const rows = shown.slice(from, limit).map((i, k) => { const at = from + k, via = viaHead(i, at);
    return visitLine(at) + via + dayHead(i, at, !!via) + cardHtml(i); }).join('');
  // Day headings, no counts: each story still says how old it is, and the sidebar says which list it is.
  const note = $('items').querySelector('.later-note');  // stays under the rows
  if (from) note ? note.insertAdjacentHTML('beforebegin', rows) : $('items').insertAdjacentHTML('beforeend', rows);
  const typed = $('items').querySelector('.stack-add input')?.value;  // a redraw (the names arriving, a sync) keeps what's typed
  if (!from) $('items').innerHTML = (filter === 'stack' && !query ? stackEditor() : '') + (shown.length ? rows : filter === 'later' && !query ? laterEmpty()
    : `<p class="empty">${query ? `No stories match “${esc(query)}”${scoped ? ` in ${esc(label(filter))}. <button type="button" class="sync-link-btn search-all">Search all stories</button>` : '.'}`
      : filter === 'stack' && !stackSet() ? 'Add the vendors and products you run, or paste a list of them, and the security stories about them collect here. A filter such as Exploited narrows them.'
      : filter === 'stack' && !items.some(inStack) ? 'No stories match right now.'
      : hidesRead() && items.some(i => inList(i, filter)) ? 'No unread stories here. Read stories are hidden. <button type="button" class="sync-link-btn show-read">Show them</button>' : 'Nothing in this list right now.'}</p>`);
  // Without sync, saves stay in this browser: said once, under the list, rather than on every save. showSync hides it once syncing.
  if (!from && filter === 'later' && !query) $('items').insertAdjacentHTML('beforeend', `<p class="later-note"${syncOn ? ' hidden' : ''}>Saved on this device only. <button type="button" class="sync-link-btn">Turn on sync</button> to see them on your other devices.</p>`);
  const field = !from && typed && $('items').querySelector('.stack-add input');
  if (field) field.value = typed;
  $('items').removeAttribute('aria-busy');
  syncReadAll(); placeMore();
  if (generatedAt) showUpdated();  // the feed was just redrawn, and its "Updated" with it
  io.unobserve($('sentinel'));
  io.observe($('sentinel'));
  const ended = shown.length && limit >= shown.length && !query;  // a search's results just stop
  // Where the list ends, what Settings left out of it, with a way to see them here.
  const left = query || !(limit >= shown.length) ? 0 : items.filter(i => veiledIn(i, filter) && listHas(i, filter) && (!hidesRead() || isUnread(i))).length;
  $('veil-note').hidden = !left;
  if (left) $('veil-note').innerHTML = `${left} ${filter === 'essentials' ? plural(left, 'essential is', 'essentials are') : plural(left, 'story is', 'stories are')} hidden by your settings. <button type="button" class="sync-link-btn show-veiled">Show ${plural(left, 'it', 'them')}</button>`;
  syncEnd(ended || !!left, limit >= shown.length);
  $('end-msg').textContent = '';
  $('hidden-note').hidden = !(!query && hidesRead() && items.filter(i => inList(i, filter)).length > shown.length);  // say so where the list ends
  if (ended) {
    const n = shown.length, what = listNoun(n);
    const oldest = items.reduce((o, i) => (i.date < o ? i.date : o), items[0].date);  // the real span, from the oldest story kept
    const since = new Date(`${oldest}T12:00:00Z`).toLocaleDateString('en-US', { month: 'long', day: 'numeric', timeZone: 'UTC' });
    const scope = filter === 'all' ? ` since ${since}`
      : filter === 'essentials' && weekly?.window_start ? ` from ${weekRange(weekly)}` : filter === 'exploited' ? ` from the last ${EXPLOITED_DAYS} days` : '';
    $('end-msg').textContent = `That\u2019s ${n === 1 ? 'the only' : `all ${n}`} ${hidesRead() ? 'unread ' : ''}${what}${scope}.`;
  }
}

// "Nov 3 – 9" or "Oct 29 – Nov 4": the picks come from a rolling seven days, not a calendar week.
function weekRange(w) {
  return new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' })
    .formatRange(new Date(w.window_start + 'T12:00:00Z'), new Date(w.window_end + 'T12:00:00Z'));
}
// The week's essentials: their own entry in the topics, and marked where they appear in the feed.
function setPicks(weekly) {
  const urls = new Set(items.map(i => i.url));
  picks = new Map((weekly?.items || []).filter(p => urls.has(p.url)).map(p => [p.url, p.why]));
  if (!exists(filter)) filter = 'all';  // a list that's emptied since: back to All
}

const syncThemeColor = () => {
  // Both media variants: the theme toggle can disagree with the system setting they're keyed to.
  document.querySelectorAll('meta[name="theme-color"]').forEach(m => m.setAttribute('content', css('--bg')));
};
// Swap every color in one frame, then let a view transition crossfade the whole page; per-element
// transitions would fade some parts and snap others. The article frame switches by message, so the
// crossfade waits for it to confirm (briefly): otherwise its "after" picture shows the old article.
let frameThemed = null, themeTo = null;  // themeTo: the theme a transition is on its way to, which data-theme shows only once it runs
function swapTheme(t) {
  const root = document.documentElement;
  if ((themeTo ?? root.dataset.theme) === t) return;
  themeTo = t;
  const swap = () => {
    themeTo = null;
    root.classList.add('theme-switching');
    root.dataset.theme = t;
    getComputedStyle(root).color;  // commit the new colors before transitions come back
    root.classList.remove('theme-switching');
    syncThemeColor();
    const frame = $('reader-body').querySelector('iframe[srcdoc]');
    if (!frame) return;
    const themed = new Promise(done => { frameThemed = done; setTimeout(done, 150); });
    frame.contentWindow.postMessage({ tw: 'theme', theme: t }, '*');
    return themed.then(() => { frameThemed = null; });
  };
  // A swap that lands before the last one ran skips that one's crossfade (its colors still apply), rejecting its `ready`.
  if (document.startViewTransition) document.startViewTransition(swap).ready.catch(() => {});
  else swap();
}
// Light, dark, or (Auto) the system's, followed as it changes: the display options' Theme.
const systemDark = matchMedia('(prefers-color-scheme: dark)');
function pickTheme(pick) {
  if (pick === 'auto') localStorage.removeItem('theme'); else localStorage.setItem('theme', pick);
  swapTheme(pick === 'auto' ? (systemDark.matches ? 'dark' : 'light') : pick);
  markTheme();
}
const markTheme = () => document.querySelectorAll('[data-pick]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.pick === (localStorage.getItem('theme') || 'auto'))));
markTheme();
$('fmt-themes').onclick = e => { const b = e.target.closest('[data-pick]'); if (b) { pickTheme(b.dataset.pick); notePref('theme'); } };  // in Display options, which stays open to see the change
systemDark.addEventListener('change', () => { if (!localStorage.getItem('theme')) swapTheme(systemDark.matches ? 'dark' : 'light'); });
$('filters').onclick = e => {
  const fold = e.target.closest('.f-fold');
  if (fold) {
    const open = fold.getAttribute('aria-expanded') !== 'true';
    if (!open && SEC_LISTS.includes(filter)) return;  // the list showing stays in view
    fold.setAttribute('aria-expanded', String(open));
    $('f-sec').hidden = !open;
    return localStorage.setItem('secFold', open ? '0' : '1');
  }
  const b = e.target.closest('.filter-btn');
  if (!b) return;
  const same = b.dataset.f === filter && lastList !== null;  // back into the list just left, on a phone
  const left = filter, reading = document.body.classList.contains('reading');
  filter = b.dataset.f;
  if (!same) lastClosed = null;  // a new list: nothing to swipe back into
  if (document.body.classList.contains('reading')) { if (history.state?.pushed) picked = filter; dismiss(); }  // as in Feedbin: picking a topic, even the current one, closes the story
  renderFilters();
  if (!(same && phone.matches)) renderItems();
  if (filter !== left && !phone.matches) toTop();  // another list opens at its top
  showList(true);  // picking a topic slides to its list, as in Feedbin
  if (phone.matches && document.body.classList.contains('home')) enterList(same);  // into the list, as a page: back returns to the topics
  else if (!phone.matches && !reading && filter !== left) {  // another list: a step forward, so back returns to the one left
    history.replaceState({ ...history.state, f: left }, '');
    history.pushState({ list: true, pushed: true, f: filter }, '', location.pathname + location.search);
    syncHome();
  } else if (history.state?.list) history.replaceState({ ...history.state, f: filter }, '');
};
// A topic picked while a story was open: the list entry dismiss() goes back to still names the old one, so popstate
// gives it this one before syncHome reads it.
let picked = null;
// Phones open on the topics (home); a topic's list is a history entry above it, so back, the chevron and swipe-back return.
const phone = matchMedia('(max-width: 640px)');
phone.addEventListener('change', () => { if (searching()) closeSearch(); syncHome(); syncEnd(); });
function syncHome() {
  const st = history.state, home = !st?.list && !st?.reader;
  document.body.classList.toggle('home', home);
  barBack();
  setPd(null);  // a swipe that brought it here hands over to the state's own position
  $('col').inert = phone.matches && home;  // the page that's aside can't be reached
  $('filters').inert = phone.matches && !home;
  // Faded out: out of reach too. The whole toolbar, not just its buttons: its status strip would otherwise sit, unseen, over
  // the last topics and take their taps.
  $('list-back').inert = $('read-all').inert = $('list-bar').inert = phone.matches && home;  // search stays: from the topics it searches every story
  document.querySelector('.logo-h').inert = $('menu-btn').inert = phone.matches && !home;  // the menu is the topics'
  if (st?.f && st.f !== filter && exists(st.f)) { filter = st.f; renderFilters(); renderItems(); }
  syncTopicUrl();
}
let lastList = null;  // the list a swipe left on the topics goes back into (the filter is still set to it)
const setPd = v => (v == null ? document.documentElement.style.removeProperty('--pd') : document.documentElement.style.setProperty('--pd', v));
// The list's scroll is kept per history entry (state.y) and per list (listY), so Back and Forward return to the place each
// list was left, and a list opened afresh starts at its top. A desktop's list column scrolls itself; a phone's page does.
history.scrollRestoration = 'manual';
const listY = {};
let yTimer;
function noteY() {
  if (phone.matches && document.body.classList.contains('reading')) return;  // a phone's reader covers the list, which holds still
  clearTimeout(yTimer);
  yTimer = setTimeout(() => {
    const y = scroller().scrollTop, home = phone.matches && document.body.classList.contains('home');
    if (!home) listY[filter] = y;
    history.replaceState({ ...history.state, y }, '');
  }, 120);
}
$('col').addEventListener('scroll', noteY, { passive: true });
addEventListener('scroll', noteY, { passive: true });
const toTop = () => { scroller().scrollTop = 0; };
function enterList(same) {
  settingsBack = false;  // the list is the page just left now
  history.pushState({ list: true, pushed: true, f: filter }, '', location.pathname + location.search);
  syncHome();  // the list slides in over the topics (CSS)
  scroller().scrollTop = same ? listY[filter] || 0 : 0;  // the same list again keeps its place
}
function leaveList() {
  if (history.state?.search) { afterSearch = leaveList; return history.back(); }  // out of the search's entry first, then the list's
  lastList = filter;
  // Back only over an entry pushed above: a story opened from a link becomes a list in place (dismiss), with the
  // page it came from below, so going back there would leave the site.
  if (history.state?.pushed) history.back();  // popstate slides it out
  else { history.replaceState(null, ''); syncHome(); }
}
// Between a phone and a desktop the topics and the list are two pages of one pane, scrolled sideways: on the list's page the
// header names the list, its chevron brings back the topics, and search is beside the menu, as on a phone (pane-list).
const pane = document.querySelector('.shell');
const syncPane = () => document.body.classList.toggle('pane-list', paged.matches && pane.scrollLeft > pane.clientWidth / 2);
pane.addEventListener('scroll', syncPane, { passive: true });
paged.addEventListener('change', syncPane);
syncPane();
$('list-back').onclick = () => (paged.matches ? pane.scrollTo({ left: 0, behavior: 'smooth' }) : leaveList());
// The search bar opens the palette, the same search as ⌘K, rather than filtering the feed in place.
$('search').onclick = () => openPalette();  // on a click or Enter, not focus, so Tab passes through and Esc hands focus back
// Phones: the header's search icon opens a drawer under it, as in Feedbin, and typing narrows the list in place. It starts
// in the list showing, named by a chip; the chip's ✕ (or Backspace in an empty field) widens it to every story. The drawer
// is a history entry, so back closes it; the icon again does too.
let afterSearch = null;  // leaving the list while searching: run once the search's entry is gone
const searching = () => document.body.classList.contains('searching');
function syncChip() {
  $('search-chip').hidden = !scoped;
  if (!scoped) return;
  $('chip-mark').innerHTML = $('filters').querySelector(`[data-f="${filter}"] .f-mark`)?.innerHTML || '';
  $('chip-name').textContent = label(filter);
  $('search-chip').setAttribute('aria-label', `${label(filter)}, remove filter`);
}
function openSearch() {
  if (searching()) return $('search-q').focus();
  scoped = filter !== 'all' && filter !== 'weekly';  // editions aren't searched: from their list, search every story
  syncChip();
  document.body.classList.add('searching');
  $('search-drawer').inert = false;
  $('search-btn').setAttribute('aria-expanded', 'true');
  history.pushState({ ...history.state, search: true }, '');
  $('search-q').focus();
}
function closeSearch() {  // once its history entry is gone
  document.body.classList.remove('searching');
  $('search-drawer').inert = true;
  $('search-btn').setAttribute('aria-expanded', 'false');
  $('search-q').value = '';
  if (query) { query = ''; renderItems(); }
  if (phone.matches) $('search-btn').focus({ preventScroll: true });  // back where it was opened
}
const endSearch = () => (history.state?.search ? history.back() : closeSearch());
function widenSearch() {
  scoped = false;
  syncChip();
  renderItems();
  $('search-q').focus();
}
$('search-btn').onclick = () => {
  if (!phone.matches) return openPalette();
  if (searching()) return endSearch();
  if (document.body.classList.contains('home')) $('filters').querySelector('[data-f="all"]').click();  // from the topics: every story
  openSearch();
};
$('search-chip').onclick = widenSearch;
$('search-drawer').onsubmit = e => { e.preventDefault(); $('search-q').blur(); };  // the keyboard's Search key: put it away, to see the results
$('search-q').addEventListener('input', () => { query = $('search-q').value.trim(); renderItems(); scroller().scrollTo(0, 0); });
$('search-q').addEventListener('keydown', e => {
  e.stopPropagation();  // keep page shortcuts (j/k, Escape closing the reader) out of the field
  if (e.key === 'Escape') endSearch();
  else if (e.key === 'Backspace' && scoped && !$('search-q').value) widenSearch();
});
document.addEventListener('click', e => { if (e.target.closest('.search-all')) widenSearch(); });
if (history.state?.search) history.replaceState({ ...history.state, search: undefined }, '');  // a reload starts with it closed
// The phone's toolbar has Back to top, dimmed at the top as Feedbin dims Edit; elsewhere it floats once you're well down.
// A phone's toolbar slides off as the list scrolls down, leaving the screen to the stories, and returns on a scroll up, at
// the top, at the end, in a list drawn afresh and when focus enters it, as Feedbin's does. 4px either way: a resting thumb
// doesn't flick it.
let barY = 0;
function barBack() { document.body.classList.remove('bar-away'); }
addEventListener('scroll', e => {  // capture: the list's own scrolling doesn't bubble
  const s = scroller(), y = s.scrollTop;
  $('top').hidden = y < 800; $('bar-top').disabled = y < 1;
  if (!phone.matches || (e.target !== document && e.target !== s)) return;  // the list's scroll, not an article's or a menu's
  if (y <= 0 || y >= s.scrollHeight - s.clientHeight - 1 || y < barY - 4) barBack(); else if (y > barY + 4) document.body.classList.add('bar-away');
  barY = y;
}, { passive: true, capture: true });
$('list-bar').addEventListener('focusin', barBack);
$('top').onclick = $('bar-top').onclick = () => scroller().scrollTo({ top: 0, behavior: 'smooth' });

// Read state lives in this browser, and with sync on (below) in the reader's other browsers too, first-visit cutoff included.
let weekly = null;
// What a key holds, or `d` if it holds nothing, or anything unreadable (an extension, a truncated write) rather than a blank page.
const stored = (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } };
const storedList = k => { const v = stored(k, []); return Array.isArray(v) ? v : []; };
const readSet = new Set(storedList('read'));
// A first visit starts with only the last day unread, as a feed reader does with a new subscription: older stories count as
// read. After that, anything added since counts. The week's essentials always count. `kept`: older stories marked unread by hand, which the cutoff would hide.
const FRESH_MS = 864e5, FRESH_MIN = 5;  // the last day, or the newest five after a quiet stretch
const arrived = i => Date.parse(i.added || i.published || i.date);
// The last visit on this device: when the page was last left (hidden). A visit starts on opening the page, or on coming back
// after half an hour away; what arrived since the one before is above the list's "since your last visit" line.
const AWAY_MS = 30 * 6e4;
let lastVisit = +localStorage.getItem('leftAt') || 0, leftAt = 0;
document.addEventListener('visibilitychange', () => {
  if (document.hidden) { leftAt = Date.now(); localStorage.setItem('leftAt', leftAt); return; }
  if (leftAt && Date.now() - leftAt > AWAY_MS) { lastVisit = leftAt; if (items.length && filter !== 'tracked') renderItems(true); }
});
let since = localStorage.getItem('since');
// A first visit (nothing stored yet) gets the welcome, kept through reloads until a story opens (syncIntro). Set only
// here, so a reader from before it never sees one.
if (!since) localStorage.setItem('welcome', '1');
const kept = new Set(storedList('kept'));
// Stores a value as JSON, a Set as its list. A browser's storage holds about 5 million characters, which a long Read later
// can fill: the value stays as it was, the reader is told, and false says so.
const put = (k, v) => {
  try { localStorage.setItem(k, JSON.stringify(v instanceof Set ? [...v] : v)); return true; }
  catch { say('This browser\u2019s storage is full, so that change isn\u2019t kept. Removing some Read later saves makes room.'); return false; }
};
const saveKept = () => put('kept', kept);
// An edition counts from the Monday after its week (end + a day, near enough); the newest stays unread until opened, so a
// first visit starts with one edition unread rather than the whole back catalog.
const older = url => {
  const i = items.find(x => x.url === url);
  if (i) return arrived(i) <= Date.parse(since);
  const e = editions.find(x => x.url === url);
  return !e || (e !== editions[0] && Date.parse(e.end) + 864e5 <= Date.parse(since));
};
const isRead = url => readSet.has(url) || (older(url) && !kept.has(url) && !picks.has(url));  // essentials stay unread until opened
const isUnread = i => !isRead(i.url);
const saveRead = () => put('read', readSet);
function pruneRead() {
  loadSync();  // the marks as stored: see loadSync
  const urls = new Set([...items.map(i => i.url), ...editions.map(e => e.url), ...Object.keys(cveInfo).flatMap(id => [nvdUrl(id), seenKey(id)])]), weekAgo = Date.now() - 7 * 864e5;
  for (const u of readSet) if (!urls.has(u)) readSet.delete(u);
  for (const u of kept) if (!urls.has(u)) kept.delete(u);
  // A synced mark for a story this tab hasn't loaded may be for one a newer build added; it's kept for a week.
  for (const u in marks) if (!urls.has(u) && marks[u][1] < weekAgo) { delete marks[u]; pending.delete(u); }
  // A save is never dropped. A removal goes once its story has (when sent: unsent, the save would come back), and a tracked
  // CVE once no story names it.
  for (const u in later) if (!urls.has(u) && (!later[u][0] || NVD_CVE.test(u)) && !laterPending.has(u) && later[u][1] < weekAgo) delete later[u];
  // A save from before saves kept cards gets one while its story is here, at the save's own time, so it changes nothing
  // else and a removal made since on another device still wins (sync/worker.js, merge).
  for (const i of items) if (isSaved(i.url) && !later[i.url][2]) { later[i.url] = [1, later[i.url][1], cardOf(i)]; if (syncOn) laterPending.add(i.url); }
  if (syncOn) fromMarks();  // with sync on, the marks are the read list
  saveRead(); saveKept(); saveMarks(); saveLater();
}

// Sync (sync/account.js, sync/worker.js): once this device is syncing, every read or unread is noted as a mark, [read, when,
// opened], and sent to /api/sync with a cursor; the answer is every change since the cursor, from any device, and the
// server's version of anything it turned down. The server's merge is the truth: its answer replaces the local mark unless
// that story changed again here since. The read list is rebuilt from the marks. The session is an HttpOnly cookie, out of
// this script's reach; `upshot_sync=1` beside it says whether to ask at all, so a browser that cleared its storage (Safari
// does after a week away) finds itself still syncing and gets its read list back, and other visitors cost no request.
const SYNC_DELAY = 3000, SYNC_BATCH = 300, SYNC_BYTES = 1e5;  // a batch stays under the server's size limit (MAX_BODY, 128 KB)
let syncOn, marks, pending, cursor, takeSince, pushTimer, syncGen = 0, syncNotice = '';
// Read later: stories set aside, {url: [saved, when]}, kept with or without sync, and leaving with the story itself. With
// sync on, unsaving keeps [0, when] so it reaches the other devices; `laterPending` is what this device hasn't sent.
let later, laterPending;
// Display preferences that follow the reader: the theme, the article's typeface and Hide read stories. Each keeps its value
// where it always has (the theme is read before first paint, index.html); with sync on, `prefAt` says when it was set here
// and `prefsPending` what's unsent. Text size, fluid width and full screen suit a screen, not a reader, so they stay with
// the device.
let prefAt, prefsPending;
const PREFS = {
  theme: { get: () => localStorage.getItem('theme') || 'auto', ok: v => ['auto', 'light', 'dark'].includes(v), set: v => pickTheme(v) },
  hideRead: { get: () => (hideRead ? '1' : '0'), ok: v => v === '0' || v === '1', set: v => setHideRead(v === '1', true) },
  font: { get: () => font, ok: v => Object.hasOwn(TYPEFACES, v), set: v => setFont(v, true) },
  // Settings: topics and lists turned off, reading behaviors turned off, and Listen's speed, in the server's short values.
  off: { get: () => offValue(off), ok: v => /^[a-z-]{1,9}$/.test(v), set: v => setOff(offFrom(v), true) },
  reading: { get: () => readingOff || '-', ok: v => /^[a-z-]{1,4}$/.test(v), set: v => setReadingOff(v === '-' ? '' : v, true) },
  listenRate: { get: () => String(Math.round(listenRate * 100)), ok: v => ['100', '125', '150'].includes(v), set: v => setListenRate(+v / 100, true) },
};
// Every tab shares what's stored, and storage events tell a tab of another's writes only after a moment (much later for a
// tab frozen in the background). So a tab rereads before it changes the marks, rather than writing back its own older copy
// over another tab's newer marks, or its unsent ones. Finding sync turned on or off that way, it acts on it here.
const loadSync = () => {
  const was = syncOn;
  syncOn = !!localStorage.getItem('syncOn'); marks = stored('marks', {}); pending = new Set(storedList('syncPending'));
  cursor = +localStorage.getItem('syncCursor') || 0; takeSince = !!localStorage.getItem('syncTakeSince');
  later = stored('later', {}); laterPending = new Set(storedList('laterPending'));
  prefAt = stored('prefAt', {}); prefsPending = new Set(storedList('prefsPending'));
  stack = readStack(); stackNot = readList('stackNot'); stackSignals = readList('stackSignals', Stack.isSignal); stackAt = +localStorage.getItem('stackAt') || 0; stackPending = !!localStorage.getItem('stackPending');
  mutedWords = readList('mutedWords'); mutedPubs = readList('mutedPubs'); muteAt = +localStorage.getItem('muteAt') || 0; mutePending = !!localStorage.getItem('mutePending');
  if (was === undefined || syncOn === was) return;  // undefined: loading the page
  syncOn ? setTimeout(connectLive) : disconnectLive();  // later: this may be partway through a sync
  if (syncShowing() && syncViewName !== 'code') renderSync();
};
loadSync();
const saveMarks = () => { put('marks', marks); put('syncPending', pending); };
const saveLater = () => { const ok = put('later', later) && put('laterPending', laterPending); keepOffline(); return ok; };
const savePrefs = () => { put('prefAt', prefAt); put('prefsPending', prefsPending); };
const isSaved = url => later[url]?.[0] === 1;
// A save keeps the story's card, [saved, when, card], so it outlives the story on the site (90 days, build.py KEEP_DAYS):
// title, publisher, summary, upshot, publish time and topic, at most 2 KB as JSON (MAX_CARD in sync/account.js).
function cardOf(i) {
  const c = { t: i.title.slice(0, 300), p: i.publisher, s: i.summary || '', u: [...(i.tldr || [])], d: i.published || i.date, c: i.category };
  while (JSON.stringify(c).length > 2048 && c.u.length) c.u.pop();
  if (JSON.stringify(c).length > 2048) c.s = '';
  return c;
}
// A saved story that isn't on the site, drawn from its card; one saved without a card (by a page from before them) goes by
// its address, dated by when it was saved.
const fromSave = (url, [, when, c = { t: url.replace(/^https?:\/\/(www\.)?/, '').replace(/\/$/, '') }]) => ({ url, title: c.t,
  publisher: c.p || domain(url), summary: c.s || '', tldr: c.u || [], category: c.c, published: c.d?.length > 10 ? c.d : undefined,
  date: c.d?.length > 10 ? isoDay(new Date(c.d)) : c.d || isoDay(new Date(when)), gone: true });
const isStorySave = u => isSaved(u) && !NVD_CVE.test(u);  // a tracked CVE is saved under its NVD address
const goneStories = () => { const on = new Set(items.map(i => i.url));
  return Object.keys(later).filter(u => isStorySave(u) && !on.has(u)).map(u => fromSave(u, later[u])).sort((a, b) => storyDay(b).localeCompare(storyDay(a))); };
// A story by its address: one on the site, or a saved one that isn't.
const storyOf = url => items.find(x => x.url === url) ?? (isStorySave(url) ? fromSave(url, later[url]) : undefined);
// Saves and tracked CVEs together, as many as sync keeps (MAX_LATER in sync/worker.js). Past it a save is turned down here,
// with a word why, rather than any being dropped.
const LATER_MAX = 5000;
const laterFull = () => Object.values(later).filter(m => m[0] === 1).length >= LATER_MAX
  && (say('Read later holds 5,000 stories and tracked CVEs. Remove some to save more.'), true);
const maySync = () => syncOn || /(?:^|;\s*)upshot_sync=1/.test(document.cookie);
// Another tab changed what's stored: take it up, so this tab never writes its older copy back over it.
addEventListener('storage', e => {
  // The theme, typeface and Hide read, set in another tab by hand or by sync: shown here too. A synced one is applied by the first tab to
  // hear of it; the rest find their stored value already matching, so this is how they follow.
  if (e.key === 'theme') { swapTheme(e.newValue || (systemDark.matches ? 'dark' : 'light')); markTheme(); return; }
  if (e.key === 'hideRead') { if (hideRead !== (e.newValue === '1')) setHideRead(e.newValue === '1', true); return; }
  if (e.key === 'font') { if (font !== e.newValue && Object.hasOwn(TYPEFACES, e.newValue)) setFont(e.newValue, true); return; }
  if (e.key === 'off') { if (items.length) setOff(offFrom(e.newValue), true); else off = offFrom(e.newValue); return; }  // Settings, in another tab
  if (e.key === 'readingOff') { readingOff = e.newValue || ''; if (items.length) settingsChanged(); return; }
  if (e.key === 'mutedWords' || e.key === 'mutedPubs') { mutedWords = readList('mutedWords'); mutedPubs = readList('mutedPubs'); if (items.length) settingsChanged(); return; }
  if (!['syncOn', 'marks', 'syncPending', 'syncCursor', 'syncTakeSince', 'since', 'read', 'kept', 'later', 'laterPending', 'prefAt', 'prefsPending', 'stack', 'stackNot', 'stackSignals', 'stackAt', 'stackPending'].includes(e.key)) return;
  loadSync();
  stackMemo.clear(); viaMemo.clear(); stackPool = null;
  since = localStorage.getItem('since');
  readSet.clear(); for (const u of storedList('read')) readSet.add(u);
  kept.clear(); for (const u of storedList('kept')) kept.add(u);
  showSync();
  if (items.length) { renderFilters(); if ((filter === 'stack' && e.key.startsWith('stack')) || (['later', 'tracked'].includes(filter) && e.key === 'later')) renderItems(true); else refreshRead(); }  // another tab's edit to the stack, drawn here too
  if (readerFor) syncLater();
});
const queuePush = () => { clearTimeout(pushTimer); pushTimer = setTimeout(syncNow, SYNC_DELAY); };  // a burst of changes goes as one request
function noteMark(url, read, opened) {
  loadSync();
  if (!syncOn) return;
  marks[url] = [read, Date.now(), opened]; pending.add(url); saveMarks(); queuePush();
}
function notePref(key) {
  loadSync();
  if (!syncOn) return;
  prefAt[key] = Date.now(); prefsPending.add(key); savePrefs(); queuePush();
}
// Turning sync on (or finding this browser's storage cleared): what it already knows goes in as marks older than any real
// change, so other devices' changes win, and its order holds ("Recently read" lists them in it). Joining by code doesn't.
function seedMarks() {
  let t = 1;
  for (const u of readSet) marks[u] ??= [1, t++, 1];
  for (const u of kept) marks[u] ??= [0, t++, 0];
  pending = new Set(Object.keys(marks));
  saveMarks();
}
// Read first, by when: stories marked read in bulk go at the oldest end, as markAllRead puts them, so "Recently read" starts with what was opened.
function fromMarks() {
  const all = Object.entries(marks);
  readSet.clear();
  for (const [u] of all.filter(([, m]) => m[0]).sort(([, a], [, b]) => a[2] - b[2] || a[1] - b[1])) readSet.add(u);
  kept.clear();
  for (const [u, m] of all) if (!m[0]) kept.add(u);
  saveRead(); saveKept();
}
// Joining or leaving a sync starts over; syncGen tells a sync that was already on its way to drop its answer.
// `joined` (by a code): the sync's state replaces this device's, as a feed reader's account does on a new device. Its reads
// and cutoff stay here, unsent: an unread story is only the absence of a mark, so anything sent would win against it.
// The first sync takes the sync's cutoff and rebuilds the read list from its marks (syncNow); until then the old list shows.
function signedIn(joined = false) {
  syncGen++;
  syncOn = true; localStorage.setItem('syncOn', 1);
  marks = {}; cursor = 0; localStorage.setItem('syncCursor', 0);
  if (joined) { pending = new Set(); saveMarks(); } else seedMarks();
  laterPending = new Set(Object.keys(later)); saveLater();  // saves are explicit, so a union is safe even on joining
  // Joining takes the sync's preferences, so a new device looks like the others; the first device's go in, older than any change.
  if (joined) { prefAt = {}; prefsPending = new Set(); } else { for (const k in PREFS) prefAt[k] ??= 1; prefsPending = new Set(Object.keys(PREFS)); }
  savePrefs();
  if (joined) stackAt = 0;  // so the sync's stack wins the first answer, however recent this one's edit
  stackPending = !joined && stack.length > 0; saveStack();  // likewise the stack: a new device takes the sync's, unless it has none (syncNow)
  if (joined) muteAt = 0;  // and the mutes, the same way
  mutePending = !joined && mutedWords.length + mutedPubs.length > 0; saveMute();
  takeSince = joined; joined ? localStorage.setItem('syncTakeSince', 1) : localStorage.removeItem('syncTakeSince');  // stored: another tab, or a reload, mustn't send the old cutoff either
  disconnectLive(); setTimeout(connectLive);  // a new session: its own connection, once the cookie is set
}
function signedOut(notice = '') {
  syncGen++;
  syncOn = false; marks = {}; pending.clear(); cursor = 0; syncedAt = 0; takeSince = false;
  for (const k of ['syncOn', 'marks', 'syncPending', 'syncCursor', 'syncTakeSince']) localStorage.removeItem(k);
  for (const u in later) if (!later[u][0]) delete later[u];  // keeps what's saved; unsaves were only for the other devices
  laterPending.clear(); saveLater();
  prefAt = {}; prefsPending.clear(); savePrefs();  // the settings stay as they are
  stackPending = false; saveStack();  // and the stack
  mutePending = false; saveMute();  // and the mutes
  syncNotice = notice;
  disconnectLive();
  showSync();  // the sync button goes
}
// Sync's state: 'busy', 'ok' (with when), or 'error'. Sync runs by itself, so it has no button: the state is a line under
// the menu's Sync settings, and a dot on the menu's button while it's failing.
let syncState = 'ok', syncedAt = 0;
const syncLabel = () => syncState === 'busy' ? 'Syncing\u2026' : syncState === 'error' ? 'Couldn\u2019t reach Upshot'
  : `Synced ${syncedAt ? agoText((Date.now() - syncedAt) / 60e3) : ''}`.trim();
function showSync() {
  const failing = syncOn && syncState === 'error';
  $('menu-btn').classList.toggle('sync-error', failing);
  $('menu-btn').setAttribute('aria-label', failing ? 'Settings. Not synced' : 'Settings'); $('menu-btn').title = $('menu-btn').getAttribute('aria-label');
  for (const n of document.querySelectorAll('.later-note')) n.hidden = syncOn;
}
// Sync now, from the sheet's Try again. Unreachable, this retries at once rather than waiting out
// the reconnect's backoff (connectLive); one already under way is left to finish.
const syncByHand = () => syncState === 'busy' || (live ? syncNow() : connectLive());
function setSync(state) {
  syncState = state;
  if (state === 'ok') syncedAt = Date.now();
  showSync();
  if (syncShowing() && syncViewName === 'in') syncLead();
}
// The sheet's first line: when this device last synced, or that Upshot can't be reached, with Try again (syncByHand).
function syncLead() {
  const err = syncState === 'error', ago = syncedAt ? agoText((Date.now() - syncedAt) / 60e3) : '';
  $('sync-last').textContent = err ? `Couldn\u2019t reach Upshot${ago ? `. Last synced ${ago}` : ''}.` : ago ? `Synced ${ago}` : 'Syncing';
  if (!err && document.activeElement === $('sync-retry')) $('sync-add-device').focus();  // it worked: the button goes
  $('sync-retry').hidden = !err;
}
// Whatever the reason (turned off here or elsewhere, removed, the last other device gone), one thing to say.
const STOPPED = 'Sync is off on this device. It keeps what it has read.';
let syncing = null;
async function syncNow() {
  clearTimeout(pushTimer); pushTimer = null;
  if (!items.length || !maySync() || isOffline()) return;  // offline: the marks stay pending, sent when it's back
  if (syncing) return syncing.then(syncNow);  // one at a time, so each picks up where the last left off
  const sendable = (map, u) => map[u] && u.length <= 256 && /^https?:\/\//.test(u);  // what the server accepts (MAX_URL in sync/account.js)
  loadSync();
  for (const u of pending) if (!sendable(marks, u)) pending.delete(u);
  for (const u of laterPending) if (!sendable(later, u)) laterPending.delete(u);
  const sent = Object.fromEntries([...pending].slice(0, SYNC_BATCH).map(u => [u, marks[u]]));
  // One batch between them, and saves, which carry cards, only as many as fit in SYNC_BYTES.
  const sentLater = {};
  const bytes = v => new TextEncoder().encode(JSON.stringify(v)).length;  // UTF-8, as the server counts
  let room = SYNC_BYTES - bytes(sent), cut = false;
  for (const u of laterPending) {
    const size = bytes(u) + bytes(later[u]) + 2;
    if (Object.keys(sent).length + Object.keys(sentLater).length >= SYNC_BATCH || size > room) { cut = true; break; }
    sentLater[u] = later[u]; room -= size;
  }
  const sentPrefs = Object.fromEntries([...prefsPending].filter(k => Object.hasOwn(PREFS, k)).map(k => [k, [PREFS[k].get(), prefAt[k] ?? 1]]));
  const sentStack = stackPending ? [stack, stackAt || 1, { not: stackNot, signals: stackSignals }] : undefined;
  const sentMute = mutePending ? [mutedWords, mutedPubs, muteAt || 1] : undefined;
  const payload = { marks: sent, later: sentLater, prefs: sentPrefs, stack: sentStack, mute: sentMute, cursor, since: takeSince ? null : since }, gen = syncGen;
  if (syncOn) setSync('busy');
  // keepalive lets a send finish after the tab is hidden or closed, but only up to 64 KB of body, counted in bytes: past
  // that the browser refuses the request outright, and the same batch would be refused on every retry. The timeout ends a
  // request a dead connection would leave hanging, which every later sync would wait behind.
  syncing = call('/api/sync', payload, { keepalive: bytes(payload) < 6e4, signal: AbortSignal.timeout(30e3) });
  const res = await syncing;
  syncing = null;
  if (gen !== syncGen) return;  // this device joined or left a sync meanwhile
  loadSync();  // another tab may have written meanwhile
  if (res?.status === 400) { for (const u in sent) pending.delete(u); for (const u in sentLater) laterPending.delete(u); prefsPending.clear(); stackPending = false; mutePending = false; saveMarks(); saveLater(); savePrefs(); saveStack(); saveMute(); }  // malformed: it would never get through
  if (!res?.data) { if (syncOn) setSync('error'); return; }  // offline: the marks stay pending, sent when it's back
  if (res.data.signedIn === false) {  // removed elsewhere, or never in
    if (syncOn) { signedOut(STOPPED); if (syncShowing() && ['in', 'show'].includes(syncViewName)) syncView('out'); }
    return;
  }
  const fresh = !syncOn;
  if (fresh) signedIn();  // syncing, but nothing stored says so: this browser's storage was cleared
  setSync('ok');
  // Written back only if this sync changed them. Another tab's write reaches this one's storage a moment late, so loadSync
  // above can miss it, and writing back unchanged copies would undo it (every open tab syncs when sync turns on).
  const stash = () => JSON.stringify([marks, [...pending], later, [...laterPending], prefAt, [...prefsPending]]), was = stash();
  for (const [u, m] of Object.entries(sent)) if (marks[u]?.[1] === m[1]) pending.delete(u);  // unless changed again meanwhile
  let changed = false;
  for (const [u, m] of Object.entries(res.data.marks)) {
    if (pending.has(u) || (marks[u] && marks[u].join() === m.join())) continue;
    marks[u] = m; changed = true;
  }
  if (res.data.later) {  // a sync server from before Read later sends none: the saves stay pending until one does
    for (const [u, m] of Object.entries(sentLater)) if (later[u]?.[1] === m[1]) laterPending.delete(u);
    for (const [u, m] of Object.entries(res.data.later)) {
      if (laterPending.has(u) || later[u]?.join() === m.join()) continue;
      later[u] = m; changed = true;
    }
  }
  if (res.data.prefs) {  // the server's merge, as with marks: it wins unless the setting changed here since. One from before preferences sends none
    for (const [k, p] of Object.entries(sentPrefs)) if (prefAt[k] === p[1]) prefsPending.delete(k);
    for (const [k, [v]] of Object.entries(res.data.prefs)) {
      if (!Object.hasOwn(PREFS, k) || prefsPending.has(k) || !PREFS[k].ok(v) || PREFS[k].get() === v) continue;
      PREFS[k].set(v);
    }
  }
  if ('stack' in res.data) {  // a server from before stacks sends none, and the stack stays pending
    if (sentStack && (stackAt || 1) === sentStack[1]) { stackPending = false; saveStack(); }  // sent as 1 when never set (a device that joined)
    // The server's wins unless this one changed since, as with marks: its time is capped at the server's clock, so a device
    // whose clock runs ahead would otherwise never take another device's edit.
    const theirs = res.data.stack;
    if (theirs && !stackPending && theirs[1] !== stackAt) setStack(fromSync(theirs), theirs);
    else if (!theirs && stackSet() && !stackPending) { stackPending = true; saveStack(); queuePush(); }  // joined a sync that has none: this one's goes in
  }
  if ('mute' in res.data) {  // the mutes, as the stack: a server from before them sends none, and they stay pending
    if (sentMute && (muteAt || 1) === sentMute[2]) { mutePending = false; saveMute(); }
    const theirs = res.data.mute;
    if (theirs && !mutePending && theirs[2] !== muteAt) { muteAt = theirs[2]; setMutes(theirs[0], theirs[1], true); }
    else if (!theirs && mutedWords.length + mutedPubs.length && !mutePending) { mutePending = true; saveMute(); queuePush(); }
  }
  if (res.data.since && (takeSince || !since || res.data.since < since)) { localStorage.setItem('since', since = res.data.since); changed = true; }
  if (takeSince) { takeSince = false; localStorage.removeItem('syncTakeSince'); changed = true; }  // joined: the read list is the sync's, even with nothing in it
  cursor = res.data.cursor;
  if (stash() !== was) { saveMarks(); saveLater(); savePrefs(); }
  localStorage.setItem('syncCursor', cursor);  // after what it covers: a failed write, or another tab reading between, never skips rows
  if (changed) {
    fromMarks();
    renderFilters(); refreshRead();
    if (readerFor) { syncUnread(); syncLater(); }
  }
  // What this browser had, or the next batch. Saves only count once the server takes them: one from before Read later never does.
  const full = Object.keys(sent).length === SYNC_BATCH || (!!res.data.later && cut);
  if ((pending.size || laterPending.size) && (fresh || full)) syncNow();
}
// Live updates: while this device syncs and the tab is in view, a WebSocket to its sync's Durable Object, which says when
// another device changed something, rather than this page asking every few seconds. Quiet, it costs nothing (the object
// hibernates; Cloudflare bills opening it and the page's messages, and the page sends none). Hiding the tab closes it;
// showing it reopens it and catches up once. A dropped connection retries, waiting longer each time, up to a minute.
// Each attempt syncs first: that catches up, and learns whether this device is still syncing at all (removed, or the sync
// deleted, while the tab was hidden), so a connection is only tried when it can open.
let live = null, liveWait = 1, liveTimer, liveTry = 0;
async function connectLive() {
  clearTimeout(liveTimer);
  if (live || document.hidden || !maySync() || isOffline()) return;
  const attempt = ++liveTry;
  await syncNow();
  if (attempt !== liveTry || live || !syncOn || document.hidden) return;  // superseded, or no longer syncing
  const ws = live = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/api/auth/live`);
  ws.onopen = () => { liveWait = 1; };
  ws.onmessage = e => {
    if (live !== ws) return;  // a socket already closed here (disconnectLive) can still deliver: its sync isn't this one any more
    const { t } = JSON.parse(e.data);
    if (t === 'ended') return liveEnded();
    if (t === 'marks') syncNow();
    if (t === 'devices' && syncShowing()) { if (syncViewName === 'in') listDevices(true); if (syncViewName === 'show') checkJoined(); }
  };
  ws.onclose = e => {
    if (live === ws) live = null;
    if (e.code === 4001) return liveEnded();  // the backup, if the 'ended' message didn't arrive
    if (syncOn && !document.hidden) liveTimer = setTimeout(connectLive, liveWait * 1000), liveWait = Math.min(liveWait * 2, 60);
  };
}
// This device stopped syncing (sync/worker.js, #drop): say so, and reset an open sheet unless a code is being typed.
function liveEnded() {
  if (!syncOn) return;
  signedOut(STOPPED);
  if (syncShowing() && syncViewName !== 'code') syncView('out');
}
function disconnectLive() {
  clearTimeout(liveTimer); liveTry++;  // and any attempt still syncing first
  if (!live) return;
  live.onclose = null; live.close(1000); live = null;
}
// Leaving the tab (a phone may never come back to it): what's waiting goes now, and the connection closes. Coming back:
// reconnect, which catches up. Back online: the same.
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) return connectLive();
  disconnectLive();
  if (pending.size || laterPending.size || prefsPending.size || stackPending || mutePending) syncNow();
});
// What going offline stopped starts again: on the online event, or when data.json answers from the network after an
// answer from the offline cache (load), which a fetch on waking can get while the browser still says it's online.
function backOnline() {
  if (generatedAt) showUpdated();
  loadVoiced(audioBase);
  document.hidden ? syncNow() : connectLive();
}
addEventListener('online', () => {
  fromCache = false;
  backOnline();
  load().catch(() => {});
});
addEventListener('offline', () => { if (generatedAt) showUpdated(); });

// The sheet: Settings \u203a Sync, one view at a time.
// News (ok) goes under the title, failures under the buttons; each view starts with neither.
const sayErr = (msg, ok = false) => {
  for (const [id, show] of [['sync-msg', ok], ['sync-err', !ok]]) { $(id).textContent = show ? msg : ''; $(id).hidden = !(show && msg); }
};
let linkTimer, syncViewName = null;
// Where focus goes in each view, so it never stays on a control that's just been hidden.
// The sync sheet is Settings' Sync section: it shows while that section does (showSetting moves it in).
const syncShowing = () => $('settings').open && settingsAt === 'sync' && $('settings-main').contains($('sync'));
const VIEW_FOCUS = { out: '#sync-create', code: '#sync-code', in: '#sync-add-device', show: '#sync-show-back' };
function syncView(name, { justOn = false } = {}) {
  clearTimeout(linkTimer);
  syncViewName = name;
  sayErr('');
  for (const v of document.querySelectorAll('#sync .sync-view')) v.hidden = v.dataset.view !== name;
  if (name === 'out' && syncNotice) { sayErr(syncNotice, true); syncNotice = ''; }  // why this device stopped syncing
  if (name === 'in') {
    syncLead();
    listDevices();  // kept current while open by the live connection's 'devices' messages
  }
  if (name === 'show') { $('sync-show-on').hidden = $('sync-show-other').hidden = !justOn; showBack(!justOn); showLinkCode(); }
  if (name === 'code') { $('sync-code-switch').hidden = !syncOn; $('sync-code-inapp').hidden = true; }
  document.querySelector(VIEW_FOCUS[name])?.focus();
}
// A request that didn't work: 401 means this device was removed elsewhere meanwhile; otherwise, say what to do.
const whoAmI = () => fetch('/api/auth/me').then(r => (r.ok ? r.json() : null)).catch(() => null);  // signed out is a 200; a 429 or 5xx says nothing about the session
const call = (path, body, init) => fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), ...init }).then(async r => ({ status: r.status, data: r.ok ? await r.json() : null })).catch(() => ({ status: 0, data: null }));
function failed(status, what) {
  if (status === 401) { signedOut(STOPPED); return syncView('out'); }
  sayErr(status === 429 ? 'Too many tries. Wait a minute, then try again.' : `Couldn\u2019t ${what}. Check the connection and try again.`);
}
const renderSync = () => syncView(syncOn ? 'in' : 'out');
// Under a code: Back to the device list, or (just after turning sync on, when there's nowhere to go back to) Done.
function showBack(back) {
  const b = $('sync-show-back');
  b.textContent = back ? 'Back' : 'Done';
  b.toggleAttribute('data-close', !back);
  if (back) b.dataset.to = 'in'; else delete b.dataset.to;
}
let shownDevices = '';
async function listDevices(recheck = false) {
  const me = await whoAmI();
  if (syncViewName !== 'in') return;  // the sheet moved on meanwhile
  if (me && !me.signedIn) { signedOut(STOPPED); return renderSync(); }
  if (recheck && (!me || JSON.stringify(me.devices.map(d => d.id)) === shownDevices)) return;  // unchanged: nothing moves under the pointer
  shownDevices = JSON.stringify((me?.devices || []).map(d => d.id));
  $('sync-devices').replaceChildren(...(me?.devices || []).map(d => {
    const li = document.createElement('li'), name = document.createElement('span'), when = document.createElement('span'), b = document.createElement('button');
    name.className = 'sync-dev'; name.textContent = d.label;
    when.className = 'sync-when'; when.textContent = d.current ? 'This device' : `Last synced ${agoText((Date.now() - d.seen) / 60e3)}`;
    li.insertAdjacentHTML('afterbegin', deviceIcon(d.label));
    li.append(name, when);
    if (d.current) return li;  // left with "Stop syncing on this device", as Signal and WhatsApp list linked devices
    b.type = 'button'; b.textContent = 'Remove'; b.setAttribute('aria-label', `Remove ${d.label}`);
    b.onclick = () => signOutDevice(d, b);
    li.append(b);
    return li;
  }));
}
// A phone, tablet or computer outline beside each device, from its label ("Safari on iPhone"), as Google lists your devices.
const deviceIcon = label => /iPhone|Android/.test(label) ? '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="6" y="2" width="12" height="20" rx="2"/><path d="M11 18h2"/></svg>'
  : /iPad/.test(label) ? '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="2" width="16" height="20" rx="2"/><path d="M11 18h2"/></svg>'
  : '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="12" rx="2"/><path d="M2 20h20"/></svg>';
// `d.current`: this device, which leaves by its cookie (/api/auth/logout), so the button works before the list has loaded.
async function signOutDevice(d, b) {
  b.disabled = true;
  const { status, data: res } = await (d.current ? call('/api/auth/logout') : call('/api/auth/devices/revoke', { id: d.id }));
  b.disabled = false;
  if (!res) return failed(status, d.current ? 'stop syncing' : 'remove that device');
  if (!d.current && res.left) { await listDevices(); return $('sync-add-device').focus(); }  // its row, and the button in it, are gone
  signedOut(); syncView('out');  // this device left, or removing the other left it alone: off either way
  sayErr(STOPPED, true);
}
$('sync-retry').onclick = syncByHand;
$('sync-leave').onclick = () => signOutDevice({ current: true }, $('sync-leave'));
// Turning sync on: this device becomes the first, and the sheet goes straight to a code for the next one.
async function turnOn() {
  const b = $('sync-create');
  b.disabled = true;
  const { status, data } = await call('/api/auth/start', {});
  b.disabled = false;
  if (!data) return failed(status, 'generate a sync code');
  signedIn();  // which connects, syncing first
  syncView('show', { justOn: true });
}
// Adding a device: a code that works once, for ten minutes. Until it's used or expires, the list is checked every few
// seconds, so this device can say when the other one has joined.
async function showLinkCode() {
  $('sync-show-how').hidden = false; $('sync-show').hidden = false;
  $('sync-show').textContent = '\u2009'; $('sync-note').textContent = 'Generating a sync code\u2026';
  $('sync-qr').hidden = true;
  const [{ status, data: res }, before] = await Promise.all([call('/api/auth/link/start', { base: location.origin }), whoAmI()]);
  if (syncViewName !== 'show') return;
  if (status === 401) return failed(status);
  if (!res) { $('sync-note').textContent = 'Couldn\u2019t generate a sync code. Check the connection and try again.'; return; }
  $('sync-show').textContent = res.code.slice(0, 4) + '-' + res.code.slice(4);
  if (res.qr) { $('sync-qr-img').innerHTML = res.qr; $('sync-qr').hidden = false; }  // our own Worker's SVG
  $('sync-note').textContent = `Works once, until ${new Date(res.expires).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}.`;
  linkTimer = setTimeout(() => {
    $('sync-show').hidden = $('sync-show-other').hidden = $('sync-qr').hidden = true;
    showBack(true);
    $('sync-note').textContent = 'That sync code has expired. Go back to generate a new one.';
  }, res.expires - Date.now());
  knownDevices = before?.devices ? new Set(before.devices.map(d => d.id)) : null;  // null if that failed: the next check sets it
}
// The live connection says the device list changed while a code is showing: has a new device joined with it?
let knownDevices = null;
async function checkJoined() {
  const me = await whoAmI();
  if (syncViewName !== 'show' || !me?.devices) return;
  if (!knownDevices) { knownDevices = new Set(me.devices.map(d => d.id)); return; }
  const added = me.devices.find(d => !knownDevices.has(d.id));
  if (!added) return;
  clearTimeout(linkTimer);
  $('sync-show-how').hidden = $('sync-show').hidden = $('sync-show-other').hidden = $('sync-qr').hidden = true;
  $('sync-note').textContent = `${added.label} is syncing now.`;
  linkTimer = setTimeout(() => { if (syncShowing()) renderSync(); }, 2000);  // paired: long enough to read, then the devices, on both (canceled by any change of view)
}
// Joining with a code from another device: this one takes the sync's reading, leaving any sync it was in.
async function joinWithCode() {
  const code = $('sync-code').value.toUpperCase().replace(/O/g, '0').replace(/[IL]/g, '1').replace(/[^0-9A-Z]/g, ''), b = $('sync-code-go');
  if (code.length !== 8) { sayErr('A sync code has eight letters and numbers.'); return $('sync-code').focus(); }
  sayErr(''); b.disabled = true;
  const { status, data: res } = await call('/api/auth/link/finish', { code });
  b.disabled = false;
  if (!res) { failed(status === 401 ? 0 : status, 'reach Upshot'); return $('sync-code').focus(); }
  if (!res.ok) { sayErr('That sync code didn\u2019t work. Each one works once, for ten minutes.'); return $('sync-code').focus(); }
  $('sync-code').value = '';
  if (!res.already) signedIn(true);  // which connects, syncing first; a code for the sync this device is in changes nothing
  renderSync();
  $('status').textContent = 'Syncing on this device';
}
// Opening the sheet in a tab that hasn't heard this browser is syncing (joined in another tab while this one was frozen in
// the background) catches up first, so it never offers to start a sync this browser already has.
const openSheet = () => openSettings('sync');
// The sheet showing (Settings › Sync, however it's reached) in a tab that hasn't heard this browser syncs catches up first.
const catchUp = () => { if (!syncOn && maySync()) syncNow().then(() => { if (syncOn && syncViewName === 'out') renderSync(); }); };
$('items').addEventListener('click', e => { if (e.target.closest('.later-note button')) openSheet(); });  // Read later's note, without sync
setInterval(() => { if (syncOn && !document.hidden) showSync(); }, 60e3);  // "Synced 3m ago" stays true
$('sync').addEventListener('click', e => {
  const to = e.target.closest('[data-to]')?.dataset.to;
  if (to) to === 'home' ? renderSync() : syncView(to);  // home: signed out or syncing, whichever this device is
  if (e.target.closest('[data-close]')) renderSync();
});
$('sync-create').onclick = turnOn;
$('sync-use-code').onclick = () => syncView('code');
$('sync-code-go').onclick = joinWithCode;
$('sync-code').addEventListener('keydown', e => { if (e.key === 'Enter') joinWithCode(); });
// XXXX-XXXX as it's typed or pasted: the dash goes in after the fourth character, and only while adding, so deleting
// back past it isn't undone.
$('sync-code').addEventListener('input', e => {
  const v = e.target.value.toUpperCase().replace(/[^0-9A-Z]/g, '').slice(0, 8);
  e.target.value = v.length > 4 || (v.length === 4 && e.inputType?.startsWith('insert')) ? `${v.slice(0, 4)}-${v.slice(4)}` : v;
});
$('sync-add-device').onclick = () => syncView('show');
const cardFor = url => [...document.querySelectorAll('a.card')].find(a => a.getAttribute('href') === url);
function markRead(url) {
  const was = isRead(url);
  readSet.delete(url); readSet.add(url); saveRead();
  if (kept.delete(url)) saveKept();  // most recent last: the search panel's "Recently read" reads it backwards
  noteMark(url, 1, 1);
  if (shown.some(i => i.url === url) || (filter === 'weekly' && editions.some(e => e.url === url))) held.add(url);  // stays listed under Unread only
  if (!was) renderFilters();
  const card = cardFor(url);
  card?.classList.add('read');
}
// Feedbin's Read button and its "Mark above/below as read". These go in at the oldest end of the read list, so the search
// panel's "Recently read" still starts with what was actually opened.
function markAllRead(list) {
  for (const i of list) held.delete(i.url);  // under Unread only, Read clears what was opened here too
  const urls = list.filter(isUnread).map(i => i.url);
  if (!urls.length) return renderItems(true);
  const rest = [...readSet];
  readSet.clear();
  for (const u of [...urls, ...rest]) readSet.add(u);
  for (const u of urls) kept.delete(u);
  saveRead(); saveKept();
  for (const u of urls) noteMark(u, 1, 0);
  renderFilters();
  renderItems(true);
  $('status').textContent = `Marked ${urls.length} ${plural(urls.length, 'story', 'stories')} as read`;
}
// The tab names what's open (a story's headline, a CVE), else the list, after the unread count.
let titleUnread = 0;
function setTitle(unreadAll = titleUnread) {
  titleUnread = unreadAll;
  const ed = readerFor && editions.find(x => x.url === readerFor);
  const open = readerCve || (ed ? `${NAMES.weekly} \u00b7 ${edRange(ed)}` : readerFor === ABOUT ? 'About' : readerFor && storyOf(readerFor)?.title);
  document.title = (unreadAll ? `(${unreadAll}) ` : '') + (open ? `${open} \u00b7 Upshot` : filter === 'all' ? 'Upshot \u00b7 The week\u2019s tech news, minus the noise' : `${label(filter)} \u00b7 Upshot`);
}
// With a story open beside the list, the list's first stop (shown on focus) jumps to the story, so the keyboard needn't
// walk every row to get there.
$('to-reader').addEventListener('click', e => { e.preventDefault(); $('reader').focus({ preventScroll: true }); });
const syncReadAll = () => { $('read-all').disabled = !shown.some(isUnread); };
function confirmReadAll() {
  const n = shown.filter(isUnread).length;
  if (!n) return;
  $('confirm-msg').textContent = `Mark ${n === 1 ? 'the' : n} unread ${listNoun(n)} as read?`;
  closeMenus();
  $('confirm-read').returnValue = '';
  $('confirm-read').showModal();
  $('confirm-read').querySelector('.primary').focus();
}
$('read-all').onclick = confirmReadAll;
$('bar-keys').onclick = () => $('keys').showModal();
$('confirm-read').addEventListener('close', () => { if ($('confirm-read').returnValue === 'ok') markAllRead(shown); });
// The "…" on the selected story: the one open, or the one just closed, as Feedbin keeps its row selected. It's one element,
// moved after that row; a redraw of the list detaches it, so it's held here and put back.
const more = $('card-more'), morePop = $('more-pop'), moreBtn = $('card-more-btn');  // getElementById can't find them while detached
const selectedUrl = () => { const u = readerFor ?? lastClosed; return items.some(i => i.url === u) ? u : null; };  // a story's: an edition's or a CVE's row has no "…"
function placeMore() {
  const card = selectedUrl() && cardFor(selectedUrl());
  if (!card) { closeMore(); more.hidden = true; return; }
  if (card.nextElementSibling !== more) { closeMore(); card.after(more); }
  more.hidden = false;
}
const closeMore = () => { morePop.hidden = true; moreBtn.setAttribute('aria-expanded', 'false'); };
moreBtn.onclick = e => {
  e.stopPropagation();
  const open = morePop.hidden;
  closeMenus();
  morePop.hidden = !open;
  // Opened near the bottom, it would run under the screen's edge (or a phone's toolbar): it opens upward instead.
  morePop.classList.remove('up');
  if (open) { const bar = $('list-bar').getBoundingClientRect(), floor = phone.matches && bar.height ? bar.top : innerHeight;
    if (morePop.getBoundingClientRect().bottom > floor - 8) morePop.classList.add('up'); }
  moreBtn.setAttribute('aria-expanded', String(open));
  if (open) {
    const i = items.find(o => o.url === selectedUrl()), name = i && vendorToWatch(i);
    $('more-watch').hidden = !name;
    if (name) { $('more-watch').dataset.name = name; $('more-watch').lastElementChild.textContent = `Add ${name} to Exposure`; }
    const cve = i && storyCve(i);
    $('more-track').hidden = !cve;
    if (cve) { $('more-track').dataset.cve = cve; $('more-track').lastElementChild.textContent = `${isTracked(cve) ? 'Stop tracking' : 'Track'} ${cve}`; }
    $('read-above').focus({ preventScroll: true });
  }
};
// The CVE a story is about, to track from its menu or with T: the one its headline names, else its first.
const storyCve = i => (i.cves || []).find(c => i.title.includes(c)) || i.cves?.[0] || '';
// The vendor a story is about, to add from its menu: of its CVEs' vendors, the one its headline or a CVE's name says, else the
// first; none already in the stack. A vendor shipping another's component (Siemens with PHP inside) isn't the story's.
function vendorToWatch(i) {
  const cs = cvesOf(i), vendors = [...new Set(cs.flatMap(c => (c.sys || []).map(n => n.split(' / ')[0])))].filter(v => !inUse(v));
  const says = text => vendors.find(v => Stack.hasWord(text.toLowerCase(), v.toLowerCase()));
  return says(i.title) || cs.map(c => says(c.name || '')).find(Boolean) || vendors[0] || '';
}
morePop.onclick = e => {
  e.stopPropagation();
  const id = e.target.closest('button')?.id, at = shown.findIndex(i => i.url === selectedUrl());
  if (!id || at < 0) return;
  closeMore();
  if (id === 'more-track') { toggleTrack($('more-track').dataset.cve); moreBtn.focus({ preventScroll: true }); return; }
  if (id === 'more-watch') { addTerms([$('more-watch').dataset.name]); moreBtn.focus({ preventScroll: true }); return; }
  markAllRead(id === 'read-above' ? shown.slice(0, at) : shown.slice(at + 1));
  moreBtn.focus({ preventScroll: true });
};
function markUnread(url) {
  readSet.delete(url); saveRead();
  if (older(url)) { kept.add(url); saveKept(); }
  noteMark(url, 0, 0);
  cardFor(url)?.classList.remove('read');
  renderFilters();
}
// The reader's read/unread switch, after Feedbin's: opening a story marks it read; this takes that back.
function syncUnread() {
  const unread = !!readerFor && !isRead(readerFor), label = unread ? 'Mark as read' : 'Mark as unread';
  $('reader-unread').classList.toggle('unread', unread);
  $('reader-unread').setAttribute('aria-label', label);
  $('reader-unread').title = label;
}
function toggleRead() {
  if (!readerFor || readerFor === ABOUT) return;
  if (isRead(readerFor)) markUnread(readerFor); else markRead(readerFor);
  syncUnread();
  $('status').textContent = isRead(readerFor) ? 'Marked as read' : 'Marked as unread';
}
$('reader-unread').onclick = toggleRead;
// Read later, the reader's bookmark (`s`): saving or unsaving the open story. Reading it leaves it saved.
function syncLater() {
  const on = !!readerFor && isSaved(readerFor), label = on ? 'Remove from Read later' : 'Read later';
  $('reader-later').setAttribute('aria-pressed', String(on));
  $('reader-later').setAttribute('aria-label', label);
  $('reader-later').title = label;
}
function toggleLater() {
  const url = readerFor;
  if (!url || url === ABOUT || document.body.classList.contains('edition-open')) return;  // an edition isn't saved: Read later lists stories
  loadSync();  // another tab's saves first: see loadSync
  const on = isSaved(url) ? 0 : 1;
  if (on && laterFull()) return;
  const story = readerStory?.url === url ? readerStory : storyOf(url);
  if (on || syncOn) later[url] = on ? [1, Date.now(), ...(story ? [cardOf(story)] : [])] : [0, Date.now()]; else delete later[url];
  if (syncOn) { laterPending.add(url); queuePush(); }
  if (!saveLater()) return void loadSync();  // storage full (put said so): back to what's stored
  cardFor(url)?.classList.toggle('saved', !!on);
  renderFilters();
  syncLater();
  $('status').textContent = on ? 'Saved to Read later' : 'Removed from Read later';
}
$('reader-later').onclick = toggleLater;

// Listen (the headphones in the reader's bar, or l) plays the story's audio, made after each build by audio.py: the
// headline, the upshot, then the article, read by Kokoro and kept in the public audio bucket (data.audio) with the second
// each block of the page starts. The frame hands over its blocks and marks the one playing (SWIPE_REPORTER); a click on a
// block plays from there. It's one <audio> element, so it plays on with the phone locked, with lock-screen controls
// through the Media Session. A story without audio (not voiced yet, or a site without the bucket) has no button.
const AUDIO_VERSION = 1;  // audio.py VERSION
const RATES = [1, 1.25, 1.5];  // the rows of #listen-rates
let listenRate = RATES.includes(+localStorage.getItem('listenRate')) ? +localStorage.getItem('listenRate') : 1;
let audioBase = null, voiced = new Map();  // the bucket, and the stories in its index: key → { card, r }
let heard = null;   // the open story's audio, once its timings are in: { url, src, meta: { d, t, n, full, card } }
let listen = null;  // while it plays: { url, meta: its timings, kept with it (heard moves on as the next story opens), blocks, marks: whether the frame's blocks are the ones timed, at: the block playing }
const player = new Audio();
player.preload = 'none';
const audioKey = async url => [...new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(url)))].map(b => b.toString(16).padStart(2, '0')).join('');  // worker.js keyFor
const frameNow = () => $('reader-body').querySelector('iframe[srcdoc]:not(.loading)')?.contentWindow;
// Which stories have audio: the bucket's index, read on load and with each build (kept five minutes), so the page never asks for one that isn't there.
function loadVoiced(base) {
  audioBase = base || null;
  if (!audioBase || isOffline()) return;  // read again when the page is back online
  fetch(`${audioBase}/_index.json`).then(r => r.ok ? r.json() : {}).then(index => {
    voiced = new Map(Object.entries(index).filter(([, e]) => e?.v === AUDIO_VERSION));
    if (readerFor) findAudio(readerFor);
  }).catch(() => {});
}
// The open story's timings, if it has audio; the button shows once they're in. It keeps its state until the new story's
// answer is known, so moving between two voiced stories doesn't blink it out for the timings' round trip. Tapped in
// between, it does nothing (toggleListen wants heard for readerFor).
async function findAudio(url) {
  const show = on => { if (readerFor === url) $('reader-listen').hidden = !on; };
  if (heard?.url === url) return show(true);
  heard = null;
  if (!audioBase || !voiced.size || isOffline()) return show(false);
  const key = await audioKey(url), entry = voiced.get(key);
  if (!entry) return show(false);
  if (readerFor !== url) return;
  const name = `${key}-${AUDIO_VERSION}${entry.r ? `-${entry.r}` : ''}`;  // a story voiced again has its revision in the name (audio.py audio_name)
  try {
    const meta = await (await fetch(`${audioBase}/${name}.json`)).json();
    if (readerFor !== url) return;
    if (!Array.isArray(meta?.t) || !(meta.d > 0)) return show(false);
    heard = { url, src: `${audioBase}/${name}.m4a`, meta: { ...meta, card: !!entry.card } };
    show(true);
  } catch { show(false); }  // no timings, no button
}
// Where a story was left on this device, so it opens there again: the article's block at the top of the view with the
// frame's block count (`readAt`, since a card and its article differ), and Listen's second (`heardAt`). The newest 100 of each.
const leftOff = (k, url) => stored(k, {})[url];
function leaveOff(k, url, v) {
  const m = stored(k, {});
  delete m[url];
  if (v != null) m[url] = v;
  for (const u of Object.keys(m).slice(0, -100)) delete m[u];
  try { put(k, m); } catch {}  // storage full or blocked: it just won't resume
}
// A few seconds back from where it stopped, as podcast players do; near either end there's nothing to resume.
let heardNoted = 0;
function noteHeard() {
  if (!listen) return;
  const t = player.currentTime;
  heardNoted = Date.now();
  leaveOff('heardAt', listen.url, t > 5 && t < listen.meta.d - 5 ? Math.round(t) : null);
}
function toggleListen() {
  if (listen) return stopListening();
  if (!heard || heard.url !== readerFor) return;
  if (player.src !== heard.src || player.error) player.src = heard.src;  // again after a failed load: the element won't retry the same file by itself
  const from = reads('r') ? Math.max(0, (+leftOff('heardAt', heard.url) || 0) - 3) : 0;  // Settings › Reading can turn this off
  player.currentTime = from;
  // Safari ignores a seek before the file's start is in; unless a click on a block has moved it since.
  if (from && !player.readyState) player.addEventListener('loadedmetadata', () => { if (player.currentTime < 1) player.currentTime = from; }, { once: true });
  player.playbackRate = listenRate;
  player.play().catch(() => drawListen());  // in the tap itself, which Safari requires; refused, the bar offers Play
  listen = { url: heard.url, meta: heard.meta, blocks: [], marks: false, at: -1 };
  frameNow()?.postMessage({ tw: 'listen' }, '*');  // the frame answers with its blocks (sayable)
  setMediaSession();
  drawListen();
}
// The frame's blocks: marked while the audio plays if they're the ones audio.py timed. A long story's audio stops after
// the upshot, so its page holds more blocks than were timed. A card's audio is the card whole: once the article has
// replaced it, until the story is voiced again, its paragraphs aren't what's playing.
function heardBlocks(blocks) {
  if (!listen || !Array.isArray(blocks)) return;
  const { n, full, card } = listen.meta;
  listen.blocks = blocks;
  listen.marks = full || card ? blocks.length === n : blocks.length >= n;
  listen.at = -1;
  followAudio();
}
function blockAt(time) {
  const t = listen.meta.t;
  let n = 0;
  while (n + 1 < t.length && t[n + 1] <= time + 0.05) n++;
  return n;
}
// The next block Settings doesn't hide, from n on in the direction given; -1 past the end.
const shownBlock = (n, dir = 1) => { const b = listen.blocks; while (b[n]?.hidden) n += dir; return n >= 0 && n < listen.meta.t.length ? n : -1; };
function followAudio() {
  if (!listen) return;
  if (listen.marks) {
    let n = blockAt(player.currentTime);
    if (listen.blocks[n]?.hidden) {  // a hidden section (an edition's topic turned off): on to the next one shown
      n = shownBlock(n);
      if (n < 0) return stopListening();
      player.currentTime = listen.meta.t[n];
    }
    if (n !== listen.at) { listen.at = n; toFrame({ tw: 'said', n }); }
  }
  drawListen();
}
function seekBlock(n) {
  if (!listen) return;
  const t = listen.meta.t;
  if (listen.marks) { const k = shownBlock(Math.max(0, Math.min(t.length - 1, n)), n < listen.at ? -1 : 1); player.currentTime = t[k < 0 ? Math.max(0, listen.at) : k]; }
  else player.currentTime = Math.max(0, Math.min(listen.meta.d, player.currentTime + (n < listen.at ? -15 : 15)));  // no marks: 15 seconds a step
  if (player.paused) player.play().catch(() => {});
  followAudio();
}
const stepBlock = dir => seekBlock((listen?.at ?? 0) + dir);
function stopListening() {
  if (!listen) return;
  noteHeard();
  listen = null;
  player.pause();
  toFrame({ tw: 'said', n: -1 });
  navigator.mediaSession.playbackState = 'none'; navigator.mediaSession.metadata = null;  // off the lock screen
  $('listen-rates').hidePopover();
  drawListen();
}
function setMediaSession() {
  const i = items.find(x => x.url === listen.url);
  navigator.mediaSession.metadata = new MediaMetadata({ title: i?.title || '', artist: i ? source(i) : '', album: 'Upshot',
    artwork: [{ src: new URL('/icon-512.png', location.href).href, sizes: '512x512', type: 'image/png' }] });
  const on = (action, fn) => { try { navigator.mediaSession.setActionHandler(action, fn); } catch {} };  // an action the browser doesn't know
  on('play', () => player.play());
  on('pause', () => player.pause());
  on('stop', stopListening);
  on('seekbackward', () => { player.currentTime = Math.max(0, player.currentTime - 15); });
  on('seekforward', () => { if (listen) player.currentTime = Math.min(listen.meta.d, player.currentTime + 15); });
  on('previoustrack', () => stepBlock(-1));
  on('nexttrack', () => stepBlock(1));
}
function drawListen() {
  const l = listen;
  $('listen-bar').hidden = !l;
  $('reader-listen').setAttribute('aria-pressed', String(!!l));
  $('reader-listen').title = $('reader-listen').ariaLabel = l ? 'Stop listening' : 'Listen';
  if (!l) return;
  const playing = !player.paused, { d, t, full } = l.meta, at = Math.max(0, l.at);
  $('listen-bar').classList.toggle('playing', playing);
  $('listen-play').title = $('listen-play').ariaLabel = playing ? 'Pause' : 'Play';
  navigator.mediaSession.playbackState = playing ? 'playing' : 'paused';
  $('listen-prev').disabled = l.marks ? at === 0 : player.currentTime < 1;
  $('listen-next').disabled = l.marks && at === t.length - 1;
  // Where it is: the upshot, or the heading above (the story's own title before its first).
  const b = l.marks && l.blocks[at];
  $('listen-what').textContent = b?.kind === 'upshot' ? 'The upshot'
    : (b && l.blocks.slice(0, at + 1).findLast(x => x.kind === 'title' || x.kind === 'head')?.text) || items.find(x => x.url === l.url)?.title || '';
  const left = Math.max(0, d - player.currentTime) / listenRate;
  $('listen-left').textContent = `${Math.max(1, Math.round(left / 60))} min left${full ? '' : ' · Summary only'}`;
  $('listen-done').style.width = `${Math.min(100, 100 * player.currentTime / d)}%`;
  $('listen-rate').textContent = `${listenRate}×`;
  $('listen-rate').ariaLabel = `Speed, ${listenRate} times`;
  for (const b of $('listen-rates').children) b.ariaPressed = String(+b.dataset.rate === listenRate);
}
player.addEventListener('timeupdate', () => { followAudio(); if (Date.now() - heardNoted > 5000) noteHeard(); });
// Audio plays only while a story is being listened to: after Stop, a media key or the lock screen's Play (its handler, or the
// browser's own) would otherwise play it with no bar on the page to stop it. toggleListen sets `listen` before this fires.
player.addEventListener('play', () => (listen ? drawListen() : player.pause()));
player.addEventListener('pause', () => { noteHeard(); drawListen(); });
player.addEventListener('ended', stopListening);
player.addEventListener('error', () => { if (listen) { stopListening(); $('reader-listen').hidden = true; } });  // the file's gone: no button for it
$('reader-listen').onclick = toggleListen;
$('listen-play').onclick = () => player.paused ? player.play().catch(() => {}) : player.pause();
$('listen-prev').onclick = () => stepBlock(-1);
$('listen-next').onclick = () => stepBlock(1);
$('listen-stop').onclick = stopListening;
// The speeds open above their button, its right edge to theirs. The browser opens and dismisses them, and gives focus back.
$('listen-rates').addEventListener('beforetoggle', e => {
  if (e.newState !== 'open') return;
  const r = $('listen-rate').getBoundingClientRect(), html = document.documentElement;
  $('listen-rates').style.inset = `auto ${html.clientWidth - r.right}px ${html.clientHeight - r.top + 6}px auto`;
});
$('listen-rates').onclick = e => {
  const b = e.target.closest('[data-rate]');
  if (!b) return;
  $('listen-rates').hidePopover();
  setListenRate(+b.dataset.rate);
};
// The speed, from the Listen bar or Settings: kept, and synced as "100", "125" or "150" (the sync server takes no dots).
function setListenRate(r, fromSync = false) {
  listenRate = r;
  localStorage.setItem('listenRate', String(listenRate));
  player.playbackRate = listenRate;
  drawListen();
  drawSettings();
  if (!fromSync) notePref('listenRate');
}
addEventListener('pagehide', stopListening);

// "Updated 2h ago" at the top of the feed; a number that keeps growing means builds have stopped.
const agoText = mins => (mins < 1 ? 'just now' : mins < 60 ? `${Math.floor(mins)}m ago`
  : mins < 48 * 60 ? `${Math.floor(mins / 60)}h ago` : `${Math.floor(mins / 1440)}d ago`);
function showUpdated() {
  const mins = Math.max(0, (Date.now() - Date.parse(generatedAt)) / 60e3), ago = agoText(mins);  // none on an empty feed
  $('stale').hidden = mins < STALE_MINUTES || isOffline();  // offline, the status line says why nothing's new
  for (const el of [$('updated'), $('bar-updated')]) {  // the sidebar's foot, or a phone's bottom bar
    el.dateTime = generatedAt;
    el.title = new Date(generatedAt).toLocaleString();
    el.innerHTML = `${isOffline() ? 'Offline · <span>updated </span>' : '<span>Updated </span>'}${ago}`;
    el.hidden = !$('stale').hidden;  // one slot, two states: the late bar says the same thing, where it can be acted on
  }
  if (!checking) $('stale-msg').textContent = `Last updated ${ago}`;
}
// The late bar's one action: look for a new build now, rather than at the next 15-minute check.
let checking = false;
$('stale-check').onclick = async () => {
  const b = $('stale-check'), before = generatedAt;
  checking = true; b.disabled = true; b.classList.add('checking');
  try { await load(); } catch {}
  b.disabled = false; b.classList.remove('checking');
  if (generatedAt !== before) { checking = false; return showUpdated(); }  // new stories: the list redrew, and the bar goes
  $('stale-msg').textContent = 'No new stories yet'; sayQuietly('No new stories yet');
  setTimeout(() => { checking = false; showUpdated(); }, 2500);
};
// Redraws only when a new build has landed, keeping the filter, search and loaded depth.
function load() {
  // The first load takes the request index.html's inline script started, so the stories don't wait for this file (data.json
  // is max-age=0, so that one revalidates too); later loads ask afresh.
  const res = window.firstData || fetch('/data.json', { cache: 'no-cache' });  // absolute: the page is also served at /read/…
  window.firstData = null;
  return res.then(r => {
    const was = fromCache;
    fromCache = r.headers.has('X-From-Cache');
    if (was && !fromCache) backOnline();
    // Cached while the browser says it's online (a fetch on waking, before the network is up): asked again soon, not in 15 minutes.
    if (fromCache && navigator.onLine) { clearTimeout(cachedRetry); cachedRetry = setTimeout(check, 30e3); }
    return r.json();
  }).then(data => {
    if (generatedAt !== null && !(Date.parse(data.generated_at) > Date.parse(generatedAt))) return;  // the same build, or an older one answering late
    const refresh = generatedAt !== null;
    generatedAt = data.generated_at;
    showUpdated();
    items = data.items || [];
    sources = data.sources || [];  // every feed's name and site (build.py), for Settings › Sources
    feedPublishers = data.publishers || [];  // every feed's name (build.py), for muting one with no story on the site now
    cveInfo = data.cves || {};  // a summary of each CVE stories name (cves.py)
    cvePages.clear();  // a new build may have changed their pages
    stackMemo.clear(); viaMemo.clear(); stackPool = null;  // the menu's names and counts too
    needAliases();
    loadVoiced(data.audio);  // each build, as audio for its stories arrives
    if (!since) {  // just before the fifth newest, if the last day holds fewer
      const fifth = items.map(arrived).sort((a, b) => b - a)[FRESH_MIN - 1] ?? Infinity;
      localStorage.setItem('since', since = new Date(Math.min(Date.parse(generatedAt) - FRESH_MS, fifth - 1)).toISOString());
    }
    try { tz = data.tz && new Intl.DateTimeFormat('en-US', { timeZone: data.tz }) && data.tz; } catch { tz = undefined; }  // unknown zone: the device's
    indexSlugs();
    // Newest first, by the same age each row shows, so the list never reads 7h, 15h, 11h. Stable: score breaks ties.
    items = items.map(i => [ageMins(i), i]).sort((a, b) => a[0] - b[0]).map(([, i]) => i);
    weekly = data.weekly;
    editions = data.editions || [];  // The Weekly Upshot (editions.py), newest first
    icons = new Set(data.icons || []);
    iconArt = data.iconArt || {};
    pruneRead();
    if (!refresh) {  // a list named in the address: opened in place of the topics, on a phone too
      const t = new URLSearchParams(location.search).get('topic');
      if (t && Object.hasOwn(NAMES, t)) { filter = t; if (!history.state) history.replaceState({ list: true, f: t }, ''); }
    }
    setPicks(data.weekly);
    renderFilters();
    renderItems(refresh);
    if (!refresh) {  // where the page starts is no move: no slide
      document.body.classList.add('paging');
      syncFromUrl(); syncHome(); showList(false);  // opens on the stories
      if (phone.matches && localStorage.getItem('welcome')) showWelcome();  // after a story a link opened, which ends it
      nextPaint('paging');
    }
    (window.requestIdleCallback || (f => setTimeout(f, 1000)))(prefetchArticles);  // the new top stories, after a refresh too
  });
}
let readerFor = null;
// Docked, the list stays usable while an article is open, unless the reader's full screen; the header's menu stays either way.
const setInert = () => {
  const off = document.body.classList.contains('reading') && !docked.matches, full = document.body.classList.contains('full') && docked.matches;
  // The header's hidden but its controls (CSS). The phone's search drawer is one of these, and stays out of reach while closed.
  document.querySelectorAll('.feed, #top').forEach(el => { el.inert = off || (full && el.tagName !== 'HEADER') || (el.id === 'search-drawer' && !searching())
    || (el.id === 'list-bar' && phone.matches && document.body.classList.contains('home')); });  // the phone's topics: as syncHome
  // Docked, the reader's pane and its display options are there with no story open, so it's never hidden from a screen reader.
  $('reader').setAttribute('aria-hidden', String(!document.body.classList.contains('reading') && !docked.matches));
  $('reader').setAttribute('aria-modal', String(!docked.matches));
};
docked.addEventListener('change', setInert);  // resizing never strands an inert list
setInert();
// Crossing the breakpoint changes where the reader sits, not whether it's open: no slide (a closed one would fly off).
docked.addEventListener('change', () => {
  document.body.classList.add('dragging');
  nextPaint('dragging');
});
// The row that's selected: the story open, or on a phone the one just closed, still highlighted as Feedbin's is.
const currentUrl = () => readerFor ?? (phone.matches ? lastClosed : null);
const markCurrent = url => {
  document.querySelectorAll('a.card').forEach(a => {
    if (url && a.getAttribute('href') === url) a.setAttribute('aria-current', 'true'); else a.removeAttribute('aria-current');
  });
  placeMore();
};

const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
// Inside the article frame, the only script allowed is this one. It must pass two policies: the frame's own (by nonce)
// and the page's, which a srcdoc frame inherits (by hash, in site/_headers; tests/csp.test.js keeps it current). It reports rightward swipes to the
// page so the reader can follow the finger, forwards Escape, j/k, ←/→ and Cmd/Ctrl+K, and takes theme and typeface changes. The frame has no same-origin access; it can only postMessage.
const SWIPE_REPORTER = `let s = null;
const send = (tw, t) => parent.postMessage({ tw, x: t && t.screenX }, '*');
addEventListener('touchstart', e => { const t = e.touches[0]; s = { x: t.screenX, y: t.screenY, ax: null }; }, { passive: true });
addEventListener('touchmove', e => {
  if (!s) return;
  const t = e.touches[0], dx = t.screenX - s.x, dy = t.screenY - s.y;
  if (!s.ax && Math.hypot(dx, dy) > 10) { s.ax = dx > Math.abs(dy) ? 'x' : 'y'; if (s.ax === 'x') send('start', { screenX: s.x }); }
  if (s.ax === 'x') { e.preventDefault(); send('move', t); }
}, { passive: false });
const end = () => { if (s && s.ax === 'x') send('end'); s = null; };
addEventListener('touchend', end); addEventListener('touchcancel', end);
addEventListener('DOMContentLoaded', () => parent.postMessage({ tw: 'drawn' }, '*'));  // before images: an edition shows on this
// A picture that won't load (moved, or blocked by its publisher) is left out rather than leave a broken box or a gap: an
// edition's image with its figure, an article's with whatever held only it (withoutMedia, as one picture).
addEventListener('error', e => {
  const t = e.target;
  if (t.matches?.('.hero img')) return t.closest('.hero').remove();
  if (!t.matches?.('main img, main video')) return;
  let el = t.closest('picture') || t, up = el.parentElement;
  el.remove();
  while (up && up.tagName !== 'MAIN' && !up.textContent.trim() && !up.querySelector('img, svg, hr, video')) { el = up; up = up.parentElement; el.remove(); }
  const fig = up?.closest('figure');
  if (fig && !fig.querySelector('img, svg, video')) fig.remove();
}, true);
addEventListener('message', e => {
  if (e.source !== parent || !e.data) return;
  if (e.data.tw === 'page') page(e.data.up);
  if (e.data.tw === 'go') {  // where the reader left this story, if the page has the same blocks it had then
    const all = leaves();
    if (all.length === e.data.of && all[e.data.n]) all[e.data.n].scrollIntoView({ block: 'start' });
  }
  if (e.data.tw === 'theme') {  // the page's theme toggle
    document.documentElement.dataset.theme = e.data.theme;
    getComputedStyle(document.body).color;  // apply the new colors now, not at a paint the page's crossfade is holding back
    parent.postMessage({ tw: 'themed' }, '*');
  }
  if (e.data.tw === 'font') {  // a typeface picked: its stylesheet in place of the last, in this frame
    const hold = holdPlace();
    document.getElementById('faces').textContent = e.data.css;
    document.documentElement.dataset.font = e.data.font;
    document.fonts.ready.then(() => hold(450));
  }
  if (e.data.tw === 'size' || e.data.tw === 'fluid') {
    const root = document.documentElement, k = e.data.tw;
    if (root.dataset[k] === e.data[k]) return;
    const hold = holdPlace();
    root.classList.add('glide'); clearTimeout(glideTimer); glideTimer = setTimeout(() => root.classList.remove('glide'), 400);  // see main's glide
    root.dataset[k] = e.data[k];
    hold(450);  // through the glide
  }
});
let glideTimer;
// The text reflows on a typeface, size or width change (fluid width, full screen, a resized window), so the block at the top
// of the view is held there, frame by frame for the given time, as scroll anchoring does where the browser has it.
const topBlock = () => { const held = [...(document.querySelector('main')?.children || [])].find(n => n.getBoundingClientRect().bottom > 0); return held && { held, was: held.getBoundingClientRect().top }; };
const holdFor = (place, ms) => { if (!place) return; const end = performance.now() + ms;
  const keep = () => { scrollBy(0, place.held.getBoundingClientRect().top - place.was); if (performance.now() < end) requestAnimationFrame(keep); };
  keep(); };
const holdPlace = () => { const place = topBlock(); return ms => holdFor(place, ms); };
// A resize reflows before its event fires, so the place is the one noted at the last scroll.
let place = null;
addEventListener('scroll', () => requestAnimationFrame(() => { place = topBlock(); }), { passive: true });
addEventListener('load', () => { place = topBlock(); });
addEventListener('resize', () => holdFor(place, 300));
// Where the reader is, once scrolling stops, so the page can open the story there again: the innermost block (a paragraph,
// heading, list item, picture) at the top of the view, or -1 near the top or at the end, where there's nothing to come back to.
const LEAF = 'p, li, blockquote, pre, figure, table, dt, dd, .todo';
const leaves = () => [...document.querySelectorAll('main :is(h1, h2, h3, h4, h5, h6, ' + LEAF + ')')].filter(n => !n.parentElement.closest(LEAF));
let atTimer;
addEventListener('scroll', () => { clearTimeout(atTimer); atTimer = setTimeout(() => {
  const all = leaves(), end = scrollY + innerHeight >= document.documentElement.scrollHeight - 2;
  const n = scrollY < innerHeight / 2 || end ? -1 : all.findIndex(b => b.getBoundingClientRect().bottom > 0);
  parent.postMessage({ tw: 'at', n: n, of: all.length }, '*');
}, 300); }, { passive: true });
// A key's message waits for its event to finish: the page may remove this frame on it, and Chrome, which gives the frame its
// own process, then never hears the key was handled (a Playwright press hangs on that).
const tell = m => setTimeout(() => parent.postMessage(m, '*'));
// Space pages through the article; at its end, the page opens the next unread story.
const page = up => {
  if (!up && scrollY + innerHeight >= document.documentElement.scrollHeight - 2) return tell({ tw: 'next' });
  scrollBy({ top: (up ? -1 : 1) * (innerHeight - 40), behavior: 'smooth' });
};
// Listen: the page plays the story's audio; this frame hands it the page's blocks (headings, paragraphs, list items,
// quotes, and the upshot as one: audio.mjs builds the same list to time the audio), marks the block playing, and on a
// click says which block to play from.
let said = null;
addEventListener('message', e => {
  if (e.source !== parent || !e.data) return;
  if (e.data.tw === 'listen') {
    said = [...document.querySelectorAll('main :is(h1, h2, h3, h4, h5, h6, p, li, blockquote, dt, dd), .todo')]
      .filter(n => !n.parentElement.closest('p, li, blockquote, dt, dd, .todo') && !n.closest('.meta, .status') && n.innerText.trim());
    said.forEach(n => n.classList.add('sayable'));
    parent.postMessage({ tw: 'sayable', blocks: said.map(n => ({
      text: n.innerText.trim().split('\\n').map(l => l.trim()).filter(Boolean).join('. '),  // the upshot's lines: a pause after each
      kind: n.tagName === 'H1' ? 'title' : /^H[2-6]$/.test(n.tagName) ? 'head' : n.matches('.todo') ? 'upshot' : 'text', hidden: !!n.closest('.veiled') })) }, '*');
  }
  if (e.data.tw === 'said') {
    document.documentElement.classList.toggle('listening', e.data.n >= 0);
    const was = document.querySelector('.said'), n = said && said[e.data.n];
    if (was && was !== n) was.classList.remove('said');
    if (!n) return;
    n.classList.add('said');
    const r = n.getBoundingClientRect();
    if (r.top < 0 || r.bottom > innerHeight) n.scrollIntoView({ block: r.height > innerHeight * .8 ? 'start' : 'center', behavior: 'smooth' });
  }
});
addEventListener('click', e => {
  if (!said || !document.documentElement.classList.contains('listening') || e.target.closest('a') || !getSelection().isCollapsed) return;
  const n = said.findIndex(b => b.contains(e.target));
  if (n >= 0) parent.postMessage({ tw: 'seek', n: n }, '*');
});
// A plain click on a link in the article opens it in the page's reader of it; a modified or middle click opens the site.
// Not the headline or the "Read it on" button, which are the story itself, nor in a page so opened (data-extracted), nor an
// edition's source that's left the site (data-out), which opens at its publisher, nor any with Settings' Open links in the
// reader off (data-links-out), where the <base> sends them to a tab.
addEventListener('click', e => {
  const a = e.target.closest('main a[href^="http"]');
  if (!a || a.closest('h1, .pill') || 'out' in a.dataset || 'extracted' in document.documentElement.dataset || 'linksOut' in document.documentElement.dataset || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  parent.postMessage({ tw: 'link', href: a.href, text: a.innerText.trim() }, '*');
});
addEventListener('keydown', e => {  // keys pressed while the article has focus never reach the page
  const k = e.key.toLowerCase(), mod = e.metaKey || e.ctrlKey;
  if (e.altKey) return;
  if (k === ' ' && !mod) { e.preventDefault(); return page(e.shiftKey); }
  // Letters only without ⌘/Ctrl, so the browser keeps ⌘L, ⌘A and the rest.
  if (['escape', 'k', '?', '/'].includes(k) || (!mod && (['j', 'm', 's', 'arrowleft', 'arrowright', 'v', 'g', 'e', 'l', 'a', 't', 'x', 'w'].includes(k) || (e.shiftKey && (k === 'c' || k === 'f'))))) { e.preventDefault(); tell({ tw: 'key', key: k, mod: mod, shift: e.shiftKey }); }
});
// Esc's release too, which closes a linked page (see the link dialog's message listener).
addEventListener('keyup', e => { if (e.key === 'Escape') tell({ tw: 'keyup', key: 'escape' }); });`;

// The article frame's fonts. The article is set in the reader's typeface (Display options; it syncs, PREFS.font), Domaine
// by default, and the rest (the upshot, the date line) in Söhne, as on the page. Domaine and Söhne are licensed, Literata
// and Atkinson Hyperlegible Next open; all four are served from R2 by the Worker (worker.js), so no request leaves the
// site. A sandboxed frame has an opaque origin, which the browser caches apart every time, so a font loaded there by URL
// would download afresh for every frame (two per article) and flash the fallback meanwhile. The page fetches each once
// instead, cached as usual, and hands it to every frame inline. Until one arrives, a frame loads it by URL.
// Literata and Atkinson come as Google's latin and latin-ext subsets. Only latin is handed over; latin-ext stays a URL, so
// the browser fetches it just for an article with one of its letters (ł, ő).
const LATIN = 'U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD';
const LATIN_EXT = 'U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+0304, U+0308, U+0329, U+1D00-1DBF, U+1E00-1E9F, U+1EF2-1EFF, U+2020, U+20A0-20AB, U+20AD-20C4, U+2113, U+2C60-2C7F, U+A720-A7FF';
const face = (file, family, weight, style = 'normal', more = {}) => ({ file, family, weight, style, ...more });
const openFaces = (file, family) => ['Roman', 'Italic'].flatMap(n => [
  face(`${file}-${n}-Latin`, family, '400 700', n === 'Roman' ? 'normal' : 'italic', { range: LATIN }),
  face(`${file}-${n}-LatinExt`, family, '400 700', n === 'Roman' ? 'normal' : 'italic', { range: LATIN_EXT, byUrl: true }),
]);
// Söhne's three uprights, as on the page (index.html): every frame has them, for the upshot and the date line.
const SOHNE = [['Buch', '100 549'], ['Kraftig', '550 649'], ['Halbfett', '650 900']].map(([n, w]) => face(`Sohne-${n}`, 'Sohne', w, 'normal', { css: 'size-adjust: 108%;' }));
const SANS = 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif', SERIF = 'ui-serif, "New York", "Iowan Old Style", Charter, Georgia, serif';
// `text` and `head`: the article's and the headline's families. Domaine is tuned with size-adjust (an x-height of 0.505em),
// Söhne as on the page; the others, system fonts included, are brought to Domaine's x-height by font-size-adjust (articleDoc).
const TYPEFACES = {
  system: { text: SANS, faces: [] },
  serif: { text: SERIF, faces: [] },
  atkinson: { text: `"Atkinson Hyperlegible Next", ${SANS}`, faces: openFaces('AtkinsonNext', '"Atkinson Hyperlegible Next"') },
  domaine: {
    text: `"Domaine Text", ${SERIF}`, head: `"Domaine Display", "Domaine Text", ${SERIF}`,  // Domaine's headline cut, finer than Text at this size
    faces: [
      ...[['Regular', 400, 'normal'], ['Italic', 400, 'italic'], ['Bold', 700, 'normal'], ['BoldItalic', 700, 'italic']].map(([n, w, slant]) => face(`Domaine-Text${n}`, '"Domaine Text"', w, slant, { css: 'size-adjust: 104%;' })),
      // The Medium, declared 600 for the h1: Domaine's Semibold sets heavier than the rest of the site. Its own ascent (1.08em)
      // drops the baseline so low in a 1.25 line that the clamp clips g's tail; 97% leaves room for both g (0.233em down) and Å (0.948em up).
      face('Domaine-DisplayMedium', '"Domaine Display"', 600, 'normal', { css: 'size-adjust: 104%; ascent-override: 97%;' }),
    ],
  },
  // The page's Söhne, with its two italics; Kräftig has none, so a 600 italic takes Halbfett's.
  sohne: { text: `Sohne, ${SANS}`, faces: [face('Sohne-BuchKursiv', 'Sohne', '100 549', 'italic', { css: 'size-adjust: 108%;' }), face('Sohne-HalbfettKursiv', 'Sohne', '550 900', 'italic', { css: 'size-adjust: 108%;' })] },
  literata: { text: `Literata, ${SERIF}`, faces: openFaces('Literata', 'Literata') },
};
const savedFont = localStorage.getItem('font');
let font = Object.hasOwn(TYPEFACES, savedFont) ? savedFont : 'domaine';
const frameFonts = {};
const frameFont = f => (!f.byUrl && frameFonts[f.file]) || `${location.origin}/fonts/licensed/${f.file}`;
const facesFor = k => [...SOHNE, ...TYPEFACES[k].faces];
// The frame's @font-face rules and families for a typeface, as one stylesheet: the relay swaps it in place to change typeface.
// Offline, only faces already handed over as data: a URL would fail (latin-ext, or a font that never arrived).
const facesCss = k => facesFor(k).filter(f => !isOffline() || (!f.byUrl && frameFonts[f.file])).map(f => `@font-face { font-family: ${f.family}; src: url("${frameFont(f)}") format("woff2"); font-weight: ${f.weight}; font-style: ${f.style};${f.range ? ` unicode-range: ${f.range};` : ''} ${f.css || ''} font-display: swap; }`).join('\n')
  + `\n:root { --face: ${TYPEFACES[k].text}; --face-head: ${TYPEFACES[k].head || 'var(--face)'}; }`;
// Fetched when the first story opens, or a typeface is picked: a visit that opens nothing never downloads them, and only
// the typeface in use is fetched. That story's frame waits for them (briefly; then it loads them by URL), so it doesn't draw
// in a fallback first.
const fontsReady = {}, fontsDone = new Set();
const frameFontsReady = k => (fontsReady[k] ||= Promise.race([loadFrameFonts(facesFor(k)), new Promise(done => setTimeout(done, 1500))]).then(() => { fontsDone.add(k); }));
function loadFrameFonts(faces) {
  return Promise.all(faces.filter(f => !f.byUrl && !frameFonts[f.file]).map(f =>
    // Without credentials, as the page's preload of Söhne asks, so the preloaded copy is reused rather than fetched again.
    fetch(frameFont(f), { credentials: 'omit' }).then(r => (r.ok ? r.blob() : Promise.reject())).then(b => new Promise(done => {
      const read = new FileReader();
      read.onload = () => { frameFonts[f.file] = read.result; done(); };
      read.readAsDataURL(b);
    })).catch(() => {})));  // the URL still works
}
// The article frame can't see the page's CSS variables, so it gets both palettes, read from the page's own
// tokens, and the relay flips data-theme on it when the theme changes.
function frameVars(theme) {
  const probe = Object.assign(document.createElement('div'), { hidden: true });
  probe.dataset.theme = theme;
  document.body.append(probe);
  const cs = getComputedStyle(probe);
  const out = `color-scheme: ${theme}; ` + ["--accent", "--accent-soft", "--bg", "--bg-card", "--bg-card-hover", "--border", "--border-strong", "--text", "--text-muted", "--exploited", "--exploited-text", "--exploited-ink", "--accent-contrast", "--caution-ink", ...Object.keys(CATS).map(c => `--cat-${c}`)].map(v => `${v}: ${cs.getPropertyValue(v).trim()};`).join(' ');
  probe.remove();
  return out;
}
const iconSlug = name => name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');  // same rule as build.py slug()
// The publisher's icon, or its initial when the build found none, so a row or the reader bar never starts blank.
function iconFor(publisher) {
  const slug = iconSlug(publisher);
  return { has: icons.has(slug), src: `/icons/${slug}.png`, art: iconArt[slug] || '', mono: (publisher.match(/[a-z0-9]/i) || ['·'])[0].toUpperCase() };
}
const iconHtml = publisher => { const f = iconFor(publisher); return f.has
  ? `<img class="src-icon" src="${f.src}" alt="" width="20" height="20" loading="lazy" decoding="async" data-art="${f.art}">`
  : `<span class="src-icon src-mono" aria-hidden="true">${esc(f.mono)}</span>`; };
// Under the title, like Feedbin: when and by whom, and how long. Where it's from is in the bar above.
function storyMeta(i, byline, minutes) {
  const [y, m, d] = (i.date || '').split('-').map(Number);  // a page opened from a link may have no date
  const when = i.date ? new Date(y, m - 1, d).toLocaleDateString('en-US', { month: 'long', day: 'numeric', year: 'numeric' }) : '';
  // Bylines sometimes carry their own date: "Posted on November 8, 2026 by audra", "By Ada | Tuesday, October 27, 2026".
  let by = (byline || '').replace(/\s+/g, ' ').replace(/\s*\|.*$/, '').replace(/^(posted|published|updated)\b.*?\bby\s+/i, '').replace(/^by\s+/i, '').trim();
  if (/\b\d{4}\b/.test(by) && !Number.isNaN(Date.parse(by))) by = '';  // nothing left but a date
  // Each "·" keeps to the item before it, so a wrapped line never starts with one, and each later item holds together.
  const dots = parts => parts.filter(Boolean).map((p, k) => (k ? `<span class="nw">${p}</span>` : p)).join('\u00a0· ');
  const x = i.exploited, exploited = x ? dots([exploitedLabel(x), x.kev?.length && 'confirmed by CISA', x.ransomware && 'used in ransomware']) : '';  // the list's label, as is; ransomware only here, from CISA's catalog
  const mine = items.some(o => o.url === i.url) && marked(i) ? stackHits(i) : [];
  const flag = dots([exploited, mine.length && `<span class="in-stack" title="Matches ${esc(mine.join(', '))}">${exploited ? 'in Exposure' : 'In Exposure'}</span>`]);
  // Its CVE pages, at the end of the date line in the line's own type: the CVE, or "N CVEs" opening a menu of them (a native
  // disclosure: the frame runs no script of its own). A click is relayed like any link, and the page opens the CVE.
  const SHIELD = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 4 6v6c0 4.5 3.4 8.3 8 9 4.6-.7 8-4.5 8-9V6z"/></svg>';
  const rank = id => (cveInfo[id]?.kev ? 100 : 0) + (cveInfo[id]?.cvss?.score || 0);
  const ids = (i.cves || []).filter(id => cveInfo[id]).sort((a, b) => rank(b) - rank(a));
  const score = id => (cveInfo[id]?.cvss ? `<span class="sc">${Number(cveInfo[id].cvss.score).toFixed(1)}</span>` : '');
  const cve = !ids.length ? '' : ids.length === 1
    ? `<a class="cve-in" href="${nvdUrl(ids[0])}" title="Open the CVE page">${SHIELD}${ids[0]}</a>`
    : `<details class="cve-in cve-menu"><summary>${SHIELD}${ids.length} CVEs</summary><ul>${ids.map(id =>
      `<li><a href="${nvdUrl(id)}"><b>${id}</b><span class="nm">${esc(cveInfo[id].name || 'Details coming')}</span>${score(id)}</a></li>`).join('')}</ul></details>`;  // not looked up yet: no name or score
  const who = by ? (when ? `${when} by ${by}` : `By ${by}`) : when;
  const line = [who, minutes && `${minutes} min read`].filter(Boolean).map(esc);
  return `<div class="meta">${flag ? `<p class="flag">${flag}</p>` : ''}${dots([...line, cve])}</div>`;
}
// CVE pages (cves.py): /cve/<ID> in the reader pane. A story's CVEs are links on its flag line and in its upshot; a CVE
// on the site has a summary in data.json (cveInfo) and a page of its own (/cves/<ID>.json), fetched when it opens.
const FIX_WORDS = { none: 'No patch yet', mitigation: 'Mitigation only', patch: 'Patch available' };
const nvdUrl = id => `https://nvd.nist.gov/vuln/detail/${id}`;
const NVD_CVE = /^https:\/\/nvd\.nist\.gov\/vuln\/detail\/(CVE-\d{4}-\d{4,})$/;
const CVE_ID = /\bCVE-\d{4}-\d{4,}\b/g;
const pct = s => (s >= .999 ? '>99.9%' : s >= .1 ? `${Math.round(s * 100)}%` : `${(s * 100).toFixed(1)}%`);  // cves.py pct
const cveLink = id => `<a class="cve-link" href="${nvdUrl(id)}">${id}</a>`;  // the frame relays the click; a modified click opens NVD
const linkCves = text => esc(text).replace(CVE_ID, m => (cveInfo[m] ? cveLink(m) : m));
// The same in a stored article: its text's CVE IDs become links, not ones already inside a link. Parsed inert, as the
// reader's own copy; nothing in it runs.
function linkArticleCves(html) {
  if (!Object.keys(cveInfo).length || !CVE_ID.test(html)) return html;
  CVE_ID.lastIndex = 0;
  const doc = new DOMParser().parseFromString(`<body>${html}`, 'text/html');
  const walk = doc.createTreeWalker(doc.body, NodeFilter.SHOW_TEXT), hits = [];
  for (let n = walk.nextNode(); n; n = walk.nextNode()) if (!n.parentElement.closest('a') && n.data.match(CVE_ID)?.some(m => cveInfo[m])) hits.push(n);
  for (const n of hits) {
    const span = doc.createElement('span');
    span.innerHTML = linkCves(n.data);
    n.replaceWith(...span.childNodes);
  }
  return doc.body.innerHTML;
}
const storiesOn = id => items.filter(o => o.cves?.includes(id)).sort((a, b) => (a.published || a.date).localeCompare(b.published || b.date));
// The upshot (written and checked by the build) with, for weekly essentials, the hand-picked "What to do" as its last line.
function summaryBox(tldr, why) {
  if (!tldr?.length) return why ? `<div class="todo"><b>What to do</b>${esc(why)}</div>` : '';
  return `<div class="todo tldr"><b>The upshot</b><ul>${tldr.map(t => `<li>${linkCves(t)}</li>`).join('')}</ul>${why ? `<p class="do"><b>What to do</b>${esc(why)}</p>` : ''}</div>`;
}
function articleDoc(i, html, nonce, why, minutes, byline) {
  return `<!doctype html><html${i.extracted ? ' data-extracted' : ''}${reads('l') ? '' : ' data-links-out'} data-theme="${document.documentElement.dataset.theme}" data-size="${textSize}" data-fluid="${fluid}" data-font="${font}"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; font-src ${location.origin} data:; img-src ${location.origin} https: data:; media-src https:; style-src 'unsafe-inline'; script-src 'nonce-${nonce}'">
<base target="_blank"><style id="faces">${facesCss(font)}</style><style>
:root { ${frameVars('light')} } :root[data-theme="dark"] { ${frameVars('dark')} }
body { margin: 0; background: var(--bg); color: var(--text); font: 1.125rem/1.65 var(--face); overflow-wrap: break-word; }
:root:is([data-font="system"], [data-font="serif"], [data-font="atkinson"], [data-font="literata"]) body { font-size-adjust: 0.505; } .meta, .todo, .status, .pill { font-size-adjust: none; }  /* at Domaine's x-height (TYPEFACES), so a text size reads the same in each. Söhne keeps the page's tuning, which reads small at its x-height; the upshot and date line stay as they are */
main { --pad: 24px; box-sizing: border-box; max-width: calc(35.5em + 2 * var(--pad)); margin: 0 auto; padding: 32px var(--pad) 96px; }  /* em, not px: about 70 characters a line at every text size (640px at the default) */
.glide main { transition: max-width .3s ease, padding .3s ease; }  /* a change of text size or fluid width glides, as Feedbin's; a resize (full screen, the columns) doesn't, or the padding that changes at 600px would slide the story into place */
a { color: var(--accent); }
h1 { display: -webkit-box; -webkit-line-clamp: 4; -webkit-box-orient: vertical; overflow: hidden; margin: 0 -.1em .4em; padding: 0 .1em; font-size: clamp(1.2444em, .8889em + 2vw, 1.5556em); font-weight: 600; line-height: 1.25; }  /* the clamp's overflow clips, so Domaine Display's ascent-override (below) keeps g, p and y inside the line; the side padding, canceled by the margin, is for a line-initial f, whose tip reaches left of its box; em, so it follows the text size (22.4–28px at the default 18px) */
:root[data-font="domaine"] .f-gap { margin-left: .12em; }  /* fGaps: the space after a word-final f, back to its width beside other letters */
h1 a { color: inherit; text-decoration: none; } h1 a:hover { text-decoration: underline; text-decoration-thickness: 2px; }
h1 { font-family: var(--face-head); text-wrap: pretty; }  /* no last word alone; balance would split a long title unevenly */
[data-size="0"] body { font-size: 1.0625rem; } [data-size="2"] body { font-size: 1.25rem; } [data-size="3"] body { font-size: 1.375rem; }  /* sized for an x-height of about half the em: Domaine Text's is 0.486, which size-adjust: 104% above brings to 0.505 */
.meta { margin-bottom: 1.8em; color: var(--text-muted); font: 370 .88em/1.45 Sohne, system-ui, sans-serif; }  /* em: follows the text size */
.nw { white-space: nowrap; }  /* a CVE ID, or a meta line's item, which holds together */
.todo { margin: 0 0 1.8em; padding: 12px 16px; border-left: 3px solid var(--accent); border-radius: 0 8px 8px 0; background: var(--bg-card); }
.tldr ul { margin: .35em 0 0; padding-left: 1.15em; font: 370 .94em/1.5 Sohne, system-ui, sans-serif; } .tldr li { text-wrap: pretty; } .tldr li + li { margin-top: .45em; }  /* sans: scanned, not read */
.tldr .do { margin: .8em 0 0; padding-top: .7em; border-top: 1px solid var(--border); font: 500 .94em/1.5 Sohne, system-ui, sans-serif; } .tldr .do b { font-size: .875em; }
.todo b { display: block; margin-bottom: 2px; color: var(--accent); font: 700 .82em/1.5 Sohne, system-ui, sans-serif; letter-spacing: .07em; text-transform: uppercase; }  /* the box's sizes are em too */
h2, h3, h4 { margin: 1.8em 0 .5em; font-weight: 700; line-height: 1.3; }
h2 { font-size: 1.2222em; } h3 { font-size: 1em; } h4 { font-size: .8889em; }  /* em: 22, 18 and 16px at the default, scaled with the text size */
ul, ol { padding-left: 1.4em; } li + li { margin-top: .35em; }
img, video { max-width: 100%; height: auto; border-radius: 8px; }
figure { margin: 1.6em 0; } figcaption { margin-top: .4em; color: var(--text-muted); font-size: .85em; }
blockquote { margin: 1.4em 0; padding-left: 1em; border-left: 3px solid var(--border-strong); color: var(--text-muted); }
code { padding: .1em .3em; border-radius: 4px; background: var(--bg-card); font: .875em ui-monospace, SFMono-Regular, Consolas, monospace; }
pre { overflow-x: auto; padding: 12px 14px; border-radius: 8px; background: var(--bg-card); font: .7222em/1.5 ui-monospace, SFMono-Regular, Consolas, monospace; white-space: pre; }
pre code { padding: 0; background: none; font: inherit; }
table { display: block; overflow-x: auto; border-collapse: collapse; font-size: .7778em; } th, td { padding: 4px 8px; border: 1px solid var(--border); } th { font-weight: 700; }
hr { border: 0; border-top: 1px solid var(--border); }
.flag { margin: 0 0 .35em; } .exploited { display: inline-flex; align-items: center; gap: 6px; font-weight: 600; } .x-word { color: var(--text); } .x-word.compromised { color: var(--caution-ink); }
.fix-pill { padding: 1px 8px; border-radius: 999px; font-size: .9em; font-weight: 700; line-height: 1.35; }  /* a chip, as in the list; not .pill, the "Read it on" button's */ .no-patch { background: var(--exploited); color: var(--exploited-text); } .patch-out, .mitigation { padding: 0; color: var(--accent); font-size: 1em; font-weight: 600; line-height: inherit; }
.mitigation { color: var(--text-muted); font-weight: 500; } .patch-out::before, .mitigation::before { content: "·"; margin-right: 6px; color: var(--text-muted); }
.meta { position: relative; } .cve-in { display: inline; color: var(--accent); font-weight: 500; text-decoration: none; white-space: nowrap; cursor: pointer; }
a.cve-in:hover, .cve-in summary:hover { text-decoration: underline; } .cve-in svg { width: .95em; height: .95em; margin-right: .25em; fill: currentColor; vertical-align: -.12em; }
.cve-in summary { display: inline; list-style: none; } .cve-in summary::-webkit-details-marker { display: none; } .cve-in summary::after { content: " \\25BE"; font-size: .8em; }
.cve-menu ul { position: absolute; z-index: 2; left: 0; top: calc(100% + 6px); box-sizing: border-box; width: min(28em, 100%); margin: 0; padding: 6px 0; list-style: none;
  border: 1px solid var(--border); border-radius: 12px; background: var(--bg-card); box-shadow: 0 24px 64px rgba(0, 0, 0, .25); white-space: normal; }
.cve-menu li + li { margin: 0; } .cve-menu a { display: flex; align-items: baseline; gap: 10px; padding: 6px 14px; color: var(--text); text-decoration: none; }
.cve-menu a:hover { background: var(--bg-card-hover); } .cve-menu b { flex: none; font-weight: 600; }
.cve-menu .nm { flex: 1; min-width: 0; overflow: hidden; color: var(--text-muted); text-overflow: ellipsis; white-space: nowrap; } .cve-menu .sc { flex: none; color: var(--text-muted); font-variant-numeric: tabular-nums; }
.in-stack { color: var(--accent); font-weight: 600; }
.cve-link { color: var(--accent); text-decoration: none; white-space: nowrap; } .cve-link:hover { text-decoration: underline; }
.late { animation: late .2s ease .4s both; } @keyframes late { from { opacity: 0; } }
.status { color: var(--text-muted); font: 370 .9375rem/1.5 Sohne, system-ui, sans-serif; }
.pill { display: inline-block; padding: 10px 18px; border: 1px solid var(--accent); border-radius: 999px; font: 600 .9375rem/1.4 Sohne, system-ui, sans-serif; text-decoration: none; }
@media (max-width: 600px) { main { --pad: 18px; padding-top: 24px; padding-bottom: 80px; } .pill { padding: 12px 18px; } }
[data-fluid="1"] main { max-width: 100%; padding-left: max(var(--pad), 6% - 20px); padding-right: max(var(--pad), 6% - 20px); }  /* Fluid width: the pane's width, its margins growing with it (66px at 1440), never narrower than the column it replaces */
/* Listen: the block being read, in a soft wash a little wider than its text; a click on any block reads from there */
.sayable:not(.todo) { border-radius: .25em; } .sayable { transition: background-color .2s, box-shadow .2s; } .listening .sayable { cursor: pointer; }
.said { background: var(--accent-soft); box-shadow: 0 0 0 .35em var(--accent-soft); } .todo.said { box-shadow: none; }
/* The Weekly Upshot (site/edition.js): a masthead over the headline, the topics' icons and colors on its sections, and under each
   paragraph its labels and sources, as a story's row has them; sources already read are gray */
.mast { display: flex; align-items: baseline; justify-content: space-between; margin: 0 0 1.1em; padding-bottom: .55em; border-bottom: 1px solid var(--border-strong); color: var(--accent); font: 700 .8em/1.4 Sohne, system-ui, sans-serif; letter-spacing: .09em; text-transform: uppercase; }
.mast .no { color: var(--text-muted); font-weight: 500; letter-spacing: .04em; text-transform: none; }
.ed-line { margin: 0 0 1.4em; }
.hero { margin: 0 0 1.6em; } .hero img { display: block; width: 100%; aspect-ratio: 1.91 / 1; object-fit: cover; border-radius: 10px; background: var(--bg-card); }  /* the share image's own shape, so nothing in it is cut */
.hero.story-lead img { aspect-ratio: auto; height: auto; }  /* a story's lead keeps its own shape */
.hero figcaption { margin-top: .45em; color: var(--text-muted); font: 370 .72em/1.3 Sohne, system-ui, sans-serif; text-align: right; } .hero figcaption a { color: inherit; }
@media (max-width: 600px) { .hero { margin-left: calc(-1 * var(--pad)); margin-right: calc(-1 * var(--pad)); } .hero img { border-radius: 0; } .hero figcaption { padding: 0 var(--pad); } }  /* edge to edge on a phone */
.cites { font: 370 .78em/1.4 Sohne, system-ui, sans-serif; } .cites a { color: var(--accent); text-decoration: none; white-space: nowrap; } .cites a:hover { text-decoration: underline; }
.cites a.was-read .ci { filter: grayscale(1); opacity: .5; } .cites .sep { color: var(--text-muted); } .tldr li .cites { font-size: .85em; }
.ci { width: 1.15em; height: 1.15em; margin-right: .3em; border-radius: 3px; vertical-align: -.22em; } .ci.mono { display: inline-grid; place-items: center; background: var(--border); color: var(--text-muted); font-size: .75em; font-weight: 700; }
.veiled { display: none !important; }  /* a section whose topic Settings turned off: still a block, so Listen's timings line up, and skipped */
.ed-veil { margin-top: 2.4em; }
.ed-sec { display: flex; align-items: center; gap: .55em; margin: 2.4em 0 .9em; padding-bottom: .45em; border-bottom: 2px solid var(--c, var(--border-strong)); font: 700 .86em/1.5 Sohne, system-ui, sans-serif; letter-spacing: .07em; text-transform: uppercase; }
.ed-sec::before { content: ""; flex: none; width: .6em; height: .6em; border-radius: 50%; background: var(--c, var(--text-muted)); }
${Object.keys(CATS).map(c => `.ed-sec[data-cat="${c}"] { --c: var(--cat-${c}); } .ed-sec[data-cat="${c}"]::before { width: 1.05em; height: 1.05em; border-radius: 0; -webkit-mask: ${topicMask(c)} center / contain no-repeat; mask: ${topicMask(c)} center / contain no-repeat; }`).join(' ')}
.lead { margin: 1.5em 0 .2em; font: 700 .94em/1.35 Sohne, system-ui, sans-serif; } .ed-sec + .lead { margin-top: 0; } .lp { margin-top: 0; }
.pfoot { display: flex; flex-wrap: wrap; align-items: center; gap: .3em .8em; margin-top: .45em; } .pfoot .cites { font-size: .76em; }
.pflag { font: 370 .76em/1 Sohne, system-ui, sans-serif; } .pflag .exploited { gap: 4px; }
</style><script nonce="${nonce}">${SWIPE_REPORTER}<\/script></head><body><main>${i.edition ? editionHead(i.edition) : `<h1><a href="${esc(i.url)}" target="_blank" rel="noopener" title="Open the original">${fGaps(wholeCves(esc(i.title)))}</a></h1>${storyMeta(i, byline, minutes || i.minutes)}${summaryBox(i.tldr, why)}`}${html}</main></body></html>`;
}
// What we already know about a story, from data.json: shown at once, and all that's left if the article can't be fetched.
// While loading, the body holds back a moment: most articles arrive before the panel has landed, and then just appear.
const storyCard = (i, status, loading) => `<div${loading ? ' class="late"' : ''}>${i.summary ? `<p>${esc(i.summary)}</p>` : ''}<p class="status">${status}</p>
<a class="pill" href="${esc(i.url)}" target="_blank" rel="noopener">Read it on ${esc(domain(i.url))}</a></div>`;
// Offline, the frame asks for no pictures, since each would fail: images, video, embeds and inline background images go,
// and so does what held only them (a figure whose caption was all that was left, an emptied paragraph or link). Given an
// origin, only its media go: a site that keeps its files to itself (the record's noEmbed, /api/link's X-No-Embed), whose
// pictures would fail here.
const MEDIA = 'img:not([src^="data:"]), picture, video, audio, iframe, object, embed, svg image, svg use, input[type="image"], link';
function withoutMedia(html, from) {
  const doc = new DOMParser().parseFromString(`<body>${html}`, 'text/html');  // inert: nothing in it loads
  const bare = el => !el.textContent.trim() && !el.querySelector('img, svg, hr');
  const own = el => [el, ...el.querySelectorAll('[src], [poster]')].some(e => ['src', 'poster'].some(k => (e.getAttribute(k) || '').startsWith(`${from}/`)));
  for (const el of doc.body.querySelectorAll(MEDIA)) {
    if (from && !own(el)) continue;
    let up = el.parentElement;
    el.remove();
    while (up && up !== doc.body && bare(up)) { const next = up.parentElement; up.remove(); up = next; }
  }
  for (const f of doc.body.querySelectorAll('figure')) {
    const rest = f.cloneNode(true);
    rest.querySelectorAll('figcaption').forEach(c => c.remove());
    if (bare(rest)) f.remove();
  }
  if (!from) {
    doc.body.querySelectorAll('[style*="url("]').forEach(el => el.removeAttribute('style'));
    doc.body.querySelectorAll('[background], [poster]').forEach(el => { el.removeAttribute('background'); el.removeAttribute('poster'); });
  }
  return doc.body.innerHTML;
}
// Scripts run only by nonce (the swipe reporter); without allow-same-origin the frame can't touch this page.
const FRAME_SANDBOX = 'allow-scripts allow-popups allow-popups-to-escape-sandbox';
const newNonce = () => btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(16))));  // not randomUUID: that needs HTTPS, which a dev server reached by address isn't
function showInReader(i, html, why, minutes, byline) {
  if (!fontsDone.has(font)) return void frameFontsReady(font).then(() => { if (readerFor === i.url) showInReader(i, html, why, minutes, byline); });
  if (listen && listen.url !== i.url) stopListening();  // another story; this one's article in place of its card plays on
  const frame = document.createElement('iframe');
  frame.sandbox = FRAME_SANDBOX;
  frame.title = i.title;
  frame.dataset.url = i.url;
  const built = font;
  const body = items.some(o => o.url === i.url) ? linkArticleCves(html) : html;
  frame.srcdoc = articleDoc(i, isOffline() ? withoutMedia(body) : body, newNonce(), why, minutes, byline);
  // It loads behind whatever's showing and takes over once drawn, so the pane never blinks empty between frames. A story
  // waits for its images (load); an edition shows once parsed, since its one image, at the top, already has its box.
  frame.classList.add('loading');
  const drawn = e => { if (e.source === frame.contentWindow && e.data?.tw === 'drawn') reveal(); };
  if (i.edition) addEventListener('message', drawn);
  const reveal = () => {
    removeEventListener('message', drawn);
    if (!frame.parentNode || !frame.classList.contains('loading')) return;
    // A newer story's frame came in behind it while it loaded: it isn't shown (it would sit under that story's header, take
    // its keys and its place). A newer frame of the same story (its article after its card) lets it show until then.
    if ([...frame.parentNode.querySelectorAll('iframe')].at(-1).dataset.url !== i.url) return void frame.remove();
    const typing = frame.parentNode.contains(document.activeElement) && document.activeElement !== frame;  // the keyboard is in the article going out
    while (frame.previousSibling) frame.previousSibling.remove();
    // Not left in the removed frame: Chrome gives it its own process and can send it the next key and never answer.
    if (typing) $('reader').focus({ preventScroll: true });
    frame.classList.remove('loading');
    // Its srcdoc baked in the theme, size, width and typeface from when it was built; any may have changed while it loaded.
    if (font !== built) setFrameFont();
    frame.contentWindow.postMessage({ tw: 'theme', theme: document.documentElement.dataset.theme }, '*');
    frame.contentWindow.postMessage({ tw: 'size', size: String(textSize) }, '*');
    frame.contentWindow.postMessage({ tw: 'fluid', fluid: String(fluid) }, '*');
    if (listen?.url === i.url) frame.contentWindow.postMessage({ tw: 'listen' }, '*');  // playing: mark this frame's blocks instead
    else if (reads('r')) { const at = leftOff('readAt', i.url); if (Array.isArray(at)) frame.contentWindow.postMessage({ tw: 'go', n: at[0], of: at[1] }, '*'); }  // where it was left
  };
  frame.onload = reveal;
  $('reader-body').append(frame);
}

// About 230 words a minute, the usual adult reading speed for this kind of text.
const readingMinutes = html => Math.max(1, Math.round(html.replace(/<[^>]+>/g, ' ').split(/\s+/).filter(Boolean).length / 230));
// Reader links are /read/<the headline's first words>. A clash gets a short hash of the article's URL; storyBySlug
// finds a story by either form, so a shared link outlives a clash coming or going.
const slugBase = t => t.toLowerCase().normalize('NFKD').replace(/[\u0300-\u036f'’]/g, '').replace(/[^a-z0-9]+/g, ' ')
  .trim().split(' ').slice(0, 8).join('-').slice(0, 60).replace(/-+$/, '');
const shortHash = s => { let h = 5381; for (const c of s) h = (h * 33 + c.charCodeAt(0)) >>> 0; return h.toString(36).slice(0, 5); };
let slugs = new Map();  // slug -> url
function indexSlugs() {
  const count = new Map();
  for (const i of items) count.set(slugBase(i.title), (count.get(slugBase(i.title)) || 0) + 1);
  slugs = new Map(items.map(i => {
    const base = slugBase(i.title);
    return [base && count.get(base) === 1 ? base : [base, shortHash(i.url)].filter(Boolean).join('-'), i.url];
  }));
}
const hashSlug = i => [slugBase(i.title), shortHash(i.url)].filter(Boolean).join('-');
const slugFor = url => [...slugs].find(([, u]) => u === url)?.[0] ?? (i => i && hashSlug(i))(storyOf(url));
// A link keeps working as the stories around it change: one with a hash still finds its story after the clash has left,
// and one with only the headline's words, once a later story shares them, finds the earliest, which had them alone.
const storyBySlug = slug => items.find(i => [slugBase(i.title), shortHash(i.url)].filter(Boolean).join('-') === slug)
  ?? items.filter(i => slugBase(i.title) === slug).sort((a, b) => Date.parse(a.published || a.date) - Date.parse(b.published || b.date))[0];
const readPath = url => { if (url === ABOUT) return ABOUT; const e = editions.find(x => x.url === url); return e ? `/week/${e.week}` : '/read/' + slugFor(url); };
// Articles fetched this visit, so reopening one is instant; only full articles, since a pending one may arrive later.
const articles = new Map();
// One request per article at a time: the reader and the prefetch below share it, so opening a story that's on its way
// waits for that fetch rather than starting another.
// The picture the page shows above its article (extract.mjs, the record's lead): it opens the article, after the upshot,
// in the edition image's style at its own shape. Being part of the article, it goes offline with the rest of its pictures.
const leadFigure = l => `<figure class="hero story-lead"><img src="${esc(l.src)}" alt="${esc(l.alt || '')}"${l.w && l.h ? ` width="${+l.w}" height="${+l.h}"` : ''}></figure>`;
const fetching = new Map();
function fetchArticle(url) {
  if (!fetching.has(url)) fetching.set(url, fetch('/api/read?url=' + encodeURIComponent(url)).then(r => r.json()).then(r => {  // the Worker says what may be kept
    if (r.content && r.lead?.src) r.content = leadFigure(r.lead) + r.content;
    if (r.content && r.noEmbed) r.content = withoutMedia(r.content, r.noEmbed);
    if (r.content) articles.set(url, { content: r.content, minutes: readingMinutes(r.content), byline: r.byline });
    return r;
  }).finally(() => fetching.delete(url)));
  return fetching.get(url);
}
// The top few unread stories in the list, fetched while the page is idle, one at a time, so opening one is instant. Not
// when the browser asks to save data.
const PREFETCH = 6;
// Settings › Reading's Load stories ahead turns this, and the hover's, off.
const loadsAhead = () => reads('p') && !navigator.connection?.saveData;
async function prefetchArticles() {
  if (!loadsAhead() || isOffline()) return;
  for (const i of shown.filter(isUnread).slice(0, PREFETCH)) {
    if (!articles.has(i.url)) await fetchArticle(i.url).catch(() => {});  // the reader asks again when it's opened
  }
}
let frameFor = null;  // whose article the reader's frame holds
let readerStory = null;  // the story open, which a save takes its card from even once it has left the site
function openReader(i, { fromHash = false } = {}) {
  if (!i.edition) edWanted = null;
  readerStory = i;
  const fresh = !document.body.classList.contains('reading'), fromCve = !!readerCve;  // from a CVE page: its own entry, so Back returns to it
  const fromEdition = !i.edition && editions.some(e => e.url === readerFor);  // a source opened from an edition, likewise
  leaveCve();
  prefetchCves(i);
  readerFor = i.url;
  if (!$('format-pop').hidden) closeFormat();  // the menu was for the story before
  setTitle();
  sayQuietly(`Opened ${i.title}`);  // to screen readers only: the reader's body isn't a live region, or it would read the whole story
  findAudio(i.url);
  if (!i.about) markRead(i.url);  // About is never unread
  if (!i.about && localStorage.getItem('welcome')) { localStorage.removeItem('welcome'); syncIntro(); }  // a story opened: welcomed
  if (!i.about && !controlled) keepOffline(false, [i.url]);  // kept for offline reading, though fetched before sw.js took over
  syncUnread();
  syncLater();
  const why = picks.get(i.url);
  document.body.classList.toggle('edition-open', !!i.edition);
  document.body.classList.toggle('about-open', !!i.about);
  const icon = i.edition ? { has: true, src: '/icon-192.png', art: '', mono: 'U' } : i.about ? { has: false, art: '', mono: '' } : iconFor(i.publisher);
  $('reader-icon').hidden = !icon.has;
  if (icon.has) $('reader-icon').src = icon.src;
  $('reader-icon').dataset.art = icon.art;
  $('reader-mono').hidden = icon.has || !!i.about;  // About's headline names it
  $('reader-mono').textContent = icon.mono;
  $('reader-source').textContent = i.about ? '' : source(i);
  const at = shown.findIndex(x => x.url === i.url);
  $('reader-prev').disabled = at <= 0;
  $('reader-next').disabled = at < 0 || at >= shown.length - 1;
  // Back into the story just closed: its frame is still there, scrolled where it was. Otherwise a stored article shows at
  // once, and a new one shows its card until the fetch upgrades it.
  const again = frameFor === i.url && articles.has(i.url) && $('reader-body').querySelector('iframe:not(.loading)');
  if (i.about) $('reader-body').replaceChildren(aboutPage());  // drawn on the page, as a CVE's is
  else if (!again) showInReader(i, articles.has(i.url) ? articles.get(i.url).content : storyCard(i, 'Loading the full story…', true), why,
    articles.get(i.url)?.minutes, articles.get(i.url)?.byline);
  frameFor = i.url;
  document.body.classList.add('reading');
  setInert();
  markCurrent(i.url);
  if (docked.matches) cardFor(i.url)?.scrollIntoView({ block: 'nearest' });
  // pushed: this entry sits on top of the feed, so closing goes back. Opened from a link, it doesn't, or it would leave
  // the site. Kept in the entry, so it survives back and forward.
  if ((fresh || fromCve || fromEdition) && !fromHash) history.pushState({ reader: true, pushed: true }, '', readPath(i.url) + location.search);
  else history.replaceState({ ...history.state, reader: true }, '', readPath(i.url) + location.search);
  if (fresh && !docked.matches) (lastInput === 'key' ? $('reader-close') : $('reader')).focus({ preventScroll: true });  // no ring after a tap; docked, focus stays in the list
  if (i.about || articles.has(i.url)) return;  // read once already this visit: articles don't change once stored
  let unreadable = i.gone ? 'This story has left Upshot. Its summary and upshot stay with your save.' : 'The reader view isn\u2019t available right now.';
  fetchArticle(i.url).then(r => {
    if (readerFor !== i.url) { if (frameFor === i.url) frameFor = null; return; }  // another was opened meanwhile, or this one closed: its kept frame is still the loading card, so it's drawn afresh next time
    if (r.content) {
      const { minutes } = articles.get(i.url);
      showInReader(i, r.content, why, minutes, r.byline);
    } else {
      if (i.gone) throw new Error(r.reason);  // its own message, whatever the reason
      if (['shell', 'short', 'not_html'].includes(r.reason)) unreadable = 'This page needs the original site to display.';
      if (r.reason === 'challenge') unreadable = 'This publisher doesn\u2019t allow a reader view.';
      if (r.reason === 'timeout') unreadable = 'This publisher took too long to respond.';
      if (r.reason === 'pending') unreadable = 'The reader view isn\u2019t ready yet.';
      throw new Error(r.reason);
    }
  }).catch(() => {
    if (readerFor !== i.url) return;
    showInReader(i, storyCard(i, unreadable), why);
  });
}
// A link in an article opens over the reader as an article of its own. The Worker fetches the page if the link is in the
// stored article (worker.js, link), and Readability, loaded the first time, extracts it here, since parsing costs more CPU
// than the Worker gets. What it can't show (not an article, a blocked or failed fetch) leaves a card with a way to the site.
let readability = null;
const loadReadability = () => readability ||= new Promise((done, fail) => document.head.append(Object.assign(document.createElement('script'),
  { src: '/readability.js?v=34dcab3d08', onload: done, onerror: () => { readability = null; fail(); } })));
let linkFor = null;  // the link the dialog is showing, so a fetch that lands after it closed or moved on is dropped
async function openLink(href, text) {
  const page = { url: href, title: text || domain(href), extracted: true };
  const show = (i, html, minutes, byline) => {
    const frame = document.createElement('iframe');
    frame.sandbox = FRAME_SANDBOX;
    frame.title = i.title;
    frame.srcdoc = articleDoc(i, html, newNonce(), null, minutes, byline);
    $('link-body').replaceChildren(frame);
  };
  const from = readerFor;
  linkFor = href;
  $('link-title').textContent = domain(href);
  show(page, storyCard(page, 'Loading the page…', true));
  $('link').show();  // not showModal(): see .link in index.html
  $('link').focus();  // not its close button, which would show a ring after a click
  try {
    const [res] = await Promise.all([fetch(`/api/link?from=${encodeURIComponent(from)}&url=${encodeURIComponent(href)}`), loadReadability()]);
    if (!res.ok) throw new Error(res.status);
    const doc = new DOMParser().parseFromString(await res.text(), 'text/html');  // inert: nothing in it loads or runs
    const at = res.headers.get('X-Url') || href;
    // Its links, images and video stills made absolute, against the page: a parsed document resolves them against this
    // site, <base> or not. srcset goes, as in the build's clean(), rather than be resolved too.
    for (const el of doc.querySelectorAll('[href], [src], [poster]')) for (const k of ['href', 'src', 'poster']) { const v = el.getAttribute(k); if (v != null) try { el.setAttribute(k, new URL(v, at).href); } catch {} }
    doc.querySelectorAll('[srcset]').forEach(el => el.removeAttribute('srcset'));
    const art = new Readability(doc).parse();
    if (!art || art.textContent.trim().length < 500) throw new Error('not an article');  // extract.mjs's MIN_TEXT
    if (linkFor !== href) return;
    const when = Date.parse(art.publishedTime);
    const blocked = res.headers.get('X-No-Embed'), content = blocked ? withoutMedia(art.content, blocked) : art.content;
    show({ ...page, url: at, title: art.title || page.title, date: when ? new Date(when).toLocaleDateString('en-CA') : '' },
      content, readingMinutes(content), art.byline);
  } catch {
    if (linkFor === href) show(page, storyCard(page, 'This page can\u2019t be shown here.'));
  }
}
$('link').addEventListener('close', () => { linkFor = null; $('link-body').replaceChildren(); });
// The dialog is its own backdrop: a press and release both on it, outside the panel, close it.
let linkPressed = false;
$('link').addEventListener('pointerdown', e => { linkPressed = e.target === $('link'); });
$('link').addEventListener('click', e => { if (linkPressed && e.target === $('link')) $('link').close(); });
// Esc pressed inside the page's frame, which the dialog never sees. On its release, not its press: closing removes the frame,
// and a release still on its way to a removed frame is never answered (in Chrome, where the frame has its own process).
addEventListener('message', e => {
  if (e.source === $('link-body').querySelector('iframe')?.contentWindow && e.data?.tw === 'keyup' && e.data.key === 'escape') $('link').close();
});
// The reader's display options: the theme (above), the typeface, the text size, and full screen and fluid width, each kept
// on this device.
// Text sizes: small, medium (the default), large, larger.
const SIZES = ['small', 'medium', 'large', 'larger'];
let textSize = Math.min(3, Math.max(0, +(localStorage.getItem('textSize') ?? 1) || 0));
let fluid = localStorage.getItem('fluid') === '1' ? 1 : 0;
// A CVE page is drawn on the page, not in a frame: it takes the text size and fluid width from the pane's attributes.
// The typeface too, for its heading and description (the page declares each face's regular cut for the menu's names).
const syncPaneDisplay = () => {
  const b = $('reader-body'), t = TYPEFACES[font] || TYPEFACES.domaine;
  b.dataset.size = String(textSize); b.dataset.fluid = String(fluid);
  b.style.setProperty('--cve-face', t.text); b.style.setProperty('--cve-face-head', t.head || t.text);
};
syncPaneDisplay();
const toFrame = msg => $('reader-body').querySelector('iframe[srcdoc]')?.contentWindow.postMessage(msg, '*');
// A CVE page pages as an article does; the story's frame left beneath it isn't what's showing.
const pageCve = up => { const pg = $('reader-body').querySelector('.cve-page'); pg?.scrollBy({ top: (up ? -1 : 1) * (pg.clientHeight - 40), behavior: 'smooth' }); };
// The typeface: the open article changes in place once its fonts are in (they're fetched on first use, frameFontsReady).
const markFont = () => $('format-pop').querySelectorAll('[data-font]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.font === font)));
// With no article showing, nothing is fetched: the next story fetches its typeface as it opens.
const setFrameFont = () => {
  const k = font;
  if ($('reader-body').querySelector('iframe[srcdoc]')) frameFontsReady(k).then(() => { if (font === k) toFrame({ tw: 'font', font: k, css: facesCss(k) }); });
};
function setFont(k, fromSync = false) {
  font = k;
  localStorage.setItem('font', k);
  markFont();
  drawSettings();
  setFrameFont();
  syncPaneDisplay();
  if (fromSync) return;
  $('status').textContent = `Typeface ${$('format-pop').querySelector(`[data-font="${k}"]`).textContent}`;
  notePref('font');
}
markFont();
const markSize = () => $('format-pop').querySelectorAll('[data-size]').forEach(b => b.setAttribute('aria-pressed', String(+b.dataset.size === textSize)));
markSize();
$('format-fluid').setAttribute('aria-checked', String(!!fluid));
const closeFormat = () => { $('format-pop').hidden = true; $('reader-format').setAttribute('aria-expanded', 'false'); };
$('reader-format').onclick = e => {
  e.stopPropagation();
  const open = $('format-pop').hidden;
  closeMenus();  // one menu at a time: these clicks don't reach the page-wide close
  $('format-pop').hidden = !open;
  $('reader-format').setAttribute('aria-expanded', String(open));
  if (open) $('format-pop').querySelector('[aria-pressed="true"]').focus({ preventScroll: true });  // the typeface, at the top
};
$('format-pop').onclick = e => {
  e.stopPropagation();  // it stays open, to see each change
  const b = e.target.closest('button');
  if (b?.dataset.font) setFont(b.dataset.font);
  else if (b?.dataset.size) setTextSize(+b.dataset.size);
  else if (b?.id === 'format-full') setFull(!document.body.classList.contains('full'));
  else if (b?.id === 'format-fluid') setFluid(!fluid);
};
// Text size and fluid width, from Display options or Settings; kept on this device, as they suit a screen.
function setTextSize(n) {
  textSize = n;
  localStorage.setItem('textSize', textSize);
  markSize();
  $('status').textContent = `Text size ${SIZES[textSize]}`;
  toFrame({ tw: 'size', size: String(textSize) });
  syncPaneDisplay();
  drawSettings();
}
function setFluid(on) {
  fluid = on ? 1 : 0;
  localStorage.setItem('fluid', String(fluid));
  $('format-fluid').setAttribute('aria-checked', String(!!fluid));
  toFrame({ tw: 'fluid', fluid: String(fluid) });
  syncPaneDisplay();
  drawSettings();
}
let lastInput = 'pointer';
addEventListener('pointerdown', () => { lastInput = 'pointer'; }, true);
addEventListener('keydown', () => { lastInput = 'key'; }, true);
$('reader-prev').onclick = () => step(-1);
$('reader-next').onclick = () => step(1);
// A CVE's page in the reader pane (cves.py writes /cves/<ID>.json): rendered here, not in a frame, since all of it is the
// build's own data, escaped; that lets its buttons act. Times in the site's time zone.
let readerCve = null, cveFrom = null;  // the CVE showing, and the story it was opened from (its frame stays beneath)
const cvePages = new Map();  // id -> the fetch of its page
const cveRead = new Map();  // id -> its page, once in (null: none)
const cvePage = id => {
  if (!cvePages.has(id)) cvePages.set(id, fetch(`/cves/${id}.json`, { cache: 'no-cache' }).then(r => (r.ok ? r.json() : null)).catch(() => null).then(p => {
    cveRead.set(id, p);
    if (p === null && isOffline()) cvePages.delete(id);  // not there offline: asked again once back
    return p;
  }));
  return cvePages.get(id);
};
// A link that leaves Upshot says so; a story on the site (its publisher's icon, "Read in Upshot") opens in the reader.
const EXT_MARK = '<svg class="ext" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 17 17 7M9 7h8v8"/></svg><span class="sr-only"> (opens in a new tab)</span>';
// The page's fonts in the reader's typeface, for its heading and description: loaded before it's drawn, so nothing swaps in.
const cveFonts = () => {
  const t = TYPEFACES[font] || TYPEFACES.domaine;
  return Promise.all([document.fonts.load(`600 34px ${t.head || t.text}`), document.fonts.load(`17px ${t.text}`), document.fonts.load('600 15px Sohne')]).catch(() => {});
};
// A story's CVE pages, fetched as it opens: a click on one then draws at once.
const prefetchCves = i => { const ids = (i.cves || []).filter(id => cveInfo[id]); if (ids.length) { ids.forEach(cvePage); cveFonts(); } };
const CVE_GROUPS = { exploitation: 'Exploitation', advisories: 'Advisories and fixes', scores: 'Scores', coverage: 'Coverage', record: 'CVE record' };
let cveLit = new Set(stored('cveHighlight', null) || ['exploitation', 'advisories', 'scores']);
const cveDay = at => new Date(at.length === 10 ? `${at}T12:00:00Z` : at).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: at.length === 10 ? 'UTC' : tz });
const cveShort = day => cveDay(day).replace(new RegExp(`, ${isoDay().slice(0, 4)}$`), '');  // this year's dates without the year
const cveWhen = e => (e.notime || e.at.length === 10 ? cveDay(e.at.slice(0, 10))
  : `${cveDay(e.at)} at ${new Date(e.at).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', timeZoneName: 'short', timeZone: tz })}`);
const cveSort = e => (e.notime || e.at.length === 10 ? `${e.at.slice(0, 10)}T23:59:00Z` : new Date(e.at).toISOString());
function cveGauge(score) {
  // A tapered needle from a ringed hub; the arc's track shows faintly, so what's left of the scale reads as part of it.
  const a = Math.PI * (1 - score / 10), ux = Math.cos(a), uy = -Math.sin(a), px = -uy, py = ux;
  const pts = [[100 + 5.5 * px, 100 + 5.5 * py], [100 + 68 * ux, 100 + 68 * uy], [100 - 5.5 * px, 100 - 5.5 * py]].map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(' ');
  return `<svg class="gauge" viewBox="0 0 200 126" aria-hidden="true"><defs><linearGradient id="cve-grad" x1="0" x2="1"><stop offset="0" stop-color="#f1c21b"/><stop offset=".55" stop-color="#e98a13"/><stop offset="1" stop-color="#d9485a"/></linearGradient></defs>
<path d="M18 100 A82 82 0 0 1 182 100" fill="none" stroke="var(--border-strong)" stroke-opacity=".55" stroke-width="16" stroke-linecap="round"/>
<path d="M18 100 A82 82 0 0 1 182 100" fill="none" stroke="url(#cve-grad)" stroke-width="16" stroke-linecap="round" pathLength="100" stroke-dasharray="${score * 10} 100"/>
<polygon points="${pts}" fill="var(--text)" stroke="var(--text)" stroke-width="2.5" stroke-linejoin="round"/><circle cx="100" cy="100" r="9.5" fill="var(--text)"/><circle cx="100" cy="100" r="3.5" fill="var(--bg)"/>
<text x="18" y="123" text-anchor="middle" class="tick">0</text><text x="182" y="123" text-anchor="middle" class="tick">10</text></svg>`;
}
const SEP = ' <span class="sep" aria-hidden="true">\u00b7</span> ';  // spaced, so copied text and screen readers keep words apart
// Icons for an affected system's kind: an application, an operating system or firmware, a device.
const SYS_ICONS = { a: '<svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="14" rx="2"/><path d="M8 21h8M12 18v3"/></svg>',
  o: '<svg viewBox="0 0 24 24"><rect x="4" y="4" width="16" height="16" rx="2"/><path d="M9 9h6v6H9z"/></svg>',
  h: '<svg viewBox="0 0 24 24"><rect x="2" y="7" width="20" height="10" rx="2"/><path d="M6 12h.01M10 12h.01"/></svg>' };
const SYS_KINDS = [['a', 'Applications'], ['o', 'Operating systems and firmware'], ['h', 'Devices']];
const GLOBE = '<span class="globe" aria-hidden="true"></span>';
// A section that shows its first entry and opens to all of them: Affected systems and Proof of exploitation.
// The row's link and the "+N more" button sit side by side: a link inside a toggle would be one control inside another.
let cveCards = 0;
const openable = (title, head, more, card) => { const id = `cve-card-${++cveCards}`; return `<section class="cve-sec"><h2 class="sec">${title}</h2><div class="cve-line">${head}${more
  ? `<button type="button" class="more-btn" aria-expanded="false" aria-controls="${id}">${more}</button></div><div class="cve-card" id="${id}" hidden>${card}</div>` : '</div>'}</section>`; };
function affectedHtml(id, p) {
  const sys = p?.systems || [];
  if (!sys.length) return '';
  const cna = (p.cna || '').toLowerCase().split(/\s+/)[0];  // "PHP Group" leads with php's products
  const yours = s => sysInStack(s.name || `${s.vendor} / ${s.product}`.replace(/_/g, ' '));
  const order = [...sys].sort((a, b) => (yours(b) - yours(a)) || (!(cna && a.vendor.startsWith(cna)) - !(cna && b.vendor.startsWith(cna))) || (b.fixed.length + b.versions) - (a.fixed.length + a.versions));
  const note = s => (s.fixed.length ? `fixed in ${s.fixed.slice(0, 3).join(', ')}${s.fixed.length > 3 ? ` +${s.fixed.length - 3}` : ''}` : s.versions > 1 ? `${s.versions} versions` : '');
  const label = s => s.name || `${s.vendor} / ${s.product}`.replace(/_/g, ' ');  // as the build names it (cves.py system_name)
  const name = s => { const [v, ...pr] = label(s).split(' / '); return `<b>${esc(v)}</b> / ${esc(pr.join(' / '))}`; };
  const mine = s => { if (sysInStack(label(s))) return '<span class="mine">In Exposure</span>';
    const product = label(s).split(' / ').slice(1).join(' / ') || label(s);
    return `<button type="button" class="watch" data-watch="${esc(product)}" aria-label="Add ${esc(product)} to Exposure" title="Add ${esc(product)} to Exposure">${STACK_ICON}Add</button>`; };
  const row = s => `<li><span class="ico">${SYS_ICONS[s.part] || SYS_ICONS.a}</span><span class="nm">${name(s)}</span>${note(s) ? `<span class="vr">${esc(note(s))}</span>` : ''}${mine(s)}</li>`;  // Add (or In Exposure) last, so they line up
  const f = order[0];
  const head = `<span class="cve-row sys-row"><span class="ico">${SYS_ICONS[f.part] || SYS_ICONS.a}</span><span class="url">${name(f)}</span>${note(f) ? `<span class="vr">${esc(note(f))}</span>` : ''}${mine(f)}</span>`;
  const card = SYS_KINDS.filter(([k]) => order.some(s => s.part === k)).map(([k, n]) => `<div class="grp"><h3>${n}</h3><ul>${order.filter(s => s.part === k).map(row).join('')}</ul></div>`).join('');
  return openable('Affected systems', head, order.length > 1 ? `+${order.length - 1} more` : '', card);
}
// Evidence that it's exploited, most authoritative first: CISA's catalog and the site's stories that say so, then exploit code.
function proofHtml(id, p, stories) {
  const wild = [...(p?.kev ? [{ url: `https://www.cisa.gov/known-exploited-vulnerabilities-catalog?field_cve=${id}`, src: 'CISA', t: 'Known Exploited Vulnerabilities catalog' }] : []),
    ...stories.filter(o => o.exploited?.kind === 'flaw').reverse().map(o => ({ url: o.url, src: o.publisher, t: o.title, quote: o.exploited.quote, story: true }))];
  const msf = (p?.timeline || []).find(e => e.t === 'Metasploit module');
  const pocs = p?.pocs || { count: 0, top: [] };
  const code = [...(msf ? [{ url: msf.link, src: 'Metasploit', t: 'Exploit module' }] : []),
    ...pocs.top.map(([n, u, st]) => ({ url: u, src: 'GitHub', t: `${n}${st ? `  ★ ${st}` : ''}` }))];
  const rows = [...wild, ...code];
  if (!rows.length) return '';
  const link = (r, inner) => `<a href="${esc(r.url)}"${r.story ? ' data-story' : ' target="_blank" rel="noopener"'}>${inner}${r.story ? '' : EXT_MARK}</a>`;
  const row = r => `<li>${link(r, `<span class="src">${esc(r.src)}</span><span class="ttl">${esc(r.t)}</span>`)}</li>`;
  const rest = pocs.count - pocs.top.length;
  const group = (n, list, tail = '') => (list.length ? `<div class="grp"><h3>${n}</h3><ul>${list.map(row).join('')}${tail}</ul></div>` : '');
  const tail = rest > 0 ? `<li class="tail"><a href="https://github.com/search?q=${id}&type=repositories" target="_blank" rel="noopener">+${rest} more on GitHub${EXT_MARK}</a></li>` : '';
  // A story leads with what it reports ("Attackers are exploiting…"), not its address: the timeline already links it.
  const head = rows[0].story ? `<a class="cve-row" href="${esc(rows[0].url)}" data-story>${GLOBE}<span class="url quote"><b>${esc(rows[0].src)}:</b> ${esc(rows[0].quote ? `\u201c${rows[0].quote}\u201d` : rows[0].t)}</span></a>`
    : `<a class="cve-row" href="${esc(rows[0].url)}" target="_blank" rel="noopener">${GLOBE}<span class="url"><b>${esc(rows[0].src)}:</b> ${esc(rows[0].t)}</span>${EXT_MARK}</a>`;
  const more = rows.length > 1 ? `+${rows.length - 1} more` : rest > 0 ? `+${rest} on GitHub` : '';
  return openable('Proof of exploitation', head, more, group('Exploited in the wild', wild) + group('Exploit code', code, tail));
}
const isTracked = id => isSaved(nvdUrl(id));
const trackedIds = () => Object.keys(later).filter(u => later[u][0] === 1 && NVD_CVE.test(u)).map(u => NVD_CVE.exec(u)[1])
  .sort((a, b) => (cveInfo[b]?.latest || '').localeCompare(cveInfo[a]?.latest || ''));
// A tracked CVE is unread when its latest event (a record change, a score, a story) is newer than the tracking and than the
// last time its page was opened: opening it marks `<NVD address>#<latest>` read, which syncs like a story's mark.
const seenKey = id => `${nvdUrl(id)}#${cveInfo[id]?.latest || ''}`;
const cveUnread = id => isTracked(id) && !!cveInfo[id]?.latest && Date.parse(cveInfo[id].latest) > later[nvdUrl(id)][1] && !readSet.has(seenKey(id));
const tracksStory = i => i.cves?.some(isTracked);
function cveHtml(id, p) {
  const c = cveInfo[id] || {}, stories = storiesOn(id);
  const cvss = p?.cvss || c.cvss, epss = p?.epss || c.epss, kev = p?.kev || c.kev, ssvc = p?.ssvc || {};
  const exploitation = ssvc.exploitation || c.exploitation;
  // A story about only this CVE speaks for it over a roundup, whose label may be another flaw's, and over NVD's "Patch" tag,
  // which can sit on an advisory with no patch. A fixed version in NVD's record still counts: it's this CVE's, and may be newer.
  const own = stories.filter(o => o.cves.length === 1 && o.exploited?.fix);
  const fixes = (own.length ? own : stories).map(o => o.exploited?.fix);
  const patched = own.length ? p?.systems?.some(s => s.fixed.length) : p?.patched;
  const fix = fixes.includes('patch') || patched ? 'Patch available' : fixes.includes('mitigation') ? 'Mitigation only' : fixes.includes('none') ? 'No patch yet' : '';
  const exploited = !!kev || exploitation === 'active' || stories.some(o => o.exploited?.kind === 'flaw');
  const n = stories.length;
  const labels = [exploited && '<span class="lab x">Exploited</span>', kev?.ransomware && '<span class="lab x">Ransomware</span>',
    !exploited && exploitation === 'poc' && '<span class="lab w">Proof of concept</span>', c.trending && '<span class="lab w">Trending</span>',
    (c.sys || []).some(sysInStack) && '<span class="lab a">In Exposure</span>',
    n > 1 && `<a class="lab m" href="#" data-cve-search="${id}" title="Show these stories">${n} ${plural(n, 'story', 'stories')} on Upshot</a>`].filter(Boolean);  // one: the story is in the timeline
  const sev = cvss?.severity || '', sevClass = { Critical: 'crit', High: 'high', Medium: 'med' }[sev] || 'low';
  const day = s => s && cveDay(s.length > 10 ? s : s.slice(0, 10));
  const cap = w => w[0].toUpperCase() + w.slice(1);
  const facts = [['CISA KEV', esc(kev ? `Listed ${cveShort(kev.added)}${kev.due ? ` · fix by ${cveShort(kev.due)}` : ''}` : 'Not listed'), kev ? 'x' : ''],
    // CISA's rating first; before it has one (or while it says none), a story reporting attacks says so.
    ['Exploitation', exploitation === 'active' || kev ? 'In the wild' : exploited ? 'Reported in the wild' : { poc: 'Proof of concept', none: 'None known' }[exploitation] || 'None reported', exploited ? 'x' : ''],
    ...(ssvc.automatable ? [['Automatable', cap(ssvc.automatable), '']] : []),
    ['Fix', fix || 'Not reported', fix === 'No patch yet' ? 'x' : fix ? 'a' : ''],
    ...(p?.cwe?.startsWith('CWE-') ? [['Weakness', `<a href="https://cwe.mitre.org/data/definitions/${p.cwe.slice(4)}.html" target="_blank" rel="noopener" title="${esc(p.cwe)}">${esc(p.cwe_name || p.cwe)}${EXT_MARK}</a>`, '']] : [])];
  const events = [...(p?.timeline || []), ...stories.map(o => ({ at: o.published || o.date, notime: !o.published, g: 'coverage', t: o.title, story: o.url, publisher: o.publisher,
    d: [o.publisher, FIX_WORDS[o.exploited?.fix]].filter(Boolean).join(' · ') }))].sort((a, b) => cveSort(a).localeCompare(cveSort(b)));
  const ev = e => {
    const icon = e.story ? iconFor(e.publisher) : null;
    const title = e.story ? `<a href="${esc(e.story)}" data-story>${icon.has ? `<img class="ev-icon" src="${icon.src}" alt="" width="16" height="16">` : ''}${esc(e.t)}</a>`
      : e.link && stories.some(o => o.url === e.link) ? `<a href="${esc(e.link)}" data-story>${esc(e.t)}</a>`  // a report by a story still on the site
      : e.link ? `<a href="${esc(e.link)}" target="_blank" rel="noopener">${esc(e.t)}${EXT_MARK}</a>` : esc(e.t);
    return `<li class="ev${cveLit.has(e.g) ? ' lit' : ''}" data-g="${e.g}"><span class="ev-kind">${e.story ? 'Read in Upshot' : CVE_GROUPS[e.g]}</span><p class="ev-t">${title}</p>${e.d ? `<p class="ev-d">${esc(e.d)}</p>` : ''}<time>${cveWhen(e)}</time></li>`;
  };
  const desc = (p?.description || '').split(/\n\n+/).filter(Boolean).slice(0, 3);
  const name = kev?.name || p?.title || p?.cwe_name || c.name || '';
  const brief = Object.entries({ Summary: p?.brief?.summary, Impact: p?.brief?.impact, Exploitation: p?.brief?.exploitation, Patch: p?.brief?.patch, Mitigation: p?.brief?.mitigation }).filter(([, t]) => t);
  const tracked = isTracked(id);
  return `<article class="cve-page" aria-labelledby="cve-h">
<div class="cve-head"><div class="cve-id">
<p class="labels">${labels.map((l, k) => `<span class="lg">${k ? SEP : ''}${l}</span>`).join('')}</p>
<h1 id="cve-h" class="nw">${id}</h1>
${name ? `<p class="cve-name">${esc(name)}</p>` : ''}
${p?.published ? `<p class="cve-dates">Published ${day(p.published)}${p.modified ? `${SEP}Updated ${day(p.modified)}` : ''}</p>` : ''}
<div class="cve-actions"><button type="button" class="cve-track" data-cve="${id}" aria-pressed="${tracked}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 4 6v6c0 4.5 3.4 8.3 8 9 4.6-.7 8-4.5 8-9V6z"/></svg><span>${tracked ? 'Tracking' : 'Track CVE'}</span></button>
<a class="cve-btn" href="${nvdUrl(id)}" target="_blank" rel="noopener">NVD<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 17 17 7M9 7h8v8"/></svg></a>
<button type="button" class="cve-btn icon cve-copy" data-cve="${id}" title="Copy CVE ID" aria-label="Copy CVE ID"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/></svg></button></div>
</div>
${cvss ? `<div class="cve-score">${cveGauge(cvss.score)}<p class="cvss"><b>${Number(cvss.score).toFixed(1)}</b> <span class="sev ${sevClass}">${esc(sev)}</span></p>
<p class="sub">${cvss.version ? `CVSS ${esc(cvss.version)}` : 'CVSS'}${epss ? `${SEP}<span title="EPSS: the chance of exploitation in the next 30 days, higher than ${(epss.percentile * 100).toFixed(1)}% of CVEs">EPSS ${pct(epss.score)}</span>` : ''}</p></div>` : ''}
</div>
<dl class="cve-facts${facts.length === 4 ? ' four' : ''}">${facts.map(([k, v, cl]) => `<div><dt>${k}</dt><dd${cl ? ` class="${cl}"` : ''}>${v}</dd></div>`).join('')}</dl>
${brief.length ? `<section class="cve-brief">${brief.map(([h, t]) => `<h2>${h}</h2><p>${esc(t)}</p>`).join('')}</section>` : ''}
${desc.length ? `<section class="cve-nvd"><h2>NVD description</h2><div class="cve-desc clamp">${desc.map(d => `<p>${esc(d)}</p>`).join('')}</div><button type="button" class="show-more" hidden>Show more</button>${cvss?.vector ? `<p class="vector">${esc(cvss.vector)}</p>` : ''}</section>`
  : `<p class="cve-wait">${/* checked: looked up, and NVD had nothing */ p?.checked ? (p.published ? 'NVD hasn’t published its details yet.' : 'The CVE record isn’t published yet; the details arrive with it.') : cveInfo[id] ? 'Its details arrive with the next builds.' : 'No story on Upshot names this CVE, so it has no details here; NVD has what\u2019s known.'}</p>`}
${affectedHtml(id, p)}${proofHtml(id, p, stories)}
<section class="cve-timeline" aria-labelledby="cve-tl"><div class="tl-head"><h2 id="cve-tl">Timeline</h2><span class="rule"></span>
<details class="hl"><summary>Highlight events</summary><div class="hl-menu">${Object.entries(CVE_GROUPS).map(([g, gn]) => `<label><input type="checkbox" data-g="${g}"${cveLit.has(g) ? ' checked' : ''}><span class="dot" data-g="${g}"></span>${gn}</label>`).join('')}</div></details></div>
<ol>${events.map(ev).join('')}</ol></section>
</article>`;
}
// Leaves a CVE page for a story (openReader) or the list (closeReader).
// On a phone, a CVE page opened from a story slides on over it and off again, as the reader does over the list.
const slideMs = () => parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--slide')) * 1000 || 300;
const SLIDE_EASE = 'cubic-bezier(.25, .6, .25, 1)';  // --ease
function leaveCve() {
  if (!readerCve) return;
  const page = $('reader-body').querySelector('.cve-page'), slide = cveFrom && !docked.matches && page && page.style.transform !== 'translateX(100%)';
  readerCve = null; cveFrom = null;
  document.body.classList.remove('cve-open');
  setTitle();
  if (!slide) return void page?.remove();  // docked, or a swipe already took it off
  page.classList.add('sliding');
  page.animate([{ transform: getComputedStyle(page).transform }, { transform: 'translateX(100%)' }], { duration: slideMs(), easing: SLIDE_EASE, fill: 'forwards' })
    .finished.then(() => page.remove(), () => page.remove());
}
async function openCve(id, { fromHash = false } = {}) {
  edWanted = null;
  const fresh = !document.body.classList.contains('reading'), fromStory = !!readerFor;
  if (listen) stopListening();
  // From a story, its frame stays under the page, so going back (a swipe slides the page off it) finds it as it was.
  cveFrom = fromStory ? readerFor : readerCve && cveFrom;
  if (!cveFrom) frameFor = null;
  readerFor = null; readerCve = id;
  setTitle();
  sayQuietly(`Opened ${id}`);
  document.body.classList.add('reading', 'cve-open');
  $('reader-icon').hidden = true; $('reader-mono').hidden = true;
  $('reader-source').textContent = 'Vulnerability';
  $('reader-prev').disabled = true; $('reader-next').disabled = true;
  let shown = false;
  const draw = p => {
    if (readerCve !== id) return;
    $('reader-body').querySelector('.cve-page')?.remove();
    $('reader-body').insertAdjacentHTML('beforeend', cveHtml(id, p));
    const clamp = $('reader-body').querySelector('.cve-desc.clamp');
    if (clamp && clamp.scrollHeight > clamp.clientHeight + 2) clamp.nextElementSibling.hidden = false;
    if (shown || !cveFrom || docked.matches) return void (shown = true);
    shown = true;  // the first draw slides on over the story; a later one (the details after the summary) just replaces it
    const page = $('reader-body').querySelector('.cve-page');
    page.classList.add('sliding');
    page.animate([{ transform: 'translateX(100%)' }, { transform: 'none' }], { duration: slideMs(), easing: SLIDE_EASE })
      .finished.then(() => page.classList.remove('sliding'), () => {});
  };
  setInert();
  markCurrent(null);
  if ((fresh || fromStory) && !fromHash) history.pushState({ reader: true, pushed: true }, '', `/cve/${id}${location.search}`);
  else history.replaceState({ ...history.state, reader: true }, '', `/cve/${id}${location.search}`);
  if (fresh && !docked.matches) (lastInput === 'key' ? $('reader-close') : $('reader')).focus({ preventScroll: true });
  else if ($('reader-body').contains(document.activeElement)) $('reader').focus({ preventScroll: true });  // out of the story's frame (a CVE link in it), whose keys would page the article beneath
  // Drawn once, with its data and fonts in (prefetched as its story opened, so usually at once); a slow fetch shows the
  // summary meanwhile.
  const ready = Promise.all([cvePage(id), cveFonts()]).then(([p]) => p);
  const first = await Promise.race([ready, new Promise(r => setTimeout(() => r(undefined), 350))]);
  if (first === undefined) draw(null);
  const p = first === undefined ? await ready : first;
  draw(p);
  if (readerCve === id && isTracked(id)) { markRead(seenKey(id)); renderFilters(); }
}
function setSaved(url, on) {
  loadSync();  // another tab's saves first: see loadSync
  if (on && laterFull()) return false;
  if (on || syncOn) later[url] = [on, Date.now()]; else delete later[url];
  if (syncOn) { laterPending.add(url); queuePush(); }
  if (!saveLater()) { loadSync(); return false; }  // storage full: put said so
  return true;
}
function toggleTrack(id) {
  const on = isTracked(id) ? 0 : 1;
  if (!setSaved(nvdUrl(id), on)) return;  // full: setSaved said so
  if (on) markRead(seenKey(id));  // nothing new yet: unread starts with the next event
  const b = $('reader-body').querySelector('.cve-track');
  if (b) { b.setAttribute('aria-pressed', String(!!on)); b.querySelector('span').textContent = on ? 'Tracking' : 'Track CVE'; }
  renderFilters();
  refreshRead();
  if (filter === 'tracked') renderItems(true);
  $('status').textContent = on ? `Tracking ${id}` : `Stopped tracking ${id}`;
}
$('reader-body').addEventListener('click', e => {
  const track = e.target.closest('.cve-track'), copy = e.target.closest('.cve-copy'), story = e.target.closest('.cve-page a[data-story]');
  const more = e.target.closest('.cve-nvd .show-more'), find = e.target.closest('[data-cve-search]'), open = e.target.closest('.cve-sec .more-btn');
  if (open) {  // opened, the card lists the preview row's item too, so the row steps aside and the button closes it again
    const card = $(open.getAttribute('aria-controls')), on = card.hidden, row = open.closest('.cve-line').querySelector('.cve-row');
    open.dataset.more ??= open.textContent;
    card.hidden = !on; open.setAttribute('aria-expanded', String(on)); open.textContent = on ? 'Show less' : open.dataset.more;
    if (row) row.hidden = on;
  }
  if (more) { const open = more.previousElementSibling.classList.toggle('open'); more.textContent = open ? 'Show less' : 'Show more'; }
  if (find) { e.preventDefault(); openPalette(); $('palette-q').value = find.dataset.cveSearch; renderPalette(); }  // the site's stories on it
  if (track) toggleTrack(track.dataset.cve);
  if (copy) navigator.clipboard.writeText(copy.dataset.cve).then(() => { sayQuietly(`Copied ${copy.dataset.cve}`); showCopied(copy, '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>'); }, () => {});
  if (story && !(e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey)) {
    const i = items.find(x => x.url === story.getAttribute('href'));
    if (i) { e.preventDefault(); openReader(i); }
  }
});
$('reader-body').addEventListener('change', e => {
  const box = e.target.closest('.hl input');
  if (!box) return;
  box.checked ? cveLit.add(box.dataset.g) : cveLit.delete(box.dataset.g);
  localStorage.setItem('cveHighlight', JSON.stringify([...cveLit]));
  $('reader-body').querySelectorAll(`.ev[data-g="${box.dataset.g}"]`).forEach(li => li.classList.toggle('lit', box.checked));
});
// The Tracked list: a row per tracked CVE, newest event first, bold while it has one unseen.
// A list with nothing in it yet says what it's for and offers somewhere to start: for Tracked, the exploited CVEs with the
// latest news, to track in place; a link to a list (data-go) works as the sidebar's button does.
const goRow = (f, note) => `<button type="button" class="go-row" data-go="${f}">${esc(label(f))}<span>${esc(note)} ›</span></button>`;
// Tracked is CVEs throughout: the reader's, then every exploited CVE on the site to track. Each row says what happened last
// to it, a timeline event or a story, in the timeline's colors, so what changed is read off the list.
function lastEvent(id) {
  // The build's newest timeline event (cves.py last_event), or, from a data.json before it, the event read off the page.
  const c = cveInfo[id] || {}, page = (cveRead.get(id)?.timeline || []).map(e => [e.g, e.t, e.at]);
  const evs = (c.last ? [c.last] : page).map(([g, t, at]) => ({ g, t, at: at.length > 10 ? at : `${at}T12:00:00Z` }));
  for (const o of storiesOn(id)) evs.push({ g: 'coverage', t: `${o.publisher}: ${o.title}`, at: o.published || o.added || `${o.date}T12:00:00Z` });
  return evs.sort((a, b) => Date.parse(b.at) - Date.parse(a.at))[0] || null;
}
const sinceText = at => age({ date: at.length === 10 ? at : isoDay(new Date(at)), published: at });
function trackedRow(id) {
  const c = cveInfo[id] || {}, facts = [c.cvss && `CVSS ${Number(c.cvss.score).toFixed(1)} ${c.cvss.severity}`, c.epss && `EPSS ${pct(c.epss.score)}`, c.kev && 'On CISA’s KEV list'].filter(Boolean);
  const last = lastEvent(id), mine = (c.sys || []).some(sysInStack);
  const row = `<a class="card cve-row${cveUnread(id) ? '' : ' read'}" href="/cve/${id}" data-cve="${id}"${id === readerCve ? ' aria-current="true"' : ''}>
      <span class="src-icon cve-mark" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M12 3 4 6v6c0 4.5 3.4 8.3 8 9 4.6-.7 8-4.5 8-9V6z"/></svg></span>
      <div class="card-body"><div class="card-title">${id}${mine ? '<span class="cve-mine">In Exposure</span>' : ''}</div>
        <div class="card-meta"><span class="card-src${c.name ? '' : ' unnamed'}">${esc(c.name || (cveInfo[id] ? 'Details not published yet' : 'No longer on Upshot'))}</span>${(c.kev || c.exploitation === 'active' || storiesOn(id).some(o => o.exploited?.kind === 'flaw')) ? '<span class="exploited"><span class="x-word">Exploited</span></span>' : ''}</div>
        ${facts.length ? `<div class="card-sum">${facts.map((f, k) => (k ? `<span class="nw">\u00b7 ${esc(f)}</span>` : esc(f))).join(' ')}</div>` : ''}
        ${last ? `<div class="cve-last" data-g="${esc(last.g)}"><span class="cve-dot" aria-hidden="true"></span><span class="cve-what">${esc(last.t)}</span><time>${sinceText(last.at)}</time></div>` : ''}</div></a>`;
  return row;
}
// A list opened from inside another is a step forward: the one left keeps its history entry, so back returns to it (on a
// phone too, where the topics' entry stays below both).
function goList(f) {
  if (!exists(f)) return;
  history.replaceState({ ...history.state, f: filter }, '');
  filter = f; lastClosed = null;
  history.pushState({ list: true, pushed: true, f }, '', location.pathname + location.search);
  renderFilters(); renderItems(); toTop();
  syncHome();
}
const EXPLOITED_NOTE = 'Flaws under attack';  // no count: the sidebar's is unread, so two numbers would disagree
function laterEmpty() {
  const nEss = picks.size, nExp = items.filter(listed).length;
  const rows = [nEss && goRow('essentials', `${nEss} ${plural(nEss, 'pick', 'picks')}`), nExp && goRow('exploited', EXPLOITED_NOTE)].filter(Boolean).join('');
  return `<div class="lead"><h2>Save stories for later</h2><p>Use the bookmark on a story in the reader<span class="kbd-hint">, or press <kbd>S</kbd></span>. Saved stories stay here, read or not, until you remove them.</p></div>${rows ? `<div class="go-rows">${rows}</div>` : ''}`;
}
// A link to a list (data-go), in an empty list or the welcome.
document.addEventListener('click', e => {
  const go = e.target.closest('[data-go]');
  if (!go) return;
  e.preventDefault();  // the welcome's links
  go.closest('dialog')?.close();  // the phone's welcome
  goList(go.dataset.go);
});

const lastAt = id => lastEvent(id)?.at || cveInfo[id]?.latest || '';
const newest = (a, b) => lastAt(b).localeCompare(lastAt(a));
// The day a CVE's last event fell on, in the site's time zone, as the list heads it: Today, Yesterday, This week, Earlier.
function dayGroup(at) {
  if (!at) return 'Earlier';
  const iso = isoDay(new Date(at));
  return dayNumber(isoDay()) - dayNumber(iso) < 7 ? dayLabel(iso) : 'Earlier';
}
// Rows under day headings, newest first.
function byDay(ids) {
  const labels = [...new Set(ids.map(id => dayGroup(lastAt(id))))];  // newest first, as the ids are sorted
  return labels.map(g => `<h2 class="day-head">${g}</h2>${ids.filter(id => dayGroup(lastAt(id)) === g).map(trackedRow).join('')}`).join('');
}
function renderTracked() {
  shown = [];
  syncReadAll();  // nothing here to mark read
  const mine = trackedIds().sort((a, b) => cveUnread(b) - cveUnread(a) || newest(a, b));
  // Exploited is where CVEs are found; this is only the ones followed, and empty, it points there.
  $('items').innerHTML = mine.length ? byDay(mine)
    : `<div class="lead"><h2>Follow a CVE as it develops</h2><p>Track a CVE from its page, or from a story’s <b>…</b> menu<span class="kbd-hint"> or <kbd>T</kbd></span>. It turns unread here when an advisory, exploit code, a CISA listing or a new story appears.</p></div>${items.some(listed) ? `<div class="go-rows">${goRow('exploited', EXPLOITED_NOTE)}</div>` : ''}`;
  $('items').removeAttribute('aria-busy');
  $('end-msg').textContent = '';
  $('hidden-note').hidden = $('veil-note').hidden = true;
  syncEnd(false, true);
  // A summary from before the build kept the last event: read off its page, fetched once, and the list drawn again.
  const missing = mine.filter(id => !cveInfo[id]?.last && !cveRead.has(id));
  if (missing.length) Promise.all(missing.map(cvePage)).then(() => { if (filter === 'tracked' && !query) renderTracked(); });
}
// What a swipe left on a phone's list brings back: what the reader showed last, by its row's address (a story's link, an
// edition's address, or /cve/<ID>), which is also the row kept highlighted. reopener() opens it again, whichever it is.
let lastClosed = null;
let closedHome = false;  // closed over the topics (About from the menu, a search result), so a swipe left there brings it back
let settingsBack = false;  // Settings closed over the topics, and nothing since: a swipe left there brings it back first
function reopener(ref) {
  const cve = ref?.match(/^\/cve\/(CVE-\d{4}-\d{4,})$/)?.[1];
  if (cve) return () => openCve(cve);
  if (ref === ABOUT) return () => openAbout();
  const e = ref && editions.find(x => x.url === ref);
  if (e) return () => openEdition(e.week);
  const story = ref && items.find(x => x.url === ref);
  return story ? () => openReader(story) : null;
}
function closeReader() {
  const url = readerCve ? `/cve/${readerCve}` : readerFor;  // a CVE page shows over its story, if it has one: the page is what was open
  leaveCve();
  lastClosed = url;
  closedHome = document.body.classList.contains('home');
  settingsBack = false;
  readerFor = null;
  edWanted = null;
  document.body.classList.remove('edition-open');
  // About sliding away keeps its look (no step buttons, which would shrink the pane and move its centered page) until
  // it's off; one opened again meanwhile keeps it.
  if (docked.matches) document.body.classList.remove('about-open');
  else setTimeout(() => readerFor !== ABOUT && document.body.classList.remove('about-open'), slideMs());
  setTitle();
  stopListening();
  document.body.classList.remove('reading');
  setFull(false);  // full screen is the open story's
  setInert();
  // Read later holds still while a story is open, so the list doesn't shift under the reader; closing it, a story unsaved
  // meanwhile leaves, and one saved from elsewhere (search) joins.
  if (filter === 'later' && (shown.some(i => !isSaved(i.url)) || shown.length !== items.filter(i => isSaved(i.url)).length)) renderItems(true);
  markCurrent(currentUrl());
  const card = url && cardFor(url);  // back to where you were, even after j/k through several articles
  if (card) {
    // Focus goes back to the row only after a key (no ring after a tap or swipe: one in the article's frame never reaches
    // this page, so the browser would take it for the keyboard).
    if (lastInput === 'key') card.focus({ preventScroll: true });
    card.scrollIntoView({ block: 'nearest' });
  }
  // Docked, the pane empties at once. Sliding away, the frame stays, hidden, so swiping back into it finds it as it was.
  if (docked.matches) { $('reader-body').replaceChildren(); frameFor = null; }
}
function dismiss() {
  if (history.state?.pushed) return history.back();
  history.replaceState({ list: true, f: filter }, '', '/' + location.search);  // opened from a link: closing lands in its list, not the topics
  closeReader();
  syncHome();
}
// Back/forward and reader links: the URL decides whether the reader is open and on what. Old #read=<url> links
// still open, and are rewritten to the short form.
function syncFromUrl() {
  const cve = location.pathname.match(/^\/cve\/(CVE-\d{4}-\d{4,})$/i)?.[1].toUpperCase();
  if (cve) return void (readerCve !== cve && openCve(cve, { fromHash: true }));
  if (location.pathname === ABOUT) return void (readerFor !== ABOUT && openAbout({ fromHash: true }));
  const week = location.pathname.match(/^\/week\/(\d{4}-\d\d-\d\d)$/)?.[1];
  if (week) {
    const e = editions.find(x => x.week === week);
    if (e) return void (readerFor !== e.url && openEdition(week, { fromHash: true }));
    history.replaceState(null, '', '/' + location.search);
    return say('That edition is no longer on Upshot');
  }
  const path = location.pathname.match(/^\/read\/([^/]+)/);
  const decode = s => { try { return decodeURIComponent(s); } catch { return null; } };  // a mangled link (%E0) is just not a story
  const slug = path && decode(path[1]);
  const url = path ? (storyBySlug(slug) ?? goneStories().find(i => hashSlug(i) === slug || slugBase(i.title) === slug))?.url  // a saved story that has left the site
    : location.hash.startsWith('#read=') ? decode(location.hash.slice(6)) : null;
  const i = url && storyOf(url);
  if (i && readerFor !== url) openReader(i, { fromHash: true });
  else if (!i && document.body.classList.contains('reading')) closeReader();
  else if (!i && path) { history.replaceState(null, '', '/' + location.search); say('That story is no longer on Upshot'); }  // one that's since left the site
}
addEventListener('popstate', e => {
  if ($('palette').open) $('palette').close();  // Back closes the search over the list first
  if (searching() && !history.state?.search) closeSearch();
  // Forward, onto the entry of a search since closed: it's the list's entry now, so the next search pushes its own above it.
  if (!searching() && history.state?.search) history.replaceState({ ...history.state, search: undefined }, '');
  if (afterSearch) { const then = afterSearch; afterSearch = null; return then(); }
  if (picked !== null && history.state?.f) history.replaceState({ ...history.state, f: picked }, '');
  picked = null;
  syncFromUrl();
  const home = !history.state?.list && !history.state?.reader;
  if (home && !document.body.classList.contains('home')) lastList = filter;
  // Safari's own swipe-back already animates the page: don't slide it a second time.
  if (e.hasUAVisualTransition) { document.body.classList.add('paging'); nextPaint('paging'); }
  const before = filter;
  syncHome();
  // Back or Forward to another list: its place as it was left (the entry's y), or its top.
  if (filter !== before) scroller().scrollTop = history.state?.y ?? listY[filter] ?? 0;  // closing a story leaves the list where it is
});
// Swipe right to close: the reader follows the finger, then closes past a third of its width or on a flick
// (judged on the finger's speed at release, px/ms).
let drag = null;
const setDrag = f => document.documentElement.style.setProperty('--drag', f);
function dragStart(x) {
  if (docked.matches) return;  // docked, the reader doesn't slide: there's nothing to swipe away
  // A CVE page opened from a story slides off it, back to the story; anything else takes the reader with it.
  const page = cveFrom && $('reader-body').querySelector('.cve-page');
  drag = { x, dx: 0, lx: x, lt: performance.now(), v: 0, page };
  if (page) { page.getAnimations().forEach(a => a.cancel()); page.classList.add('sliding'); return; }  // a swipe as it slides on takes over from there
  document.body.classList.add('dragging');
}
function dragMove(x) {
  if (!drag) return;
  const now = performance.now();
  if (now > drag.lt) drag.v = 0.6 * drag.v + 0.4 * (x - drag.lx) / (now - drag.lt);
  drag.lx = x; drag.lt = now;
  drag.dx = Math.max(0, x - drag.x);
  if (drag.page) return void (drag.page.style.transform = `translateX(${drag.dx}px)`);
  setDrag(Math.min(1, drag.dx / $('reader').offsetWidth));
}
function dragEnd() {
  if (!drag) return;
  const { dx, v, page } = drag, flick = dx > 40 && v > 0.4;
  drag = null;
  if (page) {
    const go = dx > $('reader').offsetWidth / 3 || flick, to = go ? 'translateX(100%)' : 'translateX(0px)';
    page.animate([{ transform: page.style.transform || 'none' }, { transform: to }], { duration: slideMs(), easing: SLIDE_EASE })
      .finished.then(() => { page.style.transform = go ? 'translateX(100%)' : ''; if (go) history.back(); else page.classList.remove('sliding'); }, () => {});
    page.style.transform = to;
    return;
  }
  document.body.classList.remove('dragging');
  if (dx > $('reader').offsetWidth / 3 || flick) dismiss();
  setDrag(0);  // the closed state ignores --drag; the open state springs back
}
// Touches on the reader's own chrome (the bar, messages). Framed original pages can't report touches.
let touch = null;
$('reader').addEventListener('touchstart', e => { const t = e.touches[0]; touch = { x: t.screenX, y: t.screenY, ax: null }; }, { passive: true });
$('reader').addEventListener('touchmove', e => {
  if (!touch) return;
  const t = e.touches[0], dx = t.screenX - touch.x, dy = t.screenY - touch.y;
  if (!touch.ax && Math.hypot(dx, dy) > 10) { touch.ax = dx > Math.abs(dy) ? 'x' : 'y'; if (touch.ax === 'x') dragStart(touch.x); }
  if (touch.ax === 'x') { e.preventDefault(); dragMove(t.screenX); }
}, { passive: false });
const touchEnd = () => { if (touch?.ax === 'x') dragEnd(); touch = null; };
$('reader').addEventListener('touchend', touchEnd); $('reader').addEventListener('touchcancel', touchEnd);
// Swipes inside the article frame arrive as messages from the swipe reporter.
addEventListener('message', e => {
  // The loading one too, but only article frames: a framed original page is the publisher's code, not the relay.
  const ours = [...$('reader-body').querySelectorAll('iframe[srcdoc]')].some(f => e.source === f.contentWindow);
  if (!ours || typeof e.data?.tw !== 'string') return;
  if (e.data.tw === 'start') dragStart(e.data.x);
  else if (e.data.tw === 'move') dragMove(e.data.x);
  else if (e.data.tw === 'end') dragEnd();
  else if (e.data.tw === 'key') { lastInput = 'key'; onKey(e.data.key, !!e.data.mod, { shiftKey: !!e.data.shift, preventDefault() {} }); }  // a key in the article: the keyboard's in use
  else if (e.data.tw === 'themed') frameThemed?.();
  else if (e.data.tw === 'next' && e.source === frameNow() && !readerCve) nextUnread();  // Space at the article's end, not one under a CVE page
  else if (e.data.tw === 'sayable' && e.source === frameNow()) heardBlocks(e.data.blocks);
  else if (e.data.tw === 'at' && e.source === frameNow() && readerFor && Number.isInteger(e.data.n)) leaveOff('readAt', readerFor, e.data.n > 0 ? [e.data.n, e.data.of] : null);
  else if (e.data.tw === 'seek' && Number.isInteger(e.data.n)) seekBlock(e.data.n);  // a click on a block
  else if (e.data.tw === 'link' && e.source === frameNow() && /^https?:\/\//.test(e.data.href)) {
    const story = items.find(o => o.url === e.data.href);  // a story on the site (the CVE thread, or an article's link to one) opens as itself
    const cve = NVD_CVE.exec(e.data.href)?.[1];
    if (story) openReader(story); else if (cve) openCve(cve);
    else openLink(e.data.href, String(e.data.text || ''));
  }
});

// Phone swipes, after Feedbin's: the topics sit left of a list, and a list left of its story, and each page follows the
// finger. In a list, right goes back to the topics and left brings back the story just closed; on the topics, left brings
// back what was closed there (Settings, About, a search result), or else goes back into the list just left. Past a third of the way, or on a flick, it goes; otherwise it springs back.
let pan = null;
addEventListener('touchstart', e => {
  const t = e.touches[0];
  pan = phone.matches && !document.body.classList.contains('reading') && !$('palette').open && !$('confirm-read').open && !$('settings').open
    ? { x: t.screenX, y: t.screenY, lx: t.screenX, lt: performance.now(), v: 0, mode: null } : null;
}, { passive: true });
addEventListener('touchmove', e => {
  if (!pan) return;
  const t = e.touches[0], dx = t.screenX - pan.x, dy = t.screenY - pan.y, w = innerWidth, home = document.body.classList.contains('home');
  if (!pan.mode) {
    if (Math.hypot(dx, dy) < 10) return;
    if (Math.abs(dy) > Math.abs(dx)) { pan = null; return; }  // a scroll
    const back = reopener(lastClosed);
    pan.mode = home ? (dx >= 0 ? 'none' : settingsBack ? 'settings' : closedHome && back ? 'story' : lastList !== null && exists(lastList) ? 'list' : 'none')
      : dx > 0 ? 'topics' : back ? 'story' : 'none';
    if (pan.mode === 'none') { pan = null; return; }
    if (pan.mode === 'story') { document.body.classList.add('dragging'); setDrag(1); back(); }  // in from the right, under the finger
    else if (pan.mode === 'settings') { openSettings(); Object.assign($('settings').style, { animation: 'none', transform: 'translateX(100%)' }); $('settings').classList.add('swiping'); }
    else document.body.classList.add('paging');
  }
  e.preventDefault();  // sideways now: the page moves, not the list
  const now = performance.now();
  if (now > pan.lt) pan.v = 0.6 * pan.v + 0.4 * (t.screenX - pan.lx) / (now - pan.lt);
  pan.lx = t.screenX; pan.lt = now;
  if (pan.mode === 'topics') setPd(Math.min(1, Math.max(0, dx / w)));
  else if (pan.mode === 'list') setPd(Math.min(1, Math.max(0, 1 + dx / w)));
  else if (pan.mode === 'settings') $('settings').style.transform = `translateX(${Math.max(0, w + dx)}px)`;
  else setDrag(Math.min(1, Math.max(0, 1 + dx / w)));
}, { passive: false });
addEventListener('touchend', e => {
  if (!pan?.mode) { pan = null; return; }
  const { mode, x, v } = pan, dx = e.changedTouches[0].screenX - x, go = Math.abs(dx) > innerWidth / 3 || Math.abs(v) > 0.4 && Math.sign(v) === Math.sign(dx);
  pan = null;
  document.body.classList.remove('paging', 'dragging');  // from here the pages animate to where they settle
  if (mode === 'topics') { if (go) { setPd(1); leaveList(); } else setPd(null); }
  else if (mode === 'list') { if (go) enterList(true); else setPd(null); }
  else if (mode === 'settings') settleSettings(go);
  else if (go) setDrag(0);
  else { setDrag(0); dismiss(); }
}, { passive: true });
// Settings brought back by a swipe: on into place, or back out and closed again (still there to swipe back).
function settleSettings(go) {
  const d = $('settings');
  d.classList.remove('swiping');
  d.style.transform = go ? '' : 'translateX(100%)';
  if (!go) setTimeout(closeSettings, slideMs());
}
addEventListener('touchcancel', () => { if (pan?.mode === 'settings') settleSettings(false); if (pan?.mode) { document.body.classList.remove('paging', 'dragging'); setPd(null); setDrag(0); } pan = null; });
$('reader-close').onclick = dismiss;
$('reader-backdrop').onclick = dismiss;
// j/k or →/←: next/previous article (in the reader it switches articles in place); /: search bar; Cmd/Ctrl+K: search palette.
function step(dir) {
  if (document.body.classList.contains('reading')) {
    const at = shown.findIndex(i => i.url === readerFor);
    const next = at < 0 ? null : shown[at + dir];  // filtered out: nowhere to step, as the disabled buttons say
    if (!next) return;
    if (shown.indexOf(next) >= limit) showMore(limit + PAGE);
    return openReader(next);
  }
  const cards = [...document.querySelectorAll('a.card')];
  const at = cards.indexOf(document.activeElement);
  const target = cards[at < 0 ? 0 : Math.min(cards.length - 1, Math.max(0, at + dir))];
  target?.focus({ preventScroll: true });
  target?.scrollIntoView({ block: 'nearest' });
}
// Space: the article scrolls a screen at a time (in its frame, which reports back when it's at the end); then the next
// unread story in the list, after the one open or focused, as Feedbin's Space does.
function nextUnread() {
  const from = shown.findIndex(i => i.url === (readerFor ?? document.activeElement?.closest('a.card')?.getAttribute('href')));
  const at = shown.findIndex((i, n) => n > from && isUnread(i));
  if (at < 0) { $('status').textContent = filter === 'tracked' ? 'No more unread CVEs here' : 'No more unread stories in this list'; return; }
  if (at >= limit) showMore(at + PAGE);
  openReader(shown[at]);
}
// Full screen (Shift F, or the display options): the reader takes the whole window, the topics and the list hidden.
function setFull(on) {
  document.body.classList.toggle('full', on);
  $('format-full').setAttribute('aria-checked', String(on));
  setInert();
  if (!on && document.body.classList.contains('reading') && !$('reader').contains(document.activeElement)) $('reader').focus({ preventScroll: true });  // the list was inert: focus stays with the story
}
let goAt = 0;
function onKey(key, mod, e) {
  const reading = document.body.classList.contains('reading');
  if ($('keys').open && key === '?') { e?.preventDefault(); return $('keys').close(); }  // ? shows the list and hides it again
  if ($('keys').open || $('confirm-read').open || $('settings').open) return;  // the dialogs handle their own Esc
  if ($('link').open) return void (key === 'escape' && $('link').close());  // not modal (openLink), so its Esc is here, and nothing reaches the reader
  if ($('palette').open) {  // so does this one; j/k and Esc mustn't reach the reader behind it
    if (key === 'k' && mod) { e?.preventDefault(); openPalette(); }
    return;
  }
  if (key === 'escape' && !$('format-pop').hidden) { closeFormat(); return $('reader-format').focus(); }
  if (key === 'escape' && !$('send-pop').hidden) { closeShare(); return $('reader-send').focus(); }
  if (key === 'escape' && !morePop.hidden) { closeMore(); return moreBtn.focus(); }
  if (key === 'escape' && document.querySelector('[popover]:popover-open')) return;  // a popover (the header's menu, the speeds) closes itself, and only that
  if (key === 'escape' && document.body.classList.contains('full')) return setFull(false);  // out of full screen first, then the reader
  if (key === 'escape' && reading) return dismiss();
  if (key === 'k' && mod) { e?.preventDefault(); return openPalette(); }
  if (mod || e?.altKey || /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName)) return;
  if (key === ' ' && document.activeElement?.closest('button, summary, [role="menuitem"]')) return;  // Space presses a focused button
  // Feedbin's "go to" pairs: g, then a, e, l, t (Tracked) or x (Exposure) within a moment.
  const go = Date.now() - goAt < 1500 && { a: 'all', w: 'weekly', e: 'essentials', l: 'later', t: 'tracked', x: 'stack' }[key];
  goAt = key === 'g' ? Date.now() : 0;
  if (go) { e?.preventDefault(); return $('filters').querySelector(`[data-f="${go}"]`)?.click(); }  // as a click: closes the story, slides to the list
  // The story open, or the row focused; on a CVE (its page open, or its row in Tracked focused), the CVE: V opens it on NVD,
  // Shift+C copies its page's full address, and S tracks it.
  const cve = readerCve || document.activeElement?.closest('a.cve-row')?.dataset.cve;
  const url = cve ? new URL(`/cve/${cve}`, location.href).href : readerFor ?? document.activeElement?.closest('a.card')?.getAttribute('href');
  if (key === 's' && cve && !e?.shiftKey) { e?.preventDefault(); return toggleTrack(cve); }
  const story = !cve && storyOf(readerFor ?? document.activeElement?.closest('a.card')?.getAttribute('href'));
  if (key === 't' && (cve || story && storyCve(story))) { e?.preventDefault(); return toggleTrack(cve || storyCve(story)); }
  if (key === 'v' && cve) { e?.preventDefault(); return void window.open(nvdUrl(cve), '_blank', 'noopener'); }
  if (key === '?') { e?.preventDefault(); $('keys').showModal(); }
  else if (key === '/') { e?.preventDefault(); openPalette(); }
  else if (key === 'm' && reading) { e?.preventDefault(); toggleRead(); }
  else if (key === 's' && reading) { e?.preventDefault(); toggleLater(); }
  else if (key === 'l' && reading) { e?.preventDefault(); toggleListen(); }
  else if (key === 'a' && e?.shiftKey) { e.preventDefault(); confirmReadAll(); }  // Feedbin's: the list's Read button
  else if (key === ' ' && (reading || !e?.shiftKey)) { e?.preventDefault(); if (readerCve) pageCve(e?.shiftKey); else if (reading) toFrame({ tw: 'page', up: e?.shiftKey }); else nextUnread(); }  // Shift Space on the list scrolls it, as usual
  else if (key === 'v' && url) { e?.preventDefault(); window.open(url, '_blank', 'noopener'); }
  else if (key === 'c' && e?.shiftKey && url) { e.preventDefault(); copyLink(url); }
  else if (key === 'f' && e?.shiftKey && reading && docked.matches) { e.preventDefault(); setFull(!document.body.classList.contains('full')); }
  else if (key === 'j' || key === 'arrowright') { e?.preventDefault(); step(1); }
  else if (key === 'k' || key === 'arrowleft') { e?.preventDefault(); step(-1); }
}
addEventListener('keydown', e => onKey(e.key.toLowerCase(), e.metaKey || e.ctrlKey, e));

// Share the publisher's article, not this site's reader link: that's what the recipient wants.
// The same menu everywhere: Copy link and Email, and where the browser has a share sheet (phones, and Chrome, Edge and Safari
// on Windows and Mac), "More…" opens it, which reaches every app the device has.
$('send-more').hidden = !navigator.share;
const closeShare = () => { $('send-pop').hidden = true; $('reader-send').setAttribute('aria-expanded', 'false'); };
// What Share sends: the open story, or an edition by its own address and headline.
const shareable = () => (readerFor && storyOf(readerFor)) || (e => e && { url: e.url, title: `${e.headline} \u00b7 ${NAMES.weekly}` })(editions.find(x => x.url === readerFor));
$('reader-send').onclick = async e => {
  e.stopPropagation();
  const i = shareable();
  if (!i) return;
  const open = $('send-pop').hidden;
  closeMenus();
  if (!open) return;
  $('send-pop').hidden = false;
  $('reader-send').setAttribute('aria-expanded', 'true');
  $('send-copy').focus({ preventScroll: true });
};
function closeMenus() { closeFormat(); closeShare(); closeMore(); }
// A click anywhere closes them (clicks on their own buttons stop short of this); so does a tap into the article, which lands
// in its frame and blurs this window.
document.addEventListener('click', closeMenus);
addEventListener('blur', closeMenus);
// Buttons, not links: ad blockers hide links whose address is a share page.
$('send-pop').onclick = e => {
  e.stopPropagation();
  const id = e.target.closest('button')?.id, i = shareable();
  if (id !== 'send-more' && id !== 'send-email') return;
  closeShare();
  if (!i) return;
  if (id === 'send-more') navigator.share({ title: i.title, url: i.url }).catch(() => {});  // dismissed
  else location.href = `mailto:?subject=${encodeURIComponent(i.title)}&body=${encodeURIComponent(i.url)}`;
};
$('send-copy').onclick = () => { closeShare(); if (readerFor) copyLink(readerFor); };
async function copyLink(url) {
  let msg = 'Copied';
  try { await navigator.clipboard.writeText(url); } catch { msg = 'Couldn\u2019t copy'; }
  const done = $('send-done');
  done.textContent = msg; done.hidden = false; sayQuietly(msg === 'Copied' ? 'Link copied' : msg);
  clearTimeout(done.timer);
  done.timer = setTimeout(() => { done.hidden = true; }, 1600);
}

// Cmd/Ctrl+K palette: find any article and open it in the reader. Works over the reader too.
// A native modal <dialog>: the page behind goes inert, and Esc or the phone's back button close it.
const pal = { results: [], sel: 0 };
function openPalette() {
  if ($('palette').open) return $('palette-q').select();
  $('palette-q').value = '';
  renderPalette();
  $('palette').showModal();
  $('palette-q').focus();
}
function renderPalette() {
  const q = $('palette-q').value.trim(), ql = q.toLowerCase();
  // Title matches rank above the rest (summary, upshot, publisher), by the rule searchHit matches with; within a rank,
  // items stay newest first.
  const rank = i => {
    if (!ql) return 1;
    const t = i.title.toLowerCase();
    if (startsWord(t, ql)) return t.startsWith(ql) ? 3 : 2;
    return startsWord(restText(i), ql) ? 1 : 0;
  };
  // Before typing: what you read last (or the newest few), not the whole feed again. Typing searches every story.
  let head = '';
  if (!ql) {
    const byUrl = Object.fromEntries(items.map(i => [i.url, i]));
    const recent = [...readSet].reverse().map(u => byUrl[u]).filter(Boolean).slice(0, 8);
    pal.results = recent.length ? recent : items.slice(0, 5);
    head = `<li class="palette-head" role="presentation">${recent.length ? 'Recently read' : 'Latest'}</li>`;
  } else {
    pal.results = items.map(i => [rank(i), i]).filter(([r]) => r).sort((a, b) => b[0] - a[0]).map(([, i]) => i);
  }
  pal.sel = 0;
  $('palette-list').innerHTML = head + (pal.results.length ? pal.results.map((i, n) => { const c = cat(i.category); return `
    <li role="option" id="p-${n}" data-n="${n}" aria-selected="${n === 0}">
      ${iconHtml(i.publisher)}
      <div><div class="p-title">${highlight(i.title, q)}</div><div class="p-meta">${esc(source(i))} · ${CATS[c]} · ${age(i)}${veil(i) && ` · ${veil(i) === 'Muted' ? 'Muted' : 'Hidden'}`}</div>${searchLabel(i)}</div>
    </li>`; }).join('') : `<li class="palette-empty">No stories match “${esc(q)}”.</li>`);
  $('palette-q').setAttribute('aria-activedescendant', pal.results.length ? 'p-0' : '');
}
function selectPalette(n, scroll = true) {
  if (!pal.results.length) return;
  pal.sel = (n + pal.results.length) % pal.results.length;
  $('palette-list').querySelectorAll('li[data-n]').forEach(li => li.setAttribute('aria-selected', +li.dataset.n === pal.sel));
  $('palette-q').setAttribute('aria-activedescendant', 'p-' + pal.sel);
  if (scroll) $('p-' + pal.sel).scrollIntoView({ block: 'nearest' });
}
function choosePalette(n = pal.sel) {
  const i = pal.results[n];
  if (!i) return;
  $('palette').close();
  openReader(i);
}
$('palette-q').addEventListener('input', renderPalette);
$('palette-q').addEventListener('keydown', e => {
  e.stopPropagation();  // keep page shortcuts (Escape closing the reader, j/k) out of the palette
  if (e.key === 'ArrowDown') { e.preventDefault(); selectPalette(pal.sel + 1); }
  else if (e.key === 'ArrowUp') { e.preventDefault(); selectPalette(pal.sel - 1); }
  else if (e.key === 'Enter') { e.preventDefault(); choosePalette(); }
  else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); $('palette-q').select(); }
});
$('palette-list').addEventListener('click', e => { const li = e.target.closest('li[data-n]'); if (li) choosePalette(+li.dataset.n); });
$('palette-list').addEventListener('mousemove', e => { const li = e.target.closest('li[data-n]'); if (li && +li.dataset.n !== pal.sel) selectPalette(+li.dataset.n, false); });
// A click on any dialog's backdrop closes it. The dialog is the target there, but also in its own padding and when a drag
// (selecting the code, say) ends off the element it began on, so the press and the release must both fall outside its box.
const onBackdrop = (d, e) => { const r = d.getBoundingClientRect(); return e.target === d && (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom); };
document.querySelectorAll('dialog').forEach(d => {
  let pressed = false;
  d.addEventListener('pointerdown', e => { pressed = onBackdrop(d, e); });
  d.addEventListener('click', e => { if (pressed && onBackdrop(d, e)) d === $('settings') ? closeSettings() : d.close(); });
});
$('palette-close').addEventListener('click', () => $('palette').close());
document.addEventListener('auxclick', e => { const a = e.target.closest('a.card'); if (a && e.button === 1) markRead(a.getAttribute('href')); });
// Plain clicks on an article open the reader; modified and middle clicks still open the site.
document.addEventListener('click', e => {
  const a = e.target.closest('a.card');
  if (!a) return;
  if (a.dataset.week) { if (!(e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey)) { e.preventDefault(); openEdition(a.dataset.week); } return; }
  if (a.dataset.cve) { if (!(e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey)) { e.preventDefault(); openCve(a.dataset.cve); } return; }
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return markRead(a.getAttribute('href'));
  const i = storyOf(a.getAttribute('href'));
  if (!i) return;
  e.preventDefault();
  openReader(i);
});
// A story's article is fetched once the mouse rests on its card, so the click finds it on its way or in; fetchArticle shares
// the request with the reader. A pass across the list asks for nothing, and touch waits for the tap.
let hovered = null, hoverTimer;
$('items').addEventListener('pointerover', e => {
  const a = e.pointerType === 'mouse' ? e.target.closest('a.card:not([data-week], [data-cve])') : null;
  if (a === hovered) return;
  hovered = a; clearTimeout(hoverTimer);
  const url = a?.getAttribute('href');
  if (url && !articles.has(url) && loadsAhead() && items.some(x => x.url === url)) hoverTimer = setTimeout(() => fetchArticle(url).catch(() => {}), 100);
});
$('items').addEventListener('pointerleave', () => { hovered = null; clearTimeout(hoverTimer); });

// Desktop: drag the topics' or the list's right edge to resize it, as in Feedbin. Kept on this device; double-click resets.
// The reader keeps at least READER_MIN beside them, so a narrower window narrows the columns rather than the article.
const COLS = { side: { el: 'resize-side', v: '--side-w', min: 180, max: 360 }, list: { el: 'resize-list', v: '--list-w', min: 320, max: 720 } };
const READER_MIN = 440;
const colWidth = k => parseFloat(getComputedStyle(document.documentElement).getPropertyValue(COLS[k].v));
function setCol(k, px, keep = true) {
  const c = COLS[k], others = k === 'side' ? (docked.matches ? colWidth('list') : 320) : colWidth('side');
  const room = innerWidth - (docked.matches ? READER_MIN : 0) - others;
  const w = Math.round(Math.max(c.min, Math.min(c.max, room, px)));
  document.documentElement.style.setProperty(c.v, w + 'px');
  $(c.el).setAttribute('aria-valuenow', w);
  if (keep) localStorage.setItem(k + 'Width', w);
}
for (const [k, c] of Object.entries(COLS)) {
  const el = $(c.el);
  el.setAttribute('aria-valuemin', c.min); el.setAttribute('aria-valuemax', c.max);
  if (localStorage.getItem(k + 'Width')) setCol(k, +localStorage.getItem(k + 'Width'), false);  // index.html's head script applied it before the first paint; this fits it to the window
  el.setAttribute('aria-valuenow', colWidth(k));
  el.addEventListener('pointerdown', e => {
    if (e.button !== 0) return;
    e.preventDefault();
    el.setPointerCapture(e.pointerId);
    el.classList.add('active'); document.body.classList.add('resizing');
    const start = e.clientX - colWidth(k);
    el.onpointermove = m => setCol(k, m.clientX - start);
    el.onpointerup = el.onpointercancel = () => { el.onpointermove = el.onpointerup = el.onpointercancel = null; el.classList.remove('active'); document.body.classList.remove('resizing'); };
  });
  el.addEventListener('dblclick', () => { document.documentElement.style.removeProperty(c.v); localStorage.removeItem(k + 'Width'); el.setAttribute('aria-valuenow', colWidth(k)); });
  el.addEventListener('keydown', e => {
    const by = { arrowleft: -16, arrowright: 16 }[e.key.toLowerCase()];
    if (!by) return;
    e.preventDefault(); e.stopPropagation();  // not j/k-style navigation
    setCol(k, colWidth(k) + by);
  });
}
addEventListener('resize', () => { for (const k in COLS) if (localStorage.getItem(k + 'Width')) setCol(k, +localStorage.getItem(k + 'Width'), false); });

syncThemeColor();
// The first load failed: say so where the stories go, and on a phone's topics (the page in view there), with a way to try again.
// The 15-minute check keeps trying too, and its redraw replaces this.
function loadFailed() {
  const msg = '<p class="empty">Couldn\u2019t load the news.<button class="retry" type="button">Try again</button></p>';
  $('items').innerHTML = msg;
  $('items').removeAttribute('aria-busy');
  $('filters').innerHTML = phone.matches ? msg : '';
}
document.addEventListener('click', e => {
  if (!e.target.closest('.retry')) return;
  document.querySelectorAll('.retry').forEach(b => { b.disabled = true; b.textContent = 'Trying\u2026'; });
  load().catch(loadFailed);
});
// A scanned sync code (/#sync=XXXX-XXXX, from the QR code): out of the address bar at once, then shown in the code sheet,
// which tells a device already syncing that it would move to that sync.
const scanned = location.hash.match(/^#sync=([0-9A-Za-z]{4}-?[0-9A-Za-z]{4})$/)?.[1];
if (scanned) history.replaceState(history.state, '', location.pathname + location.search);
// Only a failed load says the news couldn't load: a sync's failure doesn't take the list away.
const loaded = load();
loaded.catch(loadFailed);
loaded.then(() => { keepOffline(!controlled); return document.hidden ? syncNow() : connectLive(); }).then(() => {  // connectLive syncs first
  if (!scanned) return;
  openSettings('sync'); syncView('code');
  $('sync-code').value = scanned.toUpperCase().replace(/^(.{4})-?/, '$1-');
  // An app's built-in browser (the Google app's, opened by a camera's QR scan) keeps its own storage: joining there would
  // sync it, not the reader's browser. The code stays unused, for the reader to enter in their browser.
  if (/GSA\/|; wv\)|FBAN|FBAV|Instagram/.test(navigator.userAgent)) { $('sync-code-inapp').hidden = false; return; }
  // Filled in, never sent: a link can't be told from a scan, and a link from someone else would join their sync and send
  // them this device's reading. Continue is the choice.
  $('sync-code-go').focus();
}).catch(() => {});
// Offline reading: sw.js keeps the page, the data and the articles opened, and the page tells it which stories are in
// Read later, so their text is fetched if it isn't kept yet and is never evicted. On the first visit the page loaded
// before the worker took over, so what it loaded (`warm`) is handed over to be kept too, and so is each story it opens
// (`opened`), whose article may have been prefetched before then.
const controlled = !!navigator.serviceWorker?.controller;  // as the page started
navigator.serviceWorker?.register('/sw.js').catch(() => {});
function keepOffline(warm = false, opened = []) {
  navigator.serviceWorker?.ready.then(r => {
    const saved = Object.keys(later).filter(isSaved), listed = new Set(items.map(i => i.url));
    r.active?.postMessage({ saved, fetch: isOffline() ? [] : [...saved.filter(u => listed.has(u)), ...opened],
      warm: warm ? performance.getEntriesByType('resource').map(e => e.name).filter(u => u.startsWith(location.origin)) : [] });
  });
}
// Builds land every hour: check every 15 min while visible, and when the tab comes back into view.
const check = () => { if (!document.hidden) return load().catch(() => {}); };
setInterval(check, 15 * 60e3);
setInterval(() => { if (generatedAt && !document.hidden) { showUpdated(); refreshAges(); } }, 60e3);
document.addEventListener('visibilitychange', check);

// ---- The Weekly Upshot ---------------------------------------------------------------------------------------------------
// Each Monday the build writes an edition of the week before (editions.py): its own list, under All. An edition opens in
// the reader like a story, drawn by site/edition.js (which audio.mjs shares, so Listen's blocks line up), and is read once
// opened, by its address, which syncs like a story's.
const edRange = (e, long) => new Intl.DateTimeFormat('en-US', { month: long ? 'long' : 'short', day: 'numeric', timeZone: 'UTC' })
  .formatRange(new Date(`${e.week}T12:00:00Z`), new Date(`${e.end}T12:00:00Z`));
function renderWeekly() {
  shown = [];
  syncReadAll();  // nothing here to mark read
  // Hide read stories hides read editions too, keeping one opened from this list until it's drawn afresh, as renderItems does.
  const list = editions.filter(e => !hidesRead() || !isRead(e.url) || held.has(e.url) || e.url === readerFor);
  $('items').innerHTML = !list.length && editions.length ? '<p class="empty">No unread editions. Read stories are hidden. <button type="button" class="sync-link-btn show-read">Show them</button></p>' : list.map(e => `<a class="card ed-row${isRead(e.url) ? ' read' : ''}" href="${esc(e.url)}" data-week="${esc(e.week)}"${readerFor === e.url ? ' aria-current="true"' : ''}>
      <div class="card-body"><div class="card-title">${edRange(e, true)}</div>
        <div class="card-meta"><span class="card-src">${plural(e.stories, '1 story', `${e.stories} stories`)} · ${e.minutes} min read</span></div>
        <div class="card-sum">${esc(e.lead)}</div></div></a>`).join('');
  $('items').removeAttribute('aria-busy');
  $('end-msg').textContent = ''; $('veil-note').hidden = true;
  $('hidden-note').hidden = !list.length || list.length === editions.length;  // said where the list ends, as for stories
  syncEnd(!$('hidden-note').hidden, true);
  // The top few unread editions' files, fetched while idle, as the list does with its stories (PREFETCH).
  if (loadsAhead()) (window.requestIdleCallback || (f => setTimeout(f, 1000)))(() =>
    editions.filter(e => !isRead(e.url)).slice(0, 3).forEach(e => edFile(e.week).catch(() => {})));
}
// The masthead, the edition's headline (the edition itself, so no link out) and its week, in the frame.
const editionHead = ed => `<div class="mast"><span>${NAMES.weekly}</span><span class="no">No. ${ed.no}</span></div>`
  + `<h1>${fGaps(esc(ed.headline))}</h1><div class="meta ed-line">${edRange(ed, true)}\u00a0· <span class="nw">${editions.find(e => e.url === ed.url)?.minutes || 1} min read</span></div>`;
// An edition's file, fetched once: on opening it, or ahead, while the Weekly list shows (renderWeekly).
const edFiles = new Map();
const edFile = week => edFiles.get(week) ?? edFiles.set(week, fetch(`/weeks/${week}.json`).then(r => r.json())
  .then(ed => ed ?? Promise.reject(new Error('offline')))  // the worker's null for an edition it doesn't have, offline
  .catch(err => { edFiles.delete(week); throw err; })).get(week);  // a failed fetch is tried again next time
function editionBody(ed) {
  const story = url => items.find(o => o.url === url);
  const cite = (url, plain) => {
    const o = story(url), [publisher, title] = o ? [o.publisher, o.title] : ed.refs[url] || [];
    if (!publisher) return '';
    const f = iconFor(publisher), icon = plain ? '' : f.has ? `<img class="ci" src="${f.src}" alt="">` : `<span class="ci mono">${esc(f.mono)}</span>`;
    // A story still on the site opens in the reader; one that's left it opens at its publisher, in a tab of its own (data-out:
    // the frame lets the browser follow it), and isn't gray, since it was never read here.
    return `<a href="${esc(url)}"${o ? (!plain && isRead(url) ? ' class="was-read"' : '') : ' data-out'} title="${esc(title || '')}">${icon}${esc(publisher)}</a>`;
  };
  const flag = urls => { const x = urls.map(story).find(o => o?.exploited)?.exploited; return x ? `<span class="pflag">${exploitedLabel(x)}</span>` : ''; };
  return veilSections(Edition.body(ed, { esc, text: linkCves, cite, flag, image: true }));  // drawn at once, in its box; the relay drops one that won't load
}
// A section whose topic is off in Settings is hidden, not removed: Listen's audio is timed by every block the edition draws
// (edition.js), so its blocks stay, and Listen skips them (followAudio). A line at the end says which are hidden.
function veilSections(html) {
  if (![...off].some(k => k in CATS)) return html;
  const t = document.createElement('template');
  t.innerHTML = html;
  const names = [];
  for (const h of t.content.querySelectorAll('h2.ed-sec')) {
    if (!off.has(h.dataset.cat)) continue;
    names.push(Edition.SECTIONS[h.dataset.cat] || h.dataset.cat);
    for (let n = h; n && (n === h || !n.matches('h2.ed-sec')); n = n.nextElementSibling) n.classList.add('veiled');
  }
  if (names.length) t.content.append(Object.assign(document.createElement('div'), { className: 'status ed-veil', textContent: `Hidden by your settings: ${names.join(', ')}.` }));
  return t.innerHTML;
}
let edWanted = null;  // the edition being opened: another story, CVE or close meanwhile wins over its fetch landing
async function openEdition(week, opts) {
  const e = editions.find(x => x.week === week);
  if (!e) return;
  edWanted = week;
  let ed;
  try { ed = await edFile(week); } catch { if (edWanted === week) { edWanted = null; say('That edition couldn’t be loaded'); } return; }
  if (edWanted !== week) return;
  edWanted = null;
  articles.set(e.url, { content: editionBody(ed), minutes: e.minutes });
  if (frameFor !== e.url) frameFor = null;  // another edition's, or a story's: drawn afresh; this one's, kept as it was
  openReader({ url: e.url, title: ed.headline, publisher: NAMES.weekly, edition: ed }, opts);  // marks it read, and the sidebar's count
}

// ---- Settings ------------------------------------------------------------------------------------------------------------
// One place for every setting, after Kagi News's: sections down the left (on a phone, the sections, then one at a time),
// opened from the menu. The menu, Display options and the Listen bar keep their own controls; these call the same
// functions, so either place shows the other's change (drawSettings).
const SETTINGS = [
  ['appearance', 'Appearance', '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>'],
  ['topics', 'Topics', '<svg viewBox="0 0 24 24"><rect x="4" y="4" width="6" height="6" rx="1"/><rect x="14" y="4" width="6" height="6" rx="1"/><rect x="4" y="14" width="6" height="6" rx="1"/><rect x="14" y="14" width="6" height="6" rx="1"/></svg>'],
  ['filters', 'Filters', '<svg viewBox="0 0 24 24"><path d="M3 5h18l-7 8v6l-4 2v-8z"/></svg>'],
  ['reading', 'Reading', '<svg viewBox="0 0 24 24"><path d="M2 5h7a3 3 0 0 1 3 3v12a2 2 0 0 0-2-2H2zM22 5h-7a3 3 0 0 0-3 3v12a2 2 0 0 1 2-2h8z"/></svg>'],
  ['sync', 'Sync', '<svg viewBox="0 0 24 24"><path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/></svg>'],
  ['feeds', 'RSS feeds', '<svg viewBox="0 0 24 24"><path d="M4 11a9 9 0 0 1 9 9"/><path d="M4 4a16 16 0 0 1 16 16"/><circle cx="5" cy="19" r="1"/></svg>'],
  ['sources', 'Sources', '<svg viewBox="0 0 24 24"><path d="M4 22h16a2 2 0 0 0 2-2V4a2 2 0 0 0-2-2H8a2 2 0 0 0-2 2v16a2 2 0 0 1-4 0v-9a2 2 0 0 1 2-2h2"/><path d="M18 14h-8M15 18h-5M10 6h8v4h-8z"/></svg>'],
  ['about', 'About', '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 16v-5M12 8h.01"/></svg>'],
];
const FEEDS = [['/rss.xml', 'All stories', 'Every story, as it arrives.'], ['/weekly.xml', 'The Weekly Upshot', 'Each Monday’s edition, in full.'],
  ['/essentials.xml', 'Essentials', 'The week’s five picks, each with what to do.'], ['/exploited.xml', 'Exploited', 'Flaws under attack, and supply-chain compromises.']];
// The typefaces by kind, as a reading app sets them out (Display options lists them in one row).
// Grouped by kind, so "System serif" is just System here; Display options, which has no groups, keeps the full name.
const FACE_GROUPS = [['Serif', ['serif', 'literata', 'domaine']], ['Sans serif', ['system', 'atkinson', 'sohne']]];
// Words too common in headlines to be worth muting, kept out of the words' pick list (Headlines that mention).
const STOP = new Set('the and for with from that this into over your you are was were has have had its not but out new how why what when who will can now after about more than our their they them his her says said use using via just also all one two get gets per amid up off of to in on at by as an or is be it we vs'.split(' '));
const TOPIC_LINES = {
  ai: 'Models, agents and the companies making them.',
  infrastructure: 'The systems software runs on: cloud, networks, data centers, databases and storage, and keeping them up at scale.',
  engineering: 'How software gets built and shipped: languages, tools, CI/CD, testing, code review and how teams work.',
  security: 'Flaws, breaches, attacks and the fixes for them.',
  regulation: 'Laws, rulings and policy that shape tech.',
  other: 'Tech news that fits no topic above.',
  exploited: 'Flaws under attack now, and software compromised through its supply chain.',
  tracked: 'The CVEs you follow.',
  stack: 'Security stories about the vendors and products you run.',
};
const READING_ROWS = [
  ['r', 'Pick up where you left off', 'A story you leave partway opens at the paragraph you reached, and its audio where it stopped.'],
  ['l', 'Open links in the reader', 'Links in an article open in Upshot’s reader. When this is off, they open in a new tab.'],
  ['v', 'Mark your last visit', 'Draws a line under the stories that arrived since your last visit.'],
  ['p', 'Load stories ahead', 'The next few unread stories load in the background, so they open instantly. Turn this off to save data.'],
];
let settingsAt = 'appearance', feedPublishers = [], sources = [];
const SOURCE_AS = { 'Anthropic (community feed)': ['Anthropic'], 'Hacker News 300+': ['Hacker News', '300+ points'] };  // a feed's name as a reader would say it, and what's read of it
const stHead = k => `<h3 class="st-title">${SETTINGS.find(x => x[0] === k)[1]}</h3>`;  // the section's name; the list beside it has the icons
const switchRow = (attr, on, name, line, mark = '', cls = '') => `<button class="st-row${cls}" type="button" role="switch" ${attr} aria-checked="${on}">${mark}<div><b>${name}</b><small>${line}</small></div><span class="switch" aria-hidden="true"></span></button>`;
const chipList = (words, kind) => words.map(w => `<span class="stack-chip">${esc(w)}<button type="button" data-unmute="${kind}" data-w="${esc(w)}" aria-label="Unmute ${esc(w)}" title="Unmute ${esc(w)}">×</button></span>`).join('');
const pickField = (kind, hint) => `<form class="stack-add" data-mute="${kind}"><div class="stack-field"><input type="text" maxlength="80" autocomplete="off" spellcheck="false" placeholder="${hint}" aria-label="${hint}"
  role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="pick-${kind}"><ul class="stack-suggest" id="pick-${kind}" role="listbox" hidden></ul></div></form>`;
// A section is its title, then groups: a small label, rows on a card (as the list's stories sit on cards), and a note
// under it where one is needed, after Apple's grouped settings and Kagi News's labeled groups.
const group = (label, body, note = '') => `<section class="st-set">${label ? `<h4 class="st-label">${label}</h4>` : ''}<div class="st-group">${body}</div>${note ? `<p class="st-note">${note}</p>` : ''}</section>`;
const ctlRow = (name, line, control) => `<div class="st-row"><div><b>${name}</b>${line ? `<small>${line}</small>` : ''}</div>${control}</div>`;
const seg = (label, attr, values, on, text) => `<div class="st-seg" role="group" aria-label="${label}">${values.map(v => `<button type="button" ${attr}="${v}" aria-pressed="${on(v)}"${text(v).label ? ` aria-label="${text(v).label}" title="${text(v).label}"` : ''}>${text(v).html}</button>`).join('')}</div>`;
function settingsPane(k) {
  if (k === 'appearance') return stHead(k)
    + group('', ctlRow('Theme', 'Follows this device, or stays light or dark.', `<div class="fmt-themes" role="group" aria-label="Theme">${$('fmt-themes').innerHTML}</div>`))
    + group('Articles', `<div class="st-row st-block"><b>Typeface</b><small>For articles and the Weekly Upshot.</small>${FACE_GROUPS.map(([kind, keys]) =>
        `<div class="st-faces"><span class="st-kind">${kind}</span><div class="fmt-fonts" role="group" aria-label="${kind}">${keys.map(f => $('format-pop').querySelector(`[data-font="${f}"]`).outerHTML.replace('System serif', 'System')).join('')}</div></div>`).join('')}</div>`
      + ctlRow('Text size', 'Applies to this device only.', seg('Text size', 'data-size', [0, 1, 2, 3], n => n === textSize, n => ({ html: 'A', label: SIZES[n][0].toUpperCase() + SIZES[n].slice(1) })))
      + switchRow('data-st="fluid"', !!fluid, 'Fluid width', 'Articles fill the reader on wider screens. Applies to this device only.'));
  if (k === 'topics') {
    const row = (c, mark) => switchRow(`data-off="${c}"`, !off.has(c), NAMES[c], TOPIC_LINES[c], `<span class="f-mark" aria-hidden="true">${mark}</span>`);
    return stHead(k) + '<p class="st-intro">Turn off a topic to leave it out of your lists, Essentials and the Weekly Upshot. Search still finds its stories, marked as hidden.</p>'
      + group('Topics', Object.keys(CATS).map(c => row(c, topicMark(c))).join(''))
      + group('Security’s lists', SEC_LISTS.map(l => row(l, MARKS[l])).join(''), 'These stay in the sidebar when Security is off.');
  }
  // The purpose first, as Kagi News's Filters opens, then headings that read on into their chips ("Headlines that
  // mention crypto"), not names for what's stored.
  if (k === 'filters') return stHead(k)
    + '<p class="st-intro">Filter out stories by what their headline says or who published them. Search still finds them, marked as muted.</p>'
    + group('Headlines that mention', `<div class="st-chips" data-chips="word">${chipList(mutedWords, 'word')}</div>${pickField('word', 'Type any word or phrase')}`)
    + group('Stories from', `<div class="st-chips" data-chips="pub">${chipList(mutedPubs, 'pub')}</div>${pickField('pub', 'Add a publisher')}`);
  if (k === 'reading') {
    const read = c => { const [, name, line] = READING_ROWS.find(x => x[0] === c); return switchRow(`data-read="${c}"`, reads(c), name, line); };
    return stHead(k)
      + group('Lists', switchRow('data-st="hideRead"', hideRead, 'Hide read stories', 'Lists show only what you haven’t read. Read later keeps everything.') + read('v'))
      + group('Reader', read('r') + read('l') + read('p'))
      + group('Listen', ctlRow('Speed', 'How fast stories and the Weekly Upshot are read aloud.', seg('Listen speed', 'data-rate', RATES, r => r === listenRate, r => ({ html: `${r}×` }))));
  }
  if (k === 'sync') return stHead(k) + '<div id="sync-slot"></div>';  // the sync sheet goes in (showSetting), with groups of its own
  if (k === 'feeds') return stHead(k)
    + group('', FEEDS.map(([path, name, line]) => ctlRow(name, line, `<button type="button" class="st-btn" data-feed="${path}">Copy link</button>`)).join(''),
      'Add these to a feed reader to follow Upshot there. Exposure has its own feed, linked from its list.');
  if (k === 'sources') return stHead(k)
    + '<p class="st-intro">Upshot checks these every hour and keeps only the stories worth your time.</p>'
    + group('', `<div class="src-list">${sources.map(s => { const [name, note] = SOURCE_AS[s.name] || [s.name]; return `<a class="src-row" href="${esc(s.url)}" target="_blank" rel="noopener">${iconHtml(s.name)}<span class="src-name">${esc(name)}${note ? `<small>${note}</small>` : ''}</span></a>`; }).join('')}</div>`);
  return '';  // About: the colophon, drawn as an element (aboutPage)
}
// From the header's button, a phone starts at the list of sections; asked for one (Read later's note, a scanned code), any
// screen opens at it.
function openSettings(k) {
  const asked = k !== undefined;
  k ??= settingsAt;
  settingsAt = k;
  $('settings-nav').innerHTML = SETTINGS.map(([key, name, icon]) => `<button class="filter-btn" type="button" data-st-go="${key}"><span class="f-mark" aria-hidden="true">${icon}</span><span class="f-name">${name}</span><svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg></button>`).join('');
  if (!$('settings').open) $('settings').showModal();
  if (phone.matches && !asked) { showSetting(k, false); settingsList(); }  // the list, with the last section drawn behind it for a swipe forward
  else showSetting(k);
}
// One section's rows. On a phone, the section takes the screen and its name the header; the back arrow returns to the list.
function showSetting(k, focus = true) {
  // The section showing already: as it is, not drawn again (which would lose the sync sheet's news and its place).
  const shown = settingsAt === k && $('settings-main').childElementCount > 0;
  settingsAt = k;
  for (const b of $('settings-nav').children) { const on = b.dataset.stGo === k; b.classList.toggle('active', on); b.setAttribute('aria-current', on ? 'true' : 'false'); }
  const main = $('settings-main');
  if (shown) {
    if (phone.matches) { $('settings').dataset.view = 'pane'; retitle(SETTINGS.find(x => x[0] === k)[1]); }
    return;
  }
  parkSync();
  main.innerHTML = settingsPane(k);
  if (k === 'sync') { $('sync-slot').append($('sync')); renderSync(); catchUp(); }
  if (k === 'about') {
    const page = aboutPage();
    page.querySelector('.c-wrap').insertAdjacentHTML('beforeend', `<p class="c-small"><a href="https://github.com/davelevine/upshot" target="_blank" rel="noopener">Source on GitHub${EXT_MARK.replace('viewBox="0 0 24 24"', 'viewBox="6 6 12 12"')}</a></p>`);
    main.append(page);
  }
  main.scrollTop = 0;
  drawSettings();
  if (!phone.matches && $('settings').open) main.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 150, easing: 'ease-out' });  // a fade in place: content that moves as it arrives reads as a bounce
  if (phone.matches) { $('settings').dataset.view = 'pane'; retitle(SETTINGS.find(x => x[0] === k)[1]); }
  if (focus && k !== 'sync') (phone.matches ? main : $('settings-nav').querySelector('.active')).focus({ preventScroll: true });  // the sync sheet places its own
}
// The sync sheet back to its parking place, out of the way of a section redrawn over it.
const parkSync = () => { clearTimeout(linkTimer); if ($('sync').parentNode !== $('sync-park')) $('sync-park').append($('sync')); };
// A phone's header names where it is: the new name fades in as the page slides, as the app's header does.
// A phone's header names where it is: the section's name crossfades with "Settings" as the page slides (CSS, --sp).
const retitle = name => {
  const pane = name !== 'Settings';
  if (pane) $('settings-section').textContent = name;
  $('settings-title').querySelector('.st-t-list').setAttribute('aria-hidden', String(pane));
  $('settings-section').setAttribute('aria-hidden', String(!pane));
};
const settingsList = () => { $('settings').dataset.view = 'list'; retitle('Settings'); $('settings-nav').querySelector(`[data-st-go="${settingsAt}"]`)?.focus(); };
// The controls showing take the current values, whichever place changed them.
function drawSettings() {
  const main = $('settings-main');
  if (!main || !$('settings').open) return;
  const pressed = (sel, on) => main.querySelectorAll(sel).forEach(b => b.setAttribute('aria-pressed', String(on(b))));
  pressed('[data-font]', b => b.dataset.font === font);
  pressed('[data-size]', b => +b.dataset.size === textSize);
  pressed('[data-rate]', b => +b.dataset.rate === listenRate);
  markTheme();
  main.querySelector('[data-st="fluid"]')?.setAttribute('aria-checked', String(!!fluid));
  main.querySelector('[data-st="hideRead"]')?.setAttribute('aria-checked', String(hideRead));
  main.querySelectorAll('[data-off]').forEach(b => b.setAttribute('aria-checked', String(!off.has(b.dataset.off))));
  main.querySelectorAll('[data-read]').forEach(b => b.setAttribute('aria-checked', String(reads(b.dataset.read))));
  const chips = main.querySelector('[data-chips="word"]'); if (chips) chips.innerHTML = chipList(mutedWords, 'word');
  const pubs = main.querySelector('[data-chips="pub"]'); if (pubs) pubs.innerHTML = chipList(mutedPubs, 'pub');
}
// What Settings changed reaches every list, count and open edition's next drawing.
const settingsChanged = () => { renderFilters(); renderItems(true); drawSettings(); };
function setOff(set, fromSync = false) {
  off = set;
  localStorage.setItem('off', offValue(off));
  settingsChanged();
  if (!fromSync) notePref('off');
}
function setReadingOff(v, fromSync = false) {
  readingOff = v;
  localStorage.setItem('readingOff', v);
  settingsChanged();
  if (!fromSync) notePref('reading');
}
function setMutes(words, pubs, fromSync = false) {
  mutedWords = words; mutedPubs = pubs;
  if (!fromSync) { muteAt = Date.now(); loadSync(); mutedWords = words; mutedPubs = pubs; if (syncOn) mutePending = true; }
  saveMute();
  settingsChanged();
  if (!fromSync && syncOn) queuePush();
}
// Pick lists, as Exposure's: words from the headlines and publishers, each with how many stories it has, most first; a
// word not in any headline goes in as typed. Publishers come only from the list.
function pickOptions(kind, q) {
  const ql = q.trim().toLowerCase(), n = c => `${c} ${plural(c, 'story', 'stories')}`;
  const by = new Map();
  if (kind === 'pub') {  // every feed's publisher, those with stories now first
    for (const p of [...feedPublishers, ...items.map(i => i.publisher)]) by.set(p, 0);
    for (const i of items) by.set(i.publisher, by.get(i.publisher) + 1);
    return [...by].filter(([p]) => !mutedPubs.includes(p) && (!ql || startsWord(p.toLowerCase(), ql)))
      .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([v, c]) => ({ v, meta: c ? n(c) : 'None now' }));
  }
  // Words: before typing, those in the most headlines now; typing, those that start so, then the words as typed.
  for (const i of items) for (const w of new Set((i.title.match(/[\p{L}\p{N}][\p{L}\p{N}'’.+#-]*[\p{L}\p{N}+#]|[\p{L}\p{N}]/gu) || [])
    .filter(w => (ql ? w.toLowerCase().startsWith(ql) : w.length > 2 && !STOP.has(w.toLowerCase()) && !/^\d/.test(w))))) {
    const e = by.get(w.toLowerCase()) || { v: w, c: 0 }; e.c++; by.set(w.toLowerCase(), e);
  }
  const list = [...by.values()].filter(e => !mutedWords.some(m => m.toLowerCase() === e.v.toLowerCase())).sort((a, b) => b.c - a.c).slice(0, ql ? 6 : 12).map(e => ({ v: e.v, meta: n(e.c) }));
  if (ql && !list.some(e => e.v.toLowerCase() === ql)) list.push({ v: q.trim(), label: `Mute “${esc(q.trim())}”`, meta: '' });
  return list;
}
function showPicks(input) {
  const kind = input.closest('[data-mute]').dataset.mute, ul = $(`pick-${kind}`), q = input.value, ql = q.trim().toLowerCase();
  const list = pickOptions(kind, q);
  // Words: a few suggestions, said to be suggestions, and that any word works (a short list reads as the only choices).
  const head = ql ? '' : `<li class="head" role="presentation">${kind === 'pub' ? 'Every publisher in the feeds' : 'Suggestions: in the most headlines now'}</li>`;
  const foot = ql || kind === 'pub' ? '' : '<li class="head foot" role="presentation">Or type any word or phrase to filter it out.</li>';
  ul.innerHTML = head + list.map((x, k) => {
    const name = x.label || (ql && x.v.toLowerCase().startsWith(ql) ? `<b>${esc(x.v.slice(0, ql.length))}</b>${esc(x.v.slice(ql.length))}` : esc(x.v));
    return `<li role="option" id="pick-${kind}-${k}" data-v="${esc(x.v)}" aria-selected="${k === 0}"${x.label ? ' class="keyword"' : ''}><span class="nm">${name}</span><span class="meta">${x.meta}</span></li>`;
  }).join('') + foot;
  ul.hidden = !list.length;
  input.setAttribute('aria-expanded', String(!!list.length));
  list.length ? input.setAttribute('aria-activedescendant', `pick-${kind}-0`) : input.removeAttribute('aria-activedescendant');
}
const MAX_MUTES = 50;  // of each, as sync allows
function pickMute(kind, v) {
  if (!v) return;
  const input = $('settings-main').querySelector(`[data-mute="${kind}"] input`);
  $(`pick-${kind}`).hidden = true; input.setAttribute('aria-expanded', 'false');  // closed after a pick, as Exposure's is
  // Sync refuses more (MAX_MUTES in sync/account.js), and with them the marks and saves sent alongside.
  if ((kind === 'word' ? mutedWords : mutedPubs).length >= MAX_MUTES) return say(`Mute up to ${MAX_MUTES} ${kind === 'word' ? 'words' : 'publishers'}: unmute one to add another`);
  if (kind === 'word') setMutes([...mutedWords, v], mutedPubs); else setMutes(mutedWords, [...mutedPubs, v]);
  input.value = '';
  $('status').textContent = `Muted ${v}`;
}
$('menu-btn').onclick = () => openSettings();
$('settings-back').onclick = settingsList;
// Closing plays the way out (a fade, or on a phone the page sliding back right), then closes: the ✕, Esc and the backdrop
// all come here. A browser that runs no animation closes at once.
function closeSettings() {
  const d = $('settings');
  if (!d.open || d.classList.contains('closing')) return;
  d.classList.add('closing');
  d.style.animation = '';  // a swipe that brought it back held its way in
  settingsBack = document.body.classList.contains('home');
  // Whichever comes first, the way out ending or a timer in case none runs, closes it and cancels the other: a listener left
  // behind would close the window the next time it finished opening.
  const ended = e => { if (e.target === d) done(); };
  const done = () => { clearTimeout(t); d.removeEventListener('animationend', ended); if (!d.classList.contains('closing')) return; d.classList.remove('closing'); d.close(); d.style.transform = ''; };
  const t = setTimeout(done, 500);
  d.addEventListener('animationend', ended);
}
$('settings-close').onclick = closeSettings;
// Phone swipes, as the app's pages have them: the page follows the finger, and past a third of the way, or on a flick, it
// goes; otherwise it springs back. In a section, right goes back to the list; on the list, left goes forward into the
// section last open and right closes Settings, sliding out as it does.
let stPan = null;
$('settings').addEventListener('touchstart', e => {
  const t = e.touches[0];
  stPan = phone.matches && !e.target.closest('input, .stack-suggest') ? { x: t.screenX, y: t.screenY, lx: t.screenX, lt: performance.now(), v: 0, mode: null } : null;
}, { passive: true });
$('settings').addEventListener('touchmove', e => {
  if (!stPan) return;
  const d = $('settings'), t = e.touches[0], dx = t.screenX - stPan.x, dy = t.screenY - stPan.y, w = innerWidth;
  if (!stPan.mode) {
    if (Math.hypot(dx, dy) < 10) return;
    if (Math.abs(dy) > Math.abs(dx)) { stPan = null; return; }  // a scroll
    const pane = d.dataset.view === 'pane';
    stPan.mode = pane ? (dx > 0 ? 'back' : null) : dx > 0 ? 'close' : $('settings-main').childElementCount ? 'forward' : null;
    if (!stPan.mode) { stPan = null; return; }
    if (stPan.mode === 'forward') $('settings-section').textContent = SETTINGS.find(x => x[0] === settingsAt)[1];  // the name it's heading to
    d.classList.add('swiping');
  }
  e.preventDefault();  // sideways now: the page moves, not the rows
  const now = performance.now();
  if (now > stPan.lt) stPan.v = 0.6 * stPan.v + 0.4 * (t.screenX - stPan.lx) / (now - stPan.lt);
  stPan.lx = t.screenX; stPan.lt = now;
  const main = $('settings-main'), nav = $('settings-nav');
  if (stPan.mode === 'close') d.style.transform = `translateX(${Math.max(0, dx)}px)`;
  else {
    const p = stPan.mode === 'back' ? Math.min(1, Math.max(0, dx / w)) : Math.min(1, Math.max(0, 1 + dx / w));  // how much of the list shows
    Object.assign(main.style, { transform: `translateX(${p * 100}%)`, visibility: 'visible' });
    Object.assign(nav.style, { transform: `translateX(${-25 * (1 - p)}%)`, opacity: String(p), visibility: 'visible' });
    d.style.setProperty('--sp', String(1 - p));
  }
}, { passive: false });
function stSettle(go) {
  const d = $('settings'), mode = stPan.mode;
  stPan = null;
  d.classList.remove('swiping');  // from here it animates to where it settles
  if (mode === 'close') { if (go) closeSettings(); else d.style.transform = ''; return; }
  for (const el of [$('settings-main'), $('settings-nav')]) el.style.transform = el.style.opacity = el.style.visibility = '';
  d.style.removeProperty('--sp');  // the titles ease the rest of the way from where the finger left them
  if (!go) return;
  if (mode === 'back') settingsList(); else showSetting(settingsAt, false);
}
$('settings').addEventListener('touchend', e => {
  if (!stPan?.mode) { stPan = null; return; }
  const dx = e.changedTouches[0].screenX - stPan.x, v = stPan.v;
  stSettle(Math.abs(dx) > innerWidth / 3 || Math.abs(v) > 0.4 && Math.sign(v) === Math.sign(dx));
}, { passive: true });
$('settings').addEventListener('touchcancel', () => { if (stPan?.mode) stSettle(false); stPan = null; });
$('settings').addEventListener('close', () => { parkSync(); $('settings-main').replaceChildren(); });
$('settings').addEventListener('click', e => {
  const t = e.target;
  const go = t.closest('[data-st-go]'); if (go) return showSetting(go.dataset.stGo);
  const theme = t.closest('[data-pick]'); if (theme) { pickTheme(theme.dataset.pick); notePref('theme'); return; }
  const f = t.closest('[data-font]'); if (f) return setFont(f.dataset.font);
  const z = t.closest('[data-size]'); if (z) return setTextSize(+z.dataset.size);
  const r = t.closest('[data-rate]'); if (r) return setListenRate(+r.dataset.rate);
  const st = t.closest('[data-st]'); if (st) return st.dataset.st === 'fluid' ? setFluid(!fluid) : setHideRead(!hideRead);
  const o = t.closest('[data-off]'); if (o) { const k = o.dataset.off, next = new Set(off); next.has(k) ? next.delete(k) : next.add(k); return setOff(next); }
  const rd = t.closest('[data-read]'); if (rd) { const c = rd.dataset.read; return setReadingOff(readingOff.includes(c) ? readingOff.replace(c, '') : readingOff + c); }
  const un = t.closest('[data-unmute]'); if (un) { const w = un.dataset.w; $('status').textContent = `Unmuted ${w}`; return un.dataset.unmute === 'word' ? setMutes(mutedWords.filter(x => x !== w), mutedPubs) : setMutes(mutedWords, mutedPubs.filter(x => x !== w)); }
  const li = t.closest('[data-mute] li[data-v]'); if (li) return pickMute(li.closest('[data-mute]').dataset.mute, li.dataset.v);
  const fd = t.closest('[data-feed]'); if (fd) {
    const url = new URL(fd.dataset.feed, location.href).href;
    (navigator.clipboard ? navigator.clipboard.writeText(url) : Promise.reject()).then(() => { sayQuietly('Feed link copied'); showCopied(fd); }, () => {
      const row = fd.closest('.st-row');  // the browser won't: the link in a field under its name, selected, to copy by hand
      if (!row.querySelector('.st-url')) row.querySelector('div').insertAdjacentHTML('beforeend', `<input class="st-url" readonly aria-label="${esc(row.querySelector('b').textContent)} feed link" value="${esc(url)}">`);
      const f = row.querySelector('.st-url'); f.focus(); f.select(); say('Copy the feed link from the field');
    });
  }
});
$('settings').addEventListener('pointerdown', e => { if (e.target.closest('[data-mute] li')) e.preventDefault(); });  // the field keeps focus
$('settings').addEventListener('input', e => { if (e.target.matches('[data-mute] input')) showPicks(e.target); });
$('settings').addEventListener('focusin', e => { if (e.target.matches('[data-mute] input')) showPicks(e.target); });
$('settings').addEventListener('focusout', e => { if (e.target.matches('[data-mute] input')) { const ul = e.target.closest('[data-mute]').querySelector('ul'); ul.hidden = true; e.target.setAttribute('aria-expanded', 'false'); } });
$('settings').addEventListener('submit', e => { if (e.target.matches('[data-mute]')) e.preventDefault(); });  // a pick list's Enter; the ✕'s method=dialog form still closes
$('settings').addEventListener('keydown', e => {
  const input = e.target.closest('[data-mute] input');
  if (!input) return;
  const form = input.closest('[data-mute]'), ul = form.querySelector('ul'), opts = [...ul.querySelectorAll('[role="option"]')];
  const at = opts.findIndex(li => li.getAttribute('aria-selected') === 'true');
  if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && ul.hidden) return showPicks(input);  // the list again, after a pick closed it
  if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && opts.length) {
    e.preventDefault();
    const n = (at + (e.key === 'ArrowDown' ? 1 : -1) + opts.length) % opts.length;
    opts.forEach((li, k) => li.setAttribute('aria-selected', String(k === n)));
    input.setAttribute('aria-activedescendant', opts[n].id); opts[n].scrollIntoView({ block: 'nearest' });
  } else if (e.key === 'Enter') {
    e.preventDefault();
    if (!ul.hidden && opts[at]) pickMute(form.dataset.mute, opts[at].dataset.v);
  } else if (e.key === 'Escape' && !ul.hidden) {
    e.preventDefault(); e.stopPropagation();  // closes the list, not Settings
    ul.hidden = true; input.setAttribute('aria-expanded', 'false');
  }
});
// Esc in a phone's section goes back to the list of sections first, as its back arrow does.
$('settings').addEventListener('cancel', e => { e.preventDefault(); phone.matches && $('settings').dataset.view === 'pane' ? settingsList() : closeSettings(); });

// ---- Newcomers ----------------------------------------------------------------------------------------------------------
// A first visit's welcome: the empty reader pane shows it in place of the mark, and a phone shows it as a sheet, until a
// story opens or the sheet is closed. Three lists the news fills say what they hold: in the empty pane, or on a phone
// in a line at the list's end. About opens in the reader as an edition does, at /about.
const EXPLAIN = {
  essentials: 'Five stories from the last seven days most worth knowing, picked again each morning, each with what to do about it.',
  exploited: 'Flaws attackers are using now, and software compromised through its supply chain. Each story says whether a patch is out.',
  weekly: 'Every Monday, the week before in a few minutes: the upshot, then a short section per topic, every line linked to its stories.',
  tracked: 'The CVEs you follow, from a CVE’s page or a story’s menu. One turns unread when an advisory, exploit code or a new story appears.',
  stack: 'Security stories about the vendors and products you run, narrowed by filters such as Exploited or CVSS 9+.',
};
// The lists whose names don't explain them; Tracked and Exposure only once set, since empty, their own lists say what they are.
const explains = f => Object.hasOwn(EXPLAIN, f) && (f === 'tracked' ? trackedIds().length > 0 : f === 'stack' ? stackSet() : true);
// A phone's list says it at its end, in the footer, under the end's message: shown even where there's no message, as on
// the Weekly list, but not under a search's results.
const endLine = () => phone.matches && !query && explains(filter);
// The footer shows where something's said at the list's end, or, at its real end, for that line. Kept, so crossing 640px
// shows or hides it at once (phone's change), without drawing the list again.
let endSaid = false, atEnd = false;
function syncEnd(said = endSaid, end = atEnd) {
  [endSaid, atEnd] = [said, end];
  $('end').hidden = !said && !(end && endLine());
}
// A colophon, as About is: the header's wordmark, the tagline, what Upshot does, and under a short rule, three lists to start with.
const welcomeBody = () => `<div class="c-wrap"><div class="c-mark"></div>
<p>The week’s tech news, minus the noise.</p>
<p>Every hour, Upshot reads <button type="button" class="c-link" data-sources>a curated list of feeds</button> on AI, security, infrastructure, engineering and regulation, and keeps only what’s worth your time: a dozen stories on a big day, a few on a quiet one.</p>
<hr class="c-rule">
<p class="c-small">Start with <a href="/?topic=essentials" data-go="essentials">Essentials</a>, <a href="/?topic=weekly" data-go="weekly">the Weekly Upshot</a> or <a href="/?topic=exploited" data-go="exploited">Exploited</a>.</p></div>`;
const addMark = el => el.querySelector('.c-mark').append(document.querySelector('.logo svg').cloneNode(true));  // the header's wordmark
// The pane's welcome or list, drawn again only when it changes, so a redraw of the sidebar leaves a focused row alone.
function syncIntro() {
  const key = localStorage.getItem('welcome') ? 'welcome' : explains(filter) ? filter : '';
  const pane = $('pane-intro');
  if (pane.dataset.k !== key) {
    pane.dataset.k = key;
    pane.innerHTML = key === 'welcome' ? welcomeBody()
      : key ? `<div class="c-wrap"><div class="c-ico" aria-hidden="true">${MARKS[key]}</div><h2 class="c-name">${label(key)}</h2><p class="c-line">${EXPLAIN[key]}</p></div>` : '';
    if (key === 'welcome') addMark(pane);
  }
  // The line at a phone's list's end (endLine; the footer shows it only there).
  const line = $('end-line'), f = explains(filter) ? filter : '';
  if (line.dataset.f === f) return;
  line.dataset.f = f;
  line.hidden = !f;
  line.innerHTML = f ? `<div class="c-ico" aria-hidden="true">${MARKS[f]}</div><p>${EXPLAIN[f]}</p>` : '';
}
// The phone's sheet, a modal dialog: Start reading, Esc or a list closes it, for good.
function showWelcome() {
  const sheet = $('welcome-sheet');
  sheet.innerHTML = `${welcomeBody()}<div class="welcome-cta"><button type="button" class="start-btn" id="start-reading">Start reading</button></div>`;
  addMark(sheet);
  $('start-reading').onclick = () => sheet.close();
  sheet.showModal();
  sheet.focus();  // the sheet, not its first link, which would show a ring
}
$('welcome-sheet').addEventListener('close', () => { localStorage.removeItem('welcome'); syncIntro(); });
// Before the stories arrive, so a first visit never sees the mark first; not when the address names a page (a shared
// story, say), which would show the welcome and then swap it for the page. The list's name, too, from the history entry
// or the address, so a reload in Security never reads "All" first.
if (!/^\/(read|cve|week)\/|^\/about$/.test(location.pathname)) syncIntro();
{ const f = history.state?.f ?? new URLSearchParams(location.search).get('topic'); $('list-label').textContent = label(Object.hasOwn(NAMES, f ?? '') ? f : 'all'); }

function aboutPage() {
  const page = Object.assign(document.createElement('div'), { className: 'about-page' });
  page.innerHTML = `<div class="about"><div class="c-wrap">
<div class="c-mark"></div>
<p>The week’s tech news, minus the noise.</p>
<p>Every hour, stories from <button type="button" class="c-link" data-sources>trusted sources</button> are read, and only those that count are kept. Each is summed up with why it matters and what to do.</p>
<p>The Weekly Upshot recaps the whole week in a few minutes.</p>
<hr class="c-rule">
<p class="c-small">Updated hourly. A new edition every Monday.</p>
</div></div>`;
  addMark(page);
  return page;
}
document.addEventListener('click', e => { if (e.target.closest('[data-sources]')) $('settings').open ? showSetting('sources') : openSettings('sources'); });
const openAbout = opts => openReader({ url: ABOUT, title: 'About Upshot', about: true }, opts);
document.addEventListener('click', e => {
  if (!e.target.closest('a[href="/about"]') || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  openAbout();
});
