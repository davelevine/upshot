# Lessons

## 2026-11-11 — Borrowed UI patterns need their counterweights

**Mistake:** Ported Feedbin's bottom toolbar for Mark all as read, but Upshot has none of Feedbin's other toolbar buttons (Edit, Add), so it became a single button stranded at the end of an otherwise empty bar. The screenshots were checked against the reference ("Read is on the right, like Feedbin") instead of judged on their own, and the result was called right.

**Rules:**
- When adopting a pattern from another app, list what made it work there (neighboring controls, balance, density). If Upshot lacks those, adapt the pattern; don't copy its placement.
- Judge screenshots as a designer seeing them cold: does every element earn its space, and does any control look orphaned? Matching the reference is not the bar.
- When an option has a known weakness (here, "Upshot has no Edit"), resolve it in the design before building, rather than leaving it in the option's fine print.
- Before saying a UI looks good, name at least one weakness. If none comes to mind, look again.

## 2026-11-11 — Research conventions before offering options

**Mistake:** After the bottom toolbar was rejected, three new placements were offered from first principles (beside search, in the ⋯ menu, at the list's end), none of them grounded in what feed readers actually do. All three were rejected.

**Rules:**
- For any UI placement question, survey how several established apps in the category solve it first, and cite them. Offer options only from that evidence, and say which apps each one follows.
- One reference app (Feedbin) is not a convention. Look for where most apps agree, and why.

## 2026-11-11 — Ad-block cosmetic lists hide controls by name

**Mistake:** The phone toolbar's Top button was named `aria-label="Back to top"`. Fanboy's Annoyance list (used by Brave and uBlock) has a generic `##[aria-label="Back to top"]` rule, so the button vanished on the user's phone while passing in plain Chromium. The share menu had already hit the same class of bug (`.share-wrap`).

**Rules:**
- Before shipping a new control, check its id, class, aria-label and title against EasyList and Fanboy's Annoyance list (download them and grep the `##` generic rules). Avoid names like back-to-top, share, social, banner, sticky, newsletter, cookie.
- Add a smoke assertion that none of the known hiding selectors match, as in `test_back_to_top_survives_annoyance_lists`.

## 2026-11-12 — Measure against complete references, and ask what a screenshot shows

**Mistake:** Matched the sidebar toolbar to a Feedbin screenshot that was cropped at the bottom, then reported a half-pixel match. When the user said the buttons still looked low, assumed their screenshot was of production rather than the PR preview they were testing, and compared their capture against a local render made a different way.

**Rules:**
- Before measuring against a reference screenshot, check it runs to the window's edges (look for the edge or border row); if it's cropped, say so and ask for a full one.
- Only compare like with like: two of the user's captures with each other, or two of mine. Don't mix a user capture with a local render.
- When the user sends a screenshot of their own testing, don't guess its source; ask if it isn't stated.

## 2026-11-12 — Stage exact paths, never a directory, when local data is modified

**Mistake:** For the Tailscale preview, `site/data.json` was edited locally to simulate flagged stories. A later `git add site` swept that file into a feature commit, which was pushed. The safe fix (a commit restoring the file) left the fake data in the branch's history. Separately, test servers were twice started with `&` instead of as tracked background tasks, which the memory notes already forbid.

**Rules:**
- Stage files by exact path (`git add site/app.js site/index.html`), never a directory, whenever anything is modified for a preview or experiment.
- Run `git diff --cached --stat` before every commit and check that every file is meant to be there; `site/data.json`, `state.json` and `site/rss.xml` belong to the build, never to a feature commit.
- Keep preview-only data outside the repo (serve a patched copy, or route it in the browser) rather than editing tracked files.
- Start `wrangler dev` only with `run_in_background`, never `&`.

## 2026-11-12 — A new rule must not quietly override a preference the user already stated

**Mistake:** The user asked for the Exploited label to look the same in every section. Later, a general "no list repeats its own name" rule (which the user approved) was applied to the Exploited list too, dropping the word there, so the same story read differently in All and in Exploited. The user had to point out the inconsistency again.

**Rules:**
- Before applying a new general rule, check it against preferences the user stated earlier in the work. Where they conflict, name the conflict and ask; don't let the newer rule win silently.
- After a UI change, compare the same item across every view it appears in (All, each topic, each special list), not just the view being changed.

## 2026-11-12 — Evaluate every path a record can take, not just the new-arrival one

**Mistake:** The Exploited flag's remedy was evaluated only for stories as they arrive (scored, then summarized). Stories flagged later, by a CISA listing after publication, which was every flag on the first live build, never went through either check, so they showed no remedy even when their own upshot named the patch. The user caught it on the live site.

**Rules:**
- For any per-record state, list every way a record can reach it (on arrival, on a later build, by a backfill, via another record) and check that each path fills every field, before calling the evaluation done.
- After a feature ships, look at its first real output on the live site, not only at the dry runs.

## 2026-11-12 — A screenshot must show what it claims: check the selection is in view

**Mistake:** The README composites opened the Barracuda story in the reader while the list was scrolled to the top. The story was row 31, two days old, so the composite showed an open story with no matching row in the list. The capture script printed "story is row 31" and it was ignored; the user caught it after the PR merged. The earlier composites had the same gap.

**Rules:**
- In any screenshot with a selection (an open story, a highlighted row), check that the selected item is visible and highlighted in the shot, not just open in the reader.
- Read every number a capture script prints and ask what it implies for the image; "row 31" in a 900px window means off-screen.
- When choosing the story, weigh what it shows (its picture, its label) over how near the top it sits: the user chose Barracuda, scrolled to row 32, over a weaker story at row 2.

## 2026-11-12 — Check a PR is still open before pushing more work to it

**Mistake:** The user merged #148 while follow-up commits (the Barracuda composites they had just chosen, and a lessons fix) were still being made. Those were pushed to #148's branch after the merge, so they missed `main` and needed a second PR (#149).

**Rules:**
- Before every push to an existing PR branch, run `gh pr view <n> --json state` and push only if it's `OPEN`; if it merged, branch from `origin/main` and open a new PR.
- After the user says a PR merged, check with `git merge-base --is-ancestor` that every commit meant for it is on `main`.

## 2026-11-13 — Loading placeholders must not flash on a normal load

**Mistake:** Added skeleton rows to the sidebar so it wouldn't sit blank while `data.json` loaded. On a real refresh the stories arrive in about 60ms, so the placeholders (the new ones, and the list's existing ones) only flashed for a few frames. The user saw it on the first refresh of the preview. The probes that "showed" the loading state had held `data.json` back on purpose, so they never showed what an ordinary refresh looks like.

**Rules:**
- Before adding loading UI, time a normal refresh (`performance.getEntriesByName`) and count the frames the loading state is visible on an unthrottled load. If it's a flash, hold it back (`.skeleton`'s 400ms delayed fade-in) or don't add it.
- Screenshots of a forced slow or failed load prove the state looks right, not that it's welcome; check the fast path too.

## 2026-11-13 — A font check in headless Chromium doesn't show what the user's browser renders

**Mistake:** Swapped the reader font to Mercury Text and reported it working because headless Chromium loaded the faces and the screenshot looked right. In the user's browser the article still rendered in a fallback serif (with ligatures that Mercury's files don't contain). Only Chromium had been checked, and the screenshot was never compared with a sample of the font itself.

**Rules:**
- For a font change, say which engine was checked. If Safari/WebKit or Firefox can't run here, say so instead of reporting the change as working.
- Check the glyphs against the font file, not just `document.fonts`: look for a feature the font lacks (ligatures, oldstyle numerals) or a distinctive letterform, so a fallback can't pass as the real face.

## 2026-11-13 — Walk the whole journey across devices before calling a flow done

**Mistake:** Device sync first paired by a capability link. It was checked for security and tested in two browser contexts on one machine, where moving the link was free. On real hardware the user found Copy did nothing (no clipboard on a plain-HTTP preview), there was no easy way to get the link to another machine, and Join left the sheet open. Pairing was rebuilt around short codes, after TV sign-in (RFC 8628).

**Rules:**
- For any flow that spans devices or apps, write out each step a person takes on each device, including how data physically moves between them, before building. A step like "open this link on your other device" needs its own answer.
- Survey how established products solve the interaction (here: TV activation codes, Signal/WhatsApp QR, Brave Sync codes) before choosing a mechanism, not only how to make it secure.
- Test where the user will test: the plain-HTTP Tailscale preview disables the clipboard and share sheet, so anything depending on them needs a fallback or must not depend on them.
- A completed action closes its sheet and leaves visible evidence (the list updating), unless there's a reason to stay.

## 2026-11-13 — Check a store's consistency before building read-modify-write on it

**Mistake:** The sync prototype read a reader's state from KV, merged, and wrote it back. KV is eventually consistent across locations (up to a minute), so two devices syncing through different locations could overwrite each other, and the losing device never resent its changes. Tests ran against a local, fully consistent KV and passed. The user's sense that it "didn't feel robust" was what prompted a closer look.

**Rules:**
- Before any get → change → put, write down the store's consistency and concurrency guarantees, and what happens when two writers interleave. If it's eventually consistent or has no compare-and-set, use a store that serializes writes (a Durable Object, D1) instead.
- A local emulator is usually more consistent than production; a test passing locally says nothing about cross-location races. Name that gap in the test or PR rather than implying coverage.
- When a user says a design feels fragile without naming why, list every caveat accumulated so far; a growing list of patches is the signal to revisit the foundation.

## 2026-11-13 — Judge a sign-in prompt as a wary stranger, and give it one shape

**Mistake:** The first passkey sheet asked "Create a passkey or Sign in?" before saying what either was for, listed Face ID, Touch ID and Windows Hello by name, and said "No password or email" without saying what Upshot keeps. The user said they'd avoid it on any site. The rewrite then mixed three alignments in one box (left text, right-floated button, centered footer), which the user also rejected.

**Rules:**
- Before showing any sign-in, permission or data prompt, read it as someone who has never seen the site: what do I get, what do they keep, what am I agreeing to? Answer those before asking for a decision. Check copy against established guidance (FIDO Alliance, Google's passkey UX) rather than writing from first principles.
- Don't name biometrics or brands; say what it's like ("the way you unlock your device"), or let the system sheet explain it.
- First use gets the primary action; returning use is secondary. Never make "Sign in" primary for someone with no account.
- One alignment per sheet. For a choice of actions, stack full-width buttons with the main one first, and put small print under them.

## 2026-11-13 — Don't build on an ecosystem assumption the user's own setup breaks

**Mistake:** Passkey sync assumed one password manager would carry the passkey to every device. The user's Mac (Zen) saved it in the Mac's own store, their phone uses Bitwarden, and neither could reach the other: Sign in found nothing, and Add a passkey couldn't offer Bitwarden. Mixed managers are common, and the design had no path for them.

**Rules:**
- For any flow that depends on a platform feature crossing devices (passkey sync, iCloud, Google accounts), list the common mixes (Apple + Windows, Bitwarden/1Password + a built-in store, a device-bound key) and give each a path before shipping. Passwordless designs need an approve-from-a-signed-in-device route.
- Ask what the user actually uses (browser, OS, password manager) before testing a cross-device feature on their devices, and check the design against that first.
- When a rate limit covers an endpoint the UI polls, the UI will lock the person out. Rate-limit only what can be guessed or spammed, and test the limit with the UI's real request pattern.

## 2026-11-13 — Follow the repo's documentation conventions over generic ones

**Mistake:** Wrote `docs/adr/0001-…` for the sync decision because the global CLAUDE.md says to propose ADRs. This repo has never had ADRs; its decisions live in `docs/architecture.md`. The user said so.

**Rules:**
- Before adding a new kind of document, check what the repo already does (here: architecture.md, setup.md, developing.md, PR descriptions; since 2026-11-14 the pages under `docs/architecture/` and `docs/setup/`, and `docs/development.md`). A generic instruction to write ADRs, design docs or changelogs doesn't apply where the project has its own place for that.
- Record rejected options and their reasons in the existing doc that describes the feature, stated as current reasons ("Durable Objects, not KV, because…"), not as a story of what was tried (see 2026-11-15).

## 2026-11-13 — One name for one idea, on every button

**Mistake:** Code-based sync described the same thing three ways: "Turn on sync", "Add a device" and "Use a code from another device". Each made sense alone, but together they hid that it's all one idea, a code made on one device and typed on another. The user asked for "Generate a sync code" and "Already have a sync code".

**Rules:**
- Name the core object once ("sync code") and use that exact noun on every button, heading, instruction and error that involves it.
- Label buttons by what the person does with that object, not by its side effects ("Generate a sync code", not "Turn on sync").
- Read the button labels on their own, in order: if they don't tell the whole story, rename them before adding explanation.

## 2026-11-13 — Leave the person where they can act next

**Mistake:** Removing this device, or deleting sync data, closed the sheet, so the person was dropped back on the page with no sign of what happened or what to do next. The user said the sheet shouldn't close. A "Done" button that navigated instead of closing had the opposite problem.

**Rules:**
- After an action that changes state but leaves more to do (stop syncing, delete), keep the sheet open on the view that comes next, with a short neutral line saying what happened. Close only when the task is finished (joining, Done).
- A button labeled Done closes; Back navigates. Check each button's label against what it does.
- When a status lives in a slot that another state can replace (the late bar replacing "Updated…"), show it in every variant of that slot.

## 2026-11-13 — Put a status where its subject is, not where there's room

**Mistake:** The sync indicator went beside "Updated 1h ago" because that slot already showed status. But that status is about new stories, and in the late bar the icon sat beside the refresh button: too small, and easy to read as part of the article updates. The user found it confusing. It moved to its own header button that opens the sync sheet.

**Rules:**
- Place an indicator beside the thing it reports on, or make it a control that opens that thing. Never next to a status or button about something else, however convenient the slot.
- An indicator should match the size of the controls around it.

## 2026-11-13 — Don't put "remove myself" in the same row style as "remove that"

**Mistake:** The device list gave this device the same **Remove** button as the others, listed first. Removing it made the whole list vanish, so the user believed both devices had gone, while the phone carried on alone. The server was right; the screen misled.

**Rules:**
- In any list of sessions, devices or members, mark the current one and keep its leave action separate and explicitly worded ("Stop syncing on this device"), as Signal, WhatsApp and Google do.
- After a destructive action, say what happened to everything else it touched ("your other devices keep syncing" / "it was the last one").
- When a user reports impossible-seeming behavior, check the server's actual state and reproduce each reading of their steps before changing anything.

## 2026-11-13 — Audit the whole feature before handing it over, not the latest fix

**Mistake:** Sync went back and forth for many rounds, each fixing what the user had just found. Every fix was checked on its own, and nothing checked the feature as a whole, so problems the user would have hit next (two tabs wiping marks, devices drifting on clock skew, cookies never renewed, a per-visitor request, lost focus) waited for them to find. When the user called it whack-a-mole, one audit (an independent code review plus a walk through every state) found fifteen.

**Rules:**
- Before presenting a feature with state across devices, tabs or time, audit it end to end: list every state and every transition; ask what happens with two tabs, offline, clock skew, a stale or expired session, a request that fails partway, and the first visit versus the hundredth.
- Get an independent read of the code (a fresh agent given only the code and the feature, not my conclusions) for anything non-trivial; it found what I'd stopped seeing.
- Review the UI as a set: lay every screen out on one contact sheet and read the wording and layout across them, not one screenshot at a time.
- Count the cost per visitor of anything that runs on page load, and check what it costs people who never use the feature.
- Any view that shows server state (a device list, a code waiting to be used) can go stale while it's open. Decide for each how it learns of changes made elsewhere (recheck while open, or on focus), and test it with the view left open while another device acts. Found only after the user hit it, two rounds after the audit.

## 2026-11-13 — Push changes; don't poll for them

**Mistake:** To keep an open sheet current I added polling (every 5 s on the device list, 3 s on a code, 15 min while visible), each poll two Durable Object calls. The user rightly saw it could burn through the free tier if left open, and that pushing on change is the better design. Cloudflare's Durable Objects hold WebSockets with a hibernation API built for exactly this.

**Rules:**
- When a screen needs to reflect changes made elsewhere, reach for the platform's push mechanism first (Durable Object WebSockets with hibernation, here), and poll only as a fallback.
- Before adding anything that repeats on a timer, work out its cost per hour left running, in a background tab, against the free tier, and say it.
- Close long-lived connections when the tab is hidden; reconnect and catch up once when it's shown.

## 2026-11-14 — Before handling an edge case, ask whether it needs to exist

**Mistake:** Each round of sync feedback added a mechanism: a message per reason sync stopped (four), a way out per situation (three, plus confirmations and single-device variants), an expiry alarm for unused codes, a branch for scanning while already syncing. Each was defensible alone; together the feature became something the user called too complex for what it does. Asked, they kept the core and cut all of those.

**Rules:**
- Climb the ponytail ladder before adding UI states: can an existing message, action or rule cover this case? One message for every way sync stops beat four precise ones.
- When a fix adds a branch, name the simpler behavior it replaces and ask whether that would do (e.g. "scanning always joins").
- Count a feature's states, not just its lines. If a sheet has more views than the task has steps, cut views.

## 2026-11-14 — A control should do what it looks like it does

**Mistake:** Asked whether the header's sync icon should trigger a sync, I recommended it keep opening the sheet, reasoning that sync already ran on every change so a "sync now" would have nothing to do. The user expected the convention: set sync up from the menu, then a sync button that syncs. Built that way (a tap syncs, every sync turns the arrows at least once round) it was clearly better, and the menu item was then renamed to fit (Sync your reading → Sync settings once on).

**Rules:**
- Weigh what users expect a familiar icon to do above whether the action is technically redundant. A redundant action that confirms "it's synced" still has value; a button that does something other than its icon suggests doesn't.
- When two entry points open the same place, treat that as a sign one of them should have a different job.
- When a control's job changes, check the labels around it still describe theirs.

## 2026-11-14 — Writing in Dave's voice means no stock AI phrasing

**Mistake:** The docs rewrite was meant to read in Dave's voice, but it leaned on stock phrases: "knobs" for settings, "crying wolf", "guardrail", "escape hatch", "That's really it", "That's the whole point, really", "the short version". The README was only lightly edited, so it still read in the old impersonal style, not his. The PR title also described the work as a rewrite "in the author's voice".

**Rules:**
- Name things plainly: settings, not knobs or levers; "how a wrong flag gets retracted", not an escape hatch. No idioms used as filler (crying wolf, heavy lifting, under the hood), and no throwaway closers ("That's really it", "the whole point, really", "In short").
- Before calling a voice pass done, grep the result for those phrases, and read it next to one of his posts (portfolio-v2 `secrets-at-deploy-time.md`). Voice comes from first person and his reasons, not from colorful wording.
- A voice pass covers every file in scope, including the README. Don't treat a file as finished just because it was already close.
- Never describe the work as being "in the author's voice" (or similar) in commits, PRs or docs. Describe what changed.

## 2026-11-14 — Docs aren't blog posts: borrow the voice, not the register

**Mistake:** After being asked for Dave's voice, the README and docs were written like his blog posts: hook openings ("the one kind of story you shouldn't have to go looking for"), asides ("which was a big part of the appeal for me", "I'd rather look at those myself") and chatty pointers ("If you'd like your own…"). He said the README read like a blog post, and that these are not blog posts.

**Rules:**
- In a README or reference doc, voice means plain words and his punctuation, not his blog's register. Lead with what the page covers, in one or two sentences. Use lists and numbered steps where the content is a list or a sequence.
- Use first person only for a decision and its reason (a design set aside, why the build does the parsing). Leave out feelings, preferences and hooks.
- A README is a summary that links to the docs: what it is, its features, how it works in a few steps, where to go next.

## 2026-11-14 — American English everywhere

**Mistake:** The docs, code comments and lessons had British spellings (colour, behaviour, centred, labelled, summarise). When "colour" turned up in the old docs, I took it as the house style and wrote "summarise" into the architecture diagram to match. The user stopped the work: nothing should use British English.

**Rules:**
- Write American English in every file: docs, comments, test names, commit messages, PR text and diagrams (color, behavior, center, labeled, canceled, summarize, license as a noun).
- A spelling already in the repo isn't a style guide. If it's British, fix it; don't copy it.
- Leave API names as they are: GitHub Actions' `cancelled()`, `aria-labelledby`, and quoted third-party text in test fixtures.

## 2026-11-14 — Match a reference's level of detail, not just its look

**Mistake:** Asked for more detail in the architecture diagram, and pointed at homelab-iac for reference, I copied homelab-iac's style but went to 19 boxes and 20 connections. Its diagrams are about 14 boxes and 10 connections, and its README says the scope is deliberately small. The user said it was now too much.

**Rules:**
- When given a reference, measure its density (boxes, connections, sublabel length, number of cards) and stay within it. "More detail" means more than the last version, up to the reference's level, not everything that exists.
- Before adding a box, ask whether a reader of the overview needs it. Leave secondary parts (deploy helpers, issue bots, storage details) to the pages that cover them.
- The reading order (left to right, top to bottom) must follow the flow. Put the real starting point first and run the main path as one straight spine; side inputs and services branch off it. The first version put CISA top-left, so it read as the start of everything.

## 2026-11-15 — Docs describe the current state only

**Mistake:** The rewritten docs kept passages of history: "I tried a cloud first" for the sync icon, "Söhne replaced Public Sans" and "as wide as Public Sans was", a one-time backfill that ran when the Exploited flag shipped, and a "Designs I set aside" section. The user said the docs should only discuss the current state.

**Rules:**
- Docs say what the system is and why, not how it got there. History lives in commits and PRs.
- Keep a reason only if it explains the current design, and state it in the present tense ("Sync codes, not passkeys, because…"). Drop it if it only explains a past choice.
- Before handing over docs, grep for history wording: tried, first, replaced, was, were, used to, shipped, before, set aside, as before.

## 2026-11-15 — Each fact lives on one page

**Mistake:** After the docs were cut down, they still said the same things in several places: the diagram's own README repeated the overview, the README and getting-started both stated the cost, the overview re-described what each page opens with, the pipeline repeated the configuration table's score bars, and page openings ("This page covers…") repeated the index. A keyword check by topic missed most of it.

**Rules:**
- Give each fact one owner page. Anywhere else, link to it; don't summarize it again.
- An index lists topics, and a page doesn't announce its own contents. Overview and summary pages point; they don't re-explain.
- Check for repetition at the sentence level, not by topic keywords: run `/tmp/docscheck/repeats.py` (sentences on different pages sharing a six-word run) and resolve every hit or confirm it's a coincidence.
- Before adding a new doc file, ask whether its content already has an owner page.
- **Amended the same day: don't over-apply this.** The next pass removed orientation along with the copies: the README lost "How it works" and its prerequisites, pages lost their introductions, the index became keyword fragments, and the user said the docs got worse. The rule is about **specifics** (values, limits, schedules, commands, file layouts), which drift when copied. **Orientation repeats on purpose**, shorter at each level: the README summarizes in a few sentences, the overview in a paragraph per piece, and the page has the detail. Every page opens with a sentence or two on what it's for, and a how-to lists its own prerequisites (Diátaxis, the Google developer documentation style guide, standard README sections).
- When the user gives a rule, apply it with judgment against established practice, and say where the line falls before applying it everywhere.

## 2026-11-15 — Docs cover the project, not the tools around it

**Mistake:** `development.md` carried a section on regenerating the architecture diagram with Archify: render HTML, export an SVG, lock it to dark. The user pointed out it has nothing to do with Upshot itself.

**Rules:**
- Document how the project works and how to run or change it. A third-party tool's workflow (diagram generators, editors, formatters) doesn't belong in the docs; the committed source file is enough.
- Before adding a section, ask whether a reader working on the project would need it, or only someone repeating a task I just did.

## 2026-11-16 — Trace the real path before blaming a component

**Mistake:** Asked whether an upshot could come from the excerpt, I said Hacker News stories have no reader text because hnrss carries only the link and points. The user asked whether hnrss really stops the reader, and it doesn't: the reader fetches the linked article itself, and 13 of 18 HN stories had reader text. I had also offered a local "The reader view isn't ready yet" screenshot as evidence about the live site, when the local article store is simply empty.

**Rules:**
- Before saying why something fails, trace where its input really comes from (here, `extract.mjs` fetches the article URL; the feed only supplies the excerpt) and check the data (`minutes > 0` per publisher) instead of reasoning from one example.
- A local `wrangler dev` has an empty article store, so its reader says nothing about production. Don't use it as evidence for how a live story behaves.
- When asked "it used to work", look for the record before answering, and say plainly when the repo has none.

## 2026-11-16 — Reproduce the screen the user describes before explaining it

**Mistake:** The user said the sync icon looked crossed out with search open on a phone. The slash matched the sync error icon, so I explained it as a failed sync during a preview reload and offered an automatic retry. The user said it happened every time search opened. It wasn't sync at all: on phones the search panel's close ✕ is fixed at `right: 64px` to cover the search icon, and with sync on the sync button takes that slot, so the ✕ was drawn over the sync arrows.

**Rules:**
- When the user reports how something looks, reproduce that exact screen (same width, same state, same steps) before offering a cause. A matching icon in the code isn't evidence that it's the one on screen.
- When a report names a trigger ("when search opens"), test that trigger first; a cause that ignores it is probably wrong.
- Anything positioned to cover another control (`position: fixed` at a set offset) must be checked with every optional neighbor present: sync on and off, the reader open and closed.

## 2026-11-16 — Copy the reference UI's structure, not just its idea

**Mistake:** Asked to move reader buttons into a submenu "like Feedbin's", I built a short list (four A's, then "Dark mode" and "Full screen" rows) from a text description of Feedbin's features. The user said it wasn't the answer and sent a screenshot: Feedbin's Format panel has headed sections (Theme as swatches, a Smaller/Larger pair, Display with switches showing their shortcut), and the Format button sits last in the bar.

**Rules:**
- When the user names another product's UI as the model, get a look at that UI (ask for a screenshot if there isn't one) before building, and match its structure: sections, headings, control types, order, placement.
- Say which parts of the model are left out and why (here, Typeface and extra themes), rather than quietly building a smaller version.
- **Amended the same day:** the literal copy was rejected too ("way too literal like Feedbin"). The model sets what the menu holds and roughly where it goes; the look comes from Upshot's own components (here, the Share menu's rows). When a request names a model but the taste is unclear, offer two or three concrete directions with previews before building, not after two misses.
- When the user's words don't match what the code shows ("the sync button in the article view" when the phone reader has none), reproduce it with the user's state (sync on, phone width) and state the reading taken: here it was the story list's header.

## 2026-11-16 — Reproduce at the user's sizes, and get the recording early

**Mistake:** The user reported that full screen made the story slide into place. I reproduced at 1440px, where the reader pane is 759px wide, saw nothing, and built a fix for a guessed cause (a cross-process frame showing its old layout). It changed the symptom from "slides right" to "drops down". Their screen recording showed a pane under 600px: the article frame's phone padding (18px sides, 24px top) changes at 600px, and the `transition` I had put on `main`'s padding, meant for fluid width, animated that change on every resize.

**Rules:**
- When a visual bug doesn't reproduce, ask for a screen recording (or the window size and settings) before guessing a cause. Measure the panes in the recording first.
- Test layout changes across breakpoints, including the article frame's own (600px) and the page's (640, 1024, 1280, 1440), not only at one desktop width.
- Scope transitions to the change that should animate (a class set for that change), not to the element: a transition on a property that media queries also change animates every resize.
- A `.mov` from macOS can't be decoded by Playwright's ffmpeg; an H.264 `.mp4` plays in Playwright's Chromium, and frames come from seeking the `<video>` and taking screenshots (a `file://` canvas is tainted).

## 2026-11-18 — Don't make a link change where it goes with the view

**Mistake:** Asked how the UI would offer per-section RSS feeds, I proposed making the menu's one "RSS feed" link follow the current list (Essentials feed on Essentials, the full feed elsewhere). The user said that isn't intuitive and asked for an "RSS feeds" item with a submenu that lists each feed.

**Rules:**
- A control whose target silently depends on the view state is hidden behavior. When there are several destinations, list them all where they can be seen (a submenu, a list), each with its own name.
- Prefer the familiar pattern (a submenu of choices) over a clever one that saves a menu row.
- **Amended the same day:** asked for "hover and a submenu appears", I built a flyout. The menu sits at the screen's right edge, so the flyout opened to the left while its arrow pointed right, and the user asked for a click that opens the list under the row instead. Before building a submenu, check where it can open from the menu's position and whether the arrow matches; when the literal request leads somewhere awkward, say so and show the in-place option first.

## 2026-11-18 — Research practice before citing it, and trace a late item to its source

**Mistake:** Asked how other readers order stories that arrive late, I answered from memory ("Feedbin sorts by publish date", "Miniflux lets you choose") and recommended from that. The user asked for real homework, and asked why the story took a day, which I hadn't checked. The feed's own history answered it: the community scraper (Olshansk/rss-feeds) didn't add the story until 18:36 UTC, and Upshot took it on the next build.

**Rules:**
- When asked what's standard, search and cite sources before answering; name the products whose behavior couldn't be confirmed instead of filling in from memory.
- When something shows up late, find when it first appeared upstream (the feed's git history, its `lastBuildDate`) before explaining or redesigning around it.
- **Amended the same day:** the user picked arrival order and arrival-age stamps from a text preview, then rejected the built version on sight ("feels so odd"). For a change to how the main list looks or orders, put it in the preview on real data before writing tests and docs, and show that before asking for a final choice.

## 2026-11-19 — Look for the infrastructure code before handing over dashboard steps

**Mistake:** Wrangler's login couldn't manage R2 or the zone, so I wrote out eight Cloudflare dashboard steps for the audio bucket (bucket, domain, lifecycle, CORS, WAF and cache rules, billing alert, token scope). The user pointed out that `homelab-iac` manages Cloudflare as OpenTofu, and its rulesets own their phases, so dashboard rules would have been reverted on the next apply. Writing the setup as code there also found what the dashboard steps missed: the zone's generated WAF rules challenge non-US visitors on any host not skipped, which would have silently stopped `<audio>` outside the US.

**Rules:**
- Before giving the user manual steps for a cloud service, search their other repos (`~/downloads/github/`) for infrastructure code that manages it, and ask if none turns up. Change the code, not the dashboard.
- When adding a host to a zone, read the zone's existing WAF, cache and redirect rules for what they'll do to it, not just the rules being added.

**Also this day, unprompted:** I told the user the audio backfill would take "a few hours" without multiplying it out; it was about 16 runner-hours, and I corrected it after the run had started. A duration or cost estimate is arithmetic on real data (`data.json`, measured rates), done before it's stated, never a feel.

## 2026-11-20: "Fix the way it looks" meant one detail, not a redesign

Asked to fix how "1 unpatched" looked in the sidebar, I guessed and restyled it twice (a filled red pill, then a count-only badge) before the user said only the gap between the number and the word was wrong.

**Rules:**
- On a vague visual complaint, zoom into the user's screenshot first and name the specific defect before changing anything. If more than one reading fits, ask which one they mean instead of redesigning.
- Check typography claims against the real font file (fontTools, HarfBuzz) before writing CSS based on them.

## 2026-11-20: Find every consumer of a credential before suggesting a rotation, and check the deploy after a merge

**Mistake:** While moving secrets into the GitHub `production` environment, I suggested rolling `CF_API_TOKEN` without checking what else used it. Workers Builds deployed the site with the same token, so every deploy and PR preview failed from 18:40 UTC and the live site stayed on the 17:27 build for over two hours. I said the merges were done after checking only Actions, not the `Workers Builds: upshot` check, and the user found the failures. A second roll, and a Cloudflare value put into `GITHUB_DISPATCH_TOKEN` (a GitHub PAT), made it worse before Workers Builds got a token of its own.

**Rules:**
- Before suggesting that a token be rolled or deleted, list everything that holds a copy of it (GitHub secrets, Workers Builds' build token, Worker secrets) and say which will break. Prefer one token per consumer.
- When a fix involves several credentials, give a table of each one: what it is, where it lives, and which service issues it.
- After a merge or a credential change, confirm the deploy: the `Workers Builds: upshot` check on `main` and the live `upshot.me/data.json` `generated_at`. Green Actions don't mean the site deployed.
- After opening a PR, check its CI before reporting the work as done.
- Before deleting a token that looks unused, find out what holds its value. "No trigger uses it" isn't enough: on the same day I deleted three Workers Builds build tokens that no trigger referenced, and one held the value GitHub's `CF_API_TOKEN` used, so the next build got `KV 401`. Cloudflare's "last used" time on each token shows which one a consumer really uses.
- When a credential starts failing after a change, first check which token the consumer is actually using ("last used" times, the token behind each secret) before changing permissions. I took that 401 for a scoping problem and trimmed a token nothing used.
- Workers Builds copies **Previews Base** into each branch's own trigger on its first build, so changing Previews Base doesn't fix a branch that already exists; that branch's trigger has to be updated (or the branch rebuilt fresh).
- Give every time in Eastern (EST/EDT) with AM/PM, never UTC.

## 2026-11-21 — Read the reference's code before saying how it behaves

**Mistake:** Shown a screenshot of Feedbin's mobile search, I said Feedbin dims the list behind the search drawer and offered that as the answer to the list looking tappable. Feedbin's source showed the gray titles were only read stories (`.entry-summary.read`): its drawer sits in the page, and the list stays live. The first plan (an overlay drawer over a faded list) rested on the wrong reading. Earlier the same day, a full-screen design and an empty-state mark were built before the user, seeing them, questioned whether "Recently read" earned its place; the mockups helped, but each choice still came one step late.

**Rules:**
- When a reference app is open source, read the code that builds the UI before describing its behavior or designing around it; a screenshot can't tell styling apart from state.
- When reading a screenshot, name the other explanations for what's visible (read state, hover, selection) before picking one.
- Mock each candidate on real data, with the keyboard's height in view on a phone, before building it; the side-by-side mockups settled questions text couldn't.

## 2026-11-21 — Describe the change on its own terms, not as another app's copy

**Mistake:** The PR for in-place phone search had "as Feedbin does" in its title, opened by saying it "works as Feedbin's mobile search does (checked against Feedbin's source…)", and listed what was "not taken from Feedbin". The site doc's new section began "search works as in Feedbin". The user said the PR didn't need to read like a blatant Feedbin ripoff.

**Rules:**
- In PR titles, PR bodies, commit messages and docs, describe what Upshot does and why. A reference app may have informed the design; that belongs in the conversation, not in public write-ups.
- Don't list what was "left out" of another app's feature; list what Upshot doesn't do only when a reader would otherwise expect it.

## 2026-11-26 — Name the exact job when saying what I'm waiting for

**Mistake:** After the bug-fix PRs merged, I said several times that I was waiting on "the 12:27 build", then "GitHub's own scheduled run" and "the gate", without naming the workflow, the job, or the trigger, or saying that GitHub fires that schedule only a few times a day. The user had to ask which job.

**Rules:**
- When waiting on CI, name it as the user would find it in Actions: workflow name, job name, trigger (`schedule`, `workflow_dispatch`, `pull_request`), and what result counts as success.
- Before saying I'll watch for something, check how often it actually happens (run history). If it could be hours away, say so and offer how to check it later, instead of holding the user waiting.

## 2026-11-26 — Run the whole suite before pushing a change to app.js

**Mistake:** I pushed a one-line `app.js` fix after running only the browser smoke tests. CI failed on `tests/assets.test.js`: `index.html` loads `app.js?v=<hash>`, and the hash changes with every edit.

**Rules:**
- Before pushing, run both `node --test 'tests/*.test.js'` and the smoke suite, not just the suite the change seems to touch.
- After any `app.js` edit, update the `?v=` hash in `site/index.html` to the first 10 hex characters of the file's sha256.
- When a smoke test fails only in CI, reproduce it with CPU throttling (`Emulation.setCPUThrottlingRate`) before calling it flaky; here that exposed a real cross-tab data-loss race.

## 2026-12-06 — Fetch before branching

**Mistake:** I branched `feat/cve-threads` from a local `main` that was days behind `origin/main` (the session's git status showed only data commits). The PR conflicted at once with a diagram redraw that had already merged, the Actions checks never started, and resolving it needed a force-push, which was blocked, so it ended as a merge commit instead.

**Rules:**
- Run `git fetch origin` and branch from `origin/main` (`git checkout -b <name> origin/main`) before any feature work.
- After opening a PR, check `gh pr view --json mergeable` as well as the checks: a conflicting PR runs no `pull_request` workflows, so silence there isn't success.

## 2026-12-06 — Match the reference the user shows, not the smallest version of it

**Mistake:** For CVE tracking, the user sent screenshots of a full CVE card (severity gauge, status labels, actions, a timeline of typed and highlighted events) and timeline. I shipped plain text lines in the reader and a list in the link overlay, chosen because they were the least code that fit the data. The user called it a poor man's version of what they asked for.

**Rules:**
- When the user shares reference screenshots, treat them as the bar for fidelity and scope. List each element in the reference and say, before building, which ones will be built, changed or left out, and why.
- Mock the main view and get it agreed before writing the implementation, as with earlier features (side-by-side mockups on real data).
- Minimal-code preferences govern how something is built, never how much of the requested feature is delivered.

## 2026-12-06 — Guard generated values, and run every suite before committing

**Mistake:** I updated `app.js?v=<hash>` with `node --check site/app.js && h=$(…); sed … $h` while `app.js` had a syntax error. The check failed, `h` stayed empty, and `sed` still ran, leaving `index.html` loading `app.js?v=`. I then committed and pushed with the JS suite showing a failure I hadn't read, and the preview served the broken page while the user was testing it.

**Rules:**
- Chain a value's use to the step that makes it (`&&`, never `;`), and refuse an empty value (`[ -n "$h" ] && …`).
- Read every suite's result before `git commit`; a "fail 1" is a stop, not a footnote.
- While the user is testing the preview, edit in small steps that each leave the page working, and verify the served page after each.

## 2026-12-06 — A comment inside a template literal is text

**Mistake:** In `cveHtml`, I added `// checked: …` after a `${…}` expression on a line that was still inside the page's HTML template. JavaScript read it as template text, so it rendered on every CVE page with a description, in production. No test looked at the page's text for stray source.

**Rules:**
- Inside a template literal, a comment goes in a `${/* … */ expr}` or outside the literal, never after a `}` on the same line.
- After editing any HTML template in `app.js`, look at the rendered page's text, not just the markup the tests select.

## 2026-12-07 — A count must be the thing it names, and a prototype must be timed on real data

**Mistake:** My stack's menu showed "20 on Upshot" for Siemens: it counted CVE product lines, while picking Siemens listed 7 stories. Its prototype then took 2.7 s to open the menu, compiling a Unicode pattern for each of a thousand names, and I only measured after the user reported it slow. Its "About"/"Only" labels went to the user unmocked against alternatives and read as odd.

**Rules:**
- A count beside a choice is computed by the same function that applies the choice, and a test checks a count against the result of picking it.
- Time any new menu or filter in the browser with the full data before showing it (open, type, pick); anything over ~50 ms gets profiled first.
- For a new label or wording, mock two or three options side by side before building one.

## 2026-12-07 — Build what was asked; argue for the alternative, don't substitute it

**Mistake:** Asked to turn Tracked's "Exploited" link into a toggle that lists the Exploited section's content in place, I built a toggle that listed exploited CVEs instead, reasoning that Exploited's stories aren't all trackable. The user had said they could be sold either way on *whether* to do it, not on *what* it shows, and rejected the substitute: "not really what I asked for."

**Rules:**
- When a request names the content or behavior, build that. If a different version seems better, say so and ask before building it, or build the asked version and mention the alternative in one line.
- "I can be sold either way" is about the decision to do it at all, not license to redesign it.

## 2026-12-07 — Measure what doesn't move, not just what does

**Mistake:** Opening Tracked's "Earlier" first scrolled to the bottom (focus moved to the toggle), and my fix then shifted every row above by 18 px. In both cases I had checked where the toggle landed, not whether the rest of the list stayed still. The user found both by feel.

**Rules:**
- For any expand, collapse, toggle, list switch or re-render, measure a stable element above the change (its top before and after), the scroller's scrollTop, and document.activeElement. Above the change, nothing should move by even a pixel unless the change is meant to move it.
- Focus moved by code uses { preventScroll: true }, unless the point is to bring something into view.
- Content added only below the point of interaction needs no scroll correction; content removed above it does.

## 2026-12-07 — A shared asset replaced by its content changes every place it's used

**Mistake:** To change the Track CVE button's star to a shield, I replaced the star's SVG path everywhere in app.js. The Essentials icon in the sidebar used the same path and silently became a shield; I only noticed in an unrelated screenshot.

**Rules:**
- Replace an icon, color or string at the one call site meant (anchor on the surrounding markup, e.g. the button's class), never by its content across a file.
- Before a content-wide replace, list every match and check each one belongs to the change.

## 2026-12-07 — CI failed on every push of a PR while local suites passed

**Mistake:** PR #300's smoke job failed on all five pushes with an axe `label-content-name-mismatch` violation ("Mark read" named "Mark all as read"). Locally the test passed because the venv had axe-playwright-python 0.1.8 while CI pins 0.1.10. I reported green suites without looking at CI, and the user found the failure.

**Rules:**
- After pushing, check `gh pr checks` before reporting the PR as passing.
- Keep local test dependencies at CI's pins (`.github/workflows/build.yml`'s pip line); when a local and a CI result disagree, compare versions first.
- A button's accessible name must contain its visible text; put a longer hint in `title`, not `aria-label`.

## 2026-12-07 — Reproduce a CI-only hang under CI's conditions before theorizing

**Mistake:** The link dialog's Esc hang had been "fixed" once on an inferred cause, and my own hand-forced orderings (keyup after removal, a busy keydown handler, a slow teardown) all passed, because the real window is a few milliseconds wide. It reproduced at once (5 of 40) when the real test ran 40 times on 8 xdist workers against full Chromium, the browser CI uses (headless shell keeps sandboxed frames in-process; Chrome isolates them). Splitting press into down and up then showed the keyup was the call that hung.

**Rules:**
- For a CI-only flake, first run the real test many times in parallel, on CI's browser build (`PW_CHROMIUM` = full Chromium, not the headless shell) and CI's pinned versions; measure the failure rate before and after the fix.
- Start the local test server with CI's command (`-c wrangler.jsonc -c sync/wrangler.jsonc --infer-origin-from-routes=false --ip 127.0.0.1`, plus `--port 8790 --inspector-port 9230 --persist-to /tmp/upshot-test-state`); without its own sync worker it borrows another server's, and sync tests fail for that reason alone.
- An action that removes a focused frame should run on the key's release, not its press.

## 2026-12-08 — A fix for "too much on one line" removes or splits; it doesn't move things elsewhere

**Mistake:** The user said the edition's date line held too much ("November 30 – December 6 · 18 stories · 2 min read · You've read 5 of 18"). I moved the dates up into the masthead. The user said the date was fine where it was, and only the line's length was the problem; the fix that stuck was dropping the read count and keeping the date under the headline.

**Rules:**
- When asked to trim an element, trim it in place: drop or shorten parts, or split it. Moving a part into another component is a redesign, so offer it rather than doing it.
- Ask of each part whether it earns its place before relocating it; the read count didn't, and dropping it solved the line.

## 2026-12-08 — Check a platform's pricing before ruling an idea out on cost

**Mistake:** Reviewing feature gaps, I dismissed "ask questions about the news" as needing a metered API key. Workers AI's free plan includes 10,000 neurons a day through a binding, with no token, which I found only when the user pushed for more ideas. The idea was later dropped on its merits (the upshot already answers single-story questions), but the first dismissal rested on an assumption.

**Rules:**
- Before calling an idea infeasible for cost or limits, look up the platform's current free tier (the docs, with dates), and give the numbers.
- Say "assumed" when a constraint hasn't been checked.

## 2026-12-08 — Search every field before saying something was made up

**Mistake:** I told the user the November 16 edition's headline ("Anthropic closes $93.5 billion IPO on Nasdaq") named a story the site never ran, and wrote it into a commit and a PR. The story was there: Anthropic's announcement on November 20, with the $93.5 billion in its upshot. I had searched only headlines and summaries, and for the abbreviation "IPO" rather than "initial public offering". The real defect was narrower: the headline's story wasn't cited by the edition, and the image came from another story.

**Rules:**
- Before calling a model's output invented, search every field it was given (title, summary, upshot, CVE facts), for the words spelled out as well as abbreviated, and quote what's found or not found.
- When a claim already made turns out wrong, correct it where it was made (the PR, the user) as soon as it's found; don't rewrite history.

## 2026-12-08 — Check what a composite covers, and that a frame's requests reach the route

**Mistake:** The CVE page composite put the phone over the desktop's right side, where the CVSS gauge sits. I checked the desktop capture on its own but not the composed image. Separately, two smoke flakes came from the reader frame having its own process in Chrome. A route on a host that doesn't exist missed the frame's first request, which failed its lookup. And after Space opened the next story, focus was left with the removed frame, where a key could go unanswered.

**Rules:**
- Look at every composed image, not just its captures, and check that the phone covers nothing the picture is meant to show.
- Don't rely on `route()` for a request the reader frame makes as it loads: it can leave before Playwright intercepts in the frame's process. Use something local that behaves the same whether or not the route catches it (a socket that never answers, a `data:` URL).
- When the app removes a frame that may hold the keyboard, move focus to the page; never leave it with a removed frame. Test it with `document.hasFocus()`, which fails every run, rather than the hang, which shows up about once in 50.

## 2026-12-08 — Reproduce before explaining, and before fixing

Asked why some Weekly Upshot sources were gray, I said gray meant read, from the CSS alone. The user opened a teal one and it stayed teal. I then patched a stale-frame theory without reproducing it. A short Playwright repro found the real cause: `p.cites.map(h.cite)` passed each URL's array index as `cite`'s `plain` argument, so only a bullet's first source could go gray or show its icon. The screenshot showed it too: only the first source had an icon.

**Rules:**
- Before answering "why does X look like this", check the claim against the screenshot's details (which items differ, and how), and say when it comes from reading code alone.
- Reproduce the user's exact steps before writing a fix; drop any fix the repro doesn't need.
- Never pass a function reference to `map`/`forEach` unless it takes exactly one parameter; wrap it (`u => f(u)`).
- Editing `SWIPE_REPORTER`, `app.js` or `edition.js` changes a hash (`site/_headers`, `index.html`); run `node --test 'tests/*.test.js'` before the smoke suite.
- For read-state colors, show rendered options in both themes before picking one; the user rejected gray read text ("I shouldn't have to look hard to see text") and chose body text plus a faded icon.

## 2026-12-08 — Triage CI flakes by group before fixing any

"Every PR fails CI" turned out to be 7 failures in about 60 PR runs over two days, in five tests. Four groups were already fixed by `285d1f1` and `219b28e`; only the link dialog's Escape hang was still live. All three hangs had one shape: a key goes into the sandboxed frame (its own process in Chrome), the frame posts a message, and the page removes the frame before Chrome hears the key was handled, so Playwright's press never returns. Closing on keyup instead of keydown only moved the race.

**Rules:**
- List every failed run with its failing test (`gh run view <id> --log-failed`) and check each group against later commits before calling anything flaky or fixed.
- A frame's message that can make the page remove that frame is sent after its event finishes (`tell`, a `setTimeout`), never from inside the handler.
- The hang doesn't reproduce locally (0 in 240 runs); say the cause is inferred, and watch the next CI runs.
- `npx wrangler dev` went into a multi-step Bash call again (fifth time). Its call contains nothing else.

## 2026-12-08 — Mock up read state with realistic read history

The read-source color options were rendered with one source read out of three. In production most of a weekly digest's sources are already read, so "body text color" turned nearly every source into plain-looking text and the user saw no links at all.

**Rules:**
- Render a read-state style in the state real readers will see most: here, nearly everything read.
- Ask whether a read link still has to look like a link before changing its color; a faded icon keeps it one.

## 2026-12-09 — A save is the reader's; never drop it for room

**Mistake:** #305's first design kept carded saves past 90 days but, at the 500 cap, dropped the oldest save. The user rejected it: losing anything saved is bad UX. Earlier, the site also pruned cardless saves once their story left.

**Rules:**
- Anything the reader chose to keep (Read later) is removed only by the reader. When storage needs a bound, refuse new items at the ceiling with a message; never evict existing ones.
- When proposing a cap, say what happens to the user's data at it, and ask if that's acceptable, before building it.

## 2026-12-09 — Run each git and gh command as its own call

`git add … && git commit …` and `git commit … && git log` were blocked by auto mode twice, though `git commit *` was allowed: an allow rule covers a call only if every part of it matches. The same commands, unchained, went through, PR included.

**Rules:**
- One git or gh command per Bash call: no `&&`, `;` or follow-up `git log`.
- Pass commit messages and PR bodies with `-F -` / `--body-file -` and a heredoc.
- Commit, push and open the PR after a verified change without asking (standing rule, 2026-12-09).

## 2026-12-09 — Never point a public repo at a private one

**Mistake:** The gap analysis proposed a docs line in Upshot (a public repo) pointing at where the live Cloudflare config lives, a private repo. The user declined: a private repo's name and contents don't belong in a public one.

**Rules:**
- Before proposing a docs, comment, commit, issue or PR mention of another repo, check whether it's public. A private repo is never named or described in Upshot.
- Say "a gap" only once the user's intent is known: same-event duplicates looked like noise but are kept on purpose for CVE timelines.

## 2026-12-09 — Force a flake by delaying one step, when load alone won't reproduce it

None of issue #335's three live smoke flakes failed in 210 runs under CPU stress (4 pinned cores, up to 12 busy loops). Each was forced instead by delaying one step with an init script: the frame's message handling (Space's scroll, 18 of 20 failed), the article fetch (the text size test's detached frame, 3 of 240), or the slide's length (the phone topics test, 9 of 10). All three were test bugs: a fixed wait for a smooth scroll, an ask of the loading card's frame, and a check for an animation while it runs.

**Rules:**
- When load doesn't reproduce a flake, find the step whose timing it depends on and delay that step alone, then run the old and fixed tests against the same delay.
- Never wait a fixed time for an animation or scroll, or look for one among running animations: wait for its end state, or record its `transitionrun` from before the action.
- Before asking the reader's frame anything, wait for content only its final frame holds; the loading card's frame goes when the fetch lands.

## 2026-12-09 — Design isn't delegated, and a glance isn't a review

**Mistake:** The newcomer explanation (#338) was handed to a subagent end to end: copy, layout and mocks. I looked at three of its 20 screenshots, called them "solid", and asked for sign-off on four small fixes. The user found most of the mocks lazy and the About page a mess. The agent had wired the cheapest shapes the code already had: a bordered card for the welcome, the `.lead` style for intros, the reader for About with a wall of bolded paragraphs. Nobody surveyed how established apps introduce themselves, against the 2026-11-11 rule.

**Rules:**
- Design work (layout, copy, the shape of a new surface) stays with me. A subagent may capture screenshots or wire up an approved design, never choose it.
- Before mocking a new surface, survey how several established products solve it and cite them. Mock options from that evidence.
- Review every mock image before showing it, as a designer seeing it cold. Name what's weak in each one, not just the fixes that are easy. Don't call a mock good on a partial look.
- Don't build on a sign-off given on a summary of mocks the user hadn't opened. Send the images first.

## 2026-12-09 — Check the order of every step two systems share before calling a switch safe

**Mistake:** I told the user that setting Workers Builds' build command to `node data.mjs` was safe right away, "while main still carries its data". But the hourly build pushed to main before it pushed `refs/data/latest`, and that push starts the deploy, which reads the ref. So the first deploy would have failed (no ref yet), and later ones could take the previous hour's data. Fixed by pushing the ref first (#353), about 25 minutes before the next build.

**Rules:**
- Before calling a configuration change safe, trace what each system does, in order, at the next trigger: who pushes what, what that push starts, and what it reads.
- When one system reads what another writes, write it before the event that triggers the read.
- When the owner makes a change on my word, check its effect at the very next trigger rather than assuming.

## 2026-12-09 — A smoke test changes lists the way a reader does

**Mistake:** A new test resized the page to phone width and then set `filter` directly. The resize's phone handler (`syncHome`) re-applies the history entry's list, so when it fired after the direct change the page went back to Tracked. The test passed locally and failed in CI. Its wait was also on a button the previous list already showed, so it returned at once.

**Rules:**
- In smoke tests, switch lists with taps or clicks (which keep history and the list in step), not by assigning app state; start on the right viewport instead of resizing mid-test.
- Wait for a condition only the new state can satisfy (here, the card's `dataset.f` naming the list), never one the old state already met.

## 2026-12-11 — Check a new frame test against the routed-host rule before pushing

**Mistake:** The lead picture test (written 2026-12-10) loaded the picture it expected to show from a routed made-up host, `lead.test`, two days after the 2026-12-08 lesson said not to. It flaked on PR #379: the frame's process asked before the route caught it, the lookup failed, and the page dropped the lead. Removing the route reproduces the CI failure exactly.

**Rules:**
- Before pushing a smoke test that puts a picture or other resource in the reader frame, grep it for `route("https://…\.test`. A resource the test expects to load is a `data:` URL or a dev server file; only one expected to fail may stay on a routed host, since a missed route fails it all the same.

## 2026-12-11 — A denied git call is my chaining, not a missing permission

**Mistake:** I ran `cd <repo> && git commit -F - <<'EOF' … EOF` with `git log` after it. The auto-mode classifier denied it, and I told the user the commit was blocked, for the third or fourth time in two days. Commits, pushes and PRs are allowed; the allow rules match only a bare command. The same session also committed onto local main: the shared checkout had been switched to main mid-session, and a branch made with `git switch -c <name> origin/main` tracks main, so a bare `git push` aimed at main (GitHub rejected it).

**Rules:**
- Every git/gh Bash call is one command: no `cd … &&` before it, nothing after a heredoc's closing `EOF`.
- When a git/gh call is denied, fix the chaining and retry at once. Don't report it or ask.
- Run `git status -sb` before committing, and create branches with `--no-track`, pushing with `git push -u origin <name>`.

## 2026-12-11 — Test the control a reader clicks, not only its shortcut

**Mistake:** Settings' ✕ did nothing on any device, and shipped. A `submit` listener on the dialog, added so the pick lists' Enter wouldn't submit, also swallowed the ✕'s `method="dialog"` form. Every Settings test closed the window with `Esc`, so none clicked the ✕.

**Rules:**
- A new window or menu gets a test that closes it the way a reader would: its visible close button, on a computer and a phone, as well as `Esc`.
- A listener on a container that cancels a default (`submit`, `click`, `keydown`) is scoped to the elements it's for, never the whole container.
- Before calling UI work done, click through it by hand in the browser: every visible button in it, once.

## 2026-12-13 — A blocked step gets the fallback at once, not a settings lecture

**Mistake:** The owner asked me to merge six PRs. `gh pr merge` is on the auto-mode deny list, and an allowance given in chat doesn't lift it. After the denial I offered two options, then answered "unblock it for this session" with an explanation of where the rule lives and steps for the owner to edit their settings. They had already picked the fallback by asking me to "take over"; the back-and-forth only delayed it.

**Rules:**
- When a step is on the deny list, say so in one line and carry on with the best version of the task that's allowed (here, stacking the PRs so they merge in order), unless the owner says otherwise.
- Don't walk the owner through changing their own permissions unless they ask how.

## 2026-12-14 — Docs rot by accretion, so don't add a sentence per change

**Mistake:** `site.md` went from 678 words to about 7,300 in a month, because nearly every UI PR added a sentence to an existing paragraph. The docs reached 17,500 words, with 43 paragraphs over 100 words, and the user called them completely unreadable. An audit also found about 30 claims the code contradicted, so the detail wasn't even reliable.

**Rules:**
- Update the docs only when a change affects how someone understands, runs or safely changes Upshot. Buttons, menus, motion and exact wording don't qualify; a reason the code can't show goes in a comment beside it.
- Rewrite the paragraph a new fact belongs in, or cut something; never append to it.
- Keep to the rules in `docs/development.md` (Writing docs). `tests/docs.test.js` fails on a block over 80 words or a broken link.

## 2026-12-14 — Read a feed's posts before recommending or describing it

**Mistake:** Asked which publications were missing, I called StepSecurity a clear add. The user pointed out that its blog mostly sells its platform. I then described Spotify Engineering as adding outage reports, which made no sense to the user and had to be corrected in the PR.

**Rules:**
- Before recommending a feed, read its recent posts and say how many would clear the bar and how many are pitches.
- Describe a feed by what most of its posts are, not by one that stood out.
- When adding a news outlet, add it to `NEWS_SOURCES` in `build.py` too, so the original source wins a tie.

## 2026-12-23 — A Python change with a docs edit still needs the Node tests

**Mistake:** PR #443 (shared figure check) was verified with pytest alone because the code was all Python. Its one-sentence addition to `docs/architecture/pipeline.md` pushed a paragraph to 98 words, and `tests/docs.test.js` failed in CI. The rule to run both suites already existed (above); it was skipped because the change "looked Python-only."

**Rules:**
- The suites to run follow from every file in `git diff --stat`, not from the language of the main change: any `docs/` or `README.md` edit means `node --test 'tests/*.test.js'`.
- Before pushing, run `node --test 'tests/*.test.js'` and pytest every time. Together they take under 30 seconds.

## 2026-12-24 — "Best practice" needs sources before a ruling

**Mistake:** Asked what best practice was for the phone list toolbar, the answer came from memory ("Apple Mail does exactly this") and ended in a ruling. The user asked for research against best-in-class design first, then pointed to Feedbin's repository. The research kept the ruling but found the Mail claim couldn't be confirmed, and Feedbin's source showed hide-on-scroll, the option that shipped.

**Rules:**
- A design question about convention gets primary sources (platform guidelines, the reference apps' own source or docs) before a recommendation, with each claim marked confirmed or not.
- When the project names a reference app (Feedbin here), read how it does the thing before proposing options.

## 2026-12-24 — Time-box a flake that won't reproduce, and say so as it goes

**Mistake:** The hunt for the linked-page test's hang ran about half an hour of loops and CI reproductions without a word, and the user asked what was still running. Then, with the issue two weeks old and 60 runs of data on hand, the recommendation was to wait two more weeks; the user had to ask whether the data was really not enough. Counting it took one command and settled it.

**Rules:**
- Before a reproduction loop, state the plan and the stopping point (how many tries, then what). Report at each result, not at the end.
- After two failed reproductions, stop and give the options instead of starting a third kind.
- Before recommending "wait for more data", count the data already there and say what it shows.
- Chrome's frame isolation needs the full browser: `PW_CHROMIUM=~/.cache/ms-playwright/chromium-*/chrome-linux64/chrome`. Playwright's default headless shell keeps sandboxed frames in-process, so a frame-process race can't show in it.
