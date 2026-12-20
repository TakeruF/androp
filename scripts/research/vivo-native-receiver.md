# vivo 標準共有の受信条件と、逆方向の暗号化フラグ

2026-12-17 追記。[仮想 Android の PC 候補登録とスマホ送信試験](vivo-pc-guest.md)で、ConnBase の `onFound` から PD2224 の `DeviceCache` への登録を確認した。別途、PD2224 の送信要求と PC 向け ZIP にはファイル名の表し方に差があり、Mac 側で承認後に拒否する原因となった。PC 受信時に限り、承認された名前とサイズに一致する Android 共有ストレージの項目を扱えるよう修正した。以下は各段階の調査時点での記録。

2026-12-15 JST。[標本一覧](union-apk-evidence.json)の `vivo_pd2224_dump.apk`、中国版 `com.vivo.share` 4.0.90000.4 の SHA-256 を照合した。以下はこの版の静的解析。現行の vivo・iQOO 実機での表示、接続、保存は未確認。行番号は JADX 1.5.7 の `--no-res --show-bad-code` 出力。復元エラーが 22 件あるため、暗号化フラグと拒否理由は `classes.dex` でも分岐を確認した。パッケージの先頭 `com.vivo.share` は省略する。

## スマホから Mac へ送る場合

Mac が出す広告の短いサービスデータに付く UUID が、スマホの接続情報の暗号化を左右する。**9954 で公開鍵を返すだけでは暗号化されない**。この版では `01ff` を使うと、[試験用受信処理](native-union/native_receive.py)の必須項目 `key` が 9953 に入らない。暗号化を維持し、端末ブランドを名乗らない試験用の候補は次の通り。

| 16 ビット UUID | 広告内の順序 | 5 GHz 対応を通知 | 接続情報の暗号化を通知 |
| --- | --- | --- | --- |
| `01ff` | `ff 01` | あり | なし |
| `02ff` | `ff 02` | なし | あり |
| `03ff` | `ff 03` | あり | あり |

1. `connect/ble/DeviceCache.o`（275–291 行）は先頭のサービス UUID が `00003331-0000-1000-8000-008123456789` なら `q`（114–162 行）を呼ぶ。サービスデータは同じ通知内にちょうど 2 件必要。短い方の UUID を `ble/e.e` がリトルエンディアンに変換し、`ble/b.e` が下位バイトのブランドを読む。`ff` は不明扱いで、この段階では棄却されない。`ble/b.d` と `ble/b.f` は上位バイトのビット 0 と 1 をそれぞれ 5 GHz、暗号化対応として読む。端末自身の広告も `BluetoothLeService` 2854–2855 行で暗号化ビットを立てる。
2. `DeviceCache.q` は暗号化フラグを `BtDevice.o` に保存し、`BluetoothLeService` 207–217 行が GATT 接続時に `H` へ移す。9954 の `K0(false, …)`（1225–1227、2207–2227 行）は受信側の公開鍵を処理しても `H` を変更しない。9953 書き込み時の `R0(false, …)`（965–968、2437–2456 行）は `H` が真のときだけ `ssid`、`psk`、`mac` を暗号化し、送信側の公開鍵 `key` を添える。`ble/a.b,c,g` は ECDH と AES-CTR を使う。DEX では `0x2dc130` がビット判定、`0x2e6242` と `0x2e62c2` が判定呼び出しと保存、`0x2dd9fe` が読み出し、`0x2e382c` と `0x2e3900` が暗号化と鍵追加の各分岐。
3. 通常の 6 + 27 バイト構成では、ID は短い値と長い値の先頭 10 バイト、名前は長い値のオフセット 10 から 16 バイト。どちらも末尾のゼロだけを除いて UTF-8 にする。ID 内部のゼロで拒否する条件は `q` にない。空 ID・空名は除外される。任意のバイナリには UTF-8 変換時の置換があり得るため、試験には 16 桁の一時的な ASCII ID が適する。9953 の `id` は送信するスマホ自身の値。
4. `connect/ShareLinkService` 317–336 行で 9954 の `mac` が `createGroupForClient` に渡る。`connect/wifip2p/WifiP2pService` 220–243、671–675 行では最初の参加通知でクライアント一覧が空でないことを確認し、次の通知で当該アドレスが一覧にないと切断処理に進む。試験用の一時アドレスと実際の参加アドレスが異なる場合、参加後の接続維持は要検証。

### 仮想 Android 16 での確認

[VivoBle 試験](virtual-union/codec/Probe.java)で上記 APK の `ble.b` を実行し、00ff / 01ff / 02ff / 03ff / 0314 のメーカー・暗号化・周波数の判定と UTF-8 変換を確認した。さらに [VivoGroup.checkScan](virtual-union/codec/VivoGroup.java) では NetSim の Android スキャン結果を未改変 APK の `DeviceCache.o` に渡し、登録リスナーの通知から ID、名前、キャッシュの周波数と暗号化設定を照合した。独自 3331 と 02ff / ffff の組で全条件に合致。[転送結果と限界](native-union/README.md)を参照。実機の共有画面への表示は未検証。

## Mac からスマホへ送る場合

この版の標準共有では送信側に Wi-Fi Direct のグループ所有者が必要。同じ LAN の IP や通常のアクセスポイントを渡して代用する分岐は見つからなかった。

- `connect/ble/BluetoothLeService` 1816–1834、1983–1984、2258–2298、2351–2389 行。9953 は `L0(false, …)` に入る。応答要求があると書き込み成功を解析前に返す。`mac`、`freq`、`port` を必須として読み、`v_f` の既定値は 0。`key` があれば接続情報を復号する。独自経路用の `https` やファイル概要はこの分岐で読まない。
- `connect/ShareLinkService` 346–354、411–429 行、`WifiP2pService` 278–284、1128–1155 行。空の所有者アドレスは失敗。`freq=0` または `ssid`・`psk` の不足時も旧式の P2P 探索へ進む。接続後にグループ形成済み、スマホが参加側、所有者アドレス一致の全条件を確認し、OS が返す `groupOwnerAddress` と 9953 のポートを使う。
- `y5/d.C` 351–412 行、`h6/b` 26、137–155 行、`services/AsyncService` 1054–1075 行。通常は `wss://<所有者IP>:<port>/websocket` へ接続する。`port=-1` は旧方式の 10113 へ進む。通常方式の対応バージョンは 1。`sendRequest` の ACK は要求の受領まで。承認後は HTTPS の `/download?taskId=<id>` を取得する。拒否は `type=3`、`reason="user refuse"`（`utils/v` 143–170 行、DEX `0x310718–0x310720` から `0x3106f2` へ分岐）。
- [PC 連携](vivo-lan.md)の `CONNECT_PC` には LAN 接続処理がある。`connect/connectbase/ConnectBaseService` 490–495、857–884、953–965 行ではスマホからキャッシュ済みの PC へ接続し、保留中の相手がいない成功通知は無視する。`ShareLinkService` 500–505 行で所有者側として通知し、`y5/d.C` 363–378 行は上記の受信用 WebSocket に進まない。別の `y5/d.H` 572–588 行の WebSocket は NFC 連携後の処理。いずれも通常のスマホ受信を同一 LAN だけで開始できる根拠にはならない。

## Mac の名前とサービス UUID だけで発見できるか

PD2224 の通常共有では困難。`BluetoothLeService.w0`（2827–2835 行）と `DeviceCache.o` は上記の 3331 と `98ea3c4b-8100-40a3-ada7-f19e7593e1ed` を扱う。後者も `DeviceCache.r`（164–176 行）と `ble/g`（31–46 行）で `B81C` の ID と `B81D` の名前を **Service Data** から取り出し、どちらかが空なら候補から外す。BLE のローカル名を代用する分岐はない。[Apple の広告 API](https://developer.apple.com/documentation/corebluetooth/cbperipheralmanager/startadvertising(_:)) で指定できるのはローカル名とサービス UUID の一覧まで。

一方、[vivo X200s の公式 FAQ 第 7 項](https://www.vivo.com.cn/service/questions/all?categoryId=158&questionId=1913) は、内蔵の vivo 互伝と iPhone 用アプリ 5.0 以降で、近くの相手を選んで双方から送る手順を案内している。QR や同一アカウントの指定は見当たらない。新しい機種が使う発見方式や、第三者の Mac アプリで同様に転送できるかは未確認。

## スマホから Mac を探す LAN 経路

Mac 版 `pcsuite.app` 7.2.1 の `Contents/Resources/updateApk` にある 2 標本を個別に `apksigner verify` で検証した。いずれも PD2224 と同じ署名証明書。Mac アプリ本体の `codesign --verify --deep --strict` は失敗したため、アプリ一式の完全性は未確認。以下は APK 単体の静的解析で、これらが同じ端末で動いている証拠はない。

| 標本 | SHA-256 | JADX 復元エラー |
| --- | --- | --- |
| 中国版 `pcsuite.apk` 7.2.0.0 | `8c64bb44a36f5263af2e369d9094fe7bb6ed9c8719af23cdfe3da0fb8c415954` | 117 |
| `connbase.apk` 1.0.5.5（ビルド表示は 2022 年） | `269b6f6f4f1184d107ca61ac4d88ae861eba0d776e9f3d344177a47292ec9861` | 25 |

- PD2224 の `ShareLinkService.z0/S0`（1228–1240、1306–1331 行）では、端末に `com.vivo.pcsuite` があり、マニフェストの `com.vivo.pcsuite.onlineId` が 1 以上なら PC 向け探索も開始する。同梱中国版では値が 1。`ConnectBaseService.R`（1218–1220 行）は `com.vivo.share.CONNECT_PC` を `setCheckVivoAccount(false)` で探索する。端末に該当サービスがなければこの経路の前提を満たさない。
- 以下は `com.vivo.connbase` 配下。`n0/d/a,e` は UDP 2200、マルチキャスト先 `239.255.255.250`、受信上限 4096 バイト。`n0/b`（107–110、152–162、185–240 行）は自分の IP を除外し、応答の `compatGsonStr` を Base64 から復号する。探索中のサービス名が `serviceRecord` の `--` 区切りの要素に完全一致すると、送信元 IP と端末情報を渡す。PC の検出に `com.vivo.pcsuite.SERVICE` との併記を要求する条件はここにはない。逆方向の [Mac がスマホを探す条件](vivo-apple-discovery.md) と区別する。
- `h0/d/z4`（2024–2029 行）から `e0/g/e.c`（94–99 行）で空の `openId` は同一アカウント判定が偽になる。`h0/c/g`（49–60、99–121 行、DEX `0x37a5c8–0x37a5d4`）はサービス名一致、自分と異なる ID、`check_account=false` なら、その場合も `onFound` へ進める。PD2224 の `ConnectBaseService` 245–278 行は PC の ID を 12 文字以上とし、IP 付きで候補に登録する。**未ログインを想定できるのは探索通知まで**。画面表示、接続の許可、ファイル受信は未検証。

### オフライン試験用の例

Android の探索要求は `n0/b` 316–335 行、`n0/d/d` 20–21 行（DEX `0x3b1f6a–0x3b1fa2`）。初回生成のスマホ ID は `App` 286 行、`e0/g/i` 67–75 行で 16 進 6 文字。Mac 版の探索要求にある Host、Man、MX、ST はこの形式にない。下記は実機の採取データを含まない合成例。PC 応答は `n0/d/c` 66–72、158–172 行を基に探索用の項目へ絞った。日時は固定し、Base64 を折り返さず、最後は CRLF 1 組で終える。

~~~python
import base64
import json

query = (b"M-SEARCH * HTTP/1.1\r\nopenId:\r\ndeviceId:abc123\r\n"
         b"Service:com.vivo.share.CONNECT_PC\r\n\r\n")
pc = {"deviceType": "pc", "deviceId": "02aabbccddee", "deviceName": "Lab",
      "serviceRecord": "com.vivo.share.CONNECT_PC", "openId": "", "account": "", "port": 10191}
payload = json.dumps(pc, separators=(",", ":")).encode("utf-8")
reply = (b"RESPONSE * HTTP/1.1\r\nDATE:2026-12-15 12:00:00\r\ncompatGsonStr:"
         + base64.b64encode(payload) + b"\r\n")
assert len(query) == 84 and len(reply) == 259
~~~

照合には SHA-256 が一致した `connbase.apk` の未変更の `classes.dex` を使った。フィールド設定 3 件（`0x3b20b4`、`0x3b20cc`、`0x3b20e4`）と探索要求の生成（`0x3b1f50`）の命令だけをローカルで解釈した。対象はフィールドの読み書き、文字列定数、`StringBuilder` と戻り値に限定した。Android ランタイム、実機、ソケットは使っていない。

- `openId` が空または架空の値の 2 通りと、共有サービス単独、PC Suite 併記の両順序の 3 通りを組み合わせた。6 件とも期待するバイト列に一致し、[anDrop の受動判定](../../Sources/vivo_discovery.py)は通常 `query`、詳細 `pc_share_query` を返した。PC Suite 単独、接尾辞付き、重複、末尾の空要素、小文字化の 5 件は詳細判定で棄却した。[診断画面](../../Sources/Diagnostics.swift)では `lan_vivo_pc_share_query` を「PC sharing query」として区別する。
- [LAN の受信処理](../../Sources/vendor_lan.py)は vivo 用にマルチキャスト宛のソケットを使う。`n0/d/e` 37–44 行には個別 IP 宛の送信もあり、別の宛先や別版の ID・サービス名の形式は見落とし得る。検出は PC 共有の探索要求を示す。アカウントの状態や、相手が Mac を一覧に表示できたかは判定しない。
- 上記の PC 応答は `pc_share` となった。端末が受理する最小バイト数は未測定。`n0/b` 230–240 行の候補生成には `l0/e/b.B` の 10191 が使われ、JSON の `port` を接続先として信頼できる根拠にはならない。

### Android ランタイムでの照合と実機用 Lab

2026-12-15、上の命令単位の確認に続き、[隔離した Android 16 と 17](virtual-union/oem.md) で [ConnBase のデータ処理](virtual-union/codec/VivoLan.java)を実行した。標本の SHA-256 と署名証明書、および取り出した先頭 DEX の長さと SHA-256 を照合した。Android のシステムサービスを起動せず、ネットワーク権限のない専用の検証アプリで実施した。

1. `n0.d.d` が作った探索要求を Mac 側でバイト単位で確認した。各 OS で PC 共有ありの 6 件が `pc_share_query`、PC Suite のみの 2 件が検出対象外となった。
2. 合成した PC 応答の JSON を `e0.g.d.a` で `n0.d.c` に復元した。名称 Lab、種別 pc、12 桁の試験 ID、サービス名、空のアカウントと openId、ポートが一致した。固定した時刻・試験 ID では [vivo Lab](vivo-lab/vivo_lab.py) が生成する 259 バイトの応答と一致した。さらに `n0.d.c.a()` で生成した応答も Mac 側で `pc_share` と判定した。UDP 受信、探索サービスのコールバック、画面表示はこの試験に含まない。

実機用には `bash scripts/research/vivo-lab/build.sh` で [vivo Lab 0.1 β](vivo-lab/README.md)を作成できる。対象のスマホを指定したときだけ、最長 45 秒間、同じ LAN 上で探索要求を待つ。該当する要求にはランダムな試験 ID で一度応答する。anDrop 本体の LAN 診断では応答しない。実機での検出、認証、ファイル転送は未確認。

## 認証後のスマホ送信と PC 受信を再現する

2026-12-15、上記の PD2224 標本を `jadx --no-res` で再確認した。以下の行番号はこの出力で、Mac 側は [PC Suite 7.2.1 の解析](mac-share.md)と同じ `dist/electron/child-window.js` の処理に対応する。

| 段階 | 確認した処理 |
| --- | --- |
| 交渉 | `h6/b` 16 行、`h6/e` 184–190 行、`d6/b` でスマホが `versions: [1]` を送る。Mac はバージョン 1 と `threadLimit` 5 を返す。 |
| 送信要求 | `transfer/bean/TaskInfo` 67–116、272–275 行でタスク ID は UUID、個々のファイルには `name`、`mimeType`、`size` がある。`c6/b` 121–181、222–230、261–266 行は一覧に項目を追加して件数・合計サイズを集計する。`services/AsyncService` 1364–1369 行がバージョン 1 でこの要求を送る。 |
| 拒否・中断 | `services/VivoShareServicePool` 1526–1534 行と `d6/a` ではスマホから数値の `3` と `user interrupt`。Mac からは文字列の `"3"`。確認画面での拒否は `user refuse`、確認の時間切れは `timeout` を添える。Mac からの成功は `"1"`、失敗は `"2"`。 |

[送信役と受信役](../../Sources/vivo_pc.py)は、呼び出し側が同じ認証済み相手に限定した制御・データ経路を用意したところから始める。送信役は合成した送信者情報を使い、実際に作った ZIP の一覧とサイズを通知する。承認後の取得要求はタスク ID と `name=pcsuit`、`vtime=true` を照合し、一度だけ扱う。書き込みの完了と同じタスクに対する成功通知の両方が必要となる。転送中はデータが進むたびに待ち時間を更新する。

[メモリ内の試験](../../tests/test_vivo_pc_transfer.py)では日本語名の 1 MiB ファイルと空ファイルをまとめて送り、保存内容と SHA-256 を照合した。待ち時間を短縮して進行中と停止中を区別し、拒否、承認時間切れ、両端からの中断、重複パラメータ、不正な完了通知、末尾の書き込み失敗も確認した。

[ループバック試験](../../tests/test_vivo_pc.py)では `127.0.0.1` の一時ポートで `send_pc_offer` と `receive_pc_offer` を接続した。制御用 WSS と取得用 HTTPS の両方で同じ一時証明書の SHA-256 を照合し、サーバーは試験ごとに発行したセッション値を両経路で確認する。これは試験内の相手を限定する仕組みで、純正の認証手順は再現していない。純正 Mac 版の制御経路では [暗号化されていない WS](mac-share.md) を確認している。

- 合成した `送信.bin`（1 MiB）と `empty.txt`（0 バイト）を一度の GET で受信した。双方の完了、各ファイルの内容と SHA-256 が一致した。別セッションからの取得と完了後の再取得は HTTP 403 で拒否した。
- 受信を拒否するとファイルを要求しない。WSS の証明書が異なると交渉を開始しない。HTTPS だけが異なるとデータを送らず、受信側が失敗を通知して送信側も中止した。
- 別の模擬送信元を使った既存試験では、ローカルヘッダーの CRC が 0 の ZIP も受信し、破損・改名・リダイレクトは拒否した。

この試験はスマホから PC へ送る一方向を扱う。逆方向は [LAN 接続の解析と PC Suite の TAR 送信試験](vivo-pc-link.md)を参照。探索から認証済み接続を得る経路、vivo・iQOO 実機との互換性は未検証。通常版への組み込み、外部向けの待受、純正アプリの QR 接続は行わない。

```sh
PYTHONPATH=tests build/sandbox-venv/bin/python -B -m unittest test_vivo_pc_transfer test_vivo_pc test_vivo_pc_archive
```
