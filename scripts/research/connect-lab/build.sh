#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
cd "$(dirname "$0")"
root=$(cd ../../.. && pwd)
out="$root/build/connect-lab-0.5"
mkdir -p "$out"
export CLANG_MODULE_CACHE_PATH="$out/Modules"
flags=(-swift-version 6 -warnings-as-errors -parse-as-library -D CONNECT_LAB -D HONOR_LINK -D HONOR_DISCOVERY
       -target arm64-apple-macos14.0 ../apple-radio/Radio.swift ../apple-radio/HonorLink.swift
       ../virtual-union/AppleAdvertising.swift Session.swift ConnectLab.swift)
xcrun swiftc "${flags[@]}" -D CHECK Check.swift -o "$out/check"
"$out/check"
stage=$(mktemp -d "$out/temp.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
kit="anDrop Connect Lab 0.5 beta"
app="$stage/$kit/anDrop Connect Lab.app"
res="$app/Contents/Resources"
mkdir -p "$app/Contents/MacOS" "$res"
xcrun swiftc "${flags[@]}" -O -o "$app/Contents/MacOS/ConnectLab"
python="$root/build/sandbox-venv/bin/python"
export PYINSTALLER_CONFIG_DIR="$stage/cache"
"$python" -B -m PyInstaller --log-level ERROR --name Listen --onedir --console \
    --paths "$root/Sources" --paths "$root/scripts/research/vivo-lab" \
    --distpath "$stage/helper" --workpath "$stage/work" --specpath "$stage" listener.py
mv "$stage/helper/Listen" "$res/Engine"
cp "$root/AppIcon.icns" "$res/"
cp "$root/LICENSE" "$root/AppIcon.icns.license" README.md "$stage/$kit/"
cp -R "$root/ThirdPartyNotices" "$stage/$kit/"
"$python" -B package.py "$app" "$stage"
zipname=anDrop-Connect-Lab-0.5-beta-arm64.zip
ditto -c -k --keepParent --norsrc "$stage/$kit" "$stage/$zipname"
unzip -tq "$stage/$zipname"
ditto -x -k "$stage/$zipname" "$stage/check"
checked="$stage/check/$kit/anDrop Connect Lab.app"
codesign --verify --deep --strict "$checked"
"$checked/Contents/MacOS/ConnectLab" --offline-check
[[ "$(lipo -archs "$checked/Contents/MacOS/ConnectLab")" == arm64 ]]
[[ "$(plutil -extract CFBundleIdentifier raw "$checked/Contents/Info.plist")" == local.androp.ConnectLab ]]
[[ "$(plutil -extract CFBundleShortVersionString raw "$checked/Contents/Info.plist")" == 0.5 ]]
mv "$stage/$zipname" "$out/$zipname"
shasum -a 256 "$out/$zipname"
