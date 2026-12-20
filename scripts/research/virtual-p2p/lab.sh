# SPDX-License-Identifier: GPL-3.0-only
# Private build and Android Emulator home. Sourced by run.sh.
export ANDROID_HOME="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
export ANDROID_SDK_ROOT="$ANDROID_HOME"
export ANDROID_AVD_HOME="$WORK/avd"
export ANDROID_USER_HOME="$WORK/user"
export ANDROID_EMULATOR_HOME="$ANDROID_USER_HOME"
export XDG_RUNTIME_DIR="$WORK/runtime"
export TMPDIR="$WORK/tmp"
unset NETSIM_INSTANCE
export NETSIM_HCI_PORT=26543
export NETSIM_NO_WEB_SERVER=1
ADB="$ANDROID_HOME/platform-tools/adb"
mkdir -p "$ANDROID_AVD_HOME" "$ANDROID_USER_HOME" "$XDG_RUNTIME_DIR" "$TMPDIR"

launch_lab_avd() {
    local name=$1 port=$2 image='system-images;android-36;google_apis;arm64-v8a'
    local memory=2048 cores=2
    local net_args='--debug-no-network --debug-no-guest-to-host-mdns --no-web-ui --logtostderr'
    if [[ ${5:-} == ap-fixture ]]; then
        [[ $port == 5560 && ${6:-} =~ ^DIRECT-AB-[a-f0-9]{8}$ && ${7:-} =~ ^[a-f0-9]{32}$ ]] || return 1
        net_args+=" --wifi $6 $7"
    fi
    if [[ "${3:-36}" == 37 ]]; then
        image='system-images;android-37.0;google_apis_playstore_ps16k;arm64-v8a'
    fi
    if [[ "${3:-36}" == 37 || "${4:-}" == single-link ]]; then
        memory=4096
        cores=4
    fi
    if lsof -nP -iTCP:"$port"-$((port+1)) -sTCP:LISTEN -t >/dev/null; then
        echo "Port in use, stopping." >&2
        return 1
    fi
    printf 'no\n' | "$ANDROID_HOME/cmdline-tools/latest/bin/avdmanager" create avd \
        --name "$name" --package "$image" \
        --device pixel_6 --path "$ANDROID_AVD_HOME/$name.avd" >/dev/null 2>&1 || return 1
    if [[ "${3:-36}" == 37 ]]; then
        # avdmanager can write android-0 for this decimal SDK, disabling HVF.
        sed -i.bak 's/^target=.*/target=android-37.0/' "$ANDROID_AVD_HOME/$name.ini" || return 1
        grep -Fxq 'target=android-37.0' "$ANDROID_AVD_HOME/$name.ini" || return 1
    fi
    exec "$ANDROID_HOME/emulator/emulator" -avd "$name" -port "$port" \
        -no-window -no-snapshot -no-boot-anim -no-audio -no-metrics \
        -camera-back none -camera-front none -gpu software -cores "$cores" -memory "$memory" \
        -partition-size 2048 -netsim-args "$net_args" \
        >"$WORK/$name.log" 2>&1
}

lab_adb() {
    local port=$1 expected
    shift
    case "$port" in
        5558) expected=AndropP2pOwner ;;
        5560) expected=AndropP2pClient ;;
        5578) expected=AndropUnionProbe ;;
        5628) expected=AndropOemProbe ;;
        *) return 1 ;;
    esac
    "$ADB" -s "emulator-$port" emu avd name 2>/dev/null | tr -d '\r' | grep -Fx "$expected" >/dev/null || return 1
    "$ADB" -s "emulator-$port" "$@"
}
