# Architecture

Upshot is a static site whose data is rebuilt every hour. This page shows how the pieces fit together.

## How it fits together

<a href="diagram/upshot-architecture.png" target="_blank" rel="noopener" title="Open the full-size diagram"><img src="diagram/upshot-architecture.svg" alt="Upshot's architecture in four rows, each a place, read left to right. Outside: publisher feeds, Claude Haiku (which scores and summarizes stories, writes CVE briefs and writes the Weekly Upshot), the CVE sources (CISA's list of exploited vulnerabilities, NVD, CVE.org, EPSS, public exploit code and Hacker News), the publishers' article pages and the Kokoro voice model. GitHub: the build workflow fetches the feeds, has Claude Haiku score each new story, flags exploited flaws and updates each CVE's page from the CVE sources, then pulls each kept article, stores its text in Workers KV and pushes data.json, the CVE pages and, each Monday, the Weekly Upshot's edition to the repository's data ref; then the audio workflow downloads the Kokoro model, reads each story's text from KV, voices each new edition and uploads the audio to the audio bucket. Cloudflare: the Site Worker's cron starts the build, which then deploys the Worker; the Worker reads articles from KV and passes read state to upshot-sync, which keeps it in a Durable Object per reader; a change to sync/ deploys upshot-sync, outside the hourly run. Browser: the page loads from the Worker, shows articles, CVE pages and Weekly Upshot editions in the reader, plays audio straight from the bucket, and keeps read, saved and tracked state in the browser; the Durable Object tells your other devices when something changes. A zoomed-in view follows read state from one device to the rest: mark a story read, send the changes, merge them, tell the other pages, catch up."></a>

There's no server or database to look after. Upshot has three pieces:

1. **The build.** A GitHub Actions job runs [`build.py`](../../build.py) every hour. It fetches the feeds, has Claude Haiku score each new story, stores the articles, and deploys the site with the new data. A second workflow then voices new stories. See [The pipeline](pipeline.md).
2. **The Workers.** The Site Worker serves the static page and the stored articles from Cloudflare. A second Worker, `upshot-sync`, keeps a reader's devices in step. See [Hosting](hosting.md) and [Sync](sync.md).
3. **The page.** Plain HTML and JavaScript, with no framework, show the stories. What you've read stays in your browser unless you turn on sync. See [The site](site.md), [The reader](reader.md) and [Security coverage](security.md).

Articles are extracted during the build, not when a story is opened, because parsing a page takes more CPU than a Worker gets per request on the free plan.
