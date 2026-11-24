# ADR-0036: JavaScript engine round 2 — Spectre parity, measured baseline, rejected build changes

Status: accepted (2026-11-24). Branch `agent/js5`, merged into `ferrate`.

## Context
ADR-0016 reported JetStream 2.2 at 0.98–1.00 of Firefox in interleaved runs. The quiet-machine
pair in PROGRESS read 342.6 vs 386.0 (89%).

## Measurement
- Setup: interleaved JetStream 2.2, base `c5712394ef9`, Firefox 160, load 3.6–9.5. Disturbed runs
  were excluded.
- Result: base 319.4 (n=8) vs Firefox 359.1 (n=6). That is 0.88 by score and 0.884 by per-test
  geomean. The 0.98–1.00 of ADR-0016 came from loaded rounds.
- Largest gaps:
  - OfflineAssembler 0.63
  - regexp, json-parse and tsf-wasm 0.67–0.68
  - crypto-md5 and crypto-sha1 0.69–0.73
  - Air, prepack and ai-astar 0.72–0.74
  - code-load 0.79–0.83
- Ahead of Firefox: HashSet-wasm 1.36, octane-zlib 1.36, float-mm 1.40.

## Decisions
1. **JIT Spectre mitigations follow Firefox** (`fb113b357c6`).
   - SpiderMonkey's defaults are off. Firefox turns four mitigations on everywhere except
     site-isolated web content processes:
     - `index_masking`
     - `object_mitigations`
     - `string_mitigations`
     - `value_masking`
   - New prefs: `js_spectre_mitigations` (true) and `js_spectre_disable_for_isolated_content`
     (true).
   - Default single-process Ferrate therefore runs with the mitigations on.
   - Cost:
     - JetStream −5.6% by per-test geomean; final/Firefox is about 0.83.
     - Object-heavy Octane tests −14 to −29%.
     - Speedometer unchanged (25.2 vs 25.3).
   - The spec asks for privacy and security aligned with Firefox, so this is kept. It turns
     itself off under strict site isolation.
2. **`support/macos/mozjs-pgo/generate.sh` works again** (`cbad39b0a3f`).

## Tried, rejected
- `js::NotifyAnimationActivity` on rAF: no measurable change.
- ThinLTO for SpiderMonkey: Apple ld fails with "pointer not aligned in
  js::DeadObjectProxy::singleton". It needs lld or an `ld -r` prelink.
- PGO retrained with real pages: JetStream −6 to −9%. Training ran at load ~100. Retrain only on a
  quiet machine.
- Checked equal to Firefox, with nothing to change:
  - JIT thresholds and tiers; off-thread Ion.
  - wasm tiering.
  - `JS::Prefs`.
  - W^X.
  - GC parameters.
  - Release configuration.
  - UTF-8 compile path.
  - Job queue API.

## Remaining
- SpiderMonkey 153 vs Firefox 160.
- Non-incremental, single-threaded GC.
- LTO.
- C++-bound tests at 0.6–0.7.
- The Spectre cost in single-process mode.

## Third-party
Only the default values and the isolated-content rule were taken from Firefox's pref list
(MPL-2.0). No code was ported.
