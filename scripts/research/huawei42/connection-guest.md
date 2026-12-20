# HBN 104.2.0.185 純正接続サービスの起動条件

Hicom 6.0.0.10 は `com.huawei.systemserver` の feature split。`android.uid.system`、`usesNonSdkApi=true`、共有 Java ライブラリ `hisoftbus` を宣言し、`ConnService` は `exported=false`。手元の `Hicom.apk` と VDEX 一式で、標準 Android の通常ユーザーが起動できる公開エントリポイントは確認できていない。接続クライアントが参照する `CommunicationManager` は [既存の調査](onehop.md#初回接続で確認できる-api-の範囲) を参照。

## 2026-12-21 の実測

Google APIs の Android API 36、ARM64 の使い捨てゲストを使った。外部に向かう IPv4 と IPv6 の経路がないことを試験前後に確認した。標準シェルからは、下記 3 パッケージ、共有ライブラリ 2 件、`CommunicationManager` のどれも見つからなかった。対照の Android パッケージ、`android.test.base`、`package` サービスは確認できた。

別途、[抽出時の SHA-256](extract.py) と照合した HBN の 22 部品を、権限宣言のない試験用 APK に同梱した。通常アプリの UID で 2 回に分けて `System.loadLibrary` を実行し、`nstackx_ctrl` は成功、`nf_onehop` は依存ライブラリの不足で停止した。システムサービスの起動や接続 API の呼び出しはしていない。ROM の部品や試験 APK は Mac 版に同梱していない。

新規ゲストで再実行し、`UnsatisfiedLinkError` が報告した不足名を 22 部品の ELF `DT_NEEDED` にある名前だけと照合した。該当したのは `libdl_android.so` で、これを直接要求する部品は `libvndksupport.so` だった。手元の NDK 28.2.13676358 の `meta/system_libs.json` に `libdl.so` はあるが、`libdl_android.so` はない。[Android のネイティブライブラリの公開範囲](https://source.android.com/docs/core/permissions/namespaces_libraries)も参照。通常アプリのローダーで解決できなかったという結果から、ファイル自体の有無や、Huawei 実機での接続失敗の原因は判定できない。

## ホストでのメタデータ確認

次は既存 ROM ファイルのパッケージ情報と ELF の ABI、動的リンク依存名を表示する。`HUAWEI_SDK` はインストール済み Android SDK、`HUAWEI_ROM` は抽出済みの `build/rom-huawei-42` を指す。

```sh
hbn_aapt="$HUAWEI_SDK/build-tools/36.1.0/aapt"
hbn_readelf="$HUAWEI_SDK/ndk/28.2.13676358/toolchains/llvm/prebuilt/darwin-x86_64/bin/llvm-readelf"
for hbn_pkg in Hicom HwNearby HuaweiShare; do
    "$hbn_aapt" dump badging "$HUAWEI_ROM/verified/$hbn_pkg.apk" |
        grep -E '^(package:|sdkVersion:|targetSdkVersion:|uses-library:)'
    "$hbn_aapt" dump xmltree "$HUAWEI_ROM/verified/$hbn_pkg.apk" AndroidManifest.xml |
        grep -E -A 2 'sharedUserId|usesNonSdkApi|E: uses-library|ConnService|NEARBY_OPERATOR_FUNCTION|com.huawei.permission.SOFTNET'
done
"$hbn_readelf" -h -d -n \
    "$HUAWEI_ROM/native/libnear_field_onehop_jni.so" \
    "$HUAWEI_ROM/verified/libnf_onehop.so" \
    "$HUAWEI_ROM/verified/libnstackx_ctrl.so" \
    "$HUAWEI_ROM/native/libsoftbus_jni.huawei.so" \
    "$HUAWEI_ROM/native/libsoftbus.so" \
    "$HUAWEI_ROM/native/libsoftbus_server.z.so"
```

Google APIs の Android API 36 `arm64-v8a` revision 7 では、下記のオフセットを GPT と LP メタデータから確認した。`debugfs` は読み取り専用で開く。各 `ls -p` の対象は system 内で `/system` を付け、system_ext・product・vendor ではパーティションのルートから指定する。別版のイメージではその版のパーティション位置を確認する。

```sh
hbn_image="$HUAWEI_SDK/system-images/android-36/google_apis/arm64-v8a/system.img"
for hbn_dir in app priv-app framework lib64 apex etc/permissions etc/sysconfig; do
    debugfs -R "ls -p /system/$hbn_dir" "$hbn_image?offset=3145728"
    for hbn_offset in 923795456 1167065088 3512729600; do
        debugfs -R "ls -p /$hbn_dir" "$hbn_image?offset=$hbn_offset"
    done
done
debugfs -R 'cat /system/etc/selinux/plat_service_contexts' "$hbn_image?offset=3145728" |
    grep -E '^(package|wifi|CommunicationManager)[[:space:]]'
```

この版では標準サービス `package` と `wifi` のラベルが出る。調べた配布先に Hicom、HwNearby、Huawei Share、`hisoftbus` や `nearbysdk` に対応する名前は出ない。共有ライブラリの登録宣言は `etc/permissions` と `etc/sysconfig` の通常の XML ファイルを `debugfs -R 'cat ファイルパス'` で開き、`library` 要素の `name` 属性で照合する。`android.test.base` が比較用に使える。`libandroid_runtime.so` と `libbinder.so` のファイルは system にある。アプリの名前空間からの利用可否は、通常のリンク条件に依存する。

## 隔離ゲストの標準シェルで登録状態を確認

ネットワークを遮断した使い捨てゲストで、標準の起動が終わった後に UID 2000 の既存シェルから実行する。パッケージマネージャと Binder の登録情報だけを参照する。各パッケージの `missing` はシェルから見える一覧にないことを表す。

```sh
test "$(id -u)" = 2000 && test "$(getprop sys.boot_completed)" = 1 || exit 2
test "$(service check package)" = 'Service package: found' || exit 2
getprop ro.build.version.sdk
getprop ro.product.cpu.abilist64
for hbn_pkg in com.huawei.systemserver com.huawei.nearby com.huawei.android.instantshare; do
    hbn_packages=$(cmd package list packages "$hbn_pkg") || exit 2
    if printf '%s\n' "$hbn_packages" | grep -Fxq "package:$hbn_pkg"; then
        printf '%s present\n' "$hbn_pkg"
    else
        printf '%s missing\n' "$hbn_pkg"
    fi
done
hbn_libraries=$(cmd package list libraries) || exit 2
for hbn_lib in hisoftbus nearbysdk; do
    if printf '%s\n' "$hbn_libraries" | grep -Fxq "library:$hbn_lib"; then
        printf '%s present\n' "$hbn_lib"
    else
        printf '%s missing\n' "$hbn_lib"
    fi
done
service check CommunicationManager
```

`service check` の `found` が示すのは、標準シェルからサービス登録が見えることまで。接続の成立には、相手との初回認証と、その相手に対応した転送経路の確認が必要になる。
