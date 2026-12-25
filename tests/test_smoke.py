"""Browser smoke test: the feed, reader, palette and swipe work under the real CSP, with no CSP violations,
console errors or page errors. Runs against `npx wrangler dev` (CI starts one); skipped without SMOKE_URL.
/api/read is stubbed because it needs the articles the build stores; tests/read.test.js covers the function."""
import base64
import hashlib
import html
import io
import json
import os
import re
import socket
import struct
import urllib.parse
import urllib.request
import wave
import zlib
from datetime import date, datetime, timedelta, timezone

import pytest

URL = os.environ.get("SMOKE_URL")
PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000b49444154789c6360000200000500017a5eab3f0000000049454e44ae426082")
pytestmark = pytest.mark.skipif(not URL, reason="set SMOKE_URL to a running `npx wrangler dev`")

PIXEL = "data:image/gif;base64,R0lGODlhAQABAAAAACw="
BODY = "".join(f"<p>Paragraph {n} of the stub article, long enough to read like the real thing.</p>" for n in range(30))


# The site's fonts (Söhne, Domaine Text, Domaine Display) are licensed and served from R2, which is empty in CI and in a
# fresh checkout. Every context gets Public Sans's bytes (kept for the build's og.png) in their place, so pages run as in
# production (no 404s in the console) and the font tests can still follow each face.
STAND_IN_FONT = open(os.path.join(os.path.dirname(__file__), "..", "fonts", "PublicSansVariable.woff2"), "rb").read()


def serve_stand_in_font(route):
    route.fulfill(body=STAND_IN_FONT, content_type="font/woff2", headers={"Access-Control-Allow-Origin": "null"})


# data.json names Listen's audio bucket once a build has run with AUDIO_URL, so every page asks for its index. The live
# bucket isn't the tests' to reach (its CORS doesn't list the dev server), so every context gets an empty one: no story
# has audio. serve_audio, routed later, wins over it.
def no_audio(route):
    route.fulfill(json={}, headers={"Access-Control-Allow-Origin": "*"})


def launch(browser_type, args=()):
    b = browser_type.launch(executable_path=os.environ.get("PW_CHROMIUM") or None, args=list(args))
    new_context = b.new_context
    def with_fonts(**kwargs):  # every context the tests open, however they open it
        # Without the service worker (site/sw.js) unless a test asks for it, so a worker taking over mid-test doesn't
        # change what each request meets.
        kwargs.setdefault("service_workers", "block")
        ctx = new_context(**kwargs)
        ctx.route("**/fonts/licensed/*", serve_stand_in_font)
        ctx.route("https://audio.upshot.me/**", no_audio)
        return ctx
    b.new_context = with_fonts
    return b


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = launch(p.chromium)
        yield b
        b.close()


@pytest.fixture(autouse=True)
def close_contexts(request):
    """Closes what each test opened. The browser lasts the module, so contexts left open pile up: hundreds of Chrome
    processes per worker by the end, more memory than a hosted runner has."""
    yield
    if "browser" in request.fixturenames:
        for ctx in request.getfixturevalue("browser").contexts:
            ctx.close()


# A reader from before the first story: everything counts as unread, and no welcome (a first visit's) covers the page.
# Not in the sandboxed article frame, which has no storage.
EXISTING_READER = "try { localStorage.getItem('since') || localStorage.setItem('since', '1970-01-01T00:00:00Z'); } catch {}"


def open_site(browser, patch=None, url=None, init=None, audio=None, lead=f'<img src="{PIXEL}" alt="">', article=None, **context):
    """The site in a fresh browser, on the All list. `patch` edits data.json on its way in; `url` replaces SMOKE_URL;
    `init` is a script run before the page's own; `audio` gives stories Listen's audio (serve_audio); `lead` opens every
    stub article; `article` (read at each request) is merged into every stored article, from the first prefetch on."""
    ctx = browser.new_context(**context)
    if init:
        ctx.add_init_script(init)
    if audio is not None:
        serve_audio(ctx, audio)
    if patch or audio is not None:
        def patched(route):
            data = route.fetch().json()
            if audio is not None:
                data["audio"] = AUDIO
            if patch:
                patch(data)
            route.fulfill(json=data)
        ctx.route("**/data.json*", patched)
    # A reader from before the first story, so everything counts as unread, and the welcome is long gone. A first visit
    # has its own tests.
    ctx.add_init_script(EXISTING_READER)
    pg = ctx.new_page()
    pg.problems = []
    pg.on("pageerror", lambda e: pg.problems.append(f"page error: {e}"))
    pg.on("console", lambda m: pg.problems.append(f"console: {m.text}" + (f" ({m.location['url']})" if m.location.get("url") else "")) if m.type == "error" else None)

    def stub(route):
        url = urllib.parse.parse_qs(urllib.parse.urlsplit(route.request.url).query)["url"][0]
        route.fulfill(content_type="application/json",
                      body=json.dumps({"url": url, "content": f'{lead}{BODY}', **(article or {})}))
    ctx.route("**/api/read?*", stub)
    pg.goto(url or URL)
    enter_list(pg)
    return pg


AUDIO = "https://audio.upshot.me"


def silence(seconds):
    """A WAV of silence, in place of the AAC audio.py makes: Chromium plays no AAC, and goes by the file's content."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(1); w.setframerate(8000); w.writeframes(b"\x80" * int(8000 * seconds))
    return buf.getvalue()


def timed(blocks, full=True, n=None):
    """Timings for a page of `blocks` blocks, two seconds each, as audio.py writes them."""
    return {"v": 1, "d": blocks * 2.0, "t": [b * 2.0 for b in range(blocks)], "n": blocks if n is None else n, "full": full}


def serve_audio(ctx, stories):
    """The audio bucket: {url: timings} become its index, each story's timings, and audio as long as they say. Timings may
    carry "index": the story's entry beyond its version ({card, r}, audio.py). Every request is recorded in
    ctx.audio_requests."""
    files, entries = {}, {}
    for url, meta in stories.items():
        meta = dict(meta)
        key, entry = hashlib.sha256(url.encode()).hexdigest(), {"v": 1, **meta.pop("index", {})}
        name = f"{key}-1" + (f"-{entry['r']}" if entry.get("r") else "")
        files[f"{name}.json"] = ("application/json", json.dumps(meta).encode())
        files[f"{name}.m4a"] = ("audio/wav", silence(meta["d"]))
        entries[key] = entry
    index = json.dumps(entries).encode()
    ctx.audio_requests = []
    def answer(route):
        name = urllib.parse.urlsplit(route.request.url).path.lstrip("/")
        ctx.audio_requests.append(name)
        cors = {"Access-Control-Allow-Origin": "*"}
        if name == "_index.json":
            return route.fulfill(body=index, content_type="application/json", headers=cors)
        if name not in files:
            return route.fulfill(status=404, body=b"", headers=cors)
        content_type, body = files[name]
        ranged = re.fullmatch(r"bytes=(\d+)-(\d*)", route.request.headers.get("range", ""))
        if not ranged:
            return route.fulfill(body=body, content_type=content_type, headers=cors | {"Accept-Ranges": "bytes"})
        start, end = int(ranged[1]), int(ranged[2] or len(body) - 1)  # as R2 answers: without ranges, media can't seek
        route.fulfill(status=206, body=body[start:end + 1], content_type=content_type,
                      headers=cors | {"Accept-Ranges": "bytes", "Content-Range": f"bytes {start}-{end}/{len(body)}"})
    ctx.route(f"{AUDIO}/**", answer)


def enter_list(pg):
    """Phones open on the topics; this steps into the All list, as a tap on it would. Elsewhere the list is already there."""
    pg.wait_for_selector("a.card", state="attached")
    if pg.evaluate("document.body.classList.contains('home') && matchMedia('(max-width: 640px)').matches"):
        pg.evaluate("document.querySelector(\"#filters [data-f='all']\").click()")
        # The page slides in and the header crossfades; a check mid-fade (axe's contrast, say) sees half-transparent text.
        assert until(pg, "!document.getAnimations().some(a => a instanceof CSSTransition)"), "the slide settles"
    pg.wait_for_selector("a.card")


def to_topics(pg):
    """A phone's topics, by the list's chevron, settled."""
    if not pg.evaluate("document.body.classList.contains('home')"):
        pg.click("#list-back")
    assert until(pg, "document.body.classList.contains('home') && !document.getAnimations().some(a => a instanceof CSSTransition)")


def open_menu(pg):
    """Settings, from the header's button (or as it is, if it's open). A phone's button is the topics', so from a list the
    chevron goes there first."""
    until(pg, "!document.getElementById('settings').classList.contains('closing')")  # one on its way out finishes first
    if pg.evaluate("document.getElementById('settings').open"):
        return
    if pg.evaluate("matchMedia('(max-width: 640px)').matches"):
        to_topics(pg)
    pg.click("#menu-btn")
    assert until(pg, "document.getElementById('settings').open")


def first_card(pg):
    card = pg.locator("a.card").first
    return card, card.locator(".card-title").text_content()


def reading(pg):
    return pg.evaluate("document.body.classList.contains('reading')")


def wait_until_closed(pg, timeout=5000):
    # Not page.wait_for_function: it evaluates a string, which the CSP (rightly) blocks.
    for _ in range(timeout // 100):
        # Closed, and done sliding out. The article frame runs in its own process, which gets clicks by hit-test data
        # that lags on a slow runner: a click while the panel still moves can go to the old frame, never reaching the page.
        if not reading(pg) and not pg.evaluate("document.getElementById('reader').getAnimations().length"):
            return
        pg.wait_for_timeout(100)
    state = pg.evaluate("({ messages: window.__tw || null, drag: getComputedStyle(document.documentElement).getPropertyValue('--drag'),"
                        " frames: document.querySelectorAll('#reader-body iframe:not(.loading)').length, hash: location.hash.slice(0, 40) })")
    raise AssertionError(f"the reader didn't close: {state}")


def test_csp_header_is_served(browser):
    pg = open_site(browser)
    csp = pg.request.get(URL).headers.get("content-security-policy", "")
    assert re.search(r"script-src ('nonce-[^']+' )?'self' 'sha256-", csp) and "object-src 'none'" in csp  # pages carry a nonce from the Worker
    assert pg.problems == []


def test_og_image_carries_a_version():
    """index.html names plain /og.png; the Worker adds og.png's version, so link previews refresh with the image."""
    page = urllib.request.urlopen(URL + "/").read().decode()
    assert re.search(r'<meta property="og:image" content="https://upshot\.me/og\.png\?v=\w+">', page)


def test_feed_renders(browser):
    pg = open_site(browser, patch=lambda d: d["items"][1].update(publisher="Hacker News 300+"))  # near the top: the list draws its first stories first
    assert pg.locator("a.card").count() > 0
    assert pg.locator(".filter-btn").count() >= 2  # All + each category with stories
    assert "0" not in pg.locator("#filters .f-count").all_inner_texts()  # no empty topics
    assert re.fullmatch(r"Updated (just now|\d+[mhd] ago)", pg.inner_text(".side-foot #updated"))
    assert pg.locator("#end").is_hidden()  # not until the list runs out
    # Day headings and stories, no counts: the list starts at the top with its first day, and each story says how old it is.
    assert pg.locator("#items > :not(a.card, .day-head)").count() == 0
    heads = pg.locator("#items > .day-head").all_inner_texts()
    assert heads and len(heads) == len(set(heads)), "one heading a day, in order"
    # Heading levels never skip one (Lighthouse's heading-order audit): days sit beside the sidebar's Topics, under the logo's h1.
    levels = pg.evaluate("[...document.querySelectorAll('h1, h2, h3, h4, h5, h6')].map(h => +h.tagName[1])")
    assert levels[0] == 1 and all(b - a <= 1 for a, b in zip(levels, levels[1:])), levels
    assert pg.evaluate("document.querySelector('#items > *').matches('.day-head') && document.querySelector('#items > *').getBoundingClientRect().top - document.getElementById('items').getBoundingClientRect().top < 12")
    assert all(re.fullmatch(r"\d+[mhd]|[A-Z][a-z]{2} \d{1,2}(, \d{4})?", t) for t in pg.locator("a.card .card-age").all_text_contents())
    assert pg.locator(".card-arrow").count() == 0 and pg.locator(".card-time").count() == 0
    # After Feedbin: the publisher's icon, then title, source, the one-line summary and how old it is. The topic is the sidebar's job.
    first = pg.locator("a.card").first
    assert pg.evaluate("[...document.querySelector('a.card .card-body').children].map(e => e.className)") == ["card-title", "card-meta", "card-sum", "card-foot"]
    assert first.locator("> .src-icon").count() == 1 and pg.locator("a.card .dot").count() == 0
    assert first.locator(".card-src").inner_text() == pg.evaluate("source(items[0])")
    hn = pg.evaluate("items.find(i => i.publisher.startsWith('Hacker News '))?.url")  # who wrote it, not where it was found
    assert hn and pg.locator(f'a.card[href="{hn}"] .card-src').text_content() == urllib.parse.urlsplit(hn).hostname.removeprefix("www.")
    assert first.locator(".card-sum").inner_text() == pg.evaluate("items[0].summary")
    assert first.evaluate("e => [getComputedStyle(e).borderTopWidth, getComputedStyle(e).boxShadow]") == ["0px", "none"]  # rows, not boxes
    assert pg.locator("#weekly, .weekly-card").count() == 0  # the essentials are an entry in the topics now
    assert pg.problems == []


def test_phone_settings_button(browser):
    """On a phone the topics' header button opens Settings over the whole screen, the sections first; RSS feeds lists the
    four feeds with Copy link; closing it leaves the topics as they were."""
    pg = open_site(browser, viewport={"width": 320, "height": 700}, has_touch=True, is_mobile=True)
    assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
    to_topics(pg)  # the button is the topics'
    pg.tap("#menu-btn")
    assert until(pg, "document.getElementById('settings').open && !document.getElementById('settings').getAnimations().length")  # opened, done growing
    box = pg.locator("#settings").bounding_box()
    assert box["width"] == 320 and box["height"] == 700, box
    assert pg.locator("#settings-nav .f-name").all_inner_texts() == ["Appearance", "Topics", "Filters", "Reading", "Sync", "RSS feeds", "Sources", "About"]
    pg.tap("#settings-nav [data-st-go='feeds']")
    rows = pg.locator("#settings-main [data-feed]")
    assert rows.evaluate_all("bs => bs.map(b => b.dataset.feed)") == ["/rss.xml", "/weekly.xml", "/essentials.xml", "/exploited.xml"]
    pg.tap("#settings-back")
    pg.keyboard.press("Escape")
    assert until(pg, "!document.getElementById('settings').open")
    assert pg.evaluate("document.body.classList.contains('home')"), "still on the topics"
    assert pg.problems == []


def test_rss_feeds_in_settings(browser):
    """The page advertises the four feeds to feed readers, and Settings › RSS feeds copies each one's address."""
    pg = open_site(browser, viewport={"width": 1280, "height": 800}, permissions=["clipboard-read", "clipboard-write"])
    assert pg.evaluate("[...document.querySelectorAll('link[rel=alternate]')].map(l => l.getAttribute('href'))") == ["/rss.xml", "/weekly.xml", "/essentials.xml", "/exploited.xml"]
    open_settings(pg, "feeds")
    btn = pg.locator("#settings-main [data-feed='/weekly.xml']")
    width = btn.bounding_box()["width"]
    btn.click()
    assert until(pg, "document.getElementById('status').textContent === 'Feed link copied'")
    assert btn.inner_text() == "Copied" and abs(btn.bounding_box()["width"] - width) < 1, "confirmed on the button, at its width"
    assert pg.locator("#toast").is_hidden(), "not a toast, which would sit behind Settings"
    assert until(pg, "document.querySelector(\"#settings-main [data-feed='/weekly.xml']\").textContent === 'Copy link'"), "and back"
    assert pg.evaluate("navigator.clipboard.readText()").endswith("/weekly.xml")
    assert "http" not in pg.inner_text("#settings-main"), "no addresses written out"
    pg.evaluate("() => { navigator.clipboard.writeText = () => Promise.reject(new Error('denied')); }")  # a browser that won't
    pg.click("#settings-main [data-feed='/exploited.xml']")
    field = pg.locator("#settings-main .st-url")
    assert until(pg, "document.activeElement?.classList.contains('st-url')") and field.input_value().endswith("/exploited.xml"), "the link in a field, selected"
    assert pg.problems == []


def test_animations_run_under_reduced_motion(browser):
    pg = open_site(browser, viewport={"width": 412, "height": 800}, has_touch=True, is_mobile=True, reduced_motion="reduce")
    running = "s => getComputedStyle(document.querySelector(s)).transitionDuration !== '0s' && getComputedStyle(document.querySelector(s)).transitionProperty !== 'none'"
    assert pg.evaluate(running, "#reader")
    to_topics(pg)  # the button is the topics'
    pg.tap("#menu-btn")
    pg.wait_for_function("() => document.getElementById('settings').open && document.getElementById('settings').getAnimations().length > 0")  # it opens as every sheet does
    pg.keyboard.press("Escape")
    pg.evaluate("pickTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark')")
    pg.wait_for_function("() => document.getAnimations().some(a => a.effect.pseudoElement?.includes('view-transition'))")
    assert pg.problems == []


def test_phones_open_on_the_topics(browser):
    ctx = browser.new_context(viewport={"width": 320, "height": 700}, has_touch=True, is_mobile=True)
    ctx.add_init_script(EXISTING_READER)
    pg = ctx.new_page()
    problems = []
    pg.on("pageerror", lambda e: problems.append(str(e)))
    pg.goto(URL)
    pg.wait_for_selector("#filters .filter-btn")
    # The topics are the page: the list waits off to the right, out of reach, and every entry is a full-size row.
    aside = "() => document.getElementById('col').getBoundingClientRect().left >= innerWidth && document.getElementById('col').inert"
    shown_ = "s => +getComputedStyle(document.querySelector(s)).opacity"
    assert pg.evaluate(aside) and pg.evaluate(shown_, ".logo-h") == 1 and pg.evaluate(shown_, "#list-back") == 0
    assert pg.evaluate("document.getElementById('list-back').inert")  # faded out, and out of reach
    assert pg.evaluate(shown_, "#search-btn") == 1 and not pg.evaluate("document.getElementById('search-btn').inert")  # search from the topics too
    pg.tap("#search-btn")
    assert until(pg, "document.body.classList.contains('searching') && filter === 'all'"), "it opens All with search started"
    pg.go_back()
    until(pg, "!document.body.classList.contains('searching')")
    pg.go_back()
    until(pg, "document.body.classList.contains('home')")
    assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert pg.locator(".resizer").evaluate_all("els => els.every(e => getComputedStyle(e).display === 'none')")  # desktop's column edges
    for row in pg.locator("#filters .filter-btn").all():
        row.scroll_into_view_if_needed()  # the topics scroll above the late bar when a build is late
        box = row.bounding_box()
        assert box["height"] >= 44 and box["x"] + box["width"] <= 320
        for x in range(10, 320, 20):  # nothing sits over a row, not even the list's faded toolbar: every point of it taps the row
            assert pg.evaluate("""([x, y, f]) => { const t = document.elementFromPoint(x, y);  // Security's fold sits in its row
              return (t?.closest('.filter-btn') || t?.closest('.f-parent')?.querySelector('.filter-btn'))?.dataset.f === f; }""",
                               [x, box["y"] + box["height"] / 2, row.get_attribute("data-f")]), x
    # Noted as they start, not looked for while running: on a loaded runner the slide (0.28s) can be over before a check.
    pg.evaluate("window.runs = []; addEventListener('transitionrun', e => runs.push(e.target.id + ' ' + e.propertyName))")
    pg.tap("#filters .filter-btn[data-f='security']")
    # It slides in over the topics, the way a story slides over the list, rather than jumping, and the header crossfades
    # with it: the wordmark out, the list's chevron and name in, together.
    assert until(pg, "runs.includes('col transform') && runs.includes('list-name opacity')"), pg.evaluate("runs")
    pg.wait_for_function("() => document.getElementById('col').getBoundingClientRect().left === 0")
    pg.wait_for_function("() => +getComputedStyle(document.querySelector('.logo-h')).opacity === 0 && document.querySelector('.logo-h').inert")
    assert pg.evaluate(shown_, "#search-btn") == 1 and not pg.evaluate("document.getElementById('search-btn').inert")
    # Its list, as a page: a back chevron and its name in the header, in place of the logo, and the topics out of reach.
    assert pg.evaluate("document.getElementById('filters').inert") and pg.locator("#list-back").is_visible() and pg.inner_text("#list-name") == "Security"
    assert pg.evaluate("shown.length > 0 && shown.every(i => cat(i.category) === 'security')")
    assert re.fullmatch(r"(\(\d+\) )?Security \u00b7 Upshot", pg.title())
    pg.go_back()  # the phone's back button
    pg.wait_for_function(aside)
    pg.go_forward()  # and forward again, to the same list
    pg.wait_for_selector("a.card")
    assert pg.inner_text("#list-name") == "Security"
    pg.tap("#list-back")  # the chevron goes back too
    pg.wait_for_function(aside)
    assert problems == []


def test_essentials_have_their_own_entry_and_show_once(browser):
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    picks = pg.evaluate("weekly.items.filter(p => items.some(i => i.url === p.url))")
    hrefs = pg.locator("a.card").evaluate_all("els => els.map(e => e.getAttribute('href'))")
    assert len(hrefs) == len(set(hrefs))  # nothing listed twice
    marked = pg.locator("a.card.essential").evaluate_all("els => els.map(e => e.getAttribute('href'))")
    assert set(marked) == {p["url"] for p in picks} & set(hrefs)
    assert all(t == "Essential" for t in pg.locator("a.card.essential .ess").all_text_contents())  # text_content: off-screen rows aren't rendered yet
    pg.click("#filters .filter-btn[data-f='essentials']")
    assert pg.locator("#filters .filter-btn[data-f='essentials'] .f-count").text_content() == f"{len(picks)} unread"  # nothing read yet
    cards = pg.locator("a.card")
    assert cards.count() == len(picks)
    # One week, not days, and each pick previews what to do rather than its summary.
    pg.locator("#end").wait_for()  # five fit on one page: the end says which week they're from
    assert pg.inner_text("#end-msg") == f"That\u2019s all {len(picks)} essentials from {pg.evaluate('weekRange(weekly)')}."
    for n, p in enumerate(picks):
        sel = f'a.card[href="{p["url"]}"]'
        assert pg.locator(f"{sel} .card-sum").inner_text() == f"What to do: {p['why']}"
        assert pg.locator(f"{sel} .card-sum").evaluate("e => e.scrollHeight <= e.clientHeight")  # never cut short
        assert pg.locator(f"{sel} .ess").count() == 0  # the list's name says it
    assert pg.problems == []


def stale_site(browser, hours, **context):
    built = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")  # once: every fetch sees the same build
    return open_site(browser, patch=lambda d: d.update(generated_at=built), **context)


def test_late_bar_appears_once_a_build_is_late_and_can_check_again(browser):
    pg = stale_site(browser, 1.5, viewport={"width": 1300, "height": 900})  # due, but not yet 45 minutes late
    assert pg.locator("#stale").is_hidden() and pg.locator("#updated").is_visible()
    pg = stale_site(browser, 6, viewport={"width": 1440, "height": 900})
    bar, col = pg.locator("#stale").bounding_box(), pg.locator("#col").bounding_box()
    assert pg.inner_text("#stale-msg") == "Last updated 6h ago" and pg.locator("#updated").is_hidden()  # one slot, two states
    assert bar["y"] + bar["height"] == 900 and bar["x"] == col["x"] and bar["width"] <= col["width"]  # at the list's foot
    fetches = []
    pg.on("request", lambda r: fetches.append(r.url) if "/data.json" in r.url else None)
    check = pg.locator("#stale-check")
    assert check.inner_text() == "" and check.get_attribute("aria-label") == "Check again"  # a reload icon, named for screen readers
    held = []
    pg.route("**/data.json*", lambda r: held.append(r))  # held, so the check is caught in the act
    check.click()
    pg.wait_for_function("() => document.getElementById('stale-check').classList.contains('checking')")
    assert check.is_disabled()
    for _ in range(50):
        if held:
            break
        pg.wait_for_timeout(20)
    held[0].fallback()
    pg.locator("#stale-msg", has_text="No new stories yet").wait_for()  # it looked, now, and says so
    assert "checking" not in check.get_attribute("class").split()
    assert fetches and pg.inner_text("#status") == "No new stories yet"
    pg.locator("#stale-msg", has_text="Last updated").wait_for()
    assert pg.problems == []


def test_late_bar_is_a_bottom_bar_on_a_phone(browser):
    pg = stale_site(browser, 6, viewport={"width": 320, "height": 700}, has_touch=True, is_mobile=True)
    assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
    bar, tools = pg.locator("#stale").bounding_box(), pg.locator("#list-bar").bounding_box()
    assert bar["x"] == 0 and bar["width"] == 320 and bar["y"] + bar["height"] == tools["y"]  # on top of the list's toolbar
    assert tools["width"] == 320 and tools["y"] + tools["height"] == 700
    assert pg.locator("#stale-check").bounding_box()["height"] >= 44
    assert pg.locator("#bar-updated").is_hidden()  # the late bar says it instead
    assert pg.problems == []


BOTTOM = "() => { const c = document.getElementById('col'); c.scrollTop = c.scrollHeight; scrollTo(0, document.documentElement.scrollHeight); }"


def test_a_phone_says_when_it_updated_between_the_toolbars_buttons(browser):
    for width, state in ((320, "Updated 30m ago"), (360, "Offline · updated 30m ago")):  # whole, even this narrow, and at its longest
        pg = stale_site(browser, 0.5, viewport={"width": width, "height": 700}, has_touch=True, is_mobile=True)
        if state.startswith("Offline"):
            pg.evaluate("s => { document.getElementById('bar-updated').innerHTML = s.replace('updated ', '<span>updated </span>') }", state)
        tools, top, said, read = (pg.locator(s).bounding_box() for s in ("#list-bar", "#bar-top", "#bar-updated", "#read-all"))
        assert pg.inner_text("#bar-updated") == state
        assert tools["height"] == 60 and tools["y"] + tools["height"] == 700, "one bar, no strip over it"
        assert abs(said["x"] + said["width"] / 2 - width / 2) <= 1, "centered"
        assert top["x"] + top["width"] <= said["x"] and said["x"] + said["width"] <= read["x"], "clear of both buttons"
        assert tools["y"] <= said["y"] and said["y"] + said["height"] <= 700
        assert pg.locator(".side-foot").is_hidden()  # not also at the topics' foot
    for _ in range(30):  # to the end of the list, which loads in pages
        pg.evaluate(BOTTOM)
        if pg.locator("#end").is_visible():
            break
    assert pg.problems == []


def test_a_phones_toolbar_slides_off_scrolling_down_and_comes_back(browser):
    """Down the list the toolbar leaves the screen to the stories; a scroll up, the top, the list's end, another list and
    focus each bring it back. The late bar and a toast sit on it, so they come down with it."""
    pg = stale_site(browser, 6, viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    top = lambda sel: round(pg.locator(sel).bounding_box()["y"])
    away = lambda: pg.evaluate("document.body.classList.contains('bar-away')")
    settled = "!document.getAnimations().some(a => a instanceof CSSTransition)"
    def scroll(y, gone):
        pg.evaluate("y => scrollTo(0, y)", y)
        assert until(pg, f"document.body.classList.contains('bar-away') === {str(gone).lower()} && {settled}"), (y, gone)
    assert top("#list-bar") == 784 and top("#stale") == 740 and not away()
    scroll(600, True)
    assert top("#list-bar") == 844 and top("#stale") == 800, "off the screen, the late bar at the foot"
    pg.evaluate("document.getElementById('status').textContent = 'Saved'")
    assert until(pg, "innerHeight - document.querySelector('.toast').getBoundingClientRect().bottom === 46"), "a toast comes down too"
    scroll(603, True)  # a thumb at rest moves a little: nothing changes
    scroll(500, False)
    assert top("#list-bar") == 784 and top("#stale") == 740, "a scroll up brings both back"
    scroll(900, True)
    scroll(0, False)  # the top
    scroll(900, True)
    pg.evaluate("document.getElementById('read-all').focus()")
    assert not away(), "focus brings it back: a control out of sight can't be the one in use"
    scroll(1200, True)
    to_topics(pg)
    pg.tap("#filters [data-f='essentials']")
    assert until(pg, f"filter === 'essentials' && !document.body.classList.contains('home') && {settled}")
    assert not away() and top("#list-bar") == 784, "another list starts with it"
    # The list's end: the footer's message is the last thing read, and the bar is back for Mark read.
    for _ in range(pg.evaluate("Math.ceil(shown.length / 40) + 2")):
        pg.evaluate(BOTTOM)
        if pg.locator("#end").is_visible():
            break
    pg.evaluate(BOTTOM)
    assert until(pg, f"!document.body.classList.contains('bar-away') && {settled}"), "back at the end"
    # A wider window has no such bar to lose.
    desk = open_site(browser, viewport={"width": 1300, "height": 900})
    desk.evaluate("document.getElementById('col').scrollTo(0, 900)")
    desk.wait_for_function("() => !document.getElementById('top').hidden")
    assert not desk.evaluate("document.body.classList.contains('bar-away')")
    assert pg.problems == [] and desk.problems == []


def test_each_story_says_how_long_ago_it_was_published(browser):
    ctx = browser.new_context(viewport={"width": 1300, "height": 900}, timezone_id="UTC")
    pg = ctx.new_page()
    now = datetime.now(timezone.utc)
    ago = lambda **d: (now - timedelta(**d)).isoformat(timespec="seconds")
    day = lambda n: (now.date() - timedelta(days=n)).isoformat()
    def patched(route):
        data = route.fetch().json()
        a, b, c, d, e, f, g = data["items"][:7]
        data["items"] = [
            {**a, "date": day(0), "published": ago(minutes=5)},
            {**b, "date": day(0), "published": ago(hours=5, minutes=10)},
            {**c, "date": day(3), "published": day(3) + "T23:30:00+00:00"},  # late that day: 3d as its day heading counts, though under 72 hours ago
            {**d, "date": day(2), "added": ago(minutes=30)},  # before the exact time was kept: whole days by its date
            {**e, "date": (now - timedelta(hours=2)).date().isoformat(), "added": ago(hours=2)},  # ...or when it arrived, the same day (yesterday's, just after midnight)
            {**f, "date": "2026-01-05", "published": "2026-01-05T09:00:00+00:00"},
            {**g, "date": (now - timedelta(hours=20)).date().isoformat(), "added": ago(hours=20)},  # ...on its date, even if that was yesterday
        ]
        for i in data["items"][3:5] + data["items"][6:]:
            i.pop("published", None)
        data["tz"] = "UTC"
        data["weekly"] = None
        route.fulfill(json=data)
    ctx.route("**/data.json*", patched)
    pg.goto(URL)
    enter_list(pg)
    old = "Jan 5" if now.year == 2026 else "Jan 5, 2026"
    assert pg.locator("a.card .card-age").all_text_contents() == ["5m", "2h", "5h", "20h", "2d", "3d", old]  # newest first


def test_the_tab_and_the_app_icon_show_the_unread_count(browser):
    # Headless Chromium isn't an installed app, so the badge call is recorded in its place.
    pg = open_site(browser, init="window.badges = []; navigator.setAppBadge = n => (badges.push(n), Promise.resolve());")
    n = int(re.search(r"\d+", pg.locator("#filters .filter-btn[data-f='all'] .f-count").text_content())[0])
    assert pg.title() == f"({n}) Upshot \u00b7 The week\u2019s tech news, minus the noise"
    assert pg.evaluate("badges.at(-1)") == n
    pg.locator("a.card:not(.read)").first.click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    assert pg.title().startswith(f"({n - 1}) ")  # down as you read
    assert pg.evaluate("badges.at(-1)") == n - 1
    pg.evaluate("markAllRead(items)")
    assert until(pg, "badges.at(-1) === 0"), "all read clears the badge"
    assert pg.problems == []


def one_other(data):
    """Exactly one story in Other, whatever today's news holds."""
    data["items"] = [i for i in data["items"] if i["category"] != "other"]
    data["items"][-1]["category"] = "other"


def test_end_of_feed_message(browser):
    pg = open_site(browser, patch=one_other, viewport={"width": 1300, "height": 900})
    pg.mouse.move(460, 450)  # over the list, which scrolls on its own here
    end = pg.locator("#end")
    # Scrolling loads every page, then the message appears.
    scroll_to_end(pg)
    assert re.fullmatch(r"That\u2019s all \d+ stories since [A-Z][a-z]+ \d{1,2}\.", pg.inner_text("#end-msg"))
    assert end.locator("a:visible, button:visible").count() == 0  # just the line: RSS and GitHub live in the menu (Show them, only while read stories are hidden)
    # It respects what's on screen.
    pg.evaluate("scroller().scrollTo({top:0,behavior:'instant'})")
    pg.click("#filters .filter-btn[data-f='security']")
    pg.wait_for_function("() => document.getElementById('end-msg').textContent.includes('Security') || document.getElementById('end').hidden")
    pg.mouse.move(460, 450)
    security = pg.evaluate("String(items.filter(i => cat(i.category) === 'security').length)")
    scroll_to_end(pg)
    assert pg.inner_text("#end-msg") == f"That\u2019s all {re.search(r'\d+', security).group()} stories in Security."
    # One story reads as one: "the only story in Other".
    pg.evaluate("scroller().scrollTo({top:0,behavior:'instant'})")
    pg.click("#filters .filter-btn[data-f='other']")
    pg.locator("#end").wait_for()
    assert pg.inner_text("#end-msg") == "That\u2019s the only story in Other."
    assert pg.problems == []


def test_the_phone_toolbar_never_covers_the_end_message(browser):
    pg = open_site(browser, viewport={"width": 412, "height": 520}, has_touch=True, is_mobile=True)
    for _ in range(300):  # until the feed runs out, not a fixed count: a busy machine loads pages more slowly
        pg.evaluate("window.scrollTo({top: document.documentElement.scrollHeight, behavior: 'instant'})")
        if pg.evaluate("!document.getElementById('end').hidden"):
            break
        pg.wait_for_timeout(50)
    pg.evaluate(BOTTOM)
    msg, bar = pg.locator("#end-msg").bounding_box(), pg.locator("#list-bar").bounding_box()
    assert pg.evaluate("!document.getElementById('end').hidden") and msg["y"] + msg["height"] <= bar["y"]
    assert pg.locator("#top").is_hidden()  # no floating button here: it's in the toolbar


def test_back_to_top_reacts_to_hover(browser):
    pg = open_site(browser, viewport={"width": 1300, "height": 700})
    pg.evaluate("scroller().scrollTo({top: 2000, behavior: 'instant'})")
    top = pg.locator("#top")
    top.wait_for()
    look = "e => { const c = getComputedStyle(e); return [c.backgroundColor, c.color]; }"
    before = top.evaluate(look)
    top.hover()
    pg.wait_for_timeout(250)
    assert top.evaluate(look) != before and top.evaluate("e => getComputedStyle(e).transform") == "none"


def show_essentials(pg):
    """The essentials entry, whether it sits in the sidebar or behind the phone's topic picker."""
    pg.evaluate("document.querySelector(\"#filters [data-f='essentials']\").click()")
    pg.wait_for_function("() => shown.length && shown.every(i => picks.has(i.url))")


def test_resting_on_a_card_fetches_its_article(browser):
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    pg.wait_for_function("() => shown.length > 12")
    pg.wait_for_timeout(1500)  # the idle prefetch of the top stories, done
    asked = []
    pg.on("request", lambda r: asked.append(r.url) if "/api/read?" in r.url else None)
    url = lambda n: urllib.parse.quote(pg.locator("a.card").nth(n).get_attribute("href"), safe="")
    # Passing over a card on the way elsewhere asks for nothing.
    pg.locator("a.card").nth(10).hover()
    pg.mouse.move(5, 5)
    pg.wait_for_timeout(400)
    assert not any(url(10) in u for u in asked), asked
    # Resting on one fetches its article before any click.
    pg.locator("a.card").nth(11).hover()
    pg.wait_for_timeout(400)
    assert [u for u in asked if url(11) in u], asked
    assert pg.problems == []


def held_reader(browser, **context):
    """Opens the top essentials story with /api/read held, so the test decides when (and how) the fetch resolves."""
    ctx = browser.new_context(**context)
    ctx.add_init_script(EXISTING_READER)
    # Save-Data: no prefetch, so the only request held is the reader's own (and len(held) == 1 checks the skip).
    ctx.add_init_script("Object.defineProperty(navigator, 'connection', { value: { saveData: true } })")
    pg = ctx.new_page()
    held = []
    ctx.route("**/api/read?*", lambda route: held.append(route))
    pg.goto(URL)
    enter_list(pg)
    show_essentials(pg)
    card = pg.locator("a.card").first
    title = card.locator(".card-title").text_content()
    card.click()
    return pg, held, title, pg.frame_locator("#reader-body iframe:not(.loading)")


def test_reader_shows_the_story_before_the_fetch_finishes(browser):
    pg, held, title, frame = held_reader(browser, viewport={"width": 1300, "height": 900})
    frame.locator("h1").wait_for()
    assert frame.locator("h1").inner_text() == title
    assert frame.locator(".todo b").last.inner_text().lower() == "what to do"  # last, after any upshot label
    assert frame.locator(".status").inner_text() == "Loading the full story\u2026"
    assert frame.locator("main p").first.inner_text() != ""  # the summary
    # Its body holds back past the panel's slide, so a fast article replaces the card before it's ever seen.
    assert float(frame.locator(".late").evaluate("e => getComputedStyle(e).animationDelay").removesuffix("s")) > 0
    for _ in range(50):
        if held:
            break
        pg.wait_for_timeout(20)
    assert len(held) == 1  # still in flight: nothing above waited for it
    url = urllib.parse.parse_qs(urllib.parse.urlsplit(held[0].request.url).query)["url"][0]
    held[0].fulfill(content_type="application/json", body=json.dumps({"url": url, "byline": "By Ada Lovelace", "content": f"<p>{'word ' * 700}</p>"}))
    frame.locator(".meta", has_text="3 min read").wait_for()
    frame.locator(".status").wait_for(state="detached")
    # The date line itself: an exploited story's flag is its own line above it, and whether the top essential has one depends on the day's news.
    meta = frame.locator(".meta").evaluate("e => [...e.childNodes].filter(n => !n.matches?.('.flag')).map(n => n.textContent).join('')")
    assert "by Ada Lovelace" in meta and "By By" not in meta  # Feedbin-style: date by author, then minutes
    assert "Lovelace\u00a0· 3 min read" in meta, "each dot keeps to the item before it: a wrapped line never starts with one"
    assert "\n" not in meta and pg.evaluate("readerFor && source(items.find(i => i.url === readerFor))") == pg.inner_text("#reader-source")  # the source sits in the bar: the publisher, or a Hacker News story's own site
    assert frame.locator("h1").evaluate("e => getComputedStyle(e).fontFamily").startswith('"Domaine Display"')
    assert frame.locator("h1").inner_text() == title and frame.locator(".todo").count() == 1


def test_reader_swaps_frames_without_a_blank_gap(browser):
    pg, held, _, frame = held_reader(browser, viewport={"width": 1300, "height": 900})
    frame.locator("h1").wait_for()
    for _ in range(50):
        if held:
            break
        pg.wait_for_timeout(20)
    # The old frame must outlive the new one's arrival: it leaves only once the new one has loaded, as it's revealed.
    pg.evaluate("""() => { window.__swap = [];
        new MutationObserver(ms => __swap.push(ms.flatMap(m => m.type === 'attributes' ? ['revealed']
            : [...[...m.addedNodes].map(() => 'added'), ...[...m.removedNodes].map(() => 'removed')])))
            .observe(document.getElementById('reader-body'), { childList: true, subtree: true, attributes: true, attributeFilter: ['class'] });
    }""")
    url = urllib.parse.parse_qs(urllib.parse.urlsplit(held[0].request.url).query)["url"][0]
    held[0].fulfill(content_type="application/json", body=json.dumps({"url": url, "content": BODY}))
    frame.locator("p").nth(29).wait_for()
    batches = pg.evaluate("__swap")
    assert batches[0] == ["added"] and batches[1] == ["removed", "revealed"], batches  # separate moments, then together
    assert pg.locator("#reader-body iframe").count() == 1


def test_reader_keeps_the_card_when_the_article_is_blocked(browser):
    pg, held, title, frame = held_reader(browser, viewport={"width": 412, "height": 800}, has_touch=True, is_mobile=True)
    frame.locator("h1").wait_for()
    for _ in range(50):
        if held:
            break
        pg.wait_for_timeout(20)
    url = urllib.parse.parse_qs(urllib.parse.urlsplit(held[0].request.url).query)["url"][0]
    held[0].fulfill(content_type="application/json", body=json.dumps({"url": url, "reason": "challenge"}))
    frame.locator(".status", has_text="doesn\u2019t allow a reader view").wait_for()
    assert frame.locator("h1").inner_text() == title and frame.locator(".todo").count() == 1
    assert frame.locator("a.pill").get_attribute("href") == url
    assert frame.locator(".late").count() == 0  # no second hold-back once it's the final state
    # Pinned to the top of the pane, not centered in it.
    assert frame.locator("h1").bounding_box()["y"] < 120


def test_reader_message_follows_the_reason(browser):
    pg, held, _, frame = held_reader(browser, viewport={"width": 1300, "height": 900})
    frame.locator("h1").wait_for()
    for _ in range(50):
        if held:
            break
        pg.wait_for_timeout(20)
    url = urllib.parse.parse_qs(urllib.parse.urlsplit(held[0].request.url).query)["url"][0]
    held[0].fulfill(content_type="application/json", body=json.dumps({"url": url, "reason": "not_html"}))
    frame.locator(".status", has_text="needs the original site").wait_for()


def test_reader_never_frames_the_original_page(browser):
    # Articles stored before framing was dropped still say frameable: true; the reader links out instead.
    pg, held, _, frame = held_reader(browser, viewport={"width": 1300, "height": 900})
    frame.locator("h1").wait_for()
    for _ in range(50):
        if held:
            break
        pg.wait_for_timeout(20)
    url = urllib.parse.parse_qs(urllib.parse.urlsplit(held[0].request.url).query)["url"][0]
    held[0].fulfill(content_type="application/json", body=json.dumps({"url": url, "frameable": True, "reason": "shell"}))
    frame.locator(".status", has_text="needs the original site").wait_for()
    assert frame.locator("a.pill").get_attribute("href") == url
    assert pg.locator("#reader-body iframe:not([srcdoc])").count() == 0


LINKED = "https://linked.test/post"


def test_a_link_in_an_article_opens_its_page_over_the_reader(browser):
    """A plain click on a link in the article opens the linked page, extracted in the browser, in a dialog over the reader,
    and Esc inside it closes it. A page that can't be shown leaves a card; a modified click still opens the site."""
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    ctx = pg.context
    ctx.route("**/api/read?*", lambda r: r.fulfill(json={"content": f'<p>See <a href="{LINKED}">the post</a>.</p>{BODY}'}))
    asked = []

    def linked(route):
        asked.append(urllib.parse.parse_qs(urllib.parse.urlsplit(route.request.url).query))
        route.fulfill(content_type="text/plain", headers={"X-Url": "https://linked.test/final/"}, body=(
            "<html><head><title>The linked post</title></head><body><nav>Home</nav><article><h1>The linked post</h1>"
            f'{BODY}<p>Then <a href="next">the next one</a>.</p></article><script>alert(1)</script></body></html>'))
    ctx.route("**/api/link?*", linked)
    ctx.route("https://linked.test/**", lambda r: r.fulfill(content_type="text/html", body="<p>The site itself</p>"))
    pg.evaluate("Promise.all([...fetching.values()]).then(() => articles.clear())")  # a prefetch may hold the plain stub
    pg.evaluate("window.__tw = []; addEventListener('message', e => __tw.push(e.data && e.data.tw))")  # for a failure's report
    pg.evaluate("openReader(items[0])")
    story = pg.evaluate("items[0].url")
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    frame.get_by_role("link", name="the post").click()
    page = pg.frame_locator("#link-body iframe")
    try:
        page.locator("h1", has_text="The linked post").wait_for()
    except Exception:
        # What the page held when it didn't show, so a failure says which step went missing: the click (no message from
        # the frame, the dialog shut), the fetch (nothing asked), or the extraction (a card in the dialog).
        state = pg.evaluate("""() => ({ messages: window.__tw || null, open: document.getElementById('link').open, linkFor,
            dialog: [...document.querySelectorAll('#link-body iframe')].map(f => f.title), extractor: typeof Readability,
            reader: [...document.querySelectorAll('#reader-body iframe')].map(f => f.className || 'shown'), readerFor })""")
        raise AssertionError(f"the linked page didn't show: {state}, asked {asked}, problems {pg.problems}")
    assert pg.locator("#link-title").inner_text() == "linked.test"
    # Not modal: a phone's reader frame stayed unresponsive after a modal dialog closed over it.
    assert pg.evaluate("!document.getElementById('link').matches(':modal') && !document.getElementById('reader').closest('[inert]')")
    assert asked == [{"from": [story], "url": [LINKED]}]
    assert page.locator("main p", has_text="Paragraph 29").count() == 1
    # Relative links resolve against the page after redirects, and links open the site from here.
    assert page.get_by_role("link", name="the next one").get_attribute("href") == "https://linked.test/final/next"
    page.locator("main p").first.click()  # focus inside the linked page's frame
    assert pg.evaluate("document.activeElement === document.querySelector('#link-body iframe')"), "Esc is pressed inside the frame"
    # Esc's press and release as events in the frame, not keys from the keyboard: closing removes this frame, which Chrome
    # runs in its own process, and a key sent as it goes was never answered about one run in a hundred, for a reason not
    # found (issue #335). The frame's own listeners and the page's answer to them are what's checked; that Chrome brings a
    # key to the focused frame isn't.
    pg.locator("#link-body iframe").element_handle().content_frame().evaluate(
        "for (const type of ['keydown', 'keyup']) document.body.dispatchEvent(new KeyboardEvent(type, { key: 'Escape', bubbles: true, cancelable: true }))")
    expect_hidden = lambda: pg.wait_for_function("() => !document.getElementById('link').open")
    expect_hidden()
    assert pg.evaluate("document.body.classList.contains('reading')"), "the reader stays open"

    ctx.unroute("**/api/link?*")
    ctx.route("**/api/link?*", lambda r: r.fulfill(status=502, json={"reason": "error"}))
    frame.get_by_role("link", name="the post").click()
    page.locator(".status", has_text="can\u2019t be shown here").wait_for()
    assert page.locator("a.pill").get_attribute("href") == LINKED
    pg.locator("#link").focus()
    pg.keyboard.press("Escape")  # on the page, outside the frame
    expect_hidden()
    assert pg.evaluate("document.body.classList.contains('reading')"), "Esc closes only the dialog"
    frame.get_by_role("link", name="the post").click()
    page.locator(".status").wait_for()
    pg.mouse.click(10, 450)  # the backdrop, beside the panel
    expect_hidden()

    # A modified click is left to the browser, which opens the site (headless Chromium reports no page for that tab).
    article = next(f for f in pg.frames if f.parent_frame == pg.main_frame and f.url == "about:srcdoc")
    article.evaluate("addEventListener('click', e => { window.prevented = e.defaultPrevented; e.preventDefault(); })")  # after the relay's
    for mods in (["ControlOrMeta"], ["Shift"]):
        frame.get_by_role("link", name="the post").click(modifiers=mods)
        assert article.evaluate("window.prevented") is False, mods
    pg.wait_for_timeout(300)
    assert not pg.evaluate("document.getElementById('link').open")
    assert [p for p in pg.problems if "502" not in p] == []  # the failure stubbed above


PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000" "1f15c4890000000d49444154789c6360f8cfc0f01f0005000201" "e221bc330000000049454e44ae426082")


def test_pictures_a_site_keeps_to_itself_are_never_asked_for(browser):
    """A site whose files carry Cross-Origin-Resource-Policy: same-origin can't have its pictures shown here. Its stored
    article (noEmbed) and a page it links to (X-No-Embed) leave its own pictures out, with what held only them, so nothing
    fails in the console; other sites' pictures stay. A linked page's video stills resolve against it, like its images.
    Other sites' pictures are the dev server's own icons. Not a routed host: a frame's own process can request them before
    Playwright intercepts there, and a host that isn't real then fails its lookup in the console."""
    pics = ('<figure><img src="https://own.test/a.png" alt="theirs"><figcaption>Their figure</figcaption></figure>'
            '<p><a href="https://own.test/big.png"><img src="https://own.test/b.png" alt=""></a></p>'
            f'<figure><img src="{URL}/icons/aikido.png" alt="kept"><figcaption>Kept figure</figcaption></figure>')
    pg = open_site(browser, viewport={"width": 1300, "height": 900},
                   article={"content": f'<p>See <a href="{LINKED}">the post</a>.</p>{pics}{BODY}', "noEmbed": "https://own.test"})
    ctx = pg.context
    asked = []
    ctx.route("https://own.test/**", lambda r: (asked.append(r.request.url), r.abort())[1])
    pg.evaluate("openReader(items[0])")
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    frame.locator("main p", has_text="Paragraph 29").wait_for()
    assert frame.locator("img[alt='theirs'], figcaption:text('Their figure')").count() == 0, "their figure goes, caption and all"
    assert frame.locator("a[href='https://own.test/big.png']").count() == 0, "and the link that held only a picture"
    assert frame.locator("img[alt='kept']").count() == 1 and frame.locator("figcaption", has_text="Kept figure").count() == 1

    def linked(route):
        route.fulfill(content_type="text/plain", headers={"X-Url": f"{URL}/icons/", "X-No-Embed": "https://own.test"}, body=(
            "<html><head><title>The linked post</title></head><body><article><h1>The linked post</h1>"
            '<figure><div><video muted loop preload="none" poster="aikido.png"></video><img src="aikido.png" alt="Still">'
            '</div><figcaption>Still figure</figcaption></figure>'
            f'{BODY}<figure><img src="https://own.test/d.png" alt="theirs too"><figcaption>Theirs</figcaption></figure></article></body></html>'))
    ctx.route("**/api/link?*", linked)
    frame.get_by_role("link", name="the post").click()
    page = pg.frame_locator("#link-body iframe")
    page.locator("h1", has_text="The linked post").wait_for()
    assert page.locator("video").get_attribute("poster") == f"{URL}/icons/aikido.png", "resolved against the page"
    assert page.locator("img[alt='theirs too']").count() == 0 and page.locator("figcaption", has_text="Theirs").count() == 0
    assert asked == [] and pg.problems == []


def test_a_story_opens_with_its_lead_picture_after_the_upshot(browser):
    """The page's lead picture (the record's lead) opens the article: after the upshot, before the text, at its own shape.
    The picture is a data URL, which the frame's CSP allows. Not a routed host: a frame's own process can request it
    before Playwright intercepts there, and a host that isn't real then fails its lookup, so the page drops the lead."""
    def png(w, h):  # a blank picture of the given size, so it lays out at its own shape once loaded
        chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(b"\x00" * (w + 1) * h)) + chunk(b"IEND", b"")
    lead = {"src": "data:image/png;base64," + base64.b64encode(png(16, 9)).decode(), "alt": "The lead", "w": 1600, "h": 900}
    pg = open_site(browser, viewport={"width": 1300, "height": 900}, article={"content": BODY, "lead": lead})
    n = pg.evaluate("items.findIndex(i => i.tldr?.length)")
    pg.evaluate("n => openReader(items[n])", n)
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    frame.locator("main p", has_text="Paragraph 0").wait_for()
    order = frame.locator("main").evaluate("m => [...m.children].map(e => e.className || e.tagName).filter(c => /tldr|story-lead|^P$/.test(c)).slice(0, 3)")
    assert order == ["todo tldr", "hero story-lead", "P"], order
    img = frame.locator("figure.story-lead img")
    box = img.bounding_box()
    assert img.get_attribute("alt") == "The lead" and abs(box["width"] / box["height"] - 1600 / 900) < .02, "its own shape, not the edition's crop"
    assert frame.locator("figure.story-lead").evaluate("e => getComputedStyle(e).marginTop") == "0px", "the hero's spacing, not another .lead's"
    assert pg.problems == []

    pg.context.route("https://lead.test/**", lambda r: r.fulfill(status=404, body=""))  # a race here fails it all the same
    lead["src"] = "https://lead.test/gone.png"
    pg.evaluate("Promise.all([...fetching.values()]).then(() => articles.clear())")  # asked again, for the changed lead
    pg.evaluate("openReader(items[0]); openReader(items[n])".replace("n]", f"{n}]"))
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    frame.locator("main p", has_text="Paragraph 0").wait_for()
    frame.locator("figure.story-lead").wait_for(state="detached")


def test_a_picture_that_fails_anyway_leaves_no_gap(browser):
    """A picture that won't load for a reason no one knew ahead (moved, or blocked) is left out with what held only it."""
    pg = open_site(browser, viewport={"width": 1300, "height": 900}, article={
        "content": f'<figure><img src="https://gone.test/a.png" width="800" height="400" alt="gone"><figcaption>A lost figure</figcaption></figure>{BODY}'})
    pg.context.route("https://gone.test/**", lambda r: r.fulfill(status=404, body=""))
    pg.evaluate("openReader(items[0])")
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    frame.locator("main p", has_text="Paragraph 0").wait_for()
    frame.locator("figure").wait_for(state="detached")
    assert frame.locator("figcaption").count() == 0


def test_reader_says_when_an_article_isnt_stored_yet(browser):
    pg, held, _, frame = held_reader(browser, viewport={"width": 1300, "height": 900})
    frame.locator("h1").wait_for()
    for _ in range(50):
        if held:
            break
        pg.wait_for_timeout(20)
    url = urllib.parse.parse_qs(urllib.parse.urlsplit(held[0].request.url).query)["url"][0]
    held[0].fulfill(content_type="application/json", body=json.dumps({"url": url, "reason": "pending"}))
    frame.locator(".status", has_text="ready yet").wait_for()


def test_the_page_is_set_in_sohne_one_face_per_weight(browser):
    pg = browser.new_context().new_page()
    fonts = []
    pg.on("response", lambda r: fonts.append(r.url.rsplit("/", 1)[-1]) if "/fonts/" in r.url else None)
    pg.goto(URL)
    enter_list(pg)
    pg.evaluate("document.fonts.ready")
    assert {"Sohne-Buch", "Sohne-Kraftig"} <= set(fonts)  # body text, and the titles
    assert pg.evaluate("document.fonts.check('16px Sohne')")
    # The weights were tuned for Public Sans; each face takes the range nearest its ink: 370 and 500 Buch, 600 Kräftig.
    assert pg.evaluate("[document.body, document.querySelector('.card-sum'), document.querySelector('.card-title')].map(e => getComputedStyle(e).fontWeight)") == ["370", "370", "600"]
    loaded = pg.evaluate("[...document.fonts].filter(f => f.status === 'loaded' && f.family.includes('Sohne')).map(f => f.weight)")
    assert {"100 549", "550 649"} <= set(loaded)


def test_articles_are_set_in_domaine_without_downloading_fonts_each_time(browser):
    # The fonts' own bytes aren't needed: the browser fixture's stand-in is enough to follow every face.
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    ctx.add_init_script(EXISTING_READER)
    ctx.route("**/api/read?*", lambda route: route.fulfill(content_type="application/json", body=json.dumps(
        {"content": f'{BODY}<p><em>An italic line.</em></p>'})))
    pg = ctx.new_page()
    fonts = []
    pg.on("response", lambda r: fonts.append(r.url.rsplit("/", 1)[-1]) if "/fonts/" in r.url else None)
    pg.goto(URL)
    enter_list(pg)
    pg.wait_for_timeout(1500)  # past the page's idle time
    assert not [f for f in fonts if f.startswith("Domaine")], "no Domaine until a story opens"
    before = None
    # Stories naming no CVE: one that does loads its CVE page's fonts into the page itself (cveFonts), which this test's
    # stand-in fonts, served by route and so never from the browser's cache, would count as downloads.
    first, second = pg.evaluate("items.map((i, n) => (i.cves || []).length ? -1 : n).filter(n => n >= 0).slice(0, 2)")
    for n in (first, second, first):  # including one opened again
        pg.evaluate("n => openReader(items[n])", n)
        frame = pg.frame_locator("#reader-body iframe:not(.loading)")
        frame.locator("p").nth(29).wait_for()
        if before is None:  # the first story fetches every face, once
            assert {f"Domaine-Text{s}" for s in ("Regular", "Italic", "Bold", "BoldItalic")} | {"Domaine-DisplayMedium"} <= set(fonts)
            before = len(fonts)
        faces = frame.locator("body").evaluate("() => document.fonts.ready.then(() => [...document.fonts].filter(f => f.status === 'loaded').map(f => f.family.replace(/\"/g, '')))")
        assert {"Domaine Text", "Domaine Display", "Sohne"} <= set(faces)  # the article in Domaine, the upshot and date line in Söhne
        assert frame.locator("h1").evaluate("e => getComputedStyle(e).fontFamily").startswith('"Domaine Display"')
        assert frame.locator("em").evaluate("e => document.fonts.check('italic 17px \"Domaine Text\"')")  # real italics
        assert frame.locator("main p").nth(3).evaluate("e => getComputedStyle(e).fontFamily").startswith('"Domaine Text"')
    # A sandboxed frame caches apart every time, so fonts loaded there by URL would come down again for every article.
    assert fonts[before:] == []
    pg.evaluate("pickTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark')")  # both themes share the faces
    pg.wait_for_timeout(500)
    assert fonts[before:] == []
    ctx.close()


TYPEFACES = {  # Display options' typefaces: the article's first family, its files, and whether it has italics of its own
    "system": ("system-ui", set(), False), "serif": ("ui-serif", set(), False),
    "atkinson": ('"Atkinson Hyperlegible Next"', {"AtkinsonNext-Roman-Latin", "AtkinsonNext-Italic-Latin"}, True),
    "literata": ("Literata", {"Literata-Roman-Latin", "Literata-Italic-Latin"}, True),
    "sohne": ("Sohne", {"Sohne-BuchKursiv", "Sohne-HalbfettKursiv"}, True),
    "domaine": ('"Domaine Text"', {f"Domaine-Text{s}" for s in ("Regular", "Italic", "Bold", "BoldItalic")} | {"Domaine-DisplayMedium"}, True),
}
SOHNE_UPRIGHT = {"Sohne-Buch", "Sohne-Kraftig", "Sohne-Halbfett"}


def frame_ext(pg):
    """The open article's latin-ext faces as "style:status". Asked of the frame, not read from requests: the frame fetches
    these itself, and Playwright doesn't always report a request from the sandboxed frame (the server shows it was made)."""
    frame = pg.frame_locator("#reader-body iframe:not(.loading)").locator("main")
    return lambda: frame.evaluate("m => [...document.fonts].filter(f => f.unicodeRange.startsWith('U+100')).map(f => f.style + ':' + f.status)")


@pytest.mark.parametrize("face", list(TYPEFACES))
def test_each_typeface_sets_the_article_and_fetches_only_its_own_fonts(browser, face):
    """A typeface chosen in Display options sets the article and its headline. Only its own fonts download, with Söhne's
    for the upshot and date line, and latin-ext only for an article that needs it."""
    family, files, italics = TYPEFACES[face]
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    ctx.add_init_script(EXISTING_READER)
    ctx.add_init_script(f"try {{ localStorage.setItem('font', '{face}') }} catch {{}}")
    ctx.route("**/api/read?*", lambda route: route.fulfill(json={"content": f"{BODY}<p><em>An italic line.</em></p>"}))
    pg = ctx.new_page()
    fonts = []
    pg.on("request", lambda r: fonts.append(r.url.rsplit("/", 1)[-1]) if "/fonts/licensed/" in r.url else None)
    pg.goto(URL)
    enter_list(pg)
    pg.evaluate("openReader(items[0])")
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    frame.locator("em").wait_for()
    body = frame.locator("main p").nth(3).evaluate("e => getComputedStyle(e).fontFamily")
    assert body.startswith(family), body
    head = frame.locator("h1").evaluate("e => getComputedStyle(e).fontFamily")
    assert head.startswith('"Domaine Display"' if face == "domaine" else family), head
    if italics:  # a real italic face, not a slanted upright
        name = family.strip('"')
        assert frame.locator("em").evaluate(f"() => document.fonts.ready.then(() => [...document.fonts].some(f => f.family.replace(/\"/g, '') === '{name}' && f.style === 'italic' && f.status === 'loaded'))")
    assert set(fonts) - {"Sohne-Buch"} == (files | SOHNE_UPRIGHT) - {"Sohne-Buch"}, sorted(fonts)  # Buch: the page's own preload
    assert all(s.endswith(":unloaded") for s in frame_ext(pg)()), "no latin-ext for an English article"
    if face == "literata":
        pg.unroute("**/api/read?*")
        ctx.route("**/api/read?*", lambda route: route.fulfill(json={"content": "<p>Łódź and Gdańsk.</p>"}))
        # A prefetch the English route already served can land after a plain clear and fill the reader: wait for it first.
        pg.evaluate("Promise.all([...fetching.values()]).then(() => articles.clear())")
        pg.evaluate("openReader(items[1])")
        # The reader swaps frames for the new article: ask the new one, not the old one on its way out (detached mid-ask).
        frame.locator("main p", has_text="Łódź").wait_for()
        asked = lambda: any(s.startswith("normal:") and not s.endswith(":unloaded") for s in frame_ext(pg)())  # loading, loaded or error: requested
        assert any(asked() or pg.wait_for_timeout(100) for _ in range(50)), frame_ext(pg)()
        assert all(s.endswith(":unloaded") for s in frame_ext(pg)() if s.startswith("italic:")), "only the faces with letters to draw"
    ctx.close()


def test_a_typeface_set_with_no_story_open_downloads_nothing_until_one_opens(browser):
    """A typeface arriving by sync (or picked before any story) fetches no fonts: a visit that opens nothing never downloads
    them. The next story fetches its typeface as it opens."""
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    fonts = []
    pg.on("request", lambda r: fonts.append(r.url.rsplit("/", 1)[-1]) if "/fonts/licensed/" in r.url else None)
    pg.evaluate("setFont('literata', true)")  # as sync applies it
    pg.wait_for_timeout(500)
    assert fonts == [], fonts
    pg.evaluate("openReader(shown[0])")
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    assert frame.locator("main p").nth(3).evaluate("e => getComputedStyle(e).fontFamily").startswith("Literata")
    assert {"Literata-Roman-Latin", "Literata-Italic-Latin"} <= set(fonts), fonts
    assert pg.problems == []


def test_a_headline_word_ending_in_f_keeps_its_space_in_domaine(browser):
    """Domaine Display's f reaches past its own width into the space after it ("spoof 100", "of the"): the headline gives
    that space back in Domaine only, and its text stays as written."""
    title = "Proof of a spoof\u00a0100 & more of a fix for half"
    pg = open_site(browser, patch=lambda d: d["items"][0].update(title=title), viewport={"width": 1440, "height": 900})
    pg.evaluate("t => openReader(items.find(i => i.title === t))", title)
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    h1 = frame.locator("h1")
    assert h1.inner_text() == title
    gaps = h1.locator(".f-gap")
    assert gaps.count() == 4, "Proof, of, spoof, of: not fix's f, nor half's at the end"
    margin = lambda: gaps.first.evaluate("e => parseFloat(getComputedStyle(e).marginLeft)")
    assert margin() > 0
    pg.click("#reader-format")
    pg.click("#format-pop [data-font='literata']")
    assert any(margin() == 0 or pg.wait_for_timeout(50) for _ in range(40)), "other typefaces keep their own spacing"
    assert pg.problems == []


def test_a_typeface_changes_the_open_article_in_place_and_is_kept(browser):
    """Picking a typeface sets the open article in it without a new frame, so it keeps its place; the choice is kept on this
    device, and the menu shows it."""
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    pg.evaluate("openReader(shown[0])")
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    frame = lambda js: pg.frames[-1].evaluate(js)
    assert any(frame("document.querySelectorAll('main p').length") > 20 or pg.wait_for_timeout(50) for _ in range(40)), "the article, not the card"
    frame("scrollTo(0, 1500)")  # well into the story, whatever its header's height
    # The paragraph at the top of the view, and where it sits: the reader's place, to the pixel.
    at = lambda: frame("(() => { const ps = [...document.querySelectorAll('main p')], i = ps.findIndex(p => p.getBoundingClientRect().bottom > 0); return [i, ps[i].getBoundingClientRect().top]; })()")
    same = lambda a, b: a[0] == b[0] and abs(a[1] - b[1]) < 2
    reading = at()
    text = frame("document.querySelector('main').textContent")
    pg.evaluate("document.querySelector('#reader-body iframe').dataset.mark = 'before'")
    pg.click("#reader-format")
    assert pg.get_attribute("#format-pop [data-font='domaine']", "aria-pressed") == "true", "Domaine until another is picked"
    pg.click("#format-pop [data-font='literata']")
    assert any(frame("getComputedStyle(document.querySelector('main p:nth-of-type(5)')).fontFamily").startswith("Literata") or pg.wait_for_timeout(50) for _ in range(40))
    assert pg.evaluate("[...document.querySelectorAll('#reader-body iframe')].map(f => f.dataset.mark)") == ["before"], "the same frame"
    assert reading[0] > 5 and same(at(), reading), ("the same place: the browser's scroll anchoring holds it through the reflow", reading, at())
    reading = at()
    assert frame("document.querySelector('main').textContent") == text
    assert pg.get_attribute("#format-pop [data-font='literata']", "aria-pressed") == "true" and pg.inner_text("#status") == "Typeface Literata"
    frame("document.documentElement.style.overflowAnchor = 'none'")  # as in a browser without scroll anchoring: the relay holds it
    pg.click("#format-pop [data-font='system']")
    assert any(frame("getComputedStyle(document.querySelector('main p:nth-of-type(5)')).fontFamily").startswith("system-ui") or pg.wait_for_timeout(50) for _ in range(40))
    pg.wait_for_timeout(200)
    assert same(at(), reading), ("held without the browser's help", reading, at())
    pg.click("#format-pop [data-font='literata']")
    pg.reload()
    enter_list(pg)
    assert pg.evaluate("[font, localStorage.getItem('font')]") == ["literata", "literata"]
    assert pg.problems == []


def test_unreadable_saved_state_still_shows_the_stories(browser):
    pg = open_site(browser, init="try { localStorage.setItem('read', '{bad'); localStorage.setItem('kept', '{}'); } catch {}")
    assert pg.locator("a.card").count() > 0
    assert pg.problems == []


def test_an_older_build_answering_late_never_replaces_a_newer_one(browser):
    pg = open_site(browser)
    now = pg.evaluate("generatedAt")
    def older(route):
        data = route.fetch().json()
        data["generated_at"], data["items"] = "2000-01-01T00:00:00+00:00", []
        route.fulfill(json=data)
    pg.context.route("**/data.json*", older)
    pg.evaluate("load()")
    pg.wait_for_timeout(300)
    assert pg.evaluate("generatedAt") == now and pg.locator("a.card").count() > 0
    assert pg.problems == []


def test_escape_returns_focus_to_the_row_for_the_keyboard(browser):
    pg = open_site(browser, viewport={"width": 1024, "height": 800})
    pg.locator("a.card").nth(1).focus()
    pg.keyboard.press("Enter")
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.keyboard.press("Escape")
    wait_until_closed(pg)
    assert pg.evaluate("document.activeElement === document.querySelectorAll('a.card')[1]")  # back where the keyboard was
    assert pg.problems == []


def test_shortcuts_wait_while_the_sync_sheet_is_open(browser):
    pg = open_site(browser, viewport={"width": 1400, "height": 900})
    pg.evaluate("openReader(shown[0])")
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    story = pg.evaluate("location.pathname")
    open_sync(pg)
    pg.keyboard.press("j")
    assert pg.evaluate("location.pathname") == story  # still the story behind the sheet
    pg.keyboard.press("Escape")  # closes Settings, and only Settings
    assert until(pg, "!document.getElementById('settings').open") and reading(pg)
    assert pg.problems == []


def test_question_mark_lists_the_shortcuts(browser):
    pg = browser.new_context(viewport={"width": 1300, "height": 900}).new_page()
    pg.goto(URL)
    enter_list(pg)
    pg.keyboard.press("?")
    assert pg.locator("#keys").is_visible()
    assert "Mark the list as read" in pg.locator("#keys").inner_text()
    # After Journalistic's sheet: a titled header, sections with labels, keys as caps, and how to close it.
    assert pg.locator("#keys h3").all_inner_texts() == ["NAVIGATION", "ACTIONS", "GENERAL"]
    row = pg.locator("#keys .sc-row", has_text="Next story")
    assert row.locator("kbd").all_inner_texts() == ["J", "→"] and row.locator(".sc-sep").inner_text() == "or"
    assert pg.evaluate("getComputedStyle(document.querySelector('#keys .sc-mod'), '::after').content") == '"Ctrl"', "Ctrl here; \u2318 on a Mac"
    assert pg.inner_text("#keys .sc-foot") == "Press Esc or click outside to close"
    pg.keyboard.press("j")  # inert while the list is open
    pg.keyboard.press("Escape")
    assert not pg.locator("#keys").is_visible()
    assert not pg.evaluate("document.body.classList.contains('reading')")
    pg.keyboard.press("?")
    pg.keyboard.press("?")  # the same key hides it again
    assert not pg.locator("#keys").is_visible()


def test_page_shortcuts_work_from_inside_an_open_article(browser):
    # Keys pressed in the article's frame reach the page only if its relay forwards them: ?, / and Shift+A as well as j/k/m/Esc.
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    pg.locator("a.card").first.click()
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    frame.locator("main p").first.click()  # focus in the article
    pg.keyboard.press("?")
    pg.locator("#keys").wait_for()
    pg.keyboard.press("?")
    pg.locator("#keys").wait_for(state="hidden")
    frame.locator("main p").first.click()
    pg.keyboard.press("/")  # search from a story too, as ⌘K does
    pg.locator("#palette").wait_for()
    pg.keyboard.press("Escape")
    pg.locator("#palette").wait_for(state="hidden")
    frame.locator("main p").first.click()
    pg.keyboard.press("Shift+A")
    pg.locator("#confirm-read").wait_for()
    pg.keyboard.press("Escape")
    assert reading(pg) and pg.problems == []


def frame_scroll(pg):
    return pg.frames[-1].evaluate("scrollY")  # the article's frame, the page's last


def scrolled_from(pg, start, timeout=5000):
    """The article frame's scroll once a smooth scroll away from `start` has finished. Not a fixed wait: the scroll starts
    when the frame's own process takes the page's message, which a loaded runner can hold up for half a second or more."""
    last = start
    for _ in range(timeout // 100):
        pg.wait_for_timeout(100)
        now = frame_scroll(pg)
        if now == last != start:
            return now
        last = now
    return last


def test_an_older_storys_frame_loading_late_never_shows_under_a_newer_one(browser):
    """Each article loads behind what's showing and takes over once its pictures are in. If story A's are still coming when
    B opens, A's frame finishing first is dropped, not shown under B's header."""
    # Chrome gives a sandboxed frame its own process, and a loaded runner can let the frame ask for its picture before
    # Playwright's routing reaches that process: the picture goes past the hold, 404s, and A's frame finishes at once.
    # This test is about which frame shows, so its browser keeps the frames in the page's process.
    shared = launch(browser.browser_type, ["--disable-features=IsolateSandboxedIframes"])
    try:
        frame_loading_late(open_site(shared, viewport={"width": 1300, "height": 800}))
    finally:
        shared.close()


def frame_loading_late(pg):
    pg.locator("a.card").first.click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")  # fonts in, so showInReader builds at once
    held = {}
    pg.route("**/held-*.png", lambda r: held.__setitem__(r.request.url.rsplit("/", 1)[1], r))
    pg.evaluate("""() => {
      const [a, b] = [items[1], items[2]];
      readerFor = a.url; showInReader(a, '<p>Story A</p><img src="/held-a.png" alt="">');
      readerFor = b.url; showInReader(b, '<p>Story B</p><img src="/held-b.png" alt="">'); }""")
    assert until(pg, "document.querySelectorAll('#reader-body iframe.loading').length === 2")
    for _ in range(50):
        if len(held) == 2:
            break
        pg.wait_for_timeout(100)
    assert sorted(held) == ["held-a.png", "held-b.png"], "both pictures held"
    pixel = base64.b64decode(PIXEL.split(",", 1)[1])
    held["held-a.png"].fulfill(body=pixel, content_type="image/gif")  # A's finishes first
    a_shows = "[...document.querySelectorAll('#reader-body iframe:not(.loading)')].some(f => f.title === items[1].title)"
    assert until(pg, "![...document.querySelectorAll('#reader-body iframe')].some(f => f.title === items[1].title)"), "A's frame dropped"
    assert not pg.evaluate(a_shows), "never shown under B"
    held["held-b.png"].fulfill(body=pixel, content_type="image/gif")
    assert until(pg, "document.querySelector('#reader-body iframe:not(.loading)')?.title === items[2].title"), "B shows"
    assert pg.locator("#reader-body iframe").count() == 1
    assert pg.problems == []


def test_space_pages_the_article_then_opens_the_next_unread(browser):
    """Space scrolls the open article a screen at a time, from the list or from inside the article; at its end it opens the
    next unread story, skipping read ones. Shift Space scrolls back. With nothing open, Space opens the next unread."""
    pg = open_site(browser, viewport={"width": 1300, "height": 700})
    urls = pg.evaluate("shown.map(i => i.url)")
    pg.evaluate("u => markRead(u)", urls[1])  # read already: Space passes over it
    pg.locator("a.card").first.focus()
    pg.keyboard.press("Enter")
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.locator("a.card").first.focus()  # docked, the keyboard stays in the list
    pg.keyboard.press(" ")
    down = scrolled_from(pg, 0)
    assert down > 300 and pg.evaluate("readerFor") == urls[0], "a screen down, in the frame, on the same story"
    pg.keyboard.press("Shift+ ")
    assert scrolled_from(pg, down) < down, "Shift Space goes back up"
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    frame.locator("main p").first.click()  # from inside the article too
    for _ in range(40):
        if pg.evaluate("readerFor") != urls[0]:
            break
        pg.keyboard.press(" ")
        pg.wait_for_timeout(250)
    assert pg.evaluate("readerFor") == urls[2], "at the end, the next unread story, past the read one"
    # The keyboard moves to the page, not left in the removed frame, where a key can go unanswered (the press then hangs).
    assert until(pg, "document.hasFocus() && document.activeElement.id === 'reader'"), "the keyboard is on the page"
    pg.keyboard.press("Escape")
    wait_until_closed(pg)
    pg.locator(f'a.card[href="{urls[2]}"]').focus()
    pg.keyboard.press(" ")  # nothing open: the next unread after the row focused
    assert until(pg, "readerFor") and pg.evaluate("readerFor") == urls[3]
    pg.keyboard.press("Escape")
    wait_until_closed(pg)
    pg.locator("#read-all").focus()
    pg.keyboard.press(" ")  # a focused button keeps Space
    pg.locator("#confirm-read").wait_for()
    pg.keyboard.press("Escape")
    assert not reading(pg) and pg.problems == []


def test_v_opens_the_original_and_shift_c_copies_its_link(browser):
    ctx = browser.new_context(viewport={"width": 1300, "height": 900})
    ctx.grant_permissions(["clipboard-read", "clipboard-write"])
    ctx.add_init_script("try { localStorage.setItem('since', '1970-01-01T00:00:00Z'); } catch {}")
    ctx.route("**/api/read?*", lambda r: r.fulfill(json={"url": "x", "content": BODY}))
    pg = ctx.new_page()
    pg.problems = []
    pg.on("pageerror", lambda e: pg.problems.append(f"page error: {e}"))
    pg.goto(URL)
    enter_list(pg)
    card = pg.locator("a.card").nth(1)
    url = card.get_attribute("href")
    ctx.route(url, lambda r: r.fulfill(body="<title>original</title>", content_type="text/html"))
    card.focus()
    with ctx.expect_page() as opened:
        pg.keyboard.press("v")  # the focused row, with nothing open
    assert opened.value.url == url
    opened.value.close()
    card.click()
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    frame.locator("main p").first.click()  # from inside the article: the frame forwards the key
    with ctx.expect_page() as opened:
        pg.keyboard.press("v")
    assert opened.value.url == url
    opened.value.close()
    pg.evaluate("navigator.clipboard.writeText('')")
    frame.locator("main p").first.click()
    pg.keyboard.press("Shift+C")
    pg.locator("#send-done", has_text="Copied").wait_for()
    assert pg.evaluate("navigator.clipboard.readText()") == url and pg.inner_text("#status") == "Link copied"
    assert pg.problems == []


@pytest.mark.parametrize("width", [1280, 1440, 1728])
def test_fluid_width_widens_the_docked_reader(browser, width):
    """Fluid width shows beside the list too, not only full screen: the column is never narrower than the fixed one, and wider
    wherever the pane has room. (8% margins, as Feedbin's, left a 759px pane's column the same width.)"""
    pg = open_site(browser, viewport={"width": width, "height": 900})
    pg.evaluate("openReader(shown[0])")
    pg.frame_locator("#reader-body iframe:not(.loading)").locator("p", has_text="Paragraph 29").wait_for()  # the article's frame
    main = lambda: pg.frames[-1].evaluate("(() => { const m = document.querySelector('main'), cs = getComputedStyle(m); return [innerWidth, m.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight)]; })()")
    pane, fixed = main()
    pg.evaluate("$('format-fluid').click()")
    # Polled, not a fixed wait past the glide: the glide starts when the frame's own process takes the page's message.
    assert any(main()[1] > fixed + 30 or pg.wait_for_timeout(100) for _ in range(50)), (width, pane, fixed, main())
    assert pane - 2 * 24 > fixed + 1, "the list leaves the reader more than its column, even at 1280 (a 320px list there)"
    assert pg.problems == []


def test_full_screen_snaps_into_place_from_a_narrow_pane(browser):
    """Below 600px the article has a phone's padding (18px sides, 24px top), so full screen from a narrow pane changes it.
    That change lands at once: only a change of text size or fluid width glides. (A glide here slid the story right and
    dropped it 8px into place.)"""
    pg = open_site(browser, viewport={"width": 1100, "height": 800})
    pg.evaluate("openReader(shown[0])")
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    frame = lambda js: pg.frames[-1].evaluate(js)
    assert frame("innerWidth") < 600 and frame("getComputedStyle(document.querySelector('main')).paddingTop") == "24px"
    pg.keyboard.press("Shift+F")
    assert until(pg, "document.body.classList.contains('full')")
    pg.wait_for_timeout(50)  # the frame resized, well inside any glide
    assert frame("getComputedStyle(document.querySelector('main')).paddingTop") == "32px", "the new padding at once"
    assert frame("document.getAnimations().length") == 0, "nothing gliding"
    pg.keyboard.press("Shift+F")
    pg.wait_for_timeout(50)
    assert frame("getComputedStyle(document.querySelector('main')).paddingTop") == "24px" and frame("document.getAnimations().length") == 0
    assert pg.problems == []


def test_full_screen_reader(browser):
    """Shift F or the Format menu puts the reader over the topics and the list, with the header's menu still there.
    Esc leaves full screen before it closes the reader, and closing the reader leaves it too. Phones have no such entry."""
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    pg.keyboard.press("Shift+F")  # nothing open: nothing to show full screen
    assert not pg.evaluate("document.body.classList.contains('full')")
    pg.locator("a.card").first.click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    btn = pg.locator("#format-full")
    pg.locator("#reader-format").click()
    assert btn.is_visible() and btn.get_attribute("role") == "switch" and btn.get_attribute("aria-checked") == "false"
    assert btn.locator("kbd").inner_text() == "⇧F", "with its shortcut"
    assert pg.get_attribute("#reader-format", "aria-label") == "Display options"
    pg.keyboard.press("Escape")
    narrow = pg.locator("#reader").bounding_box()["width"]
    pg.keyboard.press("Shift+F")
    r = pg.locator("#reader").bounding_box()
    assert r["x"] == 0 and r["width"] == 1440 and narrow < 1440
    assert pg.evaluate("document.getElementById('items').inert && document.querySelector('.side').inert && !document.querySelector('header').inert")
    assert pg.locator("#resize-list").is_hidden() and pg.locator("#reader-close").is_visible()
    # The article keeps its line length, centered: about 70 characters at every size, so a bigger size gets a wider column.
    main = lambda: pg.frames[-1].evaluate("(() => { const m = document.querySelector('main'), cs = getComputedStyle(m); return m.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight); })()")
    def settled():  # changes of size and width glide, as Feedbin's: measured once the frame's transitions end
        for _ in range(30):
            pg.wait_for_timeout(50)
            if not pg.frames[-1].evaluate("document.getAnimations().length"):
                return
        raise AssertionError("the column never settled")
    assert main() == 639
    title = lambda: pg.frames[-1].evaluate("parseFloat(getComputedStyle(document.querySelector('h1')).fontSize)")
    assert abs(title() - 28) < 0.1  # 1.5556em of 18px, the clamp's top at this width
    pg.locator("#reader-format").click()
    assert btn.get_attribute("aria-checked") == "true"
    pg.locator("#format-pop [data-size='3']").click()
    settled()
    assert main() == 781  # 35.5em at 22px
    assert abs(title() - 28 * 22 / 18) < 0.5, "the title follows the text size, as the body does"
    # Fluid width, after Feedbin's: the pane less 8% each side, easing there rather than jumping.
    pg.locator("#format-fluid").click()
    gliding = lambda: "max-width" in pg.frames[-1].evaluate("document.getAnimations().map(a => a.transitionProperty)")
    assert any(gliding() or pg.wait_for_timeout(10) for _ in range(30)), "it glides"
    settled()
    assert pg.locator("#format-fluid").get_attribute("aria-checked") == "true" and abs(main() - (1440 - 2 * (0.06 * 1440 - 20))) < 1  # 66px margins
    pg.locator("#format-fluid").click()
    settled()
    assert main() == 781
    pg.keyboard.press("Escape")  # the Format menu
    pg.locator("#menu-btn").click()  # Settings stays reachable over the reader
    assert until(pg, "document.getElementById('settings').open")
    pg.keyboard.press("Escape")
    assert until(pg, "!document.getElementById('settings').open")
    assert pg.evaluate("document.body.classList.contains('full')"), "Esc closed only Settings"
    pg.keyboard.press("j")  # stepping keeps full screen
    assert pg.evaluate("document.body.classList.contains('full')") and pg.evaluate("readerFor") == pg.evaluate("shown[1].url")
    pg.keyboard.press("Escape")
    assert reading(pg) and not pg.evaluate("document.body.classList.contains('full')"), "Esc leaves full screen first"
    assert pg.locator("#reader").bounding_box()["width"] == narrow and not pg.evaluate("document.getElementById('items').inert")
    pg.locator("#reader-format").click()
    btn.click()
    assert pg.evaluate("document.body.classList.contains('full')") and btn.get_attribute("aria-checked") == "true"
    assert pg.locator("#format-pop").is_visible(), "it stays open, to see the change"
    pg.keyboard.press("Escape")
    pg.locator("#reader-close").click()
    wait_until_closed(pg)
    assert not pg.evaluate("document.body.classList.contains('full')")
    pg.set_viewport_size({"width": 400, "height": 800})
    pg.evaluate("openReader(items[0])")
    pg.locator("#reader-format").click()
    assert pg.locator("#format-pop [data-font='domaine']").is_visible() and btn.is_hidden() and pg.locator("#format-fluid").is_hidden(), "a phone's reader is full screen already"
    assert pg.problems == []


def test_the_menu_picks_light_dark_or_the_systems_theme(browser):
    ctx = browser.new_context(viewport={"width": 1300, "height": 900}, color_scheme="light")
    pg = ctx.new_page()
    pg.problems = []
    pg.on("pageerror", lambda e: pg.problems.append(f"page error: {e}"))
    pg.goto(URL)
    enter_list(pg)
    pg.locator("a.card").first.click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.locator("#reader-format").click()
    heads = pg.evaluate("[...document.querySelectorAll('#format-pop .fmt-head')].map(h => [h.textContent, h.nextElementSibling.className.split(' ')[0]])")
    assert heads == [["Theme", "fmt-themes"], ["Typeface", "fmt-fonts"], ["Text size", "format-sizes"], ["Display", "fmt-row"]], "each section labeled, the theme first"
    pick = lambda t: pg.locator(f"#format-pop [data-pick='{t}']")
    theme = lambda: pg.evaluate("document.documentElement.dataset.theme")
    assert pick("auto").get_attribute("aria-pressed") == "true" and theme() == "light", "nothing chosen: the system's"
    assert pg.locator("#fmt-themes button").all_inner_texts() == ["Auto", "Light", "Dark"], "each swatch captioned"
    pick("dark").click()
    assert until(pg, "document.documentElement.dataset.theme === 'dark'"), "the swap lands in a view transition, a frame later"
    assert pick("dark").get_attribute("aria-pressed") == "true" and pg.evaluate("localStorage.getItem('theme')") == "dark"
    assert pg.locator("#format-pop").is_visible(), "it stays open, to see the change"
    pick("auto").click()
    assert until(pg, "document.documentElement.dataset.theme === 'light'") and pg.evaluate("localStorage.getItem('theme')") is None
    pg.emulate_media(color_scheme="dark")  # Auto follows the system as it changes
    assert until(pg, "document.documentElement.dataset.theme === 'dark'")
    pick("light").click()  # a chosen theme holds, whatever the system says
    assert until(pg, "document.documentElement.dataset.theme === 'light'") and pick("light").get_attribute("aria-pressed") == "true"
    assert pg.problems == []


def test_a_phone_picks_the_theme_in_settings_with_no_story_open(browser):
    """Display options shows only with a story open, so with none a phone picks the theme in Settings › Appearance."""
    pg = open_site(browser, viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, color_scheme="light")
    open_settings(pg, "appearance")
    pick = lambda t: pg.locator(f"#settings-main [data-pick='{t}']")
    assert pick("auto").get_attribute("aria-pressed") == "true"
    pick("dark").tap()
    assert until(pg, "document.documentElement.dataset.theme === 'dark'") and pg.evaluate("localStorage.getItem('theme')") == "dark"
    assert pick("dark").get_attribute("aria-pressed") == "true" and pg.locator("#settings").is_visible(), "it stays open, to see the change"
    assert pg.locator("#format-pop [data-pick='dark']").get_attribute("aria-pressed") == "true", "and Display options shows it too"
    assert pg.problems == []


def test_the_list_showing_is_in_the_address(browser):
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    pg.click("#filters .filter-btn[data-f='security']")
    assert pg.evaluate("location.search") == "?topic=security"
    pg.evaluate("openReader(shown[0])")
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    assert pg.evaluate("location.pathname.startsWith('/read/') && location.search === '?topic=security'")
    pg.reload()
    pg.wait_for_selector("#items a.card")
    assert pg.evaluate("filter") == "security" and pg.locator("#filters .filter-btn[data-f='security']").get_attribute("aria-pressed") == "true"
    pg.click("#filters .filter-btn[data-f='all']")
    assert pg.evaluate("location.search") == ""
    pg.goto(URL + "?topic=nonsense")
    pg.wait_for_selector("#items a.card")
    assert pg.evaluate("filter") == "all" and pg.evaluate("location.search") == ""
    # Another topic picked with a story open closes it and stays picked, though the entry closing goes back to names Security.
    pg.goto(URL + "?topic=security")
    pg.wait_for_selector("#items a.card")
    pg.click("#items a.card >> nth=0")
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.click("#filters .filter-btn[data-f='ai']")
    wait_until_closed(pg)
    pg.wait_for_timeout(300)  # popstate lands after the close starts
    assert pg.evaluate("filter") == "ai" and pg.evaluate("location.search") == "?topic=ai"
    # A phone opens a list from its address in place of the topics, and the topics page drops it.
    ph = open_site(browser, url=URL + "?topic=essentials", viewport={"width": 390, "height": 844})
    assert ph.evaluate("filter") == "essentials" and not ph.evaluate("document.body.classList.contains('home')")
    ph.click("#list-back")
    assert ph.evaluate("document.body.classList.contains('home') && location.search === ''")
    assert pg.problems == [] and ph.problems == []


def test_hide_read_stories_from_settings(browser):
    """Hide read stories is a switch in Settings › Reading. A story read while the list shows stays until the list is drawn afresh;
    the list's end says read stories are hidden, with a way to show them; Read later ignores it; it survives a reload."""
    def short_topic(data):  # Other with three stories, whatever the day's news holds: a list short enough to read to its end
        data["items"] = [i for i in data["items"] if i["category"] != "other"]
        for i in data["items"][-3:]:
            i["category"] = "other"
    pg = open_site(browser, patch=short_topic, viewport={"width": 1440, "height": 900})
    urls = pg.evaluate("shown.map(i => i.url)")
    pg.evaluate("u => markRead(u)", urls[0])
    assert pg.locator("#list-bar .bar-btn:visible").count() == 2, "the toolbar keeps Shortcuts and Read"
    open_settings(pg, "reading")
    switch = pg.locator("#settings-main [data-st='hideRead']")
    assert switch.get_attribute("role") == "switch" and switch.get_attribute("aria-checked") == "false"
    switch.click()
    assert switch.get_attribute("aria-checked") == "true" and pg.inner_text("#status") == "Read stories hidden"
    pg.keyboard.press("Escape")
    assert pg.locator(f'#items a.card[href="{urls[0]}"]').count() == 0 and pg.locator(f'#items a.card[href="{urls[1]}"]').count() == 1
    pg.locator(f'#items a.card[href="{urls[1]}"]').click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.keyboard.press("j")
    pg.keyboard.press("Escape")
    wait_until_closed(pg)
    assert pg.locator(f'#items a.card[href="{urls[1]}"]').count() == 1 and pg.locator(f'#items a.card[href="{urls[2]}"]').count() == 1, "read here, so still listed"
    pg.click("#filters .filter-btn[data-f='all']")
    assert pg.locator(f'#items a.card[href="{urls[1]}"]').count() == 0, "drawn afresh, they go"
    # A short list, read down to its end: it says what's hidden, and shows it again on a click.
    topic = "other"
    pg.evaluate("t => markRead(items.find(i => cat(i.category) === t).url)", topic)
    pg.click(f"#filters .filter-btn[data-f='{topic}']")
    pg.evaluate("document.getElementById('col').scrollTo(0, 1e6)")
    note = pg.locator("#hidden-note")
    assert until(pg, "!document.getElementById('end').hidden") and note.is_visible() and note.inner_text() == "Read stories are hidden. Show them"
    note.locator("button").click()
    assert not pg.evaluate("hideRead") and note.is_hidden() and pg.evaluate("t => shown.length === items.filter(i => cat(i.category) === t).length", topic)
    open_settings(pg, "reading")
    switch.click()
    close_settings(pg)
    pg.evaluate("u => { openReader(items.find(i => i.url === u)); toggleLater(); }", urls[0])
    pg.keyboard.press("Escape")
    wait_until_closed(pg)
    pg.click("#filters .filter-btn[data-f='later']")
    assert pg.locator(f'#items a.card[href="{urls[0]}"]').count() == 1 and note.is_hidden(), "Read later lists saved stories, read or not"
    pg.goto(URL)  # the bare address: All, not the Read later list in the address now
    enter_list(pg)
    assert pg.evaluate("hideRead") and pg.locator(f'#items a.card[href="{urls[0]}"]').count() == 0, "kept across a reload"
    pg.evaluate("markAllRead(shown)")
    assert pg.inner_text("#items .empty") == "No unread stories here. Read stories are hidden. Show them"
    pg.locator("#items .empty button").click()
    assert pg.locator("#items a.card").count() > 0
    assert pg.problems == []


def test_g_goes_to_a_list(browser):
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    pg.keyboard.press("g")
    pg.keyboard.press("l")
    assert pg.evaluate("filter") == "later"
    pg.keyboard.press("l")  # without the g first: nothing
    pg.keyboard.press("g")
    pg.keyboard.press("a")
    assert pg.evaluate("filter") == "all"
    pg.locator("a.card").first.click()
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    frame.locator("main p").first.click()
    pg.keyboard.press("g")
    pg.keyboard.press("e")  # from inside an article, which closes
    assert pg.evaluate("picks.size") and until(pg, "filter === 'essentials'")
    wait_until_closed(pg)
    assert pg.problems == []


def test_share_copies_the_publishers_url_on_desktop(browser):
    ctx = browser.new_context(viewport={"width": 1300, "height": 900})
    ctx.grant_permissions(["clipboard-read", "clipboard-write"])
    pg = ctx.new_page()
    pg.goto(URL)
    enter_list(pg)
    url = pg.locator("a.card").first.get_attribute("href")
    pg.locator("a.card").first.click()
    pg.locator("#reader-send").click()
    names = pg.locator("#send-pop [role=menuitem]:not([hidden])").all_inner_texts()  # no share sheet here, so no "More…"
    assert names == ["Copy link", "Email"]
    box = pg.locator("#send-pop").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 1300  # fully on screen
    assert pg.locator("#send-pop [role=menuitem]:not([hidden]) svg").count() == 2  # an icon for each; no "More…" without a share sheet
    pg.locator("#reader-format").click()  # opening the Format menu closes this one
    assert pg.locator("#send-pop").is_hidden() and pg.locator("#format-pop").is_visible()
    pg.locator("#reader-send").click()  # and the other way round
    assert pg.locator("#format-pop").is_hidden() and pg.locator("#send-pop").is_visible()
    pg.keyboard.press("Escape")  # closes the menu, not the reader
    assert pg.locator("#send-pop").is_hidden() and pg.evaluate("document.body.classList.contains('reading')")
    pg.locator("#reader-send").click()
    pg.locator("#send-copy").click()
    pg.locator("#send-done", has_text="Copied").wait_for()
    assert pg.evaluate("navigator.clipboard.readText()") == url and pg.locator("#send-pop").is_hidden()


def test_share_opens_the_share_sheet_on_a_phone(browser):
    ctx = browser.new_context(viewport={"width": 412, "height": 800}, is_mobile=True, has_touch=True)
    ctx.add_init_script(EXISTING_READER)
    ctx.add_init_script("window.__shared = null; navigator.share = d => { window.__shared = d; return Promise.resolve(); };")
    pg = ctx.new_page()
    pg.goto(URL)
    enter_list(pg)
    url = pg.locator("a.card").first.get_attribute("href")
    pg.locator("a.card").first.tap()
    pg.locator("#reader-send").tap()  # the same menu as desktop, with the system sheet under "More…"
    names = pg.locator("#send-pop [role=menuitem]").all_inner_texts()
    assert names == ["Copy link", "Email", "More\u2026"], names
    box = pg.locator("#send-pop").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 412
    pg.locator("#send-more").tap()
    pg.wait_for_function("() => window.__shared")
    shared = pg.evaluate("window.__shared")
    assert shared["url"] == url and shared["title"]


def test_reader_links_are_short_and_survive_a_reload(browser):
    ctx = browser.new_context(viewport={"width": 1300, "height": 900})
    ctx.route("**/api/read?*", lambda route: route.fulfill(json={"content": BODY}))
    pg = ctx.new_page()
    pg.goto(URL)
    enter_list(pg)
    card = pg.locator("a.card").first
    url, title = card.get_attribute("href"), card.locator(".card-title").inner_text()
    card.click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    path = pg.evaluate("location.pathname")
    assert path.startswith("/read/") and "%" not in path and "http" not in path and len(path) <= 70, path
    pg.keyboard.press("j")  # stepping to the next story updates the link
    pg.wait_for_function(f"location.pathname !== {path!r}")
    assert pg.evaluate("location.pathname").startswith("/read/")
    pg.goto(URL.rstrip("/") + path)  # a shared link opens that story
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    frame.locator("p", has_text="Paragraph 29").wait_for()  # the article's frame, not the loading card's, which goes mid-ask
    assert frame.locator("h1 a").get_attribute("href") == url
    pg.keyboard.press("Escape")
    pg.wait_for_function("!document.body.classList.contains('reading')")
    assert pg.evaluate("location.pathname") == "/"
    # Old links still work, and become the short form.
    pg.goto(URL.rstrip("/") + "/#read=" + urllib.parse.quote(url, safe=""))
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    assert pg.evaluate("location.pathname") == path and pg.evaluate("location.hash") == ""
    # A story that has left the site falls back to the front page.
    pg.goto(URL.rstrip("/") + "/read/a-story-that-is-not-here")
    pg.wait_for_selector("a.card")
    assert pg.evaluate("location.pathname") == "/" and not pg.evaluate("document.body.classList.contains('reading')")
    assert title


def test_reader_bar_after_feedbin(browser):
    ctx = browser.new_context(viewport={"width": 412, "height": 800}, is_mobile=True, has_touch=True)
    ctx.add_init_script(EXISTING_READER)
    def with_icons(route):  # data.json only lists icons after a build, so give the first story's publisher one
        res = route.fetch()
        data = res.json()
        slugs = []
        for i in data["items"]:  # every publisher: the list is newest first, so the first card needn't be the first item
            slug = "".join(c if c.isalnum() else "-" for c in i["publisher"].lower()).strip("-")
            while "--" in slug:
                slug = slug.replace("--", "-")
            slugs.append(slug)
        data["icons"] = slugs
        route.fulfill(response=res, json=data)
    ctx.route("**/data.json", with_icons)
    ctx.route("**/icons/*.png", lambda r: r.fulfill(content_type="image/png", body=PNG))
    pg = ctx.new_page()
    pg.problems = []
    pg.on("console", lambda m: pg.problems.append(m.text) if m.type == "error" else None)
    pg.goto(URL)
    enter_list(pg)
    first = pg.locator("a.card").first
    url = first.get_attribute("href")
    first.tap()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    # A tap leaves no focus ring on the close button, which shows a back chevron on a phone.
    assert pg.evaluate("document.activeElement.id") == "reader"
    assert pg.locator(".close-back").is_visible() and not pg.locator(".close-x").is_visible()
    assert pg.locator("#reader-original").count() == 0  # the title already links to the article
    assert pg.locator("#reader-icon").is_visible() and pg.locator("#reader-source").is_hidden()  # on a phone the icon alone says who
    # The story's buttons: 44px targets that touch, as in a native toolbar, not 44px apart plus a gap.
    btns = pg.evaluate("""[...document.querySelectorAll('.reader-bar .reader-spacer ~ * .icon-btn, .reader-bar .reader-spacer ~ .icon-btn')]
      .filter(b => b.checkVisibility()).map(b => b.getBoundingClientRect()).sort((x, y) => x.left - y.left)
      .map(r => [Math.round(r.left), Math.round(r.width)])""")
    assert len(btns) >= 3 and {w for _, w in btns} == {44}, btns
    assert [b[0] - a[0] for a, b in zip(btns, btns[1:])] == [44] * (len(btns) - 1), btns
    # Previous is off at the first story; next moves on, and back again.
    assert pg.locator("#reader-prev").is_disabled()
    before = pg.evaluate("location.pathname")
    pg.locator("#reader-next").tap()
    pg.wait_for_function(f"() => location.pathname !== {before!r}")
    assert not pg.locator("#reader-prev").is_disabled()
    pg.locator("#reader-prev").tap()
    pg.wait_for_function("() => document.getElementById('reader-prev').disabled")
    assert pg.problems == []
    # A small desktop window, where the reader is docked: an X, no bottom bar, and the keyboard stays in the list.
    dc = browser.new_context(viewport={"width": 900, "height": 800})
    def no_icons(route):  # a publisher with no icon listed
        res = route.fetch()
        route.fulfill(response=res, json={**res.json(), "icons": []})
    dc.route("**/data.json", no_icons)
    dk = dc.new_page()
    dk.goto(URL)
    enter_list(dk)
    dk.locator("a.card").first.focus()
    dk.keyboard.press("Enter")
    dk.wait_for_selector("#reader-body iframe:not(.loading)")
    assert dk.evaluate("document.activeElement.classList.contains('card')")
    assert dk.locator(".close-x").is_visible() and not dk.locator(".reader-nav").is_visible()
    assert not dk.locator("#reader-icon").is_visible()  # no icon listed for it: hidden, never a 404


def test_text_size_steps_and_is_remembered(browser):
    ctx = browser.new_context(viewport={"width": 412, "height": 800}, is_mobile=True, has_touch=True)
    ctx.route("**/api/read?*", lambda route: route.fulfill(json={"content": BODY}))
    ctx.add_init_script(EXISTING_READER)
    pg = ctx.new_page()
    pg.goto(URL)
    enter_list(pg)
    pg.locator("a.card").first.tap()
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    # The article's own frame, not the card shown while it loads: that one goes when the fetch lands (detached mid-ask).
    frame.locator("p", has_text="Paragraph 29").wait_for()
    size = lambda: frame.locator("body").evaluate("e => parseFloat(getComputedStyle(e).fontSize)")
    start = size()
    pg.locator("#reader-format").tap()
    sizes = pg.locator("#format-pop [data-size]")
    assert sizes.count() == 4 and pg.locator("#format-pop [data-size][aria-pressed='true']").get_attribute("data-size") == "1"
    sizes.nth(3).tap()  # straight to the largest, no cycling through the others
    frame.locator("html[data-size='3']").wait_for(state="attached")
    assert size() > start
    assert pg.locator("#format-pop [data-size][aria-pressed='true']").get_attribute("data-size") == "3"
    sizes.nth(2).tap()
    frame.locator("html[data-size='2']").wait_for(state="attached")
    pg.keyboard.press("Escape")  # closes the panel, not the reader
    assert not pg.locator("#format-pop").is_visible() and pg.evaluate("document.body.classList.contains('reading')")
    pg.reload()
    frame.locator("p", has_text="Paragraph 29").wait_for()
    assert frame.locator("html").get_attribute("data-size") == "2"
    pg.locator("#reader-format").tap()
    pg.mouse.click(200, 600)  # a tap on the article closes the panel
    pg.wait_for_function("() => document.getElementById('format-pop').hidden")


def test_ages_count_days_in_the_sites_time_zone_whatever_the_device_reports(browser):
    from zoneinfo import ZoneInfo
    site = datetime.now(ZoneInfo("America/New_York")).date()
    for device_tz in ("UTC", "Asia/Tokyo", "Pacific/Honolulu"):
        ctx = browser.new_context(timezone_id=device_tz)
        def dated(route):
            res = route.fetch()
            data = res.json()
            data["tz"] = "America/New_York"
            a, b = data["items"][:2]
            for i in (a, b):
                i.pop("published", None); i.pop("added", None)  # only a date, as stories from before the exact time was kept
            a["date"], b["date"] = site.isoformat(), (site - timedelta(days=1)).isoformat()
            data["items"] = [a, b]
            route.fulfill(response=res, json=data)
        ctx.route("**/data.json", dated)
        pg = ctx.new_page()
        pg.goto(URL)
        enter_list(pg)
        assert pg.locator("a.card .card-age").all_text_contents() == ["1m", "1d"], device_tz  # today is today, never a negative or a day early


def test_reader_opens_with_the_tldr_and_what_to_do_last(browser):
    ctx = browser.new_context(viewport={"width": 600, "height": 800})  # the sliding reader: this checks a click during its slide out
    ctx.add_init_script(EXISTING_READER)
    picked = []
    def with_tldr(route):
        res = route.fetch()
        data = res.json()
        top = data["weekly"]["items"][0]["url"]
        picked.append(top)
        for i in data["items"]:
            i.pop("tldr", None)
            if i["url"] == top:
                i["tldr"] = ["First fact & <detail>.", "Second fact.", "Third fact."]
        route.fulfill(response=res, json=data)
    ctx.route("**/data.json", with_tldr)
    ctx.route("**/api/read?*", lambda r: r.fulfill(content_type="application/json", body=json.dumps({"reason": "pending"})))
    pg = ctx.new_page()
    pg.goto(URL)
    enter_list(pg)
    show_essentials(pg)
    pg.locator(f'a.card[href="{picked[0]}"]').click()  # an essential with an upshot: not always listed first, which goes by age
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    box = frame.locator(".tldr")
    box.wait_for()
    assert box.locator("> b").inner_text().upper() == "THE UPSHOT"
    assert box.locator("li").all_inner_texts() == ["First fact & <detail>.", "Second fact.", "Third fact."]  # escaped, as text
    assert box.locator(".do b").inner_text().upper() == "WHAT TO DO"  # the hand-picked note, last
    assert frame.locator(".todo").count() == 1  # one box, not two
    # The text size control scales the box and the byline with the article, not just the body text.
    sizes = """() => ['body', '.tldr > b', '.tldr li', '.tldr .do', '.tldr .do b', '.meta'].map(s => parseFloat(getComputedStyle(document.querySelector(s)).fontSize))"""
    before = frame.locator("body").evaluate(f"({sizes})")
    pg.locator("#reader-format").click()
    pg.locator("#format-pop [data-size='3']").click()
    frame.locator("html[data-size='3']").wait_for(state="attached")
    after = frame.locator("body").evaluate(f"({sizes})")
    assert all(abs(a / b - after[0] / before[0]) < 0.02 for a, b in zip(after, before))  # all grow by the body's ratio
    pg.keyboard.press("Escape")  # closes the Format menu, leaving the reader open
    pg.keyboard.press("Escape")
    wait_until_closed(pg)  # Esc closes through history.back(), which lands a moment later: click before it and the tile is still inert
    second = pg.locator(f'a.card:not([href="{picked[0]}"])').first
    # Still sliding out over this tile for a moment: a click meant for the tile must not land in the old article.
    assert pg.evaluate("getComputedStyle(document.getElementById('reader')).pointerEvents") == "none"
    title = second.locator(".card-title").inner_text()
    # Still flaky on CI runners: log what the click does, so a failure says which of "never arrived", "landed elsewhere"
    # and "opened then closed" it was.
    popups = []
    pg.context.on("page", lambda p: popups.append(p.url))
    pg.evaluate("""() => { const t = () => Math.round(performance.now()), log = window.__log = [];
        addEventListener('click', e => log.push([t(), 'click', e.target.closest('a')?.getAttribute('href')?.slice(-40) || e.target.tagName,
          e.defaultPrevented ? 'handled' : 'unhandled']));  // window, bubbling: runs after the app's own listener
        addEventListener('popstate', () => log.push([t(), 'popstate', location.pathname]));
        new MutationObserver(() => log.push([t(), 'reading', document.body.classList.contains('reading')])).observe(document.body, { attributeFilter: ['class'] }); }""")
    second.click()  # an essential without one: the old callout
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    try:
        frame.locator("h1", has_text=title[:30]).wait_for(timeout=15000)  # this article's frame, not the last one's
    except Exception:  # intermittent on CI runners only: say what the page was doing
        state = pg.evaluate("""() => ({ path: location.pathname, reading: document.body.classList.contains('reading'), readerFor,
            active: document.activeElement?.className, frames: [...document.querySelectorAll('#reader-body iframe')].map(f => f.className) })""")
        state["h1s"] = [f.locator("h1").first.text_content(timeout=1000) for f in pg.frames if f != pg.main_frame]  # sandboxed: only Playwright can look in
        state["log"], state["popups"] = pg.evaluate("window.__log"), popups
        raise AssertionError(f"{title[:30]!r} never opened: {json.dumps(state)}")
    assert frame.locator(".tldr").count() == 0 and "what to do" in frame.locator(".todo").inner_text().lower()


def test_unknown_paths_are_real_404s(browser):
    # A real 404 (not_found_handling in wrangler.jsonc), not index.html for everything: that breaks robots.txt and any tool probing for a file.
    pg = browser.new_context().new_page()
    for path in ("/no-such-page", "/llms.txt", "/.well-known/ard.json"):
        res = pg.goto(URL.rstrip("/") + path)
        assert res.status == 404, path
        assert pg.locator("h1").inner_text() == "Page not found"
    assert pg.goto(URL).status == 200
    assert pg.locator("a.card").first.is_visible() or pg.wait_for_selector("a.card")


def test_pages_get_a_fresh_csp_nonce(browser):
    # For the inline script Cloudflare's Bot Fight Mode injects on the live domain (not under wrangler dev).
    req = browser.new_context().request
    nonce = lambda path: re.search(r"script-src 'nonce-([^']+)'", req.get(URL.rstrip("/") + path).headers["content-security-policy"] or "")
    first, second, deep = nonce("/"), nonce("/"), nonce("/read/anything")
    assert first and second and deep and first[1] != second[1]
    assert "nonce-" not in (req.get(URL.rstrip("/") + "/data.json").headers.get("content-security-policy") or "")  # files stay static


def test_the_reader_endpoint_reaches_the_worker(browser):
    # The browser tests stub /api/read; this asks the real route, which is the only path that runs code.
    res = browser.new_context().request.get(URL.rstrip("/") + "/api/read?url=" + urllib.parse.quote("https://x.test/not-stored", safe=""))
    assert res.status == 200 and res.headers["content-type"].startswith("application/json")
    assert res.json() == {"url": "https://x.test/not-stored", "reason": "pending"}


def test_wide_screens_open_settings_from_the_header(browser):
    """The header's button opens Settings, a window centered over the page; with no story open there's no Display options."""
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    assert pg.locator("#menu-btn").get_attribute("aria-label") == "Settings"
    pg.click("#menu-btn")
    assert until(pg, "document.getElementById('settings').open")
    box = pg.locator("#settings").bounding_box()
    assert box["width"] <= 920 and abs(box["x"] + box["width"] / 2 - 650) < 2, box
    pg.keyboard.press("Escape")
    assert until(pg, "!document.getElementById('settings').open")
    assert pg.locator("#reader-format").is_hidden(), "with no story open, nothing to display: the theme is in Settings"
    assert pg.problems == []


@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_wcag(browser, scheme):
    from axe_playwright_python.sync_playwright import Axe
    tags = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]}}
    [story] = with_upshot()
    pg = open_site(browser, audio={story: timed(32)}, viewport={"width": 412, "height": 915}, has_touch=True, is_mobile=True, color_scheme=scheme)
    def violations():
        return [(v["id"], v["nodes"][0]["html"][:80]) for v in Axe().run(pg, options=tags).response["violations"]]
    assert violations() == []
    # Every control on a phone is at least 44px. The info button reaches it through ::after, which a rect can't see.
    small = """() => [...document.querySelectorAll('a, button, input')].filter(e => e.id !== 'info').map(e => [e, e.getBoundingClientRect()])
        .filter(([, r]) => r.width && r.height && (r.width < 44 || r.height < 44)).map(([e, r]) => `${e.id || e.className} ${r.width}x${r.height}`)"""
    assert pg.evaluate(small) == []
    pg.tap("#list-back")  # the topics, which phones open on
    pg.wait_for_function("() => !document.getAnimations().length")  # once the pages and header have settled, as a reader sees them
    assert violations() == [] and pg.evaluate(small) == []
    pg.tap("#menu-btn")  # Settings, from the topics
    pg.wait_for_function("() => document.getElementById('settings').open && !document.getElementById('settings').getAnimations().length")
    assert violations() == [] and pg.evaluate(small) == []
    pg.tap("#settings-nav [data-st-go='topics']")  # a section, with its switches
    pg.wait_for_function("() => !document.getAnimations().length")  # slid in and its title faded in: a check mid-fade sees half-transparent text
    assert violations() == [] and pg.evaluate(small) == []
    pg.keyboard.press("Escape"); pg.keyboard.press("Escape")
    assert until(pg, "!document.getElementById('settings').open")
    pg.evaluate("u => openReader(items.find(i => i.url === u))", story)  # a story, being listened to
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.locator("#reader-listen").wait_for()
    pg.tap("#reader-listen")
    pg.locator("#listen-bar").wait_for()
    pg.wait_for_function("() => !document.getAnimations().length")
    assert violations() == [] and pg.evaluate(small) == []
    assert pg.problems == []


def test_reader_and_frame_relay_run_under_csp(browser):
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    card, title = first_card(pg)
    card.click()
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    assert frame.locator("h1").inner_text() == title
    assert frame.locator("h1 a").get_attribute("href") == card.get_attribute("href")
    article = frame.locator("p", has_text="of the stub article")  # the article's own; a story can bring more (an exploited flaw's note)
    article.nth(29).wait_for()  # the card shows first, then the article replaces it
    assert article.count() == 30
    # Escape pressed inside the article only reaches the page through the frame's relay script,
    # so closing proves the CSP lets that hashed script run.
    frame.locator("p").first.click()
    pg.keyboard.press("Escape")
    wait_until_closed(pg)
    assert pg.problems == []


def test_the_search_bar_and_slash_open_the_palette(browser):
    for opener in ("click", "slash"):
        pg = browser.new_context(viewport={"width": 1300, "height": 900}).new_page()
        pg.goto(URL)
        enter_list(pg)
        pg.click("#search") if opener == "click" else pg.keyboard.press("/")
        pg.locator("#palette").wait_for()
        assert pg.evaluate("document.getElementById('palette').matches(':modal')")  # native: Esc and the phone's back button close it
        assert pg.evaluate("document.activeElement.id") == "palette-q"
        pg.keyboard.type("openai")
        assert pg.locator("#palette-list li[data-n]").count() > 0
        pg.keyboard.press("Escape")
        pg.locator("#palette").wait_for(state="hidden")
        pg.wait_for_timeout(200)
        assert pg.locator("#palette").is_hidden()  # closing doesn't bounce focus back into the bar and reopen it
    ph = browser.new_context(viewport={"width": 412, "height": 800}, is_mobile=True, has_touch=True).new_page()
    ph.goto(URL)
    enter_list(ph)
    box = ph.locator("#search-btn").bounding_box()  # in the header on phones, beside the menu
    assert box["width"] == 44 and box["height"] == 44 and box["y"] + 44 <= 52
    # A keyboard's / still opens the palette on a phone: a page of its own, Cancel beside the field (no Esc key here).
    ph.keyboard.press("/")
    ph.locator("#palette").wait_for()
    assert ph.locator("#palette").bounding_box() == {"x": 0, "y": 0, "width": 412, "height": 800}
    cancel = ph.locator("#palette-close")
    box = cancel.bounding_box()
    assert cancel.inner_text() == "Cancel" and box["x"] + box["width"] == 412 and box["y"] == 0 and box["height"] == 52
    ph.locator("#palette-q").fill(ph.evaluate("items[0].title.split(' ')[0]"))
    row = ph.locator('#palette-list li[aria-selected="true"]')  # rows like the list's; none looks tapped before it is
    assert row.locator(".src-icon").count() == 1 and row.locator(".dot").count() == 0
    assert row.evaluate("e => getComputedStyle(e).backgroundColor") == "rgba(0, 0, 0, 0)"
    cancel.tap()
    ph.locator("#palette").wait_for(state="hidden")


def test_phone_search_narrows_the_list_in_place(browser):
    """As in Feedbin: the header's search opens a drawer under it, and typing narrows the list itself, within the list
    showing (the chip) or, with the chip removed, across every story. Back closes it, and the list comes back as it was."""
    ph = open_site(browser, viewport={"width": 412, "height": 800}, is_mobile=True, has_touch=True)
    ph.wait_for_selector("a.card", state="attached")
    ph.evaluate("document.querySelector(\"#filters [data-f='security']\").click()")
    ph.wait_for_selector("a.card")
    cards = lambda: ph.locator("a.card").count()
    before = cards()
    ph.tap("#search-btn")
    drawer = ph.locator("#search-drawer")
    assert until(ph, "!document.getAnimations().some(a => a instanceof CSSTransition)"), "the drawer settles"
    assert ph.evaluate("document.body.classList.contains('searching')") and ph.locator("#palette").is_hidden()
    assert drawer.bounding_box()["y"] == 52 and ph.evaluate("document.activeElement.id") == "search-q"
    assert ph.locator("#search-chip").is_visible() and ph.inner_text("#chip-name") == "Security" and ph.locator(".sd-ico").is_hidden()
    assert ph.get_attribute("#search-btn", "aria-expanded") == "true"
    # In Security: only its stories that match, every one (read or not), titles marked.
    word = "patch"
    want = ph.evaluate("w => items.filter(i => inList(i, 'security') && searchHit(i, w)).length", word)
    ph.locator("#search-q").type(word)
    assert cards() == min(want, ph.evaluate("PAGE")) and want > 0
    assert ph.locator("a.card .card-title mark").count() >= 1
    # The chip's ✕: every story.
    ph.tap("#search-chip")
    assert ph.locator("#search-chip").is_hidden() and ph.locator(".sd-ico").is_visible()
    every = ph.evaluate("w => items.filter(i => searchHit(i, w)).length", word)
    assert cards() == min(every, ph.evaluate("PAGE")) and every >= want
    # A story opened from the results, then back: still searching, on the same results.
    ph.locator("a.card").first.tap()
    assert until(ph, "document.body.classList.contains('reading')")
    ph.go_back()
    wait_until_closed(ph)
    assert ph.evaluate("document.body.classList.contains('searching')") and ph.input_value("#search-q") == word
    # Back again closes it: the list as it was, still in Security.
    ph.go_back()
    assert until(ph, "!document.body.classList.contains('searching')")
    assert ph.input_value("#search-q") == "" and cards() == before and not ph.evaluate("document.body.classList.contains('home')")
    assert ph.inner_text("#list-name") == "Security"
    # Nothing matches in Security: say so, with a way to search everything; Backspace in an empty field removes the chip too.
    ph.tap("#search-btn")
    ph.locator("#search-q").type("zqxjv")
    assert "No stories match" in ph.inner_text("#items")
    ph.tap(".search-all")
    assert ph.locator("#search-chip").is_hidden()
    ph.tap("#search-btn")  # the icon again closes it
    assert until(ph, "!document.body.classList.contains('searching')") and cards() == before
    ph.tap("#search-btn")
    ph.keyboard.press("Backspace")
    assert ph.locator("#search-chip").is_hidden()
    # The chevron while searching leaves the list, not just the search.
    ph.tap("#list-back")
    assert until(ph, "document.body.classList.contains('home') && !document.body.classList.contains('searching')")
    assert ph.problems == []


def test_share_icon_matches_the_device(browser):
    desktop = browser.new_context(viewport={"width": 1300, "height": 900}).new_page()
    desktop.goto(URL)
    enter_list(desktop)
    assert desktop.locator("#reader-send .send-apple").evaluate("e => getComputedStyle(e).display") == "block"  # the box and arrow, not a link icon
    mac = browser.new_context(viewport={"width": 1300, "height": 900})
    mac.add_init_script("navigator.share = () => Promise.resolve();")  # a desktop browser with a share sheet uses it
    mp = mac.new_page()
    mp.goto(URL)
    enter_list(mp)
    assert mp.locator("#reader-send .send-apple").evaluate("e => getComputedStyle(e).display") == "block"
    for ua, kind in (("Mozilla/5.0 (Linux; Android 16; Pixel 9 Pro) AppleWebKit/537.36 Chrome/131 Mobile Safari/537.36", "android"),
                     ("Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) AppleWebKit/605.1.15 Version/19.0 Mobile/15E148 Safari/604.1", "apple")):
        ctx = browser.new_context(viewport={"width": 412, "height": 800}, is_mobile=True, has_touch=True, user_agent=ua)
        ctx.add_init_script("navigator.share = () => Promise.resolve();")
        pg = ctx.new_page()
        pg.goto(URL)
        enter_list(pg)
        assert pg.locator(f"#reader-send .send-{kind}").evaluate("e => getComputedStyle(e).display") == "block", ua


def test_share_survives_ad_blockers_social_lists(browser):
    # Ad blockers' social lists hide share widgets by name and by link address, which removed the whole button.
    pg = browser.new_context(viewport={"width": 1300, "height": 900}).new_page()
    pg.goto(URL)
    enter_list(pg)
    named = pg.evaluate("[...document.querySelectorAll('[id*=share], [class*=share]')].map(e => e.id || e.className)")
    assert named == [], named
    links = pg.evaluate("[...document.querySelectorAll('#send-pop a, #reader-send a')].length")
    assert links == 0


def test_back_to_top_survives_annoyance_lists(browser):
    # Fanboy's Annoyance list (in Brave and uBlock) hides any element named "Back to top", which took the phone's Top button away.
    pg = open_site(browser, viewport={"width": 390, "height": 800}, has_touch=True, is_mobile=True)
    hidden = ['[aria-label="Back to top"]', '[title="Back to Top"]', '[title="Back to top"]', '[title="Go to Top"]', '#back-to-top', '#BackToTop']
    assert pg.evaluate("s => s.filter(q => document.querySelector(q))", hidden) == []
    assert pg.locator("#bar-top").is_visible()


def test_palette_lists_every_match(browser):
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    total = pg.evaluate("fetch('/data.json').then(r => r.json()).then(d => d.items.length)")
    pg.keyboard.press("/")
    pg.locator("#palette").wait_for()
    # Nothing typed, nothing read yet: the newest five, not the whole feed again.
    assert pg.inner_text(".palette-head") == "LATEST" and pg.locator("#palette-list li[data-n]").count() == 5 < total
    assert pg.locator("#palette-list .p-title").first.inner_text() == pg.evaluate("items[0].title")
    word = pg.evaluate("fetch('/data.json').then(r => r.json()).then(d => d.items.filter(i => i.category === 'ai').length)")
    pg.keyboard.type("a")  # a broad query, matching well over the old cap of 30
    shown = pg.locator("#palette-list li[data-n]").count()
    expected = pg.evaluate("items.filter(i => searchHit(i, 'a')).length")  # the panel lists what search matches, uncapped
    assert shown == expected and shown > 30, (shown, expected, word)


def test_search_palette(browser):
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    _, title = first_card(pg)
    pg.keyboard.press("Control+K")
    assert pg.locator("#palette").is_visible()
    pg.keyboard.type(title.split()[0])
    assert pg.locator("#palette-list li[data-n]").count() > 0
    pg.keyboard.press("Enter")
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    assert reading(pg) and pg.locator("#palette").is_hidden()
    assert pg.problems == []


def test_swipe_back_on_a_phone(browser):
    pg = open_site(browser, viewport={"width": 412, "height": 915}, has_touch=True, is_mobile=True)
    card, _ = first_card(pg)
    card.scroll_into_view_if_needed()
    pg.wait_for_timeout(300)
    card.tap()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.frame_locator("#reader-body iframe:not(.loading)").locator("p").nth(29).wait_for()  # the article, not the card before it
    # Wait for the slide-in to finish: until then the touch lands on the (inert) feed behind it.
    for _ in range(50):
        if pg.evaluate("new DOMMatrix(getComputedStyle(document.getElementById('reader')).transform).m41") == 0:
            break
        pg.wait_for_timeout(100)
    # Open, the story's bar has taken the header's place: it sits still at the top while the story slides, and crossfades.
    bar = "() => [Math.round(document.querySelector('.reader-bar').getBoundingClientRect().left), +getComputedStyle(document.querySelector('.reader-bar')).opacity, +getComputedStyle(document.querySelector('header')).opacity]"
    assert pg.evaluate(bar)[1:] == [1, 0] and pg.evaluate(bar)[0] <= 1
    pg.evaluate("window.__tw = []; addEventListener('message', e => __tw.push(e.data && e.data.tw))")
    cdp = pg.context.new_cdp_session(pg)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": 80, "y": 600}]})
    for k in range(1, 13):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": 80 + 22 * k, "y": 602}]})
        pg.wait_for_timeout(16)
        if k == 5:  # partway: the bar holds still under the finger, half faded into the list's header
            left, shown, header = pg.evaluate(bar)
            assert left <= 1 and 0 < shown < 1 and 0 < header < 1 and abs(shown + header - 1) < 0.05
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    wait_until_closed(pg)
    assert pg.evaluate("!document.querySelector('a.card:focus')")  # no focus ring on the row after a swipe
    # A swipe the other way, across the list, brings the story back, as in Feedbin.
    url = card.get_attribute("href")
    pg.wait_for_timeout(400)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": 360, "y": 500}]})
    for k in range(1, 9):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": 360 - 30 * k, "y": 504}]})
        pg.wait_for_timeout(16)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    pg.wait_for_function("u => readerFor === u", arg=url)
    assert reading(pg)
    assert pg.problems == []


def test_search_highlight_never_splits_an_entity(browser):
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    assert pg.evaluate("highlight(\"Tom & Jerry's\", 'm')") == "To<mark>m</mark> &amp; Jerry&#39;s"  # not &a<mark>m</mark>p;
    assert pg.evaluate("highlight('a.b', '.')") == "a<mark>.</mark>b"  # the query is literal, not a pattern
    assert pg.problems == []


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_selected_search_result_keeps_its_highlight(browser, scheme):
    # The selected row is tinted with the highlight's own color; the match on it needs a stronger one to show.
    pg = open_site(browser, viewport={"width": 1300, "height": 900}, color_scheme=scheme)
    pg.keyboard.press("/")
    pg.locator("#palette-q").fill(pg.evaluate("items[0].title.split(' ')[0]"))
    row = pg.locator('#palette-list li[aria-selected="true"]')
    bg = lambda loc: loc.evaluate("e => getComputedStyle(e).backgroundColor")
    assert row.locator("mark").count() >= 1 and bg(row.locator("mark").first) != bg(row)
    assert pg.problems == []


def test_page_keys_stay_out_of_the_open_search_panel(browser):
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    pg.locator("a.card").first.click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    url = pg.url
    pg.keyboard.press("Control+k")
    pg.locator("#palette").wait_for()
    pg.locator(".palette-foot").click()  # focus leaves the input for the dialog itself
    pg.keyboard.press("j")
    assert pg.url == url  # the reader behind didn't move
    pg.keyboard.press("Escape")
    pg.locator("#palette").wait_for(state="hidden")
    assert reading(pg)  # Esc closed only the panel
    assert pg.problems == []


def test_j_does_nothing_when_the_open_story_is_filtered_out(browser):
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    pg.locator(".filter-btn", has_text="Security").click()
    pg.keyboard.press("Control+k")
    other = pg.evaluate("items.find(i => i.category !== 'security').title")
    pg.keyboard.type(other)
    pg.keyboard.press("Enter")
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    url = pg.url
    assert pg.locator("#reader-next").is_disabled()
    pg.keyboard.press("j")
    pg.wait_for_timeout(200)
    assert pg.url == url
    assert pg.problems == []


def test_closing_after_forward_doesnt_strand_a_history_entry(browser):
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    pg.locator("a.card").first.click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.go_back()
    wait_until_closed(pg)
    pg.go_forward()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.locator("#reader-close").click()
    wait_until_closed(pg)
    assert pg.evaluate("location.pathname") == "/"
    pg.go_back()  # one Back leaves, not a second copy of the feed
    assert pg.url == "about:blank"
    assert pg.problems == []


def test_reader_header_tidies_bylines_and_never_starts_blank(browser):
    ctx = browser.new_context(viewport={"width": 1300, "height": 900})
    def article(route):
        url = urllib.parse.parse_qs(urllib.parse.urlsplit(route.request.url).query)["url"][0]
        route.fulfill(content_type="application/json", body=json.dumps(
            {"url": url, "byline": "Posted on November 8, 2026\n\t\tby audra", "content": f"<p>{'word ' * 400}</p>"}))
    ctx.route("**/api/read?*", article)
    pg = ctx.new_page()
    pg.goto(URL)
    enter_list(pg)
    icons = pg.evaluate("[...icons]")
    no_icon = pg.evaluate("p => items.find(i => !p.includes(iconSlug(i.publisher)))?.url", icons)
    with_icon = pg.evaluate("p => items.find(i => p.includes(iconSlug(i.publisher)))?.url", icons)
    for url, mono in ((no_icon, True), (with_icon, False)):
        if not url:
            continue
        pg.evaluate("u => openReader(items.find(i => i.url === u))", url)
        frame = pg.frame_locator("#reader-body iframe:not(.loading)")
        frame.locator(".meta", has_text="by audra").wait_for()
        assert "Posted" not in frame.locator(".meta").inner_text()  # the byline's own date is dropped
        assert pg.locator("#reader-mono").is_visible() == mono and pg.locator("#reader-icon").is_visible() != mono
        if mono:
            assert len(pg.locator("#reader-mono").inner_text()) == 1


def test_essentials_say_which_days_and_updated_sits_on_the_feed(browser):
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    assert re.fullmatch(r"[A-Z][a-z]{2} \d{1,2}\s–\s(\d{1,2}|[A-Z][a-z]{2} \d{1,2})", pg.evaluate("weekRange(weekly)"))
    assert re.fullmatch(r"Nov 3\s–\s9", pg.evaluate("weekRange({window_start: '2026-11-03', window_end: '2026-11-09'})"))  # thin spaces in some engines
    assert re.fullmatch(r"Oct 29\s–\sNov 4", pg.evaluate("weekRange({window_start: '2026-10-29', window_end: '2026-11-04'})"))
    assert pg.locator(".side-foot #updated").count() == 1
    pg.locator(".filter-btn", has_text="Security").click()  # a redraw keeps it filled in
    assert re.fullmatch(r"Updated (just now|\d+[mhd] ago)", pg.inner_text(".side-foot #updated"))
    foot, bar = pg.locator(".side-foot").bounding_box(), pg.locator("#list-bar").bounding_box()
    assert foot["width"] > 100 and abs(foot["y"] + foot["height"] - bar["y"]) < 2  # shown, right above the toolbar
    assert pg.problems == []


def test_palette_opens_on_what_you_read_last(browser):
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    titles = pg.evaluate("items.slice(2, 5).map(i => i.title)")
    for n in (2, 3, 4):  # read three stories, oldest first
        pg.evaluate("n => openReader(items[n])", n)
        pg.wait_for_selector("#reader-body iframe:not(.loading)")
        pg.keyboard.press("Escape")
        wait_until_closed(pg)
    pg.keyboard.press("/")
    pg.locator("#palette").wait_for()
    assert pg.inner_text(".palette-head") == "RECENTLY READ"
    assert pg.locator("#palette-list .p-title").all_inner_texts() == titles[::-1]  # most recent first
    pg.keyboard.press("Escape")
    pg.evaluate("openReader(items[2])")  # reading one again moves it to the top
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.keyboard.press("Escape")
    wait_until_closed(pg)
    pg.keyboard.press("/")
    pg.locator("#palette").wait_for()
    assert pg.locator("#palette-list .p-title").first.inner_text() == titles[0]
    pg.keyboard.press("Enter")  # the first entry is selected, so Enter opens it
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    assert pg.evaluate("readerFor") == pg.evaluate("items[2].url")
    assert pg.problems == []


def test_wide_screens_dock_the_reader_beside_the_list(browser):
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    reader, backdrop = pg.locator("#reader"), pg.locator("#reader-backdrop")
    # Docked before anything opens: an empty pane that says what it's for, no backdrop, a live list, and no bar to mark off.
    assert reader.is_visible() and backdrop.is_hidden()
    rule = "getComputedStyle(document.querySelector('.reader-bar')).borderBottomColor"
    assert pg.evaluate(rule) == "rgba(0, 0, 0, 0)"
    assert pg.evaluate("getComputedStyle(document.getElementById('reader-body'), '::before').maskImage").startswith('url("data:image/svg+xml')  # the site's mark, faint
    side, items, pane = (pg.locator(s).bounding_box() for s in (".side", "#items", "#reader"))
    assert side["x"] + side["width"] <= items["x"] and items["x"] + items["width"] <= pane["x"] + 1 and pane["x"] + pane["width"] <= 1440
    cards = pg.locator("a.card")
    cards.nth(1).click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    assert reading(pg) and backdrop.is_hidden() and pg.evaluate(rule) != "rgba(0, 0, 0, 0)"  # the bar's line comes with the story
    assert not pg.evaluate("document.getElementById('items').inert") and reader.get_attribute("aria-modal") == "false"
    assert cards.nth(1).get_attribute("aria-current") == "true" and pg.locator("a.card[aria-current]").count() == 1
    ink = "n => getComputedStyle(document.querySelectorAll('a.card')[n].querySelector('.card-title')).color"
    assert "read" in cards.nth(1).get_attribute("class") and pg.evaluate(ink, 1) == pg.evaluate(ink, 2)  # the open story's title stays as dark as an unread one
    assert pg.evaluate("document.activeElement.closest('#reader')") is None  # focus stays in the list, so j/k work there
    # The list still takes clicks and scrolls while an article is open, and j moves through it.
    cards.nth(3).click()
    pg.locator("a.card").nth(3).and_(pg.locator("[aria-current='true']")).wait_for()
    second = pg.evaluate("readerFor")
    pg.keyboard.press("j")
    pg.wait_for_function("u => readerFor && readerFor !== u", arg=second)
    assert pg.evaluate("shown.findIndex(i => i.url === readerFor)") == 4
    assert pg.locator("a.card").nth(4).get_attribute("aria-current") == "true"
    pg.keyboard.press("Escape")
    wait_until_closed(pg)
    pg.locator("#reader-body iframe").first.wait_for(state="detached")  # cleared at once: nothing slides out
    assert pg.locator("a.card[aria-current]").count() == 0
    assert pg.problems == []


def test_resizing_to_a_wide_screen_frees_the_list(browser):
    pg = open_site(browser, viewport={"width": 600, "height": 800})
    pg.locator("a.card").first.click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    assert pg.evaluate("document.getElementById('items').inert")  # sliding over the list: the list waits
    pg.set_viewport_size({"width": 1440, "height": 900})
    pg.wait_for_function("() => !document.getElementById('items').inert")
    assert pg.locator("#reader-backdrop").is_hidden()
    pg.set_viewport_size({"width": 1100, "height": 800})  # a laptop docks the reader too, as Feedbin does
    pg.wait_for_function("() => !document.getElementById('items').inert")
    pg.set_viewport_size({"width": 900, "height": 800})  # a small window docks it too, beside the list
    pg.wait_for_function("() => !document.getElementById('items').inert")
    pg.set_viewport_size({"width": 600, "height": 800})
    pg.wait_for_function("() => document.getElementById('items').inert")
    assert pg.problems == []


def test_narrowing_the_window_doesnt_fling_a_closed_reader(browser):
    # Docked, a story opened then closed by picking a topic; zooming in (or narrowing) past the breakpoint used to slide
    # the closed panel across the screen, since the overlay's closed state is off to the right.
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    pg.locator("a.card").first.click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.locator("#filters [data-f='all']").click()
    wait_until_closed(pg)
    pg.set_viewport_size({"width": 600, "height": 800})
    pg.wait_for_timeout(50)  # mid-slide, if there were one
    assert pg.evaluate("getComputedStyle(document.getElementById('reader')).visibility") == "hidden"
    assert pg.evaluate("document.getElementById('reader').getAnimations().length") == 0
    assert pg.problems == []


def test_mid_width_docks_the_reader_and_pages_topics_and_list(browser):
    # Between phone and three columns, as in Feedbin: the reader stays docked, and the topics and the list are two pages of one
    # left pane, scrolled sideways.
    pg = open_site(browser, viewport={"width": 900, "height": 800})
    shell = "document.querySelector('.shell')"
    box = lambda s: pg.locator(s).bounding_box()
    pg.wait_for_function(f"() => {shell}.scrollLeft > 0")  # opens on the stories
    assert pg.locator("#reader").is_visible() and pg.locator("#reader-backdrop").is_hidden()
    assert box("#col")["x"] == 0 and box("#reader")["x"] == 360 and box(".side")["x"] < 0
    assert pg.locator("#resize-side").is_hidden() and pg.locator("#resize-list").is_hidden()  # no columns to resize
    pg.locator("a.card").nth(1).click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    assert box("#col")["x"] == 0 and box("#reader")["x"] == 360  # the list stays beside the story
    assert not pg.evaluate("document.getElementById('items').inert") and pg.get_attribute("#reader", "aria-modal") == "false"
    pg.mouse.move(180, 400)  # over the list, not the scrollbar: a sideways swipe there pages back to the topics
    pg.mouse.wheel(-400, 0)
    pg.wait_for_function("() => document.querySelector('.side').getBoundingClientRect().left === 0")
    pg.locator("#filters [data-f='security']").click()
    pg.wait_for_function("() => document.getElementById('col').getBoundingClientRect().left === 0")  # slides to its list
    assert pg.evaluate("shown.every(i => cat(i.category) === 'security')")
    # The narrow end: the pane gives way so the article keeps 360px.
    pg.set_viewport_size({"width": 641, "height": 800})
    pane, reader = box("#col"), box("#reader")
    assert pane["width"] >= 280 and reader["width"] >= 360 and abs(reader["x"] - pane["width"]) <= 1
    assert pg.problems == []


def test_the_reader_marks_a_story_unread_and_read_again(browser):
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    card = pg.locator("a.card").nth(1)
    url = card.get_attribute("href")
    assert card.locator(".card-meta").inner_text().count("min") == 0  # reading time lives in the reader now
    card.click()
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    frame.locator(".meta", has_text="min read").wait_for()
    btn = pg.locator("#reader-unread")
    assert "read" in card.get_attribute("class").split() and btn.get_attribute("aria-label") == "Mark as unread"
    btn.click()
    assert "read" not in card.get_attribute("class").split() and btn.get_attribute("aria-label") == "Mark as read"
    assert not pg.evaluate("u => readSet.has(u)", url) and pg.inner_text("#status") == "Marked as unread"
    pg.keyboard.press("m")  # the shortcut toggles it back
    assert "read" in card.get_attribute("class").split() and pg.evaluate("u => readSet.has(u)", url)
    # The reader's bar keeps four story buttons (Listen joins them for a story with audio); the theme and full screen are in its Format menu.
    assert pg.locator(".reader-bar .icon-btn:visible").count() == 5  # with Close
    assert pg.evaluate("document.querySelector('.reader-bar .format-wrap').previousElementSibling.id") == "reader-unread", "display options last"
    assert pg.locator("#menu-btn").is_visible()
    assert pg.problems == []


def with_upshot(count=1):
    """The newest stories with an upshot, so their pages have the upshot block: headline, upshot, then the stub article's
    30 paragraphs. Newest, so they're in the first page of the list."""
    data = json.load(urllib.request.urlopen(URL + "/data.json"))
    return [i["url"] for i in sorted(data["items"], key=lambda i: i.get("published") or i["date"], reverse=True) if i.get("tldr")][:count]


def playing(pg):
    return pg.evaluate("!player.paused")


def test_listen_plays_the_storys_audio(browser):
    """The headphones play the story's audio, marking the block playing from its timings: the headline, the upshot, then
    each paragraph. Play and pause, skipping a block either way, a click on a paragraph and the speed all move the audio,
    and it stops with the story."""
    [url] = with_upshot()
    pg = open_site(browser, audio={url: timed(32)}, viewport={"width": 1440, "height": 900})
    title = pg.evaluate("u => items.find(i => i.url === u).title", url)
    pg.locator(f"a.card[href='{url}']").click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    bar, said, btn = pg.locator("#listen-bar"), frame.locator(".said"), pg.locator("#reader-listen")
    btn.wait_for()  # once its timings are in
    assert bar.is_hidden() and btn.get_attribute("aria-pressed") == "false"

    btn.click()
    assert until(pg, "!player.paused"), "plays from the tap"
    assert pg.evaluate("player.src").endswith(f"{hashlib.sha256(url.encode()).hexdigest()}-1.m4a")
    assert bar.is_visible() and btn.get_attribute("aria-pressed") == "true"
    assert until(pg, "t => document.getElementById('listen-what').textContent === t", title) and said.inner_text() == title
    assert re.fullmatch(r"1 min left", pg.inner_text("#listen-left")), pg.inner_text("#listen-left")  # 64 seconds
    assert pg.is_disabled("#listen-prev") and pg.get_attribute("#listen-play", "aria-label") == "Pause"

    pg.evaluate("player.currentTime = 2.5")  # into the upshot's two seconds
    assert until(pg, "document.getElementById('listen-what').textContent === 'The upshot'") and said.evaluate("n => n.matches('.todo')")
    pg.evaluate("player.currentTime = 10.5")  # block 5: the fourth paragraph, still under the story's title
    assert until(pg, "t => document.getElementById('listen-what').textContent === t", title) and said.inner_text().startswith("Paragraph 3 ")

    pg.click("#listen-next")  # a block on: to its start
    assert until(pg, "player.currentTime >= 12 && player.currentTime < 12.5") and said.inner_text().startswith("Paragraph 4 ")
    pg.click("#listen-prev")
    assert until(pg, "player.currentTime >= 10 && player.currentTime < 10.5") and said.inner_text().startswith("Paragraph 3 ")
    frame.locator("p", has_text="Paragraph 20 ").click()  # a click on a paragraph plays from it, and scrolls it into view
    assert until(pg, "player.currentTime >= 44 && player.currentTime < 44.5") and said.inner_text().startswith("Paragraph 20 ")

    pg.click("#listen-play")  # pause and play again, where it was
    assert until(pg, "player.paused && document.getElementById('listen-play').ariaLabel === 'Play'")
    at = pg.evaluate("player.currentTime")
    pg.click("#listen-play")
    assert until(pg, "!player.paused") and pg.evaluate("player.currentTime") >= at

    rates = pg.locator("#listen-rates")
    pg.click("#listen-rate")  # the speeds open above their button, the one playing checked
    assert rates.is_visible() and rates.locator("[aria-pressed='true']").inner_text() == "1×"
    box, btn_box = rates.bounding_box(), pg.locator("#listen-rate").bounding_box()
    assert box["y"] + box["height"] <= btn_box["y"] and abs(box["x"] + box["width"] - btn_box["x"] - btn_box["width"]) < 1
    pg.keyboard.press("Escape")  # Esc closes them, not the story
    assert rates.is_hidden() and bar.is_visible()
    pg.click("#listen-rate")
    rates.locator("[data-rate='1.5']").click()  # straight to a speed, at once and for next time
    assert rates.is_hidden() and pg.inner_text("#listen-rate") == "1.5×" and pg.evaluate("player.playbackRate") == 1.5
    assert pg.evaluate("localStorage.getItem('listenRate')") == "1.5"
    assert rates.locator("[aria-pressed='true']").get_attribute("data-rate") == "1.5"
    # The open story's audio can be unknown while this plays on (j, with the next story's fonts still loading): it keeps its own timings.
    pg.evaluate("{ const h = heard; heard = null; player.dispatchEvent(new Event('timeupdate')); heard = h; }")

    pg.keyboard.press("l")  # l stops (from the article, where the click left focus: it arrives as a message)
    assert until(pg, "document.getElementById('listen-bar').hidden") and playing(pg) is False
    said.wait_for(state="detached")  # the mark goes too
    pg.evaluate("player.play()")  # a media key or the lock screen's Play after Stop
    pg.wait_for_timeout(500)
    assert pg.evaluate("player.paused") and bar.is_hidden(), "no audio without its bar"
    pg.keyboard.press("l")  # and plays again where it stopped, a few seconds back (test_listen_resumes_where_it_stopped)
    assert until(pg, "!player.paused") and pg.evaluate("player.currentTime") > 30
    pg.keyboard.press("j")  # another story stops it, and has no audio, so no button
    assert until(pg, "player.paused && document.getElementById('listen-bar').hidden")
    assert until(pg, "document.getElementById('reader-listen').hidden")
    pg.keyboard.press("k")
    btn.wait_for()
    btn.click()
    assert until(pg, "!player.paused")
    pg.keyboard.press("Escape")  # and so does closing it
    wait_until_closed(pg)
    assert playing(pg) is False and bar.is_hidden()
    assert pg.problems == []


def test_on_a_phone_the_player_takes_the_story_arrows_place(browser):
    """A phone has one bar at the reader's foot: the story arrows, or the player while Listen is on."""
    [url] = with_upshot()
    pg = open_site(browser, audio={url: timed(32)}, viewport={"width": 390, "height": 844})
    enter_list(pg)
    pg.locator(f"a.card[href='{url}']").click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    nav, bar = pg.locator(".reader-nav"), pg.locator("#listen-bar")
    pg.locator("#reader-listen").click()
    bar.wait_for()
    assert nav.is_hidden()
    pg.click("#listen-stop")
    bar.wait_for(state="hidden")
    assert nav.is_visible()
    assert pg.problems == []


def test_a_cve_pages_labels_never_start_or_end_a_line_with_a_dot(browser):
    """Each label carries the dot before it, and the one a wrapped line would start with is clipped away."""
    pg, _, _ = open_cve_site(browser, viewport={"width": 320, "height": 800})
    pg.evaluate(f"openCve('{CVE_ID}')")
    pg.locator(".cve-timeline li").first.wait_for()
    rows = pg.evaluate("""() => { const edge = document.querySelector('.cve-page h1').getBoundingClientRect().left;
      return [...document.querySelectorAll('.labels .lg')].map(g => { const r = g.getBoundingClientRect(), d = g.querySelector('.sep')?.getBoundingClientRect();
        return { top: Math.round(r.top), text: Math.round(g.querySelector('.lab').getBoundingClientRect().left - edge), dot: d ? Math.round(d.right - edge) : null }; }); }""")
    starts = [r for k, r in enumerate(rows) if not k or r["top"] - rows[k - 1]["top"] > 5]  # each line's first label
    assert len(starts) > 1, rows  # narrow enough to wrap
    assert all(r["text"] == 0 and (r["dot"] or 0) <= 0 for r in starts), rows  # flush with the heading, its dot clipped away
    assert pg.problems == []


def test_a_short_laptop_window_keeps_the_sidebar_whole(browser):
    """At a laptop's width "The Weekly Upshot" fits beside its count, and when the topics outgrow a short window the
    Updated line stays whole above the toolbar instead of sliding half under it."""
    pg = open_site(browser, viewport={"width": 1100, "height": 600})
    assert pg.evaluate("(n => n.scrollWidth <= n.clientWidth)(document.querySelector('#filters [data-f=weekly] .f-name'))")
    assert pg.evaluate("(s => s.scrollHeight > s.clientHeight)(document.querySelector('.side'))")  # short enough to scroll
    foot, bar = pg.locator(".side-foot").bounding_box(), pg.locator("#list-bar").bounding_box()
    assert abs(foot["y"] + foot["height"] - bar["y"]) < 2
    assert pg.problems == []


def test_listen_resumes_where_it_stopped(browser):
    """Stopped partway, a story's audio starts again three seconds before where it stopped, after a reload too; heard to
    the end, or stopped in its first seconds, it starts from the top."""
    [url] = with_upshot()
    pg = open_site(browser, audio={url: timed(32)}, viewport={"width": 1440, "height": 900})
    pg.locator(f"a.card[href='{url}']").click()
    btn = pg.locator("#reader-listen")
    btn.wait_for()
    btn.click()
    assert until(pg, "!player.paused")
    pg.evaluate("player.currentTime = 40")
    pg.click("#listen-stop")
    assert until(pg, "player.paused") and pg.evaluate("u => JSON.parse(localStorage.getItem('heardAt'))[u]", url) == 40
    pg.reload()
    enter_list(pg)
    pg.locator(f"a.card[href='{url}']").click()
    btn.wait_for()
    btn.click()
    assert until(pg, "!player.paused && player.currentTime >= 37 && player.currentTime < 39"), pg.evaluate("player.currentTime")
    pg.evaluate("player.currentTime = 63.5")  # to the end: done with, so the next listen starts over
    assert until(pg, "document.getElementById('listen-bar').hidden")
    assert pg.evaluate("u => (JSON.parse(localStorage.getItem('heardAt')) || {})[u]", url) is None
    btn.click()
    assert until(pg, "!player.paused") and pg.evaluate("player.currentTime") < 2
    pg.click("#listen-stop")  # in its first seconds: nothing kept
    assert pg.evaluate("u => (JSON.parse(localStorage.getItem('heardAt')) || {})[u]", url) is None
    assert pg.problems == []


def test_reader_opens_a_story_where_it_was_left(browser):
    """A story scrolled partway opens again at the paragraph that was at the top of the view, after a reload too. Scrolled
    back to the top, it opens at the top; a story never scrolled opens at the top."""
    pg = open_site(browser, viewport={"width": 1300, "height": 700})
    urls = pg.evaluate("shown.slice(0, 2).map(i => i.url)")
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    left = "u => (JSON.parse(localStorage.getItem('readAt')) || {})[u]"

    def open_story(u):
        pg.locator(f'a.card[href="{u}"]').click()
        pg.wait_for_selector("#reader-body iframe:not(.loading)")

    def opens_at_paragraph_10():  # the first paragraph still in view, once the frame has had the page's message
        first = "m => [...m.querySelectorAll('p')].find(p => p.getBoundingClientRect().bottom > 0)?.textContent || ''"
        for _ in range(30):
            if frame.locator("main").evaluate(first).startswith("Paragraph 10 "):
                return True
            pg.wait_for_timeout(100)
        return False

    open_story(urls[0])
    frame.locator("main p", has_text="Paragraph 10 ").evaluate("p => p.scrollIntoView({ block: 'start' })")
    assert until(pg, left, urls[0]), "noted once scrolling stops"
    open_story(urls[1])
    pg.wait_for_timeout(500)
    assert frame_scroll(pg) == 0, "another story opens at its top"
    open_story(urls[0])
    assert opens_at_paragraph_10()
    pg.reload()
    enter_list(pg)
    open_story(urls[0])
    assert opens_at_paragraph_10(), "after a reload"
    frame.locator("main").evaluate("() => scrollTo(0, 0)")
    assert until(pg, f"u => !({left})(u)", urls[0]), "back at the top: nothing to resume"
    assert pg.problems == []


def test_a_phone_reload_in_a_list_never_shows_the_topics(browser):
    """A reload in a list starts on the list, named, before the stories arrive; one on the topics stays there."""
    pg = open_site(browser, viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    to_topics(pg)
    pg.tap("#filters [data-f='security']")
    pg.wait_for_selector("a.card")
    held = []
    pg.route("**/data.json*", lambda r: held.append(r))  # the stories wait, so the page is drawn without them
    pg.reload(wait_until="domcontentloaded")
    assert not pg.evaluate("document.body.classList.contains('home')"), "the list, not the topics, while the stories load"
    assert until(pg, "document.getElementById('list-label').textContent === 'Security'"), "named as it was, never All first"
    for r in held:
        r.continue_()
    pg.unroute("**/data.json*")
    pg.wait_for_selector("a.card")
    assert not pg.evaluate("document.body.classList.contains('home')")
    to_topics(pg)
    pg.reload(wait_until="domcontentloaded")
    assert pg.evaluate("document.body.classList.contains('home')"), "from the topics, the topics"
    assert pg.problems == []


def test_a_link_to_a_page_never_shows_the_topics_or_the_welcome_first(browser):
    """A link to a list, story, CVE or edition opens a phone on that page's list, not the topics, before the stories
    arrive; on a computer, a first visit's link to a story leaves the empty pane blank rather than drawing the welcome."""
    pg = open_site(browser, viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    story = pg.evaluate("readPath(items[0].url)")
    held = []
    pg.route("**/data.json*", lambda r: held.append(r))
    for path in ["/?topic=security", story, "/cve/CVE-2024-0001", "/week/2026-01-05", "/about"]:
        pg.goto(URL + path, wait_until="domcontentloaded")
        assert not pg.evaluate("document.body.classList.contains('home')"), path
    pg.goto(URL + "/", wait_until="domcontentloaded")
    assert pg.evaluate("document.body.classList.contains('home')"), "the site itself opens on the topics"
    pg.unroute_all(behavior="ignoreErrors")
    desk = open_site(browser, viewport={"width": 1300, "height": 900})
    desk.evaluate("localStorage.setItem('welcome', '1')")  # a first visit
    desk.route("**/data.json*", lambda r: None)  # never arrives
    desk.goto(URL + story, wait_until="domcontentloaded")
    assert until(desk, "typeof syncIntro === 'function'"), "app.js ran"
    assert desk.evaluate("document.getElementById('pane-intro').dataset.k ?? ''") == "", "no welcome before the story"
    desk.unroute_all(behavior="ignoreErrors")


def test_listen_shows_only_for_stories_with_audio(browser):
    """No bucket, or a story the bucket's index doesn't list: no button, and no request for timings that aren't there."""
    pg = open_site(browser, patch=lambda data: data.update(audio=None), viewport={"width": 1300, "height": 900})
    first_card(pg)[0].click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    assert pg.locator("#reader-listen").is_hidden(), "no audio bucket: no Listen"
    assert pg.evaluate("audioBase") is None
    pg.context.close()
    pg = open_site(browser, audio={"https://elsewhere.test/a": timed(3)}, viewport={"width": 1300, "height": 900})
    first_card(pg)[0].click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.wait_for_timeout(300)
    assert pg.locator("#reader-listen").is_hidden()
    assert pg.context.audio_requests == ["_index.json"], "only the index: nothing asked for that it doesn't list"
    assert pg.problems == []


def test_listen_stays_put_between_voiced_stories(browser):
    """From one story with audio to another, the button stays shown while the next one's timings load."""
    first, second = with_upshot(2)
    pg = open_site(browser, audio={first: timed(32), second: timed(32)}, viewport={"width": 1440, "height": 900})
    pg.locator(f"a.card[href='{first}']").click()
    pg.locator("#reader-listen").wait_for()
    pg.evaluate("""() => { window.blinks = 0; new MutationObserver(() => { if (document.getElementById('reader-listen').hidden) blinks++; })
        .observe(document.getElementById('reader-listen'), { attributes: true, attributeFilter: ['hidden'] }); }""")
    pg.locator(f"a.card[href='{second}']").click()
    assert until(pg, "u => heard?.url === u", second)
    assert pg.evaluate("blinks") == 0, "Listen blinked out between two voiced stories"
    assert pg.problems == []


def test_listen_without_matching_blocks_plays_without_marks(browser):
    """Timings for another count of blocks (the page and the voicing disagree): it plays, marks nothing, and skips 15
    seconds a step. A long story's headline-and-upshot audio marks just those two blocks."""
    first, second = with_upshot(2)
    pg = open_site(browser, audio={first: timed(40, n=20), second: timed(2, full=False)}, viewport={"width": 1440, "height": 900})
    pg.locator(f"a.card[href='{first}']").click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    pg.locator("#reader-listen").wait_for()
    pg.click("#reader-listen")
    assert until(pg, "!player.paused")
    pg.wait_for_timeout(300)
    assert frame.locator(".said").count() == 0, "no marks on blocks that weren't timed"
    pg.evaluate("player.currentTime = 30")
    pg.click("#listen-next")
    assert until(pg, "player.currentTime >= 45 && player.currentTime < 46"), "fifteen seconds on"
    pg.click("#listen-stop")

    pg.locator(f"a.card[href='{second}']").click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.locator("#reader-listen").wait_for()
    pg.click("#reader-listen")
    assert until(pg, "!player.paused")
    assert until(pg, "document.getElementById('listen-left').textContent.endsWith('· Summary only')")
    title = pg.evaluate("u => items.find(i => i.url === u).title", second)
    assert until(pg, "t => document.getElementById('listen-what').textContent === t", title)
    pg.evaluate("player.currentTime = 2.5")
    assert until(pg, "document.getElementById('listen-what').textContent === 'The upshot'"), "the timed blocks are marked"
    assert pg.problems == []


def test_listen_plays_on_when_the_article_replaces_its_card(browser):
    """Listening while the article loads: the card's frame gives way to the article's, and the audio plays on, marking
    the new frame's blocks."""
    [url] = with_upshot()
    pg = open_site(browser, audio={url: timed(32)}, viewport={"width": 1440, "height": 900})
    held = []
    pg.context.unroute("**/api/read?*")
    pg.context.route("**/api/read?*", lambda route: held.append(route))
    pg.evaluate("articles.clear(); fetching.clear()")
    pg.locator(f"a.card[href='{url}']").click()
    pg.locator("#reader-listen").wait_for()
    pg.click("#reader-listen")  # on the card
    assert until(pg, "!player.paused") and pg.locator("#listen-bar").is_visible()
    assert held, "the article is still loading"
    for route in held:
        u = urllib.parse.parse_qs(urllib.parse.urlsplit(route.request.url).query)["url"][0]
        route.fulfill(content_type="application/json", body=json.dumps({"url": u, "content": BODY}))
    assert until(pg, "document.querySelectorAll('#reader-body iframe').length === 1 && !document.querySelector('#reader-body iframe.loading')")
    pg.evaluate("player.currentTime = 10.5")
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    assert until(pg, "!player.paused"), "still playing"
    frame.locator(".said", has_text="Paragraph 3 ").wait_for()
    assert pg.problems == []


def test_listen_plays_a_story_voiced_again_under_its_revision(browser):
    [url] = with_upshot()
    pg = open_site(browser, audio={url: timed(32) | {"index": {"card": False, "r": 2}}}, viewport={"width": 1440, "height": 900})
    pg.locator(f"a.card[href='{url}']").click()
    pg.locator("#reader-listen").click()
    assert until(pg, "!player.paused")
    assert pg.evaluate("player.src").endswith(f"{hashlib.sha256(url.encode()).hexdigest()}-1-2.m4a")
    assert pg.problems == []


def test_listen_to_a_cards_audio_marks_nothing_once_the_article_is_shown(browser):
    """Voiced from the card (headline, upshot, summary) before the article was stored: the article's first paragraphs
    aren't what's playing, so nothing is marked, though the counts would allow it."""
    [url] = with_upshot()
    pg = open_site(browser, audio={url: timed(3, full=False) | {"index": {"card": True}}}, viewport={"width": 1440, "height": 900})
    pg.locator(f"a.card[href='{url}']").click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.locator("#reader-listen").click()
    assert until(pg, "!player.paused && listen?.blocks.length > 3")
    pg.wait_for_timeout(500)
    assert pg.evaluate("listen.marks") is False
    assert pg.frame_locator("#reader-body iframe:not(.loading)").locator(".said").count() == 0
    assert pg.problems == []


def test_the_page_works_with_storage_blocked(browser):
    """Chrome with cookies blocked for the site throws on any use of localStorage. The page still loads and reads, and a
    setting lasts the visit."""
    blocked = "Object.defineProperty(window, 'localStorage', { configurable: true, get() { throw new DOMException('The operation is insecure.', 'SecurityError'); } })"
    pg = open_site(browser, init=blocked, viewport={"width": 1440, "height": 900})
    assert pg.locator("#items a.card").count() > 5
    pg.locator("#items a.card").first.click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.keyboard.press("Escape")
    wait_until_closed(pg)
    pg.evaluate(PICK, "dark")
    assert until(pg, "document.documentElement.dataset.theme === 'dark' && localStorage.getItem('theme') === 'dark'")
    assert pg.problems == []


def test_read_later_saves_from_the_reader(browser):
    """Read later is always in the sidebar. The reader's bookmark saves a story: its row is marked, the entry counts what's
    saved and lists it. Reading everything leaves it saved, a reload keeps it, and `s` takes it out again."""
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    later = "#filters .filter-btn[data-f='later']"
    assert pg.locator(later).count() == 1 and pg.locator(f"{later} .f-count").count() == 0, "listed, with no count, before anything is saved"
    pg.click(later)
    wait_until_closed(pg)
    assert pg.inner_text("#items .lead h2") == "Save stories for later" and "press S" in pg.inner_text("#items .lead p")  # what it's for, and how
    note = pg.locator("#items .later-note")
    assert note.inner_text() == "Saved on this device only. Turn on sync to see them on your other devices.", "without sync, saves stay here"
    note.locator("button").click()
    pg.locator("#sync").wait_for()
    assert pg.locator("#sync-create").is_visible(), "the note opens the sync sheet"
    pg.keyboard.press("Escape")
    pg.click("#filters .filter-btn[data-f='all']")
    wait_until_closed(pg)
    card = pg.locator("a.card").nth(2)
    url = card.get_attribute("href")
    card.click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    btn = pg.locator("#reader-later")
    assert btn.get_attribute("aria-pressed") == "false" and not card.locator(".card-saved").is_visible()
    btn.click()
    assert btn.get_attribute("aria-pressed") == "true" and btn.get_attribute("aria-label") == "Remove from Read later"
    assert card.locator(".card-saved").is_visible() and pg.inner_text("#status") == "Saved to Read later"
    assert pg.inner_text(f"{later} .f-name") == "Read later" and pg.inner_text(f"{later} .f-count") == "1\nsaved"

    pg.click(later)
    wait_until_closed(pg)
    assert pg.evaluate("[...document.querySelectorAll('#items a.card')].map(a => a.getAttribute('href'))") == [url]
    pg.evaluate("markAllRead(items)")
    assert pg.evaluate("u => isSaved(u)", url), "reading everything leaves it saved"

    pg.reload()
    pg.wait_for_selector(later)
    assert pg.inner_text(f"{later} .f-count") == "1\nsaved", "kept across a reload"
    pg.click(later)
    wait_until_closed(pg)
    pg.locator("#items a.card").first.click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    assert btn.get_attribute("aria-pressed") == "true", "the bookmark shows the save after a reload"
    pg.keyboard.press("s")  # the shortcut takes it out
    assert not pg.evaluate("u => isSaved(u)", url) and pg.evaluate("localStorage.getItem('later')") == "{}"
    assert pg.locator(f"#items a.card[href='{url}']").count() == 1, "the list holds still while the story is open"
    assert pg.locator(f"{later} .f-count").count() == 0
    pg.keyboard.press("Escape")
    wait_until_closed(pg)
    assert pg.evaluate("filter") == "later" and pg.locator("#items a.card").count() == 0, "closing it, the story leaves the list"
    assert pg.locator("#items .lead").is_visible(), "which stays, empty, with its own message"

    # Two saved, one taken out: closing drops just that one, and the list stays.
    pg.evaluate("for (const n of [1, 4]) { openReader(items[n]); toggleLater(); }")
    pg.keyboard.press("Escape")
    wait_until_closed(pg)
    pg.click(later)
    wait_until_closed(pg)
    pg.locator("#items a.card").first.click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.keyboard.press("s")
    pg.keyboard.press("Escape")
    wait_until_closed(pg)
    assert pg.evaluate("filter") == "later" and pg.locator("#items a.card").count() == 1
    assert pg.inner_text(f"{later} .f-count") == "1\nsaved"
    # Saved from elsewhere (search opens any story) while Read later shows: it joins the list once the reader closes.
    pg.evaluate("openReader(items[7])")
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.keyboard.press("s")
    pg.keyboard.press("Escape")
    wait_until_closed(pg)
    assert pg.locator("#items a.card").count() == 2
    assert pg.problems == []


def test_read_marks_the_list_read_once_confirmed(browser):
    # Feedbin's toolbar at the sidebar's foot, Shortcuts and Read each centered in half of it. Read asks first, and marks only
    # the list that's showing.
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    count = lambda f: pg.locator(f"#filters .filter-btn[data-f='{f}'] .f-count")
    opened = pg.evaluate("items.find(i => cat(i.category) !== 'security').title")
    pg.evaluate("openReader(items.find(i => cat(i.category) !== 'security'))")  # read by hand: "Recently read" keeps it first
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.click("#filters [data-f='security']")
    wait_until_closed(pg)
    bar, side, col = (pg.locator(s).bounding_box() for s in ("#list-bar", ".side", "#col"))
    assert bar["x"] == 0 and bar["width"] == side["width"] and bar["y"] + bar["height"] == 900  # the sidebar's foot
    assert pg.locator("#items > *").first.bounding_box()["y"] < 20 and col["y"] == 0  # the list (its first day's heading) runs to the top
    keys, read = pg.locator("#bar-keys").bounding_box(), pg.locator("#read-all").bounding_box()
    center = lambda b: b["x"] + b["width"] / 2
    assert abs(center(keys) - bar["width"] / 4) <= 1 and abs(center(read) - bar["width"] * 3 / 4) <= 1  # balanced halves
    assert pg.locator("#bar-top").is_hidden()
    pg.click("#bar-keys")
    assert pg.locator("#keys").is_visible()
    pg.keyboard.press("Escape")
    n, others = pg.evaluate("shown.length"), count("all").text_content()
    pg.click("#read-all")
    assert pg.locator("#confirm-read").is_visible() and pg.inner_text("#confirm-msg") == f"Mark {n} unread stories in Security as read?"
    pg.click("#confirm-read button[value='cancel']")
    assert pg.locator("a.card.read").count() == 0 and pg.locator("#confirm-read").is_hidden()
    pg.click("#read-all")
    pg.click("#confirm-read .primary")
    pg.locator("a.card:not(.read)").first.wait_for(state="detached")  # the dialog's close event comes a moment after
    assert pg.locator("a.card:not(.read)").count() == 0 and count("security").count() == 0
    assert int(count("all").text_content().split()[0]) == int(others.split()[0]) - n  # other topics untouched
    assert pg.locator("#read-all").is_disabled() and pg.inner_text("#status") == f"Marked {n} stories as read"
    assert pg.evaluate("shown.every(i => readSet.has(i.url))")
    pg.keyboard.press("/")
    pg.locator("#palette").wait_for()
    assert pg.locator("#palette-list .p-title").first.inner_text() == opened  # "Recently read" still starts with what was opened
    pg.keyboard.press("Escape")
    pg.reload()  # kept in the browser
    pg.wait_for_selector("a.card")
    assert pg.evaluate("items.filter(i => cat(i.category) === 'security').every(i => isRead(i.url))")
    assert pg.problems == []


def test_shift_a_asks_to_mark_the_list_read_and_escape_cancels(browser):
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    pg.keyboard.press("Shift+A")
    assert pg.locator("#confirm-read").is_visible() and "Mark" in pg.inner_text("#confirm-msg")
    pg.keyboard.press("j")  # page keys stay out of it
    pg.keyboard.press("Escape")
    assert pg.locator("#confirm-read").is_hidden() and pg.evaluate("readSet.size") == 0 and not reading(pg)
    assert pg.problems == []


def test_mark_above_and_below_as_read(browser):
    # Feedbin's "…" on the selected story: above is newer, below older, including stories not loaded yet.
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    assert pg.locator("#card-more").is_hidden()
    pg.locator("a.card").nth(2).click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    url = pg.evaluate("readerFor")
    assert pg.evaluate("document.getElementById('card-more').previousElementSibling.getAttribute('href')") == url
    btn = pg.locator("#card-more-btn")
    btn.click()
    assert btn.get_attribute("aria-expanded") == "true"
    pg.click("#read-above")
    assert pg.evaluate("shown.slice(0, 3).every(i => isRead(i.url)) && !shown.slice(3).some(i => isRead(i.url))")
    assert pg.locator("#more-pop").is_hidden() and pg.evaluate("document.activeElement.id") == "card-more-btn"
    btn.click()
    pg.keyboard.press("Escape")  # closes the menu, not the story
    assert pg.locator("#more-pop").is_hidden() and reading(pg)
    btn.click()
    pg.click("#read-below")
    assert pg.evaluate("shown.length > limit && shown.every(i => isRead(i.url))")  # beyond the loaded page too
    assert pg.evaluate("[...readSet].at(-1)") == url  # still the one read last
    assert pg.problems == []


def test_phones_get_feedbins_toolbar_and_keep_the_closed_story_selected(browser):
    # As in Feedbin's app: a bottom bar, a button each side of when it updated, the same distance from its edge. Back to top
    # takes the left, dimmed at the top as Feedbin dims Edit; Read the right.
    pg = open_site(browser, viewport={"width": 320, "height": 700}, has_touch=True, is_mobile=True)
    bar, top, read = (pg.locator(s).bounding_box() for s in ("#list-bar", "#bar-top", "#read-all"))
    assert bar["x"] == 0 and bar["width"] == 320 and bar["y"] + bar["height"] == 700
    assert abs(top["x"] + top["width"] / 2 + read["x"] + read["width"] / 2 - 320) <= 1 and top["x"] >= 0 and min(top["height"], read["height"]) >= 44
    assert pg.locator("#bar-keys").is_hidden() and pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert pg.locator("#bar-top").is_disabled()
    pg.evaluate("scrollTo(0, 1500)")
    pg.wait_for_function("() => !document.getElementById('bar-top').disabled")
    pg.evaluate("scrollTo(0, 1400)")  # the bar slid off on the way down; a scroll up brings it back
    pg.wait_for_function("() => !document.body.classList.contains('bar-away') && !document.getAnimations().some(a => a instanceof CSSTransition)")
    pg.tap("#bar-top")
    pg.wait_for_function("() => scrollY === 0 && document.getElementById('bar-top').disabled")
    pg.tap("#read-all")
    assert pg.locator("#confirm-read").is_visible()
    pg.tap("#confirm-read button[value='cancel']")
    pg.locator("a.card").nth(1).tap()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.click("#reader-close")
    wait_until_closed(pg)
    card = pg.locator("a.card").nth(1)
    assert card.get_attribute("aria-current") == "true" and pg.locator("#card-more").is_visible()  # still selected, as in Feedbin
    pg.click("#card-more-btn")
    pg.click("#read-above")
    assert pg.evaluate("isRead(shown[0].url) && !isRead(shown[2].url)")
    pg.click("#list-back")
    pg.wait_for_function("() => getComputedStyle(document.getElementById('list-bar')).opacity === '0'")
    assert pg.evaluate("document.getElementById('read-all').inert")  # on the topics: gone, and out of reach
    assert pg.problems == []


def unflag(data):
    for i in data["items"]:
        i.pop("exploited", None)


def flag_some(data):
    """Flags the newest security story, the newest infrastructure one, and one from more than a week ago, and nothing else."""
    unflag(data)
    newest = lambda c: max((i for i in data["items"] if i["category"] == c), key=lambda i: i.get("published") or i["date"])
    old = min(data["items"], key=lambda i: i["date"])
    for i, kev in ((newest("security"), ["CVE-2026-1"]), (newest("infrastructure"), []), (old, ["CVE-2025-9"])):
        i["exploited"] = {"kev": kev, "at": i.get("added") or i["date"], "kind": "flaw"} | ({"fix": "patch"} if kev else {"quote": "is being exploited in the wild", "fix": "none"})
    data["flagged"] = [newest("security")["url"], newest("infrastructure")["url"], old["url"]]  # for the test; the site ignores it


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_exploited_stories_are_tagged_in_place_and_listed_for_a_week(browser, scheme):
    from axe_playwright_python.sync_playwright import Axe
    pg = open_site(browser, patch=flag_some, viewport={"width": 1440, "height": 900}, color_scheme=scheme)
    sec, infra, old = pg.evaluate("fetch('/data.json').then(r => r.json()).then(d => d.flagged)")  # patched too
    # A minute's slack: a story dated to the minute ages while one dated only by its day doesn't, so between the list's sort
    # and this check the first can pass the second. A story that jumped the order would be hours or days out.
    by_age = lambda: pg.evaluate("shown.every((i, n, a) => !n || ageMins(a[n - 1]) <= ageMins(i) + 1)")
    card = lambda u: pg.locator(f'a.card[href="{u}"]')
    assert by_age()  # tagged where they fall: nothing jumps the order
    label = lambda u: (card(u).locator(".x-word").count(), card(u).locator(".fix-pill").text_content())
    assert label(sec) == (1, "Patch available") and label(infra) == (1, "No patch yet")  # Exploited, then its remedy
    word = lambda u: card(u).locator(".x-word").evaluate("e => getComputedStyle(e).color")
    # The dot between them sits midway: the label's gap before it, the same space after.
    gap, after = card(sec).locator(".exploited").evaluate(
        "e => [parseFloat(getComputedStyle(e).columnGap), parseFloat(getComputedStyle(e.querySelector('.patch-out'), '::before').marginRight)]")
    assert gap == after > 0
    assert word(sec) == word(infra)  # one red per row: the "No patch yet" pill carries it, "Exploited" stays in the row's ink
    assert pg.evaluate("u => items.find(i => i.url === u).exploited && !listed(items.find(i => i.url === u))", old)  # tagged, but too old to list
    entry = pg.locator("#filters [data-f='exploited']")
    assert entry.locator(".f-name").inner_text() == "Exploited" and entry.locator(".f-count").inner_text().startswith("2")  # unread, as every list counts
    entry.click()
    assert sorted(pg.evaluate("shown.map(i => i.url)")) == sorted([sec, infra]) and by_age()  # the last week's, newest first
    for u in (sec, infra):  # the same label as in every other list
        assert card(u).locator(".x-word").count() == 1 and card(u).locator(".fix-pill").count() == 1
    assert pg.inner_text("#end-msg") == "That\u2019s all 2 stories on exploited flaws from the last 7 days."
    pg.click("#filters [data-f='all']")
    title = pg.evaluate("u => items.find(i => i.url === u).title", infra)
    pg.keyboard.press("/")
    pg.locator("#palette-q").fill(title[:30])
    hit = pg.locator("#palette-list li[data-n]", has_text=title[:30]).first
    assert hit.locator(".x-word").text_content() == "Exploited" and hit.locator(".no-patch").count() == 1  # search carries the label too
    pg.keyboard.press("Escape")
    tags = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]}}
    assert [(v["id"], v["nodes"][0]["html"][:80]) for v in Axe().run(pg, options=tags).response["violations"]] == []
    card(sec).click()
    flag = pg.frame_locator("#reader-body iframe:not(.loading)").locator(".meta .flag")
    assert " ".join(flag.inner_text().split()).lower() == "exploited patch available · confirmed by cisa"  # the list's label, as is
    assert flag.locator(".patch-out").evaluate("e => getComputedStyle(e).backgroundColor") == "rgba(0, 0, 0, 0)"  # quiet text: only "No patch yet" is filled
    assert pg.problems == []


CVE_ID = "CVE-2026-1234"
CVE_PAGE = {"id": CVE_ID, "published": "2026-01-02T15:00:00+00:00", "modified": "2026-01-09T15:00:00+00:00", "description": "A flaw in Widget.",
            "cwe": "CWE-416", "cwe_name": "Use after free", "cna": "Widget Co", "cvss": {"score": 9.8, "severity": "Critical", "version": "3.1", "vector": "CVSS:3.1/AV:N"},
            "epss": {"score": .4321, "percentile": .99, "date": "2026-12-06"}, "ssvc": {"exploitation": "active", "automatable": "no", "impact": "total"},
            "kev": {"added": "2026-01-03", "due": "2026-01-24", "name": "Widget Use-After-Free", "ransomware": True, "action": "Apply mitigations."},
            "patched": True,
            "systems": [{"part": "a", "vendor": "widget_co", "product": "widget", "fixed": ["2.0.1", "3.1.4"], "versions": 0},
                        {"part": "o", "vendor": "acme", "product": "router_firmware", "fixed": [], "versions": 2}],
            "pocs": {"count": 5, "tools": 2, "top": [["a/widget-exploit", "https://github.test/a", 40], ["b/poc", "https://github.test/b", 3]]},
            "brief": {"summary": "A use-after-free in Widget before 2.0.1.", "impact": "Remote code execution.", "exploitation": "", "patch": "Fixed in 2.0.1.", "mitigation": "Update."},
            "timeline": [{"at": "2026-01-02T15:00:00+00:00", "g": "record", "t": "Published by Widget Co", "d": "The first details"},
                         {"at": "2026-01-03T12:00:00+00:00", "g": "exploitation", "t": "Added to CISA\u2019s KEV list", "d": "US agencies must fix it by Jan 24, 2026", "notime": True},
                         {"at": "2026-01-05T15:30:00+00:00", "g": "exploitation", "t": "Metasploit module", "d": "Exploit code anyone can run", "link": "https://msf.test/1"},
                         {"at": "2026-01-06T15:30:00+00:00", "g": "coverage", "t": "Discussed on Hacker News", "d": "Widget RCE \u00b7 300 points \u00b7 90 comments", "link": "https://news.ycombinator.com/item?id=1"}]}


def cve_stories(data):
    """The two newest security stories name CVE_ID, the newer flagged by CISA's listing; data.json gets its summary."""
    unflag(data)
    for i in data["items"]:
        i["cves"] = []
    newer, older = sorted((i for i in data["items"] if i["category"] == "security"), key=lambda i: i.get("published") or i["date"])[-1:-3:-1]
    for i in (newer, older):
        i["cves"] = [CVE_ID]
    newer["exploited"] = {"kev": [CVE_ID], "at": "t", "kind": "flaw", "fix": "patch", "ransomware": True}
    newer["tldr"] = [f"Attackers exploit {CVE_ID} in Widget.", "Update now."]
    data["cves"] = {CVE_ID: {"name": "Widget Use-After-Free", "cvss": {"score": 9.8, "severity": "Critical"}, "epss": {"score": .4321, "percentile": .99},
                             "kev": {"added": "2026-01-03", "ransomware": True}, "exploitation": "active", "latest": "2099-01-01T00:00:00+00:00"}}
    data["flagged"] = [newer["url"], older["url"]]


def open_cve_site(browser, **context):
    pg = open_site(browser, patch=cve_stories, **context)
    pg.context.route(f"**/cves/{CVE_ID}.json", lambda r: r.fulfill(json=CVE_PAGE))
    return pg, *pg.evaluate("fetch('/data.json').then(r => r.json()).then(d => d.flagged)")


@pytest.mark.parametrize("own, others, fixed, tagged, shown", [
    ("mitigation", ["patch", "patch"], [], True, "Mitigation only"),   # CVE-2026-145693 (Exchange), December 2026: two Patch Tuesday roundups and a tagged advisory
    ("none", ["patch"], [], True, "No patch yet"),
    ("patch", ["mitigation"], [], False, "Patch available"),
    ("mitigation", ["patch"], ["15.2.1"], True, "Patch available"),    # NVD lists a fixed version: newer than the story
    (None, ["patch"], [], False, "Patch available"),                   # the CVE's own story says nothing of a fix, so the roundup's label stands
    (None, ["mitigation"], [], True, "Patch available"),               # and so does the tag
])
def test_a_story_about_one_cve_outranks_roundups_and_nvds_patch_tag(browser, own, others, fixed, tagged, shown):
    """The Fix on a CVE page: a story naming only that CVE decides it, before roundups naming others too and NVD's "Patch" tag."""
    def stories(data):
        cve_stories(data)
        security = [i for i in data["items"] if i["category"] == "security"][:1 + len(others)]
        for i in data["items"]:
            i["cves"] = []
            i.pop("exploited", None)
        for i, fix, ids in zip(security, [own, *others], [[CVE_ID]] + [[CVE_ID, "CVE-2026-9999"]] * len(others)):
            i["cves"] = ids
            i["exploited"] = {"kev": [CVE_ID], "at": "t", "kind": "flaw"} | ({"fix": fix} if fix else {})
        data["flagged"] = []
    pg = open_site(browser, patch=stories)
    record = CVE_PAGE | {"patched": tagged, "systems": [{"part": "a", "vendor": "microsoft", "product": "exchange_server", "fixed": fixed, "versions": 1}]}
    pg.context.route(f"**/cves/{CVE_ID}.json", lambda r: r.fulfill(json=record))
    pg.evaluate(f"openCve('{CVE_ID}')")
    fact = pg.locator(".cve-facts > div", has=pg.locator("dt", has_text="Fix")).locator("dd")
    fact.wait_for()
    assert fact.inner_text() == shown
    assert pg.problems == []


def test_copies_confirm_on_their_own_control(browser):
    """Copying a CVE ID turns its button's icon into a check for a moment, and Exposure's Copy feed link reads Copied; the
    status says so for screen readers, and no toast shows, far from the control."""
    pg, _, _ = open_cve_site(browser, viewport={"width": 1300, "height": 820}, permissions=["clipboard-read", "clipboard-write"])
    pg.goto(f"{URL.rstrip('/')}/cve/{CVE_ID}")
    copy = pg.locator(".cve-copy")
    copy.click()
    assert until(pg, "document.getElementById('status').textContent === 'Copied CVE-2026-1234'")
    assert pg.evaluate("navigator.clipboard.readText()") == CVE_ID
    assert copy.locator("path").get_attribute("d") == "M20 6 9 17l-5-5" and "done" in copy.get_attribute("class").split(), "a check"
    assert pg.locator("#toast").is_hidden()
    assert until(pg, "!document.querySelector('.cve-copy').classList.contains('done') && !!document.querySelector('.cve-copy rect')"), "and back"
    pg.evaluate("() => { stack = ['Microsoft']; saveStack(); renderFilters(); }")
    pg.locator("#filters [data-f='stack']").click()
    feed = pg.locator(".stack-feed")
    feed.click()
    assert until(pg, "document.getElementById('status').textContent === 'Feed link copied'")
    assert feed.inner_text() == "Copied" and pg.locator("#toast").is_hidden()
    assert "/stack-feed?" in pg.evaluate("navigator.clipboard.readText()")
    assert until(pg, "document.querySelector('.stack-feed').textContent === 'Copy feed link'"), "and back"
    assert pg.problems == []


def test_space_on_a_cve_page_pages_it_not_the_story_beneath(browser):
    """A CVE opened from a story keeps the story's frame under it; Space pages the CVE page, never that hidden article, and
    never leaves it for another story. The keyboard leaves the frame the CVE link was clicked in."""
    pg, newer, older = open_cve_site(browser, viewport={"width": 1300, "height": 500})
    pg.context.route("**/api/read?*", lambda r: r.fulfill(json={"content": f'<p>Widget fixed {CVE_ID}.</p>{BODY}'}))
    pg.evaluate("articles.clear(); fetching.clear()")
    pg.locator(f'a.card[href="{newer}"]').click()
    doc = pg.frame_locator("#reader-body iframe:not(.loading)")
    doc.locator("main p", has_text="Widget fixed").locator("a.cve-link").click()
    pg.wait_for_url(f"**/cve/{CVE_ID}")
    pg.locator(".cve-page h1").wait_for()
    assert until(pg, "document.hasFocus() && !document.getElementById('reader-body').contains(document.activeElement)"), "out of the frame"
    for _ in range(12):
        pg.keyboard.press(" ")
        pg.wait_for_timeout(150)
    assert pg.evaluate("readerCve") == CVE_ID, "still on the CVE page"
    assert until(pg, "document.querySelector('.cve-page').scrollTop > 0"), "the CVE page paged"
    assert doc.locator("html").evaluate("() => scrollY") == 0, "the story beneath didn't move"
    assert pg.problems == []


def test_a_storys_cves_are_links_in_its_upshot_and_article(browser):
    # Nothing goes between the headline and the article: the CVE is a link where the story names it, in the upshot and the text.
    pg, newer, older = open_cve_site(browser, viewport={"width": 1440, "height": 900})
    pg.context.route("**/api/read?*", lambda r: r.fulfill(json={"content": f'<p>Widget fixed {CVE_ID} and <a href="https://w.test/a">{CVE_ID}</a>.</p>{BODY}'}))
    pg.evaluate("articles.clear(); fetching.clear()")  # the list prefetched the default stub
    pg.locator(f'a.card[href="{newer}"]').click()
    doc = pg.frame_locator("#reader-body iframe:not(.loading)")
    doc.locator("main p", has_text="Paragraph 29").wait_for()
    assert " ".join(doc.locator(".meta .flag").inner_text().split()).lower() == "exploited patch available · confirmed by cisa · used in ransomware"
    assert doc.locator(".meta a.cve-link").count() == 0  # not in the heading area
    assert doc.locator(".tldr li a.cve-link").inner_text() == CVE_ID
    assert doc.locator("main p", has_text="Widget fixed").locator("a.cve-link").count() == 1  # the text's mention; the one already a link stays the publisher's
    doc.locator("main p", has_text="Widget fixed").locator("a.cve-link").click()
    pg.wait_for_url(f"**/cve/{CVE_ID}")
    assert pg.locator(".cve-page h1").inner_text() == CVE_ID
    pg.go_back()
    pg.wait_for_url("**/read/**")
    assert pg.evaluate("readerFor") == newer  # back to the story it was opened from
    assert pg.problems == []


def test_a_cve_not_yet_published_says_so_and_takes_its_exploitation_from_the_story(browser):
    """A zero-day named before its CVE record is out: no CISA rating, no NVD details. The story's report of attacks is
    what the page has, so it says "Reported in the wild" and quotes the report, and the wait names the record."""
    reported = []
    def unpublished(data):
        cve_stories(data)
        data["cves"][CVE_ID] = {"latest": "2099-01-01T00:00:00+00:00"}  # nothing from CISA or NVD
        newer = next(i for i in data["items"] if i["url"] == data["flagged"][0])
        reported.append(newer["url"])
        newer["exploited"] = {"kev": [], "at": "t", "kind": "flaw", "fix": "mitigation", "quote": "Attackers are exploiting a previously unknown flaw"}
    pg = open_site(browser, patch=unpublished, viewport={"width": 1440, "height": 900})
    pg.context.route(f"**/cves/{CVE_ID}.json", lambda r: r.fulfill(json={"id": CVE_ID, "checked": "2026-12-07T07:28:23+00:00", "reserved": "", "timeline": [
        {"at": "2026-01-05T15:30:00+00:00", "g": "exploitation", "t": "Reported exploited in the wild",
         "d": "\u201cAttackers are exploiting a previously unknown flaw\u201d", "link": reported[0]}]}))  # cves.py records the report
    pg.evaluate(f"openCve('{CVE_ID}')")
    page = pg.locator(".cve-page")
    page.locator(".cve-facts").wait_for()
    facts = {d.locator("dt").inner_text().upper(): d.locator("dd").inner_text() for d in page.locator(".cve-facts > div").all()}
    assert facts["EXPLOITATION"] == "Reported in the wild" and facts["CISA KEV"] == "Not listed" and facts["FIX"] == "Mitigation only"
    assert "\u201cAttackers are exploiting a previously unknown flaw\u201d" in page.locator(".cve-sec .cve-line .cve-row").first.inner_text()
    assert page.locator(".cve-wait").inner_text().startswith("The CVE record isn\u2019t published yet")
    # The report's event (the build's) opens its story here while the story is on the site.
    ev = page.locator(".ev", has_text="Reported exploited in the wild")
    assert ev.get_attribute("data-g") == "exploitation" and ev.locator(".ev-kind").inner_text().upper() == "EXPLOITATION"
    assert ev.locator(".ev-d").inner_text() == "\u201cAttackers are exploiting a previously unknown flaw\u201d"
    assert ev.locator("a[data-story]").get_attribute("href") == reported[0] and ev.locator(".ext").count() == 0 and ev.locator("time").inner_text() == "Jan 5, 2026 at 10:30 AM EST"
    assert pg.problems == []


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_cve_page_shows_its_scores_facts_and_timeline_with_the_sites_stories(browser, scheme):
    from axe_playwright_python.sync_playwright import Axe
    pg, newer, older = open_cve_site(browser, viewport={"width": 1440, "height": 900}, color_scheme=scheme)
    pg.evaluate(f"openCve('{CVE_ID}')")
    page = pg.locator(".cve-page")
    page.locator(".cve-timeline li").first.wait_for()
    assert [t.strip().upper() for t in page.locator(".lab").all_inner_texts()] == ["EXPLOITED", "RANSOMWARE", "2 STORIES ON UPSHOT"]
    assert page.locator(".cve-name").inner_text() == "Widget Use-After-Free" and page.locator(".labels .sep").count() == 2
    style = "s => (c => [c.textTransform, c.fontSize, c.fontWeight, c.letterSpacing])(getComputedStyle(document.querySelector(s)))"
    assert pg.evaluate(style, ".cve-brief h2") == pg.evaluate(style, ".cve-nvd h2") == pg.evaluate(style, ".tl-head h2")  # one heading style down the page
    assert " ".join(page.locator(".cvss").inner_text().split()) == "9.8 Critical" and " ".join(page.locator(".sub").inner_text().split()) == "CVSS 3.1 \u00b7 EPSS 43%"
    assert "higher than 99.0% of CVEs" in page.locator(".sub span[title]").get_attribute("title")  # the percentile, on hover
    facts = dict(zip((t.upper() for t in page.locator(".cve-facts dt").all_inner_texts()), (t.split("\n")[0] for t in page.locator(".cve-facts dd").all_inner_texts())))
    assert list(facts) == ["CISA KEV", "EXPLOITATION", "AUTOMATABLE", "FIX", "WEAKNESS"]
    assert facts["CISA KEV"].startswith("Listed Jan 3") and facts["EXPLOITATION"] == "In the wild" and facts["FIX"] == "Patch available" and facts["WEAKNESS"] == "Use after free"
    assert page.locator(".cve-facts dd a").get_attribute("href") == "https://cwe.mitre.org/data/definitions/416.html"
    assert page.locator(".cve-facts > div").last.evaluate("e => getComputedStyle(e).gridColumnStart") == "span 2"  # the odd one out
    assert [h.upper() for h in page.locator(".cve-brief h2").all_inner_texts()] == ["SUMMARY", "IMPACT", "PATCH", "MITIGATION"]  # an empty section isn't shown
    assert page.locator(".cve-nvd .cve-desc").inner_text() == "A flaw in Widget."
    assert "//" not in page.inner_text()  # no source comment leaks into the page's text
    # Affected systems and Proof of exploitation: one row each, opening to a card.
    sys, proof = page.locator(".cve-sec").nth(0), page.locator(".cve-sec").nth(1)
    assert " ".join(sys.locator(".cve-line .cve-row").inner_text().split()) == "widget co / widget fixed in 2.0.1, 3.1.4 Add" and sys.locator(".more-btn").inner_text() == "+1 more"
    sys.locator(".more-btn").click()
    assert sys.locator(".more-btn").get_attribute("aria-expanded") == "true"
    assert [h.upper() for h in sys.locator(".cve-card h3").all_inner_texts()] == ["APPLICATIONS", "OPERATING SYSTEMS AND FIRMWARE"]
    assert proof.locator(".cve-line .cve-row").get_attribute("href").startswith("https://www.cisa.gov/") and proof.locator(".cve-line .ext").count() == 1
    assert proof.locator(".cve-line .url").inner_text() == "CISA: Known Exploited Vulnerabilities catalog"  # named, not its address
    proof.locator(".more-btn").click()
    assert [h.upper() for h in proof.locator(".cve-card h3").all_inner_texts()] == ["EXPLOITED IN THE WILD", "EXPLOIT CODE"]
    assert proof.locator(f'.cve-card a[href="{newer}"][data-story]').count() == 1  # the flagged story, read here
    assert proof.locator(".cve-card .tail").inner_text().startswith("+3 more on GitHub")
    assert page.locator(".cve-sec").count() == 2  # affected systems and proof: no attack patterns
    titles = [t.split("\n")[0] for t in page.locator(".ev-t").all_inner_texts()]  # less the screen-reader note on links that leave
    assert titles[:4] == ["Published by Widget Co", "Added to CISA\u2019s KEV list", "Metasploit module", "Discussed on Hacker News"]
    assert [a.get_attribute("href") for a in page.locator(".ev-t a[data-story]").all()] == [older, newer]  # the site's stories, oldest first, after the records
    story = page.locator(".ev", has=pg.locator("a[data-story]")).first
    assert story.locator(".ev-kind").inner_text().upper() == "READ IN UPSHOT" and story.locator(".ext").count() == 0  # opens here
    away = page.locator(".ev", has=pg.locator('a[href="https://msf.test/1"]'))
    assert away.locator(".ext").count() == 1 and away.locator("a").get_attribute("target") == "_blank"  # leaves Upshot, and says so
    assert page.locator(".ev").first.locator("time").inner_text() == "Jan 2, 2026 at 10:00 AM EST"  # the site's time zone
    assert pg.locator("#reader-later").is_hidden() and pg.locator("#reader-send").is_hidden()  # the story's actions; Track is on the page
    pg.locator("#reader-format").click()
    family = lambda: page.locator("h1").evaluate("e => getComputedStyle(e).fontFamily")
    assert "Domaine Display" in family()
    pg.locator('#format-pop [data-font="literata"]').click()
    assert family().startswith("Literata") and page.locator(".cve-brief p").first.evaluate("e => getComputedStyle(e).fontFamily").startswith("Literata")
    pg.locator('#format-pop [data-font="domaine"]').click()
    size = lambda: page.locator("h1").evaluate("e => e.getBoundingClientRect().height")
    before = size()
    pg.locator('#format-pop [data-size="3"]').click()
    assert size() > before * 1.15  # larger text scales the page
    pg.locator('#format-pop [data-size="1"]').click()
    pg.keyboard.press("Escape")
    pg.evaluate("pickTheme('dark')")
    tags = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]}}
    assert [(v["id"], v["nodes"][0]["html"][:80]) for v in Axe().run(pg, options=tags).response["violations"]] == []
    # Highlights: exploitation, advisories and scores at first; a kind turned off stays off for the next page.
    lit = lambda: [e.get_attribute("data-g") for e in page.locator(".ev.lit").all()]
    assert set(lit()) == {"exploitation"}
    ring = lambda g: page.locator(f'.ev.lit[data-g="{g}"]').first.evaluate("e => getComputedStyle(e, '::before').borderTopColor")
    assert ring("exploitation") == page.locator('.hl-menu .dot[data-g="exploitation"]').evaluate("e => getComputedStyle(e).borderTopColor")  # the menu is the legend
    # Scrolled into view first, and a frame let pass: the page's scroll event, which closes the menu, would otherwise land after the click.
    page.locator(".hl summary").scroll_into_view_if_needed()
    pg.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    page.locator(".hl summary").click()
    page.locator('.hl input[data-g="exploitation"]').uncheck()
    assert lit() == [] and pg.evaluate("JSON.parse(localStorage.getItem('cveHighlight'))") == ["advisories", "scores"]
    page.locator(f'.ev-t a[href="{older}"]').click()
    assert pg.evaluate("readerFor") == older and pg.locator(".cve-page").count() == 0  # a story in it opens in the reader
    assert pg.problems == []


def test_a_save_outlives_its_story_on_the_site(browser):
    """A save is never dropped. It keeps the story's card, so when the build drops the story (90 days) Read later still lists
    it, the reader shows its card with a word on why there's no article, and its address opens it. A save from before cards
    gets one at its own time while its story is listed; one whose story has gone goes by its address. Past 5,000, saving is
    turned down."""
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    url, title, kept = pg.evaluate("[items[2].url, items[2].title, items[5].url]")
    pg.evaluate("openReader(items[2]); toggleLater()")
    assert pg.evaluate("u => later[u][2].t", url) == title, "the save carries the card"
    old = pg.evaluate("Date.now() - 30 * 864e5")  # a save from before cards, a month ago
    pg.evaluate("""([k, t]) => { later[k] = [1, t]; later['https://gone.test/a/'] = [1, t]; later['https://gone.test/c'] = [0, t];
                     later['https://gone.test/b'] = [0, t]; laterPending.add('https://gone.test/b'); saveLater(); }""", [kept, old])
    pg.evaluate("([u, t]) => { later[u][1] = t; saveLater(); }", [url, old])  # saved long enough ago to be pruned without its card

    def drop(route):
        data = route.fetch().json()
        data["items"] = [i for i in data["items"] if i["url"] != url]
        route.fulfill(json=data)
    pg.context.route("**/data.json*", drop)
    pg.context.route("**/api/read?*", lambda route: route.fulfill(json={"reason": "missing"}))  # its text has expired too
    pg.reload()
    later = "#filters .filter-btn[data-f='later']"
    pg.wait_for_selector(later)
    assert pg.evaluate("u => items.some(i => i.url === u)", url) is False
    assert pg.evaluate("u => later[u]?.[0]", url) == 1, "the carded save stays"
    assert pg.evaluate("'https://gone.test/a/' in later") is True, "a save is never dropped, even one without a card"
    assert pg.evaluate("'https://gone.test/c' in later") is False, "a removal for a story that's gone leaves"
    assert pg.evaluate("'https://gone.test/b' in later") is True, "a removal not yet sent stays until it is"
    assert pg.evaluate("([k, t]) => later[k][1] === t && later[k][2].t === items.find(i => i.url === k).title", [kept, old]), \
        "a save from before cards gets one, at its own time"
    assert pg.inner_text(f"{later} .f-count") == "3\nsaved"

    pg.click(later)
    wait_until_closed(pg)
    rows = pg.evaluate("[...document.querySelectorAll('#items a.card')].map(a => a.getAttribute('href'))")
    assert rows == [kept, url, "https://gone.test/a/"], "listed after the stories still here, which are newer, newest first"
    assert pg.inner_text("#items a.card[href='https://gone.test/a/'] .card-title") == "gone.test/a", "one without a card by its address"
    card = pg.locator(f"#items a.card[href='{url}']")
    assert card.locator(".card-title").inner_text() == title and card.locator(".card-saved").is_visible()
    card.click()
    frame = pg.frame_locator("#reader-body iframe:not(.loading)")
    frame.locator("body", has_text="This story has left Upshot").wait_for()  # the card, and why there's no article, once /api/read answers
    assert title in frame.locator("body").inner_text()
    assert pg.locator("#reader-later").get_attribute("aria-pressed") == "true"
    path = pg.evaluate("location.pathname")
    assert path.startswith("/read/") and "undefined" not in path
    pg.reload()  # its address opens it while it's saved here
    assert until(pg, "u => readerFor === u", url)

    pg.keyboard.press("s")
    assert pg.evaluate("u => isSaved(u)", url) is False
    pg.keyboard.press("Escape")
    wait_until_closed(pg)
    assert pg.evaluate("[...document.querySelectorAll('#items a.card')].map(a => a.getAttribute('href'))") == [kept, "https://gone.test/a/"], "unsaved, it's gone"

    # At 5,000 saves and tracks, saving is turned down with a word why, and nothing saved goes.
    pg.evaluate("for (let n = Object.values(later).filter(m => m[0] === 1).length; n < 5000; n++) later['https://full.test/' + n] = [1, 1]; saveLater()")
    pg.evaluate("openReader(items[7]); toggleLater()")
    assert pg.evaluate("isSaved(items[7].url)") is False and "holds 5,000" in pg.inner_text("#status")
    assert pg.evaluate("Object.values(later).filter(m => m[0] === 1).length") == 5000
    assert pg.problems == []


def test_a_full_storage_refuses_a_save_and_keeps_the_list(browser):
    """A browser's storage can fill (a long Read later): a save that can't be stored is refused, saying why, and a reload of
    the stories, which tidies what's stored, still draws them."""
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    card = pg.locator("a.card").nth(2)
    url = card.get_attribute("href")
    card.click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.evaluate("""() => { const real = Storage.prototype.setItem; Storage.prototype.setItem = function (k, v) {
      if (k === 'later') throw new DOMException('full', 'QuotaExceededError'); return real.call(this, k, v); }; }""")
    pg.locator("#reader-later").click()
    assert until(pg, "document.getElementById('status').textContent.includes('storage is full')")
    assert pg.evaluate("u => isSaved(u)", url) is False, "not saved, as stored"
    assert pg.locator("#reader-later").get_attribute("aria-pressed") == "false"
    assert pg.evaluate("generatedAt = '2000-01-01T00:00:00Z'; load().then(() => 'drawn')") == "drawn"
    assert pg.locator("a.card").count() > 3 and pg.locator("#items .retry").count() == 0
    assert pg.problems == []


def test_empty_tracked_and_read_later_offer_somewhere_to_start(browser):
    """Tracked is only the CVEs followed, by the day of their last event; empty, it points to Exploited. Read later links
    elsewhere too, and back returns."""
    pg, newer, older = open_cve_site(browser, viewport={"width": 1440, "height": 900})
    pg.evaluate("""() => {
      const at = d => new Date(Date.now() - d * 864e5).toISOString();
      cveInfo['CVE-2098-0001'] = { name: 'Today flaw', kev: { added: '2098-01-01' }, last: ['exploitation', 'Added to CISA\u2019s KEV list', at(0)], latest: at(0) };
      cveInfo['CVE-2098-0002'] = { name: 'Older flaw', kev: { added: '2098-01-01' }, last: ['scores', 'EPSS jumped to 40%', at(20)], latest: at(20) }; }""")
    assert pg.locator("#filters [data-f='tracked']").count() == 1, "always listed, like Exposure"
    pg.locator("#filters [data-f='tracked']").click()  # empty: it says how to fill it
    assert pg.inner_text("#items .lead h2") == "Follow a CVE as it develops"
    assert pg.locator("#items a.cve-row").count() == 0, "nothing offered: exploited CVEs are Exploited's"
    rows = pg.locator("#items .go-row")
    assert [r.get_attribute("data-go") for r in rows.all()] == ["exploited"]
    rows.first.click()
    assert pg.evaluate("filter") == "exploited"
    pg.go_back()
    assert until(pg, "filter === 'tracked'")
    pg.evaluate("toggleTrack('CVE-2098-0002'); toggleTrack('CVE-2098-0001')")
    heads = pg.locator("#items .day-head").all_inner_texts()
    assert [h.upper() for h in heads] == ["TODAY", "EARLIER"], heads
    assert pg.locator("#items .go-row").count() == 0 and pg.locator("#items .lead").count() == 0
    row = pg.locator('#items a.cve-row[data-cve="CVE-2098-0001"]')
    assert row.locator(".cve-last .cve-what").inner_text() == "Added to CISA\u2019s KEV list" and row.locator(".cve-last").get_attribute("data-g") == "exploitation"
    pg.locator("#filters [data-f='later']").click()
    rows = pg.locator("#items .go-row")
    assert [r.get_attribute("data-go") for r in rows.all()] == ["essentials", "exploited"]
    assert rows.last.inner_text().replace("\n", " ") == "Exploited Flaws under attack \u203a"
    go = rows.first.get_attribute("data-go")
    rows.first.click()
    assert pg.evaluate("filter") == go
    pg.go_back()
    assert until(pg, "filter === 'later'")
    pg.locator("#filters [data-f='exploited']").click()  # a sidebar pick is a step too
    pg.go_back()
    assert until(pg, "filter === 'later'"), "back returns to the list picked before"
    assert pg.problems == []


def test_tracked_rows_stay_unread_when_a_sync_redraws_read_state(browser):
    """A sync or another tab redraws only which rows are read (refreshRead); a CVE with an event not yet seen stays bold."""
    pg, newer, older = open_cve_site(browser, viewport={"width": 1440, "height": 900})
    pg.evaluate("""() => {
      cveInfo['CVE-2098-0001'] = { name: 'Today flaw', kev: { added: '2098-01-01' }, last: ['exploitation', 'Added to CISA\u2019s KEV list', new Date().toISOString()], latest: new Date().toISOString() };
      toggleTrack('CVE-2098-0001');
      later[nvdUrl('CVE-2098-0001')][1] = Date.now() - 864e5; saveLater(); readSet.delete(seenKey('CVE-2098-0001')); }""")  # tracked a day before an event not yet seen
    pg.locator("#filters [data-f='tracked']").click()
    row = pg.locator('#items a.cve-row[data-cve="CVE-2098-0001"]')
    assert "read" not in row.get_attribute("class").split()
    pg.evaluate("refreshRead()")
    assert "read" not in row.get_attribute("class").split(), "still unseen after a redraw"
    pg.evaluate("readSet.add(seenKey('CVE-2098-0001')); refreshRead()")
    assert "read" in row.get_attribute("class").split(), "and read once seen"
    assert pg.problems == []


def test_tracking_a_cve_lists_it_marks_its_stories_and_flags_new_events(browser):
    pg, newer, older = open_cve_site(browser, viewport={"width": 1440, "height": 900})
    assert pg.locator("#filters [data-f='tracked']").count() == 1  # always listed
    pg.goto(f"{URL.rstrip('/')}/cve/{CVE_ID}")  # a link straight to it
    pg.locator(".cve-track").wait_for()
    pg.locator(".cve-track").click()
    assert pg.locator(".cve-track").get_attribute("aria-pressed") == "true" and pg.locator(".cve-track").inner_text() == "Tracking"
    key = f"https://nvd.nist.gov/vuln/detail/{CVE_ID}"
    assert pg.evaluate("k => later[k][0]", key) == 1  # kept with Read later, so sync carries it
    pg.keyboard.press("Escape")
    entry = pg.locator("#filters [data-f='tracked']")
    assert entry.locator(".f-name").inner_text() == "Tracked" and entry.locator(".f-count").count() == 0  # tracked just now: nothing new
    assert pg.locator(f'a.card[href="{newer}"]').evaluate("a => a.classList.contains('tracked')")
    assert pg.locator(f'a.card[href="{newer}"] .card-tracked').is_visible()
    # A new event (the next build's latest is later): unread until the page is opened.
    pg.evaluate("id => { cveInfo[id].latest = '2099-02-01T00:00:00+00:00'; renderFilters(); }", CVE_ID)
    assert entry.locator(".f-count").inner_text().startswith("1")
    entry.click()
    row = pg.locator("a.cve-row")
    assert row.count() == 1 and "read" not in row.get_attribute("class") and row.locator(".card-title").inner_text() == CVE_ID
    row.click()
    pg.locator(".cve-timeline li").first.wait_for()
    assert pg.evaluate("location.pathname") == f"/cve/{CVE_ID}"
    assert entry.locator(".f-count").count() == 0  # seen
    pg.locator(".cve-track").click()
    pg.keyboard.press("Escape")
    assert pg.evaluate("trackedIds()") == []
    assert pg.problems == []


def test_on_a_phone_a_swipe_slides_a_cve_page_off_the_story_it_came_from(browser):
    pg, newer, older = open_cve_site(browser, viewport={"width": 390, "height": 800}, has_touch=True, is_mobile=True)
    pg.locator(f'a.card[href="{newer}"]').click()
    doc = pg.frame_locator("#reader-body iframe:not(.loading)")
    pg.evaluate("""() => { window.slid = []; new MutationObserver(m => m.forEach(r => r.addedNodes.forEach(n => n.classList?.contains('cve-page') && slid.push(n.getAnimations().length))))
      .observe(document.getElementById('reader-body'), { childList: true }); }""")
    doc.locator(".tldr a.cve-link").click()
    pg.locator(".cve-page h1").wait_for()
    assert pg.evaluate("slid") == [1]  # drawn once, sliding on over the story
    pg.evaluate("window.storyFrame = document.querySelector('#reader-body iframe:not(.loading)')")
    assert pg.evaluate("!!storyFrame && storyFrame.isConnected")  # the story stays beneath
    pg.evaluate("() => { dragStart(10); dragMove(120); }")
    assert pg.locator(".cve-page").evaluate("e => getComputedStyle(e).transform") != "none"  # the page follows the finger
    assert pg.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--drag').trim() || '0'") in ("0", "")  # the reader stays put
    pg.evaluate("() => { dragMove(300); dragEnd(); }")
    pg.wait_for_function("() => readerFor !== null")
    assert pg.evaluate("readerFor") == newer and pg.locator(".cve-page").count() == 0
    assert pg.evaluate("document.querySelector('#reader-body iframe:not(.loading)') === storyFrame")  # the same frame, not a reload
    assert pg.problems == []


def test_on_a_phone_back_slides_a_cve_page_off_its_story(browser):
    pg, newer, older = open_cve_site(browser, viewport={"width": 390, "height": 800}, has_touch=True, is_mobile=True)
    pg.locator(f'a.card[href="{newer}"]').click()
    pg.frame_locator("#reader-body iframe:not(.loading)").locator(".tldr a.cve-link").click()
    pg.locator(".cve-page h1").wait_for()
    pg.wait_for_timeout(400)  # slid on
    pg.locator("#reader-close").click()  # the phone's back arrow
    pg.wait_for_function("() => readerFor !== null")
    assert pg.evaluate("document.querySelector('.cve-page')?.getAnimations().length") == 1  # still sliding off
    pg.wait_for_function("() => !document.querySelector('.cve-page')")
    assert pg.evaluate("readerFor") == newer
    assert pg.problems == []


def test_a_cve_pages_story_count_searches_for_its_stories(browser):
    pg, newer, older = open_cve_site(browser, viewport={"width": 1440, "height": 900})
    pg.evaluate(f"openCve('{CVE_ID}')")
    pg.locator(".cve-page a.lab.m").click()
    assert pg.locator("#palette").is_visible() and pg.locator("#palette-q").input_value() == CVE_ID
    assert sorted(pg.evaluate("pal.results.map(i => i.url)")) == sorted([newer, older])  # by the CVEs they name, not their text
    pg.keyboard.press("Escape")
    pg.evaluate(f"items.find(i => i.url === {json.dumps(older)}).cves = []; openCve('{CVE_ID}')")  # one story left
    pg.locator(".cve-page h1").wait_for()
    assert pg.locator(".cve-page .lab").count() > 0 and pg.locator(".cve-page a.lab.m").count() == 0, "one story: it's in the timeline"
    assert pg.problems == []


def test_a_storys_row_says_what_changed_since_without_a_second_age(browser):
    """A CVE's newer standing shows under the story, in the timeline's color, with no age of its own: the row's age is the one."""
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    pg.evaluate("""() => { const i = items[0]; i.cves = ['CVE-2098-0009'];
      cveInfo['CVE-2098-0009'] = { status: ['exploitation', 'Added to CISA\u2019s KEV list', new Date(Date.now() + 6e4).toISOString()] };
      renderItems(true); }""")
    line = pg.locator("#items a.card").first.locator(".cve-last")
    assert line.locator(".cve-what").inner_text() == "Added to CISA\u2019s KEV list" and line.get_attribute("data-g") == "exploitation"
    assert line.locator("time").count() == 0 and pg.locator("#items a.card").first.locator(".card-foot time").count() == 1
    assert pg.problems == []


def test_back_from_a_story_opened_on_a_cve_page_returns_to_the_cve(browser):
    pg, newer, older = open_cve_site(browser, viewport={"width": 1440, "height": 900})
    pg.goto(f"{URL.rstrip('/')}/cve/{CVE_ID}")
    pg.locator(".cve-timeline li").first.wait_for()
    pg.locator(f'.cve-page .ev-t a[href="{older}"]').click()
    pg.wait_for_function("() => readerFor !== null")
    pg.go_back()
    pg.wait_for_function("() => readerCve !== null")
    assert pg.evaluate("location.pathname") == f"/cve/{CVE_ID}" and pg.locator(".cve-page h1").inner_text() == CVE_ID
    assert pg.problems == []


def test_a_storys_heading_links_its_cve_page_on_the_date_line(browser):
    pg, newer, older = open_cve_site(browser, viewport={"width": 1440, "height": 900})
    pg.locator(f'a.card[href="{newer}"]').click()
    doc = pg.frame_locator("#reader-body iframe:not(.loading)")
    link = doc.locator(".meta a.cve-in")
    assert link.inner_text().strip() == CVE_ID and doc.locator(".meta").inner_text().strip().endswith(f"\u00b7 {CVE_ID}")  # last on the date line
    assert doc.locator(".meta .flag .cve-in").count() == 0  # not on the flag line
    link.click()
    pg.wait_for_function("() => readerCve !== null")
    assert pg.locator(".cve-page h1").inner_text() == CVE_ID
    assert pg.problems == []


def test_a_story_naming_several_cves_lists_them_from_the_date_line(browser):
    def several(data):
        cve_stories(data)
        newer = next(i for i in data["items"] if i["url"] == data["flagged"][0])
        newer["cves"] = ["CVE-2026-5678", CVE_ID]
        data["cves"]["CVE-2026-5678"] = {"latest": "2026-12-01T00:00:00+00:00"}  # on the site, not looked up yet: no name or score
    pg = open_site(browser, patch=several, viewport={"width": 1440, "height": 900})
    pg.context.route(f"**/cves/{CVE_ID}.json", lambda r: r.fulfill(json=CVE_PAGE))
    pg.context.route("**/cves/CVE-2026-5678.json", lambda r: r.fulfill(json={"id": "CVE-2026-5678"}))  # every CVE in the summary has a page
    newer = pg.evaluate("fetch('/data.json').then(r => r.json()).then(d => d.flagged[0])")
    pg.locator(f'a.card[href="{newer}"]').click()
    doc = pg.frame_locator("#reader-body iframe:not(.loading)")
    menu = doc.locator(".meta .cve-menu")
    assert menu.locator("summary").inner_text().strip() == "2 CVEs"
    menu.locator("summary").click()
    rows = [" ".join(t.split()) for t in menu.locator("li").all_inner_texts()]
    box, col = menu.locator("ul").bounding_box(), doc.locator("main .meta").bounding_box()
    assert box["x"] >= col["x"] - 1 and box["x"] + box["width"] <= col["x"] + col["width"] + 1  # within the column
    assert rows == [f"{CVE_ID} Widget Use-After-Free 9.8", "CVE-2026-5678 Details coming"]  # on CISA's list first
    menu.locator("li a").first.click()
    pg.wait_for_function("() => readerCve !== null")
    assert pg.evaluate("readerCve") == CVE_ID
    assert pg.problems == []


def test_a_cve_page_not_looked_up_yet_says_its_details_are_coming(browser):
    pg, newer, older = open_cve_site(browser, viewport={"width": 1440, "height": 900})
    pg.context.unroute(f"**/cves/{CVE_ID}.json")
    pg.context.route(f"**/cves/{CVE_ID}.json", lambda r: r.fulfill(json={"id": CVE_ID, "timeline": []}))  # the build made it, NVD not read yet
    pg.evaluate("cvePages.clear()")
    pg.evaluate(f"openCve('{CVE_ID}')")
    assert pg.locator(".cve-wait").inner_text() == "Its details arrive with the next builds."
    pg.context.unroute(f"**/cves/{CVE_ID}.json")
    for page, says in (({"checked": "2026-12-07T01:27:00+00:00"}, "The CVE record"),  # looked up: no record out yet
                       ({"checked": "2026-12-07T01:27:00+00:00", "published": "2026-12-06T15:00:00+00:00"}, "NVD")):  # out, NVD behind
        pg.context.unroute(f"**/cves/{CVE_ID}.json")
        body = {"id": CVE_ID, "timeline": [], **page}
        pg.context.route(f"**/cves/{CVE_ID}.json", lambda r, *_, body=body: r.fulfill(json=body))  # Playwright passes the request too
        pg.evaluate("() => { cvePages.clear(); closeReader(); }")
        pg.evaluate(f"openCve('{CVE_ID}')")
        assert until(pg, f"document.querySelector('.cve-wait')?.textContent.startsWith('{says}')"), says
    assert pg.problems == []


def stack_stories(data):
    """cve_stories, plus: the newer (flagged, security) story's CVE affects widget co / widget; an Engineering story names
    Widget in its headline; a security story names it only in its summary."""
    cve_stories(data)
    data["cves"][CVE_ID]["sys"] = ["widget co / widget", "acme / router firmware"]
    eng = next(i for i in data["items"] if i["category"] == "engineering")
    eng["title"] = "Widget 5.0 ships a faster scheduler"
    sec = next(i for i in data["items"] if i["category"] == "security" and not i.get("cves"))
    sec["title"], sec["summary"] = "A new botnet spreads", "It also mentions Widget in passing."
    data["eng"], data["sec"] = eng["url"], sec["url"]


def test_exposure_collects_the_security_stories_about_what_you_run(browser):
    pg = open_site(browser, patch=stack_stories, viewport={"width": 1440, "height": 900})
    pg.context.route(f"**/cves/{CVE_ID}.json", lambda r: r.fulfill(json=CVE_PAGE))
    pg.context.route("**/stack-names.json", lambda r: r.fulfill(json={"vendors": [["Microsoft", 3], ["Acme", 1]], "aliases": {"Exchange Server": ["Microsoft Exchange"]},
                                                                       "products": [["Exchange Server", "Microsoft", 2], ["Router Firmware", "Acme", 1]]}))
    d = pg.evaluate("fetch('/data.json').then(r => r.json())")
    newer, older, eng, sec = d["flagged"][0], d["flagged"][1], d["eng"], d["sec"]
    entry = pg.locator("#filters [data-f='stack']")
    assert entry.locator(".f-name").inner_text() == "Exposure"  # always listed
    entry.click()
    assert pg.locator("#items .empty").inner_text().startswith("Add the vendors and products you run")
    tries = pg.locator(".stack-try").all_inner_texts()
    assert "widget co" in tries and "acme" not in tries, "only vendors with stories about them directly; acme is only a component"
    pg.evaluate("renderItems()")
    assert pg.locator(".stack-try").all_inner_texts() == tries, "drawn once, not on every redraw"
    field, menu = pg.locator(".stack-add input"), pg.locator("#stack-suggest")
    names = lambda: [li.locator(".nm").inner_text() for li in menu.locator("li:not(.head)").all()]
    right = lambda name: menu.locator("li:not(.head)").filter(has=pg.locator(".nm", has_text=name)).first.locator(".meta").inner_text()
    field.click()
    assert menu.is_visible() and field.get_attribute("aria-expanded") == "true"  # a combobox, with the site's own menu
    pg.wait_for_function("() => stackNames !== null")  # CISA's names, fetched as the field opened
    # Before typing: presets and signals, then the lists to open; never a wall of names.
    assert [n.split(" ")[0] for n in names()] == ["Act", "Exploit", "Exploited", "Proof", "Ransomware", "Trending", "CVSS", "EPSS", "Vendors", "Products"]
    assert right("Exploited") == "2 stories" and right("Trending") == "None now" and right("Vendors").startswith("3")  # Acme, Microsoft, widget co
    menu.locator("li.open", has_text="Vendors").dispatch_event("click")
    assert [h.upper() for h in menu.locator("li.head").all_inner_texts()] == ["WITH STORIES NOW"]  # every vendor here has stories
    assert names()[1:] == ["Microsoft", "Acme", "widget co"] and right("widget co") == "2 stories"  # most first; one Acme, CISA's spelling
    menu.locator("li.name", has_text="widget co").dispatch_event("click")
    assert pg.evaluate("stack") == ["widget co"] and field.input_value() == "" and menu.is_hidden()  # in, and the menu closed
    assert pg.evaluate("document.activeElement.matches('.stack-add input')")  # focus stays, for the keyboard
    field.click()
    assert menu.is_visible() and names()[0].startswith("Act")  # a click opens it again, at the top
    field.press("Escape")
    assert sorted(pg.evaluate("shown.map(i => i.url)")) == sorted([newer, older])  # both name the CVE that affects widget co / widget
    row = pg.locator(f'a.card[href="{newer}"]')
    assert row.locator(".stack-terms").inner_text() == "Affects widget" and row.locator(".card-stack").is_visible()  # why: the product its CVE affects
    # Typed: the best match is chosen, so Enter takes it; Esc clears what's typed.
    field.fill("rout")
    assert menu.locator("li").first.get_attribute("aria-selected") == "true" and menu.locator("li .nm b").first.inner_text() == "Rout"
    field.fill("xyz")
    field.press("Escape")
    assert menu.is_hidden() and field.input_value() == "" and pg.evaluate("document.body.classList.contains('reading')") is False
    field.fill("Widget")
    field.press("Enter")  # the site's own "widget", not a new keyword
    assert pg.evaluate("stack") == ["widget co", "widget"]
    assert pg.evaluate("u => !inStack(items.find(i => i.url === u))", eng)  # Engineering: not a security story
    assert pg.evaluate("u => !inStack(items.find(i => i.url === u))", sec)  # Widget only in its summary
    # Exclusions and signals narrow; the sentence says so.
    field.fill("Router")
    menu.locator("li.exclude").dispatch_event("click")
    assert pg.evaluate("stackNot") == ["Router"] and pg.evaluate("shown.length") == 0  # the CVE affects acme / router firmware too
    assert " ".join(pg.locator(".stack-chips").inner_text().split()) == "widget co × or widget × but not Router ×"
    pg.locator('[data-unnot="Router"]').click()
    assert menu.is_hidden()  # a removal leaves it closed too
    field.click()
    menu.locator("li.signal", has_text="Trending").dispatch_event("click")
    assert pg.evaluate("stackSignals") == ["trending"] and pg.locator("#items .empty").inner_text() == "No stories match right now."
    pg.locator('[data-unsignal="trending"]').click()
    field.click()
    menu.locator("li.preset", has_text="Act now").dispatch_event("click")
    assert pg.evaluate("stackSignals") == ["exploited", "cvss9"] and pg.evaluate("shown.length") == 2
    assert " ".join(pg.locator(".stack-chips").inner_text().split()) == "widget co × or widget × · Exploited × · CVSS 9+ ×"
    assert entry.locator(".f-count").inner_text().startswith("2")
    # A pasted list adds every name, spelled as the menu has it.
    field.evaluate("el => { const dt = new DataTransfer(); dt.setData('text', 'acme\\nMicrosoft Exchange, nginx'); el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true })); }")
    pg.wait_for_function("() => stack.length === 5")
    assert pg.evaluate("stack") == ["widget co", "widget", "Acme", "Microsoft Exchange", "nginx"]
    pg.locator("#filters [data-f='all']").click()
    assert pg.locator(f'a.card[href="{newer}"] .card-stack').is_visible() and pg.locator(f'a.card[href="{newer}"] .stack-terms').count() == 0  # the icon in every list
    pg.locator(f'a.card[href="{newer}"]').click()
    flag = pg.frame_locator("#reader-body iframe:not(.loading)").locator(".meta .flag")
    assert flag.inner_text().strip().endswith("in Exposure")
    pg.evaluate(f"openCve('{CVE_ID}')")
    page = pg.locator(".cve-page")
    page.locator(".cve-timeline li").first.wait_for()
    assert "IN EXPOSURE" in [t.strip().upper() for t in page.locator(".lab").all_inner_texts()]
    assert page.locator(".cve-sec").first.locator(".cve-line .mine").inner_text() == "In Exposure"  # widget co / widget, listed first
    pg.keyboard.press("Escape")
    pg.locator("#filters [data-f='stack']").click()
    pg.evaluate("setStack({ terms: [], not: [], signals: [] })")
    assert pg.locator("#items .empty").count() == 1
    assert pg.problems == []


@pytest.mark.parametrize("context", [{"viewport": {"width": 1440, "height": 900}},
                                     {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}])
def test_exposure_folds_a_long_stack(browser, context):
    """Past six names, five show and "N more" opens the rest; exclusions, signals and a name just added always show."""
    pg = open_site(browser, patch=stack_stories, **context)
    held = []  # the names, held back until the field has text in it
    pg.context.route("**/stack-names.json", lambda r: r.continue_() if held else held.append(r))
    said = lambda: " ".join(pg.locator(".stack-chips").inner_text().replace("×", "").split())
    pg.evaluate("setStack({ terms: ['widget', 'n2', 'n3', 'n4', 'n5', 'n6'], not: ['n0'], signals: ['exploited'] })")
    pg.evaluate("document.querySelector(\"#filters [data-f='stack']\").click()")
    pg.wait_for_selector(".stack-chips")
    assert said() == "widget or n2 or n3 or n4 or n5 or n6 but not n0 · Exploited", "six names: nothing to fold"
    stories = pg.locator("#items a.card").count()
    pg.evaluate("setStack({ terms: [...stack, 'n7', 'n8'] })")
    assert said() == "widget or n2 or n3 or n4 or n5 or 3 more names but not n0 · Exploited"
    assert pg.locator("#items a.card").count() == stories, "hidden names still match"
    field, more = pg.locator(".stack-add input"), pg.locator(".stack-more")
    field.fill("n9")
    field.press("Escape")  # closes the menu, and clears the field
    pg.evaluate("addTerms(['n9'])")
    assert said() == "widget or n2 or n3 or n4 or n5 or n9 or 3 more names but not n0 · Exploited", "the name just added shows"
    pg.evaluate("document.querySelector('.stack-add input').value = 'half typed'")
    held[0].continue_()  # the names arrive, which redraws the list
    assert until(pg, "stackNames !== null") and field.input_value() == "half typed", "a redraw keeps what's typed"
    assert more.get_attribute("aria-expanded") == "false"
    more.click()
    assert said() == "widget or n2 or n3 or n4 or n5 or n6 or n7 or n8 or n9 Show fewer but not n0 · Exploited"
    assert more.get_attribute("aria-expanded") == "true" and field.input_value() == "half typed"
    assert pg.evaluate("document.activeElement.className").endswith("stack-more"), "focus stays on the control"
    pg.reload()
    assert until(pg, "typeof items !== 'undefined' && items.length > 0")
    pg.evaluate("document.querySelector(\"#filters [data-f='stack']\").click()")
    assert "Show fewer" in said(), "kept on this device"
    more.press("Enter")
    assert said() == "widget or n2 or n3 or n4 or n5 or 4 more names but not n0 · Exploited"
    pg.locator("[data-unstack='n2']").click()
    assert said() == "widget or n3 or n4 or n5 or n6 or 3 more names but not n0 · Exploited", "the next name moves up"
    pg.evaluate("addTerms(['n10']); filter = 'all'; renderItems(true); filter = 'stack'; renderItems(true)")
    assert said() == "widget or n3 or n4 or n5 or n6 or 4 more names but not n0 · Exploited", "after another list, folded with the rest"
    assert pg.problems == []


def test_exposure_feed_lists_what_the_page_lists(browser):
    pg = open_site(browser, viewport={"width": 1300, "height": 900})  # the server's own stories, as the feed reads them
    seen = 0
    for st in ({"terms": ["Microsoft", "Linux"], "not": [], "signals": []}, {"terms": [], "not": [], "signals": ["exploited"]}, {"terms": ["PHP"], "not": ["Siemens"], "signals": ["poc"]}):
        page = pg.evaluate("st => { setStack(st); return items.filter(inStack).map(i => i.url).sort(); }", st)
        feed = pg.evaluate("q => fetch('/stack-feed?' + q).then(r => r.text())", pg.evaluate("st => Stack.toQuery(st)", st))
        assert sorted(html.unescape(u) for u in re.findall(r"<item><title>.*?</title><link>(.*?)</link>", feed)) == page, st
        seen += len(page)
    assert seen > 0  # something was compared
    assert pg.problems == []


def test_exposure_takes_long_names_odd_keys_and_its_limits(browser):
    pg = open_site(browser, patch=stack_stories, viewport={"width": 1440, "height": 900})
    pg.evaluate("localStorage.setItem('stackSignals', JSON.stringify(['constructor', 'exploited']))")  # a key every object has
    pg.reload()
    assert until(pg, "typeof items !== 'undefined' && items.length > 0")
    assert pg.evaluate("stackSignals") == ["exploited"], "an unknown key is dropped, not run"
    long = "SIMATIC S7-1500 CPU 1518-4 PN/DP MFP Firmware Extended Edition"  # 62 characters
    pg.evaluate("n => { setStack({ signals: [] }); const k = items.findIndex(x => x.category === 'security'); items[k] = { ...items[k], title: `${n} flaw` }; stackMemo.clear(); }", long)
    pg.evaluate("n => addTerms([n])", long)
    assert pg.evaluate("stack") == [long] and pg.evaluate("items.filter(inStack).length") >= 1, "a long name goes in whole, and matches"
    pg.evaluate("setStack({ terms: [], signals: ['exploited'] })")
    pg.locator("#filters [data-f='stack']").click()
    field = pg.locator(".stack-add input")
    field.fill(long)
    pg.locator("#stack-suggest li.rule").first.dispatch_event("click")
    assert pg.evaluate("stack") == [long], "typed, it goes in whole too"
    field.click()
    pg.locator("#stack-suggest li.preset", has_text="Act now").dispatch_event("click")
    assert pg.evaluate("stackSignals") == ["exploited", "cvss9"], "a preset adds to the signals set"
    pg.evaluate("setStack({ not: Array.from({ length: 50 }, (_, k) => `x${k}`) })")
    field.click()
    field.fill("Edge")
    pg.locator("#stack-suggest li.exclude").dispatch_event("click")
    assert pg.evaluate("stackNot.length") == 50 and pg.inner_text("#status") == "You can exclude up to 50 names"
    assert pg.problems == []


@pytest.mark.parametrize("width", [320, 1440])
@pytest.mark.parametrize("name", ["Cisco Secure Firewall Threat Defense (FTD) Software", "W" * 78])
def test_long_names_wrap_inside_their_box(browser, width, name):
    """A name too long for its line, with spaces or without, wraps: Exposure's and Settings' chips, a list's empty message,
    a headline and search's results all stay inside what holds them."""
    pg = open_site(browser, patch=stack_stories, viewport={"width": width, "height": 900})
    # Text measured by its own range: an element's box can fit while its words run past it.
    past = lambda sel, box: pg.evaluate("""([sel, box]) => { const els = [...document.querySelectorAll(sel)];
      return els.length ? Math.max(...els.map(e => { const r = document.createRange(); r.selectNodeContents(e);
        return Math.max(r.getBoundingClientRect().right, e.getBoundingClientRect().right) - e.closest(box).getBoundingClientRect().right; })) : 'missing'; }""", [sel, box])
    pg.evaluate("n => { const k = items.findIndex(i => i.category === 'security'); items[k] = { ...items[k], title: `${n} flaw` }; stackMemo.clear(); setStack({ terms: ['PHP', n], not: [`${n}x`] }); }", name)
    pg.evaluate("document.querySelector(\"#filters [data-f='stack']\").click()")
    pg.wait_for_selector(".stack-chip.not")
    assert pg.locator(".stack-edit .stack-chip").count() == 3 and past(".stack-edit .stack-chip", ".stack-edit") < 0
    pg.evaluate("setStack({ not: [] }); renderItems()")
    assert past("#items .card-title", "a.card") <= 0
    pg.evaluate("n => { query = `${n}zz`; renderItems(); }", name)
    assert past("#items .empty", "#items") <= 0
    pg.evaluate("query = ''; renderItems()")
    pg.evaluate("n => { mutedWords = [n]; mutedPubs = [n]; openSettings('filters'); }", name)
    assert pg.locator("#settings-main .stack-chip").count() == 2 and past("#settings-main .stack-chip", ".st-group") < 0
    pg.evaluate("mutedWords = []; mutedPubs = []; document.getElementById('settings').close(); openPalette()")
    pg.locator("#palette-q").fill(name)
    pg.wait_for_selector("#palette-list .p-title")
    assert past("#palette-list .p-title", "#palette-list") <= 0
    assert pg.problems == []


def box(pg, sel):
    return pg.locator(sel).bounding_box()


@pytest.mark.parametrize("width", [641, 700, 768, 820, 1024])
def test_the_reader_bars_buttons_never_overlap_or_shrink(browser, width):
    """With audio, the bar is at its fullest: every button keeps its size and its own place beside search and settings."""
    url = max(json.load(urllib.request.urlopen(URL + "/data.json"))["items"], key=lambda i: len(i["publisher"]))["url"]
    pg = open_site(browser, audio={url: timed(32)}, viewport={"width": width, "height": 800})
    pg.evaluate("u => openReader(storyOf(u))", url)
    pg.locator("#reader-listen").wait_for()
    ids = ["reader-close", "reader-listen", "reader-send", "reader-later", "reader-unread", "reader-format", "search-btn", "menu-btn"]
    boxes = [b for b in (box(pg, f"#{i}") for i in ids) if b]  # search is in the sidebar on wide screens
    assert all(b["width"] == 36 for b in boxes), boxes
    assert all(a["x"] + a["width"] <= b["x"] for a, b in zip(boxes, boxes[1:])), boxes
    assert pg.problems == []


def test_the_readers_menus_fit_small_screens(browser):
    """Share stays off a narrow phone's left edge; Display options scrolls on a phone held sideways, its rows at full height."""
    pg = open_site(browser, viewport={"width": 320, "height": 640}, is_mobile=True, has_touch=True)
    pg.evaluate("openReader(items[0])")
    pg.click("#reader-send")
    b = box(pg, "#send-pop")
    assert b["x"] >= 0 and b["x"] + b["width"] <= 320, b
    pg = open_site(browser, viewport={"width": 844, "height": 390})
    pg.evaluate("openReader(items[0])")
    pg.click("#reader-format")
    b = box(pg, "#format-pop")
    assert b["y"] + b["height"] <= 390, b
    assert pg.evaluate("""() => { const r = [...document.querySelectorAll('#format-pop > *')].filter(e => e.offsetHeight).map(e => e.getBoundingClientRect());
      return r.every((a, n) => !n || a.top >= r[n - 1].bottom - 1) }"""), "no row over another"
    pg.locator("#format-fluid").scroll_into_view_if_needed()
    b = box(pg, "#format-fluid")
    assert b["y"] + b["height"] <= 390, "the last row can be reached"
    assert pg.problems == []


def test_a_narrow_window_keeps_the_reader_and_search_whole(browser):
    """A scrollbar's room doesn't push the reader off the left edge, and the sidebar's search stays on one line."""
    pg = open_site(browser, viewport={"width": 600, "height": 800})
    pg.evaluate("openReader(items[0])")
    assert until(pg, "!document.getAnimations().some(a => a instanceof CSSTransition)")
    assert box(pg, "#reader")["x"] == 0
    pg = open_site(browser, viewport={"width": 1024, "height": 800})
    one = box(pg, "#search")["height"]
    pg.evaluate("setCol('side', 360)")
    assert box(pg, "#search")["height"] == one
    assert pg.problems == []


def test_exposure_lists_component_matches_below_the_direct_ones(browser):
    """acme's router firmware is affected only through Widget's flaw (the CVE is named for Widget), so with "acme" alone
    its stories come under "Through components", unmarked elsewhere; adding "widget" makes them direct."""
    pg = open_site(browser, patch=stack_stories, viewport={"width": 1440, "height": 900})
    pg.locator("#filters [data-f='stack']").click()
    pg.evaluate("addTerms(['acme'])")
    order = lambda: pg.evaluate("[...document.querySelectorAll('#items > a.card, #items > .via-head, #items > .via-none')].map(e => e.matches('a') ? 'story' : e.className)")
    assert order()[:3] == ["via-none", "via-head", "story"], "nothing direct: said, then the component matches"
    assert "via widget" in pg.locator("#items a.card .stack-terms").first.inner_text()
    assert pg.evaluate("items.filter(inStack).every(i => !marked(i))"), "no crosshair elsewhere for a component match"
    assert pg.locator("#toast").inner_text() == "Added acme to Exposure" and pg.locator("#toast").is_visible(), "what happened, shown"
    pg.evaluate("addTerms(['widget'])")
    assert "via-head" not in order(), "now direct: no divider"
    assert pg.problems == []


def test_exposure_adds_from_a_cve_page_and_a_story_menu(browser):
    pg = open_site(browser, patch=stack_stories, viewport={"width": 1440, "height": 900})
    pg.context.route(f"**/cves/{CVE_ID}.json", lambda r: r.fulfill(json=CVE_PAGE))
    newer = pg.evaluate("fetch('/data.json').then(r => r.json()).then(d => d.flagged[0])")
    pg.evaluate(f"openCve('{CVE_ID}')")
    page = pg.locator(".cve-page")
    page.locator(".cve-timeline li").first.wait_for()
    watch = page.locator(".cve-sec").first.locator(".cve-line button.watch")
    assert watch.inner_text() == "Add"
    watch.click()
    assert pg.evaluate("stack") == ["widget"] and page.locator(".cve-sec").first.locator(".cve-line .mine").inner_text() == "In Exposure"
    pg.keyboard.press("Escape")
    pg.locator(f'a.card[href="{newer}"]').click()
    pg.keyboard.press("Escape")
    pg.locator("#card-more-btn").click()
    item = pg.locator("#more-watch")
    assert item.is_visible() and item.inner_text() == "Add widget co to Exposure"  # the CVE's own vendor
    item.click()
    assert pg.evaluate("stack") == ["widget", "widget co"]
    pg.locator("#card-more-btn").click()
    assert item.inner_text() == "Add acme to Exposure"  # the next, until none is left
    assert pg.problems == []


def test_security_holds_its_own_lists_and_folds_them_away(browser):
    pg = open_site(browser, patch=flag_some, viewport={"width": 1440, "height": 900})  # Exploited is listed only with a story
    names = lambda sel: [b.get_attribute("data-f") for b in pg.locator(sel).all()]
    top = names("#filters > .filter-btn")
    assert top[0] == "all" and "later" in top and not {"exploited", "tracked", "stack"} & set(top), top
    assert names("#f-sec .filter-btn") == ["exploited", "tracked", "stack"]  # Tracked always listed, like Exposure
    fold = pg.locator(".f-fold")
    sec = pg.locator("#filters [data-f='security']")
    assert fold.bounding_box()["x"] < sec.locator(".f-name").bounding_box()["x"] + 120, "beside the name, not past the count"
    fold.click()
    assert pg.locator("#f-sec").is_hidden() and pg.evaluate("filter") == "all", "folding picks no list"
    pg.reload(); pg.wait_for_selector("#filters .f-parent")
    assert pg.locator("#f-sec").is_hidden(), "kept folded"
    box = pg.locator(".f-parent .f-count").bounding_box()
    pg.mouse.click(box["x"] + 4, box["y"] + 4)  # anywhere on the row but the fold picks Security, the count too
    assert pg.evaluate("filter") == "security"
    pg.keyboard.press("g"); pg.keyboard.press("x")  # a list inside opens the group
    assert until(pg, "filter === 'stack'") and pg.locator("#f-sec").is_visible()
    pg.locator(".f-fold").click()
    assert pg.locator("#f-sec").is_visible(), "the list showing stays in view"
    assert pg.problems == []


def test_a_storys_cve_is_tracked_from_its_menu_or_with_t(browser):
    pg, newer, older = open_cve_site(browser, viewport={"width": 1440, "height": 900})
    pg.locator("#filters [data-f='exploited']").click()
    pg.locator(f'a.card[href="{newer}"]').click()
    pg.keyboard.press("Escape")
    pg.locator("#card-more-btn").click()
    item = pg.locator("#more-track")
    assert item.is_visible() and item.inner_text() == f"Track {CVE_ID}"
    item.click()
    assert pg.evaluate("trackedIds()") == [CVE_ID] and pg.inner_text("#status") == f"Tracking {CVE_ID}"
    assert pg.evaluate("document.activeElement.id") == "card-more-btn"
    pg.locator("#card-more-btn").click()
    assert item.inner_text() == f"Stop tracking {CVE_ID}"
    pg.keyboard.press("Escape")
    pg.locator(f'a.card[href="{newer}"]').focus()
    pg.keyboard.press("t")  # T on the focused row
    assert pg.evaluate("trackedIds()") == []
    pg.locator(f'a.card[href="{newer}"]').click()
    pg.keyboard.press("t")  # and on the open story
    assert pg.evaluate("trackedIds()") == [CVE_ID]
    pg.evaluate("setStack({ terms: ['widget'] })")
    card = pg.locator(f'a.card[href="{newer}"]')
    assert card.locator(".card-tracked").is_visible() and not card.locator(".card-stack").is_visible(), "one mark for yours: the shield"
    assert pg.problems == []


def test_exposure_syncs_between_devices(browser):
    size = {"viewport": {"width": 1300, "height": 900}}
    a = open_site(browser, url=SYNC_URL, **size)
    a.evaluate("() => setStack({ terms: ['Fortinet', 'PHP'], signals: ['exploited'] })")  # before sync: this device's stack goes in
    code = turn_on(a)
    a.keyboard.press("Escape")
    b = open_site(browser, url=SYNC_URL, **size)
    join(b, code)
    assert until(b, "stack.join() === 'Fortinet,PHP' && stackSignals.join() === 'exploited'", timeout=8000), "the new device takes the sync's stack, signals too"
    b.evaluate("() => { setStack({ terms: [...stack, 'nginx'], not: ['Edge'] }); syncNow(); }")  # signals untouched: kept
    assert until(a, "stack.join() === 'Fortinet,PHP,nginx' && stackNot.join() === 'Edge' && stackSignals.join() === 'exploited'", timeout=8000), "an edit reaches the other device, the parts it didn't touch kept"
    assert a.problems == [] and b.problems == []


def test_a_joining_devices_exposure_goes_in_and_still_follows(browser):
    """A device joins a sync that has no Exposure yet, so its own goes in. Its edit is then settled, not left pending, so
    a later edit on the other device reaches it."""
    size = {"viewport": {"width": 1300, "height": 900}}
    a = open_site(browser, url=SYNC_URL, **size)
    code = turn_on(a)
    a.keyboard.press("Escape")
    b = open_site(browser, url=SYNC_URL, **size)
    b.evaluate("() => setStack({ terms: ['Fortinet'] })")
    join(b, code)
    a.evaluate("syncNow()")
    assert until(a, "stack.join() === 'Fortinet'", timeout=8000), "the joining device's stack went in"
    assert until(b, "!stackPending", timeout=8000), "and is settled there"
    a.evaluate("() => { setStack({ terms: [...stack, 'PHP'] }); syncNow(); }")
    assert until(b, "stack.join() === 'Fortinet,PHP'", timeout=8000), "the other device's edit reaches it"
    assert a.problems == [] and b.problems == []


def test_a_device_with_a_fast_clock_takes_exposure_edits(browser):
    """A device whose clock runs an hour ahead edits Exposure; the server keeps it at its own time. A correct device's
    later edit still reaches the fast one."""
    size = {"viewport": {"width": 1300, "height": 900}}
    a = open_site(browser, url=SYNC_URL, **size)
    code = turn_on(a)
    a.keyboard.press("Escape")
    ctx = browser.new_context(**size)
    ctx.add_init_script("{ const real = Date.now; Date.now = () => real() + 3600e3; }")
    ctx.add_init_script(EXISTING_READER)
    fast = ctx.new_page()
    fast.problems = []
    fast.on("console", lambda m: fast.problems.append(m.text) if m.type == "error" else None)
    fast.goto(SYNC_URL)
    enter_list(fast)
    join(fast, code)
    fast.evaluate("() => { setStack({ terms: ['Fortinet'] }); syncNow(); }")
    assert until(fast, "!stackPending", timeout=8000)
    a.evaluate("syncNow()")
    assert until(a, "stack.join() === 'Fortinet'", timeout=8000)
    a.evaluate("() => { setStack({ terms: [...stack, 'PHP'] }); syncNow(); }")
    assert until(a, "!stackPending", timeout=8000)
    fast.evaluate("syncNow()")
    assert until(fast, "stack.join() === 'Fortinet,PHP'", timeout=8000), "the correct device's edit reaches the fast one"
    assert a.problems == [] and fast.problems == []


def test_tracked_cves_survive_pruning_while_on_the_site(browser):
    pg, newer, older = open_cve_site(browser, viewport={"width": 1440, "height": 900})
    key = f"https://nvd.nist.gov/vuln/detail/{CVE_ID}"
    gone = "https://nvd.nist.gov/vuln/detail/CVE-2020-0001"
    pg.evaluate("([k, g]) => { later[k] = [1, Date.parse('2020-01-01')]; later[g] = [1, Date.parse('2020-01-01')]; saveLater(); pruneRead(); }", [key, gone])
    assert pg.evaluate("Object.keys(later)") == [key]  # a CVE no story names any more goes after a week, like a story
    assert pg.problems == []


def test_a_row_shows_one_label_the_one_that_matters_most(browser):
    # Several at once is noise: an exploited essential says Exploited, an essential says Essential, and nothing says New.
    def both(data):
        flag_some(data)
        data["weekly"]["items"][0]["url"] = data["flagged"][0]  # exploited and essential
        # Essential only: the newest unflagged story, so its row is among the first rendered whatever the week's picks are
        fresh = max((i for i in data["items"] if "exploited" not in i), key=lambda i: i.get("published") or i["date"])
        data["weekly"]["items"][1]["url"] = fresh["url"]
    pg = open_site(browser, patch=both, viewport={"width": 390, "height": 800}, has_touch=True, is_mobile=True)
    sec = pg.evaluate("fetch('/data.json').then(r => r.json()).then(d => d.flagged[0])")
    meta = lambda u: pg.locator(f'a.card[href="{u}"] .card-meta > :not(.card-src)')
    assert meta(sec).count() == 1 and meta(sec).first.get_attribute("class") == "exploited"
    ess = pg.evaluate("[...picks.keys()].find(u => !items.find(i => i.url === u).exploited)")
    assert meta(ess).count() == 1 and meta(ess).first.text_content() == "Essential"  # text_content: offscreen rows aren't rendered
    assert pg.locator("a.card .new").count() == 0
    assert pg.locator(f'a.card[href="{sec}"] .card-src').evaluate("e => e.scrollWidth <= e.clientWidth")  # the source stays whole
    assert pg.problems == []


def test_a_supply_chain_attack_says_compromised_and_a_workaround_says_mitigation_only(browser):
    def two(data):
        unflag(data)
        sec = [i for i in data["items"] if i["category"] == "security"]
        sec[0]["exploited"] = {"kev": [], "at": "t", "kind": "compromise"}
        sec[1]["exploited"] = {"kev": [], "at": "t", "kind": "flaw", "fix": "mitigation"}
        data["flagged"] = [sec[0]["url"], sec[1]["url"]]
    pg = open_site(browser, patch=two, viewport={"width": 1440, "height": 900})
    worm, flaw = pg.evaluate("fetch('/data.json').then(r => r.json()).then(d => d.flagged)")
    part = lambda u, sel: pg.locator(f'a.card[href="{u}"] .exploited {sel}')
    assert part(worm, ".x-word").text_content() == "Compromised" and part(worm, ".fix-pill").count() == 0  # steps, not a patch
    ink = lambda u: part(u, ".x-word").evaluate("e => getComputedStyle(e).color")
    assert ink(worm) != ink(flaw)  # a warning's yellow, not the ink an exploited flaw with a remedy leads in
    assert part(flaw, ".x-word").text_content() == "Exploited" and part(flaw, ".mitigation").text_content() == "Mitigation only"
    assert pg.problems == []


def test_the_exploited_list_is_only_there_when_it_has_stories(browser):
    pg = open_site(browser, patch=unflag, viewport={"width": 1440, "height": 900})
    assert pg.locator("#filters [data-f='exploited']").count() == 0


def test_picking_a_topic_closes_the_open_story(browser):
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    assert pg.locator("#list-back").is_hidden()  # wide screens keep the topics beside the list: nothing to go back to
    for topic in ("all", "security"):  # the current topic too, as in Feedbin
        pg.locator("a.card").first.click()
        pg.wait_for_selector("#reader-body iframe:not(.loading)")
        pg.click(f"#filters .filter-btn[data-f='{topic}']")
        wait_until_closed(pg)
        pg.locator("#reader-body iframe").first.wait_for(state="detached")
        assert pg.evaluate("location.pathname") == "/" and pg.locator("a.card[aria-current]").count() == 0
        assert pg.locator(f"#filters .filter-btn.active").get_attribute("data-f") == topic
    assert pg.problems == []


def test_sidebar_counts_unread_stories(browser):
    pg = open_site(browser, patch=lambda d: d.update(editions=[]), viewport={"width": 1440, "height": 900})  # stories' counts: editions count apart
    # Security's count sits in its row beside the fold, with "unread" for screen readers in the button
    count = lambda f: pg.locator(f"#filters [data-f='{f}']").evaluate(
        "b => b.closest('.f-parent') ? b.closest('.f-parent').querySelector(':scope > .f-count').textContent + ' unread' : b.querySelector('.f-count').textContent")
    total = pg.evaluate("items.length")
    first = pg.evaluate("shown[0]")
    topic = pg.evaluate("c => cat(c)", first["category"])
    before = int(count(topic).split()[0])
    assert count("all") == f"{total} unread"
    pg.locator("a.card").first.click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    assert count("all") == f"{total - 1} unread" and count(topic) == f"{before - 1} unread"
    pg.click("#reader-unread")  # marking it unread puts it back
    assert count("all") == f"{total} unread" and count(topic) == f"{before} unread"
    pg.evaluate("items.forEach(i => readSet.add(i.url)); renderFilters()")
    assert pg.locator("#filters .f-count").count() == 0 and pg.locator("#filters .filter-btn").count() > 2  # all read: no counts, topics stay
    assert pg.problems == []


def first_visit(browser, generated_at):
    """A first visit (no 'since' yet) to data with known times: seven stories in the last day, the rest three days and
    more before, and one essential among the old ones. Returns the page and the old essential's URL."""
    ctx = browser.new_context(viewport={"width": 1100, "height": 900})
    now = datetime.now(timezone.utc)
    iso = lambda t: t.isoformat(timespec="seconds")
    def known(route):
        data = route.fetch().json()
        data["generated_at"] = iso(generated_at(now))
        for n, i in enumerate(data["items"]):
            i["added"] = i["published"] = iso(now - (timedelta(hours=n + 1) if n < 7 else timedelta(days=3, hours=n)))
        data["weekly"] = {"window_start": (now - timedelta(days=6)).date().isoformat(), "window_end": now.date().isoformat(),
                          "items": [{"url": data["items"][-1]["url"], "why": "Patch now."}]}
        route.fulfill(json=data)
    ctx.route("**/data.json*", known)
    pg = ctx.new_page()
    pg.problems = []
    pg.on("pageerror", lambda e: pg.problems.append(f"page error: {e}"))
    pg.on("console", lambda m: pg.problems.append(f"console: {m.text}" + (f" ({m.location['url']})" if m.location.get("url") else "")) if m.type == "error" else None)
    pg.goto(URL)
    enter_list(pg)
    return pg


def test_a_first_visit_counts_only_the_last_day_as_unread(browser):
    pg = first_visit(browser, lambda now: now)
    count = lambda: pg.locator("#filters .filter-btn[data-f='all'] .f-count").text_content()
    # The last day's seven, and the week's essential however old: it's a story not to miss.
    assert count() == "8 unread"
    assert pg.evaluate("[...picks.keys()].every(u => !isRead(u))")
    # Older stories show as read, and one marked unread by hand stays unread.
    old = pg.locator("a.card.read").first
    url = old.get_attribute("href")
    old.click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.click("#reader-unread")
    assert count() == "9 unread"
    assert pg.evaluate("JSON.parse(localStorage.getItem('read'))") == []  # nothing in "Recently read" it wasn't
    pg.goto(URL)
    enter_list(pg)
    assert count() == "9 unread" and not pg.evaluate("u => isRead(u)", url)
    # Newest first: no row is older than the one below it.
    ages = pg.evaluate("shown.map(ageMins)")
    assert ages == sorted(ages)
    assert pg.problems == []


def test_a_first_visit_after_a_quiet_stretch_still_counts_the_newest_five(browser):
    # A Monday morning: builds kept running, but nothing new since Friday. The newest five, and the essential.
    pg = first_visit(browser, lambda now: now + timedelta(days=3))
    assert pg.locator("#filters .filter-btn[data-f='all'] .f-count").text_content() == "6 unread"
    assert pg.problems == []


def test_wide_screens_scroll_the_list_by_itself(browser):
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    col = pg.locator("#col").bounding_box()
    assert pg.evaluate("document.documentElement.scrollHeight <= innerHeight")  # the window doesn't scroll
    assert pg.evaluate("e => e.scrollHeight > e.clientHeight", pg.locator("#col").element_handle())
    assert col["x"] + col["width"] <= pg.locator("#reader").bounding_box()["x"] + 1  # its scrollbar sits beside the list
    pg.mouse.move(460, 450)
    scroll_to_end(pg)
    assert pg.locator("#end").is_visible() and pg.evaluate("limit >= shown.length")
    pg.locator("#top").click()  # back to the top of the list
    pg.wait_for_function("() => document.getElementById('col').scrollTop === 0")
    assert pg.problems == []


def test_phone_swipes_move_between_the_topics_and_a_list(browser):
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    ctx.add_init_script(EXISTING_READER)
    pg = ctx.new_page()
    pg.goto(URL)
    pg.wait_for_selector("#filters .filter-btn")
    cdp = pg.context.new_cdp_session(pg)
    def swipe(x0, x1, y=500):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x0, "y": y}]})
        for k in range(1, 9):
            cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x0 + (x1 - x0) * k / 8, "y": y + 2}]})
            pg.wait_for_timeout(16)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    home = lambda: pg.evaluate("document.body.classList.contains('home')")
    swipe(330, 80)  # nothing to go back into yet
    pg.wait_for_timeout(400)
    assert home()
    pg.tap("#filters .filter-btn[data-f='ai']")
    pg.wait_for_selector("a.card")
    swipe(60, 320)  # right: back to the topics
    pg.wait_for_function("() => document.body.classList.contains('home')")
    swipe(330, 80)  # left: back into the list just left
    pg.wait_for_selector("a.card")
    assert not home() and pg.inner_text("#list-name") == "AI"
    pg.go_back()  # it's a page in history, as a tap makes it
    pg.wait_for_function("() => document.body.classList.contains('home')")
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": 300, "y": 700}]})  # mostly down: a scroll, not a swipe
    for k in range(1, 9):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": 300 - 10 * k, "y": 700 - 40 * k}]})
        pg.wait_for_timeout(16)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    pg.wait_for_timeout(400)
    assert home()


def test_a_story_read_once_reopens_without_fetching_again(browser):
    pg = open_site(browser, viewport={"width": 412, "height": 915}, has_touch=True, is_mobile=True)
    fetches = []
    pg.on("request", lambda r: fetches.append(r.url) if "/api/read" in r.url else None)
    card = pg.locator("a.card").nth(1)
    story = card.get_attribute("href")
    card.tap()
    pg.frame_locator("#reader-body iframe:not(.loading)").locator("p").nth(29).wait_for()
    frame = pg.locator("#reader-body iframe:not(.loading)").element_handle()
    pg.go_back()
    wait_until_closed(pg)
    card.tap()  # the same story again
    pg.wait_for_function("() => document.body.classList.contains('reading')")
    pg.wait_for_timeout(300)
    assert len([f for f in fetches if urllib.parse.quote(story, safe="") in f]) <= 1  # stored this visit (or prefetched): never twice
    assert pg.evaluate("f => f.isConnected && document.querySelectorAll('#reader-body iframe').length === 1", frame)  # the same frame, where it was
    assert pg.problems == []


def test_the_top_unread_stories_are_fetched_ahead_and_open_without_a_request(browser):
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    top = pg.evaluate("shown.filter(isUnread).slice(0, PREFETCH).map(i => i.url)")
    assert len(top) == pg.evaluate("PREFETCH")
    pg.wait_for_function("urls => urls.every(u => articles.has(u))", arg=top)
    assert pg.evaluate("articles.size") == len(top)  # only those: not the whole list
    fetches = []
    pg.on("request", lambda r: fetches.append(r.url) if "/api/read" in r.url else None)
    pg.evaluate("u => openReader(items.find(i => i.url === u))", top[2])
    pg.frame_locator("#reader-body iframe:not(.loading)").locator("p").nth(29).wait_for()
    assert fetches == []  # already here
    assert pg.problems == []

    ctx = browser.new_context(viewport={"width": 1300, "height": 900})
    ctx.add_init_script("Object.defineProperty(navigator, 'connection', { value: { saveData: true } })")
    asked = []
    ctx.route("**/api/read?*", lambda route: (asked.append(route.request.url), route.abort()))
    saver = ctx.new_page()
    saver.goto(URL)
    enter_list(saver)
    saver.wait_for_timeout(1500)
    assert asked == []  # Save-Data: nothing fetched ahead


def test_wide_screens_resize_the_topics_and_the_list(browser):
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    width = lambda v: pg.evaluate(f"parseFloat(getComputedStyle(document.documentElement).getPropertyValue('{v}'))")
    def drag(sel, by):
        box = pg.locator(sel).bounding_box()
        pg.mouse.move(box["x"] + box["width"] / 2, 400)
        pg.mouse.down()
        pg.mouse.move(box["x"] + box["width"] / 2 + by, 400, steps=5)
        pg.mouse.up()
    side, lst = width("--side-w"), width("--list-w")
    drag("#resize-list", 120)
    drag("#resize-side", -40)
    assert width("--list-w") == lst + 120 and width("--side-w") == side - 40
    assert abs(pg.locator("#reader").bounding_box()["x"] - (side - 40 + lst + 120)) <= 1  # the reader moves over
    drag("#resize-list", 2000)  # the reader keeps room to read in
    assert pg.locator("#reader").bounding_box()["width"] >= 480
    pg.locator("#resize-side").focus()
    pg.keyboard.press("ArrowRight")  # and from the keyboard
    assert width("--side-w") == side - 40 + 16 and pg.get_attribute("#resize-side", "aria-valuenow") == str(int(side - 40 + 16))
    kept = width("--side-w")
    # Applied before app.js runs, so a reload paints the columns where they were rather than jumping there.
    pg.route("**/app.js*", lambda r: r.fulfill(body="", content_type="text/javascript"))
    pg.reload()
    assert width("--side-w") == kept and abs(pg.locator("#reader").bounding_box()["x"] - (kept + width("--list-w"))) <= 1
    pg.unroute("**/app.js*")
    pg.reload()
    enter_list(pg)
    assert width("--side-w") == kept  # kept on this device
    pg.locator("#resize-side").dblclick()
    assert width("--side-w") == side  # double-click: back to the default
    assert pg.locator("#resize-side").is_hidden() is False and pg.problems == []


def test_before_app_js_the_page_has_its_hint_and_held_back_placeholders(browser):
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    ctx.route("**/app.js*", lambda r: r.fulfill(body="", content_type="text/javascript"))
    pg = ctx.new_page()
    pg.goto(URL)
    # The ⌘K / Ctrl K hint is CSS, not a late fill-in from app.js; the topics hold placeholder rows, as the list does.
    hint = pg.locator(".search-kbd")
    assert hint.is_visible() and pg.evaluate("getComputedStyle(document.querySelector('.search-kbd'), '::after').content") in ('"Ctrl K"', '"⌘K"')
    assert pg.locator("#filters .f-skel").count() > 0 and pg.locator("#filters .f-skel").first.is_visible()
    # Held back for 400ms, so a normal load never flashes them; a slow one still shows them.
    for sel in ["#filters .f-skel", "#items .skeleton"]:
        assert pg.locator(sel).first.evaluate("e => e.getAnimations().find(a => a.animationName === 'skeleton-in').effect.getTiming().delay") > 0
    pg.wait_for_timeout(700)
    assert pg.locator("#items .skeleton").first.evaluate("e => getComputedStyle(e).opacity") == "1"
    ctx.close()


@pytest.mark.parametrize("phone", [False, True])
def test_a_failed_load_offers_to_try_again(browser, phone):
    size = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True} if phone else {"viewport": {"width": 1440, "height": 900}}
    ctx = browser.new_context(**size)
    ctx.route("**/data.json*", lambda r: r.fulfill(status=503, body="down"))
    pg = ctx.new_page()
    pg.goto(URL)
    # Where it can be seen: the list, and on a phone the topics, which are the page in view there. No placeholders left pulsing.
    where = "#filters" if phone else "#items"
    pg.wait_for_selector(f"{where} .retry")
    assert pg.locator(".skeleton").count() == 0 and pg.get_attribute("#items", "aria-busy") is None
    ctx.unroute("**/data.json*")
    pg.locator(f"{where} .retry").click()
    pg.wait_for_selector("#filters .filter-btn")
    assert pg.locator(".retry").count() == 0
    ctx.close()


def test_tab_passes_through_search_and_the_shortcuts_sheet_has_a_close_button(browser):
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    focused = lambda: pg.evaluate("document.activeElement.id || document.activeElement.dataset.f || document.activeElement.className")
    order = []
    for _ in range(30):
        pg.keyboard.press("Tab")
        order.append(focused())
        assert not pg.locator("#palette").is_visible()  # reaching the search bar doesn't open it
        if order[-1] == "card" or "card" in order[-1]:
            break
    # Search, then the topics, then the toolbar at their foot, then the stories: the order they're seen in.
    at = order.index
    assert at("search") < at("all") < at("bar-keys") < at("read-all") < len(order) - 1 and "card" in order[-1]
    pg.focus("#search")
    pg.keyboard.press("Enter")
    pg.locator("#palette").wait_for()
    pg.keyboard.press("Escape")
    pg.locator("#palette").wait_for(state="hidden")
    assert focused() == "search"  # focus comes back, rather than dropping to the top of the page
    pg.keyboard.press("Tab")
    assert focused() == "all"
    pg.click("#bar-keys")
    pg.locator("#keys .sc-close").click()
    pg.locator("#keys").wait_for(state="hidden")
    assert pg.problems == []




def scroll_to_end(pg):
    """Wheels the list (the mouse over it) until its end shows; the next pages load as it nears the end. Bounded by the
    list's length, which grows with each day's news, rather than a count of turns."""
    for _ in range(pg.evaluate("shown.length") // 10 + 20):
        if pg.locator("#end").is_visible():
            return
        pg.mouse.wheel(0, 3000)
        pg.wait_for_timeout(100)


def until(pg, js, arg=None, timeout=5000):
    """Waits for a condition in the page. Not wait_for_function: it evaluates a string, which the CSP blocks."""
    for _ in range(timeout // 100):
        if pg.evaluate(js, arg):
            return True
        pg.wait_for_timeout(100)
    return False


# The session cookie is Secure, which browsers waive only for localhost on plain http, so these tests reach the same server
# by that name.
SYNC_URL = (URL or "").replace("127.0.0.1", "localhost")


def open_sync(pg):
    """Settings › Sync, where the sync sheet is."""
    open_menu(pg)
    go_setting(pg, "sync")
    pg.locator("#sync").wait_for()


def read_one(pg, n):
    # Settings on its way out (Esc starts a short animation) is still modal and would take the Esc meant for the reader.
    assert until(pg, "!document.getElementById('settings').open")
    pg.evaluate("n => openReader(items[n])", n)
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.keyboard.press("Escape")
    wait_until_closed(pg)


def turn_on(pg):
    """Turns sync on and returns the code the sheet shows for the next device."""
    open_sync(pg)
    pg.click("#sync-create")
    pg.wait_for_selector("#sync-show:text-matches('^[0-9A-Z]{4}-[0-9A-Z]{4}$')")
    assert pg.is_visible("#sync-show-on"), "says sync is on"
    return pg.inner_text("#sync-show")


def join(pg, code):
    open_sync(pg)
    pg.click("#sync-use-code")
    pg.fill("#sync-code", code)
    pg.press("#sync-code", "Enter")
    assert until(pg, "syncOn && document.querySelector('#sync [data-view=in]').hidden === false"), "joined: the sheet shows the devices"
    close_settings(pg)


def close_settings(pg):
    """Esc until Settings closes: a phone's section goes back to the list of sections first."""
    for _ in range(2):
        if pg.evaluate("document.getElementById('settings').open && !document.getElementById('settings').classList.contains('closing')"):
            pg.keyboard.press("Escape")
            until(pg, "document.getElementById('settings').dataset.view === 'list' || document.getElementById('settings').classList.contains('closing') || !document.getElementById('settings').open", timeout=1000)
    assert until(pg, "!document.getElementById('settings').open")


def test_sync_by_code_between_devices(browser):
    """One browser turns sync on and reads a story; a second enters the code it shows (loosely typed) and sees the story
    read. The first notices it join. Unread carries back, and the device list can sign the other device out."""
    size = {"viewport": {"width": 1300, "height": 900}}
    a = open_site(browser, url=SYNC_URL, **size)
    code = turn_on(a)
    url = a.evaluate("items[3].url")

    b = open_site(browser, url=SYNC_URL, **size)
    open_sync(b)
    b.click("#sync-use-code")
    b.fill("#sync-code", "zzzz-zzzz")
    b.click("#sync-code-go")
    b.wait_for_selector("#sync-err:not([hidden])")
    ink, ground = b.evaluate("[getComputedStyle(document.getElementById('sync-err')).color, getComputedStyle(document.getElementById('sync')).backgroundColor]")
    assert ink != ground  # readable, not just present: it once took the Exploited pill's white text color
    b.keyboard.press("Escape")
    join(b, code.lower().replace("-", " "))
    assert until(a, "/syncing now/.test(document.getElementById('sync-note').textContent)", timeout=8000), "the first device sees it join"
    a.keyboard.press("Escape")

    read_one(a, 3)
    a.evaluate("syncNow()")  # rather than wait out the few seconds marks are held for, to go together
    assert until(a, "!pending.size")
    b.evaluate("document.querySelectorAll('#items img.src-icon').forEach(i => i.dataset.kept = 1)")
    b.evaluate("syncNow()")  # what a return to the tab does
    assert until(b, "u => isRead(u)", url), "the story read on the first device"
    card = f'#items a.card[href="{url}"]'
    assert until(b, "s => document.querySelector(s).classList.contains('read')", card), "and its row shows it"
    assert b.evaluate("[...document.querySelectorAll('#items img.src-icon')].every(i => i.dataset.kept)"), \
        "the rows stay: a rebuild would abort the icons still loading"

    b.evaluate("u => markUnread(u)", url)
    b.evaluate("syncNow()")
    assert until(b, "!pending.size")
    a.evaluate("syncNow()")
    assert until(a, "u => !isRead(u)", url), "unread carries back"

    # Read later syncs on its own, so a save on one device doesn't touch what another has read; syncing, its note goes.
    a.click("#filters .filter-btn[data-f='later']")
    wait_until_closed(a)
    assert a.locator("#items .later-note").is_hidden()
    a.evaluate("n => openReader(items[n])", 5)
    a.wait_for_selector("#reader-body iframe:not(.loading)")
    a.click("#reader-later")
    a.evaluate("syncNow()")
    assert until(a, "!laterPending.size")
    saved = a.evaluate("items[5].url")
    b.evaluate("syncNow()")
    assert until(b, "u => isSaved(u)", saved), "the save reaches the other device"
    assert b.evaluate("u => isRead(u)", url) is False, "and leaves its read state alone"
    b.evaluate("u => { readerFor = u; toggleLater(); }", saved)
    b.evaluate("syncNow()")
    assert until(b, "!laterPending.size")
    a.evaluate("syncNow()")
    assert until(a, "u => !isSaved(u)", saved), "unsaving carries back"
    # A page from before Read later sends no saves: still a good request, and its marks still sync.
    old = a.evaluate("fetch('/api/sync', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ marks: {}, cursor: 0 }) }).then(r => r.status)")
    assert old == 200

    open_sync(a)
    a.wait_for_selector("#sync-devices li >> nth=1")
    assert "This device" in a.locator("#sync-devices li").first.inner_text(), "this device first"
    assert a.problems == [] and b.problems == []


def test_a_saves_card_syncs_and_big_batches_stay_under_the_limit(browser):
    """A device whose site no longer lists a story still shows it saved, from the card another device synced. Saves with
    cards go in batches the server's 128 KB takes."""
    size = {"viewport": {"width": 1300, "height": 900}}
    a = open_site(browser, url=SYNC_URL, **size)
    code = turn_on(a)
    a.keyboard.press("Escape")
    url, title = a.evaluate("[items[3].url, items[3].title]")

    b = open_site(browser, url=SYNC_URL, **size)
    def drop(route):
        data = route.fetch().json()
        data["items"] = [i for i in data["items"] if i["url"] != url]
        route.fulfill(json=data)
    b.context.route("**/data.json*", drop)
    b.reload()
    enter_list(b)
    join(b, code)

    bodies = []
    a.on("request", lambda r: bodies.append(len(r.post_data or "")) if r.url.endswith("/api/sync") and r.method == "POST" else None)
    a.evaluate("openReader(items[3]); toggleLater()")
    # 300 more saves, every one with its card: more than one request can carry.
    a.evaluate("""() => { for (const i of items.slice(4, 304)) { later[i.url] = [1, Date.now(), cardOf(i)]; laterPending.add(i.url); }
                          saveLater(); syncNow(); }""")
    assert until(a, "!laterPending.size", timeout=15000), "every save went"
    assert len([n for n in bodies if n > 10000]) > 1 and max(bodies) < 128 * 1024, bodies

    b.evaluate("syncNow()")
    assert until(b, "u => later[u]?.[2]?.t !== undefined", url, timeout=8000), "the card reached the other device"
    b.click("#filters .filter-btn[data-f='later']")
    wait_until_closed(b)
    assert b.evaluate("u => shown.find(i => i.url === u)?.title", url) == title, "listed from its card, after the 300 still on the site"
    assert a.problems == [] and b.problems == []


def test_sync_has_no_button_of_its_own(browser):
    """Sync runs by itself, so it takes no place in the header or the reader's bar: its state is in Settings › Sync, and the
    Settings button carries a dot only while sync is failing. The reader's buttons and Settings' stay one row."""
    a = open_site(browser, url=SYNC_URL, viewport={"width": 1300, "height": 900})
    turn_on(a)
    a.keyboard.press("Escape")
    assert until(a, "!pending.size && syncState === 'ok'")
    assert a.locator("#sync-ind").count() == 0
    open_sync(a)
    assert a.inner_text("#sync-last").startswith("Synced just now")
    assert not a.evaluate("document.getElementById('menu-btn').classList.contains('sync-error')")
    a.keyboard.press("Escape")
    a.route("**/api/sync", lambda route: route.abort("internetdisconnected"))
    a.evaluate("syncNow()")
    assert until(a, "document.getElementById('menu-btn').classList.contains('sync-error')"), "failing: a dot on the menu"
    assert a.get_attribute("#menu-btn", "aria-label") == "Settings. Not synced"
    open_sync(a)
    assert a.inner_text("#sync-last").startswith("Couldn\u2019t reach Upshot")
    a.keyboard.press("Escape")
    a.unroute("**/api/sync")
    a.evaluate("syncNow()")
    assert until(a, "!document.getElementById('menu-btn').classList.contains('sync-error')"), "and gone once it works"
    a.evaluate("openReader(items[0])")
    a.wait_for_selector("#reader-body iframe:not(.loading)")
    gaps = """() => {
      const from = document.querySelector('.reader-bar .reader-spacer').getBoundingClientRect().right;
      const r = [...document.querySelectorAll('.reader-bar .icon-btn, .controls > .icon-btn')].filter(b => b.checkVisibility())
        .map(b => b.getBoundingClientRect()).filter(x => x.left >= from).sort((x, y) => x.left - y.left);
      return r.slice(1).map((x, i) => x.left - r[i].right);
    }"""
    assert len(a.evaluate(gaps)) == 4 and set(a.evaluate(gaps)) == {8}, f"the story's four buttons and the menu, evenly spaced: {a.evaluate(gaps)}"
    assert [p for p in a.problems if "Failed to load resource" not in p] == []

def test_phones_keep_sync_in_settings_not_the_header(browser):
    """Sync runs by itself, so on a phone its button doesn't take a place in the header: Settings › Sync is enough.
    Search's drawer opens under the header, with sync on too."""
    a = open_site(browser, url=SYNC_URL, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    turn_on(a)
    close_settings(a)
    assert a.evaluate("syncOn") and a.locator("#sync-ind").count() == 0
    open_sync(a)  # still on the topics, where turn_on opened it
    assert until(a, "document.querySelector('#sync [data-view=in]').hidden === false"), "its devices"
    close_settings(a)
    enter_list(a)
    a.tap("#search-btn")
    assert until(a, "document.body.classList.contains('searching') && !document.getAnimations().some(x => x instanceof CSSTransition)")
    assert a.locator("#search-drawer").bounding_box()["y"] == 52  # under the header
    assert a.problems == []


def test_sync_survives_cleared_storage_and_deletes(browser):
    """Safari clears a site's storage after a week away; the session cookie survives, so the read list comes back."""
    a = open_site(browser, url=SYNC_URL, viewport={"width": 1300, "height": 900})
    turn_on(a)
    a.keyboard.press("Escape")
    url = a.evaluate("items[5].url")
    read_one(a, 5)
    a.evaluate("syncNow()")
    assert until(a, "!pending.size")
    a.evaluate("localStorage.clear()")
    a.reload()
    enter_list(a)
    assert until(a, "syncOn"), "still syncing"
    assert until(a, "u => readSet.has(u)", url), "the read list comes back"
    # The sheet says when it last synced.
    open_sync(a)
    assert a.inner_text("#sync-last").startswith("Synced")
    assert a.problems == []


def test_the_sheet_says_when_upshot_cant_be_reached_and_tries_again(browser):
    """When a sync fails, the sheet says so, with a Try again that syncs at once
    rather than after the reconnect's wait; once it works the button goes and focus moves to a control still there."""
    a = open_site(browser, url=SYNC_URL, viewport={"width": 1300, "height": 900})
    turn_on(a)
    a.keyboard.press("Escape")
    assert until(a, "!pending.size && syncState === 'ok'")
    a.route("**/api/sync", lambda route: route.abort("internetdisconnected"))
    a.evaluate("syncNow()")
    assert until(a, "document.getElementById('menu-btn').classList.contains('sync-error')")
    open_sync(a)
    a.wait_for_selector("[data-view=in]:not([hidden])")
    assert a.inner_text("#sync-last").startswith("Couldn\u2019t reach Upshot. Last synced")
    assert a.is_visible("#sync-retry")
    a.click("#sync-retry")
    assert until(a, "syncState === 'error'"), "still unreachable: still says so"
    assert a.is_visible("#sync-retry")
    a.unroute("**/api/sync")
    a.click("#sync-retry")
    assert until(a, "syncState === 'ok' && document.getElementById('sync-retry').hidden")
    assert a.inner_text("#sync-last") == "Synced just now"
    assert a.evaluate("document.activeElement.id") == "sync-add-device"
    assert a.evaluate("!document.getElementById('menu-btn').classList.contains('sync-error')")
    # The blocked requests are logged as failed loads, as they would be offline; nothing else may be.
    assert [p for p in a.problems if "Failed to load resource" not in p] == []


def test_turning_sync_off_works_before_the_device_list_loads(browser):
    """Leaving names this device by its cookie, so a tap before the list arrives isn't lost."""
    a = open_site(browser, url=SYNC_URL, viewport={"width": 1300, "height": 900})
    turn_on(a)
    a.keyboard.press("Escape")
    a.route("**/api/auth/me", lambda route: None)  # never answers
    open_sync(a)
    a.click("#sync-leave")
    a.wait_for_selector("[data-view=out]:not([hidden])", timeout=5000)
    assert not a.evaluate("syncOn")
    a.unroute_all(behavior="ignoreErrors")
    assert a.problems == []


def test_signing_out_the_last_device_deletes_the_sync(browser):
    """With no account to sign back in to, a sync with no devices left could never be reached again, so it goes."""
    a = open_site(browser, url=SYNC_URL)
    code = turn_on(a)
    a.click("#sync-show-back")  # Done
    assert until(a, "document.querySelector('#sync [data-view=in]').hidden === false"), "Done: the devices"
    open_sync(a)
    a.wait_for_selector("#sync-devices li")
    assert a.locator("#sync-devices li").get_by_role("button").count() == 0, "this device's row has no button"
    a.click("#sync-leave")  # the only device
    a.wait_for_selector("[data-view=out]:not([hidden])")
    assert a.is_visible("#sync"), "the sheet stays open"
    assert "Sync is off" in a.inner_text("#sync-msg")
    b = open_site(browser, url=SYNC_URL)
    open_sync(b)
    b.click("#sync-use-code")
    b.fill("#sync-code", code)
    b.click("#sync-code-go")
    b.wait_for_selector("#sync-err:not([hidden])")  # a code made before the last device left can't bring back an empty sync
    assert not b.evaluate("syncOn")
    assert a.problems == [] and b.problems == []


def test_simultaneous_syncs_lose_nothing(browser):
    """Three syncs at once all land. The KV design lost changes this way in production, between Cloudflare locations, which a
    local server can't reproduce (its KV is consistent); what this guards is the Durable Object's merge staying atomic,
    e.g. against an await added inside Reader.sync."""
    a = open_site(browser, url=SYNC_URL)
    turn_on(a)
    a.keyboard.press("Escape")
    got = a.evaluate("""async () => {
      const send = marks => fetch('/api/sync', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ marks, cursor: 0 }) });
      const now = Date.now(), batch = n => Object.fromEntries(Array.from({ length: 20 }, (_, i) => [`https://x.test/${n}/${i}`, [1, now, 1]]));
      await Promise.all([send(batch('a')), send(batch('b')), send(batch('c'))]);
      const all = await (await send({})).json();
      return Object.keys(all.marks).filter(u => u.startsWith('https://x.test/')).length;
    }""")
    assert got == 60
    assert a.problems == []



def test_a_device_that_turned_on_its_own_sync_can_join_another(browser):
    """Turning sync on on a second device by mistake starts a separate sync; entering the first device's code then moves
    it across, taking the first device's reading in place of its own, and its own sync, now empty of devices, is gone."""
    size = {"viewport": {"width": 390, "height": 844}}
    a = open_site(browser, url=SYNC_URL, **size)
    code = turn_on(a)
    a_url = a.evaluate("items[1].url")

    b = open_site(browser, url=SYNC_URL, **size)
    b_url = b.evaluate("items[4].url")
    b.evaluate("u => markRead(u)", b_url)
    turn_on(b)  # the mistake
    assert b.is_visible("#sync-show-other"), "offers the way out right there"
    b.click("#sync-show-other button")
    assert b.is_visible("#sync-code-switch"), "says it will move"
    b.fill("#sync-code", code)
    b.click("#sync-code-go")
    assert until(b, "document.querySelector('#sync [data-view=in]').hidden === false")
    assert until(a, "/syncing now/.test(document.getElementById('sync-note').textContent)", timeout=8000), "it joined the first device's sync"
    a.keyboard.press("Escape")

    a.evaluate("u => markRead(u)", a_url)
    a.evaluate("syncNow()")
    assert until(a, "!pending.size")
    b.evaluate("syncNow()")
    assert until(b, "u => isRead(u)", a_url), "now shares the first device's reading"
    assert b.evaluate("u => !isRead(u)", b_url), "its own reading gave way to the sync's"
    a.evaluate("syncNow()")
    assert a.evaluate("u => !isRead(u)", b_url), "and didn't come across"
    devices = a.evaluate("fetch('/api/auth/me').then(r => r.json()).then(m => m.devices.length)")
    assert devices == 2
    # Removing this device, its sync's other device still there: the sheet stays open at the start.
    open_sync(b)
    b.wait_for_selector("#sync-devices li >> nth=1")
    b.click("#sync-leave")
    b.wait_for_selector("[data-view=out]:not([hidden])")
    assert "Sync is off on this device" in b.inner_text("#sync-msg") and b.is_visible("#sync")
    assert until(a, "!syncOn"), "the device left on its own stops syncing too"
    open_sync(a)
    assert "Sync is off on this device" in a.inner_text("#sync-msg")
    assert a.problems == [] and b.problems == []


def test_an_expired_sync_code_says_so_and_stops_checking(browser):
    """A code screen left open stops polling the device list when its code runs out, rather than renewing it forever."""
    a = open_site(browser, url=SYNC_URL)

    def soon(route):  # the server's ten minutes, cut to a moment
        data = route.fetch().json()
        data["expires"] = int(a.evaluate("Date.now()")) + 1500
        route.fulfill(json=data)
    a.context.route("**/api/auth/link/start", soon)
    # Fake timers from before the code screen sets any (its expiry, and any check a regression adds), so time is moved on by
    # hand: past the expiry, then a minute, at once.
    a.clock.install()
    turn_on(a)
    polls = []
    a.on("request", lambda r: polls.append(r.url) if r.url.endswith("/api/auth/me") else None)
    a.clock.run_for(2000)
    assert until(a, "/expired/.test(document.getElementById('sync-note').textContent)"), "says it expired"
    assert a.inner_text("#sync-show-back") == "Back" and not a.is_visible("#sync-show")
    count = len(polls)
    a.clock.run_for(60_000)
    assert len(polls) == count, "stopped checking"
    assert a.problems == []



def test_sync_code_qr_and_typing(browser):
    """The code screen shows a QR code of a link that enters the code (not on phones, which have no use for one); the link
    fills it in and joins on Continue. Typing a code puts the dash in."""
    a = open_site(browser, url=SYNC_URL, viewport={"width": 1300, "height": 900})
    code = turn_on(a)
    a.wait_for_selector("#sync-qr:not([hidden]) svg")
    assert a.is_visible("#sync-qr")
    assert a.evaluate("getComputedStyle(document.querySelector('#sync-qr svg')).stroke") == "none"

    phone = open_site(browser, url=SYNC_URL, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    phone.goto("about:blank")
    phone.goto(f"{SYNC_URL.rstrip('/')}/#sync={code}")  # what scanning the QR code opens
    phone.wait_for_selector("#sync-code-go:focus")
    phone.click("#sync-code-go")
    assert until(phone, "syncOn && document.querySelector('#sync [data-view=in]').hidden === false"), "joins on Continue"
    assert "#sync" not in phone.url, "and takes the code out of the address bar"
    assert until(a, "/syncing now/.test(document.getElementById('sync-note').textContent)", timeout=8000)

    b = open_site(browser, url=SYNC_URL, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    open_sync(b)
    b.click("#sync-use-code")
    b.type("#sync-code", "ab12")
    assert b.input_value("#sync-code") == "AB12-"
    b.type("#sync-code", "cd")
    assert b.input_value("#sync-code") == "AB12-CD"
    b.press("#sync-code", "Backspace")
    b.press("#sync-code", "Backspace")  # D, then the dash
    assert b.input_value("#sync-code") == "AB12", "deleting back past the dash isn't undone"
    b.fill("#sync-code", "")
    b.locator("#sync-code").press_sequentially("wx yz 9876")  # spaces and all
    assert b.input_value("#sync-code") == "WXYZ-9876"
    assert a.problems == [] and phone.problems == [] and b.problems == []


# The sync audit's fixes, one check each.

def test_visitors_who_never_sync_make_no_sync_request(browser):
    """Only a browser that's syncing (or holds the flag cookie) asks /api/sync or /api/auth: sync costs other page views
    nothing. (The reader's /api/read prefetch is its own cost, covered with the reader.)"""
    pg = open_site(browser, url=SYNC_URL)
    calls = []
    pg.on("request", lambda r: calls.append(r.url) if "/api/sync" in r.url or "/api/auth" in r.url else None)
    pg.reload()
    enter_list(pg)
    pg.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    pg.wait_for_timeout(500)
    assert calls == []
    assert pg.problems == []


def test_sync_session_and_flag_cookies_renew_on_every_sync(browser):
    a = open_site(browser, url=SYNC_URL)
    turn_on(a)
    a.keyboard.press("Escape")
    with a.expect_response("**/api/sync") as r:
        a.evaluate("syncNow()")
    cookies = r.value.all_headers().get("set-cookie", "")
    ages = [int(a) for a in re.findall(r"Max-Age=(\d+)", cookies)]
    assert "upshot_session=" in cookies and "upshot_sync=1" in cookies and len(ages) == 2 and min(ages) > 300 * 86400  # renewed for months
    assert a.evaluate("document.cookie").count("upshot_session") == 0, "the session stays out of the page's reach"
    assert a.problems == []


def test_another_tab_cannot_wipe_synced_marks(browser):
    """A tab opened before sync was on, still holding nothing, used to write that nothing over the synced marks when a new
    build made it prune. It now takes up the other tab's changes first."""
    a = open_site(browser, url=SYNC_URL)
    b = a.context.new_page()
    b.problems = []
    b.goto(SYNC_URL)
    enter_list(b)
    turn_on(a)
    a.keyboard.press("Escape")
    url = a.evaluate("items[2].url")
    a.evaluate("u => markRead(u)", url)
    assert until(b, "syncOn"), "the other tab notices sync is on"
    # Each tab's storage takes up another's writes a moment later, so wait for the mark to reach b's. Then b's own copy is
    # emptied, as in a tab that hasn't heard of it yet: the prune has to reread storage, not write that copy back.
    assert until(b, "u => !!JSON.parse(localStorage.getItem('marks'))[u]", url)
    b.evaluate("marks = {}")
    b.evaluate("pruneRead()")  # what a new build does to it
    assert a.evaluate("u => !!JSON.parse(localStorage.getItem('marks'))[u]", url), "the mark survives"
    a.reload()
    enter_list(a)
    assert until(a, "u => isRead(u)", url)
    assert a.problems == [] and b.problems == []


def test_a_tab_that_hasnt_heard_sync_is_on_keeps_the_other_tabs_marks(browser):
    """A tab frozen in the background hears of another tab's changes only once it wakes. Syncing first, it took itself for a
    browser whose storage had been cleared and started over, wiping the other tab's marks, unsent ones included. It now
    rereads what's stored, keeps the mark as made (its real time, not a placeholder from the read list), and goes live."""
    a = open_site(browser, url=SYNC_URL)
    b = a.context.new_page()
    b.problems = []
    # Frozen, from here on: a frozen tab's storage events wait until it wakes. Registered before the page's script, this
    # listener runs before the page's own and can keep it from hearing them.
    b.add_init_script("window.frozen = false; addEventListener('storage', e => { if (frozen) e.stopImmediatePropagation(); })")
    b.goto(SYNC_URL)
    enter_list(b)
    b.evaluate("frozen = true")
    turn_on(a)
    a.keyboard.press("Escape")
    url = a.evaluate("items[2].url")
    a.evaluate("u => markRead(u)", url)  # held a few seconds, to go with any others
    made = a.evaluate("u => marks[u][1]", url)
    b.evaluate("syncNow()")  # b wakes and syncs before a's mark has gone
    assert until(b, "syncOn && live?.readyState === 1"), "b takes up the sync and goes live"
    assert a.evaluate("u => marks[u]?.[1]", url) == made, "a keeps its mark"
    assert until(a, "!pending.size", timeout=8000), "and sends it"
    server = a.evaluate("u => fetch('/api/sync', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ marks: {}, cursor: 0 }) }).then(r => r.json()).then(d => d.marks[u])", url)
    assert server and server[0] == 1 and server[1] == made, f"the server has it as made: {server}"
    assert a.problems == [] and b.problems == []


def test_a_device_with_a_fast_clock_still_agrees(browser):
    """A device whose clock runs an hour ahead marks a story read; a correct one then marks it unread. The server's merge
    wins, so the fast device ends up showing it unread too, rather than trusting its own future timestamp."""
    size = {"viewport": {"width": 1300, "height": 900}}
    a = open_site(browser, url=SYNC_URL, **size)
    code = turn_on(a)
    a.keyboard.press("Escape")
    ctx = browser.new_context(**size)
    ctx.add_init_script("{ const real = Date.now; Date.now = () => real() + 3600e3; }")
    ctx.add_init_script(EXISTING_READER)
    fast = ctx.new_page()
    fast.problems = []
    fast.on("console", lambda m: fast.problems.append(m.text) if m.type == "error" else None)
    fast.goto(SYNC_URL)
    enter_list(fast)
    join(fast, code)
    url = fast.evaluate("items[1].url")
    fast.evaluate("u => markRead(u)", url)
    fast.evaluate("syncNow()")
    assert until(fast, "!pending.size")
    a.evaluate("syncNow()")
    assert until(a, "u => isRead(u)", url)
    a.evaluate("u => markUnread(u)", url)
    a.evaluate("syncNow()")
    assert until(a, "!pending.size")
    fast.evaluate("syncNow()")
    assert until(fast, "u => !isRead(u)", url), "the fast device takes the later real change"
    assert a.problems == [] and fast.problems == []


def test_joining_takes_the_syncs_reading_and_cutoff(browser):
    """A device joining by code takes the sync's state, as a new device in a feed reader takes the account's. A phone
    visiting for the first time adopts the earlier cutoff of a laptop's sync; a phone that read a story the laptop still has
    unread, or that first visited before the laptop did, changes nothing on the laptop. (Its reads once won: an unread story
    is only the absence of a mark, so a laptop's one unread story went read when the phone joined.)"""
    a = open_site(browser, url=SYNC_URL)  # its cutoff: 1970, everything unread
    code = turn_on(a)
    a.keyboard.press("Escape")
    a.evaluate("syncNow()")
    b = open_site(browser, url=SYNC_URL)
    b.evaluate("localStorage.setItem('since', since = new Date(Date.now() - 864e5).toISOString())")  # a first visit today
    join(b, code)
    assert until(b, "since === '1970-01-01T00:00:00.000Z' || since === '1970-01-01T00:00:00Z'"), "takes the earlier cutoff"
    assert b.evaluate("items.filter(isUnread).length") == a.evaluate("items.filter(isUnread).length")

    laptop = open_site(browser, url=SYNC_URL)
    laptop.evaluate("localStorage.setItem('since', since = new Date(Date.now() - 864e5).toISOString()); renderItems(true)")
    code = turn_on(laptop)
    laptop.keyboard.press("Escape")
    laptop.evaluate("syncNow()")
    unread, cutoff = laptop.evaluate("[items.filter(isUnread).map(i => i.url), since]")
    assert unread, "the laptop has unread stories"
    phone = open_site(browser, url=SYNC_URL)  # its cutoff: 1970, before the laptop's
    phone.evaluate("u => markRead(u)", unread[0])  # read here before syncing
    join(phone, code)
    assert until(phone, "s => since === s", cutoff), "takes the later cutoff too"
    assert until(phone, "u => !isRead(u)", unread[0]), "its own read gave way"
    laptop.evaluate("syncNow()")
    assert laptop.evaluate("[items.filter(isUnread).map(i => i.url), since]") == [unread, cutoff], "the laptop is unchanged"
    assert a.problems == [] and b.problems == [] and laptop.problems == [] and phone.problems == []


def test_sync_sheet_keeps_focus_on_a_visible_control(browser):
    a = open_site(browser, url=SYNC_URL)
    focused = lambda: a.evaluate("(() => { const e = document.activeElement; return e !== document.body && e.offsetParent !== null; })()")
    open_sync(a)
    assert focused()
    a.click("#sync-create")
    a.wait_for_selector("#sync-show:text-matches('-')")
    assert focused(), "after generating a code"
    a.click("#sync-show-back")
    a.keyboard.press("Escape")
    open_sync(a)
    assert until(a, "document.activeElement.id === 'sync-add-device'"), "on opening while syncing"
    a.click("#sync-add-device")
    assert focused(), "after generating another code"
    assert a.problems == []




def test_too_many_code_tries_says_so(browser):
    b = open_site(browser, url=SYNC_URL)
    b.context.route("**/api/auth/link/finish", lambda r: r.fulfill(status=429, json={"error": "too many requests"}))
    open_sync(b)
    b.click("#sync-use-code")
    b.fill("#sync-code", "ABCD-EFGH")
    b.click("#sync-code-go")
    b.wait_for_selector("#sync-err:not([hidden])")
    assert "Too many tries" in b.inner_text("#sync-err")
    b.problems = [p for p in b.problems if "429" not in p]  # the stubbed response itself
    assert b.problems == []



def test_an_open_device_list_keeps_up_with_other_devices(browser):
    """With the sheet open on one device, another device joining shows up there without closing the sheet. (Removals, open or
    closed: test_every_action_reaches_every_other_device.)"""
    size = {"viewport": {"width": 1300, "height": 900}}
    a = open_site(browser, url=SYNC_URL, **size)
    code = turn_on(a)
    a.click("#sync-show-back")  # Done
    open_sync(a)  # left open on the device list
    a.wait_for_selector("#sync-devices li")
    b = open_site(browser, url=SYNC_URL, **size)
    join(b, code)
    assert until(a, "document.querySelectorAll('#sync-devices li').length === 2", timeout=8000), "the new device appears"
    assert a.problems == [] and b.problems == []



def test_a_code_screen_notices_this_device_was_removed(browser):
    size = {"viewport": {"width": 1300, "height": 900}}
    a = open_site(browser, url=SYNC_URL, **size)
    code = turn_on(a)
    a.click("#sync-show-back")
    b = open_site(browser, url=SYNC_URL, **size)
    join(b, code)
    open_sync(a)
    a.click("#sync-add-device")  # left showing a new code
    a.wait_for_selector("#sync-show:text-matches('-')")
    open_sync(b)
    b.wait_for_selector("#sync-devices li >> nth=1")
    b.locator("#sync-devices li", has_not_text="This device").get_by_role("button").click()
    assert until(a, "!syncOn && document.querySelector('#sync [data-view=out]').hidden === false", timeout=8000)
    assert a.problems == [] and b.problems == []


def test_an_open_sheet_follows_sync_turned_on_in_another_tab(browser):
    a = open_site(browser, url=SYNC_URL)
    b = a.context.new_page()
    b.problems = []
    b.goto(SYNC_URL)
    enter_list(b)
    open_sync(b)  # open, on the start screen
    turn_on(a)
    assert until(b, "document.querySelector('#sync [data-view=in]').hidden === false"), "moves to the device list"
    assert a.problems == [] and b.problems == []


# Live updates: pushed over a WebSocket from the sync's Durable Object, never polled.

def test_a_batch_over_64_kb_in_bytes_still_syncs(browser):
    """Cards in a script that takes several bytes a character can make a batch short in characters but over the 64 KB a
    keepalive request may carry. The browser refuses such a request outright, so it has to go without keepalive."""
    a = open_site(browser, url=SYNC_URL, viewport={"width": 1300, "height": 900})
    turn_on(a)
    a.keyboard.press("Escape")
    assert until(a, "syncState === 'ok' && !laterPending.size"), "first sync done"
    # 40 saves whose summaries are Cyrillic: about 40,000 characters but 75,000 bytes.
    a.evaluate("""() => { for (const i of items.slice(4, 44)) { later[i.url] = [1, Date.now(), { ...cardOf(i), s: 'ж'.repeat(900), u: [] }]; laterPending.add(i.url); }
                          saveLater(); syncNow(); }""")
    assert until(a, "!laterPending.size", timeout=15000), "every save went"
    assert a.evaluate("syncState") == "ok"
    assert a.problems == []


def _pair(browser):
    size = {"viewport": {"width": 1300, "height": 900}}
    a = open_site(browser, url=SYNC_URL, **size)
    code = turn_on(a)
    a.click("#sync-show-back")
    b = open_site(browser, url=SYNC_URL, **size)
    join(b, code)
    assert until(a, "live?.readyState === 1") and until(b, "live?.readyState === 1"), "both connected"
    return a, b


def test_an_open_sheet_makes_no_requests_while_it_waits(browser):
    a, b = _pair(browser)
    calls = []
    a.on("request", lambda r: calls.append(r.url) if "/api/" in r.url else None)
    # Fake timers, installed before the sheet sets any: each run_for passes a minute at once, far longer than any old
    # polling interval, so a poll added to either view would fire a dozen times.
    a.clock.install()
    open_sync(a)
    a.wait_for_selector("#sync-devices li >> nth=1")
    calls.clear()
    a.clock.run_for(60_000)
    assert calls == [], "the device list"
    a.click("#sync-add-device")
    a.wait_for_selector("#sync-show:text-matches('-')")
    calls.clear()
    a.clock.run_for(60_000)
    assert calls == [], "a code waiting to be used"
    assert a.problems == [] and b.problems == []




def test_a_mark_reaches_the_other_open_device_on_its_own(browser):
    a, b = _pair(browser)
    url = a.evaluate("items[4].url")
    a.evaluate("u => markRead(u)", url)
    assert until(b, "u => isRead(u)", url, timeout=8000), "pushed, then pulled, with nothing done on b"
    assert a.problems == [] and b.problems == []


PICK = "p => document.querySelector(`#fmt-themes [data-pick='${p}']`).click()"  # the theme buttons (Display options), as a click on one


def test_preferences_reach_the_other_open_device_and_screen_settings_stay(browser):
    """The theme, the typeface and Hide read stories follow the reader to an open device, pushed like a mark. Text size and fluid width
    suit a screen, so they stay with the device that set them."""
    a, b = _pair(browser)
    a.evaluate(PICK, "dark")
    a.evaluate("document.querySelector(\"#format-pop [data-font='literata']\").click()")
    a.evaluate("setHideRead(true); notePref('hideRead')")  # Settings' switch
    a.evaluate("document.querySelector(\"#format-pop [data-size='3']\").click(); $('format-fluid').click()")
    a.evaluate("syncNow()")
    assert until(a, "!prefsPending.size")
    assert until(b, "document.documentElement.dataset.theme === 'dark' && localStorage.getItem('theme') === 'dark'", timeout=8000), "pushed, then pulled"
    assert until(b, "hideRead")
    assert until(b, "font === 'literata' && localStorage.getItem('font') === 'literata' && document.querySelector(\"#format-pop [data-font='literata']\").getAttribute('aria-pressed') === 'true'")
    assert b.evaluate("[textSize, fluid, prefsPending.size]") == [1, 0, 0], "screen settings stay; applying isn't a change of b's own"
    a.evaluate(PICK, "auto")  # back to the system's, which is stored as no theme at all
    a.evaluate("syncNow()")
    assert until(b, "localStorage.getItem('theme') === null", timeout=8000)
    assert a.problems == [] and b.problems == []


def test_a_second_theme_swap_before_the_first_lands_is_no_error(browser):
    """Two swaps in a row (a synced theme and another tab's storage event can land together) leave the second theme, and no
    error: the first transition, skipped, used to reject with nothing to catch it."""
    pg = open_site(browser, viewport={"width": 1300, "height": 900}, color_scheme="light")
    pg.evaluate("swapTheme('dark'); swapTheme('dark'); swapTheme('light'); swapTheme('dark')")
    assert until(pg, "document.documentElement.dataset.theme === 'dark'")
    pg.wait_for_timeout(500)
    assert pg.problems == []


def test_every_open_tab_follows_a_synced_preference(browser):
    """A synced theme reaches each of a browser's open tabs. The first to hear of it stores it; the others find the stored
    value already matching, so they follow by the storage event. (They once kept the old theme showing.)"""
    a, b = _pair(browser)
    a2 = a.context.new_page()
    a2.problems = []
    a2.goto(SYNC_URL)
    enter_list(a2)
    assert until(a2, "live?.readyState === 1")
    b.evaluate(PICK, "dark")
    b.evaluate("setHideRead(true); notePref('hideRead')")
    b.evaluate("syncNow()")
    for tab in (a, a2):
        assert until(tab, "document.documentElement.dataset.theme === 'dark' && hideRead", timeout=8000)
        assert until(tab, "document.querySelector(\"#fmt-themes [data-pick='dark']\").getAttribute('aria-pressed') === 'true'")
    assert a.problems == [] and a2.problems == [] and b.problems == []


def test_a_joining_device_takes_the_syncs_preferences(browser):
    """The first device's settings go in when it turns sync on, and a device joining by code takes them over its own, as it
    takes the sync's read state: a new phone looks like the others."""
    size = {"viewport": {"width": 1300, "height": 900}}
    a = open_site(browser, url=SYNC_URL, **size)
    a.evaluate(PICK, "light")
    a.evaluate("setHideRead(true); notePref('hideRead')")
    code = turn_on(a)
    assert until(a, "!prefsPending.size"), "sent with the first sync"
    b = open_site(browser, url=SYNC_URL, color_scheme="dark", **size)
    b.evaluate(PICK, "dark")
    join(b, code)
    assert until(b, "localStorage.getItem('theme') === 'light' && document.documentElement.dataset.theme === 'light' && hideRead"), "the sync's, not its own"
    assert b.evaluate("prefsPending.size") == 0
    b.evaluate(PICK, "dark")  # and from then on, its changes are everyone's
    b.evaluate("syncNow()")
    assert until(a, "localStorage.getItem('theme') === 'dark'", timeout=8000)
    assert a.problems == [] and b.problems == []


def test_hiding_the_tab_sends_waiting_saves_and_settings(browser):
    """A phone may never come back to a hidden tab, so what's waiting goes at once, not after the usual pause."""
    a, b = _pair(browser)
    hide = "v => { Object.defineProperty(document, 'hidden', { value: v, configurable: true }); document.dispatchEvent(new Event('visibilitychange')); }"
    a.evaluate(PICK, "dark")
    assert a.evaluate("prefsPending.size") > 0
    a.evaluate("clearTimeout(pushTimer)")  # only hiding can send it now
    a.evaluate(hide, True)
    assert until(b, "localStorage.getItem('theme') === 'dark'", timeout=8000)
    assert a.problems == [] and b.problems == []


def test_hiding_the_tab_closes_the_connection_and_showing_it_catches_up(browser):
    a, b = _pair(browser)
    hide = "v => { Object.defineProperty(document, 'hidden', { value: v, configurable: true }); document.dispatchEvent(new Event('visibilitychange')); }"
    b.evaluate(hide, True)
    assert until(b, "live === null"), "closed while hidden: nothing to wake the object"
    url = a.evaluate("items[6].url")
    a.evaluate("u => markRead(u)", url)
    a.evaluate("syncNow()")
    assert until(a, "!pending.size")
    assert not b.evaluate("u => isRead(u)", url)
    b.evaluate(hide, False)
    assert until(b, "live?.readyState === 1") and until(b, "u => isRead(u)", url), "back in view: reconnects and catches up"
    assert a.problems == [] and b.problems == []





def test_a_scanned_code_waits_for_continue(browser):
    """A link can't be told from a scan, and one sent by someone else mustn't join their sync: the code is filled in, and
    a device already syncing is told it would move, but nothing happens until Continue."""
    size = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
    laptop = open_site(browser, url=SYNC_URL, viewport={"width": 1300, "height": 900})
    code = turn_on(laptop)
    phone = open_site(browser, url=SYNC_URL, **size)
    turn_on(phone)  # a sync of its own, never joined
    phone.keyboard.press("Escape")
    phone.goto("about:blank")
    phone.goto(f"{SYNC_URL.rstrip('/')}/#sync={code}")
    phone.wait_for_selector("#sync-code-switch:not([hidden])")  # told it would move
    phone.wait_for_selector("#sync-code-go:focus")
    phone.wait_for_timeout(1000)
    assert phone.input_value("#sync-code") == code, "filled in"
    assert not laptop.evaluate("/syncing now/.test(document.getElementById('sync-note').textContent)"), "not joined yet"
    phone.click("#sync-code-go")
    assert until(phone, "syncOn && document.querySelector('#sync [data-view=in]').hidden === false", timeout=8000), "joined on Continue"
    assert until(laptop, "/syncing now/.test(document.getElementById('sync-note').textContent)", timeout=8000)
    assert laptop.problems == [] and phone.problems == []



def test_a_code_for_the_sync_a_device_is_in_keeps_what_it_hasnt_sent(browser):
    size = {"viewport": {"width": 1300, "height": 900}}
    a = open_site(browser, url=SYNC_URL, **size)
    code = turn_on(a)
    b = open_site(browser, url=SYNC_URL, **size)
    join(b, code)
    assert until(a, "/syncing now/.test(document.getElementById('sync-note').textContent)", timeout=8000)
    a.keyboard.press("Escape")
    open_sync(a)
    a.click("#sync-add-device")  # a second code for the same sync
    a.wait_for_selector("#sync-show:text-matches('^[0-9A-Z]{4}-[0-9A-Z]{4}$')")
    again = a.inner_text("#sync-show")
    b.route("**/api/sync", lambda route: None)  # held, as offline: the mark stays unsent
    url = b.evaluate("items[3].url")
    read_one(b, 3)
    assert until(b, "u => pending.has(u)", url)
    open_sync(b)
    b.evaluate("syncView('code')")  # where a syncing device's sheet offers it (Enter its sync code instead)
    b.fill("#sync-code", again)
    b.press("#sync-code", "Enter")
    assert until(b, "document.querySelector('#sync [data-view=in]').hidden === false"), "joined: the devices"
    assert b.evaluate("u => pending.has(u) && readSet.has(u)", url), "still to send, still read"
    assert a.problems == []


def test_a_scan_in_an_apps_built_in_browser_leaves_the_code_for_the_real_one(browser):
    """A camera's QR scan can open in the Google app's own browser, which keeps its own storage. It mustn't spend the code
    there: it shows it, unused, so the reader can enter it in their browser."""
    laptop = open_site(browser, url=SYNC_URL, viewport={"width": 1300, "height": 900})
    code = turn_on(laptop)
    gsa = "Mozilla/5.0 (Linux; Android 15; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/131.0 Mobile Safari/537.36 GSA/15.44"
    lens = open_site(browser, url=SYNC_URL, user_agent=gsa, viewport={"width": 390, "height": 844}, is_mobile=True)
    lens.goto("about:blank")
    lens.goto(f"{SYNC_URL.rstrip('/')}/#sync={code}")
    lens.wait_for_selector("#sync-code-inapp:not([hidden])")
    lens.wait_for_timeout(1000)
    assert not lens.evaluate("syncOn") and lens.input_value("#sync-code") == code, "shown, not used"
    phone = open_site(browser, url=SYNC_URL, viewport={"width": 390, "height": 844}, is_mobile=True)
    join(phone, code)  # still good in the real browser
    assert laptop.problems == [] and lens.problems == [] and phone.problems == []


def test_an_older_tab_catches_up_when_its_sheet_opens(browser):
    """A tab frozen in the background while another tab joined (so it never heard) mustn't offer to start a sync this
    browser already has: opening the sheet syncs first."""
    laptop = open_site(browser, url=SYNC_URL, viewport={"width": 1300, "height": 900})
    code = turn_on(laptop)
    phone = open_site(browser, url=SYNC_URL, viewport={"width": 390, "height": 844}, is_mobile=True)
    old = phone.context.new_page()
    old.problems = []
    old.goto(SYNC_URL)
    enter_list(old)
    join(phone, code)
    old.evaluate("disconnectLive(); syncOn = false; showSync()")  # as if it slept through it
    open_sync(old)
    assert until(old, "syncOn && document.querySelector('#sync [data-view=in]').hidden === false"), "catches up"
    assert laptop.problems == [] and phone.problems == [] and old.problems == []


def test_the_device_list_names_brave_and_not_chrome(browser):
    a = open_site(browser, url=SYNC_URL, viewport={"width": 1300, "height": 900})
    code = turn_on(a)
    b = open_site(browser, url=SYNC_URL, viewport={"width": 1300, "height": 900},
                  extra_http_headers={"Sec-CH-UA": '"Brave";v="131", "Chromium";v="131", "Not_A Brand";v="24"'})
    join(b, code)
    a.click("#sync-show-back")  # Done
    open_sync(a)
    a.wait_for_selector("#sync-devices li >> nth=1")
    assert a.locator("#sync-devices li", has_text="Brave on").count() == 1
    assert a.problems == [] and b.problems == []



# Every action, seen from every other device: the whole class of "one device changed something; did the others hear?",
# checked together rather than one bug at a time. Each other device is checked with its sheet open on the device list and
# with it closed, and must reach the right state by itself, pushed, within a few seconds.

import pytest

STOP = "Sync is off on this device"


def _group(browser, n):
    size = {"viewport": {"width": 1300, "height": 900}}
    a = open_site(browser, url=SYNC_URL, **size)
    devices = [a]
    code = turn_on(a)
    for i in range(1, n):
        if i > 1:
            open_sync(a)
            a.click("#sync-add-device")
            a.wait_for_selector("#sync-show:text-matches('^[0-9A-Z]{4}-[0-9A-Z]{4}$')")
            code = a.inner_text("#sync-show")
        d = open_site(browser, url=SYNC_URL, **size)
        join(d, code)
        assert until(a, "document.querySelector('#sync [data-view=in]').hidden === false", timeout=8000), "paired: the devices, on both"
        devices.append(d)
    for d in devices:
        assert until(d, "live?.readyState === 1"), "connected"
    return devices


def _off(d, timeout=4000):
    """Stopped syncing by itself: no sync button, and the reason it'll show (in the sheet now, or the next time it opens)."""
    assert until(d, "!syncOn", timeout=timeout), "stops by itself"
    return d.evaluate("syncNotice || document.getElementById('sync-msg').textContent")


@pytest.mark.parametrize("sheet", ["open", "closed"])
@pytest.mark.parametrize("n,action", [(2, "remove"), (2, "leave"), (3, "remove"), (3, "leave")])
def test_every_action_reaches_every_other_device(browser, n, action, sheet):
    devices = _group(browser, n)
    actor, others = devices[0], devices[1:]
    if sheet == "open":  # the watchers' sheets left open on the device list
        for d in others:
            open_sync(d)
            d.wait_for_selector(f"#sync-devices li >> nth={n - 1}")
    open_sync(actor)
    actor.wait_for_selector(f"#sync-devices li >> nth={n - 1}")
    if action == "remove":  # the device listed last, whichever that is
        actor.locator("#sync-devices li").nth(n - 1).get_by_role("button").click()
        for _ in range(60):
            removed = [d for d in others if not d.evaluate("syncOn")]
            if removed:
                break
            actor.wait_for_timeout(100)
        assert len(removed) == 1, "exactly one device was removed"
        if n == 3:
            assert until(actor, "document.querySelectorAll('#sync-devices li').length === 2", timeout=4000), "the actor's list updates"
        assert STOP in _off(removed[0])
        staying = [d for d in others if d is not removed[0]]
    else:
        actor.click("#sync-leave")
        staying = others if n > 2 else []
        if n == 2:  # the device left on its own: the sync ends
            assert STOP in _off(others[0])

    for d in others:
        if d in staying:
            assert d.evaluate("syncOn"), "carries on"
            if sheet == "open":
                assert until(d, "document.querySelectorAll('#sync-devices li').length === 2", timeout=4000), "its open list updates"
        elif sheet == "open":
            assert d.evaluate("document.querySelector('#sync [data-view=out]').hidden === false"), "its open sheet resets"
    # The actor: still syncing only if it removed one of three.
    assert until(actor, "on => syncOn === on", action == "remove" and n == 3), "the actor's own state"
    if action == "remove" and n == 2:
        assert STOP in actor.inner_text("#sync-msg")
    for d in devices:
        assert d.problems == [], d.problems


def test_a_device_in_the_background_catches_up_when_shown(browser):
    a, b = _group(browser, 2)
    hide = "v => { Object.defineProperty(document, 'hidden', { value: v, configurable: true }); document.dispatchEvent(new Event('visibilitychange')); }"
    b.evaluate(hide, True)
    assert until(b, "live === null")
    open_sync(a)
    a.click("#sync-leave")  # leaves b alone: its sync ends
    b.wait_for_timeout(1000)
    assert b.evaluate("syncOn"), "hidden: it hasn't heard (its connection is closed, at no cost)"
    b.evaluate(hide, False)
    assert until(b, "!syncOn", timeout=5000), "shown: it finds out"
    open_sync(b)
    assert "Sync is off on this device" in b.inner_text("#sync-msg")
    assert a.problems == [] and b.problems == []


# The site's own state checks below (#240–#262): each one is a way the page went wrong that these tests now hold.

def top_card(pg):
    """The row at the top of the docked list's view."""
    return pg.evaluate("() => { const c = document.getElementById('col').getBoundingClientRect();"
                       " return document.elementFromPoint(c.left + c.width / 2, c.top + 120)?.closest('a.card')?.href; }")


def test_the_list_holds_still_when_more_loads_or_it_is_redrawn(browser):
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    assert pg.evaluate("shown.length > 2 * PAGE")
    pg.evaluate("document.querySelectorAll('a.card')[33].scrollIntoView({ block: 'start' })")
    pg.wait_for_timeout(200)
    at = top_card(pg)
    pg.evaluate("showMore(limit + PAGE)")  # the next page, as the sentinel loads it
    pg.wait_for_timeout(200)
    assert top_card(pg) == at, "rows added below move nothing above"
    pg.evaluate("renderItems(true)")  # the whole list drawn again, as Mark above as read and a new build do
    pg.wait_for_timeout(200)
    assert top_card(pg) == at, "a redraw keeps the same rows in view"
    assert pg.problems == []


def test_j_moves_on_past_each_page_of_the_list(browser):
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    page = pg.evaluate("PAGE")
    pg.locator("a.card").first.focus()
    for _ in range(page + 5):
        pg.keyboard.press("j")
        pg.wait_for_timeout(20)
    assert pg.evaluate("[...document.querySelectorAll('a.card')].indexOf(document.activeElement)") == page + 5
    assert pg.problems == []


def test_a_phone_story_closed_before_its_article_arrives_shows_it_when_reopened(browser):
    pg, held, title, frame = held_reader(browser, viewport={"width": 412, "height": 900}, is_mobile=True, has_touch=True)
    assert until(pg, "document.querySelector('#reader-body iframe')") and len(held) == 1
    url = urllib.parse.parse_qs(urllib.parse.urlsplit(held[0].request.url).query)["url"][0]
    pg.go_back()
    wait_until_closed(pg)
    held[0].fulfill(content_type="application/json", body=json.dumps({"url": url, "content": BODY}))
    assert until(pg, "u => articles.has(u)", url)
    pg.locator(f"a.card[href='{url}']").click()
    frame.locator("p", has_text="Paragraph 29").wait_for(timeout=3000)
    assert len(held) == 1, "stored once already: not asked for again"


def test_a_swipe_in_a_docked_article_leaves_it_open(browser):
    pg = open_site(browser, viewport={"width": 900, "height": 800}, has_touch=True)
    pg.locator("a.card").first.click()
    pg.frame_locator("#reader-body iframe:not(.loading)").locator("p").nth(29).wait_for()
    box = pg.locator("#reader-body").bounding_box()
    x, y = box["x"] + 40, box["y"] + 300
    cdp = pg.context.new_cdp_session(pg)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
    for k in range(1, 13):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x + 20 * k, "y": y + 2}]})
        pg.wait_for_timeout(16)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    pg.wait_for_timeout(500)
    assert reading(pg), "docked, the reader doesn't slide, so a swipe doesn't close it"
    assert pg.problems == []


def test_the_closed_phone_search_stays_out_of_reach_after_a_story(browser):
    pg = open_site(browser, viewport={"width": 412, "height": 800}, is_mobile=True, has_touch=True)
    assert pg.evaluate("document.getElementById('search-drawer').inert")
    first_card(pg)[0].tap()
    assert until(pg, "document.body.classList.contains('reading')")
    pg.go_back()
    wait_until_closed(pg)
    assert pg.evaluate("document.getElementById('search-drawer').inert")
    assert pg.problems == []


def test_the_article_leaves_the_browsers_own_shortcuts_alone(browser):
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    pg.locator("a.card").first.click()
    pg.frame_locator("#reader-body iframe:not(.loading)").locator("main p").first.wait_for()
    frame = next(f for f in pg.frames if f != pg.main_frame and f.name == "" and "Paragraph" in f.content())
    taken = lambda key, ctrl: not frame.evaluate("([key, ctrl]) => dispatchEvent(new KeyboardEvent('keydown', { key, ctrlKey: ctrl, cancelable: true }))", [key, ctrl])
    for key in ("s", "j", "m", "ArrowLeft", "ArrowRight"):
        assert not taken(key, True), f"Ctrl+{key} is the browser's"
    assert taken("s", False), "s alone is the page's"  # j and the arrows alone would open the next story, which replaces this frame
    assert taken("k", True), "Ctrl+K opens search from the article"
    assert pg.problems == []


def test_a_dialog_closes_on_its_backdrop_but_not_its_own_padding(browser):
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    open_settings(pg)
    box = pg.locator("#settings").bounding_box()
    pg.mouse.click(box["x"] + 6, box["y"] + 6)
    assert pg.evaluate("document.getElementById('settings').open"), "a click in its padding"
    pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + 6)
    pg.mouse.down()
    pg.mouse.move(box["x"] - 30, box["y"] - 30)
    pg.mouse.up()
    assert pg.evaluate("document.getElementById('settings').open"), "a drag that ends outside it"
    pg.mouse.click(5, 5)
    assert until(pg, "!document.getElementById('settings').open"), "a click on the backdrop"
    assert pg.problems == []


def test_phone_search_closes_with_one_tap_after_back_and_forward(browser):
    pg = open_site(browser, viewport={"width": 412, "height": 800}, is_mobile=True, has_touch=True)
    settle = lambda: until(pg, "!document.getAnimations().some(a => a instanceof CSSTransition)")
    pg.tap("#search-btn")
    assert until(pg, "document.body.classList.contains('searching')") and settle()
    pg.go_back()
    assert until(pg, "!document.body.classList.contains('searching')") and settle()
    pg.go_forward()
    pg.wait_for_timeout(300)
    pg.tap("#search-btn")
    assert until(pg, "document.body.classList.contains('searching')") and settle()
    pg.tap("#search-btn")
    assert until(pg, "!document.body.classList.contains('searching')"), "one tap closes it"
    assert pg.problems == []


def test_a_topic_picked_by_keyboard_keeps_focus(browser):
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    pg.focus("#filters [data-f='security']")
    pg.keyboard.press("Enter")
    assert pg.evaluate("filter") == "security"
    assert pg.evaluate("document.activeElement.dataset.f") == "security"
    assert pg.problems == []


def test_the_docked_reader_pane_is_never_hidden_from_screen_readers(browser):
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    assert pg.get_attribute("#reader", "aria-hidden") == "false", "its display options are there with no story open"
    pg.context.close()
    ph = open_site(browser, viewport={"width": 412, "height": 800}, is_mobile=True, has_touch=True)
    assert ph.get_attribute("#reader", "aria-hidden") == "true", "a phone's closed reader is off screen"
    first_card(ph)[0].tap()
    assert until(ph, "document.getElementById('reader').getAttribute('aria-hidden') === 'false'")
    assert ph.problems == []


def test_a_refused_device_list_leaves_sync_on(browser):
    a = open_site(browser, url=SYNC_URL, viewport={"width": 1300, "height": 900})
    turn_on(a)
    a.keyboard.press("Escape")
    assert until(a, "!pending.size && syncState === 'ok'")
    a.route("**/api/auth/me", lambda route: route.fulfill(status=429, json={"error": "too many requests"}))
    open_sync(a)
    a.wait_for_selector("[data-view=in]:not([hidden])")
    a.wait_for_timeout(500)
    assert a.evaluate("syncOn"), "a rate limit says nothing about the session"
    assert a.locator("[data-view=in]").is_visible()
    assert [p for p in a.problems if "Failed to load resource" not in p] == []


def test_a_message_on_a_closed_live_connection_is_ignored(browser):
    a = open_site(browser, url=SYNC_URL, viewport={"width": 1300, "height": 900})
    turn_on(a)
    a.keyboard.press("Escape")
    assert until(a, "live && live.readyState === 1")
    a.evaluate("() => { const ws = live; disconnectLive(); ws.onmessage({ data: JSON.stringify({ t: 'ended' }) }); }")
    assert a.evaluate("syncOn"), "the old connection's sync isn't this one any more"
    assert a.problems == []


def test_listen_works_again_after_a_failed_load(browser):
    [url] = with_upshot()
    pg = open_site(browser, audio={url: timed(32)}, viewport={"width": 1440, "height": 900})
    pg.context.route("**/*.m4a", lambda route: route.fulfill(status=404, body=b"", headers={"Access-Control-Allow-Origin": "*"}))
    card = pg.locator(f"a.card[href='{url}']")
    card.click()
    btn = pg.locator("#reader-listen")
    btn.wait_for()
    btn.click()
    assert until(pg, "!!player.error"), "the file didn't load"
    pg.context.unroute("**/*.m4a")
    pg.keyboard.press("Escape")
    wait_until_closed(pg)
    card.click()
    btn.wait_for()
    btn.click()
    assert until(pg, "!player.paused"), "plays once the file is there"
    assert [p for p in pg.problems if "Failed to load resource" not in p] == []


def test_lists_keep_their_place_and_the_basics_hold(browser):
    """A list switched to opens at its top and Back returns to where the last one was left; search matches word starts;
    the tab names the story open; a phone shows the toast on screen."""
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    col = lambda: pg.evaluate("document.getElementById('col').scrollTop")
    pg.evaluate("document.getElementById('col').scrollTop = 1200")
    until(pg, "history.state?.y === 1200 || true")
    pg.wait_for_timeout(300)  # the place is noted a moment after scrolling stops
    pg.locator("#filters [data-f='security']").click()
    assert col() == 0, "another list opens at its top"
    pg.go_back()
    assert until(pg, "filter === 'all'") and abs(col() - 1200) < 2, "back returns to where All was left"
    assert pg.evaluate("searchHit({ title: 'New flaws found', summary: '', publisher: 'X', url: 'https://x.test/' }, 'aws')") is False
    assert pg.evaluate("searchHit({ title: 'AWS outage', summary: '', publisher: 'X', url: 'https://x.test/' }, 'aws')") is True
    assert pg.evaluate("searchHit({ title: 'Patch now', summary: '', tldr: ['Fixed in FortiOS 7.4.2'], publisher: 'X', url: 'https://x.test/' }, 'fortios')") is True, "the upshot is searched"
    # The panel ranks by the same word-start rule: a title holding the word mid-word is no title match.
    pg.evaluate("""items.unshift({ ...items[0], url: 'https://x.test/mid', title: 'Zzqxaws found', summary: 'Qxaws report' },
                                 { ...items[0], url: 'https://x.test/start', title: 'Report: qxaws outage', summary: '' })""")
    pg.keyboard.press("/")
    pg.locator("#palette-q").fill("qxaws")
    assert until(pg, "pal.results.length === 2 && pal.results[0].url === 'https://x.test/start'"), "word-start title match ranks first"
    pg.keyboard.press("Escape")
    pg.evaluate("items.splice(0, 2)")
    pg.evaluate("openReader(items[0])")
    assert until(pg, "document.title.includes(items[0].title)"), "the tab names the story"
    assert pg.problems == []
    ph = open_site(browser, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    ph.evaluate("say('Added Acme to Exposure')")
    ph.wait_for_timeout(300)
    box = ph.locator("#toast").bounding_box()
    assert box and 0 <= box["x"] and box["x"] + box["width"] <= 390 and 0 <= box["y"] <= 844, f"on screen: {box}"
    assert ph.problems == []


def test_tablet_widths_name_the_list_and_reach_the_topics_and_search(browser):
    """Between a phone and a desktop, the list's page shows its name with a chevron back to the topics, and search."""
    pg = open_site(browser, viewport={"width": 820, "height": 1180})
    assert until(pg, "document.body.classList.contains('pane-list')")
    assert pg.locator("#list-back").is_visible() and pg.locator("#search-btn").is_visible() and pg.inner_text("#list-name") == "All"
    pg.locator("#list-back").click()
    assert until(pg, "!document.body.classList.contains('pane-list')"), "the chevron brings the topics back"
    assert pg.locator("#filters [data-f='security']").is_visible()
    pg.locator("#filters [data-f='security']").click()
    assert until(pg, "document.body.classList.contains('pane-list')") and pg.inner_text("#list-name") == "Security"
    pg.locator("#search-btn").click()
    assert pg.evaluate("document.getElementById('palette').open")
    assert pg.problems == []


# The Weekly Upshot: two editions written from the site's own stories, the newer with a lead image.
# A data: address: the reader's sandboxed frame loads its own copy, which CI's Chrome (out of process) doesn't route.
HERO = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="


def with_editions(browser, image_loads=True, **context):
    files = {}
    def patch(data):
        s = data["items"]
        security = next(i for i in s if i["category"] == "security")
        def edition(week, end, no, image):
            ed = {"week": week, "end": end, "url": f"https://upshot.me/week/{week}", "headline": f"Edition {no} headline", "no": no,
                  "at": f"{end}T10:00:00+00:00", "upshot": [{"text": "First bullet.", "cites": [s[0]["url"]]}, {"text": "Second bullet.", "cites": [s[1]["url"], s[2]["url"]]}],
                  "sections": [{"key": "security", "paragraphs": [{"lead": "A flaw under attack", "text": "Paragraph about CVE-2026-1.", "cites": [security["url"]]}]},
                               {"key": "ai", "paragraphs": [{"text": "A paragraph with no lead.", "cites": ["https://gone.test/old"]}]}],
                  "refs": {i["url"]: [i["publisher"], i["title"]] for i in (s[0], s[1], s[2], security)} | {"https://gone.test/old": ["Gone Daily", "Old"]},
                  "words": 460, **({"image": {"src": HERO if image_loads else "data:image/png;base64,broken", "story": s[0]["url"]}} if image else {})}
            files[week] = ed
            return {k: ed[k] for k in ("week", "end", "url", "headline", "no", "at")} | {"stories": 5, "minutes": 2, "lead": "First bullet."}
        data["editions"] = [edition("2098-11-30", "2098-12-06", 2, True), edition("2098-11-23", "2098-11-29", 1, False)]
    pg = open_site(browser, patch=patch, **context)
    pg.context.route("**/weeks/*.json", lambda r: r.fulfill(json=files[re.search(r"/weeks/([\d-]+)\.json", r.request.url).group(1)]))
    return pg, files


def edition_frame(pg):
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    return pg.frame_locator("#reader-body iframe:not(.loading)")


def test_the_weekly_upshot_lists_editions_and_reads_one_like_a_story(browser):
    """Under All, newest first, unread until opened; an edition opens in the reader with its masthead, headline, week,
    image, upshot and sections, its sources linked (gray once read), its own address, and no Read later or Mark unread."""
    pg, files = with_editions(browser, viewport={"width": 1440, "height": 900})
    names = pg.locator("#filters .f-name").all_inner_texts()
    assert names[:3] == ["All", "The Weekly Upshot", "Essentials"], names
    entry = pg.locator("#filters [data-f='weekly']")
    assert entry.locator(".f-count").inner_text().startswith("2")
    entry.click()
    rows = pg.locator("#items a.ed-row")
    assert rows.count() == 2 and rows.first.locator(".card-title").inner_text() == "November 30 – December 6"
    assert rows.first.locator(".card-meta").inner_text() == "5 stories · 2 min read" and rows.first.locator(".card-sum").inner_text() == "First bullet."
    assert pg.locator("#items a.ed-row.read").count() == 0
    story = files["2098-11-30"]["upshot"][1]["cites"][1]
    pg.evaluate("url => markRead(url)", story)  # one of its sources read already: not a bullet's first, which once was the only one that could go gray
    rows.first.click()
    f = edition_frame(pg)
    assert f.locator(".mast").inner_text().replace("\n", " ").upper() == "THE WEEKLY UPSHOT NO. 2"
    assert f.locator("h1").inner_text() == "Edition 2 headline" and f.locator("h1 a").count() == 0
    assert f.locator(".meta").inner_text() == "November 30 – December 6\u00a0· 2 min read"  # the dot keeps to the range
    assert f.locator(".hero img").get_attribute("src") == HERO
    assert f.locator(".todo li").count() == 2
    assert [t.upper() for t in f.locator(".ed-sec").all_inner_texts()] == ["SECURITY", "AI"]
    assert f.locator(".lead").all_inner_texts() == ["A flaw under attack"]
    assert f.locator(f'.todo .cites a[href="{story}"]').get_attribute("class") == "was-read"
    assert f.locator(f'.todo .cites a[href="{story}"] .ci').count() == 1, "with its icon, like the first"
    fade = lambda a: a.locator(".ci").evaluate("i => getComputedStyle(i).opacity")
    assert fade(f.locator(f'.todo .cites a[href="{story}"]')) == "0.5" and fade(f.locator(".todo .cites a").first) == "1", "read, its icon fades: more than a change of hue"
    color = lambda a: a.evaluate("a => getComputedStyle(a).color")
    assert color(f.locator(f'.todo .cites a[href="{story}"]')) == color(f.locator(".todo .cites a").first), "and it still looks like a link"
    gone = f.locator(".lp").last.locator(".cites a")  # a story since gone keeps its source's name, with a letter for its icon
    assert gone.locator(".ci.mono").inner_text() == "G" and gone.inner_text() == "GGone Daily"
    assert urllib.parse.urlsplit(pg.url).path == "/week/2098-11-30" and pg.title().endswith("The Weekly Upshot · Nov 30 – Dec 6 · Upshot")
    assert not pg.locator("#reader-later").is_visible() and not pg.locator("#reader-unread").is_visible()
    assert until(pg, "document.querySelector('#items a.ed-row').classList.contains('read')")
    assert entry.locator(".f-count").inner_text().startswith("1")
    f.locator(".todo .cites a").first.click()  # a source opens its story in the reader
    assert until(pg, f"readerFor === {json.dumps(files['2098-11-30']['upshot'][0]['cites'][0])}")
    assert not pg.evaluate("document.body.classList.contains('edition-open')"), "a story's own buttons come back"
    assert pg.problems == []


def test_hide_read_stories_hides_read_editions(browser):
    """Hide read stories applies to the Weekly list: a read edition goes, one opened from the list stays until it's drawn
    afresh, and with none unread the list says so and offers them back."""
    pg, files = with_editions(browser, viewport={"width": 1440, "height": 900})
    pg.evaluate("markRead(editions[1].url)")
    pg.locator("#filters [data-f='weekly']").click()
    rows = pg.locator("#items a.ed-row")
    assert rows.count() == 2
    pg.evaluate("setHideRead(true)")
    assert rows.count() == 1 and rows.first.get_attribute("data-week") == "2098-11-30"
    assert pg.locator("#hidden-note").is_visible(), "said where the list ends"
    rows.first.click()
    edition_frame(pg)
    pg.evaluate("renderItems(true)")
    assert rows.count() == 1, "opened from the list, it stays while the list shows"
    pg.evaluate("closeReader(); renderItems()")
    assert rows.count() == 0 and pg.locator("#items .empty").inner_text().startswith("No unread editions")
    pg.locator("#items .empty .show-read").click()
    assert rows.count() == 2 and not pg.locator("#hidden-note").is_visible()
    assert pg.problems == []


def test_a_first_visit_starts_with_only_the_newest_edition_unread(browser):
    """The back catalog from before the first visit counts as read; the newest edition stays unread until opened, however
    old, and one written after the first visit is unread too."""
    pg, files = with_editions(browser, viewport={"width": 1440, "height": 900})
    old = lambda week, end: {"week": week, "end": end, "url": f"https://upshot.me/week/{week}", "headline": "Old", "no": 0, "stories": 1, "minutes": 1, "lead": "Old."}
    pg.evaluate("e => { since = new Date().toISOString(); editions.push(e); renderFilters(); }", old("2020-01-06", "2020-01-12"))  # a first visit now
    assert pg.evaluate("isRead('https://upshot.me/week/2020-01-06')"), "before the first visit, and not the newest: read"
    assert not pg.evaluate("isRead(editions[0].url) || isRead(editions[1].url)"), "after the first visit: unread until opened"
    assert pg.locator("#filters [data-f='weekly'] .f-count").inner_text().startswith("2")
    pg.evaluate("e => { editions.length = 0; editions.push(e); }", old("2020-01-13", "2020-01-19"))
    assert not pg.evaluate("isRead(editions[0].url)"), "the newest stays unread however old"
    assert pg.problems == []


def test_an_edition_is_shared_by_its_address_and_back_returns_to_it_from_a_source(browser):
    """Share sends the edition's own address; S saves nothing; a source is a step forward, so Back returns to the edition;
    a source that's left the site opens at its publisher rather than a dead end, and isn't gray."""
    pg, files = with_editions(browser, viewport={"width": 1440, "height": 900}, permissions=["clipboard-read", "clipboard-write"])
    pg.locator("#filters [data-f='weekly']").click()
    pg.locator("#items a.ed-row").first.click()
    f = edition_frame(pg)
    pg.locator("#reader-send").click()
    assert pg.locator("#send-pop").is_visible(), "Share opens on an edition"
    pg.keyboard.press("Escape")
    saved = pg.evaluate("Object.keys(later).length")
    pg.keyboard.press("s")
    assert pg.evaluate("Object.keys(later).length") == saved, "an edition isn't saved to Read later"
    gone = f.locator(".lp").last.locator(".cites a")
    assert gone.get_attribute("class") is None
    pg.context.route("https://gone.test/**", lambda r: r.fulfill(content_type="text/html", body="<p>The publisher's page</p>"))
    with pg.context.expect_page() as popup:
        gone.click()
    assert popup.value.url.startswith("https://gone.test/")
    popup.value.close()
    f.locator(".todo .cites a").first.click()
    assert until(pg, f"readerFor === {json.dumps(files['2098-11-30']['upshot'][0]['cites'][0])}")
    pg.go_back()
    assert until(pg, "location.pathname === '/week/2098-11-30' && readerFor === 'https://upshot.me/week/2098-11-30'")
    assert pg.problems == []


def test_an_editions_address_opens_it_and_one_gone_says_so(browser):
    pg, _ = with_editions(browser, viewport={"width": 1440, "height": 900})
    pg.goto(URL.rstrip("/") + "/week/2098-11-23")
    f = edition_frame(pg)
    assert f.locator("h1").inner_text() == "Edition 1 headline" and f.locator(".hero").count() == 0  # no image: none drawn
    pg.goto(URL.rstrip("/") + "/week/2001-01-01")
    assert until(pg, "location.pathname === '/'")
    assert until(pg, "document.getElementById('status').textContent === 'That edition is no longer on Upshot'")
    assert pg.problems == []


def test_an_editions_image_that_wont_load_is_left_out(browser):
    pg, _ = with_editions(browser, image_loads=False, viewport={"width": 1440, "height": 900})
    pg.locator("#filters [data-f='weekly']").click()
    pg.locator("#items a.ed-row").first.click()
    f = edition_frame(pg)
    assert f.locator("h1").inner_text() == "Edition 2 headline"
    f.locator(".hero").wait_for(state="detached")  # drawn at once, then dropped when it fails
    assert pg.problems == []


def test_an_edition_shows_without_waiting_for_its_image(browser):
    """The lead image loads into its reserved box: an edition whose image never arrives still opens at once."""
    pg, files = with_editions(browser, viewport={"width": 1440, "height": 900})
    # A local socket that takes the connection and never answers. Not a route: the frame's own process can request the image
    # before Playwright intercepts there, and a routed host that isn't real would then fail its lookup and drop the image.
    with socket.create_server(("127.0.0.1", 0)) as hang:
        files["2098-11-30"]["image"]["src"] = f"https://127.0.0.1:{hang.getsockname()[1]}/hero.jpg"
        pg.locator("#filters [data-f='weekly']").click()
        pg.locator("#items a.ed-row").first.click()
        pg.wait_for_selector("#reader-body iframe:not(.loading)", timeout=3000)
        f = edition_frame(pg)
        assert f.locator("h1").inner_text() == "Edition 2 headline" and f.locator(".hero img").count() == 1
        assert pg.problems == []


def test_g_then_w_goes_to_the_weekly_upshot(browser):
    pg, _ = with_editions(browser, viewport={"width": 1440, "height": 900})
    pg.keyboard.press("g")
    pg.keyboard.press("w")
    assert until(pg, "filter === 'weekly'")
    assert pg.problems == []


def phone_swipe(pg):
    """A sideways swipe on a phone, through the touch events a finger makes."""
    cdp = pg.context.new_cdp_session(pg)
    def swipe(x0, x1, y=500):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x0, "y": y}]})
        for k in range(1, 9):
            cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x0 + (x1 - x0) * k / 8, "y": y + 2}]})
            pg.wait_for_timeout(16)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    return swipe


def test_on_a_phone_a_swipe_left_reopens_an_edition_or_a_cve_page_as_it_does_a_story(browser):
    """What was open last comes back on a swipe left in its list, whatever it was: an edition (not one of the stories) or a
    CVE page opened from Tracked (no story open under it). The story "…" stays off an edition's row."""
    pg, _ = with_editions(browser, viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    swipe = phone_swipe(pg)
    to_topics = lambda: (pg.tap("#list-back"), pg.wait_for_function("() => document.body.classList.contains('home')"))
    to_topics()
    pg.tap("#filters [data-f='weekly']")
    pg.locator("#items a.ed-row").first.tap()
    edition_frame(pg).locator("h1").wait_for()
    assert pg.locator("#card-more").is_hidden(), "a story's actions, never on an edition's row"
    pg.go_back()
    wait_until_closed(pg)
    swipe(330, 60)
    assert until(pg, "readerFor === 'https://upshot.me/week/2098-11-30' && document.body.classList.contains('reading')")
    assert edition_frame(pg).locator("h1").inner_text() == "Edition 2 headline"
    cve = pg.evaluate("Object.keys(cveInfo).find(id => cveInfo[id].name)")
    pg.go_back()
    wait_until_closed(pg)
    pg.evaluate("id => toggleTrack(id)", cve)
    to_topics()
    if pg.locator("#f-sec").is_hidden():
        pg.tap("#filters .f-fold")  # Security's lists, folded away
    pg.tap("#filters [data-f='tracked']")
    pg.locator(f'#items a.cve-row[data-cve="{cve}"]').tap()
    assert until(pg, f"readerCve === '{cve}'")
    pg.go_back()
    assert until(pg, "!document.body.classList.contains('reading')")
    swipe(330, 60)
    assert until(pg, f"readerCve === '{cve}' && document.body.classList.contains('reading')"), "the CVE page comes back"
    assert pg.problems == []


# ---- Newcomers: the welcome, the lists' lines and About ----------------------------------------------

EXPLAIN = {
    "essentials": "Five stories from the last seven days most worth knowing, picked again each morning, each with what to do about it.",
    "exploited": "Flaws attackers are using now, and software compromised through its supply chain. Each story says whether a patch is out.",
    "weekly": "Every Monday, the week before in a few minutes: the upshot, then a short section per topic, every line linked to its stories.",
    "tracked": "The CVEs you follow, from a CVE’s page or a story’s menu. One turns unread when an advisory, exploit code or a new story appears.",
    "stack": "Security stories about the vendors and products you run, narrowed by filters such as Exploited or CVSS 9+.",
}
WELCOME = [
    "The week’s tech news, minus the noise.",
    "Every hour, Upshot reads a curated list of feeds on AI, security, infrastructure, engineering and regulation, and keeps only what’s worth your time: a dozen stories on a big day, a few on a quiet one.",
    "Start with Essentials, the Weekly Upshot or Exploited."]
WELCOME_TEXT = "\n".join(WELCOME)
AXE_TAGS = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]}}


def newcomer(browser, patch=None, **context):
    """A first visit: nothing stored yet, so no 'since', and the welcome shows. `patch` edits data.json on its way in."""
    ctx = browser.new_context(**context)
    if patch:
        def patched(route):
            data = route.fetch().json()
            patch(data)
            route.fulfill(json=data)
        ctx.route("**/data.json*", patched)
    ctx.route("**/api/read?*", lambda route: route.fulfill(json={"content": BODY}))
    pg = ctx.new_page()
    pg.problems = []
    pg.on("pageerror", lambda e: pg.problems.append(f"page error: {e}"))
    pg.on("console", lambda m: pg.problems.append(f"console: {m.text}" + (f" ({m.location['url']})" if m.location.get("url") else "")) if m.type == "error" else None)
    pg.goto(URL)
    pg.wait_for_selector("a.card", state="attached")
    return pg


def pane(pg):
    """What the empty reader pane shows: its text, or the mark when it shows nothing of its own."""
    return pg.evaluate(r"""() => { const p = document.getElementById('pane-intro');
        return p.checkVisibility() ? p.innerText.replace(/\n+/g, '\n').trim() : getComputedStyle(document.getElementById('reader-body'), '::before').content !== 'none' ? 'mark' : '' }""")


def assert_colophon(box):
    """The welcome as About's colophon: the header's wordmark, its three paragraphs, a short rule, and three list links."""
    assert box.locator(".c-mark svg[aria-label='Upshot'] path.fg").count() == 1, "the header's wordmark"
    assert box.locator(".c-wrap p").all_inner_texts() == WELCOME
    assert box.locator("hr.c-rule").count() == 1
    links = box.locator(".c-small a")
    assert links.all_inner_texts() == ["Essentials", "the Weekly Upshot", "Exploited"]
    assert [links.nth(i).get_attribute("data-go") for i in range(3)] == ["essentials", "weekly", "exploited"]
    assert all(links.nth(i).evaluate("a => getComputedStyle(a).whiteSpace") == "nowrap" for i in range(3)), "never broken mid-name"
    assert box.locator(".eyebrow, .big-head, .intro-row, .welcome-mark, .welcome-end").count() == 0


def test_a_first_visit_shows_the_welcome_in_the_empty_pane_until_a_story_opens(browser):
    pg = newcomer(browser, patch=flag_some, viewport={"width": 1440, "height": 900})  # its Exploited link needs the list
    assert until(pg, "!!localStorage.getItem('welcome')")
    assert pane(pg) == WELCOME_TEXT
    assert_colophon(pg.locator("#pane-intro"))
    assert pg.locator("#pane-intro .start-btn").count() == 0, "no Start reading on a desktop"
    pg.reload()
    pg.wait_for_selector("a.card")
    assert pane(pg) == WELCOME_TEXT, "kept through a reload"
    for name, f in (("Essentials", "essentials"), ("the Weekly Upshot", "weekly")):
        pg.locator("#pane-intro .c-small a", has_text=name).click()
        assert until(pg, f"filter === '{f}'"), name
    pg.locator("#pane-intro .c-small a", has_text="Exploited").click()
    assert until(pg, "filter === 'exploited' && shown.length && shown.every(listed)"), "a link opens its list"
    assert urllib.parse.urlsplit(pg.url).path == "/" and not urllib.parse.urlsplit(pg.url).fragment
    assert pane(pg) == WELCOME_TEXT, "the welcome wins over the list's line"
    pg.locator("a.card").first.click()
    assert until(pg, "document.body.classList.contains('reading')")
    assert not pg.locator("#pane-intro").is_visible()
    pg.keyboard.press("Escape")
    assert until(pg, "!document.body.classList.contains('reading')")
    assert pane(pg) == f"Exploited\n{EXPLAIN['exploited']}", "a story opened: welcomed, for good"
    pg.reload()
    pg.wait_for_selector("a.card")
    assert pg.evaluate("localStorage.getItem('welcome')") is None and pane(pg) != "" and WELCOME[0] not in pane(pg)
    assert pg.problems == []


def test_three_lists_say_what_they_hold_in_the_empty_pane(browser):
    pg = open_site(browser, patch=flag_some, viewport={"width": 1440, "height": 900})
    assert pane(pg) == "mark", "All keeps the mark"
    for f in ("essentials", "exploited", "weekly"):
        pg.click(f"#filters [data-f='{f}']")
        assert until(pg, f"filter === '{f}'")
        assert pane(pg) == f"{pg.evaluate('f => label(f)', f)}\n{EXPLAIN[f]}"
        wrap = pg.locator("#pane-intro .c-wrap")
        assert wrap.locator(".c-ico[aria-hidden='true'] svg").evaluate("(s, f) => s.outerHTML === document.querySelector(`#filters [data-f='${f}'] svg`).outerHTML", f), "the sidebar's icon"
        assert wrap.locator(".c-ico svg").evaluate("s => { const c = getComputedStyle(s); return [c.width, c.fill, c.stroke === getComputedStyle(s.parentElement).color] }") == ["30px", "none", True], "plain stroke, 30px"
        assert wrap.locator(".c-ico").evaluate("e => getComputedStyle(e).backgroundColor") == "rgba(0, 0, 0, 0)", "no circle"
        assert wrap.locator("h2.c-name").evaluate("e => [getComputedStyle(e).fontSize, getComputedStyle(e).fontFamily.split(',')[0]]") == ["26px", '"Domaine Display"']
        assert wrap.locator("p.c-line").inner_text() == EXPLAIN[f]
        assert pg.locator("#pane-intro .list-big, #pane-intro .list-explain").count() == 0
    for f in ("later", "security", "all"):
        pg.click(f"#filters [data-f='{f}']")
        assert until(pg, f"filter === '{f}'")
        assert pane(pg) == "mark", f
    pg.click("#filters [data-f='essentials']")
    pg.locator("a.card").first.click()
    assert until(pg, "document.body.classList.contains('reading')") and not pg.locator("#pane-intro").is_visible()
    assert pg.problems == []


def test_tracked_and_exposure_explain_themselves_once_set(browser):
    """Empty, Tracked and Exposure say what they are in their own lists, so the pane keeps the mark and a phone's list ends
    with no line; set, they get a pane and a line like the other lists Upshot names."""
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    pg.click("#filters [data-f='stack']")
    assert until(pg, "filter === 'stack'")
    assert pane(pg) == "mark", "empty Exposure explains itself in its list"
    pg.evaluate("() => { stack = ['Microsoft']; saveStack(); renderFilters(); renderItems(true); }")
    assert until(pg, "document.querySelector('#pane-intro .c-name')?.textContent === 'Exposure'")
    assert pane(pg) == f"Exposure\n{EXPLAIN['stack']}"
    cve = pg.evaluate("Object.keys(cveInfo)[0]")
    pg.goto(f"{URL}/cve/{cve}")
    pg.locator(".cve-track").click()  # the page's own button, not the sidebar's Tracked
    assert until(pg, "trackedIds().length === 1")
    pg.goto(URL)
    pg.click("#filters [data-f='tracked']")
    assert until(pg, "filter === 'tracked'")
    assert pane(pg) == f"Tracked\n{EXPLAIN['tracked']}"
    assert pg.locator("#pane-intro .c-ico svg").evaluate("s => s.outerHTML === document.querySelector(\"#filters [data-f='tracked'] svg\").outerHTML"), "the sidebar's icon"
    assert pg.problems == []
    # A phone, with Microsoft in Exposure: its line at the list's end while it's set, gone once it's emptied. Reached by
    # taps, and judged once the line has caught up (its dataset names the list), not on one another list showed.
    ph = open_site(browser, viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True,
                   init="localStorage.setItem('stack', JSON.stringify(['Microsoft']))")
    to_topics(ph)
    ph.tap("#filters [data-f='stack']")
    assert until(ph, "filter === 'stack' && document.getElementById('end-line').dataset.f === 'stack'")
    assert end_line(ph) == EXPLAIN["stack"]
    ph.evaluate("() => { stack = []; saveStack(); renderFilters(); renderItems(true); }")
    assert until(ph, "document.getElementById('end-line').dataset.f === ''") and end_line(ph) is None
    # Tracked: always listed; its line once a CVE is tracked, gone with the last one.
    to_topics(ph)
    assert ph.locator("#filters [data-f='tracked']").count() == 1
    ph.evaluate("toggleTrack(Object.keys(cveInfo)[0])")
    ph.tap("#filters [data-f='tracked']")
    assert until(ph, "filter === 'tracked' && document.getElementById('end-line').dataset.f === 'tracked'")
    assert end_line(ph) == EXPLAIN["tracked"]
    ph.evaluate("toggleTrack(trackedIds()[0])")
    assert until(ph, "document.getElementById('end-line').dataset.f === ''") and end_line(ph) is None
    assert ph.problems == []


def test_a_phone_first_visit_gets_the_welcome_sheet_until_it_is_closed(browser):
    phone = {"viewport": {"width": 390, "height": 844}, "has_touch": True, "is_mobile": True}
    pg = newcomer(browser, **phone)
    sheet = pg.locator("#welcome-sheet")
    sheet.wait_for()
    assert pg.evaluate("document.getElementById('welcome-sheet').matches(':modal') && document.activeElement.id === 'welcome-sheet'"), "a modal dialog, focused"
    assert pg.evaluate("document.elementFromPoint(195, 400).closest('dialog')?.id") == "welcome-sheet", "the page behind is out of reach"
    assert_colophon(sheet)
    assert sheet.locator("#start-reading").inner_text() == "Start reading"
    wrap, cta = (pg.locator(s).bounding_box() for s in ("#welcome-sheet .c-wrap", "#welcome-sheet .welcome-cta"))
    assert cta["y"] + cta["height"] == 844, "Start reading pinned at the foot"
    above, below = wrap["y"] - 40, 844 - 190 - (wrap["y"] + wrap["height"])  # inside the sheet's 40px top and 190px bottom padding
    assert wrap["y"] + wrap["height"] < cta["y"] and abs(above - below) <= 1, "the colophon centered above the button"
    pg.reload()
    sheet.wait_for()
    pg.keyboard.press("Escape")
    sheet.wait_for(state="hidden")
    assert until(pg, "localStorage.getItem('welcome') === null")  # the dialog's close event clears it, a beat after it hides
    pg.reload()
    pg.wait_for_selector("#filters .filter-btn")
    pg.wait_for_timeout(500)
    assert not sheet.is_visible(), "Esc closed it for good"
    # Start reading, on another first visit, and the desktop's welcome goes with it
    pg2 = newcomer(browser, **phone)
    pg2.locator("#welcome-sheet").wait_for()
    pg2.tap("#start-reading")
    pg2.locator("#welcome-sheet").wait_for(state="hidden")
    assert until(pg2, "localStorage.getItem('welcome') === null")
    pg2.set_viewport_size({"width": 1440, "height": 900})
    assert pane(pg2) == "mark"
    pg2.reload()
    pg2.wait_for_selector("a.card")
    assert not pg2.locator("#welcome-sheet").is_visible()
    # A row opens its list, and closes the sheet too
    pg3 = newcomer(browser, **phone)
    pg3.locator("#welcome-sheet .c-small a", has_text="Essentials").tap()
    assert until(pg3, "filter === 'essentials' && !document.body.classList.contains('home') && !document.getElementById('welcome-sheet').open")
    assert until(pg3, "localStorage.getItem('welcome') === null")
    pg4 = newcomer(browser, **phone)
    pg4.locator("#welcome-sheet .c-small a", has_text="the Weekly Upshot").tap()
    assert until(pg4, "filter === 'weekly' && !document.getElementById('welcome-sheet').open")
    pg5 = newcomer(browser, patch=flag_some, **phone)  # the link needs the list, there only with a story
    pg5.locator("#welcome-sheet .c-small a", has_text="Exploited").tap()
    assert until(pg5, "filter === 'exploited' && !document.getElementById('welcome-sheet').open")
    assert pg.problems == [] and pg2.problems == [] and pg3.problems == [] and pg4.problems == [] and pg5.problems == []


def end_line(pg):
    """The line at a phone's list's end, as shown: its text, or None when it doesn't show."""
    return pg.evaluate("() => { const l = document.getElementById('end-line'); return l.checkVisibility() ? l.innerText.trim() : null }")


def test_a_phone_list_ends_with_what_it_holds(browser):
    """The lists Upshot names end, on a phone, with the sidebar's icon and their line, under the footer's message;
    All, Read later and the topics end as they did, and a desktop leaves it to the pane."""
    pg = open_site(browser, viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    assert pg.locator("#list-info-btn, #list-info").count() == 0, "no ⓘ"
    assert until(pg, "filter === 'all' && document.getElementById('end-line').dataset.f === ''") and end_line(pg) is None, "All has none"
    for f in ("essentials", "weekly"):
        to_topics(pg)
        pg.tap(f"#filters [data-f='{f}']")
        assert until(pg, f"filter === '{f}' && document.getElementById('end-line').dataset.f === '{f}' && !document.getAnimations().some(a => a instanceof CSSTransition)")
        assert end_line(pg) == EXPLAIN[f], f
        assert pg.evaluate("document.getElementById('end-line').parentElement.id") == "end", "in the footer"
        assert pg.evaluate("[...document.getElementById('end').children].filter(e => e.checkVisibility()).map(e => e.id).at(-1)") == "end-line", "under its message"
        icon = pg.locator("#end-line .c-ico svg")
        assert icon.evaluate(f"s => s.outerHTML === document.querySelector(\"#filters [data-f='{f}'] svg\").outerHTML"), "the sidebar's icon"
        style = icon.evaluate("s => { const c = getComputedStyle(s), b = s.getBoundingClientRect(), a = getComputedStyle(document.documentElement).getPropertyValue('--accent');"
                              " const probe = document.createElement('i'); probe.style.color = a; document.body.append(probe); const accent = getComputedStyle(probe).color; probe.remove();"
                              " return [c.fill, c.stroke === accent, b.width, b.height, Math.round(b.left + b.width / 2 - innerWidth / 2)] }")
        assert style == ["none", True, 24, 24, 0], f"a plain accent stroke, 24px, centered: {style}"
        text = pg.locator("#end-line p").evaluate("p => { const c = getComputedStyle(p); return [c.fontFamily.split(',')[0], c.fontSize, c.textAlign, c.textWrap + ' ' + c.textWrapStyle] }")
        assert text[:3] == ['"Domaine Text"', "17px", "center"] and "balance" in text[3], text
    assert pg.locator("#end-msg").inner_text() == "", "the Weekly list says nothing more at its end"
    for f in ("later", "security"):
        to_topics(pg)
        pg.tap(f"#filters [data-f='{f}']")
        assert until(pg, f"filter === '{f}' && document.getElementById('end-line').dataset.f === ''")
        assert end_line(pg) is None, f
    # A search's results end without it
    to_topics(pg)
    pg.tap("#filters [data-f='essentials']")
    assert until(pg, "filter === 'essentials' && document.getElementById('end-line').dataset.f === 'essentials'")
    pg.tap("#search-btn")
    pg.locator("#search-q").fill("a")
    assert until(pg, "query === 'a'") and end_line(pg) is None
    assert pg.problems == []
    desk = open_site(browser, viewport={"width": 1440, "height": 900})
    for f in ("essentials", "weekly"):
        desk.click(f"#filters [data-f='{f}']")
        assert until(desk, f"filter === '{f}' && document.querySelector('#pane-intro .c-name')?.textContent === label('{f}')")
        assert end_line(desk) is None, f"the pane says it: {f}"
    assert desk.evaluate("document.getElementById('end').hidden"), "the Weekly list's footer stays hidden, as before"
    assert desk.problems == []


def test_the_end_line_follows_the_window_across_640px(browser):
    """Weekly's footer otherwise says nothing, so the end line alone shows it: crossing 640px shows or hides both at once."""
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    pg.click("#filters [data-f='weekly']")
    assert until(pg, "filter === 'weekly' && document.getElementById('end-line').dataset.f === 'weekly'")
    assert end_line(pg) is None and pg.evaluate("document.getElementById('end').hidden")
    pg.set_viewport_size({"width": 390, "height": 844})
    assert until(pg, "!document.getElementById('end').hidden && document.getElementById('end-line').checkVisibility()")
    assert end_line(pg) == EXPLAIN["weekly"]
    pg.set_viewport_size({"width": 1440, "height": 900})
    assert until(pg, "document.getElementById('end').hidden && !document.getElementById('end-line').checkVisibility()")
    assert pg.problems == []


def test_a_phone_list_header_centers_its_name_and_leaves_the_menu_to_the_topics(browser):
    """The topics' header has the wordmark, search and the menu; a list's, the chevron, its name centered on the screen
    and whole, and search at the right edge, with the menu faded out and out of reach."""
    settled = "!document.getAnimations().some(a => a instanceof CSSTransition)"
    for w in (360, 390):
        pg = open_site(browser, patch=flag_some, viewport={"width": w, "height": 844}, has_touch=True, is_mobile=True,
                       init="localStorage.setItem('stack', JSON.stringify(['Microsoft']))")
        assert until(pg, settled)
        menu = "(() => { const m = document.getElementById('menu-btn'); m.focus(); return [getComputedStyle(m).opacity, m.inert, document.activeElement === m] })()"
        assert pg.evaluate(menu) == ["0", True, False], "a list's menu: hidden, inert, not focusable"
        assert pg.locator("#search-btn").bounding_box()["x"] + 44 == w - 14, "search at the right edge"
        to_topics(pg)
        assert pg.evaluate(menu) == ["1", False, True], "the topics' menu"
        assert pg.locator("#menu-btn").bounding_box()["x"] + 44 == w - 14, "the menu at the right edge"
        assert pg.locator("#search-btn").bounding_box()["x"] + 44 == w - 14 - 50, "search beside it"
        pg.evaluate("document.activeElement.blur()")
        names = pg.evaluate("[...document.querySelectorAll('#filters .filter-btn[data-f]')].map(b => b.dataset.f)")
        assert {"all", "weekly", "essentials", "later", "exploited", "stack", "security"} <= set(names), names
        for f in names:
            to_topics(pg)
            pg.tap(f"#filters [data-f='{f}']")
            assert until(pg, f"filter === '{f}' && !document.body.classList.contains('home') && {settled}")
            got = pg.evaluate("""() => { const l = document.getElementById('list-label'), r = document.createRange(); r.selectNodeContents(l);
                const t = r.getBoundingClientRect(), b = document.getElementById('list-back').getBoundingClientRect(), s = document.getElementById('search-btn').getBoundingClientRect();
                return [l.textContent, (t.left + t.right) / 2 - innerWidth / 2, l.scrollWidth <= l.clientWidth, t.left >= b.right && t.right <= s.left] }""")
            assert got[0] == pg.evaluate(f"label('{f}')") and abs(got[1]) <= 1 and got[2] and got[3], f"{w}px: {got}"
        assert pg.problems == []


def test_a_swipe_left_on_the_topics_brings_back_what_was_closed_there(browser):
    """About opened from the topics' menu, swiped away, comes back with a swipe left there; a story closed in a list
    still leaves the topics' swipe left to that list."""
    pg = open_site(browser, viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    cdp = pg.context.new_cdp_session(pg)
    def swipe(x0, x1):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x0, "y": 500}]})
        for k in range(1, 11):
            cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x0 + (x1 - x0) * k / 10, "y": 502}]})
            pg.wait_for_timeout(16)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        pg.wait_for_timeout(700)
    state = lambda: pg.evaluate("[document.body.classList.contains('home'), document.body.classList.contains('reading'), location.pathname]")
    if not state()[0]:
        swipe(10, 330)  # open_site lands on All: over to the topics
    assert state()[0], "on the topics"
    pg.evaluate("openAbout()")
    pg.locator("#reader-body .about-page").wait_for()
    pg.wait_for_timeout(500)  # done sliding on
    swipe(10, 330)
    assert state() == [True, False, "/"], f"swiped back to the topics: {state()}"
    swipe(360, 40)
    assert state() == [True, True, "/about"], "a swipe left on the topics brings About back"
    pg.locator("#reader-body .about-page").wait_for()
    pg.wait_for_timeout(500)
    # A story closed in a list: the topics' swipe left goes back into that list, not the story.
    swipe(10, 330)
    pg.locator("#filters .filter-btn", has_text="All").first.click()
    pg.locator("a.card").first.click()
    pg.wait_for_function("document.body.classList.contains('reading')")
    pg.wait_for_timeout(500)
    swipe(10, 330)
    assert state()[:2] == [False, False], f"the story closed, back in the list: {state()}"
    swipe(10, 330)
    assert state()[0], "on to the topics"
    swipe(360, 40)
    assert state()[:2] == [False, False], "back into the list, not the story"
    assert pg.problems == []


def test_about_holds_still_as_a_swipe_takes_it_away(browser):
    """On a phone, About is centered in the pane; the step buttons coming back as it closes would shrink the pane and jump
    the page while it slides off. Its look stays until it's gone."""
    pg = open_site(browser, viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    pg.evaluate("openAbout()")
    pg.locator("#reader-body .about-page .c-wrap").wait_for()
    pg.wait_for_timeout(500)
    pg.evaluate("""() => { window.tops = []; const t0 = performance.now();
      const f = () => { const w = document.querySelector('.about-page .c-wrap'), r = w?.getBoundingClientRect();
        if (r && r.left < innerWidth) tops.push(Math.round(r.top));  // while any of it is on screen
        if (performance.now() - t0 < 1500) requestAnimationFrame(f); }; requestAnimationFrame(f); }""")
    cdp = pg.context.new_cdp_session(pg)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": 10, "y": 500}]})
    for x in range(30, 330, 30):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x, "y": 502}]})
        pg.wait_for_timeout(16)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    pg.wait_for_timeout(1600)
    tops = pg.evaluate("tops")
    assert len(tops) > 10 and len(set(tops)) == 1, f"the page moved on screen as it slid away: {sorted(set(tops))}"
    assert not pg.evaluate("document.body.classList.contains('reading') || document.body.classList.contains('about-open')"), "closed, look and all"
    assert pg.problems == []


def test_about_opens_in_the_reader_from_its_address(browser):
    pg = open_site(browser, viewport={"width": 1440, "height": 900})
    pg.evaluate("openAbout()")
    page = pg.locator("#reader-body .about-page")
    page.wait_for()
    assert urllib.parse.urlsplit(pg.url).path == "/about" and re.fullmatch(r"(\(\d+\) )?About · Upshot", pg.title())
    assert page.locator(".c-mark svg[aria-label='Upshot'] path.fg").count() == 1, "the header's wordmark"
    assert page.locator(".c-wrap p").all_inner_texts() == [
        "The week’s tech news, minus the noise.",
        "Every hour, stories from trusted sources are read, and only those that count are kept. Each is summed up with why it matters and what to do.",
        "The Weekly Upshot recaps the whole week in a few minutes.",
        "Updated hourly. A new edition every Monday."]
    assert page.locator("hr.c-rule").count() == 1
    assert page.locator("a, button").all_inner_texts() == ["trusted sources"], "only the sources to follow"
    assert page.locator(".welcome-mark").count() == 0
    for b in ("#reader-later", "#reader-unread", "#reader-send", "#reader-listen", "#reader-format"):
        assert pg.locator(b).is_hidden(), b
    assert pg.inner_text("#reader-source") == "" and pg.locator("#reader-icon").is_hidden() and pg.locator("#reader-mono").is_hidden()
    assert not pg.evaluate("readSet.has('/about')"), "never marked read"
    pg.keyboard.press("s")
    pg.keyboard.press("m")
    assert not pg.evaluate("isSaved('/about') || readSet.has('/about') || kept.has('/about')"), "nor saved or marked by its keys"
    pg.go_back()
    assert until(pg, "!document.body.classList.contains('reading')") and urllib.parse.urlsplit(pg.url).path == "/"
    pg.go_forward()
    page.wait_for()
    # From its address, as a shared link opens it
    pg.goto(URL + "/about")
    page.wait_for()
    with urllib.request.urlopen(URL + "/about") as res:  # the Worker names the page
        doc = res.read().decode()
    assert "<title>About · Upshot</title>" in doc
    assert '<meta name="description" content="Every hour, stories from trusted sources are read, and only those that count are kept.">' in doc
    # A phone: no story arrows
    ph = open_site(browser, url=URL + "/about", viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    ph.locator("#reader-body .about-page").wait_for()
    assert ph.locator(".reader-nav").is_hidden(), "no story arrows on About"
    assert pg.problems == [] and ph.problems == []


def test_an_existing_reader_never_sees_a_welcome(browser):
    for context in ({"viewport": {"width": 1440, "height": 900}}, {"viewport": {"width": 390, "height": 844}, "has_touch": True, "is_mobile": True}):
        pg = open_site(browser, **context)
        pg.wait_for_timeout(500)
        assert pg.evaluate("localStorage.getItem('welcome')") is None and not pg.locator("#welcome-sheet").is_visible()
        assert pg.inner_text("#pane-intro") == ""
        assert pg.problems == []


@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_wcag_newcomers(browser, scheme):
    from axe_playwright_python.sync_playwright import Axe
    def violations(pg):
        return [(v["id"], v["nodes"][0]["html"][:80]) for v in Axe().run(pg, options=AXE_TAGS).response["violations"]]
    desk = newcomer(browser, viewport={"width": 1440, "height": 900}, color_scheme=scheme)
    desk.locator("#pane-intro .c-mark svg").wait_for()
    assert violations(desk) == []
    desk.evaluate("localStorage.removeItem('welcome'); syncIntro()")
    desk.click("#filters [data-f='essentials']")
    desk.locator("#pane-intro .c-name").wait_for()
    assert violations(desk) == []
    desk.evaluate("openAbout()")
    desk.locator(".about-page").wait_for()
    assert violations(desk) == []
    ph = newcomer(browser, viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, color_scheme=scheme)
    ph.locator("#welcome-sheet").wait_for()
    assert violations(ph) == []
    ph.tap("#start-reading")
    show_essentials(ph)
    ph.wait_for_function("() => !document.getAnimations().length")
    assert end_line(ph) == EXPLAIN["essentials"]
    assert violations(ph) == []
    assert desk.problems == [] and ph.problems == []


SW = open(os.path.join(os.path.dirname(__file__), "..", "site", "sw.js")).read()
ARTICLE_CACHE = "upshot-articles-" + re.search(r"^const VERSION = (\d+);", SW, re.M)[1]  # sw.js's ARTICLES
assert "ARTICLES = `upshot-articles-${VERSION}`" in SW
KEPT_ARTICLES = f"async () => (await (await caches.open('{ARTICLE_CACHE}')).keys()).map(k => new URL(k.url).searchParams.get('url'))"
# Whether every font and versioned script the page loaded is kept. On a first visit they load before the worker takes over,
# and it keeps them afterward, one at a time (sw.js, `warm`): gone offline before that's done, the reload can't load them.
KEPT_SHELL = """async () => {
  const want = performance.getEntriesByType('resource').map(e => e.name)
    .filter(u => u.startsWith(location.origin) && (u.includes('/fonts/licensed/') || /[?&]v=/.test(u)));
  for (const u of want) if (!(await caches.match(u))) return false;
  return true;
}"""


def test_a_cached_answer_while_online_doesnt_leave_the_page_offline(browser):
    """A fetch on waking can get data.json from the offline cache before the network is up, with the browser still saying
    it's online. The next answer from the network ends offline mode at once, though the build is the same."""
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    body = pg.evaluate("fetch('/data.json').then(r => r.text())")
    pg.route("**/data.json", lambda r: r.fulfill(body=body, headers={"Content-Type": "application/json", "X-From-Cache": "1"}))
    pg.evaluate("load().then(() => showUpdated())")  # the footer's minute tick
    assert pg.evaluate("isOffline()") and pg.inner_text(".side-foot #updated").startswith("Offline")
    pg.unroute("**/data.json")
    pg.evaluate("load()")
    assert pg.evaluate("isOffline()") is False
    assert not pg.inner_text(".side-foot #updated").startswith("Offline"), "online again, though nothing new came"
    assert pg.problems == []


def test_offline_reading(browser):
    """The installed app offline (site/sw.js): after a visit that opened story A and saved story B, a reload with no network
    lists the stories and says it's offline; A and B open with their text, an unopened story C with its summary and upshot;
    back online, the status line says "Updated" again. Offline, an article's pictures aren't asked for at all."""
    # The articles lead with a figure whose picture the frame fetches from the network, as a publisher's would. A real
    # address rather than a routed made-up host: the frame's own process can request it before a route catches it, and
    # the lookup fails (tasks/lessons.md, 2026-12-08).
    image = f"{URL}/og.png"
    pg = open_site(browser, service_workers="allow", viewport={"width": 1280, "height": 800},
                   lead=f'<figure><img src="{image}" alt=""><figcaption>The lead image</figcaption></figure>')
    ctx = pg.context
    assert until(pg, "!!navigator.serviceWorker.controller"), "the worker takes the page over"
    cards = pg.locator("a.card")
    urls = {k: cards.nth(n).get_attribute("href") for k, n in (("a", 0), ("b", 1), ("c", 20))}  # C well below the six prefetched
    titles = {k: pg.locator(f"a.card[href='{u}'] .card-title").text_content() for k, u in urls.items()}
    for k in ("a", "b"):
        pg.locator(f"a.card[href='{urls[k]}']").click()
        pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.frame_locator("#reader-body iframe:not(.loading)").locator(f"figure img[src='{image}']").wait_for()  # online, as ever; after the loading card
    pg.click("#reader-later")
    assert pg.get_attribute("#reader-later", "aria-pressed") == "true"
    assert until(pg, f"({KEPT_ARTICLES})().then(k => k.includes({json.dumps(urls['a'])}) && k.includes({json.dumps(urls['b'])}))"), "A and B are kept"
    assert urls["c"] not in pg.evaluate(KEPT_ARTICLES), "C isn't"
    assert until(pg, KEPT_SHELL, timeout=15000), "the fonts and scripts the visit loaded are kept"

    ctx.set_offline(True)
    # Routes answer even offline, so the stubs, and anything else the worker would fetch, fail as the network would.
    asked = []
    def offline(route):
        asked.append(route.request.url)
        route.abort("internetdisconnected")
    ctx.route("**/*", offline)
    pg.goto(URL)
    pg.wait_for_selector("a.card")
    assert re.fullmatch(r"Offline · updated (just now|\d+[mhd] ago)", pg.inner_text(".side-foot #updated"))
    assert pg.locator("#stale").is_hidden()

    def opened(k):
        pg.locator(f"a.card[href='{urls[k]}']").click()
        frame = pg.frame_locator("#reader-body iframe:not(.loading)")
        frame.locator("h1").filter(has_text=titles[k]).wait_for()
        return frame
    for k in ("a", "b"):
        frame = opened(k)
        frame.locator("text=Paragraph 29 of the stub article").wait_for()
        assert frame.locator("img, figure").count() == 0, "the picture and its figure are left out"
    assert image not in asked
    frame = opened("c")
    frame.locator("text=The reader view isn’t available right now.").wait_for()
    assert frame.locator("text=Paragraph 0 of the stub article").count() == 0
    # A CVE page the worker doesn't have: the page as for any unknown CVE, and no failed load in the console.
    pg.evaluate("openCve('CVE-2099-0001')")
    pg.locator("#reader-body .cve-page h1").filter(has_text="CVE-2099-0001").wait_for()

    ctx.unroute("**/*")
    ctx.set_offline(False)
    assert until(pg, "/^Updated /.test(document.getElementById('updated').innerText)"), "back online"
    assert pg.problems == []


# ---- Settings ----------------------------------------------------------------------------------------------------------

def go_setting(pg, section):
    """Settings at a section: as it is if that's showing, else picked from the list (a phone's, after back)."""
    showing = "s => settingsAt === s && document.getElementById('settings-main').childElementCount > 0 && (!matchMedia('(max-width: 640px)').matches || document.getElementById('settings').dataset.view === 'pane')"
    if pg.evaluate(showing, section):
        return
    if pg.evaluate("matchMedia('(max-width: 640px)').matches && document.getElementById('settings').dataset.view === 'pane'"):
        pg.click("#settings-back")
    pg.click(f"#settings-nav [data-st-go='{section}']")


def open_settings(pg, section=None):
    """Settings, from the menu (a phone's is on the topics page), at a section if given."""
    open_menu(pg)
    if section:
        go_setting(pg, section)
        pg.wait_for_selector("#settings-main > *", state="attached")


def test_settings_opens_from_the_menu_and_shows_one_section_at_a_time(browser):
    """The header's button opens Settings. On a computer the sections run down the left beside the first one's rows; on a
    phone the sections come first, a section takes the screen, and back or Esc returns to them."""
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    open_menu(pg)
    assert pg.locator("#settings-nav .f-name").all_inner_texts() == ["Appearance", "Topics", "Filters", "Reading", "Sync", "RSS feeds", "Sources", "About"]
    assert pg.locator("#settings-nav [data-st-go='appearance']").get_attribute("aria-current") == "true"
    assert pg.locator("#settings-main .st-title").inner_text() == "Appearance"
    pg.click("#settings-nav [data-st-go='about']")
    assert pg.locator("#settings-main .about-page").inner_text().startswith("The week’s tech news, minus the noise.")
    assert pg.locator("#settings-main .about-page a[href='https://github.com/davelevine/upshot']").count() == 1, "and the source"
    pg.keyboard.press("Escape")
    assert until(pg, "!document.getElementById('settings').open")

    ph = open_site(browser, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    open_settings(ph)
    assert ph.locator("#settings-nav").is_visible() and ph.locator("#settings-main").is_hidden()
    ph.click("#settings-nav [data-st-go='reading']")
    assert ph.locator("#settings-section").inner_text() == "Reading" and until(ph, "getComputedStyle(document.getElementById('settings-nav')).visibility === 'hidden'"), "slid away"
    assert ph.locator("#settings-main [data-read]").count() == 4
    ph.keyboard.press("Escape")  # back to the sections first
    assert until(ph, "document.getElementById('settings').dataset.view === 'list'") and ph.evaluate("document.getElementById('settings').open")
    assert ph.evaluate("document.getElementById('settings-section').getAttribute('aria-hidden')") == "true"
    ph.click("#settings-nav [data-st-go='topics']")
    ph.click("#settings-back")
    assert until(ph, "document.getElementById('settings').dataset.view === 'list'")
    ph.keyboard.press("Escape")
    assert until(ph, "!document.getElementById('settings').open")
    assert pg.problems == [] and ph.problems == []


def test_settings_lists_every_source_and_about_and_the_welcome_open_it(browser):
    """Settings › Sources names every feed and links to its site, two named as a reader would say them. About's "trusted
    sources" opens it, in Settings and in the reader, and so does the welcome's "curated list of feeds", over the phone's sheet."""
    feeds = [{"name": n, "url": f"https://{i}.example/"} for i, n in enumerate(("Anthropic (community feed)", "Hacker News 300+", "Krebs on Security"))]
    add = lambda d: d.update(sources=feeds)
    pg = open_site(browser, patch=add, viewport={"width": 1300, "height": 900})
    open_settings(pg, "sources")
    rows = pg.locator("#settings-main .src-row")
    assert rows.evaluate_all("as => as.map(a => [a.querySelector('.src-name').firstChild.data, a.querySelector('small')?.textContent, a.href, a.target])") == [
        ["Anthropic", None, "https://0.example/", "_blank"], ["Hacker News", "300+ points", "https://1.example/", "_blank"],
        ["Krebs on Security", None, "https://2.example/", "_blank"]]
    gap = rows.nth(1).evaluate("""a => { const r = document.createRange(); r.selectNode(a.querySelector('.src-name').firstChild);
        return a.querySelector('small').getBoundingClientRect().left - r.getBoundingClientRect().right }""")
    assert 0 < gap <= 12, "the points sit beside the name"
    go_setting(pg, "about")
    pg.click("#settings-main [data-sources]")
    assert until(pg, "settingsAt === 'sources' && document.querySelectorAll('#settings-main .src-row').length === 3")
    pg.keyboard.press("Escape")
    pg.evaluate("openAbout()")
    pg.click("#reader [data-sources]")
    assert until(pg, "document.getElementById('settings').open && settingsAt === 'sources'")
    assert pg.problems == []

    ph = newcomer(browser, viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    ph.locator("#welcome-sheet").wait_for()
    ph.tap("#welcome-sheet [data-sources]")
    assert until(ph, "document.getElementById('settings').open && settingsAt === 'sources'")
    assert ph.locator("#settings-section").inner_text() == "Sources"
    assert ph.evaluate("document.elementFromPoint(195, 400).closest('dialog')?.id") == "settings", "over the welcome"
    assert ph.problems == []


def test_settings_closes_from_its_x_on_a_computer_and_a_phone(browser):
    """The ✕ in Settings' header closes it, wherever it was left: a computer's section, a phone's list or section."""
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    open_settings(pg, "filters")
    pg.click("#settings .st-close")
    assert until(pg, "!document.getElementById('settings').open"), "a computer"
    pg.click("#menu-btn")  # and open again, it stays open: a close mustn't leave anything behind to close it later
    pg.wait_for_timeout(700)
    assert pg.evaluate("document.getElementById('settings').open"), "reopened, and still open"
    close_settings(pg)
    ph = open_site(browser, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    open_settings(ph)
    ph.tap("#settings .st-close")
    assert until(ph, "!document.getElementById('settings').open"), "a phone's list"
    open_settings(ph, "reading")
    ph.tap("#settings .st-close")
    assert until(ph, "!document.getElementById('settings').open"), "a phone's section"
    assert pg.problems == [] and ph.problems == []


def test_settings_follows_a_swipe_on_a_phone(browser):
    """As the app's pages do: on the list, a swipe left goes forward into the section last open and a swipe right closes
    Settings; in a section, a swipe right goes back to the list. A short drag springs back. Closed over the topics, a swipe
    left there brings Settings back, until a list is entered."""
    pg = open_site(browser, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    cdp = pg.context.new_cdp_session(pg)
    def swipe(x0, x1, y=500):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x0, "y": y}]})
        for k in range(1, 11):
            cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x0 + (x1 - x0) * k / 10, "y": y + 1}]})
            pg.wait_for_timeout(16)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        pg.wait_for_timeout(600)
    view = lambda: pg.evaluate("document.getElementById('settings').dataset.view")
    open_settings(pg, "reading")
    pg.click("#settings-back")
    assert until(pg, "document.getElementById('settings').dataset.view === 'list'")
    swipe(360, 60)  # left, on the list: forward into Reading
    assert view() == "pane" and pg.inner_text("#settings-section") == "Reading"
    swipe(40, 100)  # a short drag right: springs back
    assert view() == "pane" and pg.evaluate("getComputedStyle(document.getElementById('settings-main')).transform") in ("none", "matrix(1, 0, 0, 1, 0, 0)")
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": 20, "y": 500}]})  # part-way: both titles part-way
    for k in range(1, 7):  # 120px, short of a third, at 0.25 px/ms, under a flick
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": 20 + 20 * k, "y": 501}]})
        pg.wait_for_timeout(80)
    fade = pg.evaluate("[...document.querySelectorAll('#settings-title > span')].map(s => +getComputedStyle(s).opacity)")
    assert fade[0] < 0.6 and fade[1] < 0.6 and 0 < max(fade) < 1 and min(fade) == 0, f"one title leaves as the other comes, with the finger: {fade}"
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})  # released short: back into Reading
    pg.wait_for_timeout(600)
    assert view() == "pane" and pg.evaluate("getComputedStyle(document.querySelector('.st-t-pane')).opacity") == "1"
    swipe(20, 330)  # right, in a section: back to the list
    assert view() == "list" and pg.evaluate("getComputedStyle(document.querySelector('.st-t-list')).opacity") == "1"
    swipe(20, 330)  # right, on the list: Settings closes
    assert until(pg, "!document.getElementById('settings').open")
    assert pg.evaluate("document.getElementById('settings').style.transform") == "", "nothing left offset for next time"
    # Back on the topics, a swipe left brings Settings back, as it does a story closed there, following the finger.
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": 360, "y": 500}]})
    for k in range(1, 6):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": 360 - 20 * k, "y": 501}]})
        pg.wait_for_timeout(80)
    left = pg.evaluate("document.getElementById('settings').getBoundingClientRect().left")
    assert 250 < left < 320, f"in part-way, under the finger: {left}"
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})  # short and slow: out again, still closed
    assert until(pg, "!document.getElementById('settings').open")
    swipe(360, 60)  # all the way: Settings, as it was left
    assert pg.evaluate("document.getElementById('settings').open") and view() == "list"
    assert pg.evaluate("document.getElementById('settings').getBoundingClientRect().left") == 0
    pg.click("#settings .st-close")  # closed with ✕, it comes back by a swipe too
    assert until(pg, "!document.getElementById('settings').open")
    enter_list(pg)  # then into a list and back: the list is what a swipe left brings now
    to_topics(pg)
    swipe(360, 60)
    assert until(pg, "!document.body.classList.contains('home')") and not pg.evaluate("document.getElementById('settings').open")
    assert pg.problems == []


def test_a_topic_turned_off_leaves_the_sidebar_all_essentials_and_the_counts(browser):
    """Any topic: off, it leaves the sidebar, All and its count, and Essentials, where a line says what was left out and
    shows it; its own list and search still have its stories, search labeling them; on again, all of it comes back."""
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    topic = pg.evaluate("cat(items.find(i => picks.has(i.url)).category)")  # one with an essential, so Essentials loses one
    name = pg.evaluate("t => CATS[t]", topic)
    n = pg.evaluate("t => items.filter(i => cat(i.category) === t).length", topic)
    unread_all = lambda: pg.evaluate("items.filter(i => inList(i, 'all') && isUnread(i)).length")
    before = unread_all()
    open_settings(pg, "topics")
    switch = pg.locator(f"#settings-main [data-off='{topic}']")
    assert switch.get_attribute("aria-checked") == "true"
    switch.click()
    assert switch.get_attribute("aria-checked") == "false" and pg.evaluate("localStorage.getItem('off')") != "-"
    pg.keyboard.press("Escape")
    assert pg.locator(f"#filters [data-f='{topic}']").count() == 0, "gone from the sidebar"
    assert unread_all() == before - pg.evaluate("t => items.filter(i => cat(i.category) === t && isUnread(i)).length", topic)
    assert pg.locator("#filters [data-f='all'] .f-count").inner_text().startswith(str(unread_all()))
    assert pg.evaluate("t => shown.some(i => cat(i.category) === t)", topic) is False, "and from All"
    pg.click("#filters [data-f='essentials']")
    assert until(pg, "!document.getElementById('veil-note').hidden")
    assert re.fullmatch(r"\d+ essentials? (is|are) hidden by your settings\. Show (it|them)", pg.inner_text("#veil-note")), pg.inner_text("#veil-note")
    pg.click("#veil-note .show-veiled")
    assert until(pg, "t => shown.some(i => cat(i.category) === t)", topic) and pg.locator("#veil-note").is_hidden(), "shown here, on request"
    pg.evaluate("t => goList(t)", topic)  # its own list still has its stories
    assert until(pg, "t => shown.length > 0 && shown.every(i => cat(i.category) === t)", topic)
    pg.evaluate("goList('all')")
    title = pg.evaluate("t => items.find(i => cat(i.category) === t).title", topic)
    pg.evaluate("q => { query = q; renderItems(); }", title.split()[0])
    hit = pg.locator("#items a.card").filter(has_text=title).first
    assert hit.locator(".card-veil").inner_text() == f"Hidden · {name}", "search finds it, labeled"
    pg.evaluate("query = ''; renderItems()")
    pg.keyboard.press("/")  # the desktop's panel too, which names the topic already
    pg.locator("#palette-q").fill(title)
    assert pg.locator("#palette-list li").filter(has_text=title).first.locator(".p-meta").inner_text().endswith(" · Hidden")
    pg.keyboard.press("Escape")
    open_settings(pg, "topics")
    pg.click(f"#settings-main [data-off='{topic}']")
    pg.keyboard.press("Escape")
    assert pg.locator(f"#filters [data-f='{topic}']").count() == 1 and unread_all() == before
    assert n > 0 and pg.problems == []


def test_securitys_lists_turn_off_on_their_own(browser):
    """Exploited, Tracked and Exposure each have a switch; with Security off they stay, standing alone in the topics."""
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    sidebar = lambda: pg.evaluate("[...document.querySelectorAll('#filters .filter-btn')].map(b => b.dataset.f)")
    open_settings(pg, "topics")
    pg.click("#settings-main [data-off='tracked']")
    pg.click("#settings-main [data-off='stack']")
    assert "tracked" not in sidebar() and "stack" not in sidebar() and "security" in sidebar()
    pg.click("#settings-main [data-off='security']")
    pg.click("#settings-main [data-off='stack']")  # Exposure on again, with Security off
    pg.keyboard.press("Escape")
    s = sidebar()
    assert "security" not in s and "stack" in s and "tracked" not in s, s
    assert pg.locator("#filters .f-parent").count() == 0, "no Security heading over them"
    assert pg.evaluate("[...off].sort()") == ["security", "tracked"]
    assert pg.evaluate("localStorage.getItem('off')") == "st"
    assert pg.problems == []


def test_settings_lists_words_and_every_feeds_publisher_before_typing(browser):
    """The words' field (Headlines that mention) lists the words in the most headlines before anything's typed, common words left out; the publishers' (Stories from)
    lists every feed's publisher, one with no story now marked so. Typefaces come grouped, serif and sans serif."""
    pg = open_site(browser, patch=lambda d: d.update(publishers=sorted({i["publisher"] for i in d["items"]} | {"Quiet Feed"})), viewport={"width": 1300, "height": 900})
    open_settings(pg, "appearance")
    groups = pg.locator("#settings-main .st-faces").evaluate_all("gs => gs.map(g => [g.querySelector('.st-kind').textContent, [...g.querySelectorAll('[data-font]')].map(b => b.dataset.font)])")
    assert groups == [["Serif", ["serif", "literata", "domaine"]], ["Sans serif", ["system", "atkinson", "sohne"]]], groups
    pg.click("#settings-nav [data-st-go='filters']")
    pg.click("#settings-main [data-mute='word'] input")
    words = pg.locator("#pick-word li[role=option]")
    assert pg.locator("#pick-word li.head").first.text_content() == "Suggestions: in the most headlines now" and words.count() == 12
    foot = pg.locator("#pick-word li.foot")  # a few suggestions mustn't read as the only choices: anything can be typed
    assert foot.text_content() == "Or type any word or phrase to filter it out."
    assert pg.evaluate("""() => { const ul = document.getElementById('pick-word').getBoundingClientRect(), f = document.querySelector('#pick-word li.foot').getBoundingClientRect();
      return f.top >= ul.top && f.bottom <= ul.bottom + 1 }"""), "in view at the list's foot, unscrolled"
    vals = words.evaluate_all("lis => lis.map(li => li.dataset.v.toLowerCase())")
    assert not {"the", "and", "for", "with"} & set(vals), vals
    pg.click("#settings-main [data-mute='pub'] input")
    pubs = pg.locator("#pick-pub li[role=option]")
    assert pubs.count() == pg.evaluate("new Set([...feedPublishers, ...items.map(i => i.publisher)]).size"), "every publisher"
    assert pg.locator("#pick-pub li[data-v='Quiet Feed'] .meta").inner_text() == "None now"
    pg.keyboard.press("ArrowDown"); pg.keyboard.press("Enter")  # the second, by keyboard
    assert len(pg.evaluate("mutedPubs")) == 1 and pg.locator("#pick-pub").is_hidden(), "closed after a pick"
    assert pg.problems == []


def test_muted_words_and_publishers_come_from_pick_lists(browser):
    """Typing in the words' field offers the headlines' words that start so, with how many stories have each, and the words as
    typed; the publishers' field offers only publishers on the site. A muted story leaves the lists, search labels it Muted,
    and its chip's × brings it back."""
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    # The newest story with a word of its own, as the pick list splits them: not every headline has one this long.
    story, word = next((i, w) for i in pg.evaluate("items") for w in i["title"].split() if w.isalpha() and len(w) >= 5)
    open_settings(pg, "filters")
    field = pg.locator("#settings-main [data-mute='word'] input")
    field.click()
    field.type(word[:4])
    opts = pg.locator("#pick-word li")
    assert opts.count() >= 1 and all(v.lower().startswith(word[:4].lower()) for v in opts.evaluate_all("lis => lis.map(li => li.dataset.v)"))
    assert re.search(r"\d+ stor(y|ies)$", opts.first.locator(".meta").inner_text()), "with how many stories have it"
    field.fill("zqxwv")  # in no headline: offered as typed
    assert pg.locator("#pick-word li").count() == 1 and pg.locator("#pick-word li .nm").inner_text() == "Mute “zqxwv”"
    field.fill(word)
    assert until(pg, "w => [...document.querySelectorAll('#pick-word li')].some(li => li.dataset.v.toLowerCase() === w.toLowerCase())", word)
    pg.locator("#pick-word li").filter(has_text=re.compile(f"^{word}", re.I)).first.click()
    assert pg.evaluate("mutedWords.map(w => w.toLowerCase())") == [word.lower()]
    assert pg.locator("#settings-main [data-chips='word'] .stack-chip").count() == 1
    pub = pg.locator("#settings-main [data-mute='pub'] input")
    pub.click()
    assert pg.locator("#pick-pub li").count() > 0, "the busiest publishers before anything's typed"
    pub.type("zzzz-not-a-publisher")
    assert pg.locator("#pick-pub").is_hidden(), "publishers only from the list"
    pub.fill(story["publisher"][:3])
    pg.locator("#pick-pub li").filter(has_text=story["publisher"]).first.click()
    assert pg.evaluate("mutedPubs") == [story["publisher"]]
    pg.keyboard.press("Escape")
    pg.keyboard.press("Escape")
    assert until(pg, "!document.getElementById('settings').open")
    assert pg.evaluate("u => shown.some(i => i.url === u)", story["url"]) is False, "muted: out of All"
    assert pg.evaluate("p => shown.some(i => i.publisher === p)", story["publisher"]) is False
    pg.evaluate("q => { query = q; renderItems(); }", story["title"].split()[0])
    assert pg.locator(f'#items a.card[href="{story["url"]}"] .card-veil').inner_text() == "Muted"
    pg.evaluate("query = ''; renderItems()")
    pg.keyboard.press("/")
    pg.locator("#palette-q").fill(story["title"])
    assert pg.locator("#palette-list li").filter(has_text=story["title"]).first.locator(".p-meta").inner_text().endswith(" · Muted")
    pg.keyboard.press("Escape")
    open_settings(pg, "filters")
    pg.click("#settings-main [data-chips='pub'] [data-unmute]")
    pg.click("#settings-main [data-chips='word'] [data-unmute]")
    assert pg.evaluate("[mutedWords, mutedPubs]") == [[], []]
    pg.keyboard.press("Escape")
    assert pg.evaluate("u => shown.some(i => i.url === u)", story["url"])
    assert pg.problems == []


def test_mutes_stop_at_what_sync_allows(browser):
    """Sync refuses more than 50 muted words or publishers, and the marks and saves sent with them; a 51st is refused here, saying why."""
    pg = open_site(browser, viewport={"width": 1300, "height": 900})
    pg.evaluate("setMutes(Array.from({ length: 50 }, (_, k) => `zqx${k}`), [])")
    open_settings(pg, "filters")
    field = pg.locator("#settings-main [data-mute='word'] input")
    field.click()
    field.fill("zqxmore")
    pg.locator("#pick-word li").first.click()
    assert pg.evaluate("mutedWords.length") == 50
    assert until(pg, "document.getElementById('status').textContent.startsWith('Mute up to 50 words')")
    pg.locator("#settings-main [data-chips='word'] [data-unmute]").first.click()
    assert pg.evaluate("mutedWords.length") == 49
    field.fill("zqxmore")
    pg.locator("#pick-word li").first.click()
    assert pg.evaluate("mutedWords.includes('zqxmore')"), "room again after an unmute"
    assert pg.problems == []


def test_reading_switches_turn_off_what_they_name(browser):
    """Pick up where you left off, Open links in the reader, Mark your last visit and Load stories ahead each turn off
    what they say: no resume, links left to the browser, no last-visit line, no article fetched ahead."""
    pg = open_site(browser, viewport={"width": 1300, "height": 900}, init="try { localStorage.setItem('leftAt', String(Date.now() - 864e5)); } catch {}")  # the sandboxed article frame runs it too
    fetched = []
    pg.on("request", lambda r: fetched.append(r.url) if "/api/read?" in r.url else None)
    open_settings(pg, "reading")
    for c in "rlvp":
        pg.click(f"#settings-main [data-read='{c}']")
        assert pg.locator(f"#settings-main [data-read='{c}']").get_attribute("aria-checked") == "false"
    assert sorted(pg.evaluate("localStorage.getItem('readingOff')")) == sorted("rlvp")
    pg.keyboard.press("Escape")
    pg.evaluate("lastVisit = Date.now() - 36e5; renderItems()")
    assert pg.locator("#items .visit-line").count() == 0, "no last-visit line"
    fetched.clear()  # from here: what loaded before the switch went off doesn't count
    pg.evaluate("articles.clear(); prefetchArticles()")
    pg.locator("a.card").nth(3).hover()  # and a hover, which loads one too
    pg.wait_for_timeout(1500)
    assert fetched == [], "nothing fetched ahead"
    url = pg.evaluate("shown[0].url")
    pg.evaluate("u => leaveOff('readAt', u, [5, 32])", url)
    pg.locator(f'a.card[href="{url}"]').click()
    pg.wait_for_selector("#reader-body iframe:not(.loading)")
    pg.wait_for_timeout(500)
    assert frame_scroll(pg) == 0, "opens at its top"
    assert pg.frames[-1].evaluate("'linksOut' in document.documentElement.dataset"), "links go to the browser"
    assert pg.problems == []


def test_settings_and_the_menus_change_the_same_values(browser):
    """A change in Settings shows in the menu, Display options and the Listen bar, and theirs in Settings."""
    pg = open_site(browser, viewport={"width": 1300, "height": 900}, color_scheme="light")
    open_settings(pg, "appearance")
    pg.click("#settings-main [data-pick='dark']")
    assert until(pg, "document.documentElement.dataset.theme === 'dark'")
    assert pg.locator("#format-pop [data-pick='dark']").get_attribute("aria-pressed") == "true"
    pg.click("#settings-main [data-font='literata']")
    assert pg.evaluate("font") == "literata" and pg.locator("#format-pop [data-font='literata']").get_attribute("aria-pressed") == "true"
    pg.click("#settings-main [data-size='3']")
    assert pg.evaluate("textSize") == 3 and pg.locator("#format-pop [data-size='3']").get_attribute("aria-pressed") == "true"
    pg.click("#settings-main [data-st='fluid']")
    assert pg.evaluate("fluid") == 1 and pg.get_attribute("#format-fluid", "aria-checked") == "true"
    pg.click("#settings-nav [data-st-go='reading']")
    pg.click("#settings-main [data-rate='1.5']")
    assert pg.evaluate("[listenRate, localStorage.getItem('listenRate')]") == [1.5, "1.5"]
    pg.evaluate("setHideRead(true)")  # the menu's switch, while Settings shows
    assert pg.locator("#settings-main [data-st='hideRead']").get_attribute("aria-checked") == "true"
    pg.evaluate("setFont('sohne')")
    pg.click("#settings-nav [data-st-go='appearance']")
    assert pg.locator("#settings-main [data-font='sohne']").get_attribute("aria-pressed") == "true"
    assert pg.problems == []


def test_an_editions_section_on_a_topic_turned_off_is_hidden_and_listen_skips_it(browser):
    """The Weekly Upshot leaves out the section of a topic that's off, saying so at its end; Listen's timings still line
    up (the section's blocks stay, hidden), and the audio moves past it, playing or stepping."""
    url = "https://upshot.me/week/2098-11-30"
    pg, _ = with_editions(browser, audio={url: timed(7)}, viewport={"width": 1440, "height": 900})
    pg.evaluate("setOff(new Set(['security']))")
    pg.click("#filters [data-f='weekly']")
    pg.locator("#items a.ed-row").first.click()
    f = edition_frame(pg)
    assert [t.upper() for t in f.locator(".ed-sec:visible").all_inner_texts()] == ["AI"]
    assert f.locator(".ed-veil").inner_text() == "Hidden by your settings: Security."
    btn = pg.locator("#reader-listen")
    btn.wait_for()
    btn.click()
    assert until(pg, "!player.paused && listen.blocks.length === 7")
    assert until(pg, "listen.marks"), "the blocks still match the timings"
    assert pg.evaluate("listen.blocks.map(b => !!b.hidden)") == [False, False, True, True, True, False, False]
    pg.evaluate("player.currentTime = 4.5")  # into the hidden section
    assert until(pg, "player.currentTime >= 10 && listen.at === 5"), pg.evaluate("[player.currentTime, listen.at]")
    pg.click("#listen-prev")  # back over it, to the upshot
    assert until(pg, "listen.at === 1"), pg.evaluate("listen.at")
    assert pg.problems == []


def test_settings_sync_between_devices(browser):
    """Topics and lists turned off, the reading switches, Listen's speed and the mutes reach the other device."""
    a, b = _pair(browser)
    a.evaluate("setOff(new Set(['regulation', 'tracked'])); setReadingOff('lv'); setListenRate(1.25); setMutes(['crypto'], ['Example Daily'])")
    a.evaluate("syncNow()")
    assert until(a, "!prefsPending.size && !mutePending")
    assert until(b, "[...off].sort().join() === 'regulation,tracked'", timeout=8000)
    assert until(b, "readingOff === 'lv' && listenRate === 1.25")
    assert until(b, "mutedWords.join() === 'crypto' && mutedPubs.join() === 'Example Daily'")
    assert b.locator("#filters [data-f='regulation']").count() == 0
    assert b.evaluate("[prefsPending.size, mutePending]") == [0, False], "taking them isn't a change of b's own"
    assert a.problems == [] and b.problems == []
