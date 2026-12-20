# anDrop と各社の近距離共有

続報の[発見後の接続とファイル転送](post-discovery.md)に、4 標本の接続情報、速度測定の応答待ち、ZIP 内の名前の違いと再現試験をまとめた。

2026-12-14 JST。[K90 の報告と前回の実験](xiaomi-union.md)の続報。Android の共有関連 APK 18 点、Mac 用「小米互联服务」、各社の公開情報を比較した。APK の版、出典、SHA-256、署名と DEX の検出結果は[標本一覧](union-apk-evidence.json)に記録した。第三者公開 ROM の一部や開発版も含む。署名の一致だけでは市販機の搭載版や有効な機能を確定できない。

**今回直したのは Bluetooth 検出の診断分類。** 6 社分の模擬広告でデータが揃っても部分受信と記録される問題を再現し、修正した。新規のファイル送受信対応、公開版の更新、K90 の原因確定はいずれも未達。既存の [OPPO 2 機種と Huawei Pura 70 の実機記録](../../docs/compatibility.en.md)は今回の仮想試験と分けて扱う。

## どこで相互運用が止まるか

| 標本 | Android 間の発見と接続 | Mac との接点と限界 |
| --- | --- | --- |
| 小米互传 5.5.0 と Mac 4.0.0 (524) | 通常は Union と Wi-Fi Direct | Mac 向けには Lyra の LAN 経路がある。両側とも専用 SDK のチャネルを使用。K90 の搭載版は不明 |
| vivo PD2224、V2219、海外 iQOO I2501i | 独自 BLE と Union の 2 系統。Union から Wi-Fi Direct | 3 版とも Union 受信時にサービスデータが 2 件必要。[vivo 办公套件](https://pc.vivo.com.cn/suite) と [iQOO Office Kit](https://www.iqoo.com/en/products/iQOO-15) は別の選択肢 |
| 荣耀 HNBKQ Android 16・17 | HnNearby の Union と Wi-Fi Direct。旧 HNBRC-M1 の調査版は FE35 | PC 向けに同一 LAN の探索処理あり。既存 Huawei 経路とはポートもパスも違う。[荣耀互联](https://www.honor.com/cn/tech/connect/) の利用条件は機種による |
| OPPO Find X9 Pro の OShare 17.2.36 | Union のほか、自社向けと Apple 向けの分岐がある | OnePlus 用 8181 が有望。realme 用も分岐あり。各社の実機での受信サービス、転送可否は未確認 |
| 魅族 21、nubia NX769J、Lenovo TB128FU | 3 点とも Union、Wi-Fi Direct 関連処理、WebSocket がある | 当該経路から既存 LAN の anDrop に移る処理を確認できなかった。Lenovo TB522FU の同名パッケージは実装が異なる |
| Samsung 中国向け | [S互传の公式説明](https://www.samsung.com.cn/apps/quick-share/)に互传联盟の記載あり | 公開資料と他社の表示用コードまで。海外版 Quick Share、実機の広告、Mac 互換は未検証 |

anDrop の従来経路は Mac 送信時に 3333 の受信ロール、待ち受け時に 8881 などを使用し、9897・9898・9896 で既存 LAN を交渉する。以下の Union は Bluetooth 標準の短縮 UUID 3331 とは異なる `00003331-0000-1000-8000-008123456789` を指す。典型的には 9955 配下の 9954 が状態読取、9953 が接続情報の受け渡し。上位に WebSocket や sendRequest があっても、相手の発見とネットワーク接続が先に必要になる。

[Apple の公開広告 API](https://developer.apple.com/documentation/corebluetooth/cbperipheralmanager/startadvertising(_:))で指定できるのはローカル名とサービス UUID。vivo と荣耀のパーサーが求める 2 件のサービスデータをこの API で広告する方法は確認できなかった。Mac がスマホを受信できる方向と、スマホから Mac が見える方向は独立している。

## 小米の Mac 用 LAN 転送

[公式手順](https://hyperos.mi.com/continuity/abilities/ab0016)のファイル共有は両端の Bluetooth と同一 LAN、Mac の「小米互联服务」を使用する。手元の署名検証済み Mac アプリは起動せず、Android の第三者配布 APK と静的に照合した。以下の順で、通常の共有一覧から LAN に進む分岐を確認した。

1. Android の MiShareService.q0 では AirDrop、Lyra、Union OneTap、通常 Union を分ける。p113u1/H と ContinuityServiceManagerConnector が外部システムサービス com.xiaomi.mi_connect_service を使用する。同一アカウントの miLyraShare と、公開条件を満たした場合の NetBus ID 00270525 の探索がある。Mac の HyperConnectTransferMgr にも同じ ID があり、媒体の定数は広告が BLE_APPLE と mDNS、探索が BLE と mDNS に対応する。SDK に `_lyra-mdns._udp.local` の文字列がある。実際の LAN パケットは未観測。
2. Android の p021d2/AbstractC0840i、J1/C0264s では Apple 宛てパッケージが com.xiaomi.hyperConnect。BLE 系だけで発見した場合に基本チャネルと P2P、mDNS を含む場合に WLAN 128 を選ぶ。Mac の beginTransfer はネットワーク由来の候補で 128 または 65536、それ以外では mDNS のビット 4 を確認し、WifiLan または BLE を選ぶ。BLE の後に P2P へ進む分岐もある。
3. Android の K1/q と Mac の createWifiChannel で、基本接続と転送に miShareBasic、miLyraShareTransfer を使い分ける。FileSendProtocol は protobuf の要求・応答・完了などを扱い、実体は Packet.fromFileStream または Packet::FromFile。ファイル名と IP だけでチャネルが確立する証拠は得られなかった。
4. Mac の画面から sendFileTransfer、Electron、hyperconnect_addon.node、HCTransferServiceImpl に進む。相手の deviceId、位置情報権限の確認、承認処理がある。今回確認した共有拡張や URL 処理から、外部アプリが任意のファイルを引き渡せる公開 API は特定できなかった。自動引き渡しや非公開 SDK の組み込みは行っていない。

例外もある。p118v1/C1235c の通常 Union は GATT・Wi-Fi Direct・MIOV_HTTP、旧 PC は Wi-Fi AP。NFC OneTap は少なくとも片側が P2P を利用できず、アクセスポイント情報と IP・マスク等の条件が合う場合に種別 3 の LAN を使える。nfc/g、p128x1/b の DEX、p123w1/o0、p138z1/h に WSS の tapSendRequest とダウンロード処理がある。通常の 3331 から NFC 交換なしでこの分岐に入れる根拠はない。

Mac 版の SHA-256 は HyperConnectSDK が `40bc90f867b8f2a6ddb4f60ab24b9227ac6b0497720fdbe8ee26ab83c817aaf6`、micontinuity_sdk が `fce84d12b2b8507a73d0a6966d41677781b7a455821465af37cd26ce68c4d12f`、miexpress が `660431606532e907a66694ee59af4b7e833f3f85a67b2c1214b7348253e6af98`。

## 他社で確認できた実装

### vivo と iQOO

[中国版 EasyShare](https://es.vivo.com.cn/view?type=download) 7.4.2.14 の ff.g.w は別のシステムアプリ com.vivo.share に接続する。ff.g.C の一部の公開範囲判定にはサービス版 6 以上と ROM 条件がある。このため EasyShare 単体の確認では足りない。VivoShare 3 版は公式 EasyShare と署名証明書が一致した。PD2224 は古い国内版、V2219 は海外版、I2501i は海外試験版。中国の最新製品版を代表しない。

BluetoothLeService の探索対象に独自 UUID 98ea3c4b-8100-40a3-ada7-f19e7593e1ed と Union がある。DeviceCache.q、DeviceCache.o、ble.b.j/k はサービスデータが 2 件揃ったときに ID と名前を取り出す。送信時は 16 文字を 6 と 10 に分割。後半に名前 16 バイトと末尾 1 が続く。I2501i の n2.a.a は海外 iQOO を 21、海外 JOVI を 22、他を 20 とする。ShareLinkService.onSenderInfoReceived から connectGroupOwner に進み、送信者は WifiP2pGroup 情報を writeSenderInfo に渡す。I2501i の WebSocketRouterController、WebSocketServer、AsyncService に上位の交渉処理がある。

### 荣耀

[HNBKQ Android 16](https://gitlab.com/Van-Firmware-Dumps/honor/HNBKQ_46726/-/tree/abc3cd65497979bc6f80e41e76348e27c6bae30f) と [17](https://gitlab.com/Van-Firmware-Dumps/honor/HNBKQ_21894/-/tree/d0cebd5919fd69df85e2ab8f5edbadc789d43ed4) は開発用イメージ。7 APK の署名証明書が一致。別署名の HnCrossDeviceServiceShare は判断から除外した。Android 17 では HonorShare 17.0.0.24 から HnNearby 16.0.0.21 へ処理が渡る。

- MTAShareAdvertiser.U/W/Y/a0 は 028c または 038c、応答は 0000・0400・0500 のいずれか。合計 6 と 27 バイトで低位は 140。h2 と kx0 が 2 件を判定する。このパーサーは自社値 140 を除外する。模擬広告が本物の荣耀の送信画面に出るとは限らない。ye、ze と P2pChannelStateMachine から GATT、Wi-Fi Direct、HTTPS に進む。
- Android 17 の defpackage/yo、16 の aj は Wi-Fi 上で CoAP の UDP 5700、GET `/share_discover`、応答コード 69 を扱う。kx0 と HonorShare の O0/e は PC 用 TLV で 7 を Apple、6 を Windows とする。DTCP/session/SendSession は WLAN 単独のときチャネル 8 で DTCP:Cmd を開く。公式 Mac アプリ自体と実際のパケットは未検証。anDrop の Huawei 用 UDP 5684、POST `/device_discover` との相互運用を裏付ける証拠はない。
- 旧 HnNearby 13 の FE35 は別の観測点。DFile の搭載だけでは既存 LAN 転送を保証できない。[MagicOS 10 の公式案内](https://www.honor.com/cn/support/content/zh-cn15886296/)で対象の機能は同じアカウント、同一 LAN、Bluetooth を使用する。

### OPPO、OnePlus、realme

OShare の k9/b.i、ble/impl/b、NfcIosServer で、3334 の名前に続く広告を切り替える。OnePlus なら 8181、他の特定の iOS NFC モードなら 8182、通常は 3333。受信を示唆する役割は r または sr。自分自身のスキャンフィルターには 8181・8182 がなく、広告と受信の対応は対称とは限らない。ble/impl/w の 9999 配下に Apple 系の特性もあるが、各実機で LAN 提案を受諾するかは未確認。Union の 9953 からは OShareServer の mHttpP2pClient に進む。[OnePlus](https://www.oneplus.com/global/oxygenos16) と [realme](https://www.realme.com/my/realme-ui-7) が案内する Mac 連携ソフトにも機種・地域差がある。

### 魅族、nubia、Lenovo

- MzShare 5.0.42 の d3/e と q3/g は 0332 と 0100、6 と 27 バイト。LinkSenderService.createGroup、LinkReceiverService の connect、httpServer/TransferFrame の交渉を確認。
- NX769J の ZTEShare 14 は service_data_uuid リソースが 0042。BleAdvertiserService.chooseWifiBand が上位側のフラグを変更し、低位 66 を維持する。応答は 0034。WifiP2pCtrl に connect と createGroup、WebService に転送交渉がある。
- ZuiFileTransfer 15.0.0811 の transferleague/Contact、BleAdvertise、LeagueGattClient、WifiDirectManager に 0164 と 0703、GATT と Wi-Fi Direct 処理がある。後半の先頭 10 バイトには識別子の冒頭を再利用する。検証アプリでは全モードで架空の値のみ使う。別端末の 15.0.1016 は同じパッケージと証明書だが当該 DEX 文字列・実装を確認できなかった。別アプリや機種全体の可否は不明。

## 再現試験

専用の Android 17 仮想端末で [BLE Lab 0.4](union-android/README.md) を起動した。画面の 8 ボタンを順番に試し、各回で仮想 Bluetooth 経由の [union_netsim.py](union_netsim.py) から本体の classify_union_advertisement を呼び出した。BLE Lab の GATT 応答は全形式で共通。16 回とも広告 6 + 27 バイト、末尾 1、9955、9953 の存在、9954 の読取と状態 0 を確認。新しい実機の通信、Mac の実電波、Wi-Fi Direct、ファイル転送を試す実験ではない。

| ボタン | 低位値（十進） | 修正前 | 修正後 |
| --- | ---: | --- | --- |
| Xiaomi | 30 | xiaomi | xiaomi |
| vivo | 20 | partial | full |
| iQOO | 21 | partial | full |
| HONOR | 140 | partial | full |
| Meizu | 50 | partial | full |
| nubia | 66 | partial | full |
| Lenovo | 100 | partial | full |
| CatShare | 255 | full | full |

本体は同じ観測で 6 と 27 バイトが各 1 件、末尾 1 なら構造が揃ったと記録する。小米型と CatShare 型は引き続き 2 バイトの繰り返しを要求する。分割された別々の観測を結合しない。送信先や信頼リストには追加しない。

[BLE Check 0.3](union-mac/README.md) は小米の p068l1/a.g と OShare の ble/impl/o、utils/h2 の表示処理を参考に、15 系統を区別する。十進で OPPO 10–19（11 は realme）、vivo 20–29、小米 30–39（32 は Black Shark）、OnePlus 41–45、魅族 50–59、nubia 60–69、Samsung 70–75、ZTE 80–89、Smartisan 90–95、Lenovo 100–109、Motorola 110–119、NIO 120–129、荣耀 140–149。これは端末の自己申告に基づくヒント。実装確認済み機種数や対応メーカー数を表さない。

### OPPO 上の模擬広告で候補が 0 件の場合

BLE Check 0.3 で vivo 型・HONOR 型とも通常スキャン 20 秒、候補 0、未接続という報告があった。どちらも BLE Lab 0.4 では応答キー 0000。候補の追加に必要な 3331 の有無は、データの長さ、繰り返し、ブランド判定より先に検査される。完全な組の照合失敗だけでは、候補が空であることを説明できない。Android の広告開始結果と Mac へのコールバックの有無はこの報告からは不明。

BLE Lab 0.5 の Compare と BLE Check 0.4 の Compare Lab を順に開始する。3 形式 × 2 キーを回し、サービス指定の有無で 20 秒ずつ比較する。比較モードは接続しない。Android 17 の仮想端末と Bumble では 6 種類を受信し、各組でキー以外のデータ一致を確認。Mac 上の CBUUID を使ったオフライン入力でも 6 種類を識別。物理 OPPO と Mac 間の比較結果は未取得。

### 手元の OPPO で個別に追試する

1. 以前のテスト状態を記録し、組み込みの OPPO シェアを一時的に止める。BLE Lab 0.4 で vivo か HONOR を選ぶ。起動直後は未送信。120 秒で自動停止する。
2. Mac の BLE Check 0.3 で通常の 20 秒スキャンを行う。FE35 は旧版の別試験用。anDropLab の行で、vivo または honor、pairedLengthsInOneCallback と sawRevisionOnePair と labAdvertisement が true、matchingPairInOneCallback が false が期待値。明確に自分の模擬端末と分かる場合だけ読み取りを試す。書き込み、ファイル送信はしない。
3. Stop を押し、必要なら別のボタンで繰り返す。最後に元の OPPO シェア設定に戻す。実機の標準共有を調べるときは BLE Lab を停止する。本人が確認できる端末に限り、共有オフとオンを比較する。匿名 JSON に名前、アドレス、鍵、生データは含めない。

### 実機入手時の優先順

- K90 は BLE Lab を入れず、標準の「小米互传」を全員に公開できる状態で 20 秒、共有シートを開いてもう 20 秒観測する。3331 と 3333 のどちらが出たかを記録する。Mac の「小米互联服务」を使った同一 LAN での対照試験は分ける。
- OnePlus は 8181 の役割が r または sr か、同じ端末に 9999 と Apple 系の特性があるかが次の判断材料。BLE Check 0.3 で確認できるのは前者まで。8182 は NFC 連携を通常受信から区別するための観測対象。
- 荣耀は公式 Mac 版の共有を開いたときの PC 向け探索と、Android 間の公開を別々に比較する。vivo も Office Kit と標準共有を分ける。いずれも利用者の承認、転送完了、保存ファイルのハッシュ一致まで確認して初めて対応判断ができる。

### APK の再照合

公開ダンプからは必要な APK のみ取得した。署名は Android SDK の apksigner、パッケージは aapt、処理は JADX と一部 DEX 命令で確認した。JADX に部分的な復元エラーがあり、全分岐の復元は保証できない。APK や展開済みソースは同梱しない。

`python3 scripts/research/union_apk_facts.py /path/to/sample.apk` はネットワークを使わず SHA-256、DEX 数、指定した ASCII 文字列の大文字小文字を区別しない完全一致を返す。短い UUID 表記は標準ベースの完全 UUID を指す。文字列の存在だけでは処理の実行を証明できず、不在でも他モジュール・ネイティブ実装・動的生成は除外できない。例えば ZTEShare の versionNegotiation は長い文字列の一部に現れるため完全一致の一覧には出ない。

### 2026-12-14 の実機比較で広告の配信が 0 件だった場合

OPPO の BLE Lab 0.5 は 6 行とも OK が 1 以上、Errors が 0 との報告。Mac の BLE Check 0.4 は 40 秒完了、両区間で anyCallback=false。比較モードは candidates を空にし、check を idle に保つ仕様なので、判断には comparison を使う。

- macOS の bluetoothd は 07:36:08〜07:36:48 JST に 2 件の探索要求を受け、どちらも広告の配信数を 0 と記録した。名前・キー・メーカーの照合より手前で止まっている。この結果では 0000 と FFFF の差を判定できない。
- 同日 00:15〜00:18 の旧版は 153、33、96 件の配信と active、FG:1 が記録された。今回の 0.3、0.4 は FG:0。07:33 に anDrop 本体の別セッションは 3333 の条件で 50 件の配信があった。時刻、アプリ、周囲の広告条件が違うため、原因の確定や同一端末の証明には使えない。
- 手元の Mac だけで再試験した 0.5 は、前半を当初の 3331 + 3333、後半を新規のマネージャーでフィルターなしにした。両区間でアプリ開始時の isActive は false、途中で true。毎秒の isScanning は true で、両区間とも配信 0。スマホの広告とは同期していない。
- BLE Check 0.5.1 は比較の前後半とも、AppKit の isActive を 150 ms 間隔で 3 回連続確認してから探索する。システムログ上の FG との関係は未確定。待機中はウィンドウを手前に出す。スマホを Compare にしてから、この Mac 側のウィンドウをクリックして 40 秒間前面に保ち、比較結果の appActiveAtStart、sawScanning、anyCallback を順に確認する。

### Mac での受信を確認した経路

同日の BLE Check 0.5.1 は両方の区間で appActiveAtStart、appActiveDuringScan、sawScanning が true、sawStopped と anyCallback が false。07:48:10〜07:48:52 JST に bluetoothd の該当 2 セッションでも配信 0 を確認した。アプリのアクティブ化だけでは解消しなかった。

同じ Mac で [観測スクリプト](union_lab_observer.py)から anDrop の Sources/discovery.py の LiveScannerCoreBluetooth と Sources/peer_metadata.py の classify_union_advertisement を直接使用。OPPO 上の BLE Lab 0.5 で Compare を選び、サービス指定なしと 3333・Union 指定の順に各 20 秒観測した。開始前から走っていた試験を除き、開始連絡後と単独再試験の両方で全 6 組が同一コールバックで届いた。

| OPPO の模擬形式 | 応答 0000 | 応答 FFFF |
| --- | --- | --- |
| 小米 | xiaomi | xiaomi |
| vivo | full | full |
| HONOR | full | full |

この Mac では FG:0 でも Python のセッションには配信があった。この値やキー 0000 だけで 0 件の原因を説明できない。Swift 診断版で本体と同じ順に既定のスキャン開始、重複受信の有効化を試したが、フィルターなしで配信 0 のままだったため、この試作変更は採用していない。anDrop のアプリ画面、ファイルの送受信、K90・vivo・HONOR の標準共有機能はこの試験の対象外。

再現は Bluetooth 利用を許可済みの macOS 上で、OPPO の Compare 開始後にリポジトリ直下で次を実行する。

```sh
.venv/bin/python scripts/research/union_lab_observer.py
```

サービス指定なしでは周辺の他の機器の広告も処理される。表示は有無・固定の形式名・分類だけ。接続やファイルへの記録は行わない。標準共有の個体識別や信用判定には使用しない。

### 2026-12-14　OPPO 実機へのテスト転送

[Transfer Lab 0.1](union-android/transfer/README.md) を別アプリとして作成。Mac の [専用送信処理](union_lan_lab.py)で、本体の LiveScannerCoreBluetooth、広告分類、ZIP 作成、配信処理を使用。スマホ上の標準共有はこのファイルを受信していない。既存の anDrop.app や標準の Wi-Fi Direct の送受信試験は含まない。

- 最初の Terminal 起動では PermissionError が返った。別の許可済み実行元でローカル入力画面を使用。初回接続では 9955 が複数あり、Bleak の UUID 単独指定で例外が発生した。サービスの順序に依存せず、同じサービス内の読取専用 9954、書込専用 9953、専用応答を照合し、1 件に確定した場合のみ進むように修正した。もう 1 件の提供元は特定していない。
- OPPO で Xiaomi、vivo、HONOR の順に操作を案内し、実機試験 3 回でそれぞれ 9955 が 2 件、該当 1 件、9953 の書き込み成功、受信要求、保存照合後の完了応答を確認。実行時ログには各回の広告形式名を記録していなかったため、操作順と実測を区別する。今後の送信ログには照合した形式名を表示する。
- 同一 LAN 上の TLS、WebSocket、承認、ZIP、アプリ内保存を使用。固定ファイル anDropFixture.txt は 13 バイト。SHA-256 は dfc935044cbbecf8aad83eb9391e7d0be7fda9dc7dd51b34185b5a9e1246b193。実機では Android の再読込・一致時だけ返す成功応答を Mac で観測した。実機のファイルを ADB で直接取得していない。
- Android 17 仮想端末では初回の保存後に TLS の切断処理がメインスレッドで例外を起こした。修正後は 3 形式とも最終画面と保存内容を直接確認した。拒否、コード違いでは未保存。仮想 BLE の MTU を 185 に抑えた再試験も同じ結果。別の CatShare 仮想端末用アプリでも、共有サーバー処理の変更後に承認と拒否を再確認した。
- 端末名や 9955 の重複から、K90 の広告や通信障害は推定できない。専用アプリの認証付き LAN 引き渡しを標準の 9953 が解釈する根拠はない。標準共有の対応判断には各社の実装が受け付けるネットワーク経路と実機の確認が残る。

使用した APK の SHA-256 は d4639fab24d02a332f5f7fddd872b411744588efc9971481bfff68ce68de05e5。BLE Lab 0.5 の書込拒否と本体の送信先制限を維持した。
