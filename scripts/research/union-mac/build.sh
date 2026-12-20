#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
cd "$(dirname "$0")"
out="$(cd ../../.. && pwd)/build/mi-union-mac-0.6"
mkdir -p "$out"
export CLANG_MODULE_CACHE_PATH="$out/Modules"
xcrun swift test --scratch-path "$out/Tests"
if grep -En '\.(writeValue|setNotifyValue|startAdvertising|openL2CAPChannel)\(' Probe.swift UnionApp.swift Core/*.swift; then
  echo 'Unexpected Bluetooth operation' >&2
  exit 1
fi
test "$(grep -c '\.readValue(' Probe.swift)" -eq 1

app="$out/anDrop BLE Check.app"
resources="$app/Contents/Resources"
bin="$app/Contents/MacOS/UnionCheck"
mkdir -p "$app/Contents/MacOS" "$resources/en.lproj" "$resources/zh-Hans.lproj"
for arch in arm64 x86_64; do
  xcrun swiftc -swift-version 6 -warnings-as-errors -parse-as-library -O \
    -target "$arch-apple-macos14.0" Core/ProbeCore.swift Probe.swift UnionApp.swift \
    -o "$out/UnionCheck-$arch"
done
xcrun lipo -create "$out/UnionCheck-arm64" "$out/UnionCheck-x86_64" -output "$bin"
cat > "$app/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>com.takeruf.anDrop.UnionCheck</string>
  <key>CFBundleExecutable</key><string>UnionCheck</string>
  <key>CFBundleName</key><string>anDrop BLE Check</string>
  <key>CFBundleDevelopmentRegion</key><string>en</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleVersion</key><string>7</string>
  <key>CFBundleShortVersionString</key><string>0.6</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>NSBluetoothAlwaysUsageDescription</key><string>Scan for nearby sharing devices and read the status of one device you select.</string>
</dict></plist>
PLIST
echo '"NSBluetoothAlwaysUsageDescription" = "Scan for nearby sharing devices and read the status of one device you select.";' > "$resources/en.lproj/InfoPlist.strings"
echo '"NSBluetoothAlwaysUsageDescription" = "扫描附近的互传设备，并读取您选择的一台设备的状态。";' > "$resources/zh-Hans.lproj/InfoPlist.strings"
cat > "$out/entitlements.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
  <key>com.apple.security.app-sandbox</key><true/>
  <key>com.apple.security.device.bluetooth</key><true/>
</dict></plist>
PLIST
plutil -lint "$app/Contents/Info.plist" "$resources"/*.lproj/InfoPlist.strings "$out/entitlements.plist"
codesign --force --sign - --timestamp=none --entitlements "$out/entitlements.plist" "$app"
codesign --verify --strict --all-architectures "$app"
xcrun lipo -info "$bin"
archive="$out/anDrop-BLE-Check.zip"
ditto -c -k --keepParent --norsrc "$app" "$archive"
unzip -tq "$archive"
shasum -a 256 "$archive"
