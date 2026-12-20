#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Run inside the disposable build directory. Only the test path adapter
# becomes an asset. The compile-only method signatures never enter the APK.
set -euo pipefail
platform=$1
tools=$2
source_dir="$(cd "$(dirname "$0")" && pwd)"
mkdir vivo-path-api vivo-path-classes vivo-path-dex
javac --release 11 -classpath "$platform" -d vivo-path-api "$source_dir/api/CacheAbsPath.java"
javac --release 11 -classpath "$platform:vivo-path-api" -d vivo-path-classes "$source_dir/VivoOutputPath.java"
"$tools/d8" --lib "$platform" --classpath vivo-path-api --min-api 33 --output vivo-path-dex \
    vivo-path-classes/local/androp/fixture/VivoOutputPath.class
mv vivo-path-dex/classes.dex assets/vivo-output.bin
