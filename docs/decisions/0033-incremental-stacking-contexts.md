# ADR-0033: Stacking context tree built in place; opacity through property bindings

Status: accepted (2026-11-24). Branch `agent/sct` (base `c5712394ef9`), merged into `ferrate`.

## Context
ADR-0027 left the stacking context tree (SCT) rebuilt for the whole document after any relayout
(about a third of a Complex-DOM step's script time), paint bounds recomputed for the whole tree,
no retained display list, and no property-only path for opacity or transform.

Profile of the TodoMVC-Preact-Complex-DOM add/complete/delete loop (15 s `sample`, script thread
busy throughout, base `c5712394ef9`): SCT 1816 samples (29%), display list 1598 (26%), style 662,
box tree 567, fragment layout 293. The page has 6,627 elements, of which 1,762 are positioned,
1,517 clip their overflow and 306 are transformed, so subtrees without stacking contexts, clips
or spatial nodes are rare: a partial rebuild has to handle all of them.

## Decision 1: build the SCT in place, reusing unchanged subtrees (`4be890a371b`)
- The tree is no longer replaced after a relayout but rebuilt in place
  (`StackingContextTree::rebuild`). Stacking context children are `Rc<StackingContext>`.
- Every tagged box fragment whose subtree has at least two fragments records what building it
  produced (`display_list/stacking_context_reuse.rs`): the stacking contexts it added to its
  parent, and its inputs from outside the subtree: the three containing blocks, the parent
  info (text decorations, 3D context, perspective node, container timing roots), its own rect
  and style.
- When a later build reaches the same `Arc<BoxFragment>` with equal inputs, the recorded stacking
  contexts are added again and the subtree is not visited. Its fragments keep their cumulative
  rects, spatial node ids, generated clip ids and paint bounds.
- Why reuse is sound: layout never changes the children of an existing fragment; it only puts
  reused fragments into new parents (which also moves their origin, part of the key). What can
  change below a reused fragment in place:
  - Styles. The damage traversal records every element with damage and all its flat tree
    ancestors (above the dirty root too). A record is not reused once its root's node was
    dirty after the record was made.
  - The fragment an absolutely positioned placeholder points to, when the containing block is
    outside the subtree (it relays out the hoisted box). Checked by pointer and rect; a
    placeholder whose containing block is inside the subtree is dropped from the record.
  - The root scroll node's content rect, for sticky frames. Checked.
- Ids stay valid because the scroll tree and clip store only grow while the tree lives. Nodes
  and clips equal to an existing one (same parent, same contents) get the existing id, so a
  subtree rebuilt around unchanged descendants gives them the same containing block ids.
- A scroll container that gets a new scroll node hands its offset over; the old node becomes an
  identity reference frame, so no two nodes share an `ExternalScrollId`.
- Garbage: once the scroll tree, the clip store or the records have grown to twice their size
  when the tree was new, the next build makes a new tree.
- Paint bounds stay cached for the tree's lifetime; a fragment that is visited drops its value.
- Kill switch: `layout_incremental_stacking_context_tree_enabled`.
- Test mode `layout_incremental_stacking_context_tree_verify`: after each in-place build, build a
  new tree, compare both by value (every stacking context, the scroll node and clip chains they
  point to, and the data on every fragment) and the cached paint bounds; panic on a difference;
  then restore the fragments' data so the in-place tree keeps living.

## Decision 2: opacity through WebRender property bindings (`ed706e634f9`)
- In the damage traversal, before the style is repaired: an element whose new style, with its
  old opacity put back, gives no restyle damage against the old style, whose old and new opacity
  are strictly between 0 and 1, and which has no pseudo-element boxes, changed only its opacity.
- The first such change builds a display list as before and binds the element's opacity from
  then on (key: its display list fragment id).
- When a reflow's only damage is repaint and every restyled element is a bound opacity change,
  layout sends `PaintMessage::UpdateOpacities` instead of a display list. Paint keeps the values
  per pipeline until that pipeline's next display list, adds them to its dynamic properties and
  renders a frame.
- Kill switch: `layout_opacity_property_binding_enabled`.

## Not done
- Transform fast path. Needs: the reference frame transform updated in layout's and Paint's
  scroll trees, no culling below bound frames, and scrollable overflow updates of ancestor
  scroll containers and the root.
- Retained display list. The display list is now the largest post-layout cost. Spatial node and
  store clip ids are now stable across builds, which a per-stacking-context item cache would
  need; clips made during the traversal still get counter ids.

## Decision 3: hash reference frame transforms (`cbd355d0ddc`)
Reference frames are looked up for sharing by parent, origin, query origin and transform. Without
the transform in the hash, elements animating a transform around one origin all landed in one
bucket, and the lookup became O(n).

## Results
A/B against the branch's own base `c5712394ef9`. The `ferrate` merges of ADR-0032 and ADR-0035 are
not included.
- **Complex-DOM microbenchmark** (9 interleaved rounds, load 9–23):

  | Case | Base | Branch |
  |---|---|---|
  | Relayout one | 3.63 ms | 2.95 ms |
  | Add 100 | 4.29 ms | 4.08 ms |
  | Complete 100 | 3.87 ms | 3.06 ms |
  | Delete 100 | 2.65 ms | 1.81 ms |

  The stacking context tree's share of the add/complete/delete loop fell from 1816 to 1090 samples.
- **Speedometer 3.1:** no measurable change.
  - Complex-DOM subset 30.92 → 31.45 ms (n=5); full run 42.84 → 43.10 ms (n=2).
  - Why: each iteration loads a new page, so it pays for one full build plus three in-place builds.
    - A full build costs about 1.8× base because of the recording.
    - An in-place build costs about 0.78× of a full build.
- **Cold start** 255 → 241 ms. **Blank-tab footprint** 192.9 → 194.9 MB.

## Lead's merge decision (2026-11-24)
- Merged with both prefs on.
  - The win is on long-lived, interactive pages, which is how browsers are actually used.
  - Speedometer is unaffected.
- On the merged `ferrate` (with ADR-0032 and ADR-0035), under the benchmark lock:
  - Speedometer 26.3 and 26.1.
  - Full MotionMark 887 and 2423: both completed, and one run was low. Per-test details were not
    captured.
  - e2e regression tests pass.
- Kill switches: `layout_incremental_stacking_context_tree_enabled` and
  `layout_opacity_property_binding_enabled`.
- Follow-up:
  - Cut the recording cost, e.g. record only subtrees that survived a build.
  - Add a transform fast path.
  - Retained display lists.
