# OPPO から小米・vivo・HONOR への通常の共有

2026-12-14 JST。USB 接続中の OPPO から標準搭載の OShare 17.25.5 を読み取り、送信側を静的に調べた。**3 社とも通常の Union 広告で発見した場合は共通の 9955 → 9954 → 9953 と HTTP_P2P に進む。** 機種やメーカーによってアイコンは変わる。OPPO はこの経路で小米の FC66 や HONOR の FCF8 を広告する必要がない。

OShare について実機で確認した範囲はインストール済みのパッケージ、版、APK の内容。実際に他社の端末へ送信した結果、相手機の受諾、無線での応答は未確認。OPPO 上の他アプリのデータや通信内容は取得していない。

## 解析結果を使った検証

- [Link Lab の実機試験](link-lab/README.md)では、OPPO の専用アプリから Mac へ Bluetooth で接続情報を渡し、Wi-Fi Direct 経由でテストファイルを受信した。OShare の送信順序を試験アプリで再現した。純正アプリの共有先として発見されたわけではない。

- [Android 16 と 17 での純正パーサー試験](virtual-union/oshare/README.md)では、両方で小米・vivo・HONOR の合成広告を読み取った。各社とも広告単独の31バイト、別の UUID の2通りを除外した。接続状態と接続情報の JSON も純正処理で確認した。端末一覧への表示と GATT 接続はこの試験に含めていない。
- [受信処理の回帰試験](../../tests/test_oppo_cross_replay.py)で、帯域測定が先に終わると、相手の要求前に帯域応答が出る問題を再現した。[受信処理](../../Sources/engine.py)は Union 試験時に相手の要求を待つ。帯域要求があればその番号で応答する。通常の OPPO 受信では従来どおり暗黙の応答を使える。
- [仮想 Android の往復試験](virtual-union/wire.md)でも OPPO の遅延と要求番号を再現する。試験用の Android 送信側は予期しない応答を失敗扱いにする。検証用のファイルと ZIP は合成したもの。
- [Mac と OPPO 実機の広告切り替え](apple-radio/README.md)では固定の FFF0 試料を使った。Android 間の通常送信に必要な 3331 の広告や応答とは別の試験である。

## 標本

| 項目 | 確認結果 |
| --- | --- |
| パッケージ | `com.coloros.oshare` 17.25.5（17025005）、minSdk 33、targetSdk 37 |
| 読み取り元 | `/product/priv-app/OShare/OShare.apk`、26,973,996 バイト |
| APK SHA-256 | `cacb60d2bcb71c77598be766837ce6a3f923f5e2ac80af5fe84e2c744cd9fbc9` |
| API 37 以降の署名証明書 SHA-256 | `159e6f37c336f2f41272542dbc1dc85721dd567ed4ac68ac13f2e43003ce0dce` |
| API 24–36 の署名証明書 SHA-256 | `64aafaf1d5bc9155a9e417a849e4f8eda1d0d1341667c28ed7c443c76f820b9a` |

`adb -d shell pm path`、`dumpsys package` で対象を確認し、標準アプリの APK のみを一時領域へコピー。Android Build Tools 36.1.0 の `apksigner verify --verbose --print-certs` で v3 と v3.1 を確認した。API 24–36 用の証明書は [OnePlus と realme の旧標本](oshare-apk-evidence.json)の記録とも一致する。証明書の一致だけでアプリの動作が同じとは判断できない。

[以前の OPPO 標本](union-apk-evidence.json)は 17.2.36。今回は 17.25.5 の選択したクラスを JADX 1.5.7 で読み、定数・呼び出し箇所を DEX でも照合した。JADX で一部の制御構造に復元警告がある。以下のオフセットは展開した `classes.dex` 内のバイト位置。別の DEX を参照するときは明記する。

## 1. BLE 広告を発見し、表示を決める

`n9.c.<clinit>`（`0x431eb8`）の UUID 定数と `com.oplus.oshare.ble.impl.q` のスキャン処理を照合した。`q.c`（`0x2c9150`）では 3333、6667、独自の 128 ビット UUID `00003331-0000-1000-8000-008123456789`、8881 を別々のフィルターに設定する。共通共有がオンのとき、`q.n`（`0x2c9558`）は `n9.b.b(ScanResult)`（`0x431b58`）を使う。必要な条件は 128 ビット UUID の存在と、`ScanRecord.getBytes()` が 62 バイト以上であること。

| 生データの位置（0 始まり） | 使い方 |
| --- | --- |
| 23 | 符号なしメーカー値。下表で分類 |
| 24 | 別の広告属性として保持 |
| 25–30 と 35–44 | それぞれ UTF-8 に変換し、結合して前後を除去した識別子 |
| 33 と 34 | 各バイトをゼロ埋めなしの 16 進文字列にして順に連結 |
| 45–60 | UTF-8 の表示名。末尾がタブのときは省略記号を加える |
| 61 | 末尾の値を保持。ここで値 1 を必須とする検査は見当たらない |

この位置は当該標本の Android 向け実装に固有。Core Bluetooth から受け取るサービスデータ辞書を同じ位置で切らない。anDrop の [Union 判定](../../Sources/peer_metadata.py)は別々の 6 バイトと 27 バイトの Service Data を同一観測内で照合している。

| 受信したメーカー値（十進） | `q.h` の分類 | `q.l` でタブレット表示になる文字列 |
| --- | --- | --- |
| 20–29 | 20、vivo 系 | `01` |
| 30–39 のうち 32 以外 | 30、小米系。32 は Black Shark として分離 | `3000` 以上 `4eee` 以下を大文字小文字を無視した文字列比較で判定 |
| 140–149 | 140、HONOR 系 | `05` |

根拠は `q.h`（`0x2c8bf8`）、`q.l`（`0x2c8d20`）、`q.s` と `utils.q2.b/f/g`。例えば生バイト `00 05` は `05` となり、16 ビット UUID の表示順では `0500`。この処理で端末の小売ブランドや機種を一意に確定することはできない。

## 2. 送信側が状態を読み、接続情報を書き込む

1. `utils.z.m0`（`0x362658`）はメーカー値 0・10・11、800、特定のフラグを持つ端末を共通経路から除外する。`z.Q`（`0x362094`）は `z9.d.T()` の下位ビットを見る。このフラグは上の生データ位置 24 とは別のフィールド。例えば `q.n` の OnePlus 系の特定分岐では追加で設定される。通常の 3 社については `SendTask` が `AccessoryType.HTTP_P2P` を選ぶ。
2. `SendTask$startUserAck$1.invokeSuspend`（`0x2e5a48`）は `n9.e.l()` を呼ぶ。`ble.impl.m$a.onServicesDiscovered`（`0x2c3810`）は OPPO 系・iOS とそれ以外を区別し、後者では `m$a.a`（`0x2c11a0`）が GATT サービス 9955 を確認する。`m.l`（`0x2c4d38`）から `W1` を通じて 9954 を読み取る。8881 向けの 9999・9898 とは別の処理。
3. `m$a.onCharacteristicRead`（`0x2c2650`）は UTF-8 の断片を連結し、JSON の `state`、`mac`、`key` を読む。状態値不明・空の mac は先に進めず、状態 0 で mac と key をコールバックへ渡す。それ以外の有効な状態値は失敗として通知する。この分岐で `pv`、`version`、`catShare` の存在を要求する処理は見当たらない。ここでの状態 0 は転送の承認を意味しない。
4. `SendTask.S1`（`0x2e8ed6`）は実際のサーバーポートを優先し、取得できないときだけ 9988 を使う。`n9.e.p` → `m.p`（`0x2c511e`）→ `m.E1`（`0x2c58bc`）で接続情報を組み立てて 9953 に書く。`db.c.j`（`0x3b5e44`）の JSON は `id, ssid, psk, mac, freq, port` と、あれば `key`。相手の鍵がある場合は `utils.d0.e`（`0x34a5e0`）で ECDH と AES/CTR を用いて mac・ssid・psk を保護する。ssid または psk が空の場合に `db.c.i`（`0x3b5dd0`）で `id, mac, freq, port` のみを出す分岐も存在する。どの受信機でこの短縮形が成立するかは未確認。
5. `m$a.onCharacteristicWrite`（`0x2c2d28`）では 9953 の書き込み後に接続優先度を下げる。書き込み応答だけではグループへの参加、共有画面での承認、ファイル保存の成否は判定できない。

## 3. 送信側のサーバーと受信側の応答

`TransferAccessoryManager.C1`（`0x2d0c72`）で作られる `mb.h` は送信側の HttpP2pServer。通常のファイル送信について調べた。NFC のリンクや Apple 専用の経路はここから除外した。

| 段階 | 標本で確認したこと |
| --- | --- |
| WebSocket 接続 | `classes4.dex` の `jb.b` は `/websocket` を扱う。ハンドシェイクの完了コールバック `jb.b$a.a`（`0x2f7058`）に 500 ms の待機があり、続いて `action:0:versionNegotiation?{"versions":[1]}` を送る。版の配列は `eb.a`（`0x3c1fb4`）、`db.c.p`（`0x3b60e4`）、フレームは `ib.e.f`（`0x3d63f8`）で照合 |
| 版応答 | `mb.h$a.e`（`classes4.dex` の `0x31e37c`）が `ack` の `versionNegotiation` と JSON 本文を確認し、`version` を読む。通常の分岐では `O(1)` に進む。対象 3 社から実際にどの版が返ったかは未測定 |
| ファイルの提案 | `mb.h.O`（`classes4.dex` の `0x31f4ec`）は `action:0:sendRequest` を送る。`ib.d.b`（`0x3d5f98`）は `id, senderId, senderName, fileName, mimeType, fileCount, totalSize` とサムネイル関連項目を生成する。ここに `wlan` を追加する処理はない |
| 終了 | `mb.h$a.e` は `status` の `taskId` と送信タスクを照合し、`type` と `reason` を処理する。`mb.h.F`（`classes4.dex` の `0x31ef78`）では 1 が成功、2・3 は失敗や中断の処理。拒否・容量不足・中断などの理由を区別する |

## anDrop に反映できること

- 3 社の通常送信は [既存の仮想引き渡し試験](virtual-union/handoff.md)の共通部分を使える。回帰試験では 9954 の鍵付き準備完了、準備中、鍵欠落を分け、9953 の 7 項目、版 1 の提案と応答、タスク ID の一致、拒否や中断を段階別に検査する。標本で鍵なし分岐が見つかっても、既存の鍵検査や承認を緩める理由にはならない。
- [UnionProbe](../../Sources/union_probe.py) のサービス重複・特性不足の検査を維持する。通常の UUID と追加のメーカー情報だけで実機の接続先にはしない。端末種別の表示に使える根拠と、転送可能かの判定は分ける。
- OPPO から送る場合の確認結果を、そのまま Mac の受信広告に置き換えることはできない。Mac で Union の Service Data を出す課題と、[小米](xiaomi-connect-dex.md)や [HONOR](honor-apple-path.md)の Apple 対応経路は別々に検証する。
