# 中国版 Redmi K30 5G の MiShare と MiConnect

2026-12-20 JST。中国版 Redmi K30 5G（`picasso`）の公式 ROM **V13.0.5.0.SGICNXM** から抽出した MiShare 本体は **2.2.1（20201）**。同じ ROM の MiConnect は別の APK で、**2.10.171（53）**。両方とも [中国版 Redmi K90 の記録](package-history.md#中国版-redmi-k90-の公式-ota)にある各アプリと Android のパッケージ ID が一致する。

## APK の公開宣言

| アプリ | Manifest の package | versionName（versionCode） | min / target / compile SDK | APK バイト数 |
| --- | --- | --- | --- | ---: |
| MiShare | `com.miui.mishare.connectivity` | 2.2.1（20201） | 26 / 31 / 31 | 18,839,240 |
| MiConnect | `com.xiaomi.mi_connect_service` | 2.10.171（53） | 26 / 31 / 31 | 30,017,485 |

版はバイナリ `AndroidManifest.xml` の `manifest` 要素にある `versionName`・`versionCode`、compile SDK は同要素の `compileSdkVersion`、min / target は `uses-sdk` の宣言値。APK のファイル名やディレクトリ名からは推定していない。

| ROM 内のパス | inode | APK 全体の SHA-256 |
| --- | ---: | --- |
| `/system/priv-app/MIShare/MIShare.apk` | 5378 | `d6d0f0e9be4eb77cda3de3b7ffa2fd3ed96d9b7eb048dba071b5b87f577b0190` |
| `/system/app/MiConnectService171/MiConnectService171.apk` | 372 | `12d4add0b7210012da7239392e46b681ce429e30dca1712f90547305ac4f8725` |

K90 側は `annibale` の `OS4.0.7.0.XPKCNXM`（Android 17、SDK 37）。`product` 配下の MiShare 5.4.4_20261023_1950（50404）と MiConnect 6.0.456.10（60004561）はどちらも target SDK 36。ここで比較したのは各アプリの ID だけ。既存の **MiShare 7 本・6 版**での Apple 向け宛先の判定に今回の 2.2.1 は含まれず、2.2.1 での有無は未判定。

## 同一 ZIP と判断した根拠

[公式配布ファイルの記録](../overnight-1219.md#旧式の共有広告を見分ける条件)にある `miui_PICASSO_V13.0.5.0.SGICNXM_5d1ab6f4d3_12.0.zip`。ZIP64 の総長は 4,600,691,562 バイト。先頭 65,536 バイトと末尾 131,072 バイトから中央ディレクトリと先頭の `META-INF/com/android/metadata`（337 バイト、CRC32 `a0ad6740`）を照合した。OS は次の OTA 項目で確認した Android 12、SDK 31。

```text
pre-device=picasso
post-build-incremental=V13.0.5.0.SGICNXM
post-build=Redmi/picasso/picasso:12/RKQ1.200826.002/V13.0.5.0.SGICNXM:user/release-keys
post-sdk-level=31
```

1. **取得範囲**　残存する取得記録の総長と ETag `D082077C6E5843F558AC79741D29491A-400` は共通。両端を含む ZIP 内のバイト位置で、共通の先頭 8 MiB は 320240865–328629472（CRC32 `a2a04fb4`）。MiConnect 抽出時の後続 12 区間（328629473–718699744）はすべて MiShare 側にもある。後者は 101 件から重複 3 件を除いた 98 区間で、3485188767 まで隙間なく続く。
2. **項目の境界**　`system.new.dat.br` のローカルヘッダーは 53 バイト。データ開始は 320240918、長さ 3,164,947,850 バイト、ZIP 上は無圧縮、CRC32 は `92fc200f`。次の `system.patch.dat` は 3485188768 から。同じ中央ディレクトリにある `system.transfer.list` は展開後 25,784 バイト、CRC32 `69b25788`。転送表の `new` 範囲の合計は 1,290,749 ブロック × 4,096 バイトで、次のログの展開長と一致する。
3. **抽出時の記録**　MiConnect（job104）は共通の先頭 8 MiB を照合し、先頭からの再抽出で APK 全バイトが一致。MiShare（job122）は同じ先頭部分を照合し、`picasso-122.log` に `full_crc_and_brotli: OK`、展開長 5,286,907,904 バイト、inode 5378 と上記パス・版・サイズを記録。両方で `/system/app` は inode 84、101 項目。

今回再確認したのは残存する ZIP の一部・範囲記録・抽出記録と両 APK。全データの展開結果は抽出時の記録に依存する。ETag は取得対象の照合用で、ZIP 全体のハッシュや全パーティションの検証結果はない。

## MiShare 2.2.1 の `classes2.dex` の部分一致

対象は 6,679,176 バイト、SHA-256 `460693b11c77fbf30071ca5a2a1906be4ac987a89d5d6ab0da8909aaa7ca736a`。ASCII の大文字小文字を区別せずに比較した。`string_ids` の各文字列全体と、`type_ids` が指すクラス記述子の末尾のクラス名（パッケージを除く）で完全一致を別々に数えた。型参照も含む。

| 語 | 生バイトの出現数 | 語を含む文字列数 | 文字列の完全一致 | 語を含むクラス名数 | クラス名の完全一致 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Lyra | 1 | 0 | 0 | 0 | 0 |
| mDNS | 5 | 5 | 0 | 5 | 0 |
| Union | 6 | 6 | 0 | 0 | 0 |

`Lyra` の唯一の一致は DEX 先頭から `0x2171be` の `LYRa`。最初の文字列データは `0x48a618` で、この 4 バイトは文字列領域の外にある。`mDNS` は `DatagramDns…` のうち `Datagram` の末尾の m と次の Dns にまたがり、`Union` は `union…` という長い文字列の先頭にある。いずれも独立語や同名クラスの存在を示す根拠には使えない。

## MIUI 13 の通常共有と既存の同一 Wi-Fi

**LAN 情報だけでの共有先の新規表示も、BLE 発見後に既存 LAN を選んで直接送受信する経路も確認できなかった。** 上記の工場版（MiShare 2.2.1、MiConnect 2.10.171）で、`GuidePreference`（`0x2cf400`）は受信側がコントロールセンターで「互传」を有効にし、送信側が共有画面で相手をタップするよう案内する。位置は MiShare の `classes.dex` 先頭からの `code_item` バイト位置、`+` 以降は命令列先頭からの 16 ビット単位（ともに 16 進）。

### 相手の発見と受信待機

- **送信先探索**　`MiShareService` の `discover` / `discoverWithIntent` → `ActiveState`（`0x2a2534+48b`）で種別 1 → BLE の `BluetoothLeScanner.startScan`（`0x2abfb4+14`）。
- **受信待機**　`enable` → WLAN 有効の通知 29 と状態条件を経て `EnablingState`（`0x2a417c+95`）で種別 1 → BLE の `BluetoothLeAdvertiser.startAdvertisingSet`（`0x2aadcc+75`）。「请开启WLAN后使用」に対応する `WifiManager.isWifiEnabled`（`0x2a4528+10`）は WLAN の有効判定のみで、同じ AP への接続や LAN 経由の転送を示さない。

通常操作に伴う IDM 探索・広告は `odin` 限定（`0x296ea8+1d` / `0x296c60+11`）。`picasso` は別途 `ConnectivityService.onCreate` からの初期化条件（`0x2accd0`、MiConnect の versionCode 40 以上または `odin`）を 53 で満たす。準備完了後の `MiShareGuideService` 登録は `0x142`（IP Bonjour・BLE・UWB）を指定する（`0x2ad3cc+25`）。IDM 発見通知では既存候補の `uwb_hit` / `uwb_rank` を更新する（`0x29ed80`）。登録指定は広告の実送出を保証せず、広告だけで新規表示や LAN 転送の可否は判断できない。

### 送信先の選択と受信時の主回線

`MiShareService.send` / `TransActivity` の `SEND_TASK` は `onStartCommand` を経て `ActiveState` に届く。`0x2a2534+110`～`+13c` で発見種別とは別の `KEY_SUPPORTED_GUIDING_NETWORK_TYPE` を読み、次の組を選ぶ。1・2 以外は `+11f` で戻る。

| 送信先の判定 | 誘導方式 | 主回線 | 既存の MIUI 連携を使わない場合の処理 |
| --- | --- | --- | --- |
| 一般端末（1） | `GATT` | `WIFI_P2P`（1） | 送信側で `WifiP2pManager.createGroup`（API 31 では `0x2c34dc+37`） |
| PC（2、`RemoteDevice.isPC`） | `BLE_DIRECT_BROADCAST` | `WIFI_AP`（2） | AP 側に `WifiManager.addNetwork` / `enableNetwork` / `reconnect`（`0x2c0460`）。既存 LAN の継続利用や Mac がこの分岐に入るかは未確認 |

受信側は接続通知（メッセージ 12）後に `ConnectionConfig.getMainNetworkType`（`0x29f3b8+13` / `+21`）で指定済みの主回線を読む。1 は `0x200007` を経て通常は `WifiP2pManager.connect`（`0x2c322c+82`）でグループへの接続を要求する。2 は AP 側の `0x300001` に進む。

送受信とも、`MiuiSynergySdk.queryRemoteDevices` の表に対応する端末があり `getConnectType() >= 2`（`0x2bf5ac`）なら、`getMirrorAdvConnection`（送信 `0x299a0c+12f`、受信 `0x29cfc8+ce`）に分岐し得る。この既存連携が使う回線は未確認。

## ローカル追試

リポジトリ直下で、`MISHARE` と `MICONNECT` に手元の各 APK のパスを指定する。標準ライブラリのみ使用。抽出用の中間ファイルや ROM は不要。2 行目の合成試験は APK も不要。

```sh
.venv/bin/python -B scripts/research/xiaomi-lyra-route/k30_package.py "$MISHARE" "$MICONNECT"
.venv/bin/python -B "$PWD/tests/test_xiaomi_k30_package.py"
```

[照合スクリプト](k30_package.py)はサイズと SHA-256 が一致した標本だけを開き、上表の宣言値と件数を JSON で返す。各語の列順は `raw`、`in_strings`、`exact_strings`、`in_classes`、`exact_classes`。別版や引数の取り違えはエラーになる。APK 単体から収録元 ZIP やパスを復元することはできない。

通常共有の分岐は上の追試とは別に、同じ標本の画面リソースと命令を静的に照合した。正規の利用者確認・認証が前提。別プロセスの共有画面での実際の表示や Mac 版 anDrop との同一 Wi-Fi での直接送受信は未確認。対象はこの ROM の MiShare 1 版と MiConnect 1 版に限る。テスターの K30 系は搭載版が未確認で、更新版や K90 など他機種にも結果を一般化できない。APK の実行や anDrop の動作変更は行っていない。
