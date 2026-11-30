# ADR-0047: Distribution build (macOS)

Status: accepted (2026-11-30)

## Context
`mach package` copied GStreamer and FFmpeg from the shared conda env `ferrate`, whose ffmpeg is the
conda-forge `gpl` build (--enable-gpl --enable-version3, linked to x264/x265). The app had no licence
notices, shipped Servo logos and a Servo .desktop file, and its version stamp could lag HEAD.
Ferrate's rule is "no GPL". No binary had been distributed.

## Decision
- Distributable packages take GStreamer from conda env `ferrate-dist`: a clone of `ferrate` with
  ffmpeg 9.0.2 `lgpl_ha3d7a35_8` (LGPL-3.0-or-later), without x264/x265, plus cargo-about 0.9.3.
  Builds keep using `ferrate` (servoshell links GStreamer only via @rpath). mach takes GStreamer from
  $FERRATE_GSTREAMER_ROOT, else $CONDA_PREFIX. Package with `conda activate ferrate-dist && ./mach package --release`.
- Every macOS `mach package` runs python/servo/distribution.py and fails on: GPL/AGPL/non-free conda
  licences (reviewed exceptions in LICENSE_OVERRIDES), denylisted library names, FFmpeg configured with
  --enable-gpl/--enable-nonfree, GStreamer plugins not LGPL/BSD/MIT/MPL, files of unknown origin or
  without licence text, and any load command, rpath or install name outside the bundle. The inventory
  goes to target/<profile>/bundled-libraries.tsv.
- Notices are generated at package time (cargo-about + etc/ferrate-notices.html: Ferrate/MPL-2.0 and
  source URLs, trademarks, Firefox-derived assets, Chromium BSD, pdf.js/Readability, bundled native
  libraries with versions/sources/licence texts, Apache NOTICE files, SpiderMonkey's embedded code,
  MPL-2.0 text) into Contents/Resources/THIRD-PARTY-NOTICES.html and LICENSE, served as
  about:license (Help > License), and copied next to the app in the dmg. Credits.rtf says what
  Ferrate is.
- A packaged app sets GST_PLUGIN_SYSTEM_PATH_1_0 and GIO_MODULE_DIR to a missing directory,
  GST_REGISTRY_FORK=no and its own registry, so build-machine paths baked into the libraries are never used.
- Signing: dylibs, then the app with the hardened runtime and support/macos/Ferrate.entitlements
  (allow-jit, audio-input, camera). Ad hoc by default (plus disable-library-validation, needed without
  a Team ID); FERRATE_CODESIGN_IDENTITY selects a Developer ID and adds --timestamp. Not notarized.
- Servo logos removed; Linux desktop entry and Windows version resource name Ferrate. The version stamp
  follows HEAD; packaging refuses a stale binary; CFBundleVersion is the commit count.

## Consequences
- Codec support unchanged (H.264/HEVC/VP9/AV1 via VideoToolbox, AAC/FLAC via FFmpeg, Opus/Vorbis/VP8
  via their libraries); only the x264/x265 encoders are gone. App 304M -> 299M, dmg 133.6 MB -> 130.8 MB.
- Packaging in the shared env fails by design.
- Open: notarization needs a Developer ID Application certificate; LGPL source is offered via upstream/
  conda-forge URLs plus "on request" (or attach the tarballs to each release); FFmpeg's encoders and
  libavfilter's dependencies (OpenVINO, Vulkan, shaderc, libplacebo) are still shipped; codec patents
  (H.264/HEVC/AAC decoders, conda-built OpenH264 not covered by Cisco's licence) are the owner's call.
