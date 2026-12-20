#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
cd "$(dirname "$0")"
export ANDROID_HOME="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
export PATH="$ANDROID_HOME/build-tools/36.0.0:$PATH"
out="$PWD/../../../../build/union-next"
mkdir -p "$out"
gradle --offline --project-cache-dir "$out/gradle" --max-workers 3 --no-daemon assembleDebug
apk="$out/anDrop-Transfer-Lab-0.2-beta.apk"
cp "$out/android/outputs/apk/debug/TransferLab-debug.apk" "$apk"
apksigner verify --print-certs "$apk"
aapt dump badging "$apk" | grep -E '^(package:|uses-permission:|launchable-activity:)'
shasum -a 256 "$apk"
