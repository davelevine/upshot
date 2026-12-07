// Exposure's matching, shared by the page (loaded before app.js) and the Worker's feed (worker.js imports it): one rule, so
// a count in the menu, the list and the feed always agree. Sets globalThis.Stack.
//
// A stack is { terms, not, signals }. A security story (or a flagged one) is in it when a term, or one of its aliases, is a
// whole word or phrase of its headline or of a product one of its CVEs affects; none of `not` is; and every signal holds
// for one of its CVEs (Exploited also for the story's own flag). With no terms, every security story is a candidate. A word
// in the summary is too often incidental ("PHP execution" in a WordPress plugin's flaw), so only the headline counts.
(() => {
  const WORD_CH = /[\p{L}\p{N}]/u;
  // Found, with no letter or digit either side; both lowercased. One shared pattern checks the edges, so no pattern is
  // compiled per name.
  function hasWord(text, term) {
    if (!term) return false;
    for (let k = text.indexOf(term); k >= 0; k = text.indexOf(term, k + 1))
      if ((k === 0 || !WORD_CH.test(text[k - 1])) && (k + term.length === text.length || !WORD_CH.test(text[k + term.length]))) return true;
    return false;
  }
  const DAY = 864e5, FRESH_DAYS = 7;
  const fresh = (day, story, now) => !!day && day > story.date && now - Date.parse(day) < FRESH_DAYS * DAY;
  // Each signal: its chip, how it reads in the stack's sentence, and its test over the story's CVE summaries. CVSS and EPSS
  // thresholds are groups: one of each at a time.
  const SIGNALS = {
    exploited: { name: 'Exploited', says: 'exploited', hint: 'On CISA’s list or under attack', test: (i, cs) => !!i.exploited || cs.some(c => c.kev || c.exploitation === 'active') },
    poc: { name: 'Proof of concept', says: 'with proof of concept', hint: 'Public exploit code', test: (i, cs) => cs.some(c => c.poc) },
    ransomware: { name: 'Ransomware', says: 'used in ransomware', hint: 'Used by ransomware groups, per CISA', test: (i, cs) => cs.some(c => c.kev?.ransomware) },
    trending: { name: 'Trending', says: 'trending', hint: 'More coverage or a jump in EPSS this week', test: (i, cs) => cs.some(c => c.trending) },
    cvss9: { name: 'CVSS 9+', says: 'CVSS 9+', group: 'cvss', menu: 'Critical (9.0 or higher)', test: (i, cs) => cs.some(c => c.cvss?.score >= 9) },
    cvss7: { name: 'CVSS 7+', says: 'CVSS 7+', group: 'cvss', menu: 'High or critical (7.0 or higher)', test: (i, cs) => cs.some(c => c.cvss?.score >= 7) },
    epss50: { name: 'EPSS 50%+', says: 'EPSS 50%+', group: 'epss', menu: '50% or higher', test: (i, cs) => cs.some(c => c.epss?.score >= 0.5) },
    epss10: { name: 'EPSS 10%+', says: 'EPSS 10%+', group: 'epss', menu: '10% or higher', test: (i, cs) => cs.some(c => c.epss?.score >= 0.1) },
    epss1: { name: 'EPSS 1%+', says: 'EPSS 1%+', group: 'epss', menu: '1% or higher', test: (i, cs) => cs.some(c => c.epss?.score >= 0.01) },
  };
  const isSignal = k => Object.hasOwn(SIGNALS, k);  // never a key every object has ("constructor")
  // Presets: signal sets added in one go.
  const PRESETS = [
    { key: 'act', name: 'Act now', says: 'Exploited, CVSS 9+', signals: ['exploited', 'cvss9'] },
    { key: 'watch', name: 'Exploit likely', says: 'Exploit code, EPSS 10%+', signals: ['poc', 'epss10'] },
  ];
  // An alias table, { canonical: [alias, ...] }, as a lookup from any spelling to all of its group's.
  function aliasIndex(aliases = {}) {
    const ix = new Map();
    for (const [canon, alts] of Object.entries(aliases)) {
      const group = [canon, ...alts].map(s => s.toLowerCase());
      for (const s of group) ix.set(s, [...new Set([...(ix.get(s) || []), ...group])]);
    }
    return ix;
  }
  const spellings = (term, ix) => ix?.get(term.toLowerCase()) || [term.toLowerCase()];
  // What a term is matched against: the headline and the story's CVEs' products, one per line (a line break is a word edge,
  // so no term spans two), lowercased; with the products alone, for saying where a term matched.
  function hay(i, cs) {
    const sys = cs.flatMap(c => c.sys || []);
    return { all: [i.title, ...sys].join('\n').toLowerCase(), title: i.title.toLowerCase(), cs };
  }
  const security = i => i.category === 'security' || !!i.exploited;
  const hits = (h, term, ix) => spellings(term, ix).some(s => hasWord(h.all, s));
  // The terms of `terms` the story matches.
  const matched = (h, terms, ix) => terms.filter(t => hits(h, t, ix));
  function matches(i, cs, stack, ix, h = hay(i, cs)) {
    if (!security(i)) return false;
    if (stack.terms.length && !matched(h, stack.terms, ix).length) return false;
    if ((stack.not || []).some(t => hits(h, t, ix))) return false;
    return (stack.signals || []).every(k => isSignal(k) && SIGNALS[k].test(i, cs));
  }
  // Why a story matched a term, when its headline doesn't say: the product its CVE affects, short, as people name it, and,
  // when that product only carries another vendor's flawed software, which: { product, via, full }, or null. Short is
  // without the vendor (the reader named it) or NVD's "Firmware", and up to the first word with a number, the model
  // family ("SIMATIC S7-1500 CPU 1518-4 PN/DP MFP" is "SIMATIC S7-1500"); `full` is the whole name.
  const short = name => { const w = name.replace(/\s+firmware$/i, '').split(' '), k = w.findIndex(t => /\d/.test(t)); return (k >= 0 ? w.slice(0, k + 1) : w).join(' '); };
  const sayProduct = (vendor, product) => short(product || vendor);
  function why(h, term, ix) {
    const ss = spellings(term, ix), says = (text, name) => hasWord(text.toLowerCase(), name.toLowerCase());
    if (ss.some(s => hasWord(h.title, s))) return null;
    for (const c of h.cs) {
      const entries = (c.sys || []).map(n => n.split(' / '));
      const hit = entries.find(([v, p = '']) => ss.some(s => hasWord(v.toLowerCase(), s) || hasWord(p.toLowerCase(), s)));
      if (!hit) continue;
      const [vendor, product = ''] = hit, others = entries.filter(([v]) => v.toLowerCase() !== vendor.toLowerCase());
      // Another vendor's flaw: the CVE's name, or the headline, names that vendor or product and not this one.
      const named = text => others.find(([v, p = '']) => says(text, v) || (p && says(text, p)));
      const own = [c.name || '', h.title].some(text => says(text, vendor));
      const from = !own && (named(c.name || '') || named(h.title));
      return { product: sayProduct(vendor, product), via: from ? sayProduct(from[0], from[1]) : '', full: `${vendor} ${product.replace(/\s+firmware$/i, '')}`.trim() };
    }
    return null;
  }
  // An escalation since the story came out, in the last week: CISA listing the flaw, or exploit code appearing.
  function escalation(i, cs, now = Date.now()) {
    if (cs.some(c => fresh(c.kev?.added, i, now))) return 'Now exploited';
    if (cs.some(c => fresh(c.poc, i, now))) return 'Exploit code out';
    return '';
  }
  // A stack as a query string and back, for the feed's address: each name, exclusion and signal its own t, x or s, so a
  // name with a comma stays one; at most 50 of each and 80 characters a name, as the page and sync allow, each once.
  const MAX = 50, MAX_TERM = 80;
  const toQuery = st => { const q = new URLSearchParams();
    for (const [k, list] of [['t', st.terms], ['x', st.not || []], ['s', st.signals || []]]) for (const v of list) q.append(k, v);
    return q.toString(); };
  const fromQuery = query => { const q = new URLSearchParams(query);
    const list = k => { const seen = new Set(); return q.getAll(k).map(v => v.trim().replace(/\s+/g, ' ').slice(0, MAX_TERM)).filter(v => v && !seen.has(v.toLowerCase()) && seen.add(v.toLowerCase())).slice(0, MAX); };
    return { terms: list('t'), not: list('x'), signals: list('s').filter(isSignal) }; };
  globalThis.Stack = { hasWord, SIGNALS, isSignal, MAX, MAX_TERM, PRESETS, aliasIndex, hay, security, matched, matches, why, escalation, toQuery, fromQuery };
})();
