"""The Weekly Upshot: each Monday, an edition of the week before (Monday to Sunday), written by Claude Haiku from the
stories the site ran. Every bullet and paragraph cites the stories it draws on, and a sentence with a figure its cited
stories don't have is dropped, as on the CVE pages. Each edition is a file, site/weeks/<monday>.json, which the page
fetches when it opens; data.json lists them under `editions`; weekly.xml carries them whole."""
import html
import io
import json
import os
import re
import urllib.parse
from datetime import date, datetime, timedelta

from PIL import Image

from cves import figures_hold, flat, grounded, typeset, words

DUE_HOUR = 5        # Monday, in the site's time zone: by then Sunday's late stories have landed, and it's out by 6 AM
CATCH_UP = int(os.environ.get("EDITION_WEEKS") or 2)  # complete weeks written when missing; a one-off run reaches further back
WORDS_PER_MIN = 230
SECTIONS = ["security", "ai", "infrastructure", "engineering", "regulation"]
IMAGE_TRIES = 4     # candidate images Haiku looks at, best story first; most editions stop at the first
IMAGE_MIN_W = 800
TRIES = 4           # builds that may try a week before it's given up on; a week the model can't fill shouldn't cost a call an hour
FIRST = date(2026, 10, 12)  # the Monday of edition No. 1: numbers follow the weeks, so a late or rewritten one keeps its place

PROMPT = """You write the weekly edition of a tech news site, for a senior engineer who missed the week and wants to catch
up in a few minutes without wasting any. You get every story the site ran from Monday to Sunday: its topic, title,
summary and upshot, whether it reports an exploited flaw and its remedy, the CVEs it names with their scores, and whether
it was one of the week's five essentials.

Most stories don't belong: of a typical week's 70, cover about 12. Prefer the essentials, exploited flaws in widely used
software, major model releases, and changes that ask something of readers. Say what happened and why it matters, and
what to do in plain words ("update", "rotate stored secrets", "move fork workflows off pull_request_target"); leave the
steps to each story, which the reader can open: no file names, domains, settings, driver or build numbers, lists of
versions, or what to check for afterward.

Return:
- headline: this edition's headline, at most 9 words, about the story of the upshot's first bullet and using only that
  story's facts, named plainly as a newspaper would, in sentence case (capitalize only the first word and names).
- upshot: 4 or 5 bullets, the week's most important things across topics: at most 2 from security, and the week's biggest
  story first whatever its topic. Each is one sentence of at most 25 words.
- sections, in this order: security, ai, infrastructure, engineering, regulation. Each is a list of paragraphs, at most 3
  for security and 2 for the rest; leave a section out when nothing in it is worth a reader's time. A story in the upshot
  is never covered again in a section: the sections hold the next most important stories.
- Each paragraph is about one story, or several the stories themselves link (the same flaw, campaign, product or case);
  never put unrelated stories in one paragraph. It has a lead: its own headline, 3 to 6 words in sentence case, saying
  what happened rather than labeling a topic ("TeamCity flaw under attack", "Amazon opens Ergo's weights"), with no
  closing punctuation. The text is 1 or 2 sentences and at most 50 words, names its own subject (it may be read alone),
  and has cites: the ids of the stories it draws on. Each bullet has cites too.
- The whole edition is 450 to 650 words.

Connect stories only where a story itself states the link: never imply a cause, a response or a sequence the stories
don't give. Use only facts in the stories: never add a version, number, date, name or CVE that isn't there, and copy any
you use exactly. Write dates month first ("December 5"). Plain sentences in American English, no markdown, no URLs, no
hype, no jokes, no rhetorical questions, no "this week saw" framing, no closing summary. Never refer to "the story", "the
article", "the series" or "the site"; write about the news itself."""

STR, INTS = {"type": "string"}, {"type": "array", "items": {"type": "integer"}}
def obj(**props):
    """A JSON schema object: every property required, no others."""
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}
BULLET = obj(text=STR, cites=INTS)
PARAGRAPH = obj(lead=STR, text=STR, cites=INTS)
SCHEMA = obj(headline=STR, upshot={"type": "array", "items": BULLET},
             sections={"type": "array", "items": obj(key={"type": "string", "enum": SECTIONS}, paragraphs={"type": "array", "items": PARAGRAPH})})

JUDGE_PROMPT = """You judge whether an image can lead a news digest's edition, above its headline. Answer "specific" if it
shows the story's own subject: the product, company, people or place, or a screenshot from it. Answer "topical" if it is
artwork made for the subject that names or shows it (a company's wordmark over imagery about the story, a release's
cover art). Answer "generic" if it is stock imagery (abstract tech, padlocks, circuit boards, light effects, a flag or
symbol standing in for a topic, a phone showing a logo), a site-wide branded card, or a template with the headline as
text. Return JSON {"verdict": "specific"|"topical"|"generic", "why": "..."}."""
JUDGE_SCHEMA = obj(verdict={"type": "string", "enum": ["specific", "topical", "generic"]}, why=STR)
RANK = {"specific": 2, "topical": 1, "generic": 0}


def monday(d):
    return d - timedelta(days=d.weekday())


def due(now_local, have):
    """The Mondays of complete weeks that need an edition, oldest first: the last CATCH_UP weeks without one. A week is
    complete from DUE_HOUR on the Monday after it."""
    this = monday(now_local.date())
    last = this - timedelta(days=7 if now_local.hour >= DUE_HOUR or now_local.date() != this else 14)
    return [m.isoformat() for m in (last - timedelta(days=7 * k) for k in reversed(range(CATCH_UP))) if m.isoformat() not in have]


def week_of(items, start):
    end = (date.fromisoformat(start) + timedelta(days=6)).isoformat()
    return sorted((i for i in items if start <= i["date"] <= end), key=lambda i: i.get("published") or i["date"]), end


def story_payload(n, i, cve_info, essentials, remedy):
    x, facts = i.get("exploited") or {}, []
    for c in i.get("cves", []):
        v = cve_info.get(c) or {}
        bits = [c, v.get("name") or "", v.get("cvss") and f"CVSS {v['cvss']['score']}", v.get("kev") and "on CISA's exploited list",
                v.get("epss") and f"EPSS {round(v['epss']['score'] * 100)}%"]
        facts.append(", ".join(b for b in bits if b))
    return {"id": n, "date": i["date"], "topic": i["category"], "publisher": i["publisher"], "title": i["title"],
            "summary": i["summary"], "upshot": i.get("tldr", []),
            **({"exploited": "supply-chain compromise" if x.get("kind") == "compromise" else "exploited flaw",
                "remedy": remedy.get(x.get("fix"), "unknown")} if x else {}),
            **({"cves": facts} if facts else {}), **({"essential": True} if i["url"] in essentials else {})}


def source_text(p):
    """What a story's sentences may draw figures from: what the model was given about it."""
    return " ".join([p["title"], p["summary"], *p["upshot"], *p.get("cves", [])])


def checked(parts, stories, week, with_lead=False):
    """The bullets or paragraphs that survive: cites that are real stories of the week, each sentence's figures in
    them (cves.grounded), and something left. Cites become the stories' links."""
    out = []
    for p in parts:
        ids = list(dict.fromkeys(k for k in p.get("cites", []) if 0 <= k < len(stories)))
        text = grounded(p.get("text", ""), "\n".join(source_text(stories[k]) for k in ids)) if ids else ""
        if not text:
            continue
        lead = re.sub(r"[.:;!?\s]+$", "", (p.get("lead") or "").strip()) if with_lead else ""
        out.append({**({"lead": lead} if lead else {}), "text": text, "cites": [week[k]["url"] for k in ids]})
    return out


def headline_holds(headline, source):
    """Whether every name and figure in the headline (a capitalized word, or one with a digit) is in the first bullet's
    stories, so the headline is about the story the edition leads with and can't bring in its own facts. Figures by
    cves.figures_hold, so "GPT-6" doesn't pass on the strength of "GPT-6.2"."""
    text = flat(source)
    # ponytail: sentence case capitalizes the first word, so it's checked only when it looks like a name (a capital
    # after its first letter: OpenAI); a plain one ("Anthropic", "Google") passes unchecked
    named = lambda w, first: any(c.isupper() for c in w[1:]) if first else w[:1].isupper()
    names = [w for k, w in enumerate(words(headline)) if w and not any(c.isdigit() for c in w) and named(w, k == 0)]
    return figures_hold(headline, text) and all(w.lower() in text for w in names)


def write(start, items, cve_info, essentials, remedy, llm, site_url):
    """One edition, checked, or None when the week has no stories or too little survives the checks (written again
    next build)."""
    week, end = week_of(items, start)
    if not week:
        return None
    stories = [story_payload(n, i, cve_info, essentials, remedy) for n, i in enumerate(week)]
    out = llm(PROMPT, json.dumps({"week": f"{start} to {end}", "stories": stories}), SCHEMA, whole=True)
    upshot = checked(out.get("upshot", []), stories, week)
    seen, sections = set(), []
    for key in SECTIONS:  # in the order the page shows, once each, whatever order the model gave
        paragraphs = [q for s in out.get("sections", []) if s.get("key") == key for q in checked(s.get("paragraphs", []), stories, week, True)]
        if paragraphs and key not in seen:
            seen.add(key)
            sections.append({"key": key, "paragraphs": paragraphs})
    headline = " ".join((out.get("headline") or "").split())
    lead = [stories[[i["url"] for i in week].index(u)] for u in upshot[0]["cites"]] if upshot else []
    if len(upshot) < 2 or not headline or not headline_holds(headline, "\n".join(map(source_text, lead))):
        return None
    cited = list(dict.fromkeys(u for p in upshot + [q for s in sections for q in s["paragraphs"]] for u in p["cites"]))
    by_url = {i["url"]: i for i in week}
    words = sum(len(p["text"].split()) for p in upshot) + sum(len((q.get("lead", "") + " " + q["text"]).split()) for s in sections for q in s["paragraphs"])
    for p in upshot + [q for s in sections for q in s["paragraphs"]]:  # after every check against the stories' wording
        p.update({k: typeset(p[k]) for k in ("lead", "text") if k in p})
    return {"week": start, "end": end, "url": f"{site_url}/week/{start}", "headline": typeset(headline), "upshot": upshot, "sections": sections,
            "refs": {u: [by_url[u]["publisher"], by_url[u]["title"]] for u in cited}, "words": words}


OG_IMAGE = [re.compile(p, re.I) for p in (r'<meta[^>]+property=["\']og:image(?::secure_url)?["\'][^>]+content=["\']([^"\']+)',
                                          r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image(?::secure_url)?["\']')]


def og_image(page, base):
    """A page's share image (og:image), as an absolute https address, or None: the frame loads images over https only."""
    text = page.decode("utf-8", "replace") if isinstance(page, bytes) else page
    for p in OG_IMAGE:
        if m := p.search(text):
            src = urllib.parse.urljoin(base, html.unescape(m.group(1).strip()))
            # Only a plain https address: it goes into attributes in the page, the audio's copy of it and the feed.
            return src if src.startswith("https://") and not re.search(r"[\s\"'<>]", src) else None
    return None


def pick_image(ed, week, get, judge):
    """The lead image, from the headline's story (the upshot's first bullet's sources) only, so the picture is of what
    the headline says: the share image that is big enough, not the publisher's site-wide card (the same image on another
    of its stories that week), and that Haiku doesn't rate generic. A specific image beats a topical one; none fitting,
    no image. Returns {src, story} or None. `get(url, limit)` fetches; `judge(story, jpeg)` rates."""
    order = list(dict.fromkeys(ed["upshot"][0]["cites"]))
    by_url = {i["url"]: i for i in week}
    share = {}
    def image_of(url):
        if url not in share:
            try:
                share[url] = og_image(get(url, 400_000), url)
            except Exception:
                share[url] = None
        return share[url]
    best, tries = None, 0
    for url in order:
        if tries >= IMAGE_TRIES:
            break
        src = image_of(url)
        if not src:
            continue
        sibling = next((i["url"] for i in week if i["publisher"] == by_url[url]["publisher"] and i["url"] != url), None)
        if sibling and image_of(sibling) == src:
            continue  # the publisher's card, on every story of theirs
        try:
            img = Image.open(io.BytesIO(get(src, 5_000_000))).convert("RGB")
        except Exception:
            continue
        if img.width < IMAGE_MIN_W or not 1.3 <= img.width / img.height <= 2.4:
            continue
        tries += 1
        img.thumbnail((800, 800))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=80)
        try:
            verdict = judge(by_url[url]["title"], buf.getvalue()).get("verdict")
        except Exception as e:
            print(f"::warning::judging an edition image failed: {e}")
            continue
        if RANK.get(verdict, 0) and (not best or RANK[verdict] > best[0]):
            best = (RANK[verdict], {"src": src, "story": url})
        if verdict == "specific":
            break
    return best and best[1]


def number(week):
    return (date.fromisoformat(week) - FIRST).days // 7 + 1


def summary(ed):
    """The edition's entry in data.json, which the list draws from."""
    return {k: ed[k] for k in ("week", "end", "url", "headline", "no", "at")} | {
        "stories": len(ed["refs"]), "minutes": max(1, round(ed["words"] / WORDS_PER_MIN)), "lead": ed["upshot"][0]["text"]}


def update(data, now_local, weeks_dir, llm, judge, get, remedy, site_url, keep_from, state):
    """Writes the editions that are due, prunes those older than `keep_from` (as stories are), and keeps data.json's
    list in step. Returns the weeks written. A failed write leaves the week for the next build; one the model can't fill
    counts against TRIES, kept in `state` (state.json's dict) under edition_tries."""
    # An entry whose file is gone (deleted by hand, to have the week written again) is dropped, so the week is due again.
    index = [e for e in data.get("editions", []) if e["end"] >= keep_from and (weeks_dir / f"{e['week']}.json").exists()]
    have = {e["week"] for e in index}
    tries = {w: n for w, n in state.get("edition_tries", {}).items() if w in due(now_local, have)}
    essentials = {p["url"] for p in (data.get("weekly") or {}).get("items", [])}
    written = []
    for start in due(now_local, have):
        if tries.get(start, 0) >= TRIES:
            continue
        try:
            ed = write(start, data["items"], data.get("cves", {}), essentials, remedy, llm, site_url)
        except Exception as e:  # an outage: tried again next build, without counting against the week
            print(f"::warning::writing the edition for {start} failed: {e}")
            continue
        if not ed:
            tries[start] = tries.get(start, 0) + 1
            if tries[start] >= TRIES:
                print(f"::warning::no edition for the week of {start}: too little survived the checks in {TRIES} builds")
            continue
        week, _ = week_of(data["items"], start)
        if image := pick_image(ed, week, get, judge):
            ed["image"] = image
        ed["no"] = number(start)
        ed["at"] = now_local.isoformat(timespec="seconds")
        weeks_dir.mkdir(exist_ok=True)
        (weeks_dir / f"{start}.json").write_text(json.dumps(ed, indent=1, ensure_ascii=False) + "\n")
        index.append(summary(ed))
        written.append(start)
        tries.pop(start, None)
    for e in index:  # numbers follow FIRST: a change to it renumbers what's there, the files with the list
        if e.get("no") != number(e["week"]):
            e["no"] = number(e["week"])
            path = weeks_dir / f"{e['week']}.json"
            path.write_text(json.dumps(json.loads(path.read_text()) | {"no": e["no"]}, indent=1, ensure_ascii=False) + "\n")
    index.sort(key=lambda e: e["week"], reverse=True)
    data["editions"] = index
    state["edition_tries"] = tries  # weeks still due, and how many builds found too little to publish
    if weeks_dir.exists():
        for f in weeks_dir.glob("*.json"):
            if f.stem not in {e["week"] for e in index}:
                f.unlink()
    return written


NAMES = {"security": "Security", "ai": "AI", "infrastructure": "Infrastructure", "engineering": "Engineering", "regulation": "Regulation"}


def rss_body(ed):
    """The whole edition as HTML for a feed reader: the upshot, then each section's paragraphs under their leads, each
    with its sources linked."""
    e = html.escape
    def cites(p):
        return " " + ", ".join(f'<a href="{e(u)}">{e(ed["refs"][u][0])}</a>' for u in p["cites"] if u in ed["refs"])
    def para(q):
        lead = f"<b>{e(q['lead'])}.</b> " if q.get("lead") else ""
        return f"<p>{lead}{e(q['text'])}{cites(q)}</p>"
    out = [f'<p><img src="{e(ed["image"]["src"])}" alt=""></p>'] if ed.get("image") else []
    out.append("<h3>The upshot</h3><ul>" + "".join(f"<li>{e(p['text'])}{cites(p)}</li>" for p in ed["upshot"]) + "</ul>")
    for s in ed["sections"]:
        out += [f"<h3>{NAMES[s['key']]}</h3>", *map(para, s["paragraphs"])]
    return "".join(out)


def rss(editions, site_url, esc, when):
    """weekly.xml: each edition whole (the files, not data.json's entries), newest first. `esc` and `when` are build.py's,
    so every feed is escaped and dated alike."""
    entries = "".join(
        f"<item><title>{esc(e['headline'])}</title><link>{esc(e['url'])}</link><guid>{esc(e['url'])}</guid>"
        f"<description>{esc(rss_body(e))}</description><pubDate>{when(e['at'])}</pubDate></item>" for e in editions)
    title, link = "The Weekly Upshot", f"{site_url}/?topic=weekly"
    return (f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>{title}</title><link>{esc(link)}</link>'
            f"<description>Each Monday, the week before in a few minutes.</description>"
            f"<image><url>{site_url}/apple-touch-icon.png</url><title>{title}</title><link>{esc(link)}</link></image>{entries}</channel></rss>\n")
