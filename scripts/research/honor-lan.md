# HONOR から Mac への共有探索の受動判定

[判定関数](../../Sources/honor_discovery.py) は、UDP データグラム 1 件が既知の探索要求の形に合うかを真偽値で返す。ソケットを開かず、応答・発見要求・転送要求を送らない。データの値、送信元、トークン、端末情報は出力しない。

**一致は探索要求が Mac に届いた証拠に限る。** 送信機種、端末台数、共有画面に Mac が表示されたか、承認やファイル転送の可否は決まらない。複数回の再送も別のデータグラムとして数える。実機の通信は未取得で、検証は静的照合とローカルの合成データで行った。

## 受信条件

呼び出し側で選択した LAN の UDP 宛先 5700 に限定し、この Mac 自身からのパケットを除く。送信元ポートは固定しない。Android の送信処理はインターフェースのブロードキャスト先を計算し、ローカルポートを 0 としている。Mac 版にある 238.238.238.240 との一致は条件にしない。

1. [CoAP v1](https://www.rfc-editor.org/rfc/rfc7252.html#section-3) の NON GET、トークン長 0〜8。トークンの直後に Uri-Path オプション 1 個（番号 11、長さ 14、値 `share_discover`）とペイロード境界 0xff が続く。既知のオプション列だけを比較するため、パスに似た文字列が他の場所にあっても一致しない。応答 2.05 や Huawei の POST `device_discover` は対象外。
2. ペイロードは偶数桁の ASCII 16 進文字列。復元後の上限は Mac 版の変換処理に合わせて 1024 バイト。スマホから届く広告は長さ、タグ、値の順。長さにはタグを含む。先頭の 0x0e に続き、0x0f、0x1e は順番を保って各 1 回まで許容する。末尾には 0x7f が必要で、その内部はタグ 0x70〜0x7f、長さ、値の繰り返し。範囲と長さのみを確認し、属性値は解釈しない。
3. 逆方向の Mac 版が組み立てる広告は先頭に 0x7f、次に長さを置く。この形式、余分なオプション、未知の広告タグ、長さ不整合は集計しない。別バージョンの正常な要求を取りこぼす可能性がある。

## 静的な根拠

- [HNBKQ Android 17 開発版](https://gitlab.com/Van-Firmware-Dumps/honor/HNBKQ_21894/-/tree/d0cebd5919fd69df85e2ab8f5edbadc789d43ed4) の HnNearby 16.0.0.21。取得元・署名・ハッシュは [BKQ-HnNearby.apk](union-apk-evidence.json) に記録。既存記録と SHA-256 の一致を再確認した。`defpackage/yo.java` の 586–599、617–640、691–695 で `share_discover`、code 1、type 1、広告 2 部分の連結と 16 進化、UDP 5700 を確認。Android 16 の HnNearby 15.0.0.001 でも `defpackage/aj.java` の 538、771–773、840 でパスとポートが一致する。
- Android 17 の `classes3.dex` で `BleAdvertiser` の初期化（0x484b24、0x484b5c）と広告フィールド作成（0x484860）、`DiscoverAdvertiser.e0`（0x486940）と `g0`（0x486d78）の長さとタグの配置を照合した。
- [HonorConnect 1.0.1633 の arm64](mac-share-evidence.json) では `libCoapResourceManager.dylib` の `SessionAdapter::SendData` が 0x2c268 でオプション 11 を指定し、0x2c2ec でデータを渡す。受信側の `EndpointAdapter::HandleRequest` は 0x285d8 で CoAP のデータを取り出す。`libhonorshare.dylib` の `CoapManager::ParseReqData` は 0x11199c〜0x1119a0 で 16 進変換、0x111a18 で `HandleCoapAdvTag` を呼ぶ。0x99e84 以降で長さと広告タグ、0xb6318 以降で LAN 内部の長さ付きフィールドを処理する。逆方向は `AssembleCoapAndOtherPCBLEAdv` の 0x122600、0x122638 と 0x10fdd8 の 16 進変換で確認。その他の経路は [Mac アプリの比較](mac-share.md) にまとめた。

## 実機での確認

[公式案内](https://www.honor.com/cn/support/content/zh-cn15886296/) の対象機種で同じ LAN、Wi-Fi と Bluetooth 有効、画面点灯を確認する。短時間の診断を、共有画面を閉じた状態と開いた状態で分けて行う。後者は「荣耀分享」を開き、機種に表示される場合は「所有人可见」を選ぶ。ファイルの送信操作は不要。公式アプリ「荣耀互联」との動作を比較する場合は同一アカウントの条件も確認し、UDP 5700 の利用が競合しないよう診断とは別に実施する。受信数 0 の場合は LAN の分離やブロードキャスト制限、可視時間、ソケット競合、版による形式差も候補に残る。

[合成テスト](../../tests/test_honor_discovery.py) の実行方法

~~~sh
PYTHONPATH=tests build/sandbox-venv/bin/python -B -m unittest test_honor_discovery
~~~
