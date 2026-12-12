# Open items (2026-12-10)

Finished plans (gap-analysis follow-up, Read later cards #305, Weekly Upshot #309, polish pass #300) are in git history.

## Smoke flakes (#335)
- [ ] Watch the next CI runs. Fixed so far: routed made-up image hosts (#373) and `test_offline_reading` going offline
      before the worker had kept the first visit's fonts (forced locally). The key-press hang's cause is still only
      inferred. A failing console check now names the resource's URL.

## Known risks, left as is (2026-12-10 review)
- cves.py: if NVD ever returns an empty record for a CVE it has published, its history events drop until NVD changes the
  record (not seen).
- A merge to main just before the hourly build pushes refs/data/latest can deploy the previous hour's data until the next
  build (inferred, under an hour).

## Stale upshots on exploited flaws (draft, 2026-12-11)
Found by the upshot audit: Cacti's 4HTTP2ROOT story still says "unpatched, until a fix is available", and its fix is
"none", though the article has since added "Fixes for 4HTTP2ROOT Released". An upshot is written once, and nothing
re-reads an article after that. KV's copy is already the updated one; how it got there isn't confirmed (likely a
re-extraction after a `VERSION` bump, which stores new text without touching the upshot).

**Scope.** Flagged flaws (`exploited.kind == "flaw"`) whose fix isn't `patch`, published in the last 30 days (Cacti is 14
days old today, so a 14-day window would already leave it out). That's where an update changes what a reader
should do; other stories' updates rarely do. Widen later only if a second audit finds
stale upshots elsewhere.

**Steps** (sequential: build.py, extract.mjs and audio.py share the item fields):
- [ ] build.py: when an upshot is written, keep `text_hash` (sha256 of the normalized text it was written from:
      lowercased, whitespace collapsed).
- [ ] build.py: pick up to `RECHECK_LIMIT` (8) in-scope stories a build whose `rechecked` is over a day old, and pass
      their URLs to extract.mjs as `recheck`.
- [ ] extract.mjs: fetch and extract each `recheck` URL as for a new story, and hand back its text and hash. Write KV
      only when the hash differs from the stored record's, so unchanged pages cost no writes (MAX_WRITES still caps them).
- [ ] build.py: on a changed hash, rewrite the upshot through the same path as a new one (TLDR_FIX for a flaw, figure
      check, then apply_fix: best_fix only ever moves a remedy up, so "none" becomes "patch" and the same CVE's other
      stories follow). Set `rechecked` either way. A rewrite that fails the figure check keeps the old upshot.
- [ ] audio.py: voice a story again, under its next revision, when its upshot changed since it was voiced (keep the
      upshot's hash in the audio index, as editions keep `at`).
- [ ] Tests: a changed text rewrites the upshot and moves the fix to patch; an unchanged one makes no call and no KV
      write; a failed rewrite keeps the old upshot; a story out of scope (patched, older than 30 days) isn't fetched.
- [ ] Docs: pipeline.md step 9 (upshots can be rewritten), site.md's upshot line, and the audio section.

**Open questions**
- Page noise: a hash of the whole text changes with a date stamp or a "related stories" block. Either compare only the
  article body (Readability already strips most of it), or rewrite only when the new text adds a sentence that names a
  fix, patch, update or version. Measure first: today 2 stories are in scope at 14 days and 9 at 30 or more (Cacti is just
  outside 14). Fetch those 9 daily for a week and count hash changes with no real update.
- Should a rewritten upshot say it was updated ("Updated December 12: …")? Readers who saw the old one would know to
  look again; it costs a bullet.
- Cost: at most 8 page fetches a build (about 9 stories in scope today, each fetched once a day), and model calls only on a changed
  text (how often is what the measurement above finds). KV writes only on
  change, within the existing budget.
