# Draft upstream report: vtdec stops outputting AV1 frames after a mid-stream caps change

Target: GStreamer (gst-plugins-bad, `sys/applemedia/vtdec.c`), seen with 1.28.9 on macOS (M4).

## Summary
When the AV1 stream fed to `vtdec_hw` changes caps mid-stream (an adaptive-bitrate resolution
switch, e.g. 1280x720 → 640x360, same pipeline, no flush), `vtdec` sets its
"needs sequence header" flag but only re-initializes when no VideoToolbox session exists
(`av1_needs_sequence_header && session == NULL`). The old session is kept and no further frames are
output. Audio continues, so the pipeline clock keeps running; a following seek never prerolls.

## Reproduction
Two fragmented MP4 AV1 streams (SVT-AV1, 1280x720 and 640x360) appended to one appsrc-fed
`decodebin3` pipeline; switch from the first to the second during playback, then seek. 3/3 stall:
the sink keeps the old size, the seek never completes.

## Workaround in Ferrate
After the first buffer following new caps, call `mark_reconfigure()` on vtdec's src pad; renegotiation
sees the new size and vtdec creates a new session (`components/media/backends/gstreamer/mse_source.rs`).

## Suggested fix
On new caps with a different sequence header or resolution, invalidate and recreate the
VideoToolbox session regardless of whether one exists.
