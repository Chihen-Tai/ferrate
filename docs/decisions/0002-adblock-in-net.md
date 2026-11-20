# ADR-0002: Content blocking runs inside the net layer, not through the embedder delegate

Status: accepted (2026-11-20)

## Context
libservo exposes `WebViewDelegate::load_web_resource`. In `components/net/fetch/methods.rs` every fetch awaits
`request_interceptor.lock().await.intercept_request(...)`, which sends the request to the embedder's main
thread and waits for a reply. That puts a main-thread round trip on every subresource and serializes fetches
behind one `TokioMutex`.

## Decision
- Match requests with brave/adblock-rust (`adblock` crate, MPL-2.0) synchronously inside `components/net`,
  before the interceptor. A blocked request returns a network error without leaving the net thread.
- Engine is built once from cached, serialized filter lists (EasyList + EasyPrivacy + Disconnect-derived
  tracking list as "strict ETP" default), shared via `Arc`.
- Upstream candidate (separate): skip the embedder round trip when the embedder registered no interceptor.

## Alternatives rejected
- Embedder-side blocking via `load_web_resource`: correct but adds latency per request; violates the performance-first rule.

## Amendment (2026-11-20): list selection
- The Disconnect "Content" category is excluded. It lists shared CDNs such as `cdn.jsdelivr.net`, which broke
  ordinary scripts in the e2e test. Firefox keeps sites working under strict mode with SmartBlock shims, and
  Ferrule does not have those yet. EasyPrivacy covers the tracking paths on those CDNs precisely.
- The engine cache file is versioned (`engine-vN.dat`), so changing the list set invalidates it.
- Measured cost: +7.5 MB phys_footprint (159 → 166 MB on a blank tab). The engine deserializes on a
  background thread, so this adds nothing to startup.
- Follow-up: adblock-rust copies the flatbuffer on deserialize. An upstream API that serves it from an
  mmap'd file would turn those 7.5 MB into clean, reclaimable pages.
