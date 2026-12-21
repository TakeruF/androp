# HarmonyOS 4.2 の華為共有、接続制御と転送

2026-12-19 JST、anDrop Beta 1.4.0（14029）。対象は[中国向け Pura 70 Pro / Pro+ の HBN 104.2.0.185](README.md)。4.2 より古い全機種に共通するとは限らない。

**実機での初回認証は未実装。** アプリは通常の待受と送信画面で LAN の応答と接続制御を識別し、条件がそろうと CoAP の受領応答を要求する。認証後のコードは試験用セッションと隔離した Android 内の純正 DMsg1 / DFile を使って検証した。実機と Mac が同一 LAN 上でこのセッションを確立する部分はまだつながっていない。

## 共有先を選んだ後の流れ

下表は上記 SYSTEM の静的調査。行番号は [README の手順](README.md#追試)で展開した smali、アドレスはこの版の ARM64 共有ライブラリを参照する。

| 段階 | 根拠と判断 |
|---|---|
| 接続要求 | HwNearby の `com/huawei/nearby/j/g` 1984–1996 から `HwConnection.connectDevice`。相手の deviceId とモジュール `com.huawei.android.instantshare+hwshare` を使う。HwConnection 981–987、Hicom の `ConnService$ConnServiceImpl` 603–653、760–763、`ConnService` 2941–2978、`NearFieldManager` 8478–8484、8811 へ進む。 |
| セッション | `libnf_onehop.so` 0x3ecd8 でモジュール登録を確認し、0x3ef9c で ConnectDeviceInner。0x38840 に既存接続の確認、0x38964 に OnehopSecureManager::EstablishConnection がある。新しい相手にいきなり StartServer を送る根拠はない。 |
| 制御 | 同ライブラリ 0x3b974–0x3b9b0、0x37c10–0x37c48。外側は宛先 rev、文字列 payload、必要に応じて iv。0x2c704–0x2c7f4 の DMsgServer 宛 StartServer は dmsgVersion 1 と接続先 IPv4 を含む。 |
| 待受 | 0x30ccc の StartListening が成功した後に 0x30cec の SendStartServerOkMsg。0x31230–0x31298 と 0x31354 は DMsgClient 宛 StartServerOK と port。0x3bf14 の候補は 63300–63427。0x2a45c–0x2a488 で読む。ここで決まるのは DMsg の接続先。 |
| 承認と本体 | HwNearby の `j/c` 38–147、`j/h` 594–706 の acceptConnect と、一覧を見てからの HuaweiShare の `service/h` 91–128、`common/d` 3783–3824 は別段階。[DTCP 901 の調査](dtcp.md)に一覧、確認、完了条件を記載。 |

### 初回接続で確認できる API の範囲

HBN の `HwNearby/com/huawei/nearby/j/g.smali` 1984–1996 は `HwConnection.connectDevice` を呼ぶ。`native/HwConnection.java` 459–466 の戻り値 0 は引数検査後に `putMessage` を呼んだことを示すだけで、接続完了ではない。同 629–644 ではサービス不在時のキュー投入が失敗する場合もあり、0 は投入成功の保証でもない。後続の `handleConnect` は同 973–987 でサービスの `connect` を呼び、同 1338–1352 は初期化と状態更新のコールバックを転送する。`HwNearby/com/huawei/nearby/j/c.smali` 38–147 では初期化通知のモジュールと状態を確認して `acceptConnect` を呼ぶ。これはファイルごとのユーザー承認と別である。

これらは端末側の静的な呼び出し箇所であり、初回本人確認における両端の完全な API 順序や、Mac から呼べる対向 API の証明ではない。`HwConnection` は Android の `Context` と `CommunicationManager` の Binder サービスに依存する（同 Java 337–355、699–706）。抽出済み Java だけでは macOS 用 SDK にならない。公開 DSoftBus の README は接続前の端末バインドと権限を必要とし、t2stack の README は発見・転送 API を説明するが、どちらも HBN の純正共有画面に接続する macOS の初回認証手順を示していない。

`git grep -n 'Negotiation(' 56e79fd -- Sources scripts/research/huawei42 tests/test_huawei_onehop.py` では `Sources` に呼び出し元はなく、試験ドライバーとモック試験だけが見つかる。認証済みセッションを実際に提供できる正規インターフェースが確認できるまでは、到着通知や `connectDevice` の戻り値を本人確認の成功として扱えない。

[Huawei の公開 Share Engine](https://developer.huawei.com/consumer/cn/share-kit/) は Android、Linux、Windows の統合と Bluetooth での発見・認証、P2P Wi-Fi による転送を案内する。[OneHop Kit の Linux 例](https://developer.huawei.com/consumer/en/codelab/onehopkit-device-linux/) は NFC と P2P を使う。今回の macOS から既存の LAN で純正アプリと初回セッションを作れる公開インターフェースは、調べた資料では確認できなかった。端末認証を代替する仕組み、Wi-Fi を切り替える操作、QR、スマホへの追加インストールはアプリに入れていない。

### 第三者製 PC 向け Share Engine と macOS

EMUI 10.1 以上を対象とする Windows 向けの公式例では、PC が専用の `SharekitServer.exe` を起動する。PC からは `SearchDevice`、`SendByHwShare` の順に進み、スマホの純正画面で受信を承認する。逆方向はスマホの純正共有画面で PC を選択し、PC 側で承認する。例の手順にスマホへのアプリ追加、QR、同一アカウントへのログイン、事前の Bluetooth ペアリングは出てこない。初対面での本人確認の画面や、ペアリングの保存と再利用の条件はこの例から確定できない。[Huawei Windows Codelab](https://developer.huawei.com/consumer/cn/codelab/ShareKit-Windows/)

Linux では `StartShareService` と `TransFile` が機器の発見からファイル送信までの入口になる。受信側は SDK のプレビュー通知後に利用者の判断を待ち、`ConfirmRecvFile` または `RefuseRecvFile` を呼べる。公開デモは入力を促す表示の直後に無条件で承認するため、毎回の承認を確認する試験にはそのまま使えない。ソースを公開したリポジトリには別配布の `libsharekit.so` がなく、Linux 版には BlueZ と `wpa_supplicant` の P2P 対応が必要。公開された Bluetooth ドライバー例は広告とスキャン応答のデータを指定するが、macOS の `CBPeripheralManager.startAdvertising` が受け付けるのはローカル名とサービス UUID だけ。Apple の `includePeerToPeer` は Apple のピア間 Wi-Fi を有効にする。[Huawei Linux Codelab](https://developer.huawei.com/consumer/en/codelab/ShareEngine-Linux/)・[受信 API](https://developer.huawei.com/consumer/en/doc/connectivity-guides/client-dev-receiving-linux-0000001051385451/)・[Linux 受信デモ](https://github.com/huaweicodelabs/ShareEngine/blob/a9a083f53aa0dad2947a4eda77c7c373e10a89df/Linux-en/sharekitdrx.c#L42-L52)・[Apple Core Bluetooth](https://developer.apple.com/library/archive/documentation/NetworkingInternetWeb/Conceptual/CoreBluetooth_concepts/PerformingCommonPeripheralRoleTasks/PerformingCommonPeripheralRoleTasks.html)・[Apple TN3151](https://developer.apple.com/documentation/Technotes/tn3151-choosing-the-right-networking-api)

Huawei が中国向けに案内する純正共有画面と Mac の「鸿蒙星河互联」の組み合わせは、スマホ側が HarmonyOS 6.0.0.112 以上。HBN 104.2.0.185 と macOS を対象にした公式 SDK、公開された接続・本人確認の入口、または両端で初回の本人確認と各転送の受取承認を観察した記録が、実装判断に必要となる。[Huawei の Apple 機器向け互換表](https://consumer.huawei.com/cn/support/content/zh-cn16118577/)

## アプリが扱う範囲

- [huawei_runtime.py](../../../Sources/huawei_runtime.py) と [huawei_onehop.py](../../../Sources/huawei_onehop.py) は、ベータで「全員」公開中、待受が有効で、スリープ中・転送中でないときに処理する。同じ LAN の送信元、共有の形式、直近の探索時の端末識別子と送信元が一致するかを調べる。探索情報は信頼済み端末の登録には使わない。ポートのない直接応答は現在の探索でのみヒントを表示し、送信先や TCP の許可条件にしない。
- `libnstackx_ctrl.so` 0xe9bc–0xeb08、0xf414–0xf4b8、0xf500、0x159b4 と [公開 C 実装](https://github.com/openharmony/communication_t2stack/blob/31448e0839d111ff99213c7de15aea6622e7c300/nstackx_ctrl/core/coap_discover/coap_discover.c#L513-L652)を照合した。UDP 5684 で自分宛ての CON POST、Uri-Host、Uri-Path `service_msg` を確認。先頭に自身を含む 16 ビット総長。後は種別、16 ビット長、値の順で 3 個。長さはビッグエンディアン。1 はモジュール、2 は発信者の deviceId で末尾 NUL 込み上限 64、96 バイト。3 は 1–512 バイトのバイナリ。CoAP 2.01 は配送への応答に限る。
- `Negotiation` は認証済みの接続を持つ呼び出し元に限定し、開始後 15 秒以内の同じ接続で 1 回だけ処理する。これは anDrop 側の制限。保護された内容はアプリの LAN 処理で解釈しない。認証済みの提供元が存在しないので実機向けにこの関数を呼び出していない。
- [huawei_dtcp.py](../../../Sources/huawei_dtcp.py) の `send_901` と `receive_901` は同じ認証済み接続に結び付いた Cmd / Data、DFile の送受信処理を受け取る。通常の 901 同士の一括送信 1 回、既定ポート 63127 に限る。確認後に待受、転送へ進む。受信完了には実ファイルの検証と DfileFinishOk の両方が必要。実機の能力交渉、動的ポート、別バージョンとの組み合わせは試験対象外。

### 診断の読み方

| ログ | 意味 |
|---|---|
| huawei_summary_no_port / huawei_service_msg_seen | ポートなしの探索応答形式、または制御パスを観測。本人確認は未完了。 |
| huawei_onehop_invalid / other | 対象形式で読めなかった、または他モジュール・他の宛先。 |
| huawei_onehop_mainctrl | 共有モジュール宛ての MainCtrl 通知が、現在の探索記録と一致した。 |
| huawei_onehop_mainctrl_no_route | 照合できる探索記録がない。未観測、期限切れ、記録上限などが考えられる。 |
| huawei_onehop_mainctrl_id_mismatch | 送信元に対応する記録はあるが、通知の端末 ID と一致しない。 |
| huawei_onehop_mainctrl_conflict | 同じ送信元で複数の端末 ID を検出したため、現在は照合を保留している。 |
| huawei_onehop_unmatched / repeated / limited | 最近の探索と一致しない、同じ送信元とメッセージ ID の再送、または処理上限に到達。 |
| huawei_onehop_protected / start / reply | 保護された内容、または StartServer / StartServerOK 形式を観測。認証や転送の成否は示さない。 |
| huawei_onehop_receipt | エンジンが Swift 側に受領応答を依頼した。相手への到達は未確認。 |

追加した診断は固定コードだけを保存する。IP、端末 ID、制御の中身、ファイル名をこれらのコードに含めない。

### ベータ 14042 の通知の宛先

[宛先の回帰試験](../../../tests/test_huawei_onehop_destination.py)では、CoAP の `Uri-Host` が Mac を指し、実際の UDP 宛先がブロードキャストの通知を先に渡した。14041 では一部の制御通知に受領応答を返し、同じ番号で続く Mac 宛ての個別通知を重複として扱った。合成入力での再現であり、4.2 実機からこの順番で届くかは未確認。

14042 は OS から UDP 宛先を取得できたとき、選択中の Mac の IPv4 アドレスと一致する通知だけを処理する。先行するブロードキャストには応答せず、後続の個別通知に一度だけ応答した。旧版の受信処理で宛先情報がない場合は従来の判定を維持する。`Uri-Host` がない通知は観測だけにとどめる。受領応答は端末の認証やファイルの受取承認には使わない。

公開 T2Stack の探索とサービス通知を別々に生成した試験では、両方に同じ登録 ID を与えると送信元の照合に成功した。別 ID、ID 内の JSON の空白だけが異なる場合、再探索なしで 10 秒経過した場合は一致しなかった。実機で登録 ID が維持されるかは未確認。

### ベータ 14041 の選択後の通知

[公開 C 実装との比較試験](../../../tests/test_huawei_onehop_wire.py)で、探索直後の合成通知を nStackX の `CoapSendServiceMsg` から作り、Mac の受信処理に渡した。[試験用アダプター](reference/service_wire.c)はソケットを開かず、送信前のデータを公開 Mini コーデックで直列化する。宛先ポートは試験条件の 5684 に固定している。実機の初回パケットは未取得。

合成 DMsg の受領応答は公開 C 側とバイト単位で一致した。MainCtrl では公開 C 側の汎用コールバックへの配送後に 2.01 が返る。Mac は上の照合結果を記録するところまでで、正規の接続サービスへの引き渡しや受領応答を行わない。いずれの通知も、利用者の受取承認には使わない。

[照合期限の試験](../../../tests/test_huawei_hbn_selection.py)で、スマホからの新しい探索がなければ 10 秒で記録が失効した。Mac 側だけの広告や同じ要求の複製では期限が延びない。別の端末 ID から Mac 宛ての新しい応答が届いた場合も、元の期限まで旧 ID での照合を停止する。遅れて届いた古い応答を初めて観測した場合にも、一時的に照合が止まり得る。

## 統合試験

[Mac の試験ドライバー](combined/transfer.py) が anDrop の送信・受信両方を実行した。[試験接続](control_trial.py)には一時証明書を使った相互 TLS を使い、制御の外枠は固定版の [C コード](reference/service_msg.py) と両方向で比較した。TLS は試験のためのもので、Huawei の初回認証や無線の実測を示さない。

Android API 36 ゲストの外部経路を停止し、[非 root の試験プログラム](combined/probe.c)内で純正 DMsg1 を 63300、DFile を 63127 に設定した。ネイティブの接続は両端ともゲスト内のループバック。Mac 側の 2 本の論理ストリームを試験ドライバーが 1 本の DMsg に順に通し、純正の受信コールバックから返ったバイトだけを次の処理に渡す。実機でのチャネル割り当てや純正 DTCP パーサは未検証。初回認証で決まるセッション情報には毎回ゲスト内の試験用乱数を使う。

| 条件 | DMsg の受信照合 | DFile |
|---|---:|---|
| 受信拒否 | 9 件 | 起動なし |
| 13 バイトの要求に空き 12 バイト | 9 件 | 起動なし |
| 13 バイトを許可 | 11 件 | 送受信完了、Mac で読み戻して一致 |

受信内容は固定の `anDropFixture`。SHA-256 は `dfc935044cbbecf8aad83eb9391e7d0be7fda9dc7dd51b34185b5a9e1246b193`。ログは `build/rom-huawei-42/combined-14029.log`。[DMsg 単独の 5 往復](dmsg/README.md)と [DFile 単独の往復](dfile/README.md)も別々に実行した。

### 再現手順

[抽出手順](README.md#追試)の 18 ファイルは ZIP から再抽出して一致し、さらに DFile の追加依存 12 本を検証済み SYSTEM から取り出した。現行の抽出スクリプトは全 30 ファイルのハッシュを固定する。公開 C 実装は `build/huawei-research/communication_t2stack` にコミット `31448e0839d111ff99213c7de15aea6622e7c300` を配置する。使い捨てゲストの要件は [DFile の手順](dfile/README.md)を参照。

```sh
base=build/rom-huawei-42
mkdir -p "$base/dmsg" "$base/dfile/libs"
while read -r hash name; do cp "build/hbn-replay/$name" "$base/dfile/libs/"; done < scripts/research/huawei42/dfile/sha256.txt
while read -r hash name; do cp "build/hbn-replay/$name" "$base/dmsg/"; done < scripts/research/huawei42/dmsg/sha256.txt
build/sandbox-venv/bin/python -B scripts/research/huawei42/control_trial.py
bash scripts/research/huawei42/dfile/run.sh --approve-combined-fixture
```

## ベータ 14038 の転送試験

2026-12-20 JST。対象は HBN 104.2.0.185 の HwNearby 4.2.0.019。以下の処理は、本人確認を済ませた同一の相手に結び付いた通信路がある場合に限る。通常のベータ版は初回接続を作れず、探索だけではこの処理を呼ばない。

- **Mac から送る場合**　[送信処理](../../../Sources/huawei_dtcp.py)に `coap_dfile_tcp=True` の手順を追加した。DTCP 901 で両端の能力 1 と 3 を確認する。受信側がプレビューを受け取り、利用者の承認を示す `confirm` が届いてからファイル用ポートを要求する。`Negotiate` の番号と `DfileStartServerOk` がこの順にそろうと、呼び出し元が用意した同じ相手への転送を開始する。一般サービスのポートは使わない。[メモリ上の試験](../../../tests/test_huawei_hbn_send.py)と[接続済みストリームでの試験](../../../tests/test_huawei_hbn42_port.py)で拒否、容量不足、切断、異常な順序を確認した。
- **スマホから送る場合**　確認した純正送信処理は PC 宛てに能力照会を省略する分岐を持つ。通常のファイル用待受要求は `dfileCreateSocketServerReq`。Mac 側の受信処理は従来の固定ポート手順を維持した。
- **転送ライブラリの実行**　外部への通信を遮断した API 36 ゲストで、同一の 4.2 純正 DFile に対してループバックの 63128 を指定した。指定を追加しない場合は UDP、セッション作成前に純正の TCP 指定を行うと TCP の待受と接続受理を観測した。どちらも13バイトの試料を読み戻し、原本と一致した。Mac と実機の間の通信や純正共有画面の操作は含まない。

根拠は ROM の `HwNearby/com/huawei/nearby/DTCP/session/` にある `SessionAbilityUtil` 179–212、350–365 行、`RecvSession` 3975–3990、4437–4472、7238–7385、7578–7789 行、`SendSession` 4552–4592、11250–11558 行と `SendSession$j` 535–567 行。Hmtp のモード 1 は、同梱 `libhmtp_jni.so` の送信側 0x8aac–0x8acc、受信側 0x8b2c–0x8b4c で `NSTACKX_DFileSetCapabilities(4, 4)` に対応する。

### ポート交渉から受信ファイルまでの統合結果

[追加試験](dfile/README.md#dtcp-901-のポート通知と-tcp-転送の追加試験)で、試験用 TLS 接続から `send_901` を呼び出した。対向の DTCP 制御は[試験ドライバー](combined/tcp_transfer.py)で再現した。制御メッセージはゲスト内の純正 DMsg1 を通し、ファイル本体は同じゲスト内の純正 DFile で送受信した。

1. 受取拒否と容量不足の2件では、ファイル用の待受と転送が始まらなかった。
2. 承認時は試験相手が選んだ 63128 を通知し、同じポートで TCP の待受と接続受理を確認した。試験側で選んだ値は固定で、スマホによる空きポートの割当は試していない。
3. 3件の合計で DMsg1 の36メッセージを照合した。転送完了後に受信ファイルを読み戻し、13バイトの原本と一致した。SHA-256 は `dfc935044cbbecf8aad83eb9391e7d0be7fda9dc7dd51b34185b5a9e1246b193`。

この試験は同一 LAN の物理端末間での初回接続、純正 DTCP の相手による受理、端末上の承認操作を含まない。

## ベータ 14036 の初回接続診断

HBN の `libnf_onehop.so` にある `MainCtrl` 宛ての分岐（0x37e18）から Wi-Fi P2P 情報の処理（0x37efc）へ進む例を確認した。実機で共有先をタップした直後にこれが届くかは不明。Mac の通常の診断で、次の段階を区別できる。

| 診断 | 確認できた段階 |
|---|---|
| `huawei_service_msg_seen` | サービス通知の外枠を検出 |
| `huawei_onehop_mainctrl` | 共有モジュールの有効な外枠が MainCtrl 宛てで、直近の探索相手と一致 |
| `huawei_onehop_start`、`huawei_onehop_reply` | DMsg の開始要求または応答の形式を認識 |
| `huawei_onehop_receipt` | 配送確認の送出を要求 |

[合成通知の試験](../../../tests/test_huawei_onehop_entry.py)で、MainCtrl への自動応答と接続開始がなく、本文や付加データが診断に入らないことを確認した。診断は重複を抑制する。上記のどの段階でも、初回認証・転送承認・ファイル保存の成功は判断できない。

## ベータ 14029 の検証

Python 1,340 件、Swift 131 件が成功。Apple Silicon、macOS 14 以降。本体と共有拡張のビルド番号は 14029、ローカル署名、未公証。ZIP 展開後に署名、サンドボックス、72 本の Mach-O、待受とオフライン自己診断を確認した。ZIP 内のエンジンと試験したソースの `huawei_onehop`、`huawei_runtime`、`huawei_dtcp` をコンパイルしたコードも照合した。Huawei のライブラリと Android 試験コードは同梱していない。

`anDrop-1.4.0-beta-14029-arm64.zip` の SHA-256 は `f33c0429958ff99a07f425a33dd681722929b06bc660384e5e88d188056d0520`。
