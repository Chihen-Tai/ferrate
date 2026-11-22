# ADR-0019: DOM and layout performance, round 2 (incremental layout, cheaper queries)

Status: accepted (2026-11-23)

## Context
After ADR-0017 Ferrate took 1.71× Firefox's time on Speedometer 3.1 (geomean of suite medians,
53.2 vs 31.2 ms). ADR-0017's Gaps list was the task list: whole-document fragment layout, the
stacking context tree rebuilt for every geometry query, eager reflectors, a `ValidityState` per
input, and the style pool hop. The work ran on `agent/dom2` (worktree `wt/dom2`) while the JS and
graphics agents built and benchmarked in their worktrees; the machine load during measurements
was 2-34 and is noted with every number. The round was paused for a day in the middle (the
lead killed all processes); nothing was lost.

Tools (scratchpad `dom2/`, not committed): the Speedometer subset runner and `sample` profiler of
ADR-0017, `mb.html` (DOM microbenchmarks, median of 9×10 in-page) extended with a list followed
by floats, `getBoundingClientRect()` loops and a 4000-element document, and a **differential
layout fuzzer**: random trees of blocks, inlines, inline-blocks, floats, clears, negative margins,
transforms, overflow, abspos/fixed/sticky boxes, mutated 6-12 times with a layout after each, then
every element's border box compared with a fresh layout of the final markup in an iframe.

## What the profiles showed (base `a017c09ee8c`, script thread)
- **Layout was not incremental because the cache was switched off**, not because it was missing.
  Servo caches block fragments per box (`LayoutBoxBase::cached_layout_result`), but block layout
  skips the cache whenever a `SequentialLayoutState` exists, and `BlockFormattingContext::layout`
  created one for every BFC with floats *and for every BFC when parallel layout was off*. So
  documents below `layout_parallel_layout_min_elements` (200) relaid out every box on every reflow,
  and so did every TodoMVC page, whose footer floats its item count and its "Clear completed"
  button. This is the "whole-document fragment layout" of ADR-0017, and the reason sequential
  layout looked 2.2× slower than parallel there.
- With caching on, the pool hop dominated: in a loop of (toggle class; offsetWidth) on a
  700-element list, 71% of the script thread waited in `rayon_core::LockLatch::wait_and_reset`.
- TodoMVC-jQuery: 7% in `RootCollection::unroot` under `build_pending_ua_shadow_trees` (ADR-0017's
  lazy input shadow trees dropped n roots oldest-first, each drop scanning the root list), 7.5% in
  `get_dom_class` (every generated `type_id()` read the class through the JS reflector), 2-3% in
  `ValidityState::new`.
- A `getBoundingClientRect()` loop spent 59% building stacking context trees.
- TodoMVC-ES6-Webpack-Complex-DOM (after the above): style traversal 8% (all of it waiting for the
  style pool), stacking context tree 4%, display list 3.4%, `querySelector` attribute matching over
  the large static DOM 9.6%, SVG icon serialization 2.3%.

## Decisions (commits on `agent/dom2`)
1. **Float-free BFCs are laid out without a SequentialLayoutState** (`3df581c49bd`). The
   non-sequential path is already serial when parallel layout is off and is what float-free BFCs
   use under the pool. 200× (toggle class; offsetWidth) on 100 TodoMVC items, forced serial:
   90.2 → 11.7 ms (load 11-13). It also fixes 8 WPT `css/CSS2/box-display/block-in-inline-*`
   tests that failed on macOS because sequential layout collapses margins through anonymous
   blocks differently.
2. **Pending UA shadow trees without the O(n²) unroot** (`ae220a55b80`): rooted in reverse and
   popped, so each dropped root is the newest. TodoMVC-jQuery 885, 957 → 813, 877 ms (load 11-20).
3. **`type_id()` from the prototype id cached in the reflector** (`f9ba67ed224`): codegen emits a
   match from prototype id to the concrete type id; unknown ids still read the class.
   `get_dom_class` 7.5% → 1.3% of jQuery's script thread.
4. **Thread pool only for layouts that start from scratch** (`1121b72002c`): box tree and fragment
   layout use the pool for the first layout or after a viewport, device or stylesheet change (and
   still only from 200 elements); relayouts after DOM changes run on the script thread.
   offsetWidth loop 11.7, 10.6 → 8.3, 7.2 ms; `getComputedStyle().display` loop 5.4, 5.1 → 3.8,
   3.8 ms; focus() loop 32.4, 33.0 → 27.7, 27.4 ms (load 5-7). Perf-Tradeoff: a large incremental
   relayout of a big document runs on one thread (as in Gecko and Blink).
5. **Cached block fragments in BFCs with floats** (`a9fe45d62c8`). A block's cached layout is
   reused in sequential layout while no float can interact with it (no float placed in the BFC
   yet, none inside the block, `clear: none`). Then nothing in its layout depends on its position,
   so the cache records how the layout moved the SequentialLayoutState (block advance, pending
   margin before and after) and replays it on a hit given the same pending margin. Results are
   only reused in the mode that produced them: the fuzzer found that sequential and
   non-sequential layout disagree on margins collapsing through anonymous blocks (a pre-existing
   inconsistency), which a cross-mode reuse exposed. 100 items + a footer with two floats:
   84.4, 77.3 → 13.9, 10.7 ms (load 8-10). Fuzzer: 4,300 seeds, 0 differences.
6. **Lazy `ValidityState`** (`84242c46a3a`): flags and custom error message live in a
   `ValidityData` on the control (or ElementInternals); validation code uses a `ValidityHandle`
   (element + data); the DOM object is created on the first `.validity` and reads its element.
   `ValidityState::new` 1.9% → 0 of jQuery, `value_changed` 7.0% → 5.5%.
7. **`getBoundingClientRect()` without rebuilding the stacking context tree** (`d0ed1eb8722`).
   For a box without a transformed, scrolling, fixed or sticky inclusive ancestor, the only
   transform is the viewport scroll frame's, and the last tree still has the right one if the
   viewport is unscrolled (a rebuild can only clamp towards zero) or the viewport, scrolling area
   and scroll sensitivity are unchanged (the offset is restored as is). Other queries build the
   tree lazily in the query. 200× (toggle; getBoundingClientRect()) on a scrolled page: 45.4,
   35.5, 47.4 → 18.2, 13.9, 16.9 ms (load 8-29). A scrolled-page test comparing each rect with
   the rect after forcing a rebuild (3000 random scroll/resize steps) found no difference.

No code was ported from Gecko or Chromium (designs consulted: Gecko's frame-construction-time
anonymous content and thread-0 Stylo, Blink's layout-result cache keyed on the exclusion space).
Nothing to add to THIRD_PARTY.

## Benchmarks
Speedometer 3.1, 10 iterations, bundled launch, five interleaved rounds of base
(`a017c09ee8c`), this branch (`d0ed1eb8722`) and Firefox 160 (order rotated per round), plus a
sixth round taken at load 17-46. Two things make this session noisier than ADR-0017's: load
spikes from the other agents (up to 46; round 3 ran Ferrate at ~8 points in both builds), and
**Firefox itself was bimodal**: 40.7, 40.6 in two rounds and 21.7, 21.4, 20.6 in the others
(one run hung and was killed), so the ratios to Firefox below move a lot with which rounds are
counted. The paired branch-vs-base comparison is the steadier number.

| | Ferrate base (`a017c09ee8c`) | Ferrate `agent/dom2` (`d0ed1eb8722`) | Firefox 160 |
|---|---|---|---|
| Scores, rounds 1-5 | 18.0, 18.7, 8.21, 14.6, 18.8 | 19.4, 18.9, 8.08, 18.4, 19.9 | 40.7, 21.7, 40.6, 21.4, (hung) |
| Load per run | 8.9, 8.1, 5.5, 12.7, 9.4 | 5.9, 6.0, 44.5, 26.0, 6.3 | 6.9, 6.0, 33.6, 13.1 |
| Median score | 18.0 | **18.9** | 31.2 |
| Geomean of suite medians | 57.5 ms | **54.6 ms** (−5%) | 36.9 ms |
| Ferrate ÷ Firefox (geomean time) | 1.56× | **1.48×** | |
| Quiet rounds only (1, 2, 5; load ≤ 9.4), geomean | 54.7 ms | 52.7 ms (−4%) | 42.3 ms (rounds 1, 2) |
| Round 6 (load 17-46), score / geomean | 13.8 / 73.5 ms | 12.2 / 88.2 ms | 20.6 / 49.5 ms |

Per-round paired geomeans (branch ÷ base): 0.94, 0.99, 0.95, 0.73, 0.95 (round 4: base at load
12.7 vs 26), 1.20 (round 6, overloaded).

Per suite (median ms over rounds 1-5; sorted by the remaining gap):

| Suite | base | branch | Firefox | branch ÷ base | base ÷ FF | branch ÷ FF |
|---|---|---|---|---|---|---|
| TodoMVC-jQuery | 551.4 | 439.5 | 119.6 | 0.80 | 4.61 | 3.67 |
| TodoMVC-JavaScript-ES6-Webpack-Complex-DOM | 131.9 | 119.2 | 40.4 | 0.90 | 3.27 | 2.95 |
| Editor-TipTap | 118.2 | 122.4 | 52.7 | 1.04 | 2.24 | 2.32 |
| TodoMVC-JavaScript-ES5 | 92.8 | 92.4 | 40.7 | 1.00 | 2.28 | 2.27 |
| TodoMVC-Svelte-Complex-DOM | 26.3 | 25.5 | 12.6 | 0.97 | 2.08 | 2.02 |
| TodoMVC-Preact-Complex-DOM | 27.6 | 25.9 | 13.8 | 0.94 | 1.99 | 1.87 |
| TodoMVC-WebComponents | 27.6 | 28.4 | 16.2 | 1.03 | 1.70 | 1.75 |
| Perf-Dashboard | 79.4 | 68.0 | 41.0 | 0.86 | 1.94 | 1.66 |
| TodoMVC-Lit-Complex-DOM | 29.8 | 28.4 | 17.6 | 0.95 | 1.69 | 1.61 |
| TodoMVC-Backbone | 45.1 | 41.1 | 29.5 | 0.91 | 1.53 | 1.40 |
| Charts-chartjs | 52.8 | 54.9 | 40.0 | 1.04 | 1.32 | 1.37 |
| NewsSite-Nuxt | 96.5 | 87.8 | 69.0 | 0.91 | 1.40 | 1.27 |
| TodoMVC-Vue | 31.2 | 29.0 | 24.0 | 0.93 | 1.30 | 1.21 |
| Charts-observable-plot | 51.3 | 54.8 | 47.9 | 1.07 | 1.07 | 1.14 |
| TodoMVC-React-Complex-DOM | 47.0 | 45.1 | 39.8 | 0.96 | 1.18 | 1.13 |
| TodoMVC-Angular-Complex-DOM | 49.9 | 45.6 | 40.8 | 0.91 | 1.22 | 1.12 |
| NewsSite-Next | 104.9 | 93.8 | 84.6 | 0.89 | 1.24 | 1.11 |
| React-Stockcharts-SVG | 86.1 | 85.4 | 85.0 | 0.99 | 1.01 | 1.01 |
| TodoMVC-React-Redux | 37.7 | 35.3 | 40.5 | 0.94 | 0.93 | 0.87 |
| Editor-CodeMirror | 14.2 | 13.9 | 23.0 | 0.98 | 0.62 | 0.61 |

With round 6 included the medians give base 65.1, branch 56.5, Firefox 46.3 ms (branch ÷ base
0.87, branch ÷ Firefox 1.22), jQuery 629 → 463 ms, ES6-Webpack 153 → 125 ms; that round is
too loaded to lean on. The target (≥ Firefox) is not met. TipTap, chartjs, observable-plot
and WebComponents read 3-7% slower on the branch; their round-to-round spread is larger than
that, and none of them showed the changed code in profiles.

DOM microbenchmarks (mb.html, median of 9×10, ms; numbers per commit are in the commit messages):

| | base | branch | load |
|---|---|---|---|
| 200× (toggle class; offsetWidth), 100 items, forced serial layout | 90.2 | 7.2-8.4 (default settings) | 5-13 |
| 200× (toggle class; offsetWidth), 100 items + footer with floats | 77-84 (c4) | 7.5-13.9 | 3-10 |
| 200× (toggle class; getBoundingClientRect()), scrolled page | 35-51 | 14-18 | 8-29 |
| 200× (toggle class; getComputedStyle display) | 5.1-5.4 | 3.8 | 5-7 |
| innerHTML 100 items + offsetHeight | 4.5-6.8 | 3.0-3.2 | 3-11 |

## Correctness
- WPT `css/CSS2/{floats,floats-clear,margin-padding-clear,normal-flow,abspos,positioning,
  box-display,linebox}`, `css/cssom-view`, `css/css-display` (3295 tests), base vs final branch:
  no new unexpected results. The branch fixes 8 `css/CSS2/box-display/block-in-inline-*` tests
  that fail on the base (decision 1); 14 `run-in` failures of the base run did not recur.
  Three tests failed in one full run and not in isolation; repeated runs show the same
  flakiness on the build before decision 7 (`floats-in-inline-content-intrinsic-size-001` and
  `float-in-block-in-inline-position-001` race with the Ahem web font,
  `display-contents-text-line-height-quirks`).
- WPT `css/css-flexbox`, `css/css-position/sticky`, `css/css-transforms/transform-origin`,
  `html/interaction/focus`, `html/semantics/forms/*` (constraints, input, select, textarea,
  button, fieldset, output), `custom-elements/form-associated`, `css/selectors/invalidation`
  (2591 tests): base 59 unexpected, branch 58 (one flexbox flake fewer), same set otherwise.
- Differential layout fuzzer: 4,300 seeds of incremental relayout vs fresh layout, 0
  differences; with transforms, overflow, sticky and fixed added, identical results before and
  after decision 7 on 600 seeds. Scrolled-page getBoundingClientRect() test: 3000 steps, 0
  differences.
- E2E on the final binary: `test_find` 14/14, `test_extensions` 55/55, `test_freeze` 4/4,
  `test_tab_unload` 4/4, `test_session_restore` 4/4, `test_image_discard` 4/4.

## Cold start and blank tab
`bench.run_once`, 10 interleaved pairs, twice (the first run overlapped a WPT run):

| Run | load | base startup median (range) | branch startup median (range) | base footprint | branch footprint |
|---|---|---|---|---|---|
| 1 | 5-11, WPT running | 250 ms (209-358) | 290 ms (236-629) | 193.8 MB | 202.0 MB |
| 2 | 4-12 | 217 ms (204-731) | 225 ms (194-301) | 193.8 MB | 193.7 MB |

Unchanged within noise. Per-feature costs: one `bool` per float context, one
`Option<SequentialLayoutEffect>` (40 bytes) per cached block layout, block layout results now
cached for small documents too (previously their cache was never filled), `ValidityData`
(a flags word and an empty string) per form control instead of a JS object, and a larger
generated `type_id()` per top interface (code, no data).

## Tried, did not help
- **Restyles on the script thread unless the layout starts from scratch** (the same rule as
  decision 4 for Stylo). A 4000-element document got faster (toggle + getComputedStyle 18.9, 27.7
  → 16.4, 21.0 ms; toggle + offsetWidth 28.6, 37.0 → 25.4, 29.2 ms), but the six Complex-DOM
  suites got ~5% slower in two interleaved rounds (geomean 38.0 → 39.9 and 42.8 → 45.0 ms; Lit
  25.3 → 29.1, 31.1 → 35.5): their steps restyle hundreds of elements at once, where the pool pays
  off. Not committed. A size estimate before the traversal (pending restyles plus elements
  inserted since the last reflow) could pick the pool per restyle; not attempted.
- Forcing serial style for the whole session (`layout_parallel_style_min_elements=10⁶`) gave
  -15% and +20% on the Complex-DOM suites in two rounds: noise larger than the effect.
- Microbenchmarks for type_id() and the lazy ValidityState stayed within noise at load 10-30;
  their effect is only visible in profiles.

## Reflectors (gap 3): why nursery allocation is not possible without an ownership rewrite
Every Servo DOM object is a `Box<T>` owned by its JS reflector and freed by the reflector's
finalizer (`JSCLASS_FOREGROUND_FINALIZE`). SpiderMonkey only nursery-allocates a class with a
finalizer if it sets `JSCLASS_SKIP_NURSERY_FINALIZE`, and then the finalizer is *not run* for
objects that die in the nursery; it may only free buffers from `Nursery::allocateBuffer`
(`js/public/Class.h`, `CanNurseryAllocateFinalizedClass`). A nursery reflector that dies young
would leak its `Box<T>` and everything it owns. Worse, a minor GC only traces roots and the store
buffer: Servo's DOM-to-DOM edges are Rust pointers (`Dom<T>`, `MutDom<T>`,
`MutNullableDom<T>`, `Vec<Dom<T>>` in `DomRefCell`s) that are traced only by full tracing and
have no generational post-write barrier, so a node reachable only from its tenured parent would be
collected by the next minor GC. Making reflectors nursery-allocated therefore needs (a) a
post-write barrier on every DOM field store that can point from a tenured to a nursery reflector,
and (b) an embedder sweep after each minor GC that frees the Rust objects of dead nursery
reflectors (or Gecko's model, where native objects are refcounted and the wrapper only caches a
weak-ish pointer). Both change the ownership model of every DOM type. Cheaper creation within
the current model was examined: `wrap_object` is 10% of jQuery, mostly the tenured allocation
itself (`AllocTenuredCellForNurseryAlloc`) and the per-object `JSAutoRealm`/prototype lookup;
decision 6 removes one reflector per input, and decision 3 one pointer chase per type check.

## Remaining gaps
- **DOM construction is now the jQuery and ES5 cost**, not layout: in jQuery, `innerHTML` parsing
  and tree building is ~66% of the script thread, of which reflector creation (`wrap_object`)
  ~10%, `Text::new` 6%, `Node::insert` 20%, attribute setting 9%. See the reflector section;
  cheaper per-node work (fewer roots, cheaper `bind_to_tree`/`insert` bookkeeping, html5ever sink
  overhead) is the next target. jQuery is still 3.7× Firefox, ES5 2.3×.
- **Style pool hop for large documents** (ES6-Webpack-Complex-DOM: 8% waiting for the style
  pool). The script thread is not a pool member; making it Stylo's thread 0 (Gecko's model)
  needs a Stylo change (`driver::with_pool_in_place_scope` spawns the whole traversal when the
  caller has no pool index, and `ScopedTLS` is indexed by pool thread). A per-restyle size
  estimate is the cheaper alternative (see above).
- **Stacking context tree and display list are still rebuilt from scratch for every paint**
  (ES6-Webpack: 4% + 3.4%), and for queries that need scroll offsets or hit testing
  (the focus() loop did not improve; its scroll-into-view step most likely still builds the
  tree through a scroll-offset query, not verified).
- **The lazy containing-block pass is whole-tree**: after any relayout the first geometry query
  walks the whole fragment tree (`ensure_containing_block_calculation`, 16% of a
  getBoundingClientRect() loop). Could be limited to the queried node's ancestors.
- `querySelector` attribute matching over large static DOMs (ES6-Webpack 9.6%) and SVG icon
  serialization for rasterization when SVGs are (re)inserted (2.3%).
- Incremental layout still lays out the ancestors of a dirty box and places all their children
  (cache hits are cheap but O(siblings)); blocks with escaping abspos children, blocks after the
  first float of a BFC, and flex/grid items still follow their own caches only.
- Firefox measured bimodal (21 vs 41 points) in this session; a quieter, longer run is needed
  before quoting a Ferrate ÷ Firefox ratio with confidence.
