#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Local test key only. No Gradle, network access or device management.
set -euo pipefail
umask 077
src="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$src/../../../.." && pwd)"
sdk="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
tools="$sdk/build-tools/36.0.0"
platform="$sdk/platforms/android-36/android.jar"
out="$root/build/handoff-13907"
apk=androp-p2p-lab-0.2-beta.apk
mkdir -p "$out"
key="$out/.p2p-lab-signing"
work="$(mktemp -d "$out/.p2p-build.XXXXXXXX")"
trap 'rm -rf -- "$work"' EXIT
cd "$work"
mkdir classes tests
sources="$src/app/src/main/java/local/androp/p2plab"
javac -encoding UTF-8 --release 11 -classpath "$platform" -d classes "$sources"/*.java
javac -encoding UTF-8 --release 11 -classpath classes -d tests "$src/tests/FixtureTest.java"
java -cp classes:tests local.androp.p2plab.FixtureTest
"$tools/d8" --lib "$platform" --min-api 33 classes/local/androp/p2plab/*.class
"$tools/aapt2" link -I "$platform" --manifest "$src/app/src/main/AndroidManifest.xml" -o unsigned.apk
zip -q unsigned.apk classes.dex
"$tools/zipalign" -f 4 unsigned.apk aligned.apk

if [[ ! -e "$key" ]]; then
    mkdir signing
    openssl rand -hex 24 >signing/pass
    keytool -genkeypair -alias p2p-lab -storetype PKCS12 -keystore signing/lab.p12 \
        -keyalg RSA -keysize 3072 -validity 3650 -dname "CN=anDrop P2P Lab Test" -storepass:file signing/pass
    mv signing "$key"
fi
"$tools/apksigner" sign --ks "$key/lab.p12" --ks-key-alias p2p-lab --ks-pass "file:$key/pass" \
    --v4-signing-enabled false --out "$apk" aligned.apk
"$tools/apksigner" verify --verbose --print-certs "$apk"
"$tools/zipalign" -c 4 "$apk"
"$tools/aapt2" dump badging "$apk" >badging
grep -F "package: name='local.androp.p2plab' versionCode='2' versionName='0.2-beta'" badging
grep -Fx "minSdkVersion:'33'" badging
grep -Fx "targetSdkVersion:'36'" badging
grep -Fx "application-debuggable" badging
grep -F "launchable-activity: name='local.androp.p2plab.MainActivity'" badging
grep -F "uses-permission: name=" badging
shasum -a 256 "$apk"
mv "$apk" "$out/$apk"
