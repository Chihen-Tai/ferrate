# ADR-0037: YouTube Shorts — crashes, oversized cookies, video external-image teardown

Status: accepted (2026-11-25). Branch `agent/shorts`, merged into `ferrate`, plus one fix by the
lead.

## Context
The user reported Ferrate crashing on YouTube Shorts (packaged app, no stderr, no .ips). In
testing, three more symptoms showed up:
- YouTube showed "You're offline" after about 5 Shorts.
- The active `<video>` stuck at readyState 0.
- Every switch printed `gst_bus_set_flushing: assertion 'GST_IS_BUS (bus)' failed`.

## Findings and decisions
1. **Crash A: `Tried to get unknown external image`** (main thread, exit 101, no crash report).
   - Cause: GLPlayer `UnregisterPlayer` removed a video's external image id before WebRender
     applied the `DeleteImage` for the images using it. A frame rendered in between panicked.
   - The same race could also hang: WebRender blocked forever on a GLPlayer `Lock` that nobody
     answered.
   - Fix (`1df8563b51b`): an unknown id draws nothing (`ExternalImageSource::Invalid`, the
     approach of Gecko's `InvalidToWrExternalImage`), and the GLPlayer thread answers a `Lock`
     for an unknown player.
2. **Crash B: `RefCell already borrowed` at `components/servo/webview.rs`** (main thread). The
   lead found this after the merge, with the new Shorts test.
   - Cause: `WebView::notify_input_event` held a borrow of the WebView while Paint handled the
     event. Since ADR-0025's click fix, Paint drains queued messages before hit testing. One of
     those messages can call back into `WebView::set_animating`.
   - Any pointer event that arrived while an animation state change was queued crashed the
     browser.
   - Fix: clone the `Servo` handle instead of borrowing.
3. **Offline page and readyState 0.**
   - Cause: YouTube Shorts writes a ~160–180 KB `ST-` cookie through `document.cookie`. Firefox
     and Chrome ignore cookies whose name plus value exceed 4096 octets (RFC 6265bis). Servo
     stored the cookie and sent it, so every www.youtube.com request failed with 413 or an
     HTTP/2 send error.
   - Fix (`496713625fc`): `ServoCookie::new_wrapped` ignores such cookies. Every cookie source
     passes through it.
   - The per-host connection limit was not involved.
4. **GST_IS_BUS critical: benign, no code change.**
   - Cause: GstPlay is disposed twice (our explicit `run_dispose`, then the final unref), and
     GStreamer 1.28.1's `gst_play_dispose` is not idempotent.
   - Fixed upstream in gstreamer MR 13022. When the bundled GStreamer is ≥ 1.28.10, the critical
     disappears and `run_dispose` can be dropped.
5. **Autoplay: identical to Firefox, no code change** (checked with Marionette). The first Short
   needs a gesture; after that, later Shorts autoplay with sound.

## Results
- Long real-input sessions of 15, 10 and 20 minutes (about 97 Shorts in the last one):
  - no panic and no offline page;
  - threads (77–105) and fds (51–94) stayed flat.
- `bench/test_youtube_shorts.py`:
  - passes 3/3 on the branch, and 2/2 on merged `ferrate` after the crash B fix;
  - fails on the old build, with the offline page at Short 2.
- Unit tests: servoshell 47 passed; servo-net passed, including the new cookie-size test.
- e2e: the lead's 7 regression tests pass after the merge.

## Gaps
- **Shorts next/previous buttons cannot be clicked.** `pointer-events: all` is Gecko-only in
  Stylo, and YouTube uses it under a `pointer-events: none` overlay. Keyboard and wheel work.
- **Wheel:** a 300 px wheel does not advance Shorts; 1000 px does. Scroll-snap is probably
  missing.
- **Keyboard:** the first ArrowDown after load does not advance; the second does.
- **Memory:** footprint drifted about +150 MB over 20 minutes in one run. Not confirmed as a leak.
