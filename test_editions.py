import io
import json
import xml.etree.ElementTree as ET
from datetime import datetime
from zoneinfo import ZoneInfo

from PIL import Image

import editions

ET_TZ = ZoneInfo("America/New_York")


def story(n, day, cat="security", pub="P", **kw):
    return {"url": f"https://x.test/{n}", "title": f"Story {n}", "publisher": pub, "date": day, "published": f"{day}T10:00:00+00:00",
            "category": cat, "summary": f"Summary {n} with 3.2.1.", "tldr": [f"Upshot {n}."], **kw}


WEEK = [story(0, "2026-11-30"), story(1, "2026-12-02", "ai"), story(2, "2026-12-06", "regulation"), story(9, "2026-12-07")]


def test_a_week_is_due_from_monday_morning_and_missing_ones_are_caught_up():
    early, late = datetime(2026, 12, 7, 4, 59, tzinfo=ET_TZ), datetime(2026, 12, 7, 5, 0, tzinfo=ET_TZ)
    assert editions.due(early, set()) == ["2026-11-16", "2026-11-23"]        # Sunday's late stories may still be landing
    assert editions.due(late, set()) == ["2026-11-23", "2026-11-30"]
    assert editions.due(late, {"2026-11-30"}) == ["2026-11-23"]
    assert editions.due(datetime(2026, 12, 9, 1, tzinfo=ET_TZ), {"2026-11-23", "2026-11-30"}) == []  # midweek, nothing new


def fake_llm(out):
    sent = {}
    def llm(system, user, schema, whole=False):
        sent.update(json.loads(user))
        return out
    return llm, sent


def test_an_edition_keeps_only_checked_text_in_the_page_order():
    out = {"headline": " Big  week ",
           "upshot": [{"text": "Story 0 shipped 3.2.1.", "cites": [0, 0, 7]}, {"text": "Made up 9.9.9.", "cites": [1]},
                      {"text": "Story 1 matters.", "cites": [1]}, {"text": "No source.", "cites": []}],
           "sections": [{"key": "regulation", "paragraphs": [{"lead": "Rule passes.", "text": "Story 2 passed.", "cites": [2]}]},
                        {"key": "security", "paragraphs": [{"lead": "Flaw fixed", "text": "Fixed in 3.2.1. Also 4.0 out.", "cites": [0]}]}]}
    llm, sent = fake_llm(out)
    ed = editions.write("2026-11-30", WEEK, {}, {"https://x.test/1"}, {}, llm, "https://site.test")
    assert [s["id"] for s in sent["stories"]] == [0, 1, 2] and sent["stories"][1]["essential"]  # the week only: not December 7
    assert ed["headline"] == "Big week" and ed["url"] == "https://site.test/week/2026-11-30" and ed["end"] == "2026-12-06"
    assert [p["text"] for p in ed["upshot"]] == ["Story 0 shipped 3.2.1.", "Story 1 matters."]  # an unknown figure, no cite: gone
    assert ed["upshot"][0]["cites"] == ["https://x.test/0"]                                    # once, and only real stories
    assert [s["key"] for s in ed["sections"]] == ["security", "regulation"]                    # the page's order
    assert ed["sections"][0]["paragraphs"][0] == {"lead": "Flaw fixed", "text": "Fixed in 3.2.1.", "cites": ["https://x.test/0"]}
    assert ed["sections"][1]["paragraphs"][0]["lead"] == "Rule passes"                          # no closing punctuation
    assert ed["refs"]["https://x.test/2"] == ["P", "Story 2"]


def test_too_little_left_means_no_edition_this_build():
    llm, _ = fake_llm({"headline": "H", "upshot": [{"text": "Only one.", "cites": [0]}], "sections": []})
    assert editions.write("2026-11-30", WEEK, {}, set(), {}, llm, "s") is None
    assert editions.write("2026-11-16", WEEK, {}, set(), {}, llm, "s") is None  # a week with no stories


def jpeg(w, h):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), "teal").save(buf, "JPEG")
    return buf.getvalue()


def page(src):
    return f'<html><head><meta property="og:image" content="{src}"></head></html>'.encode()


def test_the_lead_image_is_the_best_fitting_share_image():
    week = [story(0, "2026-11-30", pub="Card"), story(1, "2026-11-30", pub="Card"), story(2, "2026-12-01", pub="Small"),
            story(3, "2026-12-01", pub="A"), story(4, "2026-12-02", pub="B")]
    pages = {"https://x.test/0": page("https://cdn.test/card.jpg"), "https://x.test/1": page("https://cdn.test/card.jpg"),
             "https://x.test/2": page("https://cdn.test/small.jpg"), "https://x.test/3": page("/topical.jpg"),
             "https://x.test/4": page("https://cdn.test/specific.jpg")}
    files = {"https://cdn.test/card.jpg": jpeg(1200, 630), "https://cdn.test/small.jpg": jpeg(400, 210),
             "https://x.test/topical.jpg": jpeg(1200, 630), "https://cdn.test/specific.jpg": jpeg(1200, 630)}
    get = lambda url, limit: pages.get(url) or files[url]
    verdicts = {"Story 3": "topical", "Story 4": "specific"}
    judged = []
    def judge(title, data):
        judged.append(title)
        return {"verdict": verdicts.get(title, "generic")}
    ed = {"upshot": [{"text": "t", "cites": [s["url"] for s in week[:5]]}, {"text": "t", "cites": ["https://x.test/9"]}],
          "sections": [{"key": "ai", "paragraphs": [{"text": "t", "cites": ["https://x.test/9"]}]}]}
    assert editions.pick_image(ed, week, get, judge) == {"src": "https://cdn.test/specific.jpg", "story": "https://x.test/4"}
    assert judged == ["Story 3", "Story 4"]  # the publisher's card and the small image never reach the judge
    verdicts["Story 4"] = "generic"
    assert editions.pick_image(ed, week, get, judge)["story"] == "https://x.test/3"  # topical, when nothing's specific
    verdicts["Story 3"] = "generic"
    assert editions.pick_image(ed, week, get, judge) is None                         # generic never leads


def test_the_lead_image_is_only_ever_the_headlines_story():
    week = [story(0, "2026-11-30", pub="A"), story(1, "2026-12-01", pub="B")]
    get = lambda url, limit: page("https://cdn.test/b.jpg") if url == "https://x.test/1" else (b"<html></html>" if url.startswith("https://x.test") else jpeg(1200, 630))
    ed = {"upshot": [{"text": "t", "cites": ["https://x.test/0"]}, {"text": "t", "cites": ["https://x.test/1"]}], "sections": []}
    assert editions.pick_image(ed, week, get, lambda *a: {"verdict": "specific"}) is None  # another story's picture never leads this headline


def test_update_writes_numbers_and_prunes(tmp_path):
    out = {"headline": "H", "upshot": [{"text": "The first matters.", "cites": [0]}, {"text": "The second too.", "cites": [1]}], "sections": []}
    llm, _ = fake_llm(out)
    old = {"week": "2026-08-03", "end": "2026-08-09", "no": 4}
    (tmp_path / "2026-08-03.json").write_text("{}")
    data = {"items": WEEK + [story(5, "2026-11-24"), story(6, "2026-11-25")], "editions": [old], "cves": {}}
    now = datetime(2026, 12, 7, 6, tzinfo=ET_TZ)
    written = editions.update(data, now, tmp_path, llm, lambda *a: {"verdict": "generic"}, lambda *a: b"", {}, "https://s.test", "2026-09-08", {})
    assert written == ["2026-11-23", "2026-11-30"]
    assert [(e["week"], e["no"]) for e in data["editions"]] == [("2026-11-30", 8), ("2026-11-23", 7)]  # numbered from FIRST; the old one pruned
    assert sorted(f.name for f in tmp_path.iterdir()) == ["2026-11-23.json", "2026-11-30.json"]
    entry = data["editions"][0]
    assert entry["stories"] == 2 and entry["minutes"] == 1 and entry["lead"] == "The first matters." and "image" not in entry
    assert editions.update(data, now, tmp_path, llm, None, None, {}, "https://s.test", "2026-09-08", {}) == []  # nothing due again


def test_a_failed_write_waits_for_the_next_build(tmp_path):
    def boom(*a, **kw):
        raise RuntimeError("down")
    data = {"items": WEEK, "editions": []}
    assert editions.update(data, datetime(2026, 12, 7, 6, tzinfo=ET_TZ), tmp_path, boom, None, None, {}, "s", "2026-09-01", {}) == []
    assert data["editions"] == []


def test_weekly_feed_carries_each_edition_whole():
    ed = {"week": "2026-11-30", "url": "https://s.test/week/2026-11-30", "headline": "A & B", "at": "2026-12-07T05:10:00-05:00",
          "image": {"src": "https://cdn.test/i.jpg", "story": "https://x.test/0"},
          "upshot": [{"text": "One <b>.", "cites": ["https://x.test/0"]}],
          "sections": [{"key": "ai", "paragraphs": [{"lead": "Model ships", "text": "Two.", "cites": ["https://x.test/0"]}]}],
          "refs": {"https://x.test/0": ["Pub", "T"]}}
    xml = editions.rss([ed], "https://s.test", lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"), lambda at: at)
    item = ET.fromstring(xml).find("channel/item")
    body = item.findtext("description")
    assert item.findtext("title") == "A & B" and item.findtext("guid") == ed["url"]
    assert "<h3>AI</h3>" in body and "<b>Model ships.</b> Two." in body and "One &lt;b&gt;." in body and 'href="https://x.test/0">Pub</a>' in body
    assert body.startswith('<p><img src="https://cdn.test/i.jpg"')


def test_a_deleted_edition_is_written_again(tmp_path):
    out = {"headline": "H", "upshot": [{"text": "The first matters.", "cites": [0]}, {"text": "The second too.", "cites": [1]}], "sections": []}
    llm, _ = fake_llm(out)
    data = {"items": WEEK, "editions": [{"week": "2026-11-30", "end": "2026-12-06", "no": 2}]}  # listed, but its file is gone
    written = editions.update(data, datetime(2026, 12, 7, 6, tzinfo=ET_TZ), tmp_path, llm, lambda *a: {"verdict": "generic"}, lambda *a: b"", {}, "s", "2026-09-01", {})
    assert "2026-11-30" in written and (tmp_path / "2026-11-30.json").exists()  # rather than every later build failing on it


def test_a_week_that_cant_be_written_is_given_up_after_a_few_builds(tmp_path):
    calls = []
    def empty(*a, **kw):
        calls.append(1)
        return {"headline": "", "upshot": [], "sections": []}
    data, state = {"items": WEEK, "editions": []}, {}
    for hour in range(6, 6 + editions.TRIES + 3):
        editions.update(data, datetime(2026, 12, 7, hour, tzinfo=ET_TZ), tmp_path, empty, None, None, {}, "s", "2026-09-01", state)
    assert len(calls) == editions.TRIES  # only the week with stories asks the model; it stops after TRIES builds
    assert state["edition_tries"] == {"2026-11-23": editions.TRIES, "2026-11-30": editions.TRIES} and "edition_tries" not in data


def test_an_outage_doesnt_use_up_a_weeks_tries(tmp_path):
    def down(*a, **kw):
        raise RuntimeError("503")
    data, state = {"items": WEEK, "editions": []}, {}
    for hour in range(6, 6 + editions.TRIES + 2):
        editions.update(data, datetime(2026, 12, 7, hour, tzinfo=ET_TZ), tmp_path, down, None, None, {}, "s", "2026-09-01", state)
    assert state["edition_tries"].get("2026-11-30", 0) == 0  # still due once the model answers again


def test_a_share_image_address_must_be_plain_https():
    assert editions.og_image(page("https://cdn.test/a.jpg"), "https://x.test/") == "https://cdn.test/a.jpg"
    assert editions.og_image(page("/rel/a.jpg"), "https://x.test/s") == "https://x.test/rel/a.jpg"
    assert editions.og_image(page("http://cdn.test/a.jpg"), "https://x.test/") is None
    assert editions.og_image(page("https://a.test/i.jpg&quot;&gt;&lt;p&gt;x"), "https://x.test/") is None  # unescaped, it would break out of an attribute


def test_numbers_follow_the_first_week_and_existing_editions_follow_a_change(tmp_path, monkeypatch):
    (tmp_path / "2026-11-30.json").write_text(json.dumps({"week": "2026-11-30", "no": 2}))
    data = {"items": [], "editions": [{"week": "2026-11-30", "end": "2026-12-06", "no": 2}]}
    editions.update(data, datetime(2026, 12, 9, 6, tzinfo=ET_TZ), tmp_path, None, None, None, {}, "s", "2026-09-01", {})
    assert data["editions"][0]["no"] == 8 and json.loads((tmp_path / "2026-11-30.json").read_text())["no"] == 8


def test_a_one_off_run_reaches_further_back(monkeypatch):
    monkeypatch.setattr(editions, "CATCH_UP", 8)
    weeks = editions.due(datetime(2026, 12, 8, 6, tzinfo=ET_TZ), {"2026-11-23", "2026-11-30"})
    assert weeks == ["2026-10-12", "2026-10-19", "2026-10-26", "2026-11-02", "2026-11-09", "2026-11-16"]


def test_a_headline_must_be_about_the_first_bullets_story():
    src = "Broadcom patched vCenter flaw CVE-2026-123890, exploited in the wild."
    assert editions.headline_holds("Broadcom patches exploited vCenter flaw", src)
    assert not editions.headline_holds("Anthropic closes $93.5 billion IPO on Nasdaq", src)  # a story the site never ran
    assert editions.headline_holds("Broadcom’s vCenter flaw exploited", src)  # possessives and curly quotes
    assert not editions.headline_holds("PHP2Shell flaws exploited before disclosure", src)  # a name as the first word
    assert editions.headline_holds("Critical vCenter flaw exploited", src)                  # a plain first word passes


def test_an_edition_whose_headline_strays_waits_for_the_next_build():
    out = {"headline": "Anthropic closes IPO on Nasdaq", "upshot": [{"text": "Story 0 shipped 3.2.1.", "cites": [0]}, {"text": "Story 1 matters.", "cites": [1]}], "sections": []}
    llm, _ = fake_llm(out)
    assert editions.write("2026-11-30", WEEK, {}, set(), {}, llm, "s") is None
    out["headline"] = "Story 0 ships 3.2.1"
    assert editions.write("2026-11-30", WEEK, {}, set(), {}, llm, "s")["headline"] == "Story 0 ships 3.2.1"


def test_edition_text_is_typeset_after_its_checks():
    week = [story(0, "2026-11-30", title="Rust 1.100 stabilises the never type", summary="Rust 1.100 stabilises it on 1 December.")]
    out = {"headline": "Rust 1.100 stabilises the never type",
           "upshot": [{"text": "Rust 1.100 stabilises it on 1 December.", "cites": [0]}, {"text": "Teams' code changes little.", "cites": [0]}],
           "sections": [{"key": "security", "paragraphs": [{"lead": "Rust's behaviour", "text": "Out on 1 December.", "cites": [0]}]}]}
    ed = editions.write("2026-11-30", week, {}, set(), {}, fake_llm(out)[0], "https://site.test")
    assert ed["headline"] == "Rust 1.100 stabilizes the never type"
    assert [p["text"] for p in ed["upshot"]] == ["Rust 1.100 stabilizes it on December 1.", "Teams' code changes little."]  # after an s: left straight
    assert ed["sections"][0]["paragraphs"][0] == {"lead": "Rust’s behavior", "text": "Out on December 1.", "cites": ["https://x.test/0"]}
