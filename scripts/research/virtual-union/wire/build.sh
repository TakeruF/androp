#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Isolated, disposable transport. Reuse Transfer Lab's dependency cache.
set -euo pipefail
SOURCE="$(cd "$(dirname "$0")" && pwd)"
cache="${GRADLE_USER_HOME:-$HOME/.gradle}/caches/modules-2/files-2.1"
tools="$ANDROID_HOME/build-tools/36.0.0"
platform="$ANDROID_HOME/platforms/android-36/android.jar"
mock="$SOURCE/../../../../build/virtual-wire-13907/mockwebserver-4.12.0.jar"
[[ "$(shasum -a 256 "$mock" | cut -d ' ' -f1)" == 6784673687f4ac8f21679b9d4bc7cdb46e1a1ce1be9d3133b36bede59a741561 ]] || exit 1
deps=("$mock")
for path in com.squareup.okhttp3/okhttp/4.12.0 com.squareup.okio/okio-jvm/3.6.0 \
        org.jetbrains.kotlin/kotlin-stdlib/1.9.0 junit/junit/4.13.2 org.hamcrest/hamcrest-core/1.3; do
    matches=("$cache/$path"/*/"$(basename "$(dirname "$path")")-${path##*/}.jar")
    [[ ${#matches[@]} == 1 && -f "${matches[0]}" ]] || { echo "Missing $path" >&2; exit 1; }
    deps+=("${matches[0]}")
done
cd "$WORK"
mkdir wire
cd wire
cp="$(IFS=:; echo "${deps[*]}")"
manifest="$SOURCE/AndroidManifest.xml"
files=("$SOURCE"/*.java)
if [[ ${1:-} == --handoff ]]; then
    files+=("$SOURCE"/../handoff/client/*.java)
    manifest="$SOURCE/../handoff/client/AndroidManifest.xml"
elif [[ ${1:-} == --owner ]]; then
    files=("$SOURCE/ReturnServer.java" "$SOURCE"/../handoff/owner/*.java)
    manifest="$SOURCE/../handoff/owner/AndroidManifest.xml"
elif [[ ${1:-} == --link ]]; then
    lab="$SOURCE/../../link-lab/android"
    files=("$SOURCE/ReturnServer.java" "$lab"/*.java
        "$SOURCE"/../../virtual-p2p/device/app/src/main/java/local/androp/p2plab/*.java)
    manifest="$lab/AndroidManifest.xml"
fi
javac --release 11 -classpath "$platform:$cp" -d classes "${files[@]}"
"$tools/d8" --lib "$platform" --min-api 33 classes/local/androp/*/*.class "${deps[@]}"
"$tools/aapt2" link -I "$platform" --manifest "$manifest" -o app.apk
zip -q app.apk classes.dex
if [[ ${1:-} == --link ]]; then exit 0; fi # Link Lab has its own test identity.
export STORE_PASS="$(openssl rand -hex 16)"
keytool -genkeypair -alias lab -keyalg RSA -keystore lab.p12 -storepass:env STORE_PASS \
    -validity 1 -dname CN=Ephemeral >/dev/null 2>&1
"$tools/apksigner" sign --ks lab.p12 --ks-pass env:STORE_PASS app.apk
"$tools/apksigner" verify app.apk
