# ADR-0009: Downloads in the network layer, with a Firefox-style panel

Status: accepted (2026-11-21), branch `agent/downloads`

## Context
- Servo had no download path; `docs/notes/downloads.md` lists the gaps:
  - non-renderable navigations rendered an "Unknown content type" page;
  - `Content-Disposition: attachment` was ignored;
  - `<a download>` was a TODO.
- An embedder-only route, re-fetching the URL from servoshell, was rejected in that note. It needs
  a second HTTP stack, loses POST bodies and private cookies, and downloads everything twice.
- `net` buffered every HTTP body in the `Response` (prealloc'd to `Content-Length`) and in the
  HTTP cache. A naive sink would therefore have held whole downloads in memory.

## Decision
- **Decide in net, not script.** The design note suggested classifying in script. Net already
  sees the request (`mode`, `initiator`) and the response headers, and the body never has to leave
  net:
  - `net::download::DownloadTarget` wraps the script listener of every `navigate` fetch, including
    redirect continuations (`FetchRedirect`).
  - It turns the response into a download when it is 2xx and either an attachment (unknown
    disposition types count, RFC 6266 §4.2) or of a type script cannot render (no media type, or a
    font).
  - `<a download>` fetches (`initiator: "download"`, `FetchChannels::Download(attr)`) are always
    downloads.
- **Ending the navigation.** Script gets the same end of navigation as for a 204 response
  (existing code path): no document, session history untouched, current page stays. No script or
  constellation changes.
- **Sink.** A task in the net runtime waits for the embedder's path, writes `<path>.part` with
  `tokio::fs`, and renames it at the end. Progress is reported at most every 200 ms.
  - `http_network_fetch` neither accumulates a download's body nor lets the HTTP cache store it
    (`NoStore`).
  - **Backpressure.** The HTTP body reader pauses while more than 4 MiB are unwritten. This also
    bounds memory while the embedder decides.
  - Cancel reuses the fetch's `CancellationListener`, so a cancel stops the socket read too.
- **libservo API.**
  - `WebViewDelegate::request_download(webview, DownloadRequest)`. The request offers `url`,
    `suggested_filename`, `mime_type`, `expected_size`, `accept(path) -> DownloadHandle` and
    `cancel()`.
  - `ServoDelegate::notify_download_update(id, DownloadUpdate)`. It is on `ServoDelegate` because a
    download outlives its tab.
  - `NetworkManager::download(webview_id, url, private)` is used for retry.
  - Private webviews already use the private resource thread, so they get the private `HttpState`
    and its cookies.
- **`<a download>` and `<area download>`.** "Download the hyperlink" is implemented, and the
  `download` IDL attribute is now reflected.
  - The attribute is honored for same-origin, `blob:` and `data:` URLs. Cross-origin links navigate,
    as in Firefox and Chrome.
  - The sandboxed-downloads flag is respected.
  - Blob URLs are claimed before the fetch.
- **File names.**
  - Precedence: `filename*`, then `filename`, then the `download` attribute, then the last URL
    segment, else `download`.
  - `Content-Disposition` parsing is ported from Chromium's `HttpContentDisposition`
    (BSD-3-Clause, notice in the source): a missing type, RFC 2047 and percent-escaped names.
  - Sanitizing is ported from Gecko's `SanitizeFileName` (MPL-2.0):
    - separators, reserved characters and `%` become `_`;
    - control characters are dropped and whitespace is collapsed;
    - leading dots and trailing dots and spaces are trimmed;
    - names are cut to 255 bytes, keeping the extension;
    - `.desktop`, `.lnk`, `.url`, `.scf` and `.local` get `.download` appended.
- **servoshell (Firefox defaults).**
  - Downloads are accepted at once into `~/Downloads` (`--download-dir` overrides it), with
    `name(1).ext` on collision.
  - The list is kept in `<config>/downloads.json`. Private downloads are kept as files, never
    written to the list, and dropped from the list when the last private window closes. An entry
    still in progress at exit is listed as Failed on the next start.
  - UI is in `desktop/downloads.rs`, with small hooks in `chrome.rs`, `headed_window.rs` and
    `running_app_state.rs`.
    - **Toolbar button** between the urlbar spring and ☰. It appears after the first download of
      the session. It shows Firefox's progress ring (`progress-ring-20.svg` geometry) with a pie
      in the attention color while active, and the attention-tinted icon after a download finishes,
      until the panel is opened.
    - **Panel** (380 px, rows 52 px with a 32 px icon). Status lines: "3.2 of 10.0 MB — 2 seconds
      left", "Completed — 10.0 MB", "Failed", "Canceled". There is a progress bar while active.
    - **Actions:**
      - click opens the file (`open` / `xdg-open`);
      - Show in Finder or Show in Folder (`open -R` / `xdg-open <dir>`);
      - Cancel, Retry and Remove From History;
      - Clear Downloads in the footer.
    - ⇧⌘J (Ctrl+Shift+Y on Linux) and "Downloads" in the ☰ menu open the panel.
  - Icons: `downloads.svg` (browser/themes), `folder.svg` and `delete.svg` (toolkit), MPL-2.0 with
    headers kept. Show uses `search-glass` on macOS, as Firefox does.

## Cost (measured)
- Cold start and blank footprint (`bench/bench.py`, n = 10, runs alternated with the main-tree
  binary under heavy machine load from parallel builds):

  | Binary | Cold start | Blank-tab footprint |
  |---|---|---|
  | Main tree | 221 / 199 ms | 202.0 / 199.8 MB |
  | This branch | 180 / 190 ms | 200.8 / 198.6 MB |

  The differences are within noise.
- Idle: nothing runs. Navigations pay one extra wrapper call per fetch message.
- **50 MB download** from a local server: peak footprint +6 MB (232 → 238 MB) and +10 MB (308 → 318 MB) in two runs.
  - Before the backpressure change it was +44 MB, the queue between a fast localhost socket and
    `tokio::fs`.
  - Without the change to `http_network_fetch`, the whole 50 MB would have stayed in
    `ResponseBody` and the cache.

## Tests
- `bench/test_downloads.py` (e2e), 18 checks:
  - attachment, `application/zip` navigation, same-origin `<a download>`, `<a download>` of a JS
    `blob:` and of `data:`;
  - the page stays loaded and history is untouched;
  - collision naming;
  - the 50 MB file streamed with a peak of < 25 MB (measured +6);
  - `downloads.json` written, no `.part` left, exits on SIGTERM;
  - a private window's download saved but not persisted.
- `components/net/tests/download.rs`: `Content-Disposition` parsing, disposition type,
  sanitizing, name precedence.
- servoshell unit tests: unique names, status strings.

## Consequences / known gaps
- No pause/resume (needs `Range` plus validators). No OS file-type icons; a generic page icon is
  used.
- No "always ask where to save" option and no save dialog. The API supports one; buffering is
  already bounded by the backpressure.
- Attachments on non-2xx responses render instead of downloading. Firefox downloads them.
- Navigations with a missing `Content-Type` are still sniffed by script, so sniffed binary content
  shows the "Unknown content type" page.
- The panel's open request is consumed by whichever window draws first. With several windows that
  should be the focused one, which is what happens in practice.
- The panel could not be checked visually here: there is no screen-recording permission, and
  WebDriver screenshots only the page. The panel layout was not visually verified.
