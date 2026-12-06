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
        ("scores", "CISA assessed it: no known exploitation", False),  # same change as the write-up: details first
        ("coverage", "Research published", False),
        ("scores", "NVD scored it CVSS 9.8 Critical", False),
        ("exploitation", "Added to CISA’s exploited list", True),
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
    assert [e["t"] for e in tl] == ["Published by PHP Group", "Also covered by The Register", "Added to CISA’s exploited list", "EPSS jumped to 82%"]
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
    assert data["cves"][CVE] | {"latest": None} == {"name": "Use after free", "cvss": {"score": 9.8, "severity": "Critical"}, "epss": {"score": .82, "percentile": .99},
        "kev": {"added": "2026-10-26", "ransomware": True}, "exploitation": "active", "latest": None}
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
