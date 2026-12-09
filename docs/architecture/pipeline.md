# The pipeline

The pipeline is everything the hourly build does to turn the feeds into the handful of stories the site shows. The Build workflow runs [`build.py`](../../build.py) every hour; the schedule is in [Configuration](../setup/configuration.md).

## Steps

1. **Fetch.** It reads every feed in [`feeds.opml`](../../feeds.opml). A broken feed is skipped, never fatal.
2. **Filter.** It keeps dated entries from the last few days that it hasn't seen before, capped per feed.
3. **Score.** Each new story goes to Claude Haiku (`claude-haiku-5-5`) on its own, through the Claude Code CLI, so its score never depends on what it was batched with. The model returns a category, a 1–10 relevance score within that category, a one-sentence summary, and whether the story reports an exploited flaw. Summaries and upshots write dates month first ("December 5") whatever the source does. The build then sets all written text (summaries, upshots, the essentials' lines, CVE briefs and the Weekly Upshot) in the site's typography, after any check against the sources: an apostrophe between letters curly, a day-first date month first ("5 December 2026" is "December 5, 2026"), and common British spellings American ("organisation", "behaviour"). The spellings are a list of whole words in `cves.py`, which leaves out words British names keep, such as "Centre" and "Defence".
4. **Keep the notable ones.** A story is published if it clears its category's bar (`MIN_RELEVANCE` in [Configuration](../setup/configuration.md)) and isn't a repeat. There are no quotas, so a big security day shows as one and a slow day stays short. A daily cap of 20 new stories, which flagged stories don't count toward, exists only to catch a malfunction. Nothing published is taken down.
5. **Drop repeats.** The model flags a story already on the site from the past week, such as the same launch from another outlet. The code checks the claim, so one copy always survives.
6. **Flag exploited flaws and update CVE pages.** See below.
7. **Pick the essentials.** Once a day, the model ranks the week's twelve most important stories, and the top five become the essentials, no more than three from one topic; twelve leaves five after that cap. Each gets a line on what to do. For an exploited flaw the model is told its remedy, and a line that says to patch a flaw with no patch is replaced with one that fits it.
8. **Write the Weekly Upshot.** Each Monday, an edition of the week before; see [below](#the-weekly-upshot).
9. **Extract.** [`extract.mjs`](../../extract.mjs) stores each new story's text in Cloudflare KV for the reader, described in [The site](site.md).
10. **Publish.** The build writes [`site/data.json`](../../site/data.json) and four RSS feeds, records seen URLs in `state.json`, saves an icon for each new publisher under `site/icons/`, redraws the link-preview image `site/og.png` (pointing `og:image` in `index.html` at its new hash), and commits. [`site/rss.xml`](../../site/rss.xml) has every story, [`site/essentials.xml`](../../site/essentials.xml) the week's essentials, [`site/exploited.xml`](../../site/exploited.xml) the stories flagged as exploited or compromised, and [`site/weekly.xml`](../../site/weekly.xml) the Weekly Upshot's editions, each whole. The story feeds each hold the 50 stories added most recently, dated by when they were added, and carries the site's icon as its `<image>`. An RSS item carries the summary, the upshot and, for an essential, what to do. Cloudflare deploys the push.

Anything older than 90 days is pruned.

## The Weekly Upshot

[`editions.py`](../../editions.py) writes an edition of each week, Monday to Sunday, at the first build from 5 AM ET on the Monday after, when Sunday's late stories have landed. A week due without an edition is written then, back to the last two, so a new copy of the site starts with two; a manual run reaches further ([Configuration](../setup/configuration.md)).

- **What it's written from.** Every story the site ran that week (topic, headline, summary, upshot, its exploited flag and remedy, its CVEs with their scores, and whether it's an essential), in one call to Claude Haiku.
- **What it holds.** A headline, about the story of the upshot's first bullet; the upshot, four or five bullets across topics with at most two from security; then up to three paragraphs on security and two on each other topic (AI, infrastructure, software engineering, regulation), each under a lead of its own. About 450 to 650 words, covering about 12 of the week's stories, saying what happened, why it matters and what to do, with the steps left to each story.
- **How it's checked.** Each bullet and paragraph cites the stories it draws on, and keeps only the sentences whose every figure (a version, date, count or CVE) is a whole word in those stories, the CVE brief's rule. One with no cites, or none left, is dropped. With fewer than two bullets left, or no headline, the edition waits for the next build, for at most four builds (`edition_tries` in `state.json`); a failed call to the model doesn't count. Deleting an edition's file has it written again. Every name and figure in the headline must be in the first bullet's stories too, so it can't bring in a story the site didn't run. The prompt rules out links between stories that the stories don't state.
- **The lead image.** The share image (`og:image`) of the headline's story, one the upshot's first bullet cites, so the picture is of what the headline says: at least 800px wide, about the shape of a share image, and not the publisher's card (the same image on another of its stories that week). Claude Haiku looks at each, and rates each specific (the story's own subject), topical (artwork made for the subject) or generic (stock imagery, a site-wide card, a headline template). A specific one is used, else the first topical one; generic never leads, and with none the edition has no image. The image stays on the publisher's server, credited under it.
- **Where it goes.** Each edition is `site/weeks/<monday>.json`, with its number (`no`, counted in weeks from No. 1, the week of October 12, 2026), its time written and `refs`, the publisher and headline of each story it cites, so a citation still names its source after the story leaves the site. `data.json` lists them newest first under `editions` (week, end, address, headline, number, time, story count, minutes, first bullet), and an edition leaves when its week is past the 90 days stories are kept.

## Audio

Listen's audio is made after each build by the Audio workflow, which runs [`audio.py`](../../audio.py). It's a workflow of its own because the Build workflow's concurrency would hold the next build back until the voicing finished.

- **What it reads.** [`audio.mjs`](../../audio.mjs) builds each story's reader page from what extraction stored in KV and splits it into the blocks the reader marks while it plays: the headline, the upshot as one block, then the article's headings, paragraphs, list items, quotes and definitions. An article that couldn't be stored is read as its card: headline, upshot and summary. The index marks such a story, and each run checks it again; once a later build stores the article, the story is voiced again under new file names (`<key>-<version>-<revision>`), which the index gives the page.
- **Which stories.** The Weekly Upshot's editions without audio (or written again since they were voiced, voiced again under a new revision), then stories on the site without audio, each newest first. An edition is read whole: its name and week with its headline, the upshot, then each section's heading, leads and paragraphs, without the sources and labels under them. A story waits for its upshot and its stored article, so it's voiced on a later run if either is missing.
- **Long stories.** A story over 20 minutes of reading gets its headline and upshot only.
- **How it reads them.** Kokoro, an open text-to-speech model, in its int8 form with the `af_heart` voice, runs on the Actions runner at about three times realtime. Each block is read in turn, with a short pause between blocks, and the second each block starts is recorded.
- **What it stores.** Each story's audio as AAC in an `.m4a` file, about 0.4 MB a minute, and a small JSON file with its length, the start of each block, the block count and whether it's the whole page. Both go to the public audio bucket under the story's key (the SHA-256 of its URL, as for the stored article) and a format version, so a change of format gets new names and never meets a cached copy. An index in the bucket lists the stories with audio; it's rewritten after each story, so a run cut short keeps what it finished, and stories that left the site are dropped from it. The page reads the index too, so it only asks for the timings of a story that has audio; it's cached for five minutes.
- **Budget.** No story starts after 20 minutes of a run; the rest wait for the next run, newest first. A backfill is a manual run with a larger `budget_minutes`.

The bucket, its domain and its limits are in [Hosting](hosting.md#audio).

## Exploited flags

A story about a flaw under active attack is tagged **Exploited**, with its remedy. An active supply-chain attack is tagged **Compromised**.

A story is flagged in one of two ways:

- **CISA lists it.** A CVE the story names is in CISA's [Known Exploited Vulnerabilities](https://www.cisa.gov/known-exploited-vulnerabilities-catalog) catalog.
- **The story says so, and the quote checks out.** The model says a security story reports exploitation, a zero-day, an emergency patch or a supply-chain compromise, and quotes the words that say so. The code checks the quote is really in the story before trusting it, since a model can read a trend piece as an attack.

CVEs are taken from a story's title, excerpt, summary and upshot, never from the rest of the article, which often cites older flaws for background.

**Remedies** use CISA's terms: patch, mitigation only, or no patch yet. A CISA listing rules out "no patch yet", since the catalog only takes flaws with a remedy. Only an exploited flaw with no patch yet may publish below its category's bar, and only one point below.

**Compromised** follows GitHub and OSV, which keep malware apart from vulnerabilities. It has no patch status; what to do is in the upshot.

Later builds flag stories whose CVEs CISA lists afterward, and a repeat hands its flag to the copy on the site. RSS titles carry the label as a prefix ("Exploited: ", "Exploited, no patch yet: ", "Compromised: "), and each run summary counts the flags. If the catalog can't be read, the build carries on with the checked claims alone.

A flag from CISA's catalog also notes when CISA knows the flaw is used in ransomware campaigns, including when it says so after the story was flagged.

A URL in [`not-exploited.txt`](../../not-exploited.txt) is never flagged. That's how a wrong flag is retracted; see [Configuration](../setup/configuration.md).

## CVE pages

Every CVE a story on the site names gets a page in the reader, built by [`cves.py`](../../cves.py). Each has a file, `site/cves/<CVE>.json`, which the page fetches only when it opens, and a short summary in `data.json` under `cves` (name, CVSS, EPSS, CISA's listing, CISA's exploitation rating, latest event's time, the newest timeline event itself as `last` (`[group, what, when]`, for Tracked) and the newest change in the flaw's standing as `status` (an exploitation, advisory or score event, for a story's row), the name with a doubled vendor said once ("Acronis Acronis Backup" is "Acronis Backup"), trending, the affected products as `sys`, and as `poc` the day public exploit code was first counted) for the Tracked list and Exposure.

- **`sys`:** up to 12 names as "Vendor / Product", each once whatever its case. They're NVD's vulnerable products, named as CVE.org's record writes them where it spells NVD's lowercase CPE name ("paloaltonetworks" is "Palo Alto Networks"). A vendor otherwise comes from a short list in `cves.py`. Any name still all lowercase is recased word by word:
  - as CISA's catalog most often writes the word ("fortimanager" is "FortiManager"), or as a short list of brands writes it ("ruggedcom" is "RUGGEDCOM", "node.js" "Node.js");
  - in capitals when it mixes digits with three letters or fewer ("ape1808" is "APE1808"), or has three letters or fewer and no vowel ("pn", "mfp");
  - capitalized otherwise ("hub" is "Hub", "log4j" "Log4j"), short joining words ("for", "and") aside; a hyphenated word the catalog doesn't have whole is recased part by part, and CPE's escaping backslashes are dropped.

  Each affected system in a page carries the same name. When NVD lists no products yet, CVE.org's affected products stand in (kept on the page as `affected_pairs`, `[vendor, product]`, read when NVD's record changes), then CISA's catalog entry, its product split as below.
- **`poc`:** the day the first public exploit repository for the CVE was made, from PoC-in-GitHub's index (the earliest `created_at` among the repositories counted as exploit code, kept on the page as `pocs.first`); `0000-00-00` when the page has exploit code but was read before that day was kept, which counts as exploit code but is never new. It's left out when there is none.

**Exposure's suggestions:** the build also writes `site/stack-names.json` from CISA's catalog, every vendor and product with an exploited flaw and how many catalog entries name it (`vendors`: `[name, n]`; `products`: `[name, vendor, n]`). A catalog product naming several is split ("iOS, iPadOS, and macOS" is three), parentheses dropped, and generic entries ("Multiple Products") left out. `aliases` maps a product to other names readers and sources use for it (`{"NetScaler ADC": ["Citrix ADC", ...]}`), from the hand-kept `ALIASES` in `cves.py`: renames and older or marketing names of the same product, never a related product, since Exposure matches a term's aliases too. It's rewritten only when it changes.

**Sources**, all free and read without a key:

- **NVD:** the CVE's record (published and modified dates, CVSS 3.1 if NVD has it, else 4.0, the weakness, description, references, and the products its analysis marks vulnerable, with the versions that fix them) and its change history.
- **CVE.org:** when the ID was reserved and published, by whom, the weakness's name, affected products, and CISA's SSVC rating (exploitation none, proof of concept or active; automatable; technical impact). MITRE's CWE list names a weakness the record doesn't.
- **FIRST's [EPSS](https://www.first.org/epss/):** the chance of exploitation in the next 30 days, with its last 30 days, in one batched call a day.
- **CISA's catalog**, the one the flags use: when it was listed, the deadline it gave US federal agencies, its required action, and ransomware use.
- **[PoC-in-GitHub](https://github.com/nomi-sec/PoC-in-GitHub):** public exploit repositories by CVE. A repository made before the CVE was reserved is an index mismatch and is dropped, and detection, scanning and patch tools are counted apart from exploit code.
- **Hacker News**, through Algolia's search: stories naming the CVE with 20 points or more.

**The timeline** is built from the change history: the ID reserved and published; scores as NVD or CISA set them; CISA's exploitation rating as it changes; references as they're added, sorted by address and NVD's tags into exploit code (a Metasploit module or exploit database entry), vendor advisories, fixes and research write-ups (mailing lists and catalog links aren't events); and CISA's listing. EPSS adds a day it rose by 10 points or more, or crossed 50%. A day a quarter or more of the site's CVEs (at least 5) jump at once is FIRST's model changing, not news: it's left out, and kept in `data.json` under `epss_shifts` so a CVE added later skips it too. Outlets the repeat check folded into a story are recorded on each CVE they name ("Also covered by"), since repeats otherwise leave no trace. The first story on the site that reports attacks on the flaw is recorded too, as `reported` (when the site flagged it, the line the report rests on, and the story's address), and becomes "Reported exploited in the wild": the timeline keeps it after the story is pruned, and Tracked and a story's row see it. A report whose story is still on the site but no longer flagged is dropped, and the next report takes its place. The page adds the site's own stories.

Hacker News stories (the two most voted) are timeline events too.

**The brief:** Claude Haiku writes five short sections (summary, impact, exploitation, patch, mitigation) from NVD's record, the affected products, CISA's entry and rating, whether public exploit code exists, and the upshots of the site's stories on the CVE. The mitigation names the step for this product. It doesn't repeat CISA's generic required action ("apply mitigations per vendor instructions… or discontinue use"), and the brief isn't given CISA's deadline for US federal agencies, which the page shows on its own. A sentence with a figure (a version, date, count or CVE) that isn't a whole word in those sources is dropped, so "10.3.4" doesn't pass on the strength of "10.3.4.44"; a section left empty isn't shown. The brief is written again only when its sources change (a hash of them is kept with it), at most 20 a build (`BRIEF_LIMIT`).

**Trending:** in the last 7 days, 2 or more stories on the site, 3 or more pieces of coverage counting folded repeats, an EPSS jump, or a Hacker News story with 100 points or more.

**Caching:** the file is the cache. A CVE is checked daily while a story on it is under 14 days old, else weekly. A check reads NVD's record, and NVD's history and CVE.org only when the record's modified date has changed; exploit code and Hacker News are read with every check, since they change without NVD's record changing. NVD allows 5 requests in 30 seconds without a key, so a build makes at most 20 NVD calls, 6 seconds apart, never-checked CVEs first (`NVD_CALLS`, `NVD_PAUSE`, `NEW_DAYS` in `cves.py`). A file is rewritten only when its content changes, so an unchanged CVE makes no commit, and deleted when no story names the CVE. A failed lookup waits for the next build; three in a row, or a rate limit, stop the build's lookups.
