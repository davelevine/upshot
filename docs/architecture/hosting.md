# Hosting

Upshot is served by Cloudflare Workers and built and deployed from GitHub. This page explains how the site's Worker is set up, how a change reaches production, and how failures show up.

## The Worker

[`worker.js`](../../worker.js) serves the static files from `site/`, answers `/api/read` from KV, fetches a page an article links to for `/api/link` ([The site](site.md#the-reader)), writes a reader's Exposure as an RSS feed for `/stack-feed` ([The site](site.md#exposure)), names the pages of stories (`/read/<slug>`), CVEs (`/cve/<ID>`) and Weekly Upshot editions (`/week/<monday>`) for link previews ([The site](site.md#the-reader)), and About at `/about` ([The site](site.md#newcomers)), passes `/api/sync` and `/api/auth/*` to `upshot-sync`, and starts the build on a cron trigger ([Configuration](../setup/configuration.md)). Pages get a per-request CSP nonce, so a page is always sent whole, with no ETag: a 304 would pair the new nonce with the cached page and keep its old title. Their `og:image` gets `?v=` and a hash of `og.png`'s ETag, because Slack and iMessage cache link previews by address for days; `index.html` names plain `/og.png`. Each isolate asks for the ETag once, since only a deploy changes the image. A story or edition that isn't in `data.json`, or an address under `/cve/` that isn't a CVE ID, still gets the home page with status 200, so `app.js` can say it's gone and the console stays clean, but its title and link-preview tags say so and it carries `noindex`. A well-formed CVE ID no story names is named after the CVE, since its page shows NVD's record. These pages and `/stack-feed` read `data.json` through one copy parsed per isolate, kept until the asset's ETag changes: the Worker asks with `If-None-Match`, and an unchanged file comes back as an empty 304. [`wrangler.jsonc`](../../wrangler.jsonc) sets the `ARTICLES` KV binding, the `FONTS` R2 binding, the `SYNC` service binding, the custom domain, and Workers Logs.

### Caching

Pages and `data.json` are revalidated on every load, so a deploy or a new build shows at once; the inline script in `index.html`'s head starts the `data.json` request before `app.js` has loaded. `app.js`, `stack.js` and `edition.js` are loaded as `/<name>?v=<hash>` and kept for a year, so a repeat visit doesn't ask for them at all: [`tests/assets.test.js`](../../tests/assets.test.js) fails until `index.html` carries the hash of each current file, and names the value. `readability.js` is the same, its hash carried in `app.js`, which loads it. Icons are kept a day, the fonts from R2 a year (a changed font gets a new name), and a stored article a day. `/sw.js`, the service worker for [offline reading](site.md#offline), is sent `no-cache`, so a changed worker takes over on the next load, and the CSP's `worker-src 'self'` lets only that file register as one. The service worker asks for pages and `data.json` from the network first, so its cache never serves them while the network answers.

## Audio

Listen's audio, which the Audio workflow makes ([The pipeline](pipeline.md#audio)), is served straight from a public R2 bucket, `upshot-audio`, on its own domain, `audio.upshot.me`. The Worker never touches it. The account is on the free Workers plan, whose 100,000 requests a day are shared by the whole site, so audio through the Worker could use them up and take the site down until midnight UTC; straight from R2, the worst case is a small bill.

- **Reads.** R2 allows 10 million reads a month for free, and downloads are always free.
- **Caching.** A cache rule caches everything on the audio domain. Each story's files are sent with a year's `immutable` Cache-Control and never overwritten (a story voiced again gets new names), so repeat listens rarely reach R2. The index, which changes as stories are voiced, is cached for five minutes.
- **Abuse.** A WAF rule blocks any request to the audio domain with a query string, or with a method other than GET and HEAD, so the cache can't be bypassed by varying the address.
- **Storage.** A lifecycle rule deletes objects 100 days after upload, as KV expires article text. The 20-story daily cap and the 20-minute reading cap keep storage under R2's free 10 GB in practice.
- **Spending.** R2 has no spending cap, so a usage-based billing notification is set for R2.
- **CORS.** The bucket allows GET from the site's origin, for the page to read a story's timings.

## Deploys

- **The site.** Once it has pushed the data ref, the hourly build uploads a new version of the Worker with `wrangler versions upload` (the code, its bindings and `site/` with the new data) and sends it all traffic with `wrangler versions deploy`, using `CF_API_TOKEN`. A version doesn't carry routes, the custom domain or the cron trigger, so the build never changes them and the token needs only Workers Scripts: Edit; a change to those in `wrangler.jsonc` takes effect on the next push to `main`, through Workers Builds. The upload is of `main`'s latest code, so a PR merged during the build stays live. Cloudflare Workers Builds also deploys every push to `main`, and builds a preview for every other branch, with its URL on the PR. Its build command, `node data.mjs`, lays the data ref over the clone, so a code deploy or a preview carries the latest data when it starts. A push to `main` in the minute or two before the hourly build pushes its data ref can finish deploying after the build does, leaving the previous hour's data live until the next build; the ref itself is unaffected.
- **`upshot-sync`.** Deployed by GitHub Actions when a push to `main` changes `sync/` or the npm packages, after sync's unit tests pass. Cloudflare makes no previews for a Worker with a Durable Object, which is why sync is a separate Worker. Previews share the live `upshot-sync`, but session cookies belong to the host that set them, so a preview's syncs stay apart from the live site's.

### The data ref

`main` holds only code. Each hourly build's output is the single commit of `refs/data/latest`, and `.gitignore` keeps those files out of `main`. The ref isn't a branch, so Workers Builds doesn't build it and GitHub's branch list doesn't show it. Its commit has no parent and holds only the generated files: `site/data.json`, `site/cves/`, `site/weeks/`, `site/icons/`, `site/stack-names.json`, the four RSS feeds, `site/og.png` and `state.json`. The build starts by laying the ref over its checkout, makes the new commit from an index of its own, skips the push when the ref already holds the same files, and force-pushes it with the deploy key, so the ref's history stays at one commit. The ruleset covers only `main`, so the force-push is allowed.

[`data.mjs`](../../data.mjs) lays the data ref over a checkout of the code. It fetches the ref with `git fetch --depth 1 origin refs/data/latest` and replaces those paths with the commit's copies, removing any the commit doesn't have. Without git, or when the fetch fails, it asks GitHub's API for the ref's commit and downloads that commit's tarball from `codeload.github.com` instead, for the repository in `GITHUB_REPOSITORY`, else the `origin` remote, else the `DATA_REPO` variable (`owner/name`). It changes no tracked file. If it can't get the ref, it exits with an error. With `--fresh-ok`, which the build uses, a ref that doesn't exist (GitHub's API answers 404, or git finds no such ref when there's no repository to ask) is a warning and the build starts from no data, as a new copy's first build does; any other failure still stops the build, so it never starts over by mistake. Workers Builds, the smoke job and the Audio workflow run it with no flag.

## Workflows

| Workflow | Runs on | What it does |
| -------- | ------- | ------------ |
| [Build](../../.github/workflows/build.yml) | Hourly, manual, PRs | Fetches, scores, pushes the data ref and deploys the site. Not on PRs: its token can write to the repo, and a PR runs the PR's code. Manual runs take an optional `backfill_days`, and `edition_weeks` for older Weekly Upshot editions. |
| Build › smoke | PRs | Read-only. Lays the data ref over the PR's checkout with `node data.mjs`, then runs the Python and JavaScript tests and the browser smoke test against `wrangler dev` ([Development](../development.md)). |
| [Deploy sync](../../.github/workflows/deploy-sync.yml) | Push to `main`, manual | Runs sync's unit tests, then `wrangler deploy -c sync/wrangler.jsonc`. |
| [Audio](../../.github/workflows/audio.yml) | After each build, manual, PRs | Checks out `main`, takes its data from the data ref (`node data.mjs`), voices editions, then stories, without audio and uploads them to the audio bucket. Manual runs take an optional `budget_minutes`, for a backfill. On PRs that change it, a dry run voices two stories and uploads nothing. Outside PRs, runs only when `AUDIO_URL` is set. |
| [Watch](../../.github/workflows/watch.yml) | Every 30 minutes, manual | Fails when the live site's `data.json` (at `SITE_URL`) is more than two hours old, so GitHub emails you. Needs no secrets. Manual runs take an optional `max_minutes`. |

GitHub disables a public repository's scheduled workflows after 60 days without activity. Renovate's pull requests count as activity and keep the repository active.

## Secrets

Secrets in the `production` environment, which only `main` may use: `CLAUDE_CODE_OAUTH_TOKEN` for scoring with Claude, `CF_API_TOKEN` for storing articles, deploying the site and sync, and uploading audio, and `DATA_PUSH_KEY`, the deploy key that pushes the data ref. The jobs that run on `main` name the environment with `deployment: false`, so they get its secrets without recording a deployment. A branch can't get them even by editing a workflow, and a pull request's run, which runs the PR's code, names no environment.

Repository secrets: `CF_ACCOUNT_ID` and `CF_KV_NAMESPACE_ID`, which name the account and the article store. The Audio workflow's dry run on pull requests needs no token: it reads articles from the site's public reader. A pull request from a fork gets no secrets at all.

Workers Builds deploys pushes to `main` with a Cloudflare token of its own, set in the Worker's build settings. It isn't `CF_API_TOKEN`, so rolling either one leaves the other's deploys working.

[Getting started](../setup/getting-started.md) covers the Claude and Cloudflare secrets, and [Configuration](../setup/configuration.md#protecting-main) the deploy key. The Worker's secret `GITHUB_DISPATCH_TOKEN` lets its cron start the build ([Configuration](../setup/configuration.md#schedule)). Repository variables: `SITE_URL` and `SITE_TZ` ([Configuration](../setup/configuration.md#settings)), and `AUDIO_URL`, the audio bucket's address ([Configuration](../setup/configuration.md#audio)).

## When something breaks

- **A feed fails** for two weeks, goes quiet or moves: it lands in a single "Feed health" issue that closes itself once fixed, with any feeds the publisher's homepage advertises.
- **Every LLM call fails:** the run exits with an error, so GitHub emails you.
- **KV is down:** stories still publish (the reader shows a fallback until a later build stores their text), and the run is marked failed after deploying.
- **The hourly deploy fails:** the Build run fails, so GitHub emails you. The data ref already holds the build's output, so the next build or a push to `main` deploys it.
- **The Audio workflow fails:** the site is unaffected, and stories without audio have no Listen button until a later run voices them. A run cut short keeps the audio it finished.
- **The live site stops updating** (a failed Workers Builds deploy, a cron dispatch that never arrives, builds that stop): the Watch workflow fails once the live data is over two hours old, so GitHub emails you. Workers Builds itself sends no email.
- **The build is late:** when the data is over 105 minutes old, a bar at the foot of the list says when it last updated, with **Check again**.
