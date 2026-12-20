# 小米互联服务の Mac 向け広告と転送経路

2026-12-15 JST 追記。[MiShare 5.5.0 の経路判定と合成試験](xiaomi-lyra-route/README.md)でスマホから Mac への送信を調べた。正規化後の広告 ID が同じ BLE と mDNS の候補は媒体を合算する。Apple 向け BLE 単独では基本チャネルから承認後の P2P へ、mDNS を含むと WLAN へ進む分岐がある。無線上の入力を有効な候補に変換できるか、未ログインでも認証が成立するかは未確認。

2026-12-14 JST。Mac 版 4.0.0 (524) では、ファイル転送用の探索に **BLE と mDNS の両方**を指定している。Mac が発信する Apple 用 BLE 広告には固定の `FC66`、データを収めた可変の 128 ビット UUID、ローカル名を使う。Core Bluetooth の公開 API に渡す辞書にはこの 2 種類のキーで足りる。小米端末の標準共有画面に出るために必要なデータの中身や、接続成立までは未確認。

## 公式に案内されている使い分け

| 機能 | 操作と条件 | 根拠 |
| --- | --- | --- |
| 通常のファイル送受信 | 対応する HyperOS 2 端末と iPhone・iPad・Mac の組み合わせ。Apple 側でアプリを起動し Bluetooth と同一 LAN を使う。Apple から送る場合は小米側の受信公開範囲も確認する | [Xiaomi Share FAQ の Q12](https://www.mi.com/global/support/faq/details/KA-717266/) |
| 端末間の画面連携 | 同じ小米アカウントでのログインが案内されている。ファイル転送を試す際には画面連携の条件と区別する | [小米跨端智联](https://hyperos.mi.com/continuity/abilities/ab0016) |
| 贴贴分享 | 対応する HyperOS 3 端末と iPhone 12 以降、iOS 17 以降。双方をロック解除し Bluetooth と WLAN を有効にして NFC で近づける。アカウント制限なしの記載はこの機能に適用する | [贴贴分享の操作手順](https://hyperos.mi.com/continuity/abilities/ab0018)、[小米開発者向け説明](https://dev.mi.com/xiaomihyperos/documentation/detail?pId=2135) |

[中国 App Store の配布ページ](https://apps.apple.com/cn/app/%E5%B0%8F%E7%B1%B3%E4%BA%92%E8%81%94%E6%9C%8D%E5%8A%A1/id6673908449?platform=mac) にある「小米互传」「跨屏协同服务」の版と、対象端末に入っている版は別々に確認する。上記だけで中国版 K90 の AirDrop 対応や、iPhone 版の実際の広告形式は決められない。

## 静的検証の範囲

`小米互联服务.app/Contents/Resources/hyperconnect-addon/frameworks/` の arm64 版を、`nm`、`otool` と定数のバイト列で照合した。以降は各 Mach-O のロード前の仮想アドレス。アプリ・SDK は起動せず、実機や無線通信の観測、アカウント情報の取得は行っていない。[既存の記録](mac-share-evidence.json)と照合した標本を以下に示す。

| 記号 | ファイル | SHA-256 |
| --- | --- | --- |
| H | `HyperConnectSDK.framework/Versions/A/HyperConnectSDK` | `40bc90f867b8f2a6ddb4f60ab24b9227ac6b0497720fdbe8ee26ab83c817aaf6` |
| M | `micontinuity_sdk.framework/Versions/A/micontinuity_sdk` | `fce84d12b2b8507a73d0a6966d41677781b7a455821465af37cd26ce68c4d12f` |

### 広告・探索・接続の分岐

- H の `HyperConnectTransferMgr::startNetbusService`（`0x9487f8`）は同じサービス ID で広告と探索を開始する。[Android との照合](lan-compatibility.md)で確認した ID は `00270525`。広告は `0x948b14` から参照する `0xbd9510` の先頭値 `0x20004`、探索は `0x948c98` から参照する `0xbd9520` の先頭値 `0x06` を使う。M の `AdvertisingProtocolFactory::CreateProtocol`（`0xd3354–0xd33bc`）で BLE が `2`、mDNS が `4`、BLE_APPLE が `0x20000`。したがって Mac は Apple 形式で広告し、探索側では通常 BLE を指定する。どちらも mDNS を併用する。
- H の `beginTransfer`（`0x949634–0x949688`）には、`isFromNetwork` が偽で `discMediumTypes & 4` が成立すると `createWifiChannel` に進む分岐がある。真の場合はビット 7 または 16 を見る。該当しない場合は `createBleChannel` に進む。mDNS から Wi-Fi チャネルを選べる可能性が高い。ここに達する前の候補登録に BLE が不要かは未確定。
- H の `createWifiChannel`（`0x94a154` 付近）には `isSameAccount` の判定と、別アカウントの Wi-Fi LAN 送信で相手の承認を待つ処理に対応するログがある。`app.asar` の `dist-electron/main.js` にも `listFileTransferDevices` と同一・別アカウントごとの候補がある。別アカウント向けの分岐は存在する。未ログインの第三者アプリから送れるかは未確認。
- [Lyra の mDNS 診断](lyra-lan.md)で扱う `_lyra-mdns._udp.local` は発見の手がかり。ファイル転送の処理は[別のチャネルとメッセージ](lan-compatibility.md)を使用する。`miShareBasic`、`miLyraShareTransfer`、`FileSendProtocol` まで進むことを mDNS の応答だけで判定しない。

### mDNS の TXT と接続情報

M の `MdnsAdvertising::UpdateAdvertisingParams`（`0x4c4c30–0x4c4c3c`）は `AppData=` に符号化を指定する。`SetTxtDataByKey` から `AddTxtDataByKey`（`0x4c8d74`、`0x4c8ad0–0x4c8b54`）に進み、Base64 にしてからキーを含め 200 バイト以内に分割する。`AppData=` は 8 バイトなので値は 1 項目あたり最大 192 バイト。

`MdnsUtils::ToDeviceInfo`（`0x4c86d4–0x4c87c8`）の受信処理では、`AppData=` は同じキーの値を順に連結してから Base64 を復号する（`0x4c88e0–0x4c8a1c`）。`MediumType=` は整数、`CH=` と `TS=` は 10 進整数として取り出す。キーがすべて必須かは未確認。複数の `AppData=` を単純な辞書に変換すると一部が失われる。

さらに `AdvertisingProtocolMdns::GenerateConnectInfo`（`0xd4bc0–0xd4c3c`）には、値が非ゼロのとき、型 `0A`、長さ `03`、値 `01` と上位バイトから並べた 2 バイトを加える箇所がある。`DiscoveryProtocolMdns::ParseConnectInfo`（`0x10d69c–0x10d6e0`）も先頭バイトの最下位ビットを見て長さを確認し 2 バイトを復元する。これを DNS-SD の SRV ポートと同一視する根拠は得ていない。

### Mac が BLE で広告するデータ

[Apple の Core Bluetooth ガイド](https://developer.apple.com/library/archive/documentation/NetworkingInternetWeb/Conceptual/CoreBluetooth_concepts/PerformingCommonPeripheralRoleTasks/PerformingCommonPeripheralRoleTasks.html)が示す 2 キーと、M の `-[PeripheralManager startAdv]` が組み立てる辞書が一致する。広告内容がすべて電波に載る保証はない。

| Core Bluetooth のキー | 値 | M での根拠 |
| --- | --- | --- |
| `CBAdvertisementDataServiceUUIDsKey` | 固定 `FC66` と 16 バイトの可変 `first_data_` をこの順で並べる | `0x629418` の半語はメモリ上で `FC 66`。`0x609fd4–0x609ff4` でそのまま `CBUUID` 化。`0x629500` と `0x629520` で配列へ追加 |
| `CBAdvertisementDataLocalNameKey` | `second_data_` を UTF-8 として扱う | `0x62c340–0x62c384` で 2 フィールドを設定。`0x6295c4–0x629624` で辞書を渡す |

`BleAdvertising::MakeWrapperDataAndParam`（`0x54ece8–0x54ed0c`）から定数 `0000fc66-0000-1000-8000-00805f9b34fb`（`0x8a0280`）も参照される。以下のバイト順は `CBUUID.data` の順。無線上の生バイト列には適用しない。この経路では `3331` の 6/27 バイトの Service Data を Mac から追加で渡す処理は見当たらない。SDK 内部で作る可変部分は引き続き必要。

### 合成データで照合できる範囲

M の `AdvertisingProtocolBleApple` は `IsMacDeviceType` に応じて容量を選ぶ（`0xd33a4–0xd33bc`、`0xd8010–0xd8038`、`0x856150`）。Mac は UUID 16 バイトとローカル名最大 4 バイト。非 Mac の分岐は後者が 26 バイト。ここでは Mac の単一セグメントで、追加のチェックサムや名前の符号化を使わない場合だけ扱う。

1. `CorrectFilterData`（`0xd8314–0xd8334`）で内部フィールドの配置を処理した後、UUID の先頭 15 バイトをデータ用に割り当てる。短い入力には `0x1e` を使う型・長さの処理（`0xd83b4`）もある。任意の短い入力へのゼロ埋めは未検証。
2. 末尾の制御バイトを `c`、`n = c >> 3` とする。`c & 7 == 0` なら UUID 先頭の `n` バイトがデータで、ローカル名は端末名。`c & 7 == 1` なら UUID 先頭 15 バイトに、ローカル名先頭 `n` バイトの Base64 復号結果を連結する。残りは端末名。長さはバイト単位。送信処理は `0xd84b0–0xd85b4`、名前の追加は `0xd86c0–0xd880c`、分割は `0xd0b34–0xd0c64`。
3. `-[CentralManager centralManager:didDiscoverPeripheral:advertisementData:RSSI:]` は Service Data、Manufacturer Data を個別に読み（`0x6194cc`、`0x6196a4`）、UUID 一覧から長さ 16 のデータを確認し（`0x619914–0x619a1c`）、ローカル名を UTF-8 として読む（`0x619af8–0x619b60`）。`DiscoveryProtocolBleApple::CorrectFilterData`（`0x10cd50–0x10d128`）は先頭フィールドが 16 バイト、後続が空でないことを確認して制御バイトと Base64 の長さを扱う。名前の符号化・チェックサムを伴う別の分岐は対象外。転送アプリが常にこの受信処理を選ぶかは未確認。

| 合成入力 | 可変 UUID | ローカル名 | 復元を期待する内容 |
| --- | --- | --- | --- |
| 任意の 15 バイト `D` と名前 `Lab` | `D` に `78`（16 進）を追加 | `Lab` | `D`、名前 `Lab` |
| `D` に ASCII の `ABC` を追加 | `D` に `21`（16 進）を追加 | `QUJD` | `D` と `ABC` の連結、名前欄の残りは 0 バイト |

上の例は外側の符号化だけを調べる。正しいサービス情報、端末 ID、信頼関係を表すものではない。anDrop では、この形を単独の合成データで往復確認し、長さ不足・不明フラグ・複数候補の曖昧さを検出できる。次の検証点は、公式アプリと対応端末の組み合わせで、発見、承認、転送完了のどこまで進むか。固定 UUID や mDNS の一致だけで端末を送信先へ昇格させない。

## Android 版が指定する探索媒体と試験の境界

小米互伝 5.5.0 の別アカウント向け探索には **BLE_APPLE が明示的に含まれる**。対象は [APK 一覧](union-apk-evidence.json)の SHA-256 `2af77172c368557f85df2286c955a9122de05210e9ccd340de2bf4d75c9209f8`。以下のアドレスは APK 中の展開済み `classes.dex` のファイル先頭からのオフセット。クラス名は DEX の表記を使用した。

1. `u1.v` のコンストラクタ（`0x51b984`）に `LyraDiffAccountShare` とサービス ID `00270525` があり、探索用の `u1.v$d` と受信用の `u1.f` を組み立てる。`u1.v$d.f()` はデータ種別 `NORMAL` を返す。`u1.v$d.g()`（`0x51b938`）は `4`、`0x20000`、`2` を `com.xiaomi.continuity.netbus.MediumType.mergeType`（`0x40b188`）で OR 結合する。静的フィールドの値を照合すると `MDNS`（`0x76a681`）、`BLE_APPLE`（`0x76a669`）、`BLE`（`0x76a667`）で、合計は `0x20006`。
2. 親クラスの `u1.l.d`（`0x51b0b4`）は両メソッドを呼ぶ。`u1.l.j` は `StartDiscoveryOptionsV2.Builder.setMediumType`（`0x51b21c`）と `NetBusManager.startDiscovery`（`0x51b274`）を呼ぶ。V2 対応時には `NetBusManager.lambda$startDiscovery$17`（`0x40e670`）から `INetBusService.startDiscoveryV2` へ進む。Binder のプロキシでは `IBinder.transact`（`0x408ed6`）を使う。`NetBusUtils.getServicePackageName`（`0x40ec10`）と `ContinuityServiceManagerConnector`（`0x3eb650`）は `com.xiaomi.mi_connect_service` を指す。
3. 受信側では `u1.f.onDeviceFound`（`0x51a694`）と `onReceiveData`（`0x51a858`）が `m` に進む。ここでは端末種別と媒体を検査した後、既に組み立てられた `DiscoveryData` を `n` に渡す（`0x51a39e`）。続く `u1.K.b`（`0x51f528`）はビット 0 を TurboMode として参照する。これは受信した BLE の生バイト列のビット 0 という意味ではない。

当初の anDrop と MobileOSLab のアーカイブには `com.xiaomi.mi_connect_service` 本体がなかった。後から取得した [Mi Connect 6.0.456.10 の解析](xiaomi-connect-dex.md)で Android 側の専用受信処理を確認した。MiShare.apk の両 DEX と両 ABI の `libmicontinuity_sdk.so`、`libmiexpress-jni.so` に `FC66`、`DiscoveryProtocolBleApple`、`CorrectFilterData` の ASCII 文字列は大文字小文字を区別せずに検索しても見つからない。定数の別表現や名前が除去されたコードの有無は不明。後述の受信は別パッケージの `libmicontinuity.so` が担当する。

### 合成試験で切り分ける 3 か所

| 試験 | 実行範囲と期待値 |
| --- | --- |
| [広告の受信試験](virtual-union/apple_trial.py) | [自作の Android 受信器](virtual-union/apple/Receiver.java)で UUID と名前を照合する。既存の [Union 用 MiGroup](virtual-union/codec/MiGroup.java) が使う `MiBleDevice.fromScanResult` は `0x3b21f8` からの処理で生広告の添字 33・34 も読むため、最大 31 バイトのこの広告を渡す試験には適さない |
| Xiaomi 側の探索条件 | `u1.v$d` のコンストラクタ（`0x51b964`）と親コンストラクタ（`0x51b048`）はオブジェクト・フラグの初期化とフィールド代入のみ。外側のインスタンスとサービス参照を空にして `protected int g()` だけを呼び、探索開始前のマスク `0x20006` を確認した |
| Xiaomi 側での受信後の変換 | `u1.f` の `private java.util.BitSet n(com.xiaomi.continuity.netbus.DiscoveryData)` は非 static（`0x51a220`）。引数または `getData()` が null なら null、ほかは `BitSet.valueOf(byte[])` を返す（`0x51a234–0x51a24a`）。配列長の制限はなく空配列は空集合、`01 02` はビット 0 と 9。`getExtendData`、媒体、データ種別は参照しない |

`u1.f` のコンストラクタ（`0x51a2d0`、引数は順に `String`、`u1.s`、`NetBusManager`、`u1.c0`、`AtomicBoolean`）はオブジェクト・フラグ・マップの初期化と代入のみ。`DiscoveryData.Builder().setData(bytes).build()`（`0x4053d0`、`0x405360`、`0x405348`）の合成入力でサービスの登録や起動から切り離し、[純正処理の単独試験](virtual-union/codec/MiApple.java)でビット 0 と 9 を確認した。[仮想試験結果](virtual-union/apple.md)も参照。どちらの OEM メソッドも広告の可変 UUID を復号しない。

DEX の照合例。次のコマンドはアーカイブをメモリ上で読む。出力の先頭 6 バイトは `u1.v$d.g` の定数 4 と `0x20000` の指定に対応し、続く `12 22` が定数 2。

```sh
python3 -B - <<'PY'
from hashlib import sha256
from zipfile import ZipFile
with ZipFile("build/lightweight-13907/MiShare.apk") as apk:
    dex = apk.read("classes.dex")
assert sha256(dex).hexdigest() == "32bbf222c29560a9b7c71945076bcf5e5e56c39a6423329d15b423dce010f3ff"
for offset in (0x51b938, 0x51a220):
    size = int.from_bytes(dex[offset + 12:offset + 16], "little")
    print(dex[offset + 16:offset + 16 + size * 2].hex(" "))
PY
```
