# ADR-0020: DOM performance, round 3 (fragment parsing fast path, cheaper restyles and font keys)

Status: accepted (2026-11-23)

## Context
After ADR-0019 Ferrate took 1.48× Firefox's time on Speedometer 3.1 (geomean of suite medians).
The worst suites were jQuery 3.67×, ES6-Webpack-Complex-DOM 2.95×, TipTap 2.32×, ES5 2.27× and
Svelte-Complex-DOM 2.02×. ADR-0019's gaps were the starting list: DOM construction for jQuery and
ES5 (innerHTML parsing ~66% of jQuery's script thread), the style pool hop, per-paint stacking
context and display list rebuilds, the whole-tree containing-block pass, `querySelector`
attribute scans and SVG serialization. The work ran on `agent/dom3` (worktree `wt/dom3`, base
`c28d6a1db36`) while five other agents built in their worktrees: the load average was 60-225 for
most of the session (other agents' release builds), with one quiet hour (load 2-30) at the end.
Every number below is interleaved and carries its load.

Tools (scratchpad `dom3/`, not committed): the Speedometer subset runner, `sample` profiler and
summarizers of ADR-0017/0019; `mb3.html`, DOM microbenchmarks (median of 9×10 in-page) for
innerHTML of TodoMVC markup, DOMParser, `querySelector` on a page with 600 SVG tree items, and
`insertAdjacentHTML`; a runtime switch (`FERRATE_ABLATE`, removed before the commits) so that one
build could measure each change on and off in the same session; and a **differential fragment
parsing fuzzer** (`fz/fuzz.html`): random markup, mostly eligible for the fast path but with
wrong nesting, unclosed and stray tags, uppercase, comments, foreign and table elements, odd
attributes and character references mixed in, parsed with innerHTML in 13 fast-path contexts and
in a `<blockquote>` (which the fast path does not take and which the general parser treats with
the same insertion mode), comparing the trees, attributes, input value/checked/type,
`Range.createContextualFragment` and the mutation records of the replacement; and DOMParser with
and without a leading comment (which keeps the fast path off and leaves the body unchanged).

## What the profiles showed (base, script thread)
- **TodoMVC-jQuery**: `set_innerHTML` 76%. Inside the fragment parse, element creation 31%, node
  insertion 29%, GC 11% and html5ever's tokenizer and tree builder ~29%; on top of that a
  temporary document per call and an adopt-and-move of every node. `<input>`s ran their value
  change steps (constraint validation, pseudo-class and user-validity updates) about six times
  each: for every attribute including `class`, at the parser's reset and on every bind/unbind.
- **ES6-Webpack-Complex-DOM**: innerHTML 25%, `document.querySelector('[data-id="…"]')` over the
  6,600-element page 14% (two thirds of it reading attribute lists in `get_attr_for_layout`),
  and 10% waiting for the style pool in `traverse_dom` for one-item restyles.
- **ES5**: renders with `DOMParser.parseFromString` (29%), not innerHTML.
- **ES5 and TipTap**: 15-18% of the script thread waited for synchronous `GetFontInstance`
  replies from the system font service (spinning in `cthread_yield`), inside measured steps:
  every document has a new FontContext, Speedometer loads a new document per iteration, and each
  new font paints for the first time inside a step.
- **TipTap**: 38% box tree construction (inline formatting contexts rebuilt and text reshaped),
  see Gaps.

## Decisions (commits on `agent/dom3`)
1. **Fast path for fragment parsing** (`778f0ea71c4`): a port of Blink's
   `HTMLDocumentParserFastPath` (`html_document_parser_fastpath.cc`, BSD-3-Clause; notice in
   `components/script/dom/servoparser/fastpath.rs`). `Element::parse_fragment` (innerHTML,
   outerHTML, insertAdjacentHTML, `Range.createContextualFragment`, `ShadowRoot.innerHTML`) first
   tries a recursive-descent parser that only accepts markup for which the tree builder builds
   exactly the nesting the tags spell out: Blink's tag set (div, p, span, a, ul/ol/li, label,
   button, input, br, b, i, strong, footer) plus h1-h6, section, header, nav, main, article,
   aside, em, small and code; every container closed by its own end tag; no block content in `p`,
   headings or phrasing elements, no `a` in `a`, `li` in `li` (outside a nested list) or `button`
   in `button` (Blink misses the last one); no comments, custom elements, `is`/`on*`/`form`
   attributes, duplicate attributes, NUL, CR or character references other than `&amp; &lt;
   &gt; &quot; &apos; &nbsp;` and numeric ones outside the replaced ranges. The context must be
   one of those tags or `body`, in an HTML document and outside a form (the general parser would
   associate controls with it). The nodes are created straight in the context's document
   (`create_element_for_token`, so attributes, input reset and custom-element lookup are the
   parser's own). Unlike Blink, the input is validated completely before the first node is
   created, so a bailout only costs the scan and leaves nothing behind. In one Speedometer pass
   all 1,203 hot innerHTML calls took the fast path (contexts ul, footer, span, li); only
   one-time `<template>` setups (Lit, Perf-Dashboard) fell back. innerHTML of 100 jQuery
   TodoMVC items 2.34 → 1.06 ms; Speedometer (load 160-225) jQuery 900.6 → 586.0 ms,
   ES6-Webpack-Complex-DOM 296.7 → 208.1 ms.
2. **DOMParser fast path** (`98444617727`): ES5 renders with `parseFromString(html,
   "text/html")`. For markup the fast path accepts after the whitespace the tree builder drops
   before the body exists, the general parser now parses empty input (same quirks-mode
   html/head/body) and the fast path fills the body with the full insertion algorithm. Leading
   character references bail out: the fuzzer found that `&#9;` at the start decodes to
   whitespace that the tree builder drops. parseFromString of 100 items + replaceChildren
   2.58 → 1.94 ms.
3. **Unobserved appends for fast-path fragments** (`c88e089c02d`): a fragment under construction
   is unreachable from script, so each new node is only linked and run through its insertion
   steps (`add_child`, i.e. `bind_to_tree`) instead of `Node::insert` (blockers,
   children-changed steps, ancestor version walk, mutation records, slot assignment root walk).
   jQuery innerHTML 1.29 → 1.12 ms, footer re-render ×100 1.21 → 0.94 ms.
4. **Attribute name Bloom filter** (`c6a5e3f1697`): each node keeps 16 bits (one per attribute
   local-name hash, set on append, never cleared) in the padding after `Node::flags`, so Node and
   Element keep their sizes; `get_attr_for_layout` skips elements whose bit is clear. This covers
   all attribute selector matching. 100× `querySelector('[data-id=…]')` 7.67 → 6.43 ms,
   100× `querySelector('.filters [href=…]')` 8.04 → 5.65 ms. A name that shares its bit with a
   common attribute (1 in 16) gets no benefit (19.3 vs 6-8 ms for 200 scans).
5. **Fewer input revalidations** (`8d952df6c3e`): changes of global attributes that the value,
   validity, selection and UA shadow tree do not depend on (class, id, style, title, hidden,
   tabindex, slot, role, data-*, aria-*) skip the value change steps; bind and unbind keep the
   validation flags (which only depend on the value) and refresh only what depends on the
   position (barred from validation, user validity); radio buttons still revalidate. jQuery
   innerHTML (200 inputs) 1.07 → 0.81 ms.
6. **Small restyles of large documents on the script thread** (`92306ec4b1a`): script sends a
   size estimate with each restyle (elements with pending restyles + elements connected since the
   last restyle); a DOM-only restyle outside a full layout with an estimate below 256 does not go
   to the Stylo pool. This is ADR-0019's untried "size estimate": inserting hundreds of elements
   still uses the pool, which is what made the all-or-nothing version cost the Complex-DOM
   suites 5%. 8 suites, same binary on/off, load 64-153: geomean 80.0 → 75.3 ms
   (Svelte-Complex-DOM 62.7 → 47.7, Vue 62.5 → 57.7, ES6-Webpack 196.3 → 185.0, others ±3%).
   Perf-Tradeoff: a restyle whose few hints invalidate a large subtree runs on one thread.
7. **Font instance key cache in the system font service proxy** (`7556bdbfb65`): the service
   never removes a font instance and answers the same key for the same (painter, font, size,
   flags, options, variations), so the per-script-thread proxy keeps its answers; a new document
   (Speedometer loads one per iteration) no longer waits for a round trip per font. Same binary
   on/off, load 81-114: TipTap 289.8 → 236.6 ms, ES5 194.5 → 144.8 ms, CodeMirror 36.9 → 32.5 ms
   (chartjs and NewsSite-Next ±4%, within their spread).

Ported code: Blink's fast path (decision 1, BSD-3-Clause); add to THIRD_PARTY: "Chromium Blink
`third_party/blink/renderer/core/html/parser/html_document_parser_fastpath.cc` | main (2026-11)
| BSD-3-Clause | innerHTML/DOMParser fast path, `components/script/dom/servoparser/fastpath.rs`".
Nothing else was ported (Gecko's thread-0 Stylo model was the design reference for decision 6).

## Benchmarks
Speedometer 3.1, 10 iterations, bundled launch, interleaved rounds with the order rotated per
round. The "before" build is the base commit `c28d6a1db36` built in this worktree (`basewt`),
because the base binary copied from `servo/target` at the start of the session measured
anywhere from 18% slower to 30% faster than `basewt` on the same suites in the same hour (see
Tried); `basewt` and the branch come out of the same build directory and settings.

Two quiet sessions at the end (load 5-32):

**Session 3 (load 5-12)**: scores basewt 16.6, 14.7, 21.8, 18.6; branch 14.3, 16.6, 23.0, 21.5; Firefox 23.8, 31.6, 45.9, 35.9. Geomean of suite medians: basewt 57.7 ms, branch 54.4 ms (-5.7%), Firefox 30.4 ms; ÷ Firefox 1.90× → 1.79×.

**Session 2 (load 6-32)**: scores basewt 18.3, 19.6, 18.0, 18.5; branch 22.1, 13.6, 17.0, 22.6; Firefox 46.1, 31.4, 46.7, 27.5. Geomean of suite medians: basewt 55.2 ms, branch 53.8 ms (-2.5%), Firefox 27.6 ms; ÷ Firefox 2.00× → 1.95×.

**Sessions 2+3 (8 rounds)**: scores basewt 18.3, 19.6, 18.0, 18.5, 16.6, 14.7, 21.8, 18.6; branch 22.1, 13.6, 17.0, 22.6, 14.3, 16.6, 23.0, 21.5; Firefox 46.1, 31.4, 46.7, 27.5, 23.8, 31.6, 45.9, 35.9. Geomean of suite medians: basewt 55.6 ms, branch 53.9 ms (-3.0%), Firefox 30.0 ms; ÷ Firefox 1.85× → 1.79×.

Per suite, sessions 2+3 (median of 8 rounds, ms; sorted by the remaining gap):

| Suite | basewt | branch | Firefox | branch ÷ basewt | basewt ÷ FF | branch ÷ FF |
|---|---|---|---|---|---|---|
| Editor-TipTap | 135.9 | 137.1 | 46.3 | 1.01 | 2.94 | 2.96 |
| TodoMVC-jQuery | 489.8 | 261.9 | 96.2 | 0.53 | 5.09 | 2.72 |
| TodoMVC-JavaScript-ES6-Webpack-Complex-DOM | 126.7 | 88.2 | 32.8 | 0.70 | 3.87 | 2.69 |
| TodoMVC-JavaScript-ES5 | 86.4 | 74.3 | 31.2 | 0.86 | 2.77 | 2.38 |
| TodoMVC-WebComponents | 26.9 | 29.2 | 12.4 | 1.09 | 2.16 | 2.35 |
| TodoMVC-Lit-Complex-DOM | 30.4 | 34.5 | 14.8 | 1.14 | 2.06 | 2.34 |
| TodoMVC-Preact-Complex-DOM | 26.6 | 28.1 | 12.1 | 1.05 | 2.21 | 2.33 |
| TodoMVC-Svelte-Complex-DOM | 25.6 | 25.4 | 11.2 | 0.99 | 2.30 | 2.28 |
| Perf-Dashboard | 72.2 | 71.3 | 36.5 | 0.99 | 1.98 | 1.96 |
| Charts-chartjs | 56.2 | 55.5 | 31.0 | 0.99 | 1.81 | 1.79 |
| NewsSite-Nuxt | 92.8 | 98.1 | 58.0 | 1.06 | 1.60 | 1.69 |
| TodoMVC-Backbone | 36.3 | 35.0 | 21.5 | 0.96 | 1.68 | 1.62 |
| TodoMVC-React-Complex-DOM | 44.8 | 45.5 | 29.9 | 1.02 | 1.50 | 1.53 |
| TodoMVC-Vue | 31.2 | 30.2 | 19.8 | 0.97 | 1.58 | 1.53 |
| TodoMVC-Angular-Complex-DOM | 45.4 | 46.0 | 30.3 | 1.01 | 1.50 | 1.52 |
| NewsSite-Next | 101.0 | 108.2 | 71.5 | 1.07 | 1.41 | 1.52 |
| Charts-observable-plot | 51.8 | 56.9 | 41.4 | 1.10 | 1.25 | 1.37 |
| TodoMVC-React-Redux | 37.3 | 37.6 | 32.1 | 1.01 | 1.16 | 1.17 |
| React-Stockcharts-SVG | 77.2 | 78.5 | 71.4 | 1.02 | 1.08 | 1.10 |
| Editor-CodeMirror | 14.9 | 16.1 | 18.7 | 1.08 | 0.79 | 0.86 |

Reading these numbers:
- The targeted suites moved clearly and consistently in every session: **jQuery 0.53×,
  ES6-Webpack-Complex-DOM 0.70×, ES5 0.86×** of `basewt`.
- Everything else is within ±15% session-to-session noise. Lit, WebComponents, observable-plot,
  CodeMirror and NewsSite read 5-14% slower here, but a dedicated 6-suite A/B in the same
  quiet hour (4 rounds, load 8-16) had the branch at 44.3 ms against `basewt` 51.4 ms on
  exactly those suites (NewsSite-Next 83.8 vs 102.2, Lit 27.5 vs 32.6), and one an hour earlier
  had it 14% slower; the same binary with every change switched off measured like the branch
  with them on (66.1 vs 65.8 ms). None of these suites showed the changed code in profiles.
- TipTap's −18% (decision 7) appears only under load, when each synchronous font-service
  round trip waits for a thread wake-up; at load 5-12 the suite is flat.
- Firefox itself scored 23.8-46.7 in these sessions (27.6-30.4 ms geomean), much faster than in
  ADR-0019's (36.9 ms, bimodal), so the ratio to Firefox is not comparable across ADRs: the
  same base code is 1.85× Firefox here against ADR-0019's 1.48×. Within this session the branch
  takes the ratio from **1.85× to 1.79×** (geomean of suite medians, −3.0%).
- An earlier, heavily loaded session (load 16-66, 5 rounds, against the base binary from
  `servo/target`) gave base 69.0 ms, branch 91.2 ms, Firefox 62.4 ms; whole rounds swung 2×
  for all three browsers and I do not rely on it.

The target (≥ Firefox) is not met.

DOM microbenchmarks (mb3.html, median of 9×10, ms; numbers per change are in the commit
messages; one interleaved session, load 63-100):

| | base | branch (with decisions 1-4) | Firefox |
|---|---|---|---|
| innerHTML, 100 jQuery TodoMVC items | 2.11 | 1.12 (0.81 with decision 5) | 0.2 |
| innerHTML, 100 ES6-Webpack items | 2.33 | 1.04 | 0.4 |
| footer re-render ×100 | 2.79 | 0.94 | 0.4 |
| insertAdjacentHTML ×10 | 0.20 | 0.08 | <0.1 |
| DOMParser 100 items + replaceChildren | 2.78 | 1.94 | 0.5 |
| 100× querySelector([data-id]) after innerHTML | 9.00 | 6.43 | 1.0 |
| 100× querySelector(.filters [href]) | 7.41 | 5.65 | 2.5 |

(Firefox clamps performance.now() to 1 ms steps; its numbers are coarse.)

## Correctness
- **Differential fuzzer** (see Context): 2,000 seeds on decision 1 alone, 3,000 on decisions 1-4
  (47 DOMParser differences, all the leading `&#9;` case fixed in decision 2), 4,000 on the
  build with every decision and 4,000 more on the final build (seeds 5000-8999): no
  difference. About 19% of the generated fragment parses take the fast path (~1,600 per 300
  seeds), so ~25,000 fast-path parses were compared against the general parser, in 13
  contexts, connected and disconnected, with mutation records.
- **WPT** `html/syntax/parsing`, `domparsing`, `dom/nodes`, `dom/ranges`, `css/selectors`,
  `html/semantics/forms/constraints`, `html/semantics/forms/the-input-element`,
  `css/css-fonts/variations` (1,959 tests), base vs final, both with `--binary` and
  `--webdriver-binary` pointing at the copy under test (mach defaults `--webdriver-binary` to the
  worktree's `target/release/servoshell` even when `--binary` is given): same unexpected set except
  `html5lib_write.html?file=webkit01` (base) / `?file=tests15` (final) crashing and
  `css3-selectors-lang-008` crashing and `moveBefore-range-iframe-crash` timing out on the
  base run only; none of them reproduced in 4 reruns of each binary (document.write and
  selector tests that the changes do not reach). `show-picker-does-not-focus.html` was
  unexpectedly OK on the final run.
- **E2E** on the final binary (`FERRATE_PORT_OFFSET=1500`): `test_find` 14/14,
  `test_extensions` 55/55, `test_freeze` 5/5, `test_tab_unload` 4/4, `test_youtube` 2/2.

## Cold start and blank tab
`bench.run_once` (cold start to first load, blank-tab footprint after 10 s), 10 interleaved
pairs, load 3-6:

| Build | Cold start median (range) | Blank footprint median (range) |
|---|---|---|
| base built in this worktree (`c28d6a1db36`) | 183 ms (164-555) | 198.3 MB (187.0-203.7) |
| `agent/dom3` (`7556bdbfb65`) | 184 ms (152-426) | 196.8 MB (187.7-204.2) |

Unchanged within noise. Per-feature costs: no new field in Node or Element (the Bloom filter
uses existing padding); one `usize` per document (elements connected since the last restyle)
and one per restyle request; one hash map entry per distinct font instance per script thread;
the fast path's code (~550 lines) and, per parse, two vectors of operations and attributes
that live until the nodes are built.

## Tried, did not help / not done
- **Measuring under this load.** Most of the session ran at load 60-225. Even interleaved, whole
  Speedometer rounds swung by 2× (Firefox scored 11.6-46.2 within one hour). The base binary
  copied from `servo/target` and the same commit built in this worktree (`basewt`) differed by
  -30% to +18% on the same suites from session to session, so `basewt` is the reference above.
  Three times a 5-6-suite A/B of non-target suites pointed at a regression of the branch
  (+8-16%); a fourth in a quieter hour showed the opposite (-14%), the same binary with every
  change switched off measured the same as with them on, and the build with only decision 1
  (which these suites do not reach) moved with the branch. An experimental build without the
  Bloom filter check (the one change on a hot path of every suite, style's attribute lookups)
  measured slower than the branch, not faster (50.0 vs 44.3 ms on those six suites). I
  concluded noise; the lead should re-check these suites on a quiet machine.
- **Template contexts** (`template.innerHTML`, Lit, Perf-Dashboard) are not taken: they run once
  per page, and Lit's markup has comment markers and `$lit$` attribute names anyway.
- **Element bodies of the jQuery profile that remain**: per-node reflector creation (wrap 17% of
  innerHTML, mostly the GC that tenured allocation triggers: 13%) and Text nodes for the
  templates' indentation (18% of innerHTML). Not addressed; see ADR-0019 on reflectors.
- **Speeding up `EventTarget::type_id`** (3.6% self in jQuery): it is already a jump table on the
  prototype id stored in the Rust struct; the samples are the first touch of each node.
- **A faster `querySelector` traversal**: with the Bloom filter the attribute check is no longer
  the cost; Stylo's generic `query_selector` walk (~6 ns per element vs Firefox's ~2) is. Not
  attempted.

## Remaining gaps
- **TipTap 2.96×, jQuery 2.72×, ES6-Webpack-Complex-DOM 2.69×, ES5 2.38× Firefox** (sessions 2+3).
  innerHTML now spends its time in node creation (reflectors and the GC they cause), input
  element construction and `replace_all` removing the old list (unbind of 600 nodes, input
  validation on radio-free paths is gone but form-control unregistering remains).
- **TipTap**: 38% of its script thread is box tree construction (inline formatting contexts
  rebuilt and text reshaped with HarfBuzz, emoji/script property lookups per character) after
  edits; incremental inline box tree construction and shaped-text reuse would be the next step.
- **Style pool for big restyles**: the script thread is still not a pool member; the estimate
  only keeps small restyles off the pool.
- From ADR-0019 and still open: per-paint stacking context and display list rebuilds, the
  whole-tree lazy containing-block pass (fragments have no parent pointers, so an
  ancestors-only pass needs them), SVG icon serialization, and a quiet machine for a
  Firefox ratio with tight error bars.
