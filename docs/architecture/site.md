# The site

The site is one page: the topics, the story list and the reader. [`site/index.html`](../../site/index.html) and [`site/app.js`](../../site/app.js) are almost all of it, with no framework and no build step. This page covers the lists, settings and offline reading; [the reader](reader.md) and [security coverage](security.md) have their own pages.

## Layout

| Width | Layout |
| ----- | ------ |
| Up to 640px | One page at a time: the topics, a list, then a story. Swipe or go back to return. |
| 641–1023px | The reader on the right; the topics and the list share the left side. |
| 1024px and up | Topics, list and reader side by side, each resizable. |

The address names what's open, so it can be bookmarked, shared or reloaded.

| Address | What opens |
| ------- | ---------- |
| `/?topic=<topic>` | A list |
| `/read/<slug>` | A story |
| `/cve/<CVE>` | A [CVE page](security.md#cve-pages) |
| `/week/<monday>` | A Weekly Upshot edition |
| `/about` | About |

## Lists

Stories run newest first, under day headings in the site's time zone. Nothing is reordered by importance, so a list stays predictable between visits.

- **All** has every story, and each topic has its own list.
- **Essentials** has the week's top five.
- **The Weekly Upshot** has an edition for each week.
- **Read later** has what the reader saved.
- **Exploited, Tracked and Exposure** sit under Security. See [Security coverage](security.md).

Unread titles are bold. A first visit starts with only the last day's stories unread, so a newcomer doesn't face a backlog.

A row shows at most one label: Exploited, Compromised or Essential. Color on an icon always means a topic; every other icon is gray.

## Read later

Saved stories stay until the reader removes them, read or not. A save keeps its own copy of the headline, summary and upshot, so it outlives the story's 90 days on the site.

**A save is never dropped to make room.** At 5,000 saves and tracked CVEs, or when the browser's storage is full, a new save is refused with a message.

## Settings

Settings gathers everything a reader can change: the theme and typeface, which topics show, muted words and publishers, reading behavior, sync and the RSS feeds. It also lists every source, with a link to its site.

- **They filter the page, not the build.** Every topic is still scored, stored and included in the feeds.
- **Search still finds hidden and muted stories.**
- **Read later and Tracked ignore mutes,** since they hold what the reader chose.

Settings are kept in the browser, and [sync](sync.md) carries those that suit a reader rather than a screen.

## Keyboard shortcuts

Press `?` on the site for the full list. The main ones:

| Key | Action |
| --- | ------ |
| `J` / `K` | Next or previous story |
| `Space` | Scroll, then open the next unread story |
| `/` or `⌘K` (`Ctrl K`) | Search |
| `S` | Save to Read later |
| `L` | Listen |
| `Shift F` | Full screen |

## Offline

A service worker, [`site/sw.js`](../../site/sw.js), keeps the site readable without a network. The list works from the last data the device fetched. Stories the device has opened or fetched ahead, and everything in Read later, open with their full text but without pictures. Any other story opens with its summary and upshot.

| What | Served from | Kept |
| ---- | ----------- | ---- |
| Pages, `data.json`, CVE pages, editions | Network first, cache as fallback | The last 200 data files |
| Articles | Network first, cache as fallback | The last 300, never dropping one in Read later |
| Versioned scripts and fonts | Cache first | Until a new version |
| Sync, opened links, Exposure's feed, audio | Network only | Never |

Network first means a reader who's online never sees a stale list.

## Fonts

The interface is set in Söhne, and articles in Domaine unless the reader picks another typeface. Söhne and Domaine are licensed, so they aren't in this repository: all the site's fonts are in a private R2 bucket and served by the Worker, so no font request leaves the site. Without the bucket, as in a fork, the site uses system fonts ([Configuration](../setup/configuration.md#fonts)).
