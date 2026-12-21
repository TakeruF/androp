#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Build the pinned discovery probe, or run it in a new, network-isolated Android guest.
set -euo pipefail
umask 077
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../.." && pwd)
api=${2:-36}
case "$api" in 36|37) ;; *) exit 2 ;; esac
mode=${3:-}
case "$mode" in ''|--build-only) ;; *) exit 2 ;; esac
verified=$(cd "${1:?supply directory from extract.py}" && pwd)
work_parent=$(cd "${HUAWEI_WORK_PARENT:-/private/tmp}" && pwd)
WORK=$(mktemp -d "$work_parent/androp-share42.XXXXXXXX")
pid=
cleanup() {
    trap - EXIT INT TERM
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
        kill "$pid" 2>/dev/null || true
        wait "$pid" || true
    fi
    if [[ "$WORK" == "$work_parent"/androp-share42.???????? ]]; then rm -rf -- "$WORK"; fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM
source "$here/../virtual-p2p/lab.sh"
cd "$WORK"
mkdir classes assets
jar="$ANDROID_HOME/cmdline-tools/latest/lib/apkanalyzer-classpath.jar"
tools="$ANDROID_HOME/build-tools/36.0.0"
platform="$ANDROID_HOME/platforms/android-36/android.jar"
javac -cp "$jar" -d . "$here/Select.java" "$here/entry/SelectEntry.java"
select_args=("$verified/HwNearby.vdex" classes2.dex)
if [[ -n "${HUAWEI_PUBLIC_REFERENCE:-}" ]]; then
    PYTHONPATH="$root/tests:$root/Sources" "${HUAWEI_PYTHON:-$root/build/sandbox-venv/bin/python}" -B "$here/packets.py" "$HUAWEI_PUBLIC_REFERENCE" > assets/packets.json
    select_args+=("$verified")
else
    PYTHONPATH="$root/tests:$root/Sources" "${HUAWEI_PYTHON:-$root/build/sandbox-venv/bin/python}" -B "$here/packets.py" > assets/packets.json
fi
javac --release 11 -cp "$platform" -d classes "$here"/guest/*.java
jar cf guest.jar -C classes .
"$tools/d8" --lib "$platform" --min-api 33 --output . guest.jar
java -cp ".:$jar" Select "${select_args[@]}"
"$tools/aapt2" link -I "$platform" --manifest "$here/guest/AndroidManifest.xml" -o app.apk
zip -q app.apk classes.dex classes2.dex assets/packets.json
unzip -p app.apk classes2.dex | cmp - classes2.dex
if [[ "$mode" == --build-only ]]; then
    echo 'Built unsigned offline discovery probe'
    exit 0
fi
export STORE_PASS="$(openssl rand -hex 16)"
keytool -genkeypair -alias lab -keyalg RSA -keystore lab.p12 -storepass:env STORE_PASS \
    -validity 1 -dname CN=Ephemeral >/dev/null 2>&1
"$tools/apksigner" sign --ks lab.p12 --ks-pass env:STORE_PASS app.apk
unset STORE_PASS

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
guest shell am start -W -n local.androp.share42/.Probe >/dev/null
for i in $(seq 1 15); do
    guest exec-out run-as local.androp.share42 cat files/result >result 2>/dev/null || true
    if grep -Eq '^(PASS|FAIL)$' result; then break; fi
    sleep 1
done
cat result
grep -Fxq PASS result
if [[ -n "${HUAWEI_PUBLIC_REFERENCE:-}" ]]; then
    grep -Fxq 'public-selected-latest -> connect-arguments-parcel' result
    grep -Fxq 'local-second-id -> connect-arguments-parcel' result
fi
