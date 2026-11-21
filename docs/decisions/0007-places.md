# ADR-0007: History and bookmarks ("places") in a Firefox-compatible SQLite store

Status: accepted (2026-11-21)

## Context
- Ferrule needs history, bookmarks, address bar suggestions and new tab top sites, with Firefox's UI.
- The spec asked for Mozilla application-services `places` (MPL-2.0) first.
- Firefox import (M4) should map rows directly, so the on-disk format matters more than the code.

## application-services `places`: rejected
Tried as a git dependency (`branch = "main"`, b4b4110e) next to the workspace's `rusqlite 0.38`:
- **It does not resolve.** `places` pins `rusqlite 0.37` (`libsqlite3-sys 0.35`); Servo's `net` and
  `storage` use `rusqlite 0.38` (`libsqlite3-sys 0.36`). Both link the native `sqlite3`, and Cargo
  allows one `links = "sqlite3"` package per graph, so `cargo generate-lockfile` fails. Using it
  would mean forking application-services or moving all of Servo to its SQLite version.
- **Dependency tree.** On its own it locks 160 packages, among them `uniffi 0.32` (FFI bindings
  generator, plus its build step), `glean-sym` and a git `glean-build` (telemetry), `sync15`,
  `dogear` (sync merger) and `icu_casemap`. Most of that serves Firefox Sync and mobile bindings,
  which Ferrule does not use.
- No NSS is needed for `places` itself (that is `logins`), so NSS was not the blocker.

## Decision
- A small store in `ports/servoshell/places.rs` on `rusqlite`, which the binary already links
  (bundled SQLite from `net`/`storage`): no new crates in `Cargo.lock`.
- `<config dir>/places.sqlite` (not written with `--temporary-storage`). Its tables are a column-for-column
  subset of Firefox's: `moz_places` (url, title, rev_host, visit_count, hidden, typed, frecency,
  last_visit_date, guid), `moz_historyvisits` (place_id, visit_date, visit_type, from_visit,
  session), `moz_bookmarks` (type, fk, parent, position, title, dateAdded, lastModified, guid) with
  Firefox's root folders and GUIDs (`root________`, `menu________`, `toolbar_____`, `tags________`,
  `unfiled_____`, `mobile______`). Times are PRTime (microseconds). WAL journal, like Firefox.
  Import is an `INSERT … SELECT` per table. Favicons are in a Ferrule-only table,
  `ferrule_icons(rev_host, png)`, one 32 px PNG per host; Firefox keeps them in `favicons.sqlite`.
- **Threading.** Nothing is opened at startup. The first job (the first recorded visit, or the
  new tab page asking for top sites) starts a `Places` thread, which opens the database and runs
  all queries and writes. The UI thread only queues closures and reads a `Snapshot` (bookmarked
  URLs, recent history and bookmarks, latest suggestions) that the thread updates; when it does,
  it wakes the event loop and the windows repaint. The address bar never waits on SQLite.
  On exit the queue is drained and the connection closed before teardown.
- **Recording.** A visit is recorded when a top-level navigation commits (`notify_history_changed`),
  unless the URL is the tab's last recorded one. Only `http`, `https` and `file` URLs are kept, never
  `servo:`, `about:` or `data:`. Titles are taken when the load completes and afterwards when the page
  changes them: during a load the new title can arrive before the new URL, which attributed a
  `data:` page's title to the previous page in testing. Favicons are stored as the page reports them.
- **Frecency**, simplified from Firefox: each of the last 10 visits scores 100 / 70 / 50 / 30 / 10 for
  ages within 4 / 14 / 31 / 90 days / older, bookmarked pages score 75% more, and the mean is
  multiplied by the visit count. An unvisited bookmark scores 140. Recomputed for a place on every
  visit or bookmark change, and for all places when history is cleared.
- **Private windows record nothing.** All recording goes through a check of the tab's window, and
  the new tab page in a private window gets no top sites. Bookmarking from a private window works,
  as in Firefox, since it is an explicit action.
- **Top sites** are rendered into `servo:newtab` by the embedder (up to 8 tiles, one per site, icon or
  first letter, title), not served as a JSON endpoint. `servo:` URLs are `fetch()`-able by any page,
  so an endpoint would leak history. The tiles are only added to navigation requests from
  non-private tabs. `test_history.py` checks that a `data:` page fetching `servo:newtab` gets the
  page without them.
- **UI** (`desktop/places_ui.rs`, hooks in `chrome.rs`):
  - Address bar dropdown with Firefox's urlbar view colors and metrics (`urlbarview.tokens.css`, 32 px rows).
    Row 1 is "<text> — Search with DuckDuckGo" (engine name from `searchpage`), or
    "wikipedia.org/ — Visit" when autofilled. Then up to 8 history and bookmark matches by frecency (every
    typed word in the URL or title), with favicon or globe, title and dimmed URL, and a star badge on
    bookmarks. Up/Down select and put the row's URL in the field, Enter opens it, click opens, Escape
    closes and restores the typed text (a second Escape reverts, as before).
  - Inline autofill of the most frecent matching host ("wik" → "wik|ipedia.org/", the completion selected),
    only after typing at the end, not after deleting.
  - Bookmark star at the end of the address bar (Firefox `bookmark-hollow.svg` / `bookmark.svg`, filled
    star in the accent color). Click or ⌘D / Ctrl+D toggles; new bookmarks go to "Other Bookmarks"
    (`unfiled_____`). Hidden while typing.
  - App menu: "Bookmarks" (bookmark current tab, 15 most recent bookmarks) and "History"
    ("Clear recent history…" → last hour / today / everything; 15 most recent pages).

## Logins and passwords: not done
The application-services `logins` crate needs NSS for its crypto, which Ferrule does not ship. A
password manager also needs engine hooks Servo lacks: form detection, autofill into fields, and
capture on submit. Both are out of scope here.

## Cost
Measured 2026-11-21 on the shared 10-core machine while three other agents were compiling (load
average 20–45), so all timings are noisy. Base and Ferrule-with-places runs were interleaved run by run
to share the same noise. The base is the `ferrule` branch binary without places.
- **Cold start** (spawn to local page `load`, median of 12 interleaved pairs each):
  - Fresh profile: base 241 ms, places 192 ms.
  - Profile with a seeded 20,000-place / 60,000-visit / 500-bookmark `places.sqlite`: base 306 ms, places 293 ms.
  - No regression is measurable; the run-to-run spread (148–680 ms) is far larger than any difference.
    `bench.py ferrule -n 10` gave 289/266 ms (base) against 305/210 ms (places) in two blocks: the same picture.
  - This is expected, because nothing is opened before the first committed web page. The database thread then does its work
    while the page is already loading: opening and creating the schema takes 1.6 ms; on the 20k profile
    the bookmark set query takes 0.2 ms and top sites 0.1 ms. A suggestion query takes 0.2–7 ms with
    matches and 14 ms for a word that matches nothing (a full scan). All of these run on the places thread.
- **Footprint** (phys_footprint after settling): fresh profile 191.1 → 191.7 MB (+0.6 MB); 20k-place
  profile 201.9 → 205.3 MB (+3.4 MB, mostly SQLite's page cache, default 2 MB, plus the snapshot).
- **Idle wakeups:** unchanged at 30.6/s `interrupt_wkups` for both (the package-idle counter `bench.py` uses
  reads 0 while the machine is this loaded). The places thread blocks on its channel; there are no timers.
  The UI is woken once per database update, that is once per navigation, title, bookmark change or
  query result.
- **Binary:** `__TEXT` +0.75 MB (121.4 → 122.2 MB). There are no new crates (SQLite, `image` and `base64` were
  already linked); the growth is the store, the UI and the generic code they instantiate.
- **Build:** servoshell only; incremental release rebuild about 25 s.
- Within the 3% cold-start budget, as far as this machine can resolve it. Re-measure on a quiet machine with
  `bench/ci.py`.

## Known gaps
- No bookmark editing panel, folders UI or library window. A starred page's star removes the bookmark
  instead of opening Firefox's edit panel.
- The dropdown opens only while typing; Firefox also shows top sites when the empty bar is clicked.
  No switch-to-tab, search suggestions or keyword results.
- Matching is substring (anywhere), not Firefox's word-boundary-first order. Autofill picks the most
  frecent single URL's host, not an origin frecency aggregate, and does not autofill full URLs.
- Frecency is stored at visit time and is not decayed in the background; it is recomputed on the
  next visit or history clear.
- "Clear recent history" is a submenu without Firefox's dialog (no choice of what to clear;
  bookmarks are kept and orphaned favicons removed).
- Favicons are per host; menus show no favicons.
- A tab's private flag is registered right after `WebView` creation; the first `servo:newtab`
  request of a private tab follows that through several thread hops, so it is not a hard ordering
  guarantee. A net-level private flag on the request would make it one.
- The UI was checked with unit tests and WebDriver only. No OS-level key injection or screen capture
  is available here, so the dropdown, star and menus were not exercised end to end.
