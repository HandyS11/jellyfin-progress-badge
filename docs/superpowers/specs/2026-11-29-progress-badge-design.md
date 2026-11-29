# Jellyfin "watched / total" poster badge — design (approved 2026-11-29)

## Intent

The top-right badge of a series or collection poster in Jellyfin only shows how many items are
**left**, and it is capped at "99+". Once everything is watched it becomes a tick. Users can't
see their **progress**, or **how many items exist in total**. Show `watched/total` instead,
e.g. `7/24`, for every user, each seeing their own progress.

## Goals

- Series, season and collection (BoxSet) cards show `watched/total` in place of the native badge.
- Applies to all users: one script, and each user sees their own progress.
- Real numbers, no "99+" cap (`150/204`).
- Fully watched keeps an instant "done" signal and still shows the size (see States).
- Updates when something is marked played or unplayed, without a page reload.
- Works in every client that loads the server's web interface: browsers, Jellyfin Media Player,
  the official Android and iOS apps, and the LG webOS app.

## Non-goals

- Native-UI apps (Android TV app, Swiftfin, Roku) keep the stock badge.
- Burning counts into poster images: images are shared across users, so they can't be per-user.
- Detail pages, movie cards, and integration with Jellyfin Enhanced's tag layout.

## Anti-goals

- Slower library browsing: no per-card requests, no full-library scans.
- Ever showing a wrong or broken badge: on any failure the native badge stays as it is.

## States

| Situation           | Today | Shown     |
|---------------------|-------|-----------|
| Nothing watched     | `35`  | `0/35`    |
| Partly watched      | `17`  | `7/24`    |
| Big show            | `99+` | `150/204` |
| Everything watched  | `✓`   | `✓ 24`    |

## Approaches (picked: 1)

1. **Script in the JavaScript Injector plugin — picked.** Quick, editable from the Dashboard,
   no build. Risk: a jellyfin-web redesign of the cards breaks it, and the native badge comes
   back.
2. **Own C# plugin injecting the same script via File Transformation.** Installable and
   versioned, but it needs a build setup and a release for every Jellyfin version, all for
   ~100 lines of JS.
3. **Feature request to Jellyfin Enhanced.** Maintained by others, but the timeline is out of
   our hands.

## How

- One custom script in JavaScript Injector, with "Requires authentication" on.
- Data: the server already computes the total; cards just don't request it. A batched
  `GET /Items?Ids=…&Fields=RecursiveItemCount&userId=…` returns `RecursiveItemCount` (the total)
  and `UserData.UnplayedItemCount`, so watched = total − unplayed. On the reference library the
  series and BoxSet totals matched a direct episode/movie count exactly. A lookup of a page of
  cards takes tens of milliseconds.
- The native markup is never rewritten. The script puts a `data-pb` attribute on the native
  `.countIndicator` / `.playedIndicator`, and its CSS draws that text instead of the native
  number. The custom badge is only shown while the native number agrees with the fetched
  unplayed count, which guards against group-count badges and stale data.

## Known limitation

Season totals are folder-based (`RecursiveItemCount`). Where episodes are filed in folders that
don't match their season numbers, a season's total can differ from its season page. The native
badge has the same discrepancy.
