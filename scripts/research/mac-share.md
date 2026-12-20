# メーカー公式 Mac アプリの共有経路

[2026-12-19 の再調査](mac-share-20261219.md)で vivo 7.2.1 と HonorConnect 1.0.1662 の
共有画面の処理、スマホ側の公開条件、探索要求と応答の形式を確認した。以下は初回調査時の版を記す。

2026-12-14 JST。インストール済み 3 本について、バンドル ID、バージョン、署名と [14 ファイルの SHA-256](mac-share-evidence.json) を確認した。app.asar の子項目のハッシュはアーカイブ内の個別ファイルを対象にした。各アプリの署名は Mac 上の `codesign --verify --deep --strict` を通過した。

**vivo と HONOR では、スマホ側に Mac との LAN 共有に対応する処理がある。** [通常の Android 間の共有](wifi-direct.md)で必要だった Wi-Fi Direct と別に調べる価値がある。今の anDrop がこの経路で発見・接続・承認・転送できたことは示していない。

調査中にアプリを新規起動せず、外部端末への探索パケットや転送要求も送っていない。既に動いていた VivoConnService のローカル UDP 2200 ソケットを確認した。実際の通信内容や相手の情報は取得していない。HONOR と Xiaomi についてはバンドルの静的解析。

## Apple 向けの発見処理

[小米の BLE・mDNS](xiaomi-apple-path.md)、[vivo の PC 向け探索](vivo-lan.md)、[HONOR の iOS 分岐](honor-apple-path.md)を個別に調査した。[Android 16・17 での受信試験](virtual-union/apple.md)では、Apple 側の公開 API で表現できる2種類のフィールドに絞った。

## vivo 办公套件 7.2.1

[公式の機能紹介](https://pc.vivo.com.cn/suite)にある PC とのファイル共有のうち、スマホから Mac に送る経路を追った。Android 側は [再照合した iQOO 版 VivoShare](union-apk-evidence.json) の `iqoo_canoe_dump.apk`。海外向け試験版で、JADX 復元エラー 84 件。市販の中国版 vivo 全体に当てはまるかは不明。

| 段階 | Mac の根拠 | Android の根拠 |
| --- | --- | --- |
| 発見 | `VivoConnService` に SSDP の探索先 `239.255.255.250:2200`、サービス種別 `vivo_connect`、共有用 ID `com.vivo.share.CONNECT_PC` | `connect/connectbase/ConnectBaseService.java:737–763` が BLE と LAN の探索を分け、LAN の探索と広告に同じ共有用 ID を指定する。SSDP の各項目と Android 内部の対応は未確定 |
| 接続 | `dist/electron/app-connection.js` がアプリ内部の `vivoshareDownload` から IP、ポート、同一アカウント情報を `startVivoshareLink` に渡す | `ConnectBaseService:374–394,436–449,478–488` が接続種別ごとに分岐し、LAN では IP とポートを ConnectBase に渡す。要求の待ち時間指定は 10 秒 |
| 交渉 | `dist/electron/main.js` と `child-window.js` が `ws://…/websocket` を開く。ポート未指定時の既定値は 8080。最初は番号 0 のバージョン交渉、次に番号 1 の送信要求。返信はバージョン 1、threadLimit 5 など | `transfer/websocket/WebSocketServer:94–115` は選択バージョンを保存し、接続元を記録。`transfer/server/HttpServerInitializer:30–45` に WebSocket とダウンロードの入口、条件付き OptionalSslHandler |
| 受信 | ファイル一覧、件数、サイズ等を使う。HTTPS の取得要求に `taskId`、`name=pcsuit`、`vtime=true`。完了通知では `status` の type は文字列 | `transfer/controller/FileController:275–294,319–345` はバージョン 1 でタスク ID を照合し、`pcsuit` で PC 用、`vtime` で更新日時付与を選択。接続元アドレスも照合する |

`pcsuit` の綴りは両端で一致。Mac アプリ内部で使う呼び出しを第三者用 API とみなせる根拠はない。実際にどのように接続情報が引き渡されるか、アカウントや端末承認の条件は未検証。`setCheckVivoAccount(false)` は探索オプションであり、転送の許可を意味しない。

### ZIP の差と再現結果

`FileController:219–228` から `transfer/server/HttpResponseUtils:96–101` で PC 用と通常の Union 用に分岐する。[前回の解析](post-discovery.md)の絶対パス問題は通常の Union で確認したもの。PC 用の `transfer/chunkedstream/ChunkedCompressFilesPC:111–136` は先頭のスラッシュを 1 つ取り、無圧縮の ZIP 項目にする。`content://` のような URI はそのまま残り得る。

この実装では CRC をゼロとして項目を開始し、データを書いてから CRC を設定して閉じる。Mac 内で独立に Java の ZipOutputStream を使って順序を再現したところ、15 バイトのテストデータでローカルヘッダーは 0、末尾の中央ディレクトリは 2042836243 となった。実機の出力バイトは未取得。

[オフライン再現スクリプト](vivo_pc_archive_replay.py) で同じ形の合成 ZIP を [通常受信と新しい vivo PC 専用の保存処理](../../Sources/android_files.py) に入力した。通常受信は `receive_archive`、PC 専用は `receive_vivo_pc_archive` を明示的に呼ぶ。保存成功の各ケースで内容と SHA-256 が元のデータと一致した。

| 合成 ZIP | 末尾の情報を使った読み取り | 通常受信 | vivo PC 専用 |
| --- | --- | --- | --- |
| 相対パス、CRC 一致 | 内容一致 | 1 件保存 | 1 件保存 |
| 相対パス、先頭だけ CRC 0 | 内容一致 | CRC32IntegrityError、0 件 | 1 件保存 |
| 同条件でデータ 1 バイト破損 | CRC 不一致 | CRC32IntegrityError、0 件 | BadZipFile、0 件 |
| 同条件で中央ディレクトリの CRC が破損 | CRC 不一致 | CRC32IntegrityError、0 件 | BadZipFile、0 件 |
| 絶対パス、URI の 2 ケース | 内容一致 | いずれもパス検査で 0 件 | いずれもパス検査で 0 件 |

PC 専用処理は ZIP 全体を一時ファイルに受信してから、無圧縮の各項目についてローカルヘッダーと中央ディレクトリの名前、長さ、位置を照合する。ローカル CRC はゼロまたは中央ディレクトリと同じ値だけを許可し、全件の実データの CRC と長さが中央ディレクトリに一致してから保存先に公開する。承認した一覧を `expected_files=[(name, size), ...]` で渡すと、ファイル名の末尾成分とサイズの組を、順不同で重複数も含めて照合する。通常受信で CRC エラーが出ても PC 専用処理には切り替わらない。

[専用テスト](../../tests/test_vivo_pc_archive.py) では、複数項目の最後が壊れていた場合も保存 0 件を確認した。ディレクトリ項目、暗号化、データ記述子、コメント付きアーカイブ、16 MiB 超の中央ディレクトリはこの経路では対象外。ZIP64 はテスト用に閾値を下げた合成データで検証した。実機でのファイル受信は未確認。

[現行のエンジン](../../Sources/engine.py) は TLS の WebSocket で取得した証明書と HTTPS の証明書を照合する。今回見つかった Mac 版の平文 WebSocket ではこの前提を使えない。送信元の確認方法を調べる必要があり、TLS 検査の変更は行っていない。

## HonorConnect 1.0.1633

[公式機能説明](https://www.honor.com/cn/tech/connect/) の端末連携アプリ。Mac の `dist/sdk/hnOfficeService.js` から OfficeCenter への HonorShare 専用メッセージ、`OfficeCenter/config/plugincfg.xml` のファイル共有プラグイン、プラグインから `libhonorshare.dylib` への依存を確認。画面ミラーリング用プラグインとは分かれている。

- `libhonorshare.dylib` の arm64 側で CoapManager の初期化付近に `238.238.238.240`、`share_discover`、ポート値 `0x1644`（5700）が並ぶ。照合位置はこの版の `0x10e99c`、`0x10e9c8`、`0x10e9ec`。探索の送信と応答処理、無線と Ethernet の処理、ブロードキャスト先を取得する処理もある。実際の宛先は未観測。
- [前回の HnNearby 解析](lan-compatibility.md) の Android 側の CoAP GET、UDP 5700、`/share_discover` と整合する。現行の [Huawei 用の探索](../../Sources/huawei_runtime.py) は UDP 5684、POST、`/device_discover`。探索メッセージの形式が違う。
- `ParseCoapTlvData`、`HandleAccountCheck`、`HonorShareDtcpAdapter::StartAuthentication`、DTCP の送受信、DFile とソケット送信処理を確認。`libnstackx_dfile.dylib` と `libCoapResourceManager.dylib` へのリンクも確認。特定の端末が使う認証・転送方式や Huawei 用処理を再利用できる範囲は未確定。

## 小米互联服务 4.0.0 (524)

[公式の Mac 連携](https://hyperos.mi.com/continuity/abilities/ab0016)。前回の HyperConnectSDK、micontinuity_sdk、miexpress と SHA-256 が一致した。Info.plist が `_lyra-mdns._udp.` を宣言し、micontinuity_sdk に対応するローカルドメイン名がある。HyperConnectSDK の `miShareBasic`、`miLyraShareTransfer`、`FileSendProtocol` と Electron のファイル転送呼び出しも再確認。特定のサービス名が見えるだけでは、K90 の発見や転送に成功するか判断できない。

## 再現と優先順位

~~~sh
build/sandbox-venv/bin/python scripts/research/vivo_pc_archive_replay.py
PYTHONPATH=tests build/sandbox-venv/bin/python -m unittest test_vivo_pc_archive test_android_files test_peer_metadata test_discovery
~~~

合成 ZIP 6 ケースと上記 46 テストを確認した。vivo の PC 接続情報の受け渡しと承認、HONOR の探索と DTCP 接続の境界は実機での確認が必要。Xiaomi の K90 は通常の Union と Mac 向け Lyra のどちらが選択されたか未確定。今回、インストール済みアプリとネットワーク設定は変更していない。

## 13906 の LAN 診断と vivo の実験

[LAN 診断](../../Sources/vendor_lan.py) は設定の診断画面から明示的に開始する。IPv4 の有効な LAN を最大 4 件使い、同じネットワークの他の送信元に絞る。20 秒で閉じる。Xiaomi の [Lyra](lyra-lan.md) の問い合わせと広告、vivo の UDP 2200 の vivo_connect 検索、[HONOR](honor-lan.md) の UDP 5700 のスマホ型検索を区別する。HONOR はインターフェースを限定しブロードキャストにも対応する。受信内容への応答や接続の開始はしない。検出は発信機種や対応可否を証明しない。IPv6 専用の経路や異なる形式は見落とし得る。

[vivo PC 受信](../../Sources/vivo_pc.py) は確認済みの接続を呼び出し側から受け取る試験用実装。公開 API や認証情報の引き渡しは確認できていないため、アプリの通常経路や診断結果とは接続していない。実際の Mac アプリの ws と HTTPS の組合せに対し、[ローカル試験](../../tests/test_vivo_pc.py)は両方の通信に同一の証明書を指定した。複数件では各項目の size を要求するが、実機の項目仕様は未確定。単一件は totalSize を使える。受信要求の ACK と承認を分離し、拒否時は GET を送らない。取得先の転送、ファイル名の不一致、破損はエラーとして保存を止める。

~~~sh
build/sandbox-venv/bin/python -m unittest tests.test_vivo_pc tests.test_vendor_lan tests.test_lyra_discovery tests.test_honor_discovery
~~~
