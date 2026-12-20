#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Keep the original ad-hoc signature and version used for the radio check.
set -euo pipefail
cd "$(dirname "$0")"
out="$(cd ../../.. && pwd)/build/honor-discovery-13913"
stage=$(mktemp -d "$out/test-kit.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
kit="anDrop HONOR Lab 0.1 beta"
app="anDrop HONOR Lab.app"
archive="anDrop-HONOR-Lab-0.1-beta-zh-CN-arm64.zip"
mkdir "$stage/$kit"
ditto "$out/$app" "$stage/$kit/$app"
cp honor-test.zh-CN.txt "$stage/$kit/测试说明.txt"
cp ../../../LICENSE "$stage/$kit/"
ditto -c -k --keepParent --norsrc "$stage/$kit" "$stage/$archive"
ditto -x -k "$stage/$archive" "$stage/unpacked"
restored="$stage/unpacked/$kit"
cmp "$restored/测试说明.txt" honor-test.zh-CN.txt
cmp "$restored/$app/Contents/MacOS/Radio" "$out/$app/Contents/MacOS/Radio"
codesign --verify --deep --strict "$restored/$app"
plist="$restored/$app/Contents/Info.plist"
[[ "$(plutil -extract CFBundleIdentifier raw "$plist")" == local.androp.HonorDiscoveryLab ]]
[[ "$(plutil -extract CFBundleShortVersionString raw "$plist")" == 0.1 ]]
mv "$stage/$archive" "$out/$archive"
shasum -a 256 "$out/$archive"
