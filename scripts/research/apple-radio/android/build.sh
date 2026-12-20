#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
umask 077
cd "$(dirname "$0")"
src="$PWD"
out="$src/../../../../build/apple-radio-13907"
sdk="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$HOME/Library/Android/sdk}}"
export PATH="$sdk/build-tools/36.0.0:$PATH"
jar="$sdk/platforms/android-36/android.jar"
mkdir -p "$out"
cd "$out"
if [[ ! -f radio.jks ]]; then
  if compgen -G 'RadioReceiver*.apk' >/dev/null; then
    echo 'Existing lab build found. Restore the original radio.jks to sign an update.' >&2
    exit 1
  fi
  keytool -genkeypair -keystore radio.jks -storepass android -keypass android -alias radio \
    -keyalg RSA -keysize 2048 -validity 180 -dname 'CN=anDrop Radio local lab'
fi
scratch=$(mktemp -d "$PWD/tmp.XXXXXX")
trap 'rm -rf "$scratch"' EXIT
mkdir "$scratch"/{test,classes,dex}
javac --release 17 -d "$scratch/test" "$src"/{Sample,SampleTest}.java
java -ea -cp "$scratch/test" local.androp.radio.SampleTest
javac --release 11 -cp "$jar" -d "$scratch/classes" "$src"/{Sample,MainActivity}.java
d8 --lib "$jar" --min-api 33 --output "$scratch/dex" "$scratch/classes"/local/androp/radio/*.class
aapt2 link -I "$jar" --manifest "$src/AndroidManifest.xml" -o "$scratch/base.apk"
zip -qj "$scratch/base.apk" "$scratch/dex/classes.dex"
zipalign -f 4 "$scratch/base.apk" "$scratch/aligned.apk"
apk=RadioReceiver-0.4.apk
apksigner sign --ks radio.jks --ks-pass pass:android --ks-key-alias radio --out "$apk" "$scratch/aligned.apk"
apksigner verify --print-certs "$apk"
zipalign -c 4 "$apk"
aapt dump badging "$apk" | grep -E '^(package:|uses-permission:|launchable-activity:|sdkVersion:|targetSdkVersion:)'
shasum -a 256 "$apk"
