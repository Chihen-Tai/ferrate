# ADR-0029: Inline SVG mutation (MotionMark Suits hang)

Status: accepted (2026-11-23). Merged from branch `agent/svg` in `b1bf0d6612b`.

## Context
MotionMark hung in its Suits test (ADR-0025, gap 1). Servo paints inline `<svg>` by serializing
the subtree to XML. The image cache then parses that XML (usvg) and rasterizes it (resvg) on its
thread pool.

## Findings
1. **85% of a 2 s Suits frame was spent in `RootCollection::unroot`.** The serializer roots a
   parent's N children and only then drops the parent's root. `swap_remove` moved the newest root
   to the bottom of the stack, so every later unroot scanned the whole stack. Each serialization
   was therefore O(N²).
2. **Descendant changes were never painted.** Only changes to the `<svg>` itself or to its direct
   children invalidated the serialization, so Suits was not really animating. Each invalidation
   also evicted the image before the new one was ready, so a changing SVG went blank until it
   reloaded.
3. **Text vanished from any re-parsed SVG.** `SvgFontResolver` cached fontdb face IDs across
   parses, but each parse gets a fresh database.
4. **About one full MotionMark run in three crashed.** `AttributeStorage::ensure_dom` held a
   `borrow_mut` across `Attr::new`; a GC that traced the element panicked.

## Decision
- `unroot` preserves root order.
- Attribute and children changes on SVG descendants mark the enclosing `<svg>` elements dirty.
- Each element keeps its previous serialization (script side) and its newest finished raster
  (image cache, `RasterizationResult::PendingWithPrevious`) until the replacements are ready.
- Work per frame is bounded: an element is serialized again only when its current serialization
  has loaded and none of its rasterizations is pending.
- The serialized XML goes straight to the image cache, with no data: URL in between.
- An `<svg>` without `<use>` is serialized in place, without cloning. This supersedes `agent/sp4`
  `29653eb0cc2`; the merge kept the svg branch's `svgsvgelement.rs`.
- The font resolver and the `ensure_dom` borrow are fixed (findings 3 and 4).

Rejected for now: rendering SVG shapes directly to WebRender display items, as Gecko and Chromium
do. It is a far larger change and is not needed to remove the performance cliff.

## Results
- **Suits-like page** (24,000 paths, each with its own gradient, all mutated every frame): a frame
  took 2050–2130 ms before. Now frames take 30–40 ms, plus one 280–320 ms serialization frame per
  pipeline turn.
- **Full MotionMark:**
  - Suits hangs: 0 in 9 valid runs on the fixed builds, against 2 in 4 on the baseline.
  - Completed scores: 2108–2677. Both builds show the existing canvas and pacing collapses.
- **WPT `svg/`:** 10 more passes. One tentative test now fails; it had passed only because neither
  the test page nor the reference applied CSS.
- **Static SVG:** pixel-identical to the baseline in the visual check.
- **Lead re-run after the merge:** these e2e tests pass: `test_click_after_load`, `test_find`,
  `test_m4_content`, `test_background_images`, `test_privacy_m4`, `test_extensions`,
  `test_youtube`.

## Consequences and gaps
- For large SVGs, the rAF rate is decoupled from the visual update rate, so MotionMark's Suits
  score overstates visual throughput. Frame backpressure from the image pipeline is future work.
- Serialization is still O(subtree) on the script thread, once per pipeline turn (about 200 ms at
  24,000 elements).
- These changes still do not invalidate the SVG:
  - `<use>` references into another `<svg>`;
  - non-SVG content inside `foreignObject`;
  - stylesheet changes. CSS is not applied to inline SVG at all.
- Still unverified, because the machine was shared and disturbed while measuring:
  - five consecutive full MotionMark runs;
  - Speedometer and JetStream with no regression above 3%. Only 1–2 valid pairs were collected:
    Speedometer 19.1 and 22.4 vs 22.4 on the baseline; JetStream 306 vs 301.

## Third-party code
None.
