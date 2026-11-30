# ADR-0048: Message events in workers and on MessagePorts have an empty origin

Status: accepted (2026-11-30). Branch `agent/cf` c85bcc101ab.

## Context
In normal use (no WebDriver) dcard.tw's Cloudflare interstitial stayed at "Verifying…" and then
"Stuck?". ADR-0039 had only seen this under WebDriver and stopped there.

## Findings
1. After the challenge iframe's first `POST /cdn-cgi/challenge-platform/.../fo/` (200) Ferrate sent no
   further request; Firefox goes on with `/pat/`, `/i/`, `/ci/` and a second `/fo/`. The iframe's script
   thread was idle and polling.
2. The iframe hands its checks to a blob worker whose handler is
   `onmessage=function(e){e.isTrusted&&''===e.origin&&null===e.source&&eval(...)}`.
   HTML's message port post message steps give such events an empty origin. Ferrate filled in the
   sender's origin, so the worker never ran or answered. The same was true for MessagePort.
   Upstream `workers/postMessage_event_properties.htm` was expected to FAIL for this.

## Decision
Dedicated workers and MessagePorts dispatch message events with an empty origin (c85bcc101ab). Test:
`_mozilla/mozilla/worker-message-event-origin.html`; the upstream test's FAIL expectation is removed.
Nothing is specific to Cloudflare, and nothing about the browser's identity is changed.

## Results
- dcard.tw, plain launch with a fresh profile, Firefox alongside: before 3 of 3 stuck; after 10 of 11
  reach the "Verify you are human" checkbox and 1 of 11 shows an empty widget (not explained). Firefox
  is not challenged in 10 of 12 launches and gets the same checkbox in 2. The checkbox was not clicked.
- WPT workers and webmessaging (502 tests): all as expected; against the build before, two subtests
  FAIL -> PASS and nothing else. servoshell unit tests 47/47; 10 e2e tests pass.

## Left
- Turnstile's invisible mode (dash.cloudflare.com/login) now runs to the end but the server answers
  `fail` 600010 while Firefox gets a token. The upload is encrypted; the signal is not known. This is
  Cloudflare's verdict on the client, so some sites will still not pass.
- `navigator.webdriver` as a boolean per the WebDriver spec was tried and not merged: it changes nothing
  for Cloudflare and under WebDriver made `test_youtube.py` fail (video stalls after a seek).
- IntersectionObserver in a cross-origin iframe never reports an intersection. `navigator.appVersion` is
  "4.0" (the specification: "5.0 (..."), `navigator.platform` is "Mac" (other browsers: "MacIntel").
- The request to brunhild.challenges.cloudflare.com (IPv6 only) is reported as "CORS check failed" on a
  machine without an IPv6 route.
