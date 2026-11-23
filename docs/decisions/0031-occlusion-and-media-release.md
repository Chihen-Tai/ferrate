# ADR-0031: Occluded windows behave like hidden tabs; plain `<video src>` releases its decoders

Status: accepted (2026-11-24). Merged into `ferrate` (`c5712394ef9`). Known flake: right after a fresh build, the first two launches do not go hidden on Minimize Window (seen by the agent and again by the lead; passes on later runs).

## Context
ADR-0021 left two power/resource gaps:
- An occluded, minimized, other-Space or lock-screened Ferrate window kept rendering and running
  timers at full rate. Firefox and Chrome treat such a window's visible tab as hidden.
- Plain (non-MSE) media players kept their GStreamer pipeline and CoreAudio device when paused or
  in hidden tabs (7 pipelines alive after 5 min idle in the 20-site set). MSE players already
  released theirs (`media_decoder_release_timeout_ms`, ADR-0021 decision 3).
Machine: 10-core Apple Silicon, 24 GB, macOS 27; shared with other agents' builds and benchmark
windows (load 10–58 during these measurements). `ri_pkg_idle_wkups` read 0 at that load, so
wakeups are given as interrupt wakeups (`ri_interrupt_wkups`) and context switches.

## Decisions (commits on `agent/occl`)
1. `14e34feee34` servoshell: occlusion.
   - winit 0.30.13 maps `windowDidChangeOcclusionState:` to `WindowEvent::Occluded(!visible)`
     (`NSWindowOcclusionStateVisible`), the same signal Firefox and Chrome use. Minimize and
     restore reported it in every run but one (about 20 launches and cycles; hidden 0.53–0.75 s
     after the minimize call, i.e. after the Dock animation; visible again 0.63–0.72 s after
     restore). In the one exception, the first two launches after a fresh build, the page stayed
     visible and kept rendering after Minimize Window; whether the window was minimized at all
     was not captured, and it did not recur. The event also fired when another application's
     window covered the test window, which is correct.
     Lock screen and other Spaces use the same notification (ADR-0021 saw Firefox and Chrome
     react to a locked screen) but were not exercised: the machine was shared.
   - `WebViewCollection::set_occluded` hides the window's active WebView (`WebView::hide`), the
     path tab switching uses. That stops script's rendering and rAF, throttles timers (aligned
     1 s grid, budget), sets `visibilityState = "hidden"` with `visibilitychange`, suspends
     silent video, keeps audible media playing, and paint stops requesting animation frames,
     so the CVDisplayLink stops after one idle vblank. Showing restores all of it.
   - While occluded, servoshell neither paints nor requests repaints: the window keeps its last
     frame (what the Dock thumbnail and the restore animation show), and the page's next frame
     after showing replaces it. The first version only skipped `RedrawRequested`; pending
     repaint requests then re-queued a redraw every run-loop turn and the main thread spun at
     100% CPU while minimized. Requests now wait for the window to be visible.
   - The occluded tab is not added to `hidden_since`, so it is never unloaded for being occluded;
     it does follow the hidden-tab policies inside script (shrinking GC after 30 s, image discard
     after 60 s, freeze after 5 min unless playing media), as in a background tab.
   - Opt-out `FERRATE_WINDOW_OCCLUSION=0` (Firefox: `MOZ_WINDOW_OCCLUSION=0`). Under WebDriver
     it is off unless the variable is set: benchmarks run behind other windows and on locked
     screens (ADR-0021 power runs), and a covered test window would otherwise stop rendering.
   - WebDriver Minimize Window is implemented (`WebDriverCommandMsg::MinimizeWebView`), and Set
     Window Rect / Maximize Window restore a minimized window (spec step "restore the window"),
     so tests occlude only their own window.
2. `3dced991f82` media: plain-media decoder release.
   - `GStreamerPlayer::release_decoders` now also releases `Seekable` (fetched) players and
     returns whether it did. `setup()` refuses to rebuild a released pipeline implicitly:
     before, any proxied call (a `buffered`/`seekable` getter, a chunk of an aborted fetch)
     would have silently rebuilt it without data. The setup-ready `Once` is per pipeline (it
     was per player, so a rebuilt `Seekable` pipeline would have waited forever in `setup()`).
   - `HTMLMediaElement`: plain players are released under the same rules as MSE ones (paused for
     `media_decoder_release_timeout_ms`, or immediately when paused or silently suspended in a
     hidden document), but only when the resource came through a fetch whose server answered
     the range request with 206 (not `srcObject`, not servers without ranges). On release the
     current fetch is aborted (also replacing a `Backoff`, so a later need-data cannot restart
     it). `play()`/`seek()` rebuild the pipeline at the saved position, mute and volume; script
     then fetches the resource again from byte 0 (the demuxer needs the header) and unlocks the
     data source; the rebuilt pipeline's seek to the position becomes a seek-data range request,
     exactly like a user seek. While released, `seekable` reports `[0, duration]` (the
     pipeline is gone; without it a seek while released was dropped). The playback rate is
     set after `play()` so a rebuilt pipeline keeps it (this also fixes MSE rebuilds).
   - A refetch of the same resource keeps the previous origin-clean state until its own
     response arrives (before, every seek briefly reported a cross-origin video as clean).

## Results

### Occlusion (`bench-new/test_occlusion.py`, animated page: rAF moving a box + 100 ms interval)
Same binary, `FERRATE_WINDOW_OCCLUSION=0` (before, = old behavior) vs on (after), 10 s windows:

| | rAF/s | timer ticks/s | CPU % | interrupt wakeups/s | context switches/s |
|---|---|---|---|---|---|
| visible (all runs) | 54–61 | 9.8–10 | 9.8–22 | 93–201 | 1700–2340 |
| minimized, before (2 runs) | 58.0 / 62.1 | 10.0 / 16.5 | 12.6 / 11.5 | 158 / 171 | 1768 / 2044 |
| minimized, after (3 runs) | 0 | 0.5 | 0.0–0.1 | 1.0–1.1 | 14–24 |

Restore: `visibilityState` visible 0.65–0.71 s after the restore call (the Dock animation),
rAF running 0.11–0.18 s after that. Audible `<video src>` while minimized: currentTime +4.0 s in
4 s, not paused, CoreAudio IO thread present. YouTube (AV1 1080p60 + Opus,
`bench-new/test_occlusion_youtube.py`): +9.6–10.2 s in 10 s minimized, not paused or muted,
audio thread present; after restore +4.0 s and 240 frames in 4 s.

### Plain media (`bench-new/test_media_release.py`, 60 s H.264/AAC MP4, range-capable server)
One page, two players, release timeout 3 s (baseline = copy of `servo/target/release/servoshell`
at the same ferrate commit `b483f82b9c7`):

| state | build | threads | GStreamer threads | CoreAudio IO thread | interrupt wakeups/s |
|---|---|---|---|---|---|
| paused 1 s | baseline | 86 | 18 | yes | 82–120 |
| paused 4.5 s | baseline | 85–86 | 18 | yes | 75–94 |
| paused 1 s | this branch | 84–85 | 17 | yes | 64–83 |
| paused 4.5 s | this branch | 65–66 | 3 | no | 66–76 |

(The remaining ~10–15% main-thread CPU and ~70 interrupt wakeups/s in this visible-window test
were present on both builds and are not from media; see gaps.)

Four tabs each with an audible (paused after 3 s) and a muted playing plain video, all hidden
for 20 s (`--measure 4`), two interleaved rounds:

| build | threads | GStreamer threads | CoreAudio IO | footprint MB | CPU % | interrupt wakeups/s | csw/s |
|---|---|---|---|---|---|---|---|
| baseline | 143 / 147 | 69 / 69 | yes / yes | 274 / 395 | 0.41 / 13.1 | 0.6 / 67.8 | 105 / 1623 |
| this branch | 75 / 73 | 9 / 9 | no / no | 236 / 233 | 0.06 / 0.02 | 0.9 / 0.5 | 4.7 / 5.7 |

The baseline's second round used 13% CPU and 1623 csw/s while hidden (first round 0.4%, 105);
the cause was not identified. (The 9 remaining GStreamer threads are the shared GL context and display threads plus idle
GLib pool threads.) Resume after release: from 6.50 s → 7.46 s after 0.6 s; a seek to 40 s
while released lands at 40 and plays; a silent video suspended in a hidden tab resumes where it
was. Resume latency under load 30–58: playback moves 0.5–1 s after `play()`; once, a muted
video's first `play()` after a long release had not started 3 s later (it played after the next
show). Cost of a resume: the header is fetched again from byte 0 (until the appsrc queue is full)
and then a range from the position; the old fetch is not reused.

### Tests (final binary `3dced991f82`, `FERRATE_PORT_OFFSET=520`)
- `./mach test-unit --release -p servoshell`: 47 passed.
- test_youtube, test_freeze (5/5), test_find, test_click_after_load, test_m4_content: pass.
- New: test_media_release (7/7, three more runs pass), test_occlusion (8/8),
  test_occlusion_youtube (4/4). Both occlusion tests exit 2 (inconclusive) when another
  application's window covers the test window at the start; that happened twice in this session
  and showed up as failures before the check was added.
- Also run: test_mse, test_media_autoplay pass; test_background_video fails on the baseline
  binary too (hidden CPU 13.7% vs visible 20–25%: the idle main-thread cost below).

## Gaps
- Lock screen and other Spaces were not exercised (shared machine); they rely on the same
  NSWindow notification as minimize. A window covered by another app was seen to go hidden.
- The unexplained minimize run above (no hidden state after Minimize Window, twice, right after a
  build) needs a repro with `isMiniaturized` logged.
- On restore, if a repaint is requested before the shown page's frame is built, one frame of the
  window background can be presented (paint renders the frame in which the webview was
  removed). Not observed (no screen capture permission); a "wait for the first frame after
  show" gate would close it.
- A tab hidden by occlusion follows background-tab policies (image discard at 60 s, freeze at
  5 min), so restoring a window after minutes may redecode images, as a tab switch does.
- `buffered` of a released plain player is empty until it plays again.
- Plain players whose server ignores range requests (200) keep their pipelines.
- The rebuilt pipeline refetches the header and the range at the position from the network
  (whether the HTTP cache can serve these range requests was not checked).
- In the media test pages (visible window, WebDriver, paused or no media), the main thread used
  9–16% CPU on both builds; a `data:` page with or without WebDriver used 0%. Not investigated;
  it is why the per-page wakeup figures above barely move while the hidden-tab ones do.
- Linux/Windows: winit reports `Occluded` on some platforms (Wayland, Windows partially); the code
  path is the same but untested.
