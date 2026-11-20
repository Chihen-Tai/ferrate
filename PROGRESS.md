# Ferrule progress

Ferrule is a desktop browser built on a Servo fork. Performance and memory use come first; features follow Firefox.

## Status: M1 in progress

### Done
- 2026-11-20: Build environment. Conda env `ferrule` holds rustup (toolchain 1.99.1 inside the env prefix) and GStreamer 1.28 from conda-forge. The mach patch that lets the build use conda's GStreamer instead of the system framework is in `patches/`.
- 2026-11-20: Servo fork. Upstream is `main` @ 2c70a27b1 and our branch is `ferrule`. See ADR-0001.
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
  - **Branding:** Ferrule name, with an original icon (white F with a brass band on teal).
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

### Compatibility (Tranco top-100, `bench/compat.py`, 1280×800, compared against Firefox screenshots)
| Date | Servo commit | ok | degraded | broken | Firefox failed | Usable rate |
|---|---|---|---|---|---|---|
| 2026-11-21 | d2922bee6 | 60 | 12 | 24 | 4 | **75.0%** (72/96; about 77% after correcting amazon and zoom misclassifications) |

Broken sites by cause:
- The site's JS errors out and shows its own error page: vimeo, spotify, f5, unity3d, shopify, snapchat, linkedin, ui.com, amplitude.
- Bot walls: office.com, skype, epicgames.
- Content never fills in: msn, live, outlook, dzen, charter, afternic.
- Blank page: tumblr, godaddy.
- Hangs: stripe, intuit.

### Benchmark trend
Blank tab (`bench/bench.py`, median of 3):

| Date | Browser | Cold start (ms) | Footprint (MB) | Processes | Note |
|---|---|---|---|---|---|
| 2026-11-20 | Ferrule (servoshell, before the font fix) | 243 | 371 | 1 | upstream baseline |
| 2026-11-20 | Ferrule | 222 | 171 | 1 | font mmap; content blocking without lists |
| 2026-11-20 | Chrome 157 | 333 | 590 | 12 | |
| 2026-11-20 | Ferrule | 228 | 208 | 1 | content blocking with lists cached |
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
| 2026-11-20 | Ferrule (default memory budget 3 GB, allocator fix) | 4217 | **2890** (26% of Firefox) | **5.3** (37% of Firefox) | 1 |
| 2026-11-20 | Firefox 160.0.1 | 10470 | 11292 | 14.4 | 79 |
| 2026-11-20 | Chrome 157 | 7105 | 7310 | 5.4 | 83 |

Do not treat these as goals met yet:
1. Ferrule hit the memory budget and unloaded some background tabs, which reload when switched to. Without unloading it uses about 5.5 GB, roughly 50% of Firefox.
2. Ferrule runs single-process without site isolation; Firefox uses Fission.
3. Some sites do not fully render in Servo, so they also use less memory. The Tranco top-100 visual comparison will be the baseline for a fair comparison.
4. Summing footprint across processes may double-count shared GPU memory (IOSurface), which inflates multi-process browsers.

### Known issues
- In `-M` multiprocess mode, content processes do not exit when the main process gets SIGKILL. 39 orphaned processes were found after testing. They need to detect parent death (IPC disconnect → exit). Must be fixed before M6.
- The macOS `footprint`, `vmmap` and `sample` tools hung system-wide during testing; they need a task port. The bench now uses `proc_pid_rusage` and `proc_pidinfo` instead. `test_image_discard`'s check that only separates graphics memory is skipped while the `footprint` tool is unavailable.
- Freeze does not stop dedicated workers, and tasks from open WebSockets keep piling up until the tab is shown. WebRTC and Web Locks pages are not exempt from freezing.
- The shrinking GC applies to the whole script thread. When a visible tab shares that thread with a hidden one, the visible tab pays the GC pause and loses its JIT code too.
- `test_tab_unload.py` "restored URL" is flaky when another servoshell instance runs at the same time. The base binary fails the same way. It passes 5/5 when run alone.
- Downloads are not supported. Servo never reads Content-Disposition, and `<a download>` is a TODO (`docs/notes/downloads.md`).
- Private cookies are cleared only when the app exits, not when the last private window closes.
- Packaging is still named `Servo.app` / `servo-tech-demo.dmg`, and the `servo:` URL scheme has not been renamed.
- 20-tab memory (~5.5 GB) and idle CPU (~40%) are far from target. The breakdown is still under investigation (jemalloc purge, per-tab heaps, event loops not shared across tabs).
- Audible background video still decodes. GStreamer ignores disabling the video track mid-playback, so this needs track selection in the media backend (M2).
- Video color conversion runs on the CPU in software (`video_orc_convert_*`). Hardware decoding and a GL upload path are needed (M2).
- Conda GStreamer lacks the nice, theora and webrtc plugins, so GStreamer falls back at init. WebRTC media is unavailable until those plugins exist.
- servoshell `-o` writes a screenshot but does not exit. That needs `-x` as well, and it is not a bug.
- The memory metric is macOS phys_footprint (from the `footprint` tool), which is what Activity Monitor shows; USS needs root. Ferrule currently runs single-process, while Chrome uses 12 processes. Isolation work (M6) will add processes and memory.

## Open decisions (need a human)
1. **Public GitHub fork.** Should the Servo fork and Ferrule be published to GitHub? Until then, Servo commits are kept as `patches/`.
2. **Official Mozilla Sync servers.** The Mozilla Accounts ToS (2026-09-16) neither permits nor forbids non-Firefox clients. The plan is to default to self-hosted syncstorage-rs until Mozilla confirms in writing.
