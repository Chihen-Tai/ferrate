# ADR-0040: Responsiveness — scrolling without waiting for script, animated keyboard and wheel scrolling

Status: accepted (2026-11-30). Branch `agent/jank`, merged with `ferrate` cb6521c20d4.

## Context
Ferrate felt slow and laggy in everyday use. Benchmarks (ADR-0025..0039) did not show it, so this
work measured what a person sees: bench-new/scrollfeel.py records the content area at 60 fps
(ffmpeg avfoundation) while real Quartz scroll events (bench-new/osinput.py: a trackpad swipe with
gesture and momentum phases; mouse-wheel line notches) and Page Down keys reach the browser, and
measures from the pixels how many display refreshes moved and how long content stood still.
bench-new/jank.py covers load, input, tab and back/forward timings; FERRATE_JANK_LOG logs
main-thread handlers and presents. Firefox runs side by side through Marionette.

## Findings and decisions
1. Wheel scrolling waited for the page's script thread (root cause of "freezes under the finger").
   Paint now scrolls at once unless the document under the pointer has a non-passive wheel or
   mousewheel listener (script reports it once per document). Wheel, mouse-move and scroll hit
   tests use WebRender's shared hit tester for the last frame; scroll transactions skip the scene
   builder, and an AsyncPropertySampler feeds the latest offsets (zero included) to every frame
   build so a scene from an older display list cannot restore an older offset. Script applies
   renderer offsets after pending input events so a wheel event still targets the page as it was
   (Gecko: content gets input and APZ offsets in order).
   Busy page (150 ms task every 200 ms): 30 -> 67 of 67 frames moving, 3x150 ms freezes -> none
   (Firefox 68). zh.wikipedia right after load: 2 -> 60 moving frames (Firefox 65).
   Commits dddac6c30a3, 950275889fa, 5a0f767c567.
2. Keyboard and mouse-wheel scrolling jumped. Paint animates them over 150 ms ease-out (Firefox's
   general.smoothScroll.*.durationMaxMS) from a refresh-driver observer; root-viewport keyboard
   scrolls are left to Paint; servoshell marks winit line deltas as WheelMode::DeltaLine.
   3 Page Downs: 3 -> 22-24 moving frames (Firefox 28-29); 6 wheel notches: 6 -> 37-40, gaps
   116 -> 17 ms (Firefox 46, 0). Commit 79fae9269a1.
3. Dropped: applying scroll events once per vsync (as Gecko and Chromium sample input) made
   trackpad scrolling move on every other refresh here; Ferrate applies them as they arrive.

## Results
WPT dom/events, uievents, css/cssom-view, css-scroll-snap, css-overflow, scroll-state container
queries, scroll anchoring, _mozilla/mozilla: identical to the base build. Speedometer -2.4% vs base,
+1% vs ferrate HEAD (noise); cold start +2.3%; blank-tab memory -1%.

## Left
Main-thread compositing (glBlitFramebuffer submit about 35% of the main thread while scrolling;
22-25 ms frames on heavy pages, about 40 fps); checkerboarding on long pages; slower loads on
YouTube and Wikipedia; background tabs slow the foreground load 3-9x; no script smooth scrolling;
no overscroll. Measurements after 2026-11-30 03:28 lacked Firefox: the screen locked (harness now
holds caffeinate -d).
No code was copied. Gecko APZ (sampler, hit testing, input ordering) and Firefox's smooth-scroll
durations were concept references.
