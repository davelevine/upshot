# Running your own copy

This guide sets up your own copy of Upshot: a fork that builds every hour on GitHub Actions and serves from Cloudflare Workers.

## Before you start

- **A GitHub account**, to fork the repository and run the build.
- **A Cloudflare account.** The Workers, KV namespace and Durable Objects Upshot uses fit in the free plan.
- **A Claude Pro or Max subscription.** The build calls Claude through the Claude Code CLI with a token from your subscription, so there's no API key or per-token bill.
- **The Claude Code CLI**, signed in to that subscription, to create the token in step 3.
- **About fifteen minutes.**

## Setup

1. **Fork the repository** and enable workflows in the fork's **Actions** tab (GitHub turns them off in new forks).

2. **Create the `production` environment.** Under **Settings → Environments → New environment**, name it `production`, and under **Deployment branches and tags** choose **Selected branches and tags** and add `main`. The secrets below that can change things go in it, so only `main` can use them ([Hosting](../architecture/hosting.md#secrets)). Repository secrets work too, but any branch can read those.

3. **Create the Claude token.** Where you're signed in to Claude Code, run:

   ```bash
   claude setup-token
   ```

   Add the token as the secret `CLAUDE_CODE_OAUTH_TOKEN` in the `production` environment (**Settings → Environments → production → Add environment secret**). It lasts about a year; when builds start failing with "every scoring call failed", run it again and replace the secret.

4. **Create a Workers KV namespace** for article text, before connecting Cloudflare, so the first deploy doesn't point at someone else's. Put its ID in both `kv_namespaces` entries in [`wrangler.jsonc`](../../wrangler.jsonc); it isn't a secret.

   Create a Cloudflare API token with **Workers KV Storage: Edit** (the build stores articles) and **Workers Scripts: Edit** (Actions deploys the site every hour, and `upshot-sync`), and **Workers R2 Storage: Edit** if you'll turn on Listen's audio ([Configuration](configuration.md#audio)). Add it as `CF_API_TOKEN` in the `production` environment, and `CF_ACCOUNT_ID` and `CF_KV_NAMESPACE_ID` as repository secrets (**Settings → Secrets and variables → Actions**). Without them the site deploys only when you push to `main`, so it doesn't pick up each hour's stories, and the reader only shows summaries.

5. **Connect Cloudflare Workers.** In `wrangler.jsonc`, set `routes` to your domain, or delete it and set `workers_dev` to `true`.

   The site's Worker binds to `upshot-sync`, so deploy that first: **Actions → Deploy sync → Run workflow**. Then, in Cloudflare, go to **Workers & Pages → Create → Import a repository**, pick your fork, and name the Worker `upshot` (it must match `name` in `wrangler.jsonc`). Set the build command to `node data.mjs` and leave the deploy commands at their defaults. `main` holds only code: the build keeps its data in your fork's `refs/data/latest`, and `node data.mjs` lays it over the clone ([Hosting](../architecture/hosting.md#the-data-ref)). Add the build variable `DATA_REPO` set to `<you>/upshot` (used when the clone has no git remote), and set `SITE_URL` there too so `og:image` points at your domain.

   The ref doesn't exist until the first build in step 8 creates it, so until then this deploy fails at `node data.mjs`. That's expected.

6. **Set `SITE_URL`** as a repository variable (**Settings → Secrets and variables → Actions → Variables**), for example `https://news.example.com`. The build uses it for the RSS feeds' links and the link-preview image.

7. **Make it yours:** the GitHub links, `og:url` and the canonical link in `site/index.html`, the README badges, and [`feeds.opml`](../../feeds.opml).

8. **Run the first build** from **Actions → Build → Run workflow** on `main`, with `backfill_days` set to `30` to fill in the last month (as far back as each feed still lists). The build creates `refs/data/latest` and deploys the site itself.

## Check that it worked

- The Build run finishes, having pushed `site/data.json`, the RSS feeds and the rest of its output to `refs/data/latest`, and its Deploy step succeeds. Each hourly run does the same, and a failed deploy fails the run, so GitHub emails you.
- Your site loads with the last month's stories.
- Opening a story shows the article in the reader. If it shows only the summary, check the three `CF_` secrets from step 4.

## Next

- [Configuration](configuration.md): settings, keeping the hourly schedule on time, feeds and fonts.
- [Hosting](../architecture/hosting.md): deploys, workflows and secrets.
