# 発見後の接続とファイル転送

[続報　Wi-Fi Direct の接続条件と OnePlus・realme の再検証](wifi-direct.md)

[OPPO の送信側から見た共通経路と検証結果](oppo-cross-brand.md)は USB 接続した端末に入っていた OShare 17.25.5 を対象にした。以下の旧版の標本とは区別する。

2026-12-14 JST。対象はローカルの anDrop と、[標本一覧](union-apk-evidence.json)にある OShare.apk、MiShare.apk、iqoo_canoe_dump.apk、BKQ-HnNearby.apk。今回は Android の標準共有を静的に追い、Mac 内で転送処理だけを再現した。実機の標準共有と通信した記録は増えていない。K90 でお互いに見えない原因もまだ確定していない。

**優先順位は接続経路の確認、次に制御メッセージ、最後に保存形式。** 端末が一覧に表示できても、互传联盟（Union）の通常経路で必要な Wi-Fi Direct のグループに双方が参加する処理が現行 anDrop にはない。Mac から送る場合には、さらに速度測定への返答を待つ箇所がある。

## 1. 接続を作るまで

| 方向と経路 | 発見から接続まで | 現時点の判断 |
| --- | --- | --- |
| Mac → OPPO 系 | `3333` の受信役 `r/sr` を選び、`9897` で状態と鍵を読み、`9898` を通知登録。`9896` で件数・種類と既存 LAN の接続先を伝える | `wlan_accept` と接続元 IP の一致を確認してから WebSocket で `sendRequest` を出す。BLE の段階でも受信側に承認画面が出る場合がある |
| OPPO 系 → Mac | Mac が `8881` を広告して `9999` を提供。`9898` で状態を返し、`9896` で受信、`9895` 等で通知 | Mac が送信するときとは特性の役割が違う |
| Android 同士の Union | 送信側が受信側の `9955` で `9954` を読み、`9953` に Wi-Fi Direct グループの接続情報を書き込む。受信側がグループに参加し、送信側のサーバーに接続する | 既存 LAN の IP とポートだけを送って成立する経路を、今回の 3 標本の通常 Union 処理では特定できなかった |
| Android → Mac を Union で試す場合 | スマホから見える広告、グループ情報の受信、Mac の参加が必要 | [Apple の公開広告 API](https://developer.apple.com/documentation/corebluetooth/cbperipheralmanager/startadvertising%28_%3A%29) で指定できるローカル名とサービス UUID だけでは、vivo・HONOR で確認した 2 件のサービスデータをそのまま出せない。[Android のグループ作成 API](https://developer.android.com/reference/android/net/wifi/p2p/WifiP2pManager) には通常の Wi-Fi クライアントが参加できる構成もある。各社がそれを許すかは未検証 |

anDrop の根拠は [engine.py](../../Sources/engine.py) の `Engine` の探索・送受信処理と [main.swift](../../Sources/main.swift) の `startAdvertising`、`CBMutableService`。Union の広告 UUID は `00003331-0000-1000-8000-008123456789`。以下のクラス名と行番号は今回の標本を JADX 1.5.7 で展開したもの。

- **Xiaomi**　Mi Share 5.5.0_20261029_1004 の `connectivity/P2pInfo.java:71–85,136–167` は `id,mac,port,freq,ssid,psk,key` 等を扱う。`G,M,P` 省略時の既定値は順に 1,1,2。`ConnectionConfig.java:11–18` で GATT、Wi-Fi P2P、MIOV_HTTP に対応する。`ConnectivityService.java:3679–3713` にグループ名・パスフレーズを渡す分岐と、別条件でゼロ値を渡す分岐がある。後者だけで通常の LAN への切替は判断できない。PC 用 Lyra、NFC などの経路は[前回の比較](lan-compatibility.md)を参照。
- **vivo / iQOO**　海外 iQOO 試験版の `connect/ble/BluetoothLeService.java:1372–1454,1554–1572` は上記共通項のほか `name,count` 等を扱い、`freq,port` を整数として読む。`connect/ShareLinkService.java:742–765,1386` が送信側の `WifiP2pGroup` 情報を渡し、受信側で `connectGroupOwner` に進む。
- **HONOR**　HNBKQ 試験版 HnNearby 16.0.0.21 の `defpackage/xe,ze` で `9954` がグループ参加側の状態、`9953` がグループ所有側の情報。`com/hihonor/nearby/channel/p2p/a.java:42–94,136–138` は `id,mac,port,freq,ssid,psk` を読み、`key` があれば接続情報を復号する。`P2pChannelStateMachine.java:3435` が受信側の処理。Huawei での成功をこの経路に当てはめられない。
- **OnePlus / realme**　Find X9 Pro の OShare 17.2.36 では `k9/b.java:100–121` が OnePlus で `8181`、通常 `3333`、別の NFC 条件で `8182` を選択する。`ble/impl/b.java:257–293` に realme の識別処理。`ble/impl/w.java:2153–2182,2392–2421` のサーバー起動はまず `9999` に `9897/9896/9898` 等を登録し、条件付きで `9955` を追加する。この起動箇所には OnePlus 用の切替が見当たらない。ただし OnePlus・realme の搭載版や実際に選ばれる起動経路は未確認。現行の Mac は `8181` 単独では送信先に加えない。

## 2. 接続後の違い

送信側がサーバーになり、受信側が WebSocket で交渉して HTTPS でファイルを取得する。以下は制御メッセージを単純化した順序。BLE や Wi-Fi の確立は図の前に済んでいると仮定する。承認のタイミングは端末によって異なる。

~~~text
anDrop 送信       action:0:wlanBandwidth → ack → action:1:versionNegotiation → ack
3 標本の通常送信  action:0:versionNegotiation → ack
共通部分          sendRequest → 受信承認 → GET /download?taskId=… → ファイル → status
~~~

- 現行 `engine.py:692–718` は `wlanBandwidth` の ACK を受けて初めて通常のバージョン交渉を送る。OPPO の `fa/p.java:1022`、`fa/x.java:84`、`eb/b.java` には送信と応答がある。他 3 標本の調べた受信ハンドラーと DEX の固定文字列に同じ要求への応答は見つからなかった。相手が無視すると送信要求に届かない可能性が高い。端末ごとの動的な処理までは否定できない。
- Mac の受信処理 `engine.py:473–517` は先に届く `versionNegotiation` を受け付ける。`sendRequest` では `id`、件数、サイズ等を検査し、承認後に GET を実行する。共通の制御部分は流用できる見込みがある。
- Xiaomi の `D1/f,m,e,l`、vivo の `transfer/websocket/WebSocketServer,BaseWebSocket`、HONOR の `defpackage/oa3,pa3` と `DTCP/session/RecvSession` を比較した。バージョン 1 の返信には Xiaomi で `threadLimit:5`、HONOR で `versions:[1]` が付く。vivo には動画関連の任意項目がある。Xiaomi は送信時に `taskId` と `id` を入れ、受信時に `taskId` がなければ `id` を読む。
- vivo の `BaseWebSocket.java:183–201` は成功応答の `deviceId` が空だと古い通知の可能性を記録する。anDrop の受信完了通知はこの項目を含まない。ACK 自体は先に返されるため、この差だけで失敗とは判断できない。

## 3. ファイルの梱包

| 送信元 | 調べた処理 | Mac での試験 |
| --- | --- | --- |
| Xiaomi | `D1/m.java:431,716,1101,1135` は番号付きの相対パスを使う。`D1/a.java:179` では要求の Content-Type が `application/x-tar` のとき TAR、それ以外は ZIP。`D1/e.java:445,510,1150` は受信時に TAR を要求し、応答の Content-Type で読み方を選択 | Mac の通常 GET には TAR 指定がない。模擬 ZIP の `0/日本語.txt` 等は末尾の名前で保存できた。逆方向では TAR 指定付きの模擬 GET に Mac が ZIP を返すことまで確認 |
| vivo / iQOO | `transfer/server/HttpResponseUtils.java:101` から `ChunkedCompressFilesUnionShare.java:105` に進むと `getAbsolutePath()` を ZIP 項目名にする。`ChunkedFile.java:24–35,99` でファイルなら絶対パス、URI ならデコードした URI と表示名を連結 | 模擬 ZIP の `/storage/emulated/0/Download/demo.txt` と `content://media/external/42/demo.txt` はともに [android_files.py](../../Sources/android_files.py) の `safe_name` が拒否。単一項目の試験で保存は 0 件。実際の機種でこの分岐を使うかは未確認 |
| HONOR | `defpackage/oa3.java` でダウンロード要求を検査し、`l51.java:275,329–348,436–446` が ZIP を作る。重複名にはサブフォルダを付ける処理がある | 通常の重複なしの名前で保存を確認。実機の重複名やサムネイルは未試験 |

追加の[仮想 Android との往復試験](virtual-union/wire.md)では、中国向け PD2224 の送信用クラスが作る中央ディレクトリのないデータを確認した。この版の URI 分岐ではデコードした URI 全体を使う。上表の別標本と同じ命名規則を仮定せず、実験用の受信処理を分けた。

## 4. 再現試験と証拠の範囲

[比較スクリプト](union_control_replay.py)は既存の結合試験を使い、Mac 内のループバックで TLS、WebSocket、HTTPS、ZIP とファイルの内容を検証する。BLE、ネットワークへの参加、相手の承認は模擬。各社のフレームは静的解析から必要な項目を組み立てたもので、実通信の記録は使っていない。Android の APK は実行していない。

~~~sh
build/sandbox-venv/bin/python scripts/research/union_control_replay.py
PYTHONPATH=tests build/sandbox-venv/bin/python -m unittest test_send_integration test_receive_integration test_android_files test_discovery test_peer_metadata
~~~

- 比較試験 4 件が成功。現行の送信では最初の応答を 700 ミリ秒保留すると後続フレームが来ず、応答後に交渉・転送が完了した。700 ミリ秒は観測時間であり、実機のタイムアウト時間は測っていない。
- 試験プロセス内だけで最初の送信をバージョン交渉に置き換え、要求の番号を合わせると 3 種類の模擬応答で ZIP の内容まで一致した。既存の LAN 確認と UDP 測定処理は残っている。各社側が実際にファイルを承認・保存できる証拠にはならない。
- 逆方向は 3 種類とも速度測定なしで承認時に内容が一致し、拒否時の GET は 0 件。vivo の通常名での転送と上記のパス拒否は別の試験。
- 既存の関連テスト 79 件も成功。途中キャンセル試験で閉じた接続に模擬サーバーが ACK を返そうとした際の `ClientConnectionResetError` がログに残った。受信試験 29 件を詳細表示で再実行し、該当試験と保存状態の検証が通ることを確認した。
- 4 標本は [DEX 照合ツール](union_apk_facts.py)で SHA-256、DEX 数、対象文字列を再計測し、標本一覧と一致した。JADX のエラー数は OShare 51、Mi Share 22、VivoShare 84、HnNearby 68。逆コンパイル結果は不完全で、各社の全地域・全版を代表しない。前回の OPPO での [Transfer Lab](lan-compatibility.md) は専用受信アプリを使った試験。

## 次の実機確認

1. OnePlus と realme はユーザーが選んだ端末で受信役の広告、同じ `9999` 内の特性と読取結果の形式を確認する。生の鍵、名前、アドレス、接続情報は記録しない。確認できた場合に LAN 受諾、ファイルの承認、保存後のハッシュ一致を順に調べる。
2. Xiaomi、vivo、HONOR は標準共有を使い、両方向で広告が届くか、グループが成立するかを先に確認する。接続後だけの試験結果を根拠に `9953` へ既存 LAN の提案を送らない。
3. Union の接続が実証できたら、その経路に限ってバージョン交渉から開始する。vivo の ZIP 項目名は種別だけを確認し、絶対パスを保存先に使わずに扱える形式か検討する。今回、本体の経路と保存時の検査は変更していない。
