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

## Settings window (2026-12-11, approved from mocks)
Branch `feat/settings`, stacked on `feat/resume-position` (#380). Merge order: #380, then the sync PR, then this one.
Sequential: everything touches `site/app.js`.
- [x] Settings dialog: desktop sections down the left; phone shows the section list, then one section. Opened from a
      new "Settings" row in the … menu; every existing control stays where it is.
- [x] Appearance: theme, typeface, text size, fluid width, calling the same functions as the menu and Display options.
- [x] Topics: a switch per topic, plus Exploited, Tracked and Exposure. A topic that's off leaves the sidebar, All,
      Essentials, the counts and the Weekly Upshot's sections (Listen skips them); search still finds its stories, labeled.
- [x] Filters: muted words (headline, whole words) and publishers, from pick lists like Exposure's. They leave every
      list but Read later and Tracked; search labels them.
- [x] End-of-list line where settings leave stories out, with Show them.
- [x] Reading: Hide read stories, Pick up where you left off, Open links in the reader, Mark your last visit, Load
      stories ahead, Listen speed. (Space-to-next-story dropped from Settings by request.)
- [x] Sync: status and the existing flows. About: the colophon.
- [x] Prefs sync within the server's rules (values `[a-z0-9-]{1,24}`, ≤8 per request): `off`, `reading`, `listenRate`.
- [x] Muted words/publishers sync (#381): needs a sync-server field (`mute`), its own PR, deployed before the site PR.
- [x] Tests (smoke + unit), docs (site.md, sync.md).
