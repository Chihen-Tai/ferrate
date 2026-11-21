# Third-party code

| Component | Source repo | Revision | License | Use |
|---|---|---|---|---|
| Servo | https://github.com/servo/servo | 2c70a27b1 (2026-11-20) | MPL-2.0 | Engine base (fork, branch `ferrule`) |
| surfman (fork in `third_party/surfman`) | https://github.com/servo/surfman | 0.14.0 + Ferrule patch | MIT OR Apache-2.0 OR MPL-2.0 | GL surfaces; patched so the macOS CVDisplayLink runs only while presenting |
| adblock-rust (`adblock` crate) | https://github.com/brave/adblock-rust | 0.13.6 | MPL-2.0 | Network filter engine (ETP/adblock) |
| Firefox UI icons (`servo/resources/ui-icons/*.svg`) | https://github.com/mozilla-firefox/firefox (`browser/themes`, `toolkit/themes`) | 893a7ba9f (2026-11-20) | MPL-2.0 (headers kept) | 14 toolbar/identity icons. No branding: logos and wordmarks under `browser/branding` are trademarks and are not used |

## Data downloaded at runtime (not shipped)
| List | Source | License |
|---|---|---|
| EasyList, EasyPrivacy | https://easylist.to | GPL-3.0 / CC BY-SA 3.0 (dual) |
| Disconnect tracking protection | https://github.com/disconnectme/disconnect-tracking-protection | GPL-3.0 |

## Reference only (not linked)
| Source | License | Note |
|---|---|---|
| Pryancito/eclipse PR #2417 (SilverSurfer MSE) | MIT | Vendored Servo 0.7 copies, untested on real YouTube; design reference for MSE |
| servo/servo PR #40423, #47269 (MSE drafts) | MPL-2.0 | Candidate bases for M2 MSE |
| Gecko engine sources (`reference/firefox`: `dom/media/mediasource`, `dom/base/nsFind.cpp`, ...) | MPL-2.0 | Algorithm reference for MSE, find-in-page and downloads; ports keep attribution |
| Chromium / Blink (single files fetched from chromium.googlesource.com) | BSD-3-Clause | Algorithm reference for MSE (ChunkDemuxer, SourceBufferState), find (TextFinder/FindBuffer), downloads (HttpContentDisposition, filename_util); ports carry the BSD notice |
| Firefox front end (`reference/firefox`, sparse clone, gitignored) | MPL-2.0 | Design spec for the chrome: colors and metrics from the Proton design tokens, tab/urlbar CSS; reimplemented in egui (`desktop/chrome.rs`) |
