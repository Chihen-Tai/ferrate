# ADR-0032: Frame pacing and MotionMark collapses

Status: accepted (2026-11-24). Branch `agent/pace` (base `b483f82b9c7`), merged into `ferrate`.

## Context
MotionMark sub-tests collapsed to 1–60 in about half of the runs; full runs scored 129.6 and 13.3.

Method:
- Temporary timestamp instrumentation, not committed, covering vblank, Paint render and tick,
  present, script tick and rAF, display list, and WebRender frame ready.
- developer.html single-test ramps.
- Interleaved A/B under a benchmark lock.

## Findings
1. **servoshell treated egui's delayed repaint requests as immediate.** The focused location bar's
   caret blink makes such a request on every pass.
   - Every event repainted and re-presented the window, so an animating page presented twice per
     refresh.
   - The second present found no free surface, and surfman waited for the next vblank.
   - That blocked the main thread for 8–27 ms: 49–56% of presents and 55–73% of main-thread time.
   - 21–36% of frames ended up on a two-refresh cadence.
   - An idle blank window spun at about 1,200 context switches per second.
2. **Paint ticked animations only from `render()`,** which ran only when a new WebRender frame was
   ready. A frame still being built at the vblank delayed the next tick, so each frame cost script
   time plus WebRender time.
3. **vello_cpu's multithreaded dispatcher spin-waits for every worker on each flush.** Under CPU
   contention a canvas frame took more than 40 ms at complexity 1.
4. **`boost_thread()` was a no-op on macOS.** Script, WebRender and canvas threads ran at the
   default QoS class.
5. **surfman had a single spare surface.** A loaded window server holds two surfaces after each
   vblank.

## Decisions
- `c62ee884a07`: repaint only for zero-delay egui requests.
- `9e9d97dcfa8`: at a vblank with a WebRender frame pending and fewer than 2 frames in flight,
  tick anyway. Gecko's refresh driver keeps ticking with up to two pending transactions.
- `7389cf83fc6`: canvas workers default to 0, i.e. single-threaded vello_cpu.
  - Under load, multithreaded collapsed in 5 of 12 runs; single-threaded never did.
  - On a quiet machine, multithreaded is 2.5–3× faster at peak.
  - Stability was chosen. The pref `thread_pool_canvas_workers` restores the workers.
- `4c941539b24`: macOS QoS classes for boosted threads. Critical maps to USER_INTERACTIVE and
  Elevated to USER_INITIATED. The canvas thread is Elevated.
- `third_party/surfman`, applied by the lead, in NON_BLOCKING_PRESENT mode only: up to 3 spare
  surfaces, allocated on demand. Blocked presents fell from 13–17% to 0.1–1.7%.

No code was copied. Gecko's refresh driver and SurfacePoolCA and Chromium's IOSurface pool were
concept references.

## Results
Full MotionMark 1.3.1 on a quiet machine (load 3–4.5), interleaved:

| | Ferrate (3 runs) | Base | Firefox |
|---|---|---|---|
| Total | 1684 / 2096 / 1915 | 753 | 2777 |
| Multiply | 1557 / 1554 / 1236 | 1 | 3261 |
| Canvas Arcs | 455 / 626 / 644 | 1373 | 2156 |
| Leaves | 3405 / 3389 / 3135 | 3121 | 2733 |
| Paths | 11322 / 12254 / 10972 | 29867 | 7708 |
| Canvas Lines | 17615 / 17105 / 16867 | 1499 | 38632 |
| Images | 791 / 785 / 728 | 729 | 371 |
| Design | 38 / 138 / 122 | 91 | 576 |
| Suits | 4493 / 4972 / 4413 | 8177 | 2895 |

- All 7 full runs on the branch completed, including runs at load above 100.
- Blank-window context switches: 1153–1307/s → 0.9–1.0/s.
- Speedometer, 2 pairs only: 28.8 vs 24.3 and 27.3 vs 22.5.
- Unit tests 47/47. e2e tests pass on the branch, and again after the lead's merge with the
  surfman pool (9 tests).

## Remaining gaps
- **Target not met:** Ferrate's total is 61–75% of Firefox's.
- **Design:** 38–138 vs 576. The cost is script, style and layout per frame.
- **Canvas peak:** fixing vello_cpu's dispatcher spin-wait would allow multithreading again.
  Lines 17k vs 38.6k; Arcs about 600 vs 2156.
- **Images** still collapses under heavy load (30+). Script frames are quantised at 10.4, 20.8 and
  31.3 ms; the cause was not found.
- **Multiply:** about 1550 vs 3261.
