#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# No root, host routing, port forwarding, device IDs or private files.
set -euo pipefail
umask 077
folder=androp-dfile42
if [[ $# == 1 && $1 == --approve-combined-fixture ]]; then
    folder=androp-combined42
elif [[ $# == 1 && $1 == --approve-combined-tcp-fixture ]]; then
    folder=androp-combined-tcp42
elif [[ $# != 1 || $1 != --approve-fixture-roundtrip ]]; then
    echo 'Choose --approve-fixture-roundtrip, --approve-combined-fixture, or --approve-combined-tcp-fixture.' >&2
    exit 2
fi
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../../.." && pwd)
lab="$root/build/rom-huawei-42/dfile"
api=36
(cd "$lab/libs" && shasum -a 256 -c "$here/sha256.txt")
WORK=$(mktemp -d "$lab/guest.XXXXXXXX")
pid=
cleanup() {
    trap - EXIT INT TERM
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
        kill "$pid" 2>/dev/null || true
        wait "$pid" || true
    fi
    if [[ "$WORK" == "$lab"/guest.???????? ]]; then rm -rf -- "$WORK"; fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM
source "$here/../../virtual-p2p/lab.sh"
cd "$WORK"
cc="$ANDROID_HOME/ndk/28.2.13676358/toolchains/llvm/prebuilt/darwin-x86_64/bin/aarch64-linux-android33-clang"
mkdir "$folder"
while read -r hash name; do
    cp "$lab/libs/$name" "$folder/"
done < "$here/sha256.txt"
(cd "$folder" && shasum -a 256 -c "$here/sha256.txt" >/dev/null)
probe="$here/probe.c"
flags=(-O2)
if [[ $folder == androp-combined-tcp42 ]]; then
    flags+=(-DCOAP_DFILE_TCP)
fi
if [[ $folder == androp-combined42 || $folder == androp-combined-tcp42 ]]; then
    probe="$here/../combined/probe.c"
    cp "$lab/../dmsg/libnstackx_dmsg.so" "$folder/"
    grep '  libnstackx_dmsg.so$' "$here/../dmsg/sha256.txt" > dmsg.sha256
    (cd "$folder" && shasum -a 256 -c ../dmsg.sha256)
fi
"$cc" -std=c11 -D_GNU_SOURCE -Wall -Wextra -Werror -fPIE -pie "${flags[@]}" "$probe" -ldl -o "$folder/probe"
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
[[ "$(guest shell id -u | tr -d '\r')" == 2000 ]]
target="/data/local/tmp/$folder"
guest shell test ! -e "$target"
guest push "$folder" /data/local/tmp/ >/dev/null
for file in "$folder"/*; do
    guest exec-out cat "$target/${file##*/}" | cmp - "$file"
done
if [[ $folder == androp-combined42 ]]; then
    guest shell test -x "$target/probe"
    "$root/build/sandbox-venv/bin/python" -B "$here/../combined/transfer.py" --approve-combined-fixture
    exit
fi
if [[ $folder == androp-combined-tcp42 ]]; then
    guest shell test -x "$target/probe"
    cd "$root"
    PYTHONPATH=tests:Sources .venv/bin/python -B "$here/../combined/tcp_transfer.py" --approve-combined-tcp-fixture
    exit
fi
guest shell "cd $target && LD_LIBRARY_PATH=$target ./probe --approve-fixture-roundtrip"
printf 'anDropFixture' >expected
for dir in source received returned; do
    guest exec-out cat "$target/$dir/fixture.txt" > "$dir.txt"
    cmp expected "$dir.txt"
    shasum -a 256 "$dir.txt"
done
echo 'PASS two verified 13-byte transfers'
