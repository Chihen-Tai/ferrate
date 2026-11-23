# ADR-0028: Restyle invalidation after DOM changes (replaced content, style sharing)

Status: accepted (2026-11-23). Branch `agent/style4` (base `d0422403be0`), merged into `ferrate`.

## Context
ADR-0026 measured TodoMVC-Preact-Complex-DOM restyling ~404 existing elements in the add and
delete steps (2.1–2.9 ms, 0 style-sharing hits) and suspected `Element::children_changed`
dirtying later siblings under `HAS_SLOW_SELECTOR_LATER_SIBLINGS`.

## Findings
- **The hypothesis was wrong.** Per-call logging showed selector flags 0 on every parent in
  `children_changed` for:
  - preact-complex, react-complex, angular-complex and lit-complex;
  - vue and backbone.

  Only svelte-complex's `<body>` had slow-selector flags (2 calls).
- **The ~403 elements were the page's static inline `<svg>` icons.** Two events marked each one with
  `NodeDamage::Other`, which means `RESTYLE_SELF` plus reconstruct:
  1. script serializing the svg for layout;
  2. the serialized image finishing its load (`LayoutImageDestination::BoxTreeConstruction`).

  Neither event changes style. Each one costs 403 full matches (2.1–2.5 ms), twice per page load,
  and the second lands inside a timed step.
- **Why style sharing missed:** the icons are cousins whose parents were not restyled in that
  traversal. Stylo only shares across cousins whose parents were matched or shared in the same
  traversal (`safe_for_cousin_sharing`); Gecko behaves the same way.
  - New subtrees do share: in the add step, 413 of 517 elements shared.
  - Scattered existing elements that really change (li, label, checkbox in the complete step) are
    matched one by one, by design.

## Decision
- `NodeDamage::Box` (`939ab36bedc`) rebuilds the element's box without a restyle hint.
- It is used for:
  - layout image loads;
  - svg serialization;
  - svg rasterization completion;
  - svg serialization invalidation.
- When merging with ADR-0029's svg changes, the lead also switched to `Box` the svg descendant
  `subtree_mutated` and `<svg>` `attribute_mutated` dirtying:
  - width and height still get `RESTYLE_SELF` through presentational hints;
  - a screenshot check confirmed that fill and width changes repaint.
- Stylo already traverses elements that carry only damage.
- Result for those traversals: 403 matched in 2.1–2.5 ms → 0 styled in 0.06–0.15 ms.

## Benchmarks
- **Speedometer subset** (8 interleaved rounds, load 4.6–6.0):
  - score 23.4 → 25.1 (box higher in 8/8 rounds);
  - geomean 43.11 → 39.75 ms (−7.8%).

  | Suite | Before (ms) | After (ms) |
  |---|---|---|
  | Preact-Complex | 23.4 | 20.2 |
  | Svelte-Complex | 22.3 | 19.0 |
  | React-Complex | 39.4 | 35.9 |
  | Lit-Complex | 29.4 | 26.2 |
  | ES6-Webpack-Complex | 81.1 | 75.0 |
  | Angular-Complex | 40.9 | 39.1 |

  NewsSite-Next and NewsSite-Nuxt are unchanged.
- **Cold start:** 220 → 220 ms.
- **JetStream:** 354.8 → 348.5 (10 runs each over two sessions, −1.8%). The two sessions disagreed
  on the direction.

## Correctness
- WPT (1727 tests): same unexpected results as base. Suites run:
  - css/selectors, css/css-cascade, dom/nodes;
  - the-img-element, svg/embedded, svg/struct.
- Unit tests: 47/47.
- e2e: pass on the agent's branch and again after the lead's merge.
- Screenshots of the preact-complex page are pixel-identical to base.

## Not done
- `children_changed` slow-selector handling (in the style of Gecko's `RestyleForInsertOrChange`):
  not measurable on Speedometer.
- Checkbox checkedness: the UA rule `input[type=checkbox]:checked::before` restyles the input
  anyway, so switching it to `Box` would not help.
- The 403 svg boxes are still reconstructed twice per page load; that is a layout cost.

No code was ported from Gecko or Chromium.
