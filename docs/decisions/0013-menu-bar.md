# ADR-0013: The menu bar, one model rendered as NSMenu on macOS and as an egui strip elsewhere

Status: accepted (2026-11-21)

## Context
- On macOS the system menu bar showed only winit's default app menu (About, Hide, Quit). Firefox has
  a full menu bar (`browser/base/content/browser-menubar.inc.xhtml`, labels in
  `browser/locales/en-US/browser/menubar.ftl`). On Linux and Windows Firefox hides it and shows it
  while Alt is held or after Alt is tapped.
- Keyboard shortcuts already work through the window: `HeadedWindow::handle_intercepted_key_bindings`
  (tabs, find, bookmarks, downloads, …) before the page, `notify_input_event_handled` (zoom, reload)
  after the page, and egui / Servo's editing code for ⌘C/⌘V/⌘X/⌘A/⌘Z.
- On macOS a menu key equivalent fires in `-[NSApplication sendEvent:]` before the key reaches the
  window. Checked with a probe app: `menuNeedsUpdate:` is *not* called before key-equivalent matching,
  and a *disabled* matching item still takes the key (returns YES, no action).

## Decision
- **One model** (`ports/servoshell/desktop/menubar.rs`): menus of items (label, `Command`, optional
  shortcut), separators, submenus, and the dynamic History and Bookmarks lists. Enabled state comes from
  a `MenuState` captured from the window (back/forward, tab, closed tabs, places, bookmarkable page).
  - Menus: App (macOS: About, Settings… ⌘,, Services, Hide, Hide Others, Show All, Quit); File (New Tab,
    New Window, New Private Window, Open Location… ⌘L, Open File… ⌘O, Close Tab, Close Window ⇧⌘W,
    Quit elsewhere); Edit (Undo, Redo, Cut, Copy, Paste, Select All, Find in Page…, Find Again); View
    (Zoom ▸ In/Out/Actual Size, Reload, Enter Full Screen ⌃⌘F / F11); History (Back, Forward, Home ⇧⌘H
    / Alt+Home, Clear Recent History ▸ Last Hour/Today/Everything, Reopen Closed Tab, recent history);
    Bookmarks (Bookmark Current Tab / Remove Bookmark ⌘D, recent bookmarks); Tools (Downloads,
    Settings elsewhere, Memory Use); Window (macOS: Minimize, Zoom, Bring All to Front, window list);
    Help (License → `servo:license`).
- **Actions** travel as `AppEvent::Menu(Action)` through the winit `EventLoopProxy` and run in
  `menubar::perform` on the focused window, reusing the existing commands (`UserInterfaceCommand`,
  find bars, places, downloads panel, page zoom). No new `UserInterfaceCommand` was needed.
- **Keys stay with the window.** The window's key handling remains the one place that handles keys:
  - Shortcuts the existing bindings don't know (⌘L, ⌘O, ⇧⌘W, ⇧⌘H, ⌘,, ⌃⌘F, F11, Alt+Home) are matched
    by `menubar::handle_shortcut`, called from the `otherwise` arm of `handle_intercepted_key_bindings`.
    Editing, zoom and reload keys are skipped there so egui and the page still get them.
  - macOS: when AppKit matches a key equivalent for one of our items and the key window is a main
    (browser) window, the action re-sends the same `NSEvent` to that window (`-[NSWindow sendEvent:]`),
    so winit sees the key exactly as without a menu: no swallowed or doubled keys. If an AppKit panel's
    text field has focus (the file dialog), Edit items send `copy:`/`paste:`/… down the responder chain.
    Clicked items post the action.
  - Because AppKit doesn't refresh menus before key matching and disabled items swallow keys, items with
    a shortcut are re-enabled in `menuDidClose:`; real enabled state is shown when a menu opens.
- **macOS renderer** (`menubar_macos.rs`): objc2 / objc2-app-kit (already dependencies; `objc2` added
  as a direct dependency, plus the `NSApplication`, `NSEvent`, `NSMenu`, `NSMenuItem` features). No
  new crate. A `FerrousMenuTarget` NSObject subclass is the items' target and the menus' delegate;
  state-dependent menus are rebuilt in `menuNeedsUpdate:`. App, Window and Help menus are built once so
  AppKit's own window list stays. AppKit implements About, Hide*, Show All, Minimize, Zoom, Bring All
  to Front and Full Screen (`toggleFullScreen:`, which also stops AppKit adding a second Full Screen
  item).
- **Other systems**: an egui `MenuBar` strip above the tab strip, shown while Alt is held, or after a
  clean Alt tap until the next key, a click elsewhere or a menu choice. `note_key` sees every key event
  of the window to tell an Alt tap from Alt used as a modifier. The code compiles on macOS too (only the
  two call sites are cfg-gated), so the macOS build type-checks it.

## Cost
- Building the NSMenu: 0.7 ms on the startup path. `setMainMenu:` costs a further 3–15 ms (AppKit
  adds Writing Tools, AutoFill, Dictation and Emoji items to the Edit menu), so it runs on the next
  run-loop turn, after the first window and page load have started.
- Cold start, `bench/bench.py ferrous -n 10`, interleaved with the main tree's binary (medians): No idle cost: nothing runs until a menu opens or a key is pressed (one scan of ~45 items per
  key that no existing binding handled).

  | Load (1-min avg) | main tree: startup / footprint | menubar branch: startup / footprint |
  |---|---|---|
  | 9–13 | 287 ms / 204.2 MB | 292 ms / 204.7 MB |
  | 14 / 28 (spike during branch run) | 227 ms / 200.6 MB | 334 ms / 204.3 MB |
  | 14 (settle 3 s) | 388 ms / 202.8 MB | 339 ms / 203.6 MB |
  | 27–35 (settle 3 s) | 314 ms / 200.9 MB | 335 ms / 204.7 MB |

  Startup is within the noise of a machine loaded by other agents' builds (load 9–35). Footprint
  reads 0.5–4 MB higher on the branch in every pair, most likely AppKit loading the frameworks behind
  its Edit menu additions (Writing Tools, AutoFill, Dictation); not investigated further.

## Verification
- Unit tests (`desktop::menubar::tests`): every item has a command and a label, no Firefox/Mozilla
  names, no macOS-only command outside macOS; no two items share a shortcut; every shortcut either
  matches the existing window binding for the same command, or is left to egui/the page (and something
  handles it), or is new and doesn't shadow an editing key.
- `bench/test_menubar.py`:
  - `FERROUS_DUMP_MENUBAR=1` prints the built menu bar from `NSApp.mainMenu`.
  - `FERROUS_MENUBAR_SELFTEST=<s>:cmd+c,…` posts key events to the app's own event queue, so they take
    the real `sendEvent:` → key equivalent → window route. ⌘C and ⌘A reach the page exactly once; ⌘T
    opens exactly one tab; ⌘N, ⌘N, ⇧⌘W leaves one extra window.
  - With System Events key presses: ⌘V reaches the page once; ⌘L then ⌘C copies the address.

## Left out and known gaps
- Save Page As…: Servo has no API to save or re-download the current document. Print…: Servo cannot
  print. Force Reload (⇧⌘R): `WebView` has no cache-bypassing reload. Show All History: no history
  view exists. These are left out rather than shown as dead items.
- Recently Closed Tabs is a single "Reopen Closed Tab" item, not a list; Recently Closed Windows is
  not tracked.
- Clear Recent History is a submenu (Last Hour / Today / Everything), as in the ☰ menu, not Firefox's
  dialog.
- "About Ferrous" is AppKit's standard panel, which shows the bundle name (`Ferrous` in Ferrous.app,
  the process name in a bare build).
- Egui strip: no access keys (Alt+F does not open File); holding Alt for Alt+Left shows the strip
  briefly and resizes the content. The Linux/Windows path was type-checked on macOS only (the Linux
  target is not installed).
- Servo's own editing shortcuts match the typed character, so with a non-Latin layout (e.g. Zhuyin)
  ⌘V/⌘C in a page do nothing, with or without the menu (pre-existing; servoshell's own shortcuts map
  the physical key). The Edit menu clicked with the mouse sends Latin keys, so it should work there
  (not verified: menus cannot be clicked in this environment).
- Undo/Redo in a page only reach page script: Servo's text controls have no undo.
