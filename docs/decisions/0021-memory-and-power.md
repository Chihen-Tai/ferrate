# ADR-0021: Memory and power — where the 20-site footprint goes, video without reflow, a power benchmark

Status: accepted (2026-11-23), branch `agent/mem` (worktree `wt/mem`)

## Context
Spec targets on one machine (10-core M4, 24 GB, macOS 27.2):
1. 20 common sites idle 5 minutes: footprint ≤ 50% of Firefox.
2. YouTube 1080p for an hour plus a fixed browsing script: energy ≤ Firefox.
3. One blank tab ≤ 50% of Firefox (met before this round: ~200 MB vs 839 MB).

The latest 20-site figure was 57% (2922–3122 MB vs Firefox 5194–5440 MB) and power had never been
measured. Other agents built and benchmarked on the same machine throughout; load averages ranged
from 4 to 170, and every number below carries the load it was taken at.

## Tooling (outer repo `bench/`)
- `tabs.py --diag` now reads the raw memory reports (`navigator.servo.reportMemory()`) instead of
  scraping the about:memory page (which timed out whenever one script thread was busy), prints the
  explicit heap by component and by URL plus a thread census, and saves the raw reports as
  `<json>.memory.json`. `--env KEY=VALUE` (and `FERRATE_BUNDLE_ENV` for every bundled launch in
  `bench.py`) passes environment variables, e.g. `_RJEM_MALLOC_CONF`, through LaunchServices.
- `power.py` (new): energy of a browser's process tree without root.
  - Per process, summed over the tree (processes that start mid-run count from zero):
    `proc_pid_rusage(RUSAGE_INFO_V6)` `ri_energy_nj` (the kernel's CPU energy estimate, the same
    value as `TASK_POWER_INFO_V2.task_energy`), `ri_billed_energy` (raw), CPU time, interrupt and
    package-idle wakeups, mean footprint. `ri_user_time`/`ri_system_time` are Mach ticks on Apple
    Silicon and are converted with `mach_timebase_info`.
  - `TASK_POWER_INFO_V2` is readable through `task_name_for_pid` for same-user processes, but its
    per-task GPU time is 0 for every process on Apple Silicon, so it is not reported.
  - System-wide GPU energy from IOReport's "Energy Model" group ("GPU Energy", nJ), with a
    no-browser baseline before each run. The other Energy Model channels (CPU, VDEC, DRAM, DISP)
    read 0 without root on macOS 27, so the media engine and WindowServer compositing are not
    attributed. With other agents' browsers on screen the system GPU figure is noisy.
  - Scenarios: `youtube` (Big Buck Bunny 60 fps, quality range pinned to hd1080, looped, default
    `--duration 600`, `--duration 3600` for the spec), `browse` (N sites in one tab, each loaded
    then scrolled 300 px/s for an equal share of `--duration`), `idle`. Ferrate via its WebDriver,
    Firefox via Marionette, Chrome via a stdlib CDP client; all with autoplay allowed and a
    1600×1000 window; browsers interleaved per `--rounds`.
- The display must be on: with the display asleep CVDisplayLink stops, frames are not presented and
  WebDriver screenshots time out. Runs were wrapped in `caffeinate -d`.

## Findings: where the 20-site footprint goes
Baseline (`7ea4dd64c79`-fixed build), `tabs.py --idle 300 --diag`, budget off (true usage), load 70:
**3572 MB**. Split of the footprint:

| Part | MB | Notes |
|---|---|---|
| jemalloc mapped | 2361 | allocated 1780 + fragmentation (active − allocated) 239 + dirty (mapped − active) 342 |
| JS GC heap (used + unused + admin) | ~590 | per runtime; decommitted arenas excluded |
| JS non-heap (nursery, JIT code, wasm) | ~200–280 | e.g. Twitch's player worker ~39 MB |
| WebRender GPU textures | ~100 | render-target pool 58, atlases 36 (newly reported, commit 1) |
| rest (GStreamer GL/IOSurfaces, stacks, code, CoreText) | ~350 | not attributed |

Within the jemalloc heap the reported parts are DOM 200–300 MB, layout (box tree ~100, stylist ~30,
stacking context trees ~5), images (image cache 52 + WebRender copies 52), the HTTP memory cache
25 MB, fonts ~10 MB. The JS "malloc-heap" figure per runtime is **not** usable: an empty runtime
reports ~36.5 MB, which is data shared between runtimes counted in every one. Measured directly,
an extra event loop costs ~5 MB (10 sandboxed iframes, each its own script thread: 184–194 →
237–247 MB).

Threads: 196–223 at idle, of which 11–16 GStreamer pipelines (GstPlay, a GL context, queue and
decoder threads each), 23–24 script threads (the event-loop cap is 24 on 24 GB), 8 JS helpers,
6 tokio, 4 rayon, 4 WebRender workers. Thread stacks are not a significant cost (the style and
layout pools are already process-wide).

## Decisions (commits on `agent/mem`)
0. `8ea84edba8c` (cherry-pick of `7ea4dd64c79` from the graphics round): without it the
   stackoverflow.com image error loop pinned a script thread and the 20-site run grew to
   5.7–6.7 GB at ~98% CPU, and memory reports never completed. Since merged into `ferrate`.
1. `6fd071e1afc` paint: report all of WebRender's memory (GPU textures included) in about:memory.
2. `f964691f0d5` script: **composite new video frames without a reflow.** Every decoded frame
   dirtied the `<video>` node, so YouTube 1080p60 ran restyle, layout, a display list and a
   WebRender scene build of the whole page 60 times a second. Frames under an unchanged image key
   now only mark a pending video frame update; the next update-the-rendering reports
   `UpdatedImageData` and Paint generates a WebRender frame (the animated-image/canvas path), as
   Gecko's ImageContainer does. YouTube 1080p60, 120 s: CPU 83% → 42%, process CPU energy 30.9 →
   16.0 J; script thread 37% → 9%, main 27% → 15%, scene builder 6% → 0.
3. `4d1bf9db358` script: release the decoders of silent video suspended in a hidden tab (MSE
   players, reusing ADR-0011's release/rebuild). Pipelines alive at 5 min idle 11–16 → 7.
4. `dec5b7b3e99` script: shrinking GC for dedicated workers of hidden documents (and on memory
   pressure). Worker GC + non-heap 101–126 → 49–73 MB; reCAPTCHA workers 31–54 → 3–6 MB.
5. `c05b6924c8d` paint: forward memory pressure to WebRender (resource cache, picture tiles,
   render-target and upload pools). `test_shrink_gc` memory-pressure case 178–179 → 151–154 MB.
6. `c87fcebeaf9` servoshell: purge the allocator's dirty pages every 60 s. jemalloc has no
   background purge thread on macOS, so idle arenas kept freed pages. Dirty 117–342 → 33–38 MB.
7. `dcd24cb13f0` allocator: `narenas:4` (was 4 per CPU = 40). Fragmentation (active − allocated)
   233–305 → 105–152 MB. Speedometer 3.1, same binary, 4 vs 40 arenas: medians 21.4 vs 18.9 (noise).
8. `84476c559a4` servoshell: default tab memory budget 1/10 of RAM (was 1/8). With the reductions
   above the 20 sites still need ~3.2 GB with nothing unloaded, 56% of Firefox; under a 1/8 budget
   (3 GiB here) Ferrate sat at the budget (53–55%). Perf-Tradeoff: more background tabs reload when
   shown in heavy sessions.
Branch merged with `ferrate` (`65ef0671229`) before the final comparison.

## Result
20 sites, 300 s idle (`tabs.py --idle 300 --diag`, bundled launch, interleaved). The final round
(merged builds, display on, load 1.5–6) is the reference; earlier rounds are listed for the spread.

| Round | Build | Budget | Footprint after load | **After 5 min idle** | ÷ Firefox (same round) |
|---|---|---|---|---|---|
| final | Firefox 160 | — | 5512 | **5697** | — |
| final | Chrome 157 | — | 3612 | **3415** | 60% |
| final | Ferrate baseline (`ferrate` 74ed3c0) | 1/8 (old default) | 3468 | **3142** | 55% |
| final | Ferrate baseline | off | 4053 | **3473** | 61% |
| final | Ferrate this branch | 1/10 (new default) | 2879 | **2488** | **44%** |
| final | Ferrate this branch | off | 4095 | **3174** | 56% |
| pre-merge | baseline / this branch | 1/8 | 3111 / 2925 | 2995 / 2957 | 54% / 53% (Firefox 5557) |
| pre-merge | baseline / this branch | off | 3993 / 3857 | 3572 / 3188 | 64% / 57% |
| first | baseline / Firefox | 1/8 | 3035 / 2417 | 3129 / 5408 | 58% |

Firefox measured 5408, 5557 and 5697 MB in three rounds of this session (5194–6357 in earlier
sessions); the new default stays under 50% against all of them (2488 ÷ 5194 = 48%).

Breakdown, final round, budget off (MB), baseline → this branch:

| Part | Baseline | This branch |
|---|---|---|
| jemalloc allocated | 1657 | 1734 |
| jemalloc fragmentation (active − allocated) | 233 | 152 |
| jemalloc dirty (mapped − active) | 495 | 43 |
| JS GC heap | 488 | 502 |
| JS non-heap | 277 | 284 |
| WebRender GPU textures | (not reported) | 104 |
| DOM (reported) | 160 | 235 |
| layout (box/fragment/stacking trees, stylist, fonts) | 141 | 147 |
| image cache + WebRender image copies | 61 + 58 | 66 + 64 |
| HTTP memory cache | 38 | 29 |
| GStreamer pipelines alive (GstPlay threads) | 12 | 7 |
| threads | 203 | 180 |

The saving is mostly allocator overhead (dirty pages and fragmentation, ~530 MB in this pair);
the content itself (DOM, JS, layout) is the same within run-to-run variation of the sites.

Blank tab and cold start (`bench.py ferrate -n 5`, two interleaved rounds, load 5–10): cold
start 317 / 220 ms → 297 / 218 ms; footprint 200.7 / 191.3 → 185.3 / 187.3 MB.

e2e (final binary, `FERRATE_PORT_OFFSET=1600`): `test_tab_unload`, `test_image_discard`,
`test_shrink_gc`, `test_background_video`, `test_event_loop_sharing`, `test_youtube` pass.
`test_freeze` is flaky in the same way on the baseline: run alone twice each, baseline 5/5 then
4/5 checks, this branch 5/5 then 4/5; the failing check is "frozen tab can be unloaded", which also
failed twice when the test ran next to a 20-site measurement.

## Power
`power.py`, display on (`caffeinate -d`), **screen locked** for the whole session.

YouTube 1080p60 AV1, 600 s (merged builds, load 3.6–6.9):

| Browser | CPU energy (J) | Avg CPU power (W) | CPU % of one core | System GPU energy (J) | Interrupt wakeups/s | Frames (dropped) |
|---|---|---|---|---|---|---|
| Ferrate baseline | 91.2 | 0.152 | 63.6 | 318 | 213 | 36305 (0) |
| Ferrate this branch | **67.4** | **0.112** | **52.4** | **263** | 218 | 36311 (0) |
| Firefox 160 | invalid | | | | | video never played: 0 frames |
| Chrome 157 | invalid | | | | | video never played: 0 frames |

Scaled to the spec's hour: 404 J (baseline 547 J) of CPU energy. The 120 s runs before the merge
(load 8.5 / 22) showed a larger cut, 30.9 → 16.0 J (83% → 42% CPU), because the pre-merge
baseline still had the graphics round's rAF and timer costs.

Browsing script, 10 sites × 30 s each (load and scroll), 300 s:

| Browser | CPU energy (J) | CPU % | System GPU (J) | Mean footprint (MB) |
|---|---|---|---|---|
| Ferrate baseline (3 runs) | 134.5 / 124.6 / 127.4 | 27.2 / 24.9 / 25.2 | 84 / 114 / 102 | 1348 / 1321 / 1318 |
| Ferrate this branch (3 runs) | 224.9 / 134.7 / 135.3 | 38.2 / 26.2 / 25.8 | 90 / 71 / 159 | 1235 / 1122 / 1120 |
| Firefox 160 | 139.7 | 26.6 | 4 | 1500 |
| Chrome 157 | 103.1 | 18.3 | 4 | 1224 |

- **Firefox and Chrome could not be compared fairly in this session.** The screen was locked, so
  macOS reported their windows occluded: both stopped presenting (system GPU ~4 J vs ~100 J for
  Ferrate) and, for YouTube, never started playback even with `MOZ_WINDOW_OCCLUSION=0`,
  `media.suspend-background-video.enabled=false` and Chrome's
  `--disable-backgrounding-occluded-windows --disable-renderer-backgrounding
  --disable-background-media-suspend` (added to `power.py`). The spec comparison needs an unlocked
  session; `power.py youtube --browser ferrate firefox chrome --duration 3600` is ready for it.
- Ferrate keeps rendering while occluded; that is a real power gap (see Gaps).
- The browsing script is noisy: the same binary measured 125–225 J over the session as the news
  sites changed. In back-to-back pairs this branch read 134.7 / 135.3 J against the baseline's
  124.6 / 127.4 J (+7%). To check whether `narenas:4` costs CPU, this branch was run with 40 arenas
  (`FERRATE_BUNDLE_ENV=_RJEM_MALLOC_CONF=narenas:40`) against its default 4, interleaved an hour
  later: 211.3 / 212.1 J (40) vs 189.9 / 227.4 J (4), so no arena effect is visible above the noise.
  The browsing difference is not resolved; more rounds in a quiet, unlocked session are needed.

## Tried, did not help
- **Lazy parsing of external scripts** (`js_parse_external_scripts_eagerly=false`, ADR-0016's
  trade-off): jemalloc allocated 1609 → 1620 MB, footprint within run-to-run noise. Hidden tabs
  get a shrinking GC, which relazifies, so eager parsing costs little at idle. Left on.
- **MSE off** (`dom_media_source_enabled=false`): allocated 1609 → 1548 MB; media buffers are not
  a large part of the idle footprint.
- **Compacting GC**: not tried; Servo's reflectors have no `objectMoved` hook (ADR-0012).
- **A shared parent runtime for script threads** (to share self-hosted code): the per-event-loop
  cost measured ~5 MB, so at most ~120 MB for 24 event loops; not worth the lifetime constraints.

## Gaps
- **Power vs Firefox is unmeasured** (locked screen, above). On the Ferrate side the YouTube cost
  that remains is the main thread (12–15%: WebRender render + present at 60 Hz) and decode/IOSurface
  handling; Firefox's measured 28% CPU in an earlier unlocked smoke test (load 140) suggests
  Ferrate's 52% is still above it.
- **No occlusion handling.** An occluded or minimized Ferrate window keeps rendering and running
  timers at full rate. winit reports `WindowEvent::Occluded`; treating it like a hidden tab
  (with an opt-out for benchmarks, as Firefox's `MOZ_WINDOW_OCCLUSION`) is the next power fix.
- The 1/10 budget meets the memory target by unloading earlier; with nothing unloaded Ferrate is
  at 56% of Firefox. The remaining footprint is page content: JS heaps (~800 MB GC + non-heap),
  DOM and layout (~400 MB), ~24 event loops (≈5 MB each), and ~350 MB not attributed (GStreamer
  GL surfaces, CoreText, stacks).
- Plain `<video src>` players in hidden tabs still keep their pipelines (7 at idle in the 20 sites).
- Twitch's player worker keeps ~39 MB of non-GC memory (wasm) while hidden; workers are not frozen.
- The JS memory reporter counts shared runtime data in every runtime (~36 MB each), so per-URL
  "js/malloc-heap" figures in about:memory overstate real usage.
