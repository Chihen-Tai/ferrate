# Ferrate

Ferrate is an experimental desktop web browser built on a fork of [Servo](https://servo.org). The goal is
a browser that uses less memory and power than Firefox while following Firefox's features and user
interface.

Status: experimental and not ready for everyday use. It has only been built and run on macOS (Apple
Silicon). Linux and Windows builds compile in CI (workflow `Ferrate desktop` in the fork) but have not been run or tested; see `docs/ferrate/BUILDING-linux-windows.md` in the fork. An unnotarized
macOS (Apple Silicon) pre-release build is on the [releases page](https://github.com/Chihen-Tai/ferrate/releases); see "Distribution build" below for how to open it.

## What works

These are implemented and covered by end-to-end tests in `bench/` unless noted. Details and caveats are in
`PROGRESS.md` and the decision records in `docs/decisions/`.

- **Browsing chrome** in the style of Firefox: tabs in the title bar, address bar with history and
  bookmark suggestions, tab drag reordering, Firefox's keyboard shortcuts, a macOS menu bar, find in page,
  a downloads panel, history and bookmarks (`places.sqlite`, a subset of Firefox's schema).
- **Private windows** and **container tabs** (Personal, Work, Banking, Shopping) with separate cookies
  and storage.
- **Privacy:** built-in tracker and ad blocking (Standard / Strict, based on EasyList, EasyPrivacy and
  Disconnect lists that are downloaded on first use), Total Cookie Protection, the Storage Access API,
  HTTPS-Only Mode, DNS over HTTPS, Global Privacy Control.
- **Settings** (`about:preferences`), lazy **session restore**, **import** of history and bookmarks from
  Firefox and Chrome (and cookies from Firefox).
- **Extensions:** a subset of the WebExtensions API, MV2 and MV3, Chrome (CRX) and Firefox (XPI)
  packages, installed from a file or an unpacked folder in `about:addons`. uBlock Origin, uBlock Origin
  Lite and Dark Reader work; Bitwarden reaches its login screen. Installing by Chrome Web Store URL or
  id also exists, but is off by default (pref `shell_extensions_store_install_enabled`, settable in
  `about:config` or with `--pref`) until it is settled whether the store's terms allow it.
- **Reader View** (Readability.js) and a built-in **PDF viewer** (pdf.js).
- **Media:** Media Source Extensions on GStreamer with hardware decoding on macOS. YouTube (including
  live streams and Shorts), Bilibili and Twitch play.
- **Resource management:** background tabs are frozen, their images discarded and, over a memory budget,
  unloaded; occluded windows stop rendering.
- **Optional multi-process mode** (`-M`) with a macOS Seatbelt sandbox for content processes (`-S`) and
  optional strict site isolation. The default is single-process.
- A **sync client** for a self-hosted Firefox Sync server (syncstorage-rs). It does not connect to
  Mozilla's servers, and there is no account sign-in yet.
- **Signed updates** (ed25519); off by default because there is no update server or release key yet.

## Known gaps

- Single-process by default and no site isolation by default.
- Service Workers (for web pages), IndexedDB, WebRTC, WebGPU and Notifications are off.
- No DRM / EME (Widevine is not and will not be shipped), so Netflix, Vimeo and similar do not play.
- No printing, no "Save Page As", no password manager.
- Extension content scripts have no Xray wrappers; add-on signatures from addons.mozilla.org are not
  verified.
- About 1 in 9 of the top-100 sites does not render usably (88.8% usable on 2026-11-24, compared against
  Firefox screenshots with `bench/compat.py`).
- Idle wakeups, Speedometer, JetStream and MotionMark are below Firefox (see below).

## Measurements

Measured on one machine (MacBook Air, Apple M4, 10 cores, 24 GB, macOS 27.2) between 2026-11-21 and
2026-11-24, all browsers with the same method: memory is `phys_footprint` summed over all processes after
300 s idle, idle CPU and wakeups are averaged over the last 60 s. Benchmarks are the hosted versions on
browserbench.org. Treat the numbers as indicative: they come from a single machine, often under load from
parallel builds, and Ferrate renders fewer sites correctly, which flatters its memory figures.

| Metric | Ferrate | Firefox 160 | Chrome 157 | Ferrate ÷ Firefox | Target | Met |
|---|---|---|---|---|---|---|
| 20 tabs, footprint after 5 min idle (2026-11-23, default budget 1/10 RAM) | 2488 MB | 5697 MB | 3415 MB | 44% | ≤ 50% | yes |
| 20 tabs, with tab unloading off (2026-11-23) | 3174 MB | 5697 MB | | 56% | ≤ 50% | no |
| 20 tabs, idle CPU | 4.9% | 20.8% | 8.8% | 23% | ≤ 50% | yes |
| 20 tabs, idle wakeups | ~93/s (2026-11-22); whole-process wakes 176–306/s | 38–75/s | 82/s | ~120–240% | ≤ 50% | no |
| Single blank tab, footprint | 200 MB | 839 MB | 254 MB | 24% | ≤ 50% | yes |
| Cold start to page `load` | 209 ms | 819 ms | 301 ms | 26% | ≤ 50% | yes |
| Speedometer 3.1 | 26.1–26.3 (2026-11-24) | 48.6 (11-23) | 56.5 (11-21) | ~54% | ≥ Firefox | no |
| JetStream 2.2 | 342.6 (2026-11-23) | 386.0 | 589.2 (11-21) | 89% | ≥ Firefox | no |
| MotionMark 1.3.1 | 1684–2096 (2026-11-24) | 2777 | 10287 (11-21) | 61–75% | ≥ Firefox | no |
| Power (YouTube 1080p60) | 67 J CPU / 10 min, 52% CPU | not comparable | | | ≤ Firefox | not measured |
| Install size (`.app`) | 293 MB | 527 MB | 2.1 GB | 56% | ≤ Firefox | yes |

The JetStream row is from a quiet round; a later low-load measurement put Ferrate at 0.88 of Firefox,
and about 0.83 after enabling Firefox's JIT Spectre mitigations (ADR-0036). GStreamer libraries are 163 MB
of the install size.

Later Ferrate-only runs on 2026-11-30 (ADR-0044), without new Firefox or Chrome runs: Speedometer 3.1
27.6–27.9; MotionMark 1.3.1 2557–2816 in six of seven runs, while the seventh collapsed to 16 (frame-rate
detection read 90 fps). The cause was `requestAnimationFrame` running faster than the display; after the
fix (ADR-0045) four runs gave 2915–3005.

## Repository layout

Ferrate lives in two repositories:

- **This repository:** decision records (`docs/decisions/`, ADR-0001 to ADR-0049), notes, `PROGRESS.md`,
  the benchmark and end-to-end test harness (`bench/`), the fork's commits exported as patches
  (`patches/`, made by `export-patches.sh`), drafts for upstream (`upstream/`) and a patched copy of
  surfman (`third_party/surfman`).
- **The Servo fork:** https://github.com/Chihen-Tai/servo, branch `ferrate`, on top of servo/servo `main` at
  `2c70a27b1` (tag `upstream-base`). All browser and engine code is there; the browser itself is
  Servo's `servoshell`, extended.

The fork is checked out inside this repository as `servo/` (ignored by git). The fork's `Cargo.toml`
refers to `../third_party/surfman`, so it does not build on its own. ADR-0001 explains why the engine is
a fork rather than vendored code.

Some ADRs and notes are partly in Chinese.

## Building (macOS)

Prerequisites: Xcode command line tools and conda (Miniconda or Anaconda). Nothing is installed with
root; Rust and GStreamer live inside a conda environment.

```sh
git clone https://github.com/Chihen-Tai/ferrate.git
cd ferrate
git clone -b ferrate https://github.com/Chihen-Tai/servo.git servo

conda create -y -n ferrate -c conda-forge python=3.12 uv pkg-config cmake ninja nasm git-lfs \
    gstreamer gst-plugins-base gst-plugins-good gst-plugins-bad gst-libav zlib
conda activate ferrate
conda env config vars set RUSTUP_HOME="$CONDA_PREFIX/rustup" CARGO_HOME="$CONDA_PREFIX/cargo"
conda deactivate && conda activate ferrate
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --no-modify-path
export PATH="$CARGO_HOME/bin:$PATH"

cd servo
./mach build --release        # the first build also compiles SpiderMonkey with PGO
./mach run --release          # or: target/release/servoshell
./mach package --release      # optional: target/release/Ferrate.app and ferrate.dmg
```

The Rust toolchain version comes from the fork's `rust-toolchain.toml`. The fork patches `mach` to use
the conda GStreamer instead of the system GStreamer.framework.

### Distribution build

A build for other people must not contain GPL code. `./mach package` checks this every time and fails in
the environment above, because conda-forge's default `ffmpeg` is the GPL build. Package from a second
environment with the LGPL build instead (ADR-0047):

```sh
conda create -n ferrate-dist --clone ferrate
conda install -n ferrate-dist -c conda-forge --override-channels "ffmpeg=9.0.2=lgpl_*" cargo-about
conda remove -n ferrate-dist x264 x265

conda activate ferrate && ./mach build --release
conda activate ferrate-dist && ./mach package --release --preserve-app
```

The package contains third-party notices (Help > License, `about:license`) and is signed ad hoc. It is
not notarized by Apple: on another Mac, Gatekeeper blocks the first launch, and the app has to be allowed
under System Settings > Privacy & Security ("Open Anyway").

## Tests

The end-to-end tests drive a release build over WebDriver. They use only the Python standard library
(`bench/compat.py` also needs Pillow) and serve their own local pages, except the tests named after
real sites (YouTube and similar), which need the network.

```sh
cd bench
FERRATE_SHELL=../servo/target/release/servoshell FERRATE_PORT_OFFSET=0 python3 test_find.py
python3 ci.py                 # e2e tests, quick perf set and a top-10 compatibility run
```

`FERRATE_SHELL` defaults to `../servo/target/release/servoshell`. `FERRATE_PORT_OFFSET` shifts the
WebDriver ports so that several tests can run at once. `test_tab_shortcuts.py` needs macOS Accessibility
permission. Engine unit tests: `./mach test-unit --release -p servoshell` in the fork; Servo's
web-platform tests run with `./mach test-wpt`.

## How it is developed

Most of the code in the fork and in this repository was written by AI coding agents (Anthropic's
Claude), working on separate branches. The owner of the project directs the work, reviews and tests
it, and decides what is merged. Each significant decision, including rejected approaches and measured
results, is recorded as an ADR in `docs/decisions/`. Commit messages carry `Co-Authored-By` lines for
the agents.

## Contributing

Issues and pull requests are welcome on GitHub. Changes to the engine go to the Servo fork; changes that
are useful to Servo itself are better proposed upstream at https://github.com/servo/servo.

## Licence and credits

Ferrate is licensed under the Mozilla Public License 2.0 (`LICENSE`). The Servo fork keeps Servo's
MPL-2.0 licence. `third_party/` keeps the licences of the vendored projects.

Ferrate is built on [Servo](https://github.com/servo/servo). Code, styles, icons and strings adapted from
Firefox/Gecko (MPL-2.0), ports from Chromium/Blink (BSD-3-Clause), pdf.js and Readability.js
(Apache-2.0) and the other third-party components are listed in `THIRD_PARTY.md`.

Ferrate is an independent project. It is not affiliated with, sponsored or endorsed by the Mozilla
Foundation or Mozilla Corporation, the Servo project, the Linux Foundation, Linux Foundation Europe or
LF Projects, LLC, or Google. Firefox and Mozilla are trademarks of the Mozilla Foundation. Servo is a
registered trademark of LF Projects, LLC. Chrome and Chromium are trademarks of Google LLC. These names
are used only to describe what Ferrate is built on, compatible with, or compared against.
