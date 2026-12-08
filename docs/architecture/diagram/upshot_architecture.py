#!/usr/bin/env python3
"""Generates upshot-architecture.drawio: how a story gets from a publisher's feed to the page, and how read state
follows a reader between devices.

Run: python3 upshot_architecture.py [output.drawio]
Defaults to upshot-architecture.drawio beside this file.

    sidebar | Outside     feeds      Claude     CVE sources article pages   Kokoro
    legend  | GitHub      [fetch  →  score  →  flag  →  pull, publish]  →  [audio]
    steps   | Cloudflare  Durable Object  upshot-sync  Site Worker  Workers KV  Audio bucket
    terms   | Browser     other devices  [stories    reader    read state    listen]
            | Mini-HLD: read state, from one device to the rest

Places are rows, five columns; each line runs straight up or down to whatever it talks to.
Sources: build.py, cves.py, editions.py, extract.mjs, audio.py, audio.mjs, worker.js, wrangler.jsonc, sync/worker.js, site/app.js,
.github/workflows/{build,audio,deploy-sync}.yml.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import drawio_lib as d  # noqa: E402
from drawio_lib import *  # noqa: E402,F403

d.configure(DY=0, TH=99999, TOPDY=0, EDGE_FONT=11, HDR_FONT=16, SUB_FONT=11, ICON=18, CARD_FONT=13)
GOUT = sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent / "upshot-architecture.drawio"

GRY, CFO = "#737373", "#f97316"
d.PL.update({
    "web": ("#4ade80", False, 1.8),     # the reader's traffic: whatever reaches a browser
    "then": ("#a3a3a3", False, 1.6),    # the order things run in, never traffic
})

CW, RH = 240, 84
C = [420, 720, 1020, 1320, 1620]
IW = CW - 40                                 # cards inside a workflow or the page box sit 20px in
cy = lambda id: G[id][1] + G[id][3] // 2
x = lambda i, dx: C[i] + dx
lab = lambda segs, along: round(2 * along / sum(segs) - 1, 3)


def vlab(y0, y1, ly):
    """Label position for a straight vertical line from y0 to y1, placed at height ly."""
    return lab([abs(y1 - y0)], abs(ly - y0))


def place(id, c0, c1, y0, y1, txt, color=GRY, dashed=True):
    x0 = C[c0] - 20
    rect(id, x0, y0, C[c1] + CW + 20 - x0, y1 - y0, color, dashed=dashed, op=0)
    header(id + "h", txt, x0 + 10, y0 - 10, color)


def box(id, c0, c1, y0, y1, txt):
    """A solid box inside a place: a workflow, or the page."""
    rect(id, C[c0], y0, C[c1] + CW - C[c0], y1 - y0, GRY, op=0)
    header(id + "h", txt, C[c0] + 10, y0 - 10, GRY)


text("title", '<b style="font-size:22px">Upshot · Fetch, Score, Publish, Read</b>', 40, 8, 1100, 40)

PT = 72; PY = PT + 44; PB = PY + RH + 24              # outside sources
GT = PB + 60; WT = GT + 44; WY = WT + 44; WB = WY + RH + 24; GB = WB + 24   # GitHub and its two workflows
FT = GB + 60; FY = FT + 44; FB = FY + RH + 24        # Cloudflare
BT = FB + 60; ST = BT + 44; SY = ST + 44; SB = SY + RH + 24; BB = SB + 24   # the browser, and the page inside it
G1, G2, G3 = (PB + GT) // 2, (GB + FT) // 2, (FB + BT) // 2   # middles of the gaps between places: labels go here

place("OUT", 0, 4, PT, PB, "Outside")
card("fds", "Publisher feeds", ["Each lists its new stories", "Listed in feeds.opml"], "lu:rss", C[0], PY, CW, RH)
card("cla", "Claude Haiku", ["Scores, writes briefs and weeklies", "Through the Claude Code CLI"], "si:claude", C[1], PY, CW, RH)
card("kev", "CVE sources", ["CISA KEV, NVD, CVE.org, EPSS", "Exploit code, Hacker News"], "lu:shield-alert", C[2], PY, CW, RH)
card("art", "Article pages", ["The publisher's own page", "Where the article text is"], "lu:newspaper", C[3], PY, CW, RH)
card("kok", "Kokoro model", ["A text-to-speech voice", "From its GitHub releases"], "lu:package", C[4], PY, CW, RH)

place("PG", 0, 4, GT, GB, "GitHub")
box("HOST", 0, 3, WT, WB, "build workflow")
card("b1", "Fetch the feeds", ["Every hour", "Only stories it hasn't seen"], "lu:rss", C[0] + 20, WY, IW, RH)
card("b2", "Score each story", ["Rated and summarized", "Kept if it clears the bar"], "lu:list-filter", C[1] + 20, WY, IW, RH)
card("b3", "Flag, look up CVEs", ["Flags exploited flaws", "Updates each CVE's page"], "lu:shield-alert", C[2] + 20, WY, IW, RH)
card("b4", "Pull, then publish", ["Pulls articles, writes the weekly", "Commits data, CVEs, editions"], "lu:git-commit-horizontal", C[3] + 20, WY, IW, RH)
box("CLN", 4, 4, WT, WB, "audio workflow")
card("aud", "Voice what's new", ["Stories and weekly editions", "With word timings"], "lu:audio-lines", C[4] + 20, WY, IW, RH)

place("CF", 0, 4, FT, FB, "Cloudflare", CFO)
card("dob", "Durable Object", ["One per reader", "Holds their read state"], "lu:box", C[0], FY, CW, RH)
card("syn", "upshot-sync", ["Signs devices in", "Passes each call to its object"], "lu:refresh-cw", C[1], FY, CW, RH)
card("wkr", "Site Worker", ["Serves upshot.me", "Its cron dispatches the build"], "si:cloudflareworkers", C[2], FY, CW, RH)
card("kv", "Workers KV", ["Each article's text", "For the reader and the audio"], "lu:database", C[3], FY, CW, RH)
card("r2", "Audio bucket", ["R2, at audio.upshot.me", "Each story's audio"], "lu:hard-drive", C[4], FY, CW, RH)

place("PB", 0, 4, BT, BB, "Browser")
card("dev", "Your other devices", ["Mark a story read on one", "And it's read on the rest"], "lu:smartphone", C[0], SY, CW, RH)
box("VIS", 1, 4, ST, SB, "the page")
card("s1", "Stories", ["Each day's, newest first", "With the upshot of each"], "lu:list", C[1] + 20, SY, IW, RH)
card("s2", "Reader", ["Articles, in a sandboxed frame", "CVE pages, weekly editions"], "lu:book-open", C[2] + 20, SY, IW, RH)
card("s3", "Read state", ["Read, saved and tracked", "Synced if you turn it on"], "lu:check-check", C[3] + 20, SY, IW, RH)
card("s4", "Listen", ["Plays a story's audio", "Straight from the bucket"], "lu:headphones", C[4] + 20, SY, IW, RH)

# ===== Mini-HLD: read state, from one device to the rest =====
MT = BB + 20; MY = MT + 44; MB = MY + RH + 24
place("MV", 0, 4, MT, MB, "Mini-HLD · read state, from one device to the rest")
run = [("m1", "Mark a story read", ["Saved in this browser first", "Then queued to send"], "lu:check"),
       ("m2", "Send the changes", ["A burst goes as one request", "With where it last caught up"], "lu:send"),
       ("m3", "Merge them", ["One call at a time", "So no change is lost"], "lu:git-merge"),
       ("m4", "Tell the other pages", ["Over each one's WebSocket", "Just: something changed"], "lu:radio"),
       ("m5", "Catch up", ["Each asks what's new", "Since it last caught up"], "lu:refresh-cw")]
for i, (id, t, sub, ic) in enumerate(run):
    card(id, t, sub, ic, C[i], MY, CW, RH, size=12)
for i in range(len(run) - 1):
    a, b = run[i][0], run[i + 1][0]
    link(f"q{i}", a, b, "then", "", exit=at(a, "r", cy(a)), entry=at(b, "l", cy(b)))

# ===== lines, in step order =====
TOP, BOT = WY, WY + RH                       # the workflow cards' top and bottom
UP = lambda: vlab(TOP, PY + RH, G1)          # labels in the gap under Outside
link("l1", "wkr", "HOST", "mgmt", "①", exit=at("wkr", "t", x(2, 60)), entry=at("HOST", "b", x(2, 60)), lx=vlab(FY, WB, G2))   # starts the workflow as a whole
link("l2", "b1", "fds", "api", "②", exit=at("b1", "t", x(0, 200)), entry=at("fds", "b", x(0, 200)), both=True, lx=UP())
link("l3", "b2", "cla", "api", "③", exit=at("b2", "t", x(1, 120)), entry=at("cla", "b", x(1, 120)), both=True, lx=UP())
link("l4", "b3", "kev", "api", "④", exit=at("b3", "t", x(2, 120)), entry=at("kev", "b", x(2, 120)), both=True, lx=UP())
link("l5", "b4", "art", "api", "⑤", exit=at("b4", "t", x(3, 120)), entry=at("art", "b", x(3, 120)), both=True, lx=UP())
link("l6", "b4", "kv", "api", "⑥", exit=at("b4", "b", x(3, 120)), entry=at("kv", "t", x(3, 120)), lx=vlab(BOT, FY, G2))
link("l7", "HOST", "wkr", "mgmt", "⑦", exit=at("HOST", "b", x(2, 180)), entry=at("wkr", "t", x(2, 180)), lx=vlab(WB, FY, G2))
link("l8", "aud", "kok", "api", "⑧", exit=at("aud", "t", x(4, 200)), entry=at("kok", "b", x(4, 200)), both=True, lx=UP())
link("l9", "aud", "kv", "api", "⑨", exit=at("aud", "b", x(4, 40)), entry=at("kv", "t", x(3, 200)), both=True,
     pts=[(x(4, 40), G2), (x(3, 200), G2)], lx=lab([G2 - BOT, x(4, 40) - x(3, 200), FY - G2], G2 - BOT + 70))
link("l10", "aud", "r2", "api", "⑩", exit=at("aud", "b", x(4, 160)), entry=at("r2", "t", x(4, 160)), lx=vlab(BOT, FY, G2))
link("l11", "VIS", "wkr", "web", "⑪", exit=at("VIS", "t", x(2, 120)), entry=at("wkr", "b", x(2, 120)), both=True, lx=vlab(ST, FY + RH, G3))   # the page as a whole
link("l12", "wkr", "kv", "api", "⑫", exit=at("wkr", "r", cy("wkr")), entry=at("kv", "l", cy("kv")), both=True, lx=lab([60], 30))
link("l13", "s4", "r2", "web", "⑬", exit=at("s4", "t", x(4, 120)), entry=at("r2", "b", x(4, 120)), both=True, lx=vlab(SY, FY + RH, G3))
link("l14", "wkr", "syn", "api", "⑭", exit=at("wkr", "l", cy("wkr")), entry=at("syn", "r", cy("syn")), both=True, lx=lab([60], 30))
link("l15", "syn", "dob", "api", "⑮", exit=at("syn", "l", cy("syn")), entry=at("dob", "r", cy("dob")), both=True, lx=lab([60], 30))
link("l16", "dob", "dev", "web", "⑯", exit=at("dob", "b", x(0, 200)), entry=at("dev", "t", x(0, 200)), lx=vlab(FY + RH, SY, G3))
link("l17", "PG", "syn", "mgmt", "⑰", exit=at("PG", "b", x(1, 120)), entry=at("syn", "t", x(1, 120)), lx=vlab(GB, FY, G2))   # not hourly
for i, (a, b) in enumerate([("b1", "b2"), ("b2", "b3"), ("b3", "b4"), ("b4", "aud")]):   # the spine: one run, in order
    link(f"p{i}", a, b, "then", "", exit=at(a, "r", cy(a)), entry=at(b, "l", cy(b)))

# ===== sidebar: the key, the steps, then reference; it ends level with the Mini-HLD =====
lines = [("mgmt", "management: dispatch and deploys"), ("api", "API calls"), ("web", "the reader: traffic to a browser"),
         ("then", "then: the order things run in")]
boxes = [(GRY, True, "dashed: a place, a provider or a Mini-HLD"), (GRY, False, "solid: a workflow, or the page"),
         (CFO, True, "a provider's color: its identity only")]
notes = ["two arrowheads: the reply comes back", "one arrowhead: one-way, no reply"]
LT = PT
LH = 44 + len(lines) * 23 + 8 + len(notes) * 20 + 30 + len(boxes) * 19 + 16
rect("LEG", 50, LT, 330, LH, "#d4d4d4", op=0, r=2)
text("legtxt", '<b style="font-size:15px">Lines</b>', 66, LT + 8, 300, 22)
for i, (k, v) in enumerate(lines):
    d.swatch(f"lsw{i}", k, 68, LT + 48 + i * 23)
    text(f"lrow{i}", f'<span style="font-size:13px">{escape(v)}</span>', 104, LT + 32 + i * 23, 270, 22)
AYL = LT + 44 + len(lines) * 23 + 4
for i, n in enumerate(notes):
    text(f"arr{i + 1}", f'<span style="font-size:13px">{escape(n)}</span>', 66, AYL + i * 20, 310, 20)
BYL = AYL + len(notes) * 20 + 8
text("boxtxt", '<b style="font-size:15px">Boxes</b>', 66, BYL, 300, 22)
for i, (st, dashed, t) in enumerate(boxes):
    rect(f"LB{i + 1}", 68, BYL + 30 + i * 19, 26, 13, st, dashed=dashed, op=0, r=3)
    text(f"lbt{i + 1}", f'<span style="font-size:13px">{escape(t)}</span>', 102, BYL + 22 + i * 19, 278, 20)

steps = [("①", "the Worker's cron starts the build"),
         ("②", "it fetches the feeds"),
         ("③", "Haiku scores stories; Mondays, the weekly"),
         ("④", "it flags exploited flaws, updates CVE pages"),
         ("⑤", "it pulls each kept story's article"),
         ("⑥", "and stores the text in KV"),
         ("⑦", "its commit redeploys the site"),
         ("⑧", "audio downloads the voice model"),
         ("⑨", "reads each story's text from KV"),
         ("⑩", "and uploads the audio to R2"),
         ("⑪", "the page loads from the Worker"),
         ("⑫", "which reads articles from KV"),
         ("⑬", "audio plays straight from the bucket"),
         ("⑭", "read state goes to upshot-sync"),
         ("⑮", "which keeps it in your Durable Object"),
         ("⑯", "and tells your other devices"),
         ("⑰", "not hourly: a change to sync/ deploys it")]
srows = "".join(f'<b>{n}</b>&nbsp; <span style="color:{MUTED}">{escape(t)}</span><br>' for n, t in steps)
SY2 = LT + LH + 16
SH = 44 + len(steps) * 19 + 4
rect("STEPS", 50, SY2, 330, SH, "#d4d4d4", op=0, r=2, extra="spacingLeft=14;spacingTop=8;",
     label=f'<b style="font-size:15px">Steps</b><br><span style="font-size:12px;line-height:1.6">{srows}</span>')

terms = [("CISA KEV", "the US list of exploited flaws"),
         ("CVE", "a public ID for one security flaw"),
         ("EPSS", "the odds a flaw is exploited soon"),
         ("NVD", "the US database of CVE records"),
         ("Durable Object", "a tiny server with its own storage"),
         ("KV", "Cloudflare's key-value store"),
         ("Kokoro", "an open text-to-speech model"),
         ("Mini-HLD", "a zoomed-in view of one part"),
         ("R2", "Cloudflare's object storage"),
         ("Claude Code CLI", "Anthropic's command-line agent"),
         ("GitHub Actions", "GitHub's hosted job runners"),
         ("Workers Builds", "deploys the Worker on each push"),
         ("WebSocket", "a connection left open both ways"),
         ("Worker", "code Cloudflare runs at its edge")]
trows = "".join(f'•&nbsp;<b>{escape(k)}</b> <span style="color:{MUTED}">· {escape(v)}</span><br>'
                for k, v in sorted(terms, key=lambda t: t[0].lower()))
TY2 = SY2 + SH + 16
TTH = MB - 78 - TY2
lh = round(min(2.6, (TTH - 46) / (len(terms) * 12)), 2)
rect("TERMS", 50, TY2, 330, TTH, "#d4d4d4", op=0, r=2)
text("termtxt", f'<b style="font-size:15px">Terms</b><br><span style="font-size:12px;line-height:{lh}">{trows}</span>', 66, TY2 + 8, 300, TTH - 2)
rect("VER", 50, MB - 62, 330, 62, "#d4d4d4", op=0, r=2, extra="spacingLeft=14;spacingTop=0;spacingBottom=3;verticalAlign=middle;",
     label=f'<span style="font-size:12px"><b>Last Updated:</b> {d.last_updated(__file__)}<br>'
           '<b>Created by:</b> Dave Levine<br><b>Source:</b> docs/architecture/diagram</span>')

R = C[3] + CW + 20
d.write(GOUT, "upshot-architecture", "Upshot", R + 60, MB + 30, R + 60, MB + 20)
