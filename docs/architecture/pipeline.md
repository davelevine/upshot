# The pipeline

The pipeline is what the hourly build does to turn feeds into the stories on the site. The Build workflow runs [`build.py`](../../build.py); its limits and schedule are in [Configuration](../setup/configuration.md).

## Steps

1. **Fetch** every feed in [`feeds.opml`](../../feeds.opml). A broken feed is skipped.
2. **Filter** out entries that are old, already seen, or have nothing to read, such as videos and PDFs.
3. **Score** each new story with Claude Haiku, from its excerpt and then its article. See [Scoring](#scoring).
4. **Drop repeats** of a story already on the site from the past week.
5. **Pick the essentials** once a day: the week's top five stories, at most three from one topic, each with a line on what to do.
6. **Extract** each new story's article and store it in Cloudflare KV for [the reader](reader.md).
7. **Write the upshot** of each story from its article. See [Upshots](#upshots).
8. **Flag exploited flaws** and update [CVE pages](security.md#cve-pages).
9. **Write the Weekly Upshot** on Mondays, from the week's finished upshots and CVE scores. See [The Weekly Upshot](#the-weekly-upshot).
10. **Publish** the data and the RSS feeds, then deploy the site. See [What a build writes](#what-a-build-writes).

## Scoring

Claude Haiku sees one story at a time, so a score never depends on what else was in the batch. It returns a topic, a score from 1 to 10 within that topic, a one-sentence summary, and whether the story reports an exploited flaw.

- **Every story but a security one is scored twice.** The first score comes from the title and excerpt. The second reads the article, so analysis is judged on its evidence, not its headline. It replaces the first unless the article can't be read.
- **Security stories are scored once.** An excerpt already says what a flaw is and whether it's exploited, and scoring the full article would about double the section.
- **Each topic has its own bar.** A story is published if it clears the bar and isn't a repeat.
- **An AI story a point under its bar is published if it's analysis or a policy change.** The second score also says what kind of piece the article is. The labs' routine launches, how-tos and narrow research score the same 7 as independent analysis, and there are several a day, so the kind decides.
- **There are no quotas.** A big day shows as one, and a slow day stays short. The daily cap exists only to catch a malfunction.
- **Routine posts stay under every bar.** The prompt scores roundups, corporate PR and vendors' posts about their own features at 4–5. With the article to read, explainers with no new evidence and product pitches score there too.
- **Nothing published is taken down.** Stories leave when they're 90 days old.

Repeats are the model's call, but the code checks each claim so that one copy always survives.

## Checking what the model writes

A model can invent a version number or a date. Upshots, CVE briefs and weekly editions all go through the same check: text with a figure that isn't in its sources, word for word, is dropped. If too little is left, the text isn't published.

- **Counted as the same:** look-alike characters (a non-breaking hyphen or en dash as a hyphen, × as x), a possessive ("GPT-6.2's"), and a joined or plural figure ("under-16s" for "under 16").
- **Not counted:** the front of a longer number. 10.3.4 isn't in 10.3.4.44.
- **Upshots** may also use their story's title.

The build also sets text in American spelling, with month-first dates.

## Upshots

An upshot is two to four bullets: what happened, who's affected and what to do. It's written once, from the article.

- **When the article can't be read,** the upshot of a story that names CVEs is written from what the build knows about them. It's rewritten if a later build can read the article.
- **When an exploited flaw isn't marked patched,** its article is read again once a day for 30 days. A new upshot replaces the old one only if the article now offers a better remedy.
- **With no article and no CVEs,** there's no upshot, only the summary.
- **When the bullets fail the figure check,** the story has no upshot. It's tried again only when the check changes (`TLDR_CHECK` in `build.py`).

## The Weekly Upshot

[`editions.py`](../../editions.py) writes an edition of the past week, Monday to Sunday, at the first build after 5 AM Eastern on Monday.

- **Contents.** A headline, the upshot in four or five bullets, and a short section per topic. The model is asked for 450 to 650 words.
- **Sources.** Every bullet and paragraph cites the stories it draws on, and one without a source is dropped. The headline's names and figures are checked against the first bullet's stories.
- **Lead image.** The share image of the headline's story, linked from its publisher and credited. Claude Haiku rejects stock images and generic cards; an edition can have no image.
- **Retries.** An edition that fails its checks is tried again by the next build, up to four times. Deleting the file of one of the last two editions has it rewritten.

## Audio

After each build, the Audio workflow runs [`audio.py`](../../audio.py) to voice new stories and editions with Kokoro, an open text-to-speech model. It's a separate workflow so that voicing never holds up the next build.

- **Order.** Editions first, then stories, newest first. A story waits for its upshot. If its article couldn't be read, its headline, upshot and summary are voiced instead.
- **Budget.** No story starts after 20 minutes; the rest wait for the next run.
- **Long stories.** Over 20 minutes of reading, only the headline and upshot are voiced.
- **Output.** An audio file, and the time each paragraph starts so the reader can highlight it. File names are never reused, so they can be cached for good.

Where the audio is stored and what limits its cost are in [Hosting](hosting.md#audio).

## What a build writes

| File | Contents |
| ---- | -------- |
| `site/data.json` | The stories, and everything the page needs to list them |
| `site/cves/<CVE>.json` | One [CVE page](security.md#cve-pages) each |
| `site/weeks/<monday>.json` | One Weekly Upshot edition each |
| `site/stack-names.json` | Vendors and products suggested in [Exposure](security.md#exposure) |
| `site/rss.xml`, `essentials.xml`, `exploited.xml`, `weekly.xml` | The four RSS feeds |
| `site/icons/`, `site/og.png` | Publishers' icons and the link-preview image |
| `state.json` | The addresses already seen |

None of these are on `main`. The build keeps them in [the data ref](hosting.md#the-data-ref), and the next build starts from there.
