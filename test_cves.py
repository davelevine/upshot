from pathlib import Path
import json
from datetime import date, datetime, timedelta, timezone

import pytest

import cves

CVE = "CVE-2026-1234"
NOW = datetime(2026, 12, 6, 17, tzinfo=timezone.utc)
ADVISORY = "https://github.com/php/php-src/security/advisories/GHSA-1"
MSF = "https://github.com/rapid7/metasploit-framework/pull/22139"
SIEMENS = ["https://cert-portal.siemens.com/productcert/html/ssa-1.html", "https://cert-portal.siemens.com/productcert/html/ssa-2.html"]


def nvd(modified="2026-11-24T14:27:00.000"):
    return {"vulnerabilities": [{"cve": {
        "published": "2026-10-21T14:17:09.357", "lastModified": modified,
        "descriptions": [{"lang": "es", "value": "x"}, {"lang": "en", "value": "PHP flaw."}],
        "metrics": {"cvssMetricV40": [{"type": "Primary", "cvssData": {"baseScore": 9.3, "baseSeverity": "CRITICAL", "version": "4.0", "vectorString": "CVSS:4.0/AV:N"}}],
                    "cvssMetricV31": [{"type": "Secondary", "cvssData": {"baseScore": 9.1, "baseSeverity": "CRITICAL", "version": "3.1", "vectorString": "CVSS:3.1/AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:H/A:H"}},
                                      {"type": "Primary", "cvssData": {"baseScore": 9.8, "baseSeverity": "CRITICAL", "version": "3.1", "vectorString": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"}}]},
        "weaknesses": [{"description": [{"value": "NVD-CWE-noinfo"}, {"value": "CWE-416"}]}],
        "references": [{"url": ADVISORY, "tags": ["Vendor Advisory"]}, {"url": MSF, "tags": ["Third Party Advisory"]},
                       {"url": "https://www.openwall.com/lists/oss-security/2026/10/21/6", "tags": ["Mailing List"]},
                       {"url": "https://www.wiz.io/blog/php2shell", "tags": ["Third Party Advisory"]}]
                      + [{"url": u, "tags": ["Third Party Advisory"]} for u in SIEMENS]}}]}


ORG = {"cveMetadata": {"assignerShortName": "php", "dateReserved": "2026-10-12T21:03:58Z", "datePublished": "2026-10-21T13:48:34Z"},
       "containers": {"cna": {"affected": [{"vendor": "PHP Group", "product": "PHP"}],
                              "problemTypes": [{"descriptions": [{"cweId": "CWE-416", "description": "CWE-416 Use after free"}]}]},
                      "adp": [{"metrics": [{"other": {"type": "ssvc", "content": {"options": [
                          {"Exploitation": "active"}, {"Automatable": "no"}, {"Technical Impact": "total"}]}}}]}]}}


def change(at, event, details, source="nvd@nist.gov"):
    return {"change": {"created": at, "eventName": event, "sourceIdentifier": source, "details": details}}


HISTORY = {"cveChanges": [
    change("2026-10-21T14:17:09.357", "New CVE Received", [{"type": "Reference", "action": "Added", "newValue": ADVISORY}], "security@php.net"),
    change("2026-10-21T15:17:00.000", "CVE Modified", [{"type": "Reference", "action": "Added", "newValue": "https://www.wiz.io/blog/php2shell"},
           {"type": "SSVC", "action": "Added", "newValue": "{'options': [{'exploitation': 'none'}]}"}], "134c704f-9b21"),
    change("2026-10-21T17:00:00.000", "Initial Analysis", [{"type": "CVSS V3.1", "action": "Added", "newValue": "AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"}]),
    change("2026-10-21T17:18:00.000", "CVE Modified", [{"type": "Reference", "action": "Added", "newValue": "https://www.openwall.com/lists/oss-security/2026/10/21/6"}]),
    change("2026-10-27T01:00:00.000", "CVE CISA KEV Update", [{"type": "Date Added", "action": "Added", "newValue": "10/26/2026"}]),
    change("2026-10-27T13:16:00.000", "CVE Modified", [{"type": "SSVC", "action": "Removed", "oldValue": "x"},
           {"type": "SSVC", "action": "Added", "newValue": "{'options': [{'exploitation': 'active'}]}"}], "134c704f-9b21"),
    change("2026-10-30T19:18:00.000", "CVE Modified", [{"type": "Reference", "action": "Added", "newValue": u} for u in SIEMENS]),
    change("2026-11-15T01:18:00.000", "CVE Modified", [{"type": "Reference", "action": "Added", "newValue": MSF}]),
]}


class Sources:
    """NVD, CVE.org, MITRE's CWE list and EPSS, counting the calls made to each."""
    def __init__(self, monkeypatch, tmp_path, modified="2026-11-24T14:27:00.000"):
        self.modified, self.calls = modified, []
        self.epss = {CVE: [("2026-11-20", .008), ("2026-11-21", .82)]}
        monkeypatch.setattr(cves, "get_json", self.get)
        monkeypatch.setattr(cves, "DIR", tmp_path)
        monkeypatch.setattr(cves, "NAMES", tmp_path / "stack-names.json")
        monkeypatch.setattr(cves, "now", lambda: NOW)

    def get(self, url):
        self.calls.append(url.split("?")[0].split("/")[2] + ("/history" if "cvehistory" in url else ""))
        if url.startswith(cves.EPSS_URL):
            ids = url[len(cves.EPSS_URL):].split(",")
            return {"data": [{"cve": c, "epss": str(self.epss.get(c, [("", .01)])[-1][1]), "percentile": "0.99", "date": "2026-12-06",
                              "time-series": [{"date": d, "epss": str(v)} for d, v in self.epss.get(c, [])]} for c in ids]}
        if url.startswith(cves.HISTORY_URL):
            return HISTORY
        if url.startswith(cves.NVD_URL):
            return nvd(self.modified) if url.endswith(CVE) else {"vulnerabilities": []}
        if url.startswith(cves.CVE_ORG_URL):
            return ORG
        if "PoC-in-GitHub" in url:
            raise cves.urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        if url.startswith(cves.HN_URL):
            return {"hits": []}
        if url.startswith(cves.CWE_URL):
            return {"Weaknesses": [{}]}
        raise AssertionError(url)

    def nvd_calls(self):
        return sum(c.startswith("services.nvd") for c in self.calls)


def story(day, url="https://a.test/1", **k):
    return {"date": day, "title": "T", "url": url, "publisher": "P", "cves": [CVE], **k}


def test_nvd_record_keeps_the_primary_cvss_3_1_and_every_reference(monkeypatch):
    monkeypatch.setattr(cves, "get_json", lambda url: nvd())
    rec = cves.nvd_record(CVE)
    assert rec["cvss"] == {"score": 9.8, "severity": "Critical", "version": "3.1", "vector": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"}
    assert rec["published"] == "2026-10-21T14:17:09.357+00:00" and rec["cwe"] == "CWE-416" and rec["description"] == "PHP flaw."
    assert rec["refs"][ADVISORY] == ["Vendor Advisory"] and rec["scored"]["AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"] == (9.8, "Critical")
    monkeypatch.setattr(cves, "get_json", lambda url: {"vulnerabilities": []})
    assert cves.nvd_record(CVE) is None  # reserved or mistyped


def test_cve_org_names_the_cna_as_its_vendor_writes_it_and_reads_cisas_rating(monkeypatch):
    monkeypatch.setattr(cves, "get_json", lambda url: ORG)
    org = cves.cve_org(CVE)
    assert org["cna"] == "PHP Group" and org["affected"] == ["PHP"]
    assert (org["cwe"], org["cwe_name"]) == ("CWE-416", "Use after free")
    assert org["ssvc"] == {"exploitation": "active", "automatable": "no", "impact": "total"}


def test_the_records_become_a_typed_timeline(monkeypatch):
    monkeypatch.setattr(cves, "get_json", lambda url: nvd())
    rec = cves.nvd_record(CVE)
    monkeypatch.setattr(cves, "get_json", lambda url: ORG)
    ev = cves.record_events(rec, cves.cve_org(CVE), HISTORY["cveChanges"])
    got = [(e["g"], e["t"], e.get("hot", False)) for e in ev]
    assert got == [
        ("record", "CVE ID reserved", False),
        ("record", "Published by PHP Group", False),
        ("scores", "CISA assessed it: no exploitation confirmed yet", False),  # same change as the write-up: details first
        ("coverage", "Research published", False),
        ("scores", "NVD scored it CVSS 9.8 Critical", False),
        ("exploitation", "Added to CISA’s KEV list", True),
        ("exploitation", "CISA assessed it: exploited in the wild", True),
        ("advisories", "Siemens advisories (2)", False),  # two in one change: one event
        ("exploitation", "Metasploit module", True),  # by address, though NVD tags it "Third Party Advisory"
    ]  # the mailing-list post isn't an event; the CNA's own advisory is the publication's link
    assert ev[1]["link"] == ADVISORY and ev[-1]["link"] == MSF and ev[3]["d"] == "wiz.io"


def test_the_timeline_adds_cisas_listing_epss_jumps_and_folded_repeats_in_order():
    page = {"record_events": [{"at": "2026-10-21T13:48:34Z", "g": "record", "t": "Published by PHP Group", "d": ""}],
            "kev": {"added": "2026-10-26", "due": "2026-11-16", "name": "N", "ransomware": True},
            "epss_jumps": [{"day": "2026-11-21", "from": .008, "to": .82}],
            "also": [{"publisher": "The Register", "title": "PHP bug", "url": "https://reg.test/1", "at": "2026-10-22T09:00:00+00:00"}]}
    tl = cves.timeline(page)
    assert [e["t"] for e in tl] == ["Published by PHP Group", "Also covered by The Register", "Added to CISA’s KEV list", "EPSS jumped to 82%"]
    assert tl[2]["d"] == "US agencies must fix it by Nov 16, 2026 · Used in ransomware" and tl[2]["notime"]
    assert tl[3]["d"] == "From 0.8% the day before"
    assert "kev" not in json.dumps(tl)  # the marker is the build's own


def test_epss_jumps_are_big_rises_or_crossing_half():
    assert cves.epss_jumps([["d1", .01], ["d2", .05], ["d3", .3], ["d4", .38], ["d5", .51]]) == [
        {"day": "d3", "from": .05, "to": .3}, {"day": "d5", "from": .38, "to": .51}]


def test_a_new_cve_is_read_once_then_only_when_nvd_changes_it(monkeypatch, tmp_path):
    src = Sources(monkeypatch, tmp_path)
    data = {"items": [story("2026-12-05")]}
    kev = {CVE: cves.kev_entry({"dateAdded": "2026-10-26", "dueDate": "2026-11-16", "knownRansomwareCampaignUse": "Known"})}
    assert cves.update_cves(data, kev, pause=0) == 2  # record and history
    page = json.loads((tmp_path / f"{CVE}.json").read_text())
    assert page["cna"] == "PHP Group" and page["cwe_name"] == "Use after free" and page["ssvc"]["exploitation"] == "active"
    assert page["epss"]["score"] == .82 and page["epss_jumps"] == [{"day": "2026-11-21", "from": .008, "to": .82}]
    assert data["cves"][CVE] | {"latest": None, "last": None, "status": None} == {"last": None, "status": None, "name": "Use after free", "cvss": {"score": 9.8, "severity": "Critical"}, "epss": {"score": .82, "percentile": .99},
        "kev": {"added": "2026-10-26", "ransomware": True}, "exploitation": "active", "latest": None,
        "sys": ["PHP Group / PHP"]}  # NVD lists no products: CVE.org's stand in
    stamp = (tmp_path / f"{CVE}.json").stat().st_mtime_ns
    src.calls.clear()
    assert cves.update_cves(data, kev, pause=0) == 0 and src.calls == []  # same day: not due, and EPSS was read today
    assert (tmp_path / f"{CVE}.json").stat().st_mtime_ns == stamp  # unchanged, so not rewritten
    monkeypatch.setattr(cves, "now", lambda: NOW + timedelta(days=1, hours=1))
    assert cves.update_cves(data, kev, pause=0) == 1  # due (a new story): NVD's record, unchanged, so nothing more
    assert "services.nvd.nist.gov/history" not in src.calls and "cveawg.mitre.org" not in src.calls
    src.modified = "2026-12-07T10:00:00.000"
    monkeypatch.setattr(cves, "now", lambda: NOW + timedelta(days=2, hours=2))
    src.calls.clear()
    assert cves.update_cves(data, kev, pause=0) == 2 and "cveawg.mitre.org" in src.calls  # changed: history and CVE.org again


def test_story_windows_go_by_the_sites_date_not_utcs(monkeypatch, tmp_path):
    """Stories are dated in the site's time zone. At 8 PM Eastern on December 6 it's already December 7 in UTC, and a
    story from November 29 is still inside the week that makes a CVE trending."""
    Sources(monkeypatch, tmp_path)
    monkeypatch.setattr(cves, "now", lambda: datetime(2026, 12, 7, 1, tzinfo=timezone.utc))
    data = {"items": [story("2026-11-29"), story("2026-12-05", url="https://a.test/2")]}
    cves.update_cves(data, {}, pause=0, today=date(2026, 12, 6))
    assert data["cves"][CVE]["trending"]
    cves.update_cves(data, {}, pause=0)  # by UTC's date, the older story has left the week
    assert not data["cves"][CVE].get("trending")

def test_a_cve_whose_lookup_fails_is_tried_again_next_build(monkeypatch, tmp_path):
    src = Sources(monkeypatch, tmp_path)
    get = src.get
    def limited(url):
        if url.startswith(cves.HISTORY_URL):
            raise cves.urllib.error.HTTPError(url, 429, "Too Many Requests", {}, None)
        return get(url)
    monkeypatch.setattr(cves, "get_json", limited)
    data = {"items": [story("2026-12-05")]}
    cves.update_cves(data, {}, pause=0)
    assert "checked" not in json.loads((tmp_path / f"{CVE}.json").read_text())
    monkeypatch.setattr(cves, "get_json", get)
    assert cves.update_cves(data, {}, pause=0) == 2  # the same build day: due again, record and history


def test_an_old_cve_is_checked_weekly_and_the_budget_holds(monkeypatch, tmp_path):
    src = Sources(monkeypatch, tmp_path)
    data = {"items": [story("2026-10-01", cves=[CVE, "CVE-2026-2222", "CVE-2026-3333"])]}
    assert cves.update_cves(data, {}, limit=3, pause=0) == 2  # a new CVE takes two calls; the next doesn't fit, so it waits
    monkeypatch.setattr(cves, "now", lambda: NOW + timedelta(days=3))
    src.calls.clear()
    cves.update_cves(data, {}, limit=20, pause=0)
    assert src.nvd_calls() == 2  # the two left over, which NVD doesn't have (one call each); the first was checked under a week ago


def test_folded_repeats_are_kept_and_count_toward_trending(monkeypatch, tmp_path):
    Sources(monkeypatch, tmp_path).epss = {}
    data = {"items": [story("2026-12-04")]}
    other = lambda n: {"publisher": f"Outlet {n}", "title": "Same flaw", "url": f"https://o.test/{n}", "date": "2026-12-05", "cves": [CVE]}
    cves.update_cves(data, {}, [other(1)], pause=0)
    assert "trending" not in data["cves"][CVE]  # one story and one repeat
    cves.update_cves(data, {}, [other(1), other(2)], pause=0)  # the same repeat again is kept once
    page = json.loads((tmp_path / f"{CVE}.json").read_text())
    assert [a["publisher"] for a in page["also"]] == ["Outlet 1", "Outlet 2"] and data["cves"][CVE]["trending"]
    assert [e["t"] for e in page["timeline"] if e["g"] == "coverage" and e["t"].startswith("Also")] == ["Also covered by Outlet 1", "Also covered by Outlet 2"]


def test_the_first_report_of_attacks_is_kept_in_the_timeline_after_its_story_goes(monkeypatch, tmp_path):
    Sources(monkeypatch, tmp_path).epss = {}
    flag = lambda at, q: {"kev": [], "at": at, "kind": "flaw", "quote": q}
    first = story("2026-12-04") | {"url": "https://a.test/1", "exploited": flag("2026-12-04T12:00:00+00:00", "Attackers are exploiting it")}
    later = story("2026-12-05") | {"url": "https://b.test/2", "exploited": flag("2026-12-05T08:00:00+00:00", "Exploited within hours")}
    data = {"items": [later, first]}
    cves.update_cves(data, {}, pause=0)
    page = lambda: json.loads((tmp_path / f"{CVE}.json").read_text())
    report = [e for e in page()["timeline"] if e["t"] == "Reported exploited in the wild"]
    assert report == [{"at": "2026-12-04T12:00:00+00:00", "g": "exploitation", "t": "Reported exploited in the wild",
                       "d": "\u201cAttackers are exploiting it\u201d", "link": "https://a.test/1"}]  # the first, once
    assert data["cves"][CVE]["status"] == ["exploitation", "Reported exploited in the wild", "2026-12-04T12:00:00+00:00"]
    data["items"] = [later]  # the first story is pruned: its report stays
    cves.update_cves(data, {}, pause=0)
    assert page()["reported"]["url"] == "https://a.test/1"
    data["items"] = [later | {"exploited": None}, first | {"exploited": None}]  # both retracted while on the site
    cves.update_cves(data, {}, pause=0)
    assert "reported" not in page() and not any(e["t"] == "Reported exploited in the wild" for e in page()["timeline"])
    data["items"] = [later, first | {"exploited": None}]  # the first retracted: the next report takes its place
    cves.update_cves(data, {}, pause=0)
    assert page()["reported"]["url"] == "https://b.test/2"


@pytest.mark.parametrize("stories, jump, want", [
    (["2026-12-04", "2026-12-01"], None, True),          # two stories this week
    (["2026-12-04", "2026-11-20"], None, False),         # one this week
    (["2026-11-01"], "2026-12-03", True),                # an EPSS jump this week
])
def test_trending(stories, jump, want):
    page = {"epss_jumps": [{"day": jump, "from": .01, "to": .5}] if jump else []}
    assert cves.trending(page, [story(d) for d in stories], date(2026, 12, 6)) is want


def test_pages_no_story_names_are_deleted_and_failures_stop_after_three(monkeypatch, tmp_path, capsys):
    (tmp_path / "CVE-2020-0001.json").write_text("{}")
    def down(url):
        raise OSError("timed out")
    monkeypatch.setattr(cves, "get_json", down)
    monkeypatch.setattr(cves, "DIR", tmp_path)
    data = {"items": [story("2026-12-05", cves=[f"CVE-2026-{n}000" for n in range(1, 6)])]}
    assert cves.update_cves(data, {}, pause=0) == 0
    assert capsys.readouterr().out.count("CVE lookup failed") == 3  # then it stops for this build
    assert not (tmp_path / "CVE-2020-0001.json").exists() and len(list(tmp_path.glob("CVE-2026-*.json"))) == 5


def test_a_day_most_epss_scores_jump_is_a_model_change_not_news(monkeypatch, tmp_path):
    src = Sources(monkeypatch, tmp_path)
    ids = [f"CVE-2026-{n}000" for n in range(1, 9)]
    src.epss = {c: [("2026-12-01", .05), ("2026-12-02", .6)] for c in ids}  # all eight on one day
    src.epss[ids[0]] = [("2026-12-01", .05), ("2026-12-02", .6), ("2026-12-03", .6), ("2026-12-04", .95)]  # and one on its own
    data = {"items": [story("2026-12-05", cves=ids)]}
    cves.update_cves(data, {}, limit=0, pause=0)
    assert data["epss_shifts"] == ["2026-12-02"]
    jumps = lambda c: [j["day"] for j in json.loads((tmp_path / f"{c}.json").read_text())["epss_jumps"]]
    assert jumps(ids[0]) == ["2026-12-04"] and jumps(ids[1]) == []
    assert "trending" not in data["cves"][ids[1]] and data["cves"][ids[0]]["trending"]


def test_nvd_record_lists_affected_systems_and_whether_a_patch_is_out(monkeypatch):
    rec = nvd()
    rec["vulnerabilities"][0]["cve"]["configurations"] = [{"nodes": [{"cpeMatch": [
        {"vulnerable": True, "criteria": "cpe:2.3:a:php:php:*:*:*:*:*:*:*:*", "versionEndExcluding": "8.3.36"},
        {"vulnerable": True, "criteria": "cpe:2.3:a:php:php:*:*:*:*:*:*:*:*", "versionEndExcluding": "8.10.2"},
        {"vulnerable": True, "criteria": "cpe:2.3:a:php:php:*:*:*:*:*:*:*:*", "versionEndExcluding": "8.2.35"},
        {"vulnerable": True, "criteria": "cpe:2.3:a:siemens:energy_engage:2.0:*:*:*:*:*:*:*"},
        {"vulnerable": True, "criteria": "cpe:2.3:a:siemens:energy_engage:3.1:*:*:*:*:*:*:*"},
        {"vulnerable": False, "criteria": "cpe:2.3:o:linux:linux_kernel:-:*:*:*:*:*:*:*"}]}]}]  # only runs on it
    monkeypatch.setattr(cves, "get_json", lambda url: rec)
    out = cves.nvd_record(CVE)
    assert out["systems"] == [{"part": "a", "vendor": "php", "product": "php", "fixed": ["8.2.35", "8.3.36", "8.10.2"], "versions": 0},
                              {"part": "a", "vendor": "siemens", "product": "energy_engage", "fixed": [], "versions": 2}]  # versions sort as numbers
    assert out["patched"]


@pytest.mark.parametrize("name, want", [("Use After Free", "Use after free"), ("Use after free", "Use after free"),
    ("Improper Neutralization of Special Elements used in an OS Command ('OS Command Injection')", "OS command injection"),
    ("Out-of-bounds Write", "Out-of-bounds write"), ("", "")])
def test_weakness_names_are_in_sentence_case_short_form_first(name, want):
    assert cves.tidy_cwe(name) == want


def test_exploit_code_drops_index_mismatches_and_counts_tools_apart(monkeypatch):
    repos = [{"full_name": "a/exploit", "html_url": "u1", "stargazers_count": 5, "created_at": "2026-10-22T00:00:00Z", "description": "PoC"},
             {"full_name": "b/php2shell", "html_url": "u2", "stargazers_count": 50, "created_at": "2026-10-23T00:00:00Z"},
             {"full_name": "c/scanner", "html_url": "u3", "stargazers_count": 90, "created_at": "2026-10-23T00:00:00Z", "description": "Detect it"},
             {"full_name": "d/old", "html_url": "u4", "stargazers_count": 99, "created_at": "2023-01-01T00:00:00Z"}]  # before the CVE existed
    monkeypatch.setattr(cves, "get_json", lambda url: repos)
    assert cves.fetch_pocs(CVE, "2026-10-12T21:03:58Z") == {"count": 2, "tools": 1, "first": "2026-10-22", "top": [["b/php2shell", "u2", 50], ["a/exploit", "u1", 5]]}
    def none(url):
        raise cves.urllib.error.HTTPError(url, 404, "Not Found", {}, None)
    monkeypatch.setattr(cves, "get_json", none)
    assert cves.fetch_pocs(CVE) == {"count": 0, "top": [], "tools": 0}


def test_hacker_news_keeps_the_most_voted_stories(monkeypatch):
    hits = [{"title": "Small", "points": 5, "num_comments": 1, "created_at": "2026-10-20T15:20:00Z", "objectID": "1"},
            {"title": "Big", "points": 750, "num_comments": 300, "created_at": "2026-10-21T15:20:00Z", "objectID": "2"},
            {"title": "Mid", "points": 120, "num_comments": None, "created_at": "2026-10-22T15:20:00Z", "objectID": "3"}]
    monkeypatch.setattr(cves, "get_json", lambda url: {"hits": hits})
    assert cves.fetch_hn(CVE) == [["Big", 750, 300, "2026-10-21T15:20:00Z", "https://news.ycombinator.com/item?id=2"],
                                  ["Mid", 120, 0, "2026-10-22T15:20:00Z", "https://news.ycombinator.com/item?id=3"]]


def test_a_brief_keeps_only_sentences_whose_figures_are_whole_words_in_its_sources():
    src = "Fixed in 10.3.4.44 and 10.3.4.45. Attacks since October 17, 2026."
    assert cves.grounded("Upgrade to 10.3.4.45. Huntress says 10.3.4 is enough. Attacks began Oct. 17, 2026.", src) == \
        "Upgrade to 10.3.4.45. Attacks began Oct. 17, 2026."


def test_a_brief_is_written_once_and_again_only_when_its_sources_change(monkeypatch, tmp_path):
    Sources(monkeypatch, tmp_path)
    asked = []
    def llm(system, user, schema, whole=False):
        asked.append(user)
        return {"summary": "A PHP flaw in 8.2.35 and 9.9.9.", "impact": "Remote code execution.", "exploitation": "", "patch": "Fixed.", "mitigation": "Update."}
    data = {"items": [story("2026-12-05")]}
    cves.update_cves(data, {}, pause=0, llm=llm)
    page = json.loads((tmp_path / f"{CVE}.json").read_text())
    assert page["brief"]["summary"] == "" and page["brief"]["impact"] == "Remote code execution."  # 9.9.9 isn't in the sources
    assert "PHP flaw." in asked[0] and "Public exploit code exists as a Metasploit module" in asked[0]
    cves.update_cves(data, {}, pause=0, llm=llm)
    assert len(asked) == 1  # nothing changed
    data["items"].append(story("2026-12-06", url="https://b.test/2", summary="Attackers are exploiting it."))
    cves.update_cves(data, {}, pause=0, llm=llm)
    assert len(asked) == 2 and "Attackers are exploiting it." in asked[1]


def test_a_loud_hacker_news_story_this_week_is_trending_and_in_the_timeline():
    page = {"hn": [["Big thread", 300, 90, "2026-12-03T10:00:00Z", "https://news.ycombinator.com/item?id=2"]]}
    assert cves.trending(page, [story("2026-11-01")], date(2026, 12, 6))
    page["hn"][0][1] = 40
    assert not cves.trending(page, [story("2026-11-01")], date(2026, 12, 6))
    assert [(e["t"], e["d"]) for e in cves.timeline(page)] == [("Discussed on Hacker News", "Big thread · 40 points · 90 comments")]


def test_the_summary_names_the_affected_products_for_matching_a_stack():
    page = {"systems": [{"part": "a", "vendor": "php", "product": "php", "fixed": [], "versions": 0},
                        {"part": "o", "vendor": "linux", "product": "linux_kernel", "fixed": [], "versions": 0}], "timeline": []}
    assert cves.summary(page, [], date(2026, 12, 6))["sys"] == ["PHP / php", "Linux / linux kernel"]
    assert "sys" not in cves.summary({"timeline": []}, [], date(2026, 12, 6))


def test_products_are_named_as_cve_org_writes_them_where_it_can():
    affected = ["Palo Alto Networks PAN-OS", "Fortinet FortiOS", "PHP"]
    assert [cves.written(r, affected) for r in ("paloaltonetworks", "pan-os", "fortios", "php", "linux_kernel")] == \
        ["Palo Alto Networks", "PAN-OS", "FortiOS", "PHP", "linux kernel"]
    assert [cves.written(r, [], vendor=True) for r in ("siemens", "redhat", "f5", "trend_micro")] == ["Siemens", "Red Hat", "F5", "trend micro"]
    assert cves.written("ruggedcom_ape1808_firmware", []) == "ruggedcom ape1808 firmware"  # a product keeps NVD's spelling
    page = {"systems": [{"part": "o", "vendor": "paloaltonetworks", "product": "pan-os", "fixed": [], "versions": 0}],
            "affected": affected, "timeline": []}
    assert cves.summary(page, [], date(2026, 12, 6))["sys"] == ["Palo Alto Networks / PAN-OS"]


def test_never_checked_cves_are_looked_up_newest_story_first(monkeypatch, tmp_path):
    src = Sources(monkeypatch, tmp_path)
    data = {"items": [story("2026-11-01", url="https://a.test/old", cves=["CVE-2026-1111"]),
                      story("2026-12-05", url="https://a.test/new", cves=["CVE-2026-9999"])]}
    cves.update_cves(data, {}, limit=2, pause=0)  # room for one never-checked CVE (its record and history)
    assert [c for c in src.calls if c.startswith("services.nvd")] == ["services.nvd.nist.gov"]  # NVD doesn't know it: one call, then the next doesn't fit
    assert "checked" in json.loads((tmp_path / "CVE-2026-9999.json").read_text())  # the new story's, though its ID sorts last
    assert "checked" not in json.loads((tmp_path / "CVE-2026-1111.json").read_text())


@pytest.mark.parametrize("product, names", [("iOS, iPadOS, and macOS", ["iOS", "iPadOS", "macOS"]), ("IOS and IOS XE Software", ["IOS", "IOS XE Software"]),
    ("Zimbra Collaboration Suite (ZCS)", ["Zimbra Collaboration Suite"]), ("Multiple Products", []), ("Mobile Devices", []), ("Exchange Server", ["Exchange Server"])])
def test_catalog_products_become_the_names_a_reader_would_type(product, names):
    assert cves.product_names(product) == names


def test_stack_names_list_every_vendor_and_product_most_named_first():
    entry = lambda v, p: cves.kev_entry({"vendorProject": v, "product": p})
    kev = {"CVE-1": entry("Microsoft", "Windows"), "CVE-2": entry("Microsoft", "Exchange Server"), "CVE-3": entry("microsoft", "Windows"),
           "CVE-4": entry("Apple", "iOS, iPadOS, and macOS"), "CVE-5": entry("Multiple Vendors", "Multiple Products")}
    names = cves.stack_names(kev)
    assert names["vendors"] == [["Microsoft", 3], ["Apple", 1]]  # one spelling, counted together; "Multiple Vendors" isn't one
    assert names["products"][0] == ["Windows", "Microsoft", 2]
    assert ["iPadOS", "Apple", 1] in names["products"]


def test_poc_is_the_day_the_first_exploit_repo_was_made_never_the_build_day(monkeypatch, tmp_path):
    Sources(monkeypatch, tmp_path)
    repos = [{"full_name": "a/exploit", "html_url": "u", "created_at": "2026-12-04T10:00:00Z", "stargazers_count": 3},
             {"full_name": "b/poc", "html_url": "u", "created_at": "2026-12-02T08:00:00Z"},
             {"full_name": "c/scanner-check", "html_url": "u", "created_at": "2026-11-30T08:00:00Z"},  # a detection tool, not code
             {"full_name": "d/old", "html_url": "u", "created_at": "2019-01-01T00:00:00Z"}]  # before the CVE: an index false match
    with monkeypatch.context() as m:
        m.setattr(cves, "get_json", lambda url: repos)
        assert cves.fetch_pocs(CVE, "2026-11-01")["first"] == "2026-12-02"
    assert cves.poc_day({"pocs": {"count": 2, "first": "2026-12-02"}}) == "2026-12-02"
    assert cves.poc_day({"pocs": {"count": 2}}) == "0000-00-00"  # read before the day was kept: counted, never new
    assert cves.poc_day({"pocs": {"count": 0}}) == "" and cves.poc_day({}) == ""
    pocs = {"count": 2, "tools": 0, "top": [], "first": "2026-12-02"}
    monkeypatch.setattr(cves, "fetch_pocs", lambda cve, reserved="": dict(pocs))
    data = {"items": [story("2026-12-05")]}
    cves.update_cves(data, {}, pause=0)
    assert data["cves"][CVE]["poc"] == "2026-12-02"  # before the story: no escalation, whatever day the build ran


def test_a_name_whose_vendor_starts_its_product_says_the_vendor_once():
    assert cves.undouble("Acronis Acronis Backup Incorrect Authorization Vulnerability") == "Acronis Backup Incorrect Authorization Vulnerability"
    assert cves.undouble("Microsoft Exchange Server") == "Microsoft Exchange Server"


def test_the_summary_carries_the_newest_timeline_event_for_tracked():
    page = {"timeline": [{"at": "2026-10-23T15:03:48Z", "g": "record", "t": "Published by Fortinet"},
                         {"at": "2026-12-01", "g": "exploitation", "t": "Added to CISA\u2019s KEV list"},
                         {"at": "2026-11-30T09:00:00+00:00", "g": "scores", "t": "EPSS jumped to 40%"}]}
    assert cves.summary(page, [], date(2026, 12, 6))["last"] == ["exploitation", "Added to CISA\u2019s KEV list", "2026-12-01"]
    assert "last" not in cves.summary({"timeline": []}, [], date(2026, 12, 6))
    page["timeline"].append({"at": "2026-12-03T09:00:00Z", "g": "coverage", "t": "Also covered by SecurityWeek"})
    s = cves.summary(page, [], date(2026, 12, 6))
    assert s["last"][1] == "Also covered by SecurityWeek" and s["status"][1] == "Added to CISA\u2019s KEV list", "status skips coverage"


def test_without_nvds_products_the_summary_names_cve_orgs_then_cisas_once_each():
    page = {"timeline": [], "affected_pairs": [["Fortinet", "FortiOS"], ["Fortinet", "FortiProxy"]],
            "kev": cves.kev_entry({"vendorProject": "Fortinet", "product": "FortiOS and FortiProxy and FortiSwitchManager"})}
    assert cves.summary(page, [], date(2026, 12, 6))["sys"] == ["Fortinet / FortiOS", "Fortinet / FortiProxy", "Fortinet / FortiSwitchManager"]
    page["affected_pairs"] = [["fortinet", "fortios"]]  # the same name in another case is listed once, as first written
    assert cves.systems_named(page) == ["fortinet / fortios", "Fortinet / FortiProxy", "Fortinet / FortiSwitchManager"]
    page["kev"]["product"] = "Multiple Products"
    page.pop("affected_pairs")
    assert "sys" not in cves.summary(page, [], date(2026, 12, 6))
    page["systems"] = [{"part": "a", "vendor": "php", "product": "php", "fixed": [], "versions": 0}]
    page["affected_pairs"] = [["PHP Group", "PHP"]]
    assert cves.systems_named(page) == ["PHP / php"]  # NVD's list, when there is one, is the whole answer


def test_cve_org_keeps_each_affected_product_with_its_vendor(monkeypatch):
    org = json.loads(json.dumps(ORG))
    org["containers"]["cna"]["affected"] += [{"vendor": "n/a", "product": "Some Library"}, {"vendor": "Fortinet", "product": "FortiOS"}]
    monkeypatch.setattr(cves, "get_json", lambda url: org)
    out = cves.cve_org(CVE)
    assert out["affected"] == ["Fortinet FortiOS", "PHP", "Some Library"]  # what the page shows
    assert out["affected_pairs"] == [["Fortinet", "FortiOS"], ["PHP Group", "PHP"]]  # no vendor, no pair


def test_lowercase_cpe_names_take_the_catalogs_casing():
    entry = lambda v, p: cves.kev_entry({"vendorProject": v, "product": p})
    kev = {"1": entry("Siemens", "RUGGEDCOM APE1808 Devices"), "2": entry("Fortinet", "FortiManager"), "3": entry("Linux", "Kernel"),
           "4": entry("Fortinet", "FortiManager Cloud"), "5": entry("Example", "fortimanager"), "6": entry("Microsoft", "Windows Server 2019")}
    casing = cves.word_casing(kev)
    assert casing["ruggedcom"] == "RUGGEDCOM" and casing["fortimanager"] == "FortiManager" and "2019" not in casing
    assert [cves.written(r, [], casing=casing) for r in ("ruggedcom_ape1808_firmware", "fortimanager_cloud", "linux_kernel", "x64_build")] == \
        ["RUGGEDCOM APE1808 Firmware", "FortiManager Cloud", "Linux Kernel", "X64 Build"]  # an unknown plain word capitalized, never half-cased
    assert cves.recase("spectrum power for windows", casing) == "Spectrum Power for Windows"  # short joining words stay
    assert cves.written("simatic_s7-1500_cpu_1518-4_pn\\/dp_mfp_firmware", [], casing=cves.word_casing({})) == "SIMATIC S7-1500 CPU 1518-4 PN/DP MFP Firmware"  # escapes dropped, acronyms in capitals
    assert cves.recase("local monitoring bt-monitoring-vm", casing) == "Local Monitoring BT-Monitoring-VM"
    assert cves.recase("ruggedcom ape1808 firmware", cves.word_casing({})) == "RUGGEDCOM APE1808 Firmware"  # a maker's capitals, which the catalog lacks
    real = cves.word_casing({})
    assert [cves.recase(n, real) for n in ("industrial edge hub", "bun", "log4j", "p7zip", "app center", "node.js")] == \
        ["Industrial Edge Hub", "Bun", "Log4j", "P7zip", "App Center", "Node.js"]  # a short word with a vowel isn't an acronym
    assert cves.written("geoserver", ["geoserver"], casing=real) == "GeoServer"  # CVE.org's own lowercase is recased too
    assert cves.written("linux_kernel", ["Linux kernel"], casing=casing) == "Linux kernel"  # as CVE.org spells it, left alone
    assert cves.written("apache_software_foundation", [], vendor=True, casing={"apache": "Apache"}) == "Apache Software Foundation"
    assert cves.written("siemens", [], vendor=True, casing=casing) == "Siemens" and cves.written("redhat", [], vendor=True, casing=casing) == "Red Hat"
    assert cves.system_name({"vendor": "linux", "product": "linux_kernel"}, [], casing) == "Linux / Linux Kernel"


def test_update_names_systems_with_the_catalogs_casing(monkeypatch, tmp_path):
    Sources(monkeypatch, tmp_path)
    (tmp_path / f"{CVE}.json").write_text(json.dumps({"checked": NOW.isoformat(), "epss_checked": "2026-12-06", "modified": "x", "record_events": [],
        "systems": [{"part": "o", "vendor": "linux", "product": "linux_kernel", "fixed": [], "versions": 0}]}))
    kev = {"CVE-2020-1": cves.kev_entry({"vendorProject": "Linux", "product": "Kernel"})}
    data = {"items": [story("2026-12-05")]}
    cves.update_cves(data, kev, pause=0)
    assert data["cves"][CVE]["sys"] == ["Linux / Linux Kernel"]
    cves.update_cves(data, {}, pause=0)  # an unread catalog leaves the names as they were
    assert json.loads((tmp_path / f"{CVE}.json").read_text())["systems"][0]["name"] == "Linux / Linux Kernel"


def test_each_alias_key_is_a_name_the_menu_offers():
    """Picking a menu row looks its aliases up by that exact spelling, so a key spelled otherwise never applies; the few
    for products CISA's catalog doesn't list are typed, and named here."""
    offered = {n.lower() for n, _, _ in json.loads((Path(__file__).parent / "site" / "stack-names.json").read_text())["products"]}
    typed_only = {"citrix virtual apps and desktops", "microsoft entra id", "vmware aria automation"}
    assert sorted(k for k in cves.ALIASES if k.lower() not in offered | typed_only) == []


def test_stack_names_carry_the_aliases(tmp_path, monkeypatch):
    monkeypatch.setattr(cves, "NAMES", tmp_path / "stack-names.json")
    cves.write_stack_names({"CVE-1": cves.kev_entry({"vendorProject": "Citrix", "product": "NetScaler ADC"})})
    assert json.loads((tmp_path / "stack-names.json").read_text())["aliases"] == cves.ALIASES
    names = [n for canon, aliases in cves.ALIASES.items() for n in [canon, *aliases]]
    assert all(isinstance(n, str) and n and n.strip() == n for n in names)
    assert all(isinstance(a, list) and a for a in cves.ALIASES.values())
    assert len({n.lower() for n in names}) == len(names)  # each name in one entry, once


def test_an_empty_nvd_answer_for_a_cve_nvd_had_keeps_its_timeline(monkeypatch, tmp_path):
    """NVD answering with no record for a CVE it already had is NVD's hiccup: the page keeps NVD's events, so the next check,
    with the record back and unchanged, has nothing to restore."""
    src = Sources(monkeypatch, tmp_path)
    page = {}
    cves.refresh(CVE, page, [0], 0)
    events = page["record_events"]
    assert any(e["g"] != "record" for e in events), "NVD's events, beyond CVE.org's"
    real = src.get
    src.get = lambda url: {"vulnerabilities": []} if url.startswith(cves.NVD_URL) else real(url)
    monkeypatch.setattr(cves, "get_json", src.get)
    cves.refresh(CVE, page, [0], 0)
    assert page["record_events"] == events
    monkeypatch.setattr(cves, "get_json", real)
    cves.refresh(CVE, page, [0], 0)
    assert page["record_events"] == events
