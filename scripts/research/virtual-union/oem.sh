#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Run unmodified APK samples in a fresh, offline Android guest. No account or grants.
set -euo pipefail
umask 077
# The receiver trial has its own permission-free APK and explicit build/guest
# switch. Never let --build-only fall through into the regular AVD launcher.
if [[ ${3:-} == honor-framework ]]; then
    here="$(cd "$(dirname "$0")" && pwd)"
    exec "$here/../../../.venv/bin/python" -B "$here/honor-framework/run.py" "$@"
fi
if [[ ${4:-} == --build-only || ${4:-} == --guest ]]; then exit 2; fi
api=${1:-36}
case "$api" in 36|37) ;; *) exit 2 ;; esac
samples="$(cd "${2:?supply a directory of verified APKs}" && pwd)"
mode=${3:-codec}
profile=$mode
if [[ "$profile" == first-link ]]; then mode=apple; fi
if [[ "$profile" == honor-wlan ]]; then mode=codec; fi
if [[ "$profile" == cn-rom ]]; then mode=vivo-discovery; fi
if [[ "$profile" == vivo-wlan ]]; then mode=vivo-discovery; fi
case "$mode" in codec|ui|wire|handoff|reverse|both|apple|oshare|xiaomi-proto|xiaomi-candidate|vivo-lan|vivo-discovery|vivo-srp|vivo-pc|dfile) ;; *) echo 'Expected codec, wire, handoff, reverse, both, apple, oshare, xiaomi-proto, xiaomi-candidate, vivo-lan, vivo-discovery, vivo-srp, vivo-pc, first-link, honor-wlan, cn-rom, dfile or ui' >&2; exit 2 ;; esac
paired=0
if [[ "$mode" == handoff || "$mode" == reverse || "$mode" == both ]]; then paired=1; fi
if [[ "$profile" == honor-wlan ]]; then
    [[ -f "$samples/BKQ-HnNearby.apk" ]] || exit 1
elif [[ "$mode" == dfile ]]; then
    export DFILE_PEERS=1
elif [[ "$mode" == oshare ]]; then
    [[ -f "$samples/OShare.apk" ]] || exit 1
elif [[ "$mode" == vivo-srp ]]; then
    [[ -f "$samples/pcsuite.apk" ]] || exit 1
elif [[ "$mode" == vivo-lan ]]; then
    [[ -f "$samples/connbase.apk" ]] || exit 1
elif [[ "$mode" == vivo-discovery ]]; then
    if [[ "$profile" == vivo-wlan ]]; then
        [[ -f "$samples/vivo/PcSuite.apk" && -f "$samples/vivo/ConnBase.apk" ]] || exit 1
    elif [[ "$profile" == cn-rom ]]; then
        [[ -f "$samples/vivo/ConnBase.apk" && -f "$samples/vivo/VivoShare.apk" &&
           -f "$samples/vivo/PcSuite.apk" &&
           -f "$samples/honor/HnNearby.apk" && -f "$samples/hnfap/HnNearby.apk" ]] || exit 1
    else
        [[ -f "$samples/iqoo_connbase_3080.apk" ]] || exit 1
    fi
elif [[ "$mode" == vivo-pc ]]; then
    [[ -f "$samples/vivo_pd2224_dump.apk" ]] || exit 1
elif [[ "$mode" == xiaomi-proto ]]; then
    [[ -f "$samples/MiShare.apk" ]] || exit 1
elif [[ "$mode" == xiaomi-candidate ]]; then
    [[ -f "$samples/MiShare.apk" && -f "$samples/MiConnect.apk" ]] || exit 1
elif [[ "$mode" == apple ]]; then
    [[ -f "$samples/BKQ-HnNearby.apk" && -f "$samples/MiShare.apk" && -f "$samples/MiConnect.apk" ]] || exit 1
elif [[ "$mode" != ui ]]; then
    for name in MiShare.apk vivo_pd2224_dump.apk BKQ-HnNearby.apk; do
        [[ -f "$samples/$name" ]] || { echo "Missing $name" >&2; exit 1; }
    done
fi
if [[ "$profile" == honor-wlan && -n "${HONOR_PICKER_APK:-}" && "$HONOR_PICKER_APK" != /* ]]; then
    export HONOR_PICKER_APK="$PWD/$HONOR_PICKER_APK"
fi
cd "$(dirname "$0")"
python=python3
# The discovery round trips in codec also import the normal anDrop runtime.
if [[ "$mode" == codec || "$mode" == wire || "$mode" == apple ||
      "$mode" == vivo-srp || "$mode" == vivo-pc || "$mode" == vivo-discovery ||
      "$paired" == 1 || "${DFILE_PEERS:-0}" == 1 || "${MI_PACKET:-0}" == 1 || "${MI_RECEIVE:-0}" == 1 ]]; then
    python="${WIRE_PYTHON:-$PWD/../../../build/sandbox-venv/bin/python}"
    [[ -x "$python" ]] || { echo 'Set WIRE_PYTHON to the anDrop Python interpreter' >&2; exit 1; }
fi
if [[ "$paired" == 1 || "$mode" == apple ]]; then
    export PYTHONPATH="${HANDOFF_LIB:-$PWD/../../../build/mi-union-lab/env/lib/python3.14/site-packages}"
    "$python" -B -c 'import bumble.transport.android_netsim, cryptography, bleak'
    if lsof -nP -iTCP:5558-5559 -sTCP:LISTEN -t >/dev/null; then exit 1; fi
fi
if lsof -nP -iTCP:5628-5629 -iTCP:26543 -sTCP:LISTEN -t >/dev/null; then
    echo 'Test ports busy.' >&2
    exit 1
fi
export WORK
WORK="$(mktemp -d /private/tmp/androp-oem.XXXXXXXX)"
pid=''
owner_pid=''
cleanup() {
    trap - EXIT INT TERM
    if [[ -n "$pid" ]]; then
        lab_adb 5628 emu kill >/dev/null 2>&1 || kill "$pid" 2>/dev/null || true
        wait "$pid" || true
    fi
    if [[ -n "$owner_pid" ]]; then
        lab_adb 5558 emu kill >/dev/null 2>&1 || kill "$owner_pid" 2>/dev/null || true
        wait "$owner_pid" || true
    fi
    if [[ "$WORK" == /private/tmp/androp-oem.???????? ]]; then rm -rf -- "$WORK"; fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM
source ../virtual-p2p/lab.sh
add_fixture() {
    local apk=$1 digest=$2 cert_digest=$3 dex=$4 name=$5 cert
    [[ -f "$apk" && "$(shasum -a 256 "$apk" | cut -d' ' -f1)" == "$digest" ]] || exit 1
    cert=$("$ANDROID_HOME/build-tools/36.0.0/apksigner" verify --print-certs "$apk")
    [[ "$cert" == *"certificate SHA-256 digest: $cert_digest"* ]] || exit 1
    if [[ "$dex" == all-dex ]]; then
        unzip -q -j "$apk" 'classes*.dex' -d "$WORK/$name"
        for file in "$WORK/$name"/classes*.dex; do
            mv "$file" "$WORK/assets/$name-$(basename "$file").bin"
        done
    else
        unzip -p "$apk" "$dex" > "$WORK/assets/$name"
    fi
}
if [[ "$profile" == honor-wlan ]]; then
    mkdir -p "$WORK/assets"
    if [[ -n "${HONOR_PICKER_APK:-}" ]]; then
        add_fixture "$HONOR_PICKER_APK" 37b365695f0b0d6f1bf6f68deefb734a97276cfd5477adebaa4272c72e59ffd6 \
            483013ce65e1b0e10ad76a2eb80409a2a2b8b35ebe81a33b1f6edd7facbd64dc classes.dex honor-picker.bin
    fi
    bash ../virtual-p2p/build.sh --codec --format-fixture honor-wlan
elif [[ "$mode" == oshare ]]; then
    bash oshare/build.sh "$samples/OShare.apk"
elif [[ "$mode" == apple || "$mode" == vivo-lan || "$mode" == vivo-srp || "$mode" == vivo-pc || "$mode" == vivo-discovery || "$mode" == xiaomi-candidate ]]; then
    # Use a pinned data-format fixture in the offline, unprivileged test.
    # Never install ConnBase as a service or package OEM code with the radio app.
    # vivo-wlan separately starts the pinned PC Suite user APK inside the offline guest.
    mkdir "$WORK/assets"
    vivo_cert=bcc35d4d3606f154f0402ab7634e8490c0b244c2675c3c6238986987024f0c02
    if [[ "$profile" == vivo-wlan ]]; then
        add_fixture "$samples/vivo/ConnBase.apk" f4ff3cc6f2c8864d2bb882c3763e3fffee79dadb4cbf53ebab25f096f73cf448 "$vivo_cert" all-dex cn3111
        add_fixture "$samples/vivo/PcSuite.apk" 45e6e7116f83e5f8ded1fa9105922defe69557fd389e6c2b8f0f9f4b2a0ad81a "$vivo_cert" all-dex cnpc
    elif [[ "$profile" == cn-rom ]]; then
        add_fixture "$samples/vivo/ConnBase.apk" f4ff3cc6f2c8864d2bb882c3763e3fffee79dadb4cbf53ebab25f096f73cf448 "$vivo_cert" all-dex cn3111
        add_fixture "$samples/vivo/PcSuite.apk" 45e6e7116f83e5f8ded1fa9105922defe69557fd389e6c2b8f0f9f4b2a0ad81a "$vivo_cert" all-dex cnpc
        add_fixture "$samples/vivo/VivoShare.apk" e9b33a9a056d02c5fa145507d319e94118fc9d0fad6e22715c6704c6d07807fb "$vivo_cert" all-dex cnshare
        add_fixture "$samples/honor/HnNearby.apk" 72dc5952302c14a5c8694ab52a6c8ee925c038047e482c6c58bb8129e5057e14 483013ce65e1b0e10ad76a2eb80409a2a2b8b35ebe81a33b1f6edd7facbd64dc all-dex cnbkq
        add_fixture "$samples/hnfap/HnNearby.apk" 2ded9ae5e5707fcd2d368fb957508e52bab8dc90aeed4dd148ba1d7beea57beb 483013ce65e1b0e10ad76a2eb80409a2a2b8b35ebe81a33b1f6edd7facbd64dc all-dex cnfap
    elif [[ "$mode" == vivo-discovery || "$profile" == first-link ||
          ("$mode" == vivo-pc && "${VIVO_COMBINED:-0}" == 1) ]]; then
        conn="$samples/iqoo_connbase_3080.apk"
        conn_hash=14fa60d71a39032f8bb45558a97190ffe974b93205fb63332a293c03ef1966d6
        add_fixture "$conn" "$conn_hash" "$vivo_cert" classes.dex conn-gson.bin
        add_fixture "$conn" "$conn_hash" "$vivo_cert" classes2.dex conn-scan.bin
    fi
    if [[ "$mode" == vivo-lan || "$mode" == vivo-pc ]]; then
        vivo_dir=$samples
        if [[ "$mode" == vivo-pc ]]; then vivo_dir=${VIVO_APK_DIR:-/Applications/pcsuite.app/Contents/Resources/updateApk}; fi
        conn_hash=269b6f6f4f1184d107ca61ac4d88ae861eba0d776e9f3d344177a47292ec9861
        add_fixture "$vivo_dir/connbase.apk" "$conn_hash" "$vivo_cert" classes.dex connect.bin
        if [[ "$mode" == vivo-pc ]]; then
            add_fixture "$vivo_dir/connbase.apk" "$conn_hash" "$vivo_cert" classes2.dex connect2.bin
        fi
    elif [[ "$mode" != vivo-srp && "$mode" != vivo-discovery ]]; then
        add_fixture "$samples/MiConnect.apk" a2d054a9229179a3945468926462eab0713b81b973be14ad8268089ca327a5e7 c9009d01ebf9f5d0302bc71b2fe9aa9a47a432bba17308a3111b75d7b2149025 classes.dex connect.bin
        if [[ "${MI_VERSIONS:-0}" == 1 ]]; then
            mi_dir=${MI_VERSION_DIR:-$PWD/../../../build/xiaomi-versions}
            mi_cert=c9009d01ebf9f5d0302bc71b2fe9aa9a47a432bba17308a3111b75d7b2149025
            add_fixture "$mi_dir/MiShare40101.apk" 51dc1720c9fccafe1910cd0205943ba98cd868cb83e291632a8560850e542135 "$mi_cert" classes.dex mi411.bin
            add_fixture "$mi_dir/MiShare407g.apk" 052ff63b0b5fcdda409f3f46cb4adc0b6c6224c7a974fa6b5d8665d35dd506b7 "$mi_cert" classes.dex mi407g.bin
        fi
    fi
    if [[ "$mode" == vivo-srp || "$profile" == first-link ]]; then
        vivo_dir=$samples
        if [[ "$profile" == first-link ]]; then vivo_dir=${VIVO_APK_DIR:-/Applications/pcsuite.app/Contents/Resources/updateApk}; fi
        add_fixture "$vivo_dir/pcsuite.apk" 8c64bb44a36f5263af2e369d9094fe7bb6ed9c8719af23cdfe3da0fb8c415954 "$vivo_cert" classes2.dex srp.bin
        if [[ "$profile" == first-link ]]; then
            add_fixture "$vivo_dir/pcsuite.apk" 8c64bb44a36f5263af2e369d9094fe7bb6ed9c8719af23cdfe3da0fb8c415954 "$vivo_cert" classes.dex pc-gson.bin
            add_fixture "$vivo_dir/pcsuite.apk" 8c64bb44a36f5263af2e369d9094fe7bb6ed9c8719af23cdfe3da0fb8c415954 "$vivo_cert" classes3.dex pc-tar.bin
        fi
    fi
    if [[ "$profile" == vivo-wlan ]]; then
        bash ../virtual-p2p/build.sh --wlan
    else
        bash ../virtual-p2p/build.sh --codec --format-fixture "$mode"
    fi
elif [[ "$mode" != dfile ]]; then
    bash ../virtual-p2p/build.sh --codec
fi
if [[ "$mode" == apple ]]; then
    mkdir "$WORK/apple"
    WORK="$WORK/apple" bash ../virtual-p2p/build.sh --apple
    xcrun swiftc -parse-as-library AppleAdvertising.swift -o "$WORK/fixtures"
    "$WORK/fixtures" > "$WORK/apple.json"
    if [[ "$profile" == first-link ]]; then
        xcrun swiftc -swift-version 6 -warnings-as-errors -parse-as-library \
            ../apple-radio/HonorLink.swift ../apple-radio/HonorLinkCheck.swift -o "$WORK/link-check"
    fi
fi
if [[ "$mode" == wire ]]; then bash wire/build.sh; fi
if [[ "$paired" == 1 ]]; then
    mkdir "$WORK/owner"
    WORK="$WORK/owner" bash wire/build.sh --owner
    bash wire/build.sh --handoff
    launch_lab_avd AndropP2pOwner 5558 36 &
    owner_pid=$!
    for i in $(seq 1 180); do
        if [[ "$(lab_adb 5558 shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" == 1 ]]; then break; fi
        kill -0 "$owner_pid" 2>/dev/null || exit 1
        sleep 1
    done
    [[ "$(lab_adb 5558 shell getprop ro.hardware | tr -d '\r')" == ranchu ]] || exit 1
    lab_adb 5558 install --no-incremental -g "$WORK/owner/wire/app.apk"
    echo 'Disposable Android Wi-Fi Direct owner ready'
fi
launch_lab_avd AndropOemProbe 5628 "$api" &
pid=$!
guest() { lab_adb 5628 "$@"; }
for i in $(seq 1 180); do
    if [[ "$(guest shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" == 1 ]]; then break; fi
    kill -0 "$pid" 2>/dev/null || { echo 'Emulator stopped' >&2; exit 1; }
    sleep 1
done
[[ "$(guest shell getprop sys.boot_completed | tr -d '\r')" == 1 ]] || exit 1
[[ "$(guest shell getprop ro.hardware | tr -d '\r')" == ranchu ]] || exit 1
[[ "$(guest shell getprop ro.build.version.sdk | tr -d '\r')" == "$api" ]] || exit 1
guest shell cmd connectivity airplane-mode enable
guest shell svc wifi disable
# A fresh guest can report boot completion before the telephony service is ready.
for i in $(seq 1 30); do
    if guest shell svc data disable 2>/dev/null; then break; fi
    if [[ "$i" == 30 ]]; then echo 'Could not disable mobile data' >&2; exit 1; fi
    sleep 1
done
sleep 3
[[ "$(guest shell cmd connectivity airplane-mode | tr -d '\r')" == enabled ]] || exit 1
# Check route selection without sending a packet. Android can retain stale
# interface-specific routing tables after disconnecting the active network.
for i in $(seq 1 15); do
    v4="$(guest shell ip route get 192.0.2.1 2>&1 || true)"
    v6="$(guest shell ip -6 route get 2001:db8::1 2>&1 || true)"
    if [[ "$v4" == *unreachable* && "$v6" == *unreachable* ]]; then break; fi
    sleep 1
done
if [[ "$v4" != *unreachable* || "$v6" != *unreachable* ]]; then
    echo 'Guest network isolation not confirmed' >&2
    guest shell ip route show table all | grep '^default ' >&2 || true
    guest shell ip -6 route show table all | grep '^default ' >&2 || true
    exit 1
fi
echo "Offline test guest API $api, page size $(guest shell getconf PAGE_SIZE)"
if [[ "${DFILE_SMOKE:-0}" == 1 || "${DFILE_PEERS:-0}" == 1 ]]; then
    [[ -x ../../../build/honor-android/dfile-loopback ]] || exit 1
    guest shell mkdir /data/local/tmp/androp-dfile
    guest push ../../../build/honor-android/dfile-loopback /data/local/tmp/androp-dfile/
    guest shell chmod 700 /data/local/tmp/androp-dfile/dfile-loopback
    report="$(guest shell 'cd /data/local/tmp/androp-dfile && ./dfile-loopback' 2>&1 | tr -d '\r')" || {
        printf '%s\n' "$report" | grep -E '^T2 DFile|^CANNOT LINK EXECUTABLE|^Aborted' || true
        exit 1
    }
    printf '%s\n' "$report" | grep -E '^T2 DFile loopback result=0 events=[a-f0-9]+ verified=13$'
fi
if [[ "$mode" == dfile ]]; then
    "$python" -B oem.py "$samples" "$WORK" "$profile"
    exit 0
fi
guest install --no-incremental "$WORK/app.apk"
if [[ "$mode" == oshare ]]; then
    report="$(guest shell am instrument -w local.androp.osharetest/.Probe | tr -d '\r')"
    printf '%s\n' "$report"
    grep -Fxq 'INSTRUMENTATION_RESULT: oshare=three_profiles_six_negatives_uuid_constants_json' <<<"$report"
    grep -Fxq 'INSTRUMENTATION_CODE: -1' <<<"$report"
    exit 0
fi
if [[ "$mode" == apple ]]; then guest install --no-incremental -g "$WORK/apple/app.apk"; fi
if [[ "$mode" == wire ]]; then
    guest install --no-incremental "$WORK/wire/app.apk"
elif [[ "$paired" == 1 ]]; then
    guest install --no-incremental -g "$WORK/wire/app.apk"
fi
"$python" -B oem.py "$samples" "$WORK" "$profile"
du -sk "$WORK"
