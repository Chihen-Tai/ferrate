# Third-party code

Ferrate's own code and documentation are licensed under the Mozilla Public License 2.0 (`LICENSE`).
The Servo fork keeps Servo's `LICENSE` (MPL-2.0). Code ported from Firefox/Gecko stays under MPL-2.0;
code ported from Chromium/Blink keeps its BSD-3-Clause notice (full text at the end of this file);
`third_party/` directories keep their own licence files.

"Firefox" and "Mozilla" are trademarks of the Mozilla Foundation, "Servo" is a registered trademark
of LF Projects, LLC, and "Chrome" and "Chromium" are trademarks of Google LLC. Ferrate is not
affiliated with or endorsed by any of them. No Firefox, Mozilla, Servo or Chrome logos or wordmarks are
used in Ferrate's user interface; the Ferrate icon is original.

| Component | Source repo | Revision | License | Use |
|---|---|---|---|---|
| Servo | https://github.com/servo/servo | 2c70a27b1 (2026-11-20) | MPL-2.0 | Engine base (fork, branch `ferrate`) |
| surfman (fork in `third_party/surfman`) | https://github.com/servo/surfman | 0.14.0 + Ferrate patch | MIT OR Apache-2.0 OR MPL-2.0 | GL surfaces; patched so the macOS CVDisplayLink runs only while presenting |
| adblock-rust (`adblock` crate) | https://github.com/brave/adblock-rust | 0.13.6 | MPL-2.0 | Network filter engine (ETP/adblock) |
| Firefox UI icons (`servo/resources/ui-icons/*.svg`) | https://github.com/mozilla-firefox/firefox (`browser/themes`, `toolkit/themes`) | 893a7ba9f (2026-11-20) | MPL-2.0 (headers kept) | 23 toolbar, identity, bookmark, downloads, find bar and extension icons. No branding: logos and wordmarks under `browser/branding` are trademarks and are not used |

| MSE DOM layer from servo/servo PR #47269 | https://github.com/servo/servo/pull/47269 | 2026-08 | MPL-2.0 | Ported MediaSource/SourceBuffer/SourceBufferList, object URL store, duration and end-of-stream algorithms, WPT expectations; its byte-stream parser and playback path were replaced |
| Gecko `dom/media/mediasource/TrackBuffersManager.cpp` | https://github.com/mozilla-firefox/firefox | 893a7ba9f | MPL-2.0 | MSE eviction order and thresholds, reimplemented in `components/media/player/mse.rs` |

| Chromium extension code (ports, source file named in comments) | https://chromium.googlesource.com/chromium/src | main (2026-11) | BSD-3-Clause | `components/crx_file/crx_verifier.cc`; `extensions/common/{message_bundle,url_pattern}.cc`; `components/url_pattern_index/*`; `extensions/browser/api/declarative_net_request/{indexed_rule,ruleset_matcher_base,flat_ruleset_indexer,composite_matcher,ruleset_manager,extension_url_pattern_index_matcher,regex_rules_matcher,constants,utils}.cc`; `base/strings/escape.cc` (`EscapeQueryParamValue`, in `components/net/dnr.rs`); permission prompt wording. Each ported file carries a Chromium copyright line pointing to `LICENSE-CHROMIUM` in the fork |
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
| Firefox HTTPS-Only error page (`toolkit/locales/en-US/toolkit/about/aboutHttpsOnlyError.ftl`, Proton colours) | https://github.com/mozilla-firefox/firefox | 893a7ba9f | MPL-2.0 | Strings adapted in `components/default-resources/resources/httpsonly.html` |
| Firefox menu bar (`browser/base/content/browser-menubar.inc.xhtml`) | https://github.com/mozilla-firefox/firefox | 893a7ba9f | MPL-2.0 | Menu structure and labels, `ports/servoshell/desktop/menubar.rs` |
| Firefox find bar (`toolkit/content/widgets/findbar.js`, `toolkit/themes/shared/findbar.css`) | https://github.com/mozilla-firefox/firefox | 893a7ba9f | MPL-2.0 | Layout, metrics and behaviour, `ports/servoshell/desktop/findbar.rs` |
| Firefox downloads panel (`browser/themes/shared/downloads/`, `DownloadUtils`) | https://github.com/mozilla-firefox/firefox | 893a7ba9f | MPL-2.0 | Panel layout and size/time formatting, `ports/servoshell/desktop/downloads.rs` |
| Firefox address bar and new tab page (`browser/themes/shared/urlbar/view-proton.css`, new tab tokens) | https://github.com/mozilla-firefox/firefox | 893a7ba9f | MPL-2.0 | `ports/servoshell/desktop/places_ui.rs`, `resources/resource_protocol/newtab.css` |
| Firefox design tokens (`toolkit/themes/shared/design-system/dist/tokens-shared.css`, `tokens-brand.css`) | https://github.com/mozilla-firefox/firefox | 893a7ba9f | MPL-2.0 (headers kept) | `resources/resource_protocol/reader/tokens-*.css`; reader settings mapping after `AboutReader.sys.mjs` in `reader/reader.js` |
| Firefox about:preferences styles (`preferences.css`, `preferences.html`) | https://github.com/mozilla-firefox/firefox | 893a7ba9f | MPL-2.0 (headers kept) | Adapted from `toolkit/themes/shared/in-content/common-shared.css`, `browser/themes/shared/preferences/preferences.css` and the design tokens; category icons inlined from `browser/themes/shared/preferences/category-*.svg` and `icons/home.svg`; strings from `browser/locales/en-US/browser/preferences/preferences.ftl` |
| Downloads ports (`components/net/download.rs`, `content_disposition.rs`) | Chromium / Firefox | main (2026-11) / 893a7ba9f | BSD-3-Clause / MPL-2.0 | Content-Disposition parsing from Chromium `net/http/http_content_disposition.cc` (BSD notice in the source); file name sanitizing from Gecko `nsExternalHelperAppService::SanitizeFileName`. Icons `downloads.svg`, `folder.svg`, `delete.svg` in `resources/ui-icons/` (MPL-2.0, headers kept) |
| Blink `HarfBuzzFace::HasSpaceInLigaturesOrKerning` (`third_party/blink/renderer/platform/fonts/shaping/harfbuzz_face.cc`) | https://chromium.googlesource.com/chromium/src | main (2026-11) | BSD-3-Clause | Ported as `Shaper::space_in_layout_tables` in `components/fonts/shapers/harfbuzz.rs` (BSD notice at the function): fonts whose space glyph is in GSUB/GPOS are shaped whole instead of word by word |

## Data downloaded at runtime (not shipped)
Each user's browser downloads these lists from their publishers (`components/net/content_blocker.rs`) and
converts them locally; neither this repository nor the fork contains or redistributes them.

| List | Source | License |
|---|---|---|
| EasyList, EasyPrivacy | https://easylist.to | GPL-3.0-or-later or CC BY-SA 3.0-or-later (dual, https://easylist.to/pages/licence.html) |
| Disconnect tracking protection (`services.json`) | https://github.com/disconnectme/disconnect-tracking-protection | CC BY-NC-SA 4.0, © Disconnect, Inc. Non-commercial only: commercial use needs a licence from Disconnect (support@disconnect.me) |

## Data in this repository
| Data | Source | License / terms | Use |
|---|---|---|---|
| `bench/data/tranco-top100.json` | Tranco list GQ9JK (https://tranco-list.eu, Le Pochat et al., NDSS 2019) | Free to use, citation requested | Top-100 site list for `bench/compat.py` and `bench/tabs.py` |
| `bench/fixtures/*.mp4`, `*.webm` | Generated locally (ffmpeg `testsrc`, GStreamer test sources) | Ferrate, MPL-2.0 | Media test fixtures |

## Libraries bundled by `mach package` (macOS)

`mach package` builds Ferrate.app from the LGPL-only conda env `ferrate-dist` (ADR-0047): ffmpeg 9.0.2
`lgpl` build (LGPL-3.0-or-later, `--enable-version3`, no `--enable-gpl`), no x264/x265. GStreamer, GLib,
gst-libav, cairo, pango, librsvg, libplacebo, mpg123, LAME and others are LGPL and dynamically linked in
`Contents/MacOS/lib`; the rest are permissive (BSD/MIT/Apache/ISC/Zlib/Unicode-3.0; FreeType under FTL).
Packaging fails if a GPL, non-free or untraceable library would be bundled. The per-file inventory with
versions, conda builds, source URLs and licence texts is generated into `THIRD-PARTY-NOTICES.html` (in the
app, as about:license, and next to it in the dmg) and `bundled-libraries.tsv`.

Codecs: H.264, HEVC, VP9 and AV1 normally decode through macOS VideoToolbox. The bundle also contains
software decoders for H.264, HEVC and AAC (FFmpeg) and a conda-forge build of OpenH264, which Cisco's
patent licence does not cover. Whether to distribute them is the distributor's decision.

| cargo-about | https://github.com/EmbarkStudios/cargo-about | 0.9.3 (conda-forge) | MIT OR Apache-2.0 | Generates the crate notices at package time (build tool, not shipped) |

## Reference only (not linked)
| Source | License | Note |
|---|---|---|
| Pryancito/eclipse PR #2417 (SilverSurfer MSE) | MIT | Vendored Servo 0.7 copies, untested on real YouTube; design reference for MSE |
| servo/servo PR #40423 (MSE draft) | MPL-2.0 | Evaluated for MSE, not used (stubs only) |
| Gecko engine sources (`reference/firefox`: `dom/media/mediasource`, `dom/base/nsFind.cpp`, ...) | MPL-2.0 | Algorithm reference for MSE, find-in-page and downloads; ports keep attribution |
| Firefox Spectre JIT pref defaults (`modules/libpref/init/StaticPrefList.yaml`) | MPL-2.0 | Default values and the isolated-content rule only, `components/script/runtime/script_runtime.rs`; no code copied |
| Gecko `gfxFont::SplitAndInitTextRun` | MPL-2.0 | Design reference for word-by-word shaping with a per-font word cache (`components/fonts/font.rs`); no code copied |
| Chromium / Blink (single files fetched from chromium.googlesource.com) | BSD-3-Clause | Algorithm reference for MSE (ChunkDemuxer, SourceBufferState), find (TextFinder/FindBuffer), downloads (HttpContentDisposition, filename_util); ports carry the BSD notice |
| GStreamer 1.28 sources (`vtdec.c`, `gstbasesrc.c`, `gstappsrc.c`, `gstplay.c`) | LGPL-2.1+ | Read only to locate a vtdec bug and an appsrc seek race; no code copied (GStreamer itself is linked dynamically) |
| Gecko `dom/media/MediaFormatReader.cpp` | MPL-2.0 | Idea of resuming at the next keyframe when a stream changes mid-GOP; reimplemented |
| Firefox front end (`reference/firefox`, sparse clone, gitignored) | MPL-2.0 | Design spec for the chrome: colors and metrics from the Proton design tokens, tab/urlbar CSS; reimplemented in egui (`desktop/chrome.rs`) |
| Gecko scroll animation physics (`gfx/layers/AxisPhysicsMSDModel.cpp`, `layout/generic/ScrollAnimationMSDPhysics.cpp`, `layout.css.scroll-snap.spring-constant` / `damping-ratio` prefs) | MPL-2.0 | Critically damped spring model, finish condition, velocity clamp and constants for smooth scrolling; reimplemented in closed form in `components/paint/webview_renderer.rs` (ADR-0043) |
| Gecko `layout/generic/ScrollAnimationBezierPhysics.cpp` and the `general.smoothScroll.*` prefs | MPL-2.0 | Timing curve (cubic-bezier(0.25, 0, 0.6, 1)) and durations (150 ms keyboard, 50-200 ms mouse wheel) for keyboard and wheel smooth scrolls; reimplemented in `components/paint` (ADR-0045) |

## Chromium licence (BSD-3-Clause)
Applies to the Chromium and Blink ports listed above, in the Servo fork and in `patches/`.

```
Copyright 2015 The Chromium Authors

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are
met:

   * Redistributions of source code must retain the above copyright
notice, this list of conditions and the following disclaimer.
   * Redistributions in binary form must reproduce the above
copyright notice, this list of conditions and the following disclaimer
in the documentation and/or other materials provided with the
distribution.
   * Neither the name of Google LLC nor the names of its
contributors may be used to endorse or promote products derived from
this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
"AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
(INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```
