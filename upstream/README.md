# Upstreamable changes

| Patch | Target | Status |
|---|---|---|
| `surfman-display-link-on-demand.patch` | servo/surfman | draft: run CVDisplayLink only while `present()` waits (idle window 45 → 5 wakeups/s) |
| `../patches/0003-servoshell-memory-map-CJK-UI-fonts...` | servo/servo | draft: mmap egui CJK fonts (−110 MB per process) |
| `../patches/*script-skip-rendering-for-hidden-documents*` | servo/servo | draft: spec step "doc's visibility state is hidden" in update-the-rendering |
| `../patches/*align-throttled-timers*` | servo/servo | draft |
| `../patches/*start-realtime-AudioContexts*`, `*block-audible-media-autoplay*` | servo/servo | draft: implements allowed-to-start / allowed-to-play with user activation |
| `../patches/*attach-new-WebDriver-sessions*` | servo/servo | draft |
| `../patches/*let-embedders-create-private-WebViews*` | servo/servo | draft, also fixes private storage hitting disk |
