# Security coverage

Upshot labels stories about flaws under attack, keeps a page for every CVE a story names, and lets a reader follow the CVEs and products they care about. In the sidebar, Exploited, Tracked and Exposure sit under the Security topic.

## Exploited and Compromised

**Exploited** marks a flaw under active attack. **Compromised** marks an active supply-chain attack, such as a poisoned package.

The build flags a story in one of two ways:

- **CISA lists it.** The story names a CVE in CISA's [Known Exploited Vulnerabilities](https://www.cisa.gov/known-exploited-vulnerabilities-catalog) catalog.
- **The story says so.** The model quotes the words that report the attack, and the code checks that the quote is really in the story and doesn't deny exploitation.

CVEs are read from a story's title, excerpt, summary and upshot, never the whole article, which often cites older flaws as background.

An Exploited label says what can be done, in CISA's terms: **Patch available**, **Mitigation only** or **No patch yet**. A patch that is scheduled or still in development isn't available. Compromised has no patch status; its upshot says what to do.

- **Later changes.** If CISA lists a story's CVE after it's published, the next build flags it.
- **A lower bar.** An exploited flaw with no patch, or one CISA lists, can be published one point below its topic's bar.
- **Wrong flags.** Add the story's address to `not-exploited.txt` ([Configuration](../setup/configuration.md#wrong-exploited-flags)).

## CVE pages

Every CVE a story names has a page at `/cve/<CVE>`, built by [`cves.py`](../../cves.py). It shows the CVSS and EPSS scores, CISA's listing and rating, a brief, the affected systems, the evidence of exploitation and a timeline.

The page's fix status comes from stories about only that CVE when there are any, over roundups and NVD's "Patch" tag. A fixed version in NVD's record always counts as a patch.

### Sources

All are free and need no key.

| Source | What it provides |
| ------ | ---------------- |
| NVD | The record, CVSS score, affected products, fixed versions and change history |
| CVE.org | Publication dates, affected products and CISA's exploitation rating |
| [EPSS](https://www.first.org/epss/) | The chance of exploitation in the next 30 days |
| CISA's catalog | When it was listed, the required action and ransomware use |
| [PoC-in-GitHub](https://github.com/nomi-sec/PoC-in-GitHub) | Public exploit code |
| Hacker News | Widely discussed stories about the CVE |

### The brief

Claude Haiku writes five short sections: summary, impact, exploitation, patch and mitigation. It uses only the sources above and the site's own stories, and its figures go through [the same check](pipeline.md#checking-what-the-model-writes) as an upshot. A brief is rewritten only when its sources change.

### The timeline

The timeline combines NVD's history, CISA's listing, score changes, exploit code and coverage. It leaves out days when many CVEs' EPSS scores jump together, since that's the model changing, not news.

### Updates

A CVE is checked daily while a story about it is under 14 days old, then weekly. NVD allows 5 requests in 30 seconds without a key, so each build makes at most 20, and a failed lookup waits for the next build.

A page is deleted when no story on the site names its CVE.

## Tracked

Tracking a CVE adds it to the **Tracked** list, where it turns unread whenever something new happens to it. Tracked CVEs [sync](sync.md) the way saved stories do.

## Exposure

Exposure collects the security stories about the vendors and products a reader runs. The rules are in [`site/stack.js`](../../site/stack.js), shared by the page and the Worker so that the list and its feed always agree.

- **Names.** A story matches if a name appears in its headline, or among the products its CVEs affect. Summaries don't count, because products are often mentioned there in passing. Nor do other topics, which keeps release notes out.
- **Other names.** A product's older names match too, such as Citrix ADC for NetScaler ADC. They're kept by hand as `ALIASES` in `cves.py`.
- **Exclusions.** A story that matches one is left out.
- **Filters.** Exploited, Proof of concept, Ransomware, Trending, and CVSS or EPSS thresholds narrow the list. All of them must hold.
- **Components.** A story that matches only through another vendor's software is listed separately, under "Through components".

**The feed.** "Copy feed link" gives an RSS address for the list. The names and filters are in the address itself, so nothing is stored about the reader, but anyone with the link can see them.
