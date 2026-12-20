# 華為分享の旧端末向け経路

[市販版 HarmonyOS 4.2 の追加調査とベータ 14028](huawei42/README.md)で、Pura 70 Pro / Pro+ の純正コードを使い、種別 0 の候補登録を確認した。以下の種別 3 に関する試験は別の実装を対象にしている。

2026-12-19 JST。対象は HarmonyOS 4.2 以前のスマホの標準の「华为分享」と Mac の anDrop 間の直接送受信。該当版の実機と診断ログは未入手。以下は検証に使った世代と、実行したコードの範囲を分けて記す。

## ベータの通常受信待機と同一 LAN 上の着信

商用端末向けの [Huawei Share Engine](https://developer.huawei.com/consumer/cn/share-kit/) と [Windows 向けの実装例](https://developer.huawei.com/consumer/cn/codelab/ShareKit-Windows/) も照合した。公開されている経路は Bluetooth で発見と接続の認証を行い、Wi-Fi P2P を確立する。既存 LAN のみで動作する macOS 用の手順はこの資料にはない。下記の追加実装で利用できるのは、スマホが同じ LAN 上で応答し、対応する認証を進められる場合に限られる。

OpenHarmony 4.0 の [CoAP の受信処理](https://github.com/openharmony/communication_dsoftbus/blob/OpenHarmony-4.0-Release/components/nstackx/nstackx_ctrl/core/coap_discover/coap_discover.c#L327-L419)では、Nearby は同種の相手だけを通知し、mode 10 の告知を端末一覧に反映しても自動では返信しない。[送出時の JSON](https://github.com/openharmony/communication_dsoftbus/blob/OpenHarmony-4.0-Release/components/nstackx/nstackx_ctrl/core/json_payload.c#L411-L466)にはブロードキャスト時に `coapUri` が入る。

[本体のベータ](../../Sources/huawei_runtime.py)は通常の受信待機中、全員に公開している場合に限り、既存の告知に種別 3 の SHARE 告知を加える。間隔は最短 3 秒。転送中、受信停止中、スリープ中、信頼済み端末に限定中は追加の告知を出さない。資料は通信形式の参考であり、商用の HarmonyOS 4.2 がこの告知を採用しているかは未確認。

受信側の告知だけで接続先を選べる端末からは、TCP が探索よりも先に届く可能性がある。その場合、直近 10 秒以内に告知を出した Mac は、着信元と同じ LAN アドレスに 1 回だけ問い合わせる。再照会は全体で 3 秒以上空ける。従来の 350 ミリ秒の待ち時間内に、同一端末から Mac 宛ての有効な応答が届いた場合だけ、この着信に使う。応答のポートは保存せず、送信先候補にも信頼済み端末にも追加しない。既存の鍵の確認、受信許可、転送完了の確認はそのまま行う。

| 診断ログ | 意味 |
| --- | --- |
| `huawei_nearby_coap_publish` | Mac が通常の受信告知の送出を要求した。スマホに届いたかは不明 |
| `huawei_nearby_coap_check` | 先に届いた TCP 接続の送信元に対し、探索の送出を要求した |
| `huawei_nearby_coap_confirmed` | その接続の待ち時間内に同じアドレスから有効な探索応答が届いた。認証とファイルの受信は後続の段階 |

[結合試験](../../tests/test_huawei_native_compat.py)では、同じ LAN の 2 端末を模擬し、anDrop の送信ワーカーと受信処理を Mac 内の Unix ソケット対で接続した。1 回目は探索要求が先、復路は TCP が先に届く順序で、合成した 100 MiB のファイルを往復させた。双方で承諾後に 3 チャンネルと完了応答を確認し、元ファイル・最初の保存先・復路の保存先で SHA-256 が一致した。無線、純正端末での表示、旧版固有の認証方式はこの試験に含まれない。次のコマンドで容量を指定しなければ 1 MiB を使う。

```sh
ANDROP_HUAWEI_100_MIB=1 build/sandbox-venv/bin/python -B -m unittest discover -s tests -p 'test_huawei_native_compat.py' -k test_nearby_lan_round_trip
```

## 14015 の Nearby 探索

[OpenHarmony 4.0 の nStackX](https://github.com/openharmony/communication_dsoftbus/blob/OpenHarmony-4.0-Release/components/nstackx/nstackx_ctrl/core/coap_discover/coap_discover.c#L327-L337) から、探索メッセージの読み込み、業務種別による絞り込み、通知の処理をローカルでコンパイルし、合成入力で 243 条件を照合した。Nearby として待ち受ける場合は従来の種別 0 と 5 が除外される。商用の HarmonyOS 4.2 以前が同じ設定で華為共有を待ち受けるかは未確認。

- [ベータの探索](../../Sources/huawei_runtime.py)では送信先一覧を開いている間だけ、種別 3 の SHARE 探索を 3 秒以上の間隔で追加する。通常形式の候補を優先し、探索要求だけの端末を送信先にしない。同一 LAN のアドレス、相手が宣言した IP、共有の能力、応答の有効期間を検証する。
- 受信側は条件を満たす探索に返信する。ログの `huawei_nearby_coap_seen` は受信、`huawei_nearby_coap_sent` は送出処理を示す。相手に届いたかどうかは別に確認する。旧形式の送信時は公開鍵と申告する端末 ID のバイト順を合わせた。[試験](../../tests/test_huawei_native_compat.py)には送受信の競合、異なる ID、古い応答、受信承認後の 3 チャンネル転送を含めている。
- 同一 LAN で探索・接続できる機種が対象。BLE と Wi-Fi P2P のみを使う経路や、端末証明書や HiChain を要する旧認証には対応していない。

## 14014 の旧形式の探索とファイル保存

同一 LAN 上で TCP 接続が探索メッセージより先に届く場合、対応する送信元から検証済みの探索が届くまで最長 350 ミリ秒待つ。探索用の明示ポート 5684 を転送ポートと区別する。旧形式の未確認の返信は宛先と有効期限を照合して 1 回だけ再送する。着信ごとに TCP 待受ポートが変わっていた問題も修正した。

送信側と受信側がともに相手の端末情報を待つと、承諾後にタイムアウトしていた。暗号検証、受信承諾、論理 LAN の相手アドレスの確認後、1 秒間データがなければ送信側から端末情報を 1 回送る。先頭の数バイトだけでも届いていれば従来どおり相手の情報を待つ。

[結合試験](../../tests/test_huawei_native_compat.py)ではローカルのソケット対で旧形式の探索後に認証、承諾、プレビュー、ファイル転送、保存、完了応答を確認した。7,936 バイトのファイルは送受信で SHA-256 が一致した。この試験は既存の認証処理に対応する相手を想定している。旧端末が別の `IShareAuthSession` を要求した場合は中断する。実機での探索・認証・転送は未確認。

## 14013 以降の通常送受信とフィードバック

[一般ユーザー向けベータ](connect-lab/beta.zh-CN.md)は通常の送信先選択と受信待機を使う。通常の受信待機中と送信先一覧の探索中に、[広告の組み合わせ](../../Sources/discovery.py)を識別する。同一通知の組と同一周辺機器で分かれた通知を区別する。広告自体、周辺機器の識別子、端末名、ハッシュはフィードバックに含めない。端末の自動選択、GATT 接続、挨拶の書き込みは行わない。

[通常操作のログ](../../docs/diagnostics.en.md)で、受信有効化と観測の開始・終了、送信先一覧の表示、選択できる端末の有無、転送の各段階を確認できる。受信待機中は重複通知を抑制し、120 秒ごとに観測を更新する。転送中やスリープ中は待機用の観測を止める。共有用の広告に関連する BLE のフィールド順・長さと、LAN の device_discover のオプション順・長さ、本文の既知の項目名だけを残す。これらは同じ端末から届いたと断定できない。14011 の専用画面にある接続試験は一般ユーザー向けビルドでは非表示。

## 14011 の純正共有画面からの接続試験（旧版のみ）

旧版の双方向転送は未確認。[華為の開発者向け FAQ](https://developer.huawei.com/consumer/en/doc/connectivity-guides/faq-linux-0000001052448533/) は送信側が広告を出し、受信側がスキャンすると説明している。ベータの「互传测试」で「查找华为手机」を押し、20 秒以内にスマホでファイルを選んで「华为分享」を開く。Mac は自動接続しない。通常の送信先一覧では送信側だけの広告を受信候補から区別し、端末を選べる状態にはしない。

### 今回の確認範囲

送信側の広告一式が早く届いた場合は、別の同名端末や識別情報の変化をさらに最大 2 秒間確認して選択画面に移る。20 秒の終了を待つ間に短い広告を失効させないため。受信側だけの広告で早期終了しない。

1. [端末の選択](../../Sources/huawei_nearby_probe.py)では同じ周辺機器の業務広告と応答が 1 秒未満の間隔で届き、どちらも最後の 6 秒以内で、Bluetooth 接続可のときだけ端末名を表示する。端末名は 0x0F のタグ 3。共有 ID、連絡先の別名、GAP 名による推測は使わない。タグの上位 3 ビットと下位 5 ビットが種類と長さ。広告 3 バイト目の 0x40 は BLE 接続不可。別々の端末で同名、途中の識別情報変更、期限切れは接続しない。名前は本人性を保証しないため、自分の端末と判別できなければ選ばない。
2. 「检查服务」は 30 秒以内の一度の選択で [FE35 配下を照合](../../Sources/huawei_gatt.py)する。2A00 は read と write、2A01 は notify と indicate、CCCD は 2902。汎用の 1800 や MagicLink の 046A へ書き込まない。[公式 Linux サンプル](https://github.com/huaweicodelabs/ShareEngine/blob/master/Linux/driver_ble_rx.c#L111-L137)の通知のみの 2A01 は別プロファイルとして停止する。
3. 「测试响应」は同一通知の業務広告と名前に同じ周辺機器の 1E F4 ＋ 20 バイトが前後 8 秒以内にそろい、スキャン終了時も新しい場合だけ。広告の版は 4 または 5 に限定。版は OS の版とは別。1F F0 ＋ 16 バイトは別経路で代用しない。端末ごとに一時的な乱数で作った ID を使い [CCMP 初回メッセージ](../../Sources/huawei_ccmp.py) 27 バイトを応答付きで書く。MTU 23 のときは 20、7 バイト。応答の最初の 1 フレームについて形式、サイズ、CRC を確認し、復号や鍵交換の前に終了する。承認依頼やファイルは送らない。
4. [試験](../../tests/test_huawei_nearby_probe.py)は macOS の CoreBluetooth 型を使った合成広告と模擬 GATT が対象。接続中に中断した場合は OS の接続処理の終了を待ってから切断する。端末名・識別子・アドレス・広告や応答の内容はレポートに含めない。各操作の結果は[診断項目](../../docs/diagnostics.md)を参照。

[ベータ本体の試験](../../tests/test_beta_receiver.py)では正常な初回応答と CRC 不一致をエンジンに入力し、実際のイベント列を Swift の受信処理に渡した。診断ストアを開き直した後も `nearby_mode_one` と `nearby_unexpected` が区別され、どちらにもファイル転送の記録はなかった。実際の無線通信と端末上での表示は試験対象外。

### 根拠と残る制約

下記 10 系と 11 系の `com/huawei/nearby/ble/advstack/b` で広告の取り出しと結合を照合。11 系は 1660–1781、2233–2494、3990–4029 行、10 系は 909–1047、1422–1620、3169–3182 行。11 系の `ble/api/d$1` 2363–2483 行がサービス、`channel/d/h` 2970–3070 行と 10 系の同クラス 797–880 行が接続の開始処理。行番号は下記の標本を逆アセンブルした結果に対応する。

純正画面で Mac を選べるようにするには、反対方向にも認識される広告が必要。調査した受け側は FE35 サービスデータか 0x027D のメーカー領域を読む。Mac の公開 API で指定できる名前と UUID だけの照合経路は確認できなかった。[Windows の公式手順](https://developer.huawei.com/consumer/cn/codelab/ShareKit-Windows/)は別配布のサーバーを使い、[Linux 用の公開コード](https://github.com/huaweicodelabs/ShareEngine/blob/master/Linux/Makefile)は別の sharekit ライブラリをリンクする。現時点で利用可能な Mac 用実装は確認できていない。最初の応答だけでこの制約や認証は解消しない。

## 14010 の再調査

華為端末用のシステムイメージに含まれる 2 世代の HwNearby を静的に読んだ。インストールや実行はしていない。APK の版は同じディレクトリのマニフェストから取得。VDEX は別ファイルであり、APK の署名による保証はない。以下の Git blob ID を照合し、VDEX 021 の先頭から 48 バイト目の Compact DEX を API 29 の baksmali で読み取った。最適化でメソッド名が消えた部分があるため、実機の動作と照合するまでは仮説を含む。両者とも 4.2 そのものと確認できた標本ではない。

| 同梱 APK | VDEX の Git blob | 非 USB の DTCP |
| --- | --- | --- |
| [10.1.1.179](https://github.com/huawei-mediatek-devs/alps_tb8768p1_64_a32_dump/tree/dadf17667fe1802a4ad599a1fc894ed0c67d10b0/system/app/HwNearby) | `1e0a57151635afb569acf048efb255f7909d7dc6` | 500 |
| [11.1.0.009](https://github.com/nakixii/homo/tree/767b89e796c69dbe6e5bbc98e508a80f70d56b34/system/app/HwNearby) | `5bd620304b53693f96e5dd3efdd0b607cdf2ac60` | 700 |

### 本体に反映した探索処理

11 系の `ble/advstack/b` は FE35 サービスデータとメーカー番号 0x027D のどちらからも 0x0E の業務広告を解釈する。`h` の BusinessFilter は方向別の種別と業務 ID をそれぞれビット集合として生成する。送受それぞれの 3 バイトのうち 1 バイト目の最下位ビットと 3 バイト目の最下位ビットを同一方向で確認する。ほかの業務のビットが立っていても検出できる。異なる通知のビット同士をつなげない。

[本体の一覧](../../Sources/main.swift)では、有効な受信広告を見つけても LAN の送信先がなければ、華為共有の信号がある旨だけを表示する。表示は最後の受信から 10 秒で消える。送信側だけの広告では受信候補を表示しない。別の機器から届いた広告と IP アドレスは関連付けない。送信先を選ぶには従来の LAN 条件を満たす必要がある。

[スキャナ試験](../../tests/test_huawei_nearby.py)は CoreBluetooth の型と Bleak の受け取り処理を通す。付随する 0x1E・0x1F の照合値は形式だけを確認し、端末の信頼根拠にしない。接続可否は同じ業務広告の CoreBluetooth フラグがあるときだけ記録する。[診断項目](../../docs/diagnostics.md)は固定文字列に絞った。

### 実機との接続に必要な順序

1. 11 系の `controller/NearbyController` は共有の業務 ID 1 と P2P のチャンネル 3 を指定する。通常は Bluetooth 上で [CCMP](huawei-ccmp/README.md) を行う。正規の mode 1 暗号処理がない場合は初回応答で停止する。試験では両端で一時的な試験鍵を使った。通常の送信先一覧から接続は開始しない。
2. 認証後に [P2P の交渉](../../Sources/huawei_nearby_p2p.py)を行う。`ResourceManager$a` の module 4 と `P2pChannelStateMachine` の module 0x21 を照合した。対象はスマホ側が新たに作る 2.4 GHz グループ。Mac が参加する側の MAC と割り当てられた IP の一致が必要。既存のグループや PC が親になる特例は対象外。接続情報はログに出さない。
3. スマホから通知された動的ポートは TCP 制御用。そこでも別途 CCMP が必要になる。ファイル送信側はこの制御路の module 4 で `DTCP:Cmd` を要求し、受信側が待つポートを返す。版交換とセッション ID の受信後に初めて `DTCP:Data` を要求する。同じ認証済み制御路への紐付け、両端の IP とポート、要求と応答の一致、ID の照合を[試験](../../tests/test_huawei_nearby_p2p.py)した。
4. その後にプレビュー、明示的な受信許可、本文が続く。ブロック方式ではデータ用ストリームを継続使用する。HMTP では別の固定ポート 63127 を使う。実機の Nearby からセッション鍵を受け取り HMTP を起動する処理は未接続。

11 系の `hwddmp/discover/a` にある CoAP の能力変換で確認できたのは CAST_PLUS・DVKIT・OSD。共有のビット 8 は確認できなかった。LAN 告知が届けば旧端末が必ず反応するとは言えない。

## 14009 で本体に接続した範囲

- macOS 版 Bleak 3.0.2 の `BleakScannerCoreBluetooth.start` では、サービス一覧に指定の UUID がないと Service Data を読む前にコールバックが終わる。Mac の送信先一覧で華為共有も有効な間、[スキャナ](../../Sources/discovery.py)で CoreBluetooth の絞り込みを外し、従来のサービス一覧による選別はアプリ内で維持する。FE35 のデータとメーカー 0x027D を先に判定する。別々の通知は同一の CBPeripheral に限って 1 秒未満で照合する。スキャンごとに最大64件の一時的な参照と判定結果だけを持ち、通知の中身や周辺端末の ID はレポートに残さない。
- [Huawei の Linux サンプル](https://github.com/huaweicodelabs/ShareEngine/blob/master/Linux/driver_ble_rx.c#L29-L32) が定義する FE35 と、[P40 のサービス ID](https://github.com/dstmath/HWFramework/blob/master/P40_HarmonyOS_2.0.0_Developer_Beta1/src/main/java/com/huawei/nearbysdk/NearbyConfig.java#L9-L22)、[別実装の AdvA](https://github.com/zhubowen-bot/huawei-share-windows/blob/main/src/LumiShare.Platform/NearbyBle.cs#L209-L236) を照合した。送受の種別と BID が各 1 で TLV 長が整合するときだけ、受信待機の告知または受信先の問い合わせを同じ LAN に追加する。各方向とも最短 3 秒間隔。端末の識別や認証に使わず、機種別互換性も推定しない。
- [LAN 処理](../../Sources/huawei_runtime.py)は端末のアドレスと一致する coapUri、mode 1、明示的な SHARE、スマホまたはタブレット、ほかの検証済みフィールドがそろえば、serviceData が空または省略された問い合わせにも mode 10 を返す。ポートを推測せず、着信の送信元照合に最大 10 秒だけ使用。送信先の追加・有効期間延長・自動承認はしない。不正なポートは従来どおり拒否。受信中や次の待受ソケットを開く前は旧ポートを告知しない。
- 市販系の実装では libsoftbus_server の DiscCoapParseServiceData がポートを取り出せなくても処理が続く。6.0.1 の 0x2e1154 と 7 の 0x29aee4 から各呼出元を確認した。7 の libdsoftbus_server_plugin の 0x169f54 では bType 0、seqNo なし、SHARE ありの分岐がある。libshare_service の DeviceRepository::CheckOnlineSatisfied は 6.1.1 と 7 で CoAP 単独の候補に osType 2 を要求する。Mac は osType 2 のまま。これらは 4.2 の挙動を直接示す資料ではない。
- 旧形式での検出は OS 判定ではない。現行の IShareEcologyAuthSession で接続できる場合は既存の転送処理へ進む。別の IShareAuthSession を受けた場合は専用の診断を残して停止する。別方式の認証への無条件の切り替えは行わない。[ログの読み方](../../docs/diagnostics.en.md)も参照。

## 旧端末用 DTCP の検証

[実装](../../Sources/huawei_dtcp.py)の send_session と receive_session は同一の認証済み相手に結び付いた DTCP:Cmd、DTCP:Data の両ストリームを前提とする。版の交換、セッション ID の照合、プロフィールの読み飛ばし、一覧、承認、本文、完了確認を扱う。送受信双方の確認前に公開フォルダへ移動しない。接続の期限とストリームを閉じる責任は呼び出し側にある。現段階でこの入口は実機の待受処理から呼び出していない。

1. [P40 のファイル一覧](https://github.com/dstmath/HWFramework/blob/master/P40_HarmonyOS_2.0.0_Developer_Beta1/src/main/java/com/huawei/nearbysdk/DTCP/fileinfo/FileShareInfo.java#L149-L168)と[メディアのコード](https://github.com/dstmath/HWFramework/blob/master/P40_HarmonyOS_2.0.0_Developer_Beta1/src/main/java/com/huawei/nearbysdk/DTCP/fileinfo/MediaPreviewInfo.java#L106-L145)の Java 書き出し処理を抽出し、Android の依存部分を置き換えて実行。FileShareInfo の先頭はプレビュー種別。総量と共有種別の外側 12 バイトを含まない。Java modified UTF-8 で日本語と絵文字を含む PDF とテキストが 192 バイト、JPEG と MP4 が相手版 300 で 823 バイト、600 で 854 バイト。後者は集計長と 27 バイトの TLV を含む。[共通の一覧処理](../../Sources/dtcp_preview.py)と全 4 件が一致した。Java の抽出物は配布物に含まない。
2. 11 系の SendSession、RecvSession と 10 系を照合。500 同士の正の合計サイズと、双方 600 以上の場合は HMTP。500 から 700 は通常のブロック転送。700 から 500 は両実装の選択が合わないので拒否する。300 同士の DFTP は対象外。前回の 600 と 500 の合成往復結果は旧試験仕様のため、互換性の根拠にしない。
3. [ARM64 照合](huawei_dtcp_reference.py)では同じプラグインの 0x17afac からの送信処理と 0x17a5ec からの受信処理を Unicorn で実行。C++ の vector 操作や入出力を置き換え、受信側の定数には送信関数で得た 0c 0d を設定した。大きさ 1〜8,186 バイトの 12 種類の入力で全 8,192 バイト一致。双方で読み取り成功。異常な識別子・長さ 6 件を双方が拒否。10 系の DTCP/session/a と 11 系の DTCP/session/c ではブロック列の冒頭に 18 バイトのヘッダーを 1 回送る。短いページの未使用領域には直前のページの末尾が残ることがある。受信時にはゼロまたは直前と同じ末尾に限定し、ファイルには宣言長の範囲だけを書き出す。
4. [Java 試験相手](huawei-dtcp/NearbyPeer.java)は独立した合成実装。Mac 内の一時ディレクトリで方向ごとに新しい 2 本の Unix ソケットを使い、400 と 700 の組み合わせを試した。データ接続は ID 交換後に開く。100 MiB の合成ファイルを 8,186 バイトずつ送信、Java で保存後に 8,011 バイトずつ返送。元・中間・受信後で SHA-256 はいずれも `6b9cbfd6e8251f2428d91ebe0c9ce040129f401d7bff1af3a5d07de362846348`。macOS の隔離属性も確認した。[異常系の試験](../../tests/test_huawei_dtcp.py)で拒否、ID 不一致、切断、残量超過、完了応答の不一致では新規ファイルが残らなかった。

5. [HMTP 試験](honor-dfile/trial.py)では 500 同士と 700 同士をそれぞれ試す。700 では上記の P2P と動的ポートの交渉を合成メッセージで再現する。実際に通信するのは Mac 内のループバック上で署名を検証した HONOR の DFile ライブラリを使う 2 プロセス。毎回生成した試験鍵を使用。13 バイト、多言語のファイル一式、中断後の 100 MiB と 13 バイトの再試行で内容の一致と隔離属性を確認した。拒否・ダイジェスト不一致・中断では公開したファイルは 0 件。華為の端末や HMTP バイナリとの相互運用は未確認。

```sh
build/sandbox-venv/bin/python -B -m unittest discover -s tests -p 'test_huawei_nearby*.py'
build/sandbox-venv/bin/python -B -m unittest discover -s tests -p 'test_huawei_gatt.py'
build/sandbox-venv/bin/python -B -m unittest discover -s tests -p 'test_beta_receiver.py'
build/sandbox-venv/bin/python -B -m unittest discover -s tests -p 'test_huawei_ccmp.py'
build/sandbox-venv/bin/python -B scripts/research/honor-dfile/trial.py --nearby-500
build/sandbox-venv/bin/python -B scripts/research/honor-dfile/trial.py --nearby-700
build/sandbox-venv/bin/python -B -m unittest discover -s tests -p 'test_huawei_dtcp.py'
# java として JDK 17 以降を指定する
build/sandbox-venv/bin/python -B scripts/research/huawei-dtcp/trial.py
# 所有する同一ビルドのローカル標本と Unicorn がある場合のみ
build/huawei-research/phase32/venv/bin/python -B scripts/research/huawei_dtcp_reference.py build/huawei-research/hmos7-share-service-plugin.so
```

## 実機との間で未解決の部分

[華為の旧版サポート](https://consumer.huawei.com/cn/support/content/zh-cn00410279/)は 4.x 以前の HwNearby を明記。[Share Engine の公式説明](https://developer.huawei.com/consumer/en/codelab/ShareEngine-Linux/)では Bluetooth で発見・認証して Wi-Fi P2P に進む。[サンプル](https://github.com/huaweicodelabs/ShareEngine/tree/master/Linux)は別途 SDK に依存する。[公式の SDK 対象](https://developer.huawei.com/consumer/cn/codelab/ShareKit-Windows/)は Android、Linux、Windows。macOS 用は確認できていない。macOS の [CoreBluetooth の広告 API](https://developer.apple.com/documentation/corebluetooth/cbperipheralmanager/startadvertising%28_%3A%29) ではローカル名とサービス UUID が指定可能で、純正の任意のメーカー領域とスキャン応答をそのまま設定できない。

6.0.1 と 7 で LegacySendSession が CoAP 経路を選んでも、先には種別 4 の OpenAuthMetaSocket と Nearby のソケット処理がある。種別 5 の DMsg1 を使う証拠はなく、固定 TCP ポートに接続していない。端末で探索が BLE のみか、LAN の照会に応じるか、認証後にどの版と転送方式を選ぶかは未確認。アカウント証明を複製したり未認証の接続に個人ファイルを渡したりしない。実機の純正画面で両方向の表示、承認、保存、内容の一致を確認するまでは旧版対応済みと扱わない。
