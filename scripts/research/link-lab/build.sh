#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
umask 077
cd "$(dirname "$0")/../../.."
out="$PWD/build/link-lab-13909"
export ANDROID_HOME="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
tools="$ANDROID_HOME/build-tools/36.0.0"
mkdir -p "$out"
work="$(mktemp -d "$out/.link-build.XXXXXXXX")"
trap 'rm -rf -- "$work"' EXIT
swift=scripts/research/union-radio/LinkBeacon.swift
flags=(-swift-version 6 -warnings-as-errors -parse-as-library -target arm64-apple-macos14.0 -module-cache-path "$PWD/build/module-cache")
xcrun swiftc "${flags[@]}" -D LINK_OFFLINE_TEST "$swift" -o "$work/unit"
"$work/unit"
app="$work/anDrop Link Lab.app"
mkdir -p "$app/Contents/MacOS"
xcrun swiftc "${flags[@]}" -O "$swift" -o "$app/Contents/MacOS/LinkBeacon"
python3 - "$app" "$work" <<'PY'
import plistlib, sys
from pathlib import Path
(Path(sys.argv[1])/'Contents/Info.plist').write_bytes(plistlib.dumps(dict(
    CFBundleIdentifier='local.androp.LinkBeacon',CFBundleExecutable='LinkBeacon',
    CFBundleName='anDrop Link Lab',CFBundleDevelopmentRegion='ja',LSUIElement=True,
    CFBundlePackageType='APPL',CFBundleVersion='2',CFBundleShortVersionString='0.2',
    LSMinimumSystemVersion='14.0', NSBluetoothAlwaysUsageDescription='試験用の Mac を OPPO に表示し、一度だけ接続情報を受け取ります。')))
(Path(sys.argv[2])/'entitlements.plist').write_bytes(plistlib.dumps({
    'com.apple.security.app-sandbox':True,'com.apple.security.device.bluetooth':True}))
PY
codesign --sign - --entitlements "$work/entitlements.plist" "$app"
codesign --verify --strict "$app"
WORK="$work" bash scripts/research/virtual-union/wire/build.sh --link
key="$out/.signing"
if [[ ! -d "$key" ]]; then
    mkdir "$work/key"
    openssl rand -hex 24 >"$work/key/pass"
    keytool -genkeypair -alias link -storetype PKCS12 -keystore "$work/key/link.p12" -keyalg RSA \
        -keysize 3072 -validity 3650 -dname CN=anDropLinkLab -storepass:file "$work/key/pass"
    mv "$work/key" "$key"
fi
apk=anDrop-Link-Lab-0.2-beta.apk
"$tools/zipalign" -f 4 "$work/wire/app.apk" "$work/aligned.apk"
"$tools/apksigner" sign --ks "$key/link.p12" --ks-pass "file:$key/pass" --v4-signing-enabled false \
    --out "$work/$apk" "$work/aligned.apk"
"$tools/apksigner" verify --print-certs "$work/$apk"
"$tools/zipalign" -c 4 "$work/$apk"
"$tools/aapt2" dump badging "$work/$apk" >"$work/manifest"
grep -F "package: name='local.androp.linklab' versionCode='2' versionName='0.2-beta'" "$work/manifest"
grep -F "launchable-activity: name='local.androp.linklab.LinkActivity'" "$work/manifest"
grep -F 'uses-permission: name=' "$work/manifest"
ditto "$app" "$out/anDrop Link Lab.app"
codesign --verify --strict "$out/anDrop Link Lab.app"
mv "$work/$apk" "$out/$apk"
cd "$out"
shasum -a 256 "$apk" "anDrop Link Lab.app/Contents/MacOS/LinkBeacon" | tee SHA256SUMS
