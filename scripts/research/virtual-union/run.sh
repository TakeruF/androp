#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
umask 077
cd "$(dirname "$0")"
python="${PYTHON:-python3}"
"$python" -B -c 'import bleak, bumble.transport.android_netsim, cryptography'
if lsof -nP -iTCP:5578-5579 -iTCP:26543 -sTCP:LISTEN -t >/dev/null; then
    echo 'Test ports busy. No virtual device started.' >&2
    exit 1
fi
export WORK
WORK="$(mktemp -d /private/tmp/androp-union.XXXXXXXX)"
pid=''
cleanup() {
    trap - EXIT INT TERM
    if [[ -n "$pid" ]]; then
        lab_adb 5578 emu kill >/dev/null 2>&1 || kill "$pid" 2>/dev/null || true
        wait "$pid" || true
    fi
    if [[ "$WORK" == /private/tmp/androp-union.???????? ]]; then rm -rf -- "$WORK"; fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM
source ../virtual-p2p/lab.sh
bash ../virtual-p2p/build.sh --union
launch_lab_avd AndropUnionProbe 5578 &
pid=$!
for i in $(seq 1 120); do
    if [[ "$(lab_adb 5578 shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" == 1 ]]; then break; fi
    kill -0 "$pid" 2>/dev/null || { echo 'Emulator stopped' >&2; exit 1; }
    sleep 1
done
[[ "$(lab_adb 5578 shell getprop sys.boot_completed | tr -d '\r')" == 1 ]]
[[ "$(lab_adb 5578 shell getprop ro.hardware | tr -d '\r')" == ranchu ]]
echo 'Dedicated Android guest ready.'
pkg=local.androp.uniontest
lab_adb 5578 install --no-incremental -g "$WORK/app.apk" >/dev/null
state() { lab_adb 5578 exec-out run-as "$pkg" cat files/state 2>/dev/null || true; }
for brand in Xiaomi vivo HONOR; do
    lab_adb 5578 shell am force-stop "$pkg"
    lab_adb 5578 shell run-as "$pkg" rm -f files/state
    lab_adb 5578 shell am start -W -n "$pkg/.Probe" --es layout "$brand" >/dev/null
    for i in $(seq 1 15); do
        if [[ "$(state)" == ready ]]; then break; fi
        sleep 1
    done
    [[ "$(state)" == ready ]] || { echo "$brand unable to advertise" >&2; exit 1; }
    # Let the guest finish its initial address setup before taking a sample.
    sleep 3
    [[ "$(state)" == ready ]]
    if [[ "$brand" == Xiaomi ]]; then
        summary="$("$python" -B ../virtual_union_check.py --seconds 4)" || {
            echo "$summary" >&2; exit 1;
        }
        echo "$summary"
        "$python" -c 'import json,sys; r=json.loads(sys.argv[1]); sys.exit(r["candidates"] != ["Xiaomi"] or r["check"] != "idle")' "$summary"
        [[ "$(state)" == ready ]]
    fi
    summary="$("$python" -B ../virtual_union_check.py --seconds 4 --read "$brand")" || {
        echo "$brand $summary" >&2; exit 1;
    }
    echo "$summary"
    "$python" -c 'import json,sys; r=json.loads(sys.argv[1]); sys.exit(r["candidates"] != [sys.argv[2]] or r["check"] != "union_ready")' "$summary" "$brand"
    [[ "$(state)" == reads=1 ]] || { echo "Unexpected GATT operations" >&2; exit 1; }
done
