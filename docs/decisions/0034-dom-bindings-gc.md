# ADR-0034: DOM bindings and GC scheduling (round 5)

Status: accepted (2026-11-24). Branch `agent/dom5` (base `c5712394ef9`), merged into `ferrate`.

## Context
After ADR-0026, 0027 and 0028, Speedometer 3.1 scored 25.1 against Firefox's 48.6. The
DOM-construction suites took 2–3× Firefox's sync time:

| Suite | Ferrate | Firefox |
|---|---|---|
| jQuery | 170 ms | 63 ms |
| ES5 | 55 ms | 20 ms |
| TipTap | 74 ms | 30 ms |

The machine was shared with five agents (load 3–250), so every number carries its load.

## What the profiles showed (script thread, measured steps)
- **jQuery, GC:** major GC is 12.4% of the steps. The trigger is TOO_MUCH_MALLOC; each GC is
  about 10 ms of marking plus about 20 ms of sweeping DOM finalizers.
- **jQuery, `wrap_object`:** its 10–15% was mostly that GC, which a tenured allocation happened
  to trigger. Reflector creation itself is about 4%.
- **jQuery, inputs:** `HTMLInputElement::attribute_mutated` is 7%. Each parsed `type` ran the
  type-change steps and validation, and each `value` set the text. The parser's reset then redid
  all of it.
- **ES5:** DOMParser is 44%. The empty-document parse is 8%, of which 2.2% was a warning sent to
  the constellation on every call.
- **TipTap:** 51% is layout run by `getBoundingClientRect` (box tree rebuild, shaping). That is
  layout's workstream.

## Decisions
1. **Idle-time major GC** (`bc50a7d7e2a`, `735cd65936c`, `f6c5c6b7ab8`), following Gecko's
   CCGCScheduler.
   - It runs when all of these hold: the script thread is about to block, it has no pending
     event, no timer is due within 4 ms, and it has a visible document.
   - It collects in either of two cases:
     - the heap grew by 50% (at least 4 MiB) since the last major GC, while it was below 64 MiB;
     - `JS::WantEagerMajorGC` reports a zone near its trigger.
   - It runs at most every 50 ms.
   - Visible documents are reported active (`js::NotifyAnimationActivity`) first, so an idle GC
     does not discard their JIT code.
   - Prefs: `js_mem_gc_idle_enabled`, `js_mem_gc_idle_growth_max_heap_mb`.
2. **Parser-created inputs defer value updates to their reset** (`a6ec8f13459`), like Gecko's
   `DoneCreatingElement`. A differential page with 1800 random inputs gave identical state on
   base and on the new build.
3. **`Rope::new` keeps single-line strings** (`e55eb985d13`).
4. **No warning for the PageSource load of string-parsed documents** (`c7cf452a0bb`).
5. **Nonce post-connection steps run only for elements with a nonce attribute** (`9121f2a4ee2`).

No GC parameter was changed. The idle GC only decides when a full GC runs.

## Benchmarks
- **Speedometer 3.1, full** (3 interleaved rounds, load 3–4):
  - Score 24.7 → 25.4.
  - Geomean of suite medians 40.68 → 39.33 ms.
  - By suite: ES5 ×0.90, Vue ×0.90, NewsSite-Next ×0.92, jQuery ×0.92, Perf-Dashboard ×0.94.
- **Target-suite subset** (6 rounds, load 5–7):

  | Suite | Base | New |
  |---|---|---|
  | jQuery | 193.4 ms | 182.7 ms |
  | ES5 | 59.4 ms | 55.1 ms |

  Both were faster in 6 of 6 rounds. TipTap and the Complex-DOM suites moved within ±2%.
- **JetStream 2.2:** no consistent difference. One low round was unexplained and is to be
  re-measured.
- **Cold start, blank-tab footprint, 20-tab footprint and CPU:** within noise.
- **Target not met:** jQuery is still about 2.9× Firefox's sync time, and ES5 about 2.4×.

## Correctness
- WPT (2529 tests): the unexpected set is the same as base after reruns. Suites run:
  - dom/, html/dom, html/syntax;
  - html/semantics/forms;
  - domparsing.

  The final commit (the visible-document gate) was not re-run.
- Unit tests 47/47.
- e2e tests pass on the branch, and again after the lead's merge (9 tests).

## Rejected / not done
- **Lazy reflectors** (Gecko's wrapper cache). Every reflector access would have to create the
  object lazily, and that can GC in places that now assume it cannot. The measured gain is about
  4% of jQuery.
- **Building DOMParser's empty document without the general parser.** The saving is about 4–6% of
  ES5, but it is entangled with readiness and load-event semantics.

## Remaining gaps
- **jQuery and ES5:** the per-node cost is spread over insert/remove (17%), rooting (about 5%),
  and element and Text creation. No single hotspot is left.
- **Sweep cost:** finalizing DOM objects is about two thirds of every GC. Freeing DOM without GC
  needs a different ownership model.
- **TipTap:** layout.
