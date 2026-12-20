#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
umask 077
cd "$(dirname "$0")"
src="$PWD"
out="$src/../../../build/catshare-lab/ble"
sdk="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$HOME/Library/Android/sdk}}"
export PATH="$sdk/build-tools/36.0.0:$PATH"
jar="$sdk/platforms/android-36/android.jar"
mkdir -p "$out"
cd "$out"
scratch=$(mktemp -d "$PWD/tmp.XXXXXX")
trap 'rm -rf "$scratch"' EXIT
mkdir "$scratch"/{test,classes,dex}
javac --release 17 -d "$scratch/test" "$src"/{Fixture,FixtureTest}.java
java -ea -cp "$scratch/test" com.takeruf.androp.catlab.FixtureTest
javac --release 11 -cp "$jar" -d "$scratch/classes" "$src"/{Fixture,MainActivity}.java
d8 --lib "$jar" --min-api 31 --output "$scratch/dex" "$scratch/classes"/com/takeruf/androp/catlab/*.class
aapt2 link -I "$jar" --manifest "$src/AndroidManifest.xml" -A "$src/assets" -o "$scratch/base.apk"
zip -qj "$scratch/base.apk" "$scratch/dex/classes.dex"
zipalign -f 4 "$scratch/base.apk" "$scratch/aligned.apk"
if [[ ! -f lab.jks ]]; then
  keytool -genkeypair -keystore lab.jks -storepass android -keypass android -alias catlab \
     -keyalg RSA -keysize 2048 -validity 180 -dname 'CN=anDrop BLE local lab'
fi
apk=anDrop-BLE-Lab-0.5-beta.apk
apksigner sign --ks lab.jks --ks-pass pass:android --ks-key-alias catlab --out "$apk" "$scratch/aligned.apk"
apksigner verify --print-certs "$apk"
aapt dump badging "$apk" | grep -E '^(package:|uses-permission:|launchable-activity:)'
shasum -a 256 "$apk"
