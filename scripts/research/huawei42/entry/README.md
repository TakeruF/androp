# HBN 4.2 の共有候補と受信前のプレビュー

**既存 LAN の Mac を純正の共有相手として登録・初回認証できる正規の第三者向け経路は、手元の資料では確認できなかった。** 端末内の共有依頼、探索結果、認証済みセッション、一覧への利用者の承認はそれぞれ別の段階。対象は中国版 Pura 70 系 HBN 104.2.0.185、HwNearby 4.2.0.019、Huawei Share 14.2.0.110。商用 4.0 は標本なし。公開版 OpenHarmony 4.0 にこの UI の条件を外挿しない。

## 通知とプレビューの追加試験

[専用の隔離ランナー](guest/README.md)で **API 36 は通過**。API 37 は起動確認時に権限関連で停止し、試験 APK 導入前のため未実施。[探索から PC 登録までの別試験](../README.md)は API 36・37 とも各12条件を通過した。

- **候補通知**　[EntryProbe](EntryProbe.java) が合成候補を純正 `PublishListenerTransport` に渡し、指定した Handler スレッドで発見3回・消失1回を順に受け取った。同じ `summary` の別端末も Parcel 往復後に各端末の ID を保持した。探索サービスや旧 PC の除外判定は実行していない。
- **DTCP 901**　外側12バイトは試験側で処理した。純正 `FileShareInfo` で2件・500件の一覧を読み、Parcel 往復後に再符号化すると元データとバイト単位で一致した。一覧数を0件・50,001件と申告すると一覧は `null`、2件例の末尾1バイトを欠くと `EOFException` になった。

**ベータ 14036 の動画一覧**　901 同士で、送信側が動画1件にサムネイルを指定した場合にメディア形式を生成する。API 36 の隔離ゲストで、Mac 側が合成した一覧を 4.2 の純正コードで読み取った。Parcel 往復後の動画数1、画像数0、APK数0、サムネイル、ファイル名、パス、サイズ、MIME 型を照合し、再符号化後に全バイトが一致した。試験用のサムネイルは形式確認用の短いバイト列で、画像表示や動画本体の送受信は試していない。

実機の通常共有画面での表示・選択、正規の初回認証、利用者の承認、同一 Wi-Fi 上の双方向転送は未確認。

## 静的照合の対象

行番号は [既存展開](../README.md) の `build/rom-huawei-42` 以下の smali。N は `HwNearby/com/huawei/nearby`、D は `HwNearby/ohos/softbus/discovery`、A は `nearbysdk/com/huawei/nearbysdk`、S は `HuaweiShare/com/huawei/android/hwshare`、H は `native/Hicom/com/huawei/systemserver`。H の NearFieldManager と NearFieldUtil は `emcom/nearfieldonehop` 配下。

## 最初の境界

- **スマホのアプリからの共有**。S `ui/ThirdShareActivity.g` 78–231 は Android の `SEND` と `SEND_MULTIPLE` を `InstantShareContainerView.k(Intent)` に渡す。S `permission/ThirdShareService$a.g(Bundle)` と `DirectArrivalService$a.f(Bundle)` 64–90 は Binder の呼出 UID で処理し、通常復帰で 0 を返す。前者の `n/o` 619–1025 と後者の `n` 684–931 は前景、Bundle、UID ごとの許可結果（未登録時 false）などを確認。許可後の宛先はそれぞれ端末内の `ThirdShareFaActivity` と `ThirdShareDirectArrivalActivity`。0 から認可、画面表示、ネットワーク接続は判断できない。
- **スマホのサービス登録**。N `controller/NearbyController.E/I/O` 3588、4298、4914 付近は publish、socket listener 登録、subscribe の各冒頭で `util/Util.m` 6020–6705 を呼ぶ。Binder UID・パッケージの確認、`NEARBY_OPERATOR_FUNCTION` の検査と不許可時の例外経路がある。H `connection/ConnService$ConnServiceImpl.checkPermission` 104–196 にもシステム側の判定と `huawei.permission.ACCESS_CONNSERVICE_PERMISSION` がある。`startDiscovery/registerDiscoveryCallback/publishService/connect/acceptConnect` は権限拒否で −3。いずれもローカルの呼出元に対する検査で、LAN パケットで与えられる権限ではない。
- **Mac 側に欠けるもの**。純正の `com.huawei.android.instantshare+hwshare` に対応する正規のモジュール登録・認証済み接続を既存 LAN 上で提供する実装。端末側にもモジュール検索 → 既存接続確認 → 新規なら `EstablishConnection` があり、その後に DMsg の待受通知が続く。[OneHop の呼出箇所と公開 SDK の調査](../onehop.md)では Share Engine は Android・Linux・Windows と Bluetooth／Wi-Fi P2P、OneHop Kit の例は NFC／P2P。ここから macOS での同一 LAN 対応や不可能性を断定できない。

## スマホから Mac を選ぶまで

1. N `DTCP/f$a.b` 192–274 → A `NearbyAdapter.publish` 4838–4975 は `Data, businessId=1, typeChannel=3, listener, looper`。実体は `PublishListenerTransport`。N `NearbyController.A/E`、`j/g.i,p` 556–576、2637–2696 で通常の非車載共有は scene 100100000。CoAP の `r` に続く BLE の `q` が戻り値を左右する。publish 成功だけで CoAP 成功は保証されない。`E` は 600,000 ms 後のイベントを予約し、`NearbyController$g` 305–384 はタイムアウトで 5002 を通知して登録解除へ進む。
2. D `protocol/format/product/share/a.a,d` 330–380、650–705 は `shareCapability` と上記モジュール名を設定。D `command/k/c.h,d.h` は ServiceFilter の serviceId と COAP を DiscoveryOption／PublishOption に渡す。`HwNearby/b/a/b/a/a/b.e` 619 の `HwConnection.startDiscovery(module,option,this)` に対応し、H `connection/ConnService.handleStartActiveDisc` 4600–4810 の strategy 8 は NearFieldManager に行く。
3. **何を通知するか**。H `NearFieldManager.startDiscovery` 12702–12920 は初回の service filters から 1 ワードのマスクを作り、モジュール別にコールバックを保存する。`initCapabilityBitMap` 3282–3297 と `processCapbility` 6426–6503 では shareCapability が bit 8（256）。`onDeviceListChanged` 5320–5521 → `deviceListFilterbyCapability` 1443–1874 は登録済みの対応する callback と capability を要求する。端末の配列が空なら一致せず、長さ 2 以上ならこのフィルターはリストごと終了。長さ 1 ではビット積が非ゼロなら採用する。filter type 1 の場合はさらにアカウント条件を適用。`onDeviceListChangedV2` 5577–5729 は `reservedInfo.businessType` で専用の登録表を引く別経路で、`registerDiscoveryCallback` 11043–11090 に対応する。通常共有がこの V2 を登録する根拠は見つからず、両経路の条件を合算しない。
4. H `NearFieldUtil.getDeviceInfoFromOnehopDeviceInfo` 258–371 は名前、ID、種別、capability、reservedInfo を転記するが、`ipv4=""`、`port=0`。上記 `b.onDeviceFound` 874–1003 は端末情報・結果コールバックがあれば `h` 258–405 で別々の欄にして `command/h.m` に渡す。D `share/a.f` 718–982 は **reservedInfo の JSON** から `extendServiceData` と `wifiIpAddr` を読む。生の広告からこの欄を生成するネイティブ処理の実行は未確認。
5. D `common/DiscSceneLibrary$a` 64–93、`reporter/b/b/a.a` 507–548 では `DISCOVERY_TYPE="COAP"` を BLE の分割組立より先に通知。D `service/e.a` → N `j/f.Y1,a4` 1130–1262、578–837 は停止状態、Bundle、端末側の回線評価、非空の DEVICE_ID、種別を確認する。[前回の電波条件](../night-1219.md)も残る。N `j/g.r` 1226–1359 は再探索前に旧世代を照合し、成功時に世代を進め 5,500 ms 後の再探索を予約。`controller/d.e` 590–740 は世代不一致か強制終了 −1 で削除する。5.5 秒は個々の候補の固定寿命ではない。
6. N `NearbyController$PublishReceiver$a` 146–415 は summary で再検索し、channel が −1 なら停止。found は 1102、lost は 1103。CoAP／BLE いずれかの記録が有効なら lost を抑える。`NearbyController.b` 1011–1211 は CoAP 記録から summary、deviceId、内部種別、名前、Nearby 版、発見ビット（CoAP 1、BLE 2）などを組む。`m/b.e` 105–190 は Nearby 1 なら内部 1 を優先し、それ以外で広告種別 12 なら内部 3。A `PublishListenerTransport` 73–369 は Handler の 2／3 で found／lost を配送。N `DTCP/f$a.onDeviceFound` 715–827 の旧 PC 除外は内部 3 **かつ** Nearby 4 で Bluetooth 状態が 12 以外またはアダプターなしの場合。合成した 12／9 はこの除外に該当しない。無線不要とはいえない。
7. S `service/WidgetService.onDeviceFound,p0,Z,f0` 4297、2664、1066、1820 付近。共有有効時に登録済み UI へ `NearByDeviceEx` を渡す。`ui/k0$j` 271–340 は外側と内側の端末が非 null の場合にメッセージ 2 を送り、`k0$d` → `InstantshareView.j` 5367–5569 へ進む。**通常ファイルでは内部 3 がこの種別判定を通る。FA 共有では 1、2、5 のみ**。`ContentUsersListView.b,t` 872–1217 と `b0.g` 737–796 は `NearByDeviceEx.getAddress()` つまり summary を行のキーにする。同じキーは既存行を更新し、新規ならリストの有効状態を引き継いで追加する。行キーは接続時の deviceId や本人確認には使えない。
8. **タップ後**。S `ui/ContentUsersItemView.e,k,r` 1157、2157、2478 付近には AP、最低 Nearby 版、警告の分岐があり、DirectArrival 時に限り版 7 以上かつ内部 1、2、5 が必要。`k0$b.j` 2581–2784 は action 200 の処理前に `isWifiP2PDisabled(null)` を検査し、禁止時はメッセージ (31,4,31) を送って戻る。S `common/d.T` 1614–1735 の通常 URI 共有（sendType −1）は `sendFileByPackageName(device, 内部3なら20000・他12000, Uri[], callback, package)`。`common/n.onTotalFileLength,q,n` 1332–1415、342–389、50–139 は AP 業務・分散ギャラリー・内部 3 を除き、BLE 記録ありかつ 1,000,000,000 バイト超でモード 1005 を要求。CoAP 単独と PC にはこの呼出しがない。別のチャネル選択や逆方向の `service/k$d.f` 156–353 には別条件があるため、Wi-Fi 維持は未確定。

## Mac からスマホへ、利用者承認の前まで

- S `common/d.M,f0` 949、4609 付近 → N `DTCP/f` 487–654、1626–1635。`DTCP/b.d` 306–449 は `registerSocketListener(Data,1,listener,looper)`、登録失敗は −8。`subscribe(false,1,listener)` を受ける `NearbyController.O` 4914–5201 は同一業務 ID のリスナー等が未登録なら false。`j/g.w,x` 3375、1388 付近で被発見側に進む。正規接続と Cmd の準備はこの後の前提。
- N `DTCP/session/RecvSession$j.run` 444–581 → `HwNearby/com/google/common/base/b.m` 3033–3124 → A `DTCP/fileinfo/BaseShareInfo` 244–379、`FileShareInfo` 439–525。通常ファイルは総量 long、共有種別 int 6、プレビュー種別 int 2、見出し、項目一覧。純正 reader は一覧数 1–50,000 を読み、`writeToParcel` 809–904 は 500 以下を typed list として渡す。anDrop は 500 件まで。`RecvSession.f0,g0` 6323–6593、`RecvSession$j.a` 35–301 で非ファイルや空一覧はエラー (14, −2002)、通常は各項目の名前・パス・サイズ・MIME を取り出してイベント 12 へ進む。
- N `DTCP/d.v` 624–680 はリスナーなしで reject、RemoteException で cancelReceive。S `service/h.onPreviewReceive` 91–128 → `service/k.b,I,w` 2120、1677、1213 付近はセッション ID に受信機と一覧を対応付ける。送信元端末に対し `common/d.v` 4811–4933 が別途 `startAuthentification(device,2)` と 8,000 ms のタイマーを扱う。認証開始可否と実際のコールバックに従い、セッションが残る間だけ `ui/m0.N` に進む。
- `ui/m0.N` 3346–3725、`common/f.y` 3902–3955。BaseFilePreviewInfo が必要。通常の非車載で追加の信頼認証が成立していない側の分岐では、ゲームが前景でなく相手 DTCP 版が 400 以上なら `previewSessionID` を持つ PreviewInfoActivity の起動処理へ進む。条件により通知も行う。ゲーム前景または 400 未満では通知側へ進む。ここから先の [明示的な confirm](../dtcp.md) は別処理。試験は認証結果・利用者判断を入力せず、UI、受信セッション、保存処理を動かさない。

## 本体への提案

`huawei_runtime.py` で探索結果を TCP 宛先に昇格させない現状を維持する。将来、正規の既存 LAN 用 SDK が得られた段階で、同じ画面の再通知は summary で更新しつつ、接続・承認はその SDK の認証済み相手とセッションに限定する。同じ行で deviceId が変わっても以前の承認を引き継がない。5.5 秒だけで相手を失効させず、正規の消失・解除通知と画面寿命を確認する。`huawei_dtcp.py` の 901 は双方が明示した場合だけとし、ファイル一覧の検証と利用者の承認を分離する。本体変更なし。

## Mac 側の静的照合と合成試験

リポジトリ直下で、ファイルを生成せずに再検証できる。

```sh
.venv/bin/python -B "$PWD/scripts/research/huawei42/entry/checks.py"
```

動画一覧を含む15件が通過。既存ハッシュ、Compact DEX の 37 クラス定義、宣言・静的初期化の参照先、呼出順を照合。上記マスクの合成モデルで 255、256、257 と空配列、先行一致後に 2 ワードの配列が続く例も比較。一部の整数分岐を smali から限定的に追跡し、Nearby 1／4／9、DirectArrival 6／7、10 億バイト前後を比較。Mac の一覧 1・2・500 件は復元し、0・501 件、一覧数 0・50,001 の不整合、204 バイトの 2 件例の全 204 通りの途中切れを拒否した。第三者向けの Binder は FA で `g`、DirectArrival で `f` と判明し、試験の共通名の仮定を修正して再実行した。

### 参考資料　DEX を個別に生成する場合

以下の手動手順は未検証。API 36 の試験では[ランナーのビルド処理](guest/run.py)を使用した。手動生成には JDK 17 以上、Android SDK 36、dexlib2 のあるコマンドラインツールが必要。

```sh
e=scripts/research/huawei42/entry
.venv/bin/python -B "$PWD/$e/checks.py" --fixtures
j=build/overnight-1219/job44
sdk="$HOME/Library/Android/sdk"
jar="$sdk/cmdline-tools/latest/lib/apkanalyzer-classpath.jar"
platform="$sdk/platforms/android-36/android.jar"
mkdir -p "$j/host" "$j/classes" "$j/test"
javac -cp "$jar" -d "$j/host" "$e/SelectEntry.java"
java -cp "$j/host:$jar" SelectEntry
javac -encoding UTF-8 --release 11 -cp "$platform" -d "$j/classes" "$e/EntryProbe.java" "$j/EntryData.java"
"$sdk/build-tools/36.0.0/d8" --lib "$platform" --min-api 33 --output "$j/test" "$j"/classes/com/huawei/nearbysdk/*.class
```

`SelectEntry` は原本からクラス単位で DEX に再格納し、メソッド・アクセス属性を変更しない。呼ばないメソッドには、同梱しない純正の汎用ユーティリティへの参照が残る。`EntryProbe` と純正クラスは同じクラスローダーで使い、探索試験の部分抽出版と混ぜない。
