# HONOR と Apple 端末の近距離共有

[2026-12-19 のスマホ側照合](mac-share-20261219.md)で、HonorShare 17.0.0.24 の
送信先探索が IOS と MTA の両方を指定する処理を確認した。市販端末の画面での表示は未確認。

anDrop で独自に相互運用する場合、まず **Android が iOS 端末を発見する経路** を調べる。Android 側に、Apple の公開 API が扱えるサービス UUID とローカル名を使って `IOS` を判定し、転送の制御接続を開く分岐がある。発見から先には、機能の有効化、通信路の選択、認証と受信者の承認、ファイル本体の転送が残る。

## 公式アプリで可能なこと

[HONOR の MagicOS 10 向け手順](https://www.honor.com/cn/support/content/zh-cn15886296/) は相手によって用意するものが異なる。

| 相手 | 案内されている条件と手順 | 調査上の意味 |
| --- | --- | --- |
| iPhone / iPad | [荣耀互联](https://apps.apple.com/cn/app/%E8%8D%A3%E8%80%80%E4%BA%92%E8%81%94/id6739699059) を開き、双方から送信できる。受信側が確認する | 手順に同一アカウントの明記はない。内部の認証方法や他社アプリの参加条件は不明 |
| Mac / Windows | 荣耀超级工作台を使い、同一 LAN、同一 HONOR アカウント、Bluetooth を準備。Mac 版は 1.0.1440 以上 | 純正の既存アカウント連携を前提とする経路 |

以下の端末側の根拠は [HNBKQ Android 17 開発版の HnNearby 16.0.0.21](union-apk-evidence.json) の `classes3.dex`。市販端末での有効化や iOS 版アプリが発する広告の内容は未確認。アドレスは当該版だけの参照位置。

## iOS 向けの発見

1. `xe.<clinit>`（0x1b89fe、0x1b8ab0–0x1b8ac6）が `xe.q` に Bluetooth の短縮 UUID `FCF8` を設定する。`lf.g`（0x1b915e）に `setServiceUuid(xe.q)` を使うスキャン条件がある。
2. `h2.q` は BLE 広告を読み、`3331` を見つけると MTA 分岐へ進み、そのまま戻る（0x199058–0x199088）。ローカル名の AD 種別 `08` または `09` では `h2.k` を呼ぶ（0x1990e6–0x1990f6）。`h2.k`（0x198a90）は先頭の `7f` を認識すると、次のバイトの位置と先頭を含む名前全長を `kx0.S` に渡す。
3. `kx0.S`（0x1ddef8）と `kx0.Q`（0x1de950）がコマンドと名前を解釈する。`IOS` は検証完了前にも設定される。成功判定にはパーサーの戻り値も必要。
4. `bi.e`（0x1bb744）は `IOS` を `bi.i`、MTA を `bi.j` に振り分ける。`c2.W`（0x196c24–0x196c4e）では iOS 対応が無効な場合に処理を止める。構文が合っても共有画面に候補が出るとは限らない。

### 仮想試験の固定データ

[Core Bluetooth の周辺機器向け API](https://developer.apple.com/library/archive/documentation/NetworkingInternetWeb/Conceptual/CoreBluetooth_concepts/PerformingCommonPeripheralRoleTasks/PerformingCommonPeripheralRoleTasks.html) が広告に指定できるサービス UUID とローカル名だけを使う。UUID は `FCF8` だけ、ローカル名は下記の 9 バイト。Service Data と Manufacturer Specific Data は含めない。

| バイト列（16 進） | 用途 |
| --- | --- |
| `7f` | ローカル名の先頭を示す識別子 |
| `04` | 続くコマンド部分の長さ |
| `12 01 41 42` | 合成したコマンド。端末種別 2。比較用に旧版の `17 01 41 42`（種別 7）も使う |
| `4c 61 62` | UTF-8 の表示名 `Lab` |

[仮想 Android 受信側](virtual-union/apple/Receiver.java) は指定 UUID と生の名前が一致する広告だけを採用する。2026-12-15、Android 16 と 17 で [検証処理](virtual-union/codec/HonorApple.java) を実行した。両方で `kx0.S(name, 1, 9)` が真を返した。実際の仮想スキャン結果を渡した `h2.q` でも `IOS`、`Lab`、種別、バージョン、要約値が一致した。要約の元の文字列は整数 65 と 66 を順番に連結した `6566Lab`。サービス側のリスナーは未登録で、検証対象は通知前のデータまで。

- **旧 17**　`kx0.p()` は 7。静的に確認した `c2.W` の PC 経路が使うキー `kx0.o()` はこの試料では null。名前を解釈できても候補登録に進めるかは疑わしい。
- **新 12**　`kx0.p()` は 2。PC 用キーを参照しない分岐に対応する。`kx0.r()` が存在し、`InnerNearbyDevice.buildInnerNearbyDevice` と `kx0.i` を実行すると、名前・要約・IOS が保持される。BLE 内部の種別は 2、バージョン 1 の `getDeviceType()` は 1。両方を試験で確認した。

2026-12-16 JST の[仮想試験](virtual-union/apple.md)で、共有サービス登録後の状態を模擬して `c2.W` から候補通知まで実行した。iOS 探索を有効にした場合のみ通知され、同一広告を再入力しても候補は 1 件だった。実際のサービス登録や HonorShare 画面の表示は未確認。[Mac → OPPO の実測](apple-radio/README.md)では FCF8 とこの 9 バイトが同じ通知として届いた。

静的に確認した `c2` では、受信待機用と探索用のプロトコル一覧を分けている。初期状態では両方とも IOS は無効。`b0` の `setExtShareProtoPublish` に IOS を含め、businessId 1 の publish を開始した場合に探索フラグ `j` が有効になる。`W` はこのフラグが無効なら IOS 候補を除外する。受信待機をオンにするだけで有効になるとは確認できない。したがって実機試験では HONOR でファイルを選択し、送信先一覧を開いている間に広告する。市販機の共有画面での設定や機種ごとの有効化条件は不明。

## 発見後の接続とファイル転送

- **最初の BLE 接続**。HnNearby の `ye.onServicesDiscovered` は FCF8 を優先し、`ze` はその下に 2A00（読み書き）と 2A01（通知と Indication）を登録する。2A01 の CCCD 2902 に通知設定を書き、成功後に MTU 503 を要求する。通常のデータ幅は `min(MTU - 3, 503)`。内部幅が 20 のままのときに 182 を設定する機器別分岐があるが、その値を設定しただけで ATT が 182 バイトを受け付ける保証はない。
- **フレーム処理**。`be.b` の MTA 以外の経路で `yj.j` が組み立て、`yj.m` が読み取る。印 0x7f、モジュール番号、暗号モードの TLV、長さ、本文、リトルエンディアンの CRC-16 が並ぶ。長さと番号は下位 7 ビットから格納し、最終バイトの最上位ビットだけを立てる。`ye.I` はフレームを連続して分割する。[実装](../../Sources/honor_ble.py) は平文の範囲に限定した。モード 0 はパラメータが空であることを確認し、他モードは拒否する。
- **開始メッセージ**。`lk.r` の開始側はモジュール 0 に複数の TLV を載せる。FCF8 の場合は能力・認証関連の追加項目がある。[仮想 GATT 試験](virtual-union/apple.md)では合成値による分割と双方向の受け渡しを確認した。別に HnNearby の `lk.r(false)` と `lk.x` を用い、メモリ上で応答と次のバージョン一覧まで進めた。[HONOR Link Lab](apple-radio/README.md) は最初のフレームを観測して終了する。正規のセッション確立や権限確認は未実装。
- **Android から iOS への送信**。DTCP の `SendSession.h2`（0x4794b6–0x479500）は `getShareProtocol() == "IOS"` のとき `NearbyAdapter.openNearbySocket(Data, 5, 1, "DTCP:Cmd", …)` を呼ぶ。`NearbyConfig` で 5 は `TYPECHANNEL_AP_STATION`、8 は `TYPECHANNEL_WIFI`、3 は `TYPECHANNEL_P2P`、1 は `TYPECHANNEL_BLE`。[MTA の試験](virtual-union/handoff.md) で扱った Wi-Fi Direct の成立だけではこの分岐の確認にならない。
- **[版の選択と Wi-Fi への移行](honor-route.md)**。HnNearby 15・16 系のチャンネル 5 は相手と手元の IPv4 アドレスにそれぞれのマスクを適用して比較する。候補への TCP 接続が成功すれば既存経路を使い、どの候補にもつながらなければ AP 接続の分岐へ進む。Android 側が先に AP を準備する場合もある。
- **制御と本体**。`SendSession.g2` は `previewOK`、`confirm`、`reject`、`finish` を扱う。[Mac 版 1.0.1633](mac-share-evidence.json) の `libhonorshare.dylib` arm64 には `ChannelManagerProtocol::HandleAccountCheck`、`DtcpServiceImpl::StartAuthentication`、`SendSession::OnAuthSuccess`、`RecvSession::ReadPreview`、`RecvSession::Reject`、`StartDfileClient`、`StartDfileServer`、`StartDftpServer` がある。これらは実装されている処理の手がかりで、iOS 相手にどの転送方式が選ばれるかは未確定。[Mac 版の別経路](mac-share.md) では制御名が共通でもチャンネルは 8。

[DTCP 700 の制御とプレビュー](honor-dtcp.md)は認証済みの通信路を前提に独立して検証した。試験用の通信路では HnNearby のポート選択規則と [Mac 版 DFile](honor-dfile/README.md) での 13 バイトの保存を照合した。BLE からその通信路を開く処理と実機の HMTP は未検証。

## Huawei との共用範囲

[HONOR の LAN 探索](honor-lan.md) は UDP 5700 の CoAP NON GET `/share_discover` と 16 進表現の TLV、[Huawei の実装](../../Sources/huawei_runtime.py) は UDP 5684 の POST `/device_discover` と JSON を使う。ローカルで合成したデータを両方の受動判定関数に渡し、次の結果を得た。ネットワークへの送信は行っていない。

| 入力 | HONOR の判定 | Huawei の判定 |
| --- | --- | --- |
| `test_honor_discovery.request()` | 一致 | 不一致 |
| `huawei_runtime.advertisement(…)` | 不一致 | 一致 |
| 上記の GET と POST を入れ替えた各入力 | 不一致 | 不一致 |

また [Huawei の試験](../huawei-transfer-probe.py) は `user_confirm`、`user_reject` を扱い、HONOR とは承認の語彙にも差がある。anDrop では候補表示、承認 UI、保存処理を共用できる。HONOR の制御経路は独立させ、発見の一致を認証済みとして扱わない。

[Android 16・17 での仮想試験](virtual-union/apple.md)と Mac から OPPO への広告到達を確認した。次は HONOR 実機の共有候補表示、通知登録と最初の書き込み、チャンネル 5 接続、認証と拒否・承認、承認後のファイル一致を段階別に確認する。逆方向の送信可否には別の確認が必要。
