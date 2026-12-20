# HONOR 受信役の EFS 依存照合

**第 4 巡の結果（12 月 20 日未明）。** 親担当の再試験では、API 36・37 の隔離ゲストともに純正受信処理の入口で **`receive denied 0`** となった。`build/overnight-1219/honorFW-36-d.log` と `honorFW-37-d.log` の最終行が一致する。[honor-framework の判定](virtual-union/honor-framework/README.md)では `SecurityException` による拒否で、出力への書き込みは観測されていない。ここで調査を終了した。拒否された権限の詳細、EFS の実行可否、純正端末での成否は確定できない。

取得元は [HNBKQ_21894 の固定リビジョン](https://gitlab.com/Van-Firmware-Dumps/honor/HNBKQ_21894/-/tree/d0cebd5919fd69df85e2ab8f5edbadc789d43ed4)。HnNearby 16.0.0.21 と同じ ROM の `rom-framework-magic.jar` の `classes.dex` に旧 `honor-wlan` で欠けていた EFS 2 クラスの定義があり、下記の公開 static メソッドの記述子も一致した。この JAR と純正ライブラリ 4 本を揃え、通常初期化した試験アプリ自身の Application を Context として渡して読み戻す修正後は、受信役の生成、合成要求の解析、受信開始を通過した。旧 `honorFW-36-c.log` の `channel_create initializer 0` の原因が null だったかは不明。

**対応公表に必要な追加証拠。** 第三者の Mac アプリが利用できる正規の認証手段と利用・配布条件を示す提供元の資料が必要（[既存調査](honor-sdk-assessment.md)）。実機では、中国版端末と Mac の anDrop が同一 Wi-Fi の通常共有画面で相互に見つかり、認証・利用者確認後に双方向で送受信したファイルが一致し、拒否時には転送されないことを記録する。研究用ファイルの再配布や個人データは不要。

## 旧 honor-wlan の欠落調査（12 月 19 日、JAR 導入前）

`build/overnight-1219/honor-{36,37}.log` では API 36（4 KB）と 37（16 KB）の WLAN 0・1 全4条件で `picker_honor_pc_wlan_mode1_missing_EfsContentChannel`。以下は当時の保存ログと静的な照合結果。

- [台帳](union-apk-evidence.json)の HNBKQ 開発版 `BKQ-HnNearby.apk` 16.0.0.21 の classes2.dex と classes3.dex は、`com.hihonor.android.efs.EfsContentChannel` と同じパッケージの `EfsException` を参照する。必要なメソッドは `public static String contentDecrypt(Object, byte[])`。DEX 記述子は `(Ljava/lang/Object;[B)Ljava/lang/String;`。第1引数を Context とする別の宣言では一致しない。
- [ROM 台帳](rom-share-evidence.json)の公式 BKQ 15.0.0.001（classes.dex、classes2.dex）と FAP 16.0.0.27（classes2.dex、classes3.dex）も同じ参照。HnNearby 3点、HonorShare 3点、HnCrossDeviceServiceShare 2点を SHA-256 で固定し、22 DEX の class_defs に両クラスの定義がないことを確認。3版の HnNearby を入れ替えても供給元は増えない。14.0 系は未検証。
- HnNearby 16.0.0.21 と .27 の min/target/compile SDK は 32/36/36。Manifest の dmsdpsdk、libdmsdpcamera、androidx.window.extensions、androidx.window.sidecar、org.apache.http.legacy はすべて任意。15.0.0.001 は 30/36/34 で nearbysdk が必須、org.apache.http.legacy は任意。いずれも EFS の供給元を示す宣言はない。
- ローカル SDK の android-36 と android-37.0 で android.jar と optional/*.jar 各7本に両クラスはない。[既存ゲスト](virtual-union/oem.md)の配布用 system.img 内の /system、/system_ext、/product の各 framework 直下も確認。arm64 の API 36 google_apis は44 JAR・50 DEX、API 37 google_apis_playstore_ps16k は42 JAR・48 DEX。全 DEX に当該名前空間なし。APEX 内などを含む全ファイルの不在証明ではない。
- 16.0.0.21 の arm64 ライブラリ53本の DT_NEEDED は48種類。うち `libhilog.so`、`libhiview.so`、`libhwlog.so`、`libimonitor.so`、`libxcollie.so` は APK と両ゲストの上記3区画の lib64 直下に同名ファイルなし。PT_LOAD の最小 p_align が4 KB未満のものは0本、16 KB未満は45本。これは APK 全体の静的な注意点。5本が EFS の直接依存であることや API 37 でロードに失敗することは示さない。
- [既存の公開資料調査](honor-sdk-assessment.md)の ServiceSharing Kit と全局收藏 Share API に、この Android クラスや Mac 通常共有の認証用 SDK の提供根拠はない。手元に正規公開 EFS SDK は見当たらず、外部カタログの現状や個別提供の有無は未確認。

## JAR 入手前の調査記録

1. 最初の調査対象は上記 HNBKQ_21894（第三者公開、project 88336044）。台帳の原本パスは `system/system/app/HnNearby/HnNearby.apk`。当時は同じツリーの `system/system/framework/`、続いて `system_ext/framework/`、`product/framework/` を検査候補とし、JAR 名や JNI 名は未確定だった。
2. 公式の比較用 [BKQ 中国版ロールバック W00059750](rom-share.md) は別世代。保存済みヘッダーと system 操作0から EROFS の /system/framework（nid 756）を確認。目録の主要2ブロック 446688–446689 は **system 操作872**。既存の [再照合表](rom_share.py) は 2072 操作中38操作のみで、この部分を含まない。下表は 0 起点の **内側の payload.bin** 座標。外側 ZIP の Range には直接使えない。

| 目録 | system 操作 | 開始バイト | 長さ |
|---|---:|---:|---:|
| /system/framework | 872 | 1632269287 | 1467624 |
| /system/lib64 前半 | 1042 | 1866116055 | 997220 |
| /system/lib64 後半 | 1043 | 1867113275 | 1361356 |
| /system/lib（32ビット比較用） | 953 | 1750341295 | 1295964 |

まず操作872の圧縮データをマニフェストの SHA-256（`ea2738030b22311b48da311f2888c9dcaf3fc7201ddcd9dfad50e89b4e0e6fe5`）と照合し、XZ 展開後の目録を操作0のインライン末尾と合わせる。候補 inode の実データを含む操作だけ同じ順で検査する。DEX 入り JAR は下記の `--framework` で class_defs、メソッド記述子、class_data の公開 static 宣言を区別できる。DEX のない JAR や未対応形式は判定保留。native 依存が特定された場合に限り対応 ABI の目録へ進む。今回は取得や展開のための外部通信なし。

[既存試験](virtual-union/codec/Probe.java)の honor-wlan は固定 APK をゲスト側の親ローダーと APK 自身のライブラリ探索範囲で読む。候補 JAR がホストにあるだけでは解決しない。正規の同版環境でクラスが可視であること、必要な場合は JNI・サービス・権限・端末側の正規の利用条件、署名検証をすべて維持できることが再試験の条件。[受信側](virtual-union/codec/HonorWlan.java)は拡張要求でモード観察と実書き出しを別々に試す。今回の欠落は実書き出しが0バイトの場合だけ記録される。[判定処理](virtual-union/oem.py)は missing も診断結果として許容する。protected でも確認できるのは返信の外形まで。相手の認証、利用者の受諾、Mac での必要性、実送受信は未確認。

## ローカル再検証

リポジトリ直下で実行。末尾の4本は今夜の専用作業場所で、ROM とゲストの読み取りには隣接する MobileOSLab の既存 Python リーダーを使用。標本やイメージへの書き込みは行わない。

```sh
.venv/bin/python -B scripts/research/honor-guest-deps.py
.venv/bin/python -B scripts/research/honor-guest-deps-test.py
.venv/bin/python -B scripts/research/honor-guest-deps.py --framework build/lightweight-13907/BKQ-HnNearby.apk
.venv/bin/python -B build/overnight-1219/job25/manifest.py
.venv/bin/python -B build/overnight-1219/job25/rom.py
.venv/bin/python -B build/overnight-1219/job25/guest_scan.py
.venv/bin/python -B build/overnight-1219/job25/native.py
```
