# Upstream draft: downloads for libservo (servo/servo)

Status: draft, from Ferrule branch `agent/downloads`. Summary only; the patch is the engine part of
that branch (everything outside `ports/servoshell`).

## Summary
Servo has no download path: non-renderable navigations show an "Unknown content type" page,
`Content-Disposition: attachment` is ignored, and `<a download>` is a TODO. This adds:

- **libservo API**
  - `WebViewDelegate::request_download(webview, DownloadRequest)`. The request carries the URL, a
    sanitized suggested file name, the MIME type and the expected size. The embedder calls
    `accept(path) -> DownloadHandle` or `cancel()`; dropping the request cancels.
  - `ServoDelegate::notify_download_update(DownloadId, DownloadUpdate)` reports
    `Progress { received, total }`, `Finished { size }`, `Failed(String)` and `Canceled`. It is on
    `ServoDelegate` because a download outlives the `WebView` that started it.
  - `DownloadHandle::cancel()`.
  - `NetworkManager::download(webview_id, url, private)` starts a download from the embedder (retry,
    "Save Link As").
- **Classification (net).** HTML "process a navigate response" step *should download*: a `navigate`
  request whose 2xx response has `Content-Disposition: attachment` (or an unknown disposition type,
  RFC 6266 §4.2), or a `Content-Type` that cannot be rendered (no media type, or a font). Types the
  browsing-context sniffer rewrites (`unknown/unknown`, `*/*`, missing type) are left to script.
- **Ending the navigation.** The navigation target in net hands script the same end it gets for a
  204 response: no document is created, session history is untouched, and the current page stays.
  No script or constellation changes were needed.
- **Sink (net).** `DownloadTarget` wraps the navigation listener for `navigate` fetches. Once a
  response is a download, the body goes to a task in the net runtime that waits for the embedder's
  path and writes `<path>.part`, then renames it. The body never crosses IPC.
  - `http_network_fetch` does not accumulate a download's body in the `Response`, and stores it
    with `NoStore`, so the HTTP cache keeps no copy either. Without this change, net would hold the
    whole file in memory.
  - **Backpressure.** The HTTP body reader stops pulling from the socket while more than 4 MiB wait
    to be written. This is a counter plus `Notify` on the per-fetch `CancellationListener`. It also
    bounds memory while the embedder has not yet answered.
  - Cancellation reuses the fetch's `CancellationListener`, so `DownloadHandle::cancel()` stops
    the network read too.
  - Private webviews already use the private `CoreResourceThread`, so the private `HttpState` and
    its cookies are used.
- **`<a download>` / `<area download>`.** Implements "download the hyperlink" in
  `HTMLAnchorElement`/`HTMLAreaElement` activation. The `download` IDL attribute is now reflected.
  - The `download` attribute is honored for same-origin, `blob:` and `data:` URLs. Cross-origin
    links navigate normally, as in other browsers.
  - The sandboxed-downloads flag is respected.
  - The fetch is `initiator: "download"`. It goes to net as `FetchChannels::Download(attr)`. Blob
    URLs are claimed first, so revoking right after `click()` works.
- **File names.**
  - Precedence: `filename*` (RFC 8187), then `filename`, then the `download` attribute, then the
    last URL path segment.
  - Parsing is ported from Chromium's `HttpContentDisposition`: unknown types count as attachment,
    a missing type is tolerated, and RFC 2047 and percent-escaped names are decoded.
  - Sanitizing is ported from Gecko's `SanitizeFileName`:
    - separators, reserved characters and `%` become `_`;
    - control characters are dropped and whitespace is collapsed;
    - leading dots and trailing dots and spaces are trimmed;
    - names are cut to 255 bytes, keeping the extension;
    - launcher extensions such as `.desktop` and `.lnk` get `.download` appended.
  - Unit tests are in `net::download::tests`.

## Not included / follow-ups
- Pause and resume (needs `Range` requests and a validator check), and the file-type icon from
  the OS.
- Downloads for POST navigation responses are saved, since the response is reused. Retrying one
  through `NetworkManager::download` sends a GET.
- Navigation responses with an error status and an attachment header render rather than download.
  Firefox downloads them.
- No WPT changes were checked. The `download` IDL attribute now exists, so some
  `html/dom/reflection-*` expectations may turn into unexpected passes.
