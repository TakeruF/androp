# MiShare 純正の FileSendProtocol で合成データを検査する

[PDF、写真と混在時のデータ形式](../xiaomi-lyra-route/formats.md)に 3 版のコーデックを使った追加試験と、別経路の Union との違いを記載した。

2026-12-15 JST。Android 16（API 36、4 KiB ページ）と Android 17（API 37、16 KiB ページ）の仮想端末で、MiShare の公開 protobuf パーサーがファイル 1 件の送信要求、拒否、承認、完了の合成データを解釈できた。確認範囲は転送制御メッセージに限る。実機の発見、接続相手の認証、受信確認画面や実際のファイル受け渡しは試していない。

## 再現手順

リポジトリ直下から以下の 2 回を順番に実行する。[仮想端末の準備](oem.md) は従来と同じで、必要な標本は [MiShare.apk](../union-apk-evidence.json) 5.5.0_20261029_1004 のみ。権限のない [検査アプリ](codec/AndroidManifest.xml) が、署名と SHA-256 を照合済みの APK の公開メソッドを呼ぶ。機内モードおよび IPv4、IPv6 の経路切断を確認してから APK を入れ、終了時に仮想端末と一時ビルドを削除する。

~~~sh
bash scripts/research/virtual-union/oem.sh 36 build/lightweight-13907 xiaomi-proto
bash scripts/research/virtual-union/oem.sh 37 build/lightweight-13907 xiaomi-proto
~~~

両方で `Xiaomi FileSendProtocol: request13_reject1_accept0_tag7_done_wifi_truncated` と終了コード 0 を確認した。今回作成した 2 つの一時ディレクトリの削除も確認した。

## 確認した処理

[MiFileSend.java](codec/MiFileSend.java) は固定の合成データを protobuf のフィールド番号と型から組み立てる。送信要求は改行なしの `anDropFixture`（13 バイト）、ファイル名 `anDropFixture.txt`、MIME `application/octet-stream`、端末名 `Lab`、要求 ID 42、固定の架空のジョブ ID とファイル ID を使用する。データ本体の SHA-256 を計算し、名前・サイズ・ハッシュなどのメタデータだけを格納する。

| 用途 | タグ | バイト数 | 純正メソッドで確認した値 |
| --- | --- | --- | --- |
| 初回要求 | 1 | 206 | 外側 version 1、要求 ID、端末名、ジョブ ID、ファイル 1 個、名前、サイズ、ID、SHA-256、MIME |
| 拒否 | 2 | 10 | 要求 ID 42、rejectReason 1 |
| 承認 | 2 | 10 | 要求 ID 42、rejectReason 0 |
| 完了要求 | 7 | 2 | tag のみ。version の getter は 0、再符号化も 2 バイト |
| 完了応答 | 8 | 8 | 要求 ID 42、action は空 |
| 完了応答の別形式 | 8 | 14 | 要求 ID 42、action は `wifi` |

受信側は `FileSendProtocol.parseFrom(byte[])` を通し、外側の再符号化が入力と完全一致することを確認した。body がある場合は返された ByteString をそのまま対応するメッセージ型の `parseFrom` に渡した。対照試験では内側の要求末尾を 1 バイトだけ短くし、元の長さ宣言との不一致で純正パーサーが IOException 系の例外を返した。

標本の `classes.dex` における各 `code_item` は外側の `FileSendProtocol` が `0x3cd268`、内側の `FileSendRequest` が `0x3d0050`、`FileSendRequestResponse` が `0x3d14a0`、`FileSendCompleteResponse` が `0x3cb690`。拒否理由を読むクラスは APK の綴りどおり `FileSendRequestRespone$FileSendRequestResponse` となる。公開 getter は int で、参照した schema の uint64 と幅が異なる。ここで比較した値は 0 と 1 のみで、任意の理由コードや承認の判断ロジックは未検証。

## 別実装との照合

[NekoDrop の送受信処理](https://github.com/zheznanohana/nekodrop/blob/583ee5bcac07503a1f341a458d14b8ecdbc17167/rust/crates/nekodrop-xiaomi/src/lyra/transfer.rs) と [HyperClix の変換処理](https://github.com/ZeroFormStudio/HyperClix/blob/4954d0adf03f790a4d55f21755813d9610dfbbbd/crates/hyperclix-proto/src/messages/mishare.rs) を照合した。完了応答の action を省略する形と `wifi` を入れる形を分けた。

別途、[NekoDrop の schema](https://github.com/zheznanohana/nekodrop/blob/583ee5bcac07503a1f341a458d14b8ecdbc17167/app/client/Protocols/xiaomi/features.proto#L6-L40) と [HyperClix の schema](https://github.com/ZeroFormStudio/HyperClix/blob/4954d0adf03f790a4d55f21755813d9610dfbbbd/crates/hyperclix-proto/proto/features.proto#L131-L165) それぞれに対し、Mac 上で libprotoc 36.2 の `--encode` を使用した。上記の入力を各 body、続いて `FileSendEnvelope` に符号化し、6 件すべてで [検査用エンコーダー](codec/MiFileSend.java) とバイト単位で一致した。NekoDrop 側の schema は HyperClix 由来で、両者の当該フィールド定義は同じ。実際のアプリ間通信を採取したものではない。

初回要求全体の SHA-256 は `432e37523354cd62891210b668d06ef42f7405b21554b95fadc4369b7301d156`。残る 5 件の符号化結果は表の順に `08021204082a18011801`、`08021204082a18001801`、`0807`、`08081202082a1801`、`08081208082a1a04776966691801`。
