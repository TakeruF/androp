#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Only for the private, disposable WORK supplied by oem.sh.
set -euo pipefail
source_apk="${1:?OShare.apk}"
source_dir="$(cd "$(dirname "$0")" && pwd)"
tools="$ANDROID_HOME/build-tools/36.0.0"
platform="$ANDROID_HOME/platforms/android-36/android.jar"
[[ "$(shasum -a 256 "$source_apk" | cut -d' ' -f1)" == cacb60d2bcb71c77598be766837ce6a3f923f5e2ac80af5fe84e2c744cd9fbc9 ]] ||
    { echo "Unexpected OShare APK digest" >&2; exit 1; }
cert=$("$tools/apksigner" verify --print-certs "$source_apk")
[[ "$cert" == *"certificate SHA-256 digest: 159e6f37c336f2f41272542dbc1dc85721dd567ed4ac68ac13f2e43003ce0dce"* ]] ||
    { echo "Unexpected OShare signing certificate" >&2; exit 1; }
cd "${WORK:?}"
mkdir classes assets
unzip -p "$source_apk" classes.dex > assets/oshare.bin
if [[ ${OSHARE_WIRE:-0} == 1 ]]; then
    # ib.e parses numeric IDs through kotlin.Result from the second DEX.
    unzip -p "$source_apk" classes2.dex > assets/kotlin.bin
    "${WIRE_PYTHON:?}" -B "$source_dir/wire.py" --fixtures > assets/wire.txt
fi
javac --release 11 -classpath "$platform" -d classes "$source_dir"/*.java
"$tools/d8" --lib "$platform" --min-api 36 classes/local/androp/osharetest/*.class
"$tools/aapt2" link -I "$platform" --manifest "$source_dir/AndroidManifest.xml" -o app.apk
zip -q -0 app.apk classes.dex assets/*
export STORE_PASS="$(openssl rand -hex 16)"
keytool -genkeypair -alias lab -keyalg RSA -keystore lab.p12 -storepass:env STORE_PASS \
    -validity 1 -dname CN=Ephemeral >/dev/null 2>&1
"$tools/apksigner" sign --ks lab.p12 --ks-pass env:STORE_PASS app.apk
