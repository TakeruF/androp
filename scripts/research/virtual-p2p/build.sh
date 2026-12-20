# SPDX-License-Identifier: GPL-3.0-only
# Build a disposable probe. No credentials or artifacts in the source tree.
set -e
TOOLS="$ANDROID_HOME/build-tools/36.0.0"
PLATFORM="$ANDROID_HOME/platforms/android-36/android.jar"
SOURCE="$(cd "$(dirname "$0")" && pwd)"
cd "$WORK"
mkdir classes
if [[ ${1:-} == --honor-framework ]]; then
    SOURCE="$SOURCE/../virtual-union/honor-framework"
    javac --release 11 -classpath "$PLATFORM" -d classes "$SOURCE"/{Probe,Result}.java
elif [[ ${1:-} == --wlan ]]; then
    SOURCE="$SOURCE/../virtual-union/wlan"
    javac --release 11 -classpath "$PLATFORM" -d classes "$SOURCE"/*.java \
        "$SOURCE"/../codec/{RomDiscovery,FormatFixture}.java
elif [[ ${1:-} == --codec ]]; then
    SOURCE="$SOURCE/../virtual-union/codec"
    javac --release 11 -classpath "$PLATFORM" -d classes "$SOURCE"/*.java
elif [[ ${1:-} == --apple ]]; then
    SOURCE="$SOURCE/../virtual-union/apple"
    javac --release 11 -classpath "$PLATFORM" -d classes "$SOURCE"/*.java
elif [[ ${1:-} == --union ]]; then
    SOURCE="$SOURCE/../virtual-union"
    javac --release 11 -classpath "$PLATFORM" -d classes "$SOURCE"/*.java
else
    printf 'package local.androp.p2ptest; final class Pair { static final String NAME="DIRECT-AB-%s", CODE="%s"; }\n' \
        "$(openssl rand -hex 4)" "$(openssl rand -hex 16)" >Pair.java
    javac --release 11 -classpath "$PLATFORM" -d classes "$SOURCE/Probe.java" Pair.java
fi
if [[ ${1:-} == --wlan ]]; then
    jar cf fixture.jar -C classes .
    "$TOOLS/d8" --lib "$PLATFORM" --min-api 33 fixture.jar
else
    "$TOOLS/d8" --lib "$PLATFORM" --min-api 33 classes/local/androp/*/*.class
fi
manifest="$SOURCE/AndroidManifest.xml"
if [[ ${1:-} == --codec && ( ${3:-} == apple || ${3:-} == honor-wlan ) ]]; then
    # The pinned discovery dispatcher queries getWifiState() during setup.
    # Read-only, in a disconnected AVD, never grant INTERNET or Wi-Fi writes.
    sed '/<queries>/i\
    <uses-permission android:name="android.permission.ACCESS_WIFI_STATE"/>
' "$manifest" > "$WORK/AndroidManifest.xml"
    manifest="$WORK/AndroidManifest.xml"
    # Separate test dependencies for HONOR opening and version selection.
    mkdir metadata dex
    javac --release 11 -classpath "$PLATFORM" -d metadata "$SOURCE"/../metadata/*.java
    more=()
    if [[ "$3" == honor-wlan ]]; then
        javac --release 11 -classpath "$PLATFORM" -d metadata "$SOURCE"/../metadata/wlan/P2pManager.java
        more+=(metadata/com/hihonor/nearby/channel/p2p/P2pManager.class)
        if [[ -f assets/honor-picker.bin ]]; then
            javac --release 11 -classpath "$PLATFORM" -d metadata "$SOURCE"/../metadata/wlan/GtaPkgNameConstant.java
            more+=(metadata/com/hihonor/android/app/GtaPkgNameConstant.class)
        fi
    fi
    "$TOOLS/d8" --lib "$PLATFORM" --min-api 33 --output dex \
        metadata/com/hihonor/android/os/*.class metadata/com/hihonor/android/net/wifi/*.class \
        metadata/com/hihonor/android/bluetooth/socket/*.class "${more[@]}"
    mv dex/classes.dex assets/metadata.bin
fi
"$TOOLS/aapt2" link -I "$PLATFORM" --manifest "$manifest" -o app.apk
zip -q app.apk classes.dex
if [[ ${1:-} == --honor-framework ]]; then
    # Use the package manager's private native library directory. Keep the
    # original multidex JAR intact, out of d8 and the probe's class path.
    zip -q -0 app.apk assets/framework-magic.jar assets/opening.bin assets/digests.bin
    zip -q -9 app.apk lib/arm64-v8a/{libefs_jni,libc_secshared,libcrypto,libc++}.so
fi
if [[ ${1:-} == --wlan ]]; then
    zip -q -0 app.apk assets/cnpc-classes*.dex.bin assets/cn3111-classes*.dex.bin
fi
if [[ ${1:-} == --codec && ${2:-} == --format-fixture ]]; then
    if [[ -f assets/pc-tar.bin ]]; then
        bash "$SOURCE/../../vivo-tar/build.sh" "$PLATFORM" "$TOOLS"
    fi
    for asset in assets/connect.bin assets/connect2.bin assets/srp.bin assets/metadata.bin assets/honor-picker.bin \
                 assets/mi407g.bin assets/mi411.bin assets/pc-tar.bin assets/vivo-output.bin \
                 assets/conn-gson.bin assets/conn-scan.bin assets/pc-gson.bin \
                 assets/cn3111-classes*.dex.bin assets/cnpc-classes*.dex.bin assets/cnshare-classes*.dex.bin \
                 assets/cnbkq-classes*.dex.bin assets/cnfap-classes*.dex.bin; do
        if [[ -f "$asset" ]]; then zip -q -0 app.apk "$asset"; fi
    done
fi
export STORE_PASS="$(openssl rand -hex 16)"
keytool -genkeypair -alias lab -keyalg RSA -keystore lab.p12 -storepass:env STORE_PASS \
    -validity 1 -dname CN=Ephemeral >/dev/null 2>&1
"$TOOLS/apksigner" sign --ks lab.p12 --ks-pass env:STORE_PASS app.apk
