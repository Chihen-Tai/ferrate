# ADR-0017: DOM, style and layout performance (Speedometer 3), and the late timers of unfrozen tabs

Status: accepted (2026-11-21)

## Context
Speedometer 3.1 was the worst of the three browser benchmarks (ADR-0012: Ferrate 21.2, Firefox 49.7).
This round profiled the worst suites against Firefox and removed the structural costs on the DOM,
style and layout side. JS engine and graphics work ran in parallel in other worktrees (`wt/js`,
`wt/gfx`), so the machine was shared all the time: load 4-25 during measurements, up to 85 while
another agent compiled mozjs. Every comparison below is interleaved, with the load noted.

Tools (scratchpad, not committed): a Speedometer subset runner (`?suites=…&iterationCount=…`
through `browserbench.run`, bundled launch), a page of DOM microbenchmarks timed in-page (each
number is the median of 9 samples of 10 repetitions), and `sample` profiles of the script thread
while one suite loops.

## What the profiles showed
Script-thread samples, baseline binary (`3713a2abc1b`):
- **TodoMVC-jQuery** (7.9× Firefox): 74% in `innerHTML` (the app re-renders the whole list on every
  action). Inside: building `<input>` UA shadow trees 8.5%, validity bookkeeping (a `ValidityState`
  DOM object per input) 5.5%, reflector creation 11%, node removal 11%, GC 8%. Reflow only 9%.
- **TodoMVC-ES6-Webpack, Preact, Perf-Dashboard** (5-6× Firefox): 40-60% of the script thread blocked
  in `rayon_core::LockLatch::wait_and_reset`. The script thread is not a member of the style thread
  pool, so every restyle moved the whole Stylo traversal to a pool thread and back, and box tree and
  fragment layout did the same (`pool.install`), even for a one-element change. Gecko's main thread
  is thread 0 of its Stylo pool and only hands work out once there is enough of it.
- `focus()` on an element that is not focused yet ran a full style query (22% in ES6 and Preact);
  `offsetWidth` rebuilt the whole stacking context tree after every relayout (45% of a loop of
  offsetWidth reads); Perf-Dashboard waited 8-10% of its time for `screenX` (a synchronous round
  trip to the embedder's main thread).
- Servo lays out the **whole fragment tree** on every relayout. On a 700-element TodoMVC list that is
  ~300 µs of work per reflow, which is why the parallel layout still pays off there (see below) and
  the main remaining gap (see Gaps).

## Decisions (commits on `agent/dom`)
1. **Unfrozen tabs resume their timers at once** (`2dc506a7da4`). Root cause of `test_freeze`'s
   "shown tab ticks again" failures: while a page is hidden its timers are padded to at least
   `js_timers_minimum_duration` (1 s) and then aligned to the next 1 s boundary
   (`align_throttled`), so a pending `setInterval(100)` can be up to ~2 s out. Unthrottling
   (`speed_up_timers`) only removed the minimum for timers created afterwards, and
   `OneshotTimers::resume()` after a freeze kept the remaining delay of the padded timer, so the first
   tick came 1.9-2.0 s after the tab was shown (visibilitychange fired immediately). Each JS timer now
   records the padding it got; `speed_up()` subtracts it from the pending timers and reschedules.
   Baseline: 2 of 3 runs failed; now **5/5 pass** (first tick 20-100 ms after show), plus 5/5 in an
   instrumented copy; `test_timer_alignment` passes. Not QoS, not the servoshell tab activation.
2. **Lazy `<input>` UA shadow trees** (`f7b4e80637a`). An input without a shadow tree queues itself on
   its document; `Window::reflow` builds the queued trees right before restyling, so layout always sees
   them (Gecko creates the anonymous content at frame construction). Inputs in documents without a
   browsing context (fragment parsing, templates) are not queued; they queue when inserted into a
   real document; adopting resets the flag. 100 TodoMVC items via innerHTML (200 inputs):
   1.45-1.65 → 1.06-1.07 ms (Firefox ~0.1).
3. **Small documents restyle on the script thread** (`41402eb851d`). Documents count their connected
   elements (Element bind/unbind). The style pool is used for restyling only from
   `layout_parallel_style_min_elements` (2000) elements, and for box tree + fragment layout only from
   `layout_parallel_layout_min_elements` (200). Running layout sequentially too made 200 offsetWidth
   reads on the 700-element list 2.2× slower (47 vs 21 ms), because layout is not incremental; restyling
   is. 200× (set width; offsetWidth) on a one-element page: 3.9-5.0 → 1.1-1.5 ms; 200× (toggle class;
   `getComputedStyle().color`) on the list: 16-21 → 7.7-8.3 ms.
4. **offsetWidth & co. without the stacking context tree** (`7e8f5ce3f1a`). `OffsetParentQuery` only
   read sticky offsets from the stacking context tree's scroll tree; it now builds that tree only when
   the element or a flat-tree ancestor is `position: sticky`. This exposed an upstream bug:
   `need_containing_block_calculation` was never set to true, so the lazy cumulative-containing-block
   pass that queries use without a stacking context tree never ran (offsetLeft relative to the wrong
   box). It is now set whenever fragments are laid out. 200× (toggle width class; offsetWidth):
   56-58 → 10-24 ms (load 7-12; Firefox 2.4-4.9).
5. **Style-only reflows** (`15a6917eab5`), Gecko's FlushType::Style/Frames. `StyleQuery`
   (`Element::style()`: focus, inert and visibility checks) and `getComputedStyle()` of properties
   whose resolved value is the computed value stop after box tree construction when the damage asks
   for a relayout, and leave `pending_fragment_layout`; the next reflow that needs fragments (another
   query, or update-the-rendering, which the pending display list schedules) lays out, after re-running
   layout roots collected in between. Layout-dependent properties (sizes, margins, paddings, insets,
   min sizes, transform, grid templates; logical ones mapped first) still lay out. 200× (toggle class;
   `getComputedStyle().display`): 12.3-17.6 → 5.1-10.9 ms (Firefox 1.1-1.9).
6. **Window rectangle cached for 250 ms** (`a017c09ee8c`). `screenX/Y`, `outerWidth/Height` reuse the
   last answer from the embedder for 250 ms (dropped on moveTo/resizeTo); Chrome's renderer also
   answers from an asynchronously updated copy. Perf-Dashboard: 129-139 → 114-116 ms. Perf-Tradeoff:
   up to 250 ms stale while the window is being moved (marked `ponytail:`).

No code was ported from Gecko or Chromium; their designs (frame-construction-time anonymous content,
FlushType::Style/Frames, main thread as Stylo thread 0, cached window rect) were only used as
references. Nothing to add to THIRD_PARTY.

## Benchmarks
Speedometer 3.1, 10 iterations, bundled launch, five interleaved rounds (base, this branch, Firefox
160; the order of base and branch alternated), load 4.2-8.1. Firefox itself drifted from 46.8 to 27.9
over the session as the other agents' work grew, so the per-round scores are noisy; the per-suite
medians over the five rounds are the steadier comparison.

| | Ferrate base (`3713a2abc1b`) | Ferrate `agent/dom` (`a017c09ee8c`) | Firefox 160 |
|---|---|---|---|
| Scores | 18.2, 16.1, 19.2, 10.7, 15.4 | 20.3, 13.8, 19.1, 18.9, 12.4 | 46.8, 37.6, 32.6, 27.9, 28.8 |
| Median score | 16.1 | **18.9** (+17%) | 32.6 |
| Geomean of suite medians | 64.0 ms | **53.2 ms** (−17%) | 31.2 ms |
| Ferrate ÷ Firefox (geomean time) | 2.05× | **1.71×** | |

Per suite (median ms over the five rounds; sorted by the remaining gap):

| Suite | base | branch | Firefox | branch ÷ base | base ÷ FF | branch ÷ FF |
|---|---|---|---|---|---|---|
| TodoMVC-jQuery | 620.0 | 530.2 | 100.5 | 0.86 | 6.17 | 5.28 |
| TodoMVC-ES6-Webpack-Complex-DOM | 145.1 | 130.7 | 33.0 | 0.90 | 4.40 | 3.96 |
| TodoMVC-JavaScript-ES5 | 107.8 | 93.2 | 30.9 | 0.86 | 3.49 | 3.02 |
| Editor-TipTap | 136.3 | 114.9 | 47.6 | 0.84 | 2.86 | 2.41 |
| TodoMVC-WebComponents | 27.6 | 32.3 | 13.8 | 1.17 | 2.00 | 2.34 |
| TodoMVC-Svelte-Complex-DOM | 30.1 | 25.4 | 11.8 | 0.84 | 2.55 | 2.15 |
| TodoMVC-Backbone | 45.9 | 47.0 | 22.7 | 1.02 | 2.02 | 2.07 |
| TodoMVC-Preact-Complex-DOM | 29.1 | 24.6 | 12.5 | 0.85 | 2.33 | 1.97 |
| TodoMVC-Lit-Complex-DOM | 34.1 | 30.0 | 16.3 | 0.88 | 2.09 | 1.84 |
| Charts-chartjs | 53.3 | 55.3 | 31.1 | 1.04 | 1.71 | 1.78 |
| Perf-Dashboard | 120.8 | 70.2 | 40.5 | 0.58 | 2.98 | 1.73 |
| NewsSite-Nuxt | 106.8 | 90.3 | 62.2 | 0.85 | 1.72 | 1.45 |
| TodoMVC-React-Complex-DOM | 50.6 | 42.0 | 29.5 | 0.83 | 1.72 | 1.42 |
| NewsSite-Next | 127.6 | 100.2 | 74.1 | 0.79 | 1.72 | 1.35 |
| Charts-observable-plot | 56.8 | 53.1 | 40.7 | 0.93 | 1.40 | 1.30 |
| TodoMVC-Angular-Complex-DOM | 50.9 | 44.4 | 34.6 | 0.87 | 1.47 | 1.28 |
| TodoMVC-Vue | 31.6 | 29.9 | 24.2 | 0.95 | 1.31 | 1.24 |
| React-Stockcharts-SVG | 92.4 | 85.6 | 72.9 | 0.93 | 1.27 | 1.17 |
| TodoMVC-React-Redux | 39.5 | 34.5 | 32.2 | 0.87 | 1.23 | 1.07 |
| Editor-CodeMirror | 19.0 | 13.7 | 18.4 | 0.72 | 1.03 | 0.74 |

WebComponents, Backbone and chartjs read slower on the branch; their round-to-round spread (e.g.
WebComponents 24-32 ms in both builds) is larger than the difference. The target (≥ Firefox) is not
met.

DOM microbenchmarks (ms, median of 9×10; baseline → branch, Firefox in the same session, load 4-8):

| | baseline | branch | Firefox |
|---|---|---|---|
| innerHTML, 100 TodoMVC items (200 inputs) | 1.45-1.65 | 1.06-1.07 | 0.1-0.2 |
| 200× (set width; offsetWidth), 1 element | 3.7-3.8 | 1.0-1.5 | 0.7-1.0 |
| 200× (toggle class; offsetWidth), 100 items | 22.8-54 | 8.4-13 | 2.4-4.9 |
| 200× (toggle class; getComputedStyle color) | 8.5-20 | 6.3-8.3 | 2.1-4.5 |
| 200× (toggle class; getComputedStyle display) | 12.3-17.6 (pre-D) | 5.1-10.9 | 1.1-1.9 |

## Correctness
- WPT, baseline vs this branch, `css/css-transitions`, `html/interaction/focus`, `css/css-display`,
  `css/css-flexbox`, `css/CSS2/positioning` (2599 tests): identical sets of unexpected results (82, all
  pre-existing on macOS: the expectations are recorded on Linux). `css/cssom`, `css/cssom-view`,
  `css/css-position/sticky`, `html/semantics/forms/the-input-element` (860 tests): all as expected.
- E2E on the final binary: `test_freeze` 5/5 runs pass (14 ticks in the 1.5 s after show every time), `test_find` 14/14, `test_session_restore` 11/11, `test_event_loop_sharing` 10/10, `test_shrink_gc` 2/2, `test_extensions` 56/56, `test_tab_unload` 4/4, `test_timer_alignment` pass.

## Cold start and blank tab
`bench.run_once`, 10 interleaved pairs, load 7.5-8.3:

| Build | Cold start median (range) | Blank footprint median |
|---|---|---|
| base (`3713a2abc1b`) | 198 ms (152-427) | 202.5 MB |
| `agent/dom` (`a017c09ee8c`) | 202 ms (161-402) | 201.9 MB |

Unchanged within noise. Per-feature costs: one `usize` per document (connected element count, one
add per bind/unbind), one `Vec` of pending inputs per document (empty after every reflow), one
`Duration` per JS timer, two `Cell`s in layout, a cached rectangle per window.

## Tried, did not help
- **Sequential box tree and fragment layout for all small documents** (one threshold for everything):
  wins on tiny pages but loses 2.2× on a 700-element list, because Servo relayouts the whole fragment
  tree. Split into two thresholds (decision 3).
- **A 16 ms window-rect cache**: Perf-Dashboard reads `screenX` about once per frame, so it almost
  never hit (client_window stayed at 8% of samples); 250 ms took it to 1.5%.
- **Style-only for `focus()`**: the style query part is now cheap, but `focus()` scrolls the element
  into view, which asks for its border box (`BoxArea`), and that rebuilds the stacking context tree;
  200 focus() calls on the list stayed at ~50 ms (Firefox 14-24 ms).

## Gaps
- **Whole-document fragment layout.** Every relayout lays out the entire fragment tree (cached per box,
  but still a full traversal with Arc churn), ~300 µs on a 700-element page; Firefox reflows only the
  dirty subtree. This is now the biggest DOM-side cost in the TodoMVC suites, and also the reason the
  layout pool cannot be skipped for mid-size pages. Needs incremental layout roots beyond abspos boxes.
- **Stacking context tree rebuilt from scratch** after any relayout, for `getBoundingClientRect`,
  `scrollIntoView`/`focus()` (BoxArea queries need transforms and scroll offsets) and every paint.
- **Per-node reflectors.** Every DOM node gets a tenured JS reflector at creation (11% of jQuery);
  Gecko wraps lazily. Not attempted: it changes Servo's ownership model.
- **`ValidityState` per input** is created on every value change (5.5% of jQuery); the flags could
  live on the element and the DOM object be created on `.validity` access.
- **Script thread outside the style pool**: small documents now avoid the hop, large ones still pay a
  full hop per restyle; the proper fix is Gecko's model (caller participates as thread 0), which needs
  a Stylo change.
- `focus()` remains ~2-3× Firefox (see above).
