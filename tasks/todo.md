# Open items (2026-12-10)

Finished plans (gap-analysis follow-up, Read later cards #305, Weekly Upshot #309, polish pass) are in git history.

## Smoke flakes (#335)
- [ ] Watch for more: since PR #347, 25 of 26 PR runs passed. The one failure (2026-12-10, #281's branch) was
      `test_offline_reading` seeing a `Failed to load resource: net::ERR_FAILED` console error, not one of the earlier groups.
      The key-press hang's cause is still only inferred.

## Carried over from the polish pass (2026-12-07), not rechecked since
- [ ] Back closes search; unknown CVE and expired story links say so; Read disabled on Tracked (phone)
- [ ] Copy: CISA naming, Tracked intro, Exposure limit message, zero states, "322 vendors"
- [ ] Build: CVE names without a doubled vendor; "CISA: no exploitation confirmed" wording; upshots in American dates with
      curly apostrophes

## Ask the user
- Tablet widths (641–1023 px): no visible way to the sidebar or search
- "Signal" → "filter" in Exposure
- Phone home: a search button
- One dialog style for shortcuts, sync and search

## Known risks, left as is (2026-12-10 review)
- cves.py: if NVD ever returns an empty record for a CVE it has published, its history events drop until NVD changes the
  record (not seen).
- A merge to main just before the hourly build pushes refs/data/latest can deploy the previous hour's data until the next
  build (inferred, under an hour).
