# ADR-0046: Preparing Linux and Windows builds

## Status
Accepted (source prepared and cross type-checked from macOS; nothing has been built, linked or run on
Linux or Windows).

## Context
Every Ferrate change so far was developed and verified on macOS (Apple Silicon). Upstream Servo builds
on Linux and Windows, so the question was what Ferrate's 250 commits on top of `upstream-base` broke
or left macOS-only. No Linux or Windows machine, VM or container was available: the only evidence
possible here is `cargo check` for `x86_64-unknown-linux-gnu` and `x86_64-pc-windows-msvc`.

## Decisions
1. **Cross type-check from macOS** (`docs/ferrate/BUILDING-linux-windows.md` §7). Linux: zig 0.13
   as the C/C++ compiler, a stub `libudev.pc`, the bundled freetype build skipped through a
   `links` override, bindgen given zig's glibc/libc++ headers. Windows: `cargo xwin env` for the
   MSVC CRT and Windows SDK, Xcode's clang as `clang-cl`, rustup's `llvm-ar` as `llvm-lib`,
   mozangle's DLL link skipped, servoshell's "cross-compiling to Windows" panic bypassed
   (temporarily, not committed). Result: `-p servoshell` and its whole dependency graph
   type-check for both targets with no warnings in Ferrate's crates.
2. **Compile fixes this found** (both in Ferrate code, both would have stopped the build):
   - `components/allocator/Cargo.toml`: `tikv-jemallocator` had been moved into the macOS-only
     dependency table, so Linux (which uses jemalloc) failed with an unresolved crate.
   - `components/constellation/process_manager.rs`: shutdown reaping called `libc::waitpid/kill`
     on Windows; the sandboxed-process arms are now `cfg(unix)` (only gaol creates them).
3. **Runtime fixes**
   - Site isolation `shared`/`strict` forced `sandbox = true`; Servo has no sandbox on Windows or
     non-x86_64 Linux and panics in every content process. It now runs unsandboxed there.
   - Downloads "Open" / "Show in folder" called `xdg-open` on Windows: now Explorer
     (`/select,"path"` as a raw argument).
   - HTTP disk cache of the default profile moves to `$XDG_CACHE_HOME/ferrate/default` (Linux)
     and `%LOCALAPPDATA%\Ferrate` (Windows), as Firefox keeps caches out of the profile and out
     of the roaming `%APPDATA%`. macOS and `--config-dir` profiles are unchanged.
   - Shortcuts follow Firefox's platform differences: Alt+1..9 selects tabs on Linux; Windows
     quits with Ctrl+Shift+Q (Ctrl+Q does nothing). Everything else already used Ctrl / Alt+arrows
     / F5 / F11 / Ctrl+Shift+Y off macOS.
   - Windows "Clear today's history" computes local midnight (`localtime_s`) instead of "the last
     24 hours"; Windows reports its own footprint (private bytes) and installed memory, so the
     memory budget and tab unloading (ADR-0003/0021) work there.
4. **Sensible defaults where macOS has a feature and the others do not**
   - CJK fallback: Han/Bopomofo try the Noto Sans CJK variant of the user's locale first on Linux
     (TC for zh-TW, HK, SC, JP, KR); Windows tries Microsoft JhengHei before YaHei for zh-TW/HK.
     The locale is `net_traits::get_current_locale()`, which already maps zh-Hant to zh-TW and
     honours `intl_locale_override`.
   - Refresh pacing (ADR-0025 item 4, ADR-0044), occlusion (ADR-0031), App Nap, Seatbelt, the
     updater and the AppKit menu keep their existing fallbacks (timer driver, winit events,
     nothing, gaol/none, off outside an `.app`, egui Alt menu strip); no new subsystem was built
     without a machine to verify it.
   - "Import browser data" also looks in Windows' `%APPDATA%`/`%LOCALAPPDATA%` (Firefox, Chrome,
     Chromium, Edge) and in Linux snap/flatpak Firefox profiles.
5. **Packaging**: `./mach package` produces `ferrate.tar.gz` (Linux, top directory `ferrate/`) and
   `FerrateSetup.exe` + `Ferrate.zip` (Windows; WiX product "Ferrate", new upgrade code and
   component GUIDs, installs to `Program Files\Ferrate`). `resources/org.ferrate.Ferrate.desktop`
   replaces Servo's desktop file and matches the window's app id. `mach install` on Windows runs
   the bundle (it pointed at a `Servo.msi` that packaging never produced). The upstream workflow
   files only had artifact names updated; they still assume Servo's CI. A new hand-triggered
   `.github/workflows/ferrate-desktop.yml` builds, unit-tests and packages on GitHub-hosted
   ubuntu-24.04 and windows-2022, and fetches surfman 0.14.0 from crates.io when
   `../third_party/surfman` is absent (Ferrate's surfman changes are macOS-only).

## Consequences
- macOS behaviour is unchanged: every change is cfg-gated to Linux/Windows or only adds paths that
  do not exist on macOS; macOS release build, `test-unit -p servoshell` and the e2e set were rerun.
- Not verified at all: linking, startup, GPU paths (EGL/GLX/Wayland, ANGLE/D3D11), IME, HiDPI,
  GStreamer and hardware decoding, packaging, the CI workflow. The hand-over document lists a
  manual test plan ordered by risk.

## Open items
Linux: second launch is a second process on the same profile (no remoting); timer refresh driver
and blocking swap; VA-API rank/driver and AV1 decoder availability; winit may never send
`Occluded`; extension notifications only logged; no sandbox on aarch64; no distro packages.
Windows: packaged GStreamer has no `gstd3d11`/`gstdav1d` (software decoding only); no single
instance; no default-browser registration; no sandbox and no Job Object for content processes; no
Mark-of-the-Web on downloads; unsigned installer; egui UI uses Microsoft YaHei glyph forms.
Both: `servo:` URL scheme not renamed; `../third_party/surfman` path patch makes the fork not
self-contained (vendor it or keep the CI download step); `bench/bench.py` loads libproc at import,
so most measuring e2e tests are macOS-only.
