# Getting started

This guide sets up your own copy of Upshot: a fork that builds every hour on GitHub Actions and is served by Cloudflare Workers. It takes about fifteen minutes.

## Before you start

You need:

- **A GitHub account.**
- **A Cloudflare account.** The free plan is enough.
- **A Claude Pro or Max subscription.** The build uses it through a token, so there's no API key or separate bill.
- **The [Claude Code](https://claude.com/claude-code) CLI,** signed in to that subscription.

## 1. Fork the repository

1. Fork it on GitHub.
2. In the fork's **Actions** tab, enable workflows. GitHub turns them off in new forks.

## 2. Create the production environment

This keeps the important secrets available only to `main` ([Hosting](../architecture/hosting.md#secrets)).

1. Go to **Settings → Environments → New environment** and name it `production`.
2. Under **Deployment branches and tags**, choose **Selected branches and tags** and add `main`.

## 3. Connect Claude

1. Run `claude setup-token` in a terminal.
2. Add the token to the `production` environment as the secret `CLAUDE_CODE_OAUTH_TOKEN`.

The token lasts about a year. When builds fail with "every scoring call failed", repeat this step.

## 4. Set up article storage

1. In Cloudflare, create a Workers KV namespace.
2. In [`wrangler.jsonc`](../../wrangler.jsonc), put its ID in both `kv_namespaces` entries. Do this before connecting Cloudflare, so your site doesn't point at someone else's storage.
3. Create a Cloudflare API token with **Workers KV Storage: Edit** and **Workers Scripts: Edit**.
4. Add these secrets:

| Secret | Value | Where |
| ------ | ----- | ----- |
| `CF_API_TOKEN` | The API token | `production` environment |
| `CF_ACCOUNT_ID` | Your Cloudflare account ID | **Settings → Secrets and variables → Actions** |
| `CF_KV_NAMESPACE_ID` | The namespace's ID | **Settings → Secrets and variables → Actions** |

## 5. Set the site's address

1. In `wrangler.jsonc`, set `routes` to your domain. To use a free `workers.dev` address instead, delete `routes` and set `workers_dev` to `true`.
2. In GitHub, add the repository variable `SITE_URL` with the full address, for example `https://news.example.com`.

## 6. Make it yours

1. In `site/index.html`, change the canonical link, `og:url` and `og:image`. Change the GitHub link on the About page in `site/app.js`, then run `node --test tests/assets.test.js`, which prints the new script address to put in `index.html`.
2. Change the README's badges.
3. Choose your feeds in [`feeds.opml`](../../feeds.opml). A new publisher also needs [a test page](configuration.md#feeds).

## 7. Deploy the sync Worker

The site's Worker depends on this one, so it goes first. Run **Actions → Deploy sync → Run workflow**.

## 8. Connect Cloudflare

1. In Cloudflare, go to **Workers & Pages → Create → Import a repository** and pick your fork.
2. Name the Worker `upshot`, to match `wrangler.jsonc`.
3. Set the build command to `node data.mjs`. Leave the deploy commands as they are.
4. Add the build variable `DATA_REPO`, set to `<you>/upshot`.

This first deploy fails at `node data.mjs`, because there's no data until the first build.

## 9. Run the first build

Run **Actions → Build → Run workflow** on `main`, with `backfill_days` set to `30` to fill in the last month. The build creates the data and deploys the site.

## Check that it worked

- The Build run finishes without errors.
- Your site loads, with the last month's stories.
- Opening a story shows its article. If it shows only a summary, check the three `CF_` secrets.

## Next

- [Keep the hourly build on time](configuration.md#schedule), since GitHub's own schedule often runs late.
- [Protect `main`](configuration.md#protecting-main).
- [Add fonts](configuration.md#fonts) or [turn on audio](configuration.md#audio).
