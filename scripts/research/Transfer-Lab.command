#!/bin/zsh
# SPDX-License-Identifier: GPL-3.0-only
set -eu
cd "${0:A:h}/../.."
print 'OPPO と Mac を同じ信頼できる Wi-Fi に接続してください。'
print 'Transfer Lab で Xiaomi、vivo、HONOR のどれかを選んでください。'
print '12 桁のコードを入力して Return。入力した数字は表示されません。'
print '受信画面で Accept を押すと、13 バイトのテストファイルがアプリ内に保存されます。'
.venv/bin/python scripts/research/union_lan_lab.py
