# HONOR の標準共有で Mac を選ぶまで

2026-12-19 JST、anDrop Beta 1.4.0（14027）。スマホの「荣耀分享」と Mac の anDrop だけで、同じ Wi-Fi 上で送受信できることを目標にした。追加アプリ、QR コード、ログイン、手動ペアリング、Wi-Fi 切り替えの手順は追加していない。

**純正の探索処理から PC 候補が通知され、その候補を使って Wi-Fi の初回要求が生成された。Mac が正規の認証応答を返すところは未達。** ベータの受信は[14026](honor-wlan-14026.md)と同じ一度限りの探索許可から始まる。共有先の画面表示、実機での認証成功、ファイルの受け渡しは未確認。

## 探索と初回要求のつながり

1. BKQ の HnNearby 16.0.0.21 をネットワークから隔離した Android 16 と 17 で実行。anDrop が生成した PC 応答の広告を [HonorDispatch.pc](virtual-union/codec/HonorDispatch.java) で純正 CoAP コールバック内のパーサーに渡した。CoAP の受信、共有サービスのリスナー登録、IP アドレス、端末選択は試験環境で再現した。
2. `h2.s → bi.e/k → c2.W` の結果、名前 anDrop、端末種別 7、探索経路 WLAN の候補を 1 件通知した。`isSameAccount` は false だった。同一広告を 2 回入力しても通知と登録は 1 件。これは判定時点でのフラグの値で、実機が未ログインで通信を許すことを示さない。HonorShare の画面には[別の判定](mac-share-20261219.md)が残る。
3. [HonorWlan](virtual-union/codec/HonorWlan.java) でこの通知から得たオブジェクトを使い、純正の経路選択で両端の IP が一致することを確認。チャンネル 8 を指定して純正送信側が出力した初回要求を Mac の受信処理に渡した。API 36・37、WLAN 値 0・1、基本・拡張の計 8 通りで、探索時の公開 ID と初回要求の ID が一致した。ID の相違、末尾の欠損、2 件連結の判別も確認した。
4. 別の受信インスタンスは初回返信に保護モード 1 を要求した。Android 仮想端末での実出力は `missing_EfsContentChannel` で 0 バイト。これが Mac 側で必要な部品だとは判断できない。認証成功を仮定して続きの処理を有効にしていない。

## ベータの変更

公開 ID の対応を [HnNearby 3 版の静的照合](honor_identity_check.py)で確認した。BKQ 15.0.0.001、BKQ 16.0.0.21、FAP 16.0.0.27 が対象。探索の 0x0e レコードにある 6 バイトの DeviceId と、最初の平文メッセージの項目 3 にある 12 桁の 16 進数が同じ情報を使う。連絡先情報や機能情報が前後に付くため、特定の位置のバイトだけでは判断しない。

[探索側](../../Sources/honor_native.py)は 1 回の許可ごとに異なる乱数を添えたダイジェストをメモリで保持する。[受信側](../../Sources/honor_contact.py)はフレーム全体の検証と同一 LAN の確認後に以下の分類を記録する。ID、ダイジェスト、IP、通信内容は診断に出さない。

| 診断 | 意味 |
| --- | --- |
| `honor_native_origin_consistent` | 公開 ID が一致。端末の認証や恒久的な登録には使わない |
| `honor_native_origin_changed` | 同じ送信元アドレスでも ID が変わったため終了。サービスの再起動でも変わり得る |
| `honor_native_origin_unknown` | 既知の形式で一意に取り出せなかった。初回要求の形式だけを記録する |

OPPO PLG110 から同じ Wi-Fi 上で合成した探索と拡張要求を 2 組送信した。一致時は `origin_consistent → hello_extended`、異なる場合は `origin_changed` で終了。どちらも許可前の UDP 返信 0 件、許可後に 1 件、TCP 返信 0 バイト。OPPO の純正共有や HONOR 実機による試験は含まない。

## 正規の初回応答を実装するための条件

| 調べた対象 | 判明した範囲 |
| --- | --- |
| [通常共有の製品案内](https://www.honor.com/cn/tech/connect/)と[中国版の機種別案内](https://www.honor.com/cn/support/content/zh-cn15886296/) | 公式 Mac アプリを使用する手順。通常共有とタッチ共有でアカウントの記載が異なり、機種や版によって条件の差が残る |
| [Mac 版 1.0.1662](honor-mac-sharing.md) | バンドルの静的照合と共有拡張の登録を確認。ファイルを公式アプリに渡す共有拡張がある。anDrop に初回認証を提供する公開インターフェースは見つからなかった。画面操作ツールが起動できず公式アプリの動的試験は未実施 |
| [ServiceSharing Kit の公式デモ](https://github.com/HONORDevelopers/ServiceSharing-Kit-demo)と[PC 側の登録手順](https://developer.honor.com/cn/docs/11031/guides/win-flow) | Windows の PC Manager とアプリの登録・署名が前提。今回の macOS 単体の共有には適用できない |
| [端末間のハードウェア共有](https://developer.honor.com/cn/docs/11007/guides/faq)、[全局收藏](https://developer.honor.com/cn/docs/11035/guides/windows-flow) | 周辺機器の利用や保存コンテンツの受け渡しが目的。標準のファイル共有に応答する macOS 用 API は確認できなかった |
| [互传联盟の先行実装](honor-mta.md)、[純正の接続先](honor-native-receiver.md) | HONOR との Wi-Fi Direct 転送例はある。同じ Wi-Fi を使い続ける方式の実証にはならない |
| 同じ ROM の別経路 | 16.0.0.21 の `m02` と `m83` が使う `_nearby._tcp` は USB NCM 用。3 版で OPPO の同一 LAN 用 UUID 一式も確認できなかった。ブランドだけで別の通信方式に接続しない |

[問い合わせ案](honor-sdk-inquiry.zh-CN.txt)の3項目を[公開資料と標本で追加検証した](honor-sdk-assessment.md)。外部への送信は行っていない。認証対応と判定するには、anDrop から正規の応答が送られ、純正スマホが同じ接続で受理し、続いてファイルのプレビューを双方で確認できることが必要。転送完了はその後に受諾・保存・内容一致・完了通知まで別に検証する。

## 再現

[標本の準備](rom-share.md)と[仮想環境](virtual-union/oem.md)を参照。ユーザーの端末へのインストールは不要。

~~~sh
python3 -B scripts/research/honor_identity_check.py
python3 -B scripts/research/honor_mac_sharing.py
for api in 36 37; do
    bash scripts/research/virtual-union/oem.sh "$api" build/lightweight-13907 honor-wlan || exit 1
done
PYTHONPATH=tests:Sources:build/mi-union-lab/env/lib/python3.14/site-packages VIVO_MAC_CODEC=1 \
    build/sandbox-venv/bin/python -B -m unittest discover -s tests
swift test
~~~

ローカルの記録は `build/beta-checks/honor-14027-` に続く `wlan-36-pc.log`、`wlan-37-pc.log`、`oppo.log`、`all.log`、`swift.log`、`package.log`。Python 1,310 件と Swift 131 件が通過した。本体と共有拡張のビルドはともに 14027。Apple Silicon、macOS 14 以上、ローカル署名、未公証。ZIP の SHA-256 は `1a77d6a821c557ec8b621f4e28a5ddd256c9dc6b6f84b1f07f2e1ba88e545509`。
