# HONOR の同一 Wi-Fi 上の初回認証

2026-12-19 JST、anDrop Beta 1.4.0（14026）。対象は「荣耀分享」でスマホが Mac を選択する方向。初回要求の受信と識別を追加した。Mac から認証の応答は送らず、実機の本人確認、ペアリング、ファイル受信には到達していない。

## 何が変わったか

[14025](honor-14025.md) は許可した IP アドレスから TCP 5700 に接続が来るとすぐ閉じていた。14026 は [HonorContact](../../Sources/honor_contact.py) で同じ LAN と送信元を照合し、最初の制御メッセージの形式を確認する。30 秒の接続待ちと、接続後 1.5 秒の読み取り期限を分けた。最大 4096 バイト。続くメッセージは読まない。モジュール、モード、長さ、CRC、項目の順番を検査しても機器の身元は確認できない。

- `honor_native_contact` は、許可した IP アドレスから接続が来たことだけを示す。接続直後に相手が閉じればここで終わる。
- `honor_native_hello_extended` は PC 向けの初回要求と同じ形式。`honor_native_hello` は基本形式。`honor_native_hello_extra` は拡張形式に追加の協議項目がある。追加項目は合成テストで確認した。
- `honor_native_silent` はデータが届かなかった場合。`honor_native_unrecognized` は未知の形式、破損、途中切断など。`honor_native_stopped` は受信停止、公開範囲の変更、送信画面の開始など。
- 記録するのは段階名だけ。IP アドレス、端末の識別子、機能情報、受信バイト列はログに含めない。接続だけで相手を信頼済みに追加せず、成功したファイル転送としても記録しない。

## 純正処理の比較

[照合済み APK](union-apk-evidence.json) の BKQ-HnNearby.apk、HnNearby 16.0.0.21 を使用した。開発版の Android コードで、Mac 純正アプリの実行結果ではない。

1. [HonorLan](virtual-union/codec/HonorLan.java) で anDrop の探索応答を受け、純正パーサーで PC 種別 7 と認識し、WLAN を選んだ同じ候補を [HonorWlan](virtual-union/codec/HonorWlan.java) に渡す。
2. 当該版の `ChannelManager.registerChannel` 898–932 行で端末種別 7 は拡張形式の対象。`dw.v` 228–230 行、`lk.r` 946–985 行、`yx2.a` 99–108 行により、チャンネル 8 の開始要求と TCP への書き出しを確認した。検証では接続開始側、チャンネル 8、基本または拡張を明示して、ソケットの出力先をメモリに置いた。実機の共有先を選ぶ操作は含まない。
3. 純正の開始要求を anDrop 側の読み取り処理に渡した。以前のチャンネル 1 試験では拡張部分を試験コードで組み立てていた。今回は [隔離用の環境情報](virtual-union/metadata/wlan/P2pManager.java) で Wi-Fi Direct のバージョンが不明な環境を再現し、拡張項目の生成も APK の処理に任せた。この環境情報は Android 仮想試験専用で、Mac の配布物には含まれない。

## 応答の検査方法

同じ合成拡張要求を 2 個の独立した受信側インスタンスへ渡す。この試験も HnNearby の Android 実装を使う。1 回目は書き込み側のインターフェースでモジュール番号とモードだけを確認し、送信できなかったことを返す。2 回目は標準の書き込み処理を呼び、出力の先頭 3 バイトの分類のみを記録し、内容を破棄する。1 回目でモード 1 が選ばれても、2 回目で実際に保護された応答が出たとは判断しない。どちらも相手の認証成立やファイル受信を確認する試験ではない。

`honor-wlan` の成功条件は要求の生成、Mac での認識、欠損・重複の除外、純正処理が最初の返信に指定するモードの確認。出力末尾の `missing_*` は試験環境での純正返信生成が未完了であることを示す。`protected` はアプリケーションの認証が完了する前の保護された外枠が書き込まれたことだけを示す。

### 得られた結果

Android 16（API 36）と Android 17（API 37）で WLAN 値 0・1 の両方について、基本形式と拡張形式を識別し、末尾欠損と重複を除外できた。受信側の結果は `honor_wlan_basic_extended_mode1_missing_EfsContentChannel`。最初の返信でモード 1 が指定され、標準の書き出しで `com.hihonor.android.efs.EfsContentChannel` を解決できず、出力は 0 バイトだった。仮想環境の依存クラス不足が確定した。このクラスの用意だけで実機と認証できることや、Mac 版で同じクラスが使われることは示していない。正規の認証機能を代用する処理は実装していない。

試験記録は `build/beta-checks/honor-14026-wlan-final.log`。本体のテストは `honor-14026-full.log`、Swift と通常の受信画面の確認は `honor-14026-smoke.log`、配布物の検証は `honor-14026-package.log`。

## 実機を使った模擬試験

手元の OPPO PLG110 の nc から同じ Wi-Fi 上の Mac へ、アドレス照合用の模擬検索、許可後の UDP 応答、TCP での合成拡張要求を順に試験した。Mac は `sent → contact → hello_extended` を記録し、TCP 応答なしで切断した。記録は `build/beta-checks/honor-14026-oppo.log`。OPPO の純正共有アプリや HONOR スマホでの試験ではない。

## 公開資料と未確認点

[中国版の案内](https://www.honor.com/cn/support/content/zh-cn15886296/)には通常の PC 共有にも同じアカウントを明記する例がある。[英語の案内](https://www.honor.com/global/support/content/en-us15894818/)では通常の PC 共有に同一ネットワークと公式アプリ、OneTap に同じ ID を明記している。市場・機種・アプリの版による差は残る。公開資料では第三者の macOS アプリが単独で認証応答を作成する公式 API を確認できていない。ログインだけで解決するとの根拠もない。

[MagicRing の公式対応一覧](https://developer.honor.com/cn/docs/11031/guides/support-devices)と[FAQ](https://developer.honor.com/cn/docs/11031/guides/faq)には同じ HONOR ID、対応する HONOR 製品、PC 側の荣耀电脑管家が必要とある。この API では anDrop 単独での Mac 初回認証を確認できない。[開発者窓口](https://developer.honor.com/cn/support)向けに[中国語の問い合わせ案](honor-sdk-inquiry.zh-CN.txt)を作成した。送信はしていない。

## 再現手順

~~~sh
for api in 36 37; do
  bash scripts/research/virtual-union/oem.sh "$api" build/lightweight-13907 honor-wlan || exit 1
done
PYTHONPATH=tests:Sources:build/mi-union-lab/env/lib/python3.14/site-packages VIVO_MAC_CODEC=1 \
  build/sandbox-venv/bin/python -B -m unittest test_honor_contact test_honor_opening test_beta_receiver
swift test
~~~

実機では [中国語の手順書](connect-lab/beta.zh-CN.md) の「从荣耀手机查找 Mac」を使用する。共有先への表示の有無はテスターの目視、接続と要求の形式は Mac の「日志与反馈…」で判定する。
