# The reader

The reader shows a story's article on the site itself, starting with its upshot. This page covers where the text comes from and how other sites' content is shown safely. CVE pages open in the same pane; they're covered in [Security coverage](security.md#cve-pages).

## Where an article comes from

The build extracts each article once and stores it in Cloudflare KV. Opening a story calls `/api/read`, which returns the stored copy, so a reader never contacts the publisher for the text.

[`extract.mjs`](../../extract.mjs) uses the first source that works:

1. **The feed,** when it carries the whole article with its pictures.
2. **The publisher's page,** read with Mozilla's [Readability](https://github.com/mozilla/readability).
3. **The feed's shorter entry,** when the page is blocked.

A story with no stored text shows its summary and a link to the original. Stored text expires after 100 days, shortly after the story leaves the site.

## The lead picture

Readability drops the picture many sites place above an article, so the build keeps it separately. It must be at least 600 pixels wide and appear on the page itself. Logos, share cards made only for link previews, and a picture another story already uses are left out.

## Links in an article

A plain click on a link opens the linked page in the reader too. The Worker fetches the page through `/api/link`, and the browser extracts it, since parsing takes more CPU than the Worker has. A modified or middle click opens the site itself.

A page that can't be shown as an article gets a card with a link to the original.

## Content safety

Articles are other sites' HTML, so they're treated as untrusted:

- **Cleaned.** Scripts, frames, styles, event handlers and hidden elements are removed.
- **Sandboxed.** The article is drawn in a sandboxed frame. The only script inside is the site's own, admitted by a nonce made for each article.
- **Restricted.** A strict Content-Security-Policy in [`site/_headers`](../../site/_headers) covers every page.
- **Limited fetching.** `/api/link` fetches only addresses that a stored article links to, so it can't be used as an open proxy. The build fetches only public addresses, and checks every redirect.

Article pictures load from the publishers' servers, so a publisher can see those requests. Upshot has no login and no tracking of its own.

## Listen

Listen plays a story's [audio](pipeline.md#audio), with the paragraph being read highlighted. Clicking another paragraph plays from there. The button appears only on a story that has audio.

The highlight relies on the page having the same blocks the audio was timed by. If they differ, the audio plays without it. `site/edition.js` is shared by the page and the Audio workflow so that editions always match.

## Picking up where you left off

A story reopens at the paragraph last read, and its audio a few seconds before where it stopped. Both are kept on the device for the last 100 stories, and can be turned off in Settings.

## Shared links

`/read/<slug>` serves the home page, and the Worker fills in the story's title, summary and link-preview tags. The Worker and `app.js` must build a slug the same way; a test keeps them in step.

A story that has left the site shows a message saying so, unless the reader saved it.
