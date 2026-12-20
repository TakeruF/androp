#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
umask 077
cd "$(dirname "$0")"
for tool in lsof javac keytool openssl zip; do command -v "$tool" >/dev/null; done
if lsof -nP -iTCP:5558-5561 -iTCP:26543 -sTCP:LISTEN -t >/dev/null; then
    echo 'Test ports busy. No virtual devices were started.' >&2
    exit 1
fi
export WORK
WORK="$(mktemp -d /tmp/androp-p2p.XXXXXXXX)"
source lab.sh
owner_pid=''
client_pid=''

cleanup() {
    trap - EXIT INT TERM
    if [[ -n "$client_pid" ]]; then
        lab_adb 5560 emu kill >/dev/null 2>&1 || kill "$client_pid" 2>/dev/null || true
        wait "$client_pid" || true
    fi
    if [[ -n "$owner_pid" ]]; then
        lab_adb 5558 emu kill >/dev/null 2>&1 || kill "$owner_pid" 2>/dev/null || true
        wait "$owner_pid" || true
    fi
    if [[ "$WORK" == /tmp/androp-p2p.???????? ]]; then rm -rf -- "$WORK"; fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM

probe_lab_avd() {
    local port=$1 owner=$2 booted=0
    for i in $(seq 1 120); do
        if [[ "$(lab_adb "$port" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" == 1 ]]; then
            booted=1
            break
        fi
        sleep 1
    done
    if [[ $booted != 1 ]]; then echo "Boot failed for test port $port" >&2; return 1; fi
    lab_adb "$port" install --no-incremental -g "$WORK/app.apk" >/dev/null
    if [[ "$owner" == prepare ]]; then return; fi
    lab_adb "$port" shell am start -W -n local.androp.p2ptest/.Probe --ez owner "$owner" >/dev/null
}

lab_status() {
    lab_adb "$1" exec-out run-as local.androp.p2ptest cat files/state 2>/dev/null || true
}

if [[ ${1:-} == --netsim-control ]]; then
    api=${2:-36}
    [[ $api == 36 || $api == 37 ]] || exit 2
    bash build.sh
    source ap-control/compare.sh
    launch_lab_avd AndropP2pClient 5560 "$api" default ap-fixture "$fixture_name" "$fixture_pass" &
    client_pid=$!
    probe_lab_avd 5560 prepare
    compare_netsim
    exit
fi
bash build.sh
launch_lab_avd AndropP2pOwner 5558 &
owner_pid=$!
probe_lab_avd 5558 true
for i in $(seq 1 30); do
    owner="$(lab_status 5558)"
    case "$owner" in
        'owner formed '*) break ;;
        failed=*|unsupported|permission_missing|channel_closed|no_channel) break ;;
    esac
    sleep 1
done
echo "$owner"
[[ "$owner" == 'owner formed '* ]] || exit 1

launch_lab_avd AndropP2pClient 5560 &
client_pid=$!
probe_lab_avd 5560 false
for i in $(seq 1 40); do
    owner="$(lab_status 5558)"
    client="$(lab_status 5560)"
    if [[ "$owner" == *'peer=true p2p_bound_sha256_match_13' &&
          "$client" == 'client formed '*p2p_bound_sha256_match_13 ]]; then
        echo "$owner"
        echo "$client"
        exit 0
    fi
    sleep 1
done
echo "$owner"
echo "$client"
exit 1
