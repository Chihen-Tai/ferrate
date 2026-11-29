# ADR-0042: Inline SVG invalidation on style changes

Status: accepted (2026-11-30). Branch `agent/cf`, commit `cb6521c20d4`. Follows ADR-0039.

## Context
Inline <svg> is painted by resvg from a serialization of its subtree with computed styles
written in (ADR-0039). Only DOM mutations asked for a new serialization, and CSS animations on
SVG content were canceled because that content has no layout boxes. Turnstile's check mark,
hover-coloured icons, theme switches and animated icons all stayed stale.

## Decision
- Layout treats a box-less element inside an inline <svg> with a box as rendered (unless it or
  an ancestor is display:none), so animations/transitions on SVG content run.
- Layout's damage propagation queues the <svg> for serialization when any descendant's
  restyle damage is non-empty (covers class/state/sheet changes, :hover on the svg or an
  ancestor, inherited color, every animation tick). The <svg>'s own changes are ignored.
- Script serializes at most one generation per <svg> at a time: if the current one is still
  decoding or rasterizing, it sets needs_serialization and the next box rebuild asks again.
  Unchanged output does not dirty the box. A serialization equal to the previous URL is
  reloaded (the image cache had dropped its vector image).
- Screenshot readiness ignores pending loads of an <svg> whose subtree still animates.

## Results
- Tests: `_mozilla/svg/inline-svg-{descendant-class-change,ancestor-color-change,
  css-animation-end,descendant-mutation}.html` pass (the first three fail or time out on the
  base build). WPT svg/painting, svg/styling, css-animations, css-transitions (695 tests): no
  regression against the base build; `svg/styling/render/opacity-text-decoration.html` now passes.
- Layout time on github.com/servo/servo and the youtube.com home page is unchanged within noise
  (machine load 6–32 during the runs). A stroke-dashoffset animation holds ~60 fps.
- Turnstile's success badge shows its check mark (documented test sitekey, local page).

## Not covered
- Per-shape `:hover` (hit testing only reaches the outer <svg>).
- Styles inside <defs> (e.g. animated gradient stops): Stylo does not style display:none subtrees.
- CSS `transform` on SVG content is not serialized; such an animation serializes each frame to
  an unchanged result.
