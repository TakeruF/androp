#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Build an independent NekoDrop executable. No fetch, accounts, mDNS or LAN tests.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../../../.." && pwd)"
base="$root/build/native-13910"
source_dir="$base/nekodrop"
revision=583ee5bcac07503a1f341a458d14b8ecdbc17167
patch="$here/selected-peer.patch"
cd "$source_dir"
if [[ "$(git rev-parse --verify HEAD)" != "$revision" ]]; then
    echo "Expected NekoDrop revision $revision." >&2
    exit 1
fi
if ! git diff --quiet --cached || [[ -n "$(git ls-files --others --exclude-standard)" ]]; then
    echo 'Use a dedicated checkout without staged changes or untracked files.' >&2
    exit 1
fi
if git diff --quiet HEAD; then
    git apply --check "$patch"
    git apply "$patch"
fi
if ! git diff --full-index --binary --no-ext-diff --no-textconv --no-color \
        --src-prefix=a/ --dst-prefix=b/ HEAD | cmp -s - "$patch"; then
    echo 'Unexpected local edits in the NekoDrop checkout. Leaving them intact.' >&2
    exit 1
fi
export PATH="$base/rust-kit/bin:$PATH"
export CARGO_HOME="$base/cargo-cache" CARGO_TARGET_DIR="$base/compiled"
export CARGO_PROFILE_DEV_DEBUG=0 CARGO_PROFILE_DEV_STRIP=none CARGO_INCREMENTAL=0
cd rust
cargo build -j 4 --offline --locked -p nekodrop-xiaomi
cargo test -j 4 --offline --locked -p nekodrop-xiaomi
shasum -a 256 "$CARGO_TARGET_DIR/debug/nekodrop-xiaomi"
