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

Upshot is a news digest for AI, security, infrastructure, software engineering and tech regulation. I wanted to keep up with all of it without reading every feed myself, so I built something that does the first pass for me. It's inspired by [watch.edebost.com](https://watch.edebost.com/).

## Features

- **Only what matters.** Each story is scored, and only the ones that clear their topic's bar are kept, with a one-line summary.
- **The upshot first.** Articles open in a clean reader that starts with what happened, who's affected and what to do.
- **Weekly essentials.** The week's five most important stories, with what to do about each.
- **The Weekly Upshot.** A short written edition every Monday, with every line linked to its sources.
- **Exploited flaws.** Stories about flaws under attack are labeled, with whether a patch is out, and every CVE gets its own page.
- **Exposure.** List the vendors and products you run to collect the security stories about them.
- **Listen.** Stories and editions are read aloud by an open text-to-speech model.
- **Sync without an account.** Read state, saved stories and settings follow you across devices with a one-time code.
- **Yours to adjust.** Turn topics off, mute words and publishers, and pick a theme and typeface.
- **Works anywhere.** Install it on a phone, read offline, use the keyboard on a desktop, or subscribe by RSS.

## A closer look

**CVE pages.** Scores, CISA's listing, a brief, the affected systems and a timeline.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/cve-dark.webp">
  <img src=".github/cve-light.webp" alt="A CVE page on a desktop beside the Exploited list, and on a phone: the Exploited label, the CVE and its name, Track CVE, a CVSS gauge at 9.8 Critical with EPSS, CISA's listing and rating, the fix, and the brief" width="900">
</picture>

**The Weekly Upshot.** The week before in a few minutes, with a section per topic.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/weekly-dark.webp">
  <img src=".github/weekly-light.webp" alt="The Weekly Upshot on a desktop, its editions listed by week beside No. 8, and on a phone: the masthead, the headline, the lead image credited to its publisher, and the upshot with each bullet's sources" width="900">
</picture>

**Exposure.** Security stories about what you run, each saying what it affects.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/exposure-dark.webp">
  <img src=".github/exposure-light.webp" alt="Exposure on a desktop beside a matching story, and on a phone: the stack as removable chips (Microsoft, VMware, Drupal, GitLab, Linux), the field to add more, Copy feed link, and the matching stories under day headings" width="900">
</picture>

## How it works

1. Every hour, a GitHub Actions job fetches the feeds in [`feeds.opml`](feeds.opml).
2. Claude Haiku scores and summarizes each new story. Those that clear the bar are kept, and their articles are stored in Cloudflare KV.
3. The job deploys the site, a static page served by a Cloudflare Worker.
4. A second job voices the new stories with Kokoro, an open text-to-speech model.

There's no server or database to look after. The [architecture overview](docs/architecture/overview.md) has a diagram and the details.

## Running your own copy

You'll need a GitHub account, a Cloudflare account and a Claude Pro or Max subscription. Everything else runs on the free tiers of GitHub Actions and Cloudflare Workers, and setup takes about fifteen minutes. [Getting started](docs/setup/getting-started.md) walks through it.

## Developing

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest
npm ci && node data.mjs
.venv/bin/pytest -q
node --test 'tests/*.test.js'
npx wrangler dev -c wrangler.jsonc -c sync/wrangler.jsonc --infer-origin-from-routes=false --port 8788
```

[Development](docs/development.md) covers the build, the tests and the conventions.

## Built With Claude

This project was built using AI-assisted development with [Claude](https://claude.ai). I told it what to build and then said "no, not like that" a lot. The AI did a lot of typing. Commits with substantial AI contributions are marked with `Co-authored-by` tags because we're not going to pretend otherwise.

## Credits

- [watch.edebost.com](https://watch.edebost.com/) — the inspiration, design language and palette
- [Mozilla Readability](https://github.com/mozilla/readability) and [linkedom](https://github.com/WebReflection/linkedom) — article extraction
- [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M) (Apache License 2.0) and [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) (MIT License) — Listen's voice
- [feedparser](https://github.com/kurtmckee/feedparser) — making sense of every feed format there is
- [Feedbin](https://github.com/feedbin/feedbin) — the reader's display options icon (MIT License, © 2013 Ben Ubois) and the layout of its typefaces
- [Literata](https://github.com/googlefonts/literata) (TypeTogether) and [Atkinson Hyperlegible Next](https://github.com/googlefonts/atkinson-hyperlegible-next) (Braille Institute) — two of the article typefaces (SIL Open Font License 1.1)
