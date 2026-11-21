# ADR-0012: Performance round — browser benchmarks, idle wakeups, allocator

Status: accepted (2026-11-21)

## Context
The project spec asks Ferrate to beat Firefox on the same machine. Before this round, Speedometer 3,
JetStream 2 and MotionMark had never been run, and idle wakeups with the 20-site set were 550/s
against Firefox's 68/s, the one memory/CPU metric that failed. The spec also asks for an allocator
comparison (system malloc, jemalloc, mimalloc).

Machine: 10-core Apple Silicon Mac, 24 GB, macOS 27, shared with other agents' builds (load noted
with every number). Firefox 160.0.1, Chrome 157.0.8103.79.

## Measurement fixes found on the way
These change how every earlier and later number should be read.
- **App Nap.** A bare `target/release/servoshell` started by a background process (every bench
  script) is put in App Nap about 30 s after start: timers get up to 100 ms of slack, so a visible
  page runs ~10 `setTimeout` callbacks and ~7 frames a second (`setTimeout(0)` chain: 5 ms → 102-126
  ms; rAF: 34 → 118-153 ms). Speedometer iterations went from ~100 to ~500 after iteration 4; this
  is why full 10-iteration runs scored 8.7-9.9 while 1-iteration runs scored 13-15. Firefox is not
  affected: it registers `NSAppSleepDisabled`. Ferrate now does the same (commit below), but the
  default is read from the bundle's defaults domain, so it only takes effect when Ferrate is
  launched as an app. `bench.launch_bundle()` wraps the binary in a throwaway `.app` and starts it
  through LaunchServices (`open -n -a`); `browserbench.py` always does this and `tabs.py` has
  `--bundle`. Earlier `tabs.py` idle numbers for Ferrate were taken in App Nap.
- **Package-idle wakeups need an idle machine.** `ri_pkg_idle_wkups` only counts wakeups that bring
  the CPU package out of idle. At load 20-35 (other agents' builds, Spotlight indexing a cloned
  `target/`) every Ferrate run read 0.0/s. Wakeup numbers below were taken at load < 4 and are
  paired with context switches per second (`proc_taskinfo.pti_csw`), which do not depend on load.
- **Chrome stops rAF in an occluded window** (Speedometer sat at `#running` with 0% CPU).
  `browserbench.py` passes `--disable-backgrounding-occluded-windows --disable-renderer-backgrounding
  --disable-background-timer-throttling`, which only change background behaviour.
- `sample` works again when run under `timeout`; two runs hung the sampled Ferrate right after the
  sample (a style thread stuck at one PC in a `ShapedTextSlice` drop). Not reproduced without
  `sample`; treat profiles taken mid-benchmark with care.

## Decisions (commits on `agent/perf`)
1. **`focus()` on the element that already has focus does nothing** (`81ff0b06f58`). Checking
   focusability forces a style query, which in Servo is restyle + box tree + fragment layout.
   Frameworks re-focus their input after every render. Gecko returns early
   (`nsFocusManager::CanSkipFocus`). 100-item list, innerHTML + focus: 4.72 → 2.02 ms;
   Speedometer TodoMVC-jQuery (3 iterations): 1211/1270 → 525/524 ms.
2. **GamepadThread no longer polls without a gamepad** (`f3e5c13d47f`). gilrs was asked for events
   with a 100 ms timeout forever (10 wakes/s). It now blocks until a gamepad connects and only
   polls (for haptics) while one is connected. Blank-window package-idle wakeups 3.0/3.3 → 2.1/2.9
   (load 3.5; the OS already coalesced most of these timer fires).
3. **SVGTransform, SVGTransformList, SVGAnimatedTransformList, `createSVGTransform()`,
   `gradientTransform`** (`4699f632ac5`). MotionMark's Suits test threw on every particle and the
   benchmark never finished. The list is write-through into the attribute (what Servo's resvg
   rendering reads); limits are marked `ponytail:` in the code. MotionMark now completes.
4. **App Nap opt-out** (`35533407e7c`), see above. Perf-Tradeoff: with every window hidden the
   visible tabs are no longer OS-throttled; Firefox behaves the same.
5. **Script threads whose documents are all hidden run at utility QoS** (`e1f2b7cd5e0`). macOS
   gives utility threads up to 75 ms of timer slack instead of 1-5 ms, so the ~20 per-site script
   threads coalesce their aligned 1 s ticks and the work they trigger. The original QoS is
   restored when any document becomes visible (or inactive documents are removed). Visible-tab
   JS speed unchanged (3e8-iteration loop 243-276 vs 250-255 ms). Perf-Tradeoff: hidden-tab work
   finishes later under contention.
6. **WPT expectations** (`fd493b8fabd`): 111 SVG idlharness subtests now pass.

Tooling (outer repo, uncommitted for the lead): `bench/browserbench.py` (new), `bench.launch_bundle()`
and `tabs.py --bundle`.

## Benchmarks
`bench/browserbench.py` drives the hosted browserbench.org suites in a 1400×860 window (so every
browser gets MotionMark's "medium" stage on this 1440×932 pt screen): Ferrate over WebDriver
(bundled launch), Firefox over Marionette, Chrome over a stdlib CDP client. Results are appended to
`bench/results/browserbench-<date>.json`. One run per cell, load 1.9-6.0.

| Benchmark | Ferrate (`e1f2b7cd5e0`) | Firefox 160 | Chrome 157 | Ferrate ÷ Firefox | Target |
|---|---|---|---|---|---|
| Speedometer 3.1 | 21.2 | 49.7 (47.8 earlier) | 56.5 | 43% | ≥ 100%, **no** |
| JetStream 2.2 | 307.8 | 387.9 (384.2 earlier) | 589.2 | 79% | ≥ 100%, **no** |
| MotionMark 1.3.1 | 7.52 @ 30 fps (`4699f632ac5`; 1 of 4 runs finished, see gaps) | 2719.2 @ 60 fps | 10286.7 @ 60 fps | — | ≥ 100%, **no** |

Before this round none of the three could be run: MotionMark never finished (Suits threw), and
Speedometer/JetStream numbers taken with the bare binary were App Nap artefacts (8.7 and 96 for runs
of the same code as above).

Speedometer per suite, Ferrate ÷ Firefox time: jQuery 6.6×, ES6-Webpack 4.9×, ES5 4.4×,
Perf-Dashboard 3.3×, TipTap 2.8×, Svelte/Preact/WebComponents 2.6×, geomean 2.2×, best
CodeMirror 0.9×.

## Idle wakeups
Measured with a diagnostic variant of `tabs.py` (same 20 sites, bundled launch, 120 s idle, 30 s
window, then all tabs hidden behind a blank tab for another 30 s), load 1.1-3.7, two runs per build
in opposite order:

| Build | last tab visible: pkg-idle wakeups/s | context switches/s | all hidden: wakeups/s | context switches/s |
|---|---|---|---|---|
| `agent/perf` without the QoS commit | 298, 396 | 1689, 1649 | 416, 369 | 1572, 1457 |
| with utility QoS for hidden script threads | 86, 73 | 907, 900 | 67, 60 | 823, 791 |

Spec method, `tabs.py --idle 300 --cpu-window 60` (Ferrate with `--bundle`), Ferrate and Firefox
alternating; `tabs.py` now also records context switches and the load average:

| Run | Ferrate wakeups/s | Ferrate csw/s | Ferrate CPU | Ferrate footprint | Firefox wakeups/s | Firefox csw/s | Firefox CPU | Firefox footprint |
|---|---|---|---|---|---|---|---|---|
| 1 | 0.0 (load 10, invalid) | 865 | 2.0% | 2922 MB | 38.0 (load 3.0) | 753 | 10.8% | 5194 MB |
| 2 | **61.9** (load 1.6) | 846 | 4.1% | 3122 MB | 75.1 (load 2.8) | 1023 | 16.7% | 5440 MB |
| earlier (PROGRESS, bare binary) | 550 | — | 4.9% | 2960 MB | 68 | — | 20.8% | 6357 MB |

Ferrate ÷ Firefox: idle wakeups 62 vs 38-75 (mean 57) ≈ **110%** (target ≤ 50%: still not met, down
from 809%); context switches ≈ 96%; idle CPU 2.0-4.1% vs 10.8-16.7% ≈ 22%; footprint ≈ 57%
(5194-5440 MB is lower than the earlier 6357 MB Firefox figure, so the ratio moved from 47% to 57%
without Ferrate getting bigger).

What is left in the idle profile (`sample`, all tabs hidden): the CoreAudio client IO thread
(`com.apple.audio.IOThread.client`, 0.3-0.8% CPU, a media pipeline holding the output device open),
and the script threads (~20, one aligned tick per second each). Nothing else showed CPU: the
background hang monitor is off by default, the paint refresh driver and caret timer are lazy, and
servoshell's own `WaitUntil` deadlines fire every 15 s at most.

## Cold start and blank tab (`bench.run_once`, interleaved, load 2.0-4.9)
| Build | n | Cold start median (range) | Blank footprint median |
|---|---|---|---|
| base branch before this round (`5def87e846f`) | 10 | 184 ms (168-492) | 208.6 MB |
| `agent/perf` HEAD | 10 | 196 ms (181-340) | 205.6 MB |
| same pair again | 8 | 180 vs 198 ms | 215.1 vs 212.4 MB |
| HEAD without / with the App Nap commit | 16 | 179 vs 192 ms | 213.7 vs 213.9 MB |

Footprint is unchanged. Cold start reads 10-13 ms (6%) slower at HEAD, but the same 10 ms appears
between two binaries whose only difference cannot run at startup (`5def87e846f` vs the focus/gamepad
build: 180 vs 190 ms), and the App Nap call itself takes 0.12 ms when timed in-process (5 runs,
117-253 µs). I read this as binary-to-binary variance, not a regression, but it was not settled
within this round. HEAD also contains the MSE, menubar and shortcut merges from the base branch (then `ferrule`, now `ferrate`).

Per-feature costs:
- focus skip: none.
- GamepadThread: none (one fewer periodic timer).
- SVG transforms: three small DOM classes, nothing until a page calls them.
- App Nap opt-out: 0.12 ms at startup.
- Utility QoS: one `pthread_set_qos_class_self_np` per hide/show of the last visible document of a
  thread; no memory.

## Allocator
System malloc, jemalloc (`retain:false`) and mimalloc (registered as the default zone) were built and
compared; details are in the amendment to ADR-0004. Memory release: jemalloc 512 → 179 MB, mimalloc
515 → 183 MB, system 405 → 397 MB (fails). Blank footprint 199/203/201 MB, cold start and the JS
benchmarks equal within noise. **jemalloc stays.**

## Tried, did not help
- **Cached `TypeId` table for `type_id()`** (codegen `TOP_TYPE_IDS[proto_id]` instead of reading
  the JS object's class). `get_dom_class` was 8% self time in the TodoMVC-jQuery profile, but the
  JS object is already in cache whenever a DOM method runs, so the table bought nothing: 200k
  `nodeType` reads 58-66 ns/node before, 67-78 after. Reverted.
- **`js_mem_gc_hidden_shrink_delay_ms=0`** to explain the Speedometer slowdown over iterations: no
  change (the cause was App Nap).
- **SpiderMonkey nursery size**: SpiderMonkey's default maximum is already 64 MB, the same as
  Firefox's `javascript.options.mem.nursery.max_kb`; nothing to tune.
- **Compacting GC** (`js_mem_gc_compacting_enabled`, off upstream; Firefox has it on). Not changed:
  Servo's reflectors have no `objectMoved` hook in the bindings, and the shrinking-GC test already
  returns 512 → 179 MB without compaction. ADR-0005's "compacts" is therefore inaccurate: with
  compacting disabled a Shrink GC does not relocate cells; it frees empty arenas and chunks and
  discards JIT code.

## Remaining gaps
- **Speedometer** is ~43% of Firefox. After the focus fix the largest per-suite gaps are
  TodoMVC-jQuery 6.6×, ES6-Webpack 4.9×, ES5 4.4×, Perf-Dashboard 3.3×. Profiles point at
  structural costs, not single bugs:
  - `innerHTML` is ~8× Gecko's (1.5 vs 0.2 ms for 100 list items): every `<input>` builds its UA
    shadow tree (text widget, validity state) eagerly on insertion, and every new node gets a
    tenured JS reflector.
  - Any style query (`getComputedStyle`, focusability) runs restyle + box tree + fragment layout;
    Gecko flushes style only. Splitting `QueryMsg::StyleQuery` into a style-only reflow needs the
    box-tree damage to survive until the next layout.
  - Layout of a 100-item list is ~2.6× Gecko's, and small reflows pay a rayon `install` round trip
    to the style pool.
- **JetStream 2.2** is ~79% of Firefox with the same SpiderMonkey. The biggest losses are
  code-load tests (octane-code-load 0.48, inspector code-load 0.50-0.58), json-stringify-inspector
  0.48, HashSet-wasm 0.40, regexp 0.58 and splay 0.62. Candidates: mozjs is built without PGO/LTO
  (Firefox ships both), no off-thread delazification/stencil cache, and incremental GC is off.
- **MotionMark** completes but its score is not meaningful yet: canvas drawing is asynchronous and
  `requestAnimationFrame` keeps a steady 60 Hz however far the canvas thread falls behind (2000
  arcs per frame still showed 16.7 ms rAF intervals), so the ramp controller never sees frames drop
  and its regression fails (Canvas tests score 1-5; the same test scored 14636 in an isolated run).
  Needs frame backpressure: rAF should wait for the previous frame to be presented. Frame-rate
  detection also lands on 30 or 45 fps under load. Three of four full runs stalled for 5+ minutes
  inside the Image Data or Suits test with no top-level script error; not diagnosed (errors inside
  the test iframe were not captured).
- **Idle wakeups** are 62/s (300 s method) against Firefox's 38-75/s; the target is ≤ 50% of
  Firefox (~28/s). What is left:
  - `com.apple.audio.IOThread.client` stays busy in the 20-tab idle state (0.3-0.8% CPU): a media
    pipeline keeps the CoreAudio output open (media workstream; not touched here).
  - ~20 script threads still wake once a second each for their aligned timers. A shared timer
    thread that wakes them in one batch, Chromium's intensive throttling (1/min for chained timers
    after 5 min, which our freeze already covers), or a longer alignment step for tabs hidden over
    a minute are the next steps. Firefox's budget throttling (`TimeoutBudgetManager`: 10 ms of
    timer CPU per second for background windows) caps CPU, not wakeups, so it was not ported yet.
- **`sample`-induced hang**: two profiling runs left a style worker stuck in a `ShapedTextSlice`
  drop and the script thread waiting on the rayon pool. Unclear whether `sample` only exposes a
  real race; worth a `--layout-threads=1` repro.
- **Process model**: still single-process; hidden-tab QoS is per script thread, so a hidden tab
  sharing an event loop with a visible same-site tab is not lowered.

## Third-party code
No code was copied. Algorithms followed, both MPL-2.0 Gecko:
- `nsFocusManager::CanSkipFocus` / `Element::Focus` (skip re-focusing the focused element).
- `RegisterEarlyUserDefaults` in `toolkit/xre/MacApplicationDelegate.mm` (`NSAppSleepDisabled`).
The utility-QoS idea follows Chromium's background renderer priority (BSD-3-Clause), no code.
