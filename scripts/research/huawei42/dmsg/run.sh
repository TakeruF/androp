#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Run the pinned DMsg1 API only in a new, network-isolated Android guest.
set -euo pipefail
umask 077
here=$(cd "$(dirname "$0")" && pwd)
src=$(cd "${1:?supply ROM library directory or directory containing system.img}" && pwd)
api=36
root=$(cd "$here/../../../.." && pwd)
WORK=$(mktemp -d /private/tmp/androp-dmsg42.XXXXXXXX)
pid=
cleanup() {
    trap - EXIT INT TERM
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
        kill "$pid" 2>/dev/null || true
        wait "$pid" || true
    fi
    if [[ "$WORK" == /private/tmp/androp-dmsg42.???????? ]]; then rm -rf -- "$WORK"; fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM
source "$here/../../virtual-p2p/lab.sh"
cd "$WORK"
mkdir -p classes lib/arm64-v8a
while read -r hash name; do
    if [[ -f "$src/$name" ]]; then
        cp "$src/$name" lib/arm64-v8a/
    else
        dump.erofs --cat --path="/system/lib64/$name" "$src/system.img" > "lib/arm64-v8a/$name"
    fi
done < "$here/sha256.txt"
(cd lib/arm64-v8a && shasum -a 256 -c "$here/sha256.txt")
tools="$ANDROID_HOME/build-tools/36.0.0"
platform="$ANDROID_HOME/platforms/android-36/android.jar"
cc="$ANDROID_HOME/ndk/28.2.13676358/toolchains/llvm/prebuilt/darwin-x86_64/bin/aarch64-linux-android33-clang"
PYTHONPATH="$root/Sources" "$root/build/sandbox-venv/bin/python" -B "$here/fixtures.py" > fixtures.h
"$cc" -I. -std=c11 -D_GNU_SOURCE -Wall -Wextra -Werror -shared -fPIC -O2 -Wl,-z,defs "$here/probe.c" -ldl -o lib/arm64-v8a/libprobe.so
javac --release 11 -cp "$platform" -d classes "$here/Probe.java"
jar cf guest.jar -C classes .
"$tools/d8" --lib "$platform" --min-api 33 --output . guest.jar
"$tools/aapt2" link -I "$platform" --manifest "$here/AndroidManifest.xml" -o app.apk
zip -q app.apk classes.dex lib/arm64-v8a/*.so
export STORE_PASS="$(openssl rand -hex 16)"
keytool -genkeypair -alias lab -keyalg RSA -keystore lab.p12 -storepass:env STORE_PASS \
    -validity 1 -dname CN=Ephemeral >/dev/null 2>&1
"$tools/apksigner" sign --ks lab.p12 --ks-pass env:STORE_PASS app.apk
unset STORE_PASS
for f in lib/arm64-v8a/*.so; do unzip -p app.apk "$f" | cmp - "$f"; done

launch_lab_avd AndropOemProbe 5628 "$api" &
pid=$!
guest() { lab_adb 5628 "$@"; }
for i in $(seq 1 180); do
    kill -0 "$pid" 2>/dev/null || { echo 'Guest stopped' >&2; exit 1; }
    if [[ "$(guest shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" == 1 ]]; then break; fi
    sleep 1
done
[[ "$(guest shell getprop sys.boot_completed | tr -d '\r')" == 1 ]]
[[ "$(guest shell getprop ro.hardware | tr -d '\r')" == ranchu ]]
[[ "$(guest shell getprop ro.build.version.sdk | tr -d '\r')" == "$api" ]]
guest shell cmd connectivity airplane-mode enable
guest shell svc wifi disable
for i in $(seq 1 30); do
    if guest shell svc data disable 2>/dev/null; then break; fi
    [[ "$i" != 30 ]] || exit 1
    sleep 1
done
sleep 3
[[ "$(guest shell cmd connectivity airplane-mode | tr -d '\r')" == enabled ]]
for i in $(seq 1 15); do
    v4="$(guest shell ip route get 192.0.2.1 2>&1 || true)"
    v6="$(guest shell ip -6 route get 2001:db8::1 2>&1 || true)"
    if [[ "$v4" == *unreachable* && "$v6" == *unreachable* ]]; then break; fi
    sleep 1
done
[[ "$v4" == *unreachable* && "$v6" == *unreachable* ]] || exit 1
kill -0 "$pid"
echo "Android API $api offline guest"
guest install --no-incremental app.apk
guest shell run-as local.androp.dmsg42 mkdir -p files
guest shell run-as local.androp.dmsg42 touch files/armed
guest shell am start -W -n local.androp.dmsg42/.Probe >/dev/null
for i in $(seq 1 25); do
    guest exec-out run-as local.androp.dmsg42 cat files/result >result 2>/dev/null || true
    if grep -Eq '^(PASS|FAIL) ' result; then break; fi
    sleep 1
done
if grep -E '^PASS roundtrip client=[a-f0-9]+ server=[a-f0-9]+ sent=10 received=5 returned=5$' result; then
    exit 0
fi
grep -E '^FAIL [a-z_]+( client=[a-f0-9]+ server=[a-f0-9]+ sent=[0-9]+ received=[0-9]+ returned=[0-9]+)?$' result || echo 'FAIL guest'
exit 1
