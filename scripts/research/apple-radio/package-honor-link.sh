#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Repackage the signed Link Lab independently of the discovery-only 0.1 kit.
set -euo pipefail
cd "$(dirname "$0")"
out="$(cd ../../.. && pwd)/build/honor-link-0.3"
kit="anDrop HONOR Link Lab 0.3 beta"
app="anDrop HONOR Link Lab.app"
archive="anDrop-HONOR-Link-Lab-0.3-beta-zh-CN-arm64.zip"
stage=$(mktemp -d "$out/test-kit.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
mkdir "$stage/$kit"
ditto "$out/$app" "$stage/$kit/$app"
cp honor-link-test.zh-CN.txt "$stage/$kit/测试说明.txt"
cp ../../../LICENSE "$stage/$kit/"
ditto -c -k --keepParent --norsrc "$stage/$kit" "$stage/$archive"
unzip -tq "$stage/$archive"
ditto -x -k "$stage/$archive" "$stage/unpacked"
restored="$stage/unpacked/$kit"
cmp "$restored/测试说明.txt" honor-link-test.zh-CN.txt
cmp "$restored/LICENSE" ../../../LICENSE
cmp "$restored/$app/Contents/MacOS/Radio" "$out/$app/Contents/MacOS/Radio"
codesign --verify --deep --strict "$restored/$app"
[[ "$(lipo -archs "$restored/$app/Contents/MacOS/Radio")" == arm64 ]]
plist="$restored/$app/Contents/Info.plist"
[[ "$(plutil -extract CFBundleIdentifier raw "$plist")" == local.androp.HonorLinkLab ]]
[[ "$(plutil -extract CFBundleShortVersionString raw "$plist")" == 0.3 ]]
[[ "$(plutil -extract CFBundleVersion raw "$plist")" == 3 ]]
mv "$stage/$archive" "$out/$archive"
shasum -a 256 "$out/$archive"
