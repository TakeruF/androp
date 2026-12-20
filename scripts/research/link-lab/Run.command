#!/bin/zsh
# SPDX-License-Identifier: GPL-3.0-only
set -eu
cd "${0:A:h}/../../.."
export PATH="$HOME/Library/Android/sdk/platform-tools:/opt/homebrew/bin:$PATH"
export PYTHONDONTWRITEBYTECODE=1
out=build/link-lab-13909
if [[ ! -x build/sandbox-venv/bin/python || ! -x build/handoff-13907/JoinGroup || ! -f "$out/SHA256SUMS" ]]; then
    print 'この Mac の検証用ビルドが必要です。link-lab/README.md を確認してください。'
    exit 1
fi
(cd "$out" && shasum -a 256 -c SHA256SUMS)
codesign --verify --strict "$out/anDrop Link Lab.app"
print 'anDrop Link Lab 0.2 β   OPPO PLG110 → Mac'
print 'USB 接続した OPPO のロックを解除してください。Mac の Wi-Fi が一時的に切り替わります。'
print '13 バイトの試験ファイルを自動承認し、照合後に削除します。個人ファイルは使用しません。'
print '転送中や通話中は開始しないでください。中止は OPPO の「停止」で行えます。'
print '復帰するまで Mac のウィンドウを閉じないでください。'
print '現在の Wi-Fi 名を入力し、Return で開始します。空欄で中止します。パスワードは不要です。'
read -rs 'ssid?Wi-Fi 名（非表示）: '
print
[[ -n "$ssid" ]] || exit 0
build/sandbox-venv/bin/python -uB scripts/research/link-lab/receive.py --usb --return-ssid "$ssid"
print '試験完了。Mac の Wi-Fi が元に戻ったことを確認してください。'
