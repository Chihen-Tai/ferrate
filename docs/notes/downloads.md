# Downloads in Ferrate: what the engine is missing

**Update 2026-11-21 (branch `agent/downloads`, ADR-0009): implemented.** Items 1–5 below, plus the
servoshell UI, now exist:

- Classification happens in `net`, not script (`net::download::DownloadTarget` wraps navigation
  fetches). The navigation then ends through the existing 204 path, so the current page stays.
- `WebViewDelegate::request_download` and `ServoDelegate::notify_download_update` were added, along
  with `DownloadHandle::cancel` and `NetworkManager::download` (retry).
- The sink streams to `<name>.part` in the net runtime and renames it at the end. The body is no
  longer buffered in `ResponseBody` or the HTTP cache. Backpressure stops the socket read while
  more than 4 MiB are unwritten (50 MB download: +6 to +10 MB peak).
- `<a download>` and `<area download>` work for same-origin, `blob:` and `data:` URLs. The
  `download` IDL attribute is reflected.
- Private webviews use the private `HttpState`. Their files are kept, but they are not listed in
  `downloads.json`.
- servoshell saves automatically to `~/Downloads` (`--download-dir`) with unique names, and has a
  toolbar button with a progress ring, a downloads panel, ⇧⌘J / Ctrl+Shift+Y, and a ☰ menu item.

Remaining gaps are listed in ADR-0009: pause/resume, a save dialog, attachments on non-2xx
responses, and sniffed binary content without a `Content-Type`.

The analysis below is the original state of 2026-11-20.

Status (2026-11-20, branch `agent/ui-shell`): **Servo has no download path.** Nothing was
implemented in the embedder, because every piece that matters lives in the engine.

## What happens today

| Trigger | Where it ends | Result |
|---|---|---|
| Navigation to a non-renderable MIME type (`application/zip`, `application/octet-stream`, ...) | `ServoParser::load_document` (`components/script/dom/servoparser/mod.rs`), `MimeClassifier::get_media_type` returns `None` | A synthesized page "Unknown content type (...)" replaces the document. The response body is streamed into the script thread and dropped. |
| `Content-Disposition: attachment` on a navigation response | Not read anywhere (`rg -i content-disposition components` only finds multipart/form code) | The body is rendered (if HTML/text/image) or hits the row above. |
| `<a download>` click | `HTMLAnchorElement::activation_behavior` has `// TODO: Download the link is download attribute is set.` | A normal navigation. |
| `blob:` / `data:` URL with `download` (how most web apps "save as") | same TODO | A normal navigation; for blobs that usually shows the content or the unknown-type page. |

`net` already knows `Initiator::Download` (`components/net/fetch/methods.rs`), but only to map it to
CSP; nothing creates such fetches.

## What the engine needs (in order)

1. **Navigation response classification** (constellation/script, HTML "process a navigate
   response" step "should download"): when the response has `Content-Disposition: attachment`, or
   its type is not renderable, or the navigation came from `<a download>`, do not create a
   document. The navigation must be aborted without touching session history (the current page
   stays).
2. **Hand the response to the embedder** instead: a new `WebViewDelegate::request_download(webview,
   DownloadRequest)` carrying URL, suggested filename (`Content-Disposition` filename/filename\*,
   `download` attribute, else last path segment), MIME type, expected length, and a way to
   `accept(path)` / `cancel()`.
3. **A download sink in `net`**: an accepted download keeps the existing fetch running (same
   cookies, auth, private/public `HttpState`, HTTP cache bypass) and streams the body to a file in
   the net thread pool — not through IPC to the embedder — reporting progress
   (`DownloadProgress { received, total }`) and completion/failure to the embedder. Writing to
   `<name>.part` and renaming on completion avoids half files.
4. **`blob:` and `data:` sources**: for `<a download href="blob:...">` the bytes already live in
   the `FileManager`; the sink must read from there instead of fetching.
5. **Private browsing**: downloads from private webviews must use the private `HttpState`; the
   file itself is kept (as in Firefox), but no download history entry is persisted.

## What the embedder (servoshell) would then add

Small once 1-3 exist: a save dialog via the existing `rfd` dependency (or straight into
`~/Downloads`, Firefox's default), a downloads list in the toolbar with progress, and
"open/show in folder". No new threads: progress arrives through the delegate on the main thread.

## Why nothing was done in the embedder now

The only embedder-only route is re-fetching the URL from servoshell when the "Unknown content
type" page appears. That needs a second HTTP client (new dependency, second TLS stack, memory),
loses POST bodies, auth and per-request headers, can only copy public cookies via
`SiteDataManager::cookies_for_url`, downloads everything twice, and cannot see
`Content-Disposition: attachment` responses that render as HTML/text at all. It would be wrong
often enough to be worse than nothing.

## Cost estimate

Engine work: roughly 1-2 weeks (items 1-3), plus blob support. Runtime cost when idle: none;
during a download, one fetch task in the existing net runtime plus a file handle.
