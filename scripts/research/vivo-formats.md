# vivo のファイル分類と写真のプレビュー

2026-12-17 JST。中国版 VivoShare 4.0.90000.4（PD2224）、Mac 版 PC Suite 7.2.1、同梱の Android 版 PC Suite 7.2.0.0 を調べた。APK の出所と署名は[標本一覧](vivo-native-receiver.md)、Mac 版は[標本情報](mac-share-evidence.json)を参照。純正アプリの QR 接続やアカウントは使っていない。

## VivoShare の送信前通知

[送信時の分類](../../Sources/vivo_pc_formats.py)は各ファイルに `name`、`size`、`mimeType` を付け、さらに選択全体の `mimeType` と種類別の件数・バイト数を通知する。ファイルの中身を変換したり、受信側の保存先を指定したりする項目はない。

| 選択順 | 各ファイルの MIME | 全体の MIME | プレビューの対象 |
| --- | --- | --- | --- |
| PDF | `application/pdf` | `document/*` | なし |
| JPEG | `image/jpeg` | `image/*` | 先頭の JPEG |
| JPEG、PNG | `image/jpeg`、`image/png` | `image/*` | 先頭の JPEG |
| JPEG、PDF | `image/jpeg`、`application/pdf` | `application/octet-stream` | 先頭の JPEG |
| PDF、JPEG | `application/pdf`、`image/jpeg` | `application/octet-stream` | なし |
| TXT | `text/plain` | `document/*` | なし |

- PD2224 の `VivoShareServicePool` は通常共有と PC 共有で `c6.b.b` の集計を利用する。`AsyncService` の `sendRequest` には `TaskInfo` が入る。ファイルを渡す経路では `c6.a.b(File)`、`TaskInfo.FileItem.d`、`com.vivo.share.utils.o` がファイル名と拡張子から MIME を決める。コンテンツプロバイダ由来の値は別途検証が必要。
- `vivoOptionalParams` には画像、動画、音声、文書、その他の件数とサイズを格納する。文書のキーは `documentsCount` と `documentSize`。文書の判定には TXT、PDF、Word、Excel、PowerPoint の拡張子に対応する MIME を使う。単一種の動画と音声ではそれぞれ `video/*`、`audio/*` を通知する。
- 純正側は先頭の画像または動画を最長辺 200 px の範囲でプレビューにする。anDrop では静止画のみに対応し、画像を再エンコードできたときだけ `thumbnail` に `/thumbnail?taskId=…`、`thumbnail_width` と `thumbnail_height` に実際の寸法を入れる。PC 用の[参照送信](../../Sources/vivo_pc.py)は既定で無効。呼び出し側が認証済みの同じ相手と同じタスク専用の一時経路を指定した場合だけ、承認前の JPEG 取得を許す。受信した任意の URL へアクセスしない。

## PC Suite のファイル管理

Mac からスマホへ TAR で渡す[ファイル管理の送信](../../Sources/vivo_pc_upload.py)は別の形式を使う。`dist/electron/main.js` の `getDirectoryUploadInfo` は写真と PDF でも `fileType` に `UNKNOWN` を設定し、`mimeType` に各ファイルの MIME を入れる。Mac で受け取る際の `getFilesQuantifierAndType` は、`fileType` が未指定または `UNKNOWN` の場合に拡張子で判断する。PDF は `PDF_SET` と判別され、通知には `File`、画像のみなら `Image`、画像と PDF の混在なら `File` が返る。この判定から実際の表示や開くアプリまでは分からない。

Android の `com.vivo.pcsuite.common.netty.controller.DropUploadController` はファイル名から拡張子一覧を作る。保存後の `onEntryFinish` と `onEnd` は 500 件ごとと残りのパスを `MediaScannerConnection.scanFile` に渡す。ここで MIME の引数は `null`。スキャン完了時の URI を検証せず処理を進めるため、転送結果だけではアルバムへの登録を確認できない。純正アプリでの表示、iQOO 固有の差、実機での発見・承認・保存は未確認。

## 検証

通常の [build.py](../../build.py) で生成する `build/anDropLivePhoto` と Python 環境を使う。Mac 版の追加試験にはインストール済みの上記バージョンと Node.js 22.13 以降が必要。`codesign --verify` と JS の SHA-256 を照合し、分類に必要な関数だけを制限モードで実行する。内包する他のアプリの署名はこの試験の対象外。Android の準備は [PC 共有の手順](vivo-pc-guest.md#再現手順)を参照する。

```sh
PYTHONPATH=tests VIVO_MAC_CODEC=1 build/sandbox-venv/bin/python -B -m unittest test_vivo_pc_formats test_vivo_pc_upload
bash scripts/research/virtual-union/oem.sh 37 build/lightweight-13907 vivo-pc
bash scripts/research/virtual-union/oem.sh 36 build/lightweight-13907 vivo-pc
```

- [Mac の分類試験](vivo_mac_formats.py)は PDF、JPEG、JPEG と PNG、画像と PDF の両順序、HEIC、WebP、MP4、MP3、ZIP の 10 ケース。[HTTPS の試験](../../tests/test_vivo_pc_formats.py)では相手違い、タスク違い、パラメータ重複、辞退後の再取得を拒否した。[TAR 送信試験](../../tests/test_vivo_pc_upload.py)では証明書を固定したループバックで 4 種類の合成データを送信し、MIME と展開後のバイト列を確認した。
- [Android の試験](virtual-union/codec/VivoPc.java)は [anDrop の通知](vivo_pc_guest.py)を純正の Gson と `TaskInfo` に読み込ませ、Parcelable 往復後に各項目を取り出す。純正のファイル読み取り処理を別途実行し、名前、サイズ、MIME、種類判定から求めた集計と照合する。プレビューのパスと寸法も確認する。表の 6 選択に加え、HEIC、WebP、MP3、MP4、ZIP、BMP、TS、M4A、WAV、CSV は拡張子だけを調べる 1 組の対照試料とした。Android 16（API 36）と 17（API 37）の隔離した仮想端末で各 7 組 19 件が一致した。純正アプリの送信画面や動画のデコードは試験していない。
