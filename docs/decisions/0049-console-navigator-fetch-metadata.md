# ADR-0049: console output runs no page script; NavigatorID, Fetch Metadata and reload per specification

Status: accepted (2026-12-01). Branch `agent/cf` 84546014378.

## Context
After ADR-0048 dcard.tw's Cloudflare challenge runs to the end, the owner's click passes, and the next
navigation is answered with 403 and the challenge again, in a loop. A log of the owner's own run showed
that `cf_clearance` is set for dcard.tw, stored, and sent with the next `GET /f`. The cookie round trip
works; the server does not accept the clearance. Its inputs are encrypted, so the work was limited to
deviations from the specifications that a server can observe.

## Findings and decisions
1. `console.log` ran page script (7caba8d0943). Formatting an argument called getters, proxy traps,
   `toString` and DOM `toJSON`. The challenge logs Error objects with getter `name`/`message`/`stack`,
   elements with a getter `id`, and proxies, to see whether the console reads them; Firefox triggers
   none. Arguments are now printed from own property descriptors only: accessors print as placeholders,
   proxies as their class. Test `_mozilla/mozilla/console-log-no-side-effects.html` (35 subtests).
2. NavigatorID in HTML's Gecko compatibility mode (71af444668a): `appVersion` "4.0" -> "5.0 (Macintosh)",
   `platform` "Mac" -> "MacIntel", `oscpu` added, `oscpu` and `taintEnabled()` on Window only. These
   follow from the User-Agent string the engine already sends (upstream Servo's).
3. Navigation requests (0f84d9aaf0b): a navigation from the browser UI or the command line sends
   `Sec-Fetch-Site: none` and `Sec-Fetch-User: ?1` (was `cross-site`, no user header); reload keeps the
   original navigation's initiator and referrer (was `same-origin` with the page as its own Referer).
4. `Upgrade-Insecure-Requests` was sent only to HSTS hosts, the one case where it may be omitted; the
   condition was inverted (84546014378).
Nothing is specific to Cloudflare; no identity value is invented.

## Results
- servoshell unit tests 47/47, servo-net 405/405. WPT console, fetch/metadata, the-navigator-object,
  referrer-policy/generic, workers, navigating-across-documents (660 tests): 655 as expected; the five
  others give the same unexpected results on the build before (stale expectations, not changed here).
  19 e2e tests pass; `test_settings.py` fails as before.
- dcard.tw, the owner's run on this build: unchanged. Each round ends with 403 and a new challenge.
- Turnstile's invisible mode on dash.cloudflare.com still fails; retries in 30 s went from 18 to 2.

## Left
- dcard.tw is not usable. The clearance is issued and refused; no further client-side deviation is
  known that the challenge flow touches. Ruled out with evidence: User-Agent consistency between the
  header, window and workers; Accept-Language versus `navigator.languages`; the exceptions seen in the
  challenge's iframe and worker (its own probes, e.g. `String.fromCodePoint(-1)`); IntersectionObserver
  (not used before the click). Not done on purpose: imitating another browser's error messages or
  stubbing APIs the engine does not have.
- IntersectionObserver in a cross-origin iframe never reports an intersection.
- The blank widget seen once in 17 launches is not explained.
- Five WPT expectations in fetch/metadata and navigating-across-documents are stale.
