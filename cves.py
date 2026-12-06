"""CVE pages: for every CVE a story on the site names, what its page in the reader shows (docs/architecture/pipeline.md).

Each CVE gets site/cves/<CVE>.json, read only when its page opens, and a short summary in data.json under `cves` for the
list. The file is also the build's cache: a CVE is checked again after a day while a story on it is new, else after a
week, and NVD's change history and CVE.org's record are read again only when NVD's record has changed since.

Sources, all free and keyless: NVD (record and change history), CVE.org (CISA's SSVC rating, affected products, the
weakness's name), MITRE's CWE list, FIRST's EPSS, and CISA's Known Exploited Vulnerabilities catalog (read by build.py).
"""
import json
import re
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

DIR = Path(__file__).parent / "site" / "cves"
UA = "upshot/1.0 (+https://github.com/davelevine/upshot)"
NVD_URL = "https://services.nvd.nist.gov/rest/json/cves/2.0?cveId="
HISTORY_URL = "https://services.nvd.nist.gov/rest/json/cvehistory/2.0?cveId="
CVE_ORG_URL = "https://cveawg.mitre.org/api/cve/"
CWE_URL = "https://cwe-api.mitre.org/api/v1/cwe/weakness/"
EPSS_URL = "https://api.first.org/data/v1/epss?scope=time-series&cve="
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
            "ransomware": v.get("knownRansomwareCampaignUse") == "Known"}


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
    return out


def cve_org(cve):
    """CVE.org's record: when the ID was reserved and published, by whom (as the vendor writes its name), the weakness's
    name, what's affected, and CISA's SSVC rating (exploitation none, poc or active)."""
    d = get_json(CVE_ORG_URL + cve)
    meta, cna = d.get("cveMetadata", {}), d.get("containers", {}).get("cna", {})
    vendors = [a.get("vendor", "") for a in cna.get("affected", []) if a.get("vendor") not in (None, "", "n/a")]
    short = meta.get("assignerShortName", "")
    out = {"reserved": meta.get("dateReserved", ""), "published": meta.get("datePublished", ""),
           "cna": next((v for v in vendors if v.lower().startswith(short.lower())), short) if short else "",
           "affected": sorted({product_name(a.get("vendor"), a["product"]) for a in cna.get("affected", []) if a.get("product") not in (None, "", "n/a")})[:6]}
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
                    words = {"none": "no known exploitation", "poc": "proof of concept public", "active": "exploited in the wild"}[v]
                    ev.append({"at": at, "g": "exploitation" if v != "none" else "scores", "t": f"CISA assessed it: {words}",
                               "d": "CISA's SSVC rating"} | ({"hot": True} if v != "none" else {}))
                    exploitation = v
            elif ty == "Reference" and added and new and new != first_advisory and rec:
                k = kind(new, rec["refs"].get(new, []))
                if k:
                    refs.setdefault(k, []).append(new)
        if c.get("eventName") == "CVE CISA KEV Update":
            ev.append({"at": at, "g": "exploitation", "t": "Added to CISA\u2019s exploited list", "d": "", "hot": True, "kev": True})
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


def timeline(page):
    """The page's whole timeline but the site's own stories (app.js adds those): the records' events, CISA's listing if
    the history hasn't shown it yet, EPSS jumps, and outlets the repeat check folded into a story. Oldest first."""
    ev = [dict(e) for e in page.get("record_events", [])]
    kev = page.get("kev")
    if kev:
        listed = next((e for e in ev if e.get("kev")), None)
        if not listed and kev.get("added"):
            listed = {"at": kev["added"] + "T12:00:00+00:00", "g": "exploitation", "t": "Added to CISA\u2019s exploited list", "hot": True,
                      "kev": True, "notime": True}
            ev.append(listed)
        if listed:
            listed["d"] = " \u00b7 ".join(filter(None, [kev.get("due") and f"US agencies must fix it by {short_day(kev['due'])}",
                                                         kev.get("ransomware") and "Used in ransomware"]))
    for j in page.get("epss_jumps", []):
        ev.append({"at": j["day"] + "T12:00:00+00:00", "g": "scores", "t": f"EPSS jumped to {pct(j['to'])}",
                   "d": f"From {pct(j['from'])} the day before", "hot": True, "notime": True})
    for a in page.get("also", []):
        ev.append({"at": a["at"], "g": "coverage", "t": f"Also covered by {a['publisher']}", "d": a["title"], "link": a["url"]}
                  | ({"notime": True} if len(a["at"]) == 10 else {}))
    return sorted(({k: v for k, v in e.items() if k != "kev"} for e in ev), key=lambda e: utc(e["at"]) if len(e["at"]) > 10 else e["at"] + "T23:59:00+00:00")


# --- The build step ----------------------------------------------------------------------------------------------------

def load(cve):
    try:
        return json.loads((DIR / f"{cve}.json").read_text())
    except (OSError, ValueError):
        return {}


def save(cve, page):
    """Writes the page only if it changed, so an unchanged CVE makes no commit."""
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
    page["checked"] = now().isoformat(timespec="seconds")
    if rec is None:  # NVD doesn't have it yet: CVE.org may, and the next check tries NVD again
        try:
            org = cve_org(cve)
        except Exception:  # reserved IDs aren't public there either
            org = {}
        page.update({"reserved": org.get("reserved", ""), "cna": org.get("cna", ""), "record_events": record_events(None, org, [])})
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
        "cna": org.get("cna", ""), "description": desc, "title": title, "cvss": rec.get("cvss"), "cwe": cwe, "cwe_name": name,
        "affected": org.get("affected", []), "ssvc": org.get("ssvc"), "record_events": record_events(rec, org, history)}.items()})


def latest(page, stories):
    stamps = [utc(e["at"]) if len(e["at"]) > 10 else e["at"] + "T12:00:00+00:00" for e in page["timeline"]]
    stamps += [i.get("published") or i.get("added") or i["date"] + "T12:00:00+00:00" for i in stories]
    stamps = [x for x in stamps if not x.startswith("T")]
    return max(stamps, key=lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))) if stamps else ""


def trending(page, stories, today):
    """In the last TREND_DAYS: 2+ stories on the site, 3+ pieces of coverage counting outlets the repeat check folded in,
    or an EPSS jump. Repeats are folded into one story, so stories alone undercount how widely a flaw is covered."""
    since = (today - timedelta(days=TREND_DAYS)).isoformat()
    n = sum(i["date"] >= since for i in stories)
    also = sum(a["at"][:10] >= since for a in page.get("also", []))
    return n >= 2 or n + also >= 3 or any(j["day"] >= since for j in page.get("epss_jumps", []))


def summary(page, stories, today):
    """What data.json keeps of a CVE, for the list and the tracked list: enough to draw a row."""
    kev, cvss, epss = page.get("kev"), page.get("cvss"), page.get("epss")
    return {k: v for k, v in {
        "name": (kev or {}).get("name") or page.get("title") or page.get("cwe_name") or "",
        "cvss": cvss and {"score": cvss["score"], "severity": cvss["severity"]},
        "epss": epss and {"score": epss["score"], "percentile": epss["percentile"]},
        "kev": kev and {"added": kev["added"], "ransomware": kev["ransomware"]},
        "exploitation": (page.get("ssvc") or {}).get("exploitation") or None,
        "latest": latest(page, stories), "trending": trending(page, stories, today) or None}.items() if v}


def update_cves(data, kev, repeated=(), limit=NVD_CALLS, pause=NVD_PAUSE):
    """Brings every CVE page up to date and writes data["cves"]: records checked within the NVD budget (never-read CVEs
    first, then the longest unchecked of those due), EPSS once a day, CISA's entry every build, and outlets this build's
    repeats came from. Pages no story names any more are deleted. Returns how many NVD calls were made."""
    DIR.mkdir(parents=True, exist_ok=True)
    today = now().date()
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
    due = sorted((c for c in pages if pages[c].get("checked", "") < due_by(c)), key=lambda c: pages[c].get("checked", ""))
    calls, failed = [0], 0
    for c in due:
        if calls[0] + (1 if "modified" in pages[c] else 2) > limit or failed >= 3:
            break
        try:
            refresh(c, pages[c], calls, pause)
            failed = 0
        except Exception as e:  # this one waits for the next build; three in a row means a source is down or limiting
            print(f"::warning::CVE lookup failed for {c}: {e}")
            failed += 1
            if getattr(e, "code", None) in (403, 429, 503):
                break
    if pages and any(p.get("epss_checked") != today.isoformat() for p in pages.values()):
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
            data["epss_shifts"] = sorted(d for d in shifts if d >= (today - timedelta(days=EPSS_KEEP)).isoformat())
            for c, p in pages.items():
                kept = {j["day"]: j for j in p.get("epss_jumps", []) + found[c] if j["day"] not in shifts}
                p["epss_jumps"] = [kept[d] for d in sorted(kept)]
                p["epss_checked"] = today.isoformat()
        except Exception as e:
            print(f"::warning::EPSS couldn't be read: {e}")
    for c, p in pages.items():
        p["id"] = c
        if kev:  # an unread catalog leaves the last entry as it was
            if c in kev:
                p["kev"] = kev[c]
            else:
                p.pop("kev", None)
        p["timeline"] = timeline(p)
        save(c, p)
    for f in DIR.glob("CVE-*.json"):
        if f.stem not in pages:
            f.unlink()
    data["cves"] = {c: summary(p, by_cve[c], today) for c, p in pages.items()}
    return calls[0]
