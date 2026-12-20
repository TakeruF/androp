# HBN 4.2 の通知・プレビュー試験

## 隔離環境での結果

2026-12-20 にベータ 14036 の動画一覧を加えて再試験した。API 36 では導入前・導入後・試験後の隔離と APK の一致を確認し、専用ランナーで通知・Parcel・DTCP 901 がすべて通過した。API 37 は専用ランナーで `boot stopped`、標準ランナーで `private bridge` の段階で停止した。どちらも動画一覧の処理に到達していない。

以下は動画一覧を加える前の記録。

- **API 36 は通過**。既存の一時ローカル接続を使う専用ランナー `job72/runner.py --guest 36` で、試験 APK のハッシュ一致、導入前・導入後・試験後の IPv4／IPv6 外部経路不達、最後の PASS を確認した（`hbn5-36-5.log`）。
- **API 37 はプローブ未実行**。`hbn5-37-5.log` と `hbn5-37-5b.log` は `boot stopped`、`hbn6-37-6.log` は `boot property exit stopped`、`hbn7-37-7.log` は `boot property permission stopped`。最後の記録は起動完了の確認時にランナーが権限関連と分類したもの。試験 APK の導入前に止まっており、純正処理や実機認証の成否は判定できない。

[API 36 の追加試験](../README.md)では、合成した発見3回・消失1回の通知を純正 Handler が順に配送し、候補情報が Parcel 往復後も保たれた。DTCP 901 は2件・500件の再符号化と、一覧数が範囲外の場合や末尾欠落時の挙動を確認した。[PC 登録までの探索試験](../../README.md)は両環境で別途通過。実機の通常共有画面、初回認証、利用者の承認、同一 Wi-Fi 上の送受信は未確認。

## 標準ランナーの手順と停止箇所

標準の `run.py --guest` は `private bridge` の起動段階で停止した。上記の API 36 の PASS は専用ランナーで得た。以下は標準ランナーの参考手順。リポジトリ直下で、HBN 104.2.0.185 の展開済み資料、JDK 17、Android SDK 36、build-tools 36.0.0、cmdline-tools/latest を使う。

```sh
.venv/bin/python -B "$PWD/scripts/research/huawei42/entry/guest/run.py" --guest
```

既定は API 36。既存の API 37 用システムイメージを使う場合だけ `--guest 37`。Apple Silicon の macOS で、既存の隔離ラボのシステムイメージとツールを使用する。AVD は毎回新規作成する。既存の AVD 名やシリアル、接続先、APK、入力パスを指定する機能はない。ほかのラボと同時に起動しない。

成功は終了コード 0 と最後の固定行の両方で判定する。

```text
PASS PublishListenerTransport / Parcel / DTCP 901 preview
```

`built test-only` はビルド完了まで。`private bridge`、`boot`、`initialize`、`offline`、`instrument` は進捗表示。停止時は直前の段階を記録する。ゲストの応答、例外、ログをそのまま表示しない。認証・権限・クラス解決で止まった場合はそのまま未達とし、権限追加、実装の差し替え、認証の代行は行わない。

## ローカルだけで再検証

```sh
g="$PWD/scripts/research/huawei42/entry/guest"
.venv/bin/python -B "$g/test_run.py"
.venv/bin/python -B "$g/run.py" --build-only
```

- ランナーの合成試験14件と、動画一覧を含む `checks.py` 15件が通過。PID・名前・ポートの取り違え、権限宣言、経路確認の失敗、二重の成功行、終了時の隔離失敗などを拒否。先頭にゼロを付けたポート番号が整数化で通る事例を再現し、表記を制限して再試験した。
- `--build-only` は `build/overnight-1219/job61/` に毎回専用の一時領域を作る。合成データは読み込んだ `checks` の出力先だけをそこに向ける。`SelectEntry` の相対パスもその下に再現する。実際の job44 と親階層のソースには書き込まない。
- HwNearby・HuaweiShare・nearbysdk の VDEX 3点と静的照合用 Hicom.apk、生成した EntryData.java、抽出後の OEM DEX を SHA-256 固定値と照合する。Hicom.apk はインストールしない。試験コードだけを D8 に通し、元の37クラスを収めた DEX をそのまま classes2.dex として同梱する。自己対象の試験専用 APK を一時署名し、署名、権限宣言なし、両 DEX の一致を確認した。コンパイルに伴う既存 Java の修正は不要だった。ビルド終了後の job61 は空。

## 標準ランナーの隔離条件

- `--guest` は専用の一時領域に AVD、ホーム、鍵、ログ、APK を置く。既存の ADB 環境指定や使用中のポートがあれば停止する。終了時は自分が起動したプロセスのセッションを停止し、一時領域を破棄する。
- ハッシュ確認済みの [lab.sh](../../../virtual-p2p/lab.sh) でスナップショット、外部転送、ゲストからホストへの mDNS 転送を無効化する。起動時から外向き IP 通信をループバックに制限し、専用サーバーとゲストの待受アドレス・子 PID・AVD 名を各操作前に検証する。
- 起動完了、機種、API、ページサイズ、試験パッケージ未導入を確認してから機内モードを有効化し、Wi-Fi とデータ通信を停止する。導入前・導入後・試験後に機内モードと IPv4／IPv6 の経路不達を再検査する。文書用アドレスへの経路検索だけを行い、通信エラーや応答なしは不達の証拠にしない。個別の権限付与は行わない。
