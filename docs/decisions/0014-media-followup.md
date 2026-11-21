# ADR-0014: Media follow-up — YouTube reset flake, GL video on macOS, AV1 probe, playback quality

Status: accepted (2026-11-21). Branch `agent/media2`, follows ADR-0011.

## Context
After the MSE merge (ADR-0011):
- `test_youtube.py` passed 3 of 4 runs. In the failing run the YouTube player reset itself to
  "cued" (state 5) with an empty `src` and no media error.
- Every decoded frame was converted NV12 → BGRA on the CPU (`videoconvert`, thread `vqueue:src`),
  copied into a `Vec`, and uploaded again by WebRender.
- `isTypeSupported` said yes to AV1 on every Mac, because `vtdec_hw` lists AV1 in its pad template.

## Decision

### 1. The reset flake: vtdec stops decoding after an AV1 quality switch
**Root cause.** YouTube's adaptive bitrate logic switches AV1 representations inside one
MediaSource (for example 1080p → 720p). The video appsrc then gets new caps. `vtdec` in GStreamer
1.28.9 stores the new format description and sets its "wait for the AV1 sequence header" flag, but
that setup only runs when it has no VideoToolbox session (`av1_needs_sequence_header &&
session == NULL` in `gst_vtdec_handle_frame`), and it never drops the old session. From then on it
outputs nothing:
- During playback the picture freezes. Audio keeps the clock going, so `currentTime` advances and the
  old test did not notice.
- The next seek can never preroll the video sink, so `seeking` stays true and `currentTime` stops.
  YouTube's stall watchdog then calls `stopVideo()`: `removeAttribute('src')` + `load()`, which
  leaves the player "cued" with no media error.

The flake depended on machine load because YouTube only switches mid-stream when its bandwidth or
dropped-frame estimate changes. The early failures happened at load average 26–50.

**Evidence.**
- I instrumented `HTMLMediaElement`, MSE and YouTube player state (a userscript hooking
  MediaSource/SourceBuffer/HTMLMediaElement, `getPlayerState()` polling, and `error_204`/`qoe`
  beacons), plus Rust traces in the appsrc feed. Over about 45 traced runs, two failed. In both,
  AV1 caps changed inside one pipeline (399 → 398, and 1920 → 1280 at the keyframe for the seek to
  120 s), and video frames kept flowing into the decoder while audio stopped at the preroll.
  No passing run had a mid-stream caps change.
- When the user picks a quality explicitly, YouTube recreates the MediaSource (new pipeline,
  caps from pts 0), which is why manual quality changes always worked.
- Deterministic repro: two SVT-AV1 fMP4 renditions (1280×720 and 640×360). Append the second over
  the first while playing, then seek.
  - Before: `currentTime` frozen at 2.83, `videoWidth` stays 1280, and the seek is still pending
    after 6 s (3 of 3 runs, also on the merged build).
  - After: `videoWidth` 640, 29 frames/s at 30 fps, and the seek completes in 5–18 ms. 360p → 720p
    also works, with and without the GL path.

**Fix** (`mse_source::renegotiate_vtdec_on_new_caps`):
- The MSE pipeline watches `deep-element-added` for `vtdec*`.
- On the first buffer after a caps change, it marks vtdec's source pad for reconfiguration.
- `gst_vtdec_negotiate` then sees the new output size and creates a session for it. No GStreamer
  rebuild is needed. The underlying bug should be reported upstream.

**Pass rate:** 10 of 10 runs at HEAD (see "Results" for what that count does and does not show).

**Two related bugs found and fixed on the way** (separate commits):
- **Seek race.** basesrc stops flushing before appsrc's `do_seek`, and appsrc emits `seek-data`
  before it flushes its queue. An append in that window made the script thread apply the seek and
  push frames that appsrc then dropped (for video: the keyframe the seek restarts from).
  - Now only the streaming thread (`need-data`, after the flush) applies a pending seek.
  - I demonstrated it with a 1.5 s sleep injected into `seek-data`: before, the seek was taken on
    `Script#2` and 52 frames were flushed; after, all seeks were taken on the streaming thread.
  - It did not reproduce naturally in 6 runs at load 27–100. The window is microseconds.
- **Keyframe after replaced frames.** A quality switch that replaces frames right after the last
  frame handed out made the store hand out a delta frame of the new representation. It now resumes
  at the next keyframe, as Gecko's MediaFormatReader does. Unit test
  `replaced_frames_resume_at_a_keyframe`.

### 2. GL video path on macOS (zero CPU conversion)
Why it was unused: Servo's GL media path (glsinkbin → GL texture → WebRender external image)
existed only for Linux EGL/GLX and Windows. On macOS `setup_gl_accelerated_media` was a no-op,
`render.rs` used a dummy render, and `media_glvideo_enabled` was off.

Now:
- servoshell passes the window's `CGLContextObj` (`GlContext::Cgl`, `NativeDisplay::Cocoa`).
  `render-unix` builds on macOS and wraps it. `media_glvideo_enabled` defaults to on for macOS.
- `vtdec_hw` outputs IOSurface-backed `GLMemory` (NV12, rectangle). `glcolorconvert` makes an RGBA
  2D texture on the GPU, and WebRender samples it. No frame touches the CPU.
- Fixes needed to make it work:
  - Do not `activate`/`fill_info` the app context on the script thread on macOS. It is current on
    the compositor thread, and CGL crashed in `gst_gl_context_fill_info`.
  - GStreamer GL frames are stored top row first, so the media external image is not flipped on
    macOS.
  - The video sink can be built again, so a player released while paused resumes. Before, it failed
    with "already setup the video sink".
  - WebRender's `lock`/`unlock` are answered from a shared frame holder instead of a task on the
    script thread.
    - Before, compositing blocked on a busy script thread. It could also deadlock with
      `generate_image_key_blocking` on a resolution change: script waits for the main thread,
      which waits for script.
    - A frame that arrives while WebRender reads keeps the texture alive and is shown next instead
      of being dropped.
    - Same-size GL frames send an image update so WebRender composites them.
  - Every painter (window) gets the media image handler; a second window panicked on `unwrap()`.
    On macOS every window context joins one share group through a leaked root context, so video
    textures draw in any window. Checked: a second window plays with the right orientation.

### 3. AV1 only when it can be decoded
`vtdec*` counts as an AV1 decoder only if `VTIsHardwareDecodeSupported('av01')` says yes; any other
AV1 decoder (dav1d, av1dec) still counts. On the M4 it says yes, so nothing changes here. The
M1/M2 "no" branch could not be tested on this machine.

### 4. Decoder release for plain `<video src>`: not done
The backend owns release and rebuild, but the script thread owns the byte stream (fetch, Range
requests, `NeedData`/`SeekData`). A rebuilt pipeline starts reading at offset 0 (it needs `moov`
first), while the script's fetch is paused at some other offset. Doing this needs:
- an "offset reset" protocol between backend and script;
- cancelling and restarting the fetch;
- tolerating servers without Range support;
- re-downloading the headers (the HTTP cache may not hold media).

That is about 4 files across the fetch and player layers, with new failure modes on servers. MSE
covers the big sites. Plain `<video>` keeps its pipeline while paused, as before.

### 5. `getVideoPlaybackQuality()` (done), `MediaCapabilities.decodingInfo()` (not done)
- `VideoPlaybackQuality` reports `totalVideoFrames` and `droppedVideoFrames` from the video sink's
  `stats` (rendered + dropped late). YouTube uses the dropped count to step quality down.
- `decodingInfo()` was skipped for time. It should answer `supported` from the same
  `GStreamerRegistryScanner`, and `powerEfficient` from "the chosen decoder is `vtdec_hw`".

## Results
Apple M4, 10 cores. Other agents were building at the same time; load averages are noted.

| Check | Before | After |
|---|---|---|
| `test_youtube.py` at HEAD, 10 runs in a row (load 3–8, 1-min average) | 3/4 passed (ADR-0011); 2 of ~45 traced runs failed here | 10/10. The old build also passed 8/8 at low load the same afternoon, so the deterministic AV1 repro above, not this count, is the proof |
| YouTube av01 1080p60, 60 s, CPU (load 2–7) | 76.1% of one core | 45.6% / 40.4% (two runs) |
| `vqueue:src` (CPU colour conversion) | 24.4% | gone |
| YouTube 1080p60, footprint | 1387 MB | 1394 / 1258 MB (unchanged within noise) |
| Local 1080p60 H.264 `<video>`, CPU | 63.7 / 61.8% (`vqueue:src` 89–91%) | 29.4 / 28.9% |
| Local 1080p60 H.264, footprint | 775 / 776 MB | 700 / 680 MB |
| Cold start (`bench.py ferrule`, 2×5 interleaved, load ~3) | 194 / 172 ms | 194 / 151 ms |
| Blank-tab footprint (same run) | 199.3 / 199.5 MB | 199.7 / 200.6 MB |
| `test_mse`, `test_background_video`, `test_media_autoplay`, `test_webaudio_autoplay` | pass | pass |

The ~640 MB that YouTube playback adds is not frame copies. Removing the BGRA conversion and the
`Vec` copy did not move YouTube's footprint. It is mostly the page, the decoder's surface pool and
the GL texture pools. The next step is to measure the VideoToolbox pool and `glcolorconvert` pool
sizes (2–3 RGBA 1080p textures are 8 MB each).

## Remaining gaps
- The vtdec AV1 bug is worked around, not fixed. It should be reported upstream. HEVC/H.264 caps
  changes go through vtdec's normal `set_format` → `negotiate` path and were not affected.
- The GL path still does one GPU colour conversion pass (`glcolorconvert` NV12 → RGBA). Binding the
  IOSurface planes directly as a WebRender NV12 YUV image would remove it, but needs YUV support in
  the media frame and layout code.
- The GL path on Linux keeps the old orientation and `fill_info` behaviour (untested here).
- Video-frame counters restart when a released player rebuilds its pipeline.
- `MediaCapabilities.decodingInfo()` and decoder release for plain `<video>` (see above).
- `test_youtube.py` does not check that the picture moves. A frozen video with running audio passes.
  `getVideoPlaybackQuality()` now makes such a check possible.

## Third-party code and references
- Gecko (MPL-2.0), `dom/media/MediaFormatReader.cpp`: the idea of resuming at the next keyframe
  when the stream changes mid-GOP. Reimplemented, no code copied.
- GStreamer 1.28 sources (LGPL), read to find the bugs and the race, no code copied:
  `sys/applemedia/vtdec.c` (`gst_vtdec_set_format`, `gst_vtdec_handle_frame`, `gst_vtdec_negotiate`),
  `libs/gst/base/gstbasesrc.c` (`gst_base_src_perform_seek`),
  `gst-libs/gst/app/gstappsrc.c` (`gst_app_src_do_seek`), `gst-libs/gst/play/gstplay.c` (seek-done).
- Apple VideoToolbox `VTIsHardwareDecodeSupported` (system framework, linked).
- W3C Media Playback Quality (`VideoPlaybackQuality` IDL).
