# Third-party code

| Component | Source repo | Revision | License | Use |
|---|---|---|---|---|
| Servo | https://github.com/servo/servo | 2c70a27b1 (2026-11-20) | MPL-2.0 | Engine base (fork, branch `ferrate`) |
| surfman (fork in `third_party/surfman`) | https://github.com/servo/surfman | 0.14.0 + Ferrate patch | MIT OR Apache-2.0 OR MPL-2.0 | GL surfaces; patched so the macOS CVDisplayLink runs only while presenting |
| adblock-rust (`adblock` crate) | https://github.com/brave/adblock-rust | 0.13.6 | MPL-2.0 | Network filter engine (ETP/adblock) |
| Firefox UI icons (`servo/resources/ui-icons/*.svg`) | https://github.com/mozilla-firefox/firefox (`browser/themes`, `toolkit/themes`) | 893a7ba9f (2026-11-20) | MPL-2.0 (headers kept) | 23 toolbar, identity, bookmark, downloads, find bar and extension icons. No branding: logos and wordmarks under `browser/branding` are trademarks and are not used |

| MSE DOM layer from servo/servo PR #47269 | https://github.com/servo/servo/pull/47269 | 2026-08 | MPL-2.0 | Ported MediaSource/SourceBuffer/SourceBufferList, object URL store, duration and end-of-stream algorithms, WPT expectations; its byte-stream parser and playback path were replaced |
| Gecko `dom/media/mediasource/TrackBuffersManager.cpp` | https://github.com/mozilla-firefox/firefox | 893a7ba9f | MPL-2.0 | MSE eviction order and thresholds, reimplemented in `components/media/player/mse.rs` |

| Chromium extension code (ports, source file named in comments) | https://chromium.googlesource.com/chromium/src | main (2026-11) | BSD-3-Clause | `components/crx_file/crx_verifier.cc`; `extensions/common/{message_bundle,url_pattern}.cc`; `components/url_pattern_index/*`; `extensions/browser/api/declarative_net_request/{indexed_rule,ruleset_matcher_base,flat_ruleset_indexer,composite_matcher,ruleset_manager,extension_url_pattern_index_matcher,regex_rules_matcher,constants,utils}.cc`; `base/strings/escape.cc`; permission prompt wording |
| Firefox extension icons and about:addons layout | https://github.com/mozilla-firefox/firefox | 893a7ba9f | MPL-2.0 | `extension.svg`, `extensionGeneric.svg` (headers kept); about:addons layout reimplemented after `aboutaddons.css` |

| Firefox default MV2 extension CSP (`modules/libpref/init/all.js`) | https://github.com/mozilla-firefox/firefox | 893a7ba9f | MPL-2.0 | Value of `extensions.webextensions.default-content-security-policy` |

| Firefox container icons and colours | https://github.com/mozilla-firefox/firefox (`browser/components/contextualidentity/content/{fingerprint,briefcase,dollar,cart}.svg`, `usercontext.css`) | 893a7ba9f | MPL-2.0 (headers kept) | `resources/ui-icons/container-*.svg`; colour values only from `usercontext.css` |

| pdf.js 6.5.438 (`resources/pdfjs/`) | https://github.com/mozilla/pdf.js | 6.5.438 | Apache-2.0 | Built-in PDF viewer. Bundled data: Adobe cmaps (BSD-style), Foxit fonts and JBIG2 (BSD-3-Clause, PDFium), OpenJPEG (BSD-2-Clause), qcms (MIT), ICC profile (CC0). GPL Liberation fonts removed |
| Readability.js / Readability-readerable.js | https://github.com/mozilla/readability | 0.6.0 | Apache-2.0 | Reader View extraction |
| Firefox reader view styles and icons | https://github.com/mozilla-firefox/firefox | 893a7ba9f | MPL-2.0 (headers kept) | `aboutReader.css`, `aboutReader.html` (adapted), reader icons |
| Gecko timeout budget throttling | https://github.com/mozilla-firefox/firefox (`dom/base/TimeoutManager.cpp`, `TimeoutBudgetManager.cpp`, `StaticPrefList.yaml`) | 893a7ba9f | MPL-2.0 | Adapted in `components/script/event_loop/timers.rs` |

| Gecko macOS content sandbox policy (`security/sandbox/mac/SandboxPolicyContent.h`) | https://github.com/mozilla-firefox/firefox | 893a7ba9f | MPL-2.0 | Adapted into the Seatbelt profile in `components/constellation/sandboxing.rs` |
| libfuzzer-sys 0.4 (fuzz targets only, not shipped) | https://github.com/rust-fuzz/libfuzzer | 0.4 | MIT/Apache-2.0 (bundles LLVM libFuzzer, Apache-2.0 WITH LLVM-exception) | `fuzz/` |

| Blink HTML parser fast path (`third_party/blink/renderer/core/html/parser/html_document_parser_fastpath.cc`) | https://chromium.googlesource.com/chromium/src | main (2026-11) | BSD-3-Clause | Ported as the innerHTML/DOMParser fast path, `components/script/dom/servoparser/fastpath.rs` (BSD notice in the file header) |
| Blink `HarfBuzzFace::HasSpaceInLigaturesOrKerning` (`third_party/blink/renderer/platform/fonts/shaping/harfbuzz_face.cc`) | https://chromium.googlesource.com/chromium/src | main (2026-11) | BSD-3-Clause | Ported as `Shaper::space_in_layout_tables` in `components/fonts/shapers/harfbuzz.rs` (BSD notice at the function): fonts whose space glyph is in GSUB/GPOS are shaped whole instead of word by word |

## Data downloaded at runtime (not shipped)
| List | Source | License |
|---|---|---|
| EasyList, EasyPrivacy | https://easylist.to | GPL-3.0 / CC BY-SA 3.0 (dual) |
| Disconnect tracking protection | https://github.com/disconnectme/disconnect-tracking-protection | GPL-3.0 |

## Reference only (not linked)
| Source | License | Note |
|---|---|---|
| Pryancito/eclipse PR #2417 (SilverSurfer MSE) | MIT | Vendored Servo 0.7 copies, untested on real YouTube; design reference for MSE |
| servo/servo PR #40423 (MSE draft) | MPL-2.0 | Evaluated for MSE, not used (stubs only) |
| Gecko engine sources (`reference/firefox`: `dom/media/mediasource`, `dom/base/nsFind.cpp`, ...) | MPL-2.0 | Algorithm reference for MSE, find-in-page and downloads; ports keep attribution |
| Firefox Spectre JIT pref defaults (`modules/libpref/init/StaticPrefList.yaml`) | MPL-2.0 | Default values and the isolated-content rule only, `components/script/runtime/script_runtime.rs`; no code copied |
| Gecko `gfxFont::SplitAndInitTextRun` | MPL-2.0 | Design reference for word-by-word shaping with a per-font word cache (`components/fonts/font.rs`); no code copied |
| Chromium / Blink (single files fetched from chromium.googlesource.com) | BSD-3-Clause | Algorithm reference for MSE (ChunkDemuxer, SourceBufferState), find (TextFinder/FindBuffer), downloads (HttpContentDisposition, filename_util); ports carry the BSD notice |
| Downloads ports (`components/net/download.rs`) | BSD-3-Clause / MPL-2.0 | Content-Disposition parsing from Chromium `net/http/http_content_disposition.cc` (BSD notice in the source); file name sanitizing from Gecko `nsExternalHelperAppService::SanitizeFileName`. Icons `downloads.svg`, `folder.svg`, `delete.svg` added to `resources/ui-icons/` (MPL-2.0, headers kept) |
| Firefox about:preferences styles (`servo/resources/resource_protocol/preferences.css`, `preferences.html`) | MPL-2.0 (headers kept) | Adapted from `toolkit/themes/shared/in-content/common-shared.css`, `browser/themes/shared/preferences/preferences.css`, design tokens; category icons inlined from `browser/themes/shared/preferences/category-*.svg` and `icons/home.svg`; strings from `browser/locales/en-US/browser/preferences/preferences.ftl` |
| GStreamer 1.28 sources (`vtdec.c`, `gstbasesrc.c`, `gstappsrc.c`, `gstplay.c`) | LGPL-2.1+ | Read only to locate a vtdec bug and an appsrc seek race; no code copied (GStreamer itself is linked dynamically) |
| Gecko `dom/media/MediaFormatReader.cpp` | MPL-2.0 | Idea of resuming at the next keyframe when a stream changes mid-GOP; reimplemented |
| Firefox front end (`reference/firefox`, sparse clone, gitignored) | MPL-2.0 | Design spec for the chrome: colors and metrics from the Proton design tokens, tab/urlbar CSS; reimplemented in egui (`desktop/chrome.rs`) |
| Gecko scroll animation physics (`gfx/layers/AxisPhysicsMSDModel.cpp`, `layout/generic/ScrollAnimationMSDPhysics.cpp`, `layout.css.scroll-snap.spring-constant` / `damping-ratio` prefs) | MPL-2.0 | Critically damped spring model, finish condition, velocity clamp and constants for smooth scrolling; reimplemented in closed form in `components/paint/webview_renderer.rs` (ADR-0043) |
