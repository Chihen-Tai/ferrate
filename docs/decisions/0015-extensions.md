# ADR-0015: WebExtensions — one extension event loop, sandboxed content scripts, DNR in net

Status: accepted (2026-11-21), branch `agent/ext`; follow-up (uBlock Origin, Bitwarden, wake-up,
isolation hardening, more APIs) on `agent/ext2`

## Context
- Ferrate must install and run the extensions people use today: Chrome Web Store extensions
  (Manifest V3, CRX3) and AMO extensions (XPI, MV2 and MV3). Must-work targets, in order: uBlock
  Origin Lite (DNR), Dark Reader (content scripts, CSS, storage, popup), Bitwarden; then uBlock
  Origin (MV2, blocking webRequest).
- Servo had none of it: no extension origins, no way for script to talk to the embedder outside
  WebDriver, no isolated worlds (one reflector per DOM object, every realm's global is a DOM
  global), no request-rule engine besides the built-in content blocker (ADR-0002).
- Hard rules: one extension process / event loop for all extensions; no cost when none is
  installed; no user-agent spoofing; licenses first.

## Decision

### 1. Packages (`ports/servoshell/extensions/package.rs`, `manifest.rs`)
- CRX2 and CRX3 are parsed and **verified**: the CRX3 protobuf header (`CrxFileHeader`) is read
  with a small hand-written protobuf reader; every RSA (PKCS#1 v1.5 SHA-256) and ECDSA (P-256
  SHA-256) proof is checked against `"CRX3 SignedData\0" ‖ len ‖ signed_header_data ‖ archive`
  with aws-lc-rs (already linked via rustls); the extension id is derived from the key whose
  SHA-256 matches `signed_header_data.crx_id`, and a CRX whose signature does not verify is
  refused. `publisher_signed` (the Chrome Web Store key, hash from Chromium's
  `crx_verifier.cc`) is recorded. Store installs also require the verified id to equal the
  requested one. CRX2 SHA-1 signatures are verified too. A CRX3 header that contains a zip
  end-of-central-directory marker is refused (Chromium rule).
- XPI/zip: a minimal zip reader (stored + deflate via flate2, CRC and size checks, zip64 refused,
  1 GiB inflate cap, zip-slip paths refused). AMO signatures (PKCS#7 `META-INF/mozilla.rsa`) are
  **not** verified: XPIs install like unpacked extensions, after the permission prompt.
- `manifest.json` (MV2/MV3, comments and trailing commas tolerated), `browser_specific_settings`,
  `__MSG_*__` localization with `default_locale` fallback and Chrome's placeholder rules.
- Ids: CRX → key hash; XPI → `gecko.id` (else a random `…@ferrate`); unpacked/zip → `key` if
  present, else Chrome's path hash. Files live in `<config>/extensions/<id>/` (unpacked
  extensions stay where they are), state in `extensions/index.json`, per-extension data in
  `extensions/data/<id>/`. Enable, disable, remove and pin persist.
- Install routes: `--install-extension <path>` (repeatable, no prompt, for tests), and in
  about:addons "Install Add-on From File…", drag and drop of `.crx`/`.xpi`/`.zip`, "Load
  Unpacked…" and "Chrome Web Store URL or ID". UI installs show the permission prompt (Chrome's
  wording: "Read and change all your data on all websites", "Block content on any page", …).

### 2. Chrome Web Store downloads
- By id or store URL, through the public update endpoint other Chromium-based browsers use:
  `https://clients2.google.com/service/update2/crx?response=redirect&prodversion=140.0.0.0&acceptformat=crx2,crx3&x=id%3D<id>%26uc`,
  fetched with Servo's own HTTP client (`net::fetch_url`), so no second TLS stack.
- `prodversion=140.0.0.0` is truthful: it is the Chromium extension API level Ferrate emulates
  (`CHROMIUM_API_LEVEL` in `extensions/mod.rs`; MV3 with `declarativeNetRequest`, `scripting`,
  `action`, `offscreen`, `storage.session`). The request carries no Chrome user agent and no
  other identification; nothing pretends to be Chrome or Firefox. AMO is used only through files
  the user downloads.
- **Open question for a human (to go in PROGRESS.md "待決事項"):** whether downloading from the
  Chrome Web Store this way complies with its Terms of Service. The endpoint is public and used by
  other Chromium-based browsers, but Google's terms address Chrome; Ferrate should not ship
  store installs until someone with authority decides. AMO's terms allow installing add-ons into
  non-Firefox browsers by file; there is no automated AMO download.

### 3. Origins (`components/url/origin.rs`, `extensions/mod.rs`)
- `chrome-extension://<id>/` and `moz-extension://<uuid>/` are tuple origins (the `url` crate
  makes every non-special scheme opaque), serialized without a port; `location.origin` matches.
- A servoshell `ProtocolHandler` serves both schemes from the files, marked fetchable and
  secure. Loads from another origin get only `web_accessible_resources` whose `matches` cover
  the initiator; browser-initiated navigations (no origin) are allowed. HTML responses carry the
  manifest's CSP (MV3 default `script-src 'self' 'wasm-unsafe-eval'; object-src 'self'`). The CSP
  crate also derives origins from the `url` crate, so `'self'` is rewritten to name the
  extension origin explicitly. MV2 pages without a manifest CSP get Firefox's MV2 default
  (`extensions.webextensions.default-content-security-policy`), which allows WebAssembly:
  `script-src 'self' 'wasm-unsafe-eval' blob: filesystem:; object-src 'self' blob: filesystem:`.
- `background.scripts` and `background.service_worker` are served as a generated
  `_generated_background_page.html`.
- **Cross-origin reads (Chrome's rule):** fetches from an extension origin to a URL its
  `host_permissions` cover are not subject to CORS (`net::dnr_hook::extension_may_read`, checked
  in `main_fetch` next to the same-origin case; one read lock, `None` without extensions).
  Content scripts keep the page's origin and its CORS rules.

### 4. One extension event loop, backgrounds as hidden pages
- The constellation maps every `chrome-extension:`/`moz-extension:` load to one event-loop key,
  so **all extension documents of all extensions (backgrounds, popups, options, offscreen
  documents) share one script thread** (one content process with `-M`), whatever the
  same-site rules of ADR-0005 say. Script never throttles or freezes extension documents.
- Background contexts are hidden `WebView`s owned by the extension host
  (`ports/servoshell/extensions/host.rs`), not tabs. MV2 background pages and persistent pages
  live as long as the extension is enabled.
- **MV3 service workers run as a hidden page** (Servo's ServiceWorker is not usable for this:
  no extension scheme, no lifetime control). The page gets the worker globals extensions touch:
  `registration`, `clients`, `skipWaiting`, and `importScripts` (synchronous XHR, then a
  native `importScript(source, url)` given only to the shim of extension pages, which evaluates
  same-origin sources as a classic script: an inserted inline script would be refused by the
  extension's CSP). Event pages and service workers are **suspended after 30 s without
  activity** (no API calls, no pending replies, no open ports, no offscreen document).
- **Wake-up (as Chrome does for MV3 service workers):** every `addListener` in an extension page
  is announced to the host (`events.listen`, with a listener id); the host counts the background
  page's listeners per event and keeps them while it is suspended. An event for a suspended
  background with a listener (`tabs.*`, `webNavigation.*`, `storage.onChanged`,
  `contextMenus.onClicked`, `commands.onCommand`, webRequest, …) starts it and is queued until its
  scripts have run (`DOMContentLoaded`); so are runtime messages, `connect`, alarms and action
  clicks. Events reaching a background that is still starting are queued, not lost. A restarted
  page registers its listeners again, replacing the old set. Each delivered event resets the
  30 s idle timer.
- Nothing extension-related starts without an enabled extension: no index file means one failed
  `stat` at startup; the script hooks are one registry-pointer check; the host's per-spin hook
  returns at once.

### 5. Bridge and APIs
- Script → embedder: `EmbedderMsg::ExtensionMessage(webview, sender, payload)` →
  `WebViewDelegate::notify_extension_message`. Embedder → script:
  `WebView::send_extension_command(target, command)` → constellation → the frame's script thread
  (`Deliver`, `Execute`, `InsertCss`, `RemoveCss`).
- The **sender identity is filled in by script**, never by the caller: the extension id comes
  from a reserved slot of the native `send` function created for that world, the frame and URL
  from the window. Only extension-scheme documents (and `servo:addons`, as the pseudo-extension
  `__addons__`) get a main-world bridge; web pages never do.
- The API surface is a JS shim (`extensions/api.js`) installed in each world before any page
  script runs; it turns calls into JSON requests and dispatches the host's events. Events with
  per-listener filters (webRequest) carry the ids of the listeners whose filter matched, and
  only those run. `chrome.*`
  and `browser.*` are the same object and return promises when no callback is given. APIs Ferrate
  does not implement are absent (undefined), so feature detection works. Content scripts get
  only `runtime` (messaging, ports, `getURL`, `getManifest`, `id`), `storage`, `i18n`; the host
  rejects anything else from a content-script sender.
- The host keeps storage (`storage.local`/`sync` as JSON files, `session` in memory, with
  `onChanged`), routes `runtime.sendMessage`/`tabs.sendMessage` (replies, "no receiver" errors,
  10 s timeout) and ports, and implements tabs, windows, action/browserAction/pageAction state,
  scripting, DNR, webRequest, alarms, permissions, commands, offscreen, management, contextMenus
  and notifications as far as listed under "API coverage" below.

### 6. Content scripts and isolated worlds (`components/script_bindings/sandbox.rs`, `components/script/extensions.rs`)
- Each extension gets, per frame, a **sandbox global**: a second global object in its own
  realm, in the page's compartment, with its own standard library (`Object`, `Array`, `JSON`,
  `Promise`, …) and its own global variables. Its prototype is the page's Window, so DOM names
  (`document`, `HTMLElement`, `setTimeout`, `location`) resolve to the page's objects; Servo
  treats the sandbox as that Window (its DOM-object slot points at the same Rust `Window`, its
  class is a copy of Window's DOM class without the finalizer, and a reserved slot keeps the
  Window alive), so promise jobs, callbacks and DOM methods called with the sandbox as `this`
  work. `eval`/`Function` are refused in sandboxes (Chrome's MV3 isolated-world CSP).
- The API shim of extension pages is installed when the document object is initialized, before
  any parsing. `content_scripts` (and `scripting.registerContentScripts`) run at
  `document_start` (when the document element is inserted, as in Chromium, so
  `document.documentElement` exists), `document_end` (readiness
  "interactive", before `DOMContentLoaded`) and `document_idle` ("complete"), with match
  patterns, `exclude_matches`, globs, `all_frames` and `match_about_blank` /
  `match_origin_as_fallback` for `about:blank`/`about:srcdoc` frames that were navigated to.
  `world: "MAIN"` scripts run in the page's own global without APIs. Manifest CSS and
  `insertCSS` add author-level stylesheets to the document's stylist without DOM nodes.
  The run stage is tracked per document, so `all_frames` `document_start` scripts also run in a
  frame whose document replaced its initial `about:blank` (which shares the Window).
  Registrations accept `{code}`/`{file}` entries and `persistAcrossSessions: false`; Firefox's
  `contentScripts.register` (moz-extension pages) is a session-only registration.
- **Hardening (agent/ext2):**
  - The sandbox has **its own copies of the Window's IDL members and of EventTarget's methods**
    (`fetch`, `setTimeout`, `atob`, `getComputedStyle`, `location`, `document`,
    `addEventListener`, `dispatchEvent`, …): same natives, functions created in the sandbox
    realm, defined lazily by the sandbox's resolve hook from a name table built once from the
    generated binding tables (codegen makes those tables `pub(crate)`). A page that replaces
    `window.fetch` or `EventTarget.prototype.addEventListener` does not reach content scripts
    that call them unqualified or through `window`.
  - **`window` is the sandbox.** Wherever DOM code returns the sandbox's own WindowProxy to script
    running in the sandbox (`window`, `self`, `top`, `parent`, `frames`, `document.defaultView`,
    `event.source`, …; decided in `Reflector::to_jsval` from the innermost scripted caller's
    global), the sandbox is returned instead. So `window.foo = …` stays private, and
    `window.top === window`, `self === window` and `event.source === window` (for the
    frame's own messages) still hold. Cost: one relaxed atomic load per DOM-object conversion
    until the first sandbox exists, then a class check for WindowProxies only.
- **Security consequences (stated plainly):**
  - The page cannot see content-script globals or `chrome.*`, cannot tamper with the content
    script's builtins, its Window members or EventTarget methods, and does not receive its
    `window.foo` writes (all verified by test).
  - **Node prototypes are still the page's (no per-world reflectors, no Xrays).** Servo has one
    reflector per DOM object, created in the object's own global, so `node.appendChild`,
    `element.textContent`, `document.querySelector`, … in a content script resolve through the
    page's `Node.prototype`/`Element.prototype`/`Document.prototype`: a page that replaces those
    sees the arguments content scripts pass and can lie to them. Chrome (separate wrappers per
    world) and Firefox (Xrays) prevent this; Ferrate does not. Giving the sandbox its own
    interface objects would not help: nodes would keep the page's prototypes.
  - Sandbox and page share a compartment. A page that obtains a content-script function (for
    example from an object a content script hands it) can call it and read objects it reaches,
    but cannot compile code in the sandbox (no `eval`/`Function`). New with the `window`
    mapping: a content script that passes `window` itself to the page (in an event's `detail`,
    say) now hands it the sandbox global, `chrome.*` included; before, it handed the page's own
    WindowProxy.
  - Methods on the sandbox's own copies act on the same Rust Window, so shared Window state
    (`onmessage`, `name`, timers' owner) is still shared, as in Chrome.
  - Upgrade path: per-world reflectors (Chrome's model) or a CCW-based sandbox with an opaque
    wrapper policy (needs a custom SpiderMonkey wrapper class in `mozjs_sys`'s glue).

### 7. declarativeNetRequest (`components/net/dnr.rs`, `dnr_hook.rs`)
- Evaluated both options. Translating DNR rules into adblock-rust filters would reuse a tuned
  engine, but loses DNR's numeric priorities (uBO Lite's static rules use 10/20/30/40 with
  block-over-allow at 40), `allowAllRequests`, per-rule ids for `getMatchedRules`, redirect
  transforms and header rules. **Decision: a DNR matcher next to the content blocker in net**,
  with Chromium's semantics (urlFilter syntax, request/initiator domain lists with suffix
  matching, `domainType` via the public suffix list adblock already links, resource types and
  methods, priority and action tie-breaks, redirect `extensionPath`/`url`/`transform`/
  `regexSubstitution`, `upgradeScheme`, request-header `modifyHeaders`). Rules are indexed by
  request domain, by the rarest URL token, and by initiator domain.
- `main_fetch` applies it right after HSTS/HTTPS-Only, before the content blocker: block → a
  network error; redirect/upgrade → the request URL is rewritten in place (the extension
  protocol handler then serves `web_accessible_resources`). `allowAllRequests` on a main frame
  exempts the whole tab (per-tab, not per-frame).
- Static rulesets are parsed once per (extension, ruleset) and cached; enabled rulesets and
  dynamic rules persist per extension; session rules are in memory.

### 8. webRequest (MV2)
- Through Servo's existing per-request interceptor (`WebViewDelegate::load_web_resource`): a
  load runs through `onBeforeRequest` (cancel, or redirect to the extension's own resources),
  blocking `onBeforeSendHeaders` (cancel, or `requestHeaders`: the interceptor answers the new
  `WebResourceResponseMsg::ContinueWithHeaders`, so net sends the request with them) and
  `onSendHeaders` (informational). Only background pages' listeners count; each listener's
  `urls`/`types` filter is checked per listener (the shim used to call every listener of an
  event, so uBlock Origin's guard for its own resources cancelled every request).
- `onHeadersReceived`: while any extension listens, net's `main_fetch` asks the embedder about
  the final response's headers before CORS filtering (`NetToEmbedderMsg::
  WebResourceHeadersReceived` → `WebViewDelegate::notify_response_headers(ResponseHeaders)`),
  and the answer cancels the load or replaces the headers; otherwise the hook is one relaxed
  load per fetch.
- Listeners that do not answer within 2 s let the load continue. Without listeners the host
  returns the load untouched. Requests from extension pages are never shown to webRequest.
  Subresources are attributed to `frameId` 0 (Servo does not say which frame a request comes
  from).

### 9. UI (`desktop/extensions_ui.rs`, `resources/resource_protocol/addons.html`)
- Firefox's puzzle button (`extension.svg`) opens the unified extensions panel (list, pin, open,
  "Manage extensions"); pinned action buttons show icons and badges (text and colors from
  `action.*`). Action popups are `WebView`s with their own offscreen rendering context, drawn
  under the button and sized to their content within 25×25…800×600; input over the popup goes to
  it, a click outside or Escape closes it.
- `about:addons` (`servo:addons`): enabled/disabled lists, enable/disable toggle, Options, Pin,
  Remove, install from file, drag and drop, load unpacked, Chrome Web Store URL or ID, and the
  permission prompt.
- `contextMenus`: top-level items whose `contexts`, `documentUrlPatterns` and
  `targetUrlPatterns` match the clicked element follow the built-in items in the page context
  menu (`desktop/dialog.rs`); choosing one fires `contextMenus.onClicked`.
- `commands`: `suggested_key` shortcuts (the `mac` entry on macOS, where `Ctrl` means Command, as
  in Chrome) are matched before the page sees the key; `_execute_action` /
  `_execute_browser_action` open the action.
- `notifications.create` posts a macOS notification with `osascript` (texts passed as
  arguments, never as script source); elsewhere it is logged.

## Results
- `bench/test_extensions.py`: 40 checks on handwritten fixtures (`bench/fixtures/extensions/`,
  MPL-2.0): content scripts at all three `run_at` points, isolation (page cannot see content
  globals or `chrome`, page edits to builtins do not leak in, no `eval`), messaging both ways,
  ports, storage, i18n, web-accessible resources, DNR block and redirect, MV2 blocking
  webRequest, an extension page with `onInstalled` and service-worker globals, `tabs.sendMessage`,
  `scripting.executeScript`/`insertCSS`, badges, about:addons disable/enable, and a service
  worker suspended after 30 s and woken by a message.
- `--real` (6 more checks) downloads **uBO Lite** and **Dark Reader** from the Chrome Web Store
  through the CRX endpoint: on a local page uBO Lite blocks Facebook's pixel and replaces
  AdSense and GPT with its inert stubs while the page's own script loads; Dark Reader injects its
  styles and turns the page dark (`rgb(24, 26, 27)`). 46/46 pass.
- Follow-up (`agent/ext2`): 55 fixture checks (adds: page overrides of `window.atob` and
  `EventTarget.prototype.dispatchEvent` unseen by content scripts, `window.foo` private,
  `window`/`self`/`top`/`defaultView`/`event.source` identities, `all_frames` `document_start`
  in a subframe, a service worker woken by `tabs.onUpdated`, `tabs.onCreated`,
  `onBeforeSendHeaders`/`onHeadersReceived` header changes, per-listener filters, cookies
  set/get/getAll/remove). `--real` adds **uBlock Origin** (AMO XPI): the page loads, AdSense is
  replaced by uBO's stub, GPT and Facebook's pixel are blocked, and a cosmetic filter (a user
  filter written through uBO's dashboard messaging, since EasyList has
  `@@://127.0.0.1$generichide`) hides its element; and **Bitwarden** (Chrome Web Store): the
  Angular popup renders and reaches the login screen (`#/login`, email field). 69/69 pass.
- Root causes found: uBlock Origin — (1) the shim called every `webRequest.onBeforeRequest`
  listener regardless of its filter, so uBO's guard for its own `web_accessible_resources`
  (cancel unless `?secret=`) cancelled every request, main frames included; (2) Servo had no
  `requestIdleCallback`, which uBO calls on its filtering path (`updateToolbarIcon`), so every
  listener threw and nothing was blocked (now implemented in script: callbacks run as a timer
  task after queued tasks, with a 50 ms `IdleDeadline`); also its MV2 CSP refused WebAssembly
  and `browser.contentScripts` was missing. Bitwarden — (1) `importScripts` inserted inline
  scripts that the MV3 CSP refused, so its webpack chunks and SDK never loaded (`e[r] is
  undefined`); (2) its background's `fetch` to its server failed CORS (extension pages must read
  hosts in their host permissions).

## Costs
Measured with `bench.py`'s method (`phys_footprint` of the process after a local page's `load`,
median of 3 cold starts, extensions pre-installed in the profile; 10-core M-series Mac, other
builds running, so ±10 ms / ±8 MB noise):

| | cold start to `load` | footprint at 10 s | at 45 s (service workers suspended) |
|---|---|---|---|
| no extension | 166 ms | 199 MB | 193 MB |
| uBO Lite | 196 ms | 259 MB (+60) | 235 MB (+42) |
| Dark Reader | 186 ms | 216 MB (+17) | 179 MB (±0) |
| uBO Lite + Dark Reader | 238 ms | 289 MB (+91) | 248 MB (+56) |

- **No extension installed:** unchanged. Same build, n=5: 188 ms / 208.3 MB vs the main tree's
  194 ms / 208.6 MB; thread count identical (no extension event loop, no host threads).
- Most of the start-up difference is the extensions' `document_start` scripts running in the
  page before `load` (uBO Lite injects ~1.3 MB of scriptlets and cosmetic code into every page);
  extension start-up work itself was cut from ~100 ms to ~10 ms by compiling DNR rules off the
  main thread.
- Memory per extension: uBO Lite ≈ 40 MB with its worker suspended (8 MB compiled DNR rules for
  19k rules, its 1.3 MB `storage.local` held as JSON, the per-page sandbox with its injected
  scripts), ≈ 60 MB while the worker runs; Dark Reader ≈ 17 MB while its worker runs, nothing
  measurable once suspended. Before releasing allocator memory after DNR compiles and
  suspensions, uBO Lite kept ~75 MB.
- **Isolation hardening** (`agent/ext2`): defining all Window and EventTarget members on each
  sandbox up front cost ≈ 85 KB per sandbox (30 extensions × 20 frames, ~210 sandboxes:
  +18 MB); with lazy definition a sandbox costs only the members its scripts touch, within
  noise of no copies at all (254 vs 257 MB for the same 210 sandboxes). The `window` mapping
  costs nothing measurable.
- **No extension installed, after the follow-up** (`agent/ext2` with `ferrate` @ da2a12b7ce0
  merged, `bench.py ferrate -n 10`, alternating runs, load average 3–4): 198 ms / 200.9 MB and
  190 ms / 202.6 MB vs the main tree's 191 ms / 207.5 MB and 194 ms / 201.1 MB; no difference
  above noise.
  The new net hooks (CORS read check, response-header hook) are one lock read or one relaxed
  load when no extension is enabled.
- Per request: the DNR matcher evaluates in a median 2.0 µs (p99 5 µs) with uBO Lite's six
  default rulesets loaded (unit benchmark in `net::dnr`); parse + compile 19k rules ≈ 50 ms on
  a background thread. Loading 200 sequential scripts took 3.35 s with no extension, 3.33 s
  with uBO Lite's rules and 3.37 s with a blocking `webRequest.onBeforeRequest` listener on
  every request: no difference above noise at this size; a blocking listener costs one
  main-thread round trip per matching request plus the extension's own JS.

## API coverage
Supported:
- `runtime`: `id`, `getURL`, `getManifest`, `sendMessage`/`onMessage` (callbacks, promises,
  `sendResponse`, async `return true`, "Receiving end does not exist", 10 s timeout),
  `connect`/`onConnect` ports, `lastError`, `onInstalled` (install/update), `onStartup`,
  `openOptionsPage`, `getPlatformInfo`, `getContexts`, `reload`, `getBrowserInfo`.
- `storage.local`, `storage.sync` (local-backed), `storage.session`, `onChanged` and
  per-area `onChanged`, `getBytesInUse`, `getKeys`.
- `i18n`: `getMessage` (placeholders, `@@` messages), `getUILanguage`, `getAcceptLanguages`.
- `tabs`: `query`, `get`, `getCurrent`, `create`, `update`, `remove`, `reload`, `duplicate`,
  `sendMessage`, `connect`, MV2 `executeScript`/`insertCSS`/`removeCSS`, `onCreated`,
  `onUpdated`, `onActivated`, `onRemoved`.
- `windows`: `get`, `getCurrent`, `getLastFocused`, `getAll` (`populate`), `create`.
- `action` / `browserAction` / `pageAction`: badge text and colors, title, popup, icon (path or
  `imageData`), enable/disable, `openPopup`, `getUserSettings`, `onClicked`; toolbar UI.
- `declarativeNetRequest`: static rulesets, `updateEnabledRulesets`, dynamic and session rules,
  `isRegexSupported`, `getMatchedRules`, `getAvailableStaticRuleCount`.
- `scripting`: `executeScript` (`func`+`args`, `files`, `world`, `allFrames`), `insertCSS`,
  `removeCSS`, `registerContentScripts`/`getRegisteredContentScripts`/`updateContentScripts`/
  `unregisterContentScripts`.
- `alarms`, `offscreen`, `management.getSelf`, `extension.getURL`.
- Events wake a suspended background (section 4).
- `contentScripts.register` (Firefox, moz-extension pages; session-only).
- Content scripts: `matches`/`exclude_matches`/globs, `run_at`, `all_frames`,
  `match_about_blank`, `world: "MAIN"`, `css`.
- Engine: `requestIdleCallback`/`cancelIdleCallback`/`IdleDeadline` for every page.

Partial:
- `webRequest`: blocking `onBeforeRequest` (cancel; redirect only to the extension's own
  resources), blocking `onBeforeSendHeaders` (cancel, `requestHeaders`), `onSendHeaders`,
  blocking `onHeadersReceived` (cancel, `responseHeaders`); `onHeadersReceived` gets a
  `requestId` of its own; `onResponseStarted`/`onBeforeRedirect`/`onCompleted`/
  `onErrorOccurred`/`onAuthRequired` accept listeners but never fire; subresource `frameId` is
  always 0.
- `declarativeNetRequest`: request-header `modifyHeaders` only (response headers and
  `responseHeaders` conditions skipped), `allowAllRequests` per tab not per frame, redirects
  rewrite the URL in place (no visible redirect), `testMatchOutcome` stub.
- `permissions`: declared permissions; optional ones are granted without a prompt.
- `webNavigation`: `onBeforeNavigate`/`onCommitted`/`onDOMContentLoaded`/`onCompleted` for top
  frames, `getFrame`/`getAllFrames` top frame only.
- `contextMenus`/`menus`: top-level items in the page context menu, `create`/`update`/
  `remove`/`removeAll`, `onClicked` (`linkUrl`, `srcUrl`, `pageUrl`, `editable`); no submenus,
  checkbox/radio state, `%s` selection text, `selectionText` or MV2 `onclick`; items are
  verified by unit test and by hand (agents cannot click the egui menu).
- `notifications`: `create` shows a macOS notification (osascript); no buttons, images,
  `onClicked`/`onClosed`, or OS delivery on other platforms.
- `commands`: `getAll`, `suggested_key` shortcuts bound (letters, digits, arrows, Comma,
  Period, Space, Home/End/PageUp/PageDown/Insert/Delete, F-keys), `onCommand`,
  `_execute_*action`; no user remapping, no global shortcuts; verified by unit test (WebDriver
  key input does not pass through the window's shortcut handling).
- `cookies`: `get`, `getAll` (needs `url` or `domain`), `set`, `remove` on the normal store,
  for URLs in the host permissions; no private store, no `onChanged`, `getAllCookieStores`
  stub; synchronous IPC to the resource thread.
- `idle` (always active), `insertCSS` origin `USER` (applied as author).

Missing (undefined): `userScripts`, `history`, `bookmarks`, `downloads`, `sidePanel`/`sidebarAction`,
`devtools`, `identity`, `nativeMessaging`, `proxy`, `privacy`, `dns`, `tabGroups`, `sessions`,
`topSites`, `search`, `fontSettings`, `contentSettings`, `declarativeContent`.

## Gaps
- Node prototypes are shared with the page (section 6): a page can observe and lie to content
  scripts' DOM calls made through nodes.
- `-M` (multiprocess): the content-script registry is process-global, so content processes run
  no content scripts and extension pages get no API (not attempted this round).
- AMO XPI signatures are not verified; CRX signatures are.
- Initial `about:blank` frames (not navigated) get no content scripts; a frame's sandbox is
  reused when its document replaces the initial `about:blank` (globals carry over).
- `requestIdleCallback` has no idle-period detection: callbacks run right after queued tasks
  with a 50 ms deadline; `timeout` is ignored.
- DNR feedback (`onRuleMatchedDebug`) is never fired, so it cannot wake a background.
- uBlock Origin: no `filterResponseData` (HTML filtering), IndexedDB off by default (it falls
  back to `storage.local` for its cache), generic cosmetic filtering verified only through a
  specific filter (EasyList turns generic hiding off on 127.0.0.1). Bitwarden: logging in and
  autofill are untested (they need an account); its first-run "default password manager" screen
  offers `privacy` permission changes Ferrate does not implement.
- Background pages use the first window's rendering context; closing that window while others
  stay open is not handled.
- The action popup, panel, badges, context-menu items and keyboard commands are verified only
  by hand or by unit test: agents cannot capture the screen or drive the window's menus.
- `frameId`s other than 0 are derived from Servo's browsing-context ids.
- Servo engine gaps the targets hit: no `SVGStyleElement` (Dark Reader logs an error, still
  works), IndexedDB off by default.

## Alternatives rejected
- One process or thread per extension (Chrome): violates the one-event-loop rule, ~20–40 MB each.
- Running MV3 service workers on Servo's ServiceWorker: no extension scheme, no lifetime control,
  and workers have no DOM to host the shim's fallbacks.
- Content scripts in the page's main world: never; the sandbox is the minimum.
- DNR by translation to adblock-rust: see section 7.
- A second HTTP client in servoshell for store downloads: `net::fetch_url` reuses Servo's.

## Third-party code and references (for THIRD_PARTY.md)
- Chromium (BSD-3-Clause), ported with the source file named in comments:
  `components/crx_file/crx_verifier.cc` (CRX3 proof rules, publisher key hash, EOCD rule),
  `extensions/common/message_bundle.cc` and `base/strings` placeholder rules (i18n),
  `extensions/common/url_pattern.cc` (match patterns), `components/url_pattern_index/`
  (`url_pattern.cc`, `fuzzy_pattern_matching.h`, `url_pattern_index.cc`) and
  `extensions/browser/api/declarative_net_request/` (`indexed_rule.cc`,
  `ruleset_matcher_base.cc`, `flat_ruleset_indexer.cc`, `composite_matcher.cc`,
  `ruleset_manager.cc`, `extension_url_pattern_index_matcher.cc`, `regex_rules_matcher.cc`,
  `constants.cc`, `utils.cc`), `base/strings/escape.cc` (query character map); install-prompt
  permission strings follow Chrome's wording.
- Firefox (MPL-2.0), follow-up: the MV2 default extension CSP value from
  `modules/libpref/init/all.js` (`extensions.webextensions.default-content-security-policy`);
  `contentScripts.register` and the `menus`/`commands` shapes follow MDN. The W3C
  `requestidlecallback` IDL (W3C document license, as Servo's other WebIDL files).
- Firefox (MPL-2.0): `toolkit/themes/shared/extensions/extension.svg` and
  `extensionGeneric.svg` copied to `resources/ui-icons/` with headers; about:addons layout after
  `toolkit/mozapps/extensions/content/aboutaddons.css` (reimplemented). Gecko's
  `toolkit/components/extensions` was not needed this round (APIs follow the public Chrome/MDN
  shapes) and was not added to the sparse clone.
- Test-only downloads, never committed: uBlock Origin Lite and uBlock Origin (GPL-3.0), Dark
  Reader (MIT), Bitwarden (GPL-3.0). No code from them was copied; uBO's and Bitwarden's sources
  were only read to find what they call.
