# ADR-0043: Smooth script and CSS scrolling

Status: accepted (2026-11-30). Branch `agent/jank` 09ad07088e3, on `ferrate` e2af02866ed.

## Context
Every scroll a page triggered jumped: scroll-behavior was not parsed (Stylo pref off) and the
ScrollBehavior of scrollTo/scrollBy/scrollIntoView/scrollTop was dropped in
Window::perform_a_scroll. Anchor links on `html { scroll-behavior: smooth }` pages (Bootstrap
5), "back to top" buttons and scrollIntoView({behavior: 'smooth'}) jumped.

## Decisions
1. Script resolves the behavior (smooth; auto with the box's computed scroll-behavior, the
   root element's for the viewport; instant) and sends smooth scrolls to Paint
   (PaintMessage::ScriptScrollNodeTo). Paint animates them with ADR-0040's machinery: one
   refresh-driver observer, now a list of animations, one per scroll node.
2. Motion: Firefox's for CSSOM-View smooth scrolls, a critically damped spring
   (AxisPhysicsMSDModel, layout.css.scroll-snap.spring-constant 250, damping 1) in closed
   form. 90% of any distance in 0.25 s; ends at 0.61 s for 100 px, 0.82 s for 2000 px (2x).
   Retargeting keeps the velocity, clamped as Gecko's ClampVelocityToMaximum; the same
   destination leaves it alone; an instant script scroll or a user scroll of the same node
   ends it (other nodes keep animating).
3. Paint reports offsets as it animates (scroll events, intermediate scrollTop) with
   `smooth_scrolling`, so scrollend fires once at the end; the viewport gets scrollend too.
   A per-pipeline script scroll generation drops renderer offsets older than script's latest
   smooth/instant scroll (Gecko: scroll generations).
4. A paint keeps the repaint an observer requests during it; before, animations stopped on
   sub-pixel final steps (also ADR-0040's).
5. Paint waits up to 2 s for a node without a display list yet and re-clamps an element's
   destination when its scroll range changes (scrolls right after DOM changes, during load).
6. scrollIntoView accounts for inner boxes' pending smooth scrolls; focus() uses "auto".

## Results
WPT css/cssom-view, css-scroll-snap, css-overflow, css/cssom, dom/events/scrolling,
scroll-to-fragid, html/interaction/focus vs base: 132 better, 0 worse. New test
_mozilla/mozilla/smooth-scroll-retarget-and-events.html; bench-new/check_smooth_scroll.py
(WebDriver, 37 checks). Visual feel not checked on screen (screen locked).

## Left
prefers-reduced-motion (unsupported media feature); scroll promises; trackpad scrollend per
delta (no gesture phases); smooth scrollBy from the running destination (Gecko does).
Ported from Gecko (MPL-2.0), concepts and constants: AxisPhysicsMSDModel, IsFinished,
ClampVelocityToMaximum, layout.css.scroll-snap.* prefs.
