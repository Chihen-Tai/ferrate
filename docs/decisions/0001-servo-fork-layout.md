# ADR-0001: Servo fork layout and build environment

Status: accepted (2026-11-20)

## Decision
- Engine base is servo/servo `main` @ 2c70a27b1 (2026-11-20). Local checkout at `servo/`, our work on branch `ferrous`.
- The outer repo does not vendor Servo. Our Servo commits are exported to `patches/` (`git format-patch`) so they rebase cleanly onto upstream; upstreamable ones also go to `upstream/`.
- Build happens inside conda env `ferrous` (Rust via rustup with RUSTUP_HOME/CARGO_HOME inside the env prefix; GStreamer 1.28, pkg-config, cmake, ninja, nasm, uv from conda-forge). No root-installed packages.

## Why
- Fork, not vendor: keeps rebase cost low (project rule 0).
- Patch export instead of a submodule: no public GitHub fork exists yet (pending decision), and a submodule pointing to unpublished commits breaks clones.
- conda: user requirement; also avoids the sudo-installed GStreamer.framework that mach expects on macOS (patched in `mach: accept a conda-provided GStreamer on macOS`).
