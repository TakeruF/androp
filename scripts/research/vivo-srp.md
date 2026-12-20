# vivo PC Suite の初回承認と SRP の照合

2026-12-16 JST。対象は [PC 連携の Mac → スマホ送信](vivo-pc-link.md)。Mac が作った初期値をスマホに渡す経路を静的に確認し、両端が同じ合成トークンを持つ段階から SRP 交換を検証した。スマホの共有画面に Mac が現れるか、正規の初回接続で同じ値が両端に届くか、対象の実機でこの経路が選ばれるかは未確認。通常版での有効化、実機接続、アカウント操作、QR 接続、保存済みトークンの利用は行っていない。

## 初回承認に必要なもの

Mac 版 7.2.1 の `updateApk` にある Android 標本を照合した。表のバージョンは APK の manifest から取得した。署名証明書の SHA-256 は全て `bcc35d4d3606f154f0402ab7634e8490c0b244c2675c3c6238986987024f0c02`。Java の行番号は中国版と ConnBase の `jadx --no-res` 出力である。復元エラーは中国版 117 件、海外版 115 件、ConnBase 25 件。

| APK | versionCode | APK の SHA-256 |
| --- | ---: | --- |
| pcsuite.apk 7.2.0.0 | 72000 | `8c64bb44a36f5263af2e369d9094fe7bb6ed9c8719af23cdfe3da0fb8c415954` |
| pcsuite-oversea.apk 7.2.0.0-oversea | 72000 | `a3d7fba6b25a43b3651abca9da377f7db71febbfbbdc15100ec4539eed26a885` |
| connbase.apk 1.0.5.5 | 1155 | `269b6f6f4f1184d107ca61ac4d88ae861eba0d776e9f3d344177a47292ec9861` |

1. Android 版の `com/vivo/connect/discovery/ScanInfo` 64、268 行は `pc_token` を接続トークンとして扱う。`com/vivo/pcsuite/m` 49–84 行の `onFoundService` で、条件を満たす PC のトークンを取得する。`connect/ConnectControlModel` 1578–1693、888–917 行に接続状態、アカウント、ユーザーの確認と承認の処理がある。
2. Mac 同梱の ConnBase 1155 の DEX に `pc_token` という文字列は見つからなかった。`com/vivo/connbase/h0/d/z4` 414 行では接続要求の `extra_info` を `customized_data` に渡している。探索応答や接続コードを認証情報には使えない。
3. 中国版・海外版の `com/vivo/pcsuite/common/netty/controller/TestController` 19–22 行で、`GET /test` は **ConnBase の versionCode が 2501 以上** で `srpSupported` を真にする。`common/util/i.a()` 10–22 行はインストール済みの `com.vivo.connbase` を参照し、取得できない場合は 0 を返す。Mac 同梱の 1155 をそのまま使うと条件を満たさない。実機のプリインストール版は異なる可能性がある。
4. Mac の `dist/electron/app-connection.js` にある `testPhoneNetStatus` と `negotiateFingerprintAndToken` は、対応端末で既に得た接続トークンを使う。Android 版 `connect/srp/SrpService` 36–90 行も開始時に同じ情報を必要とする。転送用の更新トークンと初回用の接続トークンは別の値として扱う。

### iQOO の ConnBase 3080 から分かった WLAN 経路

追加で [iQOO canoe の公開 ROM](https://github.com/el-vertedero/iqoo_canoe_dump) の [ConnBase.apk](https://github.com/el-vertedero/iqoo_canoe_dump/blob/qssi_64-user-17-CP2A.260330.023-260521075149-release-keys/system/system/priv-app/ConnBase/ConnBase.apk) を照合した。第三者によるアーカイブであり、この端末の地域や搭載 OS の版を他の機種に一般化しない。`aapt2 dump badging` は `com.vivo.connbase` 3.0.8.0（3080）、`apksigner verify --verbose --print-certs` は v3 署名を検証し、証明書の SHA-256 が上記と一致した。APK は 29,229,136 バイト、SHA-256 は `14fa60d71a39032f8bb45558a97190ffe974b93205fb63332a293c03ef1966d6`。ローカルの未追跡領域に `iqoo_connbase_3080.apk` として保持し配布しない。`jadx --no-res` の復元エラーは 18 件。以下の 3080 の略記は `com/vivo/handoff/core` 配下。

1. Mac の `LocalNetWorkMode.doWlanConnect` は LAN で選んだ端末に接続する前に `makeToken` を呼ぶ。得た値は `connectSSDP` の引数に入り、成功後に同じ値を `MobileDevice.setConnectToken` に設定する。この値と別に `connect_device2` の呼び出し用にも値を生成している。Mac の `VivoConnService.ConnectFlow.wlanDataEncryption` ではトークンと端末側の seed を確認し、`wlanBuildSendData` 0x10002f588–0x10002f984 に `seed`、`sign`、`connectType`、`pcsuiteTransfer` が現れる。
2. ConnBase 3080 の `o5/m2` 1626–1636、1509–1577 行は PC からの接続要求を処理する。画面消灯中の自動接続を拒否する分岐があり、サービス探索のコールバックと接続セッションを準備する。`e0` 1054–1084 行では `sign` と `seed` を伴う経路でアカウントの OpenID を照合し、対応する値をセッションに渡す（`t4/i` 128–135、216–221 行）。別途 `extra_info` 内の `token` を読み込む処理もある。各機種でどの分岐が実際に選ばれるかは未確認。
3. `com/vivo/connbase/connect/a` 365–367、661–663 行はセッションの同じフィールドを書き読みする。`o5/m2` 1575 行はその値を `n5/p.a.r` へ渡し、`pc_token` と元の `customized_data` を含む ScanInfo を組み立てる。`t4/t` 22–35 行は対象サービスの通知先を確認し、`w7/e` 533–540 行は ScanInfo を Gson で JSON にして `type=3` の通知へ入れる。
4. Android PC Suite 72000 の `com/vivo/pcsuite/m` 50–79 行は WLAN とクラウドの状態に応じて `ScanInfo.getToken()` を `GlobalSettings.setRemoteToken` に渡し、`businessName` を見て転送用の処理を設定し、`startConnect` を呼ぶ。この段階でユーザー承認が完了したとは判断できない。

以上から、**PC が接続要求前に生成した値を、スマホ側が初回の SRP に使う**という仮説が有力になった。この WLAN 経路で QR 読み取りを前提とする処理は確認されなかった。実機のアカウント条件、ユーザーの承認、異なる版の組み合わせで同じ経路が成立するかは、まだ検証が必要である。

[ScanInfo の合成試験](virtual-union/codec/VivoPair.java) は、3080 の公開ビルダーと同梱 Gson で PC からの通知データを構成し、72000 の同梱 Gson と `ScanInfo` の公開 getter で照合する。両 APK の DEX は別々のクラスローダーに読み込み、サービス ID、端末 ID、種別、転送用の追加データ、合成トークンの有無を比較する。接続要求そのもの、アカウント照合、サービス通知の配信、ユーザー承認、SRP への自動引き渡しはこの試験の対象外。

### 探索応答と接続要求の区別

3080 の `k7/d` 279–339 行は UDP の探索応答で `port=10179` と `version=4` を設定する。`com/vivo/connbase/wlan/ssdp/SSDPResponseMsg` 61–79 行に従い、同梱の Gson で JSON を Base64 にして `compatGsonStr` に入れる。これとは別に `a7/b` 577–579 行では TCP 10191 に接続し、`o5/m2` 61、125–132 行では ID 87654321 を PC Suite の処理へ渡す。探索応答のポートだけから認証先や転送先は決められない。

## 交換の実装と検証範囲

[Python クライアント](../../Sources/vivo_srp.py)は、合成トークンと試験用の要求関数を受け取る。探索、外部への接続、トークンの読み出しや保存は含まない。Mac の `dist/electron/app-modules.js` と Android の `P1/a` 123–175 行、`P1/b` 58–96 行に従い、2048 ビットの群と SHA-256 を使う。ID とトークンは別々にハッシュする。公開値はスクランブラーの計算時に 256 バイトにそろえ、証明の計算には先頭のゼロを除いた値を使う。

| 試験 | 確認したこと | 対象外 |
| --- | --- | --- |
| 探索応答、Android 16・17（API 36・37） | 3080 の `SSDPResponseMsg.build()` で作った 6 通を [Mac 側の判定](../../Sources/vivo_discovery.py)で照合。スマホ・タブレットごとに PC 連携単独、通常共有との併記、通常共有のみを区別し、種別・ポート・バージョン・合成 ID も一致 | 実際の UDP 送受信、共有候補の表示 |
| ScanInfo、Android 16・17（API 36・37） | 3080 の公開ビルダーから 72000 の読み取りに成功。トークンを付けた場合は合成した値と一致し、省略した場合は null。サービス ID、端末 ID、種別、転送用の追加データも一致 | LAN 接続の成立、ユーザーの承認、SRP への自動引き渡し |
| オフライン Android 16・17（API 36・37） | [試験用 Java](virtual-union/codec/VivoSrp.java) が中国版の `classes2.dex` から `P1.a`、`P1.b`、`P1.c`、`SrpAesGcm` を読み込み、誤った証明の拒否、正常な相互証明、鍵の一致を確認。純正の暗号化処理が生成した暗号文を [Mac 側の検証](vivo_srp_replay.py)で復号し、13 バイトの平文と両方の証明の一致を確認 | PC Suite のサービス起動、アカウント、端末の承認画面、実ファイル送信 |
| [Mac 内の模擬 HTTPS](../../tests/test_vivo_srp.py) | `127.0.0.1` で一時証明書を固定し、`/test` → `/srp/auth` → `/srp/verify` → 暗号化された証明書と更新トークンの検査 → 一覧と TAR の送信を連続実行。模擬スマホが 13 バイトの `anDropFixture` を TAR から読み出して照合 | 純正の HTTP サーバー、実 LAN、スマホ実機への保存 |

Android 側は APK と署名、DEX のサイズ 8,611,788 バイトと SHA-256 `49709d025631f55de5fa49ce375f5942512f6d69447c2d1d595ee9d64fb8a2a1` を照合する。再計算できるように Android 試験のクライアント側だけは公開の合成入力を使い、サーバー側で生成したチャレンジを受ける。ホストが取り出す試験データには生のトークンや共有鍵を含めない。模擬 HTTPS のクライアント側は毎回新しい乱数を使う。トークン欠落時は通信を開始せず、対応条件の不一致、異常な公開値、異なるトークン、過去の確認応答や書き換えた結果を拒否することもテストした。

## 接続要求から転送確認までの連続試験

Android 16・17（API 36・37）のオフライン仮想端末と Mac で、以下の処理を同じ試行の中で完了した。事前の探索試験とは別に、PC 連携の相手を選択済みの段階から開始する。

1. [Mac 側](vivo_link.py) が毎回新しい合成値を作り、接続要求のフレームを生成する。[ConnBase の判定](../../Sources/vivo_connbase.py)で宛先のサービスと要求種別を照合する。ユーザー承認とアカウント確認は試験の前提として模擬し、合成値は要求とは別に渡す。要求に追加した `labApprovalDigest` は取り違え検出用で、純正の認証フィールドではない。
2. [仮想端末側](virtual-union/codec/VivoLink.java) が長さを確認し、ConnBase 3080 の Gson と Payload を使って要求を読む。サービス、識別子、要求種別、転送指定、合成値のダイジェストを照合し、3080 のビルダーと PC Suite 72000 の `ScanInfo` を経て、`getToken()` の戻り値から純正 SRP の検証用データを作る。
3. Mac 上で一時証明書を固定した `127.0.0.1` の模擬 HTTPS サーバーが `/test` に応答する。`/srp/auth` と `/srp/verify` はクライアントの要求を仮想端末の試験アプリ専用ファイルに渡す。Android 側で PC Suite の SRP 処理がチャレンジの生成、証明の検証、相手への証明の生成を担当する。Android 側で新たに合成した更新トークン、一時証明書、指紋を同梱の AES-GCM で暗号化する。共有鍵は仮想端末から取り出さない。
4. Mac クライアントが暗号化された応答を検証・復号し、受け取った指紋と更新トークンを [送信処理](../../Sources/vivo_pc_upload.py)へ渡す。模擬 HTTPS サーバーは両方の POST のトークンを Android 側のダイジェストと照合する。最初の試験では一覧と TAR のタスク ID、ファイル名、13 バイトの内容を Mac で確認した。追加試験では同じ一覧と TAR を仮想 Android に渡して保存まで確認した。

仮想端末には外部ネットワーク接続を与えていない。HTTPS を受信したのは Mac 上の模擬サーバーである。純正のアカウント認証、ユーザー承認画面、無線での端末間通信、実機側の保存は未確認。

### 仮想 Android の PC Suite で TAR を保存する

Android 16・17（API 36・37）では初回の接続要求から保存後の受領確認まで、以下の 2 試行がそれぞれ成功した。試行ごとに新しいセッション、合成トークン、一時証明書、タスク ID を使用した。

| ファイル | 送信内容 | 非圧縮 TAR |
| --- | ---: | ---: |
| `test.txt` | 13 バイト | 2,048 バイト |
| `test.txt`、`日本語.txt`、`中文.txt`、`空.txt`、`block.bin` | 13、19、16、0、513 バイト、計 561 バイト | 6,144 バイト |

1. [Mac 側](vivo_link.py)で POST された TAR の項目名、種別、サイズ、内容を合成データと比較し、送信した一覧と同じ TAR を試験アプリの専用領域へ渡す。転送に使うのは仮想端末のテスト用 ADB 経路である。
2. [VivoTar](virtual-union/codec/VivoTar.java) は PC Suite 72000 同梱の Gson で `DropUploadFilesInfo` を読み取る。同梱の TAR リーダー `R5.d` でも各項目を再確認し、同梱 Netty の `EmbeddedChannel` を通して純正の `FileManagerHttpUploadHandler` に TAR を渡す。追加で読み込む `classes3.dex` は 5,265,096 バイト、SHA-256 は `4e792fb8477cf43ffd8a79d78fe67880b885cb05fc088cb417b46908233e1edf`。
3. [保存先アダプター](vivo-tar/VivoOutputPath.java) は試験アプリ内の新規ディレクトリに合成ファイル名だけを許可する。純正ハンドラーが展開・保存を行い、`FileManagerChunk` の開始、ファイルごとの開始・保存完了、`onEnd(true)` を確認する。保存済みファイルをすべて開き直し、内容と件数を比較する。Mac 側でも各ファイルの SHA-256 を照合する。
4. 保存を確認した場合だけ、試験側が純正の `Rely` を使って受領結果を構成する。Mac 側でステータス、タスク ID、ファイル名、件数、個別サイズ、合計サイズを照合した。ハッシュは試験専用の記録であり、純正の受領結果に含まれる仕様は確認されていない。

Android 16・17（API 36・37）では追加で、PC Suite 72000 の `HttpResponseUtils.responseSuccessObject` を同梱 Netty のメモリ上の通信路で実行した。どちらの試行でも純正処理が生成した応答が HTTP 200 であることを確認し、その JSON 本文を Mac の模擬 HTTPS サーバー経由で送信処理に返して照合した。ログは `android_saved → android_http200 → receipt` の順で完了した。

通常の保存先を決める `PcSuiteApplication`、共有ストレージの権限、メディア登録、端末通知、純正サーバーの HTTP ルーティングは実行しない。試験アプリの専用領域は仮想端末とともに削除される。

### 旧版・拒否・途中切断と再試行

[独立した Python のスマホ役を使った試験](../../tests/test_vivo_link.py)は、上記と同じ Mac クライアント、証明書固定、模擬 HTTPS サーバーで行った。

- `/test` の応答を Mac 同梱の 1155 相当にすると SRP 前に停止した。3080 相当では SRP に進んだ。この比較は Android 版の `TestController` の条件を模擬したもの。
- 承認を拒否すると HTTPS 要求なしで停止した。端末役だけが異なる初期値を使うと `/srp/verify` で拒否し、一覧とファイルは届かなかった。
- 5 件の受領確認ではタスク ID の不一致、空ファイルのハッシュ欠落、内容のハッシュ不一致をそれぞれ検出し、完了を報告しなかった。
- TAR の先頭 512 バイトだけを読み、接続を強制終了した。クライアントは受領完了を報告しなかった。次の試行では接続要求、SRP の公開値、更新トークンがすべて新しくなり、各 HTTPS 要求に 25 ミリ秒の待ち時間を加えても転送と受領確認が完了した。やり直しは試験側が指示した。中断位置からの再開や実際の低速 Wi-Fi の再現は含まない。

### 100 MiB の分割受信と切断後の再送

2026-12-17 JST。[大容量の試験](vivo_stream.py)は `VIVO_LARGE=1` を指定した場合にのみ、1 件と 5 件の試験に続けて実行する。各 64 KiB の先頭 8 バイトに開始位置を入れた `androp-large.bin` を生成する。合計 104,857,600 バイト、SHA-256 は `5fb2b1b6ac834da3bdfd7b954fb5970d98d6be12cbdba2d03906a418dec7282b`。

1. [Mac の試験](vivo_link.py)で PC 共有の接続要求、合成の承認、SRP、証明書固定を経て、通常の送信処理で非圧縮 TAR を POST する。Mac 内の模擬 HTTPS サーバーで TAR ヘッダーとデータを 64 KiB ずつ照合する。TAR は専用の一時ファイルを経由し、オフライン仮想端末に ADB で渡す。中継前後の TAR の SHA-256 を照合する。実際のスマホまで HTTPS で接続する試験ではない。
2. 最初の試行ではヘッダー 512 バイトとファイルの先頭 2 MiB までを渡す。[仮想端末の受信試験](virtual-union/codec/VivoTar.java)で PC Suite 72000 の `FileManagerHttpUploadHandler` に Netty の `DefaultHttpContent` を順に送り、進捗通知を確認したところで `LastHttpContent` を渡さず通信路を閉じる。受信失敗と保存完了通知がないことを確かめてから、Mac 内の HTTPS 接続を切断する。
3. 新しい承認、証明書、SRP 交換、タスク ID と別の保存先で先頭から送り直す。全体で 104,859,136 バイトの TAR を渡す。受信処理からの完了通知、保存したファイルのサイズと SHA-256、PC Suite の応答処理が生成した HTTP 200 とタスクに対応する受領結果を検査する。

Android 16（API 36、4 KiB ページ）と Android 17（API 37、16 KiB ページ）の双方で、先頭 2,097,152 バイトの進捗通知の後に `onEnd(false)` を確認した。Android 17 では初回に長さだけを測定したため、再試験でファイルの有無も調べた。両 OS とも中断後に試験用の保存先に対象ファイルは残っていなかった。受領結果は返さず、送信側も接続エラーを検出した。どちらも新しいタスクで 104,857,600 バイトの保存と `onEnd(true)` を確認し、保存後の SHA-256 は上記の値と一致した。PC Suite の HTTP 200 と受領結果の照合も通過した。

[ホスト側の回帰試験](../../tests/test_vivo_stream.py)では、古いタスク、ハッシュ不一致、順序違い、重複、終端の欠落・余分なデータも調べる。再送は試験側が明示的に開始する。純正の共有画面に PC が現れるか、端末が初回の承認をどう扱うか、実際の無線接続の品質は評価しない。

### Mac 版 7.2.1 の SRP 処理との比較

追加の [Mac 側照合](vivo_mac_codec.py) は、署名済みの `/Applications/pcsuite.app` を読み取り、`app.asar` 内の `dist/electron/app-modules.js` と、そこにある SRP、群定数、ハッシュの 3 モジュール（6852・6853・6854）の SHA-256 を固定値と比較する。一致した数値処理だけを Node.js 22.20.0 の別プロセスに渡して実行する。アプリ本体、Electron、ネットワーク用モジュール、アカウントの読み出しは含まない。純正ソースのコピーは保存しない。

この比較には [単独の SRP 試験](virtual-union/codec/VivoSrp.java) の公開の試験用データを使う。Mac 版の `newClientWithSecret`、`credentials`、`generate`、`serverOk` で初回メッセージ、クライアント証明、サーバー証明、誤証明の拒否を検査する。導出した鍵で Node.js の AES-GCM を使い、13 バイトの固定値まで復号する。Python の模擬スマホと、仮想 Android 16・17（API 36・37）上の PC Suite 72000 がそれぞれ作成した応答で全項目が一致した。接続要求からの連続試験では、Mac のクライアントは引き続き Python 版を使用する。

## 再現手順

リポジトリ直下で実行する。Android 試験には [仮想環境の準備](virtual-union/oem.md) と表の中国版 APK が必要。APK はリポジトリに含めない。

```sh
PYTHONPATH=tests build/sandbox-venv/bin/python -B -m unittest test_vivo_srp test_vivo_link
PYTHONPATH=tests build/sandbox-venv/bin/python -B -m unittest test_vivo_stream
bash scripts/research/virtual-union/oem.sh 36 /Applications/pcsuite.app/Contents/Resources/updateApk vivo-srp
bash scripts/research/virtual-union/oem.sh 37 /Applications/pcsuite.app/Contents/Resources/updateApk vivo-srp
```

Mac 版の署名・モジュール照合を含める場合は `VIVO_MAC_CODEC=1` を指定する。`first-link` にも同じ指定が使える。

```sh
PYTHONPATH=tests VIVO_MAC_CODEC=1 build/sandbox-venv/bin/python -B -m unittest test_vivo_srp.VivoSrp.test_guest_transcript_detects_changed_proofs_or_ciphertext
VIVO_MAC_CODEC=1 bash scripts/research/virtual-union/oem.sh 37 /Applications/pcsuite.app/Contents/Resources/updateApk vivo-srp
```

ScanInfo、探索応答、1 件と 5 件の保存までの連続試験を含む合同試験は `first-link` で実行する。`iqoo_connbase_3080.apk` と他社の検証用標本を同じフォルダに置く。PC Suite は既定で Mac 版の `updateApk`、または `VIVO_APK_DIR` から読む。

```sh
bash scripts/research/virtual-union/oem.sh 36 build/lightweight-13907 first-link
bash scripts/research/virtual-union/oem.sh 37 build/lightweight-13907 first-link
VIVO_LARGE=1 bash scripts/research/virtual-union/oem.sh 36 build/lightweight-13907 first-link
VIVO_LARGE=1 bash scripts/research/virtual-union/oem.sh 37 build/lightweight-13907 first-link
```
