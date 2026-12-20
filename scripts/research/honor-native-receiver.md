# HONOR 純正共有の接続先と広告条件

2026-12-15 JST。対象は [HNBKQ 開発用イメージの HnNearby 16.0.0.21](union-apk-evidence.json)。
`BKQ-HnNearby.apk` の SHA-256 は `64f29f7931395e035193377e4d17a702d12fa6575ddde3a7e73c1f905e70881c` と照合した。
市販端末での試験は未実施。以下はこの版の互传联盟（MTA）経路に限る。
[9954 の待機時間と 9953 の項目](virtual-union/honor-evidence.md)、[転送時の応答](honor-mta.md)、[Mac 版の LAN 探索](honor-apple-lan.md) は別資料にまとめてある。

## Mac から HONOR に送る場合

**最初に必要なのは、HONOR 側で Wi-Fi Direct グループの所有者（GO）の IP を取得できること。**
BLE で指定できるのは転送サーバーのポートまで。送信側の既存 LAN の IP を 9953 に追記しても、下記の経路では WebSocket の接続先に反映されない。

1. `com.hihonor.nearby.channel.p2p.a.f`（112–139 行）が 9954 の状態取得時に端末側のインターフェース名を保持する。
   `a.a`（42–65 行）が 9953 を読み、AirLink に渡す接続情報を `goMac`、`ssid`、`password`、`forceIface` に絞る。`forceIface` は先ほど保持した値で、送信者の指定値は読まない。
   `P2pChannelStateMachine.g / p4`（3434–3459、3876–3888 行）は受信側の役割 2、プロトコル 5、周波数を設定する。
2. `com.hihonor.airlinksdk.AirLinkManager`（2011–2021 行）は最初に同じ APK の `com.hihonor.airlink.AirLinkManagerService` を指定する。AndroidManifest の service 宣言は 990 行。バインド失敗時には別の呼び出しも試す。
3. 以下のクラスは `com.hihonor.airlink.connection.wifi.p2plink` 配下にある。`utils.TransferAllianceModeUtils.handleQueryGcUsageState / selectIdleIface`（160–179、234–278 行）は空きのある `p2p0` または `p2p1` を選び、空きがなければ `state=1` とする。
   `checkReqParam / createGcNegoResult`（74–108 行）は上記 4 項目の存在を調べ、クライアント（GC）として動的 IP を指定する。
4. `WifiP2pLinkAgent`（690–729、1850–1854、2502–2515 行）は MTA 用の設定を端末内で生成する。
   `TransferAllianceModeUtils.generateConnectGoConfig`（143–145 行）は SSID、固定値 `02:00:00:00:00:00`、パスワード、周波数、GC 初期値 `0.0.0.0`、`-1`、GO 初期値 `192.168.49.1`、`0`、`0` を並べる。
   ここで MAC 欄に入るのは固定値。`9953.mac` はその前の JSON 読み取りに必要。
5. `WifiP2pLinkAgent.getGoType / getDhcpType / handleGoDhcpConnectInfo`（2469–2500、2552–2561、2871–2899 行）で通常の MTA は末尾の `0,0` から **GO と DHCP を使うモード 3** に入る。
   PC や Android SoftAP 用のモード 1 は `1,0` の分岐。別プロトコルからの内部フラグで上書きする処理はあるが、9953 の項目から選べる箇所は確認できない。
   `wlan0` の STA 経路も存在するが、この MTA 受信時には上述の P2P インターフェースを選ぶ。
6. `WifiP2pLinkAgent`（2578–2586 行）から `p2plinkoperations.P2pLinkServiceOperations.processConnectGroup`（316–323 行）を経て、`adapter.WifiP2pExtendManagerAdapter.magiclinkConnect`（347–360 行）が OS 側の拡張 API を呼ぶ。通常のアクセスポイントを OS 内部で GO として扱えるかは、この APK からは判断できない。
7. **実際の宛先はグループ接続後に決まる。** `p2plinkmonitor.P2pLinkMonitor.handleP2pInfo`（752–775 行）は `WifiP2pInfo.groupOwnerAddress` と子インターフェースまたは P2P インターフェースの有効な自 IP を待つ。
   `WifiP2pLinkAgent.onGcIpConfigured`（3018–3025 行）がイベント 17 を送り、`BuildGcState`（259–274、298–310 行）が GO の IP を `peerIp`、GC の IP を `selfIp` に設定する。
   成功時の GC 用 JSON は `WifiP2pGroup.getOwner()` が存在する場合にこの 2 項目を含む（2048–2071 行）。初期値の `192.168.49.1` に固定する根拠はない。

### グループ接続後

`P2pChannelStateMachine.b5`（3173–3199 行）は AirLink から得た両 IP、インターフェース名、周波数と、9953 から保持したポート、送信者 ID を合わせる。
`com.hihonor.nearby.DTCP.a`（165–190 行）は受信待機中かを確認して `la3` を生成する。

| 段階 | 接続先と判定 | 該当箇所 |
| --- | --- | --- |
| 制御 | `wss://<GO IP>:<9953.port>/websocket`。通常は受信ループ準備後 10 秒で接続待機イベントが発火し、接続後はバージョン交渉を 15 秒待つ | `la3` 45–60、88–94 行、`DTCP.session.RecvSession` 2426–2435、3534–3548 行 |
| 交渉 | バージョン 1 を含む短い `"versions":[1]` を使える。配列要素をカンマで分割し、空白を除かず整数に変換する | `RecvSession` 108、2151–2169、2617–2639 行 |
| 取得 | `https://<同じ GO IP>:<同じポート>/download?taskId=<sendRequest.id>`。URL の値は要求の `id` から取得 | `RecvSession` 1408、3704–3710 行、`c51` 124–136、262–279 行 |

制御と取得の両方で `io1`（16–40 行）が `selfIp` へのバインドとインターフェース指定を試みる。バインドの例外はログを残して処理を続けるため、全ての通信で指定インターフェースが強制されるとは限らない。

## HONOR から Mac に送る場合

**[Native Lab 0.2](native-union/README.md) は短い側の UUID が `02FF`、長い側が `FFFF`、長い側の末尾が `01`。** 5 GHz 非対応と暗号対応を決めるのは短い側の上位バイト。長い側の `0000` は従来の仮想試験で使用した。Mac が電波上に同じ広告を出せるか、HonorShare の UI がメーカー番号 255 を表示するか、利用可能な 2.4 GHz チャンネルがあるかは未確認。

| 判定 | 読み取った処理 |
| --- | --- |
| 広告 | `h2.q / t`（1042–1070、176–208 行）は同じ `ScanRecord` のサービス UUID 一覧中の `00003331-0000-1000-8000-008123456789` と、サービスデータの値が 6 バイト以下と 6 バイト超の 2 組を使用する。各区分で最後に列挙された値が残る。純正の `MTAShareAdvertiser.U / W`（95–119 行）は 6 と 27 バイトを作る。受信パーサーが全ての長さを安全に処理する保証はない。 |
| メーカー | `kx0.T`（440–475 行）は短い側の UUID 下位バイトが `8C` の場合、MTA 情報を設定せず戻る。HONOR 自身の `028C` や `038C` を Mac が送ると、本経路の試験にならない。 |
| 暗号 | 上位バイトの bit 1 を `kx0.i`（768–789 行）から `ed.y / r`（245、217 行）へ渡す。`P2pChannelStateMachine`（629、2697–2706 行）はこのビットと空でない `9954.key` の両方がある時に `channel.p2p.a.b`（71–95 行）で `mac`、`ssid`、`psk` を暗号化する。既存端末の更新処理 `kx0.g0`（660–750 行）では 5 GHz の変更を反映するが、暗号ビットの再設定は見当たらない。比較は初回発見の条件を揃える。 |
| 周波数 | 上位バイトの bit 0 を `ed.U / w`（120、237 行）、`InnerNearbyDevice.isWifi5GAbility` から `P2pChannelStateMachine.p4`（3885–3888 行）に渡す。値が 0 のとき、`TransferAllianceModeUtils.createPeerDeviceLinkConfig`（116–137 行）は 2412–2472 MHz だけを相手の候補にする。`p5`（3895–3915 行）には既存接続の役割や 5 GHz 使用状況による可用性判定もある。 |
| 名前と版 | 長い側の値の先頭 10 バイトより後、最終バイトより前が名前。途中の `09` は省略表示に使う。最終バイトが `FF` だと符号付きの `-1` になり、`bi.e`（98–110 行）の通常の MTA 分岐には入らない。純正の送出値は `01`。 |

### 仮想 Android 16 での確認

[HonorGroup.checkScan](virtual-union/codec/HonorGroup.java) で、NetSim 上の Android が同じスキャン通知で受け取った 2 組を未改変 APK の `h2.t` に渡した。`kx0` が返した MTA 種別、メーカー 255、2.4 GHz、暗号対応、モデル値 65535、版 1、16 バイト ID、ゼロ埋め込みの名前が一致。UUID の事前フィルターは試験コードで行った。HonorShare UI の表示条件は未検証。[転送結果と限界](native-union/README.md)も参照。

### 送信者 ID とタスク ID

- `kx0.T / D` は短い側の値に長い側の先頭 10 バイトをつなげ、全体を大文字の 16 進文字列にして探索時の識別子とする。標準の 6 + 10 バイトなら 32 桁。`c2.W`（579 行）の 20 バイト検査から MTA は除外される。
- 純正の `od.C / D / E`（406–431 行）は 6 バイトから大文字 16 進数 12 桁を作り、`android.util.Base64.encodeToString(bytes, 0)` を使う。[AOSP の Base64 実装](https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/core/java/android/util/Base64.java#717) と手元の Android 36 SDK に従うと、16 文字に末尾 LF が付く。`MTAShareAdvertiser.U / W` は最初の 6 + 10 バイトだけを送る。
- 9953 の `id` と `sendRequest.senderId` は同じ `od.E()` を使用する（`P2pChannelStateMachine` 629、2704 行、`nw2.h` 1172–1174 行）。仮想試験では末尾 LF を含むケースも使える。受信側 `RecvSession`（1408–1426、2198–2202 行）は `senderId` を送信者参照に使う。実機での一致必須条件は未確認。これらの自己申告 ID を認証に用いない。
- 純正 `nw2.h` の `sendRequest.id` は別の引数で、サムネイルと本体の取得に使う。9953 の `id` と同じ値に揃える必要は確認できない。

## 再確認の目印

行番号は JADX 1.5.7 の `-r -j 4` 出力。APK 全体で 68 件の変換エラーがあったため、主要な分岐は Android SDK build-tools 36.1.0 の `dexdump -d` でも照合した。次は当該 APK から取り出した各 DEX 内のオフセット。

| DEX | 目印 |
| --- | --- |
| `classes2.dex` | `0x3686b4` 接続設定、`0x334cf4` GO と SoftAP の区別、`0x3551ca` magiclinkConnect、`0x3536f0` 実 GO アドレス、`0x32c93e` 宛先 IP 設定 |
| `classes3.dex` | `0x198770` 広告データの分割、`0x1df298` メーカーと機能ビット、`0x1ded54` 初回の端末登録、`0x1adab2` Base64 のフラグ、`0x1fdc76` senderId の取得 |
