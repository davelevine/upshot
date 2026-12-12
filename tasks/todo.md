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

## Stale upshots on exploited flaws (approved 2026-12-12, built in feat/upshot-recheck)
An upshot is written once, and a stored article is never fetched again, so a fix added to the article later never
reaches the upshot or the flaw's status. A recheck of the 11 exploited flaws not marked patched (2026-12-12) found 2 stale,
both advising the wrong action: Cacti ("until a fix is available"; the article now has fixes for every branch) and
Rootways' Authorize.net CIM ("no patch is confirmed, disable Apple Pay"; fixed in 4.1.5 the day it was published).
Neither had a CVE in Upshot's data, so no CVE page or follow-up story could correct it.

**Design.** In one build a day, for each flagged flaw (`exploited.kind == "flaw"`) whose fix isn't `patch`, published in
the last 30 days (about 10 today): fetch the article fresh, rewrite its upshot through the existing path (TLDR_FIX reads
the fix in the same call, checked by verified_fix), and keep the new upshot only if the fix moved up (to patch, or none to
mitigation). Otherwise the old upshot stays. About 10 model calls a day.

**Steps** (sequential):
- [x] extract.mjs: a `refetch` list whose URLs are fetched even when stored at the current VERSION (the `todo` filter),
      their text handed back like textFor's.
- [x] build.py: in the build at a fixed hour (no per-story state; a failed build skips a day), pass the in-scope URLs as
      `refetch`, then in add_tldrs keep a recheck's bullets only when apply_fix moved the fix up. Mark a replaced upshot
      with `tldr_at`.
- [x] audio.py: a story is due again when its `tldr_at` is newer than its audio, voiced under its next revision, as
      editions are.
- [x] One test: a moved-up fix replaces the upshot and status; an unchanged fix keeps the old upshot.
- [x] Docs: pipeline.md step 9, site.md's upshot line, the audio section.
- [ ] Once merged: Cacti and Rootways are in scope, so the first daily run fixes both (Cacti is 15 days old).

**Left out, on purpose.** A stricter test of fix quotes: verified_fix accepted "does not end when the platform is
patched" for PEERSTITCH, but that check already governs every new story, and the answer was right; tighten it when a
wrong "patch" shows up. Change detection by hashing: only a verified fix triggers anything, so page noise can't.
