"""CVE pages: for every CVE a story on the site names, what its page in the reader shows (docs/architecture/security.md).

Each CVE gets site/cves/<CVE>.json, read only when its page opens, and a short summary in data.json under `cves` for the
list. The file is also the build's cache: a CVE is checked again after a day while a story on it is new, else after a
week, and NVD's change history and CVE.org's record are read again only when NVD's record has changed since.

Sources, all free and keyless: NVD (record and change history), CVE.org (CISA's SSVC rating, affected products, the
weakness's name), MITRE's CWE list, FIRST's EPSS, and CISA's Known Exploited Vulnerabilities catalog (read by build.py).
"""
import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

DIR = Path(__file__).parent / "site" / "cves"
NAMES = None  # site/stack-names.json beside DIR unless set (tests)
UA = "upshot/1.0 (+https://github.com/davelevine/upshot)"
NVD_URL = "https://services.nvd.nist.gov/rest/json/cves/2.0?cveId="
HISTORY_URL = "https://services.nvd.nist.gov/rest/json/cvehistory/2.0?cveId="
CVE_ORG_URL = "https://cveawg.mitre.org/api/cve/"
CWE_URL = "https://cwe-api.mitre.org/api/v1/cwe/weakness/"
EPSS_URL = "https://api.first.org/data/v1/epss?scope=time-series&cve="
POC_URL = "https://raw.githubusercontent.com/nomi-sec/PoC-in-GitHub/master/{year}/{cve}.json"  # public exploit repos, by CVE
HN_URL = "https://hn.algolia.com/api/v1/search?tags=story&query="
HN_MIN, HN_LOUD = 20, 100       # a Hacker News story with this many points is listed; this many, this week, is trending
BRIEF_LIMIT = 20                # briefs written per build: the first after this shipped has a backlog
# Keyless NVD allows 5 requests in 30 seconds: a build makes at most this many, this far apart. A new CVE takes two.
NVD_CALLS, NVD_PAUSE = 20, 6
NEW_DAYS = 14                  # a CVE with a story this young is checked daily, others weekly
TREND_DAYS = 7                 # trending: this many days' coverage
EPSS_KEEP = 90                 # days of EPSS history kept, for spotting jumps
EPSS_JUMP = .1                 # a rise this big in a day is an event, as is crossing 50%
EPSS_SHIFT = 5, .25            # a day this many CVEs (and this share of them) jump is FIRST's model changing, not news
GROUPS = ("exploitation", "advisories", "scores", "coverage", "record")  # an event's kind, for the page's highlights

# Where a reference points, by address: NVD tags a Metasploit module "Third Party Advisory", so the address decides first.
EXPLOIT = re.compile(r"metasploit|exploit-db\.com|packetstorm|nuclei-templates|/poc\b|proof-of-concept", re.I)
PATCH = re.compile(r"git\.kernel\.org/stable|/commit/[0-9a-f]{7,}", re.I)
VENDORS = {"cert-portal.siemens.com": "Siemens", "psirt.global.sonicwall.com": "SonicWall", "msrc.microsoft.com": "Microsoft",
           "security.paloaltonetworks.com": "Palo Alto Networks", "fortiguard.com": "Fortinet", "fortiguard.fortinet.com": "Fortinet",
           "sec.cloudapps.cisco.com": "Cisco", "support.apple.com": "Apple", "chromereleases.googleblog.com": "Google",
           "access.redhat.com": "Red Hat", "ubuntu.com": "Ubuntu", "www.debian.org": "Debian", "security-tracker.debian.org": "Debian",
           "www.vmware.com": "VMware", "support.broadcom.com": "Broadcom", "www.ivanti.com": "Ivanti", "forums.ivanti.com": "Ivanti",
           "kb.cert.org": "CERT/CC", "www.oracle.com": "Oracle", "helpx.adobe.com": "Adobe", "security.netapp.com": "NetApp"}
# Repos that index under a CVE but don't exploit it: detection, scanning, patches and the like.
NOT_EXPLOIT = re.compile(r"detect|scan|check|nuclei|template|yara|sigma|rule|audit|vulnerable.?test|lab\b|patch|protect|mitigat|fix|harden|waf|defen|block|monitor|ioc", re.I)
QUIET = re.compile(r"openwall\.com|seclists\.org|lists\.|mailing|cisa\.gov/known-exploited", re.I)  # discussion, not news


def now():
    return datetime.now(timezone.utc)


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def kev_entry(v):
    """A CISA catalog entry as the CVE page shows it: when CISA listed it, the deadline it set agencies, and ransomware use."""
    return {"added": v.get("dateAdded", ""), "due": v.get("dueDate", ""), "name": v.get("vulnerabilityName", ""),
            "ransomware": v.get("knownRansomwareCampaignUse") == "Known", "action": v.get("requiredAction", ""),
            "vendor": v.get("vendorProject", "").strip(), "product": v.get("product", "").strip()}


def utc(stamp):
    """An ISO time with its offset: NVD's history leaves it off, and means UTC."""
    return stamp if re.search(r"(Z|[+-]\d\d:\d\d)$", stamp) else stamp + "+00:00"


def short_day(day):
    d = date.fromisoformat(day[:10])
    return f"{d:%b} {d.day}, {d.year}"


# --- Reading the sources -----------------------------------------------------------------------------------------------

def nvd_record(cve):
    """NVD's record: when it was published and last changed, its CVSS (3.1 first, the version advisories quote; the
    primary source's when there are several), weakness, description, and every reference with its tags. None if NVD
    doesn't have the CVE yet (reserved, or mistyped in a story)."""
    found = get_json(NVD_URL + cve).get("vulnerabilities") or []
    if not found:
        return None
    c = found[0]["cve"]
    metrics = c.get("metrics", {})
    rated = next((metrics[k] for k in ("cvssMetricV31", "cvssMetricV40", "cvssMetricV30") if metrics.get(k)), None)
    out = {"published": utc(c.get("published", "")), "modified": utc(c.get("lastModified", "")),
           "description": next((d["value"] for d in c.get("descriptions", []) if d.get("lang") == "en"), ""),
           "refs": {r["url"]: r.get("tags", []) for r in c.get("references", [])}, "scored": {}}
    if rated:
        m = next((m for m in rated if m.get("type") == "Primary"), rated[0])["cvssData"]
        out["cvss"] = {"score": m["baseScore"], "severity": m.get("baseSeverity", "").title(), "version": m.get("version", ""),
                       "vector": m.get("vectorString", "")}
    for k, ms in metrics.items():  # every 3.x vector's score, to name the score a history entry added
        if k.startswith("cvssMetricV3"):
            for m in ms:
                out["scored"][m["cvssData"]["vectorString"].split("/", 1)[-1]] = (m["cvssData"]["baseScore"], m["cvssData"].get("baseSeverity", "").title())
    cwe = next((d["value"] for w in c.get("weaknesses", []) for d in w.get("description", []) if d["value"].startswith("CWE-")), None)
    if cwe:
        out["cwe"] = cwe
    out["systems"] = systems(c.get("configurations", []))
    out["patched"] = any("Patch" in t for t in out["refs"].values()) or any(s["fixed"] for s in out["systems"])
    return out


def vkey(v):
    return [(0, int(x), "") if x.isdigit() else (1, 0, x) for x in re.split(r"[.\-_]", v)]


def systems(configurations):
    """What NVD's analysis says is vulnerable (CPE matches), a product each: its kind ("a" application, "o" operating system
    or firmware, "h" device), vendor, product, the versions that fix it (where NVD gives a range's end) and how many
    pinned versions it lists. Platforms a product merely runs on aren't marked vulnerable, so they're left out."""
    prods = {}
    for cfg in configurations:
        for node in cfg.get("nodes", []):
            for m in node.get("cpeMatch", []):
                if not m.get("vulnerable"):
                    continue
                part, vendor, product, version = (m["criteria"].split(":") + [""] * 6)[2:6]
                p = prods.setdefault((part, vendor, product), {"fixed": set(), "pinned": set()})
                if m.get("versionEndExcluding"):
                    p["fixed"].add(m["versionEndExcluding"])
                elif version not in ("*", "-", ""):
                    p["pinned"].add(version)
    return [{"part": k[0], "vendor": k[1], "product": k[2], "fixed": sorted(v["fixed"], key=vkey), "versions": len(v["pinned"])}
            for k, v in prods.items()]


def tidy_cwe(name):
    """A weakness's name in sentence case, short form first: MITRE's "Improper Neutralization of ... ('OS Command Injection')"
    is "OS command injection", and "Use After Free" is "Use after free". All-caps words (OS, SQL, XML) stay."""
    short = re.search(r"\('([^']+)'\)", name or "")
    name = (short.group(1) if short else name or "").strip()
    words = name.split()
    if not words:
        return ""
    out = [w if (w.isupper() and len(w) > 1) or n == 0 else w.lower() for n, w in enumerate(words)]
    return " ".join(out)[0].upper() + " ".join(out)[1:]


def cve_org(cve):
    """CVE.org's record: when the ID was reserved and published, by whom (as the vendor writes its name), the weakness's
    name, what's affected (as display names, and as [vendor, product] pairs for those with a vendor), and CISA's SSVC
    rating (exploitation none, poc or active)."""
    d = get_json(CVE_ORG_URL + cve)
    meta, cna = d.get("cveMetadata", {}), d.get("containers", {}).get("cna", {})
    vendors = [a.get("vendor", "") for a in cna.get("affected", []) if a.get("vendor") not in (None, "", "n/a")]
    short = meta.get("assignerShortName", "")
    out = {"reserved": meta.get("dateReserved", ""), "published": meta.get("datePublished", ""),
           "cna": next((v for v in vendors if v.lower().startswith(short.lower())), short) if short else "",
           "affected": sorted({product_name(a.get("vendor"), a["product"]) for a in cna.get("affected", []) if a.get("product") not in (None, "", "n/a")})[:6]}
    pairs = {product_name(a.get("vendor"), a["product"]): [a["vendor"].strip(), a["product"].strip()] for a in cna.get("affected", [])
             if a.get("product") not in (None, "", "n/a") and (a.get("vendor") or "").strip().lower() not in ("", "n/a", "unknown")}
    out["affected_pairs"] = [pairs[n] for n in out["affected"] if n in pairs]
    named = next((x for p in cna.get("problemTypes", []) for x in p.get("descriptions", []) if (x.get("cweId") or "").startswith("CWE-")), None)
    if named:
        out["cwe"], out["cwe_name"] = named["cweId"], named.get("description", "").removeprefix(named["cweId"]).strip(" :-")
    for adp in d.get("containers", {}).get("adp", []):
        for m in adp.get("metrics", []):
            other = m.get("other", {})
            if other.get("type") == "ssvc":
                opts = {k.lower(): v for o in other.get("content", {}).get("options", []) for k, v in o.items()}
                out["ssvc"] = {"exploitation": opts.get("exploitation", ""), "automatable": opts.get("automatable", ""),
                               "impact": opts.get("technical impact", "")}
    return out


def product_name(vendor, product):
    """"PHP" for PHP Group's PHP, "Linux" for Linux's Linux, "Fortinet FortiOS" otherwise: the vendor only where it adds something."""
    v, p = (vendor or "").strip(), product.strip()
    if not v or v.lower() in ("n/a", "unknown") or v.lower().startswith(p.lower()) or p.lower().startswith(v.split()[0].lower()):
        return p
    return f"{v} {p}"


def cwe_name(cwe):
    """MITRE's name for a weakness ("Use After Free"), or "" if MITRE doesn't list it (NVD-CWE-Other, a retired ID)."""
    try:
        return get_json(CWE_URL + cwe.removeprefix("CWE-"))["Weaknesses"][0]["Name"]
    except Exception:
        return ""


def nvd_history(cve):
    return get_json(HISTORY_URL + cve).get("cveChanges", [])


def fetch_epss(ids):
    """FIRST's EPSS for these CVEs with its last 30 days: {cve: {score, percentile, date, series: [[day, score], ...]}}."""
    out = {}
    for n in range(0, len(ids), 100):
        for d in get_json(EPSS_URL + ",".join(ids[n:n + 100])).get("data", []):
            series = [[s["date"], float(s["epss"])] for s in d.get("time-series", [])] + [[d["date"], float(d["epss"])]]
            out[d["cve"].upper()] = {"score": float(d["epss"]), "percentile": float(d["percentile"]), "date": d["date"], "series": series}
    return out


def fetch_pocs(cve, reserved=""):
    """Public exploit code on GitHub (PoC-in-GitHub's index): how many repos, the three most starred, how many more are
    detection or patch tools, and the day the first exploit repo was made (`first`). A repo made before the CVE was
    reserved is an index false match and is dropped."""
    try:
        repos = get_json(POC_URL.format(year=cve[4:8], cve=cve))
    except urllib.error.HTTPError as e:
        if e.code == 404:  # none indexed
            return {"count": 0, "top": [], "tools": 0}
        raise
    repos = [r for r in repos if r.get("created_at", "")[:10] >= reserved[:10]]
    tools = [r for r in repos if NOT_EXPLOIT.search(f"{r.get('full_name', '')} {r.get('description') or ''}")]
    code = sorted((r for r in repos if r not in tools), key=lambda r: -r.get("stargazers_count", 0))
    made = sorted(r["created_at"][:10] for r in code if r.get("created_at"))
    return {"count": len(code), "tools": len(tools), **({"first": made[0]} if made else {}),
            "top": [[r["full_name"], r["html_url"], r.get("stargazers_count", 0)] for r in code[:3]]}


def fetch_hn(cve):
    """Hacker News stories that name the CVE, with HN_MIN points or more, most voted first: [title, points, comments, at, url]."""
    hits = get_json(HN_URL + urllib.parse.quote(f'"{cve}"')).get("hits", [])
    hits = sorted((h for h in hits if (h.get("points") or 0) >= HN_MIN), key=lambda h: -h["points"])
    return [[h["title"], h["points"], h.get("num_comments") or 0, h["created_at"], f"https://news.ycombinator.com/item?id={h['objectID']}"]
            for h in hits[:3]]


# --- The brief ---------------------------------------------------------------------------------------------------------

BRIEF_PROMPT = """You write the brief on a CVE's page in a tech news digest, for a senior engineer deciding what to do about it.
The page already shows the CVSS score, EPSS, CISA's listing and dates, so don't restate them. From the sources given (NVD's
record, CISA's catalog entry and exploitation rating, public exploit code, and the digest's own story summaries), return
five sections, each at most 2 plain sentences and 45 words:
- summary: what the flaw is and which products and versions it affects.
- impact: what an attacker gains, and who is exposed.
- exploitation: who is exploiting it and since when, or that public exploit code exists.
- patch: the fixed versions, or that there is no fix or the product is end of life.
- mitigation: what to do now for this product, in plain words: the setting, workaround or check that applies to it.
  CISA's required action is generic ("apply mitigations per vendor instructions… or discontinue use"): use it only for a
  step specific to the product, never its standard wording, and never name a deadline.
Use only facts in the sources: never add a version, number, date or name that isn't there, and copy any you use exactly.
Where the sources don't cover a section, return "" for it: never write that the sources don't say. Don't refer to "the
sources", NVD or CISA as speakers unless attributing a claim matters. No hype, no markdown, no URLs."""
BRIEF_KEYS = ("summary", "impact", "exploitation", "patch", "mitigation")
BRIEF_SCHEMA = {"type": "object", "properties": {k: {"type": "string"} for k in BRIEF_KEYS}, "required": list(BRIEF_KEYS),
                "additionalProperties": False}


def brief_sources(cve, page, stories):
    """What the brief is written from, as plain lines; its hash says when the brief needs writing again."""
    kev, ssvc, cvss = page.get("kev"), page.get("ssvc"), page.get("cvss")
    msf = any("metasploit" in (e.get("link") or "") for e in page.get("record_events", []))
    code = [w for w, on in (("on GitHub", (page.get("pocs") or {}).get("count")), ("as a Metasploit module", msf)) if on]
    lines = [f"CVE: {cve}", f"NVD description: {page.get('title', '')} {page.get('description', '')}".strip(),
             page.get("cwe") and f"Weakness: {page.get('cwe_name', '')} ({page['cwe']})",
             cvss and f"CVSS {cvss['score']} {cvss['severity']}: {cvss['vector']}",
             page.get("systems") and "Affected: " + "; ".join(f"{s['vendor']} {s['product']}".replace("_", " ") + (f" (fixed in {', '.join(s['fixed'])})" if s["fixed"] else "")
                                                               for s in page["systems"][:12]),
             kev and f"CISA catalog: listed {kev['added']} as \"{kev['name']}\"; required action: {kev.get('action', '')}; "
                     f"known ransomware use: {'yes' if kev['ransomware'] else 'unknown'}",
             ssvc and f"CISA SSVC rating: exploitation {ssvc['exploitation']}, automatable {ssvc['automatable']}, technical impact {ssvc['impact']}",
             code and f"Public exploit code exists {' and '.join(code)}",
             *[f"Story ({i['publisher']}): {i['title']}. {i.get('summary', '')} {' '.join(i.get('tldr', []))}".strip() for i in stories]]
    return "\n".join(l for l in lines if l)


# Characters a source and a model write differently for the same thing: OpenAI's "GPT\u20116.2" (non-breaking hyphen),
# "Qwen3\u20138B" (en dash), "\u22120.2" (minus sign), "5.0\u00d7" (multiplication sign), "GPT\u20116.2\u2019s", and invisible joiners ("75\u2060%").
LOOKALIKES = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2013": "-", "\u2212": "-", "\u00d7": "x", "\u2019": "'",
                            "\u00ad": None, "\u200b": None, "\u2060": None, "\ufeff": None})


def plain(s):
    """Text as the checks against sources compare it, with LOOKALIKES folded, on both sides of every check."""
    return (s or "").translate(LOOKALIKES)


def flat(s):
    """A source as the checks search it: plain(), lowercase, its whitespace one space."""
    return " ".join(plain(s).lower().split())


def words(s):
    """Its words, plain(), without the punctuation around them or a possessive ("GPT-6.2's" is "GPT-6.2")."""
    return [w.strip("()[]{}\"'\u201c\u201d\u2018.,;:!?").removesuffix("'s").removesuffix("'S") for w in plain(s).split()]


def figure_forms(f):
    """A figure as a source may write it: as is, and when the text joins or pluralizes it ("under-16s"), with its
    hyphens as spaces and the plural of a number ("16s") dropped. A CVE ID or version only matches as written: spaced,
    it's a different string the source won't have."""
    bare = f[:-1] if len(f) > 1 and f.endswith("s") and f[-2].isdigit() else f
    return {f, bare, f.replace("-", " "), bare.replace("-", " ")}


def has_figure(f, source):
    """Whether a flat() source has the figure, in one of figure_forms, and not as part of a longer number
    (CVE-2026-1986 isn't in CVE-2026-19868, nor 2.1 in 12.1 or 2.1.9)."""
    return any(re.search(rf"(?<!\d)(?<!\d\.){re.escape(g)}(?!\.?\d)", source) for g in figure_forms(f.lower()))


def figures_hold(text, source):
    """Whether every figure in the text (a word with a digit: a version, date, count, amount, CVE ID) is in the flat()
    source. The one figure check behind upshots, briefs, editions and their headlines."""
    return all(has_figure(w, source) for w in words(text) if any(c.isdigit() for c in w))


def grounded(text, sources):
    """The sentences whose every figure is in the sources (figures_hold)."""
    source = flat(sources)
    return " ".join(s for s in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if s and figures_hold(s, source))


MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
DAY_FIRST = re.compile(rf"\b(\d{{1,2}}) ({MONTHS})(?: (\d{{4}}))?\b")
# After a name, the number is the name's: "Windows 11 May 2026 update", "Android 16 December patch". A date follows a
# lowercase word, punctuation, a weekday, or one of these at the start of a sentence.
DATE_LEADS = set("on by from since until till before after through between and or to of in for".split()) | {
    d.lower() for d in "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()}


def day_first(m):
    before = m.string[:m.start()].split()
    word = before[-1] if before else ""
    if word[:1].isupper() and word[-1:] not in ".!?:;,)" and word.lower() not in DATE_LEADS:
        return m[0]
    return f"{m[2]} {m[1]}" + (f", {m[3]}" if m[3] else "")


# British spellings the model copies from its sources, as whole words. -ise stems take -ize's endings; a general -ise
# rule would also catch "advise", "raised" and "enterprise".
IZE_STEMS = ("organ recogn real priorit optim initial author util standard custom minim maxim modern summar emphas critic "
             "categor visual serial deserial virtual container normal synchron token local parallel annual capital character "
             "monet subsid central decentral general special stabil legal final neutral formal personal commercial industrial "
             "mobil polar sanit apolog memor jeopard weapon").split()
SPELLINGS = {f"{s}is{e}": f"{s}iz{e}" for s in IZE_STEMS for e in ("e", "ed", "es", "ing", "er", "ers", "ation", "ations")}
# Not "centre", "defence", "licence" or "labour": British names keep them (National Cyber Security Centre, Ministry of
# Defence, the Labour Party). Not "analyses", which is also the plural of "analysis".
SPELLINGS |= {f"{w}our{e}": f"{w}or{e}" for w in ("behavi", "col", "fav", "hon", "neighb", "rum", "flav") for e in ("", "s", "ed", "ing")}
SPELLINGS |= {f"{w}{e}": f"{u}{e}" for w, u in (("analys", "analyz"), ("paralys", "paralyz"), ("practis", "practic"))
              for e in ("e", "ed", "ing")} | {"practises": "practices"}
SPELLINGS |= {f"{w}ll{e}": f"{w}l{e}" for w in ("mode", "labe", "signa", "trave", "fue") for e in ("ed", "ing")}
SPELLINGS |= {"favourite": "favorite", "favourites": "favorites", "offence": "offense", "catalogue": "catalog", "catalogues": "catalogs", "programme": "program",
              "programmes": "programs", "whilst": "while"}
SPELLING = re.compile(r"\b(" + "|".join(sorted(SPELLINGS, key=len, reverse=True)) + r")\b", re.I)


def typeset(s):
    """Written text in the site's typography and American English: an apostrophe between letters curly ("don't" is
    "don’t"), dates month first ("5 December 2026" is "December 5, 2026"), and British spellings American. Runs after
    any check against sources, which hold the original wording."""
    s = re.sub(r"(?<=\w)'(?=\w)", "’", s or "")
    s = DAY_FIRST.sub(day_first, s)
    american = lambda m: SPELLINGS[m[1].lower()].capitalize() if m[1][0].isupper() else SPELLINGS[m[1].lower()]
    return SPELLING.sub(american, s)


def write_brief(llm, cve, page, stories):
    """The brief, checked: a sentence with a figure not in its sources is dropped, and a section left empty is ""."""
    src = brief_sources(cve, page, stories)
    out = llm(BRIEF_PROMPT, src, BRIEF_SCHEMA, whole=True)
    page["brief"] = {k: typeset(grounded(out.get(k, ""), src)) for k in BRIEF_KEYS}
    page["brief_of"] = hashlib.sha1(src.encode()).hexdigest()


# --- Turning them into a timeline --------------------------------------------------------------------------------------

def kind(url, tags):
    """What a reference is, for the timeline: "exploit", "vendor" (an advisory from an affected vendor), "patch",
    "research", or None for discussion and catalog links, which aren't events."""
    host = (urlparse(url).hostname or "").removeprefix("www.")
    if EXPLOIT.search(url):
        return "exploit"
    if QUIET.search(url) or "Mailing List" in tags or "US Government Resource" in tags:
        return None
    if "Vendor Advisory" in tags or host in VENDORS or f"www.{host}" in VENDORS or "psirt" in host:
        return "vendor"
    if "Patch" in tags or PATCH.search(url):
        return "patch"
    return "research"


def vendor_of(url):
    host = urlparse(url).hostname or ""
    return VENDORS.get(host) or VENDORS.get(f"www.{host}") or host.removeprefix("www.")


def record_events(rec, org, history):
    """The timeline from the CVE's records: reserved and published (CVE.org), scored and assessed (NVD, CISA's SSVC),
    exploit code, advisories, fixes and research as references to them were added (NVD's history), and CISA's listing.
    Each is {at, g, t, d, link?, hot?}: when (UTC), its kind (GROUPS), what happened, a detail line, a link, and
    whether it's an alarm (shown in red when highlighted)."""
    ev = []
    cna = org.get("cna") or "its CNA"
    first_advisory = next((u for u, t in rec["refs"].items() if "Vendor Advisory" in t), None) if rec else None
    if org.get("reserved"):
        ev.append({"at": org["reserved"], "g": "record", "t": "CVE ID reserved", "d": f"By {cna}"})
    if org.get("published") or (rec and rec.get("published")):
        ev.append({"at": org.get("published") or rec["published"], "g": "record", "t": f"Published by {cna}",
                   "d": "The first details and affected versions"} | ({"link": first_advisory} if first_advisory else {}))
    exploitation = None
    for change in history:
        c = change.get("change", {})
        at = utc(c.get("created", ""))
        refs = {}
        for x in c.get("details", []):
            ty, added, new = x.get("type"), x.get("action") == "Added", x.get("newValue")
            if ty == "CVSS V3.1" and added and new and rec:
                score = rec["scored"].get(new.split("/", 1)[-1] if new.startswith("CVSS:") else new)
                if score:
                    who = "NVD" if c.get("eventName", "").endswith("Analysis") else "CISA" if "134c704f" in c.get("sourceIdentifier", "") else cna
                    ev.append({"at": at, "g": "scores", "t": f"{who} scored it CVSS {score[0]} {score[1]}", "d": new.removeprefix("CVSS:3.1/")})
            elif ty == "SSVC" and added and new:
                m = re.search(r"exploitation['\"]?\s*:\s*['\"](\w+)", str(new), re.I)
                v = m and m.group(1).lower()
                if v in ("none", "poc", "active") and v != exploitation:
                    words = {"none": "no exploitation confirmed yet", "poc": "proof of concept public", "active": "exploited in the wild"}[v]  # "none" is CISA's view so far, not a finding of none
                    ev.append({"at": at, "g": "exploitation" if v != "none" else "scores", "t": f"CISA assessed it: {words}",
                               "d": "CISA's SSVC rating"} | ({"hot": True} if v != "none" else {}))
                    exploitation = v
            elif ty == "Reference" and added and new and new != first_advisory and rec:
                k = kind(new, rec["refs"].get(new, []))
                if k:
                    refs.setdefault(k, []).append(new)
        if c.get("eventName") == "CVE CISA KEV Update":
            ev.append({"at": at, "g": "exploitation", "t": "Added to CISA\u2019s KEV list", "d": "", "hot": True, "kev": True})
        for k, urls in refs.items():
            n = len(urls)
            if k == "exploit":
                msf = any("metasploit" in u for u in urls)
                ev.append({"at": at, "g": "exploitation", "t": "Metasploit module" if msf else "Exploit code published",
                           "d": "Exploit code anyone can run" if msf else vendor_of(urls[0]), "link": urls[0], "hot": True})
            elif k == "vendor":
                for name in dict.fromkeys(vendor_of(u) for u in urls):
                    mine = [u for u in urls if vendor_of(u) == name]
                    ev.append({"at": at, "g": "advisories", "t": f"{name} advisor{'ies' if len(mine) > 1 else 'y'}" + (f" ({len(mine)})" if len(mine) > 1 else ""),
                               "d": "Affected products and fixes", "link": mine[0]})
            elif k == "patch":
                ev.append({"at": at, "g": "advisories", "t": "Fix committed" + (f" ({n} branches)" if n > 1 else ""), "d": vendor_of(urls[0]), "link": urls[0]})
            else:
                for u in urls[:3]:
                    ev.append({"at": at, "g": "coverage", "t": "Research published", "d": vendor_of(u), "link": u})
    return ev


def epss_jumps(series):
    """Days EPSS rose by EPSS_JUMP or more, or crossed 50%: [{day, from, to}]."""
    s = sorted(dict(map(tuple, series)).items())
    return [{"day": b, "from": x, "to": y} for (a, x), (b, y) in zip(s, s[1:]) if y - x >= EPSS_JUMP or (y >= .5 > x)]


def pct(x):
    return ">99.9%" if x >= .999 else f"{x:.0%}" if x >= .1 else f"{x:.1%}"


def record_report(page, stories):
    """The first story on the site that reports attacks on the flaw, kept on the page as `reported` ({at, quote, url}, `at`
    when the site flagged it) so the timeline keeps it after the story is pruned. A report whose story is still on the
    site but no longer flagged (not-exploited.txt) is dropped, and the next one, if any, takes its place."""
    flagged = {i["url"]: i["exploited"] for i in stories if (i.get("exploited") or {}).get("quote")}
    r = page.get("reported")
    if r and r["url"] not in flagged and r["url"] in {i["url"] for i in stories}:
        page.pop("reported")
    if not page.get("reported") and flagged:
        url, x = min(flagged.items(), key=lambda kv: utc(kv[1]["at"]))
        page["reported"] = {"at": x["at"], "quote": x["quote"], "url": url}


def timeline(page):
    """The page's whole timeline but the site's own stories (app.js adds those): the records' events, CISA's listing if
    the history hasn't shown it yet, EPSS jumps, the first story that reported attacks, and outlets the repeat check folded
    into a story. Oldest first."""
    ev = [dict(e) for e in page.get("record_events", [])]
    kev = page.get("kev")
    if kev:
        listed = next((e for e in ev if e.get("kev")), None)
        if not listed and kev.get("added"):
            listed = {"at": kev["added"] + "T12:00:00+00:00", "g": "exploitation", "t": "Added to CISA\u2019s KEV list",
                      "kev": True, "notime": True}
            ev.append(listed)
        if listed:
            listed["d"] = " \u00b7 ".join(filter(None, [kev.get("due") and f"US agencies must fix it by {short_day(kev['due'])}",
                                                         kev.get("ransomware") and "Used in ransomware"]))
    for j in page.get("epss_jumps", []):
        ev.append({"at": j["day"] + "T12:00:00+00:00", "g": "scores", "t": f"EPSS jumped to {pct(j['to'])}",
                   "d": f"From {pct(j['from'])} the day before", "notime": True})
    for title, points, comments, at, url in (page.get("hn") or [])[:2]:
        ev.append({"at": at, "g": "coverage", "t": "Discussed on Hacker News", "d": f"{title} \u00b7 {points} points \u00b7 {comments} comments", "link": url})
    r = page.get("reported")
    if r:
        ev.append({"at": r["at"], "g": "exploitation", "t": "Reported exploited in the wild", "d": f"\u201c{r['quote']}\u201d", "link": r["url"]})
    for a in page.get("also", []):
        ev.append({"at": a["at"], "g": "coverage", "t": f"Also covered by {a['publisher']}", "d": a["title"], "link": a["url"]}
                  | ({"notime": True} if len(a["at"]) == 10 else {}))
    return sorted(({k: v for k, v in e.items() if k not in ("kev", "hot")} for e in ev), key=lambda e: utc(e["at"]) if len(e["at"]) > 10 else e["at"] + "T23:59:00+00:00")


# --- What Exposure suggests -------------------------------------------------------------------------------------------

GENERIC = re.compile(r"^(multiple|various|unspecified|unknown|mobile devices|devices|products?|software)\b", re.I)


def product_names(product):
    """A catalog product as the names a reader would type: "iOS, iPadOS, and macOS" is three, "Zimbra Collaboration Suite
    (ZCS)" is "Zimbra Collaboration Suite", and "Multiple Products" is none."""
    product = re.sub(r"\s*\([^)]*\)", "", product).strip()
    parts = [p.strip(" ,") for p in re.split(r",\s*(?:and\s+)?|\s+and\s+|\s*/\s*", product)]
    return [p for p in parts if len(p) > 1 and not GENERIC.match(p)]


def stack_names(kev):
    """What Exposure's field suggests, from CISA's catalog: every vendor and product with an exploited flaw, as people
    write them, with how many catalog entries name each, most first: {"vendors": [[name, n]], "products": [[name, vendor,
    n]]}."""
    vendors, products, spelled = {}, {}, {}
    for e in kev.values():
        v = e.get("vendor", "")
        if v and not GENERIC.match(v):
            vendors[v.lower()] = vendors.get(v.lower(), 0) + 1
            spelled.setdefault(v.lower(), v)
        for name in product_names(e.get("product", "")):
            key = (name.lower(), v.lower())
            products[key] = products.get(key, 0) + 1
            spelled.setdefault(key, (name, v))
    return {"vendors": sorted(([spelled[k], n] for k, n in vendors.items()), key=lambda r: (-r[1], r[0].lower())),
            "products": sorted(([*spelled[k], n] for k, n in products.items()), key=lambda r: (-r[2], r[0].lower()))}


# Products readers name one way and sources another (renames, old and marketing names): {canonical: [alias, ...]}, the
# canonical name as stack-names.json's products write it where they list it. Exposure matches a term's aliases too, so
# each entry must name the same product under another name: a related product isn't an alias (FortiGate isn't FortiOS).
ALIASES = {
    "NetScaler ADC": ["Citrix ADC", "Citrix Application Delivery Controller"],
    "NetScaler Gateway": ["Citrix Gateway"],
    "XenMobile Server": ["Citrix Endpoint Management"],
    "Citrix Virtual Apps and Desktops": ["XenApp", "XenDesktop"],
    "Exchange Server": ["Microsoft Exchange Server"],
    "Microsoft Entra ID": ["Azure Active Directory", "Azure AD"],
    "Connect Secure": ["Pulse Connect Secure"],
    "Policy Secure": ["Pulse Policy Secure"],
    "Endpoint Manager Mobile": ["EPMM", "MobileIron Core"],
    "Sentry": ["MobileIron Sentry", "Ivanti Sentry"],
    "Endpoint Manager": ["Ivanti Endpoint Manager", "Ivanti EPM", "LANDesk Management Suite"],
    "Confluence Server": ["Confluence Data Center"],
    "Jira Server": ["Jira Data Center"],
    "Bitbucket Server": ["Bitbucket Data Center"],
    "Adaptive Security Appliance": ["Cisco ASA", "Secure Firewall ASA"],
    "Firepower Threat Defense": ["Cisco FTD", "Secure Firewall Threat Defense"],
    "Catalyst SD-WAN Manager": ["Catalyst SD-WAN Manger", "SD-WAN vManage", "vManage"],  # CISA's catalog spells it both ways
    "Secure Email Gateway": ["Cisco Secure Email Gateway", "Cisco Email Security Appliance", "Cisco ESA"],
    "ScreenConnect": ["ConnectWise Control"],
    "vCenter Server": ["vCenter"],
    "Workspace ONE Access": ["VMware Identity Manager", "vIDM"],
    "Workspace One UEM": ["AirWatch"],
    "VMware Aria Operations": ["vRealize Operations", "vROps"],
    "Aria Operations for Networks": ["vRealize Network Insight"],
    "VMware Aria Automation": ["vRealize Automation"],
    "Apex One": ["OfficeScan"],
    "XG Firewall": ["Sophos Firewall"],
    "SMA100": ["SMA 100"],
    "SMA1000 Appliances": ["SMA1000", "SMA 1000"],
    "Zimbra Collaboration Suite": ["Zimbra Collaboration"],
}


def write_stack_names(kev):
    """Writes site/stack-names.json (stack_names, with ALIASES as "aliases"), only if it changed; an unread catalog leaves
    it as it was."""
    if not kev:
        return
    path = NAMES or DIR.parent / "stack-names.json"
    text = json.dumps(stack_names(kev) | {"aliases": ALIASES}, ensure_ascii=False, separators=(",", ":"))
    if not path.exists() or path.read_text() != text:
        path.write_text(text)


# --- The build step ----------------------------------------------------------------------------------------------------

def load(cve):
    try:
        return json.loads((DIR / f"{cve}.json").read_text())
    except (OSError, ValueError):
        return {}


def save(cve, page):
    """Writes the page only if it changed."""
    text = json.dumps(page, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    path = DIR / f"{cve}.json"
    if not path.exists() or path.read_text() != text:
        path.write_text(text)


def refresh(cve, page, calls, pause):
    """Checks one CVE's records, spending NVD calls from `calls` (a one-item list, shared across the build). NVD's history
    and CVE.org are read only when NVD's record changed since last time (or was never read)."""
    if calls[0] and pause:
        time.sleep(pause)
    rec = nvd_record(cve)
    calls[0] += 1
    if rec is None:  # NVD doesn't have it yet: CVE.org may, and the next check tries NVD again
        if "modified" in page:  # it did before: an empty answer is NVD's, and the page keeps what NVD last said
            return
        try:
            org = cve_org(cve)
        except Exception:  # reserved IDs aren't public there either
            org = {}
        page.update({"reserved": org.get("reserved", ""), "cna": org.get("cna", ""), "affected": org.get("affected", []),
                     "affected_pairs": org.get("affected_pairs", []), "record_events": record_events(None, org, [])})
        return
    if rec["modified"] == page.get("modified") and "record_events" in page:
        return
    time.sleep(pause)
    history = nvd_history(cve)
    calls[0] += 1
    org = cve_org(cve)
    name = org.get("cwe_name") or (page.get("cwe_name") if page.get("cwe") == (org.get("cwe") or rec.get("cwe")) else "")
    cwe = org.get("cwe") or rec.get("cwe", "")
    if cwe and not name:
        name = cwe_name(cwe)
    desc = rec["description"]
    title = ""
    if desc.startswith("In the Linux kernel, the following vulnerability has been resolved:"):  # the kernel's CVEs: a commit message
        parts = [p.strip() for p in desc.split("\n\n") if p.strip()]
        title, desc = (parts[1], "\n\n".join(parts[2:])) if len(parts) > 1 else ("", desc)
    page.update({k: v for k, v in {
        "modified": rec["modified"], "published": org.get("published") or rec["published"], "reserved": org.get("reserved", ""),
        "cna": org.get("cna", ""), "description": desc, "title": title, "cvss": rec.get("cvss"), "cwe": cwe, "cwe_name": tidy_cwe(name),
        "affected": org.get("affected", []), "affected_pairs": org.get("affected_pairs", []), "systems": rec["systems"], "patched": rec["patched"], "ssvc": org.get("ssvc"),
        "record_events": record_events(rec, org, history)}.items()})


def refresh_more(cve, page):
    """The sources that change without NVD's record changing, checked on the same schedule: exploit code and Hacker News.
    Each failure leaves its last answer."""
    for key, read in (("pocs", lambda: fetch_pocs(cve, page.get("reserved", ""))), ("hn", lambda: fetch_hn(cve))):
        try:
            page[key] = read()
        except Exception as e:
            print(f"::warning::{key} lookup failed for {cve}: {e}")


STATUS_GROUPS = ("exploitation", "advisories", "scores")  # what changes a flaw's standing, not more coverage or the record's own


def undouble(name):
    """A name with its first word said once: CISA's catalog writes "Acronis Acronis Backup …" where the vendor starts the product."""
    return re.sub(r"^(\S+) \1\b", r"\1", name)


def last_event(page, groups=None):
    """The page's newest timeline event, [group, what, when] ("exploitation", "Added to CISA's KEV list", ISO time),
    of `groups` if given: any, for Tracked (which adds the site's own stories, which may be newer), or a change in the
    flaw's standing (STATUS_GROUPS), for a story's row. None without one."""
    evs = [e for e in page.get("timeline") or [] if e.get("at") and e.get("t") and (not groups or e.get("g") in groups)]
    when = lambda e: datetime.fromisoformat(utc(e["at"]) if len(e["at"]) > 10 else e["at"] + "T12:00:00+00:00")
    e = max(evs, key=when, default=None)
    return e and [e.get("g", ""), e["t"], e["at"]]


def latest(page, stories):
    stamps = [utc(e["at"]) if len(e["at"]) > 10 else e["at"] + "T12:00:00+00:00" for e in page["timeline"]]
    stamps += [i.get("published") or i.get("added") or i["date"] + "T12:00:00+00:00" for i in stories]
    stamps = [x for x in stamps if not x.startswith("T")]
    return max(stamps, key=lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))) if stamps else ""


def trending(page, stories, today):
    """In the last TREND_DAYS: 2+ stories on the site, 3+ pieces of coverage counting outlets the repeat check folded in,
    an EPSS jump, or a Hacker News story with HN_LOUD points. Repeats are folded into one story, so stories alone
    undercount how widely a flaw is covered."""
    since = (today - timedelta(days=TREND_DAYS)).isoformat()
    n = sum(i["date"] >= since for i in stories)
    also = sum(a["at"][:10] >= since for a in page.get("also", []))
    loud = any(points >= HN_LOUD and at[:10] >= since for _, points, _, at, _ in page.get("hn") or [])
    return n >= 2 or n + also >= 3 or loud or any(j["day"] >= since for j in page.get("epss_jumps", []))


def summary(page, stories, today):
    """What data.json keeps of a CVE, for the list and the tracked list: enough to draw a row."""
    kev, cvss, epss = page.get("kev"), page.get("cvss"), page.get("epss")
    return {k: v for k, v in {
        "name": undouble((kev or {}).get("name") or page.get("title") or page.get("cwe_name") or ""),
        "cvss": cvss and {"score": cvss["score"], "severity": cvss["severity"]},
        "epss": epss and {"score": epss["score"], "percentile": epss["percentile"]},
        "kev": kev and {"added": kev["added"], "ransomware": kev["ransomware"]},
        "exploitation": (page.get("ssvc") or {}).get("exploitation") or None,
        "latest": latest(page, stories), "last": last_event(page), "status": last_event(page, STATUS_GROUPS), "trending": trending(page, stories, today) or None,
        "sys": systems_named(page), "poc": poc_day(page)}.items() if v}


def poc_day(page):
    """The summary's `poc`: the day the first public exploit repo was made, "0000-00-00" when there is exploit code but
    the page was read before the day was kept (counted, never new), or "" (left out) when there is none."""
    pocs = page.get("pocs") or {}
    return pocs.get("count") and (pocs.get("first") or "0000-00-00") or ""


def systems_named(page):
    """The products NVD marks vulnerable, as "vendor / product" written as CVE.org writes them where it can ("PHP / PHP",
    "Palo Alto Networks / PAN-OS", else "Linux / Linux Kernel"): what the page matches a reader's stack against, and
    suggests when they add to it. Without NVD's list, CVE.org's affected products, then CISA's catalog entry. The first
    12, each name once whatever its case."""
    names = [s.get("name") or system_name(s, page.get("affected") or []) for s in page.get("systems") or []]
    if not names:
        kev = page.get("kev") or {}
        names = [f"{v} / {p}" for v, p in page.get("affected_pairs") or []]
        names += [f"{kev['vendor']} / {p}" for p in product_names(kev.get("product", ""))] if kev.get("vendor") else []
    once = {}
    for n in names:
        once.setdefault(n.lower(), n)
    return list(once.values())[:12] or None


# How common CPE vendors are written, for one CVE.org's record doesn't name (its CNA listed only its own product).
CPE_VENDORS = {"redhat": "Red Hat", "paloaltonetworks": "Palo Alto Networks", "vmware": "VMware", "ibm": "IBM", "hp": "HP", "hpe": "HPE",
               "netapp": "NetApp", "sonicwall": "SonicWall", "f5": "F5", "jetbrains": "JetBrains", "gitlab": "GitLab", "github": "GitHub",
               "wordpress": "WordPress", "connectwise": "ConnectWise", "solarwinds": "SolarWinds", "watchguard": "WatchGuard", "suse": "SUSE",
               "php": "PHP", "d-link": "D-Link", "dlink": "D-Link", "tp-link": "TP-Link", "zyxel": "Zyxel", "qnap": "QNAP",
               "pingidentity": "Ping Identity", "nodejs": "Node.js", "envoyproxy": "Envoy", "tianocore": "TianoCore", "osgeo": "OSGeo",
               "apache": "Apache", "microsoft": "Microsoft", "fortinet": "Fortinet", "ivanti": "Ivanti", "citrix": "Citrix",
               "checkpoint": "Check Point"}


def system_name(s, affected, casing=None):
    """An affected system's name for the page: "Palo Alto Networks / PAN-OS", "Linux / Linux Kernel"."""
    return f"{written(s['vendor'], affected, vendor=True, casing=casing)} / {written(s['product'], affected, casing=casing)}"


WORD = re.compile(r"[^\s,;()/]+")  # a word of a name, punctuation inside it kept: "PAN-OS", "Next.js"


# Brands their makers write in capitals that CISA's catalog doesn't spell (Siemens's above all), kept as written over its casing.
BRANDS = {w.lower(): w for w in ("RUGGEDCOM", "SIMATIC", "SCALANCE", "SINEC", "SICAM", "SIPROTEC", "SINUMERIK", "SIMOTION", "SENTRON",
                                  "SIMIT", "SIPLUS", "TIA", "WinCC", "CPU", "COMOS", "PADS", "HyperLynx", "OPC", "UA", "VPN", "SSL", "HTTP", "API",
                                  "SDK", "IoT", "NAS", "NVR", "DVR", "Node.js", "Next.js", "OpenJDK", "OpenShift", "ClickHouse", "DuckDB",
                                  "GeoServer", "GeoTools", "NGINX", "7-Zip")}


def word_casing(kev):
    """How CISA's catalog writes each word of its vendor and product names, the commonest spelling of each: "pan-os" is
    "PAN-OS", "fortimanager" "FortiManager", "kernel" "Kernel"."""
    seen = {}
    for e in kev.values():
        for w in WORD.findall(f"{e.get('vendor', '')} {e.get('product', '')}"):
            if re.search(r"[A-Za-z]", w):
                seen.setdefault(w.lower(), Counter())[w] += 1
    return {k: c.most_common(1)[0][0] for k, c in seen.items()} | BRANDS


SMALL_WORDS = {"a", "and", "for", "in", "of", "on", "or", "the", "to", "with"}  # kept lowercase inside a recased name


def recase(name, casing):
    """An all-lowercase name with each word as `casing` writes it, a word of letters and digits it doesn't know in capitals
    with three letters or fewer ("ape1808" is "APE1808", "nx3" "NX3"), as is one of three letters or fewer and no vowel,
    an acronym ("pn", "mfp"), and any other word capitalized ("hub" is "Hub", "log4j" "Log4j"), short joining words
    aside: one casing through the name, never half ("bt-monitoring-vm" is "BT-Monitoring-VM"). A name with any capital
    stays."""
    if not casing or name != name.lower():
        return name
    def fix(w):  # a hyphenated word the catalog doesn't have whole ("pan-os" it does), part by part ("bt-monitoring-vm")
        if w in casing:
            return casing[w]
        if "-" in w.strip("-"):
            return "-".join(fix(part) for part in w.split("-"))
        letters = re.sub(r"[^a-z]", "", w)
        if w in SMALL_WORDS or not letters:
            return w
        if (re.search(r"\d", w) and len(letters) <= 3) or (w.isalpha() and len(w) <= 3 and not re.search(r"[aeiouy]", w)):
            return w.upper()  # a model or an acronym: "ape1808", "nx3", "pn", "mfp"
        return w.capitalize() if w[0].isalpha() else w
    return WORD.sub(lambda m: fix(m.group()), name)


def written(raw, affected, vendor=False, casing=None):
    """NVD's lowercase CPE name as CVE.org writes it, where a run of words in CVE.org's affected products spells it:
    "paloaltonetworks" is "Palo Alto Networks", "fortios" "FortiOS". Else a vendor as CPE_VENDORS has it; else, with
    spaces for underscores, its words as CISA's catalog writes them (`casing`, from word_casing), and a vendor still all
    lowercase and one plain word capitalized ("siemens" is "Siemens")."""
    norm = lambda t: re.sub(r"[^a-z0-9]", "", t.lower())
    target = norm(raw)
    for name in affected:
        words = name.split()
        for i in range(len(words)):
            for j in range(i + 1, len(words) + 1):
                if norm(" ".join(words[i:j])) == target:
                    return recase(" ".join(words[i:j]), casing)  # as spelled, or recased if CVE.org wrote it all lowercase
    name = (vendor and CPE_VENDORS.get(raw)) or recase(raw.replace("\\", "").replace("_", " "), casing)  # CPE escapes punctuation: "pn\\/dp"
    return name.capitalize() if vendor and re.fullmatch(r"[a-z]+", name) else name


def update_cves(data, kev, repeated=(), limit=NVD_CALLS, pause=NVD_PAUSE, llm=None, briefs=BRIEF_LIMIT, today=None):
    """Brings every CVE page up to date and writes data["cves"]: records checked within the NVD budget (never-read CVEs
    first, then the longest unchecked of those due), EPSS once a day, CISA's entry every build, and outlets this build's
    repeats came from; then, with `llm`, the briefs whose sources changed (at most `briefs`). Pages no story names any more
    are deleted. Returns how many NVD calls were made. `today` is the site's date, which stories are dated by (build.py
    site_date); EPSS publishes by the UTC day, so its daily check goes by that."""
    DIR.mkdir(parents=True, exist_ok=True)
    utc_day = now().date()
    today = today or utc_day
    casing = word_casing(kev or {})
    by_cve = {}
    for i in data["items"]:
        for c in i.get("cves", []):
            by_cve.setdefault(c, []).append(i)
    pages = {c: load(c) for c in sorted(by_cve)}
    for item in repeated:  # an outlet folded into a story: its CVEs' pages record it
        for c in item.get("cves", []):
            if c in pages:
                also = pages[c].setdefault("also", [])
                if item["url"] not in {a["url"] for a in also}:
                    also.append({"publisher": item["publisher"], "title": item["title"], "url": item["url"],
                                 "at": item.get("published") or item["date"]})
    new_after = (today - timedelta(days=NEW_DAYS)).isoformat()
    def due_by(c):
        fresh = any(i["date"] >= new_after for i in by_cve[c])
        return (now() - timedelta(days=1 if fresh else 7)).isoformat()
    # Never-checked CVEs first, newest story first, so the CVEs a reader is likeliest to open get their details soonest;
    # then the longest unchecked.
    due = [c for c in pages if pages[c].get("checked", "") < due_by(c)]
    newest = lambda c: max(i.get("published") or i["date"] for i in by_cve[c])
    due = (sorted((c for c in due if not pages[c].get("checked")), key=newest, reverse=True)
           + sorted((c for c in due if pages[c].get("checked")), key=lambda c: pages[c]["checked"]))
    calls, failed = [0], 0
    for c in due:
        if calls[0] + (1 if "modified" in pages[c] else 2) > limit or failed >= 3:
            break
        try:
            refresh(c, pages[c], calls, pause)
            pages[c]["checked"] = now().isoformat(timespec="seconds")  # only once its records are in: a failure is tried next build
            refresh_more(c, pages[c])
            failed = 0
        except Exception as e:  # this one waits for the next build; three in a row means a source is down or limiting
            print(f"::warning::CVE lookup failed for {c}: {e}")
            failed += 1
            if getattr(e, "code", None) in (403, 429, 503):
                break
    if pages and any(p.get("epss_checked") != utc_day.isoformat() for p in pages.values()):
        try:
            for c, e in fetch_epss(list(pages)).items():
                if c in pages:
                    p = pages[c]
                    series = sorted({**dict(map(tuple, p.get("epss_series", []))), **dict(map(tuple, e["series"]))}.items())
                    p["epss_series"] = [list(x) for x in series[-EPSS_KEEP:]]
                    p["epss"] = {k: e[k] for k in ("score", "percentile", "date")}
            # FIRST doesn't say when its model changes, but then most scores move at once: such a day isn't news for any CVE.
            found = {c: epss_jumps(p.get("epss_series", [])) for c, p in pages.items()}
            per_day = {}
            for js in found.values():
                for j in js:
                    per_day[j["day"]] = per_day.get(j["day"], 0) + 1
            least, share = EPSS_SHIFT
            shifts = set(data.get("epss_shifts", [])) | {d for d, n in per_day.items() if n >= max(least, share * len(pages))}
            # Kept, because a CVE added later fetches 30 days of scores and must skip these days too.
            data["epss_shifts"] = sorted(d for d in shifts if d >= (utc_day - timedelta(days=EPSS_KEEP)).isoformat())
            for c, p in pages.items():
                kept = {j["day"]: j for j in p.get("epss_jumps", []) + found[c] if j["day"] not in shifts}
                p["epss_jumps"] = [kept[d] for d in sorted(kept)]
                p["epss_checked"] = utc_day.isoformat()
        except Exception as e:
            print(f"::warning::EPSS couldn't be read: {e}")
    for c, p in pages.items():
        p["id"] = c
        record_report(p, by_cve[c])
        if kev:  # an unread catalog leaves the last entry as it was
            if c in kev:
                p["kev"] = kev[c]
            else:
                p.pop("kev", None)
        p["timeline"] = timeline(p)
        for s in p.get("systems") or []:  # the page shows the same names the summary matches against
            if kev or "name" not in s:  # an unread catalog leaves names spelled with its casing as they were
                s["name"] = system_name(s, p.get("affected") or [], casing)
    briefs_done = 0
    for c, p in pages.items():  # a page with NVD's record in, whose sources changed since its brief
        if llm and briefs_done < briefs and p.get("description") and p.get("brief_of") != hashlib.sha1(brief_sources(c, p, by_cve[c]).encode()).hexdigest():
            try:
                write_brief(llm, c, p, by_cve[c])
                briefs_done += 1
            except Exception as e:  # left for the next build
                print(f"::warning::brief failed for {c}: {e}")
    for c, p in pages.items():
        save(c, p)
    for f in DIR.glob("CVE-*.json"):
        if f.stem not in pages:
            f.unlink()
    data["cves"] = {c: summary(p, by_cve[c], today) for c, p in pages.items()}
    write_stack_names(kev)
    return calls[0]
