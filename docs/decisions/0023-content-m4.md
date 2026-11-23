# ADR-0023: M4 content features — Reader View, PDF viewer, import, self-hosted Sync

Status: accepted (2026-11-23), branch `agent/m4content`

## Context
- M4 adds Firefox's content features: Reader View, a built-in PDF viewer, importing from other
  browsers, and Sync.
- Firefox implements them with Readability.js (Apache-2.0), pdf.js (Apache-2.0), its migration
  wizard, and application-services `sync15` against Mozilla's servers.
- Constraints:
  - Nothing may cost anything until it is used.
  - Third-party JS is a resource, not code.
  - No connection to Mozilla's servers (PROGRESS, open decision 2).
  - Other browsers' profiles are read only when the user asks.

## Decision

### Shared plumbing (`ports/servoshell/content/mod.rs`)
- Every page is a `servo:` URL served by servoshell (`servo:reader`, `servo:import`, `servo:sync`),
  or a `resource:` file (pdf.js). `about:reader?…`, `about:import` and `about:sync` are mapped
  like `about:preferences`.
- **Token.** Web pages can `fetch()` `servo:` URLs, so requests that act on the user's data
  (`servo:import-sources`, `import-run`, `sync-status`, `sync-run`) must carry a per-process
  random token.
  - Only a navigation to `servo:import` / `servo:sync` gets the token embedded in the page.
  - A `fetch()` of those pages gets an empty token; a cross-origin page cannot read a navigated one.
- `content::init` stores the profile directory and the event-loop waker. Nothing else runs at
  startup.

### Reader View (`content/reader.rs`, `desktop/reader_ui.rs`, `resources/resource_protocol/reader/`)
- **Readerable check.** When a top-level `http`/`https`/`file` load completes, servoshell
  evaluates Readability's `isProbablyReaderable(document)` (4 KB, wrapped in an IIFE).
  - Site home pages (`/` with no query) are skipped, as in Firefox's `Readerable.shouldCheckUri`.
  - A positive result shows the Reader View button (Firefox `reader-mode.svg`) in the address
    bar, left of the star; it turns accent-colored in Reader View.
  - The result is cleared when the next load starts.
- **Click.** Readability (90 KB) parses `document.cloneNode(true)` with Firefox's
  `classesToPreserve`. The article JSON is kept in memory (last 8) and the tab loads
  `servo:reader?url=<page>`, which the address bar shows as `about:reader?url=…`. Clicking the
  button (or the page's close button) in Reader View loads the page again.
- **Without a parsed article** (typed, restored session): the reader page loads the original
  page with `location.replace`. When that load completes it is parsed and Reader View is shown.
  A page Readability cannot parse shows "Failed to load article from page".
- **Rendering.** `reader.html` follows Firefox's `aboutReader.html`. It uses Firefox's
  `aboutReader.css` (`chrome://` URLs rewritten), Firefox's design tokens
  (`tokens-brand.css`, `tokens-shared.css`) and its icons.
  - `reader.js` reproduces AboutReader's mappings: font size `10 + 2n` px with the extended steps;
    content width `20 + 5(n−1)` em; line height `1 + 0.2(n−1)` em; sans-serif/serif;
    auto/light/dark/sepia; reading time (Firefox's English 987–1281 characters per minute).
  - Plain `<input type=range>` replaces Firefox's `moz-slider`.
- **Settings** persist to `<profile>/reader.json` through `servo:reader-settings?…`.
  - Any page can call that endpoint, so it stores only the five known keys with validated values.
    It only changes how Reader View looks.
  - Writes are serialized and atomic (temp file + rename): three settings sent at once corrupted
    the file in testing.
- **Untrusted article.** The page is not privileged (no `navigator.servo`).
  - Its CSP is `default-src 'none'; script-src resource:`, so inline scripts and handlers
    cannot run.
  - `reader.js` parses the content with `DOMParser`. It removes scripts, styles, frames, forms,
    `on*`/`style`/`srcdoc` attributes, and URLs other than `http(s):`, `data:image/`, `#` and
    `mailto:`.
  - Only navigation requests receive the article, so `fetch('servo:reader?url=X')` from a page
    cannot read what the user read.

### PDF viewer (`content/pdf.rs`, `resources/resource_protocol/pdfjs/`, `etc/vendor_pdfjs.py`)
- **Engine change (one field).** `DownloadInfo.inline` / `DownloadRequest::is_inline()` is
  true for a navigation response without `Content-Disposition: attachment` and not from
  `<a download>`. It is set in `net::download::DownloadTarget::start`, next to the existing
  download decision (ADR-0009). No other engine change.
- **Flow.**
  - `request_download` gets an inline `application/pdf` response.
  - servoshell accepts it into `$TMPDIR/ferrate-pdf-<pid>/<secret>.pdf`, where the secret is
    128 random bits. The existing streamed, backpressured download sink writes the file.
  - At the first download update, the tab loads
    `resource:///pdfjs/web/viewer.html?file=resource:///pdfjs-data/<secret>/<name>&src=<pdf url>`.
    It waits for that update because loading the viewer from `request_download` raced with the
    end of the PDF's own navigation and was sometimes cancelled (1 run in 3).
  - The `pdfjs-data` response waits on a `tokio::sync::watch` until the download finishes.
  - These downloads never appear in the downloads list.
- **Address bar.** It shows `src`, as Firefox shows the PDF URL; Enter reloads the PDF.
  Attachment PDFs and `<a download>` still download, as in Firefox's default.
- **Temporary files** are deleted at exit. At startup, `ferrate.js` asks `…?check`, which
  answers at once. A viewer restored after a restart gets `application/x-ferrate-expired` and
  loads `src` again.
- **Bundle.** The pdf.js 6.5.438 generic viewer, pruned by `etc/vendor_pdfjs.py`: no source
  maps, debugger, sample PDF, scripting sandbox/QuickJS, or locales other than en-US.
  - Kept: cmaps, the Foxit standard fonts, and the JBIG2, OpenJPEG and QCMS wasm with their
    licenses.
  - Removed: the Liberation fonts (GPL-2.0 with a font exception). Non-embedded sans-serif
    standard fonts are drawn with a system font instead.

#### What Servo lacked, and what was done
| Problem | Effect | Resolution |
|---|---|---|
| Canvas 2D `fillText` ignores fonts added by `@font-face` rules; the `FontFace` API is behind `dom_fontface_enabled` (off) | Every glyph drew as a tofu box | `disableFontFace: true`: pdf.js draws glyphs as `Path2D` outlines. Verified: with `--pref dom_fontface_enabled`, pdf.js's FontFace path renders correctly too, so enabling FontFace by default is the engine-side fix (web-exposed; left for a decision) |
| No CSS masking (`mask-image`) | Toolbar icons were solid squares | The vendor script turns mask images into background images and drops the mask's fill color; the viewer is forced to the light theme |
| Opaque origin of `resource:`: `'self'` matches nothing; workers need a same-origin URL; `localStorage` throws | No scripts, fake worker, init errors | CSP `'self'` → `resource:` (plus `connect-src resource:`); the worker is a module worker from a blob that imports `pdf.worker.mjs`; `localStorage` is an in-memory shim in `ferrate.js` |
| CORS-mode fetches (module scripts, XHR) to a non-HTTP scheme from an opaque origin are network errors | Viewer modules and the PDF did not load | `ResourceProtocolHandler::is_fetchable() = true`. Everything under `resource:` is a public browser file, except `pdfjs-data/`, whose URLs hold the 128-bit secret |
| CSS background images: when many load at once, only a few paint, and a different few after each relayout. Engine bug, not SVG-specific: 40 PNG `::before` backgrounds on a plain page show about 8 | About 6 of the about 20 visible toolbar icons are drawn; the buttons work | Fixed in ADR-0025: the cause was the network, not image cache or layout. With no per-host connection limit, simultaneous connects overflowed the listen queue and macOS reset them. Now 6 connections per host plus retry of safe requests. PDF toolbar icons not re-verified |
| `TextMetrics.fontBoundingBox*` absent | pdf.js warns; text-layer selection boxes are approximate | Not needed for viewing |
| `OffscreenCanvas` (off by default) | — | `isOffscreenCanvasSupported: false` |
| `Path2D`, `ReadableStream`, module workers, wasm, `Promise.withResolvers` | — | Present; nothing needed |

### Import (`content/import.rs`, `resources/resource_protocol/import.html`)
- **Entry points.** "Import browser data…" in ☰ → Bookmarks, and "Import Data…" in
  Settings → General, open `servo:import`.
- **Profile discovery.** Opening the page lists profiles by directory name only:
  - Firefox: `~/Library/Application Support/Firefox/Profiles/*`, `~/.mozilla/firefox/*`;
  - Chrome and Chromium: `~/Library/Application Support/{Google/Chrome,Chromium}/*` and their
    `~/.config` equivalents.
  - Nothing is read until Import is pressed. `FERRATE_IMPORT_HOME` replaces the home directory,
    for tests.
- **Reading.** Databases are copied, with `-wal`/`-journal`, to a temporary directory, opened
  there, then deleted. The source may be locked or mid-write while the other browser runs; the
  test keeps the Firefox database open with rows only in the WAL.
- **Writing** happens in one transaction on the places thread (new `Places::transaction`).
  - History: pages (`http`, `https`, `file` only) and their visits. A visit already present
    (same place and time) is skipped, so a second import adds nothing. Counts, last visit and
    frecency are recomputed.
  - Bookmarks: the menu, toolbar, unfiled and mobile roots map onto Ferrate's. Folders and order
    are kept, and so are Firefox GUIDs. Chrome GUIDs become 12-character GUIDs (SHA-256,
    base64url) so they are valid for Sync. Separators, `place:` queries, tags and `javascript:`
    bookmarks are skipped. Items whose GUID exists are skipped; existing folders are filled in.
    Chrome's `bookmark_bar` / `other` / `synced` map to toolbar, unfiled and mobile.
  - Times: Chrome's WebKit epoch is converted to PRTime. Chrome transitions map to Firefox
    visit types.
  - Cookies (Firefox, opt-in): `moz_cookies` rows that have not expired are set through
    `SiteDataManager::set_cookie_for_url` on the UI thread. Expiry may be seconds or
    milliseconds.
- **Not imported.**
  - Passwords: `logins.json` needs NSS and `key4.db`; Chrome's need the "Chrome Safe Storage"
    Keychain item.
  - Chrome cookies: encrypted with the same Keychain key.
  - Favicons, form history and extensions.

### Sync (`content/sync.rs`, `resources/resource_protocol/sync.html`)
- **Implemented** (storage protocol 1.5, as `sync15` does):
  - **Token server:** `GET <token_server>` with `Authorization: Bearer <OAuth token>` and
    `X-KeyID: <keys_changed_at>-<b64url(sha256(kB)[:16])>`.
  - **Hawk** request signing; the unit test uses the Hawk specification's example vector.
  - **`meta/global`** is created if missing (storage version 5, bookmarks v2, history v1), and
    any other storage version is refused.
  - **`crypto/keys`**: the default key bundle is decrypted with the bundle derived from kB, or
    created and uploaded if missing.
  - **Record encryption:** AES-256-CBC + HMAC-SHA256 over the base64 ciphertext (aws-lc-rs).
  - **Download:** `history` and `bookmarks` with `full=1&newer=<last X-Last-Modified>`.
    - History records add pages and visits, with the same deduplication as import.
    - Bookmarks are added by GUID under their parents, with sync root IDs mapped to places GUIDs.
      Folders are inserted before their children whatever the server's order.
  - **Upload:**
    - pages visited since the last upload (newest 1000, with their 20 latest visits);
    - bookmarks the server lacks, together with their parent folders and full `children`
      lists, so other clients can place them.
  - **State:** after upload, `newer` is the upload's `X-Last-Modified`, so a second sync
    neither receives its own records nor resends anything.
  - **Transport:** a minimal blocking HTTP/1.1 client over `TcpStream` with rustls and the
    platform verifier.
  - **Mozilla's domains are refused** in code (`mozilla.com`, `mozilla.org`, `firefox.com`,
    with a unit test).
  - **No new crates:** `aws-lc-rs`, `rustls` and `rustls-platform-verifier` were already in the
    tree; servoshell gains one `Cargo.toml` line.
- **Credentials** are in `<profile>/sync.json`:
  `{"token_server", "access_token", "kb", "keys_changed_at"}`. `servo:sync` shows the status and
  has "Sync Now", linked from Settings → General.
- **Remaining steps to a usable Sync:**
  1. **Account sign-in.** A self-hosted Mozilla Accounts server (mozilla/fxa auth-server, MPL-2.0;
     Node and MySQL) and the client side of its onepw protocol:
     - PBKDF2/HKDF `authPW` and `/account/login`;
     - `/account/keys` with `keyFetchToken`, to unwrap kB;
     - `/oauth/token` (`fxa-credentials`, scope `https://identity.mozilla.com/apps/oldsync`)
       for the access token;
     - plus email verification and refreshing the token.
     The token server of syncstorage-rs must be configured to verify against that server.
  2. Deletions (tombstones) in both directions; moving and re-parenting existing bookmarks
     (a real tree merge like dogear); conflict handling; per-engine `syncID` resets; and the
     `X-If-Unmodified-Since` / batch upload API for large uploads.
  3. Change tracking: Firefox's `syncChangeCounter` and `syncStatus` columns, instead of "visited
     since the last upload" and "GUID not on the server".
  4. Scheduling: sync on start, on idle, and after changes; today only "Sync Now".
  5. Other collections: tabs, passwords (with logins), forms, prefs and addons.

## Cost (measured)
Measured 2026-11-23 with `bench/bench.py ferrate -n 10`, alternating with the base binary
(`servo/target`, the `ferrate` branch at c28d6a1). Other agents were compiling and benchmarking at
the same time (load average 30–100), so startup times are mostly noise.

| Run | Base: cold start / footprint | This branch: cold start / footprint |
|---|---|---|
| 1 | 353 ms / 196.8 MB | 347 ms / 198.3 MB |
| 2 | 424 ms / 196.4 MB | 550 ms / 199.1 MB |
| 3 | 315 ms / 194.6 MB | 464 ms / 200.8 MB |
| 4 (readerable check disabled) | 321 ms / 195.1 MB | 556 ms / 191.9 MB |

- **Footprint after loading the bench page: about +3 MB** (median 199.1 vs 195.8 MB). Run 4
  shows that this is the Reader View readerable check: with the check removed, this branch
  measures 191.9 MB.
  - The check is one `evaluate_javascript` of Readability's 4 KB `isProbablyReaderable` per
    completed top-level load, the same work Firefox does with `reader.parse-on-load.enabled`.
  - A blank tab (`about:blank`, `servo:newtab`) does not run it, and nothing else in this ADR
    runs before it is used.
  - If 3 MB is too much, the check can run only for the selected tab, or behind a pref
    (Firefox's `reader.parse-on-load.enabled`).
- **Cold start:** no change is attributable. The spread between runs (315–556 ms) is far larger
  than any difference, and the check runs after the page's `load`.
- **Binary:** file +459 KB (175,005,568 → 175,464,736 bytes), `__TEXT` +344 KB (+0.28%). There
  are no new crates; the servoshell code is Reader View, PDF routing, import and the sync client.
- **Resources (app bundle, read only when used):**
  - pdf.js: 7.3 MB on disk, 2.4 MB compressed. The worker (2.2 MB) and viewer modules load only
    when a PDF is opened.
  - Reader View: 244 KB (Readability.js 90 KB, design tokens 66 KB, aboutReader.css 40 KB);
    only the 4 KB readerable check is read on page loads.
  - import.html and sync.html: 4 KB each.
- **Runtime:**
  - Reader View keeps at most 8 parsed articles in memory.
  - PDFs are streamed to a temporary file through the download path (memory bounded by its
    4 MiB backpressure). The viewer then holds the document as any pdf.js page does.
  - Import and sync run on a background thread and the places thread.

## Tests
- `bench/test_m4_content.py`: e2e with a synthetic profile, home and servers only.
  `FERRATE_PORT_OFFSET=1800`; 32/32 checks pass.
  - Reader View: readerable heuristic; article, byline, domain and reading time; scripts,
    handlers and `javascript:` links removed; styles; settings persisted and applied; no
    leaking of articles to web pages.
  - PDF: inline PDF opens in pdf.js with text and painted glyphs and is not downloaded; an
    attachment downloads; an expired viewer reloads; temporary files are removed at exit.
  - Import: web pages cannot start it.
    - Firefox (WAL-only rows, `place:` skipped, GUIDs and folders, cookies, expired cookie
      skipped) and Chrome (nested folders, `chrome:`/`javascript:` skipped).
    - A second import adds nothing.
  - Sync, against a Python mock of the token server and storage that verifies Hawk and
    `X-KeyID` and encrypts with OpenSSL: web pages cannot start it.
    - Remote history and bookmarks are merged.
    - Local history and bookmarks with their folders are uploaded.
    - The second sync is a no-op.
- Unit tests (`content::*`): reader URLs and settings validation; viewer URLs; Chrome times
  and GUIDs; record encryption round trip and wrong key; the Hawk spec vector; refusing
  Mozilla hosts; chunked responses.
- Rerun on this build: `test_downloads` 18/18, `test_history` 11/11, `test_settings` 22/22,
  `test_extensions` 55/55.

## Consequences and known gaps
- **The urlbar button was verified only through WebDriver and unit tests.** The egui chrome
  cannot be screenshotted here. The e2e test exercises the same `servo:reader` path the button
  loads, and runs the same `isProbablyReaderable` script.
- **Reader View** has no Firefox keyboard shortcut (⌥⌘R / F9), Narrate, custom colors,
  character or word spacing, or text alignment; it uses the system fonts. Reader View in a
  private window keeps the article in memory until it is evicted (last 8).
- **PDF viewer:**
  - Only about a third of the toolbar icons paint (the engine bug above). It is light theme only.
  - Glyphs are drawn as paths: correct, but slower and without font hinting.
    Non-embedded Helvetica/Arial uses a system font (Liberation removed).
  - No PDF JavaScript, no printing through pdf.js (Servo has no print), and no streaming or
    range loading: the PDF must finish downloading before the first page renders.
  - Private-window PDFs are on disk in `$TMPDIR` until exit. PDF visits are not recorded in history.
- **`resource:` is now fetchable** by any page. It holds only public browser files and the
  secret-named PDF data; a referrer check on `resource:` (the handler's old TODO) would tighten it.
- **Import:** no Safari or Edge, no favicons, no password import; the import page has no
  progress for huge histories (they run in one transaction on the places thread).
- **Sync:** see "Remaining steps"; it is a developer setup until account sign-in exists.

## Third-party code (for THIRD_PARTY.md)
| Component | Source | Revision | License | Use |
|---|---|---|---|---|
| pdf.js generic viewer (`resources/resource_protocol/pdfjs`) | https://github.com/mozilla/pdf.js (release `pdfjs-6.5.438-dist.zip`) | 6.5.438 | Apache-2.0 | Built-in PDF viewer; pruned and adapted by `etc/vendor_pdfjs.py` |
| pdf.js bundled data: cmaps (Adobe), Foxit standard fonts, wasm decoders (OpenJPEG, PDFium JBIG2, qcms), ICC profile | same release, licenses kept next to the files | 6.5.438 | Adobe cmap license (BSD-style), BSD-3-Clause (Foxit fonts via PDFium; PDFium JBIG2), BSD-2-Clause (OpenJPEG), MIT (qcms), CC0 (ICC profile); pdf.js's wasm glue Apache-2.0 | Loaded by pdf.js only. pdf.js's Liberation fonts (GPL-2.0 with a font exception) are removed |
| Readability.js, Readability-readerable.js | https://github.com/mozilla/readability (`@mozilla/readability`) | 0.6.0 | Apache-2.0 | Reader View parse and readerable check |
| Firefox reader styles and design tokens: `toolkit/themes/shared/aboutReader.css`, `design-system/dist/tokens-{brand,shared}.css`, `toolkit/components/reader/content/aboutReader.html` (markup adapted) | https://github.com/mozilla-firefox/firefox | `reference/firefox` (893a7ba9f) | MPL-2.0 (headers kept) | Reader View page |
| Firefox icons: `browser/themes/shared/icons/reader-mode.svg`, `toolkit/themes/shared/reader/RM-Type-Controls-24x24.svg`, `toolkit/themes/shared/extensions/category-themes.svg`, `toolkit/themes/shared/icons/{close,minus,plus,arrow-down}.svg` | same | same | MPL-2.0 (headers kept) | Address bar button, reader toolbar |
| Firefox Sync / Hawk / FxA key derivation (protocol only, no code) | mozilla-services docs, hueniverse/hawk | — | — | Reimplemented in `content/sync.rs` |
