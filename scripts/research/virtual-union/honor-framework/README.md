# HONOR の受信側だけを試す

**第 4 巡の結果（12 月 20 日未明）。** Context 修正後に親担当が再試験した `build/overnight-1219/honorFW-36-d.log`（API 36、4 KB）と `honorFW-37-d.log`（API 37、16 KB）は、どちらも `offline`、`instrument` を経て **`receive denied 0`** で終了した。権限拒否を尊重し、ここで調査を終了した。

[Probe.java](Probe.java) は試験アプリ自身の Application の照合、受信役の生成、合成要求の全長解析、受信開始を通過し、純正の `yx2.s(b43)` を呼ぶ直前に `receive` を通知する。[Result.java](Result.java) の `denied` は例外の原因列にある `SecurityException`、`0` はその時点で出力への書き込みがなかったことを示す。[run.py](run.py) は段階の順序を照合し、この結果を失敗と判定する。具体的な権限や拒否箇所は特定できない。純正端末での成否や利用者の拒否を示す結果ではない。

取得元は [HNBKQ_21894 の固定リビジョン](https://gitlab.com/Van-Firmware-Dumps/honor/HNBKQ_21894/-/tree/d0cebd5919fd69df85e2ab8f5edbadc789d43ed4)。HnNearby 16.0.0.21 と同じ ROM の依存ファイルを `build/overnight-1219/` から読む。対象は `rom-framework-magic.jar`、`rom-libefs_jni.so`、`rom-libc_secshared.so`、`rom-libcrypto.so`、`rom-libc++.so`。外部からの取得は行わない。[依存照合と対応公表に必要な追加証拠](../../honor-guest-deps.md)も参照。

## ゲストを使わない確認

以下のコマンドはリポジトリ直下で実行する。単体試験 2 本の作業先は `build/overnight-1219/job57/`。前者は JVM の実際の静的初期化失敗、原因列の上限、出力の許可リスト、SDK 36 の公開 API での Java コンパイルを確認する。後者はプロセスと応答を合成し、対象の取り違え、待機回数の境界、導入後・結果出力直前の隔離喪失も検査する。ゲストや APK は起動しない。

```sh
.venv/bin/python -B "$PWD/scripts/research/virtual-union/honor-framework/test_run.py"
.venv/bin/python -B "$PWD/scripts/research/virtual-union/honor-framework/test_offline.py"
```

既存の `honor-wlan` とは別の試験用 APK を一時作成する手順は次のとおり。

```sh
for api in 36 37; do
  HONOR_PICKER_APK=build/beta-checks/honor-visibility-1219/BKQ-HonorShare.apk \
    bash scripts/research/virtual-union/oem.sh "$api" build/lightweight-13907 honor-framework --build-only || exit 1
done
```

両指定とも既存の SDK 36 と JDK 17 で共通の試験 APK を作る。`built` はビルド、署名、格納内容と権限の照合完了を示す。試験 APK と一時署名用ファイルは終了時に削除する。HnNearby と、指定した場合の HonorShare について、APK 全体の SHA-256 と apksigner で検証した署名証明書の SHA-256 を固定値と比較する。受信側だけの試験なので HonorShare は照合のみ。JAR と 4 本のライブラリは格納前後でバイト列の SHA-256 を確認する。

## 親担当のゲスト試験手順（実施済み）

```sh
for api in 36 37; do
  HONOR_PICKER_APK=build/beta-checks/honor-visibility-1219/BKQ-HonorShare.apk \
    bash scripts/research/virtual-union/oem.sh "$api" build/lightweight-13907 honor-framework --guest || exit 1
done
```

各回に [既存の起動処理](../../virtual-p2p/lab.sh) で、スナップショットを使わず専用ホームに空の arm64 AVD を作る。起動時から netsim の外部転送とホストへの mDNS 転送を無効にする。`ADB_*`、`ANDROID_ADB_*`、`ANDROID_SERIAL` がある場合や、作業場所の不一致、既存の AVD ホームがあれば起動しない。adb サーバーの切替・停止は行わない。各操作の前に、起動した PID がループバックの 5628・5629 両ポートを所有していること、専用ホーム内の AVD ディレクトリと毎回変わる AVD 名を照合する。

APK 導入前に、この使い捨てゲスト内だけで機内モードを有効にし、Wi-Fi とモバイルデータを無効にする。各変更前に起動完了、`ranchu`、指定 API、ページサイズ（36 は 4096、37 は 16384 バイト）を確認する。`pm list packages -u --user 0` の正常終了、`android` の存在、対象 2 パッケージの不在も毎回確認する。電話サービスの起動が遅い場合に備え、データ無効化は最大 30 回。3 秒待ち、機内モードの応答が `enabled` で、IPv4 と IPv6 が同じ回にどちらも明示的な到達不能を返して初めて `offline` と表示する。起動時の経路が残る間だけ最大 15 回照会する。

経路照会はパケットを送らず、`ip -4 route get 192.0.2.1` と `ip -6 route get 2001:db8::1` の正の終了コードと `Network is unreachable` 診断を照合する。空出力、adb エラー、タイムアウトでは進まない。各 APK 導入後と結果確定前にもゲスト条件・機内モード・両経路を再確認し、異常時は再試行せず停止する（経路があれば `isolation 4 stopped` または `isolation 6 stopped`）。これは各時点の確認で、連続監視はしない。権限付与は行わない。

HnNearby を通常インストールし、権限宣言のない自分自身を対象にした instrumentation から実行する。インストール後の HnNearby、署名、JAR、4 本のライブラリを再照合する。純正 JAR の 2 DEX を親ローダーに、HnNearby を子ローダーに置き、それぞれのネイティブライブラリ探索先を分ける。両 EFS クラスの定義元を検査し、初期化や JNI の呼び出しは純正処理に任せる。代替クラス、観測用の書き手、手動での JNI ロードは使わない。

入力は [既存の合成拡張要求](../../../../tests/test_honor_contact.py) 1 件。チャンネル 8 のメモリ内の相手をコンストラクターに渡し、純正パーサーと受信処理を一度だけ呼ぶ。出力は破棄する。探索、WLAN 値別の経路選択、送信側の生成、共有画面は対象外。合成した拡張項目を純正受信側が受理するかも未確認。

## Context 修正前の停止段階

親の `honorFW-{36,37}-b.log` は広い段階の `channel linkage 0`。段階を分けた `honorFW-36-c.log` は `channel_create initializer 0`。後者は EFS 2 クラスの定義元確認、端末の生成・種別指定と公開コンストラクター検索を通過し、呼び出し中に `ExceptionInInitializerError` を観測した。要求の解析前で、原因例外の型は未記録。37-b の原因が同じかも未確定。

### 初期化の前提と修正（12 月 20 日未明）

- 固定 APK の Manifest は `com.hihonor.hwddmp.HnNearbyApplication` と `com.hihonor.nearby.NearbyService` を宣言する。`classes.dex` の前者の `onCreate` にはサービス起動や受信登録の呼び出しがある。別アプリとしてインストールし DEX を読むだけでは、この起動処理は行われない。試験側から手動では呼ばない。
- 固定 APK の `classes3.dex` では `NearbyService.onCreate` が `super.onCreate()` の直後に `getApplicationContext()` を `z83.j1(Context)` へ渡す。公開 static の `j1` と `M()` は同じ Context フィールドに書き込み、読み出す。
- `yx2(x61) → dw → lk → od.z() → od.F()` で既定の Bluetooth アダプターがある場合、`ze.q()` が `ze$g` の static フィールドを参照する。初回は `ze$g.<clinit>` が `ze` を生成し、`ze.<init>()` の DEX コード単位オフセット `0x71 / 0x75 / 0x7b` で `z83.M() → getApplicationContext() → getSystemService(...)` を続けて呼ぶ。ここで Application が null なら今回の外側の例外と整合する。旧ログだけでこの分岐の通過や null を断定できない。後続の `wb.y() → wb.D()` も Context を使って受信登録する。
- API 36 のローカル SDK ソースで、`ContextImpl.createPackageContextAsUser` は別パッケージのリソースをセットし、`getApplicationContext()` はその `LoadedApk.getApplication()` を返す。旧 `createPackageContext(PACKAGE, 0)` ではその Application の生成は保証されない。また `ActivityThread.handleBindApplication` は instrumentation の `onCreate` の後で対象の Application の `onCreate` を呼ぶ。
- `callApplicationOnCreate` で通常の初期化を先に完了し、メインルーパー上で、試験アプリ自身の Application と照合してから `j1` に渡す。`M()` の戻り値も同一であることを確認してから端末を作る。Context のリソース・権限は試験アプリ自身のもの。純正アプリ固有のリソースや OS サービス等が必要な処理は失敗し得る。

### 結果の読み方

| 最後の段階 | 確認範囲 |
|---|---|
| `integrity` / `framework` / `resolve` | ゲスト内の再照合、ローダー作成、クラス解決 |
| `context` | メインルーパーと自分の Application の確認、`z83.j1` と `z83.M` の照合 |
| `device_lookup` / `device_create` / `device_type` | 端末クラスの定義元と生成メソッドの確認、生成、種別指定 |
| `transport_lookup` / `transport_proxy` | `x61` の定義元とインターフェースの確認、既存のメモリ内入出力の準備 |
| `channel_lookup` / `channel_create` | 公開コンストラクターの検索、呼び出しと純正の初期化 |
| `parse` / `start` / `receive` | 初回要求の解析、受信開始、純正の要求処理への引き渡し |

`am instrument -w -r` の正常終了に加え、段階ごとの状態コード 1、単一の `honor` 結果、最後の `INSTRUMENTATION_CODE: -1` を順に照合する。失敗・中断行や重複は成功にしない。

プローブは各段階の開始を通知し、最後に固定状態と書き込み有無（0・1）だけを返す。ホストもこの 2 項目に限定し、追加の名前を受け付けない。例外文、スタック、パス、クラス名、ライブラリ名は出力しない。

原因列は外側を含め最大 16 個。通常は最初に該当する型を使う。`ExceptionInInitializerError` があればその内側で最後に確認できた型を優先する。原因が取得できない場合や 16 個目が初期化例外なら従来の `initializer` を返す。以下はすべて失敗で、発生したクラスや変数名までは特定できない。

| 固定状態 | 初期化例外の内側で確認した型 |
|---|---|
| `initializer_null` / `initializer_state` / `initializer_argument` | `NullPointerException` / `IllegalStateException` / `IllegalArgumentException` |
| `initializer_denied` / `initializer_resource` | `SecurityException` / `Resources.NotFoundException` |
| `initializer_missing_class` / `initializer_native` | `NoClassDefFoundError` または `ClassNotFoundException` / `UnsatisfiedLinkError` |
| `initializer_other` | 上記以外の原因あり |

- `method_lookup` は `NoSuchMethodException`、`no_such_method` は `NoSuchMethodError`、`initializer` は `ExceptionInInitializerError`。例えば `channel_create no_such_method 0` ならコンストラクターの検索は完了している。どのメソッドが解決できなかったかは分からない。
- `missing_class`、`native`、`access`、`verify` はクラス解決、ネイティブリンク、アクセス、クラス検証の失敗。その他の `LinkageError` は `linkage`。いずれも失敗として停止する。

`interrupted unknown` は結果未確定。`receive written 1` のときだけゲスト試験を終了コード 0 とする。意味は呼び出しが戻り、出力ストリームに書き込みがあったことまで。`no_reply 0` はその時点で書き込みを観測しなかったことを示す。返信の妥当性、認証、利用者の同意、実機送受信は判定しない。
