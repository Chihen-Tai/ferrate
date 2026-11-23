# ADR-0026: DOM and layout performance, round 4 (text shaping, exit GC)

Status: accepted (2026-11-23)

## Context
After ADR-0020, Speedometer 3.1 still took 1.5–2.0× Firefox's time. This round ran on branch
`agent/sp4`, based on `dfce06872ae`. Two agents worked on it in turn; the second settled the
first's unverified GC commits. It profiled TipTap, the NewsSite suites, jQuery and the
Complex-DOM suites. The machine was shared with another agent (load 3–70). All comparisons are
interleaved, and each set of rounds is reported with its load.

## Decisions
1. **Shape text word by word through a per-font word cache** (`0283eb4cf38`). The design follows
   Gecko's `gfxFont::SplitAndInitTextRun` and Blink's word cache.
   - A font whose space glyph is in a GSUB/GPOS lookup is shaped whole instead.
   - That check is ported from Blink's `HarfBuzzFace::HasSpaceInLigaturesOrKerning`
     (BSD-3-Clause; the notice is at the function).
   - TipTap 111 → 94 ms.
2. **Cheaper per-character font and script lookups in text segmentation** (`346b4b76376`).
   TipTap 98 → 86 ms.
3. **`getBoundingClientRect()` inside an unscrolled scroll container no longer builds a new
   stacking context tree** (`1e7cee001f3`). NewsSite-Next 86 → 78 ms, NewsSite-Nuxt 77 → 71 ms.
4. **Whole-text cache in front of the word path** (`a9139dbd51e`). Microbenchmark 3.50 → 3.36 ms.
5. **Inline `<svg>` without `<use>` is serialized without cloning** (`29653eb0cc2`).
   Charts-observable-plot 37.3 → 35.2 ms.
6. **System fonts share their word caches between documents** (`31f7f652a40`).
   - The map is process-wide; web fonts stay private to their document.
   - Unused caches are pruned once there are more than 64.
   - TipTap 86 → 72 ms.
7. **Collect a large exited document's garbage at idle time** (`21d342d309d`, `dd057355854`;
   the second commit's message still says "WIP", but this ADR records its verification).
   - Trigger: a pipeline exits on a script thread that hosts other documents, and the exited
     document had more than 500 nodes.
   - Action: one full non-incremental GC (`PAGE_HIDE`), run once the thread has no pending
     event, at most every 250 ms.
   - Without it, the next GC threshold crossing swept that DOM inside a later task of another
     document.

   Measured against the same tree without the two commits (eight interleaved rounds, load
   2.8–5.9):

   | Measure | Without | With | Notes |
   |---|---|---|---|
   | Geomean of suite medians | 44.07 ms | 42.88 ms | −2.7% |
   | Per-round ratio, median | | 0.963 | 5 rounds faster, 2 equal, 1 slower by 16% |
   | Median score | 23.15 | 23.05 | no difference |
   | JetStream 2.2, median over two sessions | 320.9 (n=4) | 323.1 (n=5) | base 315.0 (n=5) |

   Per suite:
   - Faster: TodoMVC-JavaScript-ES5 in 8/8 rounds (×0.83), Perf-Dashboard 7/8 (×0.83),
     Charts-observable-plot 7/8 (×0.85), TodoMVC-jQuery 6/8 (×0.86).
   - Slower: NewsSite-Nuxt and NewsSite-Next by about 3% (slower in 6/8 and 5/8 rounds).

   Kept for the four faster suites; the total is within noise.

## Benchmarks
Speedometer 3.1, six interleaved rounds, load 3.2–5.9:

| | base `dfce06872ae` | `dd057355854` | Firefox |
|---|---|---|---|
| Geomean of suite medians | 40.91 ms | 37.86 ms (−7.5%) | 20.43 ms |
| Median score | 24.80 | 26.35 | 49.60 |
| Ferrate / Firefox (time) | 2.00× | 1.85× | |

- Per-round ratio to base: 0.815, 0.929, 0.930, 0.945, 0.934, 0.936.
- The target (≥ Firefox) is not met.
- Decisions 1–6 together, in the eight-round session: 44.85 → 44.07 ms. TipTap 118 → 96,
  NewsSite-Next 90 → 79, NewsSite-Nuxt 79 → 73; the other suites moved by 3% or less.
- Cold start, 8 interleaved pairs, load 4.1: 279 → 284 ms (ranges 223–307 and 244–302).
- Blank-tab footprint: 197.5 → 196.3 MB.

## Correctness
- Unit tests: `test-unit -p servoshell` 47/47; `-p servo-fonts` 2/2.
- After the lead merged the branch into `ferrate`, these e2e tests pass: `test_click_after_load`,
  `test_find`, `test_m4_content`, `test_background_images`, `test_privacy_m4`, `test_extensions`
  and `test_youtube`.
- WPT: on the commits that touch them, `svg`, `css/css-text`, `css/css-fonts`,
  `the-iframe-element`, `browsing-the-web` and `cssom-view` give the same unexpected results as
  base.
- The one difference: on the final binary, `iframe_sandbox_iframe_pdf_viewer.html` passed
  unexpectedly in 2 of 4 runs. It was not run on base.

## Tried, did not help
- **A style and layout pool per script thread**, with the script thread as the pool's first
  thread.
  - Why: Stylo builds its process-wide pool with `use_current_thread()`, so thread 0 is whichever
    thread touched it first. Every other script thread hands each traversal to one of two workers.
  - Results:
    - Speedometer: 45.76 vs 44.07 ms in one session (slower); 51.76 vs 57.34 ms in another
      (faster).
    - Loading a Complex-DOM page: 66.3 → 65.5 ms.
    - Only a stylesheet-toggle microbenchmark clearly improved: 6.1 → 4.9 ms.
  - Dropped.
- None of these was measurable either (details in the handoff):
  - sequential style for the Complex-DOM suites;
  - `layout_threads=6`;
  - building the DOMParser body in a fragment;
  - deferring the display list out of `perform_a_scroll`;
  - caching `establishes_stacking_context`.
- Not tried: **`js::NotifyAnimationActivity`**. Speedometer creates a realm per iteration, so
  there is little JIT code to keep.

## Remaining gaps
- **The rendering part of a step takes 2.5–4× Firefox's time**, and it is most of the
  Complex-DOM suites. TodoMVC-Preact-Complex-DOM: sync 2.5 ms and async 17.3 ms, against 1.4 and
  6.2 ms in Firefox.
  - Measured on the preact-complex page with the suite's own steps, from the second rAF callback
    to the `setTimeout(0)` callback:

    | Step | Ferrate | Firefox |
    |---|---|---|
    | add | 4.3 ms | 2.0 ms |
    | complete | 4.7–8.6 ms | 2.0 ms |
    | delete | 2.6–7.0 ms | 0.5 ms |

  - About 4.5 ms of this lands in either the complete or the delete step. It is not GC.
- **Restyle cost per element.**
  - The add and the delete step each restyle 404 existing elements in 2.1–2.9 ms (5–7 µs per
    element, no style sharing). The 517 new elements take 0.57 ms in total.
  - Unverified hypothesis: `Element::children_changed` restyles the whole subtree of every later
    sibling under `HAS_SLOW_SELECTOR_LATER_SIBLINGS`.
- **The stacking context tree and display list are rebuilt for the whole document every frame**,
  with no viewport culling. On a 7,141-element page, repainting one element costs 1.25 ms and
  relaying out one costs 2.3–2.4 ms.
- **Sample profiles of a looping suite include each iteration's page load**, which Speedometer
  does not time. Earlier rounds' percentages overstate load-time work such as the first style
  traversal and `focus()`.
- jQuery and ES5 are still DOM construction: reflector creation and non-incremental GC.
- TipTap's sync time is still 2.4× Firefox's.
