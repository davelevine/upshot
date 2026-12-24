# Configuration

A fork runs on the defaults. This page covers how to change them, and how to add the optional fonts and audio.

## Settings

Constants at the top of [`build.py`](../../build.py); the defaults are what the live site runs. "env" means an environment variable can override it.

| Setting | Default | What it does |
| ------- | ------- | ------------ |
| `MIN_RELEVANCE` | 8 for Security and AI, 7 for Regulation and Other, 6 for Infrastructure and Engineering | Score a story needs to be published |
| `NEWS_SOURCES` | Seven outlets | Lose ties to the original source |
| `DAILY_MAX` | 20 | Daily cap, set to catch a malfunction |
| `DEDUPE_DAYS` | 7 | Days to look back for repeats |
| `FRESH_DAYS` | 3 | Ignore older entries (env) |
| `PER_FEED` | 10 | Entries per feed per run (env) |
| `KEEP_DAYS` | 90 | Days before pruning |
| `DEAD_AFTER_DAYS` | 14 | Days of failures before a feed is reported |
| `SILENT_AFTER_DAYS` | 45 | Days without a post before a feed that still loads is reported |
| `MODEL` | `claude-haiku-5-5` | Model for all calls (env: `UPSHOT_MODEL`); the build fails if the CLI answers with another |
| `CLAUDE` | `claude` | Path to the Claude Code CLI (env: `CLAUDE_BIN`) |
| `SITE_TZ` | `America/New_York` | Time zone for dates and "Today" (env) |
| `SITE_URL` | `https://upshot.me` | The site's address (env) |
| `AUDIO_URL` | none | The audio bucket's address (env); see [Audio](#audio) |

## Schedule

GitHub's scheduler often runs late, so a cron trigger in the Worker starts the build on time. GitHub's own schedule stays as a fallback, and skips an hour the Worker already started.

To turn the cron on in a fork:

1. Create a fine-grained personal access token for the fork, with **Actions: read and write**.
2. Set `BUILD_REPO` in [`wrangler.jsonc`](../../wrangler.jsonc) to `<you>/upshot`.
3. Store the token with `npx wrangler secret put GITHUB_DISPATCH_TOKEN`.
4. After the next cron time, check that a new Build run appears in the **Actions** tab. Without the token the cron does nothing, and reports no error.

To change how often the build runs, update each of these:

- The `cron` in both `build.yml` and `wrangler.jsonc`.
- The 50-minute window in the `gate` job in `build.yml`, which stops the two schedules from building twice.
- `STALE_MINUTES` in [`site/app.js`](../../site/app.js), which decides when the page calls its data old.
- `MAX_MINUTES` in [`watch.yml`](../../.github/workflows/watch.yml), which decides when the Watch workflow fails.

## Protecting main

The ruleset in [`main-ruleset.json`](main-ruleset.json) requires a pull request with passing checks, and blocks force-pushes to `main`. A deploy key lets the build push its data; without one, it uses the workflow's own token.

To set it up:

1. Create a key pair: `ssh-keygen -t ed25519 -N "" -C upshot-data-push -f upshot-data-push`.
2. Add `upshot-data-push.pub` under **Settings → Deploy keys** with **Allow write access**.
3. Add the private key `upshot-data-push` as the secret `DATA_PUSH_KEY` in the `production` environment, then delete both files.
4. Import `main-ruleset.json` under **Settings → Rules → Rulesets → New ruleset → Import a ruleset**.

## Feeds

Each feed is one `<outline>` line in [`feeds.opml`](../../feeds.opml). Its `text` is the publisher's name on the site, and its `htmlUrl` is the page that **Settings → Sources** links to.

To add one:

1. Add its line to `feeds.opml`.
2. Save a test page, which proves the reader works on that publisher. The page's text is scrambled.

   ```bash
   node tests/fixtures/fetch.mjs "Publisher name"
   UPDATE_EXPECTED=1 node --test tests/fixtures.test.js
   ```

3. Check the diff of `tests/fixtures/expected.json`, and commit it with the page and `meta.json`. CI fails for a feed without a test page.

### Backfilling

Builds look back three days. To pull in older posts, run **Actions → Build → Run workflow** with `backfill_days` set to `30`. To write missing Weekly Upshot editions, set `edition_weeks` to the number of weeks. Both are safe to repeat, since only new stories and missing editions are processed.

### Wrong Exploited flags

Add the story's address to [`not-exploited.txt`](../../not-exploited.txt), one per line. The next build removes its Exploited or Compromised label and never sets it again.

## Fonts

A fork shows system fonts. Söhne and Domaine need a license from Klim; Literata and Atkinson Hyperlegible Next are free. To add any of them:

1. Create a private R2 bucket named `upshot-fonts`, and keep nothing else in it: the Worker can write to the whole bucket.
2. Name the files as below.
3. Upload them:

   ```bash
   for f in Sohne-*.woff2 Domaine-*.woff2 Literata-*.woff2 AtkinsonNext-*.woff2; do npx wrangler r2 object put "upshot-fonts/$f" --file "$f" --content-type font/woff2 --remote; done
   ```

| Typeface | File names, each ending in `.woff2` |
| -------- | ----------------------------------- |
| Söhne | `Sohne-Buch`, `Sohne-Kraftig`, `Sohne-Halbfett`, `Sohne-BuchKursiv`, `Sohne-HalbfettKursiv` |
| Domaine | `Domaine-DisplayMedium`, `Domaine-TextRegular`, `Domaine-TextItalic`, `Domaine-TextBold`, `Domaine-TextBoldItalic` |
| Literata | `Literata-Roman-Latin`, `Literata-Roman-LatinExt`, `Literata-Italic-Latin`, `Literata-Italic-LatinExt` |
| Atkinson | `AtkinsonNext-Roman-Latin`, `AtkinsonNext-Roman-LatinExt`, `AtkinsonNext-Italic-Latin`, `AtkinsonNext-Italic-LatinExt` |

**Never upload a changed font under an existing name.** Browsers keep each one for a year without checking. Give it a new name, and update `site/index.html`, `site/404.html` and `site/app.js`.

### Downloading the free fonts

Google Fonts lists the files in this stylesheet, under `/* latin */` and `/* latin-ext */` comments. It picks formats by browser, so the request has to look like a current Chrome:

```bash
curl -A 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36' \
  'https://fonts.googleapis.com/css2?family=Literata:ital,opsz,wght@0,7..72,400..700;1,7..72,400..700&family=Atkinson+Hyperlegible+Next:ital,wght@0,400..700;1,400..700'
```

If a file's `unicode-range` has changed, update `LATIN` and `LATIN_EXT` in `site/app.js`.

## CVE pages

Constants at the top of [`cves.py`](../../cves.py), which builds the [CVE pages](../architecture/security.md#cve-pages):

| Setting | Default | What it does |
| ------- | ------- | ------------ |
| `NVD_CALLS` | 20 | NVD calls a build makes at most; a CVE never looked up takes two |
| `NVD_PAUSE` | 6 | Seconds between NVD calls, within keyless NVD's 5 requests per 30 seconds |
| `NEW_DAYS` | 14 | A CVE with a story this young is checked daily, others weekly |
| `TREND_DAYS` | 7 | The window trending counts coverage, EPSS jumps and Hacker News stories in |
| `EPSS_JUMP` | 0.1 | A rise in a day that makes an EPSS event (crossing 50% does too) |
| `HN_MIN` / `HN_LOUD` | 20 / 100 | Points for a Hacker News story to be listed / to make the CVE trending |
| `BRIEF_LIMIT` | 20 | Briefs Claude writes per build |

## Audio

[Audio](../architecture/pipeline.md#audio) is off in a fork until these steps are done, and the Listen button doesn't show:

1. **Create the bucket.** In Cloudflare, **R2 → Create bucket**, named `upshot-audio` (the name is `BUCKET` in [`audio.py`](../../audio.py)).
2. **Give it a domain.** In the bucket's **Settings → Custom Domains**, connect a subdomain of the site's zone, for example `audio.example.com`.
3. **Expire old audio.** In **Settings → Object lifecycle rules**, delete objects 100 days after upload.
4. **Let the page read it.** In **Settings → CORS policy**, allow `GET` and `HEAD` from the site's origin.
5. **Block cache-busting.** In the zone's **Security → WAF → Custom rules**, block requests to the audio domain with a query string or another method: `(http.host eq "audio.example.com" and (http.request.uri.query ne "" or not http.request.method in {"GET" "HEAD"}))`.
6. **Cache it.** In the zone's **Caching → Cache Rules**, make everything on the audio domain eligible for cache, with the edge TTL from the origin's Cache-Control.
7. **Watch the bill.** R2 has no spending cap, so add a usage-based billing notification for R2 under **Notifications**.
8. **Let the build write to it.** Add **Workers R2 Storage: Edit** to the API token in `CF_API_TOKEN`.
9. **Let the page reach it.** Replace `https://audio.upshot.me` in `connect-src` in [`site/_headers`](../../site/_headers) with the domain, so the page can read the bucket's index and timings.
10. **Turn it on.** Set the repository variable `AUDIO_URL` to the domain, for example `https://audio.example.com`. The Audio workflow then runs after every build, and the build tells the page where the audio is.

To voice the stories already on the site, run **Actions → Audio → Run workflow** with `budget_minutes` set to `300`.

Constants at the top of `audio.py`:

| Setting | Default | What it does |
| ------- | ------- | ------------ |
| `BUDGET_MIN` | 20 | Minutes into a run after which no story starts (env: `AUDIO_BUDGET_MIN`) |
| `MAX_READING_MIN` | 20 | Longer stories get their headline and upshot only |
| `VOICE` | `af_heart` | Kokoro's voice |
| `VERSION` | 1 | The audio's format; a bump voices every story again, and needs the same change to `AUDIO_VERSION` in `site/app.js` |
