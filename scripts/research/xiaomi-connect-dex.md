# MiConnect が Apple 向け小米広告を受け取る条件

2026-12-14 JST。[小米互伝と Mac 版の調査](xiaomi-apple-path.md)の後に[中国向けとして掲載されていた配布物](https://mobileosupdates.com/apps/com.xiaomi.mi_connect_service/60004561)から取得した `com.xiaomi.mi_connect_service` 6.0.456.10 の DEX を調べた。**Android の通常スキャンに、FC66 と可変 UUID とローカル名を受け取る専用の分岐がある**。Mac 版が Core Bluetooth に渡す形式と整合する。受信したデータを端末やファイル転送サービスに対応付ける処理はネイティブ側に続く。

## 対象

- `build/lightweight-13907/MiConnect.apk` の SHA-256 は `a2d054a9229179a3945468926462eab0713b81b973be14ad8268089ca327a5e7`。apksigner で検証した証明書の SHA-256 は `c9009d01ebf9f5d0302bc71b2fe9aa9a47a432bba17308a3111b75d7b2149025` で [MiShare 標本](xiaomi-union.md)と同じ。K90 の搭載版との一致は未確認。
- 以下のオフセットは ZIP から読み出した `classes.dex`（SHA-256 `33af1d0f03dae934131e4e95439eba2cf21633610e40d485c2b381128a18407e`）の先頭からのバイト数。このオフセットは静的な照合に用いた。実行した範囲は[仮想試験](virtual-union/apple.md)に記載した。

## 通常の BLE スキャン

`com.wrapper.ble.BleWrapper.startBleScan`（`0x2b73c4`）には、引数の UUID を `ScanFilter.Builder.setServiceUuid` に渡す経路がある。以下はスキャン結果が既に `BleScanner$BleScanCallback.lambda$onScanResult$0`（`0x2b6370`）へ届いた場合の処理。

1. レコードが空、または RSSI が −90 dBm 以下の場合は戻る（`0x2b638c–0x2b63ca`）。OS や別のフィルターでそれ以前に除外される可能性もある。
2. `0x2b6380` の `0000fc66-0000-1000-8000-00805f9b34fb` と `0x2b6384` の `0000fcc0-0000-1000-8000-00805f9b34fb` を別々に扱う。`ScanRecord.getServiceUuids()` の一覧で FC66 があればフラグを立てる。FC66 以外の UUID は `BtUtils.asBytes` に渡し、その都度同じ変数へ代入する（`0x2b6474–0x2b6526`）。複数ある場合は最後のものが残る。DEX のこの箇所では可変 UUID の制御バイトや個数を検証していない。
3. `0x2b655a` で FCC0 の Service Data、`0x2b656e` でメーカー ID `0x038f` の Manufacturer Data を取得する。FC66 があり、両方の取得結果が null の場合に Apple 分岐へ進む（`0x2b6576`、`0x2b65f6–0x2b65fe`）。どちらかが非 null ならこの分岐から報告しない。空配列と null は区別される。この判定は指定した 2 キーに限る。
4. `ScanRecord.getDeviceName()` の null は空文字列に置換する（`0x2b63e4–0x2b63f4`）。`0x2b660e` で `String.getBytes()` によってバイト列に変換する。`0x2b66c4` の `BleWrapper.onDeviceFound` は public static native。Apple 分岐では第 3 引数が FC66 の完全な UUID 文字列、第 4 引数が可変 UUID のバイト列、第 5 引数がローカル名のバイト列。可変 UUID がない場合やローカル名が空の場合に、ネイティブ側が受理するかはこの呼び出しからは分からない。

## 合成データで個別に試せる処理

`com.wrapper.ble.BackgroundScannerScanRecord.parseFromBytes(byte[])`（public static、`0x2af848`）はバックグラウンド用の独立した広告パーサー。`BackgroundScanner$MiuiNearbyScanCallback.onDeviceFound`（`0x2af460`）が使用する。通常スキャンでは Android 標準の `ScanRecord` を使うため、両者を区別する。

- `parseUuidFrom(byte[])`（`0x2af674`）は 128 ビット UUID の場合、`ByteBuffer` をリトルエンディアンに設定して 2 個の long を読む（`0x2af6c4–0x2af6f0`）。`parseFromBytes` の結果から `getServiceUuids()`、`getDeviceName()`、`getServiceData(ParcelUuid)`、`getManufacturerSpecificData(int)` を確認できる。
- 通常スキャン側の `com.wrapper.btcommon.BtUtils.asBytes(java.util.UUID)`（public static、`0x2be040`）は 16 バイトのバッファに上位 64 ビット、下位 64 ビットの順に `putLong` する。出力は UUID の表示順に戻る。両クラスの静的初期化（`0x2afb24`、`0x2be498`）では基準 UUID、配列、オブジェクトを初期化する。
- [合成広告](virtual-union/apple_trial.py)の 16 ビット UUID、リトルエンディアンの 128 ビット UUID、ローカル名を前者に渡し、得た UUID を後者で変換すれば二つの形式変換を照合できる。Android 16 と 17 の仮想受信で、短い名前・分割データの双方が一致した。通常のスキャン開始、ネイティブ側の復号や発見通知、実機との転送可否は別の検証項目。

## NetBus への接続

[MiShare 側](xiaomi-apple-path.md)で識別した別アカウント用の探索は、サービス ID `00270525` と媒体マスク `0x20006` を使用する。この MiConnect の DEX では汎用の Binder インターフェースから双方向の受け渡しを確認した。

- `com.xiaomi.continuity.netbus.service.NetbusServiceImpl.startDiscoveryV2`（`0x2f5960`）は権限検査等を経て `NetBusManagerNative.nativeStartDiscovery`（`0x2f5a08`）を呼ぶ。`registerDiscoveryListenerInner` は `DiscoveryListenerImpl` を作り `nativeRegisterDiscoveryListener`（`0x2f543a`）へ渡す。
- `NetbusServiceImpl$DiscoveryListenerImpl.onDeviceFound`（`0x2f41dc`）は `IDiscoveryListener.onDeviceFoundV2`、または `getDeviceInfo()` を介して `onDeviceFound` を呼ぶ。`onReceiveData` からも `IDiscoveryListener.onReceiveData`（`0x2f43d2`）を呼ぶ。

DEX だけでは、上記の Apple 広告がネイティブ層で有効な `00270525` の候補と判定され、これらの通知へ到達することは未確認。

## ネイティブ側の広告形式

同じ APK の arm64-v8a 版 `libmicontinuity.so` を静的に調べた。SHA-256 は `37a67158cee923276fe51ceed5d9b88886f64e5a5a77e031e3404baac1adcb35`。以下は ELF 仮想アドレス。ファイル位置とは区別する。

- `0x222555` に `lyra::netbus::disc::DiscoveryProtocolBleApple` の型名がある。再配置表で名前への参照 `0x7f58b8`、型情報 `0x7f58b0` を持つ仮想関数表 `0x7f5858` から、`0x59e0b8` の関数を特定した。`0x20aa18`、`0x266e8a`、`0x2671ea` に FC66 の完全な UUID、`0x1e33d2` に `BleScanCallback::OnBleDeviceFoundForApple` の表記がある。
- `0x59e0e4–0x59e11c` は1番目の入力が16バイト、2番目が空でないことを検査し、UUID の末尾を読む。`0x59e158` は上位5ビットを長さに使う。ビット0が立つと名前先頭の長さを検査し、分割されたデータを処理する。ビット1が立つ名前の追加変換は今回の判定対象外。
- ビット2が立つ場合は `0x59e12c–0x59e154` で名前の全バイトを `0x7127bc` に渡し、戻り値の下位8ビットと UUID の15バイト目を照合する。この関数はバイトの総和を反転するため、検査値は `(~sum(name_utf8)) & 255`。分割時の UUID 側のデータは15バイトから14バイトに減る。合成例で `Lab` は `f0`、`EBES` は `e0`、`米` は `b4` となる。

[本体](../../Sources/lyra_discovery.py)では、Mac 版で確認できた最大4バイトの名前、可変 UUID が1個、短い値の未使用部分がゼロという限定した形を対象にした。FCC0 のサービスデータかメーカー ID `0x038f` が同時にある場合は、専用の Apple 向け形式に分類しない。RSSI は端末や環境によって変化するため診断の足切りには使わない。判定結果は受信形状に限られ、別アカウント利用の許可、相手の本人性、サービス識別子の検証、転送開始を意味しない。

[仮想試験](virtual-union/apple.md)では OS と異なる共有 UID のため Mi Connect の通常インストールが `INSTALL_FAILED_SHARED_USER_INCOMPATIBLE` で失敗した。署名済み APK 自体に変更を加えず、通信権限のない使い捨ての検証用アプリに、ハッシュ確認済みの先頭 DEX だけをローカル試験の入力として渡す。Mi Connect のサービスやネイティブライブラリは起動しない。この入力を本体や実機向けの試験アプリに同梱しない。

## Mac の他の広告と同居する場合

[OPPO を使った試験のログ](apple-radio/README.md)では、Mac が試験用の広告に `8881` を同居させていた。この条件が Xiaomi 側でどのように見えるかを調べるため、[純正パーサーの試験](virtual-union/codec/MiApple.java)を拡張した。

Android 17 の隔離環境で、小米の `BackgroundScannerScanRecord.parseFromBytes` に合成した2通りのサービス一覧を渡した。スキャン応答に含めた名前と一覧の順序は、短い名前と分割データの双方で保存された。

| 試験入力の順序 | 純正の広告パーサーが返した順序 | 通常スキャンで最後の FC66 以外の値を使う場合 |
| --- | --- | --- |
| FC66、8881、可変128ビット | 入力順を維持 | 可変128ビット |
| 可変128ビット、FC66、8881 | 入力順を維持 | 8881 |

右列は通常スキャンの静的解析に基づく予測。通常スキャンの JNI への引き渡しは実行していない。Mac の開始ログに表示された UUID の順序と、受信側が実際に見る順序が一致する保証はない。[受信試験アプリ 0.2 の OPPO 実機比較](apple-radio/README.md)では、追加の 8881 がある条件で①②がともに「順序違い」、通常版と検証版の受信待機を止めた条件ではともに「一致」になった。
