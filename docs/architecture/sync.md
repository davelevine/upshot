# Sync

Sync keeps read state, saved stories and settings the same on every device, with no account, email or password. It runs in a second Worker, `upshot-sync` ([`sync/`](../../sync/)), and a browser that never turns it on never uses it.

## Pairing

1. On the first device, choose **Generate a code** in Settings › Sync. The code has eight characters and works once, for ten minutes.
2. On the other device, choose **Enter a code** and type it in, or scan the QR code and press **Continue**.

Scanning never joins by itself, so a link from someone else can't add a device to their sync.

Any device can remove another in Settings › Sync. When only one is left, the sync and its data are deleted. There's no recovery, but turning sync on again starts a new one.

## What syncs

| Data | When two devices differ |
| ---- | ----------------------- |
| Read state | The newest change to each story wins |
| Saved stories and tracked CVEs | The newest save or removal of each wins |
| Exposure | The newest version of the whole list wins |
| Muted words and publishers | The newest version of the whole list wins |
| Settings such as the theme, typeface and hidden topics | The newest change to each wins |

Text size, fluid width and full screen stay on the device, since they suit a screen rather than a reader.

**When a device joins,** it takes the sync's read state and settings, so a new phone can't mark a laptop's unread stories as read. Saves are combined instead, so joining never loses one.

## How it works

- **One Durable Object per reader** holds their devices and data in SQLite. It handles one request at a time, so two devices can't overwrite each other.
- **The server's answer wins.** The page sends only what changed, then takes the server's version, so even a device with a wrong clock ends up agreeing.
- **Changes are pushed** over a WebSocket while a tab is visible. A quiet connection hibernates and isn't billed.
- **Each device has a session cookie** that scripts can't read. It lasts 400 days and is renewed by each sync. The server stores only a hash of it.

## Limits

On Cloudflare's free plan, going over a limit makes calls fail until midnight UTC instead of adding to a bill. These limits make that hard for one script to cause:

| Limit | Value |
| ----- | ----- |
| Turning sync on and entering codes | 30 a minute per address |
| Everything else | 120 a minute per address |
| One sync request | 300 read-state changes and 300 saves, up to 128 KB |
| Read state kept | 2,000 stories, for 120 days |
| Saves and tracked CVEs | 5,000, never dropped |
| A sync no device uses | Deleted after 400 days |

Requests that change anything must come from the site's own origin.

A determined script with a valid session can still use up the day's writes. A write budget for each reader would prevent that, but isn't worth its complexity at this size.

## Why it's built this way

- **Durable Objects, not KV.** KV is eventually consistent, so two devices syncing through different locations could overwrite each other.
- **A session cookie, not local storage.** Safari clears script storage after a week away; a cookie set by the server survives.
- **Codes, not accounts.** Cloudflare Access works only for emails on an allowlist.
- **Codes, not passkeys.** A passkey in one password manager isn't visible to another, so adding a device would need a code anyway.
