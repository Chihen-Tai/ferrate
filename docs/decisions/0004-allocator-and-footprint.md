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
