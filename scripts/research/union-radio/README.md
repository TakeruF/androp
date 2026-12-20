# macOS で Union の広告を構成できる範囲

## 2026-12-15　Native Lab 0.2 β の実測

10:29:03 JST、macOS 27.2.1 の Core Bluetooth が `WARNING: The advertisement key 'Service Data' is not allowed` と記録した。その後、広告開始には成功した。Radio 0.3 の画面には同じ通知の先頭に独自 UUID 3331、02FF の 6 バイトなし、FFFF の 27 バイトなしと出た。「ローカル名なし」は規定の名前と一致しないという意味。画面上の UUID 単独では発信元を断定できない。

8881 も Mac 側のログにあったが、他のアプリの停止で Service Data の制約は解消しない。Radio は受信専用で 9954 の読み取りを行わない。この組み合わせでの `no_read` は純正スマホの動作検証には使えない。仮想 Android へ完全な広告を渡せた結果と切り分け、0.2 の実機試験は終了した。以降は [サービス UUID と名前による試験](../apple-radio/README.md)を使う。

## SDK と広告の制約

2026-12-14 JST。Mac から Android に向けて、通常の Union 受信待機を出せるかを調べた。**macOS 27.2 SDK の公開 Core Bluetooth では独自の 128 ビット UUID を指定できるが、必要な 2 件の Service Data とその配置を指定できない。** この制約は Mac が受信候補として発見される方向に関わる。Mac が Android の広告を読む方向には別の [実機観測](../lan-compatibility.md) がある。

[Apple の周辺機器向けガイド](https://developer.apple.com/library/archive/documentation/NetworkingInternetWeb/Conceptual/CoreBluetooth_concepts/PerformingCommonPeripheralRoleTasks/PerformingCommonPeripheralRoleTasks.html) と手元の SDK の `CoreBluetooth.framework/Headers/CBPeripheralManager.h`（173–195 行）では、`startAdvertising` の対応キーはローカル名とサービス UUID 一覧だけ。システムが複数アプリの広告を管理し、登録できた内容がすべて予定どおり届く保証はない。

- `CBAdvertisementData.h` の 45–51 行には `CBAdvertisementDataServiceDataKey` が定義されている。受信情報を表現できても、これを指定して送信できるという契約はない。
- `CBPeripheralManager.h` は前面広告に 28 バイト、追加のスキャン応答には名前用に 10 バイトと記載する。ここに各データ型のヘッダーは含まれない。これを特定の macOS ビルドで得られる物理パケットの長さと見なしていない。公開 API に個別の応答ペイロードや並び順を指定する引数はない。
- GATT サービスの登録は接続後に利用できるデータを用意する操作。接続前の広告に任意の Service Data を追加する機能はない。

## 31 バイトずつの内訳

[Bluetooth SIG の GAP §11](https://www.bluetooth.com/wp-content/uploads/Files/Specification/HTML/Core-60/out/en/host/generic-access-profile.html) の AD 構造は、長さ 1 バイト、型 1 バイト、値の順。長さには型と値が含まれる。[Assigned Numbers](https://www.bluetooth.com/wp-content/uploads/Files/Specification/HTML/Assigned_Numbers/out/en/index-en.html) と [Core Specification Supplement §1.11](https://www.bluetooth.com/wp-content/uploads/Files/Specification/HTML/CSS_v12/out/en/supplement-to-the-bluetooth-core-specification/data-types-specification.html) によると、16 ビットの Service Data は型 `0x16` で値の先頭に UUID が入る。[レガシー広告と応答の上限](https://www.bluetooth.com/wp-content/uploads/Files/Specification/HTML/Core-60/out/en/host-controller-interface/host-controller-interface-functional-specification.html) はそれぞれ 31 バイト。

| 区間 | AD 型 | バイト数 | [OShare 17.25.5 試験](../virtual-union/oshare/README.md)の配置 |
| --- | --- | ---: | --- |
| 広告 | `01` | 3 | Flags |
| 広告 | `07` | 18 | 128 ビットのサービス UUID 一覧 |
| 広告 | `16` | 10 | ヘッダー 2 ＋ UUID 2 ＋ データ 6 |
| 応答 | `16` | 31 | ヘッダー 2 ＋ UUID 2 ＋ データ 27 |

いずれも空きは 0 バイト。短縮 UUID `3331` の展開先の末尾は `00805f9b34fb` となり、必要な `00003331-0000-1000-8000-008123456789` と異なる。名前の型は `08` か `09`。文字列や UUID 一覧に同じ値を含めても型は変わらない。

## オフライン再現

リポジトリ直下で実行する。Python 標準ライブラリと [anDrop の判定関数](../../../Sources/peer_metadata.py) を使用し、無線操作、端末操作、外部通信、実パケットの取得は行わない。SDK のない環境では `--sdk` とその引数を省略できる。

```sh
python3 -B scripts/research/union-radio/check_layout.py --sdk "$(xcrun --sdk macosx --show-sdk-path)"
```

[試験コード](check_layout.py)では、[Android の ScanRecord](https://developer.android.com/reference/android/bluetooth/le/ScanResult#getScanRecord()) に相当する合成データに対し、3 つの異なる条件を比較した。表の「長さ条件」は [OShare の静的調査](../oppo-cross-brand.md) から取り出した必要条件（独自 UUID があり、合計 62 バイト以上）。「配置」は両方の Service Data が既知の固定位置にあるかを示す。どちらも純正パーサーや共有画面を動かした結果ではない。

| 入力 | 合計 | Service Data の長さ | anDrop | 長さ条件 | 配置 |
| --- | ---: | --- | --- | --- | --- |
| 既存の合成例 | 62 | 6、27 | full | ○ | ○ |
| 広告の UUID 一覧と Service Data の順を交換 | 62 | 6、27 | full | ○ | × |
| スキャン応答を省略 | 31 | 6 | partial | × | × |
| 16 ビットの短縮 UUID に変更 | 48 | 6、27 | 対象外 | × | × |
| 独自 UUID と名前 Lab | 26 | なし | partial | × | × |
| 名前 Lab を応答に移動 | 26 | なし | partial | × | × |
| 独自 UUID と名前 Lab の後を仮にゼロで埋める | 62 | なし | partial | ○ | × |

追加の 128 例では、完全・不完全 UUID 一覧、短縮・完全名、名前の長さと配置、別の 16 ビットサービスの有無を変えた。全例とも Service Data は 0 件だった。さらに上限超過、途中切れ、不正なパディングを試験側で除外した。

**長さの一致だけで発見成功とすると誤判定が起き得る。** ゼロ埋め例で固定位置 23 の値は名前 Lab の最初の文字に由来する。表示名の位置 45–60 はすべてゼロで、末尾の値も 0。実際の macOS や Android がこの形に埋めるか、アプリが共有候補として表示するかは未確認。逆に型と長さが正しい 2 件を辞書から読めても、順序を変えた例では固定位置が一致しない。

## 接続試験との切り分け

- Mac で OPPO からの送信を待つ場合は anDrop の既存の `8881` を使う。小米と HONOR の Apple 向け経路では [UUID と名前の試験](../apple-radio/README.md) に別の意味がある。そこでの一致を通常の Union 発見成功として数えない。
- [LinkBeacon.swift](LinkBeacon.swift) はテスト用 Android アプリとの GATT の読み書きを個別に調べる。通常の `9955` の発見や純正アプリの表示は検証しない。OS が他の広告と同居させる可能性は残る。周囲の機器からも読めるステータスに秘密を含めない。
- 通常の Union 広告を試す場合は [隔離した Android 環境](../virtual-union/README.md) や [BLE Lab](../union-android/README.md) など、広告と応答を別々に扱える実装を利用する。実機での送信候補表示、承認、保存確認はそれぞれ別の試験が必要。

## Link Lab 0.2 の試験用広告

0.1 の実機試験では、`FFF0` と `AL` から始まる名前で 1 回目に発見でき、2 回目はスキャンがタイムアウトした。原因は未確定。0.2 はローカル名が届かなくても照合できるように、広告の指定をサービス UUID 一覧のみに変更した。

- 標準入力の JSON は `session` と `status` を含む 1 行。`session` は試験ごとの公開鍵の SHA-256 の先頭 128 ビットを `str(uuid.UUID(hex=key_hash[:32]))` にした値。`status` は従来どおり Base64 で渡す。旧版の `name` だけでは開始しない。
- 指定する UUID は `FFF0` とそのセッションの 128 ビット UUID の 2 個。ローカル名は要求しない。Flags と 16・128 ビット UUID 一覧で構成した場合は 3 ＋ 4 ＋ 18 ＝ 25 バイト。実際の配置や他アプリとの同居は OS に依存する。
- GATT サービスは `FFF0` だけを登録し、`9954` の読み取りと `9953` の書き込みを扱う。セッション UUID は候補の照合にだけ使い、公開鍵のハッシュ全体と暗号化した内容を別に検証する。

下記で入力、広告辞書のキーと UUID の全バイト、読み取り位置、単一の接続元、分割順序、上限、二重書き込み拒否を確認できる。このビルドには Bluetooth マネージャーの実装が入らない。別途 [0.2 の実機試験](../link-lab/README.md)で OPPO からの検出、GATT 接続、ファイル受信を1回確認した。

```sh
out="$(mktemp -d)"
xcrun swiftc -parse-as-library -swift-version 6 -D LINK_OFFLINE_TEST \
  scripts/research/union-radio/LinkBeacon.swift -o "$out/check"
"$out/check"
```
