# ADR-0035: Incremental layout: reused fragments, incremental query geometry, block-level box rebuilds

Status: accepted (2026-11-24). Branch `agent/layout5` (base `c5712394ef9`), merged into `ferrate`.

## Context
- ADR-0019 left one whole-document layout cost: the ancestors of a dirty box are laid out again
  and place all their children. Cache hits were cheap only for blocks that do not establish a
  formatting context.
- Base profile, relaying out one card of a 7,000-element page (1,200 flex cards):
  - 60% `BoxTree::layout`. Every clean sibling that establishes an independent formatting context
    re-solved its sizes and margins and wrapped its cached contents in a new fragment.
  - 30% the cumulative containing block pass that geometry queries run after any relayout. It
    walked the whole fragment tree.
- Share of the script thread in Speedometer's Complex-DOM step loops:
  - fragment layout: about 3%;
  - box tree construction: about 4%;
  - stacking context tree plus display list: about 15%;
  - style: about 8%.
- `focus()` scrolls into view. That read a scroll offset, which rebuilt the stacking context tree
  after every relayout: 54% of `focus()` in a toggle+focus loop.

## Decisions
1. **Reused fragments for clean in-flow independent formatting contexts** (`f2306c97d11`).
   - A block-level box that establishes an independent formatting context caches its fragment
     together with the inputs that produced it.
   - The cache is dropped when the box's layout caches are dirtied.
2. **Incremental cumulative containing block calculation** (same commit). The walk skips the
   descendants of fragments that are at the same place as before.
3. **Box tree rebuilds from blocks** (`23c059fcd35`).
   - An in-flow, non-floating, non-positioned, non-BFC block rebuilds its own block container.
     Before, the rebuild went to the nearest independent formatting context, which was often the
     root.
   - If the new contents gain or lose floats, the rebuild falls back to an ancestor.
4. **Scroll offsets without a new stacking context tree** (`7b9cbd897e7`). A zero or missing
   offset in an outdated tree is already the answer. The tree is built lazily, and only for a
   non-zero offset.
5. **No bidi class lookup below U+0590** when collecting text (`5e3310e742e`).

No code was ported. Blink's layout result cache and Gecko's reflow roots were used as concepts
only.

## Results
Microbenchmarks (in-page medians, 3 interleaved launches, load 3.9):

| Case | Base | HEAD |
|---|---|---|
| 7,000-element page, 100× (padding; offsetWidth) | 12.4 ms | 4.1 ms |
| Same page, deep element ×100 | 38.5 ms | 7.8 ms |
| Same page, 100× (text; offsetHeight) | 38.6 ms | 8.4 ms |
| 100 todo items, 200× (toggle; offsetWidth) | 6.3 ms | 4.4 ms |
| Large page, add/remove an li ×20 | 7.1 ms | 4.1 ms |
| 200× (toggle; focus()) | 24.0 ms | 18.5 ms |

Speedometer 3.1 (3 interleaved rounds, load 2.6–5.5):
- HEAD scored higher in all three rounds: score median 24.5 → 25.0.
- Geomean of suite medians: 41.01 → 40.38 ms.
- By suite: NewsSite-Nuxt −7%, NewsSite-Next −4%, Perf-Dashboard −5.5%, TipTap −3%.

Cold start 263 → 253 ms. Blank-tab footprint 194.2 → 195.3 MB.

## Correctness
- New and updated invariant tests in `tests/wpt/mozilla/tests/incremental-layout/`:
  - `reused-independent-block-fragments.html`
  - `basic-fragment-tree-layout.html`
  - `same-formatting-context-block-box-rebuild.html`
  - `scroll-offset-after-relayout.html`
- WPT, base vs HEAD: no new unexpected results. The differing tests are flaky on base too.
  Suites run:
  - css/CSS2, css-flexbox, css-grid, css-sizing, css-text, css-tables, cssom-view and
    /_mozilla/incremental-layout: 13,931 tests;
  - plus css-writing-modes and svg.
- Differential layout fuzzer (incremental vs fresh layout): 3,600 seeds, no new differences.
- Unit tests 47/47. e2e tests pass on the branch, and again after the lead's merge (8 tests).

## Tried, dropped
- Updating an inline `<svg>` image in place when its rasterization finishes. It gave no gain on
  the TodoMVC steps, and a 400-icon insertion benchmark was 13% slower.

## Not done
- Relayout boundaries that stop where a box's size did not change. This needs in-place
  replacement of fragments, which are immutable `Arc`s that the display list code also reads.
- Line-level incremental inline layout. Editing one span of a 400-span paragraph is unchanged:
  82 ms per 100 edits.
- Existing bugs, present on base and not fixed:
  - `Range.getBoundingClientRect()` returns 0×0 for text in a just-appended element.
  - Some abspos static-position differences found by the fuzzer.
