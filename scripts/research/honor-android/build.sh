#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
cd "$(dirname "$0")"
deps=$(cd "${1:?Pass the parent directory of t2, bounds and mbedtls}" && pwd)
sdk=${ANDROID_HOME:-"$HOME/Library/Android/sdk"}
ndk=${ANDROID_NDK_HOME:-"$sdk/ndk/28.2.13676358"}
tools="$sdk/cmake/3.22.1/bin"
out="$(cd ../../.. && pwd)/build/honor-android"
for dependency in t2 bounds mbedtls; do
  [[ -d "$deps/$dependency" ]] || exit 2
done
"$tools/cmake" -S . -B "$out" -G Ninja \
  -DCMAKE_TOOLCHAIN_FILE="$ndk/build/cmake/android.toolchain.cmake" \
  -DCMAKE_MAKE_PROGRAM="$tools/ninja" -DCMAKE_BUILD_TYPE=Release \
  -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-33 -DDEPS="$deps" -DAVD_FAST_START="${AVD_FAST_START:-OFF}"
targets=(dfile-loopback dfile-key-check dfile-peer dfile-peer-udp dfile-peer-progress dfile-loopback-udp)
"$tools/cmake" --build "$out" --target "${targets[@]}" --parallel 6
for target in "${targets[@]}"; do
  binary="$out/$target"
  file "$binary"
  "$ndk/toolchains/llvm/prebuilt/darwin-x86_64/bin/llvm-readelf" -d "$binary" | grep NEEDED
  shasum -a 256 "$binary"
done
