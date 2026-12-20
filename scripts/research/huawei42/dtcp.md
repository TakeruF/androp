# HarmonyOS 4.2 の DTCP 901 と通常のファイル共有

[Pura 70 Pro / Pro+ の復帰パッケージ](README.md)に含まれる HwNearby 4.2.0.019 と nearbysdk を調べた。[anDrop の試験モデル](../../../Sources/huawei_dtcp.py)では、**両端で明示的に 901 を選んだ場合に限り、通常のファイル一覧を 1 回送受信する制御手順**を扱う。認証済みの同一相手に結び付けたコマンド用とデータ用のストリームを前提とする。実機での端末発見、初回認証、DMsg 接続、ファイル本体の通信はこの試験に含まない。

## 調査結果

行番号は [JDK 17 と Baksmali 3.0.3 での復元手順](README.md#追試)による。下表のセッション関連ファイルは `HwNearby/com/huawei/nearby/DTCP/session/` 以下。

| 段階 | 4.2 で確認した処理 | 根拠となる smali |
|---|---|---|
| 版交換 | 受信側が最初に `Huawei.DTCP.Version:901` を送る。送信側にも通常の 901 応答がある。 | `Session` 125, 290–380、`RecvSession$h` 41–134、`SendSession` 8460–8585 |
| セッションの照合 | 受信側が整数 ID をコマンド側で通知し、送信側がデータ側で Java の writeUTF を使って返す。受信側のプロフィール画像はサイズ 0 でもよい。 | 親ディレクトリの `c` 115、`d` 68–80、`RecvSession` 5827–5920, 6168、`SendSession` 10479、`RecvSession$c` 73–149、`SendSession$f` 82–118 |
| 一覧 | 合計バイト数を 8 バイト、共有種別 6 を 4 バイトで書き、その後に FileShareInfo を書く。通常のファイルは種別 2、サムネイル付きのメディアは種別 1。 | `SendSession$m` 322–368、`RecvSession$j` 448 以降。下記の nearbysdk も参照 |
| 承認 | `previewOK` は一覧の受領。明示的な `confirm` 後に送信側が `dfileCreateSocketServerReq` を送り、受信側がサーバー起動後に `DfileStartServerOk` を返す。 | `RecvSession` 1591–1693, 2702, 4182、`SendSession` 3420–3509, 3654–3729、`h` 55 |
| 完了 | `DfilePercent#` は進捗。単一の転送では送信側が `DfileFinishOk` を送る。試験ではこの通知とローカルでのファイル検証の両方が必要。 | `c0` 52、`SendSession` 3610, 6924、`RecvSession` 4018, 5302–5400 |

`nearbysdk/com/huawei/nearbysdk/DTCP/fileinfo/` の `BasePreviewInfo` 499–末尾、`BaseFilePreviewInfo` 349 以降、`FileShareInfo` 44–47, 677 以降、`FileShareInfo$FileShareInfoItem` 591 以降を照合した。文字列は Java の modified UTF-8。画像、動画、APK の件数には `MediaPreviewInfo` 1462–1513 の 27 バイトの TLV を使う。

## DMsg とファイル本体

`HwNearby/com/huawei/nearby/l/f/n$b` 40–167 から呼ぶ `j/g` 2795–2907 は、入力が 2,000 バイト未満なら sendByte、それ以上なら sendBlock を使う。`j/d` 167–218 では両方の受信を処理するが、onFileReceive は即座に戻る。対応する `libnf_onehop.so` の SendData は 0x409c0–0x409e4 で区分 1 を SendDataBlock に渡し、0x40b70 で DMsg に進む。区分 2 には 0x40ad8 に別の DFile 呼び出しがある。

純正共有の `SendSession` 11362–11558 と `RecvSession` 7578–7789 は HmtpClient と HmtpServer を使い、能力に応じて TCP を選択する。`HwNearby/com/huawei/hmtpsdk/c` 55–64 が hmtp_jni と nstackx_dfile を読み込む。[OpenHarmony T2Stack の API](https://github.com/openharmony/communication_t2stack/blob/31448e0839d111ff99213c7de15aea6622e7c300/nstackx_core/dfile/interface/nstackx_dfile.h#L312-L448)には DFile のサーバー、クライアント、保存先、送信、終了処理がある。4.2 純正との相互運用は未検証。[Huawei の Linux 用 Share Engine](https://developer.huawei.com/consumer/en/codelab/ShareEngine-Linux/) は Bluetooth と Wi-Fi P2P を使い、同じ LAN での macOS 用 DMsg API は提示していない。

## 対応範囲と試験

- `Sender` と `Receiver` は `local_version=901` を明示する。既定値は両方 700。ブロック転送の既定値は 600 のまま。混在版、`401`、`sendBytesData` 付きの応答、分割一覧と複数バッチは拒否する。
- `SendSession$j` 367, 539–570 は相手の機種種別が 3（PC）なら `checkCapability` の送信を省略する。試験対象はこの拡張を使わない手順。別の端末が提示する能力を自動で申告しない。能力交換が必要な相手とは停止する。
- 63127 は `SendSession` 483 と `RecvSession` 308 の初期値。`RecvSession` 3975, 7253–7356 には別の `dfileCreateSocketServerPortReq` と `Negotiate#` 応答があり、`SendSession` 4552–4591 が通知された番号を読む。今回の通常送信で確認できた要求は `dfileCreateSocketServerReq`。試験モデルはこの要求と初期ポートの組み合わせに限定し、相手が指定した別ポートや HONOR の拡張は拒否する。探索時のポートとして 63127 を使わない。

次のコマンドで[制御モデルの試験](../../../tests/test_huawei_dtcp.py)を実行できる。

```sh
build/sandbox-venv/bin/python -B -m unittest discover -s tests -p 'test_huawei_dtcp.py'
```

JDK 17 の DataOutputStream で別途組み立てた 2 ファイルの一覧（`資料📄.pdf` 13 バイトと `説明.txt` 7 バイト）は、外側の 12 バイトを含めた 204 バイトが一致した。SHA-256 は `82449c2e2ba0a40cc46cf031ad2a927f3ed1ce490484e873fcdda0f0b09e0b0f`。これは合成データであり、スマホから採取した通信記録ではない。
