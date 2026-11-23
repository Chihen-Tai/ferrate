# ADR-0025: Background images that never paint, and frame pacing

Status: proposed (2026-11-23), branch `agent/gfx2` (worktree `wt/gfx2`)

## Context
ADR-0023 listed "CSS background images: when many load at once, only a few paint, and a different
few after each relayout" as an engine bug (40 `div::before` PNG backgrounds: about 8 painted).
ADR-0018 left two network/graphics gaps: no per-host connection limit (gap 7) and MotionMark
bimodality from a present that blocks the main thread until the next vblank (gap 1).
Machine: 10-core Apple Silicon, 60 Hz built-in display, shared with three other agents; every
number carries its load average.

## Background images

### Root cause: a network failure, not layout or the image cache
- New e2e `bench/test_background_images.py`: 48 distinct 16x16 PNGs as `div::before`
  backgrounds, served by Python's `http.server`, checked pixel by pixel in WebDriver screenshots
  after load, after three forced relayouts and after a second navigation.
  Baseline: 14/48 after load, the same 14 after every relayout, 9/48 after the reload.
- The missing cells are background white. `new Image()` for the same URLs reported
  `complete && naturalWidth == 0`: the loads had failed, so layout, the pending-image listeners,
  WebRender keys and image discard were all working as designed for a failed image.
- The same page painted 48/48 over `file://`, and over HTTP when the server's listen backlog was
  raised from 5 to 1024 (PNG and SVG alike).
- Servo opened one TCP connection per request with no per-host limit (ADR-0018 gap 7). 48
  simultaneous connects overflow a small listen queue, and macOS resets the overflow
  (48 raw parallel connects to `http.server`: 30 ok, 18 `ConnectionResetError`). Firefox 160
  on the same page and server opens at most 6 connections and paints 48/48.
- "A different few after each relayout" was not reproduced: failed loads are cached, so the
  same cells stay blank until a reload. The pdf.js toolbar on the current build draws all its
  icons (resource: URLs, no TCP), so that part of the ADR-0023 report no longer reproduces.

### Fix (two commits)
1. `net: limit connections to 6 per scheme, host and port` (`components/net/connector.rs`).
   `InstrumentedConnector` takes a permit from a per-pool-key semaphore before connecting; the
   permit lives with the connection, idle in hyper's pool included. hyper-util's legacy client
   races pool checkout against connect, so a request waiting for a permit is handed the next
   connection returned to the pool. One semaphore map per client, so private, normal and DoH
   clients cannot starve each other through idle connections. Server-side maximum concurrency
   48 → 6 (Firefox: 6).
2. `net: resend safe requests reset before a response arrived` (`components/net/http_loader.rs`).
   On a loaded machine even 6 connects can overflow a backlog of 5; the handshake completes from
   the SYN cache and the connection is reset while the request is written (BrokenPipe,
   ConnectionReset, hyper "connection was not ready"). Gecko restarts such transactions
   (`nsHttpTransaction::Close`, NS_ERROR_NET_RESET, no data received,
   `network.http.request.max-attempts` = 10). Bodyless safe-method requests whose error chain is
   a reset/abort/broken pipe/canceled/incomplete message are now resent, up to 10 attempts with a
   10·n ms pause. Connection refused, DNS and TLS errors are not retried. A connect-only retry
   was tried first and dropped: most resets come after connect.

### Results
| Run | Navigations with missing images |
|---|---|
| baseline, backlog 5 | 10 of 10 (plus 14/48 on first load) |
| limit only, backlog 5, load ~20 | 11 of 20 (1-3 images each, ConnectionReset) |
| limit + resend, backlog 5 | 0 of 26 |
| limit + connect-only retry, backlog 1 | 8 of 8 (9-17 images each) |
| limit + resend, backlog 1 | 1 of 8 (2 images) |
| Firefox 160, backlog 1 and 5 | 0 of 18 |

`test_background_images.py`: PASS twice (48/48 after load, after 3 relayouts, after reload).

## Frame pacing
### Change
- `servoshell: vsync refresh driver and non-blocking present on macOS`
  (`ports/servoshell/desktop/display_link.rs`, `headed_window.rs`): desktop windows get a
  `DisplayLinkRefreshDriver`, a CVDisplayLink on the window's screen whose vblank callback runs
  the `RefreshDriver` callbacks (`BaseRefreshDriver` then wakes the event loop), as Gecko's
  `OSXVsyncSource` and Chromium's `DisplayLinkMac`. It replaces the 120 Hz `TimerRefreshDriver`.
  - Idle wakeups: the link starts on `observe_next_frame` and, when a vblank finds no request,
    it asks the main thread (main dispatch queue) to stop it. Start and stop both run on the main
    thread, so they cannot race. The lock is dropped before `CVDisplayLinkStop`, which waits for
    an in-flight callback. A first version stopped the link from inside its own callback; that
    leaves a window in which a start from the main thread can be lost, so it was replaced.
- `third_party/surfman` (shared; for the lead to commit), `src/base/io_surface/surface.rs` and
  `src/lib.rs`: `NON_BLOCKING_PRESENT` (off by default, so other worktrees keep the upstream
  behavior). When it is on, `present_surface` returns right after the Core Animation commit
  instead of waiting for the next display-link callback. The next frame is rendered into a
  surface the window server no longer uses (`IOSurfaceIsInUse`): the old front surface if it has
  been released, else a third, spare surface (triple buffering, as Gecko's `SurfacePoolCA` and
  Chromium's IOSurface pools do). Only when both other surfaces are still on screen, i.e. two
  presents within one refresh, does it fall back to the old vblank wait. The spare surface is
  dropped on resize, and marked purgeable-volatile (`IOSurfaceSetPurgeable`) while it waits, so
  it does not count toward the footprint (without that the blank tab grew by one window-sized
  surface, ~5-9 MB). The display-link-on-demand patch (`upstream/surfman-display-link-on-demand.patch`)
  is unchanged; its wait moved into `ViewInfo::wait_for_next_vblank`.

### MotionMark 1.3.1 (browserbench.org, `bench/browserbench.py`, bundled launch)
Interleaved in one session (2026-11-23 07:00-09:25, load 2-6), baseline = copy of
`servo/target/release/servoshell` (ferrate `74ed3c0bceb`), 60 Hz built-in display:

| Run | Baseline | This branch | Firefox 160 |
|---|---|---|---|
| completed scores | 927 (load 4.5), 2304 (3.2), 211 (3.1) | 2962* (5.0), 3176 (2.3), 2993 (3.4), 2458 (2.3), 2161 (1.4→9.0) | 2638 (3.6), 1824 (6.1) |
| median of completed | 927 | 2962 | 2231 (mean) |
| runs that hung | 5 of 8 | 5 of 9, plus 1 of 2 for the earlier driver variant (*) | 0 of 2 |
| Multiply | 19, 181, 28 | 2557-2605 | 1920-2731 |
| Leaves | 424, 2396, 53 | 3213-3641 | 1710-2650 |
| Design | 136, 310, 4 | 73-286 | 339-559 |
| Suits | 2092, 5107, 3749 | 1595-4520 | 2435-2739 |

Final build (volatile spare surface), interleaved with the baseline at 09:40-10:10: this
branch 2161 @ 60fps (load 1.4 → 9.0; Multiply 2605, Leaves 3522) and one hung run; the
baseline hung once more. Totals for the whole session: baseline 3 of 8 runs completed, this
branch 4 of 9 (the earlier variant 1 of 2).

The DOM-heavy tests (Multiply, Leaves) no longer collapse to 2-refresh frames; every completed
run of this branch scores 2161-3176, against 211-2304 for the baseline, and is in or above
Firefox's range in the same session (1824-2638). Design is still below Firefox (gap 2 of ADR-0018).

### Pre-existing hang (both builds)
Runs that do not finish stop after the last test (Suits) or, once, in Design: the content
script thread runs at 100% CPU, the main thread is idle and WebDriver `execute` returns HTTP 500
(the script thread never takes its task) until the timeout. It happens as often in the baseline
(5 of 8) as in this branch (5 of 9), so it is not caused by this change; it is ADR-0018 gap 9.
`bench/browserbench.py` now tolerates WebDriver errors while polling and records the error body,
so a hang is reported as a timeout instead of an exception.

### Idle wakeups and footprint
Blank window, bundled launch, settle 10 s, count 20 s, interleaved, load 1.3-2.1:
| Build | package idle wakeups/s | context switches/s |
|---|---|---|
| baseline | 0.0, 0.1, 0.0 | 1.9, 2.0, 1.9 |
| this branch | 0.1, 0.1 | 2.0, 1.9 |

After a 3 s rAF animation ends, the link stops: 2.8-3.2 csw/s (baseline 2.9-3.9).

Cold start and blank footprint (`bench.run_once`, settle 10 s, 8 interleaved triples, load ~2):
| Build | startup median (range) | footprint median (range) |
|---|---|---|
| baseline | 218 ms (170-234) | 194.1 MB (191.8-199.3) |
| this branch, spare surface not volatile | 218 ms (195-239) | 199.2 MB (193.3-216.3) |
| this branch (final) | 216 ms (207-241) | 193.8 MB (179.8-195.3) |

### WPT
`./mach test-wpt --release css/css-backgrounds` on the final build: 668 tests, all as expected.

### e2e (final build)
test_background_images (new), test_image_discard, test_tab_unload, test_youtube pass.
test_freeze failed "frozen tab can be unloaded" once and passed on the rerun (the baseline also
passed on the rerun). test_m4_content: the PDF part passes; "reader: no exception" fails with
`FileNotFoundError` on the baseline binary as well (the test looks for a file next to the
binary, and both binaries ran as copies).

## Revert and re-land (`agent/gfx3`)
The display-link commit was reverted on `ferrate` (`dbdf3eb530d`): `test_privacy_m4`'s Storage
Access clicks inside an iframe were lost. Cause, from Paint traces: a WebDriver element click
takes its point from script's current layout, but Paint hit tests against the display lists
WebRender has. An iframe that has just navigated has a new pipeline, reachable only once its
parent re-renders a display list naming it (~20 ms later); a click in that window hit the
parent's `<iframe>` box. The race is old; the non-blocking present exposed it, because WebDriver
commands no longer waited for surfman's vblank wait on the main thread (the click came 3 ms
after the frame loaded instead of ~80 ms). Users click what is on screen, so they are not
affected. Fix (`02e6baa4f81`): `WaitForRenderingUpdate` makes element-relative WebDriver input
wait for the current browsing context and its ancestors to render; Paint hands queued display
lists to WebRender and flushes the scene builder before hit testing a press. New
`bench/test_click_after_load.py`. Found on the way, not fixed: WebDriver element clicks inside
a frame ignore the frame's offset in its parent (the point is frame-relative but dispatched as
top-level), so they land 10 px off; test_privacy_m4 passes only because its button is large
enough.

Re-land: `dfce06872ae` on `agent/gfx3`. Verified: SAA checks 5 of 5; test_privacy_m4,
test_youtube, test_extensions, test_find, test_m4_content, test_background_images,
test_click_after_load pass; blank window 0.0-0.1 idle wakeups/s (ferrate 0.0-0.2). MotionMark
single tests through `developer.html` (ramp, 3 interleaved rounds, load 2-3): Multiply
2587-2646 (ferrate 69-123), Leaves 3616-3652 (ferrate 92-2523), Design 311-327 (ferrate
2.4-307). Full-suite runs all hung in Suits that afternoon (gap 1).

## Remaining gaps
1. The MotionMark hang is Suits: a probe that counted the test's samples showed every test
   before it running normally (~1800 samples each), then Suits ramping from 1000 to 23714
   particles, after which one frame takes minutes on the content script thread (WebDriver
   blocked). Suits is inline SVG with a gradient per particle; Servo renders inline SVG by
   serializing the subtree and rasterizing it with resvg on every change, so 23714 shapes plus
   23714 gradients per frame is a cliff. A faster build reaches that tier more often (the
   ramp jumps a tier when the previous one holds 60 fps): on 2026-11-23 afternoon all 5
   interleaved full runs (gfx3 and reverted ferrate) and the probe run hung there. Full-suite
   scores need this fixed (SVG rendering) or Suits
   excluded.
2. On-screen presentation could not be checked by screen capture (no Screen Recording permission
   for the agent); WebDriver screenshots read back the GL framebuffer, not the CALayer.
3. The display link is bound to the screen the window opened on; a window moved to a display
   with a different refresh rate keeps the old rate (`CVDisplayLinkSetCurrentCGDisplay` on
   screen change is not done).
4. Linux and Windows still use the 120 Hz timer refresh driver and a blocking swap.
5. The request resend covers bodyless safe requests only; POST bodies are not replayable here.
   Firefox paints 0 of 18 navigations with missing images even at backlog 1; Ferrate lost
   2 images in 1 of 8 there (10 attempts with linear backoff can still collide).
6. The per-host limit is per client (normal, private, DoH), not per network partition key, and
   proxied connections are limited per destination, not per proxy (Firefox: 32 per proxy).

## Third-party code
- Followed, no code copied (MPL-2.0): Gecko `network.http.max-persistent-connections-per-server`
  (`modules/libpref/init/all.js`), `nsHttpTransaction::Close` restart conditions and
  `network.http.request.max-attempts`; Gecko `OSXVsyncSource` and `SurfacePoolCA`; Chromium
  `DisplayLinkMac` and its IOSurface pool (BSD-3-Clause).

## Files
- Servo fork (`agent/gfx2`): `components/net/connector.rs`, `components/net/http_loader.rs`,
  `ports/servoshell/desktop/display_link.rs` (new), `ports/servoshell/desktop/headed_window.rs`,
  `ports/servoshell/desktop/mod.rs`, `ports/servoshell/Cargo.toml`, `Cargo.toml`, `Cargo.lock`.
- Outer repo: `third_party/surfman/src/base/io_surface/surface.rs`, `third_party/surfman/src/lib.rs`
  (uncommitted, for the lead), `bench/test_background_images.py` (new), `bench/browserbench.py`
  (WebDriver errors while polling no longer abort a run; error bodies recorded).
