# Gap-analysis follow-up (2026-12-09)

Plan: ~/.claude/plans/lucky-wandering-feigenbaum.md. Issues #331–#339, plus #304.

## Wave 1 (parallel, disjoint files)
- [x] #331 scoring (PR #344; narrowed launch rule, 14 drop / 6 rise over 2×2 replay, signed off) prompt + skip unreadable link kinds + drop Meta Newsroom (build.py, feeds.opml); replay sign-off first
- [x] #334 staleness (PR #340) check workflow (new watch.yml, hosting.md)
- [x] #338 newcomer mocks (signed off with 4 fixes; build in progress) (About, first-visit welcome, intro lines); sign-off first

## Wave 2 (after #331; build.py conflicts)
- [x] #332 content (PR #342, plus essentials deadline rule) polish (typeset, CVE brief prompt, essentials 12 candidates)
- [x] #333 upshots (PR #345) from CVE facts for blocked publishers
- [x] #336 audio (PR #341) pins, pytest pin, MAX_WRITES 40
- [x] #339 site (PR #343) fixes

## Wave 3
- [ ] #335 smoke flakes (PR #347 merged; issue stays open: the key-press hang's cause is only inferred, and the 2026-12-10 test_full_screen_reader failure didn't reproduce)
- [x] #337a data.mjs + dual write → user: Workers Builds build command + exclude data branch → #337b switch + docs
- [x] #338 build after mock sign-off (colophon About, welcome, list panes)
- [x] #304 offline (PR #351)

## Merge order (owner merges at the end; rebase each onto main before merging)
1. #347 smoke flakes (first, so later CI runs are steadier)
2. #340 Watch; #341 dependency pins
3. #342 content polish, then #345 (stacked on #342; retarget to main after #342 merges)
4. #344 scoring (build.py; rebase after #342)
5. #343 site fixes
6. #349 newcomers (mark ready; rebase after #343: app.js, index.html, _headers, hashes)
7. #351 offline (rebase after #343 and #349: _headers, app.js)
8. #348 data ref part 1 → wait for one hourly Build to create refs/data/latest (`git ls-remote origin refs/data/latest`)
   → owner sets Workers Builds build command `node data.mjs` → check the #350 Workers Builds failure in the dashboard
   → rebase #350 onto main, mark ready, CI green → merge #350
9. After all: run Watch with max_minutes=1 once (expect a failure email), check Workers Builds deploys after each merge

# Read later outlives the site (#305), 2026-12-08

A save carries a card (title, publisher, summary, upshot, published, category) so it survives the story leaving
data.json (90 days) and its KV text (100). Card ≈ 0.8 KB (max 1 KB on current data). Two PRs, sync first and deployed.

## PR 1: sync format (sync/), #326
- [x] save row `[saved, when, card?]`; card only with saved = 1; keys t,p,s,u,d,c; strings, u string list; ≤ 2 KB JSON
- [x] `later.card TEXT`: in #schema, plus a migration for readers stored before it
- [x] a re-save without a card (an older page) keeps the stored card; an unsave clears it
- [x] carded saves never expire by KEEP; cap (500) drops unsaves and cardless rows first; #arm ignores carded saves
- [x] tests (validLater), sync.md

## PR 2: site (after PR 1 deploys), #327 (draft, stacked on #326)
- [x] save writes the card; saved stories still on the site without one get one (backfill) and are sent
- [x] carded saves aren't pruned locally; Read later lists them from the card when gone from data.json
- [x] reader for a gone story: the card and a link to the original
- [x] sync batch: few enough carded saves per request to stay under MAX_BODY (128 KB)
- [x] smoke tests, site.md

## Review (2026-12-08)
- node 111, pytest 164, smoke 211 (three runs in a row; one earlier failure, cause inferred: location.href test keys)
- Independent review: no P1; fixed P2 cap eviction, P3 missing later table, P3 unsent removal pruned, P4 UTF-8 sizing,
  P4 old slug links; left P4 prune walk past the cap
- Merge order: #326, wait for Deploy sync, then #327

# The Weekly Upshot (#309), 2026-12-07

Branch feat/weekly-upshot from origin/main. The mock (mock/weekly-upshot, uncommitted) is the visual reference; the design
is settled (see #309). Prompt reference: /tmp/week/prompt.txt + proto.py.

## Contract (fixed first; everything else builds on it)
- data.json `editions`: newest first, `[{week, end, url, headline, stories, minutes, lead}]` (`url` = SITE_URL/week/<monday>,
  the edition's id for read state, sync and the audio key; `lead` = first bullet)
- site/weeks/<monday>.json: `{week, end, url, headline, image?: {src, story}, upshot: [{text, cites}],
  sections: [{key, paragraphs: [{lead, text, cites}]}], refs: {url: [publisher, title]}, words}`

## Review (2026-12-08)
- pytest 158, node 101, smoke 208/208 locally; CI smoke, voice, Workers Builds pass
- Review rounds: 2 P2 + 12 P3 fixed; final pass clean; P4s listed in the PR
- Real-data run: Nos. 1 and 2 written, images judged (Drupal screenshot, WhatsApp art)

## Sequence
1. [x] Build (editions.py + build.py hook), tests
   - due: the last 2 complete Mon–Sun weeks without an edition, written at the first build at/after Monday 5 AM ET
   - write: prompt (headline, upshot, sections with leads), grounded per sentence (cves.grounded), cites checked against the week
   - image: og:image of cited stories (upshot first), safe fetch; skip images reused across the week's stories; Haiku
     rates specific / topical / generic (stream-json image input); best non-generic leads; none: no image
   - prune with stories (90 days); weekly.xml (whole edition per item)
2. [x] site/edition.js: shared renderer (page + audio.mjs), `.unsaid` marks what Listen skips (citations, flags, captions)
3. In parallel after 2:
   - [x] Site (me): sidebar entry under All, list rows, openEdition (masthead, headline, date line, image with load check,
         upshot, sections), read state via the edition url, hide Read later / Mark unread on editions, g w, /week/ routing,
         tab title, RSS menu row + link rel, relay skips .unsaid, image load check
   - [x] Worker: /week/<monday> serves the page named for the edition
   - [x] Audio (subagent): audio.py voices editions; audio.mjs blocks from edition.js; tests
4. [x] Docs: pipeline.md, site.md, README features
5. [x] Tests: pytest, node, smoke against a fresh server; review agents loop until no P1–P3
      Round 1: 2 P2 + 9 P3 fixed (share, race, focus, g w in frame, S, history, gone sources, search scope; missing file,
      retry cap, numbering, image address). Deferred P4: essentials flag uses the rolling window; Space/next-unread and the
      phone's swipe-back skip editions; reopening the open edition redraws it.
6. [x] PR #310 (all checks pass)

# Polish pass (2026-12-07), from three audits: layout/scroll/focus, visuals, navigation/keyboard/copy

Branch: on top of feat/tracked-expand-starters (PR #299), with the four signed-off mocks (last-visit line, CVE status on
rows, Exposure first in Exploited, g t / g x).

## Scroll and focus
- [x] List switch starts at the top; Back/Forward restores each list's scroll (desktop #col and phone document)
- [x] Reader text size, fluid width, full screen keep the reading position (as typeface does)
- [x] "…" menu flips up when there's no room below (desktop and phone)
- [x] Phone: back into the same list keeps its place
- [x] Rows don't change height when read (title weight)
- [x] Tracked Track: nothing jumps, focus kept
- [x] Exposure Try / first name: focus stays in the field
- [x] Hide read keeps a row in view; focus after closing the reader, Back, full screen goes to the story's row
- [x] Phone search drawer: no nudge, focus back to the search button
- [x] Track CVE button keeps its width

## Visual
- [x] Toast at the page level (was off-screen on phones), centered over the list on desktop
- [x] CVE IDs don't break at hyphens; separators stay with the item after them
- [x] "+N more" hides its preview row while open
- [x] Publisher name not truncated before the status label
- [x] One empty-state pattern; one section-heading style ("Through components", "Exploited now")
- [x] Pills: two sizes, matching hovers, 44px targets on phones; Affected systems' Add column aligned
- [x] Tracked cards match story rows (radius, weights, icon alignment, clamps)
- [x] Highlight events menu closes on scroll, site checkboxes; "·" not "•"; CVSS one decimal; shorter hints
- [x] text-wrap: pretty; "High" contrast; heading weights; Back row size

## Navigation, keyboard, copy
- [x] CVE pages: Shift+C full address, V opens NVD, S tracks
- [x] Search matches word starts
- [x] "story" not "article"; System serif; Mark read; Close reader tooltip; Track icon is the shield
- [x] Another tab's Read later / Tracked change re-renders the list
- [x] Exposure "Add" row counts the term itself; submenus by ArrowRight/Left, Esc up a level, first option highlighted
- [ ] Back closes search; unknown CVE and expired story links say so; Read disabled on Tracked (phone)
- [x] Display menu closes when the article changes; tab title names the story or CVE
- [x] A way to Tab from the list to the reader
- [ ] Copy: CISA naming, Tracked intro, Exposure limit message, zero states, "322 vendors"
- [ ] Build: CVE names without a doubled vendor; "CISA: no exploitation confirmed" wording; upshots in American dates with curly apostrophes

## Ask the user
- Tablet widths (641–1023 px): no visible way to the sidebar or search
- "Signal" → "filter" in Exposure
- [x] CVE page heading hierarchy (h3s outrank h2s): brief and NVD headings are h2 (issue #339)
- Phone home: a search button
- One dialog style for shortcuts, sync and search
