#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Run with the target Python environment activated on an Intel Mac.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ "$(python -c 'import platform; print(platform.machine())')" != x86_64 ]]; then
  echo "An x86_64 Python interpreter is required." >&2
  exit 1
fi
export MACOSX_DEPLOYMENT_TARGET="${MACOSX_DEPLOYMENT_TARGET:-14.0}"
export ARCHFLAGS="-arch x86_64"
# These releases have no Intel macOS wheels. Keep upstream pins and avoid
# linking the packaged engine to Homebrew's dynamic OpenSSL libraries.
rustc --version
cargo --version
brew list --versions openssl@3 || brew install openssl@3
OPENSSL_DIR="$(brew --prefix openssl@3)"
export OPENSSL_DIR OPENSSL_STATIC=1
python -m pip install --only-binary=:all: --no-binary=cryptography,stream-unzip -r requirements.txt
