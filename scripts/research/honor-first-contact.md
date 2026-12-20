# HONOR の通常共有で初めての Mac を承認できるか

[追加調査と再現手順](honor-sdk-assessment.md)に、同じ ID でスイッチを省略できる共有と、手動で有効にする通常共有の違い、公開 SDK と加盟制度の調査結果をまとめた。

[14027 の追加試験](honor-pc-14027.md)で、純正の PC 候補通知から Wi-Fi の開始要求まで進み、探索時の ID と照合した。実機の初回認証は未確認。

2026-12-19 JST。対象は中国版スマホの「荣耀分享」と同じ LAN 上の Mac。公開資料と
[中国版 ROM の標本](rom-share.md)の画面処理を照合した。実機・アプリの起動やログインは行っていない。

**QR を読まずに純正アプリ同士で送受信する手順はある。未ログインまたは別アカウントの Mac と初回接続できるかは未確認。**
スマホの「接收」は届いたファイルの提案を承認する操作。未連携の anDrop をその場で登録する手順や、
第三者の Mac アプリがこれを呼び出す公開 API は確認できなかった。

## 公式案内で条件が異なる箇所

| 対象 | 確認した条件 |
|---|---|
| [MagicOS 10.0 の Mac・Windows との通常共有](https://www.honor.com/cn/support/content/zh-cn15886296/) | 直接取得した本文で同じ LAN、同じ HONOR アカウント、Bluetooth、Mac 版 1.0.1440 以上を確認。「一碰传」とは別の節。同じ URL の古い表示ではアカウントの記述が欠けていた。スマホのスイッチを省略できる[更新案内](https://club.honor.com/cn/thread-30309569-1-1.html)と整合する。 |
| [別の中国語の手順](https://www.honor.com/cn/support/content/zh-cn15880301/)と[英語版](https://www.honor.com/global/support/content/en-us15894818/) | 同じネットワークで公式アプリを開く。スマホからは共有画面で PC を選び、Mac からは共有を有効にしたスマホを探してファイルをドラッグする。この記載だけでは未ログインでの利用まで保証できない。 |
| [荣耀互联の機能表](https://www.honor.com/cn/tech/connect/)と[旧アプリの利用条件第 4・5 項](https://agreement.itsec.honor.com/asm/agrFile/getHtmlFile?agrNo=1476&branchId=1&country=cn&langCode=zh-cn&version=20250517) | 機能表ではタッチ共有に同一アカウントを明記。旧アプリではアカウントが必要な「智慧互联」と近くの端末へ送る「荣耀分享」を分けて説明。機種別の条件は個別に確認する。 |
| [MagicRing の共有 API](https://developer.honor.com/cn/docs/11035/reference/com.hihonor.collcenter.share/android-share-api) | Android アプリが「全局收藏」のコンテンツを受け取るためのもの。Mac を「荣耀分享」の宛先に登録する機能は見当たらない。 |

## スマホの受信ボタンが出る段階

[標本についての記録](rom-share-evidence.json)にある HonorShare の中国語リソースを `aapt2 dump resources` で、
`com.hihonor.android.hwshare.ui` の各クラスを JADX 1.5.7 の単一クラス出力で照合した。

| 標本 | 通常の PC 共有とタッチ共有のヘルプ | ファイル受信画面に進む処理 |
|---|---|---|
| Magic8 Pro BKQ、16.0.0.110 | 通常は `help_share_pc_content_2` と `help_share_pc_new_2_1`、タッチは `help_one_touch_with_mac_guide_content_1` | `d2.y` 558–618 行、`PreviewInfoActivity` 1097–1101、808–817、535–541 行 |
| 700 Pro FAP 開発版、17.0.0.33 | 通常は `help_share_pc_content_2part`、タッチは `help_one_touch_with_mac_guide_content_1_honor_connect` | `k2.y` 591–651 行、`PreviewInfoActivity` 1123–1127、841–850、555–561 行 |

両版の通常共有ヘルプは Bluetooth、同じネットワーク、公式アプリの共有画面を案内し、タッチ共有では同一アカウントも明記する。
両版とも通常のプレビュー画面では受信管理側がファイル情報を取得してからセッションを渡し、画面側がその情報を再取得する。
情報がなければ画面を終了する。したがって「接收」「拒绝」があることから、初対面の Mac がこの画面まで到達できるとは判断できない。
[Mac 側の別アカウント向け受信画面](honor-mac-sharing.md)でもプレビューが先に必要になる。

14022 の [anDrop の探索](honor-apple-lan.md)で確かめられる上限はスマホの再応答。
以後は同じ機種・アプリ版で、通常共有の宛先表示、受信提案の表示、承認後の保存を別々に記録する。
同一アカウント、別アカウント、Mac 側未ログインの結果は混ぜない。
