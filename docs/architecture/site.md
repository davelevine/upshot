# The site

The site is what a reader sees: the topics, the story list and the reader pane. [`site/index.html`](../../site/index.html) and [`site/app.js`](../../site/app.js) are the whole front end, with no framework and no build step.

## Layout

The layout follows desktop feed readers such as Feedbin:

- **Phones (up to 640px)** use pages. Upshot opens on the topics, a topic opens its list, and a story covers the list. Pages slide and follow a swipe; Back, the chevron and a swipe right step back. The header's search icon is there on the topics too, where it opens All with search started.
- **641–1023px** docks the reader on the right, with the topics and the list as two pages of one left pane, scrolled or swiped sideways. On the list's page the header names the list, as on a phone: its chevron brings the topics back, and a search icon beside the menu opens search.
- **1024px and up** puts the sidebar, list and reader side by side. Dragging an edge resizes a column, and a double-click resets it.

From 641px up, the list stays live while an article is open, so `j`/`k` and clicks move through it. Full screen (`Shift F`, or the reader's display options) hides the topics and the list until it's turned off, `Esc` is pressed or the story closes.

## Lists and labels

The sidebar starts with All, the Weekly Upshot, Essentials and Read later, then the topics. Security's own lists, Exploited, Tracked and Exposure, sit under it, indented. The chevron beside its name folds them away; the choice is kept on this device, and the group opens while one of its lists shows.

The list showing is in the address (`/?topic=security`), so it can be bookmarked or reloaded into; All and a phone's topics page have none. Lists run newest first, under day headings by publish day in the site's time zone (Today, Yesterday, a weekday within the week, then the date); stories of the same age keep the build's order, most relevant first. Search results have no headings. On a desktop, picking a list in the sidebar, or following a link in one, is a step in history, so back returns to the list before, scrolled where it was left; a list picked opens at its top, and a phone's list keeps its place when it's opened again from the topics. A "Your last visit" line marks where the stories that arrived since the visit before end, in lists in date order (not Exposure, nor Exploited while Exposure's stories lead it): a visit ends when the page is left, on this device, and a new one starts on opening it or coming back after half an hour. The tab's title starts with the unread count across all stories, as in `(3) Security · Upshot`, then names the story or CVE open, else the list, and an installed app's icon shows it as a badge where the system draws one (Chrome and Edge on a computer). Upshot doesn't ask for notification permission, which iOS requires for a badge, and Android and Firefox don't show one. The essentials are an entry in the topics, so no story is listed twice.

A row carries at most one label, the same in every list:

- **Exploited**, with its remedy: "No patch yet" in red (the only filled mark on a row), "Patch available" in the accent color, or "Mitigation only" with no color. The reader adds "confirmed by CISA" for a flaw on CISA's list and "used in ransomware" when CISA says so.
- **Compromised** in yellow, for a supply-chain attack.
- **Essential**, left off rows in the Essentials list itself.

The last seven days' exploited flaws get their own list under Security, in date order like the other lists, with the stories in Exposure marked by their crosshair. A story that names a CVE whose standing changed after it ran (CISA listed it, a story reported attacks, a fix or advisory came out, a score jumped) carries that change under it, in the timeline's color ("Added to CISA's KEV list · 5h"); more coverage isn't a change. [The pipeline](pipeline.md) covers how flags are set.

## Search

On a desktop, the search bar, `/` and `⌘K` (`Ctrl K`) open a search panel over the page. Before anything is typed it lists the stories read last, or the newest five; typing searches every story's title, summary, upshot, publisher, site and the CVEs it names, for words that start with what's typed ("aws" finds AWS, not "flaws"), title matches first.

On a phone, the header's search icon opens a field under the header, and typing narrows the list itself, newest first, read stories included. In any list but All, a chip with the list's name keeps the search inside that list; tapping the chip, or Backspace in the empty field, searches every story. Back, the search icon or `Esc` closes it, and the list returns as it was. While searching, **Read** marks the matching stories. A keyboard's `/` opens the desktop's panel instead, full screen.

## Unread

Unread titles are bold, and the sidebar counts unread stories. A first visit starts with the last day's stories unread (or the newest five after a quiet stretch). The week's essentials stay unread until opened.

A toolbar after Feedbin's holds **Read**, which marks the list showing as read after you confirm (`Shift A` too), beside **Shortcuts** on a desktop or **Top** on a phone. The `…` on the selected story marks everything above or below it, tracks the CVE it names (`T` too), and adds its vendor to Exposure.

**Theme**, the menu's first row, picks light, dark or the system's, and syncs. **Hide read stories**, the switch under it, lists only unread stories. The choice is kept on this device and, with sync on, on the others too. A story read while a list shows stays in it until the list is drawn again (another list, or the switch turned off), so rows don't disappear while you read. Where a list ends, a line says read stories are hidden, with a link that shows them. Read later ignores the setting: stories are saved from the reader, so a saved story is always read.

**RSS feeds**, the menu's next row, opens under itself to list the four feeds: All stories, the Weekly Upshot, Essentials and Exploited. The page also advertises each with `<link rel="alternate">`, so a feed reader given the site's address offers all four.

## Read later

The bookmark in the reader's bar (`s` too) saves a story to **Read later**, an entry under the essentials that's always listed, since it's the reader's own list rather than one the news fills. It counts saved stories, read or not: the list empties as stories are removed, not as they're read. A saved row shows a small bookmark beside its age.

A saved story stays saved when it's read or marked read with the rest of a list, and leaves only when the bookmark is turned off. A save keeps the story's card (title, publisher, summary, upshot, publish time and topic), so once the build drops the story after 90 days, Read later still lists it, after the stories still on the site, and its address still opens it on a device where it's saved. The reader shows the card and the original's link, with the article while its stored text lasts (100 days), then a line saying the story has left Upshot. A save made before saves kept cards gets one while its story is still listed; one whose story left first is listed by its address. A save is never dropped. Read later holds 5,000 saves and tracked CVEs, as sync does, and past that a save is turned down with a message saying why. The list holds still while a story is open: a story unsaved, or one saved from search, leaves or joins it when the reader closes. Saves live in local storage like read state, and sync carries them too. Without sync, a line under the list says saves stay on this device, with a link that opens sync.

## The reader

Each build stores new stories' text in Cloudflare KV. A story whose feed carries the whole article (at least 300 words) takes it from there, so the site doesn't fetch the page. Otherwise, or when the entry ends like a cut-off excerpt (an ellipsis, "Read more"), the build reads the page with Mozilla's [Readability](https://github.com/mozilla/readability), falling back to the entry if the page is blocked. It fetches only public addresses, checking each redirect, and reads at most 3 MB of a page within 15 seconds. Opening an article calls `/api/read`, which the Worker answers from KV. The page also fetches the top six unread stories in the list ahead, once it's idle, and any story whose card the mouse rests on for a tenth of a second (neither when the browser asks to save data), so those open at once or nearly; a stored article is kept by the browser for a day. Parsing happens in the build because it costs more CPU than the Worker gets per request on the free plan.

- **`Space` reads through the list.** It scrolls the article a screen at a time and, at the end, opens the next unread story in the list. Keys pressed inside the article reach the page through the frame's relay script.
- **Display options**, Feedbin's format icon at the end of the reader's bar: the [typeface](#typography), the text size, and from 641px up, full screen and fluid width. Fluid width lets the article fill the pane, its margins growing with it, never narrower than the fixed column. A change of typeface, text size or width (fluid width, full screen, a resized window) keeps the paragraph at the top of the view where it was. Each is kept on this device; the typeface also goes to the reader's other devices with [sync](sync.md). A browser that blocks the site's storage (cookies blocked for it) keeps them for the visit only.
- **Listen**, the headphones in the reader's bar (`l` too), plays the story's audio: the headline, the upshot, then the article, read by Kokoro after each build ([The pipeline](pipeline.md#audio)) and served from the audio bucket ([Hosting](hosting.md#audio)). A bar under the article pauses it, skips a block either way, sets the speed (1×, 1.25× or 1.5×, from a menu over its button, kept on this device) and says how long is left. The audio comes with the second each block starts, so the block playing is highlighted and kept in view, and a click on another plays from there; if the page's blocks aren't the ones the audio was timed by, nothing is highlighted and a skip is 15 seconds. A long story's audio is its headline and upshot, and a card's its summary, which the bar says. It's a plain audio element, so it plays on with the phone locked, with controls on the lock screen through the Media Session. It stops when the story closes or another opens, but not when a story's article replaces its card. The page reads the bucket's index on load and again with each new build, so only a story with audio has the button, and nothing is asked for that isn't there.
- **It opens with the upshot.** Two to four bullets written by the build from the article, or, when the article can't be read, from what the build knows about the CVEs the story names ([The pipeline](pipeline.md#steps)). A bullet with a figure (a CVE, version, date or count) that isn't in its source word for word is dropped, and with fewer than two left the upshot is left out.
- **CVEs are links.** The end of the date line under the headline names the story's CVE (or "N CVEs", opening a menu of them with their names and scores), and a CVE ID in the upshot or the article is a link too; each opens the CVE's page, and a modified or middle click opens it on NVD.
- **A story without stored text** shows its summary and a link to the original.
- **Links open in the reader.** A plain click on a link in an article opens the linked page over the reader, as an article: `/api/link` fetches it and the page extracts it with the same Readability the build uses, loaded on the first click. A modified or middle click opens the site instead, as does any link in a page opened this way. The Worker fetches only an address the stored article links to, so it can't be used to fetch anything else, and it passes the page back as plain text without parsing it, which costs it almost no CPU. A page that isn't an article, or that the site blocks, shows a card with a link to the original.
- **Nothing from the source runs.** Extracted HTML is stripped of scripts, frames, styles, event handlers, hidden elements and class names (which would otherwise match the frame's own), then shown in a sandboxed frame. A page opened from a link comes out of Readability without scripts, styles or hidden elements, and goes into the same kind of frame. The only script inside is the site's own relay, admitted by a per-render nonce.
- **Reader links name their story.** `/read/<slug>` serves the home page, so the Worker rewrites its title, description, canonical link and link-preview tags with the story's headline and summary. It finds the story by the same slug rules as `app.js`, and a test keeps the two in step. A story no longer on the site is named "Story no longer on Upshot" and marked `noindex`, and the page says the story is gone. A slug is the headline's first words, with a short hash of the URL when two headlines share them. Either form finds its story, so a shared link survives such a clash starting or ending.
- **A strict Content-Security-Policy** in [`site/_headers`](../../site/_headers) backs this up. A test keeps its script hashes in step with the code.
- **No login, no tracking.** What you've read stays in your browser's local storage unless you turn on [sync](sync.md).

Stored text expires after 100 days, shortly after a story leaves the site.

## CVE pages

A CVE's page opens in the reader pane at `/cve/<CVE>`, which back and forward and shared links follow; the Worker names the page with the CVE and its scores, as it does a story. It's drawn on the page, not in the article frame, since all of it is the build's own data.

- **Header:** labels (Exploited, Ransomware, Proof of concept, Trending, and, when more than one story on the site names it, how many, which opens search for them), the CVE, its name, when it was published and updated, and Track CVE, NVD and copy buttons. A gauge from 0 to 10 shows the CVSS score with its severity, then its CVSS version and EPSS (the percentile is in EPSS's tooltip).
- **Facts:** CISA's listing and deadline, CISA's exploitation rating ("Reported in the wild" when CISA hasn't rated it active but a story on the site reports attacks) and whether it's automatable, the remedy (from the site's stories, or a patch NVD records), and the weakness, linked to MITRE.
- **Brief:** summary, impact, exploitation, patch and mitigation, each a sentence or two ([The pipeline](pipeline.md#cve-pages) covers how it's written and checked), then NVD's description, its first four lines with "Show more", and the CVSS vector.
- **Affected systems** and **Proof of exploitation** each show one row, the main product with its fixed versions, and the strongest evidence: CISA's catalog, else a story on the site that reports exploitation, shown by the line its report rests on ("The Hacker News: “Attackers are exploiting…”"), else exploit code. "+N more" opens a card that groups the rest: products by kind (applications; operating systems and firmware; devices), and evidence by kind (exploited in the wild; exploit code, with the three most starred GitHub repositories and a link to the rest).
- **Before the CVE record is out:** a CVE named in a story before CVE.org publishes its record (a zero-day, typically) has no NVD details; the page says "The CVE record isn’t published yet; the details arrive with it."
- **Timeline**, oldest first, each event with its kind and time in the site's time zone. Each kind has a color: exploitation red, advisories and fixes teal, scores amber, coverage blue, CVE record gray. Highlight events picks the kinds whose events are ringed in that color, and its menu shows the colors, so it's also the legend; the choice is kept on this device. A story on the site, marked "Read in Upshot" with its publisher's icon, opens in the reader. The first report of attacks ([the pipeline](pipeline.md) records it) is an exploitation event that opens its story here while the story is on the site. Any other link opens in a new tab and carries an arrow (↗) to say so.

On a CVE page the reader's bar hides Listen, Share, Read later and Mark as unread, and display options apply as they do to an article: the typeface sets the heading and description, the text size scales the whole page in the article's steps, and fluid width widens it. Opened from a story, the page sits over the story's article, so on a phone a swipe slides the page off and back to the story as it was. [The pipeline](pipeline.md#cve-pages) covers the data.

**Track CVE** follows a CVE, from its page, or from a story's `…` menu or `T`, which track the CVE the story's headline names, else its first. A **Tracked** list under Security, listed once a CVE is tracked (and while it shows), holds only the reader's CVEs, unread ones first, under day headings, each row ending with what happened to it last (its newest timeline event, or a newer story on the site) in the timeline's color, with its age. One is unread (bold, and counted) when it has an event newer than the tracking and than the last time its page was opened. With the last one untracked while it shows, the list says what tracking does and links to Exploited, where exploited CVEs are found. A CVE named before its record is out reads "Details not published yet".

Stories that name a tracked CVE show a shield beside their age. Tracking syncs like Read later ([Sync](sync.md)), and a CVE stays tracked as long as a story on the site names it.

## The Weekly Upshot

Each Monday's edition of the week before ([The pipeline](pipeline.md#the-weekly-upshot)) is listed under **The Weekly Upshot**, under All, newest first. A row gives the week, the stories it covers and its read time, with its first bullet. An edition is unread (bold, and counted in the sidebar) until it's opened, and its read state syncs like a story's, by its address. `G` then `W` opens the list.

An edition opens in the reader at `/week/<monday>`, which the Worker names with its headline and first bullet, its lead image as the link preview's. While the list shows, the files of the newest three unread editions are fetched ahead, and an edition shows as soon as its page is drawn, its image filling in after. Its page, drawn by [`site/edition.js`](../../site/edition.js):

- **Masthead:** "The Weekly Upshot" and the edition's number, over its headline, then the week and read time.
- **Lead image,** when it has one, at a share image's 1.91:1 so nothing in it is cut, edge to edge on a phone, credited to its story. One that won't load is left out.
- **The upshot,** then a section per topic, its heading in the topic's color, each paragraph under its lead.
- **Sources:** each bullet and paragraph ends with its publishers and their icons, linking to the stories, which open in the reader; a story already read is gray. Under a paragraph, a flagged story's label shows as on its row ("Exploited · Patch available").

Display options apply as to an article, and Listen reads the edition. The reader's bar hides Read later and Mark as unread, as an edition is read whole rather than saved. The shared `edition.js` is also what audio.mjs times Listen by, so the block highlighted is the one being read.

## Newcomers

- **The welcome.** A first visit (nothing stored yet on this device, so no read-state cutoff) gets a welcome: what Upshot is, and rows for Essentials, the Weekly Upshot and Exploited, each opening its list. From 641px up it fills the empty reader pane in place of the mark. On a phone it's a full-screen sheet, a modal dialog with Start reading pinned at its foot; Start reading, `Esc` or a row closes it. It shows on every load until a story opens or the sheet is closed, then never again; the two share one flag (`welcome` in local storage), and a reader from before it never sees one. While it applies, it takes the pane over a list's line.
- **A list's line.** With Essentials, Exploited or the Weekly Upshot showing and nothing open, the empty pane names the list and says in a line what it holds. Every other list keeps the mark. On a phone, an ⓘ beside the list's name in the header shows the same line as a card at the top of the list, and closes again on each list.
- **About.** About Upshot, in the header menu, opens About in the reader at `/about`, as an edition opens: Back and history step through it, and the Worker names the page "About · Upshot", with its lede as the description. It says what Upshot does in three steps, has a tile per list (Essentials, the Weekly Upshot, Exploited, Tracked, Exposure and Read later) that opens it, and links the four feeds and the source on GitHub. The reader's bar hides Read later, Mark as unread, Share, Listen and Display options for it, and About is never marked read.

## Status

What an action did ("Added Siemens to Exposure", "Saved to Read later", "Tracking CVE-…") goes to a status line screen readers announce, and shows for 2.5 seconds as a small toast at the bottom, centered under the list on a desktop and above the toolbar on a phone. A menu's own announcements and copies that confirm in place (the CVE's copy button, Copy link) aren't shown again, nor is "Opened" with the title of a story, CVE or edition, which tells a screen reader what the reader pane now holds without reading all of it.

## Offline

A service worker, [`site/sw.js`](../../site/sw.js), keeps the site readable without a network, in the installed app or a browser tab. Offline, the list works from the last `data.json` the device fetched, with its headlines, summaries and upshots. Two sets of stories open with their full text: every story opened on this device, and everything in Read later. Nothing else is downloaded ahead for offline use. Any other story opens with its summary and upshot, as when the article can't be fetched.

The "Updated … ago" line at the foot of the list reads "Offline · updated 1h ago" while the browser is offline, or when `data.json` came from the worker's cache because the network failed. The late-build bar stays hidden then, since the line already explains why nothing is new. Sync, Listen's audio index and the article prefetch wait, and the `online` event brings them back, along with a check for a new build.

The worker answers only GET requests to the site itself:

- **Pages** (`/`, `/read/*`, `/cve/*`, `/week/*`) come from the network first. Each one is kept as the shell, which any page address falls back to offline.
- **Hashed scripts** (`?v=`) and the fonts come from the cache first, since their contents never change at an address. A script's new version replaces its old one in the cache.
- **`data.json`, `/cves/*.json`, `/weeks/*.json`, icons** and other files come from the network first, with the cache as the fallback. A source icon that was never kept shows blank offline.
- **Articles** (`/api/read`) come from the network first, and every answer that carries stored text is kept. The 300 most recently fetched are kept, plus every story in Read later, which is never evicted. The page sends the worker its saved addresses on load and with every change to Read later, and the worker fetches the text of any saved story still on the site that it doesn't have yet. An article that isn't kept gets the same answer as one without stored text, so the reader shows its card.
- **Never cached:** `/api/sync`, `/api/auth/*`, `/api/link`, `/stack-feed`, the audio bucket and anything that isn't a GET. The worker doesn't answer these.

On the first visit, the page has loaded before the worker takes over, so the page hands the worker the list of files it loaded, and the worker keeps them. The caches are named with the worker's version, and a new version deletes the old caches when it activates.

## Empty Read later

Read later, empty, says how to save (the bookmark, or S on a keyboard) and links to Essentials and Exploited. Tracked's empty state is under [CVE pages](#cve-pages).

## Exposure

**Exposure**, the last list under Security and always listed, collects the security stories about the vendors and products a reader runs. It watches names, any of which a story may match; exclusions, none of which it may; and filters, all of which must hold. Its list opens with the stack as a sentence of chips, each removing itself: "Cisco or Juniper but not Edge · exploited · with proof of concept". With filters and no names, it reads "All security stories" and narrows those.

**Matching**, in [`site/stack.js`](../../site/stack.js), which the page and the Worker's feed share:

- **Names:** a security story, or one flagged Exploited or Compromised, matches a name that is a whole word or phrase of its headline, or of a product one of its CVEs affects (`sys`, [Pipeline](pipeline.md#cve-pages)). A word in its summary or upshot doesn't count, since it's too often incidental ("PHP execution" in a WordPress plugin's flaw). Other topics never match, so release notes and engineering posts about the same software stay out. A name also matches its aliases from `stack-names.json` ("Citrix ADC" for "NetScaler ADC").
- **Filters:** Exploited (on CISA's list, rated active by CISA, or the story's own flag), Proof of concept, Ransomware, Trending, CVSS 9+ or 7+, and EPSS 50%, 10% or 1% and up, each holding for one of the story's CVEs. CVSS and EPSS take one threshold each.
- **Presets:** "Act now" (Exploited and CVSS 9+) and "Exploit likely" (Proof of concept and EPSS 10%+) add those filters in one pick, each replacing only a threshold of its own group.

**The field** opens a menu like the site's others. Before anything is typed, it lists the presets and the filters, each with a line on what it means ("On CISA's list or under attack"), then CVSS, EPSS, Vendors and Products to open; CVSS and EPSS list their thresholds with the chosen one marked, and picking it again removes it; Vendors and Products list every name with stories now first, most stories first, then the rest under "No stories now". The names are every vendor and product with an exploited flaw in CISA's catalog and the products the site's CVEs affect, merged by spelling; the catalog's list is fetched the first time the field opens, or at the start when the stack has names. Typed, the menu lists the names and filters containing it, those starting with it first and a name before a filter ("trend" is Trend Micro before Trending), the best one chosen so Enter takes it, then rows to add the words as typed and to exclude them. A row is picked on a click or tap, never when a finger starts to scroll the menu. Every count is the stories picking that row would list, by the same rule as the list, so a count is what picking it shows. Esc clears what's typed and closes the menu. A pick or a removal closes it too, leaving the field empty and focused; a click on the field, typing or the arrow keys open it again, at its top. Pasting a list (names between line breaks, commas or semicolons) adds them all, each spelled as the menu has it. Exposure holds 50 names and 50 exclusions of up to 80 characters, and says when one doesn't fit. With nothing set, three vendors are offered to add in one tap, drawn at random from the twelve with the most security stories about them directly (not only through a component they ship), once per visit and again when new stories arrive.

**Adding from elsewhere:** a CVE page's affected systems each have **Add**, which adds the product, and the story menu's "…" offers "Add *vendor* to Exposure" for the story's own vendor: of its CVEs' vendors, the one its headline or a CVE's name says, so a vendor shipping another's component isn't offered for it.

- **Through components:** a story that every name reaches only through another vendor's software ("RUGGEDCOM APE1808 via PHP") is listed after the direct matches, under "Through components", with a line saying so when nothing matches directly, and gets no crosshair in other lists.
- **Rows:** a story that matches a name directly shows a crosshair beside its age in every list, or only the shield when it also names a tracked CVE; filters alone mark nothing, since every exploited story would carry one. In Exposure, when its headline doesn't name what matched, the product its CVE affects follows, short: without the vendor the reader named, and up to the model family ("Affects Chromium", "Affects SIMATIC S7-1500" for a SIMATIC S7-1500 CPU 1518-4 PN/DP MFP, its full name on hover), with the software it carries when the flaw is another vendor's ("Affects RUGGEDCOM APE1808 via PHP"); the feed gives the full name; and "Now exploited" or "Exploit code out" when CISA listed its flaw, or exploit code first appeared, after the story and in the last week.
- **Reader:** its flag line says "in Exposure", after the Exploited label when there is one.
- **CVE pages:** an "In Exposure" label, and the matching products are listed first in Affected systems and marked "In Exposure", by the same names, aliases and exclusions as the stories; the others have Add.
- **Feed:** "Copy feed link" under the field copies `/stack-feed?t=…&t=…&x=…&s=…` (each name, exclusion and filter its own parameter, so a name with a comma stays one), an RSS feed of the stories that fit, which the Worker filters from `data.json` with the same rule, each item saying what it affects when its headline doesn't name the match. The stack is the address, so nothing is stored for it; the Worker keeps each answer at the edge for 15 minutes, under the stack as read, and turns away an address over 8 KB.

The stack is kept on this device and syncs as a whole, the newest edit winning ([Sync](sync.md)).

## Typography

Articles are set in Domaine by default: Domaine Text for the article and Domaine Display for its headline. Everything else is in Söhne, Upshot's own, including the upshot and the date line whatever the article's typeface.

**Typeface** in Display options offers six, after Feedbin's: System, Atkinson Hyperlegible Next and Söhne in sans; System Serif, Literata and Domaine in serif. Each name is set in its own face, and those fonts download only when the menu first shows them. Every typeface but Söhne is brought to Domaine's x-height (0.505em), so a text size reads the same in each: Domaine with `size-adjust`, the rest with `font-size-adjust`, which also reaches the system's fonts. Söhne keeps the page's tuning, since at that x-height it reads small. Picking a typeface changes the open article in place, holding the paragraph in view.

Domaine and Söhne are licensed, and Literata and Atkinson are open (SIL Open Font License). All four live in a private R2 bucket, `upshot-fonts`, and the Worker serves them from `/fonts/licensed/`, so no font request leaves the site. The page preloads the two Söhne weights its first screen draws, Buch for text and Kräftig for story titles; the rest load as they're needed. When the first story opens, the page fetches the chosen typeface's fonts once and hands them to the sandboxed reader frame as `data:` URLs, so articles don't download fonts again; a visit that opens nothing never downloads them, and only the typeface in use is fetched. Literata and Atkinson come in two subsets: latin, handed over with the rest, and latin-ext, left for the browser to fetch only for an article with one of its letters. That first story waits briefly for them, so it doesn't draw in a fallback font first. Without the bucket, as in a fork, the site uses system fonts; [Configuration](../setup/configuration.md) covers adding them.

The article column is 35.5em wide, about 70 characters a line at every text size, and stays that wide in full screen unless fluid width is on.
