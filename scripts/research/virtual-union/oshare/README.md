# OShare の広告・接続情報パーサー試験

[OPPO 標準の OShare 17.25.5](../../oppo-cross-brand.md) の APK をローカルの専用ディレクトリに `OShare.apk` として置く。既存の [仮想試験](../oem.md) と同じ Android SDK とシステムイメージを使う。リポジトリ直下で実行する。

```sh
bash scripts/research/virtual-union/oem.sh 36 /path/to/local-samples oshare
bash scripts/research/virtual-union/oem.sh 37 /path/to/local-samples oshare
```

両コマンドは同じポートを使うため、順番に実行する。APK の SHA-256 と署名を確認し、先頭の DEX を一時的な試験アプリの入力として使用する。ゲストに OShare 本体をインストールせず、試験アプリに通信や Bluetooth の権限を付与しない。実行時にも DEX のハッシュを確認する。APK、DEX、生成した試験アプリは配布しない。

- [試験本体](Probe.java)は Android の `ScanResult.CREATOR` から BluetoothDevice を持たない合成スキャン結果を作る。小米・vivo・HONOR の 3 件で OShare の `n9.b.b` を呼び、メーカー、属性、識別子、モデル、名前、末尾の値を確認する。各件につき 31 バイトの広告単独と UUID が異なる広告の 2 件が除外されることも確認する。
- `n9.c` の 3331・9955・9954・9953 を確認し、`db.c` で状態値 0・1・欠落の読み取りと接続情報 7 項目の JSON 生成を検査する。入力は試験用の記号で、ネットワーク接続や鍵交換は行わない。
- 合格時は `oshare=three_profiles_six_negatives_uuid_constants_json` と `INSTRUMENTATION_CODE: -1` を返す。GATT サービスの選択や書き込み、Wi-Fi Direct、受信者の承認と転送は検証範囲外。

2026-12-14 JST。API 36（4 KiB ページ）と 37（16 KiB ページ）で上記の合格結果を確認した。試験終了後は仮想端末、取り出した APK の一時コピー、生成物を削除した。

同じ3例を [anDrop のテスト](../../../../tests/test_union_probe.py) で Core Bluetooth が渡す辞書の形に組み直して照合した。メーカー値 30、20、140 はそれぞれ Xiaomi、vivo、HONOR となり、名前は各例とも `Virtual Fixture`。1台ずつ個別に検査した。同じ端末から届いた場合も、2個のサービスデータが別々の通知に分かれた場合は候補にしなかった。実際の Mac による無線の受信はここでは試していない。

## 制御メッセージの相互照合

[wire.py](wire.py) から同じ試験を起動すると、[Frames.java](Frames.java) で OShare のメッセージ変換処理も実行する。通常の試験に加え、固定 APK の `classes2.dex` から数値変換に必要な Kotlin ランタイムを読み込む。どちらの DEX も使用前に SHA-256 を検査する。

```sh
build/sandbox-venv/bin/python -B scripts/research/virtual-union/oshare/wire.py 36 /path/to/local-samples
build/sandbox-venv/bin/python -B scripts/research/virtual-union/oshare/wire.py 37 /path/to/local-samples
```

- anDrop → OShare では [engine.wire](../../../../Sources/engine.py) が作った版 1 の ACK、本文なしの送信要求 ACK、成功と拒否の各 status を APK 内の `ib.e` と `ib.b` で読み、コマンド種別、番号、本文を確認する。
- OShare → anDrop では `eb.a` の版配列、`db.c.p` の版提案、`ib.d.b` の送信要求、`db.c.l` の成功・拒否用 JSON を使い、`ib.e.f` が作った 4 件の文字列を [engine.control_message](../../../../Sources/engine.py) に渡す。版提案と送信要求はともに番号 0。日本語と疑問符を含むファイル名、送信要求の `id` と状態通知の `taskId`、サイズ、成功と拒否の区別を照合する。
- 合格条件は元の試験に加えて両方向 4 件ずつの一致。メッセージの番号や本文は固定の試験入力を含む。OShare の `user refuse` と anDrop の `declined` をそれぞれ読み取れても、実際に相手側の画面で同じ拒否表示になるかは未確認。WebSocket や GATT を開かず、転送の状態遷移やファイルの保存までは試さない。

2026-12-14 JST、API 36 と 37 の両方で、広告の3件と除外6件の試験に加え、OShare と anDrop の両方向で4件ずつ一致した。
