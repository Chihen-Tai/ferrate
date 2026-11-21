# ADR-0006: Firefox-style browser chrome, drawn in egui from Firefox's design sources

Status: accepted (2026-11-21)

## Context
- The goal is a UI that looks and behaves like Firefox. Firefox's front end is HTML/CSS/JS
  (formerly XUL) running with privileged APIs (`Services`, `gBrowser`, XPCOM). Running it as-is would
  need a privileged chrome document in Servo and a reimplementation of most of those APIs.
- An HTML chrome would also cost a full extra document (script thread, layout, WebRender scene) in
  every window. servoshell's egui chrome costs well under 1 ms per frame and no extra process.
- Firefox's sources are MPL-2.0, the same licence as Ferrule, so its icons and design values can be
  reused with headers kept. Its branding (logo, wordmark, name) is trademarked and must not be used.

## Decision
- Keep egui. Re-create Firefox's Proton chrome in `ports/servoshell/desktop/chrome.rs`, taking every
  color and size from Firefox's sources (`reference/firefox`, a sparse clone of
  `mozilla-firefox/firefox`):
  - The tab strip is drawn in the title bar (macOS: transparent title bar, full-size content view;
    empty strip areas drag the window, double click zooms).
    - Tabs: 36 px tall, 4 px vertical margin, 76–225 px wide, 4 px radius.
    - The selected tab is raised with a shadow. Long labels fade out.
    - Close buttons appear on all tabs when tabs are at least 140 px wide; on narrower tabs only on
      the selected or hovered tab.
    - A spinner replaces the favicon while loading.
    - Also: the "List all tabs" menu, the private-browsing indicator, and the tab context menu
      (reload, duplicate, close, close to the right, close others, reopen closed).
  - Navigation bar:
    - 32 px toolbar buttons, back/forward/reload.
    - Flexible spaces of 28–112 px around the address bar.
    - The ☰ application menu: new tab, window and private window; reopen closed tab; zoom; settings;
      about:memory; experimental features; quit.
  - Address bar:
    - Identity icons: a tracking-protection shield and a lock or broken lock.
    - `https://` and a bare `/` are hidden when not editing, and the path is dimmed.
    - Focused, it gets the 2 px focus ring; Escape reverts the text.
    - It is focused when a new tab page opens, and browser shortcuts keep working while typing.
  - Status panel bottom-left. System UI font on macOS. Light, dark and private palettes from
    `toolkit/themes/shared/design-system` and `browser/themes/shared/tabbrowser/*.tokens.css`.
- Icons: 14 MPL-2.0 SVGs copied into `resources/ui-icons/`. They are rasterized once at startup
  with resvg, which Servo already depends on, then tinted per theme.
- The new tab page (`servo:newtab`) follows Firefox's layout: a centered logo and a 52 px rounded
  search field.
- The UI omits Firefox features whose backend does not exist yet: bookmarks star, history and
  downloads buttons, find bar, extensions button. Each comes with its backend: places (M1),
  downloads, find-in-page, WebExtensions (M3). A menu item that does nothing would mislead users.

## Cost (measured, `bench/bench.py`, n = 10)
- Icon rasterization 0.5 ms, font setup 0.1 ms (font files are mmapped and parsed lazily).
- Cold start: 208–218 ms, against a baseline of 209–237 ms measured on the same day. The difference
  is within noise.
- Blank-tab footprint: 198–202 MB, against a baseline of 200–209 MB.
- No change to idle wakeups. egui repaints only on input or when a spinner is visible during loads.

## Consequences
- Each Firefox UI change has to be ported by hand. The design values are concentrated in
  `Palette::new` and the constants at the top of `chrome.rs`.
- The chrome is not themable by Firefox LWT themes yet. A theme would map `theme.colors` to
  `Palette` (M3, together with WebExtensions).
