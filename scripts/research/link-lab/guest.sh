#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Disposable Android guest only. The host's Bluetooth and Wi-Fi are not used.
set -euo pipefail
umask 077
case "${1:-36}" in 36|37) api=${1:-36} ;; *) echo 'Expected API 36 or 37' >&2; exit 2 ;; esac
cd "$(dirname "$0")/../../.."
python="$PWD/build/sandbox-venv/bin/python"
apk="$PWD/build/link-lab-13909/anDrop-Link-Lab-0.2-beta.apk"
export PYTHONPATH="$PWD/build/mi-union-lab/env/lib/python3.14/site-packages"
[[ -x "$python" && -d "$PYTHONPATH" && -f "$apk" && -f scripts/research/link-lab/receive.py ]] || {
    echo 'Missing Link Lab APK, virtual runner or Python dependencies' >&2
    exit 1
}
command -v lsof >/dev/null
if lsof -nP -iTCP:5628-5629 -iTCP:26543 -sTCP:LISTEN -t >/dev/null; then
    echo 'Guest ports busy. No virtual device started.' >&2
    exit 1
fi
export WORK
WORK="$(mktemp -d /private/tmp/androp-link.XXXXXXXX)"
pid=''
cleanup() {
    trap - EXIT INT TERM HUP
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
        lab_adb 5628 emu kill >/dev/null 2>&1 || kill "$pid" 2>/dev/null || true
        wait "$pid" || true
    fi
    if [[ "$WORK" == /private/tmp/androp-link.???????? ]]; then rm -rf -- "$WORK"; fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP
source scripts/research/virtual-p2p/lab.sh
export ANDROID_SERIAL=emulator-5628 GRPC_ENABLE_FORK_SUPPORT=0 no_grpc_proxy=127.0.0.1
unset GRPC_TRACE
"$python" -B -c 'import bumble.transport.android_netsim, cryptography, bleak'
manifest="$("$ANDROID_HOME/build-tools/36.0.0/aapt" dump badging "$apk")"
[[ "$manifest" == "package: name='local.androp.linklab' "* ]] || {
    echo 'Unexpected APK package' >&2
    exit 1
}
# The shared wrapper enforces this exact name and serial for every guest command.
launch_lab_avd AndropOemProbe 5628 "$api" single-link &
pid=$!
booted=0
for i in $(seq 1 180); do
    kill -0 "$pid" 2>/dev/null || { echo 'Emulator stopped' >&2; exit 1; }
    if [[ "$(lab_adb 5628 shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" == 1 ]]; then
        booted=1
        break
    fi
    sleep 1
done
[[ "$booted" == 1 ]] || { echo 'Guest boot timeout' >&2; exit 1; }
"$python" -B - "$api" "$apk" <<'PY'
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path("scripts/research/virtual-union").resolve()))
from oem import guest
from handoff_trial import isolated, prepare_radios
from wire_trial import require

work = Path(os.environ["WORK"])
require(os.environ["ANDROID_AVD_HOME"] == str(work / "avd") and
        os.environ["TMPDIR"] == str(work / "tmp"), "Unexpected emulator home")
require(guest("shell", "getprop", "ro.hardware") == "ranchu" and
        guest("shell", "getprop", "ro.build.version.sdk") == sys.argv[1], "Unexpected guest")
guest("shell", "cmd", "connectivity", "airplane-mode", "enable")
guest("shell", "svc", "wifi", "disable")
for attempt in range(75):
    try:
        guest("shell", "svc", "data", "disable")
        break
    except Exception:
        if attempt == 74:
            raise
        time.sleep(1)
require(guest("shell", "cmd", "connectivity", "airplane-mode") == "enabled", "Airplane mode failed")
for _ in range(20):
    if isolated(guest):
        break
    time.sleep(1)
else:
    raise RuntimeError("Guest network isolation not confirmed")
result = guest("install", "--no-incremental", "-g", sys.argv[2])
require("Success" in result.splitlines(), "Test APK installation failed")
require(guest("shell", "pm", "path", "local.androp.linklab").startswith("package:"), "Missing test APK")
# Reuse the handoff lab's exact AndroidWifi removal and P2P/BLE readiness checks.
prepare_radios(guest)
# Let the P2P controller settle after disabling the emulator's built-in
# access point. Starting immediately after enabling Wi-Fi can race teardown.
time.sleep(6)
require(isolated(guest), "Guest has an external IPv4 or IPv6 route")
print("Link Lab guest API", sys.argv[1], "ready, private netsim and no external route", flush=True)
PY
"$python" -B scripts/research/link-lab/receive.py --virtual
