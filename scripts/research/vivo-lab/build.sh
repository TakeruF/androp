#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
cd "$(dirname "$0")/../../.."
out="$PWD/build/vivo-discovery-13914"
src="$PWD/scripts/research/vivo-lab"
python="$PWD/build/sandbox-venv/bin/python"
mkdir -p "$out"
stage=$(mktemp -d "$out/stage.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
export PYINSTALLER_CONFIG_DIR="$stage/cache"
kit="$stage/anDrop vivo Lab 0.1 beta"
mkdir "$kit"
"$python" -B "$src/test_lab.py"
"$python" -B -m PyInstaller --onefile --console --name VivoLab --paths "$PWD/Sources" \
    --distpath "$kit" --workpath "$stage/work" --specpath "$stage" "$src/vivo_lab.py"
codesign --verify --strict "$kit/VivoLab"
test "$("$kit/VivoLab" </dev/null | tail -1)" = 'anDrop vivo Lab 0.1 β | cancelled'
cp "$src/README.md" LICENSE "$kit/"
cp -R ThirdPartyNotices "$kit/"
cat > "$kit/vivo-Lab.command" <<'SH'
#!/bin/zsh
set -eu
exec "${0:A:h}/VivoLab"
SH
chmod +x "$kit/vivo-Lab.command"
archive="anDrop-vivo-Lab-0.1-beta-arm64.zip"
ditto -c -k --keepParent --norsrc "$kit" "$stage/$archive"
unzip -tq "$stage/$archive"
mv "$stage/$archive" "$out/$archive"
shasum -a 256 "$out/$archive"
