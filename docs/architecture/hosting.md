# Hosting

Upshot is served by Cloudflare Workers, and built and deployed from GitHub. This page covers the Worker, how changes reach production, the secrets involved, and what happens when something fails.

## The Worker

[`worker.js`](../../worker.js) serves the static files in `site/` and handles these routes:

| Route | What it does |
| ----- | ------------ |
| `/api/read` | Returns an article's stored text from KV |
| `/api/link` | Fetches a page that a stored article links to |
| `/read/…`, `/cve/…`, `/week/…`, `/about` | Serve the home page with that page's title and link preview |
| `/stack-feed` | Returns a reader's [Exposure](security.md#exposure) as an RSS feed |
| `/fonts/licensed/…` | Returns a font from a private R2 bucket |
| `/api/sync`, `/api/auth/…` | Pass to `upshot-sync` |

Its cron trigger starts the hourly build. Bindings, routes and the cron are set in [`wrangler.jsonc`](../../wrangler.jsonc).

- **Pages have no ETag.** Each carries a new CSP nonce, which a 304 would pair with the old cached page.
- **A script must match its address.** While a deploy spreads, a page from the new version can get a script from the old one. A script whose contents don't match its `?v=` hash is sent `no-store`, so the browser runs it once and doesn't keep it for a year.
- **A missing story returns 200, not 404.** The page itself says the story is gone, and it's marked `noindex`. A 404 would show as an error in the browser's console.

## Caching

| What | Browser cache | Why |
| ---- | ------------- | --- |
| Pages and `data.json` | Checked on every load | A new build shows at once |
| `app.js` and the other scripts | A year | Their address includes a hash of their contents |
| Fonts | A year | A changed font gets a new name |
| Articles and icons | A day | They rarely change |
| `sw.js` | Checked on every load | A new service worker takes over at once |

## Deploys

| What | When | How |
| ---- | ---- | --- |
| The site, with new data | Every hour | The Build workflow |
| The site, with new code | Each push to `main` | Cloudflare Workers Builds |
| A preview | Each push to another branch | Cloudflare Workers Builds, with the address on the PR |
| `upshot-sync` | A push to `main` that changes `sync/` or the npm packages | The Deploy sync workflow |

- **Routes, the domain and the cron change only on a push to `main`.** The hourly deploy uploads just the code and data, so its token needs fewer permissions.
- **Sync is a separate Worker** because Cloudflare makes no previews for a Worker with a Durable Object.
- **A push can briefly bring back old data.** If it lands just before the hourly build finishes, the previous hour's stories can stay live until the next build.

## The data ref

`main` holds only code. Each build's output is the single commit of `refs/data/latest`, which the next build force-pushes over, so the repository doesn't grow. It's a ref rather than a branch so that Workers Builds doesn't deploy it.

[`data.mjs`](../../data.mjs) lays that data over a checkout. Deploys, tests and local development all run it. It stops with an error if it can't get the data; only the build passes `--fresh-ok`, which lets a new fork start with none.

## Audio

Listen's audio is served from a public R2 bucket on its own domain, not through the Worker. The free Workers plan allows 100,000 requests a day for the whole site, and audio could use them up and take the site down. From R2, the worst case is a small bill.

These limits keep that bill small:

- **Cached for a year.** Audio files never change, so repeat plays rarely reach R2.
- **Query strings are blocked,** so the cache can't be bypassed.
- **Deleted after 100 days,** like the stored articles.
- **A billing alert is set,** since R2 has no spending cap.

## Workflows

| Workflow | Runs | What it does |
| -------- | ---- | ------------ |
| [Build](../../.github/workflows/build.yml) | Hourly, or by hand | Builds the data, pushes it and deploys the site |
| Build › smoke | On PRs | Runs every test, including the browser tests |
| [Deploy sync](../../.github/workflows/deploy-sync.yml) | On a push to `main`, or by hand | Tests and deploys `upshot-sync` |
| [Audio](../../.github/workflows/audio.yml) | After each build, or by hand | Voices new stories. On a PR that changes it, does a dry run |
| [Watch](../../.github/workflows/watch.yml) | Every 30 minutes | Fails when the live data is over two hours old |

GitHub disables scheduled workflows in a public repository after 60 days without activity. Renovate's pull requests keep this one active.

## Secrets

| Name | Kept in | Used for |
| ---- | ------- | -------- |
| `CLAUDE_CODE_OAUTH_TOKEN` | `production` environment | Calling Claude |
| `CF_API_TOKEN` | `production` environment | Storing articles and audio, and deploying |
| `DATA_PUSH_KEY` | `production` environment | Pushing the data ref |
| `CF_ACCOUNT_ID`, `CF_KV_NAMESPACE_ID` | Repository secrets | Naming the account and the article store |
| `GITHUB_DISPATCH_TOKEN` | The Worker | Starting the hourly build |

- **Only `main` can use the `production` environment,** so a branch can't read its secrets even by editing a workflow.
- **The build doesn't run on PRs,** because it can write to the repository and a PR runs the PR's own code.
- **Workers Builds has its own Cloudflare token,** set in the Worker's build settings. Replacing it doesn't affect `CF_API_TOKEN`, or the other way around.

The repository variables `SITE_URL`, `SITE_TZ` and `AUDIO_URL` are in [Configuration](../setup/configuration.md#settings).

## When something breaks

A failed workflow run makes GitHub send an email.

| Problem | What readers see | How it shows up |
| ------- | ---------------- | --------------- |
| A feed fails, goes quiet or moves | Nothing | A "Feed health" issue, which closes itself once fixed |
| Every Claude call fails | No new stories | The Build run fails |
| KV is down | New stories without their article | The Build run fails after deploying |
| The hourly deploy fails | Older stories | The Build run fails; the next one deploys the data |
| The audio fails | New stories without Listen | The Audio run fails; a later one catches up |
| The live site stops updating | A notice that the data is old | The Watch run fails |
