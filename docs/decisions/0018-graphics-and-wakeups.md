# ADR-0018: Graphics (MotionMark) and idle wakeups

Status: accepted (2026-11-23), branch `agent/gfx` (worktree `wt/gfx`)

## Context
ADR-0012 left MotionMark 1.3.1 at 7.5 @ 30 fps (1 of 4 runs finished; the others stalled in Images
or Suits) and 20-tab idle wakeups at 62-93/s against Firefox's 38-75/s (target ≤ 50% of Firefox).
Its diagnosis for MotionMark was "canvas drawing has no frame backpressure". Machine as in
ADR-0012 (10-core Apple Silicon, 24 GB, macOS 27), shared with two other perf agents; every number
below carries the load average it was taken at.

## Tooling (outer repo / scratch)
- A local MotionMark checkout run through `developer.html?suite-name=…&test-name=…` (one test per
  run, ramp or fixed controller), with a probe that records every frame's timestamp and complexity.
- `FFLOG` timing lines (temporary, never committed) on tick, script "update the rendering", display
  list, WebRender frame ready, render and present, captured through `open --env FFLOG=1 --stderr`.
- A per-thread wakeup approximation for idle work: poll every thread's CPU time (`proc_pidinfo`) every
  ~3 ms and count the polls in which it advanced. Unlike `ri_pkg_idle_wkups` it does not read 0 when
  the machine is loaded, and it names the thread. Per-site runs load one site, hide it behind a blank
  tab, wait 30 s and count for 8 s.
- New e2e tests in `bench/`: `test_timer_budget.py`, `test_image_error_loop.py`.

## Findings

### MotionMark
1. **The backpressure diagnosis was wrong.** Script already skips a document's rAF while its canvas
   images are being uploaded (`waiting_on_canvas_image_updates`), and the renderer only sends the
   next animation tick from `render()`, i.e. after the previous frame was built. rAF does slow down
   with canvas work (3000 arcs 16.7 ms, 20000 arcs 43 ms, 60000 arcs 127 ms per frame). A
   painter-side "skip the tick while frames are pending" was tried and reverted: it never triggered
   in the normal path and, in the one case it did, it dropped a tick.
2. **rAF loops that draw nothing ran at ~28 Hz.** Script self-scheduled them 30 ms after the last
   run (35.7 ms intervals measured). MotionMark's frame-rate detection and its warm-up are such loops,
   which is where "@ 30 fps" came from; the ramp then mis-tuned. Fixed (commit 1).
3. **The scores are bimodal** (a test scores ~1-5 or thousands). Frame traces show why: servoshell's
   present (`third_party/surfman`, `Surface::present`) commits the CALayer and then blocks the main
   thread until the next display-link callback. Everything after that callback (forwarding the
   display list to WebRender, frame building, GL render, egui, commit) has to happen within about
   5.5 ms, or the frame lands one refresh later:

   | commit time after the display-link callback (ms) | 0-4 | 5 | 6 | 7 | ≥ 8 |
   |---|---|---|---|---|---|
   | frames presented late (3 traces) | 0 of ~1130 | 16 of 137 | 48 of 67 | 27 of 27 | all |

   Once a test falls into 33 ms frames at low complexity, the ramp controller stops there. A second
   source of out-of-step frames, script ticking on its own timer just before the renderer's tick, is
   fixed in commit 1. The rest needs a vsync-driven refresh driver and a present that does not
   block (gap 1).
4. **The hang.** Locally, Images never started because `Image` loads of its 13 SVGs failed: Servo
   opened one connection per request (no per-host limit) and a small-backlog server refused some;
   `ImageDataStage.initialize` then rejects and the runner waits forever. On browserbench.org the
   same loads succeed; no stall was seen in 4 hosted runs of the new builds (the 2026-11-21
   baseline run failed with a WebDriver error instead). With the old 30 fps detection, tiers ran at
   double the frame budget, which is the likeliest cause of the old multi-minute Images/Suits runs,
   but this was not proven.
5. **Images is JS-bound, not canvas-bound.** 75% of the script thread was in the `ImageData.data`
   getter: `[Throws]` made it a fallible, non-movable DOM call that heap-allocates per read, and the
   pixel loop reads it per channel. Fixed (commit 7): 300 canvases 118 → 5.7 ms of JS per frame.

### Idle wakeups (per source, per-site hidden runs, wake episodes/s)
| Source | Before | After | Fix |
|---|---|---|---|
| gilrs (IOHIDManager run loop; this Mac's internal keyboard reports a GamePad usage) | ~18 per process | 0 | commit 3 |
| hidden documents re-arming the 20 ms rendering timer | 17-20 per hidden site (amazon, x, twitch, medium, imdb, weather, bbc …) | 0-4.6 | commit 2 |
| CoreAudio client IO thread held by muted `<video>` | ~100 per muted pipeline (cnn.com: 200) | 0 | commit 8 |
| stackoverflow.com `<img>` error → `src` fallback loop (when SO answers 429) | one core at 100%, package never idle | page responsive; stops once the tab is frozen | commit 6 |
| CPU-heavy timers in hidden pages | 1 s grid only | Gecko budget (≤ 10 ms/s) | commit 4 |

## Decisions (commits on `agent/gfx`)
1. `ffd6d00c454` script: run rAF at the display rate when frames draw nothing (fixed 60 Hz grid,
   only while no frame is in flight).
2. `539362575ab` script: do not re-arm the rendering timer for hidden documents.
3. `9bd004a2d7f` gamepad: start the platform gamepad service on first Gamepad API use
   (`EmbedderMsg::GamepadsRequested`, `GamepadDelegate::gamepads_requested`).
4. `a2c920eca9b` script: budget-based throttling of timers in hidden pages (Gecko port).
5. `7ea4dd64c79` script: fire load/error for images the cache already has from a task.
6. `4c5235599b5` canvas: putImageData writes pixels straight into the vello_cpu bitmap (also a
   correctness fix: it blended).
7. `131888be045` script: ImageData.data is [Constant] and infallible.
8. `acf78d8f37a` media: drop playbin's audio chain while a player is muted (non-MSE players).
Merges of `ferrate`: `fdf73cdd5e7` (timers.rs: ferrate's padding-based `speed_up` kept; the padding
includes budget delays), `e38f1649f52` and `a9c37bc3de5` (ferrate tip `c28d6a1db36`).

## Results
### Idle wakeups, 20 sites (`tabs.py --bundle --idle 120 --cpu-window 30`)
Five other agents built and benchmarked while these were taken (load 30-220). At that load
`ri_pkg_idle_wkups` reads 0.0 for every browser, so it could not be measured; the table gives
context switches (`pti_csw`, which includes involuntary switches and so grows with load) and wake
episodes from the per-thread poller over all of the browser's processes (polled at 118-244 Hz, so
busy threads and Firefox's 1000+ threads are undercounted; the counts are lower bounds, most of all
for Firefox).

| Run (load) | CPU | footprint | csw/s | wake episodes/s |
|---|---|---|---|---|
| baseline (ferrate 01:06 build), load 4→10 | 105% (stackoverflow loop) | 6378 MB | 1955 | — |
| baseline, load 3→3 | 103% (stackoverflow loop) | 7577 MB | 1323 | — |
| baseline, load 69 | 7.7% | 3063 MB | 1405 | 1023 |
| this branch `e38f1649f52`, load 105 | 9.3% | 3118 MB | 452 | 176 |
| this branch `e38f1649f52`, load 220 | 13.2% | 3214 MB | 1482 | 208 |
| this branch `a9c37bc3de5`, load 72 | 32.2% | 3174 MB | 1985 | 306 |
| Firefox 160, load 112 / 141 (pages only partly loaded: 2.1-2.4 GB) | 23% / 19% | 2105 / 2274 MB | 2003 / 2048 | ≥ 763 |
| Firefox 160, load 29 (fully loaded) | 62.5% | 6116 MB | 11033 | ≥ 2180 |

Baseline breakdown (episodes/s): Script threads 303, CoreAudio IO thread 187, tokio 158, main 77,
Constellation 50, JS helpers 44, gilrs 17. This branch: Script 117-248 (the visible tab and pages
still loading at 120 s), JS helpers 13-23, everything else < 10; no IO thread, no gilrs.
Against the one Firefox run whose pages fully loaded, Ferrate is at ~18% of its context switches
and ≤ 14% of its wake episodes; against the partly loaded runs, 22-74% of csw and ≤ 27% of
episodes. The spec's package-idle metric still needs a quiet machine (gap 8).

### Cold start and blank tab (`bench.run_once`, 10 interleaved pairs, load 66-160)
| Build | startup median (range) | blank footprint median |
|---|---|---|
| baseline | 423 ms (288-910) | 195.7 MB |
| this branch | 430 ms (321-2426) | 192.0 MB |
Unchanged within the (large) noise; nothing in this branch runs at startup except the lazy
gamepad change, which removes a thread.

### e2e
test_freeze, test_timer_alignment, test_background_video, test_media_autoplay,
test_webaudio_autoplay, test_tab_unload, test_image_discard, test_timer_budget (new),
test_image_error_loop (new), test_mse, test_youtube: all pass on the merged build. Earlier,
test_webaudio_autoplay failed once at load 40 and passed on rerun; test_background_video likewise
at load 32. test_youtube's search check needs `document.all` from ferrate (it fails on any build
without it).

### MotionMark 1.3.1 (browserbench.org, `bench/browserbench.py`, bundled, interleaved)
| Session (load before → after) | Ferrate baseline | Ferrate this branch | Firefox 160 |
|---|---|---|---|
| ADR-0012 record | 7.52 @ 30 fps, 1 of 4 runs finished | | 2719.2 @ 60 fps |
| 2026-11-21 (7-15) | did not finish (WebDriver error) | 885.5 @ 60 fps and 413.0 @ 60 fps (`ffd6d00c454`, all 8 tests finished both times) | 1473.5 @ 60 fps |
| 2026-11-23 (209 → 4) | 197.1 @ 60 fps | 6.3 @ 45 fps (load 209), 532.1 @ 90 fps (load 4-6) (`e38f1649f52`) | 873.8 @ 60 fps (load 178 → 13) |
| 2026-11-23 (16-44) | | timeout after 900 s; 39.8 @ 45 fps (`a9c37bc3de5`) | 150.2 @ 60 fps |

Per test, the 2026-11-21 pair (this branch vs Firefox): Multiply 112 vs 1337, Canvas Arcs 890 vs
1125, Leaves 274 vs 1290, Paths 16053 vs 3751, Canvas Lines 15260 vs 19019, Images 89 vs 212,
Design 208 vs 380, Suits 3053 vs 1991. On 2026-11-23 (load 4-6, after the ImageData fix): Images 386,
Suits 3816, Leaves 2149, Multiply 1059, Paths 13867, Canvas Lines 13828, Canvas Arcs 5, Design 2.

Every Ferrate run now reports a score, and most runs finish all eight tests in ~5.5 minutes, but the
score is not stable: individual tests still collapse to 1-5 (gap 1), and frame-rate detection read
45 or 90 fps in loaded runs (the detection rAF loop is driven by the renderer's 120 Hz timer
whenever frames are being produced without a vsync wait, e.g. an occluded window). One run at
load 29 hit the 900 s timeout again; its test was not captured. With five agents running, no run in
the final session was taken at load < 4 except the 532.1, so the target (≥ Firefox) is not shown
to be met; the 2026-11-21 pair puts the branch at 28-60% of Firefox.

## Tried, did not help
- Painter-side backpressure (no tick while WebRender frames are pending): redundant, see finding 1.
- Refetching an `<img>` URL whose cached load failed (as Chromium's memory cache would): it bounded
  the stackoverflow loop by network latency, but turned it into ~100 requests/s at a server already
  answering 429. Reverted; failed loads stay cached and the events are only made asynchronous.
- Timer-driven rAF ticks 16.7 ms after the last run: macOS fired them 2-9 ms late at user-initiated
  QoS (mean interval 22 ms). A fixed grid keeps the mean at 16.7 ms.

## Remaining gaps
1. **Frame pacing (MotionMark variance).** Needs a vsync refresh driver for desktop servoshell
   (CVDisplayLink → `RefreshDriver::observe_next_frame`, as `egl/app.rs` does for OHOS) and a
   non-blocking `present()` in surfman. surfman lives in the shared `third_party/surfman`, outside
   this worktree, so it was not changed. Until then one test in a run can collapse to a score of
   1-5, which dominates the geometric mean.
2. **DOM-heavy tests** (Multiply, Leaves, Design) are 2-10× behind Firefox when they do not
   collapse: style + layout + full display-list rebuild per frame, and WebRender scene building on
   the main thread after the vblank wait.
3. **stackoverflow.com** still loops while Stack Overflow rate-limits this machine (it is the page's
   own retry loop); it now yields to other tasks and stops when the hidden tab freezes (5 min).
4. Hidden script threads still wake a few times a second on some sites (x.com, twitch 4-5/s:
   network tasks, 1 s grid). A per-process shared timer for throttled timers was not built.
5. Hidden-tab muted MSE players and `volume = 0` (not muted) players still hold the audio device.
6. The 1 s throttling pad is applied before aligning to the 1 s grid, so hidden intervals tick
   every 2 s (0.5 Hz; Firefox 1 Hz). Kept: fewer wakeups, and Chrome's intensive throttling is
   slower still.
7. No per-host connection limit in the network stack (finding 4).
8. The spec idle metric (package-idle wakeups) needs load < 4; it read 0.0 for every browser in
   this round. Re-run `tabs.py` for Ferrate and Firefox on a quiet machine.
9. MotionMark frame-rate detection can read 45 or 90 fps; one loaded run timed out (900 s) in an
   unknown test. Both need a run with per-test progress logged on a quiet machine.

## Third-party code
- Ported, MPL-2.0: Gecko `dom/base/TimeoutManager.cpp` (`MinSchedulingDelay`, `UpdateBudget`,
  `BudgetThrottlingEnabled`) and `dom/base/TimeoutBudgetManager.cpp` (execution recording), with
  the default values of `dom.timeout.background_budget_regeneration_rate`,
  `dom.timeout.background_throttling_max_budget` and `dom.timeout.budget_throttling_max_delay`
  from `modules/libpref/init/StaticPrefList.yaml`. For THIRD_PARTY: "components/script/event_loop/
  timers.rs: budget throttling adapted from Mozilla Gecko dom/base/TimeoutManager.cpp and
  TimeoutBudgetManager.cpp (MPL-2.0)".
- Followed, no code copied: Gecko's `[Constant, StoreInSlot]` on `ImageData.data`, Gecko
  `GamepadManager` / Chromium `GamepadProvider` on-demand start, Chromium `SilentSinkSuspender`
  and Firefox's muted-media audio stream handling.
