# ADR-0039: Cloudflare Turnstile rendering — shadow-root style invalidation, inline SVG root opacity

Status: accepted (2026-11-25). Branch `agent/cf`.

## Context
dcard.tw's Cloudflare interstitial showed only the Cloudflare logo and links; no checkbox.
The Turnstile widget lives in a closed shadow root in the page, with an iframe to
challenges.cloudflare.com whose own <body> carries a closed shadow root holding a <style> and the
widget markup.

## Findings and decisions
1. **<style> added to a shadow root after its first flush was never applied** (root cause).
   - Only `register_shadow_root` set `Document::shadow_roots_styles_changed`. Adding a sheet
     (`ShadowRoot::add_owned_stylesheet`) or removing a <style> did not, so Turnstile's sequence
     (attachShadow, a reflow, then appendChild(style)) left the widget unstyled: SVG icons at
     300px in default black, no checkbox. Removing a <style> likewise left its rules applied.
   - Fix (`75acf948855`): both paths call `ShadowRoot::invalidate_stylesheets`, as
     `HTMLLinkElement` already did on removal. Document sheets are unaffected (they reach the
     stylist directly).
   - Tests: `_mozilla/shadow-dom/style-element-after-layout.html`; upstream
     `css-shadow/shadow-shared-style-cache-001.html` and
     `shadow-host-removal-invalidation.html` now pass.
2. **Outer <svg> opacity applied twice** (from ADR-less commit 8a1ac812e72).
   - The serializer wrote the root's opacity (computed, plus its copied style attribute) for resvg
     while layout also paints the box's opacity. An <svg> animating opacity from 0 stayed invisible
     because style-only changes don't re-serialize. Turnstile's success badge was missing.
   - Fix (`94a27dcea03`): the root gets neither; its computed inherited properties already cover the
     rest. Test: `_mozilla/svg/inline-svg-root-opacity.html`.
3. **Not engine bugs**: simplecss "@media rule is not supported" (SVG icon <style>, unrelated);
   iframe sandbox/allow, CSP + trusted types, cross-origin postMessage and blob: workers all
   work.

## Result
The widget renders with Firefox's structure for the documented test sitekeys (checkbox, success,
footer). On dcard under WebDriver the managed challenge stays at "Verifying…" then
"Stuck? Troubleshoot", with no script errors; Firefox under Marionette is not challenged at all by
dcard, so the real challenge flow could not be compared. Per the task boundary, investigation
stopped there: Cloudflare's verdict is its policy.

## Left
- Inline SVG is not re-serialized on descendant style/animation changes (Turnstile's check mark
  stroke-dashoffset animation never draws; the badge is a plain green disc).
- API gaps versus Firefox, all pref-gated or unimplemented in Servo: OffscreenCanvas, indexedDB,
  caches, Permissions, Notification, WebGL2, visualViewport, navigator.storage/locks/
  mediaDevices/serviceWorker, document.fonts.check, screen.orientation,
  HTMLIFrameElement.allow, navigator.webdriver (undefined instead of true/false).
- (Fixed after this ADR: now "zh-TW".) navigator.language was "zh-Hant-US" (Firefox: "zh-TW"); Turnstile's lang=auto then sometimes
  picks Simplified Chinese.
- test_youtube.py's search check uses `ytd-video-renderer`; YouTube's A/B variant
  `yt-lockup-view-model` makes it fail spuriously.
