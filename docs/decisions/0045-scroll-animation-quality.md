# ADR-0045: Scroll animations follow the display; animation frame callbacks run once per refresh

Status: accepted (2026-11-30). Branch `agent/jank` ec658fd3c73.

## Context
ADR-0044 left two things open. Animated scrolls (Page Down, anchor links, `scrollTo({behavior:"smooth"})`)
did not look as smooth as Firefox's on screen: a first step of 280-400 px, refreshes without movement in the
middle of the animation, steps that seemed to go backwards. And one MotionMark run in seven collapsed to a
score of 16 after its start page had measured the display at 90 fps.

## Findings
1. Part of it was the measurement. smoothfeel's tracker scaled vertical movement with the horizontal
   factor (totals 1.117 times too large) and aliased on 40 px rows: the backward steps were not real.
2. A refresh without movement followed by a double step was real: after a new display list
   `Renderer::update()` was slow and Paint painted a frame that had finished during the paint instead of
   the newest one announced before it.
3. The first step was too large: the animation started at input time, was sampled one frame ahead, and the
   display link took time to start, so the first sample was 29-45 ms into a 150 ms ease-out curve (65% of
   the distance in the first refresh).
4. Firefox's keyboard curve is Gecko's `ScrollAnimationBezierPhysics`: cubic-bezier(0.25, 0, 0.6, 1) over
   150 ms, mouse wheel 50-200 ms adaptive.
5. `requestAnimationFrame` could run faster than the display, on builds before ADR-0044 too. Paint sent an
   immediate tick whenever a document went from "no animation" to "animating", so a callback re-requested
   from `setTimeout` ran thousands of times a second; and script's own 60 Hz timer and Paint's vsync ticks
   both ran callbacks, 73-83 a second on a page that changed the DOM while loading. MotionMark's start page
   read 90 fps in 2 of 12 launches.
6. Refresh-driver observers were notified in the order they were added, so a page's rAF loop could see
   last frame's `scrollY` during a smooth scroll (751, 751, 1517).
7. `effect.updateTiming()` never asked for a rendering update; it only worked because of the immediate
   tick in (5).

## Decisions
1. Paint paints the newest frame announced before the paint. (2665be02c26)
2. Smooth scrolls are sampled at the frame start, beginning one frame before the first frame; frame starts
   follow the vblank, not the display-link callback's delay; a frame interval ignores gaps longer than one
   frame. (317ab4e977d, e5727283418, e846889f21d)
3. Keyboard and wheel smooth scrolls use Firefox's Bézier curve and durations. (87e698286c9)
4. Paint ticks animations once per display frame, painted or not, with no immediate tick; script's 60 Hz
   timer is gone. Animation frame callbacks run only at a rendering opportunity: a tick from Paint, or no
   tick for 25 ms. (accac658a6a, d1ef0c125e1)
5. Animations themselves (CSS, Web Animations: pending play/pause tasks, finish checks) are updated at
   every rendering update, as before. A first version of (4) gated them too; Paint only ticks while it
   knows something is animating, so ready/finished promises never settled and nine web-animations tests
   timed out (subtests PASS 2548 -> 2504). When a rendering update leaves callbacks for the next tick,
   script sets a timer so they run at the latest when ticks have stopped. (3af27173fb7)
6. `updateTiming()` asks for a rendering update. (901aba49733)
7. Observers that tick script are notified after the others, so a frame's scroll offset reaches script
   before its tick. (ec658fd3c73)
8. Not done: precompiling WebRender's shaders (`gfx_precache_shaders`). The first use of a shader stalls
   one frame by 9-11 ms in every fresh process (Wikipedia `scrollTo`: one still refresh, then a double
   step); precaching removes it but the first present moves from 260 to 411 ms after launch.

## Results (60 Hz MacBook Air M4)
- smoothfeel local page, 5-6 runs: anchor, scrollTo and key animations had 11-16 still refreshes and 9
  jumps before; after, most runs have none (anchor 8 in 6 runs, 4 runs clean; Firefox 0-3). Page Down
  steps 168, 128, 98, ... became a ramp like Firefox's.
- rAF callbacks per second on five test pages (plain, CSS animation, drawing, re-requested from
  `setTimeout`, DOM changes while loading): 60.2-60.3 on all; before up to 8000-23000 and 73-83.
- MotionMark start page detects 60 fps in 12 of 12 launches. MotionMark 1.3.1: 2915, 2987, 3005, 2939
  (the build before: 2503, and one collapse to 68 at "90 fps" in this round's A/B). Speedometer 27.5 -> 27.8.
- WPT css/css-animations, css-transitions, web-animations, html/webappapis/animation-frames, timers and
  the six directories of ADR-0044 against the build before: subtests PASS 6515 -> 6514, TIMEOUT 44 -> 44.
  The differences are `mousemove-between` (unstable on both: 5/10 and 4/10 passes) and one CRASH -> PASS.
- scrollfeel trackpad on yt-watch, Wikipedia and GitHub: unchanged; wheel notches 33-42 -> 40-47 moving
  refreshes.
- servoshell unit tests 47/47; e2e and the three scroll checks pass (see Left for the exceptions).
- Idle static page: 0 presents in 10 s.

## Left
- Refreshes still merge on screen now and then while Paint's presents are regular: the first frames after
  idle (egui paint 8-15 ms) and when the present lands late in the refresh. Firefox drops one per run on
  GitHub too.
- The shader stall in (8) is a trade-off for the owner to decide.
- GitHub does not scroll to a JS-created `#user-content-` anchor (before this ADR too).
- check_wheel_transaction failed once ("a gesture the page does not cancel scrolls") and then passed in
  every rerun on old and new builds; no mechanism found.
- check_smooth_scroll's "no jump" threshold (largest step < 400 px) is tight: the 4000 px curve peaks at
  about 388 px a frame.
- `test_session_restore.py` fails with a WebDriver 404 on builds before and after; not investigated.

Curve and durations from Gecko (MPL-2.0); see `THIRD_PARTY.md`.
