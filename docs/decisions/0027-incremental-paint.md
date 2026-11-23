# ADR-0027: Display list culling (incremental paint, step 1)

Status: accepted (2026-11-23). Branch `agent/paint4` (base `d0422403be0`), merged into `ferrate`.

## Context
ADR-0026 found that the rendering part of a Speedometer step takes 2.5–4× Firefox's time. The
stacking context tree and the display list are rebuilt for the whole document every frame.

Profiles of the 7,141-element microbenchmark:
- Repainting one element: display list construction is 93% of the reflow.
- A relayout frame: the stacking context tree is 24% of the script thread and the display list
  28%.

## Decision
Content far outside the viewport is left out of the display list. The idea is Gecko's display
port; no code was copied.

**Cull area**
- The viewport, inflated by one viewport (`max(width, height)`).
- Mapped into scroll frames, where it is intersected with their clip inflated by the same margin.
- Mapped through 2D reference frames by the inverse transform.
- Never culled: content under sticky frames, under 3D/perspective frames, or inside stacking
  contexts with filters.

**What is skipped:** a fragment subtree, a line box, a float or a positioned stacking container,
when its paint bounds miss the cull area. Empty fragments that touch the area are kept
(`5587406f6a7`).

**Paint bounds**
- The border box (or line box), plus ink overflow: box-shadow, outline, border-image outset,
  text-shadow, glyph overhang, underline offset.
- Plus in-flow descendants in the same coordinate space. A scroll container contributes only its
  own box.
- Cached per stacking context tree generation. Geometry only changes in layout, which always
  rebuilds the tree.
- Not computed when the fragment's own rectangle is visible.

**Restyles that keep boxes:** they record the new style's ink overflow, and all bounds are
inflated by it until the next tree is built.

**Scrolling**
- When the combined scroll offset of all scroll frames moves by more than half the margin, from
  Paint or from script, layout requests a new display list.
- Script scroll offsets are applied before the display list is built, and are still sent to Paint
  after it.

**Kill switch:** pref `layout_display_list_culling_enabled`.

Tried and dropped: caching `stacking_context_type` per generation. It was not faster (n=6).

## Results
- Microbenchmark (n=5), culling off → on:

  | Case | Off | On |
  |---|---|---|
  | Repaint one | 0.60 ms | 0.36 ms |
  | Relayout one | 0.86 ms | 0.67 ms |
  | Add 100 | 2.84 ms | 2.17 ms |
  | Complete 100 | 1.88 ms | 1.33 ms |
  | Delete 100 | 1.40 ms | 1.05 ms |

- Speedometer 3.1, 5 interleaved rounds; all rounds faster in both comparisons:
  - Against `d0422403be0`: geomean 41.25 → 40.30 ms.
  - On top of `e122b1abbc4`, which includes ADR-0028 and ADR-0029 (same binary, pref off/on):
    39.77 → 39.18 ms.
  - TipTap −11 to −14%; Complex-DOM async −3 to −10%.
- No regression in cold start (234 vs 234 ms), footprint, or MotionMark Multiply, Leaves and
  Design.

## Correctness
- WPT, 4,806 tests, no new unexpected results. Suites run:
  - CSS: backgrounds, borders, transforms, overflow, position, color, text-decor, cssom-view;
  - CSS2 z-index;
  - paint-timing, LCP, element-timing;
  - mozilla incremental-layout.
- `fcp-out-of-bounds-translate.html` now passes.
- Screenshots with culling on and off are identical on a synthetic page covering:
  - far shadows, outlines and text-shadows;
  - negative margins;
  - sticky and fixed positioning;
  - inner scrollers;
  - late restyles.
- On en.wikipedia, a culled rebuild changes glyph anti-aliasing slightly. The suspected cause is
  WebRender's opaque-backdrop selection; this was not verified. Nothing stale or missing was seen
  while scrolling.
- Lead re-run after the merge into `ferrate`: the 7 e2e regression tests pass, and dynamic inline
  SVG still repaints.

## Not done / limits
- The stacking context tree is still rebuilt for the whole document after any relayout. That is
  about 33% of a Complex-DOM step's script time. Partial rebuilds need clip store, scroll tree
  indices and flattened stacking containers to be handled.
- Paint bounds are recomputed for the whole tree after every relayout.
- No retained display list. There is also no property-only fast path for opacity and transform:
  Servo does not use WebRender property bindings for them.
- Scrolling faster than the script thread can rebuild shows empty areas, as with Gecko's
  checkerboarding.
- Culled iframes are not registered with Paint, so rect mapping for an iframe far off screen is
  unavailable until it comes near.
- Ink overflow of a text decoration is not tracked when it is declared on an ancestor whose
  `text-underline-offset` differs from the text's.

## Third-party code
None. Gecko's display port (`nsLayoutUtils::GetDisplayPort`) was used as a concept reference
only.
