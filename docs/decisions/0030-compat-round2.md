# ADR-0030: Compatibility round 2

Status: accepted (2026-11-24). Branch `agent/compat2`.

## Context
The 2026-11-21 run of `bench/compat.py` (Tranco top-100, screenshots against Firefox) had 75%
of the sites usable. Many engine changes landed after it. This round re-measured, collected
the console errors of all 100 sites plus 11 sites popular in Taiwan, grouped the broken and
degraded sites by cause, and fixed the causes shared by the most sites.

## Findings
Baseline on `b483f82b9c7`: 69 ok, 9 degraded, 20 broken, 2 Firefox-failed: **79.6%** usable.

1. **Screenshots never became ready on 8 sites** (cloudflare, github, vimeo, mozilla, bit.ly,
   shopify, brave, roku). This was a regression from ADR-0029. A flex item's inline `<svg>` is
   laid out at two sizes in one pass (measured, then placed), so it gets two rasterizations of
   the same serialization. The image cache treated the element's previous raster as stale and
   evicted it whenever a newer one finished. The two sizes evicted each other on every frame:
   cloudflare.com ran resvg ~100 times a second while idle and never settled.
2. **Missing DOM APIs, by number of sites whose console showed the error:**
   - `:has()` in `querySelector`/`matches`/`closest` threw `SyntaxError`: adobe, cnn,
     creativecommons, microsoft (jQuery). Stylo had `:has()` behind a pref that was off.
   - `indexedDB` missing: vimeo, vk.com, vk.ru, reg.ru, tiktok. Not changed (see gaps).
   - `Element.animate()`/`getAnimations()` missing: stripe (showed its "Unexpected error"
     page), shopify, reddit, brave. Web Animations was a disabled skeleton.
   - `document.fonts.load/add` and `FontFace`: vk.com, vk.ru, w3.org, bit.ly. Implemented, but
     behind `dom_fontface_enabled=false`.
   - `document.adoptedStyleSheets`: adobe (global navigation failed to load), comcast, meraki.
     Implemented, but behind `dom_adoptedstylesheet_enabled=false`.
   - `SVGGeometryElement.getTotalLength()`: ui.com showed "This page couldn't load".
   - `Element.checkVisibility()`: Microsoft's video player (outlook.com's landing page).
3. **CSS never reached inline SVG.** The UA sheet had `svg > * { display: none }`, so SVG
   content below the first level was never styled. The serialization handed to resvg also
   carried no computed style. CSS-coloured icons (`fill: currentColor`, class rules) therefore
   painted black, and CSS-sized strokes were ignored. This affected most sites with icon SVGs,
   for example the black spinner on spectrum.net.

## Decision
- **SVG raster eviction** (`net/image_cache.rs`): only a raster of an *older serialization* of
  the element is dropped. Other sizes of the current one stay.
- **Prefs on by default:** `dom_fontface_enabled`, `dom_adoptedstylesheet_enabled`,
  `dom_web_animations_enabled`, and a new `layout_css_has_selector_enabled` mapped to Stylo's
  `layout.css.has-selector.enabled`. WPT already runs the first three enabled.
- **`:has()` invalidation** (Servo had none): matching leaves selector flags on anchors and on
  the elements it searched. Attribute, state and child-list changes walk the changed element's
  ancestors (and up to 32 previous siblings where flags say the search went sideways) and
  restyle the anchors they find. A subject anchor gets `RESTYLE_SELF`; a non-subject anchor gets
  its parent's subtree restyled. There is no work until a `:has()` has matched.
- **Web Animations timing model** (`animation.rs`): play/pause as pending tasks committed at
  the next rendering update; current/start time; playback rate; finish/cancel/reverse;
  `ready`/`finished` promises; finish notification in a microtask; `finish`/`cancel` events;
  `Element.animate()` timing options and `id`; `Element.getAnimations({subtree})`;
  `Document.getAnimations()`. A timer asks for a rendering update when an animation is due to
  end, so `finished` resolves even when nothing else renders.
- **Inline SVG styling:** the `svg > *` rule is gone. The never-rendered containers (`defs`,
  `symbol`, gradients, `clipPath`, `mask`, `marker`, `pattern`) are `display: none` instead, so
  they stay non-focusable. The serialization is now written by `StyledSvgSerialize`, which puts
  computed `fill*`, `stroke*`, `visibility`, `font-style`/`font-weight` into each element's
  `style` where they differ from the parent, and `color`/`font-family`/`font-size` on the root.
  Presentation attributes still win over inheritance, as in the cascade. It also writes
  `opacity` and `display:none`, and turns paint-server URLs back into `url(#id)`. `<use>`
  targets in other `<svg>`s are appended without cloning the tree.
- `Element.checkVisibility()`; `getTotalLength()`/`getPointAtLength()` for all basic shapes and
  paths, measured with `kurbo` (already a workspace dependency).

Rejected:
- Enabling IndexedDB. Object stores work, but `IDBIndex.get/getAll/count` are missing, so
  sites that detect `indexedDB` and then use indexes would break where they now degrade
  gracefully.
- Applying `animate()` keyframes to style. That needs script-driven entries in Stylo's
  `ElementAnimationSet` (a Stylo change). Animations keep their timing, promises and events,
  but the element stays at its base style.
- Full Gecko-style relative-selector invalidation maps. The flag walk is far smaller, and it
  passes `has-complexity.html` (25,000 appended children) in linear time.

## Results
- compat.py: 69 ok / 9 degraded / 20 broken / 2 Firefox-failed (79.6%) → 78 / 9 / 11 / 2 (88.8%). Measured at high machine load. Merged into `ferrate`; the lead's 8 e2e regression tests pass after the merge.
- WPT, against a baseline binary at the base commit:
  - `css/selectors`: 1,460 subtests now pass.
  - `svg`, `css-animations`, `css-transitions`, `web-animations`: 560 subtests now pass.
  - `checkVisibility`: 15 subtests now pass; `svg`/`cssom-view` idlharness: 27.
  - Expectations are updated for every result that changed against the baseline.
- New tests:
  - `net` unit test `test_svg_rasterization_keeps_other_sizes_of_same_serialization` (fails
    without the fix);
  - `_mozilla/svg/geometry-length.html`;
  - `_mozilla/svg/inline-svg-css.html` (reftest).

## Consequences and gaps
- Changed WPT results that are not real losses:
  - 51 `css/selectors/invalidation/{not,is}-pseudo-containing-complex-in-has.html` subtests
    passed only because the whole rule was dropped before. Their remaining failures are
    complex selectors inside `:is()`/`:not()` inside `:has()`, which the flag walk does not
    reach.
  - `non-scaling-stroke-006`, `non-scaling-stroke-outer-svg-transform`: CSS now applies,
    but `vector-effect` is Gecko-only in Stylo.
  - `text-font-face-load-image` and two `gradient-on-*-after-font-size-change` reftests: inline
    SVG text now gets its CSS font, but resvg cannot use web fonts.
  - CSS-animation tests that call `getAnimations()[0]` now time out instead of failing, because
    CSS animations are not exposed as `CSSAnimation` objects.
- CSS changes that do not mutate the SVG subtree (`:hover` colour on an icon) do not
  re-serialize it yet.
- `stop-color`/`stop-opacity` are Gecko-only in Stylo, so gradient stops styled by CSS stay
  unstyled.
- SVG descendants are now styled. That costs style work on large SVGs (MotionMark Suits).
  Not measured on this shared machine.
- `RELATIVE_SELECTORS_MATCHED` is process-wide.

## Third-party code
None ported. `kurbo` (MIT/Apache-2.0) was already in the tree.
