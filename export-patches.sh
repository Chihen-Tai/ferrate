#!/bin/sh
# Export Ferrule's Servo commits (branch `ferrule` on top of tag `upstream-base`) to patches/.
set -e
cd "$(dirname "$0")"
rm -f patches/*.patch
git -C servo format-patch -q -o ../patches upstream-base..ferrule
ls patches
