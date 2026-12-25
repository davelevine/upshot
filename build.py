"""Fetch feeds, classify + summarize new items with an LLM, write the static site data."""
import base64
import html
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import feedparser

import editions
from cves import BRIEF_KEYS, brief_sources, figures_hold, flat, get_json, kev_entry, load as cve_page, now, typeset, update_cves
from editions import STR, obj
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).parent
SITE = ROOT / "site"
STATE = ROOT / "state.json"
# Stories are dated, and days labeled, in one time zone, so "Today" means the same thing on every device.
SITE_TZ = ZoneInfo(os.environ.get("SITE_TZ") or "America/New_York")
SITE_URL = (os.environ.get("SITE_URL") or "https://upshot.me").rstrip("/")  # forks set the SITE_URL repo variable
AUDIO_URL = (os.environ.get("AUDIO_URL") or "").rstrip("/") or None  # Listen's audio bucket (audio.py); unset, no Listen
MODEL = os.environ.get("UPSHOT_MODEL", "claude-haiku-5-5")
CLAUDE = os.environ.get("CLAUDE_BIN", "claude")  # Claude Code CLI
CATEGORIES = ["ai", "security", "infrastructure", "engineering", "regulation", "other"]
KEEP_DAYS = 90        # items and seen-URLs older than this are pruned; stored articles and audio are deleted after 100 days, so keep it under that
FRESH_DAYS = int(os.environ.get("FRESH_DAYS", 3))  # ignore feed entries published longer ago than this
PER_FEED = int(os.environ.get("PER_FEED", 10))     # newest N entries per feed per run (caps huge feeds)
# The one rule: a story is published if it clears its category's bar and isn't a repeat. The bars differ only to
# calibrate for how Haiku scores: plenty of security stories get an 8, a strong infrastructure or engineering piece a 6.
MIN_RELEVANCE = {"ai": 8, "security": 8, "infrastructure": 6, "engineering": 6, "regulation": 7, "other": 7}
# Report on stories first published elsewhere: the original source wins ties and replaces their copy of a repeat.
NEWS_SOURCES = {"Ars Technica", "BleepingComputer", "InfoQ", "SecurityWeek", "StateScoop", "The Hacker News", "The Record"}
DEDUPE_DAYS = 7       # new items are checked for repeats of the last N days' headlines
DAILY_MAX = 20        # anomaly guard (a broken feed, a scoring bug), set above the busiest real day; it also keeps the audio within R2's free 10 GB
DEAD_AFTER_DAYS = 14  # a feed failing this long gets reported
SILENT_AFTER_DAYS = 45  # a feed that loads but hasn't posted in this long gets reported
BATCH = 20            # stories per repeat check
# Urgent security news: an exploited flaw is flagged, and may publish a point under its bar (passes).
KEV_URL = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"  # CISA: CVEs exploited in the wild
NOT_EXPLOITED = ROOT / "not-exploited.txt"  # URLs never to flag: the way to retract a wrong one (docs/setup/configuration.md)
CVE = re.compile(r"\bCVE-\d{4}-\d{4,7}\b", re.I)  # bounded: an ID becomes a file name (cves.py, save)
# A flaw's remedy, as CISA's catalog separates them: a vendor patch or update, else only a mitigation or workaround, else
# nothing yet. Ranked: later news only ever raises it.
FIX_RANK = {"none": 0, "mitigation": 1, "patch": 2}
# A fix that's coming, not out: "patches are scheduled for December 28", "will be fixed in 1.2.32", "still in development".
# "As soon as possible" is about installing one, and "to be fixed" alone about one that was ("the eighth zero-day to be fixed").
FIX_COMING = (r"\bwill (be )?(releas|fix|patch|ship|issu|publish|availab|arriv|address)|\b(is|are|set|due|yet|expected|scheduled|slated|planned) to be "
              r"|\b(plans?|planning|preparing|aims?|expects) to (release|ship|issue|publish|patch|fix)|\bworking on\b"
              r"|\b(scheduled|slated|planned|expected|due) (for|on|in|by|next|this|later)\b|\b(is|are|still) (coming|in development)\b"
              r"|\bcoming (soon|on|in|next|this|later|days|weeks)\b|\b(upcoming|forthcoming)\b|\b(next|later this) (week|month)\b|(?<!as )\bsoon\b"
              r"|\buntil (a |an |the )?(patch|fix|update)(es|s)? (is|are)\b"
              r"|\bdeveloped (a |the )?(patch|fix|update)(?!.*releas)")
FIX_TERMS = {  # what a quote must say for the model's claim about a fix to count
    "patch": re.compile(r"patch|update|fix|version|upgrade|release", re.I),
    "mitigation": re.compile(r"mitigat|workaround|disabl|block|restrict|rotat|revok|remov|uninstall|turn off|limit", re.I),
    "none": re.compile(r"\b(no|without an?|yet to|not yet|unpatched|hasn't|has not|hasn’t)\b.*\b(patch|fix|update|patched|fixed)|unpatched"
                       rf"|^(?=.*(patch|fix|update|version|upgrade|release)).*({FIX_COMING})", re.I),
}
# A quote that denies it: "not exploited in attacks", "no evidence of exploitation", "hasn't been exploited". Checked before
# EXPLOIT_TERMS, which those words also satisfy; a sentence that only denies a patch ("exploited, not yet patched") passes.
EXPLOIT_DENIED = re.compile(r"(\b(no|not|never|without)|n['’]t)\s+(\w+\s+){0,3}(exploit|attack|abus|in the wild)", re.I)
EXPLOIT_TERMS = re.compile(r"exploit|zero[- ]?day|0[- ]?day|in the wild|attack|breach|compromis|hijack|abus|backdoor|malicious|"
                           r"emergency (patch|update|fix)|out[- ]of[- ]band", re.I)  # how reporters say it: "attackers chain", "hijacked"
SCORE_CHARS = 12000    # of an article, for its second score: all of a typical one, the argument and evidence of a long one
SCORE_WORKERS = 6     # parallel scoring calls (each is a CLI process)
UA = "upshot/1.0 (+https://github.com/davelevine/upshot)"
WORDS_PER_MINUTE = 230
MIN_ARTICLE_WORDS = 300  # less than this in a feed or page is probably a teaser, not the article
TRACKING = re.compile(r"^(utm_|ref$|source$|fbclid$|gclid$)", re.I)


def read_opml(path):
    return [(o.get("text"), o.get("xmlUrl")) for o in ET.parse(path).iter("outline") if o.get("xmlUrl")]


def read_sources(path):
    """Every publisher's name and its site, by name, for the page's Settings › Sources."""
    sources = [{"name": o.get("text"), "url": o.get("htmlUrl")} for o in ET.parse(path).iter("outline") if o.get("xmlUrl")]
    return sorted(sources, key=lambda s: s["name"].lower())


def normalize_url(url):
    """The URL less its fragment and tracking parameters, the host in lower case. "" for a link that can't be parsed
    (an unclosed IPv6 bracket), which is no story's URL, so every caller passes over it."""
    try:
        p = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return ""
    # Kept as written, blank values and bare keys too: `?12345` and `?67890` are different stories.
    query = "&".join(q for q in p.query.split("&") if q and not TRACKING.match(urllib.parse.unquote_plus(q.split("=")[0])))
    return urllib.parse.urlunsplit((p.scheme, p.netloc.lower(), p.path, query, ""))


def url_key(url):
    """What a link goes by in `seen`: its normalized URL less a trailing slash, so /x and /x/ are one story. Only ever a
    key. A story's link, which is also what the reader fetches and stores it under, stays as its feed gave it: a site
    may answer only one of the two."""
    p = urllib.parse.urlsplit(normalize_url(url))
    return urllib.parse.urlunsplit(p._replace(path=p.path.rstrip("/") or "/"))


def clean_text(s, limit=600, tags=True):
    """Plain text on one line. `tags`: whether `s` is HTML, whose tags go; in plain text a < or > is the text's own."""
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or "") if tags else s or "")
    return re.sub(r"\s+", " ", s).strip()[:limit]


class PermanentRedirects(urllib.request.HTTPRedirectHandler):
    """Notes where a URL now lives, but only if every hop was permanent: a 302 says nothing about the feed moving."""
    def __init__(self):
        self.hops = []

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.hops.append(code)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


MOVED = {}  # feed URL -> where it permanently redirects now


MAX_FEED = 16 * 2**20  # bytes, before and after gzip; a big feed is a few MB


def read_capped(resp, limit, seconds, cut=False):
    """At most `limit` bytes, within about `seconds` overall. The socket timeout covers one read, so without this a server
    sending a byte at a time holds its thread, and the build, until the job's timeout. More than `limit` is an error, or
    with `cut`, the first `limit` bytes."""
    end, chunks, n = time.monotonic() + seconds, [], 0
    while chunk := resp.read1(65536):  # read1: returns what one read got, where read(n) waits for all n
        chunks.append(chunk)
        n += len(chunk)
        if n > limit:
            if cut:
                return b"".join(chunks)[:limit]
            raise ValueError(f"over {limit} bytes")
        if time.monotonic() > end:
            raise TimeoutError(f"still sending after {seconds}s")
    return b"".join(chunks)


def gunzip_capped(body, limit):
    z = zlib.decompressobj(wbits=31)
    out = z.decompress(body, limit)
    if z.unconsumed_tail:
        raise ValueError(f"over {limit} bytes unzipped")
    return out


def fetch(feed):
    title, url = feed
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    redirects = PermanentRedirects()
    with urllib.request.build_opener(redirects).open(req, timeout=20) as resp:
        body = read_capped(resp, MAX_FEED, 60)
        if redirects.hops and all(c in (301, 308) for c in redirects.hops) and resp.geturl() != url:
            MOVED[url] = resp.geturl()
    if body[:2] == b"\x1f\x8b":  # some servers gzip regardless of Accept-Encoding
        body = gunzip_capped(body, MAX_FEED)
    parsed = feedparser.parse(body)
    if not parsed.entries and parsed.bozo:
        raise ValueError(f"unparseable feed: {parsed.bozo_exception}")
    first = next((e.get("link") for e in parsed.entries if e.get("link")), None)  # for feeds that don't name their site
    SITE_LINKS[title] = parsed.feed.get("link") or (first and urllib.parse.urljoin(first, "/"))  # for the publisher's icon
    return title, parsed.entries


LOOSE_DATES = ("%b %d, %Y %H:%M:%S%z", "%b %d, %Y")  # "Nov 05, 2026 00:00:00-0600": feedparser can't read these


def entry_time(e):
    t = e.get("published_parsed") or e.get("updated_parsed")
    if t:
        try:
            return datetime(*t[:6], tzinfo=timezone.utc)
        except ValueError:  # a date feedparser read but no calendar has, such as year 0: undated
            return None
    for raw in (e.get("published"), e.get("updated")):
        for fmt in LOOSE_DATES:
            try:
                when = datetime.strptime((raw or "").strip(), fmt)
            except ValueError:
                continue
            return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    return None


def site_date(when, raw=""):
    """The day it was published, in the site's time zone. A feed that gives only a date says midnight UTC: that date as
    given, not the evening before in New York. `raw`: the feed's own date text, so 7pm Eastern (also midnight UTC once
    parsed) keeps its evening."""
    clock = re.search(r"(\d{1,2}):\d\d", raw)
    midnight = ((when.hour, when.minute, when.second) == (0, 0, 0) and when.utcoffset() == timedelta(0)
                and (not clock or int(clock[1]) == 0))
    return (when.date() if midnight else when.astimezone(SITE_TZ).date()).isoformat()


VIDEO_HOSTS = {"youtube.com", "youtu.be", "vimeo.com"}


def nothing_to_read(url):
    """A link with no article behind it: a Hacker News self-post, a status page, a PDF or a video."""
    u = urllib.parse.urlsplit(url)
    host, path = u.hostname or "", u.path.lower()
    return (host == "news.ycombinator.com" and path.startswith("/item") or host.startswith("status.")
            or "status" in path.split("/") or "system-status" in path or path.endswith(".pdf")
            or host.removeprefix("www.").removeprefix("m.") in VIDEO_HOSTS)


def candidates(publisher, entries, seen, cutoff):
    """New, dated, recent entries from one feed, newest first, capped at PER_FEED."""
    out = []
    for e in entries:
        link, when = e.get("link"), entry_time(e)
        if not link or not e.get("title") or not when or when < cutoff:
            continue
        when = min(when, datetime.now(timezone.utc))  # an entry dated ahead (an event's date) is news as of now, not a top story for weeks
        url = normalize_url(link)
        if not url.startswith(("https://", "http://")) or url_key(url) in seen or nothing_to_read(url):  # links render as hrefs
            continue
        # feedparser decodes a title and says which it is: plain text, where "Vec<T>" and "p99 < 5 ms" are the words, or
        # HTML, where it leaves tags such as <em>.
        html_title = (e.get("title_detail") or {}).get("type", "text/plain") != "text/plain"
        out.append({
            "url": url,
            "title": clean_text(e["title"], 300, tags=html_title),
            "publisher": publisher,
            "date": site_date(when, e.get("published") or e.get("updated") or ""),
            "published": when.isoformat(timespec="seconds"),  # the page shows how long ago, as feed readers do
            "excerpt": clean_text(e.get("summary") or e.get("description")),
        })
    return sorted(out, key=lambda i: i["date"], reverse=True)[:PER_FEED]


def claude(system, schema, stdin, stream=False):
    """One structured call to Claude through the Claude Code CLI, which runs on the subscription
    (CLAUDE_CODE_OAUTH_TOKEN in CI). Tools, settings, MCP and sessions are off, so a call carries only
    the prompt, sent on stdin: an argument is capped at 128 KB, a long article isn't. The CLI takes images
    only as stream-json input, which needs stream-json output, whose result is its last line."""
    io = ["--input-format", "stream-json", "--output-format", "stream-json", "--verbose"] if stream else ["--output-format", "json"]
    r = subprocess.run(
        [CLAUDE, "-p", "--model", MODEL, "--system-prompt", system, "--tools", "", "--no-session-persistence",
         "--setting-sources", "", "--strict-mcp-config", *io, "--json-schema", json.dumps(schema)],
        input=stdin, capture_output=True, text=True, timeout=300, cwd=tempfile.gettempdir())
    if stream:
        out = next((j for line in reversed(r.stdout.splitlines()) if line.startswith("{") and (j := json.loads(line)).get("type") == "result"), None)
    else:
        try:
            out = json.loads(r.stdout)
        except json.JSONDecodeError:
            out = None
    if not out:
        raise RuntimeError(f"claude exited {r.returncode}: {(r.stderr or r.stdout)[-300:]}")
    if out.get("is_error") or "structured_output" not in out:
        raise RuntimeError(f"claude error: {str(out.get('result'))[:300]}")
    # An unrecognized model name makes the CLI quietly answer with another model; scores would drift.
    if MODEL not in out.get("modelUsage", {}):
        raise RuntimeError(f"answered by {list(out.get('modelUsage', {}))}, not {MODEL}")
    return out["structured_output"]


def llm(system, user, schema, whole=False):
    """Returns the list of result objects, or with `whole`, the object holding it and its siblings."""
    out = claude(system, schema, user)
    return out if whole else next(iter(out.values()))  # an object holding one list


def llm_image(system, text, jpeg, schema):
    """A call about an image (the Weekly Upshot's lead image), with the picture in the message."""
    msg = {"type": "user", "message": {"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(jpeg).decode()}},
        {"type": "text", "text": text}]}}
    return claude(system, schema, json.dumps(msg) + "\n", stream=True)


# The fix values, one wording for every prompt that asks for them.
FIX_VALUES = '''"patch" (a vendor patch, update or fixed version people can install now, not one that is scheduled, announced,
developed but not released, or coming), "mitigation" (only a mitigation or workaround, no patch out yet), "none" (it says there is no
patch or fix out yet, or that one is still to come), else "unknown"'''
CLASSIFY_PROMPT = f"""You curate a tech news digest for a senior infrastructure/platform engineer
interested in AI, security, infrastructure, software engineering and tech regulation.
For each item return:
- category: one of {", ".join(CATEGORIES)}.
  infrastructure: the systems software runs on. Cloud, networking, data centers, distributed systems, storage,
  databases, reliability at scale, and architecture decisions about those systems.
  engineering: how software gets built and shipped. Languages, tooling, CI/CD, testing, code review, release
  practice, developer platforms, team process.
  Between the two: mainly about operating a system is infrastructure; mainly about producing software is
  engineering. A company's new deployment pipeline is engineering; how that pipeline survives a region failure
  is infrastructure.
- relevance: 1-10, judged within the item's category, for a reader who follows that category closely
  (an infrastructure piece is compared with other infrastructure news, not with security incidents):
  10 = a once-a-month event the whole field will discuss: a frontier model launch, a mass-exploited
       critical flaw, a landmark regulation;
  8-9 = clearly one of this week's notable stories: a significant release, an actively exploited flaw in
       widely used software, a major outage or postmortem with real lessons, a substantive research result;
  6-7 = solid but routine: product updates, typical CVE advisories, vendor how-tos, narrow research;
  4-5 = minor, incremental or niche: roundups and link posts ("What's new in … in November", "Fragments: …"),
        a cloud or SaaS vendor announcing a feature of its own service on its own blog or changelog (an AWS,
        Google Cloud or Azure feature going GA, a GitHub Changelog preview), corporate PR (investments,
        partnerships, facilities, executive essays), routine OS known-issue or end-of-support notices, status
        pages. A new version of a widely used open-source tool, framework, language or runtime (Next.js,
        .NET MAUI, Rust, a major library) stays 6-7;
  1-3 = marketing, hiring, events, webinars, customer stories, off-topic.
  Most items are 4-7; reserve 8+ for roughly the top tenth of a day's news.
- summary: one plain factual sentence (max 30 words) saying what happened. No hype, no "this article". Dates
  month first ("December 5"), even where the item writes "5 December".
  Describe the story, never the input: no mention of the excerpt, what it leaves out, or Hacker News points
  and comments. With little to go on, say less: "Customers reported outages at Chase and Zelle." is complete.
- exploited: true only if the item says a security flaw is being exploited in the wild, is a zero-day, or gets an
  emergency or out-of-band patch; or that software people run is compromised in an active supply-chain attack
  (malicious package versions, a hijacked update channel, compromised accounts pushing code). Not for a flaw that
  could be exploited, a proof of concept, a routine patch, a breach of one company's own data, or a trend piece.
- kind: "compromise" for a supply-chain compromise (malicious package versions, a hijacked update channel,
  compromised accounts pushing code), else "flaw".
- evidence: when exploited is true, the words from the title or excerpt that say it's being exploited or attacked,
  copied exactly (the title, if it says so); else "".
- fix: for an exploited flaw, what the item says is out: {FIX_VALUES}. For a compromise, "unknown".
- fix_evidence: when fix isn't "unknown", the words from the title or excerpt that say so, copied exactly; else "".
Return JSON: {{"items": [{{"id", "category", "relevance", "summary", "exploited", "kind", "evidence", "fix", "fix_evidence"}}, ...]}} covering every input id."""


def article_prompt():
    """CLASSIFY_PROMPT for a story read in full: it judges the article, and credits analysis for its evidence."""
    prompt = CLASSIFY_PROMPT
    for old, new in (
        ("For each item return:", """An item's "article" is the start of the article itself, when it could be read. Judge the category and relevance, and write
the summary, from it rather than from how the title or excerpt sells it. The evidence fields still quote only the
title or excerpt.
For each item return:"""),
        ("a substantive research result;", """a substantive research result, or
       independent analysis with original evidence (its own data, experiments or close technical reading) that changes
       how a practitioner would understand or decide something. Judge its substance, not its author's fame;"""),
        ("corporate PR (investments,", """explainers, opinion and advice with no new evidence, a vendor's recap of its own
        talk or event, an article that leads to a pitch for its publisher's product, corporate PR (investments,"""),
        ("a significant release, an actively", """a significant release (a new general-purpose model from a major lab is one; a
       model for a single modality or task, or a product built on existing models, is not for that alone), an actively"""),
        ("  6-7 = solid but routine: product updates, typical CVE advisories, vendor how-tos, narrow research;",
         """  7 = worth a practitioner's time, though not one of the week's notable stories: analysis, measurement or reporting
      that brings its own evidence and bears on the field broadly, or a change of policy, safety practice or terms
      that alters what practitioners can do or rely on;
  6 = solid but routine: a product, model or feature launch that isn't one of the week's notable releases, a
      vendor's how-to or tips for its own product, typical CVE advisories, a library or tool release, research or
      a model for one narrow domain, modality, language or benchmark, a post about running one vendor's model or
      tool on another's platform;"""),
        ('Return JSON: {"items": [{"id",', """- piece: what kind of piece it is. "analysis": independent analysis, measurement or reporting that brings its own
  evidence (data, experiments, a close technical reading), including a lab's or evaluator's study of how models
  behave; "policy": a change of policy, safety practice, law or terms; "release": a product, model, feature, tool
  or library launch or update, including its announcement post; "howto": a guide, tutorial, tips or a
  walkthrough; "research": a method, model or technique its authors built and present; "other".
Return JSON: {"items": [{"id", "piece","""),
    ):
        assert prompt.count(old) == 1, f"CLASSIFY_PROMPT no longer has {old!r}"
        prompt = prompt.replace(old, new)
    return prompt


ARTICLE_PROMPT = article_prompt()


# A separate call, so the recent headlines can't skew relevance: shown alongside scoring, the model
# graded new items against the week's biggest stories and scored borderline ones a point low.
REPEATS_PROMPT = """You check a batch of tech news items for repeats of stories already on a digest.
For each item return duplicate_of: if it reports the same specific event as a "recent" headline, that
headline copied exactly; if it repeats an EARLIER item in this batch, that item's id as a string (e.g. "2");
else null. Coverage of the same launch, release or incident by a different outlet IS a duplicate, even from
another angle. A different version number, or a later development (a patch, a follow-up attack, new findings)
is NOT. When unsure, null.
Return JSON: {"items": [{"id", "duplicate_of"}, ...]} covering every input id."""

INT = {"type": "integer"}
FIX = {"type": "string", "enum": ["patch", "mitigation", "none", "unknown"]}
CLASSIFY_SCHEMA = obj(items={"type": "array", "items": obj(
    id=INT, category={"type": "string", "enum": CATEGORIES}, relevance=INT, summary=STR, exploited={"type": "boolean"},
    kind={"type": "string", "enum": ["flaw", "compromise"]}, evidence=STR, fix=FIX, fix_evidence=STR)})
PIECES = ["analysis", "policy", "release", "howto", "research", "other"]
ARTICLE_SCHEMA = obj(items={"type": "array", "items": obj(  # CLASSIFY_SCHEMA's fields, and what kind of piece the article is
    **CLASSIFY_SCHEMA["properties"]["items"]["items"]["properties"], piece={"type": "string", "enum": PIECES})})
REPEATS_SCHEMA = obj(items={"type": "array", "items": obj(id=INT, duplicate_of={"anyOf": [STR, {"type": "null"}]})})


def classify(item, article=None):
    """The model's {category, relevance, summary, exploited, kind, evidence, fix, fix_evidence} for one story, from its
    title and excerpt, or from its `article` text too."""
    payload = {"id": 0, "title": item["title"], "publisher": item["publisher"], "excerpt": item["excerpt"]}
    if article:
        return llm(ARTICLE_PROMPT, json.dumps([payload | {"article": article[:SCORE_CHARS]}]), ARTICLE_SCHEMA)[0]
    return llm(CLASSIFY_PROMPT, json.dumps([payload]), CLASSIFY_SCHEMA)[0]


def score_each(items):
    """Scores every story in its own call, in parallel. Scored in a batch, the model rationed high
    scores across the batch, so a story's score depended on its neighbors. Returns {url: result or None}."""
    def one(item):
        for attempt in range(3):
            try:
                return item["url"], classify(item)
            except Exception as e:
                if attempt == 2:
                    print(f"::warning::scoring failed for {item['url']}: {e}")
        return item["url"], None
    with ThreadPoolExecutor(SCORE_WORKERS) as ex:
        return dict(ex.map(one, items))


def article_texts(items, articles):
    """{url: text} of the stories' articles, read by extract.mjs and not stored: most of these are never published. {} if
    it fails, so they keep the score from their excerpts."""
    # ponytail: a published story's article is fetched again to store it; hand these over if builds get slow.
    payload = {"items": [{k: i[k] for k in ("url", "publisher", "title")} for i in items], "store": False,
               "feeds": {i["url"]: articles[i["url"]] for i in items if i["url"] in articles}, "textFor": [i["url"] for i in items]}
    try:
        r = subprocess.run(["node", str(ROOT / "extract.mjs")], input=json.dumps(payload), capture_output=True, text=True, timeout=600)
        return json.loads(r.stdout).get("texts") or {}
    except (OSError, subprocess.TimeoutExpired, ValueError) as e:
        print(f"::warning::couldn't read articles to score: {e!r}")
        return {}


def score_articles(items, scores, articles):
    """Scores every story but the security ones again, from its article: a title and excerpt say how a post is sold, not
    what's in it, which hid good analysis. Security keeps its first score: news of a flaw is all in the excerpt, and read
    in full, twice as much of it cleared the bar. A story whose article can't be read, or whose call fails, keeps its first
    score too."""
    todo = [i for i in items if (r := scores.get(i["url"])) and r["category"] != "security"]
    texts = article_texts(todo, articles) if todo else {}
    def one(item):
        try:
            return item["url"], classify(item, texts[item["url"]])
        except Exception as e:
            print(f"::warning::scoring the article failed for {item['url']}: {e}")
            return item["url"], scores[item["url"]]
    with ThreadPoolExecutor(SCORE_WORKERS) as ex:
        return scores | dict(ex.map(one, [i for i in todo if texts.get(i["url"])]))


def cves(text):
    """The CVE IDs a text mentions, upper-cased, sorted and unique."""
    return sorted({c.upper() for c in CVE.findall(text or "")})


def own_cves(item):
    """The CVEs a story is about: its stored ones (from its title and excerpt) and those its summary and upshot name.
    Never the rest of the article, which cites older flaws for background: matched against CISA's catalog, those would
    flag a story, or confirm it, on the strength of a flaw it isn't about."""
    return sorted(set(item.get("cves", [])) | set(cves(f"{item['title']} {item.get('summary', '')} {' '.join(item.get('tldr', []))}")))


def fetch_kev():
    """CISA's Known Exploited Vulnerabilities: {cveID: what the CVE card shows of its entry}. Empty if it can't be read, so
    the build carries on with the model's checked claims alone."""
    try:
        return {v["cveID"].upper(): kev_entry(v) for v in get_json(KEV_URL)["vulnerabilities"]}
    except Exception as e:
        print(f"::warning::CISA's exploited-vulnerabilities catalog couldn't be read: {e}")
        return {}


def verified_claim(r, item):
    """The model's "exploited" claim, if its evidence is really in the story and really about exploitation: the model
    claims, the code checks, as with repeats. Returns the quote, or None."""
    quote = in_story(r.get("evidence"), item, EXPLOIT_TERMS, least=15) if r.get("exploited") else None
    return None if quote and EXPLOIT_DENIED.search(quote) else quote


def in_story(quote, item, terms, least=10):
    """The quote, if it's really in the story's title or excerpt (compared flat()) and says what `terms` require; else None."""
    quote = " ".join((quote or "").split())
    return quote if len(quote) >= least and flat(quote) in flat(f"{item['title']} {item.get('excerpt', '')}") and terms.search(quote) else None


def best_fix(*statuses):
    """The furthest remedy among these ("patch" over "mitigation" over "none"), or None if none is known."""
    known = [s for s in statuses if s in FIX_RANK]
    return max(known, key=FIX_RANK.get) if known else None


def verified_fix(r, item):
    """"patch", "mitigation" or "none" if the model's claim about a flaw's remedy checks out, else None. A flaw CISA lists
    has some remedy (the catalog only takes flaws with a clear remediation) but which, its boilerplate doesn't say: so a
    listing rules out "none" (see kev_fix) and claims nothing else."""
    status = r.get("fix")
    quote = in_story(r.get("fix_evidence"), item, FIX_TERMS[status]) if status in FIX_TERMS else None
    # "No patch is available yet" and "patches are scheduled for December 28" name a patch too: a quote saying there's none,
    # or that one is coming, never proves one. A mitigation's quote
    # often says so as well ("no patch yet; disable the service"), so only "patch" is held to it.
    if status == "patch" and quote and FIX_TERMS["none"].search(quote):
        return None
    return status if quote else None


def retracted():
    """The URLs in not-exploited.txt, one a line; # starts a comment."""
    if not NOT_EXPLOITED.exists():
        return set()
    return {normalize_url(l.split("#")[0].strip()) for l in NOT_EXPLOITED.read_text().splitlines() if l.split("#")[0].strip()}


def exploited(item, r, kev):
    """The flag for a story, or None: one of its CVEs is in CISA's catalog, or it's a security story whose claim checks out.
    `kind`: "flaw", with its remedy in `fix`, or "compromise" (a supply-chain attack: GitHub and OSV call these malware,
    not vulnerabilities, and there's no patch to wait for, only steps to take)."""
    if item.get("url") in retracted():
        return None
    hits = [c for c in item.get("cves", []) if c in kev]
    quote = verified_claim(r, item) if r.get("category") == "security" else None
    if not hits and not quote:
        return None
    kind = "compromise" if r.get("kind") == "compromise" and not hits else "flaw"  # a cataloged CVE is a flaw
    claimed = verified_fix(r, item) if kind == "flaw" else None
    fix = kev_fix(claimed) if hits else claimed
    return ({"kev": hits, "at": now().isoformat(timespec="seconds"), "kind": kind} | ({"quote": quote} if quote else {})
            | ({"fix": fix} if fix else {}) | ({"ransomware": True} if any(kev[c]["ransomware"] for c in hits) else {}))


def kev_fix(fix):
    """A listed flaw's remedy: whatever the story says, except "none", which CISA's listing contradicts."""
    return None if fix == "none" else fix


def passes(r, flag):
    """The one rule: a story clears its category's bar, or it's a point short of it and one of two kinds. An exploited
    flaw that has no patch yet (a zero-day, in Qualys's sense) or names a CVE in CISA's catalog: other patched flaws and
    campaigns a point under the bar are mostly near-duplicates, while a cataloged flaw is confirmed under attack, and a
    flaw in a product too niche to score near the bar is noise, not news. Or an AI story that is analysis with its own
    evidence or a change of policy: the labs' routine launches, how-tos and narrow research score the same 7, and
    there are several a day."""
    bar = MIN_RELEVANCE[r["category"]]
    bends = bool(flag) and flag.get("kind") == "flaw" and (flag.get("fix") == "none" or bool(flag.get("kev")))
    bends = bends or (r["category"] == "ai" and r.get("piece") in ("analysis", "policy"))
    return r["relevance"] >= bar or (bends and r["relevance"] >= bar - 1)


def carry_flag(items, title, flag, cve_ids=()):
    """A repeat hands its CVEs and any flag to the copy on the site, so removing repeats never drops the signal: a CVE only
    the repeat named can still be listed by CISA later."""
    if not flag and not cve_ids:
        return
    for i in items:
        if norm(i["title"]) == norm(title):
            i["cves"] = sorted(set(i.get("cves", [])) | set(cve_ids))
            if not flag:
                return
            old = i.get("exploited") or {}
            fix = best_fix(old.get("fix"), flag.get("fix"))
            i["exploited"] = (flag | old) | {"kev": sorted(set(old.get("kev", [])) | set(flag["kev"]))} | ({"fix": fix} if fix else {})
            return


def tag_kev(items, kev):
    """Flags stories on the site whose CVEs CISA has since listed, or has since tied to ransomware. The pin still counts
    from when the story was added, so a days-old story gets the tag without jumping to the top."""
    for i in items:
        hits = [c for c in i.get("cves", []) if c in kev]
        old = i.get("exploited")
        ransomware = any(kev[c]["ransomware"] for c in hits)
        if hits and (not old or set(hits) - set(old["kev"]) or (ransomware and not old.get("ransomware")) or old.get("fix") == "none"):
            new = (old or {"at": now().isoformat(timespec="seconds")}) | {"kind": "flaw", "kev": sorted(set((old or {}).get("kev", [])) | set(hits))}
            if ransomware:
                new["ransomware"] = True
            if new.get("fix") == "none":
                del new["fix"]  # listed: never "no patch yet"
            i["exploited"] = new


def mark_fixed(items, cve_ids, status):
    """A later story says a patch or mitigation is out for these CVEs: exploited flaws on the site that name any of them
    move up to it. Matched on CVE IDs, not by the model, so it can't touch an unrelated story."""
    for i in items:
        x = i.get("exploited")
        if x and x.get("kind", "flaw") == "flaw" and set(i.get("cves", [])) & set(cve_ids):
            x["fix"] = best_fix(x.get("fix"), status)


def find_repeats(batch, recent):
    """Returns {url: duplicate_of} for items the model flags; recent: headlines already on the site."""
    payload = {"recent": recent, "items": [
        {"id": n, "title": i["title"], "publisher": i["publisher"], "summary": i.get("summary", i["excerpt"])}
        for n, i in enumerate(batch)]}
    res = llm(REPEATS_PROMPT, json.dumps(payload), REPEATS_SCHEMA)
    return {batch[r["id"]]["url"]: r.get("duplicate_of") for r in res if 0 <= r["id"] < len(batch)}


WEEKLY_PICKS, WEEKLY_PER_CATEGORY = 5, 3  # a heavy week in one topic still leads, without crowding out the rest
# The prompt asks for 12: spares, so the per-topic cap still leaves five.
WEEKLY_PROMPT = """From this week's tech news, pick the 12 items a busy senior engineer most needs to know about, most
important first. Prefer concrete releases, incidents and shifts over opinion. Avoid picking two items about the same story.
For each give the item id and "why": what a reader should do or what the consequence is, in one sentence of at
most 15 words. Don't restate the headline or describe the story; assume they've just read the title.
An item with a "remedy" is an exploited flaw: "why" must fit it. Say to patch only when the remedy is "patch"; for
"mitigation only" or "no patch yet", say what to do until a patch exists. Never cite CISA's deadline for US federal
agencies: it binds them, not the reader.
Return JSON: {"picks": [{"id", "why"}, ...]}."""
REMEDY = {"patch": "patch", "mitigation": "mitigation only", "none": "no patch yet"}
# "What to do" when the model's line tells a reader to patch a flaw that has no patch.
NO_PATCH_WHY = {"mitigation": "No patch yet: apply the vendor\u2019s mitigation and check for compromise.",
                "none": "No patch yet: limit exposure to it and check for compromise."}
SAYS_PATCH = re.compile(r"^(patch|update|upgrade|install)\b|\b(apply|install) (the |its |vendor'?s? )?(patch|update|hotfix|fix)", re.I)

WEEKLY_SCHEMA = obj(picks={"type": "array", "items": obj(id=INT, why=STR)})


def pick_weekly(items, today):
    start = (today - timedelta(days=6)).isoformat()
    week = [i for i in items if i["date"] >= start]
    if not week:
        return None
    payload = [{"id": n, "title": i["title"], "publisher": i["publisher"], "category": i["category"], "summary": i["summary"]}
               | ({"remedy": REMEDY[f]} if (f := flaw_fix(i)) else {}) for n, i in enumerate(week)]
    res = llm(WEEKLY_PROMPT, json.dumps(payload), WEEKLY_SCHEMA)
    picks, per_cat = [], {}
    for p in res:
        if not 0 <= p["id"] < len(week) or any(q["url"] == week[p["id"]]["url"] for q in picks):
            continue
        i = week[p["id"]]
        if per_cat.get(i["category"], 0) < WEEKLY_PER_CATEGORY and len(picks) < WEEKLY_PICKS:
            per_cat[i["category"]] = per_cat.get(i["category"], 0) + 1
            picks.append({"url": i["url"], "why": typeset(checked_why(p["why"], flaw_fix(i)))})
    return {"window_start": start, "window_end": today.isoformat(), "items": picks}


def flaw_fix(item):
    """An exploited flaw's remedy ("patch", "mitigation" or "none"), else None."""
    x = item.get("exploited") or {}
    return x.get("fix") if x.get("kind", "flaw") == "flaw" else None


def checked_why(why, fix):
    """The pick's "what to do", unless it says to patch a flaw that has no patch: then a line that fits its remedy."""
    # ponytail: a pattern for the usual wordings ("Patch X now", "Apply the hotfix"); a line it misses still shows
    return NO_PATCH_WHY[fix] if fix in NO_PATCH_WHY and SAYS_PATCH.search(why) else why


OG = {"w": 1200, "h": 630, "pad": 72, "bg": "#15161e", "text": "#eceff4", "muted": "#a3abbb", "accent": "#73dbcc", "dot": "#d9485a",
      "cats": {"security": "#f7a3ad", "ai": "#d3abed", "infrastructure": "#80c7f8", "engineering": "#b7b5fc", "regulation": "#ebb077", "other": "#b6becb"}}


def og_font(size, weight):
    # Public Sans, the site's sans before Söhne: Söhne is licensed and kept out of the repo, so the build can't draw with it.
    font = ImageFont.truetype(str(ROOT / "fonts" / "PublicSansVariable.woff2"), size)
    font.set_variation_by_axes([weight])
    return font


def wrap(text, font, width, max_lines):
    """Lines that fit `width`, the last one ending in an ellipsis if the text runs over."""
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if font.getlength(trial) <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    lines.append(line)
    if len(lines) > max_lines:
        last = lines[max_lines - 1]
        while last and font.getlength(last + "…") > width:  # one overlong word: cut letters, or this never ends
            last = last.rsplit(" ", 1)[0] if " " in last else last[:-1]
        lines = lines[:max_lines - 1] + [last.rstrip(",;:") + "…"]
    return lines


def og_image(data, today):
    """The link-preview card: the week's #1 essential with what to do, or the site's tagline before there is one."""
    c, img = OG, Image.new("RGB", (OG["w"], OG["h"]), OG["bg"])
    d, x, right = ImageDraw.Draw(img), OG["pad"], OG["w"] - OG["pad"]
    logo = og_font(46, 760)
    d.text((x, 62), "upshot", font=logo, fill=c["text"])
    end = x + logo.getlength("upshot")
    d.ellipse((end + 2, 98, end + 12, 108), fill=c["dot"])
    small, small_bold = og_font(22, 450), og_font(22, 600)
    d.text((right, 80), f"{today:%A}, {today:%B} {today.day}", font=small, fill=c["muted"], anchor="ra")

    picks = (data.get("weekly") or {}).get("items") or []
    by_url = {i["url"]: i for i in data.get("items", [])}
    top = by_url.get(picks[0]["url"]) if picks else None
    d.text((x, 550), SITE_URL.split("//")[-1], font=small, fill=c["muted"])
    if not top:
        y = 230
        for line in wrap("The week’s tech news, minus the noise.", og_font(56, 700), right - x, 3):
            d.text((x, y), line, font=og_font(56, 700), fill=c["text"])
            y += 70
        d.text((x, y + 20), "Five weekly essentials, each with what to do.", font=og_font(30, 400), fill=c["muted"])
        return img

    y = 184
    d.text((x, y), "THE WEEK'S #1", font=small_bold, fill=c["muted"])
    cx = x + small_bold.getlength("THE WEEK'S #1") + 26
    d.ellipse((cx, y + 7, cx + 12, y + 19), fill=c["cats"].get(top["category"], c["cats"]["other"]))
    d.text((cx + 22, y), top["category"].upper() if top["category"] != "ai" else "AI", font=small_bold, fill=c["muted"])
    y += 52
    head = og_font(52, 700)
    lines = wrap(top["title"], head, right - x, 3)
    for line in lines:
        d.text((x, y), line, font=head, fill=c["text"])
        y += 66
    why = picks[0].get("why")
    if why:
        note = og_font(30, 400)
        note_lines = wrap(why, note, right - x - 28, 2 if len(lines) < 3 else 1)
        top_y = y + 18
        for n, line in enumerate(note_lines):
            d.text((x + 28, top_y + n * 42), line, font=note, fill=c["muted"])
        d.rectangle((x, top_y + 2, x + 3, top_y + 42 * len(note_lines) - 4), fill=c["accent"])
    d.text((right, 550), f"{top['publisher']}  ·  {len(picks)} essential{'s' if len(picks) != 1 else ''}, last 7 days", font=small, fill=c["muted"], anchor="ra")
    return img


SITE_LINKS = {}
ICONS = SITE / "icons"
ICON_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def get(url, limit):
    """An icon or a site's page. The address comes from the feed (its channel link), so only http(s): urllib also opens
    file: and ftp:. Only the first `limit` bytes: the start of a page is where its icons are named."""
    if not url.startswith(("https://", "http://")):
        raise ValueError(f"not a web address: {url}")
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": ICON_UA}), timeout=10) as resp:
        return read_capped(resp, limit, 20, cut=True)


def slug(name):
    """Same rule as tests/fixtures/fetch.mjs slug() and app.js iconSlug()."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def attr(tag, name):
    """A tag's attribute, unescaped, or "". HTML lets a value go without quotes, as minified pages (kubernetes.io) do."""
    m = re.search(rf"""\s{name}\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""", tag, re.I)
    return html.unescape(next(filter(None, m.groups()), "")) if m else ""


def link_tags(page_html):
    """Each <link> tag in a page that has an href, with the href unescaped."""
    for tag in re.findall(r"<link\b[^>]*>", page_html, re.I):
        if href := attr(tag, "href"):
            yield tag, href


def icon_candidates(page_html, base):
    """Icon URLs to try for a site, best first: apple-touch-icon, then the largest declared icon, then the usual paths."""
    found = []
    for tag, href in link_tags(page_html):
        rel = attr(tag, "rel").lower()
        if "icon" not in rel or "mask" in rel or href.lower().split("?")[0].endswith(".svg"):
            continue
        size = max((int(n) for n in re.findall(r"(\d+)x\d+", tag)), default=180 if "apple" in rel else 16)
        found.append((("apple" in rel), size, urllib.parse.urljoin(base, href)))
    ranked = [u for _, _, u in sorted(found, key=lambda f: (f[0], f[1]), reverse=True)]
    return list(dict.fromkeys(ranked + [urllib.parse.urljoin(base, "/apple-touch-icon.png"), urllib.parse.urljoin(base, "/favicon.ico")]))


def fetch_icon(site):
    """A 64px PNG of a site's icon, or None. Pillow reads PNG, ICO, JPEG, GIF and WebP; SVG-only sites get nothing."""
    try:
        page = get(site, 400_000).decode("utf-8", "replace")
    except Exception:
        page = ""
    for url in icon_candidates(page, site):
        try:
            img = Image.open(io.BytesIO(get(url, 2_000_000)))
            if hasattr(img, "ico"):  # an .ico holds several sizes; take the biggest
                img.size = max(img.ico.sizes())
            img = img.convert("RGBA")
        except Exception:
            continue
        if min(img.size) >= 16:
            img = img.resize((64, 64), Image.LANCZOS)
            if sum(a > 128 for a in img.getchannel("A").get_flattened_data()) < 64 * 64 * 0.05:
                continue  # nearly all transparent: draws as nothing
            return img
    return None


def fetch_icons(publishers):
    """Saves an icon for each publisher that doesn't have one yet; misses are retried next build. Returns the slugs with icons."""
    ICONS.mkdir(exist_ok=True)
    todo = {p: SITE_LINKS.get(p) for p in publishers if SITE_LINKS.get(p) and not (ICONS / f"{slug(p)}.png").exists()}
    with ThreadPoolExecutor(8) as ex:
        for p, img in zip(todo, ex.map(fetch_icon, todo.values())):
            if img:
                img.save(ICONS / f"{slug(p)}.png", optimize=True)
            else:
                print(f"no icon found for {p} ({todo[p]})")
    return sorted(f.stem for f in ICONS.glob("*.png"))


def icon_art(path):
    """"dark" or "light" for single-color artwork on a transparent background, which would vanish against a background
    of the same tone: the reader inverts it there. Colored icons, and ones on their own solid tile, get None."""
    img = Image.open(path).convert("RGBA")
    ink = [(r, g, b) for r, g, b, a in img.get_flattened_data() if a > 128]
    if not ink or len(ink) > 64 * 64 * 0.9:
        return None
    if sum(max(p) - min(p) for p in ink) / len(ink) > 40:  # colored: inverting would wreck it
        return None
    light = sum(0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in ink) / len(ink)
    return "dark" if light < 80 else "light" if light > 200 else None


def write_og(data, today):
    """Writes site/og.png. The Worker (worker.js) versions each page's og:image by the image's ETag."""
    og_image(data, today).save(SITE / "og.png", optimize=True)


def published(item):
    """When the story was added, so feed readers sort it correctly; midnight on its date for items from before that was kept."""
    when = datetime.fromisoformat(item.get("added") or item["date"])
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def rss_label(i):
    """The site's label, as a title prefix: feed readers show no badges."""
    x = i.get("exploited")
    if not x:
        return ""
    if x.get("kind") == "compromise":
        return "Compromised: "
    return "Exploited, no patch yet: " if x.get("fix") == "none" else "Exploited: "


def rss_body(i, why=None):
    """The item as the reader opens it: the summary, the upshot, and an essential's "what to do", as HTML."""
    e = html.escape
    return (f"<p>{e(i['summary'])}</p>" + (f"<ul>{''.join(f'<li>{e(b)}</li>' for b in i['tldr'])}</ul>" if i.get("tldr") else "")
            + (f"<p><b>What to do:</b> {e(why)}</p>" if why else ""))


def xml_esc(s):  # less the control characters XML 1.0 forbids, which a feed can carry and a strict reader rejects the file for
    return html.escape(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", s), quote=False)


def rss(items, weekly=None, title="Upshot", link="/", description="The week’s tech news, minus the noise."):
    esc = xml_esc
    why = {p["url"]: p["why"] for p in (weekly or {}).get("items", [])}
    entries = "".join(
        f"<item><title>{esc(rss_label(i) + i['title'])}</title><link>{esc(i['url'])}</link><guid>{esc(i['url'])}</guid>"
        f"<description>{esc(rss_body(i, why.get(i['url'])))}</description><category>{i['category']}</category>"
        f"<pubDate>{format_datetime(published(i))}</pubDate></item>"
        # The 50 added last, by the time each is stamped with: the site lists by publish date, where a story added
        # today with an older date sits below 50 newer-dated ones.
        for i in sorted(items, key=published, reverse=True)[:50]
    )
    return (f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>{esc(title)}</title>'
            f"<link>{esc(SITE_URL + link)}</link><description>{esc(description)}</description>"
            # The feed's icon, for readers that don't look for it on the site; RSS asks that its title and link match the channel's.
            f"<image><url>{SITE_URL}/apple-touch-icon.png</url><title>{esc(title)}</title><link>{esc(SITE_URL + link)}</link></image>"
            f"{entries}</channel></rss>\n")


def feeds_for(items, weekly=None):
    """Each RSS feed the site offers, by file name: every story, the week's essentials, and the exploited flaws."""
    picks = {p["url"] for p in (weekly or {}).get("items", [])}
    return {
        "rss.xml": rss(items, weekly),
        "essentials.xml": rss([i for i in items if i["url"] in picks], weekly, "Upshot: Essentials", "/?topic=essentials",
                              "The week’s essential stories, with what to do about each."),
        "exploited.xml": rss([i for i in items if i.get("exploited")], weekly, "Upshot: Exploited", "/?topic=exploited",
                             "Flaws being exploited and products compromised, as Upshot flags them."),
    }


def norm(title):
    return " ".join(title.lower().split())


def repeats(dup_of, n, covered_ids, recent_titles):
    """True if batch item n validly points at a recent headline (quoted exactly), or at an earlier batch item
    whose story is already covered (kept, or itself a repeat). Batch refs must point backwards, so every chain
    ends at a story that's on the site; misquotes, self/forward refs and low-relevance targets are ignored."""
    dup_of = str(dup_of or "").strip()
    if dup_of.isdigit():
        return int(dup_of) < n and int(dup_of) in covered_ids
    return bool(dup_of) and norm(dup_of) in recent_titles


def cap_per_day(items, published=()):
    """Newest day first. Each day keeps every story already on the site (`published`: ids of their dicts) and every
    flagged one, then the best new ones while the day has fewer than DAILY_MAX unflagged stories: a flagged story never
    takes a slot. Within a day: most relevant first, the original source ahead of a news outlet."""
    rank = lambda i: (-i.get("relevance", 0), i.get("publisher") in NEWS_SOURCES)
    by_day = {}
    for i in items:
        by_day.setdefault(i["date"], []).append(i)
    out = []
    for day in sorted(by_day, reverse=True):
        keep = lambda i: id(i) in published or bool(i.get("exploited"))
        kept = [i for i in by_day[day] if keep(i)]
        slots = DAILY_MAX - sum(1 for i in kept if not i.get("exploited"))
        fresh = sorted((i for i in by_day[day] if not keep(i)), key=rank)[:max(0, slots)]
        out += sorted(kept + fresh, key=rank)
    return out


def upgrade_source(items, title, item, result, weekly=None):
    """If the story headlined `title` came from a news outlet and `item` is the original source, swap it in, keeping
    the story's place in the feed, and in the week's picks if it's one. Returns whether it did."""
    if item["publisher"] in NEWS_SOURCES:
        return False
    for old in items:
        if norm(old["title"]) == norm(title) and old.get("publisher") in NEWS_SOURCES:
            for pick in (weekly or {}).get("items", []):
                if pick["url"] == old["url"]:
                    pick["url"] = item["url"]
            old.pop("minutes", None)
            old.pop("tldr", None)  # checked against the outlet's article: rewritten from the original's
            old.update({k: item[k] for k in ("title", "url", "publisher")},
                       category=result["category"], summary=result["summary"], relevance=max(old.get("relevance", 0), result["relevance"]),
                       cves=sorted(set(old.get("cves", [])) | set(item.get("cves", []))))
            return True
    return False


def words_in(html):
    return len(re.sub(r"<[^>]+>", " ", html or "").split())


def feed_articles(fetched):
    """{url: html} for feed entries long enough to be the whole article. extract.mjs uses these in place of the page,
    unless an entry ends like a cut-off excerpt."""
    out = {}
    for res in fetched.values():
        for e in (res[1] if res else ()):
            body = max([c.get("value") or "" for c in e.get("content", [])] + [e.get("summary") or ""], key=words_in)
            url = normalize_url(e.get("link") or "")
            if url and words_in(body) >= MIN_ARTICLE_WORDS:
                out[url] = body
    return out


RECHECK_HOUR = 14  # the one build a day (UTC) that re-reads unpatched flaws' articles: 9 or 10 AM Eastern
RECHECK_DAYS = 30


def rechecks(items):
    """The flagged flaws whose article may since say a fix is out: not marked patched, with an upshot, and published in the
    last RECHECK_DAYS. An upshot is written once and a stored article never fetched again, so without this a fix the
    article adds later (Cacti, Rootways in 2026-12) never reaches the story. Flaws with no CVE count too: later stories
    pass on a fix by CVE, so this is the only way one of those learns of it. [] but in the RECHECK_HOUR build."""
    # ponytail: one build a day by the clock, no per-story state; a failed build at that hour skips a day.
    if now().hour != RECHECK_HOUR:
        return []
    cutoff = now() - timedelta(days=RECHECK_DAYS)
    return [i["url"] for i in items if (x := i.get("exploited")) and x.get("kind", "flaw") == "flaw"
            and x.get("fix") != "patch" and i.get("tldr") and datetime.fromisoformat(i.get("published") or i["date"]).astimezone(timezone.utc) > cutoff]


def add_reading_times(items, articles=None, texts=None, refetch=()):
    """Runs extract.mjs, which stores each new story's article for the reader, and fills in "minutes" from it or from whole
    articles in feeds (`articles`, {url: html}). Only the number is kept here. 0 means blocked: shown as nothing, and retried.
    Never estimated from a summary, which would make every article about a minute. Returns an error if the reader's store
    couldn't be updated."""
    articles = articles or {}
    for i in items:
        if not i.get("minutes") and i["url"] in articles:
            i["minutes"] = max(1, round(words_in(articles[i["url"]]) / WORDS_PER_MINUTE))
    payload = {"items": [{k: i.get(k) for k in ("url", "publisher", "title", "minutes")} for i in items],
               "feeds": {i["url"]: articles[i["url"]] for i in items if i["url"] in articles},
               "textFor": [i["url"] for i in items if wants_tldr(i)] if texts is not None else [],
               "refetch": list(refetch) if texts is not None else []}
    try:
        r = subprocess.run(["node", str(ROOT / "extract.mjs")], input=json.dumps(payload), capture_output=True, text=True, timeout=1800)
    except (OSError, subprocess.TimeoutExpired) as e:
        return str(e)
    if r.stderr:
        print(r.stderr, end="")
    if r.returncode:
        return f"extract.mjs exited {r.returncode}"
    try:
        out = json.loads(r.stdout)
        found = out["words"]
    except (ValueError, KeyError, TypeError) as e:  # reported like any other reader failure, not a lost build
        return f"extract.mjs gave bad output: {e!r}"
    if texts is not None:
        texts.update(out.get("texts") or {})  # article text for TL;DRs, handed back rather than kept
    for i in items:
        words = found.get(i["url"])
        if not i.get("minutes") and words is not None:
            i["minutes"] = max(1, round(words / WORDS_PER_MINUTE)) if words else 0
    return out.get("error")


TLDR_LIMIT = 60  # summaries written per build; a backlog (a backfill, a redo) spreads over later builds
TLDR_PROMPT = """You write the TL;DR at the top of a tech news article, for a senior engineer who wants to act on it
straight away. Return 2 to 4 bullets, each under 25 words. Lead with what happened, then who or what is affected,
then the fix or action if the article gives one (if it gives none, leave action out: never write that it gives none). If the
article identifies the flaw it reports by CVE ID, name it (at most two), not CVEs it cites for background. Use only facts stated in the article: never add a version, CVE,
number, date or name that isn't in the text, and copy any you use exactly, but write dates month first ("December 5")
even where the article writes "5 December". Keep the article's limits: what it says "may" or "could" happen, holds "in
certain circumstances", is "reported" or "claimed", or applies to only some users, products or setups (on-premises only,
one investigated system), say the same way, and keep any caveat it puts on a claim (that attempts may not have worked,
that no compromise is confirmed). Say what caused what only as the article does, in its direction. Credit a claim to
whoever the article credits it to (the vendor, the researchers, a regulator), never to "the article". No hype, no
speculation. Plain sentences, no markdown."""
BULLETS = {"type": "array", "items": STR, "minItems": 2, "maxItems": 4}
TLDR_SCHEMA = obj(bullets=BULLETS)
# For an exploited flaw, the same call says whether its fix is out: the whole article knows what a feed's excerpt may not.
TLDR_FIX = f"""
Also say what the article says is out for the exploited flaw: fix is {FIX_VALUES}; fix_evidence is the words from the article that say so, copied exactly, else ""."""
TLDR_FIX_SCHEMA = obj(bullets=BULLETS, fix=FIX, fix_evidence=STR)


# A flaw flagged after it was published (CISA listed it later, or it predates the flag) never went through the checks that
# read its remedy: those run when a story is scored and summarized. Its upshot, written and checked from the whole article,
# usually says: read it there, once.
UPSHOT_FIX_PROMPT = f"""You read the summary of a news story about an exploited security flaw. Say what it says is out for the
flaw: fix is {FIX_VALUES}; fix_evidence is the words from the summary that say
so, copied exactly, else ""."""
UPSHOT_FIX_SCHEMA = obj(fix=FIX, fix_evidence=STR)
LATE_FIX_LIMIT = 20  # upshots read per build: the first build after this shipped has a backlog; later ones, a stray listing


def apply_fix(items, item, fix):
    """Records a flagged flaw's remedy, read from its whole article or its upshot: over the excerpt's, but a remedy once out
    stays out, and a listed flaw is never "no patch yet". The same CVE's other stories move up with it: one article may
    say what another doesn't. Returns the remedy this story's own text gives."""
    x = item.get("exploited") or {}
    if x.get("kev"):
        fix = kev_fix(fix)
    if fix:
        x["fix"] = best_fix(x.get("fix"), fix) if fix != "none" else x.get("fix") or "none"
    if fix in ("patch", "mitigation"):
        mark_fixed(items, item.get("cves", []), fix)
    return fix


def add_late_fixes(items, limit=LATE_FIX_LIMIT):
    """Reads the remedy of flagged flaws that have none from their upshot, checked against it like every other claim, and
    marks each read (`fix_read`) so it's asked once. A failed call leaves it for the next build."""
    todo = [i for i in items if (x := i.get("exploited")) and x.get("kind", "flaw") == "flaw" and "fix" not in x
            and not x.get("fix_read") and i.get("tldr")][:limit]

    def one(item):
        text = " ".join(item["tldr"])
        try:
            res = llm(UPSHOT_FIX_PROMPT, json.dumps({"title": item["title"], "summary": text}), UPSHOT_FIX_SCHEMA, whole=True)
        except Exception as e:
            print(f"::warning::reading the remedy failed for {item['url']}: {e}")
            return item, None, False
        return item, verified_fix(res, {"title": item["title"], "excerpt": text}), True

    with ThreadPoolExecutor(SCORE_WORKERS) as ex:
        for item, fix, ok in ex.map(one, todo):
            if not ok:
                continue
            item["exploited"]["fix_read"] = True
            apply_fix(items, item, fix)
    return len(todo)


TLDR_CHECK = 4  # verify_tldr's version; raise it when the check accepts more, and the upshots it emptied are tried again


def wants_tldr(i):
    """Whether a story's upshot is still to write from its article: it has none, has one written from its CVEs, or had
    one emptied by an older verify_tldr."""
    return "tldr" not in i or i.get("tldr_from") == "cves" or (i["tldr"] == [] and i.get("tldr_check") != TLDR_CHECK)


def verify_tldr(bullets, text):
    """Keeps the bullets whose every figure is in the article (cves.figures_hold). A wrong number in an "act now"
    summary is worse than no summary. [] under two left."""
    source = flat(text)
    kept = [b.strip() for b in bullets if b.strip() and figures_hold(b, source)]
    return kept if len(kept) >= 2 else []


def cve_facts(item):
    """What a story whose article can't be read is summarized from: its title, summary and feed excerpt, and for each CVE
    it names that has a page (written by an earlier build), the brief's sources (NVD's description, the affected systems
    and their fixed versions, CISA's listing and required action, its SSVC rating, exploit code; never CISA's deadline for
    federal agencies) and the brief itself. "" when none of its CVEs has a page yet."""
    pages = [(c, p) for c in item.get("cves", []) if (p := cve_page(c)).get("id")]
    story = {"publisher": item.get("publisher", ""), "title": item["title"],
             "summary": f"{item.get('summary', '')} {item.get('excerpt') or ''}".strip()}
    out = []
    for c, p in pages:
        if (kev := p.get("kev")) and CISA_STOCK.search(kev.get("action", "")):
            p = p | {"kev": kev | {"action": ""}}  # CISA's standard wording, which an upshot mustn't repeat
        brief = {k: " ".join(s for s in re.split(r"(?<=[.!?])\s+", v) if not CISA_STOCK.search(s))
                 for k, v in (p.get("brief") or {}).items()}
        out.append(brief_sources(c, p, [story]) + "".join(f"\nBrief, {k}: {v}" for k in BRIEF_KEYS if (v := brief.get(k))))
    return "\n\n".join(out)


# Phrases of CISA's standard required action ("Apply mitigations per vendor instructions… or discontinue use of the
# product…"), the same for every listing, so they say nothing about this flaw.
CISA_STOCK = re.compile(r"vendor instructions|discontinue use|\bBOD \d|Forensics Triage|internet exposure|Stakeholders are responsible", re.I)
TLDR_CVES = """
The article itself couldn't be read. In its place you're given the story's title and summary, and what NVD, CISA and the
digest's CVE pages say about the CVEs it names: treat all of that as the article. Lead with what the story reports. For
the action, name the step specific to this product (the fixed version, the setting or workaround), never CISA's standard
required action ("apply mitigations per vendor instructions… or discontinue use"), and never a deadline."""


def add_tldrs(items, texts, limit=TLDR_LIMIT, recheck=()):
    """Writes each story's TL;DR once, from its article text (`texts`, {url: text}), checked by verify_tldr. A story
    whose summary didn't survive the check gets [], so it isn't retried until the check changes (TLDR_CHECK); a failed
    call leaves it for the next build.
    A story with no text that names CVEs is written from cve_facts instead, checked against them, and marked
    `tldr_from: "cves"`, so the first build that reads its article writes it again from the text. A story in `recheck`
    (rechecks: an unpatched flaw, its article fetched again) is written again too, and the new upshot kept only if its
    article now says more is out (none to mitigation, or to a patch), marked `tldr_at`; else the old one stays."""
    def source(i):
        if (wants_tldr(i) or i["url"] in recheck) and texts.get(i["url"]):
            return texts[i["url"]], False
        if "tldr" not in i and (facts := cve_facts(i)):
            return facts, True
        return None
    todo = [(i, *src) for i in items if (src := source(i))][:limit]

    def one(job):
        item, text, from_cves = job
        x = item.get("exploited") or {}
        flagged = bool(x) and x.get("kind", "flaw") == "flaw"  # a compromise has steps, not a patch
        prompt = TLDR_PROMPT + (TLDR_CVES if from_cves else "")
        payload = json.dumps({"title": item["title"], "article": text})
        try:
            if flagged:
                res = llm(prompt + TLDR_FIX, payload, TLDR_FIX_SCHEMA, whole=True)
                bullets, fix = res["bullets"], verified_fix(res, {"title": item["title"], "excerpt": text})
            else:
                bullets, fix = llm(prompt, payload, TLDR_SCHEMA), None
        except Exception as e:
            print(f"::warning::TL;DR failed for {item['url']}: {e}")
            return item, None, None, from_cves
        if from_cves:  # CISA's standard wording, should the model repeat it anyway
            bullets = [b for b in bullets if not CISA_STOCK.search(b)]
        return item, verify_tldr(bullets, f"{item['title']}\n{text}"), fix, from_cves  # the model sees the title too

    # Every remedy as it was, and each compared with what its own article says: a story earlier in the loop raises the
    # others that share its CVE (apply_fix), which mustn't make their own news look old.
    before = {item["url"]: (item.get("exploited") or {}).get("fix") for item, *_ in todo}
    with ThreadPoolExecutor(SCORE_WORKERS) as ex:
        for item, tldr, fix, from_cves in ex.map(one, todo):
            own = apply_fix(items, item, fix)
            if tldr is None:
                continue
            if item["url"] in recheck and item.get("tldr"):
                if not tldr or FIX_RANK.get(own, -1) <= FIX_RANK.get(before[item["url"]], -1):
                    continue  # nothing new is out (or the rewrite failed its check): the upshot stays as it was
                item["tldr_at"] = now().isoformat(timespec="seconds")
            if from_cves:
                item["tldr_from"] = "cves"
            elif item.pop("tldr_from", None) and not tldr:  # the article's didn't pass the check: the CVEs' one stays
                continue
            item["tldr"] = [typeset(b) for b in tldr]
            if tldr:
                item.pop("tldr_check", None)
            else:
                item["tldr_check"] = TLDR_CHECK
    return len(todo)


def run_summary(feeds, feeds_failed, new, scores, kept, repeated, health):
    """Markdown for the Actions run page: what this build saw, kept and nearly kept."""
    title = {i["url"]: i for i in new}
    scored = {u: r for u, r in scores.items() if r}
    near = sorted(((r, title[u]) for u, r in scored.items() if r["relevance"] == MIN_RELEVANCE[r["category"]] - 1),
                  key=lambda x: (x[0]["category"], x[1]["title"]))
    # Kind: what the article's score called the piece, which decides an AI story a point under its bar (passes).
    row = lambda r, i: f"| {r['category']} | {r['relevance']} | {r.get('piece', '')} | {i['publisher']} | [{i['title']}]({i['url']}) |"
    lines = [
        "## Upshot build", "",
        f"**Feeds:** {feeds} fetched, {feeds_failed} failed · **New stories:** {len(new)} · **Scored:** {len(scored)}"
        f" ({len(new) - len(scored)} failed, retried next run) · **Kept:** {len(kept)} · **Dropped as repeats:** {len(repeated)}"
        f" · **Exploited:** {sum(1 for i, _ in kept if i.get('exploited'))}"  # how often the flag fires: is the feed still calm?
        f" ({sum(1 for i, r in kept if i.get('exploited') and r['relevance'] < MIN_RELEVANCE[r['category']])} below the bar)", "",
    ]
    if kept:
        lines += ["### Kept", "", "| Category | Score | Kind | Source | Story |", "|---|---|---|---|---|", *(row(r, i) for i, r in kept), ""]
    if repeated:
        lines += ["### Dropped as repeats", "", *(f"- {i['publisher']}: {i['title']}" for i in repeated), ""]
    if near:
        lines += ["### One point under the bar", "", "| Category | Score | Kind | Source | Story |", "|---|---|---|---|---|", *(row(r, i) for r, i in near), ""]
    if health:
        lines += ["## Feed health", "", health, ""]
    return "\n".join(lines) + "\n"


def update_feed_health(health, results, today):
    """health: {feed_url: first_failure_date}; results: {feed_url: fetched ok} for every feed in the OPML.
    Returns feeds dead for DEAD_AFTER_DAYS+. Feeds no longer in the OPML stop being tracked."""
    for url in [u for u in health if u not in results]:
        del health[url]
    for url, ok in results.items():
        if ok:
            health.pop(url, None)
        else:
            health.setdefault(url, today.isoformat())
    limit = (today - timedelta(days=DEAD_AFTER_DAYS)).isoformat()
    return sorted(u for u, since in health.items() if since <= limit)


def silent_feeds(fetched, today):
    """Feeds that load but have stopped saying anything usable: no entries, no readable dates, or no recent post."""
    out = {}
    for url, res in fetched.items():
        if res is None:
            continue
        dated = [t for e in res[1] if (t := entry_time(e))]
        if not res[1]:
            out[url] = "no entries"
        elif not dated:
            out[url] = "entries have no readable dates, so every story is skipped"
        elif (newest := max(dated).date()) < today - timedelta(days=SILENT_AFTER_DAYS):
            out[url] = f"last post {newest.isoformat()}"
    return out


def feed_links(page_html, base):
    """Feeds a page advertises with <link rel="alternate" type="application/rss+xml"> (or atom)."""
    found = [urllib.parse.urljoin(base, href) for tag, href in link_tags(page_html)
             if "alternate" in tag.lower() and re.search(r'type=["\']application/(rss|atom)\+xml', tag, re.I)]
    return list(dict.fromkeys(found))


def discover_feeds(site):
    try:
        return feed_links(get(site, 400_000).decode("utf-8", "replace"), site)
    except Exception:
        return []


def feed_health_report(names, dead, silent, moved, suggestions):
    """Markdown for the Feed health issue and the run summary; empty when every feed is fine."""
    # Suggestions and redirect targets come from other sites' pages and servers: without its backticks and whitespace, an
    # address can't break out of its code span into the public issue (links, @mentions).
    code = lambda u: "`" + re.sub(r"[`\s]", "", u) + "`"
    line = lambda u, why: f"- **{names.get(u, u)}** {code(u)}: {why}" + "".join(f"\n  - maybe {code(s)}" for s in suggestions.get(u, []))
    out = []
    if dead:
        out += [f"### Failing for {DEAD_AFTER_DAYS}+ days", "", *(line(u, "every fetch errors") for u in dead), ""]
    if silent:
        out += ["### Loading, but silent", "", *(line(u, why) for u, why in sorted(silent.items())), ""]
    if moved:
        out += ["### Moved (permanent redirect)", "", *(f"- **{names.get(u, u)}** {code(u)} → {code(to)}" for u, to in sorted(moved.items())), ""]
    if not out:
        return ""
    return "Fix these in `feeds.opml`. This issue updates every build and closes itself once all feeds are healthy.\n\n" + "\n".join(out)


def add_chunk(data, chunk, dups, recent, kept, repeated):
    """Puts one repeat-checked batch on the site: new stories are added, repeats hand their flag (or, from the original
    source, their URL) to the copy already there. Appends to `kept` and `repeated`, and keeps `recent` the headlines on the site."""
    recent_titles, covered = {norm(t) for t in recent}, set()
    headline = {}  # batch index -> the headline its story has on the site, so a repeat of a repeat finds it
    renamed = {}  # norm(headline) -> the original source's, once it took the story over: later repeats still find it
    for n, (item, r) in enumerate(chunk):
        dup_of = dups.get(item["url"])
        repeat = repeats(dup_of, n, covered, recent_titles)
        covered.add(n)
        headline[n] = item["title"]
        if repeat:
            target = headline[int(dup_of)] if str(dup_of).strip().isdigit() else dup_of
            target = renamed.get(norm(target), target)
            if upgrade_source(data["items"], target, item, r, data.get("weekly")):
                renamed[norm(target)] = item["title"]
                kept.append((item, r))
                # The story's headline is now this one: a later batch is shown it, and quotes it, in place of the old
                recent[:] = [t for t in recent if norm(t) != norm(target)] + [item["title"]]
                carry_flag(data["items"], item["title"], item["exploited"], item["cves"])
            else:
                headline[n] = target
                repeated.append(item)
                carry_flag(data["items"], target, item["exploited"], item["cves"])
            continue
        kept.append((item, r))
        recent.append(item["title"])
        data["items"].append({k: item[k] for k in ("date", "published", "title", "url", "publisher", "cves")}
                             | {"category": r["category"], "summary": typeset(r["summary"]), "relevance": r["relevance"],
                                "added": now().isoformat(timespec="seconds")}  # drives "new since last visit"
                             | ({"exploited": item["exploited"]} if item["exploited"] else {}))


def main():
    today = now().astimezone(SITE_TZ).date()
    state = json.loads(STATE.read_text()) if STATE.exists() else {"seen": {}, "failing_since": {}}
    data_path = SITE / "data.json"
    data = json.loads(data_path.read_text()) if data_path.exists() else {"items": [], "weekly": None}
    published = {id(i) for i in data["items"]}  # on the site already: these never give up their place
    # Re-keyed on every load, so a key url_key would write differently (one with a trailing slash) still matches its
    # story and nothing is scored twice. Of two keys that become one, the later date stays.
    seen = {url_key(u): d for u, d in sorted(state["seen"].items(), key=lambda kv: kv[1])}
    feeds = read_opml(ROOT / "feeds.opml")

    def safe_fetch(feed):
        try:
            return feed[1], fetch(feed)
        except Exception as e:
            print(f"::warning::feed failed: {feed[1]}: {e}")
            return feed[1], None

    with ThreadPoolExecutor(12) as ex:
        fetched = dict(ex.map(safe_fetch, feeds))
    cutoff = now() - timedelta(days=FRESH_DAYS)
    new, urls = [], set()
    for feed_url, res in fetched.items():
        if res:
            try:
                found = candidates(*res, seen, cutoff)
            except Exception as e:  # entries that can't be read: a failed feed like any other, and only this feed
                print(f"::warning::feed failed: {feed_url}: {e}")
                fetched[feed_url] = None
                continue
            for c in found:
                if url_key(c["url"]) not in urls:
                    urls.add(url_key(c["url"]))
                    new.append(c)
    dead = update_feed_health(state["failing_since"], {u: r is not None for u, r in fetched.items()}, today)
    feeds_failed = sum(r is None for r in fetched.values())
    print(f"{len(feeds)} feeds, {feeds_failed} failed, {len(new)} new items")

    week_ago = (today - timedelta(days=DEDUPE_DAYS)).isoformat()
    recent = [i["title"] for i in data["items"] if i["date"] >= week_ago]
    articles = feed_articles(fetched)
    scores = score_articles(new, score_each(new), articles)
    failed = sum(1 for r in scores.values() if r is None)
    kev = fetch_kev()
    passing = []
    for item in new:
        r = scores.get(item["url"])
        if not r:  # left unseen, so the next run retries it
            continue
        seen[url_key(item["url"])] = item["date"]
        item["cves"] = cves(f"{item['title']} {item['excerpt']}")
        if item["cves"] and (out := verified_fix(r, item)) in ("patch", "mitigation"):  # even one that isn't published
            mark_fixed(data["items"], item["cves"], out)
        flag = exploited(item, r, kev)
        if passes(r, flag):
            passing.append((item | {"summary": typeset(r["summary"]), "exploited": flag}, r))

    kept, repeated = [], []
    for n0 in range(0, len(passing), BATCH):
        chunk = passing[n0:n0 + BATCH]
        try:
            dups = find_repeats([i for i, _ in chunk], recent)
        except Exception as e:  # unsee them so the next run scores and checks them again
            print(f"::warning::repeat check failed: {e}")
            for item, _ in chunk:
                seen.pop(url_key(item["url"]), None)
            continue
        add_chunk(data, chunk, dups, recent, kept, repeated)

    keep = (today - timedelta(days=KEEP_DAYS)).isoformat()
    data["items"] = cap_per_day([i for i in data["items"] if i["date"] >= keep], published)
    on_site = {i["url"] for i in data["items"]}
    kept = [(i, r) for i, r in kept if i["url"] in on_site]
    state["seen"] = {u: d for u, d in seen.items() if d >= keep}

    weekly = data.get("weekly")
    if not weekly or weekly["window_end"] != today.isoformat():
        try:
            data["weekly"] = pick_weekly(data["items"], today) or weekly
        except Exception as e:
            print(f"::warning::weekly pick failed: {e}")

    texts, recheck = {}, rechecks(data["items"])
    reader_error = add_reading_times(data["items"], articles, texts, recheck)
    print(f"TL;DRs written: {add_tldrs(data['items'], texts, recheck=set(recheck))}")
    for i in data["items"]:  # the upshot is written from the whole article, so it names the CVEs an excerpt cuts off
        i["cves"] = own_cves(i)
    tag_kev(data["items"], kev)
    gone = retracted()
    for i in data["items"]:
        if i["url"] in gone:
            i.pop("exploited", None)  # retracted by hand: not-exploited.txt
    print(f"Remedies read from upshots: {add_late_fixes(data['items'])}")  # flaws flagged after they were published
    print(f"CVE pages, NVD calls: {update_cves(data, kev, repeated, llm=llm, today=today)}")
    # Last: an edition is written from the upshots and the CVEs' scores above.
    written = editions.update(data, now().astimezone(SITE_TZ), SITE / "weeks", llm,
                              lambda title, jpeg: llm_image(editions.JUDGE_PROMPT, f"Story: {title}", jpeg, editions.JUDGE_SCHEMA),
                              get, REMEDY, SITE_URL, (today - timedelta(days=KEEP_DAYS)).isoformat(), state)
    print(f"Weekly Upshot editions written: {', '.join(written) or 'none'}")
    data["generated_at"] = now().isoformat(timespec="seconds")
    data["tz"] = SITE_TZ.key
    data["audio"] = AUDIO_URL
    data["icons"] = fetch_icons({i["publisher"] for i in data["items"]} | set(SITE_LINKS))
    data["iconArt"] = {s: art for s in data["icons"] if (art := icon_art(ICONS / f"{s}.png"))}
    data["sources"] = read_sources(ROOT / "feeds.opml")
    data["publishers"] = sorted({name for name, _ in feeds if name})  # every feed's name, for the page's Settings › Muted publishers
    data_path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    for name, xml in feeds_for(data["items"], data.get("weekly")).items():
        (SITE / name).write_text(xml)
    eds = [json.loads((SITE / "weeks" / f"{e['week']}.json").read_text()) for e in data["editions"]]
    (SITE / "weekly.xml").write_text(editions.rss(eds, SITE_URL, xml_esc, lambda at: format_datetime(datetime.fromisoformat(at))))
    write_og(data, today)
    STATE.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n")
    names = {u: t for t, u in feeds}
    silent = silent_feeds(fetched, today)
    with ThreadPoolExecutor(8) as ex:  # rare: only feeds already in trouble
        sites = {u: SITE_LINKS.get(names[u]) or urllib.parse.urljoin(u, "/") for u in [*dead, *silent]}
        suggestions = dict(zip(sites, ex.map(lambda u: [f for f in discover_feeds(sites[u]) if f != u], sites)))
    health = feed_health_report(names, dead, silent, {u: m for u, m in MOVED.items() if u in names}, suggestions)
    (ROOT / "feed-health.md").write_text(health)

    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a") as f:
            f.write(run_summary(len(feeds), feeds_failed, new, scores, kept, repeated, health))

    if new and failed == len(new):
        sys.exit("every scoring call failed; check CLAUDE_CODE_OAUTH_TOKEN and the Claude Code CLI")
    # Published anyway: the stories show the reader's fallback until a later build stores their text. The workflow
    # fails the run after committing, so the outage still gets noticed.
    (ROOT / "reader-error.txt").write_text(f"couldn't update the reader's articles: {reader_error}\n" if reader_error else "")
    if reader_error:
        print(f"::error::couldn't update the reader's articles: {reader_error}")


if __name__ == "__main__":
    main()
