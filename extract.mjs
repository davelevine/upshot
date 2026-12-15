// Pulls each story's article during the build and stores it in Cloudflare KV, where /api/read serves it from.
// Parsing happens here because it costs far more CPU than the Worker is allowed per request.
// stdin: {items: [{url, publisher, title, minutes}], feeds: {url: whole article from its feed}, textFor: [url],
// refetch: [url] (fetched again even when stored, for the build's daily recheck of unpatched flaws)}.
// stdout: {words: {url: n}, texts: {url: plain text, for the TL;DRs}, error}.
import { lookup } from 'node:dns/promises';
import { appendFileSync, readFileSync } from 'node:fs';
import { BlockList, isIP } from 'node:net';
import { fileURLToPath } from 'node:url';
import { Readability } from '@mozilla/readability';
import { parseHTML } from 'linkedom';
import { keyFor } from './worker.js';

export const UA = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36';
const MAX_HTML = 3_000_000;
const MIN_TEXT = 500; // shorter "articles" are usually cookie walls or app shells
const MIN_PAGE_WORDS = 300; // a page with less visible text than this is a shell, not an article that didn't parse
const MAX_LINK_SHARE = 0.5; // more of an "article" than this is links: it's a list of other stories
const PAGE_TIMEOUT = 15000; // some pages take 10s; covers every redirect and the whole body
const MAX_REDIRECTS = 10;
const CONCURRENCY = 6;
const MAX_TEXT = 40000; // characters of article text handed to the build for its TL;DR
export const MAX_WRITES = 40; // per build: free KV allows 1,000 writes a day, and builds run hourly (24 x 40 = 960); the rest wait for the next build
const TTL = 100 * 86400; // past the build's KEEP_DAYS (90), so expired articles are already off the site
const VERSION = 9; // bump when extraction changes, and the next build redoes every stored article
const TRANSIENT = ['timeout', 'error']; // not a verdict on the article: try again next run
const CHALLENGE = /cf-challenge|_cf_chl_opt|Just a moment|Access Denied|Request unsuccessful|Incapsula/i; // about bot-protection vendors, not publishers
// title: linkedom writes its text back out unescaped, so escaped markup inside one would come out live. [hidden]: not
// shown, so not read aloud either (the frame reads innerText, which skips it; audio.mjs reads textContent, which doesn't).
// noembed, noframes, xmp, plaintext, textarea, template: linkedom reads their contents differently from a browser, so markup
// that's inert text here would come out live in the frame. base: would move every relative URL the frame resolves.
const DROP = 'script, style, noscript, iframe, object, embed, form, input, button, select, textarea, link, meta, base, svg, title, '
  + 'noembed, noframes, xmp, plaintext, template, frame, frameset, applet, portal, [hidden]';

// A piece of HTML as the children of one element. Set as innerHTML, which parses the piece on its own: written into the
// wrapper's markup, an unbalanced </div> in a feed's article would close the wrapper and leave the rest outside it.
function parseFragment(html) {
  const { document } = parseHTML('<!doctype html><html><body><div id="root"></div></body></html>');
  const root = document.getElementById('root');
  root.innerHTML = html;
  return { document, root };
}

// Strips anything active and makes every link and image absolute.
export function clean(html, base) {
  const { document, root } = parseFragment(html);
  root.querySelectorAll(DROP).forEach(el => el.remove());
  for (const el of root.querySelectorAll('*')) {
    for (const { name } of [...el.attributes]) {
      // class: the reader frame has its own (.todo, .meta, .title, .summary), which a publisher's would otherwise take on
      // ping and xlink:href: URLs the scheme check below doesn't cover
      if (name.startsWith('on') || ['style', 'srcset', 'class', 'ping', 'xlink:href'].includes(name)) el.removeAttribute(name);
    }
    if (el.tagName === 'IMG' && !el.getAttribute('src')) {  // a lazy image's address, checked below like any other
      const lazy = el.getAttribute('data-src') || el.getAttribute('data-lazy-src');
      if (lazy) el.setAttribute('src', lazy);
    }
    for (const attr of ['href', 'src', 'poster']) {
      const v = el.getAttribute(attr);
      if (v == null) continue;
      try {
        const abs = new URL(v, base);
        if (abs.protocol === 'http:' || abs.protocol === 'https:') el.setAttribute(attr, abs.href);
        else el.removeAttribute(attr);
      } catch { el.removeAttribute(attr); }
    }
    if (el.tagName === 'IMG') el.setAttribute('loading', 'lazy');
    if (el.tagName === 'A') { el.setAttribute('target', '_blank'); el.setAttribute('rel', 'noopener noreferrer'); }
  }
  // Sites space out metadata spans with CSS ("Nov 04, 2026" + "Cloud Security"); without it the text runs together.
  for (const el of root.querySelectorAll('span, time, a')) {
    const next = el.nextSibling;
    if (next?.nodeType === 1 && !el.closest('pre, code') && /\S$/.test(el.textContent) && /^\S/.test(next.textContent)) {
      el.parentNode.insertBefore(document.createTextNode(' '), next);
    }
  }
  return root.innerHTML.replace(/[\uE000-\uF8FF]/g, ' ');  // icon-font glyphs (boxes without the site's fonts) often separate words
}

const wordCount = text => text.split(/\s+/).filter(Boolean).length;
const visibleWords = html => wordCount(html.replace(/<(script|style)[\s\S]*?<\/\1>/gi, ' ').replace(/<[^>]+>/g, ' '));

// Why a response can't be read, before trying to extract it. Null means it's worth extracting. Challenge words are only
// believed on a nearly empty page, because real articles say "access denied" and "CAPTCHA" too.
export function classify(res, html) {
  if (res.headers.get('cf-mitigated') === 'challenge' || [202, 401, 403, 429, 503].includes(res.status)) return 'challenge';
  if (!res.ok) return 'error';
  if (!(res.headers.get('content-type') || '').includes('html')) return 'not_html';
  if (CHALLENGE.test(html) && visibleWords(html) < MIN_PAGE_WORDS) return 'challenge';
  return null;
}

// How much of a piece of HTML is link text. An article is prose; a list of related posts is nearly all links.
export function linkShare(html) {
  const textLength = h => h.replace(/<[^>]*>/g, '').replace(/\s+/g, '').length;
  const total = textLength(html);
  if (!total) return 1;
  let links = 0;
  for (const m of html.matchAll(/<a\b[^>]*>([\s\S]*?)<\/a>/gi)) links += textLength(m[1]);
  return links / total;
}

// A page's own document. Some sites have a stray <html><body> around the post: browsers ignore it, but Readability would miss the post.
function parsePage(html) {
  const { document } = parseHTML(html);
  for (const stray of [...document.querySelectorAll('body html, body body')]) {
    while (stray.firstChild) stray.parentNode.insertBefore(stray.firstChild, stray);
    stray.remove();
  }
  return document;
}
const parseArticle = html => new Readability(parsePage(html)).parse();
const usable = a => a?.content && (a.textContent || '').trim().length >= MIN_TEXT && linkShare(a.content) < MAX_LINK_SHARE;

// Some sites split one article into several containers of the same class, with ad slots between them. A long article
// lifts their shared ancestor and Readability keeps it all; a short one has too little to lift it, so Readability keeps
// the first container and drops the rest. When what it found is one of a set of such containers, each holding prose,
// and it lacks the others, join them and parse again.
const MIN_BLOCK_PROSE = 2;
function joinSplitBody(html, article) {
  const document = parsePage(html), found = (article.textContent || '').replace(/\s+/g, ' ');
  const sets = new Map();
  for (const el of document.querySelectorAll('[class]')) {
    if ([...el.children].filter(isProse).length < MIN_BLOCK_PROSE) continue;
    const key = `${el.tagName}.${el.className}`;
    sets.set(key, [...(sets.get(key) || []), el]);
  }
  for (const blocks of sets.values()) {
    const has = blocks.map(b => found.includes(textOf([...b.children].find(isProse))));
    if (blocks.length < 2 || !has.includes(true) || !has.includes(false) || blocks.some(b => blocks.some(o => o !== b && o.contains(b)))) continue;
    const [first, ...rest] = blocks;
    for (const b of rest) { while (b.firstChild) first.appendChild(b.firstChild); b.remove(); }
    const joined = new Readability(document).parse();
    return usable(joined) && joined.textContent.length > article.textContent.length ? joined : article;
  }
  return article;
}

// The article in a page, or null. Readability sometimes scores a "related posts" list above the story, so if what it
// found is mostly links, take the page's link-heavy lists out and try once more.
export function extract(html) {
  const article = parseArticle(html);
  if (usable(article)) return joinSplitBody(html, article);
  const document = parsePage(html);
  for (const list of [...document.querySelectorAll('ul, ol')]) {
    if (list.querySelector('a') && linkShare(list.innerHTML) >= MAX_LINK_SHARE) list.remove();
  }
  const retry = new Readability(document).parse();
  return usable(retry) ? retry : null;
}

const MAX_TIDY_LOSS = 0.35; // past this, a rule has probably mistaken the article for furniture: keep it all instead
const CHROME_WORDS = 12; // chrome is short, and a longer sentence that starts "Sign up" is probably prose
const CHROME = [
  /^\d+ min(ute)?s?( read)?$/i, /^(share|tweet|copy link|print)( this( article| post| story)?)?:?$/i, /^(subscribe|sign up|newsletter)\b/i,
  /^(tags?|topics?|filed under|categories):/i, /^(advertisement|sponsored)$/i, /^(read next|you may also like)/i, /^\d+ comments?$/i, /^back to top$/i, /^show more\s*show less$/i, /^posted on .+\d+ comments?$/i,
];
// Paid placements label themselves in their tracking codes (utm_medium=display, paid_display, cpc, ...): a convention
// across ad networks, not a site's markup.
const AD_LINK = /[?&]utm_medium=[^&]*\b(display|paid|cpc|ppc|banner|sponsored|native)/i;
const AD_TEXT_WORDS = 80; // an ad unit's own copy is short; past this, the block is the article's
const TOC_HEADING = /^((table of )?contents|in this (article|post)|on this page|jump to)$/i;
const END_HEADING = /^(related( (posts?|articles?|stories|reading|content|links))?|read next|more from .+|you may also like|keep reading|about the authors?|written by|subscribe( to .+)?|sign up for .*newsletters?|get .+ in your inbox)$/i;
const PROMO_LINE = /^(related:\s|found this article interesting\b)/i; // a line pointing elsewhere, which can run longer than other chrome
const HEADINGS = 'h1, h2, h3, h4, h5, h6';
const INLINE = /^(A|ABBR|B|CODE|EM|I|KBD|MARK|Q|S|SMALL|STRONG|SUB|SUP|TIME|U|SPAN)$/;
const MEDIA = 'img, picture, video, audio, figure, pre, table';  // not svg: those are icons, and clean() drops them anyway
const DATE_ONLY = /^(?=.*\d)(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*|\d{1,4}(?:st|nd|rd|th)?|[-/.,\s])+$/i;

const textOf = el => (el.textContent || '').replace(/\s+/g, ' ').trim();
const wordsOf = el => wordCount(textOf(el));
const inData = el => !!el.closest('pre, code, table');  // a date in a timeline or `print` in a listing is content
const isProse = el => el.tagName === 'P' && wordsOf(el) >= 8 && /[.?!:"'”’)]$/.test(textOf(el));
const isBody = el => (el.matches(HEADINGS) && !!el.nextElementSibling && isBody(el.nextElementSibling)) || isProse(el) || /^(IMG|FIGURE|PICTURE|VIDEO|PRE|TABLE)$/.test(el.tagName) || wordsOf(el) >= 30;
const sameDay = (text, iso) => {
  if (!iso || !DATE_ONLY.test(text)) return false;
  const a = Date.parse(text.replace(/(\d)(st|nd|rd|th)\b/gi, '$1')), b = Date.parse(iso);
  return !Number.isNaN(a) && !Number.isNaN(b) && Math.abs(a - b) < 2 * 86400000;  // 2 days: dates are shown in the publisher's time zone
};
const removeWithEmptyParents = (el, root) => {
  let node = el;
  while (node.parentElement && node.parentElement !== root && !textOf(node.parentElement).replace(textOf(node), '').trim() && !node.parentElement.querySelector(MEDIA)) node = node.parentElement;
  node.remove();
};
const unwrap = el => { while (el.firstChild) el.parentNode.insertBefore(el.firstChild, el); el.remove(); };
const rename = (document, el, tag) => { const out = document.createElement(tag); while (el.firstChild) out.appendChild(el.firstChild); el.replaceWith(out); return out; };

// Bylines, dates, tag rows and "N min read" before the article starts: everything up to the first real content.
function trimLeading(node) {
  for (const child of [...node.childNodes]) {
    if (child.nodeType === 3) { if (wordCount(child.textContent) >= 8) return true; if (child.textContent.trim()) child.remove(); continue; }
    if (child.nodeType !== 1) continue;
    if (/^(P|UL|OL|DL|BLOCKQUOTE|H[1-6]|IMG|FIGURE|PICTURE|VIDEO|PRE|TABLE)$/.test(child.tagName)) {
      // A lead picture (bare, in a <p>, or linked) stays, but isn't the start of the text: keep trimming after it.
      // Not an avatar or logo: those declare a small size.
      const pictures = [child, ...child.querySelectorAll('img, picture, video')].filter(el => /^(IMG|PICTURE|VIDEO)$/.test(el.tagName));
      const small = el => ['width', 'height'].some(a => +el.getAttribute(a) > 0 && +el.getAttribute(a) < 100);
      if ((child.tagName === 'FIGURE' || !wordsOf(child)) && pictures.some(el => !small(el))) continue;
      if (isBody(child)) return true;
      child.remove();
    } else if (wordsOf(child) >= 30 || child.querySelector('img, figure, pre, table, video')) {  // a wrapper: the content starts inside it
      if (trimLeading(child)) return true;
    } else child.remove();
  }
  return false;
}

// Takes the page furniture out of an extracted article. Every rule looks at what an element is or says, never at who published it.
export function tidy(article, url = '') {
  const { document, root } = parseFragment(article.content);
  const before = textOf(root).length;
  const page = url.split('#')[0];
  const isAnchor = a => { const h = a.getAttribute('href') || ''; return h.startsWith('#') || (!!page && h.startsWith(`${page}#`)); };

  root.querySelectorAll('nav, aside, details').forEach(el => el.remove());
  // An ad is its link plus whatever surrounds it with no other links and little other text: a banner, or a promo unit.
  for (const link of [...root.querySelectorAll('a[href]')]) {
    if (!link.isConnected || !AD_LINK.test(link.getAttribute('href'))) continue;
    let unit = link;
    for (let up = unit.parentElement; up && up !== root; up = up.parentElement) {
      const others = [...up.querySelectorAll('a[href]')].some(a => !AD_LINK.test(a.getAttribute('href')));
      const ownWords = wordCount([...up.querySelectorAll('a[href]')].reduce((t, a) => t.replace(a.textContent, ' '), up.textContent));
      if (others || ownWords > AD_TEXT_WORDS) break;
      unit = up;
    }
    unit.remove();
  }
  // Banners: a block that is only a linked image, no caption, whose link leaves both the article's site and the image's
  // host (and isn't the image itself). Real figures link to the full-size image, or carry a caption.
  const site = h => { try { return new URL(h, url || undefined).hostname.split('.').slice(-2).join('.'); } catch { return ''; } };
  for (const link of [...root.querySelectorAll('a[href]')]) {
    const img = link.querySelector('img');
    if (!link.isConnected || !img || textOf(link) || link.closest('figure')?.querySelector('figcaption')) continue;
    const href = link.getAttribute('href'), to = site(href);
    if (!to || to === site(url) || to === site(img.getAttribute('src') || '') || /\.(png|jpe?g|gif|webp|avif|svg)(\?|$)/i.test(href)) continue;
    let block = link;
    while (block.parentElement && block.parentElement !== root && !textOf(block.parentElement)) block = block.parentElement;
    block.remove();
  }
  root.querySelectorAll('p a h1, p a h2, p a h3, p a h4, p a h5, p a h6, p a p').forEach(el => el.remove());  // link preview cards, inside a sentence
  // Blocks that are nearly all same-page links are tables of contents, which go nowhere in the sandbox.
  for (const el of [...root.querySelectorAll('ul, ol, div')]) {
    if (!el.isConnected) continue;
    const links = [...el.querySelectorAll('a')];
    if (links.length >= 2 && links.filter(isAnchor).length / links.length >= 0.8 && linkShare(el.innerHTML) >= MAX_LINK_SHARE) el.remove();
  }
  for (const h of [...root.querySelectorAll(HEADINGS)]) {
    if (!h.isConnected) continue;
    const text = textOf(h).replace(/:$/, '');
    if (TOC_HEADING.test(text)) {
      const next = h.nextElementSibling;
      if (next?.matches('ul, ol, div') && linkShare(next.innerHTML) >= MAX_LINK_SHARE) next.remove();
      h.remove();
    } else if (END_HEADING.test(text)) {  // nothing after "Related posts" is the article
      while (h.nextSibling) h.nextSibling.remove();
      removeWithEmptyParents(h, root);
    }
  }
  for (const a of [...root.querySelectorAll('a')]) {
    if (!a.isConnected || !isAnchor(a)) continue;
    if (/^[#¶§🔗\s]*$/u.test(textOf(a)) && !a.querySelector(MEDIA)) a.remove();
    else unwrap(a);
  }

  // The same labels on a plain block, for sites that don't mark them up as headings.
  for (const el of [...root.querySelectorAll('div, p')]) {
    if (!el.isConnected || el.children.length > 1 || inData(el) || !END_HEADING.test(textOf(el).replace(/:$/, ''))) continue;
    while (el.nextSibling) el.nextSibling.remove();
    removeWithEmptyParents(el, root);
  }

  const byline = (article.byline || '').replace(/^by\s+/i, '').replace(/\s+/g, ' ').trim().toLowerCase();
  for (const el of [...root.querySelectorAll('*')]) {
    if (!el.isConnected || inData(el) || el.querySelector(MEDIA) || el.matches(HEADINGS)) continue;
    const text = textOf(el);
    if (text && el.tagName === 'P' && PROMO_LINE.test(text) && wordCount(text) <= 30) { el.remove(); continue; }
    if (!text || wordCount(text) > CHROME_WORDS) continue;
    // Inline words inside a sentence belong to the sentence: "sign up for GitLab.com" is prose. Only a whole line can be chrome.
    if (INLINE.test(el.tagName)) { const parent = el.parentElement; if (parent && parent !== root && textOf(parent) !== text && !/^(DIV|SECTION|HEADER|LI)$/.test(parent.tagName)) continue; if (parent && /^(P|LI)$/.test(parent.tagName) && textOf(parent) !== text) continue; }
    const lower = text.replace(/^by\s+/i, '').toLowerCase();
    if (CHROME.some(re => re.test(text)) || END_HEADING.test(text.replace(/:$/, '')) || (lower.length >= 3 && byline && (lower === byline || (byline.includes(lower) && /\s/.test(lower)))) || sameDay(text, article.publishedTime)) removeWithEmptyParents(el, root);
  }

  // Readability wraps its output in empty divs, so the article proper is a level or two down.
  let start = root;
  while (start.children.length === 1 && start.firstElementChild.matches('div, section, article, main') && ![...start.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) start = start.firstElementChild;
  trimLeading(start);

  const emptied = el => !textOf(el) && !el.querySelector(`${MEDIA}, iframe, embed, object`);
  for (let pass = 0; pass < 3; pass++) {
    for (const el of [...root.querySelectorAll('p, div, span, li, ul, ol, section, a, strong, em, b, i')]) if (el.isConnected && emptied(el) && !el.closest('pre')) el.remove();
    for (const el of [...root.querySelectorAll('p, div, span')]) if (/^[|•·\-–—\s]+$/.test(textOf(el)) && !el.querySelector(MEDIA) && !el.closest('pre')) el.remove();
  }
  // Not "br + br", which ignores text in between: that would eat every line break in a listing.
  for (const br of [...root.querySelectorAll('br')]) {
    const prev = br.previousSibling;
    if (prev?.nodeType === 1 && prev.tagName === 'BR' && !br.closest('pre')) br.remove();
  }

  const first = root.querySelector(HEADINGS);
  const norm = t => t.replace(/\s+/g, ' ').trim().toLowerCase();
  if (first && article.title && norm(textOf(first)) === norm(article.title)) first.remove();
  root.querySelectorAll('h1').forEach(h => rename(document, h, 'h2'));
  const levels = [...root.querySelectorAll(HEADINGS)].map(h => +h.tagName[1]);
  const shift = levels.length ? Math.min(...levels) - 2 : 0;
  if (shift > 0) for (const h of [...root.querySelectorAll(HEADINGS)]) rename(document, h, `h${+h.tagName[1] - shift}`);

  for (const p of [...root.querySelectorAll('p')]) {
    if (!textOf(p) && p.children.length === 1 && p.firstElementChild.tagName === 'IMG') rename(document, p, 'figure');
  }

  const text = textOf(root).length;
  const loss = before ? 1 - text / before : 0;
  // A stray byline is better than a lost article, and the flag makes these findable.
  if (loss > MAX_TIDY_LOSS) return { content: article.content, text, loss, skipped: true };
  return { content: root.innerHTML, text, loss, skipped: false };
}

// A feed entry long enough to pass for the article (build.py, feed_articles) that still ends the way a cut-off excerpt
// does: an ellipsis or a link onward. WordPress's "The post … appeared first on …" line follows both, so it's set aside.
export function looksCut(html) {
  const tail = allText(html).slice(-600).replace(/\s*The post .{1,300} appeared first on .{1,120}$/i, '').trim();
  return /(…|\.\.\.|\[…\]|\[\.\.\.\])$/.test(tail) || /\b(read more|continue reading|keep reading|read the (full|rest|whole)\b[^.!?]*)\W*$/i.test(tail);
}
const fromFeed = (item, body) => {
  const tidied = tidy({ content: body, title: item.title }, item.url);
  return { url: item.url, reason: 'ok', source: 'feed', ...(tidied.skipped && { tidy: 'skipped' }), content: clean(tidied.content, item.url) };
};

// Where a story's link may not lead. The link comes from a feed, and what's fetched is stored and served publicly by
// /api/read, so a link or redirect into the runner's own network would publish whatever answers there.
const PRIVATE = new BlockList();
for (const [net, bits] of [['0.0.0.0', 8], ['10.0.0.0', 8], ['100.64.0.0', 10], ['127.0.0.0', 8], ['169.254.0.0', 16], ['172.16.0.0', 12], ['192.168.0.0', 16]]) PRIVATE.addSubnet(net, bits, 'ipv4');
// IPv4 written as IPv6 (::ffff:127.0.0.1) is checked against the IPv4 rules by BlockList itself.
for (const [net, bits] of [['::', 128], ['::1', 128], ['fc00::', 7], ['fe80::', 10]]) PRIVATE.addSubnet(net, bits, 'ipv6');
// ponytail: checks the address, then fetch looks it up again, so a DNS answer that changes in between (rebinding) gets
// past; pin the checked address with an undici dispatcher if that ever matters.
export const dns = { lookup };  // replaced in tests, which have no network
export async function isPublic(url) {
  const { protocol, hostname } = new URL(url);
  if (!/^https?:$/.test(protocol)) return false;
  const host = hostname.replace(/^\[|\]$/g, '');
  const addrs = isIP(host) ? [{ address: host, family: isIP(host) }] : await dns.lookup(host, { all: true });
  return addrs.every(a => !PRIVATE.check(a.address, a.family === 6 ? 'ipv6' : 'ipv4'));
}

// A story's page and the address it ended at, following redirects one at a time so that each is checked.
async function fetchPage(url, signal, accept = 'text/html,application/xhtml+xml') {
  for (let hop = 0; hop <= MAX_REDIRECTS; hop++) {
    if (!await isPublic(url)) throw new Error(`not a public address: ${url}`);
    const res = await fetch(url, { headers: { 'User-Agent': UA, Accept: accept }, redirect: 'manual', signal });
    const to = res.status >= 300 && res.status < 400 && res.headers.get('location');
    if (!to) return { res, at: url };
    await res.body?.cancel();
    url = new URL(to, url).href;
  }
  throw new Error('too many redirects');
}

// The first `max` bytes of a body, as text: a page bigger than that isn't read to its end.
export async function readCapped(res, max) {
  const reader = res.body.getReader(), chunks = [];
  let n = 0;
  while (n < max) {
    const { done, value } = await reader.read();
    if (done) break;
    chunks.push(value);
    n += value.length;
  }
  reader.cancel().catch(() => {});
  return new TextDecoder().decode(Buffer.concat(chunks).subarray(0, max));
}

// Whether a page's site keeps its files to itself (Cross-Origin-Resource-Policy). Its own pictures then won't show in the
// reader, another site's page: the record names the origin, and the reader leaves them out rather than ask for them.
const ownMediaBlocked = res => /^same-(origin|site)$/i.test((res.headers.get('cross-origin-resource-policy') || '').trim());
const HAS_IMG = /<img\b/i;

// A story's lead image: the picture the page shows above its article, which Readability leaves out with the page's header
// (the reader draws it after the upshot). As Feedbin does, a share image (og:image) counts only if it's a real picture:
// here, if the page itself shows it, which leaves out the title cards and site banners made only for link previews.
const NOT_LEAD = /avatar|author|logo|icon|badge|emoji|profile|gravatar|headshot|sprite/i;
const fileStem = u => { try { return new URL(u).pathname.split('/').pop().replace(/\.[a-z0-9]+$/i, '').replace(/[-_]?\d{2,4}x\d{2,4}$/, ''); } catch { return ''; } };
// A resizing service's address (/_image?href=…, ?url=…) stands for the original it names.
const original = (src, base) => {
  try { const u = new URL(src, base), inner = u.searchParams.get('href') || u.searchParams.get('url'); return inner ? new URL(inner, base).href : u.href; } catch { return null; }
};
export function leadCandidate(html, base, content) {
  const document = parsePage(html);
  document.querySelectorAll('nav, footer, aside, [role=navigation], [aria-hidden=true], noscript').forEach(el => el.remove());
  // Where the article's text starts on the page: its first real paragraph. Positions by document order, since linkedom's
  // compareDocumentPosition gets some pages wrong.
  const first = [...parseFragment(content).root.querySelectorAll('p')].map(p => p.textContent.replace(/\s+/g, ' ').trim()).find(t => t.length > 60);
  const order = new Map([...document.querySelectorAll('*')].map((el, n) => [el, n]));
  const start = first && [...document.querySelectorAll('p')].find(p => p.textContent.replace(/\s+/g, ' ').trim().startsWith(first.slice(0, 40)));
  for (const img of document.querySelectorAll('img')) {
    if (start && order.get(img) > order.get(start)) break;
    const src = img.getAttribute('src') || img.getAttribute('data-src') || '';
    if (!src || src.startsWith('data:') || /\.svg(\?|$)/i.test(src)) continue;
    if (NOT_LEAD.test([src, img.getAttribute('alt'), img.getAttribute('class'), img.parentElement?.getAttribute('class')].join(' '))) continue;
    const w = +img.getAttribute('width') || +(/[?&]w=(\d+)/.exec(src) || [])[1] || 0;
    if (w < 600) continue;  // unknown or small: not trusted as a lead
    const link = img.closest('a')?.getAttribute('href');
    try { if (link && new URL(link, base).hostname !== new URL(base).hostname) continue; } catch {}  // an ad, most often
    return { src: original(src, base), alt: img.getAttribute('alt') || '' };
  }
  const og = document.querySelector('meta[property="og:image"], meta[name="og:image"], meta[property="twitter:image"], meta[name="twitter:image"]')?.getAttribute('content');
  const src = og && !NOT_LEAD.test(og) && original(og, base), stem = src && fileStem(src);
  const shown = stem && stem.length > 6 && [...document.querySelectorAll('img, source')].some(el => [el.getAttribute('src'), el.getAttribute('srcset'), el.getAttribute('data-src')].join(' ').includes(stem));
  return shown ? { src, alt: '' } : null;
}

// A picture's size from its first bytes: PNG, GIF, JPEG and WebP, which is nearly every lead. Null when it can't tell.
export function imageSize(b) {
  if (b[0] === 0x89 && b[1] === 0x50) return { w: b.readUInt32BE(16), h: b.readUInt32BE(20) };
  if (b.toString('ascii', 0, 3) === 'GIF') return { w: b.readUInt16LE(6), h: b.readUInt16LE(8) };
  if (b.toString('ascii', 0, 4) === 'RIFF' && b.toString('ascii', 8, 12) === 'WEBP') {
    const kind = b.toString('ascii', 12, 16);
    if (kind === 'VP8X') return { w: 1 + b.readUIntLE(24, 3), h: 1 + b.readUIntLE(27, 3) };
    if (kind === 'VP8 ') return { w: b.readUInt16LE(26) & 0x3fff, h: b.readUInt16LE(28) & 0x3fff };
    if (kind === 'VP8L') { const n = b.readUInt32LE(21); return { w: 1 + (n & 0x3fff), h: 1 + ((n >> 14) & 0x3fff) }; }
  }
  if (b[0] === 0xff && b[1] === 0xd8) {
    for (let i = 2; i + 9 < b.length;) {
      if (b[i] !== 0xff) { i++; continue; }
      const m = b[i + 1];
      if (m >= 0xc0 && m <= 0xcf && ![0xc4, 0xc8, 0xcc].includes(m)) return { w: b.readUInt16BE(i + 7), h: b.readUInt16BE(i + 5) };
      i += 2 + b.readUInt16BE(i + 2);
    }
  }
  return null;
}

// The lead, once checked by fetching it: a public address, a picture at least 600 wide and not a banner, that its site
// lets other sites show.
const LEAD_BYTES = 262144;  // enough for any of these formats to give its size
async function checkedLead(candidate, content) {
  if (!candidate?.src) return null;
  const stem = fileStem(candidate.src);  // the article shows it already, perhaps at another size; a short name, by its whole path
  if (content.includes(stem.length >= 8 ? stem : new URL(candidate.src).pathname)) return null;
  try {
    const { res } = await fetchPage(candidate.src, AbortSignal.timeout(10000), 'image/*');
    if (!res.ok || !/^image\//.test(res.headers.get('content-type') || '') || ownMediaBlocked(res)) { await res.body?.cancel(); return null; }
    const reader = res.body.getReader(), chunks = [];
    for (let n = 0; n < LEAD_BYTES;) { const { done, value } = await reader.read(); if (done) break; chunks.push(value); n += value.length; }
    reader.cancel().catch(() => {});
    const size = imageSize(Buffer.concat(chunks));
    if (!size || size.w < 600 || size.w / size.h > 2.5 || size.w / size.h < .5) return null;
    return { src: candidate.src, alt: candidate.alt, w: size.w, h: size.h };
  } catch { return null; }
}

// The page's article, or the reason there isn't one.
async function readPage(url) {
  const result = { url, reason: 'error' };
  try {
    const { res, at } = await fetchPage(url, AbortSignal.timeout(PAGE_TIMEOUT));
    const html = await readCapped(res, MAX_HTML);
    const blocked = classify(res, html);
    if (blocked) result.reason = blocked;
    else {
      const article = extract(html);
      const tidied = article && tidy(article, at);
      if (tidied && tidied.text >= MIN_TEXT) {  // less is a page that was mostly furniture
        const content = clean(tidied.content, at);
        const lead = ownMediaBlocked(res) ? null : await checkedLead(leadCandidate(html, at, content), content);
        return { url, reason: 'ok', ...(tidied.skipped && { tidy: 'skipped' }), title: article.title, byline: article.byline, siteName: article.siteName,
          ...(ownMediaBlocked(res) && { noEmbed: new URL(at).origin }), ...(lead && { lead }), content };
      }
      // The page loaded but has no article to pull out: the reader links to the original instead.
      result.reason = visibleWords(html) < MIN_PAGE_WORDS ? 'shell' : 'short';
    }
  } catch (e) {
    result.reason = e?.name === 'TimeoutError' || e?.name === 'AbortError' ? 'timeout' : 'error';
  }
  return result;
}

// What the reader gets for one story: its article, or the reason there isn't one. `body`: the whole article from its
// feed (build.py, feed_articles). The feed's text comes first: it's what the publisher chose to send, and it costs the
// site no request. The page is read when the feed has only an excerpt, an entry that looks cut off, or no pictures: some
// feeds send the whole text but leave the pictures out, and the page's article wins then if it has them and about as
// much text.
export async function readArticle(item, body) {
  const feed = body && !looksCut(body) ? fromFeed(item, body) : null;
  if (feed && HAS_IMG.test(feed.content)) return feed;
  const page = await readPage(item.url);
  if (feed) return page.reason === 'ok' && HAS_IMG.test(page.content) && allText(page.content).length >= .9 * allText(feed.content).length ? page : feed;
  if (page.reason === 'ok' || !body) return page;
  // A page that can't be read: even a cut-off entry beats a link. A timeout isn't a verdict, so the page is tried again.
  return { ...fromFeed(item, body), ...(TRANSIENT.includes(page.reason) && { retry: true }) };
}

export function kvClient({ CF_API_TOKEN, CF_ACCOUNT_ID, CF_KV_NAMESPACE_ID }) {
  if (!CF_API_TOKEN || !CF_ACCOUNT_ID || !CF_KV_NAMESPACE_ID) return null;
  const base = `https://api.cloudflare.com/client/v4/accounts/${CF_ACCOUNT_ID}/storage/kv/namespaces/${CF_KV_NAMESPACE_ID}`;
  const call = async (path, init = {}) => {
    let last;
    for (let attempt = 0; attempt < 3; attempt++) {  // Cloudflare's API has the odd bad moment; a failed build costs a whole run
      try {
        const res = await fetch(base + path, { ...init, headers: { Authorization: `Bearer ${CF_API_TOKEN}`, 'Content-Type': 'application/json' } });
        if (res.ok) return await res.json();
        last = `KV ${res.status}`;
      } catch (e) { last = `KV ${e.message}`; }
      await new Promise(r => setTimeout(r, 2000 * attempt));
    }
    throw new Error(last);
  };
  return {
    async list() {
      const keys = new Map();
      let cursor = '';
      do {
        const page = await call(`/keys?limit=1000${cursor && `&cursor=${encodeURIComponent(cursor)}`}`);
        for (const k of page.result) keys.set(k.name, k.metadata || {});
        cursor = page.result_info?.cursor;
      } while (cursor);
      return keys;
    },
    get: key => call(`/values/${encodeURIComponent(key)}`),  // the stored record; a read, not a write
    async put(entries) {
      const failed = (await call('/bulk', { method: 'PUT', body: JSON.stringify(entries) })).result?.unsuccessful_keys || [];
      if (failed.length) throw new Error(`KV rejected ${failed.length} of ${entries.length} articles`);
    },
  };
}

// An article's text, plain: all of it (audio.mjs reads each block with it), and capped for the build to summarize. A
// space stands where a block starts or ends and at a line break, as on the page, so the words either side stay apart.
export const allText = html => (parseHTML(`<!doctype html><html><body>${html
  .replace(/<\/?(p|div|li|h[1-6]|tr|td|th|pre|blockquote|figcaption|section|ul|ol|dd|dt)\b[^>]*>/gi, ' $& ').replace(/<br\s*\/?>/gi, ' ')}</body></html>`).document.body.textContent || '')
  .replace(/\s+/g, ' ').trim();
export const plainText = html => allText(html).slice(0, MAX_TEXT);

// Stores what's new or was blocked last time, and reports every story's word count. 0 means blocked; no entry means try again.
export async function run({ items, feeds = {}, textFor = [], refetch = [] }, kv) {
  const stored = kv ? await kv.list() : new Map();
  const keys = new Map(await Promise.all(items.map(async i => [i.url, await keyFor(i.url)])));
  const words = {}, entries = [], counts = {}, texts = {}, wantText = new Set([...textFor, ...refetch]), again = new Set(refetch);
  // Leads other stories already use: a picture a site puts on many of its stories (a category banner, a logo card) isn't
  // any one story's, so a story whose lead is one of these gets none (Feedbin skips reused share images the same way).
  const usedLeads = new Map([...stored].filter(([, m]) => m.lead).map(([k, m]) => [m.lead, k]));
  const todo = items.filter(i => {
    const had = stored.get(keys.get(i.url));
    if (had?.reason === 'ok') words[i.url] = had.words;
    if (had?.reason === 'ok' && had.v === VERSION && !again.has(i.url)) return false;
    return kv || !i.minutes;  // with nowhere to store it, only a missing reading time is worth a fetch
  });
  const queue = [...todo];
  await Promise.all(Array.from({ length: CONCURRENCY }, async () => {
    while (queue.length) {
      const item = queue.shift();
      // A throw (a feed entry nested deeper than the stack, say) is this story's error, not the batch's: tried again next run.
      const record = await readArticle(item, feeds[item.url]).catch(() => ({ url: item.url, reason: 'error' }));
      counts[record.reason] = (counts[record.reason] || 0) + 1;
      if (record.tidy) counts.tidy_skipped = (counts.tidy_skipped || 0) + 1;
      if (TRANSIENT.includes(record.reason)) continue;
      const key = keys.get(item.url);
      const had = stored.get(key);
      if (had?.reason === 'ok' && (record.reason !== 'ok' || record.retry)) continue;  // a block or timeout on the redo mustn't cost a good article
      const n = record.content ? visibleWords(record.content) : 0;
      words[item.url] = n;
      if (record.reason === 'ok' && wantText.has(item.url)) texts[item.url] = plainText(record.content);
      if (record.reason !== 'ok' && had?.reason === record.reason) continue;  // still blocked the same way: nothing to write
      if (record.lead) {
        const other = usedLeads.get(record.lead.src);
        if (other && other !== key) delete record.lead;
        else usedLeads.set(record.lead.src, key);
      }
      entries.push({ key, value: JSON.stringify(record), expiration_ttl: TTL, metadata: { reason: record.reason, words: n, v: record.retry ? 0 : VERSION, ...(record.lead && { lead: record.lead.src }) } });
    }
  }));
  // Text for stories that want a TL;DR and weren't read this run: from their stored article.
  if (kv) {
    for (const i of items) {
      if (!wantText.has(i.url) || texts[i.url] || stored.get(keys.get(i.url))?.reason !== 'ok') continue;
      try { const r = await kv.get(keys.get(i.url)); if (r?.content) texts[i.url] = plainText(r.content); } catch {}  // try again next build
    }
  }
  // Newest stories first (items are newest first), so a big redo can't hold back today's articles.
  const order = new Map(items.map((i, n) => [keys.get(i.url), n]));
  const writes = entries.sort((a, b) => order.get(a.key) - order.get(b.key)).slice(0, MAX_WRITES);
  if (kv && writes.length) await kv.put(writes);
  return { words, texts, counts, stored: kv ? writes.length : 0, deferred: entries.length - writes.length, total: stored.size };
}

async function main() {
  const input = JSON.parse(readFileSync(0, 'utf8'));
  const keep = input.store !== false;  // false: only the text is wanted, to score a story that may never be published
  const kv = keep ? kvClient(process.env) : null;
  if (keep && !kv) console.error('::warning::no KV credentials: the reader has nothing to serve');
  let out = { words: {} };
  try {
    const { words, texts, counts, stored, deferred, total } = await run(input, kv);
    out = { words, texts };
    const line = `**Reader:** ${stored} articles written${deferred ? `, ${deferred} left for the next build (write cap)` : ''}, ${total} already in KV, this run ${JSON.stringify(counts)}`;
    if (keep) console.error(line);
    if (keep && process.env.GITHUB_STEP_SUMMARY) appendFileSync(process.env.GITHUB_STEP_SUMMARY, `${line}\n\n`);
  } catch (e) {
    out.error = e.message;
  }
  process.stdout.write(JSON.stringify(out));
}

if (process.argv[1] === fileURLToPath(import.meta.url)) await main();
