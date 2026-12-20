# 公開 T2Stack による探索応答のオフライン試験

anDrop の `HuaweiRuntime.datagram` に合成要求を渡し、送信イベントの実バイト列を検査する。連番なし NON 応答の JSON を公開 OpenHarmony T2Stack の `ParseServiceDiscover` に渡し、公開ソースの端末表、共有能力フィルター、探索コールバックと候補一覧を検証する。IP、拡張情報、共有能力をそれぞれ欠いた対照も実行する。

さらに、同じ送信元・端末 ID のポート付き既存広告を受けた 100 ms 後に連番なし HBN 問い合わせを与える。基準版では後者の応答が抑止される。混在時の応答間隔を修正した版では実際に生成された応答を公開参照に渡し、コールバックと一覧を比較する。合成入力が実端末の広告動作を証明するものではない。

## macOS での準備

リポジトリ直下に Python 環境 `.venv` と C コンパイラーを用意する。試験する公開ソースの取得例は以下。ネットワークへのアクセスは取得時のみで、試験自体は標準入力経由で実行する。

```sh
mkdir -p build/huawei42-discovery/deps
cd build/huawei42-discovery/deps
git clone https://github.com/openharmony/communication_t2stack.git
git -C communication_t2stack checkout 31448e0839d111ff99213c7de15aea6622e7c300
git clone https://github.com/openharmony/third_party_bounds_checking_function.git
git -C third_party_bounds_checking_function checkout 61baa7a3eb9347efca58397d1d0504faa96d79f0
git clone --branch OpenHarmony-4.0-Release https://github.com/openharmony/third_party_cJSON.git
cd ../../..
git hash-object build/huawei42-discovery/deps/third_party_cJSON/cJSON.c build/huawei42-discovery/deps/third_party_cJSON/cJSON.h
```

最後の出力が順に `62ddb99583be5cd4cd9b8a83c7b25a0794eac9d3`、`92907a2cd38b1e1f2e099e5cbe2f5c557b70b07b` であることを確認する。公開ソースは各リポジトリのライセンスに従う。

## 実行

リポジトリ直下から次を実行する。ビルドは試験用ディレクトリにだけ出力する。

```sh
probe=scripts/research/huawei42/discovery
deps="$PWD/build/huawei42-discovery/deps"
out="$PWD/build/huawei42-discovery/output"
bash "$probe/build-reference.sh" "$deps/communication_t2stack" \
  "$deps/third_party_cJSON" "$deps/third_party_bounds_checking_function" "$out"
PYTHONPATH=tests:Sources .venv/bin/python -B "$probe/reply.py" "$out/public-reference" emitted
```

修正後の期待値は `emitted`。比較のためベータ 14038 のソース（`5b31a6f`）を使う場合は、最後の引数を `suppressed` に変える。旧版で混在時の応答が欠け、修正版でコールバックと候補一覧の内容が一致することを確認した。

ホスト側の補助コードが探索中の状態と受信インターフェースを与える。Python の監査フックはソケット操作を拒否する。参照コードは JSON 以降を直接呼び、CoAP の受信処理やシステムサービスを実行しない。端末表は公開実装の探索用であり、純正共有画面の候補表ではない。`serviceData` のポートは保持された項目として比較し、転送先とは扱わない。純正端末、共有画面、初回本人確認、毎回の受取承認、ファイル転送はこの試験の対象外である。
