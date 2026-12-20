# HONOR「荣耀分享」と互传联盟の転送試験

2026-12-15 JST。対象は Android の互传联盟（MTA）経由の共有。[HONOR の Mac 版が行う LAN 探索](honor-apple-lan.md) は別途調べている。

## 照合した資料

- [HandySend の当時の実機記録](https://github.com/springtwr/HandySend/blob/de1e7d7877bec5e142eba1824caa1d741e3d6f77/docs/mta/MTA_PLATFORM_VERIFICATION.md#L203-L220)は HONOR 100 Pro と HarmonyOS の双方向で、送信側が Wi-Fi Direct のグループを作り、受信側が参加して HTTPS で ZIP を取得したと報告している。`sendRequest` の `id` が重要で、両方のキーを送るときは `taskId` にも同じ値を入れる。
- [YeFaDa/cattysend](https://github.com/YeFaDa/cattysend) は、HONOR が作るグループに Linux を通常の Wi-Fi クライアントとして参加させ、215 MB のファイルを受け取ったと報告している。広告に BlueZ のスキャン応答を使うため、Mac で同じ広告が出せるかは別に検証が必要。
- [保存済み標本](union-apk-evidence.json)の BKQ-HnNearby.apk 16.0.0.21 を SHA-256 照合後、JADX 1.5.7 で対象クラスを再確認した。`oa3.g` は HTTP の `taskId` を照合し、`oa3.p` は本体なしの送信要求 ACK を受け取れる。`oa3.o` は `type=3` かつ `reason="user refuse"` で受信拒否を区別し、`"declined"` は一般エラーに進む。`RecvSession.m2` はメッセージ番号 0 の `status` に `taskId` と `type` を入れる。拒否は `3 / user refuse`、空き容量不足は `2 / no enough space`、中断は `3 / user interrupt`。この版だけを静的に確認した。

## 形式宣言とサムネイル

2026-12-17 JST 追記。HnNearby 16.0.0.21 の送信側 `nw2.o` と `nw2.F` は、
`sendRequest` の `file` 配列に各ファイルの `name`、`size`、`mimeType` を入れ、
別に一覧全体の `mimeType` を計算する。[実装](../../Sources/honor_mta_formats.py) も同じ規則に従う。
全件同一ならその型、同じ大分類で複数の型なら `image/*` や `application/*`、
異なる大分類が混ざる場合は `*` を付ける。JPEG と PDF を選んだ場合は
順序を問わず `*` になり、各項目には `image/jpeg` と `application/pdf` が残る。

純正の送信側では縮小画像があると `thumbnail` を `/thumbnail?taskId=<id>` とし、
`thumbnail_width` と `thumbnail_height` にピクセル数を入れる。受信側の `RecvSession.O` は
ファイルごとの形式から画像、動画、APK を数える。画像・動画だけの一覧と APK 単体は
縮小画像がなくても `ImageInfo` に進む。縮小画像を取り出せる場合は
混在でも `ImageInfo` に進むため、[anDrop の試験送信](../../Sources/transfer_trial.py) では
画像だけを選んだ場合に限り、先頭の画像から縮小 JPEG を作って案内する。
変換できないときは 3 項目とも省く。PDF と写真の混在時には案内しない。

[照合用コード](virtual-union/codec/HonorFormats.java) は純正の `nw2.o` を合成ファイル一覧に対して呼び出す。
[Mac の照合](virtual-union/honor_dtcp_samples.py) では Android 16・17 の双方で
全 10 ケースの `file` と一覧の `mimeType` が一致した。入力の個別 MIME 型は試験コードで指定した。
サムネイル取得と受信時の判定は静的に調べた。`classes3.dex` で見つかった
`MediaScannerConnection.scanFile` は `MediaProviderAdapter.getVideoThumbnailByPath` からの呼び出しで、
送受信完了時の写真登録を裏付ける情報はなかった。実機の表示・保存先・写真アプリへの自動登録は未確認。
Android 仮想端末の実行手順は [DTCP での照合](honor-dtcp.md) を参照。

## anDrop での検証

[HONOR 試験](../../tests/test_honor_mta.py)は合成したメッセージと 13 バイトのテストファイルを使う。ループバックで TLS・WebSocket・HTTPS を実際に通す。受信側は試験証明書を照合し、送信側は既存の BLE 模擬処理を使う。

| 試験 | 確認点 |
| --- | --- |
| 広告 | 6 バイト側が `038c`、27 バイト側が `0000` でも候補を識別。通常の送信先には追加しない |
| HONOR 形式の送信要求 | `id` 単独と同値の `id`・`taskId` 併記の双方で承認後にダウンロードし、保存内容と完了応答を照合 |
| 不正な要求 | 異なる ID の併記、null、真偽値、制御文字、空文字は承認画面やダウンロードに進めない |
| 受信拒否、空き容量不足 | HONOR の試験経路でそれぞれ異なる理由を返信。どちらもファイル取得なし |
| Mac 発 | バージョン 1 と番号 0 の完了・拒否応答を受理。成功時は ZIP 内容も照合 |

実行はリポジトリ直下から行う。

~~~sh
PYTHONPATH=tests build/sandbox-venv/bin/python -B -m unittest test_honor_mta test_oppo_cross_replay
~~~

[仮想端末の転送試験](virtual-union/wire_trial.py)では HONOR を指定したときだけ専用の応答を使う。広告から自動で通信方式を決める処理は追加していない。今回のループバック試験では、実際の HONOR による Mac の発見、GATT、無線グループへの参加、実機での送受信は未確認。
