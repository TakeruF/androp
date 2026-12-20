# 仮想 Android で共有相手を見つけ、状態を読む

[Apple 向け広告の試験](apple.md)は、以下の Android 間の互伝とは別に行った。

OPPO 側から見た他社の検出条件は [OShare 17.25.5 の解析](../oppo-cross-brand.md)と[純正の読み取り処理を使った仮想試験](oshare/README.md)を参照。

接続後の処理は [Mac とのファイル往復試験](wire.md)で個別に検証した。続いて [仮想 Bluetooth から Wi-Fi Direct への引き渡しと往復転送](handoff.md)を試した。

メーカーの APK に入っている処理を実行する試験は[共有 APK だけを使う方法](oem.md)を参照。以下の BLE 試験は端末側の広告と応答を自作の試験アプリで再現する。

2026-12-14 JST、Apple Silicon の Mac と Android 16 の使い捨て仮想端末で試験。Android 側の [Probe.java](Probe.java) が 3 通りの広告と GATT 応答を作る。Mac 側では [仮想 BLE 用スクリプト](../virtual_union_check.py) が Android netsim 経由で受信し、[anDrop 本体](../../../Sources/union_probe.py) の候補抽出、サービス選択、状態検査を実行する。物理 Bluetooth、メーカー製 ROM、標準共有アプリは使わない。

| 模擬広告 | 6 バイト側の UUID の一部 | 27 バイト側 | 状態の追加項目 | 観測結果 |
| --- | --- | --- | --- | --- |
| Xiaomi | 011e | ffff | frequency | 1 件、union_ready |
| vivo | 0314 | 0000 | band、dName | 1 件、union_ready |
| HONOR | 038c | 0000 | なし | 1 件、union_ready |

Xiaomi の観測のみの試験では Android の状態は ready のまま。明示的に選んだ試験では各端末が 9954 の読み取りを 1 回ずつ記録し、書き込みは 0 件だった。初回は起動直後に Xiaomi が 2 件見えて観測段階で中止した。原因は未特定。画面の向きを固定し、広告開始後に 3 秒待つようにしてから、新規仮想端末で全行が 2 回連続で通過した。複数候補を強制的にまとめる処理はない。

union_ready は読み取った状態、テスト用アドレス、公開鍵の形式が判定条件に合ったことを示す。実際の端末の認証、Wi-Fi Direct の接続、ファイルの送受信はこの試験の範囲外。[独立した Wi-Fi Direct 試験](../virtual-p2p/README.md)では事前にグループ情報を共有する。

## 再現手順

JDK 17、Android SDK の platform-tools、cmdline-tools/latest、emulator、platforms/android-36、build-tools/36.0.0、system-images/android-36/google_apis/arm64-v8a を使用。Python 3.11 以降で anDrop の依存関係と Bumble 0.0.236 の Android 対応、grpcio、protobuf が必要。リポジトリ直下から実行する。

~~~sh
PYTHON="$(command -v python3)" bash scripts/research/virtual-union/run.sh
~~~

PYTHON には必要なパッケージを導入した Python の絶対パスを指定する。専用ポート 5578、5579、26543 が使用中なら開始しない。作業用ディレクトリ、APK、仮想端末は実行ごとに作成して終了時に片付ける。個人用の仮想端末や物理端末は使わない。

別の隔離済み仮想 Android を調べる場合は、そのインスタンスの netsim.ini がある一時ディレクトリを macOS の TMPDIR に指定する。まず python3 scripts/research/virtual_union_check.py --seconds 12 で観測する。候補を確認した後、たとえば --read vivo を付けると、指定したブランドが単独で見えたときだけ状態を読む。状態の読み取りで相手側の Wi-Fi Direct 待ち時間が始まる場合がある。端末名、アドレス、鍵は表示しない。
