import json
import re
import subprocess
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone

import pytest

import build
import cves
import editions


def test_normalize_url_strips_tracking():
    assert build.normalize_url("https://Example.com/a?utm_source=x&id=1&ref=hn#top") == "https://example.com/a?id=1"
    assert build.normalize_url("https://e.com/story?12345") != build.normalize_url("https://e.com/story?67890")
    assert build.normalize_url("https://e.com/s?id=&x=a%20b&utm_medium=") == "https://e.com/s?id=&x=a%20b"
    assert build.normalize_url("https://e.com/s?UTM_SOURCE=x&Ref=hn&ID=1") == "https://e.com/s?ID=1"  # in any case


def test_a_trailing_slash_is_the_same_story_but_stays_in_its_link():
    assert build.url_key("https://e.com/x/") == build.url_key("https://E.com/x?utm_source=rss") == "https://e.com/x"
    assert build.url_key("https://e.com") == build.url_key("https://e.com/")
    assert build.url_key("https://e.com/x/?id=1") == "https://e.com/x?id=1" != build.url_key("https://e.com/x/?id=2")
    assert build.normalize_url("https://e.com/x/") == "https://e.com/x/"  # the link, and what the reader fetches: as the feed gave it
    now = datetime.now(timezone.utc)
    entry = lambda link: {"link": link, "title": "T", "published_parsed": now.timetuple()}
    seen = {"https://e.com/seen": "2026-01-01"}
    out = build.candidates("P", [entry("https://e.com/seen/"), entry("https://e.com/new/")], seen, now - timedelta(days=3))
    assert [c["url"] for c in out] == ["https://e.com/new/"]


def test_candidates_skip_links_with_nothing_to_read():
    now = datetime.now(timezone.utc)
    links = [
        "https://news.ycombinator.com/item?id=50471668",  # Ask HN
        "https://status.cloud.microsoft/",
        "https://developer.apple.com/system-status/",
        "https://www.githubstatus.com/status/incidents",
        "https://github.com/openai/math/blob/main/paper.PDF",
        "https://www.youtube.com/watch?v=IRK8h67ol7Q",
        "https://youtu.be/IRK8h67ol7Q",
        "https://vimeo.com/123",
        "https://blog.e.com/status-of-rust",  # a word in a slug, not a status page
        "https://e.com/article",
    ]
    entries = [{"link": u, "title": "T", "published_parsed": now.timetuple()} for u in links]
    out = build.candidates("P", entries, {}, now - timedelta(days=3))
    assert sorted(c["url"] for c in out) == ["https://blog.e.com/status-of-rust", "https://e.com/article"]


def test_opml_parses():
    feeds = build.read_opml(build.ROOT / "feeds.opml")
    assert feeds and all(url.startswith("https://") for _, url in feeds)
    sources = build.read_sources(build.ROOT / "feeds.opml")
    assert [s["name"] for s in sources] == sorted((name for name, _ in feeds), key=str.lower)
    assert [s["name"] for s in sources if not (s["url"] or "").startswith("https://")] == [], "a feed without its site's htmlUrl"


def test_candidates_filters_and_caps():
    now = datetime.now(timezone.utc)
    t = lambda d: (now - timedelta(days=d)).timetuple()
    entries = [{"link": f"https://x.test/{n}?utm_medium=rss", "title": f"T{n}", "published_parsed": t(0)} for n in range(15)]
    entries += [
        {"link": "https://x.test/old", "title": "old", "published_parsed": t(10)},
        {"link": "https://x.test/undated", "title": "undated"},
        {"link": "javascript:alert(1)", "title": "xss", "published_parsed": t(0)},
        {"link": "https://x.test/seen", "title": "seen", "published_parsed": t(0)},
    ]
    out = build.candidates("X", entries, {"https://x.test/seen": "2026-01-01"}, now - timedelta(days=3))
    urls = {c["url"] for c in out}
    assert len(out) == build.PER_FEED
    assert not urls & {"https://x.test/old", "https://x.test/undated", "javascript:alert(1)", "https://x.test/seen"}
    assert all("utm_" not in u for u in urls)


def test_feed_health_reports_only_long_failures():
    today = date(2026, 11, 20)
    health = {"https://a": "2026-11-01", "https://b": "2026-11-19", "https://c": "2026-10-01"}
    dead = build.update_feed_health(health, {"https://a": False, "https://b": False, "https://c": True, "https://d": False}, today)
    assert dead == ["https://a"]
    assert "https://c" not in health and health["https://d"] == "2026-11-20"
    # A feed removed from the OPML (as the Feed health issue suggests) is dropped, not reported dead forever.
    health = {"https://removed": "2026-10-01", "https://kept": "2026-10-01"}
    assert build.update_feed_health(health, {"https://kept": False}, today) == ["https://kept"] and "https://removed" not in health


def test_rss_dates_use_when_the_story_was_added():
    xml = build.rss([{"date": "2026-11-05", "added": "2026-11-05T14:30:00+00:00", "title": "T", "url": "https://x.test/a", "summary": "S", "category": "ai"},
                     {"date": "2026-11-04", "title": "Old", "url": "https://x.test/b", "summary": "S", "category": "ai"}])
    dates = [e.text for e in ET.fromstring(xml).iter("pubDate")]
    assert dates == ["Thu, 05 Nov 2026 14:30:00 +0000", "Wed, 04 Nov 2026 00:00:00 +0000"]


def test_rss_holds_the_50_added_last_whatever_their_publish_date():
    item = lambda n, date, added: {"date": date, "added": added, "title": f"T{n}", "url": f"https://x.test/{n}", "summary": "S", "category": "ai"}
    items = [item(n, "2026-11-20", f"2026-11-20T10:{n:02}:00+00:00") for n in range(55)]
    items.append(item("late", "2026-11-08", "2026-11-21T09:00:00+00:00"))  # added last, dated before all the others: last on the site
    before = list(items)
    links = [e.text for e in ET.fromstring(build.rss(items)).iter("link")][2:]  # after the channel's and its image's
    assert len(links) == 50 and links[0] == "https://x.test/late" and links[1] == "https://x.test/54"
    assert items == before  # the site's order is left as it was
    flagged = [{**i, "exploited": {"kind": "flaw"}} for i in items]
    assert "https://x.test/late" in build.feeds_for(flagged)["exploited.xml"]  # the section feeds choose the same way


def test_og_image_is_a_preview_card_with_or_without_picks():
    from datetime import date
    item = {"url": "https://x.test/a", "title": "A headline " * 20, "publisher": "P", "category": "security"}
    data = {"items": [item], "weekly": {"items": [{"url": item["url"], "why": "Do the thing. " * 20}]}}
    for d in (data, {"items": []}):
        img = build.og_image(d, date(2026, 11, 7))
        assert img.size == (1200, 630)
    a, b = (build.og_image(data, date(2026, 11, 7)).tobytes() for _ in range(2))
    assert a == b  # the same inputs draw the same card, so an unchanged day commits nothing


def test_icons_are_found_in_pages_that_leave_out_quotes():
    page = "<link rel=icon type=image/png sizes=32x32 href=/icons/32.png><link rel=apple-touch-icon-180x180 href=/icons/180.png>"
    assert build.icon_candidates(page, "https://x.test/")[:2] == ["https://x.test/icons/180.png", "https://x.test/icons/32.png"]


def test_icon_candidates_prefer_big_touch_icons_and_skip_svg():
    page = """<link rel="icon" href="/favicon-16.png" sizes="16x16"><link rel="icon" type="image/svg+xml" href="/icon.svg">
    <link rel="mask-icon" href="/mask.png"><link rel="apple-touch-icon" href="/touch.png"><link rel="icon" href="/big.png" sizes="96x96">"""
    got = build.icon_candidates(page, "https://x.test/blog/")
    assert got == ["https://x.test/touch.png", "https://x.test/big.png", "https://x.test/favicon-16.png",
                   "https://x.test/apple-touch-icon.png", "https://x.test/favicon.ico"]
    assert build.icon_candidates("", "https://x.test/") == ["https://x.test/apple-touch-icon.png", "https://x.test/favicon.ico"]


def test_icon_slugs_match_the_test_fixtures_rule():
    # tests/fixtures/fetch.mjs names each saved page with its own slug(), and app.js iconSlug() is the same rule: one
    # publisher, one name, in all three.
    meta = json.loads((build.ROOT / "tests" / "fixtures" / "meta.json").read_text())
    assert meta and all(f"{build.slug(publisher)}.html" == m["file"] for publisher, m in meta.items())


def test_stories_are_dated_in_the_site_time_zone():
    import time
    late = {"link": "https://x.test/a", "title": "T", "published_parsed": time.strptime("2026-11-07 01:00", "%Y-%m-%d %H:%M")}  # 8pm on the 6th, Eastern
    (item,) = build.candidates("P", [late], {}, datetime(2026, 11, 1, tzinfo=timezone.utc))
    assert item["date"] == "2026-11-06"
    assert item["published"] == "2026-11-07T01:00:00+00:00"  # the exact time too, for the publish date on hover


def test_a_feed_that_gives_only_a_date_keeps_that_date():
    import time
    dated = {"link": "https://x.test/a", "title": "T", "published_parsed": time.strptime("2026-11-17 00:00", "%Y-%m-%d %H:%M")}  # "Tue, 17 Nov 2026 00:00:00 +0000"
    (item,) = build.candidates("P", [dated], {}, datetime(2026, 11, 1, tzinfo=timezone.utc))
    assert item["date"] == "2026-11-17"  # not the 16th: midnight UTC is 7pm the evening before in New York


def test_a_post_at_7pm_eastern_keeps_its_evening():
    import time
    evening = {"link": "https://x.test/a", "title": "T", "published": "Tue, 08 Dec 2026 19:00:00 -0500",
               "published_parsed": time.strptime("2026-12-09 00:00", "%Y-%m-%d %H:%M")}  # midnight UTC once parsed
    (item,) = build.candidates("P", [evening], {}, datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert item["date"] == "2026-12-08"


def test_icon_art_flags_only_single_color_artwork_on_transparency(tmp_path):
    from PIL import Image, ImageDraw
    def icon(name, fill, bg=(0, 0, 0, 0)):
        img = Image.new("RGBA", (64, 64), bg)
        ImageDraw.Draw(img).ellipse((12, 12, 52, 52), fill=fill)
        img.save(tmp_path / name)
        return tmp_path / name
    assert build.icon_art(icon("octocat.png", (20, 20, 20, 255))) == "dark"
    assert build.icon_art(icon("white.png", (250, 250, 250, 255))) == "light"
    assert build.icon_art(icon("red.png", (150, 20, 30, 255))) is None            # colored: left alone
    assert build.icon_art(icon("tile.png", (20, 20, 20, 255), (255, 255, 255, 255))) is None  # on its own tile


def test_verify_tldr_drops_bullets_with_figures_the_article_lacks():
    text = "SonicWall fixed CVE-2026-19868 (CVSS 7.1). Upgrade to SonicOS 7.3.4-7013 by November 20, 2026."
    good = ["SonicWall fixed CVE-2026-19868, rated CVSS 7.1.", "Upgrade to SonicOS 7.3.4-7013 by November 20."]
    assert build.verify_tldr(good + ["Also fixes CVE-2026-99999 in version 8.0."], text) == good  # invented figures go
    assert build.verify_tldr(["Patch now.", "Upgrade to 9.9.9."], text) == []  # under two left: none at all
    # The front of a longer version isn't that version: "fixed in 10.3.4" would send readers to the wrong release.
    fixed = "The fix ships in 10.3.4.44 and 2.1.9. Older 3.0 builds stay vulnerable."
    assert build.verify_tldr(["Fixed in version 10.3.4.", "Update now to 2.1 today."], fixed) == []
    assert build.verify_tldr(["Fixed in 10.3.4.44 and 2.1.9.", "Builds on 3.0 stay vulnerable."], fixed) == ["Fixed in 10.3.4.44 and 2.1.9.", "Builds on 3.0 stay vulnerable."]


def test_verify_tldr_keeps_a_figure_a_bullet_joins_or_pluralizes():
    """The UK's under-16 ban (2026-12-11): the article says "under 16", and a lead bullet saying "under-16s" was dropped,
    leaving an upshot that never said what the story was about."""
    text = "The regulations would bar children under 16 from social media, enforced from May 26, 2027, and 1990s rules."
    lead = "UK rules would bar under-16s from social media from May 26, 2027."
    assert build.verify_tldr([lead, "Rules from the 1990s go."], text) == [lead, "Rules from the 1990s go."]
    assert build.verify_tldr([lead.replace("16s", "18s"), "Rules from the 1990s go."], text) == []  # a wrong number still goes
    cve = "SonicWall fixed CVE-2026-19868."
    assert build.verify_tldr(["Fixed CVE-2026-1986.", cve], "SonicWall fixed CVE-2026-19868 (CVSS 7.1).") == []  # a wrong ID stays wrong


def test_verify_tldr_matches_across_unicode_hyphens():
    """OpenAI's GPT‑6.2 Cyber (2026-12-21): the article writes "GPT‑6.2" with U+2011, the bullets "GPT-6.2", and the
    upshot came out empty."""
    text = "GPT‑6.2 Cyber goes to Daybreak Red customers and refuses less than GPT‑6.1."
    bullets = ["GPT-6.2 Cyber goes to Daybreak Red customers.", "It refuses less than GPT-6.1."]
    assert build.verify_tldr(bullets, text) == bullets
    assert build.verify_tldr([b.replace("-", "‐") for b in bullets], text.replace("‑", "-")) != []
    assert build.verify_tldr(["GPT-6.3 is out.", bullets[0]], text) == []  # a wrong version still goes


def test_checks_match_look_alike_characters():
    """A 2026-12-21 replay of upshots on stored articles: bullets dropped over "Qwen3–8B" (en dash), "9.57×", "GPT‑6.2’s"
    and an invisible word joiner, each written plainly by the model."""
    text = "Tests on Qwen3–8B ran 9.57× faster; GPT‑6.2’s designs bound 75⁠% of targets, −0.2 loss."
    bullets = ["Qwen3-8B ran 9.57x faster.", "GPT-6.2's designs bound 75% of targets.", "Loss fell by -0.2."]
    assert build.verify_tldr(bullets, text) == bullets
    assert build.verify_tldr(["Qwen3-7B ran 9.57x faster.", bullets[1]], text) == []  # a wrong figure still goes
    assert cves.grounded("Fixed in 2.1–2.4. Fixed in 9.9.", "Affected: 2.1-2.4") == "Fixed in 2.1–2.4."
    assert editions.headline_holds("GPT-6.2’s cyber model", "OpenAI ships GPT‑6.2 Cyber")
    item = {"title": "Vendor ships fix", "excerpt": "A patch for GPT‑6.2 is out now."}
    assert build.in_story("patch for GPT-6.2 is out", item, re.compile("patch"))


def test_every_check_reads_figures_alike():
    """Upshots, briefs and headlines share one figure check: a possessive, a joined or plural figure, and a longer
    number are read the same way in each."""
    text = "OpenAI ships GPT‑6.2 Cyber to users under 16 on version 10.3.4.44."
    bullets = ["GPT-6.2's cyber model reaches under-16s.", "It runs on 10.3.4.44."]
    assert build.verify_tldr(bullets, text) == bullets
    assert cves.grounded("GPT-6.2's model reaches under-16s. It runs on 10.3.4.", text) == "GPT-6.2's model reaches under-16s."
    assert editions.headline_holds("OpenAI's GPT-6.2 reaches under-16s", text)
    assert not editions.headline_holds("OpenAI ships GPT-6 Cyber", text)  # the front of a longer version isn't it
    assert not editions.headline_holds("OpenAI ships GPT-7 Cyber", text)


def test_add_tldrs_checks_figures_against_the_title(monkeypatch):
    """Simon Willison's "datasette 1.0a49": the version is in the title the model is given, not the post's text."""
    monkeypatch.setattr(build, "llm", lambda system, user, schema: ["Datasette 1.0a49 adds column extraction.", "It adds an API explorer."])
    item = {"url": "u", "title": "datasette 1.0a49"}
    build.add_tldrs([item], {"u": "This release adds column extraction and an API explorer."})
    assert item["tldr"] == ["Datasette 1.0a49 adds column extraction.", "It adds an API explorer."]


def test_add_tldrs_retries_an_upshot_an_older_check_emptied(monkeypatch):
    monkeypatch.setattr(build, "llm", lambda system, user, schema: ["GPT-6.2 Cyber is out.", "It beats GPT-6.1."])
    text = "GPT‑6.2 Cyber is out and beats GPT‑6.1."
    old, current = {"url": "old", "title": "Old", "tldr": []}, {"url": "now", "title": "Now", "tldr": [], "tldr_check": build.TLDR_CHECK}
    assert build.wants_tldr(old) and not build.wants_tldr(current)
    assert build.add_tldrs([old, current], {"old": text, "now": text}) == 1
    assert old["tldr"] == ["GPT-6.2 Cyber is out.", "It beats GPT-6.1."] and "tldr_check" not in old
    assert current["tldr"] == []
    failed = {"url": "f", "title": "F", "tldr": []}
    build.add_tldrs([failed], {"f": "nothing numeric here"})
    assert failed == {"url": "f", "title": "F", "tldr": [], "tldr_check": build.TLDR_CHECK}  # emptied again: not retried


def test_add_tldrs_writes_once_and_retries_failures(monkeypatch):
    calls = []
    def fake(system, user, schema):
        calls.append(json.loads(user)["title"])
        if "fail" in user:
            raise RuntimeError("boom")
        return ["It happened on 5 May.", "Patch to 2.1 now."]
    monkeypatch.setattr(build, "llm", fake)
    items = [{"url": "a", "title": "A"}, {"url": "b", "title": "fail"}, {"url": "c", "title": "C", "tldr": ["old"]}, {"url": "d", "title": "D"}]
    texts = {"a": "Released 5 May; upgrade to 2.1.", "b": "fail", "c": "x", "d": "nothing numeric here"}
    build.add_tldrs(items, texts)
    assert items[0]["tldr"] == ["It happened on May 5.", "Patch to 2.1 now."]  # checked against "5 May", then set month first
    assert "tldr" not in items[1]           # failed: tried again next build
    assert items[2]["tldr"] == ["old"]      # written once, never redone
    assert items[3]["tldr"] == []           # figures not in the article: kept out, and not retried
    assert sorted(calls) == ["A", "D", "fail"]
    calls.clear()
    build.add_tldrs([{"url": str(n), "title": str(n)} for n in range(5)], {str(n): "5 May 2.1" for n in range(5)}, limit=2)
    assert len(calls) == 2


def test_a_story_whose_article_cant_be_read_is_summarized_from_its_cves(monkeypatch, tmp_path):
    import cves
    monkeypatch.setattr(cves, "DIR", tmp_path)
    page = {"id": "CVE-2026-84869", "description": "Files may be executed through an active remote session.",
            "systems": [{"vendor": "connectwise", "product": "screenconnect", "fixed": ["26.6.5.9742"]}],
            "kev": {"added": "2026-09-11", "due": "2026-09-14", "name": "ScreenConnect Missing Authorization",
                    "action": "Apply mitigations per vendor instructions or discontinue use of the product if mitigations are unavailable.",
                    "ransomware": False},
            "brief": {"patch": "Fixed in 26.6.5.9742.", "summary": "",
                      "mitigation": "Disable third-party extensions. Follow CISA's Forensics Triage Requirements and evaluate each asset's internet exposure."}}
    (tmp_path / "CVE-2026-84869.json").write_text(json.dumps(page))
    seen = []
    def fake(system, user, schema):
        seen.append((system, json.loads(user)["article"]))
        return ["Attackers exploit CVE-2026-84869 in ScreenConnect.", "Update to 26.6.5.9742.", "Do it by 2026-09-14.", "Affects 500 MSPs.",
                "Apply mitigations per vendor instructions or discontinue use."]
    monkeypatch.setattr(build, "llm", fake)
    blocked = {"url": "a", "title": "CVE-2026-84869 in ScreenConnect exploited", "summary": "Huntress saw it exploited.", "cves": ["CVE-2026-84869"]}
    no_cves = {"url": "b", "title": "Vendor credentials abused", "cves": []}
    no_page = {"url": "c", "title": "New flaw", "cves": ["CVE-2026-1"]}  # its page comes with this build: next build
    assert build.add_tldrs([blocked, no_cves, no_page], {}) == 1
    system, facts = seen[0]
    assert build.TLDR_CVES in system and "26.6.5.9742" in facts and "Huntress saw it exploited." in facts
    assert "2026-09-14" not in facts  # CISA's federal deadline isn't a fact the upshot may use
    assert "Disable third-party extensions." in facts  # the brief's product step stays; CISA's standard wording doesn't
    assert not any(p in facts for p in ("vendor instructions", "discontinue use", "Forensics Triage", "internet exposure"))
    assert "never CISA's standard" in system
    # Invented figures are dropped, and so is CISA's standard wording if the model repeats it.
    assert blocked["tldr"] == ["Attackers exploit CVE-2026-84869 in ScreenConnect.", "Update to 26.6.5.9742."]
    assert blocked["tldr_from"] == "cves"
    assert "tldr" not in no_cves and "tldr" not in no_page
    # Once the article can be read, its upshot replaces the CVEs' one; one that fails the check doesn't.
    monkeypatch.setattr(build, "llm", lambda *a: ["Huntress saw 205 hosts hit.", "Update now."])
    build.add_tldrs([blocked], {"a": "Huntress saw 205 hosts hit."})
    assert blocked["tldr"] == ["Huntress saw 205 hosts hit.", "Update now."] and "tldr_from" not in blocked
    redo = {**blocked, "tldr": ["kept"], "tldr_from": "cves"}
    build.add_tldrs([redo], {"a": "no figures"})
    assert redo["tldr"] == ["kept"] and "tldr_from" not in redo  # written once from the text, never redone


def test_rss_is_well_formed():
    xml = build.rss([{"date": "2026-11-05", "title": "A & B <c>", "url": "https://x.test/?a=1&b=2",
                      "category": "ai", "summary": "s"}])
    assert ET.fromstring(xml).find("channel/item/title").text == "A & B <c>"


def test_cap_per_day_keeps_most_relevant():
    items = [{"date": "2026-01-02", "category": "other", "relevance": n, "url": str(n)} for n in range(build.DAILY_MAX + 5)]
    items.append({"date": "2026-01-01", "category": "other", "relevance": 1, "url": "old"})
    out = build.cap_per_day(items)
    today = [i for i in out if i["date"] == "2026-01-02"]
    assert len(today) == build.DAILY_MAX and today[0]["relevance"] == build.DAILY_MAX + 4  # most relevant first
    assert out[-1]["url"] == "old"                                                          # newest day first


def test_cap_per_day_keeps_everything_that_cleared_the_bar():
    day = lambda cat, rel, url: {"date": "2026-11-06", "category": cat, "relevance": rel, "publisher": "P", "url": url}
    big = [day("security", 8, f"s{n}") for n in range(6)] + [day("infrastructure", 6, "a1"), day("infrastructure", 6, "a2")]
    assert len(build.cap_per_day(big)) == 8  # no per-category quota: a big security day shows as one


def test_cap_per_day_never_drops_a_published_story():
    day = lambda rel, url: {"date": "2026-11-08", "category": "other", "relevance": rel, "publisher": "P", "url": url}
    published = [day(5, f"p{n}") for n in range(build.DAILY_MAX)]
    out = [i["url"] for i in build.cap_per_day(published + [day(9, "late")], published={id(i) for i in published})]
    assert "late" not in out and len(out) == build.DAILY_MAX  # the daily max only ever trims new stories
    some = published[:3]
    out = [i["url"] for i in build.cap_per_day(some + [day(9, "late")], published={id(i) for i in some})]
    assert out[0] == "late" and len(out) == 4  # room left: it's added, and ranked first


def test_cap_per_day_ranks_by_score_then_original_source():
    day = lambda rel, pub, url: {"date": "2026-01-02", "category": "security", "relevance": rel, "publisher": pub, "url": url}
    out = build.cap_per_day([day(8, "The Hacker News", "news"), day(8, "Rapid7", "orig"), day(9, "BleepingComputer", "top")])
    assert [i["url"] for i in out] == ["top", "orig", "news"]


def test_upgrade_source_swaps_news_for_the_original():
    r = {"category": "security", "summary": "new summary", "relevance": 8}
    old = {"title": "Big Flaw", "url": "https://news.test/a", "publisher": "BleepingComputer", "relevance": 9, "date": "2026-01-01", "minutes": 2}
    item = {"title": "Our advisory", "url": "https://vendor.test/a", "publisher": "Rapid7"}
    assert build.upgrade_source([old], "big flaw", item, r)
    assert old["url"] == "https://vendor.test/a" and old["publisher"] == "Rapid7" and old["summary"] == "new summary"
    assert old["relevance"] == 9 and old["date"] == "2026-01-01" and "minutes" not in old  # keeps its place; time refetched
    assert not build.upgrade_source([old], "our advisory", {**item, "url": "x", "publisher": "Wiz"}, r)  # already original
    # A weekly pick follows the swap, and the old article's TL;DR goes, to be rewritten from the original.
    pick = {"title": "Pick", "url": "https://news.test/p", "publisher": "The Hacker News", "relevance": 8, "date": "2026-01-01", "tldr": ["Old fact."]}
    weekly = {"items": [{"url": "https://news.test/p", "why": "Patch now."}, {"url": "https://else.test/q", "why": "x"}]}
    assert build.upgrade_source([pick], "pick", {**item, "url": "https://vendor.test/p"}, r, weekly)
    assert weekly["items"][0]["url"] == "https://vendor.test/p" and weekly["items"][1]["url"] == "https://else.test/q"
    assert "tldr" not in pick
    other = {"title": "Other", "url": "n", "publisher": "SecurityWeek"}
    assert not build.upgrade_source([other], "Other", {**item, "publisher": "The Record"}, r)            # news for news
    assert other["url"] == "n"


def test_scoring_never_sees_recent_headlines(monkeypatch):
    sent = {}
    monkeypatch.setattr(build, "llm", lambda system, user, schema: sent.update(payload=json.loads(user)) or
                        [{"id": 0, "category": "ai", "relevance": 8, "summary": "s"}])
    out = build.classify({"url": "https://x.test/a", "title": "T", "publisher": "P", "excerpt": "E"})
    assert sent["payload"] == [{"id": 0, "title": "T", "publisher": "P", "excerpt": "E"}]
    assert out["relevance"] == 8


def test_find_repeats_sends_recent_headlines(monkeypatch):
    sent = {}
    monkeypatch.setattr(build, "llm", lambda system, user, schema: sent.update(json.loads(user)) or
                        [{"id": 0, "duplicate_of": "Old headline"}])
    out = build.find_repeats([{"url": "https://x.test/a", "title": "T", "publisher": "P", "excerpt": "E", "summary": "S"}],
                             ["Old headline"])
    assert sent["recent"] == ["Old headline"] and sent["items"][0]["summary"] == "S"
    assert out == {"https://x.test/a": "Old headline"}


def test_repeats_always_leaves_one_copy():
    recent = {build.norm("OpenSSH flaw  lets attackers in")}
    assert build.repeats("openssh flaw lets attackers in", 0, set(), recent)  # quoted, case/space-insensitive
    assert not build.repeats("OpenSSH flaw", 0, set(), recent)              # misquote is ignored
    assert build.repeats("0", 3, {0}, set())                                # earlier, covered batch item
    assert not build.repeats("0", 3, set(), set())                          # earlier item not covered
    assert not build.repeats("3", 3, {3}, set())                            # points at itself
    assert not build.repeats("5", 3, {5}, set())                            # points forward
    assert not build.repeats(None, 3, set(), set())


def test_each_story_is_scored_alone(monkeypatch):
    batches = []
    def fake_classify(item):
        batches.append(item["url"])
        return {"category": "ai", "relevance": 8, "summary": "s"}
    monkeypatch.setattr(build, "classify", fake_classify)
    items = [{"url": f"https://x.test/{n}", "title": "T", "publisher": "P", "excerpt": "E"} for n in range(5)]
    out = build.score_each(items)
    assert sorted(batches) == sorted(i["url"] for i in items) and set(out) == {i["url"] for i in items}  # one call each, in any order: they run in parallel


def test_score_each_reports_failures_as_none(monkeypatch):
    def boom(item):
        raise RuntimeError("402")
    monkeypatch.setattr(build, "classify", boom)
    assert build.score_each([{"url": "https://x.test/a", "title": "T", "publisher": "P", "excerpt": "E"}]) == {"https://x.test/a": None}


def test_every_story_but_a_security_one_is_scored_again_from_its_article(monkeypatch):
    def item(name):
        return {"url": f"https://x.test/{name}", "title": name, "publisher": "P", "excerpt": "E"}
    items = [item(n) for n in ("analysis", "flaw", "blocked", "fails", "unscored")]
    first = {i["url"]: {"category": "security" if i["title"] == "flaw" else "ai", "relevance": 6} for i in items}
    first["https://x.test/unscored"] = None
    long = "word " * build.SCORE_CHARS
    calls = fake_extract(monkeypatch, {"words": {}, "texts": {"https://x.test/analysis": long, "https://x.test/fails": long}})
    def fake_classify(item, article):
        assert article == long
        if item["title"] == "fails":
            raise RuntimeError("402")
        return {"category": "ai", "relevance": 8}
    monkeypatch.setattr(build, "classify", fake_classify)
    out = build.score_articles(items, first, {"https://x.test/analysis": "<p>feed body</p>", "https://x.test/flaw": "<p>b</p>"})
    assert out == first | {"https://x.test/analysis": {"category": "ai", "relevance": 8}}  # the rest keep their first score
    [sent] = calls
    assert sent["store"] is False  # most of these are never published
    assert sent["textFor"] == ["https://x.test/analysis", "https://x.test/blocked", "https://x.test/fails"]
    assert sent["feeds"] == {"https://x.test/analysis": "<p>feed body</p>"}


def test_stories_keep_their_first_score_when_articles_cant_be_read(monkeypatch):
    def broken(*a, **kw):
        raise OSError("no node")
    monkeypatch.setattr(build.subprocess, "run", broken)
    first = {"https://x.test/a": {"category": "ai", "relevance": 6}}
    assert build.score_articles([{"url": "https://x.test/a", "title": "T", "publisher": "P", "excerpt": "E"}], first, {}) == first


def test_the_article_goes_to_the_model_cut_to_length(monkeypatch):
    sent = []
    monkeypatch.setattr(build, "llm", lambda system, user, schema: sent.append((system, json.loads(user)[0], schema)) or [{}])
    story = {"url": "u", "title": "T", "publisher": "P", "excerpt": "E"}
    build.classify(story)
    build.classify(story, "x" * 50000)
    assert sent[0] == (build.CLASSIFY_PROMPT, {"id": 0, "title": "T", "publisher": "P", "excerpt": "E"}, build.CLASSIFY_SCHEMA)
    assert sent[1][0] == build.ARTICLE_PROMPT and len(sent[1][1]["article"]) == build.SCORE_CHARS and sent[1][2] == build.ARTICLE_SCHEMA


def fake_extract(monkeypatch, out, returncode=0):
    calls = []
    def run(cmd, input, **kw):
        calls.append(json.loads(input))
        return build.subprocess.CompletedProcess(cmd, returncode, json.dumps(out), "")
    monkeypatch.setattr(build.subprocess, "run", run)
    return calls


def test_reading_times_come_from_the_extracted_articles(monkeypatch):
    calls = fake_extract(monkeypatch, {"words": {"https://x.test/long": 690, "https://x.test/blocked": 0, "https://x.test/done": 2000}})
    items = [{"url": "https://x.test/long", "publisher": "P"}, {"url": "https://x.test/blocked"}, {"url": "https://x.test/slow"}, {"url": "https://x.test/done", "minutes": 5}]
    assert build.add_reading_times(items) is None
    assert [i.get("minutes") for i in items] == [3, 0, None, 5]  # no entry means try again; a known time stays
    assert calls[0]["feeds"] == {}


def test_reading_times_prefer_whole_articles_in_feeds(monkeypatch):
    calls = fake_extract(monkeypatch, {"words": {"https://x.test/a": 200}})
    items = [{"url": "https://x.test/a", "minutes": 0}, {"url": "https://x.test/b"}]
    body = "<p>" + "word " * 1610 + "</p>"
    build.add_reading_times(items, {"https://x.test/a": body, "https://x.test/off-site": body})
    assert items[0]["minutes"] == 7
    assert calls[0]["items"][0]["minutes"] == 7
    assert calls[0]["feeds"] == {"https://x.test/a": body}  # only the stories on the site go to extract.mjs


def test_a_storys_cves_are_the_ones_it_names_not_its_articles_background():
    item = {"title": "Barracuda ESG flaw exploited", "cves": ["CVE-2026-116606"], "summary": "Also CVE-2026-111560.",
            "tldr": ["Patch CVE-2026-116606 now.", "Admin UI access needed."]}
    assert build.own_cves(item) == ["CVE-2026-111560", "CVE-2026-116606"]


def test_reading_times_report_when_the_store_cant_be_updated(monkeypatch):
    fake_extract(monkeypatch, {"words": {}, "error": "KV 403"})
    assert build.add_reading_times([{"url": "https://x.test/a"}]) == "KV 403"
    fake_extract(monkeypatch, {}, returncode=1)
    assert "exited 1" in build.add_reading_times([{"url": "https://x.test/a"}])


def test_feed_articles_keeps_whole_articles_and_ignores_teasers():
    long = "<p>" + "word " * 690 + "</p>"
    fetched = {"f": ("Feed", [{"link": "https://x.test/full?utm_source=rss", "content": [{"value": long}], "summary": "short"},
                              {"link": "https://x.test/summary", "summary": long},
                              {"link": "https://x.test/teaser", "summary": "word " * 25}]), "dead": None}
    assert build.feed_articles(fetched) == {"https://x.test/full": long, "https://x.test/summary": long}


def test_run_summary_counts_and_near_misses():
    new = [{"url": f"https://x.test/{n}", "title": f"T{n}", "publisher": "P"} for n in range(5)]
    scores = {new[0]["url"]: {"category": "security", "relevance": 8, "summary": "s"},
              new[1]["url"]: {"category": "security", "relevance": 7, "summary": "s"},   # one under the Security bar
              new[2]["url"]: {"category": "regulation", "relevance": 5, "summary": "s"},
              new[3]["url"]: None,                                                        # scoring failed
              new[4]["url"]: {"category": "ai", "relevance": build.MIN_RELEVANCE["ai"] - 1, "piece": "release", "summary": "s"}}
    flagged = {**new[1], "exploited": {"kev": [], "at": "t"}}
    out = build.run_summary(45, 1, new, scores, [(new[0], scores[new[0]["url"]]), (flagged, scores[new[1]["url"]])], [], [])
    assert "**Exploited:** 1 (1 below the bar)" in out  # how often the flag fires, and how often it bends the bar
    assert "45 fetched, 1 failed" in out and "**New stories:** 5" in out and "**Scored:** 4 (1 failed" in out
    assert "**Kept:** 2" in out and "[T0](https://x.test/0)" in out
    near = out.split("One point under the bar")[1]
    assert "T1" in near and "T2" not in near
    assert f"| ai | {build.MIN_RELEVANCE['ai'] - 1} | release | P | [T4]" in near and "| security | 7 |  | P | [T1]" in near  # the kind, when the article was scored


def test_llm_reads_the_cli_and_refuses_another_model(monkeypatch):
    import types
    replies = []
    monkeypatch.setattr(build.subprocess, "run", lambda *a, **k: replies.pop(0))
    ok = {"structured_output": {"items": [{"id": 0}]}, "modelUsage": {build.MODEL: {}}}
    replies.append(types.SimpleNamespace(stdout=json.dumps(ok), stderr="", returncode=0))
    assert build.llm("system", "user", {}) == [{"id": 0}]

    swapped = dict(ok, modelUsage={"claude-other": {}})  # the CLI answered with a different model
    replies.append(types.SimpleNamespace(stdout=json.dumps(swapped), stderr="", returncode=0))
    with pytest.raises(RuntimeError, match="not " + build.MODEL):
        build.llm("system", "user", {})

    replies.append(types.SimpleNamespace(stdout="", stderr="Invalid API key", returncode=1))
    with pytest.raises(RuntimeError, match="Invalid API key"):
        build.llm("system", "user", {})


def test_llm_image_reads_the_streams_result_line(monkeypatch):
    import types
    seen, replies = {}, []
    def run(cmd, **k):
        seen.update(cmd=cmd, input=k["input"])
        return replies.pop(0)
    monkeypatch.setattr(build.subprocess, "run", run)
    result = {"type": "result", "structured_output": {"verdict": "specific"}, "modelUsage": {build.MODEL: {}}}
    lines = [json.dumps({"type": "system"}), json.dumps(result), ""]
    replies.append(types.SimpleNamespace(stdout="\n".join(lines), stderr="", returncode=0))
    assert build.llm_image("system", "Story: T", b"jpeg", {}) == {"verdict": "specific"}
    assert "stream-json" in seen["cmd"] and json.loads(seen["input"])["message"]["content"][1]["text"] == "Story: T"

    replies.append(types.SimpleNamespace(stdout=json.dumps(dict(result, modelUsage={"claude-other": {}})), stderr="", returncode=0))
    with pytest.raises(RuntimeError, match="not " + build.MODEL):
        build.llm_image("system", "Story: T", b"jpeg", {})

    replies.append(types.SimpleNamespace(stdout=json.dumps({"type": "system"}), stderr="Invalid API key", returncode=1))
    with pytest.raises(RuntimeError, match="Invalid API key"):
        build.llm_image("system", "Story: T", b"jpeg", {})


def test_entry_time_reads_dates_feedparser_cant():
    when = build.entry_time({"published": "Nov 05, 2026 00:00:00-0600"})
    assert when == datetime(2026, 11, 5, 6, 0, tzinfo=timezone.utc)
    assert build.entry_time({"published": "Nov 05, 2026"}) == datetime(2026, 11, 5, tzinfo=timezone.utc)
    assert build.entry_time({"published": "sometime soon"}) is None


def test_an_entry_with_an_impossible_date_or_link_is_passed_over():
    assert build.entry_time({"published_parsed": (-1, 11, 30, 0, 0, 0, 0, 0, 0)}) is None  # "0000-00-00T00:00:00Z", as feedparser reads it
    assert build.normalize_url("http://[bad/x") == ""
    now = datetime.now(timezone.utc)
    bad = {"link": "http://[bad/x", "title": "Bad link", "published_parsed": now.timetuple(), "summary": "<p>" + "word " * 690 + "</p>"}
    good = {"link": "https://x.test/good", "title": "Good", "published_parsed": now.timetuple()}
    undatable = {"link": "https://x.test/year-0", "title": "Year 0", "published_parsed": (-1, 11, 30, 0, 0, 0, 0, 0, 0)}
    assert [c["url"] for c in build.candidates("P", [bad, undatable, good], {}, now - timedelta(days=3))] == ["https://x.test/good"]
    assert build.feed_articles({"f": ("P", [bad])}) == {}
    assert build.silent_feeds({"f": ("P", [undatable])}, date(2026, 11, 20)) == {"f": "entries have no readable dates, so every story is skipped"}


def test_silent_feeds_flags_empty_undated_and_quiet_feeds():
    today = date(2026, 11, 20)
    t = lambda d: time.strptime(d, "%Y-%m-%d")
    fetched = {
        "https://ok": ("OK", [{"published_parsed": t("2026-11-01")}]),
        "https://quiet": ("Quiet", [{"published_parsed": t("2026-09-01")}, {"published_parsed": t("2026-08-01")}]),
        "https://undated": ("Undated", [{"title": "x"}]),
        "https://empty": ("Empty", []),
        "https://down": None,  # failing feeds are reported separately
    }
    silent = build.silent_feeds(fetched, today)
    assert set(silent) == {"https://quiet", "https://undated", "https://empty"}
    assert silent["https://quiet"] == "last post 2026-09-01"


def test_feed_links_finds_advertised_feeds():
    page = '''<link rel="alternate" type="application/rss+xml" href="/feed.xml">
              <link type="application/atom+xml" rel="alternate" href="https://x.test/atom?a=1&amp;b=2">
              <link rel="stylesheet" href="/s.css"><link rel="alternate" hreflang="de" href="/de/">'''
    assert build.feed_links(page, "https://x.test/blog/") == ["https://x.test/feed.xml", "https://x.test/atom?a=1&b=2"]


def test_feed_health_report_is_empty_when_all_is_well():
    assert build.feed_health_report({}, [], {}, {}, {}) == ""
    md = build.feed_health_report({"https://a": "A", "https://b": "B"}, ["https://a"], {"https://b": "last post 2026-09-01"},
                                  {"https://a": "https://a2"}, {"https://a": ["https://a/new.xml"]})
    assert "**A** `https://a`: every fetch errors\n  - maybe `https://a/new.xml`" in md
    assert "**B** `https://b`: last post 2026-09-01" in md and "`https://a` → `https://a2`" in md


def test_feed_health_addresses_stay_in_their_code_spans():
    md = build.feed_health_report({"https://a": "A"}, ["https://a"], {}, {"https://a": "https://b/`x\n@someone"},
                                  {"https://a": ["https://a/x`](https://evil.test) @someone `"]})
    assert "maybe `https://a/x](https://evil.test)@someone`" in md
    assert "`https://a` → `https://b/x@someone`" in md


def test_fetch_reports_only_permanent_redirects():
    import http.server, threading
    feed = b'<rss version="2.0"><channel><title>T</title><item><title>a</title><link>https://x.test/a</link></item></channel></rss>'

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hops = {"/old": (301, "/new"), "/temp": (302, "/new"), "/chain": (301, "/temp")}
            if self.path in hops:
                self.send_response(hops[self.path][0])
                self.send_header("Location", hops[self.path][1])
                self.end_headers()
            else:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(feed)

        def log_message(self, *a):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    build.MOVED.clear()
    try:
        for path in ("/old", "/temp", "/chain", "/new"):
            assert len(build.fetch(("T", base + path))[1]) == 1
    finally:
        server.shutdown()
    assert build.MOVED == {base + "/old": base + "/new"}  # a 302 anywhere in the chain isn't a move


class Drip:
    """A response that sends `size`-byte chunks forever."""
    def __init__(self, size): self.size = size
    def read1(self, n): return b"x" * min(n, self.size)


def test_a_feed_that_never_stops_sending_is_cut_off():
    with pytest.raises(TimeoutError):
        build.read_capped(Drip(1), 10**9, 0.05)  # a byte at a time: no socket timeout ever fires
    with pytest.raises(ValueError):
        build.read_capped(Drip(65536), 200_000, 60)
    assert build.read_capped(Drip(65536), 200_000, 60, cut=True) == b"x" * 200_000


def test_a_gzip_bomb_is_refused():
    import gzip
    assert build.gunzip_capped(gzip.compress(b"<rss/>"), 100) == b"<rss/>"
    with pytest.raises(ValueError):
        build.gunzip_capped(gzip.compress(b"\0" * 10**6), 1000)


def test_icons_are_fetched_only_from_the_web():
    with pytest.raises(ValueError):
        build.get("file:///etc/passwd", 100)


def test_cves_are_found_once_each_upper_cased():
    assert build.cves("Patch cve-2026-1234 and CVE-2026-123456, again CVE-2026-1234; not CVE-26-1") == ["CVE-2026-1234", "CVE-2026-123456"]
    assert build.cves(None) == []
    assert build.cves("CVE-2026-" + "1" * 250) == []  # an ID becomes a file name, so one this long isn't taken


def test_a_claim_counts_only_if_its_quote_is_in_the_story_and_about_exploitation():
    item = {"title": "Ivanti patches VPN flaw", "excerpt": "Ivanti says the flaw  is being exploited in the wild against a small number of customers."}
    claim = lambda evidence, exploited=True: build.verified_claim({"exploited": exploited, "evidence": evidence}, item)
    assert claim("is being exploited in the wild") == "is being exploited in the wild"  # spacing and case don't matter
    assert claim("being actively exploited by attackers") is None        # not in the story
    assert claim("against a small number of customers") is None         # in the story, but says nothing of exploitation
    assert claim("exploited") is None                                    # too short to check
    assert claim("is being exploited in the wild", exploited=False) is None
    # a quote that denies it isn't evidence of it, though it names attacks; one that only denies a patch still is
    denied = {"title": "Cloud flaw fixed", "excerpt": "The company says the bug was not exploited in attacks and there is no evidence of exploitation. "
              "A second flaw hasn't been exploited. A third is being exploited, not yet patched."}
    said = lambda q: build.verified_claim({"exploited": True, "evidence": q}, denied)
    assert said("was not exploited in attacks") is None
    assert said("there is no evidence of exploitation") is None
    assert said("A second flaw hasn't been exploited") is None
    assert said("A third is being exploited, not yet patched") == "A third is being exploited, not yet patched"


def test_a_story_is_flagged_by_cisas_catalog_or_a_checked_claim():
    kev = {"CVE-2026-1111": build.kev_entry({})}
    item = {"title": "Router flaw", "excerpt": "CVE-2026-1111 is a zero-day under attack.", "cves": ["CVE-2026-1111"]}
    r = {"category": "infrastructure", "exploited": False, "evidence": "", "relevance": 6}
    flag = build.exploited(item, r, kev)
    assert flag["kev"] == ["CVE-2026-1111"] and "quote" not in flag  # the catalog needs no claim, in any category
    claim = {"category": "security", "exploited": True, "evidence": "is a zero-day under attack", "relevance": 7}
    assert build.exploited({**item, "cves": []}, claim, {})["quote"] == "is a zero-day under attack"
    assert build.exploited({**item, "cves": []}, {**claim, "category": "ai"}, {}) is None  # claims count for security only
    assert build.exploited({**item, "cves": []}, {**r, "category": "security"}, kev) is None  # no match, no claim


def test_the_catalog_failing_leaves_the_build_running(monkeypatch, capsys):
    def boom(*a, **k):
        raise OSError("timed out")
    monkeypatch.setattr(build.urllib.request, "urlopen", boom)
    assert build.fetch_kev() == {} and "catalog couldn't be read" in capsys.readouterr().out


def test_the_catalog_is_read_as_cve_to_ransomware_use(monkeypatch):
    vulns = [{"cveID": "cve-2026-9", "knownRansomwareCampaignUse": "Unknown"}, {"cveID": "CVE-2026-10", "knownRansomwareCampaignUse": "Known"}]
    class Res:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, *a): return json.dumps({"vulnerabilities": vulns}).encode()
    monkeypatch.setattr(build.urllib.request, "urlopen", lambda req, timeout: Res())
    kev = build.fetch_kev()
    assert set(kev) == {"CVE-2026-9", "CVE-2026-10"} and not kev["CVE-2026-9"]["ransomware"] and kev["CVE-2026-10"]["ransomware"]


def test_a_flaw_cisa_ties_to_ransomware_is_marked_then_or_later():
    item = {"title": "T", "url": "a", "cves": ["CVE-2026-9"]}
    assert build.exploited(item, {"category": "security"}, {"CVE-2026-9": build.kev_entry({"knownRansomwareCampaignUse": "Known"})})["ransomware"] is True
    assert "ransomware" not in build.exploited(item, {"category": "security"}, {"CVE-2026-9": build.kev_entry({})})
    build.tag_kev([item], {"CVE-2026-9": build.kev_entry({})})
    assert "ransomware" not in item["exploited"]
    first = item["exploited"]["at"]
    build.tag_kev([item], {"CVE-2026-9": build.kev_entry({"knownRansomwareCampaignUse": "Known"})})  # CISA ties it to ransomware later
    assert item["exploited"]["ransomware"] is True and item["exploited"]["at"] == first


def test_a_flagged_repeat_hands_its_flag_to_the_copy_on_the_site():
    on_site = {"title": "Big Flaw Exploited", "url": "a", "cves": [], "exploited": {"kev": ["CVE-2026-1"], "at": "t0"}}
    other = {"title": "Something else", "url": "b"}
    build.carry_flag([other, on_site], "big flaw  exploited", {"kev": ["CVE-2026-2"], "at": "t1", "quote": "q"})
    assert on_site["exploited"] == {"kev": ["CVE-2026-1", "CVE-2026-2"], "at": "t0", "quote": "q"}  # kept its first date
    assert "exploited" not in other
    build.carry_flag([other], "Something else", None)
    assert "exploited" not in other


def test_the_daily_cap_never_drops_a_flagged_story():
    day = lambda rel, url, **k: {"date": "2026-11-08", "category": "security", "relevance": rel, "publisher": "P", "url": url, **k}
    full = [day(9, f"p{n}") for n in range(build.DAILY_MAX)] + [day(5, "flagged", exploited={"kev": [], "at": "t", "quote": "q"})]
    assert "flagged" in [i["url"] for i in build.cap_per_day(full)]


def test_flagged_stories_take_none_of_the_days_slots():
    day = lambda rel, url, **k: {"date": "2026-11-08", "category": "security", "relevance": rel, "publisher": "P", "url": url, **k}
    flag = {"kev": [], "at": "t", "quote": "q"}
    flagged = [day(9, f"f{n}", exploited=flag) for n in range(build.DAILY_MAX)]
    out = [i["url"] for i in build.cap_per_day(flagged + [day(8, f"new{n}") for n in range(3)])]
    assert len(out) == build.DAILY_MAX + 3 and {"new0", "new1", "new2"} <= set(out)
    # Stories published earlier in the day do take slots, flagged ones among them still don't.
    published = [day(8, f"p{n}") for n in range(build.DAILY_MAX - 2)] + [day(9, "pf", exploited=flag)]
    out = [i["url"] for i in build.cap_per_day(published + [day(7, f"new{n}") for n in range(5)], published={id(i) for i in published})]
    assert len(out) == build.DAILY_MAX + 1 and [u for u in out if u.startswith("new")] == ["new0", "new1"]


def test_a_late_catalog_listing_tags_a_story_but_keeps_its_dates():
    old = {"title": "T", "url": "a", "added": "2026-11-01T10:00:00+00:00", "cves": ["CVE-2026-5"]}
    plain = {"title": "U", "url": "b", "cves": ["CVE-2026-6"]}
    build.tag_kev([old, plain], {"CVE-2026-5": build.kev_entry({})})
    assert old["exploited"]["kev"] == ["CVE-2026-5"] and old["added"] == "2026-11-01T10:00:00+00:00"  # the pin counts from added
    assert "exploited" not in plain
    first = old["exploited"]["at"]
    build.tag_kev([old], {"CVE-2026-5": build.kev_entry({})})
    assert old["exploited"]["at"] == first  # listed again: unchanged


def test_upgrading_the_source_keeps_both_copies_cves():
    r = {"category": "security", "summary": "s", "relevance": 8}
    old = {"title": "Big Flaw", "url": "n", "publisher": "BleepingComputer", "relevance": 8, "date": "2026-01-01", "cves": ["CVE-2026-1"]}
    assert build.upgrade_source([old], "big flaw", {"title": "Advisory", "url": "v", "publisher": "Rapid7", "cves": ["CVE-2026-2"]}, r)
    assert old["cves"] == ["CVE-2026-1", "CVE-2026-2"]


def test_llm_sends_the_prompt_on_stdin_so_a_long_article_fits(monkeypatch):
    import types
    seen = {}
    def run(cmd, **k):
        seen.update(cmd=cmd, input=k.get("input"))
        return types.SimpleNamespace(stdout=json.dumps({"structured_output": {"items": []}, "modelUsage": {build.MODEL: {}}}), stderr="", returncode=0)
    monkeypatch.setattr(build.subprocess, "run", run)
    article = "word " * 60000  # 300 KB: past the 128 KB a single argument may hold
    build.llm("system", article, {})
    assert seen["input"] == article and article not in seen["cmd"]


def test_a_claim_counts_in_the_words_reporters_use():
    for title in ("Attackers Chain Three Ivanti Connect Secure Flaws to Gain Unauthenticated Root Access",
                  "Active ScreenConnect attacks breach MSPs", "cPGuard Update Channel Hijacked to Backdoor Linux Servers",
                  "Malicious bee-js npm Release Delivers SleepyDuck"):
        assert build.verified_claim({"exploited": True, "evidence": title}, {"title": title, "excerpt": ""}) == title


def test_an_ai_story_a_point_under_the_bar_passes_only_as_analysis_or_policy():
    bar = build.MIN_RELEVANCE["ai"]
    r = lambda piece, short=1, category="ai": {"category": category, "relevance": bar - short, "piece": piece}
    assert build.passes(r("analysis"), None) and build.passes(r("policy"), None)
    assert not any(build.passes(r(p), None) for p in build.PIECES if p not in ("analysis", "policy"))  # launches, how-tos, research
    assert not build.passes({"category": "ai", "relevance": bar - 1}, None)   # scored from its excerpt alone: no kind to go by
    assert not build.passes(r("analysis", 2), None)                           # two short is too far
    assert all(build.passes(r(p, 0), None) for p in build.PIECES)             # at the bar, any kind
    other = "regulation"
    assert not build.passes(r("analysis", build.MIN_RELEVANCE["ai"] - build.MIN_RELEVANCE[other] + 1, other), None)  # only AI's bar bends this way


def test_only_the_article_prompt_asks_what_kind_of_piece_it_is():
    props = lambda s: s["properties"]["items"]["items"]["properties"]
    assert props(build.ARTICLE_SCHEMA).keys() - props(build.CLASSIFY_SCHEMA).keys() == {"piece"}
    assert props(build.ARTICLE_SCHEMA)["piece"]["enum"] == build.PIECES
    assert all(f'"{p}"' in build.ARTICLE_PROMPT for p in build.PIECES) and '"piece"' not in build.CLASSIFY_PROMPT


def test_only_a_zero_day_or_a_cataloged_flaw_bends_the_bar():
    bar = build.MIN_RELEVANCE["security"]
    r = {"category": "security", "relevance": bar - 1}
    flaw = lambda fix, kev=(): {"kev": list(kev), "at": "t", "kind": "flaw", "fix": fix}
    assert build.passes(r, flaw("none"))                                    # exploited, no patch yet: a point under is enough
    assert not build.passes(r, flaw("patch")) and not build.passes(r, flaw("mitigation"))
    assert build.passes(r, flaw("patch", ["CVE-2026-1"]))                   # in CISA's catalog: confirmed, patched or not
    assert build.passes(r, {"kev": ["CVE-2026-1"], "at": "t", "kind": "flaw"})  # remedy unknown
    assert not build.passes({**r, "relevance": bar - 2}, flaw("patch", ["CVE-2026-1"]))
    assert not build.passes(r, {"kev": [], "at": "t", "kind": "compromise"})
    assert not build.passes({**r, "relevance": bar - 2}, flaw("none"))     # too niche: noise
    assert build.passes({**r, "relevance": bar}, None)


def test_a_remedy_claim_counts_only_if_its_quote_is_in_the_story_and_says_so():
    item = {"title": "Fortinet zero-day exploited", "excerpt": "No patch is available yet; disable the SSL-VPN as a workaround. FortiOS 7.4.9 fixes it next week."}
    fix = lambda status, evidence: build.verified_fix({"fix": status, "fix_evidence": evidence}, item)
    assert fix("none", "No patch is available yet") == "none"
    assert fix("mitigation", "disable the SSL-VPN as a workaround") == "mitigation"
    assert fix("patch", "FortiOS 7.4.9 fixes it next week") is None        # coming, not out
    assert fix("patch", "disable the SSL-VPN as a workaround") is None     # a workaround isn't a patch
    assert fix("patch", "No patch is available yet") is None               # names a patch, to say there's none
    assert fix("none", "Fortinet zero-day exploited") is None              # doesn't say there's no fix
    assert fix("unknown", "") is None
    assert build.best_fix("none", "mitigation", None) == "mitigation" and build.best_fix("patch", "none") == "patch" and build.best_fix(None) is None


def test_a_patch_that_is_coming_is_not_out():
    """PaperCut (2026-12-24): "Patches … are scheduled for December 28" was labeled "Patch available" on the 24th."""
    fix = lambda status, quote: build.verified_fix({"fix": status, "fix_evidence": quote}, {"title": "Zero-day exploited", "excerpt": quote})
    for quote in ("Patches for the exploited issues are scheduled for December 28 in versions 26.0.8 and 25.0.15",
                  "PaperCut will release versions 26.0.8 and 25.0.15 on Monday", "The flaw will be fixed in version 1.2.32",
                  "A fix is coming in the next release", "A patch is coming soon", "An official fix is expected in 1.2.32",
                  "Security updates are still in development", "The vendor is working on a patch", "A patch is due to be released",
                  "The vendor plans to release an update", "Block access until patches are available", "It has developed patches for the issues exploited in attacks",
                  "The update will be available on Tuesday"):
        assert fix("patch", quote) is None, quote
        assert fix("none", quote) == "none", quote
    for quote in ("Update to 10.6p2 as soon as possible", "It is the eighth Chrome zero-day to be fixed this year",
                  "Cisco released fixed versions on December 3", "Install the emergency update, which is available now",
                  "Upgrade to 4.1.5, expected behavior is unchanged", "Patches are available for all supported versions",
                  "The vendor developed a fix and released it in 4.1.5"):
        assert fix("patch", quote) == "patch", quote
        assert fix("none", quote) is None, quote
    assert fix("none", "More attacks are expected this week") is None  # coming, but not a fix


def test_a_catalog_match_has_at_least_a_mitigation_and_a_compromise_has_no_patch_status():
    item = {"title": "T", "excerpt": "Attackers are exploiting it in the wild and no patch is available yet.", "cves": ["CVE-2026-1"]}
    claim = {"category": "security", "exploited": True, "kind": "flaw", "evidence": "exploiting it in the wild", "fix": "none", "fix_evidence": "no patch is available yet"}
    assert build.exploited(item, claim, {})["fix"] == "none"
    assert "fix" not in build.exploited(item, claim, {"CVE-2026-1": build.kev_entry({})})  # listed: a remedy exists, of a kind it doesn't say
    assert build.exploited({**item, "excerpt": "Attackers are exploiting it in the wild; update to 2.0 now."},
                           {**claim, "fix": "patch", "fix_evidence": "update to 2.0 now"}, {"CVE-2026-1": build.kev_entry({})})["fix"] == "patch"
    worm = {"title": "Malicious npm release steals tokens", "excerpt": "Remove the malicious versions and rotate tokens.", "cves": []}
    flag = build.exploited(worm, {"category": "security", "exploited": True, "kind": "compromise", "evidence": "Malicious npm release steals tokens",
                                  "fix": "mitigation", "fix_evidence": "rotate tokens"}, {})
    assert flag["kind"] == "compromise" and "fix" not in flag  # steps, not a patch: the upshot carries them


def test_later_news_only_raises_a_flaws_remedy():
    flaw = {"title": "Zero-day", "url": "a", "cves": ["CVE-2026-7"], "exploited": {"kev": [], "at": "t", "kind": "flaw", "fix": "none"}}
    other = {"title": "Other", "url": "b", "cves": ["CVE-2026-8"], "exploited": {"kev": [], "at": "t", "kind": "flaw", "fix": "none"}}
    worm = {"title": "Worm", "url": "c", "cves": ["CVE-2026-7"], "exploited": {"kev": [], "at": "t", "kind": "compromise"}}
    build.mark_fixed([flaw, other, worm], ["CVE-2026-7"], "mitigation")
    assert flaw["exploited"]["fix"] == "mitigation" and other["exploited"]["fix"] == "none" and "fix" not in worm["exploited"]
    build.mark_fixed([flaw], ["CVE-2026-7"], "patch")
    assert flaw["exploited"]["fix"] == "patch"
    build.tag_kev([other], {"CVE-2026-8": build.kev_entry({})})
    assert "fix" not in other["exploited"]             # listed: no longer "no patch yet", but no claim of which remedy
    build.tag_kev([flaw], {"CVE-2026-7": build.kev_entry({})})
    assert flaw["exploited"]["fix"] == "patch"         # never lowered
    build.carry_flag([flaw], "Zero-day", {"kev": [], "at": "t1", "kind": "flaw", "fix": "none"})
    assert flaw["exploited"]["fix"] == "patch"         # a repeat's older news never un-patches it
    zero = {"title": "Zero-day", "url": "d", "cves": [], "exploited": {"kev": [], "at": "t", "kind": "flaw", "fix": "none"}}
    build.carry_flag([zero], "Zero-day", {"kev": ["CVE-2026-6"], "at": "t1", "kind": "flaw"}, ["CVE-2026-6"])
    build.tag_kev([zero], {"CVE-2026-6": build.kev_entry({})})
    assert "fix" not in zero["exploited"]              # a listing a repeat carried in clears "no patch yet" too


def test_an_exploited_flaws_summary_also_reads_its_remedy_from_the_whole_article(monkeypatch):
    article = "Attackers exploit the flaw. N-able released 2026.4 HF2, which includes the necessary patches."
    calls = []
    def fake(system, user, schema, whole=False):
        calls.append((schema is build.TLDR_FIX_SCHEMA, whole))
        bullets = ["Attackers exploit the flaw in N-central.", "Update to 2026.4 HF2."]
        return {"bullets": bullets, "fix": "patch", "fix_evidence": "released 2026.4 HF2, which includes the necessary patches"} if whole else bullets
    monkeypatch.setattr(build, "llm", fake)
    flaw = {"title": "Zero-days", "url": "a", "cves": ["CVE-2026-3"], "exploited": {"kev": [], "at": "t", "kind": "flaw", "fix": "none"}}
    sibling = {"title": "Same flaw elsewhere", "url": "c", "tldr": [], "cves": ["CVE-2026-3"], "exploited": {"kev": [], "at": "t", "kind": "flaw", "fix": "none"}}
    worm = {"title": "Worm", "url": "w", "exploited": {"kev": [], "at": "t", "kind": "compromise"}}
    plain = {"title": "Release notes", "url": "b"}
    build.add_tldrs([flaw, sibling, worm, plain], {"a": article, "w": "A worm. Rotate tokens.", "b": "Release 2026.4 HF2."})
    assert sorted(calls) == [(False, False), (False, False), (True, True)]  # only the flaw's summary asks about its remedy
    assert flaw["exploited"]["fix"] == "patch" and sibling["exploited"]["fix"] == "patch"  # its excerpt said none
    assert "fix" not in worm["exploited"]


def test_a_recheck_keeps_a_new_upshot_only_when_its_article_now_says_more_is_out(monkeypatch):
    """Rootways (2026-12): written "no patch is confirmed", and the article later added "released version 4.1.5 with a fix"."""
    def fake(system, user, schema, whole=False):
        art = json.loads(user)["article"]
        if "4.1.5" in art:
            return {"bullets": ["Attackers exploit the SSRF in the module.", "Update to 4.1.5."], "fix": "patch",
                    "fix_evidence": "Rootways released version 4.1.5 with a fix"}
        return {"bullets": ["Attackers exploit the flaw in Cacti.", "No fix is out yet."], "fix": "none", "fix_evidence": "no fix is out yet"}
    monkeypatch.setattr(build, "llm", fake)
    flaw = lambda u, fix: {"url": u, "title": "T", "cves": [], "tldr": ["Old one.", "Old two."], "exploited": {"kev": [], "at": "t", "kind": "flaw", "fix": fix}}
    fixed, still, untouched = flaw("a", "mitigation"), flaw("b", "none"), flaw("c", "none")
    texts = {"a": "Exploited. Rootways released version 4.1.5 with a fix on November 17.", "b": "Exploited. No fix is out yet.",
             "c": "Rootways released version 4.1.5 with a fix"}
    assert build.add_tldrs([fixed, still, untouched], texts, recheck={"a", "b"}) == 2
    assert fixed["tldr"] == ["Attackers exploit the SSRF in the module.", "Update to 4.1.5."] and fixed["exploited"]["fix"] == "patch"
    assert "tldr_at" in fixed
    assert still["tldr"] == ["Old one.", "Old two."] and "tldr_at" not in still     # nothing new is out: the upshot stays
    assert untouched["tldr"] == ["Old one.", "Old two."]                            # not rechecked: never written again


def test_rechecked_stories_that_share_a_cve_each_get_their_new_upshot(monkeypatch):
    """The first one's patch marks the second patched too, which mustn't keep the second's own news from replacing its
    upshot: once marked patched, it's never rechecked. One whose article doesn't say so yet keeps its upshot."""
    def fake(system, user, schema, whole=False):
        out = "2.0" in json.loads(user)["article"]
        return {"bullets": ["Attackers exploit the flaw.", "Update to 2.0." if out else "No fix is out yet."],
                "fix": "patch" if out else "none", "fix_evidence": "version 2.0 fixes the flaw" if out else "no fix is out yet"}
    monkeypatch.setattr(build, "llm", fake)
    a, b, c = ({"url": u, "title": "T", "cves": ["CVE-2026-9"], "tldr": ["Old one.", "Old two."],
                "exploited": {"kev": [], "at": "t", "kind": "flaw", "fix": "none"}} for u in "abc")
    build.add_tldrs([a, b, c], {"a": "Exploited; version 2.0 fixes the flaw.", "b": "Attacks go on, but version 2.0 fixes the flaw.",
                                "c": "Exploited. No fix is out yet."}, recheck={"a", "b", "c"})
    assert [i["exploited"]["fix"] for i in (a, b, c)] == ["patch"] * 3
    for i in (a, b):
        assert i["tldr"] == ["Attackers exploit the flaw.", "Update to 2.0."] and "tldr_at" in i
    assert c["tldr"] == ["Old one.", "Old two."] and "tldr_at" not in c


def test_rechecks_are_unpatched_flaws_from_the_last_month_once_a_day(monkeypatch):
    clock = datetime(2026, 12, 12, build.RECHECK_HOUR, 5, tzinfo=timezone.utc)
    monkeypatch.setattr(build, "now", lambda: clock)
    flaw = lambda u, days, fix=None, tldr=("x",), kind="flaw": {"url": u, "published": (clock - timedelta(days=days)).isoformat(), "tldr": list(tldr),
                                                       "exploited": {"kind": kind, **({"fix": fix} if fix else {})}}
    items = [flaw("new", 1), flaw("none", 15, "none"), flaw("old", 31), flaw("patched", 2, "patch"), flaw("no-upshot", 2, tldr=()),
             flaw("worm", 2, kind="compromise"), {"url": "plain", "published": clock.isoformat(), "tldr": ["x"]}]
    assert build.rechecks(items) == ["new", "none"]
    clock = clock + timedelta(hours=1)
    assert build.rechecks(items) == []  # one build a day


def test_wrap_ends_on_an_overlong_word():
    font = build.og_font(52, 700)
    lines = build.wrap("@scope/" + "x" * 60 + " compromised in npm attack", font, 1056, 1)  # used to loop forever
    assert len(lines) == 1 and lines[0].endswith("…") and font.getlength(lines[0]) <= 1056


def test_a_tldr_never_says_no_patch_for_a_flaw_cisa_lists(monkeypatch):
    text = "There is no patch yet for CVE-2026-7 and attackers are using it."
    monkeypatch.setattr(build, "llm", lambda *a, **k: {"bullets": ["Attackers use CVE-2026-7.", "No patch yet for CVE-2026-7."],
                                                      "fix": "none", "fix_evidence": "no patch yet"})
    listed = {"url": "a", "title": "T", "cves": ["CVE-2026-7"], "exploited": {"kev": ["CVE-2026-7"], "at": "t", "kind": "flaw"}}
    unlisted = {"url": "b", "title": "T", "cves": [], "exploited": {"kev": [], "at": "t", "kind": "flaw", "quote": "q"}}
    build.add_tldrs([listed, unlisted], {"a": text, "b": text})
    assert "fix" not in listed["exploited"]          # CISA's listing rules out "none"
    assert unlisted["exploited"]["fix"] == "none"    # the article's word stands when CISA hasn't listed it


def test_a_repeat_of_a_repeat_hands_its_flag_to_the_copy_on_the_site():
    on_site = {"title": "Big flaw exploited", "url": "a", "publisher": "P", "date": "2026-11-12", "cves": []}
    data = {"items": [on_site], "weekly": None}
    flag = {"kev": [], "at": "t", "kind": "flaw", "quote": "q"}
    item = lambda n, title, f=None: ({"url": f"u{n}", "title": title, "publisher": "The Record", "date": "2026-11-12",
                                      "published": "p", "cves": [], "exploited": f}, {"category": "security", "relevance": 9, "summary": "s"})
    chunk = [item(0, "Big flaw exploited, again"), item(1, "Same flaw, flagged", flag)]
    kept, repeated = [], []
    build.add_chunk(data, chunk, {"u0": "Big flaw exploited", "u1": "0"}, ["Big flaw exploited"], kept, repeated)
    assert len(repeated) == 2 and data["items"] == [on_site]
    assert on_site["exploited"]["quote"] == "q"      # item 1 pointed at item 0, itself a repeat: the flag still lands


def test_a_repeat_still_finds_a_story_the_original_source_took_over_in_the_same_batch():
    on_site = {"title": "Outlet: Foo flaw", "url": "a", "publisher": "Ars Technica", "date": "2026-11-12", "cves": []}
    data = {"items": [on_site], "weekly": None}
    flag = {"kev": [], "at": "t", "kind": "flaw", "quote": "q"}
    item = lambda n, title, pub, f=None, cves=(): ({"url": f"u{n}", "title": title, "publisher": pub, "date": "2026-11-12",
                                                   "published": "p", "cves": list(cves), "exploited": f},
                                                  {"category": "security", "relevance": 9, "summary": "s"})
    chunk = [item(0, "Outlet: Foo flaw", "Ars Technica"), item(1, "Vendor advisory: Foo flaw", "Vendor"),
             item(2, "Foo flaw exploited", "Blog", flag, ["CVE-2026-1234"])]
    build.add_chunk(data, chunk, {"u0": "Outlet: Foo flaw", "u1": "0", "u2": "0"}, ["Outlet: Foo flaw"], [], [])
    assert on_site["title"] == "Vendor advisory: Foo flaw"   # the original source swapped in
    assert on_site["exploited"]["quote"] == "q" and on_site["cves"] == ["CVE-2026-1234"]  # and item 2's signal still lands


def test_a_later_batch_sees_and_finds_a_story_by_the_headline_its_original_source_gave_it():
    """Over 20 passing stories go to the repeat check in batches; the next batch is shown the headline the original source
    gave a story, not the outlet's, so a repeat there still hands it its flag and CVEs."""
    on_site = {"title": "Outlet: Foo flaw", "url": "a", "publisher": "Ars Technica", "date": "2026-11-12", "cves": []}
    data = {"items": [on_site], "weekly": None}
    flag = {"kev": [], "at": "t", "kind": "flaw", "quote": "q"}
    item = lambda n, title, pub, f=None, cves=(): ({"url": f"u{n}", "title": title, "publisher": pub, "date": "2026-11-12",
                                                   "published": "p", "cves": list(cves), "exploited": f},
                                                  {"category": "security", "relevance": 9, "summary": "s"})
    recent = ["Outlet: Foo flaw"]
    build.add_chunk(data, [item(0, "Vendor advisory: Foo flaw", "Vendor")], {"u0": "Outlet: Foo flaw"}, recent, [], [])
    assert on_site["title"] == "Vendor advisory: Foo flaw" and recent == ["Vendor advisory: Foo flaw"]
    build.add_chunk(data, [item(1, "Foo flaw exploited", "Blog", flag, ["CVE-2026-1234"])], {"u1": recent[0]}, recent, [], [])
    assert on_site["exploited"]["quote"] == "q" and on_site["cves"] == ["CVE-2026-1234"]


def test_rss_drops_control_characters_xml_forbids():
    item = {"title": "Bad\x08 title\x1b", "url": "https://e.com/a", "summary": "s\x00", "category": "security",
            "date": "2026-11-12", "published": "2026-11-12T10:00:00+00:00", "publisher": "P"}
    ET.fromstring(build.rss([item]))  # parses


def test_an_entry_dated_ahead_counts_as_now():
    ahead = time.gmtime(time.time() + 90 * 86400)
    [c] = build.candidates("P", [{"link": "https://e.com/w", "title": "Webinar", "published_parsed": ahead}], {},
                           datetime.now(timezone.utc) - timedelta(days=3))
    assert datetime.fromisoformat(c["published"]) <= datetime.now(timezone.utc)


def test_a_title_keeps_its_angle_brackets_unless_it_is_html():
    import feedparser
    titles = ["Why Vec<T> beats LinkedList<T> in Rust", "Latency: p99 < 5 ms and throughput > 1M rps", "A <em>big</em> day"]
    want = [titles[0], titles[1], "A big day"]
    item = lambda n, title: f"<item><title>{title}</title><link>https://x.test/{n}</link><pubDate>Tue, 17 Nov 2026 12:00:00 GMT</pubDate></item>"
    entry = lambda n, title, kind: (f"<entry><title type='{kind}'>{title}</title><link href='https://x.test/{n}'/>"
                                    f"<updated>2026-11-17T12:00:00Z</updated></entry>")
    feeds = {  # both ways RSS carries a < in a title, and Atom, which says which a title is
        "escaped": "<rss version='2.0'><channel>" + "".join(item(n, build.html.escape(t)) for n, t in enumerate(titles)) + "</channel></rss>",
        "cdata": "<rss version='2.0'><channel>" + "".join(item(n, f"<![CDATA[{t}]]>") for n, t in enumerate(titles)) + "</channel></rss>",
        "atom": "<feed xmlns='http://www.w3.org/2005/Atom'>" + "".join(
            entry(n, build.html.escape(t), "html" if "<em>" in t else "text") for n, t in enumerate(titles)) + "</feed>",
    }
    for kind, xml in feeds.items():
        got = build.candidates("P", feedparser.parse(xml).entries, {}, datetime(2026, 11, 1, tzinfo=timezone.utc))
        assert [c["title"] for c in sorted(got, key=lambda c: c["url"])] == want, kind


def test_bad_output_from_extract_is_a_reader_error_not_a_crash(monkeypatch):
    monkeypatch.setattr(build.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout="not json", stderr=""))
    assert "bad output" in build.add_reading_times([{"url": "u", "title": "t", "publisher": "p"}])
    monkeypatch.setattr(build.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout="{}", stderr=""))
    assert "bad output" in build.add_reading_times([{"url": "u", "title": "t", "publisher": "p"}])


def test_a_flaw_flagged_after_publication_reads_its_remedy_from_its_upshot_once(monkeypatch):
    calls = []
    def fake(system, user, schema, whole=False):
        calls.append(json.loads(user)["title"])
        return {"fix": "patch", "fix_evidence": "Update OpenSSH to version 10.6p2"} if "SSHole" in user else {"fix": "none", "fix_evidence": "no patch is available yet"}
    monkeypatch.setattr(build, "llm", fake)
    late = {"title": "SSHole", "url": "a", "tldr": ["Hackers exploit it.", "Update OpenSSH to version 10.6p2 as soon as possible."],
            "exploited": {"kev": ["CVE-2026-1"], "at": "t", "kind": "flaw"}}
    listed_unpatched = {"title": "Other", "url": "b", "tldr": ["Attackers exploit it; no patch is available yet."],
                        "exploited": {"kev": ["CVE-2026-2"], "at": "t", "kind": "flaw"}}
    known = {"title": "Known", "url": "c", "tldr": ["x"], "exploited": {"kev": [], "at": "t", "kind": "flaw", "fix": "patch"}}
    worm = {"title": "Worm", "url": "d", "tldr": ["x"], "exploited": {"kev": [], "at": "t", "kind": "compromise"}}
    bare = {"title": "No upshot", "url": "e", "exploited": {"kev": ["CVE-2026-3"], "at": "t", "kind": "flaw"}}
    assert build.add_late_fixes([late, listed_unpatched, known, worm, bare]) == 2  # only flaws with no remedy and an upshot
    assert late["exploited"]["fix"] == "patch"
    assert "fix" not in listed_unpatched["exploited"]  # CISA's listing contradicts "no patch yet"
    assert build.add_late_fixes([late, listed_unpatched]) == 0 and sorted(calls) == ["Other", "SSHole"]  # read once
    same_cve = {"title": "Analysis", "url": "f", "cves": ["CVE-2026-9"], "tldr": ["Deep dive; nothing on fixes."],
                "exploited": {"kev": ["CVE-2026-9"], "at": "t", "kind": "flaw"}}
    told = {"title": "SSHole again", "url": "g", "cves": ["CVE-2026-9"], "tldr": ["Update OpenSSH to version 10.6p2 now."],
            "exploited": {"kev": ["CVE-2026-9"], "at": "t", "kind": "flaw"}}
    build.add_late_fixes([same_cve, told])
    assert same_cve["exploited"]["fix"] == "patch"  # learned from the other story naming its CVE


def test_a_repeat_hands_over_its_cves_even_unflagged():
    on_site = {"title": "Big Flaw", "url": "a", "cves": ["CVE-2026-1"]}
    build.carry_flag([on_site], "big flaw", None, ["CVE-2026-2"])
    assert on_site["cves"] == ["CVE-2026-1", "CVE-2026-2"] and "exploited" not in on_site  # CISA may list the other one later


def test_a_retracted_story_is_never_flagged(monkeypatch, tmp_path):
    f = tmp_path / "not-exploited.txt"
    f.write_text("# wrong flags\nhttps://x.test/trend  # a trend piece\n")
    monkeypatch.setattr(build, "NOT_EXPLOITED", f)
    claim = {"category": "security", "exploited": True, "kind": "flaw", "evidence": "abuse exposed secrets in the wild", "fix": "unknown", "fix_evidence": ""}
    item = {"url": "https://x.test/trend", "title": "Threat actors abuse exposed secrets in the wild", "excerpt": "", "cves": []}
    assert build.exploited(item, claim, {}) is None and build.exploited({**item, "url": "https://x.test/other"}, claim, {})


def test_rss_titles_carry_the_label():
    base = {"url": "u", "summary": "s", "category": "security", "date": "2026-11-12", "title": "T"}
    out = build.rss([{**base, "url": "a", "exploited": {"kind": "flaw", "fix": "patch"}}, {**base, "url": "b", "exploited": {"kind": "flaw", "fix": "none"}},
                     {**base, "url": "c", "exploited": {"kind": "compromise"}}, {**base, "url": "d"}])
    titles = [i.findtext("title") for i in ET.fromstring(out).iter("item")]
    assert titles == ["Exploited: T", "Exploited, no patch yet: T", "Compromised: T", "T"]


def test_section_feeds_hold_only_their_own_stories():
    base = {"summary": "s", "category": "security", "date": "2026-11-12"}
    items = [{**base, "url": "https://x.test/e", "title": "E"}, {**base, "url": "https://x.test/x", "title": "X", "exploited": {"kind": "flaw", "fix": "patch"}},
             {**base, "url": "https://x.test/o", "title": "O"}]
    feeds = build.feeds_for(items, {"items": [{"url": "https://x.test/e", "why": "Patch it."}]})
    links = {name: [i.findtext("link") for i in ET.fromstring(xml).iter("item")] for name, xml in feeds.items()}
    assert links["rss.xml"] == ["https://x.test/e", "https://x.test/x", "https://x.test/o"]
    assert links["essentials.xml"] == ["https://x.test/e"]
    assert links["exploited.xml"] == ["https://x.test/x"]
    assert ET.fromstring(feeds["exploited.xml"]).findtext("channel/link") == f"{build.SITE_URL}/?topic=exploited"
    assert "What to do:" in ET.fromstring(feeds["essentials.xml"]).find("channel/item/description").text
    for xml in feeds.values():  # each carries the site's icon, titled and linked as its channel
        channel = ET.fromstring(xml).find("channel")
        assert channel.findtext("image/url") == f"{build.SITE_URL}/apple-touch-icon.png"
        assert [channel.findtext("image/title"), channel.findtext("image/link")] == [channel.findtext("title"), channel.findtext("link")]


def test_essentials_take_at_most_three_per_topic_in_the_models_order(monkeypatch):
    week = [{"url": f"https://x.test/{n}", "title": f"T{n}", "publisher": "P", "summary": "S", "date": "2026-11-17",
             "category": "security" if n < 5 else "ai"} for n in range(7)]
    monkeypatch.setattr(build, "llm", lambda system, user, schema: [{"id": n, "why": "w"} for n in (0, 1, 1, 2, 3, 4, 5, 6, 99)])
    got = [p["url"].rsplit("/", 1)[1] for p in build.pick_weekly(week, date(2026, 11, 17))["items"]]
    assert got == ["0", "1", "2", "5", "6"]  # a repeat and an unknown id skipped, the 4th and 5th security picks passed over


def test_what_to_do_never_says_patch_for_a_flaw_without_one(monkeypatch):
    flaw = lambda fix: {"url": f"https://x.test/{fix}", "title": "T", "publisher": "P", "summary": "S", "date": "2026-11-17",
                        "category": "security", "exploited": {"kind": "flaw", "fix": fix}}
    week = [flaw("mitigation"), flaw("none"), flaw("patch")]
    sent = {}
    monkeypatch.setattr(build, "llm", lambda system, user, schema: sent.update(p=json.loads(user)) or
                        [{"id": n, "why": "Patch N-central now; exploitation began within hours."} for n in range(3)])
    got = [p["why"] for p in build.pick_weekly(week, date(2026, 11, 17))["items"]]
    assert [p.get("remedy") for p in sent["p"]] == ["mitigation only", "no patch yet", "patch"]
    assert got == [build.NO_PATCH_WHY["mitigation"], build.NO_PATCH_WHY["none"], "Patch N-central now; exploitation began within hours."]
    assert build.checked_why("Apply the vendor's mitigation until a patch ships.", "mitigation").startswith("Apply")
    assert build.checked_why("Apply the hotfix today.", "none") == build.NO_PATCH_WHY["none"]


def test_rss_items_carry_the_upshot_and_what_to_do():
    item = {"date": "2026-11-05", "title": "T", "url": "https://x.test/a", "summary": "S & s", "category": "ai", "tldr": ["One <b>", "Two"]}
    xml = build.rss([item, {**item, "url": "https://x.test/b", "tldr": []}], {"items": [{"url": "https://x.test/a", "why": "Do it."}]})
    a, b = (e.find("description").text for e in ET.fromstring(xml).iter("item"))
    assert a == "<p>S &amp; s</p><ul><li>One &lt;b&gt;</li><li>Two</li></ul><p><b>What to do:</b> Do it.</p>"
    assert b == "<p>S &amp; s</p>"


def test_written_text_gets_curly_apostrophes_and_leaves_quotes_alone():
    assert build.typeset("Don't patch the server's core") == "Don’t patch the server’s core"
    assert build.typeset("'quoted' 90's") == "'quoted' 90’s"  # between letters or digits only


def test_written_text_gets_month_first_dates_and_american_spellings():
    t = build.typeset
    assert t("On 5 December, and 16 November 2026") == "On December 5, and November 16, 2026"
    assert t("Friday 5 December. 5 December, it ships; By 6 May") == "Friday December 5. December 5, it ships; By May 6"
    # a number after a name is the name's: product versions stay as written
    keep = "Microsoft pulls the Windows 11 May 2026 update; Google ships the Android 16 December patch"
    assert t(keep) == keep
    assert t("Initialisation, annualised, practising, behaviour") == "Initialization, annualized, practicing, behavior"
    assert t("Modelled signalling at 178 organisations") == "Modeled signaling at 178 organizations"
    # left alone: British names, the plural of "analysis", and -ise words that are American too
    keep = "the National Cyber Security Centre, the Ministry of Defence, Labour, analyses, advised, raised, enterprise"
    assert t(keep) == keep

