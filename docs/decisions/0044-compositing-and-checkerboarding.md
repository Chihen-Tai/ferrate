# ADR-0044: One present per refresh; wheel gestures wait for script once; checkerboarding re-measured

Status: accepted (2026-11-30). Branch `agent/jank` 5019790b209, on `ferrate` 09ad07088e3.

## Context
ADR-0040 left heavy pages scrolling at about 40 fps with "22-25 ms frames" and about 35% of the main
thread in glBlitFramebuffer, and udn/bilibili showing 27-46% blank blocks while scrolling.
Ctrl+Tab did not switch tabs while the URL bar had focus.

## Findings
1. The frames were not expensive. While scrolling bilibili, WebRender's render was 0.27 ms and the blit
   0.45 ms (median), but servoshell rendered and presented about 180 frames a second on a 60 Hz display:
   egui asks for a redraw on every input event. The extra frames filled surfman's surface pool and presents
   blocked until a vblank (p90 20 ms, up to 25 ms), 43% of the main thread, with scroll input waiting.
   The blit samples were the GL flush of WebRender's work landing in it.
2. A non-passive wheel listener anywhere in a document made every wheel event over it wait for script.
   YouTube has one and its script thread is 99% busy after load: all wheel events waited, scrolling
   stood still for 80-120 ms at a time.
3. udn's "27% blank" was scrollfeel's blank_max counting ad slots that content blocking leaves empty;
   the content itself was drawn. bilibili's blank share equals Firefox's (lazy-load placeholders).
   No code changed for checkerboarding.
4. `is_browser_shortcut_while_editing` required CMD_OR_CONTROL (Cmd on macOS), so with the URL bar focused
   egui used Ctrl+Tab for focus traversal.

## Decisions
1. servoshell presents at most once per display refresh: a redraw after a present in the same refresh
   waits for the next display-link vblank (`PresentPacing`). Resizes still draw at once. (c3d30255ba6)
2. Wheel events less than 500 ms apart form a gesture. Over a document with a non-passive wheel listener
   only its first event waits for script, at most 400 ms (Gecko's apz.content_response_timeout); if it is
   not canceled the rest scroll at once and reach script as not cancelable (Chromium's scroll latching);
   if it is, every event keeps waiting. (5a36742865b, bench-new/check_wheel_transaction.py)
3. Tab, PageUp and PageDown shortcuts check Control while editing. (1305752bce6)
4. Not done: rendering WebRender directly into the window surface. After (1) the main thread spends
   about 3 ms per frame in total, of which the blit is 0.6 ms.

## Results (60 Hz MacBook Air M4, load 1.6-4.9)
- scrollfeel, 3 interleaved runs per site: yt-watch trackpad 31-42 -> 64 moving refreshes of 64, longest
  still 83-116 -> 16 ms (Firefox 62-66, 16 ms). momo 10-15 -> 21-28 (Firefox 24-26). Mouse-wheel notches
  21-22 -> 40-42 moving refreshes (Firefox 44-46). bilibili presents during a swipe 717 -> 233 in 3.9 s.
- WPT dom/events, uievents, css/cssom-view, css-overflow, css-scroll-snap, html/interaction/focus
  (1983 tests) vs the build before: no regression (1 better, 2 unstable on both builds).
- e2e: 12 tests plus check_scroll_offsets, check_smooth_scroll, check_wheel_transaction pass;
  test_tab_shortcuts 8/8. servoshell unit tests 47/47.
- Idle static page: 0 presents in 10 s before and after.
- Before -> after: Speedometer 27.5/27.7/27.6 -> 27.6/27.6/27.9; cold start 247, 256 -> 230, 253 ms;
  blank-tab footprint 186.4, 191.6 -> 190.6, 187.2 MB. rAF and CSS animation: median interval 16.7 ms on both.
- MotionMark 1.3.1: before 2690, 2658, 2577, 2479, 2732; after 2695, 2557, 2657, 2763, 2799, 2816 and
  **one run of 16 ("@ 90fps")**. One collapse in 7 runs after, none in 5 before. Not explained.

## Left
- The MotionMark collapse above (frame-rate detection read 90 fps): check whether PresentPacing can let
  rAF run faster than the display.
- Animated scrolls (ADR-0040, ADR-0043) do not look as smooth as Firefox's on screen
  (bench-new/smoothfeel.py, same on the build before this ADR): the first step of a Page Down is 280-400 px
  (Firefox ramps 76-132), refreshes without movement inside the animation, steps backwards near the end.
- Not measured: the jank.py batch (earlier single-run regressions in rAF max on yt-watch and google and
  facebook FCP), 10 background tabs against Firefox, video frame pacing, typing latency.
- Wheel notches still have one-frame stills (Firefox 0); the display link follows the screen the window
  opened on; wheel transactions are time-based (servoshell does not pass gesture phases).
Concepts from Gecko (MPL-2.0) and Chromium (BSD); no code copied.
