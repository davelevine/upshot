<!--markdownlint-disable-->

[![Build](https://github.com/davelevine/upshot/actions/workflows/build.yml/badge.svg)](https://github.com/davelevine/upshot/actions/workflows/build.yml)
[![Site](https://img.shields.io/badge/upshot.me-live-73dbcc?labelColor=2c3e50)](https://upshot.me)
[![RSS](https://img.shields.io/badge/RSS-feed-ebb077?logo=rss&logoColor=ebb077&labelColor=2c3e50)](https://upshot.me/rss.xml)

<div align="center">

<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset=".github/wordmark-dark.svg">
    <img src=".github/wordmark-light.svg" alt="Upshot" width="200">
  </picture>
</h1>

The week’s tech news, minus the noise.

<br>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/screenshot-dark.webp">
  <img src=".github/screenshot-light.webp" alt="Upshot on a desktop, with the topics, the list and a story open side by side, its upshot above the article's lead picture, and on a phone, the same story from its headline, with its upshot" width="900">
</picture>

</div>

<div align="center">

| Pipeline | Site | AI | Automation |
|---|---|---|---|
| [![Python](https://img.shields.io/badge/Python-%232c3e50?logo=python&logoColor=FFD43B&labelColor=2c3e50)](https://www.python.org/) [![feedparser](https://img.shields.io/badge/feedparser-%232c3e50?logo=rss&logoColor=F99B34&labelColor=2c3e50)](https://github.com/kurtmckee/feedparser) | [![Cloudflare Workers](https://img.shields.io/badge/Cloudflare%20Workers-%232c3e50?logo=cloudflareworkers&logoColor=F38020&labelColor=2c3e50)](https://workers.cloudflare.com/) [![JavaScript](https://img.shields.io/badge/Vanilla%20JS-%232c3e50?logo=javascript&logoColor=F7DF1E&labelColor=2c3e50)](https://developer.mozilla.org/en-US/docs/Web/JavaScript) [![Readability](https://img.shields.io/badge/Readability-%232c3e50?logo=firefoxbrowser&logoColor=FF7139&labelColor=2c3e50)](https://github.com/mozilla/readability) | [![Claude](https://img.shields.io/badge/Claude%20Haiku-%232c3e50?logo=claude&logoColor=D97757&labelColor=2c3e50)](https://www.anthropic.com/claude) | [![GitHub Actions](https://img.shields.io/badge/Actions-%232c3e50?logo=githubactions&logoColor=2088FF&labelColor=2c3e50)](https://github.com/features/actions) |

</div>

Upshot is a news digest for AI, security, infrastructure, software engineering and tech regulation. I wanted to keep up with all of it without reading every feed myself, so I built something that does the first pass for me. It reads a curated list of feeds, keeps only the stories worth reading, sums each one up in a sentence, and picks five weekly essentials with what to do about each. It's inspired by [watch.edebost.com](https://watch.edebost.com/).

## Features

- **Only what matters.** A handful of stories on a big day, none on a slow one, each with a one-line summary.
- **Exploited flaws flagged.** Flaws under active attack are tagged **Exploited**, with whether a patch is out; supply-chain attacks are tagged **Compromised**. Each CVE a story names has its own page: CVSS and EPSS scores, CISA's listing and exploitation rating, and a timeline from disclosure through exploit code, advisories and coverage. Track a CVE from its page or a story's menu to follow it, and list the vendors and products you run in **Exposure** to collect the security stories about them, narrowed by filters such as Exploited or CVSS 9+, and followed in a feed reader if you like. Exploited, Tracked and Exposure sit under the Security topic, which folds them away, so the rest of the news stays uncluttered.
- **The Weekly Upshot.** Each Monday, the week before in a few minutes: the upshot, then a short section per topic, every line linked to the stories it comes from, with a lead image and Listen.
- **Weekly essentials.** Five picks from the last seven days, each with what to do about it.
- **Built-in reader.** Articles open in a clean pane that starts with the upshot: what happened, who's affected and what to do, followed by the article's lead picture. Set them in a serif or a sans, from six typefaces, or listen to one: each story is voiced after it's published.
- **Read state, Read later and sync.** Read stories are dimmed (or hidden, if you'd rather), the reader's bookmark sets a story aside in Read later, and sync keeps both the same across your devices with a code, along with your settings. No account.
- **Settings.** Turn off the topics you don't want, and they leave the lists, the essentials and the Weekly Upshot; search still finds them. Mute words and publishers, pick up a story where you left off, and choose the theme and typeface.
- **Phone and desktop.** Install it as an app on a phone, where it also works offline, with every story you've opened and everything in Read later; `⌘K` search, `j`/`k` and `Space` to move through stories, and a full-screen reader on a desktop. Light, dark or the system's theme, and RSS feeds for every story, the Weekly Upshot, the essentials, and exploited flaws.

## A closer look

**CVE pages.** Each CVE a story names gets a page with its CVSS and EPSS scores, CISA's listing and rating, a brief, the affected systems and a timeline.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/cve-dark.webp">
  <img src=".github/cve-light.webp" alt="A CVE page on a desktop beside the Exploited list, and on a phone: the Exploited label, the CVE and its name, Track CVE, a CVSS gauge at 9.8 Critical with EPSS, CISA's listing and rating, the fix, and the brief" width="900">
</picture>

**The Weekly Upshot.** Each Monday's edition of the week before, listed by week, with its lead image, the upshot and a section per topic, every line citing its sources.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/weekly-dark.webp">
  <img src=".github/weekly-light.webp" alt="The Weekly Upshot on a desktop, its editions listed by week beside No. 8, and on a phone: the masthead, the headline, the lead image credited to its publisher, and the upshot with each bullet's sources" width="900">
</picture>

**Exposure.** The security stories about the vendors and products you run, each row saying what it affects, with a feed link to follow them elsewhere.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/exposure-dark.webp">
  <img src=".github/exposure-light.webp" alt="Exposure on a desktop beside a matching story, and on a phone: the stack as removable chips (Microsoft, VMware, Drupal, GitLab, Linux), the field to add more, Copy feed link, and the matching stories under day headings" width="900">
</picture>

## How it works

Every hour, a GitHub Actions job runs [`build.py`](build.py), which fetches the feeds in [`feeds.opml`](feeds.opml) and has Claude Haiku score and summarize each new story. The stories that clear the bar are written to a small JSON file, kept in the repository as the single commit of a ref that each build replaces, and each article's text is stored in Cloudflare KV. The job then deploys the site with the new data. Each CVE a story names gets a page, built from CISA, NVD and other free sources, with a brief written by Claude Haiku. Each Monday, Claude Haiku also writes the Weekly Upshot from the week's stories, keeping only the sentences their sources back up. A Cloudflare Worker serves the static front end and that stored text, so opening a story never fetches from its publisher. After each build, a second job voices the new stories and editions with Kokoro, an open text-to-speech model, and stores the audio in a public R2 bucket for Listen. There's no server or database to look after; the [architecture overview](docs/architecture/overview.md) has a diagram and the details.

## Running your own copy

You'll need a GitHub account, a Cloudflare account and a Claude Pro or Max subscription. Everything else runs on the free tiers of GitHub Actions and Cloudflare Workers, and setup takes about fifteen minutes. [Getting started](docs/setup/getting-started.md) walks through it.

## Developing

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest
.venv/bin/pytest -q
npm ci && node --test 'tests/*.test.js'
npx wrangler dev -c wrangler.jsonc -c sync/wrangler.jsonc --infer-origin-from-routes=false --port 8788
```

More in [development](docs/development.md).

## Built With Claude

This project was built using AI-assisted development with [Claude](https://claude.ai). I told it what to build and then said "no, not like that" a lot. The AI did a lot of typing. Commits with substantial AI contributions are marked with `Co-authored-by` tags because we're not going to pretend otherwise.

## Credits

- [watch.edebost.com](https://watch.edebost.com/) — the inspiration, design language and palette
- [Mozilla Readability](https://github.com/mozilla/readability) and [linkedom](https://github.com/WebReflection/linkedom) — article extraction
- [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M) (Apache License 2.0) and [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) (MIT License) — Listen's voice
- [feedparser](https://github.com/kurtmckee/feedparser) — making sense of every feed format there is
- [Feedbin](https://github.com/feedbin/feedbin) — the reader's display options icon (MIT License, © 2013 Ben Ubois) and the layout of its typefaces
- [Literata](https://github.com/googlefonts/literata) (TypeTogether) and [Atkinson Hyperlegible Next](https://github.com/googlefonts/atkinson-hyperlegible-next) (Braille Institute) — two of the article typefaces (SIL Open Font License 1.1)
