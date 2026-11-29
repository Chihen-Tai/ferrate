# ADR-0038: Live streams over MSE — start seek, coded frame removal, start position

Status: accepted (2026-11-25). Branch `agent/live`, follows ADR-0011, ADR-0014 and ADR-0037.

## Context
YouTube live streams did not play: the badge showed and there was no error, but readyState
stayed HAVE_METADATA, `seeking` stayed true, and buffered was ~20 s at ~46790 s (13 h in).
VOD and Shorts played.

## Findings
1. **The appsrc start seek pinned every track at 0.** basesrc seeks each appsrc to the
   start of its segment when it starts. `seek-data(0)` became the store's seek target, and
   `start_for(0)` waits for frames around 0. YouTube live appends from the live edge and sets
   `currentTime` right after the init segments, before any media data. GstPlay keeps that
   seek pending until PAUSED, and PAUSED needs a preroll that never comes. Traces: `seek-data
   time=0` on both tracks, then `pushed=0 ... dry` forever while appends grew buffered to
   46790–46810; `player.seek 46789.99 state=Buffering`. The rebuild after decoder release
   (ADR-0011/0021) was overwritten by the same start seek.
   Not the cause: readyState is driven by GStreamer states, and the 7 ms gap between
   currentTime and buffered.start is within `start_for`'s tolerance (max(longest frame, 100 ms)).
   YouTube uses a finite duration (50390), no `setLiveSeekableRange`, "segments" mode,
   timestampOffset 0 and append window [0, inf). Its `play()` was rejected until a click
   (audible autoplay policy, same as Firefox, ADR-0037).
2. **`remove()` always set the need-random-access-point flag.** mpegts.js (live.bilibili.com)
   appends a group of pictures in 0.25 s pieces and calls `remove(0, t-10)` in between. Each
   removal dropped every frame up to the next keyframe: 6–7 s holes in buffered, and frozen
   video.

## Decision
- `mse_source.rs`: an appsrc's first `seek-data`, when it is to 0 (the start seek), is not
  applied.
- `MediaSourceStore::next_frame`: with nothing handed out and no seek, a track starts as a
  seek to the start of its first buffered range, but not before 0. Starting at the first
  keyframe in decode order instead handed `avdec_aac` priming frames presented before 0 and
  regressed WPT `mediasource-endofstream` and `mediasource-append-buffer` ("No valid frames
  decoded"). Media that starts at 0 behaves as before; live media starts at the live edge.
  The element's seek is applied when GstPlay reaches PAUSED.
- Coded frame removal follows the specification, step 3.2.1: last decode timestamp, last frame
  duration, highest end timestamp and the need-random-access-point flag are reset on all track
  buffers of the source buffer only when the last appended frame is removed (`remove()`
  returns whether it was). Eviction follows the same rule.

## Results (Apple M4, shared machine, load 40–180)
- YouTube live, `bench-new/test_youtube_live.py --dvr`:
  - `4t4AQ15yj1M` (vp9 247 + mp4a, DVR): 200 s and 193 s, ~30 fps; a seek 60 s back lands
    and plays; pause holds; play resumes from the paused position.
  - `ROboUHfPUrU` (av01 398 + mp4a, no DVR): 190–200 s at 60 fps; YouTube snaps a seek back
    to the live edge. One of three runs stalled once: YouTube stopped appending for ~10 s,
    then recreated its MediaSource at the live edge.
- `bench-new/test_mse_live.py` (offline, 13 h timestampOffset, live-style append and remove,
  seek back and ahead, decoder release while paused): 10/10 pass. On the base build the first
  seek never completes.
- Bilibili live: continuous, one buffered range, ~25–30 fps across removals (before: 6–7 s
  holes after each removal).
- WPT media-source: no difference from the base build. servoshell unit tests 47/47.
  test_youtube, test_youtube_shorts, test_mse, test_media_release, test_media_autoplay and
  test_click_after_load pass.

## Gaps
- Twitch (fixed after this ADR, see PROGRESS.md 2026-11-25): its master playlist (usher.ttvnw.net) is blocked by content blocking. Disconnect lists
  ttvnw.net under "Analytics/Amazon" and twitch.tv only under the excluded "Content/Amazon",
  so `disconnect_to_abp` does not exempt twitch.tv. Exemptions should be per entity across all
  categories. With content blocking off, Twitch live plays (timeline from 0).
- In 200 s YouTube live never called `remove()`. Over hours, the store relies on eviction at
  100 MB; a multi-hour run has not been done.
- `seeked` fires before `loadeddata` on the first seek (readyState jumps 1 → 4).
- One AV1 live run stalled on upstream starvation (buffered end flat for ~10 s); cause not
  determined.
