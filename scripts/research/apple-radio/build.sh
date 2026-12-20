#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
cd "$(dirname "$0")"
version=0.1
build=1
bluetooth_usage="開始ボタンを押したときだけ試験用の固定データを周囲に送信します。"
sources=(Radio.swift)
case "${1-}" in
  --honor-link)
    product="anDrop HONOR Link Lab"
    identifier=local.androp.HonorLinkLab
    variant=HONOR_DISCOVERY
    folder=honor-link-0.3
    version=0.3
    build=3
    bluetooth_usage="接続テスト中に試験用の信号を送り、スマホからの通知登録と書き込みを確認します。"
    sources+=(HonorLink.swift) ;;
  --honor)
    product="anDrop HONOR Lab"
    identifier=local.androp.HonorDiscoveryLab
    variant=HONOR_DISCOVERY
    folder=honor-discovery-13913
    zip=anDrop-HONOR-Lab-0.1-beta-arm64.zip ;;
  "")
    product="anDrop Radio Lab"
    identifier=local.androp.RadioLab
    variant=RADIO_APP
    folder=apple-radio-13907
    zip=RadioLab.zip ;;
  *) echo "Usage: bash build.sh [--honor|--honor-link]" >&2; exit 2 ;;
esac
out="$(cd ../../.. && pwd)/build/$folder"
app="$out/$product.app"
bin="$app/Contents/MacOS/Radio"
mkdir -p "$app/Contents/MacOS"
export CLANG_MODULE_CACHE_PATH="$out/Modules"
flags=(-swift-version 6 -warnings-as-errors -parse-as-library -D "$variant" ../virtual-union/AppleAdvertising.swift)
if [[ "${1-}" == --honor-link ]]; then
  flags+=(-D HONOR_LINK)
fi
xcrun swiftc "${flags[@]}" -D FIXTURE_TEST -o "$out/fixtures"
"$out/fixtures" > "$out/fixtures.json"
python3 - "$out/fixtures.json" "$variant" <<'PY'
import json, sys
with open(sys.argv[1]) as f:
    data = json.load(f)
if sys.argv[2] == 'HONOR_DISCOVERY':
    assert data['honorMobile'] == dict(uuids=['FCF8'], name=bytes.fromhex('7f04120141424c6162').decode())
    sys.exit(0)
assert data == dict(xiaomi=[
    dict(uuids=['FFF0', '01020304050607080900000000000048'], name='Lab'),
    dict(uuids=['FFF0', '0102030405060708090a0b0c0d0e0f21'], name='EBES')],
    honor=dict(uuids=['FFF0'],name=bytes.fromhex('7f04170141424c6162').decode()))
PY
if [[ "${1-}" == --honor-link ]]; then
  xcrun swiftc -swift-version 6 -warnings-as-errors -parse-as-library HonorLink.swift HonorLinkCheck.swift -o "$out/link-check"
  PYTHONPATH=../../../Sources python3 -B - <<'PY' | "$out/link-check"
import base64
from honor_ble import Frame, encode_field
for module, tag, size in [(0, 5, 1), (1, 127, 127), (128, 128, 128), (16384, 241, 257), (2097152, 1, 16384)]:
    value = bytes((i + 2) % 256 for i in range(size))
    print(base64.b64encode(Frame(module, encode_field(tag, value)).encode()).decode('ascii'))
version = encode_field(1, bytes([4]))
summary = encode_field(3, b'010203040506')
caps = encode_field(240, encode_field(1, b'Lab') + encode_field(9, b'a' * 130))
air = encode_field(243, encode_field(1, b'11.0.0.4'))
end = encode_field(5, bytes([2]))
base = version + summary
for data in (
    base + end, base + caps + air + end,
    base + caps + end, base + air + caps + end, base + caps + air,
    base + end + end, base + encode_field(5, bytes([1])),
    version + encode_field(3, b'ABCDEFGHIJKL') + end, base + bytes([0x70, 0x81, 0x80]) + air + end,
    version + summary + summary + end, encode_field(1, bytes([3])) + summary + end,
    base + bytes([0,0,0,0,0]), base + bytes([5,0x80,0x81,2]),
):
    print(base64.b64encode(Frame(0, data).encode()).decode('ascii'))
PY
fi
xcrun swiftc "${flags[@]}" -O -target arm64-apple-macos14.0 "${sources[@]}" -o "$bin"
cat > "$app/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>$identifier</string>
  <key>CFBundleExecutable</key><string>Radio</string>
  <key>CFBundleName</key><string>$product</string>
  <key>CFBundleDevelopmentRegion</key><string>ja</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleVersion</key><string>$build</string>
  <key>CFBundleShortVersionString</key><string>$version</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>NSBluetoothAlwaysUsageDescription</key><string>$bluetooth_usage</string>
</dict></plist>
PLIST
cat > "$out/entitlements.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
  <key>com.apple.security.app-sandbox</key><true/>
  <key>com.apple.security.device.bluetooth</key><true/>
</dict></plist>
PLIST
plutil -lint "$app/Contents/Info.plist" "$out/entitlements.plist"
codesign --force --sign - --timestamp=none --entitlements "$out/entitlements.plist" "$app"
codesign --verify --strict "$app"
if [[ "${1-}" == --honor-link ]]; then
  exec bash package-honor-link.sh
fi
archive="$out/$zip"
ditto -c -k --keepParent --norsrc "$app" "$archive"
unzip -tq "$archive"
shasum -a 256 "$archive"
