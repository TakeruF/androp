# vivo の PC 候補登録とスマホから Mac への ZIP 受信

2026-12-19 JST、1.4.0-beta 14020。隔離した Android の試験アプリで、未変更の ConnBase 1155 と中国版 VivoShare 4.0.90000.4（PD2224）のコードを読み込む。[標本の情報](vivo-native-receiver.md)と SHA-256、署名証明書を照合する。ConnBase は PC Suite 7.2.1 同梱の `connbase.apk` を使い、二つの DEX も [試験アプリ](virtual-union/codec/VivoPc.java)で検証する。

以下の二つは独立した試験。同じ仮想端末で [PDF・写真の分類とサムネイル](vivo-formats.md)も別途検証するため、通常のビルドで生成する `build/anDropLivePhoto` が必要。OS による端末探索、実機の共有候補表示、初回認証、無線での実通信は範囲外。実機・アカウント・純正アプリの QR 接続を使わない。PC Suite の TAR を Mac からスマホへ送る試験は [別の経路](vivo-srp.md)。

## Mac 応答から VivoShare のキャッシュまで

既存の探索データ試験が使う `classes.dex` のみでは、探索セッション生成時に `ClassNotFoundException` となった。純正のログ用クラス `vivo.util.VLog` が入った同じ APK の `classes2.dex` を追加して実行した。

1. [ベータの受信処理](../../Sources/vivo_native.py) で試験 ID `02aabbccddee`、名前 Lab、`com.vivo.share.CONNECT_PC`、空のアカウントと openId を含む応答を生成する。Mac の判定で `pc_share` を確認し、`compatGsonStr` の Base64 本文を仮想端末へ渡す。
2. ConnBase の `e0.g.d` で `n0.d.c` を復元する。別アカウント扱いの条件で `h0.c.g$a` の判定がアカウント確認必須なら拒否、確認不要なら通過することを確かめる。標準共有の PC 探索が後者を使うことは PD2224 の `ConnectBaseService.R` で確認済み。
3. ConnBase 本体のアプリ環境を要する UDP 配信処理と自端末 ID の照合は実行しない。試験コードが応答の各値と送信元に見立てた文書用 IP `192.0.2.8` を純正 `h0.c.k$a` に渡す。`h0.c.g.a(k)` が `IScanCallback.onFound` に出した ID と JSON の二つを保存する。通知後の別処理 `e0.g.m` は BLE スキャナーの初期化がないため停止した。試験では通知を受けた後にこの箇所で発生した例外だけを切り分け、`wake-up unavailable` と記録した。
4. 端末の Binder 通信の代わりに二つの文字列を検証プロセス内で渡す。PD2224 側の SDK `com.vivo.connect.sdk.j.b.i` が解析し、`ConnectBaseService$c.onFound` が Handler 上で `DeviceCache` へ登録する。サービスは起動せず、試験用の空のキャッシュと通知リスナーだけを割り当てる。
5. 6 桁の ID では通知 0 回、正しい 12 桁の ID で 1 回、同一 ID を再通知しても累計 1 回となった。キャッシュのキー `02:aa:bb:cc:dd:ee`、名前 Lab、IP、種別 4、同一アカウント判定が偽であること、通知されたオブジェクトとの一致も照合した。

## 候補選択から初回接続要求まで

**SDK が受け取る接続先の IP と、PC が受け取る送信元情報を分けて確認する。** ここでの候補選択は、試験コードから純正の選択処理に候補を渡す操作。画面をタップしてから選択処理が呼ばれるまでの UI や、標準共有アプリの使用中判定は試験に含まない。

1. PD2224 の `VivoShareServicePool` と同じ引数で `ConnectBaseService` の `pcConnectByConnectBase` を呼ぶ。種別 4 の分岐 `B` がキャッシュを検索し、端末 ID から区切り記号を取り除く。SDK のワーカースレッドが `IClient.connect` に渡す引数を同じプロセス内で受け取る。実際のシステムサービスへのバインドや接続結果の通知は行わない。
2. ConnBase 1155 の `e0.g.d.g` で SDK の接続オプションを復元する。サービスは `com.vivo.share.CONNECT_PC`、LAN チャンネルは 1、承認待ちは 10,000 ミリ秒、`extra_info` はキャッシュ由来の `ipAddress` だけであることを照合する。選択済み ID と一致する接続保留状態も確認する。
3. ConnBase の WLAN 接続処理はシステム環境やアカウント情報を参照するため、接続以降のデータ処理を合成した値で再現する。`classes.dex` の `h0.d.z4.e`（`0x390114`）では PC 用サービスを区別し、`0x3901e8` から `0x390296` で 1 バイトのゼロを入れた BYTES 型の payload を新たに作る。サービス、接続先 ID、アカウント、open ID、機器名、ID とチャンネルを設定する。この区間に `extra_info` の setter `l0.d.b.c(String)` の呼び出しはない。SDK のオプション全体がそのまま PC へ送られると仮定しない。
4. [Android 試験](virtual-union/codec/VivoPc.java)で上記の純正 payload クラスを使い、送信時の複製、送信元の合成 ID への置き換え、JSON 化、長さの変換を実行する。`l0.f.c.run` の DEX `0x3a85b6`、`0x3a8646`、`0x3a864c`、`0x3a8730` に対応する。`PAY_LOAD_1` と長さと本文は試験コードで連結する。実機がネットワークに出したフレームを採取したものではない。
5. [Mac 側](vivo_pc_guest.py)は純正 `n0.d.d` が作った合成探索要求から `share_query_sender` でスマホ ID を取り出す。[接続判定](../../Sources/vivo_connbase.py)の `parse_connection_frame` と、実機用 Lab と同じ `read_opening` を使う。プロセス内で接続したソケットの組に同一フレームを 2 件続けて渡し、先頭 1 件だけを読むこと、2 件目で異なる ID を指定すると `SenderMismatch` になることを検証する。
6. ベータの `pc_connection_reply` で作った接続許可の本文を ConnBase 1155 の `l0.d.b` に渡して復元し、サービス、チャンネル、一時 ID、許可の値を確認する。Android の共有画面で接続が完了したことは確認していない。

## PD2224 からの送信を Mac で受ける

送信要求は [試験アプリ](virtual-union/codec/VivoPc.java) が合成した送信者名と ID を使い、PD2224 の `TaskInfo.d` でタスク UUID、`c6.a.b` と `FileItem.d` で各ファイルの情報を生成する。`h6.b.g` と `h6.e.h` が出す `versionNegotiation` と `sendRequest` の WebSocket テキストをネットワーク境界で取得する。応答を待つアプリ全体の状態遷移は実行しない。

PD2224 の `f6.b` と `g6.b` は `name=pcsuit` のとき `e6.d` を選ぶ。この純正ライターへ `送信.bin`（100 MiB）、`empty.txt`（0 バイト）と、仮想端末内の MediaStore に登録した `media.txt`（13 バイト）を渡し、Netty の `readChunk` を繰り返す。ZIP は STORED で、先頭ファイルのローカルヘッダーの CRC は 0、中央ディレクトリには計算後の CRC が入った。最初の 2 件の ZIP ラベルは `/storage/emulated/0/Android/data/local.androp.codec/files/` から始まる絶対パスで、送信要求では各ファイルの名前だけが通知された。

この違いにより Android 17 で初めて ZIP を受信した際、承認後に Mac 側で `Unsafe archive path` と停止した。[PC 用受信処理](../../Sources/android_files.py) では、次の条件で Android が付けたパスの末尾の名前だけを取り出すよう修正した。

- パスは `/storage/emulated/0/` 以下に限定する。記載された場所を開いたり、受信先に階層を作ったりしない。
- 3 件目は端末上の MediaStore の URI をファイルの代わりにキューに入れた。フォールバック時のメタデータは試験側で設定し、`e6.d` と `e6.e` が実際のストリームを読み、ZIP に `content://media/…/downloads/数字` のラベルを書いた。受信側は許可した形式だけを認め、ユーザーが承認した一覧の順序、各サイズ、同じラベルの重複がないことを確認する。URI は開かず保存名にも使わない。
- 承認された名前とサイズの組を全件照合する。ファイル名は階層なしで、Unicode 正規化・大文字小文字の違いを考慮しても一意である必要がある。
- 不正なパス要素や制御文字、リンク、暗号化・圧縮された項目、サイズや CRC の食い違いは拒否する。通常の ZIP 受信では引き続き絶対パスを拒否する。[拒否・保存試験](../../tests/test_vivo_pc_archive.py)を参照。

[ホスト試験](vivo_pc_guest.py) は、隔離仮想端末から ADB で受け取った ZIP の長さと SHA-256 を確認する。制御メッセージと ZIP は、Mac の `127.0.0.1` に限定し、一時証明書を固定した WSS と HTTPS で [receive_pc_offer](../../Sources/vivo_pc.py) に再生する。この認証は試験用であり、純正アプリの接続を確立した証拠にはならない。

## 検証結果

Android 16（API 36、ページサイズ 4 KiB）と Android 17（API 37、16 KiB）で、上記の候補登録から純正 SDK の LAN 接続要求まで進んだ。2 回とも PC の ID は保留中で、接続済みフラグは偽だった。ConnBase 1155 の処理に沿って合成した 166 バイトの初回要求は両方とも `request_no_port` に該当し、送信元 ID の不一致は拒否された。実機の TCP 接続、承認、初回認証は未確認。

ZIP の単体受信に加え、[通常のエンジン](../../Sources/engine.py)を経由した受信でも、両 OS のデータで次の 3 ケースが通過した。UDP の送受信、ネットワーク経路、承認ボタンの操作は試験側で代行し、初回 TCP、WSS、HTTPS はループバック上で実行した。各ケースは同じ純正データを独立した一時セッションで再生した。

| Mac での操作・試験条件 | 受信結果 | 返した status |
| --- | --- | --- |
| 受信を拒否 | GET なし、保存 0 件 | `"3"`、`user refuse` |
| 承認後、ZIP を 2 MiB で打ち切る | 不完全な ZIP を拒否、保存 0 件、一時ファイルなし | `"2"` |
| 承認後、全体を取得 | `送信.bin`、`empty.txt`、`media.txt` を保存し、読み直した全ファイルのバイト数と SHA-256 が一致 | `"1"` |

100 MiB の合成ファイルは [既存の大容量試験](vivo_stream.py) と同じ内容で、SHA-256 は `5fb2b1b6ac834da3bdfd7b954fb5970d98d6be12cbdba2d03906a418dec7282b`。取得時のタスク ID、`name=pcsuit`、`vtime=true`、応答のタスク ID と型も確認した。スマホが最後の応答を受理したか、実機での転送速度や自動再試行は未確認。

## 3080 の初回要求と 1155 の探索を組み合わせた試験

14020 では同じ仮想端末内の別々のクラスローダーで ConnBase の 2 版を実行した。
[ConnBase 3080 の検証](virtual-union/codec/VivoDiscovery.java)では、Mac が返す接続許可を
Android 側で読み取り、スマホを想定した接続要求の複製、送信元 ID への置換、JSON 化、長さの生成を行った。
`channel` は送信されない。ポート指定なし、8080、8081、8084 は Mac が受理し、8085 と
送信元の不一致は拒否した。参照した箇所は 3080 の `b7/c` 348–377、`z6/c` 24–70、
268–277、371–373、`t4/h` 206–207、310–311、`t4/c` 13–18 行。

続けて 1155 の探索、3080 の 8084 を指定した要求、PD2224 の転送データを組み合わせた。
ローカルの試験サーバーだけを 127.0.0.1 の 8084 に置き、本体の接続先ポートを上書きせずに
WSS と HTTPS の両方がそこへ届くことを確認した。Android 16・17 ともに上表の 3 ケース、
保存後の再読込、`vivo_native_alternate_port` の記録が通過した。
この組み合わせは検証用に作った。市販端末が 8084 を通知することや、
端末から Mac へ無線で接続できたことを示す結果ではない。

## 12月20日　同名ファイルの保持と再選択

Android 17（API 37、16 KiB）で `VIVO_COMBINED=1` が終了コード 0。上記の 8084 の組み合わせとは別に、**通常ベータ**（1155、ポート指定なし）で PD2224 純正の交渉・送信要求と ZIP（100 MiB、空、MediaStore 13 バイト）を再生した。保存先の同名 3 件は全ケースで内容を保持。拒否（GET なし）と承認後の 2 MiB での中断では、元の 3 件だけが残った。承認後に全量取得すると 3 件を連番付きで追加保存し、再読込したサイズと SHA-256 が一致した。上表の各 status を確認し、完了通知への応答は模擬相手が返した。実機の共有画面での選択・初回認証・同一 LAN での双方完了は未確認。

[再選択試験](../../tests/test_vivo_native_archive_handoff.py)では PD2224・X300 形式の制御文と ZIP を合成した。同じ受信エンジンで毎回候補を選び直し、前回の承認は無効。PD2224 形式の保存後、X300 形式の名前不一致・CRC 不一致では既存分を残して追加保存せず、再承認した正常分は保存できた。模擬相手が完了通知に応答せず切断した回は、Mac 側は `complete`、受領待ちは `closed` となった。

## 再現手順

[仮想端末の準備](virtual-union/oem.md)に従い、同時に起動する仮想端末は 1 台とする。第 2 引数は `vivo_pd2224_dump.apk` のあるフォルダ。ConnBase 標本の場所は `VIVO_APK_DIR` で指定可能。既定は `/Applications/pcsuite.app/Contents/Resources/updateApk`。

```sh
PYTHONPATH=tests build/sandbox-venv/bin/python -B -m unittest test_vivo_pc_guest test_vivo_connbase test_vivo_discovery test_vivo_pc_archive test_vivo_pc_transfer test_vivo_pc
PYTHONPATH=tests:scripts/research build/sandbox-venv/bin/python -B -m unittest test_vivo_native_archive_handoff test_vivo_share_roundtrip
bash scripts/research/virtual-union/oem.sh 37 build/lightweight-13907 vivo-pc
bash scripts/research/virtual-union/oem.sh 36 build/lightweight-13907 vivo-pc
# 組み合わせ試験では同じフォルダに iqoo_connbase_3080.apk を用意する。8084 が使用中なら試験は失敗する。
VIVO_COMBINED=1 bash scripts/research/virtual-union/oem.sh 36 build/lightweight-13907 vivo-pc
VIVO_COMBINED=1 bash scripts/research/virtual-union/oem.sh 37 build/lightweight-13907 vivo-pc
```

先頭の 2 コマンドは純正 APK 不要。以降は仮想端末で純正コードを実行する。入力はいずれも合成データのみ。
