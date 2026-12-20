# vivo の LAN 接続開始と Mac からの送信

2026-12-15 JST。Mac 版 PC Suite 7.2.1 の [標本](mac-share-evidence.json)と [Android の 3 標本](vivo-native-receiver.md)を静的に照合した。以下の Java ファイル名と行番号は `jadx --no-res` の出力。復元エラーは ConnBase 1.0.5.5 が 25 件、中国版 PC Suite 7.2.0.0 が 117 件、PD2224 版 VivoShare 4.0.90000.4 が 22 件。これらを同時に搭載した実機の挙動は未確認。

## 探索から接続要求まで

2026-12-17 追記。[VivoShare での候補選択と初回要求の照合](vivo-pc-guest.md#候補選択から初回接続要求まで)で、下記の `ipAddress` はスマホ内で SDK に渡す接続オプションであることを確認した。ConnBase 1155 の PC 用フレーム生成ではこの項目を引き継がず、合成フレームを Mac 側で照合した結果は `request_no_port` だった。別バージョンや実際の TCP 受信でのポートの有無は未確認。

1. PD2224 の `com/vivo/share/connect/connectbase/ConnectBaseService` 953–965、1220 行では PC 共有の探索に `com.vivo.share.CONNECT_PC` を使い、選択済みの PC がキャッシュにある場合に LAN 接続を要求する。指定する待ち時間は 10 秒。`extra_info` に入るこの版の項目は `ipAddress`。
2. ConnBase の以下のパスは `com/vivo/connbase` 配下。`l0/e/b` 29、428–433 行は WLAN の TCP 接続先を 10191、接続待ちを 5 秒とする。`h0/d/z4` 1335–1355、1964–1987 行では PC 連携用の `com.vivo.pcsuite.SERVICE` と PC 共有用の 2 サービスに、ID 87654321、最初のデータ 0 を設定する。
3. `l0/f/c` 472–516 行、`e0/g/b` 24–26 行、`l0/d/b` 272–280 行で BYTES 型の先頭 10 バイトは `PAY_LOAD_1`、続く 4 バイトは JSON のバイト長をビッグエンディアンで表す。送信直前に `target_id` を自分の ID に置き換える。Mac の `VivoConnService` arm64 でも `SocketServer.sendTcp` の 0x1000069f8、0x100006eb0–0x100006ebc、0x1000070e0–0x100007128、0x100007320–0x10000737c に同じ接頭辞、ID、送信元 ID、文字列型の `"1"` がある。
4. `h0/d/z4` 611–618、705–725、378–402 行では接続要求が 0、スマホからの承認・拒否が 1・2、PC からの承認・拒否が 3・4。PC の結果は該当セッションがある場合に Android 側でステータス 0・204 に対応する。Mac の PC 共有では 0x100008928–0x100008958 で 3 を送った後に 0x1000089b8 で `sendVivoshareInfoToPcsuite` を呼ぶ。0x1000055a8–0x100005798 では `extra_info` 文字列を JSON として開いて `port` を読む。手元の Android 標本でポートを常に付ける根拠は得られなかった。

[接続判定](../../Sources/vivo_connbase.py)は 16 KiB 以内の制御用 JSON 一つを読み、呼び出し側の待機中の ID と照合する。返すのはサービス区分、接続段階、ポートの記載有無のみ。[分割・連結・不正データの試験](../../tests/test_vivo_connbase.py)の合成要求は 160 バイト、SHA-256 は `4968798edc53438c9855b5e699a931c87129bb4ba3effbd64e5b6c837ba1c46e`。この処理は待受も接続も開始しない。ID の一致や承認コードだけで転送権限は与えない。

## アカウント・端末の承認から転送権限まで

Mac からスマホへの PC 連携では `VivoConnService.ConnectFlow.wlanBuildSendData` の 0x10002ea24–0x10002fa48 に同じ形式の制御データと `extra_info` があり、連携の種類に応じて `businessName` に `pcsuiteTransfer` を設定する処理がある。以下は PC Suite の処理で、スマホの通常の共有候補に表示されるかは未確認。

- Android の `com/vivo/pcsuite/m` 49–84 行は ConnBase の `onFoundService` で `ScanInfo` を受け取り、条件に応じて接続用トークンを設定する。`connect/ConnectControlModel` 1578–1693 行で接続中の相手、アカウント、利用状態を判定し、確認画面を出す分岐がある。承認時は 888–917 行で `acceptConnection` へ進む。UDP 2200 の探索だけではこの引き渡しを再現できない。
- Mac の `dist/electron/app-connection.js` は端末の対応を確認し、SRP 対応時には既存の接続トークンを使って `negotiateFingerprintAndToken` に進む。Android の `connect/srp/SrpService` 36–90 行で `/srp/auth` は事前のトークンを必要とする。`/srp/verify` は証明に成功した場合に証明書の指紋・更新トークン・証明書を暗号化して返す。`SrpAesGcm` 44 行以降と `P1/a`、`P1/b` で暗号化形式とダイジェストを確認した。
- 2026-12-16 追記。[iQOO の ConnBase 3080 と PC Suite の照合](vivo-srp.md)で、PC が接続要求前に初期値を作り、スマホの接続セッションから ScanInfo に値を渡す処理が見つかった。合成の承認情報を使い、接続要求の生成から仮想 Android 上での ScanInfo の読み取り、SRP 交換、[証明書の照合](../../Sources/vivo_pc_upload.py)、Mac 内の模擬 HTTPS への 13 バイト転送と受領確認までを連続して検証した。**実機で初回の接続要求からユーザー承認、SRP 交換まで連続して進めるかは未確認**。Mac 版同梱の ConnBase 1155 は Android 版 PC Suite の SRP 対応条件に届かない。

## Mac からスマホへのファイル送信

Mac の `dist/electron/main.js` にある `directory-transfer.ts` と Android 側の `com/vivo/pcsuite/common/netty/HttpServerConnectInitializer` 79–91 行で以下の 2 段階が対応した。Android 側には送信元 IP とトークンを調べる処理がある。Mac 側で確認した `newToken` と `X-ES-HTTP-VERSION` のヘッダーを使う。

| 段階 | 処理 |
| --- | --- |
| 送信前の照合 | `/pc_file_manager/drop_files_info` へ ID 付きの JSON を POST する。`controller/DropUploadInfoController` 30–62 行は重複タスク、一覧、保存先、空き容量を確認し、成功時には空文字列を JSON で返す。 |
| 本体と結果 | 同じ ID と `type=tar` で `/upload/drop_file_to_phone` へ非圧縮 TAR を POST する。`controller/DropUploadController` 126–134、202–258 行、`FileManagerHttpUploadHandler` 167 行以降を参照。成功時は `Rely` の `status` が 0、`data` にタスク情報が入る。 |

[send_pc_upload](../../Sources/vivo_pc_upload.py) は認証済み HTTPS の相手に限定した POST 関数、証明書の SHA-256、セッショントークンを受け取る。通常ファイルだけを対象とし、名前が UTF-8 で 100 バイト以内、各ファイルは 8 GiB 未満、最大 1000 件に絞った。元のパスを送らず、重複時は改名を指定する。完了には TAR の全バイトの送出と、応答のタスク ID・件数・総サイズ・ファイル名・個々のサイズの一致を要求する。スマホ側の保存後のハッシュを返す仕様は確認できていない。

[証明書固定 HTTPS 試験](../../tests/test_vivo_pc_upload.py) では `127.0.0.1` に限り、合成した 256 KiB と 0 バイトの 2 件を転送した。一覧を送った直後に元ファイルを変更しても、模擬スマホが TAR から読み出した内容の SHA-256 は準備時点のものと一致した。証明・タグ・証明書・トークンの誤り、HTTP 507、リダイレクト、異なる ID やファイルの完了通知も試験した。純正スマホでの受信・保存、iQOO での同一方式の採用は未確認。

[仮想 Android での保存試験](vivo-srp.md#仮想-android-の-pc-suite-で-tar-を保存する)では、Mac が送信した TAR を Android 版 PC Suite 72000 の `FileManagerHttpUploadHandler` が展開し、試験アプリの専用領域へ保存した。1 件と 5 件の試行で、日本語・中国語のファイル名、空ファイル、513 バイトのバイナリを含む全項目について、保存完了の通知と保存後の内容を照合した。通常の共有フォルダやメディア登録は対象外。

2026-12-17 追記。[100 MiB の切断・再送試験](vivo-srp.md#100-mib-の分割受信と切断後の再送)では、2 MiB 受信後の通信路の切断に対して純正ハンドラーが失敗を通知した。新しいタスクで先頭から送り直し、仮想端末に保存したファイルの SHA-256 と HTTP 200 の受領結果を確認した。

```sh
PYTHONPATH=tests build/sandbox-venv/bin/python -B -m unittest test_vivo_connbase test_vivo_pc_upload
```

## 100 MiB の途中切断と再送

大容量試験は標準のテスト探索に含めていない。次のコマンドで [vivo_large_transfer.py](vivo_large_transfer.py) を単独で実行する。送信元、受信先、試験用証明書は毎回一時フォルダに作成する。通信先は同じ Mac の `127.0.0.1` に限定し、各回の TLS 証明書を SHA-256 で照合する。

```sh
build/sandbox-venv/bin/python -B scripts/research/vivo_large_transfer.py
```

元データは 104,857,600 バイト、SHA-256 は `4cbf988462cc3ba2e10e3aae9f5268546aa79016359fb45be7dd199c073125c0`。両方向で拒否、切断、再送の順に実施し、6 件が成功した。切断試験では送受信関数の例外を差し込まず、HTTPS の接続を約 2 MiB で強制終了した。途中まで届くバイト数は読み取り単位などで変動する。

| 経路 | 拒否 | 中断時の受信量の例 | 新しい ID での再送 |
| --- | --- | --- | --- |
| 模擬スマホ → Mac（制御 WSS・ZIP 取得 HTTPS） | Mac が要求を拒否し GET なし | 2,097,152 バイト。両端で接続エラー、受信先にファイルなし | ZIP 104,857,738 バイト。保存記録と保存済みファイルを再読した SHA-256 が元データと一致 |
| Mac → 模擬スマホ（HTTPS） | メタデータに HTTP 403、本体 POST なし | 2,113,536 バイト。Mac が接続エラーを検知、模擬スマホは一時ファイルを破棄 | TAR 104,859,136 バイト。模擬スマホで項目のサイズと SHA-256 を照合してから成功を返信 |

再送はスクリプトが新たに要求し、先頭から送り直した。自動再試行、途中のバイト位置からの再開、実機の保存動作、実際の Wi-Fi の速度はこの試験に含まない。
