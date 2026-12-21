# 市販版 HarmonyOS 4.2 の華為共有と anDrop Beta

## ベータ 14043 の確認範囲

2026-12-21 JST、マルチベンダーベータ `1c53046`。**連番なしの探索しか届かない場合、OneHop で初回セッションを確立する機能は引き続き未実装。** 今回は新旧端末の混在時の再探索、DTCP の取り消し、診断ログへの記録を個別に確認した。[通常の共有操作とログの添付手順（中国語）](../connect-lab/beta.zh-CN.md)を参照。

- [再探索](../../../tests/test_huawei_mix_retry.py)では、連番なしの探索が届くネットワークで別の現行端末が 3.02 秒後に再試行する場合を再現した。個別照会を待つ間に 3 秒の送信間隔を満たした場合も再探索する。応答を得た場合と、送信時にまだ間隔を満たさない場合は再探索しない。ファイル用ポートの推測は行わない。
- [DTCP 901](../../../tests/test_huawei_dtcp_retry.py) では、相手からの取り消しを処理して次の送信に進めた。空ファイル、複数ファイル、同名の拒否、受取拒否、未完了も検査した。試験内で接続済みの状態を用意している。
- [診断](../../../tests/swift/FeedbackTraceTests.swift)では、同じ終了イベントが繰り返されたときも発見記録と失敗原因が残ること、別の転送の成功記録には混入しないことを確認した。

Apple Silicon 用、ローカル署名・未公証。ZIP の SHA-256 は `219349f574ea789c1b385cfe3e068b0a7e7131e326d0a592ea907e4ee32eca4c`。展開後の本体・共有拡張は共に 14043。待受とオフライン診断を確認し、初回認証は `not_tested`。

## ベータ 14042 の確認範囲

2026-12-21 JST、マルチベンダーベータ `de7f5b2`。**4.2 の隔離試験は、共有先の選択後に接続要求の引数を組み立てるところまで進んだ。連番なしの HBN 104.2.0.185 との初回セッションを開始する機能は未実装。** Mac からはこの探索だけで送信先を選べず、スマホからの初回制御通知も認証済みの接続には進まない。

- **Mac 本体**　[通知の宛先の確認](onehop.md#ベータ-14042-の通知の宛先)を追加した。ブロードキャストへの誤った応答が、同じ番号を持つ後続の Mac 宛ての通知を妨げる問題を合成入力で再現し、修正した。
- **Android API 36 と 37 の隔離試験**　[4.2 の呼び出し元の正常系の一部](entry/SelectEntry.java)を検査用クラスに取り出し、更新後の候補と別 ID の候補で[引数を検査](guest/ConnectArguments.java)した。両方で、端末 ID、両端のモジュール名と `ConnectOption` が一致した。4.2 由来のクラスで後者を Android の Parcel に書き戻し、読み出した後も `Strategy.COAP` と各項目を保持した。純正の画面操作、コールバックの生成、`HwConnection.connectDevice` の呼び出しや要求の送出は試験に含まない。[純正接続サービスの起動条件](connection-guest.md)を参照。
- **追試**　下記の 14041 の手順で `HUAWEI_PUBLIC_REFERENCE` を指定する場合は、同じ標本の `hwframework.jar` も VDEX 3 本と一緒に置く。`public-selected-latest -> connect-arguments-parcel`、`local-second-id -> connect-arguments-parcel` と最後の `PASS` を確認する。宛先の回帰試験は同じ環境で `test_huawei_onehop_destination` を追加する。
- **検証結果**　Python 2,360 件中 2,350 件成功、任意環境の 10 件をスキップ。Huawei 関連 559 件は再実行でも全件成功。Swift 162 件成功。ZIP 展開後の本体と共有拡張の番号、署名、サンドボックス、待受と診断を確認した。内蔵エンジンの 11 か所が検証したソースと一致し、旧版 ZIP と比較すると、このうち `decode_advertisement` だけに差が出た。初回認証の自己診断は `not_tested`。

Apple Silicon 用、ローカル署名・未公証。ZIP の SHA-256 は `8540366dce91e9c00fcf8b73c0df91f3491fc42f14b30c49805f8553368d4dc1`。

## ベータ 14041 の確認範囲

2026-12-21 JST、マルチベンダーベータ `35cf086`。**隔離試験で、共有画面用のデータから Mac の候補を引き直せた。HBN 104.2.0.185 の純正画面での表示、選択操作、初回本人確認、実機の送受信は未確認。** 連番なしの通知だけを受けて OneHop の初回接続を開始する機能は未実装。

- [候補の通知試験](guest/CandidateCallback.java)では Android API 36 と 37 の隔離ゲストで同じ結果を得た。公開 T2Stack で解析した日本語名の Mac を登録し、4.2 由来の `PublishListenerTransport` が `onDeviceFound` を配送した。試験コードが Builder とリスナーをつなぎ、共有画面用のデータを作成した。表示名の更新後も、最初の表示データのキーで最新の候補とその端末 ID、Wi-Fi の IP を参照できた。表示データ自体では接続先 IP は空、ポートは 0 だった。純正 UI と `HwConnection.connectDevice` は実行していない。
- [初回通知の照合](onehop.md#ベータ-14041-の選択後の通知)では、同じ送信元から端末 ID の異なる新しい個別応答を受けても、旧 ID の一致判定と受領応答が残る問題を修正した。Mac の通常の診断レポートで、MainCtrl 通知の一致、照合先なし、ID 不一致、ID 競合を区別できる。
- Python 全体は 2,352 件中 2,342 件成功、任意環境の 10 件をスキップ。試験を 1 件追加した `8cab6ef` で Huawei 関連 552 件が成功した。Swift は 162 件成功。ZIP 展開後の本体と共有拡張の番号、署名、サンドボックス、待受、オフライン診断を確認した。内蔵エンジンの 10 メソッドは試験したソースと一致した。本人確認の自己診断は `not_tested`。

追試は[公開 C 実装の準備](discovery/README.md#実行)で設定した `out` と[展開済みの 4.2 標本](#追試)を使う。通常の探索試験に加え、`HwNearby.vdex`、`HuaweiShare.vdex`、`nearbysdk.vdex` を同一フォルダに置く。以下の例では公開ソースを `build/huawei-research/communication_t2stack` に置いている。

```sh
HBN_T2STACK="$PWD/build/huawei-research/communication_t2stack" PYTHONPATH=tests:Sources \
  .venv/bin/python -B -m unittest test_huawei_hbn_selection test_huawei_onehop_wire
for api in 36 37; do
    HUAWEI_PUBLIC_REFERENCE="$out/public-reference" \
      bash scripts/research/huawei42/run.sh build/hbn-replay "$api" || exit 1
done
```

Apple Silicon 用、ローカル署名・未公証。ZIP の SHA-256 は `66518d604381c0a45f27a4f829faf1a4b6fd614feba845812b56969b1d24ad21`。

## ベータ 14040 の確認範囲

2026-12-21 JST、マルチベンダーベータ `86195c6`。**4.2 由来の処理で Mac の候補登録まで確認した。連番なしの通知だけでは、純正画面から双方向転送を開始できない。** [転送開始のテスト](../../../tests/test_huawei_hbn_journey.py)では Mac の送信先は 0 件で、逆方向の合成着信も本人確認の前で止まった。Pura 70 で往復できたのは HarmonyOS 7 の連番付き通信。

- [Wi-Fi の選択](../../../tests/test_huawei_wifi_link.py)では、従来の en0 が使えず、単一のプライベート Wi-Fi をエンジンと macOS の両方で確認できた場合にも待ち受ける。合成した en1 での応答と、回線切り替え時の古い候補の破棄を確認した。旧エンジンが回線情報を送らない場合は従来の en0 を使う。
- [宛先を省略した探索要求](../../../tests/test_huawei_hbn_uri.py)を旧形式の送信先として扱っていた。ベータでは macOS が通知する UDP 宛先を確認できた場合に限り、該当する要求に専用の応答を返す。Mac のループバックで宛先の取得を確認した。別の試験で、照合表が 64 件埋まった場合に空きができれば元の 10 秒以内の再送に応答できた。実機の要求で宛先省略や再送が起きる頻度は不明。
- [公開 T2Stack の試験](discovery/README.md#実行)で作った `public-reference` を、[追試](#追試)の `run.sh` に環境変数 `HUAWEI_PUBLIC_REFERENCE` で絶対パス指定すると、公開パーサーの出力を 4.2 由来の候補登録処理に渡せる。隔離した Android API 36 と 37 で、宛先明示の日本語名と宛先省略の上限 63 バイト名が共に PC 候補になった。拡張情報を欠く対照は登録前に止まった。無線での受信、純正画面への表示、初回認証は試験に含まない。

Python は 2,337 件中 2,327 件成功、任意環境の 10 件をスキップ。Huawei 関連 536 件と Swift 162 件はすべて成功。Swift の数はループバックを標準試験に追加した `70aaf9a` で集計し、製品コードは同一。Apple Silicon 用のローカル署名版で未公証。ZIP 展開後に本体と共有拡張の番号、署名、サンドボックス、待受、診断を確認した。`onehop_authentication` と `nearby_authentication` は `not_tested`。

ZIP の SHA-256 は `70a15e739023a6318284e64b007258559d5522c67cf53af5b7be7c59a498a6b4`。

## ベータ 14039 の確認範囲

2026-12-21 JST、マルチベンダーベータ `7fa6464`。**同じ端末の探索形式が混在する場合の応答漏れを修正した。HBN 104.2.0.185 の連番なし通知だけで、実機の初回接続や双方向転送を開始する処理は未実装。** この ROM の実機が両方の探索形式を使うかも未確認。

- [混在時のテスト](../../../tests/test_huawei_hbn_discovery.py)では、短時間に異なる応答形式を要求されると先の応答が後の応答を抑止していた。修正後は公開中の同じ送信元・同じ広告 ID で、利用可能な既存方式のポートを伴うときに限り、2 秒間に両形式を 1 回ずつ返せる。返信に使う広告 ID は本人確認にも受信許可にも使わない。再送、別端末、既存の着信待ちを検査した。
- [公開 T2Stack での照合](discovery/README.md)では、100 ミリ秒差で到着する合成要求への応答を比較した。旧版で欠けた 2 件目の応答が修正版で生成され、受け手の通知と端末一覧に同じ PC 情報が入った。別の隔離試験では、Android API 36 上で HBN の純正コードが広告、応答、探索要求の各入力から PC 候補を登録した。両試験は独立しており、実機の共有画面、接続、承認、転送は検証していない。
- [転送開始のテスト](../../../tests/test_huawei_hbn_journey.py)で、連番なしの通知だけでは送信先が 0 件、着信側も本人確認の前で止まることを確認した。制御の受領応答や一般サービスのポートを受信者の承認や転送先に使うことはできない。[純正接続サービスの起動条件](connection-guest.md)と[公式 PC 用 SDK の確認範囲](onehop.md#第三者製-pc-向け-share-engine-と-macos)を参照。

Python は 2,321 件中 2,311 件成功、任意環境の 10 件をスキップ。Huawei 関連の 520 件と Swift の 154 件はすべて成功。Apple Silicon 用のローカル署名版で未公証。ZIP 展開後の署名、サンドボックス、受信待機、オフライン診断を確認した。格納された `huawei_runtime` の探索処理 4 か所は試験したソースと一致した。自己診断の `onehop_authentication` と `nearby_authentication` は `not_tested`。

ZIP の SHA-256 は `e62f409411af5545fb29dd80c8e8c3ae64d701b6ef4a1344405c26f3086f5a53`。

## ベータ 14038 の確認範囲

2026-12-20 JST、マルチベンダーベータ `9797d42`。**HBN 104.2.0.185 の連番なし通知だけでは、現在の通常画面から双方向転送を開始できない。** 同じ LAN で初回の本人確認を完了し、同一の相手に結び付いた制御・データ用の通信路を取得する処理が残っている。[Pura 70 での成功記録](hbn-discovery.md#pura-70-とベータ-14036-の実機再試験)は HarmonyOS 7 で、連番のある通信だった。

| 方向 | 今回の結果 |
|---|---|
| スマホ → Mac | 隔離した Android API 36 で 4.2 の純正クラスが合成データから PC 候補を登録した。別の[着信試験](../../../tests/test_huawei_hbn_journey.py)では、連番なしの探索と制御通知を与えても受信の本人確認に進まなかった。同じ待受期間内に同じ送信元が接続した場合を `huawei_incoming_rejected / huawei_hbn_no_tcp_route` と記録する。これは通知と着信の照合に限る。 |
| Mac → スマホ | 連番なしの応答は一般サービスのポートの有無によらず送信候補にならなかった。[接続後の送信処理](onehop.md#ベータ-14038-の転送試験)に、スマホからファイル専用のポートを受け取る手順を追加した。通常の送信先画面からこの処理を開始する経路は未実装。 |

Python 2,313 件のうち 2,303 件が成功、任意環境の 10 件をスキップした。Huawei 関連の 512 件と Swift の 154 件はすべて成功。別途、API 36 ゲストで[通知されたポートを使う試験](onehop.md#ポート交渉から受信ファイルまでの統合結果)と従来の固定ポート試験が通過した。どちらも試験用の認証済み接続を使用した。

本体と共有拡張は 1.4.0、ビルド 14038。Apple Silicon 用のローカル署名版で未公証。ZIP 展開後の署名、サンドボックス、待受、オフライン診断を確認した。自己診断で `onehop_authentication` と `nearby_authentication` はともに `not_tested`。14037 の vivo 終了案内は含まない。

ZIP の SHA-256 は `f25888cd86443b9f079788a95e5ce8e69f392a6d43922f461cd508d1002a7a88`。

## ベータ 14036 の確認範囲

2026-12-20 JST、マルチベンダーベータ `4c1329e`。**HarmonyOS 4.2 実機での初回認証と双方向転送は未確認。** 4.2 の連番なし通知をファイル転送先に変換する処理は入れていない。

- [着信時の再探索](hbn-discovery.md)を通常の公開待受に追加した。接続元の連番付き応答を使う。初回設定を受け取る前にエンジンが終了した場合は、後から設定が来ても待受を開始しない。
- [初回の接続診断](onehop.md)では、探索相手に一致した MainCtrl の外枠を独立した項目として記録する。本人確認や受取承認は変更していない。
- 同じ商用 4.2 のコードで、Android API 36・37 の隔離ゲストでの PC 候補登録、API 36 での[動画一覧の読み書き](entry/README.md)を確認した。API 37 の動画試験はゲスト準備中に停止した。API 36 の純正転送ライブラリを使う別試験で、拒否・容量不足時は転送を開始せず、許可時は13バイトが一致した。接続には試験用の認証を使用した。

実機確認では同じ LAN で anDrop Beta だけを起動し、まず Mac の送信画面を閉じたまま、スマホの純正「华为分享」から確認する。初回表示と着信、本人確認、受取承認、ファイルの一致をそれぞれ記録する。次に Mac から通常の送信先一覧を開いて逆方向を試す。最後に一覧を閉じて24秒後にスマホから再送し、初回と比べる。

Python は2,286件中2,276件が成功、任意環境の10件をスキップ。Huawei の485件と Swift の153件はすべて成功。ローカル署名・未公証の Apple Silicon 版で、本体と共有拡張の番号、署名、サンドボックス、待受とオフライン診断を確認した。ZIP 展開後の `engine`、`huawei_runtime`、`huawei_onehop`、`dtcp_preview`、`huawei_dtcp`、`honor_dtcp` の実行コードは試験したソースと一致した。

`anDrop-1.4.0-beta-14036-arm64.zip` の SHA-256 は `3e16cd533a2cf2d92975d8b7cdf0dc116351ca1fcd18f1f55a1fb0c1dd945ca3`。

## これまでの検証

[12月20日の追試](hbn-discovery.md)では、初回待機中の広告、4.2 の候補登録、タップ後の経路選択を分けて検証した。

[14029 の接続制御と転送試験](onehop.md)に、純正ライブラリを使った統合試験と、実機の初回認証に必要な条件を記録した。以下の探索とベータ検証は 14028 の記録。

2026-12-19 JST。中国向け Pura 70 Pro / Pro+ の純正「华为分享」と、同じ LAN の Mac の組み合わせを調べた。**純正の探索処理で PC の候補を登録できた。実機の共有先一覧、承認画面、ファイルの送受信は未確認。** HarmonyOS 4.0 など別の版に同じ処理があるかも未確認。

## 調べたファイル

[公開された復帰パッケージの所在](https://hu60.cn/q.php/bbs.topic.106435.html)から、[Huawei 配信元のファイル一覧](https://update.dbankcdn.com/download/data/pub_13/HWHOTA_hota_900_9/c4/v3/W1Zt1qRYST6VkLFQowT1ZQ/full/filelist.xml)と同じディレクトリの `update_full_base.zip` を取得した。ファームウェアを端末に書き込む作業はしていない。

- ZIP は 6,004,774,277 バイト。SHA-256 は `2760e78caa71c67d8f931c2bb9b5b2927d6bcd25f2d33c6d1e85598a6879407c`。内部の UPDATE.APP は 7,203,610,524 バイト、SHA-256 は `082aff495b99dd91f98f6e5c44e4cb91e289dbda377c5efc46fde8c84b2eee4a`。
- UPDATE.APP 内の BASE_PACKAGE_INFO は versionCode 10420185、RollBack、HBN-AL00 / AL10 / AL80。PACKAGE_TYPE は HBN-LGRP1-CHN 104.2.0.185、2024-10-12。対象機種は[華為の型番表](https://consumer.huawei.com/cn/support/content/zh-cn00447891/)で照合した。
- SYSTEM 内の HwNearby は `com.huawei.nearby` 4.2.0.019、Huawei Share は `com.huawei.android.instantshare` 14.2.0.110。Hicom は `com.huawei.systemserver` の split 6.0.0.10。APK 3 本の v2 署名を検証し、署名証明書の SHA-256 がいずれも `603ac6a57e2023e00c9c93bb539ca653df3003eba4e92ea1904ba4aaa5d938f0` であることを確認した。別ファイルの VDEX と共有ライブラリは ZIP 全体、SYSTEM と個別ハッシュで管理する。
- [extract.py](extract.py) に固定版の領域と当初の 9 ファイルの SHA-256（14029 で計 30 ファイルに拡張） を記載。初回のストリーム抽出と、分割 ZIP からの再抽出で APK 2 本と VDEX 3 本が一致した。後から足したフレームワーク、Hicom、共有ライブラリ 2 本も再抽出で一致した。検証済みファイルはローカルの `build/rom-huawei-42/verified/` にだけ必要で、ベータの配布物には含めない。

## 共有画面から LAN 探索まで

以下は同じ版からの静的な確認。ファイル名と行番号は末尾の手順で生成する smali を基準とする。

1. HuaweiShare の `com/huawei/android/hwshare/common/d` は IDTCPService の publish と subscribe を使う。HwNearby の `com/huawei/nearby/DTCP/f$a` 253–274 と `DTCP/f` 1626–1635 を経由し、`controller/NearbyController` と `j/g` が通常の共有について BLE と CoAP を開始する。PC も通常のファイル共有の候補。共有先タップ後は sendFileByPackageName。受信の承認はプレビューが届いた後に行う。
2. `ohos/softbus/discovery/protocol/format/product/share/a`（ShareCoapFormat）330–377、393–702 は shareCapability と `com.huawei.android.instantshare+hwshare` を使用。通常探索ではサービス固有の businessType 指定がない。SoftNet の HwConnection と Hicom の NearFieldManager を経由する。Hicom の同クラス 1571–1706 は能力の配列が 1 要素で該当ビットを含むことを求める。共有は bit 8 で、単独なら [256]。
3. この版の libnstackx_ctrl.so の /device_discover は 0xeecc–0xeee0 で自分または相手の bType が 3 なら処理を中止する。通常の探索は bType 0、mode 1。0x1061c–0x10708 に探索と応答の違いがある。新しい公開版 nStackX を基にした[種別 3 の経路](../huawei-legacy-14025.md)と区別する。
4. 同ライブラリ 0x10880–0x110b0、0x16c74–0x16dac はネットワーク上の wlanIp を内部の wifiIpAddr に変換し、extendServiceData を内部の reservedInfo に渡す。拡張文字列は 1–127 バイト。ShareCoapFormat は summary を大文字の 16 進表現で組み立てる。ShareFormatUtils.e（412–595）には 20 バイトの乱数を使う経路がある。
5. ShareCoapFormat.f（718–1006）は端末側の回線評価、内部 JSON、相手の電波強度を検査する。相手の RSSI が未指定または −127 ならその閾値検査を省略する。それ以外は −65 より大きい値が必要。端末自身の電波、接続状態、チャネルの混み具合も別途評価されるため、同じ SSID でも探索の成立は保証されない。

## どこで失敗したか

ShareCoapFormat.f は SUMMARY を null と比較するが、DiscStructure.getString（1507 行以降）は項目がない場合に空文字列を返す。ここは通過する。次に `ohos/softbus/discovery/service/d$b` が渡す Bundle を `com/huawei/nearby/j/f`（607–834）が直接読むと、欠落した SUMMARY は null になる。これを CoapDevice、InnerNearbyDevice、DeviceStore の順に渡すと、`controller/d.g`（793–817）のマップ検索で登録できない。

[run.sh](run.sh) は使い捨ての Android ゲストで検証する。ネットワーク権限なし、機内モード、IPv4 と IPv6 の外部ルートなしを確認した後で実行した。入力は [anDrop の実装](../../../Sources/huawei_runtime.py)で生成した探索パケット。旧版は 14027 の拡張文字列を固定した。両版の ZIP 内の huawei_runtime のコードと対応する試験用ソースのコンパイル結果も照合した。

[Select.java](Select.java) が ROM の VDEX から選択したメソッドの命令を DEX に再収録する。ShareCoapFormat、DiscStructure、CoapDevice の種別変換と DeviceStore の検索・登録は純正の処理を使う。[試験側](guest/Probe.java) がネイティブ層の JSON 変換、回線評価の入力、ログ出力、メソッド間の受け渡しを担当する。システムサービス全体や無線機を再現する試験ではない。

| 入力 | Android API 36、37 共通の結果 |
|---|---|
| 14027、および修正版から summary だけを除いたもの | 最初の解析を通過後、DeviceStore.g の登録前検索でキーが欠落 |
| 14027 に summary だけを追加 | PC として登録、同一キーで再取得 |
| 14028 の待受通知、個別応答、探索要求 | いずれも type 12 が内部種別 3 の PC として登録、再取得 |
| 内部の IP または拡張文字列が欠落 | JSON 処理で除外 |
| 端末が回線不良と判定 | ローカル回線の検査で除外 |
| 相手の RSSI が −65、−64、−127 | 順に除外、登録、登録 |

12 条件を各環境で実行。実機の画面表示や接続成功を意味しない。記録は `build/rom-huawei-42/guest-36.log` と `guest-37.log`。

## 14028 の変更と残る接続処理

- ベータで「全員」に公開し、受信できる間だけ既存の種別 0 の探索・通知・返信に一時的な summary を付ける。待受中は値を共通にし、待受終了時に破棄する。信頼判定には使わない。この経路では実測していない電波強度を送らない。公開を停止した場合は公開時の返信を再送しない。旧来の種別 3、5 と通常版の送信形式は維持する。
- 純正側の `j/g` 1984–1996 は相手の deviceId と共有モジュールを使って HwConnection.connectDevice を呼ぶ。libnf_onehop.so の 0x35f38 以降で同じ LAN 上のアドレスを探せる。libnstackx_ctrl.so の 0xe998 と 0xe158 では UDP 5684 の /service_msg が制御用。libnf_onehop.so の 0x2a45c–0x2a488 では StartServerOK が通知したポートを DMsg 接続に使う。探索データにファイル転送用の固定ポートが含まれるとは限らない。
- **この版にはその制御交渉と DMsg 転送を実装していない。** 従来の直接接続による模擬往復は別の経路。スマホから Mac へは、共有先表示後に /service_msg が届くかが次の確認点。Mac からスマホへは、ポートなしの応答を受けてもポートを推測して送信先にしない。Wi-Fi の変更、QR、追加アプリ、個別のテスト用画面は不要。端末自身が転送中に Wi-Fi を維持するかは未検証。
- 診断の `huawei_service_msg_seen` は同一 LAN の送信元から制御用のパスを受けたこと、`huawei_summary_no_port` は共有の summary がありポート指定のない応答形式を表す。他機能から同形の通信が来る可能性があり、当該スマホの操作との因果や認証成功は示さない。BLE の `ble_nearby_v9`、`ble_nearby_v9_extended` は通常広告と拡張応答の観測を分ける。ログに summary、制御本文、無線識別子を記録しない。

## ベータの検証記録

試験で使った Mac のコードは [huawei_runtime.py](../../../Sources/huawei_runtime.py)。[通常の待受と探索の回帰試験](../../../tests/test_huawei_native_compat.py)、[診断と宛先の分離](../../../tests/test_huawei_lan_shapes.py)、[BLE 信号の判定](../../../tests/test_huawei_nearby_signals.py)を含む Python 1,318 件、Swift 131 件が通過した。100 MiB の模擬往復は anDrop 同士の既存の直接転送を調べるもので、4.2 純正の転送経路は試験していない。

本体と共有拡張は 1.4.0（14028）、Apple Silicon、macOS 14 以上、ローカル署名、未公証。ZIP を展開して App Sandbox、署名、同梱プログラム 72 本の対象 OS とアーキテクチャ、オフライン自己診断を確認した。配布用 ZIP の SHA-256 は `cc3017f571ab043acee755d1409a017cbc1f5e3acd1fbbc51add023c4788f3bd`。ローカルのログは `build/rom-huawei-42/` の `extract-nine.log`、`verified-packages.log`、`python-14028.log`、`swift-14028.log`、`package-14028.log`。

## 追試

JDK 17、Android SDK の cmdline-tools（Baksmali 3.0.3）と build-tools 36.0.0、dump.erofs、既存の anDrop ビルド環境を使用。配布 ZIP または分割ファイルには SHA-256 固定の同一版が必要。実測した入力は 16 MiB 単位の分割ファイルで、ファイル名は ota- の後に先頭バイトのオフセットを 10 桁の十進数で付ける。再展開先には新規のディレクトリを指定する。

```sh
python3 scripts/research/huawei42/extract.py /path/to/update_full_base.zip build/hbn-replay
sdk="$HOME/Library/Android/sdk"
out=$(mktemp -d)
jar="$sdk/cmdline-tools/latest/lib/apkanalyzer-classpath.jar"
javac -cp "$jar" -d "$out" scripts/research/huawei42/Decode.java
for name in HuaweiShare HwNearby nearbysdk; do
    java -cp "$jar:$out" Decode "build/hbn-replay/$name.vdex" 64 "$out/$name"
done
for apk in build/hbn-replay/*.apk; do
    "$sdk/build-tools/36.0.0/apksigner" verify --verbose --print-certs "$apk"
    "$sdk/build-tools/36.0.0/aapt2" dump badging "$apk" | head -1
done
for api in 36 37; do
    bash scripts/research/huawei42/run.sh build/hbn-replay "$api" || exit 1
done
```
