# HONOR の DTCP 送受信とファイル保存

[iOS 向け経路](honor-apple-path.md) で認証を済ませた後の送受信制御を
[honor_dtcp.py](../../Sources/honor_dtcp.py) に切り出した。対象は [HnNearby 16.0.0.21](union-apk-evidence.json)
の Android 側で双方が DTCP 700 を使い、1 回でファイル一覧を送る場合。
純正 iOS アプリのバージョン選択は未確認。BLE の一致やセッション ID は相手の認証には使えない。

## 照合できた範囲

Android 16・17（API 36・37）の仮想端末で純正の `FilePreviewInfo` と `FileShareInfo` に
合成データを渡した。送信者は `Lab`、ファイルは `anDropFixture.txt` 1 個、サイズは 13 バイト。
[試験コード](virtual-union/codec/HonorChannel.java) で総サイズと共有種別の先頭 12 バイトを付け、
残りの 103 バイトは純正の `FileShareInfo.writeToDTCPStream` で生成した。
ファイル本体を含まない **プレビューの 115 バイト** が [テストの入力](../../tests/test_honor_dtcp.py)
と一致した。SHA-256 は `a6700a6e62d29783311b016493b5dcb14c7dfab028aba0ee54732319b81dab7b`。
この照合の対象は先頭の総サイズから最終項目の MIME 型まで。接続、認証、承認操作、HMTP による保存は含まない。

逆方向では `encode_preview` に同じ名前とサイズを渡し、anDrop からの送信を想定して
156 バイトを生成する。Android 側の `nw2`、`rt1`、`FileShareInfoItem.setFileName`
に合わせ、一般ファイルとして `FileInfo`、最初のファイル名、各項目のファイル名とサイズを送る。
送信者は固定の `anDrop`、URI は空、パス欄はファイル名だけにしている。
Android 16・17 の両方で、試験コードが先頭 12 バイトを検査した後、純正の
`FileShareInfo.readFromDTCPStream` が残り 144 バイトを最後まで読み取った。
1 件・13 バイトという値と、純正クラスで再出力した 144 バイトの完全一致を確認した。
156 バイト全体の SHA-256 は `fbbf2c84117370f5becadb85a3eaa1eaddb4f06fd6f467ab0418628765655a35`。

[双方の結合テスト](../../tests/test_honor_dtcp_files.py) では認証済み接続をテストの前提に置き、
制御コマンドとバイナリを送信側・受信側の間でやり取りした。HMTP の入出力のみ一時ファイルのコピーで代用した。
さらに [Mac の純正 DFile と仮想 Android の試験](honor-dfile/README.md) を別に実施した。
HnNearby の HMTP JNI は両方の仮想端末で `native_unavailable` だった。

```sh
build/sandbox-venv/bin/python -B -m unittest discover -s tests -p 'test_honor_dtcp*.py'
```

## ファイル形式と写真プレビュー

2026-12-17 JST。HnNearby 16.0.0.21 の `classes3.dex` を確認した。
DTCP 700 では各項目に MIME 型を付け、一覧の前にプレビューを 1 個置く。
[互传联盟の送信要求](honor-mta.md) は別の JSON 形式を使う。

| 入力 | anDrop の DTCP 700 プレビュー | 各項目の MIME 型 |
| --- | --- | --- |
| PDF | 種別 2、`FileInfo` | `application/pdf` |
| JPEG と PNG | 縮小画像があれば種別 1、`ImageInfo`、画像 2 件 | `image/jpeg`、`image/png` |
| JPEG と MP4 | 縮小画像があれば種別 1、`ImageInfo`、画像 1 件、動画 1 件 | `image/jpeg`、`video/mp4` |
| PDF と JPEG（順不同） | 種別 2、`FileInfo` | 各項目の型を維持 |
| HEIC、縮小画像なし | 種別 2、`FileInfo` | `image/heic` |
| APK | 種別 2、`FileInfo` | `application/vnd.android.package-archive` |

純正の `nw2.j`、`rt1.d/m/p`、`t33.h` では、全件が画像・動画、または全件が APK のときに
専用のプレビューを作れる。単一プレビューの写真は JPEG、APK のアイコンは PNG。
`MediaPreviewInfo.writeToDTCPStream` では基本情報に続き、4 バイト長、縮小画像、
4 バイト長の値 27、タグ 1・2・3 の画像・動画・APK 件数を順番に置く。
件数は 1 バイトのタグと 4 バイトの長さ、4 バイトの値で表す。

[送信処理](../../Sources/honor_dtcp_files.py) では認証と送信承認を確認し、先頭が画像で全件が画像・動画の場合だけ、
先頭ファイルの非公開コピーから JPEG を生成する。入力は 32 MiB 以下、出力は長辺 256 px・32 KiB 以下に制限した。
動画や APK のサムネイルは作らない。変換できない場合も一般ファイルとして送信できる。
受信時は縮小画像を保存・表示せず、件数の合計がファイル数を超える宣言を拒否する。

[Android 側](virtual-union/codec/HonorFormats.java) で `t33.h` の判定を試し、
指定した合成データから純正クラスでプレビューを直列化、読み戻し、再出力した。
[Mac 側](virtual-union/honor_dtcp_samples.py) でバイト列を照合した。API 36・37 の双方で
PDF、JPEG、JPEG と PNG、JPEG と PDF の両順序、JPEG と MP4、HEIC、APK、APK と PDF、
JPEG 2 件の計 10 ケースが一致。縮小画像付きの 4 ケースでは Android 側で JPEG のデコードと各件数も確認した。
入力 MIME 型とプレビュー種別は試験コードで指定している。純正の共有画面での見え方やアルバムへの自動登録は未確認。

```sh
python3 -B -m unittest discover -s tests -p 'test_honor_formats.py'
bash scripts/research/virtual-union/oem.sh 37 build/lightweight-13907 codec
bash scripts/research/virtual-union/oem.sh 36 build/lightweight-13907 codec
```

## 接続後の順序

根拠は上記 APK の `classes3.dex`。セッション処理は `com.hihonor.nearby.DTCP.session`、
プレビューは `com.hihonor.nearbysdk.DTCP.fileinfo`。表内の関数名はこの版の参照用。

| 段階 | 受信側の処理 | Android 側の参照位置 |
| --- | --- | --- |
| 制御 | `DTCP:Cmd` で受信側が先に `Huawei.DTCP.Version:700` を送り、同じ版を確認して受信 ID を符号付き 32 ビット整数の十進表記で返す。各行は UTF-8 と LF | `Session.E/f`、`RecvSession.l.run`、`SendSession` 4562–4609 行、`DTCP.b.d`、`DTCPReceiver` コンストラクタ |
| 照合 | 同一の認証相手が開いた `DTCP:Data` で最初の `writeUTF` が受信 ID と一致することを確認。画像なしを表す 4 バイトの 0 をこのデータ経路で返す。送信側はこの値を待つ | `SendSession.s2/Y2`、`RecvSession.V1`、`RecvSession.k.e/run`、`SendSession.n.b/run` |
| 一覧 | 64 ビット総サイズ、共有種別 6、プレビュー種別 2（一般）または 1（メディア）、基本情報、項目数と各項目を読む。整数はビッグエンディアン。文字列は Java の modified UTF-8 | `SendSession.n.c`、`za1.p/o`、`BaseShareInfo`、`BasePreviewInfo`、`BaseFilePreviewInfo`、`MediaPreviewInfo`、`FileShareInfo` |
| ユーザー判断 | 一覧の検証後に `previewOK`。ここで承認待ち。明示的な許可と十分な空き容量、受信機能があれば `confirm`。拒否は `reject` → `rejectOK`、容量不足は `notEnoughSpace` → `spaceOK` | `RecvSession` 2840–2995 行、`SendSession.g2` |
| 本体の準備 | 送信側から `dfileCreateSocketServerReq` が来た後に HMTP サーバーを起動する。起動成功コールバック後のみ `DfileStartServerOk` を返す。Android 側のセッション名は `HonorShare`、クライアントのポート初期値は 63127。別途指定がある場合は変わる | `RecvSession.u2`、`RecvSession.b`、メッセージ 203、`SendSession.b/b2/g2` |
| 完了 | 送信側の `DfileFinishOk` と、受信側で独立に確認した保存結果の両方を待つ。完了の到着順は問わない。旧方式の `finish` 往復はこの経路では使わない | `SendSession` メッセージ 209 の `IOS` 分岐、`RecvSession.H1/e` |

## HMTP の接続先と鍵

HnNearby 16.0.0.21 の `Session.K` は制御ソケットを保持し、`Session.L` はプレビュー用ソケットを別に保持する。
`RecvSession.b.run` は `Session.j()` が返す制御ソケットのローカル IP で待機し、
`SendSession` は `Session.k()` から得た制御ソケットの相手 IP をクライアントに渡す。
BLE の広告やファイル一覧にある文字列から接続先を決める処理はここにはない。

- Android 17 の仮想端末で [HonorPort.java](virtual-union/codec/HonorPort.java) が
  `HmtpInitPara` の `HonorShare`、業務番号 1000、単一セッション、既定ポート 63127 を確認した。
  純正の `SendSession.g2` に `commonCmd#dfilePort:53442` を渡すとポートが 63127 から 53442 に変わり、
  続けて不正な数値を渡しても 53442 のままだった。結果は `honor_share_1000_single_63127_53442`。
  この試験で作成したセッションは起動せず、通信も行っていない。
- 受信側の `RecvSession.u2` から `HmtpServer.start` を呼ぶ経路では、
  単一セッションの設定が使われる。`onStarted` の結果が 0 のときだけメッセージ 203 を経由して
  `DfileStartServerOk` を返す。Android 側がここで別ポートを通知する処理は確認できなかった。
  送信側は開始要求時にメッセージ 211 を 5 秒後に予約し、成功応答で予約を取り消す。
- Mac 用 HonorConnect 1.0.1662 の `libhonorshare.dylib` arm64 でも
  `RecvSession::StartDfileServer` の処理（0x51c20）と `SendSession::StartDfileClient`（0x61fc0）は
  ポート指定が 0 のとき 63127 を選ぶ。`RecvSession::OnMsgStartServerDFileSucc`（0x3a124）では
  `DFILE_START_SERVER_OK` を送る。以上はこのビルドの静的な照合。
- Android の `HmtpInitPara` に暗号鍵を設定する欄は見つからなかった。単一セッションでは
  `hmtpServerWithInitParaNative` と `hmtpClientDevWithInitParaNative` が呼ばれる。
  Mac 版は `NSTACKX_DFileServerWithTargetDev` と `NSTACKX_DFileClientWithTargetDev` を使う。
  どちらでも DTCP コマンドによる鍵の受け渡しは未確認。ネイティブ内部での保護方式や初回認証からの
  鍵の引き継ぎは判断できない。バージョンや受信 ID を鍵として扱わない。

anDrop の実験コードでは既定ポートのとき成功応答 1 行を返す。別のポートに実際にバインドした場合のみ
`server_started(port=...)` がポート通知と成功応答の 2 行を返す。この順序は Android の受信可能な
コマンドを使った実験用の選択で、純正アプリ同士の通信順は未確認。
送信側は 1 行ずつ `Sender.command` に渡し、成功応答を受けてから `Sender.hmtp_port` を参照する。
相手先は同一の認証済み制御ソケットに固定する。ポートは 49152–65535 の十進 5 桁に限定し、
承認前の通知、複数指定、不正な値、開始成功後の変更はセッションごと拒否する。

### 合成データによる接続後の試験

[試験スクリプト](honor-dtcp-handoff.py) は、[Mac 内の DFile 試験](honor-dfile/README.md) と同じ
署名・ハッシュの確認とループバック制限を使う。Python の TLS-PSK 対応と cryptography が必要。

```sh
build/sandbox-venv/bin/python -B scripts/research/honor-dtcp-handoff.py
```

1. 試行ごとに生成する 32 バイトの乱数を 2 者に共有済みと仮定する。HKDF-SHA256 で用途を分け、
   メモリ内の `DTCP:Cmd` と `DTCP:Data` の両方に TLS 1.3 PSK で相互認証を行う。
   相手だけが別の乱数を持つ対照試験は、どちらの経路でも認証時に失敗した。
2. 承認後、双方が試験用乱数、受信 ID の行、プレビューの SHA-256 を使って 16 バイトの DFile 用鍵を
   個別に導出する。DTCP の制御行には鍵を載せない。乱数共有と鍵導出はこの試験だけの仕組みであり、
   純正の認証や鍵合意との互換性は示していない。
3. 既定 63127 と通知による 53442 で、Mac 版 DFile の開始、送信完了、受信完了、保存と内容照合を確認した。
   両方で 13 バイトを、53442 では追加で仮想端末試験と同じ 100 MiB の合成データを使い、
   保存後の SHA-256 が一致した。受信処理が選んだポートを送信プロセスへ直接渡さず、
   送信側が制御行から決定した値を使う。Android のポート解析試験とは別の試行。

### 隔離した Android と同じ試行で接続する

[制御の試験コード](honor-dfile/dtcp_trial.py) を Mac 内試験と
[仮想端末との試験](honor-dfile/guest_trial.py) で共有する。
`DFILE_DTCP=1` のときだけ、各試行に 2 本のメモリ内 TLS ストリームと新しい乱数を割り当てる。
両端の DTCP 処理は Mac の Python で実行する。仮想端末では
[公開 T2Stack でビルドしたプロセス](honor-android/README.md) がデータを実際に送受信し、保存を行う。

1. 送信側が一覧を送り、受信側が承認と空き容量を確認する。試験では承認を自動入力する。
   拒否と容量不足の試行はサーバー用の鍵を取得できないことを確認して終了する。
2. 受信サーバー起動後、送信側が接続できる中継用のポートを DTCP の応答で返す。
   仮想端末が送信する場合は 53442、Mac が送信する場合は Mac のループバックに割り当てた動的ポートを使う。
   Mac からは `send_batch` で固定したファイルを送る。仮想端末からは同じ合成データを端末で独立に生成する。
3. DFile の送信完了、受信完了、書き込み停止を確認し、送信側の `DfileFinishOk` を制御経路で渡す。
   Mac は `receive_batch` で検査して保存し、仮想端末は試験専用の非公開領域から新しい保存先へ移動する。
   保存したファイルのサイズと SHA-256 を照合し、送信側が `sent`、受信側が `complete` のときだけ成功とする。
4. 両側の DFile が成功しても、完了通知を受け取る前に制御が切れた試行ではファイルを公開しない。
   通知が遅れて届いた場合も同じ。転送中の切断と再送の結果は [実行手順と計測値](honor-dfile/README.md) を参照。

送信元と受信先の照合に使う SHA-256 は試験の既知データから得た値で、DTCP のメッセージには含まれない。
端末上での純正 DTCP、実機の認証、ユーザーの承認画面、無線の動作は未確認。

## ネイティブ転送との接続

[honor_dtcp_files.py](../../Sources/honor_dtcp_files.py) はアプリ側で通信相手を確認した後の
ファイル処理を担当する。`authenticated` はその確認結果を受け取る引数で、認証機能は提供しない。

1. `send_batch` には明示的に送信を許可した通常ファイルを渡す。送信中の差し替えを防ぐため、一時領域に読み取り専用のコピーを作り、SHA-256 を読み戻して照合する。送信状態は `batch.session` で管理する。
2. 受信者の許可とサーバー開始要求がそろった後に `receive_batch` を開く。HMTP サーバーには非公開の `root` だけを渡す。`HmtpServerStatesListener.onRenameFile` からは `rename_file` で一覧に含まれるファイル名を照合できる。起動成功後に `server_started` の応答を送る。
3. 送信側の HMTP クライアントが起動したら `client_started` が返すローカルパスと相手側ファイル名の 2 配列を `HmtpClient.sendFiles` に渡す。`SendSession.r` に沿って最大 500 件の 1 バッチに限定する。送信完了後に `client_finished` が返す `DfileFinishOk` を送る。この時点で相手側の保存結果は不明。
4. 受信側で書き込みを終了したら `server_finished` に結果を渡す。相手側の完了とローカルの正常終了がそろった後に `publish` を呼ぶ。失敗や切断時は両側のコンテキストを閉じ、一時領域を破棄する。
5. 公開前に一覧と保存されたファイル名・件数・サイズを照合し、シンボリックリンクと複数リンクを拒否する。別の通常ファイルへコピーして同期し、SHA-256 を読み戻し、macOS の隔離属性を確認する。既存名と衝突した場合は連番を使い、配置失敗時は今回作ったものだけを取り消す。

## 実装上の制約

- アプリ側で両経路の認証、同じ相手への紐付け、読み取り期限、切断処理を行う必要がある。ネイティブ側でも書き込み前に保存先と最大サイズを制限する。受信時には一時領域と検証用コピーの容量が必要。
- 一覧を 4 MiB、500 件までに制限。危険な名前、重複、部分一覧、送信元プロフィール画像付きの拡張、フォルダ共有、旧版は対象外。端末上のパス、URI、サムネイルは保存にも表示にも使わない。
- `trusted_sha256` は試験時などに別途確認できた照合値を受け取る。DTCP のプレビューにはハッシュが含まれない。照合値がない場合は HMTP 出力とローカル保存内容の一致を検証し、通信中の完全性は認証済み転送路に依存する。
