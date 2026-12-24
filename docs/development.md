# Development

This page covers running Upshot locally, testing it, and the conventions to follow when changing it. Deploys and CI are in [Hosting](architecture/hosting.md).

## Setup

You need Python, Node.js and git.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest
npm ci
node data.mjs
```

`node data.mjs` downloads the latest build's data, which `main` doesn't track ([Hosting](architecture/hosting.md#the-data-ref)). Run it again whenever you want newer stories.

## Running the site

```bash
npx wrangler dev -c wrangler.jsonc -c sync/wrangler.jsonc --infer-origin-from-routes=false --port 8788
```

This runs the site's Worker and `upshot-sync` together at `http://localhost:8788`. The `--infer-origin-from-routes=false` flag lets the Worker see the address you opened, which its same-origin check needs.

- **Articles.** The local article store is empty, so stories show their summary.
- **Fonts.** The local font bucket is empty too, so the site shows system fonts. If you have the [font files](setup/configuration.md#fonts), upload them with `--local` in place of `--remote`.
- **Sync on another device.** Sync needs HTTPS everywhere but `localhost`. Add `--local-protocol https --upstream-protocol https`, and use an address the device can reach.

## Running the build

The build needs the Claude Code CLI (`npm i -g @anthropic-ai/claude-code`) and a token from `claude setup-token`:

```bash
CLAUDE_CODE_OAUTH_TOKEN=... .venv/bin/python build.py
```

It updates the data files in your checkout, and doesn't push or deploy anything.

## Tests

```bash
.venv/bin/pytest -q
node --test 'tests/*.test.js'
```

These run offline, with feeds, the model and outside services scripted. CI runs them on every pull request.

| Tests | What they cover |
| ----- | --------------- |
| [`test_pipeline.py`](../test_pipeline.py) | Whole builds, checked against [the pipeline](architecture/pipeline.md)'s rules |
| `test_build.py`, `test_cves.py`, `test_editions.py`, `test_audio.py` | Each script's own rules |
| `tests/*.test.js` | The Worker, extraction, sync, offline caching, asset versions and these docs |
| [`tests/test_smoke.py`](../tests/test_smoke.py) | The site in a real browser |

The browser tests need the dev server running:

```bash
.venv/bin/pip install playwright axe-playwright-python pytest-xdist
.venv/bin/python -m playwright install chromium
SMOKE_URL=http://127.0.0.1:8788 .venv/bin/pytest -q -n auto tests/test_smoke.py
```

They fail on any console error, CSP violation or WCAG 2.2 AA problem. Drop `-n auto` to debug one test at a time.

The browser tests run on the latest build's news, which changes every hour. A test that needs a particular story (an exploited one, a Hacker News pick, a short topic) adds it with `open_site`'s `patch` instead of expecting the news to hold one. A failed CI run keeps its `data.json` as the `smoke-data` artifact; copy it over `site/data.json` to run the failure again.

## Conventions

- **Changing a script.** Scripts are cached for a year under an address that includes their hash. After a change, `node --test` fails and prints the new address, or the new CSP hash for an inline script.
- **Changing a reader rule.** Every publisher has a test page in `tests/fixtures/`. When a page breaks the reader, [save it the same way](setup/configuration.md#feeds), then fix `tidy()`. Match what the element is, never a site's name or class.
- **Renaming a topic.** Its id is used in `build.py`, `editions.py`, `app.js`, `stack.js` and the `--cat-*` colors, so change them all together. Map the old name to the new one in `build.py` and `app.js` until a build has rewritten every stored story.
- **Adding a synced setting.** The sync server accepts any short name and value, but at most 8 in one request (`MAX_PREFS` in `sync/account.js`). The page sends them all when sync is turned on.
- **Changing sync's storage.** Tables are made with `CREATE TABLE IF NOT EXISTS`, so a new column also needs an `ALTER TABLE`. A new Durable Object class needs an entry in `migrations` in [`sync/wrangler.jsonc`](../sync/wrangler.jsonc).

## Writing docs

The docs explain what Upshot does, why it's built that way, and how to run it. They describe the current state, not its history.

- **Update the docs** when a change affects how someone understands, runs or safely changes Upshot. A change to a button, menu or animation doesn't need one.
- **Put implementation details in a code comment,** beside the code they describe.
- **State each fact on one page** and link to it from the others.
- **Keep paragraphs and list items to 80 words.** `tests/docs.test.js` checks this, and that every link works.

## The architecture diagram

The diagram is drawn by [`upshot_architecture.py`](architecture/diagram/upshot_architecture.py). Edit the script, never the `.drawio` file, then regenerate it and export the images:

```bash
npm ci
python3 docs/architecture/diagram/upshot_architecture.py
mkdir -p /tmp/diagram && cp docs/architecture/diagram/upshot-architecture.drawio /tmp/diagram/
docker run --rm -u "$(id -u):$(id -g)" -e HOME=/tmp -v /tmp/diagram:/data rlespinasse/drawio-export -f svg --svg-theme light --embed-svg-fonts false --remove-page-suffix -b 20 -o export /data
docker run --rm -u "$(id -u):$(id -g)" -e HOME=/tmp -v /tmp/diagram:/data rlespinasse/drawio-export -f png -s 1.5 --remove-page-suffix -b 20 -o export /data
cp /tmp/diagram/export/upshot-architecture.{svg,png} docs/architecture/diagram/
```

Update the alt text in [the overview](architecture/overview.md) to match, since it describes the diagram for screen readers.
