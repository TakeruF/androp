# Xiaomi / Redmi の MiShare パッケージと Apple 向け宛先

2026-12-19 JST ・ anDrop 1.4.0-xiaomi-beta.2 (14031)

## Android のインストール ID はいつまで使われたか

MiShare の `com.miui.mishare.connectivity` は、少なくとも中国版 Redmi K90 の Android 17 / HyperOS 4（`OS4.0.7.0.XPKCNXM`）収録の 5.4.4 と、単体の 5.5.0 で確認できる。OS 更新で一律に切り替わった証拠はなく、廃止日や実機での最終使用日は特定できない。

APKMirror の公開メタデータでも、[1.0（2019-08-13 掲載）](https://www.apkmirror.com/apk/xiaomi-inc/mi-share/mi-share-1-0-release/mi-share-1-0-android-apk-download/) と [5.5.0（2026-11-30 掲載）](https://www.apkmirror.com/apk/xiaomi-inc/mi-share/) の ID は同じ。掲載日は各サイトの記録で、1.0 の APK や途中の全版を調べたわけではない。

**Apple 向けの送信先** `com.xiaomi.hyperConnect` は同じ Android APK が相手の端末種別に応じて選ぶ名前で、手元の Mac 版「小米互联服务」4.0.0 (524) の `CFBundleIdentifier` と大文字・小文字まで一致する。静的に照合した MiShare は単体 3 本、公開ダンプ 3 本、公式 OTA 1 本の計 7 本（6 版）。全てに上記の Android ID と Apple 宛先が共存する。

## OS とアプリを結び付けられる標本

### 中国版 Redmi K90 の公式 OTA

[公式 OTA（OS4.0.7.0.XPKCNXM）](https://cdnorg.d.miui.com/OS4.0.7.0.XPKCNXM/annibale-ota_full-OS4.0.7.0.XPKCNXM-user-17.0-a54fa9e0f5.zip) の ZIP 先頭 `head.bin` にある `META-INF/com/android/metadata` は、`pre-device=annibale`、`post-sdk-level=37`、`post-build=Redmi/annibale/annibale:17/CP2A.260605.016/17OS4.0.261118.214007872.QCPECN.S:user/release-keys`。配布版名は URL、Android 17 はこのビルド情報に基づく。同じ annibale でも下表の POCO 向け `WPKMIXM` とは別の配布物。

| OTA 内のパス | Manifest の package | versionName (versionCode) | target SDK |
| --- | --- | --- | ---: |
| `product/priv-app/MIShare/MIShare.apk` | `com.miui.mishare.connectivity` | 5.4.4_20261023_1950 (50404) | 36 |
| `product/app/mi_connect_service/mi_connect_service.apk` | `com.xiaomi.mi_connect_service` | 6.0.456.10 (60004561) | 36 |

取得記録（`build/k90-ota/result.md`、`verified.tsv`）によると、`product` の 2,629 操作のうち必要な 18 件を範囲取得し、格納データの SHA-256 と展開長を検査して両 APK を抽出した。OTA 全体の署名や全パーティションは未検証。MiConnect は別アプリで、MiShare の本数に含めない。

K90 の MiShare は SHA-256 が `3b054d33c8f64eb5618e1ccb29b1ba022d0ac27a0b237cad835062dc3ba1383d`。下表の venice 版とは APK 全体のバイト列が異なるが、`classes.dex` と `classes2.dex` はそれぞれ完全に一致した。両方の `J1.q.e` で Apple 宛先の命令は `0x1a5394` にある。

### Android Dumps の公開ダンプ

各ブランチの `all_files.txt` と収録パスの署名済み APK を照合した。ROM との対応は第三者の抽出・命名に依存する。メーカー配布 ROM 全体との同一性や出荷状態は検証していない。

| 公開元の分類と一覧 | Android / ビルド表記 | MiShare の versionName (versionCode) | target SDK | Apple 宛先の命令 |
| --- | --- | --- | ---: | --- |
| [poco/annibale](https://dumps.tadiphone.dev/dumps/poco/annibale/plain/all_files.txt?h=missi-user-16-BP2A.250605.031.A3-OS3.0.2.0.WPKMIXM-release-keys) | 16 / `OS3.0.2.0.WPKMIXM` | 4.0.3.global (40003) | 35 | `s2.o.e` 0x45d054 |
| [redmi/mist](https://dumps.tadiphone.dev/dumps/redmi/mist/plain/all_files.txt?h=missi-user-16-BP2A.250605.031.A3-OS3.0.305.0.WPUCNXM-release-keys) | 16 / `OS3.0.305.0.WPUCNXM` | 4.13.7 (41307) | 35 | `s2.p.e` 0x48ed08 |
| [xiaomi/venice](https://dumps.tadiphone.dev/dumps/xiaomi/venice/plain/all_files.txt?h=missi-user-17-CP2A.260605.016-17OS4.0.261201.203303415.QCPECN.S-release-keys) | 17 / `17OS4.0.261201.203303415.QCPECN.S` | 5.4.4_20261023_1950 (50404) | 36 | `J1.q.e` 0x1a5394 |

各行で Android 側は `com.miui.mishare.connectivity`。特に venice は target SDK 36 でも ROM の表記は Android 17。SDK だけで搭載 OS を推定できない。ビルド文字列の `261201` を一般公開日とは扱わず、venice の市販機名・安定版かどうかも保留した。

[Xiaomi Share FAQ Q12](https://www.mi.com/global/support/faq/details/KA-717266/) は HyperOS 2 の対応機で Apple と双方向転送できると案内。[中国 App Store のメーカー説明](https://apps.apple.com/cn/app/id6673908449?platform=mac) は小米互传 3.3.0 以上、跨屏协同服务 16.00.50 以上を挙げる。これは利用条件であり、3.3.0 の Manifest や Apple 宛先の導入時期は未確認。

## 単体 APK の履歴

| 出典 | versionName (versionCode) | target SDK | Apple 宛先の命令 |
| --- | --- | ---: | --- |
| [Mi Share 配布一覧](https://apkandroidstorage.com/apps/mi-share/) | 4.0.7.global (40007) | 35 | `q2.o.e` 0x456748 |
| 同上 | 4.1.1 (40101) | 35 | `r2.o.e` 0x47b59c |
| [当快软件园](https://www.downkuai.com/android/175828.html)・[取得記録](../xiaomi-union.md) | 5.5.0_20261029_1004 (50500) | 36 | `J1.s.e` 0x1a92b8 |

全て同じ Android ID。5.5.0 は当快软件园での掲載日が 2026-12-09、版名中の日付は 20261029。どちらも特定 ROM のリリース日や端末で最後に使用された日を示さない。[既存の 3 版比較](versions.md)に各 APK のハッシュと由来を記載。単体版を OS 別の表に割り当てる根拠はない。

## 送信方向を区別する根拠

以下は先頭の `classes.dex` のバイトオフセット（16 進）。端末種別から送信先を選ぶ箇所と、SDK の `ServiceName` を構築する箇所を追った。

| 観察箇所 | K90・venice 5.4.4 | 単体 5.5.0 |
| --- | --- | --- |
| 自アプリの `Context.getPackageName()` → 静的フィールド | `K1.p.i` 1ab62c → 1ab634 | `K1.q.i` 1afc4c → 1afc54 |
| 自アプリ名を読み `ServiceName.Builder.setPackageName` | 1ab25a → 1ab25e | 1af862 → 1af866 |
| Apple 種別 11〜17 の判定 `d2.i.w(int)` → 宛先定数 | 45e808 → 1a5394 | 46adb0 → 1a92b8 |
| 宛先をコンストラクタに渡す → フィールド `b` へ保存 → WLAN 側で読む | 1a53c2 → 1a4f66 → 1a5512 | 1a92e6 → 1a8e7a → 1a943e |
| 引数の相手名を `setPackageName` に渡す → `createChannel` の呼び出し例 | `K1.p.Q` 1ab2a2 → 1abbaa | `K1.q.S` 1af8aa → 1b01ea |

K90 では基本接続の `J1.e.C` が `d2.i.r`（code_item `0x45f14c`）の戻り値を `K1.p.t` に渡す。転送時の `J1.q.e` と同様、`key_device_type` が 11〜17 なら `com.xiaomi.hyperConnect`、それ以外で PC 判定に該当すれば `pcmanager`、既定は自アプリ名。Mac は[種別 13〜17](README.md)。この選択に Android SDK や HyperOS の版を直接比較する分岐は見当たらない。

## anDrop が旧形式も受ける理由

[anDrop の受信処理](../../../Sources/lyra_channel.py)は、従来の `com.miui.mishare.connectivity:miLyraShareTransfer` と Apple 向けの `com.xiaomi.hyperConnect:miLyraShareTransfer` の 2 通りを完全一致で受け付け、後続のサービス要求にも同じ宛先を求める。Android への送信には引き続き前者を使う。

「旧形式」は anDrop が従来受け付けていた宛先を指す。照合した中で版番号が最も小さい 4.0.3.global にも Apple 分岐があり、OS やアプリの版で受信形式を線引きできない。APK の静的照合だけでは実際に送られる文字列全体や区切り、逆方向の宛先も確定できないため、従来の宛先を使う相手との互換性を保つ。K90 が Mac に旧形式で送信したという実測はない。

beta.1 の集計では受信 7/7 が `lyra_sync` 通過後の `lyra_negotiate` で即時 `OtherError`。送信先探索 4/4 で IPv4/IPv6 の `connect_info` と `share_service` があり、`share_wlan` は 0 件。これらは別方向・別段階の観測。実機が送った宛先もエラー原因もこの集計からは特定できない。

## 静的な再現手順

1. 既存 3 本は [versions.md](versions.md) と同じ配置を使う。公開ダンプ 3 本は上表の一覧 URL の `all_files.txt` 部分だけを下表のパスに置き換え、同じ `?h=` を維持して APK 単体を `build/mi-package-history/` に保存する。ROM 全体は不要。

| 保存名 | 公開一覧中のパス | APK SHA-256 |
| --- | --- | --- |
| annibale.apk | `product/priv-app/MIShareGlobal/MIShareGlobal.apk` | `f17e150677a1168561805802512a94266791455fcb8ad82408c18e24101058a6` |
| mist.apk | `product/priv-app/MIShare/MIShare.apk` | `22c4f6384dd34773d2f61d9ee5238d3e2a6a132daed6f3d8050acc68ed0b692f` |
| venice.apk | `product/priv-app/MIShare/MIShare.apk` | `394d598428c25168c2958e6682809927002014a15786f0a89551d44e9813bc1d` |

2. リポジトリ直下で実行する。`--rom` は公開ダンプ 3 本、`--k90` は取得済みの `build/k90-ota/` 内の `head.bin` と両 APK、`--mac` は Mac の plist を追加する。各指定は独立して省略できる。`--rom --k90` の併用時は 5.4.4 同士の両 DEX も比較する。

```sh
JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home" \
  .venv/bin/python -B scripts/research/xiaomi-lyra-route/package_history.py \
  --rom --k90 --mac /Applications/小米互联服务.app/Contents/Info.plist
.venv/bin/python -B -m unittest discover -s tests -p test_xiaomi_versions.py
```

3. [照合スクリプト](package_history.py) は保存済みファイルの SHA-256、Build Tools 36.0.0 の `apksigner verify` と `aapt2 dump badging` を照合する。MiShare 7 本と K90 の MiConnect 1 本の署名証明書 SHA-256 はいずれも `c9009d01ebf9f5d0302bc71b2fe9aa9a47a432bba17308a3111b75d7b2149025`。署名一致だけでは ROM 収録を証明できない。`--k90` は保存した ZIP 先頭 1 MiB を照合してビルド情報を表示する。範囲取得や APK 抽出は再実行しない。

MiShare では転送分岐の固定位置、定数、コンストラクタ引数も自動検査する。メソッド間の対応は `dexdump -d` の静的読解に基づく（K90 の抜粋は `build/k90-ota/routing.txt`）。上記の単体テストは既存 3 版用。今回の照合では APK を実行せず、K90 実機での宛先・接続・転送成否は未確認。
