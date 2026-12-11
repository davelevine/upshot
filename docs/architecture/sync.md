# Sync

Sync keeps what you've read, what you've saved for later and how Upshot looks the same on every device, with no account, email or password. It runs in a second Worker, `upshot-sync` ([`sync/`](../../sync/)), which the Site Worker reaches over a service binding.

## Pairing

**Sync your reading** in the menu has two buttons:

- **Generate a sync code** turns sync on and shows an eight-character code, good once for ten minutes.
- **Already have a sync code?** adds this device to a sync.

On a computer, the code also comes as a QR code that a phone's camera opens with the code filled in; the phone joins once you press Continue, so a link someone else sends can't join you to their sync. If the scan opens in an app's built-in browser, which keeps its own storage, the code is shown for you to enter in your real browser instead.

Once a device syncs, the menu item becomes **Sync settings**, with a line under it saying when it last synced. Sync runs by itself, so it has no button of its own; while it's failing, a dot on the menu's button says so.

## How it works

- **Sessions.** Each device holds a session cookie the page can't read (`HttpOnly`, 400 days, renewed by each sync). Only a hash of its token is stored.
- **One Durable Object per reader** holds their devices and read state in SQLite. It handles one call at a time, so two devices syncing at once can't overwrite each other. A second Durable Object holds the codes.
- **The server's merge wins.** The page sends only what changed, and takes the server's answer over its own unless that story changed again locally. A device with a wrong clock still ends up agreeing.
- **A joining device takes the sync's read state.** Entering a code replaces the device's read state rather than merging it, so a new phone can't mark a laptop's unread stories as read. It takes the sync's preferences too, so it looks like the other devices from the start.
- **Changes are pushed.** While a tab is visible, the page holds a WebSocket to the Durable Object, using Cloudflare's hibernation API, so a quiet connection isn't billed. Hiding the tab closes it.
- **Read later syncs on its own.** Saves go in the same request as read state but are merged apart from it, each story's newest save or removal winning, so saving a story on one device never changes whether another has read it. Joining by code keeps the device's saves and adds the sync's, since a save is never an absence. A save is `[saved, when, card]`: the card holds the story's title, publisher, summary, upshot, publish time and topic, so the save outlives the story on the site. A save without a card, from an older page, keeps the card the server already has; removing a save drops it. A card for a save made before saves had them goes in with the save's own time, so it changes nothing else, and a removal made since still wins. A tracked CVE is saved the same way, under its NVD address, and opening a tracked CVE's page marks `<NVD address>#<latest event>` read, so what's new on it syncs too.
- **Exposure syncs as one list.** It goes with the same request as `[terms, when, { not, signals }]`, and the server keeps the newest version, as it does a display setting; a page from before exclusions and filters sends `[terms, when]`, and the exclusions and filters already kept stay. Fields the server doesn't know in the third part are ignored, never refused, since a refused request costs the page that batch of marks. Joining by code takes the sync's stack, unless the sync has none yet, in which case the joining device's goes in. Up to 50 terms and 50 exclusions of 80 characters each, and 12 filters.
- **Muted words and publishers sync as one list,** `[words, publishers, when]`, the newest edit kept, as Exposure's is. A page from before mutes sends none. Up to 50 of each, of 80 characters.
- **Preferences follow the reader.** The theme, the article's typeface, Hide read stories, the topics and lists turned off in Settings, its reading switches and Listen's speed sync, each one's newest change winning, and every open tab follows. The server takes only short lowercase values (`[a-z0-9-]`, up to 24 characters), so the topics and lists off go as one value of one-letter codes, the reading switches as the letters of those off, and the speed as `100`, `125` or `150`. Text size, fluid width and full screen stay with the device, since they suit a screen rather than a reader. The sync server stores them as one small record and accepts any short setting name and value, up to 16 settings, so a new preference on the page needs no change there.
- **No cost without sync.** A browser that never turns sync on never calls `/api/sync`.

## Managing devices

**Sync settings** lists devices by browser and system ("Safari on iPhone") and when each last synced. Any device can remove any other; this device leaves with **Turn off sync on this device**, and keeps what it has read.

A sync needs two devices. When a removal leaves one, the sync and its data are deleted. A reader no device has used for 400 days is deleted too. There's no recovery, but sync can always be turned on again.

## Limits

On the Free plan a limit makes calls fail until midnight UTC instead of adding to a bill, so the limits keep one script from using up the day cheaply:

- Turning sync on and entering codes: 30 a minute per address. Everything else, including syncs and live connections: 120 a minute.
- Requests that change something, and live connections, must come from the site's own origin. A sync carries at most 300 read-state changes and 300 saves, each card up to 2 KB, in a body up to 128 KB.
- A reader keeps read state for at most 2,000 stories, the oldest going first, and up to 5,000 saves and tracked CVEs. A save is never dropped: it stays until it's removed. Read state and removals untouched for 120 days are dropped, and at 5,000 an old removal makes way for a new save; with none left, the new save is turned down. The page says so before sending one.
- A socket that sends anything is closed.

A determined script with a session can still use up the day's 100,000 row writes. A per-reader write budget would close that, and isn't worth it at this size.

## Why it's built this way

- **Durable Objects, not KV.** KV is eventually consistent, so two devices syncing through different locations could overwrite each other.
- **A session cookie, not a key in local storage.** Safari clears script storage after a week away; a server-set cookie survives it.
- **Codes, not accounts.** Cloudflare Access only works for allowlisted emails.
- **Codes, not passkeys.** A passkey in one password manager isn't visible to another, and adding a device would need a code anyway.
