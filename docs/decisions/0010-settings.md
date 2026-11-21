# ADR-0010: Settings page wired to engine preferences

Status: accepted (2026-11-21)

## Context
- `servo:preferences` was a four-item debug page and `servo:config` a raw pref table. Both read and
  write the process-global `servo_config` preferences through `navigator.servo`, which only
  privileged `servo:` pages get. Changes were lost on restart: `<config_dir>/prefs.json` was read at
  startup but never written.
- Shell settings (search URL, new tab page, session restore, tab unloading) lived in
  `ServoShellPreferences`, fixed at startup from the command line, so no page could change them.

## Decision
- **One store.** Shell settings become engine preferences named `shell_*`
  (`shell_searchpage`, `shell_urlbar_search_enabled`, `shell_restore_session`, `shell_homepage`,
  `shell_newtab_page`, `shell_default_zoom_percent`, `shell_unload_tabs_after_seconds`,
  `shell_tab_memory_budget_mb`), next to the existing `shell_background_color_rgba`. servoshell reads
  them with `pref!()` at the point of use, so changes apply without a restart (session restore
  applies on the next start). Command-line flags (`--unload-tabs-after`, `--tab-memory-budget-mb`)
  are written into these prefs at startup and therefore still win for that run.
- **Persistence.** After `Servo` is built, servoshell registers a `PreferencesObserver` that writes
  every runtime change to `<config_dir>/prefs.json` (temp file + rename) and drops values equal to the
  default. The startup reader now skips unknown names instead of panicking, so a pref removed in a
  later build cannot brick startup.
- **The page.** `servo:preferences` (also reachable as `about:preferences[#category]` and
  `about:config` → `servo:config` from the address bar) follows Firefox's about:preferences: category
  sidebar with Firefox's icons (General, Home, Search, Privacy & Security), "Find in Settings" filter,
  in-content colors and metrics from Firefox's design tokens, light and dark via
  `prefers-color-scheme`. Controls bind declaratively (`data-pref`) to `navigator.servo`; composite
  settings (tracking protection level, autoplay) are a few lines each. Only settings with a working
  backend are shown.
- **New engine features behind the settings:**
  - Tracking protection levels: Strict (EasyList + EasyPrivacy + Disconnect, the previous and default
    behavior) and Standard (Disconnect Social, Cryptomining and FingerprintingInvasive only, so ads and
    analytics load). Each level has its own cached engine; switching loads the other off-thread and
    keeps blocking with the old one until it is ready. Off and level are read per request, so they
    apply immediately.
  - Global Privacy Control: `Sec-GPC: 1` on every HTTP request and `navigator.globalPrivacyControl`.
  - HTTPS-Only Mode: http navigations (top level and frames) are upgraded in `main_fetch`, except
    loopback, private-network and `.local` hosts. A failed upgrade becomes
    `NetworkError::HttpsOnly`, rendered as an interstitial (`httpsonly.html`). Its "Continue to HTTP
    Site" link carries the privileged secret in the fragment; net strips it and exempts the host for
    the session. No new endpoint or IPC was needed.
  - `navigator.servo.clearCache()` (memory and disk HTTP cache) and `clearSiteData()` (cookies,
    localStorage, sessionStorage), called from the Privacy pane.
- The new tab page searches with `shell_searchpage`; it became a privileged `servo:` path for that.

## Cost
- Nothing until the page opens: it is a resource file loaded on demand. Startup adds one observer
  registration and one read of `prefs.json` (already read once before).
- Per request: two extra pref reads in the content blocker and one in the HTTP loader (an `RwLock`
  read each).
- Measured with `bench/bench.py ferrate -n 10`, alternating with the base build on a machine shared
  with three concurrent builds. Quietest pair: cold start 190 ms vs 190 ms, blank-tab footprint
  201.0 MB vs 200.6 MB. Other pairs under load: 222 vs 189 ms and 315 vs 304 ms (199.0 vs
  199.1 MB). Unchanged within noise.

## Consequences and limits
- In multiprocess mode (`-M`) the page's writes happen in its content process and do not reach the
  main process, so they neither apply globally nor persist. Fixing it means routing
  `ServoInternals::Set*Preference` through the constellation.
- Font size and HTTPS-Only apply to loads started after the change; default zoom to new tabs.
- Anything that sets prefs at runtime is persisted, including WebDriver's `setPrefs` extension and
  the app menu's experimental-features toggle.
- Not offered, because nothing implements them yet: default font family list, languages,
  per-site zoom, search suggestions, custom search engines, cookie and permission exceptions,
  "clear on close", site data size, Do Not Track (Firefox removed it), HTTPS-Only "private windows
  only", hardware acceleration and content-process limit, autoplay "block audio and video".
