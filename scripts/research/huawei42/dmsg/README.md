# HarmonyOS 4.2 の DMsg1 往復試験

2026-12-19 JST に [中国向け HBN 104.2.0.185](../README.md) の `libnstackx_dmsg.so` を使い、**同じ Android ゲスト、同じプロセス内のサーバーとクライアントの間で、合成データを 5 往復できた**。anDrop が組み立てる DTCP 901 のファイル一覧も受信コールバックまで欠損なく届いた。

この試験では接続先と一時セッションを両端に与える。端末探索、初回認証、`/service_msg` による接続交渉、純正 DTCP による一覧の解釈、利用者の承認、DFile 転送は試していない。Mac 版の通信処理や実機との互換性も未確認。純正ライブラリと試験 APK は anDrop 本体に同梱しない。

## 結果

最初に 13 バイトの往復を単独で確認した。次に新しいゲストで、1 接続に対して次の 5 組を順に送った。[fixtures.py](fixtures.py) で両方向の合成データを用意し、[probe.c](probe.c) で接続 ID、送信完了、相手側の受信と全バイトの一致を確認した。応答は検証が済んだときだけ試験側が送る。各組は DMsg のデータ例で、DTCP の会話を通しで実行するものではない。

| クライアント → サーバー | サーバー → クライアント | 結果 |
|---|---|---|
| 13 バイトの ping | 13 バイトの pong | 一致 |
| DTCP 901 の挨拶 24 バイト | 同じ挨拶 24 バイト | 一致 |
| ファイル一覧 204 バイト | `previewOK` と改行 10 バイト | 一致 |
| 1,999 バイト | 異なる 1,999 バイト | 一致 |
| 2,000 バイト | 異なる 2,000 バイト | 一致 |

[anDrop の encode_preview](../../../../Sources/huawei_dtcp.py) に `資料📄.pdf` 13 バイト、`説明.txt` 7 バイトの架空の一覧を指定した。生成物の SHA-256 は [JDK 側の独立した検証値](../dtcp.md) と一致し、anDrop の read_preview でも元の一覧を復元できた。実ファイルは開かない。最後の 2 組は HwNearby が sendByte と sendBlock を使い分ける境界の長さを選んだ。どちらも本試験では DMsg1 の送信 API を直接呼ぶ。

実測した最終行を以下に示す。client と server はコールバック種別のビットマスクを 16 進で表示したもの。client は接続、送信、受信、server は新規セッション、送信、受信をそれぞれ観測した。sent は両側の送信完了数、received はサーバーで照合した要求数、returned はクライアントで照合した応答数。

```text
PASS roundtrip client=16 server=46 sent=10 received=5 returned=5
```

別の試験で同名のダミーファイルを渡すと、6 本ともハッシュ検査に失敗し、APK のビルドとゲスト起動の前に終了コード 1 で停止した。

## 追試

Apple Silicon、JDK 17、Android SDK の ARM64 API 36 Google APIs システムイメージ、build-tools 36.0.0、NDK 28.2.13676358、リポジトリの Python 環境を使う。既存の探索試験もエミュレーターポート 5628 を使用するため、同時には起動しない。

[sha256.txt](sha256.txt) にある 6 本はすべて同版の SYSTEM イメージの `/system/lib64/` 直下。イメージの SHA-256 は [extract.py](../extract.py) の SYSTEM_SHA256 と一致し、6 本それぞれを dump.erofs で再抽出した出力と比較した。入力には 6 本を置いたディレクトリか、該当の `system.img` を置いたディレクトリを指定する。後者は dump.erofs が必要。

```sh
bash scripts/research/huawei42/dmsg/run.sh build/rom-huawei-42/dmsg
```

[run.sh](run.sh) は各ファイルのハッシュを検査してから、一時署名の試験 APK を作る。APK 内のライブラリも再照合する。[隔離用の設定](../../virtual-p2p/lab.sh) で使い捨てのゲストを起動し、機内モード、Wi-Fi とモバイル通信の停止、IPv4 と IPv6 の外部経路がないことを確認してからインストールする。通常のアプリ権限で動作し、ループバック用ソケットのために INTERNET だけを宣言する。Mac では ROM のコードを起動しない。終了時にゲストと一時 APK を削除する。

アプリ側もエミュレーター、使い切りの開始印、ネットワーク構成を確認する。ゲスト内のループバックだけで `NSTACKX_DMsg1Server`、`NSTACKX_DMsg1Client`、`NSTACKX_DMsg1SendData`、`NSTACKX_DMsg1Close` を使用する。試験用ポート 63300 はこのゲスト内でだけ固定した。ゲスト内で一度だけ生成した 16 バイトの試験用乱数を両側に渡し、値を記録せず終了時に消去する。通信内容の取得や保護設定の変更は行わない。
