# Jellyfin progress badge

[![CI](https://github.com/HandyS11/jellyfin-progress-badge/actions/workflows/ci.yml/badge.svg)](https://github.com/HandyS11/jellyfin-progress-badge/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Jellyfin's poster badge only tells you how many episodes (or movies) are **left**. It caps at
`99+`, and once you're done it becomes a tick. You can't see how far along you are, or how big the
show or collection is.

This script replaces that badge on **series, season and collection** posters with
`watched/total`:

| Situation          | Jellyfin | With this script |
|--------------------|----------|------------------|
| Nothing watched    | `35`     | `0/35`           |
| Partly watched     | `17`     | `7/24`           |
| Big show           | `99+`    | `150/204`        |
| Everything watched | `✓`      | `✓ 24`           |

Every user sees their own progress. It is a single browser script for the
[JavaScript Injector](https://github.com/n00bcodr/Jellyfin-JavaScript-Injector) plugin, with no
server code and no build step.

## Install

1. Install **JavaScript Injector**:
   1. In Dashboard → Plugins → Repositories, add
      `https://raw.githubusercontent.com/n00bcodr/jellyfin-plugins/main/manifest.json`.
   2. Install the plugin from the catalog.
   3. Restart Jellyfin.
2. In Dashboard → Plugins → JavaScript Injector, add a custom script:
   - Name: `Progress badge (watched/total)` (any name works).
   - Script: the whole content of [`progress-badge.js`](progress-badge.js).
   - **Enabled** and **Requires authentication** on. The script only runs for logged-in users
     and is only served to them.
3. Save, then reload Jellyfin in the browser or app.

To update, paste the new file over the old one. To turn it off, untick **Enabled**.
Tested with Jellyfin 12.4 and JavaScript Injector 4.1.

## Where it shows

| Shows the new badge | Keeps the stock badge |
|---------------------|-----------------------|
| The web client in any browser, Jellyfin Media Player, the official Android and iOS apps, the LG webOS app: they all load the server's web interface | Apps with their own native UI: Android TV app, Swiftfin, Roku, Kodi, ... |

Both card styles of jellyfin-web 12 are handled (the React library pages and the classic
home/TV-layout cards), including the TV layout.

## How it works

- Each native badge on a series, season or collection card gets a `data-pb="7/24"` attribute.
  The script's CSS draws that text in place of the native number. The native markup is never
  rewritten, so Jellyfin's own updates keep working.
- Totals come from the server in **one batched request** per burst of new cards
  (`GET /Items?ids=…&fields=RecursiveItemCount`, at most 100 ids each):
  `watched = RecursiveItemCount − UserData.UnplayedItemCount`. Cards never trigger a request each.
- The custom badge is only shown while the native number agrees with the fetched data. When you
  mark something watched, Jellyfin updates its badge, and the script notices and fetches again,
  at most once per 5 s per item. Cached data is also refreshed in the background after 5 minutes,
  or 60 s behind a `99+` badge. That catches changes the native number can't show, like a watched
  movie added to a collection.
- If anything is off, the stock badge stays exactly as Jellyfin drew it: the server is down, the
  data looks wrong (an empty season, say), or the native badge counts something else (a "3 new
  episodes" group badge, for example).
- There is a debug handle in the browser console: `__progressBadge.stats()`, `.reset()` and
  `.scanNow()`.

## Known limitations

- Native-UI apps (see above) can't be changed by a web script.
- Season totals are Jellyfin's own (`RecursiveItemCount`). In libraries where episodes are filed
  in folders that don't match their season numbers (common with absolute-numbered anime), a season
  can report a different total from what its season page lists. The stock badge is off in the same
  way; series totals are not affected.

## Automation (optional)

[`tools/`](tools) has two standard-library Python helpers that use an admin API key
(`JELLYFIN_API_KEY`, or `--key-from-db NAME` when run on the server itself):

```bash
# Install or update the script in JavaScript Injector, then read it back to verify
JELLYFIN_API_KEY=... python3 tools/deploy.py --url http://jellyfin:8096
JELLYFIN_API_KEY=... python3 tools/deploy.py --url http://jellyfin:8096 --disable   # roll back

# Throwaway user with a known watch state, for checking the badges in a browser
JELLYFIN_API_KEY=... python3 tools/testuser.py create    # asks for its password, prints the badges to expect
JELLYFIN_API_KEY=... python3 tools/testuser.py delete
```

`deploy.py` backs up the injector configuration (JSON) before every write and leaves your
other scripts alone.

## Development

```bash
npm ci
npm test               # unit tests + runtime tests (fake DOM in a vm)
npm run lint           # ESLint + sonarjs
npm run test:coverage  # lcov in coverage/, used by the SonarQube workflow
python3 -m unittest discover -s test/python   # tools/ tests against a fake Jellyfin server
```

The deployed script must stay ES2017 (no `?.` or `??`): older smart-TV browsers (Chromium 79 on
webOS 6) can't parse anything newer. ESLint enforces this.

## License

[MIT](LICENSE)
