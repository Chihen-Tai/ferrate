# ADR-0022: M4 privacy and network: Total Cookie Protection, Storage Access, DNS over HTTPS, containers

Status: accepted (2026-11-23), branch `agent/m4priv`

## Context
Firefox's M4 privacy features were missing:
- Every third-party frame and subresource shared one cookie jar, one Web Storage area and one HTTP
  cache with its first-party visits, so a tracker embedded on two sites could join them.
- Host names went to the system resolver in plain text.
- There was no way to keep two identities (work and personal accounts) apart other than a
  private window.

Servo already had the pieces to build on:
- `RequestClient::network_partition_key` (the top-level site of the fetching document, from the
  Fetch spec), computed for subresources but `None` for navigations.
- Private browsing as a second, complete set of resource and storage threads, chosen per event
  loop by the constellation (`is_private`).
- A hyper `HttpConnector` with the default getaddrinfo resolver.

## Decision

### 1. Total Cookie Protection (dynamic state partitioning), on by default
- **The rule (net, `partitioning.rs`).** A context is third-party when its site differs from the
  top-level site.
  - Its cookies go to a jar of their own per top-level site, unless the (top-level site, embedded
    site) pair was granted storage access. Firefox calls this the partition key.
  - `network_cookie_partitioning_enabled` turns it off.
  - The partitioned jars persist in `cookie_jar_partitioned.json`, next to `cookie_jar.json`.
- **HTTP.** `http_loader` picks the jar per request from `client.network_partition_key` and the
  request's current URL, both when sending `Cookie` and when storing `Set-Cookie`.
  - Top-level navigations are first-party by definition.
  - Nested navigations now carry the top-level site. Script computes it from the parent document:
    locally when the parent is in the same event loop, otherwise through the existing
    `GetDocumentOriginDetails` constellation query that the ancestor-origins list already uses.
  - Each redirect hop is judged by its own URL.
- **`document.cookie` and the Cookie Store API.** A third-party document wraps its cookie messages
  in `CoreResourceMsg::InPartition(top, own, msg)`.
  - Net resolves the jar, so grants are checked in one place.
  - The resource thread's cookie handlers take the jar as a parameter instead of reading
    `http_state.cookie_jar`.
- **Web Storage, Cache API and IndexedDB.** A third-party document without storage access keys
  these by a *partitioned origin*: `<host>.p<fnv64(top-level site)>.partition.invalid` with the
  same scheme and port (`Site::partitioned_origin`).
  - Storage threads already key everything by origin, so this needed no change in the storage
    component and no new message fields.
  - The name can never resolve or collide with a real origin.
  - FNV keeps it stable across builds, so persisted partitioned storage stays reachable.
  - `GlobalScope::storage_origin()` is the single place that decides this. It is used by
    `Storage`, `CacheStorage` and `obtain_storage_key()` (IndexedDB).
- **HTTP cache (network partitioning).** `CacheKey` includes the top-level site for third-party
  requests: `"<top site> <url>"`, also as the disk-cache key, so a cache hit cannot reveal a
  visit to another site.
  - As in Firefox this ignores storage access grants.
  - First-party keys are unchanged, so existing disk caches stay valid.

### 2. Storage Access API
- `document.hasStorageAccess()` and `document.requestStorageAccess()`
  (`StorageAccess.webidl`, `dom_storage_access_enabled`).
- **`hasStorageAccess()`** is true for first-party documents.
  - For third-party documents it asks net once (`HasStorageAccess`) and caches the answer in the
    document.
- **`requestStorageAccess()`** follows the spec's checks:
  - The document must be fully active and have a tuple origin.
  - First-party documents and pairs already granted resolve immediately.
  - Otherwise it needs transient activation, and consumes it.
  - It then asks the user through the embedder permission prompt. The new
    `PermissionFeature::StorageAccess { embedded_site, top_level_site }` produces Firefox's
    wording: "Allow b.example to use its cookies and site data on a.example?".
  - On Allow, net records the grant (`GrantStorageAccess`) and the document switches to
    unpartitioned cookies and storage immediately.
  - Later loads of the pair in the same profile get access without asking, as in Firefox.
  - `dom_storage_access_testing_auto_allow` answers the prompt for tests.
- **Firefox's opener heuristic.** A third-party frame that, after a click, opens its own site in a
  window (the login-popup pattern) gets storage access on that top-level site without a prompt.
  - The redirect heuristic is not implemented.

### 3. DNS over HTTPS (Firefox's TRR)
- `net::doh::Resolver` replaces the connector's getaddrinfo resolver. `network_trr_mode` uses
  Firefox's numbers:
  - **0, Off (default).** The system resolver.
  - **2, Increased Protection.** The DoH server first, falling back to the system resolver when
    it fails or has no answer.
  - **3, Max Protection.** DoH only; a failure fails the load.
- `network_trr_uri` is an RFC 8484 POST endpoint. The settings page offers Cloudflare
  (`cloudflare-dns.com/dns-query`), NextDNS (`dns.nextdns.io`) or a custom https URL.
  - The vendor-specific URLs Firefox uses are not copied.
  - A loopback `http://` server is accepted, for tests and local DoH proxies.
- **Bootstrap.** As in Firefox, the DoH server's own name goes to the system resolver, and
  `localhost`, `*.localhost` and `*.local` never leave the machine.
  - A and AAAA queries run concurrently. IPv4 answers come first, because the connector has no
    happy eyeballs.
  - Answers are cached for their TTL, clamped to 60 s–24 h, and keyed by (server, host), so
    changing the server drops them.
  - The query client is one lazily created hyper client with the default roots.
- **No new crate.** The DNS wire format is about 60 lines (query encoder and A/AAAA answer parser
  with name compression), unit-tested.
  - `hickory-resolver` (MIT/Apache) was not needed. Its value is a full stub resolver, and DoH
    needs only two record types over an HTTP client that net already has.
- All windows, private and containers included, share the setting: there is one connector type,
  and the pref is read per lookup.

### 4. Containers (contextual identities)
- **Engine.** `WebViewBuilder::user_context_id(n)`; `WebView::user_context_id()`.
  - The id travels in `NewWebViewDetails` to the constellation, which stores it on the
    `ConstellationWebView`.
  - Popups inherit the opener's container in the constellation, whatever the embedder asks;
    servoshell also sets it so its UI agrees.
  - Private `WebView`s ignore it.
- **Isolation reuses the private-browsing mechanism.** Each container in use has its own
  `ResourceThreads` and `StorageThreads`, created lazily by a factory that libservo hands the
  constellation (`ContainerThreadsFactory`).
  - The event-loop key and the "join at capacity" filter include the container, so documents of
    different containers never share a script thread. Each event loop is created with its
    container's threads.
  - So cookies, HSTS, auth cache, connection pool, blob URL store, Web Storage, IndexedDB and the
    Cache API are all separate, with no change to the data paths.
  - TCP applies inside each container as well.
- **Persistence.** A container's profile lives in `<config>/containers/<id>/`: cookies,
  partitioned cookies, HSTS, auth and Web Storage.
  - Its HTTP cache is in memory only, because the disk cache is a single SQLite file.
  - On shutdown the constellation sends `Exit` to each container's resource and web-storage
    threads and waits, as for the default ones.
- **UI (servoshell, `desktop/containers.rs`; `chrome.rs` has four one-line hooks).**
  - Firefox's four default containers: Personal (blue, fingerprint), Work (orange, briefcase),
    Banking (green, dollar) and Shopping (pink, cart), with Firefox's ids 1–4, colours from
    `usercontext.css`, and the container SVGs (MPL-2.0, headers kept, rasterized with resvg like
    the other icons).
  - A container tab has a 2 px line in its colour along the bottom of the tab, Firefox's
    `.tab-context-line`.
  - "New Container Tab ▸" is in the ☰ menu and the tab context menu. "Reopen in Container ▸" is in
    the tab context menu. "Duplicate Tab" keeps the container.
  - Right-clicking the + button, or holding it for 0.5 s, opens the container list.
  - Session restore and "Reopen Closed Tab" keep each tab's container (`SessionTab::container`,
    omitted when 0).
  - `shell_containers_enabled` (General → Tabs) hides the menus. Private windows have none.
- **Extensions.** A read-only `contextualIdentities.query/get` with Firefox's identity objects;
  `tabs.create({cookieStoreId})` and `tab.cookieStoreId`.
  - The store ids are `"0"` and `"container-N"`, because Firefox's `firefox-container-N` names are
    not used.
  - `cookies.*` still covers only the default store.

### 5. Settings (`about:preferences`)
- **General → Tabs:** "Enable Container Tabs", with the container list.
- **Privacy & Security → Enhanced Tracking Protection:** a "Total Cookie Protection" checkbox.
- **Privacy & Security → DNS over HTTPS:** Increased, Max and Off, with the provider choice and a
  custom URL. Only https URLs are accepted from the page.
- All of them are wired declaratively (`data-pref`) like the existing prefs and persist in
  `prefs.json`.

## Cost
- **Cold start and blank-tab footprint: unchanged.** Measured with `bench/bench.py ferrate`, 5
  interleaved pairs of 2 runs against the base build (`servo/target/release/servoshell`, same
  base commit `c28d6a1db36`). The machine load average was about 107 during the run, with
  other agents building.
  - Startup median: 546 ms base vs 540 ms M4 (samples 411–619 vs 469–679).
  - Footprint median: 202.0 vs 203.7 MB (191.7–211.9 vs 198.2–206.8).
- Nothing new runs at startup:
  - The container factory is a boxed closure.
  - The partition maps are empty.
  - The DoH client is lazy.
  - `cookie_jar_partitioned.json` is one failed read when absent.
- **Binary:** +331 KB (175,005,568 → 175,336,400 bytes, unstripped, +0.19%). No new crate.
- **Per request:** microbenchmark in `net` (release, under the same load).
  - `Partitions::partition()` costs 10 ns first-party and 225 ns third-party including the jar
    lookup.
  - The dominant term is `Site::from_origin()` (public suffix lookup) at about 270 ns, done
    once for cookies, once more for `Set-Cookie`, and once per `CacheKey`.
  - That is about 1–2 µs of CPU per request against network latencies of milliseconds.
  - DNS adds one pref read per new connection; mode 0 then calls getaddrinfo as before.
- **Script.** Third-party documents pay one synchronous IPC to net on their first storage access
  or `hasStorageAccess()`. Cross-site nested navigations whose parent is in another event loop
  pay one constellation round trip for the top-level site.
- **Containers.** Nothing until one is used. Then one resource-manager thread, four storage
  threads, an HTTP client and its connection pool per container, as for private browsing.

## Tests
- `bench/test_privacy_m4.py`: 23/23. Sites `a.test`, `b.test` and `c.test` are mapped to
  127.0.0.1 with `HOST_FILE`; the DoH server is a small Python DNS-wire handler.
  - **TCP:** partitioning of HTTP cookies, `document.cookie` and localStorage per top-level site;
    persistence; HTTP cache partitioning (image fetched once per top-level site).
  - **Storage Access API:** `hasStorageAccess()`; the gesture requirement; a grant after a click;
    first-party state after the grant and on the next load; the opener heuristic.
  - **Containers:** restored in three containers from the session. Checks cookies, localStorage
    and HTTP cookies per container, popup inheritance, `containers/2/cookie_jar.json` written,
    and the session keeping the containers.
  - **DoH:** strict mode resolves through the local server and fails on NXDOMAIN; off mode never
    asks it.
- Unit tests: `net::partitioning` (partition rule and grants) and `net::doh` (wire format round
  trip, name compression, NXDOMAIN and SERVFAIL, local-name exclusion).
- Existing e2e tests pass on the build: `test_private_window`, `test_settings`,
  `test_extensions` (55/55), `test_content_blocking`, `test_session_restore`.

## Follow-up (2026-11-23, `agent/m4priv2`)
- **Clearing reaches every container.** "Delete cookies and site data" and "Clear cache" on
  the settings page, "Clear recent history", and `SiteDataManager`/`NetworkManager` cover all
  containers.
  - A shared registry, `constellation::containers::Containers`, owns the container threads for
    both the constellation and libservo.
  - Running containers are cleared through their threads, partitioned jars included.
  - A stopped container has its cookie files deleted, or its whole `<config>/containers/<id>/`
    directory for site data.
  - "Clear recent history" deletes the cookies set in its range (`DeleteCookiesSince`).
    "Everything" also clears all site data and the cache.
  - Private browsing is unchanged.
- **Extension cookie stores.** `cookies.get/getAll/set/remove` take `storeId` (`"0"`,
  `"container-N"`), and `getAllCookieStores` lists the containers.
- **Storage events stay inside their store.** They are no longer delivered across containers
  or private browsing, and carry the source's storage key, so only documents of the same
  partition fire them. Before, same-origin documents elsewhere received the keys and values.

## Gaps
- WebSocket handshakes, workers (dedicated, shared and service) and BroadcastChannel are not
  partitioned. Blob URLs are partitioned between containers but not by top-level site.
- Storage access grants last for the session, not Firefox's 30 days. There is no UI to list or
  revoke them, and the redirect heuristic is missing.
- DoH:
  - No DNS-over-HTTPS exclusions list or `bootstrapAddr`.
  - No ECH or HTTPS-RR use.
  - No "Default Protection" (Firefox's region-based rollout).
  - With a proxy configured, the proxy resolves names as before.
- Containers:
  - They cannot be created, renamed or recoloured; there are only the four built-in ones.
  - No per-site "always open in" assignment (Firefox's Multi-Account Containers add-on).
  - WebDriver popups (`NewWindow` path) are isolated by the engine but show no line.
- In `-M` multiprocess mode the container factory runs in the main process as intended. Settings
  writes from the page are still per process, the limit noted in ADR-0010.
