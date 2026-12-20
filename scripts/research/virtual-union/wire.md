# 仮想 Android と Mac の間で送信・受信を検証する

追加の [Wi-Fi Direct 経由の試験](handoff.md)は、この試験で使う通信アプリに専用の接続処理を加え、仮想端末を 2 台使用する。

2026-12-14 JST。Apple Silicon の Mac でソース版の [anDrop エンジン](../../../Sources/engine.py) と仮想 Android を接続した。初回は改行なしの `anDropFixture.txt`（13 バイト）だけを使用した。12 月 17 日に PDF と写真の試験を追加した。テスト用の受信先は一時ディレクトリおよび使い捨ての仮想端末内に限り、ユーザーのダウンロードフォルダや信頼リストは使わない。

## PDF と写真を Android に保存する追加試験

[Mac 側の試験](wire_trial.py)は、[模擬広告からの宛先選択](selection.py)を経てアプリの送信処理を使用する。別ブランドで同名の 2 台を検出し、2 台目の ID を指定する。選択時に誤ったブランドと形式も試験用に渡し、選んだ相手の広告と組み込み試料から送信内容が決まることを確認する。Bluetooth 相手は模擬し、暗号化された最初の形式宣言と件数を確認する。通信先は使い捨ての仮想 Android だけに限定し、ADB 経由のループバックで TLS、WebSocket、HTTPS を使用する。各試行で別の証明書を使用し、Android 側で照合する。

| Mac の試料 | Xiaomi | vivo | HONOR |
| --- | --- | --- | --- |
| PDF | なし | なし | なし |
| JPEG | PNG | JPEG | JPEG |
| JPEG + PNG | PNG | JPEG | JPEG |
| JPEG + PDF | なし | JPEG | なし |
| PDF + JPEG | なし | なし | なし |

表中の形式は受信確認用のプレビューを示す。本体ファイルは元の形式を維持する。

- [受信用の試験アプリ](wire/FormatTrial.java)が送信要求の種類、件数、サイズ、ファイル順、vivo の内訳を確認する。プレビューがある場合、タスクと照合した相対パスで ZIP の前に取得し、Android の BitmapFactory で復号する。200 × 130 px の実寸と形式に加え、JPEG の丸めを考慮して 5 本の色帯の中心を検査する。
- ネットワーク権限のない[別の試験アプリ](codec/Probe.java)が、受信した要求と ZIP を対象メーカーの APK の処理と照合する。Xiaomi は Mission のサムネイル寸法を含む Parcel 往復と Android 標準の ZIP 読み取り、vivo は TaskInfo と k2.b、HONOR は pa3 と zc3 を使用する。[各メーカーの処理](codec/ExtraOffers.java)に加えて、試験アプリが ZIP の各項目の名前、長さ、順番、SHA-256 を固定値と照合する。
- MediaStore の画像またはダウンロードに試験アプリ自身が新しい行を挿入し、書き込み後に公開する。各 URI の表示名、MIME、サイズ、公開状態を問い合わせてから再度開く。画像は 320 × 208 px と色帯、PDF は PdfRenderer で 1 ページと寸法を確認する。PDF + JPEG の各組では最初の 1 バイト書き込み後、または先頭の行だけ公開した時点で中断し、削除を確認してから再試行する。終了時には自分で作った行だけを削除し、それぞれ 0 件になったことを確かめる。全処理後に受領通知と応答を確認し、Mac はタスク ID、再読後のハッシュ、件数、順序、プレビューの有無を照合する。

この試験では純正アプリの承認画面は起動しない。受信先の選択、プレビュー取得、MediaStore 登録と削除は試験コードで行うため、メーカー固有のアルバムへの自動登録、端末の探索や実際の無線接続は判定できない。

### 2026-12-17 JST の結果

| 仮想端末 | 送信・受領応答 | 保存後の再読・SHA-256 一致・削除 | プレビューの復号 | 保存中断後の削除 |
| --- | ---: | ---: | ---: | ---: |
| Android 16（API 36） | 15 / 15 | 24 / 24 | 7 / 7 | 6 / 6 |
| Android 17（API 37） | 15 / 15 | 24 / 24 | 7 / 7 | 6 / 6 |

表は最初にブランドを指定して送信処理から開始した試験の結果。各 OS で残り 8 組にはプレビューの宣言も取得要求もなかった。PDF のみの 3 組、Xiaomi・HONOR の写真と PDF の混在 4 組、vivo の PDF が先頭の混在 1 組が該当する。Mac 側の[異常時の照合試験](../../../tests/test_virtual_media.py)は、古い応答、ファイルの重複や欠落、順序の不一致、ハッシュや形式の誤り、プレビューの取得時点や回数のずれ、後始末の不足を検出した。

API 36 では従来の 13 バイトの拒否 1 件と各種往復 10 組も再試験した。API 37 は追加試験のみ実行した。いずれも終了時に一時 AVD の削除を確認した。

その後、API 37 の新しい仮想端末で、同名の別候補を含む模擬広告から選択、送信、保存、最終応答までを通した。表とは別に 15 組すべて成功し、24 ファイルを再読・削除、7 個のプレビューを復号し、保存中断 6 件の削除を確認した。選択した端末だけに一度接続して送信したことを確認し、画面終了用の最終イベントは受領数に加えていない。現在の再現コマンドはこの宛先選択の段階から開始する。

### 最終書き込み時の受領判定を修正した後の再試験

上記の API 37 の宛先選択試験後、Mac 側で ZIP の末尾を書き込んだ直後に届く受領通知の扱いを変更した。12 月 17 日に、この修正を含む [送信処理](../../../Sources/engine.py)（SHA-256 `f0588a32fb231ef640ea5661cafd15ea93503367a6a7beaf13453e06366f33ba`）を使い、新しい仮想端末の Android 16（API 36）と Android 17（API 37）でそれぞれ `WIRE_MEDIA=only` を再実行した。

両 OS とも同名の候補からの選択を含む 15 組がすべて完走した。各 OS で 24 ファイルの再読・ハッシュ照合・削除、7 個のプレビュー復号、6 件の保存中断後の削除を確認し、15 組それぞれの結果が両 OS で一致した。どちらも終了時に一時 AVD を削除した。この回は最終書き込み中の通知を意図的に発生させていない。そのタイミングを制御する試験は [Mac 内の結合試験](../../../tests/test_send_integration.py)に含まれる。

## 13 バイトの往復で分かったこと

[3 標本の由来とバージョン](oem.md)は固定データの試験と同じ。各メーカーの APK が担当する処理を下表に示す。送信要求は各回に Mac が新しく作り、タスク ID も毎回変わる。

| 標本 | Mac から届いたデータに対する確認 | Mac へ返すデータの作り方 |
| --- | --- | --- |
| Xiaomi Mi Share 5.5.0 | 試験コードが要求の各項目を取り出し、APK の Mission を生成。Parcel への書き込みと復元を照合。ZIP は Android 標準の ZipInputStream で読み取った | 送信用の D1.a$d と D1.m に合わせ、標準 ZipOutputStream で圧縮レベル 0、サイズ指定、番号付き相対名を再現 |
| vivo PD2224 4.0.90000.4 | APK の Gson と TaskInfo で要求本文を読み取り、7 項目を照合。k2.b で ZIP の名前、サイズ、本文、CRC32 を照合 | APK の o2.a と o2.b を実行。試験コードがラベル、サイズ、CRC32、任意の更新日時を指定し、出来上がったバイト列をそのまま送信 |
| HONOR HnNearby 16.0.0.21 | APK の pa3 でメッセージ種別、番号、要求名、本文を読み、試験側で JSON 全項目を照合。zc3 で ZIP の名前、サイズ、本文、CRC32 を照合 | l51$a の 1 ファイルの場合に合わせ、標準 ZipOutputStream で圧縮レベル 0、ファイル名のみを再現 |

各送信要求と各 ZIP はその都度 3 社分のチェックを通す。Wi-Fi の確立後を想定し、[過去の制御フレーム比較](../union_control_replay.py)に合わせてバージョン 1 を先に交渉した。Xiaomi の場合は受け側が TAR を要求しても、実際の応答の Content-Type が ZIP なら ZIP として読めることを確認した。TAR 自体の送受信は行っていない。

### 結果

Android 16（API 36、4 KiB ページ）と Android 17（API 37、16 KiB ページ）の両方で、下記 5 通りの往復と受信拒否 1 件を確認した。終了直前の一時ディレクトリの使用量は順に 1,158,988 KiB と 1,174,992 KiB。SDK、イメージ、入力 APK は別途必要。

| Android 側の返送条件 | 返送サイズ | Mac で完了した受信処理 |
| --- | ---: | --- |
| vivo 下位クラスで名前だけを指定した対照 | 60 B | 試験用の単一ファイル受信 |
| vivo の架空の絶対パスと 13 桁の更新日時 | 102 B | 試験用の単一ファイル受信 |
| vivo の架空の MediaStore URI | 75 B | 試験用の単一ファイル受信 |
| Xiaomi の設定を再現した 0/ 付き ZIP | 170 B | 通常の ZIP 受信 |
| HONOR の設定を再現した ZIP | 166 B | 通常の ZIP 受信 |

成功条件は Android と Mac の保存内容の一致と双方向の完了通知、応答の確認。SHA-256 は `dfc935044cbbecf8aad83eb9391e7d0be7fda9dc7dd51b34185b5a9e1246b193`。拒否試験では送信要求の後に Android が type 3 を返し、応答を確認。ダウンロード要求と Android での保存はともに 0 件。試験送信時にはこの拒否と通信の失敗を区別する。

### OPPO の他社向け送信順序による追加試験

[OShare 17.25.5](../oppo-cross-brand.md) の WebSocket 接続後の順序を `oppo_union` で再現する。[Android 側の試験サーバー](wire/ReturnServer.java)は500ミリ秒待ってから `action:0:versionNegotiation` で版1を提案し、次も同じ番号の `action:0:sendRequest` でファイルを提案する。Mac に要求していない `ack:0:wlanBandwidth` が先に届くと試験は失敗する。

この試験は OPPO の送信サービスを起動しない。受信者の承認を模擬し、Android 標準の ZIP で本文と終了通知を確認する。ZIP の形式や相手機が返す版は実機測定ではない。拒否時にダウンロードしないことと、通常の OPPO で帯域応答を維持することは[別の回帰試験](../../../tests/test_oppo_cross_replay.py)で確認した。

2026-12-14 JST。API 36 と 37 の両方で、提案の応答番号 0、166 バイトの試験用 ZIP、展開後の13バイトの SHA-256 一致、終了通知の応答を確認した。転送部分は Mac 上のソース版エンジンとゲスト内の試験サーバーを接続した。実機の OShare アプリが一覧から相手を選択し Wi-Fi Direct へ移る過程は含まない。

### vivo の通常 ZIP との違い

PD2224 の e6.c はファイルの絶対パス、またはデコードされた URI をエントリー名にする。ファイルの更新日時が 0 でない場合はミリ秒の文字列を追加する。今回は相手を vivo と判定しない場合の CRC32 付き分岐を試した。URI には表示名が付かない場合があり、この試験の URI も数字で終わる。

o2.b の出力には ZIP の中央ディレクトリがない。上の 60 バイトを通常の受信処理で再生すると、内容確認済みの 1 件は保存されたが、全体は TruncatedDataError で終了した。既存の受信処理は転送中に検証できた個々のファイルを残す仕様である。絶対パスと URI は通常の ZIP では引き続き拒否される。

[試験用の受信処理](../../../Sources/android_files.py)は明示的に `Engine.receive(..., vivo_union=True)` を呼んだときに限って使う。通常の受信経路、ブランド表示、ZIP の検査失敗のいずれからも自動で切り替わらない。承認済みの安全な名前 1 件、宣言サイズ、ローカルヘッダ、CRC32、終端、保存後の読み戻しを検査する。絶対パスは Android のエミュレートストレージ配下で末尾の名前が一致する場合に限定。MediaStore の数値 ID を持つ URI は送信元のラベルとしてのみ扱う。URI を開いたり、相手のパスを保存先に使ったりしない。[異常系のテスト](../../../tests/test_vivo_union_archive.py)も参照。

## 試験の範囲

- [Mac 側](wire_trial.py)は仮想の 9999 サービスで接続情報の交換を模擬する。データは ADB のループバック転送を経由し、実際に TLS 上の WebSocket と HTTPS を通る。Mac の試験送信と通常の受信処理を呼び出し、承認は固定データについてのみ自動化した。
- [Android 側の通信アプリ](wire/Link.java)は試験用。受信時に Mac の一時証明書を照合し、返送時には [一時 TLS サーバー](wire/ReturnServer.java)を起動する。メーカーのコードを実行する[別のアプリ](codec/Probe.java)にネットワーク権限はない。Android の純正共有画面、メーカーの通信サービスや接続認証は動かしていない。
- [仮想 BLE の 9954 読み取り](README.md)と[仮想 Android 間の Wi-Fi Direct](../virtual-p2p/README.md)は独立した試験。実機の 9953 への書き込み、Mac と端末のグループ形成、標準共有からの双方向転送は未確認。REDMI K90 で互いに表示されない問題の解決を示す結果ではない。

## 再現

[元の手順](oem.md)と同じ APK 3 本、Android SDK とシステムイメージ、anDrop の Python 環境が必要。Python の既定は build/sandbox-venv/bin/python。別の場所なら環境変数 WIRE_PYTHON で絶対パスを指定する。[ビルドスクリプト](wire/build.sh)は Gradle キャッシュ内の OkHttp 4.12.0、Okio JVM 3.6.0、Kotlin stdlib 1.9.0、JUnit 4.13.2、Hamcrest Core 1.3 と、下記の MockWebServer 4.12.0 を使用する。MockWebServer が未取得なら、リポジトリ直下から一度だけ次を実行する。ビルド時に SHA-256 を照合する。

~~~sh
mkdir -p build/virtual-wire-13907
curl --proto '=https' -fsSL --max-filesize 524288 --max-time 30 \
  -o build/virtual-wire-13907/mockwebserver-4.12.0.jar \
  https://repo.maven.apache.org/maven2/com/squareup/okhttp3/mockwebserver/4.12.0/mockwebserver-4.12.0.jar
~~~

同じポートを使うため、1 台ずつ起動する。標準では従来の 13 バイトの往復を行う。追加試験だけなら `WIRE_MEDIA=only`、両方を行う場合は `WIRE_MEDIA=1` を指定する。画像を生成するため、追加試験では通常のビルドから `build/anDropLivePhoto` が必要。

~~~sh
WIRE_MEDIA=only bash scripts/research/virtual-union/oem.sh 36 build/lightweight-13907 wire
WIRE_MEDIA=only bash scripts/research/virtual-union/oem.sh 37 build/lightweight-13907 wire
~~~

テスト専用の仮想端末で機内モードと外部経路の切断を確認してから、対象 APK の SHA-256 と署名証明書を照合する。試験終了時にその端末、試験アプリ、鍵、送受信した一時ファイルを削除する。
