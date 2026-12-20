# MiShare の PDF・写真・複数ファイルの形式宣言

## 本体の互伝試験（Union）

MiShare 5.5.0 の Union は WebSocket の `sendRequest` に選択全体の `mimeType` を 1 個入れる。Android の `FileTransferConfig.fromClipData` は content URI の場合は ContentResolver、file URI の場合は拡張子で MIME を調べる（0x36d40c、0x36d49a）。以下は `classes.dex` の 0x36d4a6〜0x36d4f2 にある選択全体の判定と、それを使う [anDrop の Union 試験コード](../../../Sources/xiaomi_mta_formats.py)の対応。

| ファイル選択 | MIME | 画像プレビューの候補 |
| --- | --- | --- |
| PDF 1 件 | `application/pdf` | なし |
| JPEG 1 件 | `image/jpeg` | 先頭の JPEG |
| JPEG、PNG の順 | `image/jpeg` | 先頭の JPEG |
| PNG、JPEG の順 | `image/png` | 先頭の PNG |
| 写真と PDF、または PDF と写真 | `*/*` | なし |

純正の複数選択は、画像と動画だけの場合に先頭の具体的な MIME を維持し、それ以外は `*/*` にする。anDrop は拡張子の判定に失敗した場合も `*/*` とする。試験で生成するのは固定試料の静止画だけで、動画のサムネイル生成は行わない。

* 送信側 `ConnectivityService$k$p.c` は遅延処理時に `fromClipData` から `Mission` を更新する（0x393994、0x3939d4）。`D1.m.Y` は `fileName`、`mimeType`、`fileCount`、`totalSize` をトップレベルへ書く（0x19a698〜0x19a6ca）。ファイル一覧の配列は使わない。送信元 URI を連結した `fileUrl` は受信側 `D1.e$a.e` が空でも処理できるため（0x19524e〜0x195264）、anDrop は含めない。
* 純正は `FileTransferConfig$d.f` で画像を PNG に圧縮する（0x36d162）。画像データがある場合に限り `thumbnail` に `/thumbnail?taskId=<taskId>`、`thumbnail_width` と `thumbnail_height` に画像の実寸を入れる（0x19a726〜0x19a756、0x19840a）。受信側がこの画像を取得する場合、`D1.e$f.run` が接続先とタスク ID から HTTPS の URL を構築して GET する（0x19693e〜0x19694e、0x19845e）。
* [本体の転送試験](../../../Sources/transfer_trial.py)では固定の JPEG と PNG から長辺 200 ピクセル以下の PNG を作り、生成できた場合だけ寸法と取得先を付ける。これらは WebSocket の項目で、前段にある OShare の BLE メタデータとは別に設定する。

## 研究用の Lyra 経路

[検証用の送信処理](xiaomi_fixture.py)で、順序を維持した試料ごとに名前、バイト数、ID、SHA-256、MIME を組み立てる。MIME は anDrop の[拡張子表](../../../Sources/file_types.py)を使い、判定できない場合は `application/octet-stream` にする。JPEG と PDF の同時送信でも、各項目は `image/jpeg` と `application/pdf` のまま。新経路では一覧全体に単一の MIME は設定しない。以前のテキストと ZIP で固定したバイト列は相互運用の回帰試験用に維持している。

プレビューは初期状態で無効。明示されたときだけ、先頭 3 件の JPEG と PNG を Mac 側の[画像処理](../../../Sources/photo_preview.py)で縮小し、圧縮し直した JPEG をそのファイルの項目に添える。承認前に画像内容が相手に届くため、本試験では[固定の色見本](../../../Sources/trial_samples.py)に限定している。元画像を添付する代替処理はない。変換失敗時にはプレビューと対応フラグを両方とも省く。256 ピクセル、32 KiB はこの生成処理の上限。写真、PDF ともファイル本体を変更しない。

### 形式と表示データ

[対象 APK](versions.md) の 3 版で FileInfo のフィールド番号が一致した。以下のオフセットは 5.5.0 の classes.dex 先頭から数えた 16 進数。

| フィールド | 動作 |
| --- | --- |
| FileInfo 5 `mimeType` | 受信側 `S1.j.F` が 0x1caee0 で読み、各ファイルの情報として UI コールバックに渡す。保存成功通知にも同じ MIME が入る（0x1c9dec、0x1c9e12） |
| FileInfo 8 `thumb` と 9 `isSupport` | 送信側 `T1.l.p` が番号 0〜2 の項目に画像があれば個別に設定する（0x1cd896、0x1cd8a4）。受信側は `S1.j.t` で画像を復号し、そのファイルの MIME と論理値を `ThumbInfo` に渡す（0x1ca564〜0x1ca580） |
| FileInfo 10 `thumbInfo` | 1 件で複数プレビューがある場合の分岐（0x1caf88〜0x1cafd4）。今回の送信では使用しない |
| FileSendRequest 4 `thumbnail` | 個別のプレビューが一つもない場合に、最初の項目の MIME を使う別処理がある（0x1cb034〜0x1cb0a6）。選択順によって PDF に写真が紐付くことを避け、今回の送信では使用しない |

## 仮想端末での受信試験

2026-12-17 JST。Android 16 と 17 の隔離仮想端末で、各試料を MiShare 4.0.7.global、4.1.1、5.5.0 の純正コーデックで読み書きし、元のバイト列との一致を確認した。さらに 5.5.0 では [受信コールバック](../virtual-union/codec/MiFormats.java)と[保存・完了応答](../virtual-union/codec/MiReceive.java)まで確認した。表のプレビューは保存前の UI コールバックが受け取った Bitmap。位置は 1 から数える。

| 試料 | 各ファイルの MIME | 256 × 166 ピクセルのプレビュー |
| --- | --- | --- |
| PDF | `application/pdf` | なし |
| 写真 | `image/jpeg` | 1 件目 |
| 写真（プレビュー無効） | `image/jpeg` | なし |
| JPEG と PNG | `image/jpeg`、`image/png` | 1、2 件目 |
| PNG と JPEG | `image/png`、`image/jpeg` | 1、2 件目 |
| 写真と PDF | `image/jpeg`、`application/pdf` | 1 件目 |
| PDF と写真 | `application/pdf`、`image/jpeg` | 2 件目 |

全 7 ケースで保存前後の MIME と試験ファイルの内容が一致し、承認・完了の応答を確認した。承認の入力、保存先、Packet のファイル書き込みと完了通知は[既存の受信試験](receive.md)と同様に試験コードが担当する。

別途、保存した固定試料をアプリ専用の file URI として 3 版の純正 `FileTransferConfig.fromClipData` に入力し、Union の送信設定を取得した。[Mac の試験スクリプト](../virtual-union/mi_receive.py)で照合した結果、全 7 ケースで anDrop の Union 用 MIME と一致した。各版とも画像のみの選択で 320 × 208 ピクセルの PNG を 1 枚生成し、PDF を含む選択でプレビューを生成しなかった。上表のプレビュー無効は Lyra 試験の指定で、独立した Union の純正処理には影響しない。anDrop が生成する PNG は 200 × 130 ピクセルに縮小している。この試験では端末探索、認証、ネットワーク、画面表示は評価していない。

再現には [3 版の MiShare APK](versions.md)、[MiConnect と仮想端末](../virtual-union/oem.md)、Mac の `build/anDropLivePhoto` が必要。後者は通常の [build.py](../../../build.py) で生成できる。プロジェクトのルートで次を実行する。

```sh
MI_FORMATS=1 MI_RECEIVE=1 MI_VERSIONS=1 bash scripts/research/virtual-union/oem.sh 36 build/lightweight-13907 xiaomi-candidate
MI_FORMATS=1 MI_RECEIVE=1 MI_VERSIONS=1 bash scripts/research/virtual-union/oem.sh 37 build/lightweight-13907 xiaomi-candidate
```

## ギャラリーとの関係

受信側の保存成功処理 `S1.j$b.b` は MIME が image / video で始まるかを調べる（0x1c9e20、0x1c9e34）。メディアでは Xiaomi ギャラリーのメタデータ `is_gallery_support_custom_order` も参照し、ファイル時刻の扱いを分岐する（0x1c9e66、0x1d10bc〜0x1d10d0）。このフラグは受信側アプリの機能で、送信要求の指定ではない。別途、`h2.o$b.c` にはメディアの種類を調べた後にファイルパスを `MediaScannerConnection.scanFile` に渡す処理がある（0x487c52〜0x487caa、0x46ed2c）。これだけでは Lyra の特定の送信でギャラリーに追加されることは判定できない。受信後の一覧表示、アルバムへの保存、通知アイコンは実機で確認する必要がある。

