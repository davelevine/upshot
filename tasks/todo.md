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
