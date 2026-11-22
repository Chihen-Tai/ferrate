# ADR-0024: M6 security — content processes that die with the browser, a Seatbelt sandbox, site-isolation modes, fuzzing, signed updates

Status: accepted (2026-11-23), branch `agent/m6sec` (worktree `wt/m6sec`)

## Context
Firefox's M6 security architecture is Fission (a process per site), a content sandbox, continuous
fuzzing and signed updates. Ferrate's spec puts resources first: 20-tab memory must stay ≤ 50% of
Firefox's. Starting state:
- `-M` (multiprocess) existed but content processes outlived a killed parent (39 orphans were
  found after testing; 10 more, 483 MB RSS, were found and killed at the start of this round).
- `-S` (sandbox) did nothing useful on Apple Silicon: the gaol code was compiled out for
  `aarch64` and `create_sandbox()` panicked.
- With `-M`, any page with a video crashed its content process, and extensions did not reach
  content processes (ADR-0015 gap).
- No fuzzing of the parsers Ferrate wrote (MSE demuxers, CRX/XPI, manifests, Content-Disposition,
  DNR) and no update mechanism.

Measurements below ran while other agents built (load average 17–40); memory is
`phys_footprint` summed over the process tree (`bench/bench.py`, `bench/tabs.py`).

## Decisions

### 1. Content processes die with the browser (`components/constellation/sandboxing.rs`, `process_manager.rs`)
- First thing in `run_content_process`, the child watches its parent: on macOS a kqueue
  `EVFILT_PROC`/`NOTE_EXIT` on `getppid()`, registered before the watcher thread starts (a parent
  that is already gone makes the registration fail with `ESRCH`, or `getppid()` is 1); on Linux
  `PR_SET_PDEATHSIG(SIGKILL)`. On exit the child calls `_exit(0)`. No polling, so no wakeups.
- On a normal shutdown the constellation gives every content process 2 s to exit and then kills and
  reaps the rest (`ProcessManager::shutdown`).
- `bench/test_multiprocess.py`: three sites with `-M` and `-M -S`; SIGKILL of the parent leaves 0 of 4
  content processes after 5 s; SIGTERM exits in 0.0–0.4 s with all children reaped.

### 2. Seatbelt sandbox for content processes (macOS)
- gaol's macOS backend is a thin `sandbox_init()` wrapper whose rule vocabulary (file reads, mach
  lookups, sysctl) cannot express what a content process needs (iokit classes, xpc services,
  posix shm, `file-map-executable`). macOS now builds its own profile string, adapted from Gecko's
  `security/sandbox/mac/SandboxPolicyContent.h` (MPL-2.0) at level 3, and calls `sandbox_init`
  (public, deprecated but used by Chrome and Firefox). Linux keeps gaol.
- Policy: `(deny default)` plus Gecko's explicit denies (`process-info*`, `nvram*`,
  `iokit-get-properties`, `file-map-executable`). Allowed:
  - reads and code mapping of `/System`, `/usr/lib`, the app bundle (or `target/release` in
    development builds) and the directories of dylibs already loaded (the conda prefix in
    development);
  - reads of Servo's resources, fonts (system, `/Library/Fonts`, `~/Library/Fonts`, the font
    registry cache and sandbox extensions issued by the font server), time zones, a few preference
    files, ColorSync/keyboard/spelling directories, and the GStreamer registry (read only);
  - Mach services: cfprefsd, opendirectory, launch services, trustd, fonts, VideoToolbox's
    `com.apple.coremedia.videodecoder` XPC service, CoreAudio; iokit user clients for IOSurface
    and audio; a list of sysctls.
  - **Denied:** every file write, all network (net is in the main process), fork/exec, reads of
    the home folder outside the listed directories (documents, SSH keys, other profiles).
- The child enters the sandbox after the IPC handshake (Mach ports already exchanged need no
  rule). A child that cannot enter it exits (fails closed). On macOS content processes are always
  spawned with `std::process::Command` and sandbox themselves, so they are waited for like any
  child.
- Verified with `sandbox_check(3)` against the live content processes
  (`bench/test_multiprocess.py`, compiled helper): `file-read-data ~/.zshrc`, `~/Documents`,
  `file-write-create /private/tmp/…`, `file-write-data ~/.zshrc`, `network-outbound` and
  `process-fork` are denied; reading `/System/Library/Fonts/Helvetica.ttc` is allowed.
- Works under the sandbox: `test_youtube.py` (play, frames advance, seek, pause, resume, search →
  click → play; 3 of 4 runs, the search step is flaky in every mode), `test_extensions.py` 55/55,
  `test_private_window.py`, `test_session_restore.py` (except its single-process thread count
  check, which does not apply to `-M`).
- **Cost:** blank page start 238 ms (`-M`) → 295 ms (`-M -S`), footprint 201 → 201 MB (5 runs,
  medians). The first version waited for GStreamer before `sandbox_init` and cost +200 ms; GStreamer
  now finishes initializing inside the sandbox, which only needs to map the bundled plugins and
  read the registry.

**What cannot be sandboxed further yet**
- GPU/WebGL/WebGPU and canvas run in the main process (as in Servo), which is not sandboxed; a GPU
  process like Firefox's would be needed.
- Media: GStreamer, VideoToolbox and CoreAudio run in the content process, so the profile allows the
  decoder XPC service, coreaudiod, IOSurface and audio iokit classes. Firefox moved decoding to an
  RDD process and audio to the parent ("audio remoting"); until Ferrate does, these stay open.
  Content processes decode video to CPU frames (see 2a).
- Fonts are read directly by content processes (CoreText), so font directories and the font
  server stay allowed.
- The main process is not sandboxed and trusts content processes' requests: net and storage do
  not check that a content process asks only for its own site's cookies and storage (Fission's
  "site-locked processes"). A compromised content process can still request another site's
  cookies through IPC. This is the largest remaining gap for site isolation.

### 2a. Fixed: video crashed every `-M` content process
The `WindowGLContext` handed to a content process carried the main process's CGL context and display
pointers; GStreamer dereferenced them (`gst_gl_context_cocoa_create_context`, SIGSEGV) on the first
video, so YouTube failed with `-M` on the baseline too. Content processes now get an unknown GL
context and decode to CPU frames. Cost: the GL video path of ADR-0014 (1080p60 CPU 76% → 40–46%)
applies only in single-process mode; with `-M` video uses the CPU conversion path.

### 3. Site isolation
- `shell_site_isolation` pref, read at startup, in Settings → Privacy & Security → Site Isolation:
  `off` (content in the browser process), `shared` (sandboxed content processes, at most
  `process_model_max_content_processes`, 4 unless set; past the cap a new site joins the least
  loaded one, like Chrome's renderer process limit), `strict` (one sandboxed process per site,
  Fission-like). Both process modes enable the sandbox. `-M`/`-S` still force them. Settings
  offers only `off` and `strict` (see below for `shared`).
- The constellation's event-loop cap now also applies with multiprocess when
  `process_model_max_content_processes` is non-zero; 0 keeps ADR-0005's "never merge sites".
- **The tab memory budget now counts content processes** (`ports/servoshell/memory.rs` adds every
  child's `phys_footprint`). Before, with `-M` the budget saw only the main process and never
  unloaded a tab. Check: `-M -S`, budget 700 MB, three 200 MB pages on three sites: 874 MB → one
  background tab unloaded and its process gone → 623 MB.
- **Extensions in `-M` (ADR-0015 gap closed):** the registry (shim, content scripts, CSS) is
  serializable; a new content process gets the main process's copy with its startup info, and with
  `-M` every `set_extension_runtime` in the main process is forwarded by the constellation to every
  event loop (`SetExtensionRuntime`). `test_extensions.py`: 55/55 in default, `-M` and `-M -S`
  (baseline `-M` stops with a WebDriver error).

### Site isolation: measurements and recommendation
20 sites (`bench/tabs.py`, 300 s idle, 60 s CPU window), same session, load average 9–36:

| Mode | Footprint after load | Footprint after 5 min idle | Idle CPU | Processes | ÷ Firefox (idle) |
|---|---|---|---|---|---|
| Firefox 160 | 3177 MB | **5717 MB** | 14.8% | 81 | — |
| Ferrate `off`, baseline binary | 3903 MB | 8473 MB | 102% | 1 | 148% |
| Ferrate `off`, this branch | 4337 MB | 6800 MB | 98% | 1 | 119% |
| Ferrate `strict` (budget not yet counting children) | 5639 MB | 5187 MB | 5.6% | 31 | 91% |
| Ferrate `shared` (4 processes) | — | — | — | — | hung (2 of 2 runs) |

- **Today's single-process numbers are not comparable with ADR-0012's 2960 MB:**
  `stackoverflow.com/questions` runs away (one core, 1.5 GB and growing after 2 min; it shows
  in the per-process breakdown below and on the baseline binary). In single-process mode it takes
  the whole browser's idle CPU to ~100% and its memory cannot be reclaimed; in `strict` mode it is
  one process. To be investigated separately (a Servo bug on that page).
- Per-process breakdown in `strict` with unloading off, 2 min after load: main process 1179 MB, 30
  content processes 5843 MB (stackoverflow 1552, cnn 538, npr 309, nytimes 320, youtube 232+292,
  …). Cross-site iframes get their own processes; the smallest content processes (iframes, blank)
  are **36–48 MB**, which is the fixed cost of a content process (JS runtime, style, font and
  image caches, IPC threads). 30 processes ≈ 1.1–1.4 GB of fixed cost, before duplicated caches.
- Startup is unaffected in practice: the first content process starts in parallel with the window
  (blank page 246 ms `off`, 238 ms `-M`, 295 ms `-M -S`).
- `shared` merges sites into one content process, which means one script thread: a busy or
  runaway site stalls every site sharing it. In both valid 20-site runs a page load timed out
  and the following new tab never finished, so it is not offered in Settings. A useful "shared"
  mode needs several script threads per content process (one per site, as single-process mode
  already does in one process); Servo spawns exactly one event loop per content process today.
- One of two `strict` runs also hit a page-load timeout followed by a new tab that never
  finished (machine load ~30); not diagnosed.

**Recommendation: keep `off` as the default; offer `strict` in Settings.** The spec's first
priority is resources and the memory target is ≤ 50% of Firefox (≤ 2.86 GB in this session).
Single-process with tab unloading met it in ADR-0012 (47%); `strict` costs about 1.1–1.4 GB of
fixed per-process overhead for 20 sites on top of the same page memory, so even a perfect budget
would leave it near the 3 GB budget only by unloading more tabs. What `strict` buys today is
smaller than Fission's: the main process does not yet check that a content process asks only for
its own site's data (see Gaps), so isolation protects memory contents from Spectre-style reads
and contains crashes and runaways, but not a fully compromised renderer's IPC. When that check
exists and per-process overhead is lower (shared font/style caches, a lighter runtime), revisit a
hybrid default: `strict` for sites where the user is signed in (cookies set by a login form) and
for cross-site iframes, everything else in-process.

### 4. Fuzzing (`fuzz/`, cargo-fuzz + libFuzzer, nightly only for fuzzing)
- The targets compile the parser sources directly (`#[path]`), so no Servo crate is built:
  `mse_demux` (fMP4/WebM appended in chunks, then the track buffers: process, evict, seek, read,
  remove), `extension_package` (CRX2/CRX3/zip), `extension_manifest` (lenient JSON, MV2/MV3),
  `content_disposition` (with safety invariants on the sanitized name: non-empty, ≤ 255 bytes, not
  hidden, no `/ \ NUL :`), `dnr_rules` (ruleset + request URL, four resource types). Seeds in
  `fuzz/corpus/` (tiny ffmpeg clips, the test extensions as XPI/CRX2/CRX3, manifests, headers,
  rules). `net/content_disposition.rs` was split out of `download.rs` for this.
- Nightly installed into the conda env's rustup (`nightly-aarch64-apple-darwin`, rustc 1.102.0
  2026-11-21); the default stays 1.99.1. Run: `cargo +nightly fuzz run <target> corpus/<target>`.
- Results (20 min per target per run, ASan):

| Target | Runs | Crashes found | Fixed |
|---|---|---|---|
| mse_demux | 0.44 M + 2.12 M (clean) | 3: 64-bit box size below its header (slice panic); trun sample count 2^32 with no per-sample fields → a 4 KB append allocated GBs of frames (a page could exhaust memory); empty full boxes (tkhd/mdhd/elst/tfdt/trun) read their version byte out of bounds | box sizes checked and capped at 1 TiB; sample count and offsets bounded by moof+mdat size; empty boxes skipped |
| extension_package | 0.42 M + 2.77 M (clean) | 1: zip shorter than 22 bytes starting with the EOCD signature → `unwrap` panic | checked |
| extension_manifest | 3.05 M | 0 | |
| content_disposition | 0.23 M + 0.03 M + 3.68 M (clean) | 2: trailing dots left when an overlong extension was dropped (`z,..`); a stem cut to nothing left a hidden `.ext` file | stem trimmed; extensions over 64 bytes dropped |
| dnr_rules | 2.49 M | 0 | |

  The parsers' unit tests also run through the fuzz crate (`cargo +nightly test --lib`: 30 pass).

### 5. Updates (`ports/servoshell/desktop/update.rs`)
- Off unless `shell_update_url` is set (empty by default: no request is ever made).
- Manifest: `{"payload": base64(JSON), "signature": base64(ed25519(payload))}`; payload
  `{product, platform, version, url, sha256, size}`. Verified with ed25519-dalek (`verify_strict`;
  already in the tree for WebCrypto) against `shell_update_public_key` or the key built in from
  `FERRATE_UPDATE_PUBLIC_KEY`. Only a newer version for this product and platform is accepted
  (no downgrade by replaying an old manifest).
- Sparkle-style staging: download through the net stack, check size and SHA-256, unpack with
  `ditto` next to the running `.app` (same volume), require a valid code signature if the running
  app is signed, write `updates/pending.json`. At exit the old bundle is renamed aside and the new one
  renamed in (rolled back if that fails); the next start runs the new version. Sparkle itself was
  not used: it is MIT but brings an Objective-C framework, XPC installer services and an appcast
  format for what is ~280 lines here.
- Signing a release: `openssl genpkey -algorithm ed25519`, `openssl pkeyutl -sign -rawin` over the
  payload bytes; the raw public key is the last 32 bytes of `openssl pkey -pubout -outform DER`.
- `bench/test_update.py`: a local server and a test key; a valid update is staged and installed at
  exit; a manifest signed with another key is refused before the archive is fetched; an archive with
  a wrong hash is refused; no leftovers.

## Costs
- Binary size: no measurable change (the code is small; ed25519-dalek was already linked).
- Single-process (default): nothing new runs. The parent watcher and the sandbox exist only in
  content processes; updates do nothing unless configured.
- `-M -S` start: +57 ms over `-M` for a blank page (above).

## Gaps
- Content processes are not site-locked in the main process (see 2); no Xray wrappers for
  content scripts (ADR-0015).
- GPU, media and fonts as described in 2; the main process is unsandboxed.
- Updates: no UI (no "Check for updates" button or restart prompt), no delta updates, the archive
  is held in memory while downloading, no freeze-attack protection (a server can keep serving an
  old manifest; an `expires` field would fix it), Linux/Windows install steps are not written.
- Fuzzing runs were 20 min per target; there is no CI job; places/frecency code was not fuzzed (it
  parses no untrusted bytes beyond URLs, which `url` handles).
- `test_session_restore`'s "fewer script threads" check counts threads of the main process and
  fails with `-M` by design; `test_tab_unload`'s "memory released" check fails with `-M -S` (it
  measures a process the page no longer lives in; restore, reload and the dirty-form rule pass).
- With `-M`, video uses the CPU colour-conversion path (2a); the GL path needs the decoder in the
  main process or a shared GL surface across processes.
- `-M` under heavy machine load: a page-load timeout was followed by a new tab that never finished
  loading (1 of 2 `strict` runs, 2 of 2 `shared` runs); not diagnosed.
- A main process whose content process had crashed (the pre-2a video crash) ignored SIGTERM 77 min
  later and needed SIGKILL; shutdown after a content-process crash can hang. Its children were
  gone (they exit with the parent), but the hang itself is not fixed.
- `stackoverflow.com/questions` runs away in Servo (one core, unbounded memory); not investigated.

## Third-party code
| Component | License | Use |
|---|---|---|
| Gecko `security/sandbox/mac/SandboxPolicyContent.h` | MPL-2.0 | Content sandbox rules, adapted in `components/constellation/sandboxing.rs` |
| ed25519-dalek 3.0 (already in Cargo.lock via WebCrypto) | BSD-3-Clause | Update manifest signatures |
| libfuzzer-sys 0.4 (bundles LLVM libFuzzer) | MIT OR Apache-2.0; libFuzzer Apache-2.0 WITH LLVM-exception | `fuzz/` only, not shipped |
| cargo-fuzz 0.13.2, Rust nightly | MIT OR Apache-2.0 | Tools, not shipped |
| serde `rc` feature | MIT OR Apache-2.0 | no new crate |
| `ditto`, `codesign` (macOS) | system tools | update unpacking and signature check |
