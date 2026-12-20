# Mac → 中国版 Xiaomi の通常送信（MiShare 5.5.2）

2026-12-20 JST。**純正 Mac アプリから利用者が送る方法は公式案内にある。anDrop の通常画面で相手を選び、同一 LAN のまま正規の認証・受取確認を経て送れる経路は未確認。** 対象は [REDMI K90 Pro Max の報告と同じ版名の単体 APK](k90-pro-max-552.md) `5.5.2_20261215_1841`（50502）。実機のバイナリとの同一性は不明。以下の位置はこの版の `classes.dex` 先頭からの16進バイト数。

## anDrop から直接送る場合

**発見**　実機報告では Mac の候補一覧が空で、送信元 ID の判定に達した証拠はない。beta.1 の再現試験で除外された mDNS 広告の媒体値 256 は、[現行の候補判定](wlan-variants.md)では 128 とともに対象になる。選択後に要求する WLAN 128 は別の欄。実機での非表示の原因は未確定。

**Lyra の WLAN 転送**　[通常の要求先](../../../Sources/lyra_channel.py)は `com.miui.mishare.connectivity:miLyraShareTransfer`。仮想 Android 16・17 で Darwin 5、MacBook 14、要求欄 4 は 48、WLAN 128 とし、製品版 `com.takeruf.anDrop` と beta `com.takeruf.anDrop.beta` の各実 ID で純正 `ConfirmInfoV2` を復元した。受信側の `E0.b` は両方とも `false`。実測はこの戻り値まで。Android 17 の補助試験では、REDMI K90 の MiConnect 6.0.456.10 から同一プロセス内の AIDL 経由で MiShare 5.5.2 に両 ID・プラットフォーム・端末種別・媒体の値がそのまま渡った。K90 Pro Max への LAN 送信で同じ値が届くかは未確認。

同じ値が届いて `E0.b` が `false` を返すと、5.5.2 は通信方式を選び直さず、ファイルを提示する前に初回接続を拒否する。`888` は呼出元の静的な分岐（`1a5c00–1a5c0c`）でのみ確認した内部値。実機応答や利用者の拒否は未観測。この判定だけでは送信元の真正性も、第三者アプリを一律に拒否することも示せない。

**逆方向（スマホ → Mac）**　実機報告の 12 件はすべて、Mac がサービス応答を返す前の初期交渉で停止した。Apple 宛ての論理同期を再現したオフライン試験では、beta.1 相当は停止し、現行版は両 ID で返信した。実機での解消は未確認。

**基本チャネル**　APK の `res/Xf.xml` の公開名は `miLyraShare`。`res/EX.xml` は `miShareBasic` と転送用を別々に待ち受ける。Basic も `J1.B` が `J1.e.onChannelConfirmV2` を継承し、同じ判定に進む。純正の二段階送信は受諾後に転送用の接続へ進む（`1d0b18`、`1d2c78`）。Basic 単独での受信や Android 内の `IMiShareService.receive` を Mac から利用する公開仕様は未確認。

**互传联盟**　BLE の `9955`（読取 `9954`、書込 `9953`）から `P2pInfo`（`49a142`）を渡し、通常の受信分岐（`398224`）では接続準備後に `WifiP2pManager.connect`（`19dbf6`）で Wi-Fi Direct を使う。画面連携や PC 用 AP の分岐も、既存 LAN 上の汎用受信を示さない。[anDrop の判定](../../../Sources/union_sender.py)は Xiaomi の `9955` 単独なら読書き前に停止する。合成 6 例で通ったのは同じ接続に独立した `9999`（`9897` 読取・`9896` 書込・`9898` 通知）が一意に揃う例のみ。5.5.2 の全 DEX にこの4種の完全な UUID 文字列はなく、実機での併存は不明。

## 純正 Mac アプリと macOS の共有機能

[更新版 4.0.5（800）の通常送受信と Finder の範囲](mac-405.md)。Finder から送る場合は純正アプリで宛先を選ぶ。配布物を調べた範囲では、ショートカット、AppleScript、Automator、書類を開く機能のいずれにも、anDrop で選んだ端末とファイルを渡し、利用者の確認後に完了・拒否・失敗を受け取れる公開インターフェースは見つからなかった。

- [中国公式](https://hyperos.mi.com/continuity/abilities/ab0016)と[小米互传 FAQ Q12](https://www.mi.com/global/support/faq/details/KA-717266/) は、対応端末で Mac の小米互联服务を起動し、同一 LAN と Bluetooth を使う経路を案内する。スマホ側の受信公開も前提。今回の機種での成否や第三者向け送信 API は未確認。[贴贴分享](https://dev.mi.com/xiaomihyperos/documentation/detail?pId=2135) はスマホの NFC を使う。
- 小米互联服务 4.0.0（524）のヘルパーにある「使用小米互传发送」は `NSServices → NSRequiredContext → NSApplicationIdentifier` が `com.apple.finder` のみ。[Apple の説明](https://developer.apple.com/library/archive/documentation/Cocoa/Conceptual/SysServices/Articles/properties.html)で制限されるのはサービスメニューの表示。anDrop から端末を指定できる根拠はない。
- 同梱の共有拡張 `com.xiaomi.miclaw.ShareExtension` は、共有項目が一つでも対象の添付（ファイル URL・画像・動画）を 1～999 件含むと有効化条件を満たす。転送上限は不明。この Mac では確認時に `pluginkit` の当該 ID 検索と `pbs` のキャッシュ検索（Xiaomi、miclaw、handleSendFiles、小米）に一致なし。未登録とは断定できず、共有先に現れるか、小米互传に渡るかも未確認。

## LAN 共有の先行例

- Windows の NekoDrop は[通常の LAN 共有](https://github.com/zheznanohana/nekodrop/blob/6cd69961e4a5b8b39910d2d02c4bb8b762ae73b3/docs/XIAOMI-SHARE-3165.md)で初回に Xiaomi アカウントへの QR ログインが必要。[旧方式](https://github.com/zheznanohana/nekodrop/blob/6cd69961e4a5b8b39910d2d02c4bb8b762ae73b3/docs/USAGE.zh-CN.md)も QR を使う。
- Linux の [HyperClix](https://github.com/ZeroFormStudio/HyperClix/blob/532d78120ab35cba24a9afee24daac76ef5880cf/README.md) は LAN 共有でスマホと同じアカウントに QR でログインする。

両例とも、macOS 上の anDrop が自身の正規 ID で、QR コードの読み取り、ログイン、Wi-Fi の切替、追加アプリなしに宛先選択から受取確認・転送完了まで進めることは示していない。

## 次に必要な証拠

1. 通常の受信公開時に、有効な共有広告・ポートを Mac が認識し、同じ相手を選択できたか。選択後は[サービス応答とファイル提示後の受取確認](peer-id.md)を分け、認証・保存・完了までの到達段階を確認する。
2. 両実 ID を正規に受け付けるメーカーの連携仕様、または通常の macOS 共有から純正の端末選択・受取確認・完了まで引き継げた記録。拡張の表示だけでは直接送信の成立を判断できない。
