# HONOR の純正共有から同一 LAN へ進む条件

2026-12-19 JST。対象は中国向け HNBKQ 開発版の HnNearby 16.0.0.21、HonorShare 17.0.0.24、
Mac 版 HonorConnect 1.0.1662 の[既存の照合](honor-mac-sharing.md)。
今回は Android アプリの静的照合、公開資料の比較、合成データの試験を実施。
実機での通信、アプリ起動、ログイン、端末設定の読み取りは行っていない。

**スマホが Mac を探す場合と、Mac に対して受信待機中のスマホが応答する場合を区別できる。**
5 GHz 接続で出る WLAN 値 0 も、通常の Wi-Fi に参加している端末の再照会候補に含める。
未連携の Mac がアカウントを使わず正規の初回認証を完了できる公開手順は確認できなかった。
このため、探索が成立した段階ではファイルを送らず、受信可能な宛先の表示も保留する。

[中国版 2 機種の「接收」画面](honor-first-contact.md)には転送セッションとファイル情報が必要。未連携の Mac を登録する最初の画面には使えない。

## 公式の手順と開発者向け API

| 確認先 | 確認した範囲 |
| --- | --- |
| [MagicOS 10 の中国語手順](https://www.honor.com/cn/support/content/zh-cn15886296/) | 検索で取得した新しい本文では、ノート PC に公式アプリを入れ、同じ LAN、同一 HONOR アカウント、Bluetooth を使う。Mac 版は 1.0.1440 以上。別時点の同じ URL にはアカウント条件の記載がなかった |
| [MagicOS 9](https://www.honor.com/cn/support/content/zh-cn15880301/) と [英語版](https://www.honor.com/global/support/content/en-us15894818/) | PC に公式アプリと同じネットワークを用意する。スマホでファイルを選び共有画面で PC を選ぶ。逆方向はスマホで共有を有効にし、PC で端末を選ぶ。アカウント不要とする明記は見つからない |
| [PC 向け機能表](https://www.honor.com/cn/tech/honor-workstation/) と [現行の互聯案内](https://www.honor.com/cn/tech/connect/) | Mac 向け通常共有と一碰伝・クロスデバイス管理には別々の説明がある。旧アプリ名は「荣耀超级工作台」、現行名は「荣耀互联」。対象機種と版によって条件が異なる |
| MagicRing のアプリサービス共有 [端末表](https://developer.honor.com/cn/docs/11031/guides/support-devices)・[FAQ](https://developer.honor.com/cn/docs/11031/guides/faq)・[申請](https://developer.honor.com/cn/docs/11031/guides/add-permission) | アプリ登録・認証と権限申請が必要。同じ HONOR アカウントで使い、PC 側の対象は HONOR の PC Manager 搭載機。未連携の第三者製 Mac アプリが純正共有でファイルを受け取る API は記載されていない |
| [MagicRing の Android 向け共有 API](https://developer.honor.com/cn/docs/11035/reference/com.hihonor.collcenter.share/android-share-api) | 端末の全局收藏からアプリへコンテンツを共有する処理。PC の LAN 受信サーバーを登録する機能は確認できない |
| [macOS の共有サービス選択](https://developer.apple.com/documentation/appkit/nssharingservicepicker) | 利用者がインストール済みの共有サービスを選ぶ機能。純正アプリの共有拡張を選ぶ場合は[公式アプリの送信先選択](honor-mac-sharing.md)へ進む。anDrop 自身をスマホの送信先にする経路には使えない |

[HandySend](https://gitcode.com/YCtaffy/HandySend) と [cattysend](https://github.com/Tinnci/cattysend)
が説明する互伝連盟の経路は BLE と Wi-Fi Direct。
[NekoDrop](https://github.com/zheznanohana/nekodrop) の同一 LAN 向け対応表には OPPO と Xiaomi の項目があるが、
HONOR 純正 PC 共有での成功例は確認できなかった。先行例については[既存の比較と機種別記録](mac-share-20261219.md)も参照。

## スマホ内のサービスと利用者向けの入口

同一ファームの二つの AndroidManifest.xml を Android SDK の aapt2 で直接照合した。

* HnNearby の 57 行で定義する `com.hihonor.permission.NEARBY_OPERATOR_FUNCTION` は保護値 3。
  382 行の `NearbyService` と 401 行の `HwDTCPService` が要求し、HonorShare 28 行で要求を宣言している。
* HonorShare 11 行の `com.hihonor.instantshare.permission.ACCESS_INSTANTSHARE` も保護値 3。
  188 行の `WidgetService` がこれを要求する。
  この値は [PermissionInfo の定義](https://developer.android.com/reference/android/content/pm/PermissionInfo#PROTECTION_SIGNATURE_OR_SYSTEM)
  で署名または特権アプリ向けの[保護レベル](https://developer.android.com/guide/topics/manifest/permission-element)。
  [サービスの利用条件](https://developer.android.com/guide/topics/manifest/service-element)には
  exported に加えて権限もある。通常の第三者アプリが利用可能とする根拠はない。
* 同 623–642 行で `ThirdShareActivity` は [Android の通常共有](https://developer.android.com/develop/ui/compose/sharing/send)
  に使う SEND / SEND_MULTIPLE、MIME 型 `*/*` を受け付ける。ここで利用者が端末を選ぶ。
  Mac 側の接続処理や受信者の登録を Android に代行してもらえる機能は確認していない。

## 同じ広告を使う二つの方向

以下は HnNearby の classes3.dex にある処理。行番号はこの DEX 単体を JADX で変換した出力。
16 進数は同 DEX 内の dexdump 位置。表の矢印は処理順を示し、間に SDK のコールバックを含む。

| 観測方向 | スマホ側の処理 | Mac で判断できること |
| --- | --- | --- |
| スマホから GET | `DTCPServiceImpl.publish` 1147–1171、内部クラス c の 466（0x45fb18）で Data、事業 ID 1 を公開。 `c2.O` 373–422（0x196752）→ `yo.R/y/S/P` 629–668、863–876、552–565（0x1cc88c） | 通常の共有画面が送信先を探索するときに出る形式。GET の到着だけでは Mac の選択・ファイルの指定・転送承認の有無は判定できない |
| Mac の GET に対するスマホの 2.05 | `DTCP/a.java` 240–248、379–398（0x45cfce、0x45db24）で受信リスナーの購読。 `c2.o0` 924–978（0x197974）→ `yo.T/z/Q` 676–684、879–892、580–626（0x1ccb44）。`yo.g` 234–278 で公開範囲を確認してコード 69 を返す | 現在のトークンと応答元を照合すると、今回の探索に応答したことまで分かる。受信者本人の確認や転送の許可は別段階 |
| スマホが PC の応答を処理 | `yo.f` 197–225 → `h2.s/l` 1105–1110、980–994 → `kx0.V` 474–518（呼び出し 0x198b4c）→ `bi.e/k` 93–104、149–161 → `c2.W` 528–616 | 正しい応答が届き、型・識別子・登録済みの探索処理・追加条件を満たしたときに候補の通知へ進む。端末上の同意と画面への掲載は[共有 UI の別の判定](mac-share-20261219.md) |

本体の `lan_honor_phone_search` はスマホ形式の GET が既知の HONOR 属性順、WLAN 値 0 または 1、
既知の公開範囲に合うときに記録する。制限があれば `lan_honor_only_shared` を併記する。
GET が探索中の Mac のトークンを含んでいても応答には数えず、個別照会を開始しない。

送信先探索では `c2.O` 375–394 が Bluetooth と画面の状態を検査する。
受信側は `c2.o0` 931–936 で内部状態 3 の例外があるが、これは[利用者が選ぶ全員公開](honor-phone-visibility.md)の値 1 と異なる。

* `yo` 287 行は CoAP 用に専用の `DiscoverAdvertiser` を生成する。要求側 557–561
  （0x1cc826、0x1cc84c）と応答側 235–245（0x1cb64c、0x1cb69a）は同じ
  `e0()` の先頭部分と `g0()` の LAN 属性を使う。先頭部分はキャッシュされる。
* `DiscoverAdvertiser.f0` 99–142 には送信用 H と受信用 I の各 3 バイトがある。
  BLE 向けの登録は 251–343 行にあるが、`yo` が専用インスタンスにそれらを設定する処理は見つからない。
  両方が空でも成立するため、この 6 バイトを LAN の方向判定に使わない。
  `h0` 145–158 が立てる 5 GHz 対応ビットも現在の送受信方向を示さない。
* PC 形式の先頭 0x57 の次のバイトの bit 0 は `kx0.Q` 367 → `kx0.i` 785 →
  `ed.L/k` 76–77、161–162 に渡る。 `ResourceManager` 1914–1923
  （0x4b1a96）では種別 6 の逆接続待ちに関わる。Mac の種別 7 で送信者・受信者を示す根拠はない。
  `kx0.V` 493–497 の続く 2 バイトも読み飛ばしている。

## WLAN 値 0 を取りこぼさないために

`InnerNearbyDevice.convertFromType` 326–357（0x49e370）で次の対応を確認した。
`DiscoverAdvertiser.g0` 604–625 は `0x71` の 1 バイト値に格納する。

| 値 | 純正の解釈 | 追加照会の扱い |
|---|---|---|
| 0 | STA、5 GHz 区分（0x49e436、0x49e43e） | 直結 LAN、送信元、要求トークン、既知の属性順、制限なしを別途確認 |
| 1 | STA、2.4 GHz 区分（0x49e424、0x49e42c） | 同上 |
| 2 / 3 | AP の 5 GHz / 2.4 GHz 区分 | 通常の同一 Wi-Fi の再照会から除外 |
| 4 / 5 | Ethernet / BLE | このスマホ側の `yo.w` の戻り値には含まれない |

`yo.G/w` 297–316、832–842（0x1cbbc0、0x1cbc18）は同一サブネットの STA に対し、
`qa3.M` 246–256（0x216780）と `qa3.E` 60–62（0x5acf28）で周波数を調べる。
2400 MHz 超かつ 2500 MHz 未満を 1 とし、それ以外の既知の周波数を 0 とする。
周波数が不明な場合は 1、どちらのサブネットにも一致しない場合は 0 にもなる。
**0 だけで 5 GHz 接続と断定できない。** 実際の照会では [送信元と経路の検査](../../Sources/honor_native.py)
を必ず残す。応答の値から Mac 側の周波数を推定しない。

Mac 自身の GET では [CoreWLAN の CWChannelBand](https://developer.apple.com/documentation/corewlan/cwchannelband)
を使う。手元の SDK の `CoreWLANTypes.h` 362–365 行では不明、2.4、5、6 GHz が順に 0、1、2、3。
これを上記のスマホ側の分類に合わせ、不明・未取得・2.4 GHz は 1、5・6 GHz は 0 にする。
これは端末実装との形式上の対応であり、6 GHz 帯での実機互換性は未確認。

## 追試

[標本台帳](union-apk-evidence.json)の APK と SHA-256 の一致を確認した。調査用の classes3.dex は
`64f5cc20374b639a1011506603239f2ac60be01c33e856d40ff962a6e73df2ac`。
JADX は当該 DEX で 10 件の変換エラーを報告したため、上記の呼び出し位置と WLAN の値は
SDK 36.0.0 の dexdump とも照合した。

~~~sh
tools="$HOME/Library/Android/sdk/build-tools/36.0.0"
nearby=build/lightweight-13907/BKQ-HnNearby.apk
share=build/beta-checks/honor-visibility-1219/BKQ-HonorShare.apk
dex=build/beta-checks/honor19-analysis/classes3.dex
shasum -a 256 "$nearby" "$share" "$dex"
unzip -p "$nearby" classes3.dex | shasum -a 256
"$tools/aapt2" dump xmltree "$nearby" --file AndroidManifest.xml
"$tools/aapt2" dump xmltree "$share" --file AndroidManifest.xml
"$tools/dexdump" -d "$dex" | grep -E '^(196752|197974|1cb64c|1cb69a|1cc826|1cc84c|49e38a|49e390|49e424|49e42c|49e436|49e43e|1cbc18):'
.venv/bin/python -B scripts/research/honor_lan_entry.py
.venv/bin/python -B -m unittest tests.test_honor_discovery tests.test_honor_apple tests.test_honor_native
~~~

[専用の合成試験](honor_lan_entry.py)では端末フラグ 3 通り、5 GHz 対応ビット 2 通り、
WLAN 4 通り、制限 2 通りの 48 組について、それぞれ同じ本文を GET と応答に入れた。
要求、対応する応答、無関係または未指定のトークン、末尾の欠損をすべて区別できた。
さらに、WLAN 4 通り、制限 2 通り、方向 2 通りの計 16 組を模擬ソケットで照合した。
個別照会が始まったのは、現在のトークンに一致し制限の印がない STA 形式の応答 2 組のみ。
Mac が生成する GET も 5 条件で確認した。バンド情報がない場合、不明、2.4、5、6 GHz の順で
属性 `0x71` は 1、1、1、0、0 となった。2.4 と 6 GHz には同じチャネル番号 5 を指定した。
この試験には純正アプリの実行や実データを含めていない。
