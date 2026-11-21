# ADR-0004: Allocator choice on macOS — jemalloc as the default malloc zone, retain:false

Status: accepted (2026-11-20)

## Context
Measured on macOS 27 (Apple Silicon) with `phys_footprint`, the number Activity Monitor shows:
- The system malloc keeps freed blocks counted in the footprint. Allocating and freeing 200 × 1 MB leaves
  201 MB, and `malloc_zone_pressure_relief` releases 0 bytes. Repro: `bench/probes/relief.c`, `relief2.c`, `madv.c` (`clang -O1 x.c && ./a.out`).
- `madvise(MADV_FREE)` does not lower the footprint; `MADV_FREE_REUSABLE` does (201 → 1 MB). Upstream
  jemalloc purges with `MADV_FREE` on Darwin.
- mozjs is built with `--disable-jemalloc`, so SpiderMonkey heap buffers went to the system zone.
  A discarded 200 MB page therefore never left the footprint (422 → 415 MB).

## Decision
- On macOS, `tikv-jemalloc-sys` uses the `override_allocator_on_supported_platforms` feature. jemalloc
  registers as the default malloc zone, so every malloc in the process (SpiderMonkey, GStreamer, system
  libraries) is jemalloc's. Firefox does the same with mozjemalloc.
- The default `malloc_conf` on macOS is `retain:false,muzzy_decay_ms:0`. Unused extents are unmapped,
  which lowers the footprint, instead of being MADV_FREE'd, which does not.
- `servo_allocator::release_free_memory()` purges all arenas and trims the system malloc. The embedder
  calls it after discarding pages.

## Results
- Discarding a 200 MB page: footprint 431 → 186 MB, previously 422 → 415 MB.
- Blank tab: 205 MB, previously 208 MB. Startup is unchanged at 221 ms.

## Alternatives considered
- mimalloc and the system allocator: the system allocator is ruled out by the measurements above.
  mimalloc was not tried. Revisit with the nightly benchmark once it exists.
- Patching jemalloc to use MADV_FREE_REUSABLE/REUSE, as mozjemalloc does: this would avoid
  munmap/mmap churn. It is the follow-up if `retain:false` shows a CPU cost.

## Amendment (2026-11-21): system malloc vs jemalloc vs mimalloc — jemalloc stays
Three builds of the same tree (`agent/perf` at `f3e5c13d47f`), differing only in the allocator:
- **jemalloc**: the decision above.
- **system**: `jemalloc` dropped from servoshell's default features, so Rust uses `std::alloc::System`.
- **mimalloc**: mimalloc 0.1.48 as the global allocator. `libmimalloc-sys` was patched locally to
  define `MI_MALLOC_OVERRIDE` and `MI_OSX_IS_INTERPOSED`, so mimalloc registers itself as the default
  malloc zone, like jemalloc's `override_allocator_on_supported_platforms`, without exporting
  `malloc`/`free`. On macOS it decommits with `MADV_FREE_REUSABLE`, which lowers the footprint
  without unmapping.

Measured on load 2-15 (other agents' builds), interleaved runs:

| | jemalloc | system | mimalloc |
|---|---|---|---|
| Hidden tab drops 200 MB of garbage, after shrinking GC (`test_shrink_gc.py`) | 518 → 177 MB, PASS | 409 → 401 MB, **FAIL** | 517 → 186 MB, PASS |
| Same, after memory pressure | 512 → 179 MB, PASS | 405 → 397 MB, **FAIL** | 515 → 183 MB, PASS |
| Blank tab footprint, median of 5 | 199.3 MB | 203.0 MB | 201.3 MB |
| Cold start, median of 5 (min) | 189 ms (146) | 205 ms (157) | 250 ms (156) |
| Speedometer 3.1, 1 iteration, median of 3 | 16.46 | 16.48 | 17.12 |
| JetStream 2.2 subset (pdfjs, typescript, splay, json-stringify-inspector, HashSet-wasm, earley-boyer), median of 3 | 208.0 | 189.4 | 208.8 |

- Cold-start runs were bimodal (150-200 ms or 350-500 ms, depending on load), so the medians do not
  separate the allocators. The minimums are within 11 ms of each other.
- Speedometer and JetStream spreads within a column (11.6-18.4 and 148-219) are larger than the
  differences between columns.
- The system allocator again fails to return freed memory, as measured in the Context above.

Verdict: **keep jemalloc** (`retain:false`). mimalloc releases memory equally well and was not
measurably faster or smaller. It would add a patched `-sys` crate to maintain. Revisit mimalloc if
the munmap/mmap churn of `retain:false` ever shows up in a profile, since `MADV_FREE_REUSABLE` avoids
it. Building the comparison costs one full workspace rebuild per allocator, because
`malloc_size_of` depends on `servo-allocator`.
