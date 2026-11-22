# ADR-0016: JavaScript engine — SpiderMonkey with PGO, eager script parsing, non-blocking workers

Status: accepted (2026-11-21), branch `agent/js`

## Context
The spec asks for a JetStream 2 score at least Firefox's on the same machine. ADR-0012 measured
Ferrate 307.8 against Firefox 160 at 387.9 (79%). The largest losses were the code-load tests,
json-stringify/-parse, HashSet-wasm, regexp, splay and bomb-workers. Hypotheses carried over: mozjs
built without LTO/PGO, no delazification or bytecode cache, incremental GC off, JIT/GC options
that differ from Firefox.

Machine: 10-core Apple Silicon (4 P + 6 E cores), 24 GB, macOS 27, shared with two other perf
agents that build and run browser benchmarks at the same time. Load averages during this work were
3.5-23 (often 7-12); JetStream scores of every browser moved by up to 45% with the load (Firefox
326 at load 4.6, 170 at 11.4). Every comparison here is interleaved and repeated, with the load
recorded per run; single runs are not evidence.

Tools (scratch, not committed): a JetStream runner on top of `bench/browserbench.py` that takes
`?test=` subsets, `--pref` sets per configuration and records every subtest's First/Worst/Average
(or Startup/Runtime) and the browser's CPU seconds; a `sample` call-tree aggregator per thread
group; local micro-pages for wasm compile/instantiate latency and worker start-up bursts.

## Findings
- **How mozjs is built.** Servo downloads mozjs's prebuilt `libmozjs-aarch64-apple-darwin.tar.gz`
  (`mozjs_sys` 153.7.0, SpiderMonkey ESR 153): `-O3`, no PGO, no LTO. Firefox ships with PGO
  (+ThinLTO). Profiles of the code-load and JSON tests were 90+% SpiderMonkey C++ (the frontend's
  `TokenStream`/`GeneralParser<SyntaxParseHandler>`, `ParserAtomsTable::internChar16`,
  `QuoteJSONString`, `js::Stringify`, the JSON tokenizer), exactly where PGO pays most.
- **JIT options already match Firefox.** SpiderMonkey's own defaults are Firefox's (baseline 100,
  Ion 1500, blinterp 10, inlining 140, regexp warm-up 10; JIT hints on; wasm baseline + Ion with
  lazy tiering; off-thread Ion). Spectre JIT mitigations default to off in SpiderMonkey, as in
  Firefox's site-isolated content processes. `JS::Prefs` defaults come from the same
  `StaticPrefList.yaml`. Nothing to change.
- **GC options differ for a reason.** Incremental GC (`js_mem_gc_incremental_enabled`), per-zone
  GC and compacting are off in Servo. Incremental GC needs pre-write barriers on every `Dom<T>` /
  `MutNullableDom<T>` field (servo/servo#7621); per-zone GC is unsafe the same way because each
  global is its own zone and cross-zone DOM edges are invisible to SpiderMonkey. Both stay off.
  This is the cause of most of the remaining splay/cdjs "Worst" gap: every major GC is a full
  non-incremental pause that lands inside a timed iteration (it also explained a 39 ms
  richards-wasm "Startup" right after splay).
- **Script parsing.** Firefox compiles external scripts off the main thread and, up to 10 MB,
  parses them *fully* (`dom.script_loader.delazification.strategy` = 255): no function is parsed
  again on its first call. Servo parsed lazily, so every benchmark's first iteration paid
  delazification of all the code it touched.
- **Workers.** `new Worker()` blocked the creating thread until the new worker thread had spawned
  and created its SpiderMonkey runtime (it waited for the worker's `JSContext`, only needed to
  interrupt the worker on `terminate()`). A burst of 26 workers (bomb-workers starts 26 per
  iteration) took 20 ms with self-closing workers, 50-130 ms when the threads pile up, against
  10-15 ms in Firefox.
- **Wasm.** Compile times of the JetStream modules match Firefox (richards 0.9 vs ≤1 ms, HashSet
  5.5-7 vs 3-5 ms, tsf 2.3-2.6 vs 3 ms), and in a stand-alone harness Ferrate's wasm *runtime* was
  faster than Firefox's (richards 375 vs 430-520 ms, HashSet 215 vs 280 ms). The HashSet-wasm
  "loss" in ADR-0012 is the 1 ms granularity of JetStream's Startup score (`5000 / max(t, 1)`).
- **QoS.** Firefox's content main thread runs at priority 31 (default QoS), like Ferrate's script
  thread; nothing to change.

## Decisions (commits on `agent/js`)
1. **Parse external scripts eagerly** (`js_parse_external_scripts_eagerly`, default on). External
   classic and module scripts of up to 10 MB are compiled with
   `DelazificationOption::ParseEverythingEagerly`, Firefox's strategy. Inline scripts, `eval` and
   `new Function` stay lazy.
2. **`new Worker()` no longer waits for the worker's runtime.** The worker thread still sends its
   `ThreadSafeJSContext`; `WorkerJSContext` receives it on first use (`terminate()`, or tearing
   the owning global down), waiting only then if it has not arrived.
3. **SpiderMonkey is built from source with PGO on macOS.** `mach build` sets `MOZJS_FROM_SOURCE=1`
   and `MOZ_OPTIMIZE_FLAGS="-O3 -g0 -fprofile-use=support/macos/mozjs-pgo/mozjs.profdata …"` when
   the profile exists (and `MOZJS_ARCHIVE` is not set). `MOZ_OPTIMIZE_FLAGS` is read only by
   SpiderMonkey's configure, so no other C/C++ crate sees the profile. The profile (8.8 MB) was
   trained on an instrumented build running JetStream 2.2 and two Speedometer 3.1 iterations
   (Mozilla trains Firefox on web pages plus SunSpider/V8 benchmark pages);
   `support/macos/mozjs-pgo/generate.sh` regenerates it (instrumented archive with clang's
   profile runtime appended → instrumented servoshell → `train.py` → `llvm-profdata merge` →
   `cargo clean -p mozjs_sys`). `-g0` because the prebuilt archive is stripped too; with debug
   info the static library is 474 MB instead of 54 MB.

## Results
JetStream 2.2 on browserbench.org via `bench/browserbench.py` (bundled launch, 1400×860), Firefox
160 in the same session, 5 interleaved rounds (base, `agent/js`, Firefox), load 6.3-23:

| | base (`ferrate` 3713a2abc1b) | `agent/js` (3 commits) | Firefox 160 |
|---|---|---|---|
| JetStream median | 184.9 | **230.3** | 256.4 |
| JetStream mean | 185.6 | **248.6** | 251.6 |
| per round | 185 / 215 / 163 / 170 / 195 | 199 / 218 / 230 / 281 / 314 | 295 / 170 / 256 / 230 / 308 |
| browser CPU per run, median | 124.5 s | 99.8 s | 119.1 s |

`agent/js` ÷ Firefox per round: 0.67, 1.29, 0.90, 1.23, 1.02 (geomean 0.98). A second set two
days later with the rebuilt branch head (29b425fc86f), 3 rounds, load 5.0-12.5: base 225 / 264 /
267 (median 264), `agent/js` 290 / 291 / 205 (median 290), Firefox 248 / 311 / 227 (median 248);
`agent/js` ÷ Firefox per round 1.17, 0.93, 0.90 (geomean 1.00). The quietest round of
an earlier 3-round set (load 3.5-5.0): base 289.6, `agent/js` 325.7, the same build with eager
parsing off 314.8, Firefox 326.0. ADR-0012's single runs (Ferrate 307.8, Firefox 387.9) were taken
at load 3.7-4.0; at that load the gap is now about closed, not reversed.

Per commit (same-build A/B, see the commit messages):
- Eager parsing: First-iteration subscores +13% (prebuilt SpiderMonkey, load 4-8); +6% First,
  +3.5% overall on the PGO build at load 3.5.
- Worker start-up: 26-worker burst 37.4/15.6 → 13.8/7.2 ms (Firefox 13); bomb-workers alone +12%.
- PGO: a 10-test subset +20% (json-stringify +76%, first-inspector-code-load +52%, Basic +19%,
  crypto-md5 +20%, n-body ±0), 4 runs each, load 3.9-5.3.

Subtests, medians of the 5 rounds, `agent/js` ÷ Firefox: ahead on Babylon 1.75, octane-zlib 1.59,
segmentation 1.56, bomb-workers 1.52 (was 0.57), raytrace / pdfjs 1.36, richards 1.26, splay 1.15
(was 0.62); behind on HashSet-wasm 0.50, crypto-sha1 0.66, multi-inspector-code-load 0.67, espree
0.71, json-stringify-inspector 0.72 (was 0.48), ai-astar 0.72, typescript / tsf-wasm / jshint
0.75, octane-code-load 0.78 (was 0.48), json-parse-inspector 0.78.

No regressions elsewhere (base vs `agent/js`, interleaved):
- Speedometer 3.1, 4 runs each, load 3.1-12.2: median 16.2 → 16.9; browser CPU 45.0 → 44.4 s.
- Cold start (`bench.run_once`, 10 each, load 6-16): median 279 → 251 ms (ranges 207-601 and
  189-581); blank footprint 206.8 → 203.8 MB.
- servoshell 176.3 → 174.9 MB. A clean SpiderMonkey + dependents rebuild took 6 min at `-j 4`
  (load 5); the mozjs_sys rlib is 62 MB.
- `test_extensions.py` 55/55 and `test_youtube.py` pass. `test_freeze.py` fails "shown tab ticks
  again" on both builds, the open issue in PROGRESS (timers resume ~2 s after the tab is shown):
  base 3 of 8 runs pass that check, `agent/js` 2 of 9; every other check passes on both (base
  once failed "frozen tab can be unloaded").

## Tried, did not help
- **Parallel GC marking** (`JSGC_PARALLEL_MARKING_ENABLED`, on in desktop Firefox from 4 MB on
  macOS): JetStream hung, twice in two runs, with every thread idle. Servo's trace hooks are not
  safe to run off the script thread (`DomRefCell` traces through `RefCell::borrow`, whose
  non-atomic flag can be corrupted by two marker threads reaching an `Rc`-shared cell). Reverted.
- **Larger GC heap growth** (high-frequency small heaps 3× → 5×, large 1.5× → 2.5×,
  low-frequency 1.5× → 2.5×), fewer non-incremental GCs: 10-test subset, 3 runs each: splay +21%,
  Basic −9%, pdfjs −8%, the rest ±5%; overall within noise, and it costs peak heap. Not adopted.
- **Batching pipeline-namespace ids** (16 per constellation round trip) for worker start-up: the
  26-worker burst stayed at 50 ms; the blocking `Worker` constructor was the cause. Reverted.
- **`MOZJS_ARCHIVE` pointing at a locally built archive** as the integration: `mozjs_sys` silently
  keeps using an archive it downloaded earlier into `OUT_DIR`, so existing target directories
  would not pick it up. Building from source with `MOZ_OPTIMIZE_FLAGS` has no such trap.
- Nothing to change, checked against Firefox: JIT thresholds and tiers, Spectre mitigations, wasm
  tiering and compile speed, nursery size, script-thread QoS (above). Incremental and per-zone GC
  were not tried: unsafe without DOM write barriers.

## Remaining gaps
1. **GC pauses.** Every major GC is non-incremental and single-threaded. Fixing it needs
   pre-barriers on DOM fields (servo#7621) and trace hooks that can run on GC helper threads; it
   is the main remaining cause of Worst-case losses and a DOM-wide change.
2. **Parser and JSON** are still 0.67-0.78 of Firefox. Firefox's macOS SpiderMonkey is PGO plus
   (cross-language) ThinLTO; adding `-flto=thin` to `MOZ_OPTIMIZE_FLAGS` would make every
   servoshell link run LTO over SpiderMonkey's bitcode (not measured), or the static library
   could be pre-linked with `ld -r`.
3. **Wasm start-up**: HashSet/tsf instantiate 2-4 ms slower than Firefox, which JetStream's
   1 ms-granular Startup score turns into a 2× loss.
4. **Off-thread script compilation** exists (`dom_script_asynch`) but is off and untested; with it,
   eager parsing would no longer cost main-thread time at load.
5. **Unreferenced workers never exit**: the worker thread holds a `Trusted<Worker>`, so a Worker
   whose script finished stays alive (thread and runtime) until its document goes away;
   bomb-workers ends an iteration with 26 more idle threads (2080 after 80 iterations), and
   `terminate()` does not wake an idle worker's event loop. DOM workstream.

## Files
Servo fork (`agent/js`): `components/config/prefs.rs`,
`components/script/scripting/{script_execution,script_module}.rs`,
`components/script/dom/html/scripting/htmlscriptelement.rs`,
`components/script/dom/workers/worker.rs`,
`components/script/dom/globalscope/{auto_close_worker,globalscope,mod}.rs`,
`python/servo/command_base.py`; new `support/macos/mozjs-pgo/{generate.sh,train.py,mozjs.profdata}`.
No third-party code was added; the training run loads JetStream and Speedometer from
browserbench.org at run time.
