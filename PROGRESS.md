# Ferrate progress

Ferrate is a desktop browser built on a Servo fork. Performance and memory use come first; features follow Firefox.

## Status: M1 in progress

### Done
- 2026-11-20: Build environment. Conda env `ferrate` holds rustup (toolchain 1.99.1 inside the env prefix) and GStreamer 1.28 from conda-forge. The mach patch that lets the build use conda's GStreamer instead of the system framework is in `patches/`.
- 2026-11-20: Servo fork. Upstream is `main` @ 2c70a27b1 and our branch is `ferrate`. See ADR-0001.
- 2026-11-20: Benchmark harness.
  - `bench/bench.py` measures cold start (process spawn until the local page's `load` event) and blank-tab macOS phys_footprint.
  - `bench/tabs.py` opens 20 real sites over WebDriver, idles, then records footprint and idle CPU. `--diag` adds hot stacks.
  - `bench/wd.py` is a stdlib-only WebDriver client.
- 2026-11-20: UI CJK fonts are now mmap'd instead of read into the heap. Blank-tab footprint went from **371 MB to 159 MB**.
- 2026-11-20: Built-in ad and tracker blocking (ADR-0002).
  - adblock-rust is matched synchronously in the net layer, using EasyList, EasyPrivacy and Disconnect (ETP-strict categories minus Content).
  - Costs +7.5 MB, with no effect on startup.
  - Tests: `bench/test_content_blocking.py` (e2e) and a unit test in `net::content_blocker`.
- 2026-11-20: Background tab unloading (ADR-0003). Tabs hidden longer than `--unload-tabs-after` (default 30 min) are discarded unless they have edited forms or playing media.
- 2026-11-20: Hidden documents now skip update-the-rendering, so they no longer run layout or build display lists. This was a spec step Servo had left as a TODO.
- 2026-11-20: Background video. Silent video is paused at the player level and resumed when the tab is shown.
  - Hidden 720p video went from **37% to 0.6% CPU**.
  - Test: `bench/test_background_video.py`.

- 2026-11-20: The constellation gained `WebView::discard_inactive_documents()`. The bfcache now keeps 1 document per tab (was 20). The memory cache holds 400 entries (was 5000), and the HTTP disk cache is on by default.
- 2026-11-20: Allocator (ADR-0004). On macOS, jemalloc is now the default malloc zone with `retain:false`. Discarding a 200 MB page lowers footprint from 431 to 186 MB; before, it went from 422 to 415 MB.
- 2026-11-20: Memory-budget tab unloading. When footprint exceeds `--tab-memory-budget-mb` (default 1/8 of RAM), the least recently used background tab is unloaded.
  - Test: `bench/test_tab_unload.py`. It checks that memory is released, the page restores and reloads, and a page with an edited form is never unloaded.

- 2026-11-21: M1 UI (UI workstream, merged).
  - **Branding:** Ferrate name, with an original icon (white F with a brass band on teal).
  - **Tabs:** Firefox-style tab shortcuts, including Cmd+Shift+T, Ctrl+Tab and Zhuyin/non-Latin input.
  - **Private windows:** Cmd+Shift+P. The engine now supports `WebViewBuilder::private`. Private storage previously wrote to disk; that is fixed.
  - **Lazy session restore:** only the selected tab of each window loads.
  - **Shutdown:** graceful exit on SIGTERM/SIGINT.
  - **Tests:** `test_session_restore.py`, `test_private_window.py`, `test_tab_shortcuts.py` (needs macOS Accessibility).
  - **Downloads:** Servo has no download path; see `docs/notes/downloads.md`, which lists what the engine needs.

- 2026-11-21: Process model and background JS (ADR-0005, process-model workstream, merged).
  - **Event-loop sharing:** same-site tabs share one event loop or process. Private and normal pages never share, and sandboxed loads always get a new one. Named window lookup is scoped to the browsing context group.
    - Single-process, 6 same-site tabs: 13 → 2 script threads, 256 → 218 MB.
    - `-M`, 6 same-site tabs: 13 → 2 processes, 1230 → 500 MB.
  - **Event-loop cap:** default is one per GiB of RAM. In single-process mode, a site past the cap merges into the least-loaded event loop. `-M` keeps site isolation and never merges sites.
  - **Freeze:** a tab hidden for 5 minutes has its timers and task sources suspended. Pages playing media are exempt. `document.visibilityState` and `visibilitychange` now work, which Servo did not implement before.
  - **Shrinking GC:** a tab hidden for 30 s gets a shrinking GC and a memory release (496 → 182 MB). `Servo::notify_memory_pressure()` was added. Before unloading tabs over the budget, the embedder signals memory pressure first.
  - **Tests:** `test_event_loop_sharing.py`, `test_freeze.py`, `test_shrink_gc.py`.

- 2026-11-21: Image discarding for hidden tabs (image-memory workstream, merged).
  - A document hidden for 60 s drops its decoded pixels and WebRender image resources and keeps the encoded source.
  - When the tab is shown again, images are re-decoded in parallel. 40 × 2000×2000 PNGs take 0.5 s.
  - Memory pressure also discards these images.
  - 610 MB of decoded images: footprint 1751 → 334 MB. Graphics memory 975 → 178 MB.
  - Test: `test_image_discard.py`.
- 2026-11-21: Testing tools (tooling workstream, merged).
  - `bench/sites.py` builds the Tranco top-100 list of browsable sites.
  - `bench/compat.py` compares screenshots against Firefox (Marionette, headless).
  - `bench/ci.py` runs the e2e tests, perf, and a top-10 compat run. It has a 3% plus noise regression gate, `baseline.json` and `trend.csv`. A `Perf-Tradeoff:` line in the commit message waives the perf gate.
- 2026-11-21: Fixed a WebDriver issue. When another app was frontmost, starting a session opened a second window. This was the real cause of the flaky `test_tab_unload` / `test_background_video` failures.

- 2026-11-21: Idle wakeups.
  - Throttled timers are aligned to a process-wide 1 s clock: 10 hidden timer tabs went from 79.6 to 29.8 wakeups/s.
  - The surfman fork runs CVDisplayLink only while presenting: a blank window went from 45.4 to 4.9 wakeups/s.
  - AudioContext needs user activation (`test_webaudio_autoplay.py`).
  - Audible media autoplay needs user activation, matching Firefox's default policy (`test_media_autoplay.py`).
  - Video that starts playing while its tab is hidden is now suspended: CNN in a hidden tab went from 92 to 68 wakeups/s.
  - New tools: `bench/wakeups_per_site.py` and `bench.busiest_threads`.

- 2026-11-21: Firefox-style chrome (ADR-0006).
  - The tab strip is in the title bar, followed by a navigation bar, an address bar with identity icons and URL trimming, and the ☰ app menu.
  - Tab context menu, "List all tabs" menu, private-window palette and indicator, and a bottom-left status panel.
  - The new tab page follows Firefox's layout.
  - Colors and metrics come from Firefox's MPL-2.0 design tokens (`reference/firefox`, sparse clone). The 14 icons are Firefox SVGs, rasterized with resvg.
  - Browser shortcuts (⌘T and others) now work while the address bar has focus. The address bar is focused when a new tab page opens.
  - Cost: icons 0.5 ms at startup. Cold start and blank-tab footprint are unchanged within noise (208–218 ms, ~200 MB).
  - `test_tab_shortcuts.py` cannot run here: System Events sees no processes (Accessibility). ⌘T, ⌘W, ⇧⌘P, the tab context menu and the app menu were checked by hand.

- 2026-11-21: Firefox features, round 2. Three workstreams merged; all e2e and unit tests pass on the merged build.
  - **Settings (ADR-0010):**
    - `about:preferences` uses Firefox's layout (General, Home, Search, Privacy & Security) and every control is wired to a real pref. Changed prefs persist in `prefs.json`.
    - Search engine choice; ETP Standard / Strict / Off; HTTPS-Only Mode with an interstitial; Global Privacy Control (`Sec-GPC`); clear cache and clear site data.
    - Autoplay, default zoom, font size, new window and new tab pages, tab unloading and memory budget.
    - `about:config` maps to `servo:config`.
  - **History and bookmarks (ADR-0007):**
    - Application-services `places` was rejected: its rusqlite 0.37 conflicts with Servo's 0.38 over the native `sqlite3` link, and it would pull in about 160 crates. Ferrate uses a `places.sqlite` with a schema subset compatible with Firefox's, so Firefox import can map onto it later.
    - The database lives on a lazy background thread and records nothing in private windows.
    - Address bar dropdown with frecency ordering and inline host autofill; bookmark star and ⌘D; Bookmarks and History submenus with clear recent history.
    - Top sites on the new tab page, rendered only for navigations from non-private tabs.
    - Cost: footprint +0.6 MB, binary +0.75 MB, no measurable startup change.
  - **Downloads (ADR-0009):**
    - Engine: net-side detection (attachments and non-renderable types) leaves the current page untouched, and the file is streamed to `.part` then renamed. `<a download>` works for same-origin, `blob:` and `data:` URLs.
    - Content-Disposition parsing is ported from Chromium; filename sanitizing is ported from Gecko.
    - Toolbar button with progress ring, Firefox-style panel, ⇧⌘J, and a `downloads.json` list that excludes private windows.
    - Downloads are backpressured at 4 MiB: a 50 MB download adds 6–10 MB of peak memory.
  - **Find in page (ADR-0008):**
    - Engine: `WebView::find` / `find_clear`, plus `window.find()`. Matches can span inline elements, using Gecko's nsFind rules. Highlight All is painted.
    - The text walk runs under NoGC, which avoids a quadratic unroot cost: 58–95 ms became about 2.5 ms on a 1 MB page.
    - Firefox find bar with ⌘F, ⌘G, F3 and Escape.
    - Find costs nothing until it is used.
  - **Tab drag reordering.**
  - **Packaging:** `mach package` now builds a stripped `Ferrate.app`.
  - The new chrome pieces (urlbar dropdown, downloads panel, star) were verified by unit tests and WebDriver only. Agents cannot capture the screen; the lead checks them by hand.
  - Logins are deferred: the application-services `logins` crate needs NSS, and Servo has no form-fill hooks.

- 2026-11-21: **YouTube plays (M2 MSE, ADR-0011).**
  - MSE is ported from the servo#47269 DOM layer. Ferrate adds new pure-Rust fMP4/WebM demuxers, per-track buffers that follow the spec's coded frame processing, and Gecko's eviction order.
  - Playback feeds GStreamer one stream per track.
  - `isTypeSupported` answers yes only when a decoder is actually installed.
  - Hardware decode through `vtdec_hw` covers H.264, HEVC, AV1 and VP9.
  - YouTube picks AV1 1080p60 with Opus. Playback, seeking, pause and resume all work. `test_youtube.py` passed 3 of 4 runs; in the failing run the player reset itself after about 6 s, cause not found yet.
  - Four Servo bugs blocked YouTube and are fixed:
    - IntersectionObserver was off by default.
    - `play()` during playback paused the video.
    - Replay after `ended` did not work.
    - The autoplay policy treated MSE video as silent.
  - A paused MSE player releases its decoders and the CoreAudio device after 60 s, or immediately when hidden. On a paused YouTube tab: idle wakeups 22.8 → 5.9/s, threads 93 → 61, footprint 915 → 811 MB.
  - Cost while playing 1080p60: 61–90% of one core (most of it is CPU colour conversion to BGRA) and about +640 MB (GStreamer frame copies).
  - Next: a zero-copy GL video path. EME is not implemented, and Widevine is never shipped.
  - `mach` now repackages the GStreamer libraries when the plugin list changes.

- 2026-11-21: **Menu bar (ADR-0013).**
  - The macOS system menu bar follows Firefox's structure:
    - Menus: app, File, Edit, View, History, Bookmarks, Tools, Window, Help.
    - Every item runs a real command. Items are enabled by state, and the history and bookmark lists are rebuilt when a menu opens.
  - Linux and Windows show the same menus as an egui strip while Alt is held. This path has been type-checked only.
  - Cost: building the menus takes 0.7 ms; `setMainMenu:` is deferred to the next run-loop turn.
  - Fixed: on non-Latin layouts such as Zhuyin, Cmd+C and Cmd+V in web content did nothing. Cmd/Ctrl shortcuts now report the Latin key of the physical key.
  - Left out because the engine lacks them: Save Page As, Print, Force Reload.

- 2026-11-21: **Media follow-up (ADR-0014).**
  - **Root cause of the YouTube player reset:** a GStreamer 1.28 `vtdec` bug.
    - When YouTube switches AV1 resolution mid-stream, `vtdec` stops outputting frames.
    - Audio keeps `currentTime` moving, then the next seek never completes, and YouTube's stall watchdog resets the player.
    - Ferrate works around it by forcing renegotiation; the upstream report is drafted in `upstream/gstreamer-vtdec-av1-caps-change.md`.
    - A deterministic reproduction stalled 3/3 before the workaround and plays after it.
  - Also fixed: an MSE seek race on the appsrc thread, and resuming at a keyframe after quality-switch overlap.
  - `test_youtube.py` now also requires decoded frames to advance (`getVideoPlaybackQuality()`, newly implemented). It passed 3/3 on the merged build.
  - **GL video path on macOS:** `vtdec_hw` IOSurface → GPU colour conversion → WebRender, so frames no longer pass through the CPU.
    - YouTube 1080p60 AV1: CPU 76% → 40–46%.
    - Local 1080p60 H.264 `<video>`: CPU 63% → 29%, footprint 776 → 690 MB.
    - The roughly +640 MB while YouTube plays is not frame copies. It is the page, the decoder surface pool and the GL texture pool.
  - AV1 is advertised only when `VTIsHardwareDecodeSupported` or a software decoder says it can decode.
  - Not done: decoder release for plain `<video src>` (needs a range re-fetch protocol) and `MediaCapabilities`.

- 2026-11-21: **Extensions (M3, ADR-0015).**
  - **Packages:** CRX2/CRX3 (signature verified) and XPI; MV2 and MV3 manifests with i18n.
  - **Origins:** `chrome-extension://` and `moz-extension://`, now treated as secure contexts. Both `chrome.*` and promise-based `browser.*` are exposed.
  - **Single extension event loop:** MV3 service workers and MV2 background pages run in it and are suspended when idle.
  - **Content scripts** run in per-extension sandbox globals (isolated worlds without Xray wrappers; see the ADR's security caveats).
  - **Network:** declarativeNetRequest with a matcher ported from Chromium (19k rules: 2 µs median per request), and blocking `webRequest.onBeforeRequest`.
  - **UI:** toolbar puzzle button, unified extensions panel, pinned actions with badges, popups, `about:addons`, the install permission prompt, and install from a Chrome Web Store URL or ID.
  - **Works:** uBlock Origin Lite and Dark Reader (`test_extensions.py --real`: 46/46).
  - **Not working yet:**
    - uBlock Origin MV2: its initialization stalls.
    - Bitwarden: the secure context is fixed, but the UI does not render.
  - **Cost:**
    - With no extensions installed, nothing changes and the extension loop does not start.
    - uBO Lite adds about 42 MB at idle, Dark Reader about 0 MB after its service worker suspends.
  - **Gaps:**
    - No Xray wrappers: the page can see DOM calls made by content scripts.
    - `-M` multiprocess mode is unsupported.
    - AMO signatures are not verified.

- 2026-11-21: **Performance round (ADR-0012) and extensions follow-up.**
  - First browser benchmarks; Ferrate loses all three (see the table).
    - Speedometer's gap is structural: UA shadow trees built on `<input>` insertion, full layout on style queries, rayon round trips.
    - JetStream: mozjs is built without PGO/LTO and without a stencil cache.
    - Earlier Ferrate scores were App Nap-throttled. Bare binaries started from a background process get timers delayed to about 100 ms; now fixed with `NSAppSleepDisabled`.
  - Fixes from this round:
    - `focus()` returns early on an already focused element: TodoMVC-jQuery 1211 → 525 ms.
    - The gamepad thread stops polling with no pad attached.
    - SVGTransform and SVGTransformList added.
  - **Script threads hosting only hidden documents wait at utility QoS**, which gives their timers more leeway.
    - The first version never restored the QoS: `Cell::get` returned a copy of the cached value. Shown tabs stayed slow (setInterval(100) ticked every 200–250 ms), and lazily spawned process-wide threads could inherit utility. The lead fixed it to lower QoS only around the blocking wait.
    - 20-tab idle wakeups: 550 → 93/s (Firefox 38–75/s), so the ≤ 50% target is still not met.
    - On the same run Firefox's 20-tab footprint was 5194–5440 MB, lower than before, so the memory ratio is now about 57%.
  - **Allocator comparison:** jemalloc stays. System malloc does not return freed memory (405 → 397 MB), and mimalloc matches jemalloc without a measurable gain (ADR-0004 amendment).
  - **Extensions follow-up:**
    - uBlock Origin MV2 now blocks and applies cosmetic filters. It needed per-listener webRequest filters and `requestIdleCallback`, which is now implemented.
    - Bitwarden reaches its login screen. It needed native `importScripts` under the MV3 CSP, and host permissions bypassing CORS as in Chrome.
    - Suspended backgrounds are woken by events.
    - Content-script sandboxes now have their own Window members, and `window` is the sandbox. Node prototypes are still shared.
    - New or extended APIs: contextMenus, notifications (macOS), commands, cookies, and blocking `onBeforeSendHeaders`/`onHeadersReceived`.
    - `test_extensions.py --real`: 69/69.
  - A tab frozen while hidden sometimes resumed its timers about 2 s after being shown. This was not caused by QoS and is fixed in the DOM round below.

- 2026-11-21: **DOM, style and layout performance (ADR-0017).**
  - Speedometer 3.1, interleaved with Firefox in the same session (load 4–8): median 16.1 → 18.9. Geomean of suite medians 64.0 → 53.2 ms; Firefox measured 31.2 ms in that session. Ferrate takes 1.71× Firefox's time, down from 2.05×. Target not met.
  - Changes:
    - `<input>` UA shadow trees are built at the next reflow instead of on insertion.
    - Small documents restyle and lay out on the script thread. Before, ES6, Preact and Perf-Dashboard spent 40–60% blocked on the rayon latch.
    - Offset queries no longer rebuild the stacking context tree. This also fixes an upstream bug: the lazy containing-block pass never ran.
    - Style-only reflows for style queries, like Gecko's FlushType::Style.
    - Window rect cached for 250 ms.
  - **Fixed: frozen tabs resumed timers about 2 s after being shown.** Timers padded while hidden kept their padding after unthrottling. Pending timers are now re-based. `test_freeze`: 5/5.
  - Remaining DOM-side costs:
    - whole-document fragment layout on every relayout,
    - the stacking context tree rebuilt for every geometry query and paint,
    - an eager tenured reflector for every node,
    - a `ValidityState` object per input change.

- 2026-11-23: **Fixed: YouTube search results never appeared**, so videos could not be reached from search. This is the bug the user hit.
  - Cause: Servo had no `document.all`, so `undefined === document.all` was true.
  - YouTube's polymer-resin sanitizer lets falsy values through only when they are not `document.all`. It therefore turned `undefined` into a TrustedHTML placeholder, and `hidden="[[data.hideContents]]"` hid the whole results column.
  - Implemented `HTMLAllCollection` with [[IsHTMLDDA]]: a DOM proxy whose JSClass adds `JSCLASS_EMULATES_UNDEFINED`. The legacy `document.all("id")` call form is not implemented.
  - The GStreamer warning in the packaged app was a red herring; media worked once the page did.
  - `test_youtube.py` now also checks search → click a result → play. It passed 2 of 3 runs on the packaged app; the first run failed and was not examined.
- 2026-11-23: **JS engine (ADR-0016): JetStream is now about equal to Firefox** (ratio 0.98–1.00 in interleaved runs).
  - External scripts are parsed eagerly, like Firefox's delazification.
  - `new Worker()` no longer blocks.
  - SpiderMonkey is built from source with a committed PGO profile; the first build after the merge compiles SpiderMonkey (about 6 min).
  - Speedometer is unchanged. Cold start went from 279 → 251 ms in the agent's paired runs.
  - Remaining gaps:
    - single-threaded non-incremental GC pauses (needs DOM write barriers),
    - parser and JSON at 0.67–0.78 of Firefox,
    - idle workers keep their threads.

- 2026-11-23: **DOM/layout perf round 2 (ADR-0019).**
  - Speedometer geomean of suite medians: 57.5 → 54.6 ms, now 1.48× Firefox's time (was 1.56×). Firefox was bimodal this session, so the ratio is soft. jQuery 551 → 440 ms, ES6-Webpack 132 → 119 ms.
  - Root cause of the "whole-document layout" cost found: Servo's block layout cache was skipped whenever a sequential layout state existed, which was every BFC with parallel layout off. Float-free BFCs now skip that state, and BFCs with floats replay cached fragments.
  - Other changes:
    - `type_id()` reads the cached prototype id.
    - ValidityState objects are created lazily.
    - `getBoundingClientRect` skips the stacking-context rebuild when no ancestor needs it.
    - The thread pool is used only for layouts from scratch.
  - Fixed 8 WPT block-in-inline failures. A differential layout fuzzer found 0 differences over 4300 seeds.
  - Remaining costs:
    - DOM construction: innerHTML parse 66% of jQuery, reflectors 10%, `Node::insert` 20%.
    - The style pool hop (needs a Stylo change).
    - Per-paint stacking context and display list rebuilds.
    - Nursery reflectors are infeasible without an ownership-model rewrite; the analysis is in the ADR.

- 2026-11-23: **M4 privacy and network (ADR-0022).**
  - **Total Cookie Protection, on by default.** Third-party contexts are keyed by the top-level site for cookies, Cookie Store, local/session storage, Cache API, IndexedDB and the HTTP cache.
  - **Storage Access API** with a permission prompt and Firefox's opener heuristic.
  - **DNS over HTTPS** with Off / Increased / Max modes; Cloudflare, NextDNS or a custom provider; a hand-written RFC 8484 client with no new crate.
  - **Built-in containers** (Personal, Work, Banking, Shopping):
    - Engine side: each container gets its own cookie, storage, HSTS, auth and connection state, created lazily.
    - UI: a coloured tab line, "New Container Tab" and "Reopen in Container", and a container menu on right-click or long-press of the new-tab button.
    - `contextualIdentities` extension API.
  - Settings for all of the above are in `about:preferences`.
  - `test_privacy_m4.py`: 23/23. Cost: about 1–2 µs per request, +331 KB binary, cold start and footprint unchanged within noise.
  - **Known privacy gap:** "Delete cookies and site data" and the extension `cookies` API do not clear non-default containers.
  - Other gaps:
    - Not partitioned yet: blob URLs (separated only between containers), WebSocket, workers and BroadcastChannel.
    - Storage Access grants last for the session only.
    - Containers cannot be added, edited or assigned to sites.
  - The container UI has not been checked on screen yet.

- 2026-11-23: **M4 content (ADR-0023).**
  - **Reader View:**
    - A urlbar button appears when Readability's cheap check passes; the full parse runs only on click.
    - `about:reader` uses Firefox's reader styles and controls.
    - Page scripts never run in reader view.
  - **PDF viewer:**
    - pdf.js 6.5.438 opens inline PDFs; attachment PDFs still download.
    - The bundle adds 7.3 MB on disk and is loaded only when a PDF opens. Liberation fonts were removed (GPL).
  - **Import from Firefox and Chrome:** history and bookmarks, plus Firefox cookies. Databases (and their WAL) are copied before reading. Passwords are not imported (NSS / Keychain).
  - **Sync client, self-hosted only:**
    - Implemented: token server, Hawk, kB-derived keys, and history/bookmark merge and upload.
    - Mozilla hosts are refused in code.
    - Account sign-in does not exist yet.
  - `test_m4_content.py`: 32/32.
  - Engine bug found: with many CSS background images on one page, only some paint (about 8 of 40), and a different subset after each relayout. It reproduces on plain pages. Fixed in the paint and pacing round (per-host connection limit and retry; see below).
  - The readerable check (about +3 MB of script per page) now runs only for the selected tab.
- 2026-11-23: **Privacy follow-up.**
  - Clearing cookies, site data, cache and recent history now covers every container, including stopped ones (their files are deleted) and partitioned jars.
  - The extension `cookies` API takes `storeId`.
  - Storage events no longer leak across containers, private windows or partitions.
  - `test_privacy_m4.py`: 35/35.
- 2026-11-23: **Graphics and idle wakeups (ADR-0018).**
  - MotionMark: runs usually finish now, but not reliably (one 900 s timeout at load 29). Best pair: 885/413 against Firefox 1473 (load 7–15), about 28–60%, so the target is not met.
  - Fixes:
    - rAF runs on a 60 Hz grid when frames draw nothing.
    - `putImageData` copies directly (a correctness fix).
    - `ImageData.data` is `[Constant]`; 300 canvases went from 75–119 ms to 5.7 ms of JS per frame.
  - Wakeup sources removed:
    - CoreAudio held by muted `<video>` (about 100/s per player).
    - The rendering timer re-armed by hidden pages.
    - Gamepad polling before any Gamepad API use.
  - Also added Gecko's budget-based timer throttling for hidden pages, and fixed a cached image error loop (stackoverflow pinned a core).
  - Whole-process wake count: about 1023 → 176–306/s. The spec's package-idle metric could not be measured; the machine never got below load 4.
  - Remaining frame-pacing problem: the blocking present in surfman makes the scores bimodal. A vsync-driven refresh driver is needed.

- 2026-11-23: **M6 security (ADR-0024).**
  - **Orphaned content processes fixed.** Children watch the parent (kqueue `NOTE_EXIT` on macOS, `PR_SET_PDEATHSIG` on Linux), and shutdown reaps them. `test_multiprocess.py`: no survivors after a parent SIGKILL.
  - **macOS content sandbox (`-M -S`):**
    - Seatbelt profile adapted from Gecko's level-3 content policy, fail-closed.
    - Denies all file writes, network, fork/exec and home-directory reads, as verified with `sandbox_check`.
    - Cost: +57 ms start in `-M`.
    - Not yet covered: GPU in the parent, and media and fonts inside the content process. There is no parent-side site-lock check yet.
  - **Site isolation:** pref `shell_site_isolation` (off / strict) with a settings toggle.
    - Default stays **off**. Strict costs 36–48 MB per process (30 processes for 20 sites), which breaks the ≤ 50% Firefox memory target.
    - Strict for 20 sites measured 5187 MB against Firefox 5717 MB.
    - The tab memory budget now counts child processes.
    - Extensions work in `-M`.
    - Fixed a `-M` crash on pages with video.
  - **Fuzzing:**
    - Five libFuzzer targets in `fuzz/`: MSE demux, extension package, extension manifest, Content-Disposition, DNR.
    - Found and fixed 6 bugs, including a 4 KB MSE append that allocated gigabytes and an 8-bit zip panic.
    - 20-minute reruns of each target came back clean.
  - **Signed updates:**
    - ed25519 manifest checked with `verify_strict`, plus SHA-256, a downgrade guard and codesign verification.
    - Rename-swap with rollback.
    - The update URL is empty by default, so nothing phones home.
    - `test_update.py`: 3/3.
  - Observed: `stackoverflow.com/questions` ran away (one core, growing memory) in the 20-site set. The image error loop fix in ADR-0018 should cover it; re-check with the memory round.

- 2026-11-23: **DOM perf round 3 (ADR-0020).**
  - The lead's A/B check (3 interleaved Speedometer runs each, load 4–6, pre-merge vs merged binary):
    - Score median 21.4 → 23.3.
    - Geomean of suite medians 47.5 → 44.0 ms (−7.4%).
    - jQuery 393 → 217 ms, ES6-Webpack 106 → 72 ms, ES5 83 → 64 ms, Perf-Dashboard 54 → 50 ms.
    - No suite regressed beyond noise (CodeMirror +7%, Vue +5%).
  - Changes:
    - innerHTML / DOMParser fast path ported from Blink (`HTMLDocumentParserFastPath`); 1203 of 1203 hot calls take it.
    - Lighter fragment insertion.
    - Per-element attribute-name Bloom filter for selectors.
    - Fewer `<input>` revalidations.
    - Small restyles of large documents stay on the script thread.
    - A font-instance-key cache.
  - The agent's interleaved Firefox runs put Ferrate at 1.79× Firefox's time; Firefox measured faster in that session than in ADR-0019's. The ≥ Firefox target is not met.
  - Remaining gaps:
    - TipTap: box tree construction and reshaping after edits.
    - Node creation: reflectors plus GC.
    - The style pool hop.

- 2026-11-23: **Memory and power (ADR-0021).**
  - **20-tab memory target met:** 2488 MB against Firefox 5697 MB and Chrome 3415 MB, 44%.
    - The default tab budget dropped from 1/8 to 1/10 of RAM (Perf-Tradeoff: more background tabs reload when shown).
    - With unloading off, Ferrate is at 56%.
  - Where the saving came from, mostly allocator overhead:
    - jemalloc `narenas:4`: fragmentation 233–305 → 105–152 MB.
    - A 60 s purge of dirty pages, because macOS has no jemalloc background thread: 117–495 → 33–43 MB.
    - Shrinking GC for workers in hidden documents.
    - Memory-pressure forwarding to WebRender.
    - Decoder release for silent MSE video in hidden tabs.
  - **Power:** video frames are now composited without a reflow, so YouTube no longer restyles and relays out the page 60×/s.
    - YouTube 1080p60 CPU: 83% → 42%. CPU energy: 91 → 67 J per 10 min.
  - `bench/power.py` reads per-process energy (`ri_energy_nj`) and system GPU energy (IOReport), without root.
  - The comparison with Firefox and Chrome was invalid this session: with the screen locked, macOS treated their windows as occluded and they stopped playing. Re-run with the screen unlocked: `power.py youtube --browser ferrate firefox chrome --duration 3600`.
  - Gaps:
    - No window occlusion handling in Ferrate yet.
    - Plain `<video src>` keeps its pipelines in hidden tabs.
    - A browsing-power pair read about 7% higher on the branch, within the session's large drift.

- 2026-11-23: **Paint and pacing round (ADR-0025).**
  - **Fixed: CSS background images missing.** On pages with many images only some loaded. The cause was the network, not layout: Servo opened one TCP connection per request with no per-host limit, so 48 simultaneous connects overflowed small listen queues and macOS reset the rest.
    - Now at most 6 connections per scheme+host+port, as in Firefox.
    - Safe (bodiless) requests are retried after a connection reset, as Gecko does: up to 10 attempts.
    - `test_background_images.py`: 48/48, previously 14/48.
  - MotionMark (load 2–6, interleaved):
    - Branch median 2962 (range 2161–3176) vs baseline median 927 (range 211–2304) vs Firefox mean 2231.
    - Multiply and Leaves no longer collapse.
    - About half the runs still hang after Suits on both builds (an existing script-thread spin).
  - **Reverted by the lead:** the macOS display-link refresh driver with non-blocking present (`f1e5beb5ca6`). It broke clicks inside iframes: Storage Access checks failed 3/3, and passed 3/3 with the revert.
    - The surfman `NON_BLOCKING_PRESENT` support stays in `third_party/surfman`, default off.
    - **Re-landed** (`dfce06872ae`) after the fix `02e6baa4f81`. Root cause: a WebDriver/render race, not a hit-test bug. WebDriver computed click points from script layout, while Paint hit-tested the display list WebRender already had. After an iframe navigates, the parent's display list points at the new pipeline only on its next rendering update. Non-blocking present made clicks arrive about 3 ms after load instead of about 80 ms, inside that window. Real users click what is on screen, so they were not affected.
    - The fix: element-origin pointer input waits for pending rendering updates of the target context and its ancestors (up to 500 ms each). Paint flushes queued display lists and the scene builder before hit-testing button presses.
    - Results:
      - `test_click_after_load.py`: iframe clicks 30/30 (unfixed driver: 19/20 and 9/10).
      - Storage Access checks 5/5.
      - Lead re-run on `ferrate`: test_privacy_m4, test_click_after_load, test_youtube, test_extensions, test_find, test_m4_content (32/32) and test_background_images all pass.
      - Blank-window idle wakeups 0.0–0.1/s.
      - MotionMark single tests vs the reverted build: Multiply 2587–2646 vs 69–123; Leaves 3616–3652 vs 92–2523; Design 311–327 vs 2.4–307.
    - **MotionMark hang root cause: Suits.** The ramp jumps from 1000 to 23714 particles. Each particle is an inline SVG with its own gradient, and Servo reserializes the SVG subtree and rasterizes it with resvg on every mutation, so one frame takes minutes on the script thread. Faster builds reach this level more often.
    - Known, not fixed: WebDriver clicks inside frames ignore the frame's offset in the parent (about 10 px).

- 2026-11-23: **User-reported site fixes.**
  - **Bilibili:** pages rendered unstyled and videos did not load. Content blocking blocked everything on `s1.hdslb.com`, Bilibili's own CDN (CSS, player). Disconnect lists Bilibili under FingerprintingInvasive with only that domain, keyed by `https://bilibili.com`. The conversion exempted only the listed domains, not the entity's own site. The site key's host is now exempted too, as Firefox's entity list does (`6a38b860fdf`). Verified: the home page is styled and a video plays with danmaku; only `log-reporter.js` (EasyPrivacy) stays blocked.
  - **Chinese text looked like print** (YouTube and any site whose font stack is Latin-only): the macOS Han fallback was Songti SC (serif). It is now PingFang TC/HK/SC, chosen from the user's preferred languages, with Songti as the next fallback (`1a3048d1d70`).
  - **Zhuyin/Pinyin input in page fields** stopped working after the location bar had been used: egui and the page share winit's IME switch, and egui switched it off on the frame after the page switched it on, so keys arrived as raw layout characters (ㄇˇ). IME is now re-asserted after each egui frame while a page field owns it (`servoshell` commit "IME (Zhuyin, Pinyin) works in page fields..."). Verified by hand with the Zhuyin input source in YouTube's search box and the location bar; the composition shows and commits. Simulated keys always produce ㄇ, so typing a real syllable was not tested automatically.
  - Tests: content_blocker and fonts unit tests pass; test_privacy_m4 passes; test_youtube passes (one search-render failure at load average ~25; it passed on rerun).

- 2026-11-23: **DOM perf round 4 (ADR-0026), merged.**
  - Changes:
    - Word-by-word text shaping with per-font word caches, shared across documents for system fonts.
    - Cheaper text segmentation lookups.
    - `getBoundingClientRect` inside unscrolled scroll containers without rebuilding the stacking context tree.
    - Inline SVG serialized without cloning.
    - Idle-time GC of large exited documents.
  - Speedometer 3.1 (six interleaved rounds, load 3–6): geomean 40.91 → 37.86 ms (−7.5%), score 24.8 → 26.4. Firefox 20.43 ms / 49.6, so Ferrate takes 1.85× Firefox's time (was 2.00× in this session). Target not met.
  - Notable suite gains:
    - TipTap 118 → 96 ms.
    - NewsSite-Next 90 → 79 ms.
    - ES5, Perf-Dashboard, observable-plot and jQuery about 15% faster with the exit GC.
  - The idle-time GC is a judgement call: four suites are consistently faster, but the total is within noise. The second of its two commits is titled "WIP"; ADR-0026 records its verification.
  - The full BSD-3 notice was added for the code ported from Blink's HarfBuzzFace.
  - Lead re-run after the merge: click_after_load, find, m4_content, background_images, privacy_m4, extensions and youtube all pass.
  - Next leads:
    - The rendering part of each step is 2.5–4× Firefox's.
    - Restyling 404 existing elements costs 5–7 µs each, with no style sharing. Suspect: later-sibling subtree restyle.
    - The stacking context tree and display list are rebuilt for the whole document every frame.

- 2026-11-23: **Inline SVG mutation (ADR-0029), merged: MotionMark no longer hangs in Suits.**
  - Root cause: O(N²) `RootCollection::unroot` during SVG serialization, not resvg. A Suits-like frame went from about 2 s to 30–40 ms.
  - Also fixed:
    - descendant changes were never repainted (so the earlier Suits scores were not real);
    - SVG text vanished on re-parse;
    - a GC borrow panic crashed about 1 in 3 full MotionMark runs;
    - SVGs went blank while updating.
  - Full MotionMark: 0 Suits hangs in 9 valid runs on the fixed builds vs 2 of 4 on the baseline; completed scores 2108–2677.
  - WPT `svg/`: 10 more passes.
  - Lead re-run after the merge: all 7 e2e regression tests pass.
  - Still to measure on a quiet machine: five consecutive full runs, and Speedometer/JetStream A/B.
  - Note: the svg agent killed a process it had not started (a Python `http.server` on port 8977, PID 20264).

- 2026-11-23: **Restyle invalidation (ADR-0028), merged.**
  - The ~400 needless restyles per step were not caused by slow-selector sibling damage. They were static inline SVG icons getting a full restyle whenever they were serialized or their image loaded.
  - Fix: a new `NodeDamage::Box` rebuilds the box without restyling.
  - Speedometer subset (8 rounds): score 23.4 → 25.1, geomean −7.8%. The Complex-DOM suites are 4–15% faster.
  - Cold start unchanged.
  - JetStream −1.8% across two sessions that disagreed on the direction, so within noise.
  - Lead merge with the SVG round: the conflict was resolved with `Box` on the SVG paths. Dynamic fill and width changes still repaint (screenshot check), and the 7 e2e regression tests pass.

- 2026-11-23: **Display list culling (ADR-0027), merged.**
  - Content more than one viewport away from the visible area is left out of the display list. Kill switch: pref `layout_display_list_culling_enabled`.
  - Microbench: repainting one element 0.60 → 0.36 ms.
  - Speedometer (5 rounds, all faster): on top of the ADR-0028/0029 merge 39.77 → 39.18 ms; TipTap −11 to −14%.
  - No regression in cold start or the MotionMark single tests.
  - WPT: no new unexpected results in 4,806 paint-related tests.
  - Known side effect: on en.wikipedia, glyph anti-aliasing changes slightly after a culled rebuild; nothing stale or missing was seen.
  - Lead merge: the 7 e2e regression tests pass and dynamic SVG still repaints.
  - Biggest remaining gap: the whole-document stacking context tree rebuild, about 33% of a Complex-DOM step.

- 2026-11-24: **Window occlusion and plain-media decoder release (ADR-0031), merged. Default search engine is now Google.**
  - An occluded or minimized window treats its visible tab as hidden (no rendering or rAF, throttled timers, `visibilityState` hidden); audible media keeps playing. Minimized animated page: CPU 12% → 0.1%, context switches ~1900 → ~20 per second.
  - Off under WebDriver unless `FERRATE_WINDOW_OCCLUSION=1`, so benchmarks behind other windows keep running. WebDriver Minimize Window was added.
  - Plain `<video src>` releases its decoders when paused or hidden (range-capable servers only). Four hidden tabs with two videos each: threads 145 → 74, GStreamer threads 69 → 9, footprint ~330 → ~235 MB.
  - New tests in `bench/`: test_occlusion, test_occlusion_youtube, test_media_release.
  - Lead re-run after the merge: 9 regression/e2e tests pass. test_occlusion failed on the first two launches after the build, then passed three times (same unexplained flake the agent saw).
  - Default search engine changed from DuckDuckGo to Google, at the user's request (address bar, new tab page, preferences default).

- 2026-11-24: **Compatibility round 2 (ADR-0030), merged: top-100 usable rate 79.6% → 88.8%.**
  - Fixed a regression from ADR-0029: inline SVG in flex items was re-rasterized every frame, so 8 sites never settled (cloudflare, github, vimeo, mozilla, bit.ly, shopify, brave, roku).
  - New: `:has()` with invalidation, a Web Animations timing model (keyframes are not applied to style yet), `checkVisibility()`, SVG `getTotalLength()`/`getPointAtLength()`.
  - CSS now reaches inline SVG, so icons coloured by CSS are no longer black.
  - FontFace and adoptedStyleSheets are on by default. This settles the open FontFace decision.
  - WPT: about 2,000 more subtests pass.
  - Taiwan sites load: youtube, bilibili, Google, facebook, github, zh.wikipedia, ptt, shopee, momo, Bahamut. Dcard stops at a Cloudflare check.
  - Still broken: bot walls; live/outlook (slow redirect); vimeo (hero video, no IndexedDB indexes); charter (Angular never boots).
  - Not measured yet: MotionMark Suits cost now that SVG descendants are styled.
  - Lead re-run after the merge: 8 e2e tests pass and dynamic SVG repaints.

- 2026-11-24: **Incremental layout (ADR-0035), merged.**
  - Clean formatting contexts reuse their fragments, query geometry is incremental, box tree rebuilds stop at blocks, and scroll-offset reads no longer rebuild the stacking context tree.
  - Relayout of one element on a 7,000-element page is 3–5× faster (38.5 → 7.8 ms per 100).
  - Speedometer about +2% (24.5 → 25.0, HEAD higher in all 3 quiet rounds).
  - Cold start 263 → 253 ms.
  - WPT layout suites (13,931 tests): no new unexpected results. Differential fuzzer clean. Lead re-run: 8 e2e tests pass.
  - The remaining Speedometer gap is mostly not layout: stacking context tree plus display list about 15% of a Complex-DOM step, style about 8%.

- 2026-11-24: **Frame pacing (ADR-0032), merged: MotionMark no longer collapses.**
  - Full MotionMark on a quiet machine: 1684 / 2096 / 1915 vs base 753 vs Firefox 2777, so 61–75% of Firefox. All 7 full runs completed.
  - Root causes:
    - egui's delayed repaints (caret blink) were treated as immediate, giving two presents per refresh and a blocked main thread.
    - Ticks were serialized behind WebRender.
    - vello_cpu workers spin-wait.
    - Boosted threads had no QoS class on macOS.
    - surfman had a single spare surface.
  - Idle blank window: context switches ~1200/s → ~1/s.
  - Canvas now renders single-threaded by default: stable under load, but a slower peak.
  - surfman spare-surface pool applied in `third_party/surfman`.
  - Lead re-run after the merge: 9 e2e tests pass.
  - Left: Design, canvas peak, Images under load, Multiply.

- 2026-11-24: **Incremental stacking context tree (ADR-0033) and DOM/GC round 5 (ADR-0034), merged.**
  - ADR-0033:
    - The stacking context tree is rebuilt in place and reuses unchanged subtrees. Opacity changes go through WebRender property bindings, with no display list rebuild.
    - Long-lived pages: 20–32% faster per step in the microbenchmark.
    - Speedometer unchanged: each iteration reloads the page, and the recording cost offsets the gain.
    - Kill-switch prefs exist.
  - ADR-0034:
    - Idle-time major GC for visible documents; parser-created inputs skip redundant work; smaller DOMParser overheads.
    - Speedometer 24.7 → 25.4 (geomean −3.3%); jQuery and ES5 are 6–9% faster.
    - Lazy reflectors rejected: about 4% gain for high risk.
  - Lead check on merged `ferrate`: Speedometer 26.3 / 26.1; full MotionMark 887 / 2423, both completed. 9 e2e tests pass.
  - Speedometer is still about 54% of Firefox. No single hotspot is left in the DOM suites.

- 2026-11-24: **JS engine round 2 (ADR-0036), merged.**
  - JetStream's true ratio at low load is 0.88 of Firefox. The earlier 0.98–1.00 was a loaded-machine artifact.
  - Firefox's JIT Spectre mitigations are now on in single-process mode, for security parity. Cost: JetStream −5.6%, to about 0.83 of Firefox. Speedometer unchanged.
  - Rejected: ThinLTO (Apple ld fails), PGO retraining under load, rAF JIT retention. Engine settings already match Firefox.
  - Lead re-run after the merge: 8 e2e tests pass.

- 2026-11-25: **YouTube Shorts crashes fixed (ADR-0037), user-reported.**
  - Crash A: a video's external image was unregistered before WebRender dropped it (main-thread panic, or a hang).
  - Crash B (found by the lead with the new test): `WebView::notify_input_event` held a RefCell borrow while Paint drained messages. Any click during an animation state change crashed the browser, not only on Shorts.
  - False "You're offline" and stuck videos: YouTube's ~170 KB `ST-` cookie was stored and sent, giving 413 on every request. Cookies over 4096 bytes are now ignored, as in Firefox and Chrome.
  - New `bench/test_youtube_shorts.py`: passes 2/2 on merged `ferrate`. The 7 regression tests pass.
  - Left: the Shorts next/prev buttons are not clickable (`pointer-events: all` is missing in Stylo), a small wheel scroll does not advance, and the first ArrowDown is ignored.

- 2026-12-01: **console, NavigatorID, Fetch Metadata, reload (agent/cf, ADR-0049), merged and packaged.** `console.log` no longer runs page script (getters, proxy traps); `navigator.appVersion`/`platform`/`oscpu` follow the HTML specification; UI navigations send `Sec-Fetch-Site: none` and `Sec-Fetch-User`; reload keeps its referrer; `Upgrade-Insecure-Requests` condition fixed. **dcard.tw still loops:** Cloudflare issues `cf_clearance`, Ferrate sends it back, the server challenges again. Known unusable site.
- 2026-11-30: **Cloudflare challenge no longer hangs (agent/cf, ADR-0048), merged and packaged.** Message events in workers and on MessagePorts carried the sender's origin instead of the empty string, so the challenge's worker never answered. After the fix dcard.tw reaches the "Verify you are human" checkbox in 10 of 11 plain launches (before: stuck every time). Turnstile's invisible mode is still refused by Cloudflare's server.
- 2026-11-30: **Scroll animation quality and rAF pacing (agent/jank, ADR-0045), merged and packaged.**
  - Animated scrolls (Page Down, anchors, `scrollTo` smooth) ramp like Firefox's (Gecko's Bézier curve and durations) and no longer stand still for a refresh and then jump.
  - `requestAnimationFrame` runs once per display refresh (60.2-60.3/s on five test pages; before up to thousands a second). This was the MotionMark collapse: 2915-3005 in four runs, start page detects 60 fps in 12 of 12 launches.
  - A first version also gated animation updates and made nine web-animations tests time out; fixed before merging. Animation and timer WPT (606 tests) identical to the build before; scroll and event directories no regression.
  - Unit 47/47; 23 e2e and the three scroll checks pass.
  - **Open:** first use of a WebRender shader stalls one frame by 9-11 ms; `gfx_precache_shaders` removes it for +150 ms to first present (owner's decision). `test_session_restore.py` fails with a WebDriver 404 on builds before and after.
- 2026-11-30: **Distribution build (agent/cf, ADR-0047), merged.** `mach package` from conda env `ferrate-dist` bundles no GPL code (LGPL ffmpeg, no x264/x265), fails if it would, generates notices (`about:license`), drops Servo logos, signs ad hoc with the hardened runtime. Codec support unchanged. Not notarized (no Developer ID). 12 of 13 e2e on the packaged app pass; `test_m4_content` fails one check only because it looks for resources next to a non-bundled binary.
- 2026-11-30: **First Linux/Windows CI run.** Windows compiled and linked; one unit test assumed a Unix absolute path (fixed). Linux stopped in `mach bootstrap` (cargo-binstall needed a newer rustc; the workflow now installs a prebuilt one).
- 2026-11-30: **Published.** https://github.com/Chihen-Tai/ferrate (this repository) and https://github.com/Chihen-Tai/servo (branch `ferrate`). MPL-2.0 `LICENSE`, `README.md`, `LICENSE-CHROMIUM` and missing headers added after a licence audit; Chrome Web Store install is behind `shell_extensions_store_install_enabled` (off).
  - The packaged `Ferrate.app` must not be redistributed yet: conda's GPL ffmpeg, no notices in the bundle, Servo logo files. A distribution build is in progress (ADR-0047, pending).
- 2026-11-30: **Linux and Windows source preparation (agent/sweep, ADR-0046), merged.**
  - Cross type-checked from macOS for `x86_64-unknown-linux-gnu` and `x86_64-pc-windows-msvc`. **Nothing has been built, linked or run on either system.**
  - Two compile errors and several runtime faults fixed; packaging renamed to Ferrate; hand-triggered workflow `.github/workflows/ferrate-desktop.yml`; hand-over document `docs/ferrate/BUILDING-linux-windows.md` in the fork.
  - macOS regression on the merged build: unit tests 47/47, 14 of 16 e2e pass. `test_menubar.py` ("self-test keys were posted") and `test_session_restore.py` (WebDriver 404 after closing the selected tab) fail the same way on the build from before the merge when other agents drive OS input at the same time; both need a rerun on a quiet machine.
  - Pre-existing failures found: `test_settings.py` "prefs.json holds the changes", `test_downloads.py` "footprint < 25 MB" (+123 MB).
- 2026-11-30: **One present per refresh, wheel gestures, Ctrl+Tab (agent/jank, ADR-0044), merged and packaged.**
  - Heavy pages scroll on nearly every refresh (yt-watch 31-42 -> 64 of 64 moving refreshes; Firefox 62-66). The cause was ~180 presents per second on a 60 Hz display, not expensive frames.
  - Ctrl+Tab works with the URL bar focused. `test_tab_shortcuts.py` 8/8; `check_scroll_offsets.py` passes with the screen unlocked.
  - WPT (1983 tests) no regression; e2e pass; Speedometer, cold start, memory, idle presents unchanged.
  - **Open:** MotionMark collapsed once in 7 runs (16 "@ 90fps") and never in 5 on the build before. Animated scrolls look rougher than Firefox on screen (`bench-new/smoothfeel.py`). See ADR-0044 "Left".
- 2026-11-30: **Smooth script and CSS scrolling (agent/jank, ADR-0043), merged and packaged.**
  - `scroll-behavior: smooth`, `scrollTo/scrollBy/scrollIntoView({behavior: 'smooth'})`, anchor links and `scrollTop` setters animate with Firefox's spring; `scrollend` fires once.
  - WPT (2085 tests in 7 directories) vs base: 132 better, 0 worse. `bench-new/check_smooth_scroll.py` 37/37.
  - Regression on the merged build: 14 e2e and 47 servoshell unit tests pass.
  - Still unverified because the screen was locked: `test_tab_shortcuts.py`, `bench-new/check_scroll_offsets.py`, and how any of the scrolling work looks on screen.
- 2026-11-30: **Responsiveness (agent/jank, ADR-0040), merged and packaged.**
  - Wheel and trackpad scrolling no longer waits for the page's script thread (unless the page has a non-passive wheel listener). zh.wikipedia right after load: 2 -> 60 of ~65 frames moving.
  - Keyboard and mouse-wheel scrolling is animated (150 ms ease-out).
  - Regression on the merged build: 13 of 16 e2e pass, unit tests 47/47. `test_freeze` failed once and passed 2/2 on rerun. **`test_tab_shortcuts.py` and `bench-new/check_scroll_offsets.py` are NOT verified on the merged build**: they need OS-level input and the screen was locked. Rerun both with the screen unlocked.
  - Unexplained single-run numbers to re-measure: yt-watch rAF max while scrolling 116 -> 616 ms, google 76 -> 265 ms, facebook FCP 791 -> 1606 ms, momo one 433 ms pause.
  - Left, by what users feel: main-thread compositing (~40 fps on heavy pages), checkerboarding on fast scroll, script-driven smooth scrolling, background tabs slowing foreground loads, overscroll.
- 2026-11-30: **Site bug sweep (agent/sweep, ADR-0041) and inline SVG invalidation (agent/cf, ADR-0042), merged and packaged.**
  - Sweep of 72 site entries and 47 local feature pages: no engine crash or hang.
  - Fixed: requests resent on a closed reused connection (pages lost resources), CSS `mask-image` icons, `document.execCommand` and `navigator.clipboard.writeText`, `cookieStore`, `*-variations` font formats, `document.fonts.check()`, `performance.timeOrigin` / `measure()`.
  - Inline SVG repaints when its content is restyled, hovered or animated; CSS animations on SVG content run.
  - Regression on the merged build: 13 e2e tests and 47 servoshell unit tests pass.
  - Not fixed, by priority: see ADR-0041 (E.SUN bank page cannot scroll, IndexedDB, viewBox-only SVG size).
- 2026-11-25: **Live streams (agent/live), Turnstile rendering (agent/cf), Twitch and locale fixes, merged. See ADR-0038 and ADR-0039.**
  - **YouTube live plays.** An MSE appsrc's start seek pinned tracks at 0, and `remove()` wrongly reset the append state.
  - **Bilibili live** no longer stalls after removals.
  - **Twitch** was blocked by our own content blocker; Disconnect entity exemptions now span all categories.
  - **Cloudflare Turnstile widget renders.** A `<style>` added to a shadow root after layout was never applied; an outer `<svg>`'s opacity was applied twice. Whether dcard's challenge then passes must be tried by the user: under WebDriver it stays at "verifying".
  - **Locale:** macOS zh-Hant-US is now reported as zh-TW (navigator.language, Accept-Language).
  - **Tests:** new `bench/test_youtube_live.py` and `bench/test_mse_live.py`. Lead re-run: 8 + 8 e2e tests pass.
  - **PAUSED at the user's request.** agent/jank (responsiveness) and agent/sweep (site bug sweep) were stopped mid-work; their worktrees wt/jank and wt/sweep are kept. `Ferrate.app` has not been repackaged since these merges.

### Compatibility (Tranco top-100, `bench/compat.py`, 1280×800, compared against Firefox screenshots)
| Date | Servo commit | ok | degraded | broken | Firefox failed | Usable rate |
|---|---|---|---|---|---|---|
| 2026-11-21 | d2922bee6 | 60 | 12 | 24 | 4 | **75.0%** (72/96; about 77% after correcting amazon and zoom misclassifications) |
| 2026-11-24 | 8dcd5822343 (ADR-0030; before on b483f82b9c7: 69/9/20/2, 79.6%) | 78 | 9 | 11 | 2 | **88.8%** |

Broken sites by cause:
- The site's JS errors out and shows its own error page: vimeo, spotify, f5, unity3d, shopify, snapchat, linkedin, ui.com, amplitude.
- Bot walls: office.com, skype, epicgames.
- Content never fills in: msn, live, outlook, dzen, charter, afternic.
- Blank page: tumblr, godaddy.
- Hangs: stripe, intuit.

### Benchmark trend
Final round on 2026-11-21. Same machine and method for every browser: `phys_footprint` from `proc_pid_rusage`, summed over processes, measured after 300 s idle. Idle CPU and wakeups are averaged over the last 60 s.

| Metric | Ferrate | Firefox 160 | Chrome 157 | Ferrate ÷ Firefox | Target | Met |
|---|---|---|---|---|---|---|
| 20 tabs, footprint after 5 min idle (2026-11-23, default budget 1/10 RAM) | 2488 MB | 5697 MB | 3415 MB | 44% | ≤ 50% | yes (ADR-0021; Firefox read 5408–5697 MB that day) |
| 20 tabs, with unloading off (2026-11-23) | 3174 MB | 5697 MB | | 56% | ≤ 50% | **no**: page content (JS ~800 MB, DOM+layout ~400 MB) |
| 20 tabs, idle CPU | 4.9% | 20.8% | 8.8% | 23% | ≤ 50% | yes |
| 20 tabs, idle wakeups | ~93/s (2026-11-22, load 1.6); whole-process wakes 176–306/s after ADR-0018 | 38–75/s | 82/s | ~120–240% | ≤ 50% | **no**; the spec metric needs a quiet machine to re-measure |
| Single blank tab, footprint | 200 MB | 839 MB | 254 MB | 24% | ≤ 50% | yes |
| Cold start to page `load` | 209 ms | 819 ms | 301 ms | 26% | ≤ 50% | yes |
| Speedometer 3.1 | 26.1–26.3 (2026-11-24, after ADR-0032–0035; Ferrate only) | 48.6 (11-23) | 56.5 (11-21) | ~54% | ≥ Firefox | **no** |
| JetStream 2.2 | 342.6 (2026-11-23 night, quiet round) | 386.0 | 589.2 (11-21) | 89% | ≥ Firefox | **no**; loaded rounds are unusable (Firefox read 109–147) |
| MotionMark 1.3.1 | 1684–2096 (2026-11-24, ADR-0032, quiet) | 2777 | 10287 (11-21) | 61–75% | ≥ Firefox | **no**; completes 7/7 and no longer collapses |
| Power (YouTube 1080p, fixed script) | YouTube 1080p60: 67 J CPU / 10 min, 52% CPU | not comparable (locked screen) | | | ≤ Firefox | **not measured**; needs an unlocked session (ADR-0021) |
| Install size (`.app`, `du -sh`) | 293 MB | 527 MB | 2.1 GB | 56% | ≤ Firefox | yes. `mach package` builds `Ferrate.app` (stripped); the dmg is 123 MB; GStreamer libraries are 163 MB of it |

Caveats:
- Ferrate is still single-process and does not render about 25% of the top-100 sites correctly (see the compatibility table), so this comparison flatters Ferrate.
- Earlier rows below used the `footprint` tool. It counted shared memory in multi-process browsers more than once, so its Firefox and Chrome figures read high.

Blank tab (`bench/bench.py`, median of 3):

| Date | Browser | Cold start (ms) | Footprint (MB) | Processes | Note |
|---|---|---|---|---|---|
| 2026-11-20 | Ferrate (servoshell, before the font fix) | 243 | 371 | 1 | upstream baseline |
| 2026-11-20 | Ferrate | 222 | 171 | 1 | font mmap; content blocking without lists |
| 2026-11-20 | Chrome 157 | 333 | 590 | 12 | |
| 2026-11-20 | Ferrate | 228 | 208 | 1 | content blocking with lists cached |
| 2026-11-20 | Firefox 160.0.1 | 944 | 1695 | 11 | `/Applications/Firefox.app`; footprint depends on settle time (~840 MB at 15 s on about:blank) |
| 2026-11-20 | Chrome 157 | 355 | 587 | 12 | |

20 real sites (`bench/tabs.py`, 120 s idle; sites vary between runs by ±10%):

| Date | Build | Footprint after idle (MB) | Idle CPU (%) |
|---|---|---|---|
| 2026-11-20 | baseline | 5857 | 57 |
| 2026-11-20 | hidden docs skip rendering, background video paused | 5289 / 5765 | 41 / 39 |

20 real sites, 300 s idle, three browsers on the same machine (`bench/tabs.py --browser X --idle 300 --cpu-window 60`):

| Date | Browser | Footprint after load (MB) | Footprint after 5 min idle (MB) | Idle CPU (%) | Processes |
|---|---|---|---|---|---|
| 2026-11-20 | Ferrate (default memory budget 3 GB, allocator fix) | 4217 | **2890** (26% of Firefox) | **5.3** (37% of Firefox) | 1 |
| 2026-11-20 | Firefox 160.0.1 | 10470 | 11292 | 14.4 | 79 |
| 2026-11-20 | Chrome 157 | 7105 | 7310 | 5.4 | 83 |

Do not treat these as goals met yet:
1. Ferrate hit the memory budget and unloaded some background tabs, which reload when switched to. Without unloading it uses about 5.5 GB, roughly 50% of Firefox.
2. Ferrate runs single-process without site isolation; Firefox uses Fission.
3. Some sites do not fully render in Servo, so they also use less memory. The Tranco top-100 visual comparison will be the baseline for a fair comparison.
4. Summing footprint across processes may double-count shared GPU memory (IOSurface), which inflates multi-process browsers.

### Known issues
- **Idle wakeups exceed target: 550/s vs. Firefox's 68/s.**
  - A blank window plus the WebDriver server costs 12.5/s.
  - Hidden static pages add almost nothing, so timer alignment works.
  - The excess comes from site activity: CNN 68, NPR 47, Stack Overflow/Amazon/X/weather.com/Medium about 20–35 each.
  - Remaining sources:
    - GStreamer pipelines that are paused or muted keep the CoreAudio device open. Releasing it needs stream selection or pipeline rebuilds in the media backend (M2).
    - There is no CPU-budget throttling for background tabs like Firefox has.
    - Network-driven wakeups.
- In `-M` multiprocess mode, content processes do not exit when the main process gets SIGKILL. 39 orphaned processes were found after testing. They need to detect parent death (IPC disconnect → exit). Must be fixed before M6.
- The macOS `footprint`, `vmmap` and `sample` tools hung system-wide during testing; they need a task port. The bench now uses `proc_pid_rusage` and `proc_pidinfo` instead. `test_image_discard`'s check that only separates graphics memory is skipped while the `footprint` tool is unavailable.
- Freeze does not stop dedicated workers, and tasks from open WebSockets keep piling up until the tab is shown. WebRTC and Web Locks pages are not exempt from freezing.
- The shrinking GC applies to the whole script thread. When a visible tab shares that thread with a hidden one, the visible tab pays the GC pause and loses its JIT code too.
- `test_tab_unload.py` "restored URL" is flaky when another servoshell instance runs at the same time. The base binary fails the same way. It passes 5/5 when run alone.
- Downloads are not supported. Servo never reads Content-Disposition, and `<a download>` is a TODO (`docs/notes/downloads.md`).
- Private cookies are cleared only when the app exits, not when the last private window closes.
- `mach package` builds `Ferrate.app` and `ferrate.dmg` on macOS, but the Linux archive is still named `servo-tech-demo.tar.gz`, and the `servo:` URL scheme has not been renamed.
- 20-tab memory (~5.5 GB) and idle CPU (~40%) are far from target. The breakdown is still under investigation (jemalloc purge, per-tab heaps, event loops not shared across tabs).
- Audible background video still decodes. GStreamer ignores disabling the video track mid-playback, so this needs track selection in the media backend (M2).
- Video color conversion runs on the CPU in software (`video_orc_convert_*`). Hardware decoding and a GL upload path are needed (M2).
- Conda GStreamer lacks the nice, theora and webrtc plugins, so GStreamer falls back at init. WebRTC media is unavailable until those plugins exist.
- servoshell `-o` writes a screenshot but does not exit. That needs `-x` as well, and it is not a bug.
- The memory metric is macOS phys_footprint (from the `footprint` tool), which is what Activity Monitor shows; USS needs root. Ferrate currently runs single-process, while Chrome uses 12 processes. Isolation work (M6) will add processes and memory.

## Open decisions (need a human)
- **Release signing key for updates:** generate and safeguard a production ed25519 key (embedded at build time via `FERRATE_UPDATE_PUBLIC_KEY`), choose an update server, and decide whether to add a "Check for updates" UI.
- **Site isolation default:** the recommendation is to keep `off` (resources first) and offer `strict` as an opt-in. Making `strict` the default costs about +1.1–1.4 GB for 20 sites.

- **Name "Ferrate" (renamed from Ferrule, then Ferrous, on 2026-11-21):**
  - A web search found no software product named Ferrate.
  - US marks containing "Ferrate" (FERRATOR, FERRATE SOLUTIONS) are in water treatment, a different class.
  - "Ferrous" was dropped because of Ferrous Systems (a Rust company) and the `ferrous-browser` crate.
  - Before public release, run a formal trademark search (USPTO and the target regions) and check domain availability.

- **Installing from the Chrome Web Store:**
  - Ferrate downloads CRX packages through the public update endpoint (`clients2.google.com/service/update2/crx`), as other Chromium-based browsers do, with `prodversion=140.0.0.0` (the API level it emulates).
  - It does not spoof the user agent.
  - Whether this complies with the Chrome Web Store terms needs a decision by someone authorized. Until then, store install is off by default in every build: the pref `shell_extensions_store_install_enabled` (default false) hides the store field in about:addons and makes the install request fail. The store is contacted only when a user installs by URL or id; extensions are never updated from it automatically. Installing from a file or an unpacked folder is unaffected.

1. **Public GitHub fork.** Should the Servo fork and Ferrate be published to GitHub? Until then, Servo commits are kept as `patches/`.
2. **Official Mozilla Sync servers.** The Mozilla Accounts ToS (2026-09-16) neither permits nor forbids non-Firefox clients. The plan is to default to self-hosted syncstorage-rs until Mozilla confirms in writing.
