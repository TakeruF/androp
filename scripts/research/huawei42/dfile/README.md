# HarmonyOS 4.2 の DFile を隔離した Android 36 で試す

[HBN 104.2.0.185](../README.md) の `libnstackx_dfile.so` を Android エミュレータ内の非 root プロセスから呼ぶ。使用するのは [T2Stack 公開 API](https://github.com/openharmony/communication_t2stack/blob/31448e0839d111ff99213c7de15aea6622e7c300/nstackx_core/dfile/interface/nstackx_dfile.h#L303-L419) の Server、Client、SetStoragePath、SendFiles、Close。純正の共有画面、相手の探索、認証、セッション確立、[DTCP 901](../dtcp.md) の試験は含まない。

## 再現手順

同一の検証済み SYSTEM の `/system/lib64/` にある [17 ファイル](sha256.txt) を `build/rom-huawei-42/dfile/libs/` に置く。試験時にイメージ自体は不要。SDK に Android 36 の Google APIs ARM64 イメージ、NDK 28.2.13676358 が必要。他の試験がエミュレータの 5628 番を使っている間は実行しない。

```sh
bash scripts/research/huawei42/dfile/run.sh --approve-fixture-roundtrip
```

引数は固定の 13 バイトを往復させることへの明示的な同意。引数がない場合と追加のファイルを指定した場合は起動前に終了する。任意のファイルや宛先を受け付けない。

1. [起動スクリプト](run.sh) が各ライブラリの SHA-256 を照合し、使い捨てのゲストを作る。機内モード、Wi-Fi とモバイル通信の停止、IPv4 と IPv6 の外部経路なし、非 root の shell ユーザーを確認する。ゲストに渡したファイルは実行前に元のバイト列と照合する。
2. [試験プログラム](probe.c) はゲスト内でループバックの利用可否と外部アドレスの有無を調べる。各方向で独立に 16 バイトの試験用乱数を用意し、公開 API に渡す。値は記録しない。試験用ポート 63127 と 63128 はループバック専用。
3. ゲスト内で生成した `anDropFixture` を送信し、送信完了、一覧到着、受信完了とファイル全体の一致を確認する。折り返しでは実際に受信したファイルを送る。最後に元・中間・復路のファイルを Mac 側でも固定値と比較する。ゲストは試験後に破棄する。

## DTCP 901 のポート通知と TCP 転送の追加試験

リポジトリ直下から `bash scripts/research/huawei42/dfile/run.sh --approve-combined-tcp-fixture` を実行する。既存の DFile ライブラリに加え、`build/rom-huawei-42/dmsg/libnstackx_dmsg.so`、`build/huawei-research/communication_t2stack` のピン留め済み公開ソース、リポジトリの `.venv` が必要。試験 TLS で認証した対向モデルと実 DMsg1 を経由して、送信実装の `coap_dfile_tcp=True` を通す。拒否と容量不足で DFile が起動しないこと、承認後に通知された試験ポートの TCP 待受と受理済み TCP 接続、受信した 13 バイトの一致を確認する。対向モデルは実機試験を代替しない。

## 2026-12-19 の結果

同じゲスト内の 1 プロセスでサーバーとクライアントを起動した。往路と復路の両方で送受信完了を確認し、元・中間・復路のファイルはすべて 13 バイトで一致した。各ファイルの SHA-256 は `dfc935044cbbecf8aad83eb9391e7d0be7fda9dc7dd51b34185b5a9e1246b193`。コールバックの種類を集計したビット列は両回とも `server=1e18 client=1e42`。試験ログはローカルの `build/rom-huawei-42/dfile/roundtrip.log` にある。

最初の 2 回は 4.2 の libc++ と Android 36 の libcutils または liblog の組み合わせでシンボルが不足し、読み込み時点で停止した。成功時は 4.2 の DFile を含む 17 本と Android 36 標準の C++ ランタイムを使った。純正ライブラリの改変や端末の権限変更は行っていない。Mac は試験の操作と結果照合を担当し、DFile の送受信は両方ともゲスト内で完結した。
