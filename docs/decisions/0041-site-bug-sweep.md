# ADR-0041: Site bug sweep

Status: accepted (2026-11-30). Branch `agent/sweep`.

## Context
Users kept finding site bugs before we did (YouTube Shorts crashes, a false "offline" page from an
oversized cookie, live streams, the Cloudflare widget on dcard.tw, Bilibili's own CDN blocked,
serif CJK text, Zhuyin IME). This round looks for the next ones systematically instead of waiting
for reports.

## Method
`bench-new/sweep/` drives Ferrate over WebDriver with real pointer, wheel and key actions:
72 site entries (video, search portals, 20 Taiwanese sites, global sites, docs and landing pages)
plus `features.py`, local pages for 47 web-platform features. Per entry, a fresh synthetic profile
and a visible window. Recorded: exit/panic (RUST_BACKTRACE=1), WebDriver hangs over 15 s, JS errors
and unhandled rejections from `document_start` (a MAIN-world content-script extension, `hook-ext`),
failed and content-blocked requests (first-party ones flagged), cookies over 4 KB, media
readyState/currentTime and MSE SourceBuffer types/errors, screenshot similarity to Firefox
(headless Marionette, throwaway profile, `bench/compat.py`), scroll / nav / search /
back-forward / menu / YouTube controls / PTT gate, and threads, fds and footprint over a 3-minute
scrolling dwell. Four full passes (run1-run4) and reruns of failures.

## Findings
No crash, panic or hang in the engine across 4 passes (run1's WebDriver hangs were machine load
and did not recur). One WebDriver-server panic (`unreachable!` in `actions.rs` when one input id
is reused with another source type) affects automation only.

Fixed (one root cause per commit):
- Network: a reused keep-alive TLS connection the server had closed (`UnexpectedEof`) and HTTP/2
  `GOAWAY`/`REFUSED_STREAM` failed page resources (17 in ~150 loads; PTT lost its CSS). Safe
  requests are resent, as Gecko does.
- `performance.timeOrigin` was on the monotonic clock (boot time); now Unix time.
- `performance.measure(name, "fetchStart")` etc. threw `OperationError` (Reddit).
- `document.execCommand()` was hidden behind a pref; copy/cut now run with user activation
  (clipboard.js-style copy buttons).
- `document.fonts.check()`; css-connected FontFaces settle when `document.fonts.ready` resolves.
- `format("woff2-variations")` (and the other `*-variations` strings) made a font "unsupported"
  while font variations are off, so the face failed; with the FontFace change above that surfaced
  as an uncaught `NetworkError: Failed to load font data` on Facebook, Microsoft and Spotify.
  These formats now load (at the font's default instance), as in Gecko.
- `cookieStore` (Microsoft calls it without feature detection; Firefox 140 ships it) is on by
  default. It is already partitioned like cookies (ADR-0022).
- `navigator.clipboard` is on by default: `writeText()` needs transient user activation (as in
  Gecko); `readText()` rejects with `NotAllowedError` because there is no paste prompt;
  `ClipboardItem` stays hidden (no `read()`/`write()`), so sites do not take that path and fail.
  Both are available for testing behind `dom_async_clipboard_read_enabled`.
- CSS `mask-image`: Stylo parsed it behind `layout.css.masking.enabled` (off) and layout never
  painted it, so mask icons (`background: currentColor; mask: url(icon.svg)`) showed as solid
  squares: 30 on an MDN page, Bahamut's logo, dcard. The first image layer of `mask-image` is now
  a WebRender image mask clip on the box's stacking context, placed by `mask-size`,
  `mask-position` and `mask-origin`. WebRender's image masks read the red channel, so layout
  uploads an R8 copy of the image's alpha (once per image and rasterized size).
- The locale fix (zh-Hant-US → zh-TW) duplicated ferrate's c529b4920aa; ferrate's was kept.

Diagnosed, not fixed: see the report's list (IndexedDB indexes, Vimeo needs EME, PChome waits on
blocked GTM, E.SUN popup race with a sync XHR, resource timing fields, ...).

## Rejected
- Enabling IndexedDB: index data is never written (`index_data` is created but unused) and index
  cursors iterate the object store, so sites would get wrong results instead of a missing API.
- Repeating mask tiles, gradient masks, `mask-composite`, `mask-mode: luminance`: not seen on the
  swept sites; one image mask per box covers the icon pattern.
- Exempting Google Tag Manager for PChome: third-party tracker, not the site's own entity.

## Consequences
- `layout_css_masking_enabled`, `dom_cookiestore_enabled` and `dom_async_clipboard_enabled` are
  true; `dom_async_clipboard_read_enabled` is new (false; true in WPT).
- Mask images live until the page's layout goes away (bounded by distinct images × sizes).

## Not fixed, by priority
1. IndexedDB（vimeo、tiktok、591 都碰到 `indexedDB is not defined`）：pref 關。索引從未寫入（`index_data` 表建了沒用），`IDBIndex.openCursor` 送的是 object store 的 Iterate，get/getAll/count 未實作。要做：put/delete 時在 script 端算 index key（keyPath 求值），存 index_data/unique_index_data，新增 index 範圍查詢，再開 pref。估 3–4 天。
2. CSS mask 剩餘：mask-repeat 重複貼圖、漸層 mask、多圖層 / mask-composite、mask-mode: luminance、SVG `<mask>` 參照。估 1–2 天。
3. Vimeo 播放：串流是 CENC 加密（encv/enca + senc），需要 EME/Widevine，屬 DRM，與 Netflix 同類，只記錄。
4. 玉山銀行首頁：防詐公告彈窗不顯示但 body 已 `overflow:hidden` → 整頁不能捲動。網站用同步 XHR 載入 popup.js，動態插入的 `_popup.css` 在 showPopup 執行後 5 ms 才套用；Gecko 在同步 XHR 的巢狀事件迴圈中會處理樣式表載入完成，Servo 的同步 XHR 只等自己的 port。修法：sync XHR 等待時也處理 stylesheet 的網路任務（或整個 networking task source）。估 1–2 天，有重入風險。
5. PChome 24h：load 事件延遲約 67 秒。GTM 被內容封鎖器擋下，頁面的 `sst.send` 每次等 6 s timeout，JSONP 依序延後。第三方追蹤器，非自家 CDN，只記錄（可考慮對 `window.sst` 這類 shim，不建議）。
6. Resource Timing：responseStart = 0、nextHopProtocol 空、transferSize/encodedBodySize/decodedBodySize = 0（http_loader 第 728 行 TODO #21271）。估 0.5 天。
7. Reddit：`performance.measure(…, "fetchStart")` 在解析中途呼叫時丟 InvalidAccessError — document 的 fetch timing 要到 response EOF 才設定（servoparser/mod.rs:1717）。應在 process_response 時先設定。估 0.5 天。
8. window.print() 不存在（TypeError）；未支援列印。最少可加 beforeprint/afterprint + no-op，或接 PDF。估 0.5 天（no-op）/ 數天（真列印）。
9. 多欄排版（columns）、直排（writing-mode vertical）、contenteditable、drag and drop、scroll-snap、`pointer-events: all`、container queries、WebGL2、Service Worker、Notification、Geolocation、PiP、getUserMedia、Web Locks：feature 探針與 Firefox 不同，皆為已知未實作或 pref 關。
10. WebDriver：同一個 input source id 換類型時 `actions.rs:429` 的 `unreachable!` 讓 WebDriver dispatcher 執行緒 panic（只影響自動化）。規格應回 invalid argument。估 1 小時。
11. TikTok：`cyclic object value`（JSON.stringify 循環）於其 slardar 監控 SDK；未追到根因。
12. 鍵入掉字：sweep 在 3 個 worker 高負載下，Wikipedia（wather）與 Google（weathe）各掉一個字；單獨重跑 3 次都正常，推測為搜尋框在聚焦後被框架替換的時序競賽。未確認為引擎問題。
13. Instagram/Google Maps/dcard 捲動判定失敗：登入牆、地圖滾輪縮放、403 bot wall，非引擎問題。
