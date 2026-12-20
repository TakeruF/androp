# Mac から vivo / iQOO へ送るときの接続条件

追記。[14023 の実行結果](vivo-wlan-14023.md)に Mac 版の画面処理、X300 Pro の同意・拒否・期限切れ、anDrop からの接続要求数を記録した。

2026-12-19 JST。Mac 版 vivo 办公套件 7.2.1、anDrop 1.4.0-beta 14019 の調査記録。
同じ LAN を保ち、QR、スマホへの追加アプリ、クラウド中継を使わず、スマホの純正共有でファイルを受け取る条件を調べた。
公開資料、インストール済みアプリの公開メタデータ、既存の調査記録とコードを照合した。アプリの起動、端末への通信、個人の設定やログイン情報の参照は行っていない。

**[X300 Pro のスマホ側](vivo-phone-entry-60011.md)に PC 連携の同意画面がある。** [Mac 版 7.2.1](vivo-mac-entry-721.md) の通常の手動接続はオンラインなら QR、オフラインなら USB に進む。 未連携の Mac から送ったファイルをスマホの「vivo 互传」で承認できることや、第三者の Mac アプリが公式セッションを使えることは確認できなかった。

## 純正画面で利用者が許可するもの

| 入口 | 資料から確認できた操作 | 確認できていない点 |
| --- | --- | --- |
| 办公套件の「搜索连接」 | [vivo コミュニティの手順 3](https://bbs.vivo.com.cn/newbbs/thread/37465798)（森下桜、2024-05-14 更新）では、同じネットワーク、PC の Bluetooth オン、スマホ解錠・画面点灯が前提。PC の「暂不登录，手动连接」から「搜索连接」で機種を選択し、スマホの「连接」で承認する。[別の使用例](https://bbs.vivo.com.cn/newbbs/thread/38781473)も、未ログイン時の検索接続と、連携後のファイル管理・ドラッグ転送を説明する。 | 両記事は利用者の投稿。Mac 版 7.2.1 で検索画面の表示を要求する 3 箇所は QR に切り替わる。現行版の操作案内には採用しない。 |
| 「跨端文件随心传」 | [vivo 公式の更新案内 Vol.218](https://bbs.vivo.com.cn/newbbs/thread/39407128?show_title=1)は Windows / Mac との転送にログインとネット接続を挙げる。[OriginOS 6 の操作例](https://bbs.vivo.com.cn/newbbs/thread/38886525?show_title=1)は同一アカウントで PC の右クリックや端末カードから送る。 | PC の追加操作が少なくても、初回連携の不要な LAN 専用経路かどうかは判断できない。 |
| 「双机随心传」 | [vivo 公式の紹介](https://bbs.vivo.com.cn/newbbs/thread/39536719)は近距離共有と、同一アカウントでのクラウド転送を区別する。近距離の対象として OriginOS 5 以上、RAM 4 GB 以上を挙げる。 | 機能全体の対応先には macOS がある。スマホから PC への手順もあるが、vivo 側で「接收」を押す手順の送信元に列挙されるのは iPhone、vivo Pad、vivo。Mac からの同じ受信操作は明記されていない。 |

## macOS の公開インターフェース

[前回のバンドル比較](mac-share-20261219.json)と[Finder 送信の調査](vivo-mac-sharing.md)を参照。
今回も `/Applications/pcsuite.app/Contents` 内の本体、補助アプリ、拡張の Info.plist と公開定義ファイルの有無を確認した。

- **Finder メニュー**　`pcsuite_ex.appex` は `com.apple.FinderSync`。Apple の [Finder Sync](https://developer.apple.com/library/archive/documentation/General/Conceptual/ExtensibilityPG/Finder.html) は Finder の選択を使ってメニューを追加する仕組み。Finder での項目の存在だけでは、他のアプリが呼び出せる共有サービスの登録を示さない。
- **macOS の共有メニュー**　[NSSharingServicePicker](https://developer.apple.com/documentation/appkit/nssharingservicepicker) は OS が提示する項目を利用者が選ぶ。macOS 27.2 SDK の `AppKit.framework/Headers/NSSharingService.h` 102–111 行では `sharingServicesForItems:` は macOS 13 から非推奨で、代替は `standardShareMenuItem`。対象バンドルには `com.apple.share-services` 拡張、`NSServices`、文書型の登録がなかった。vivo 宛てのサービス名や、接続済みスマホを指定して結果を受け取る公開仕様は見つからなかった。
- **ファイルを保存する操作**　同梱の `vdfs.app` 2.3.0 には `com.apple.fileprovider-nonui` の拡張がある。[File Provider の追加権限](https://developer.apple.com/documentation/fileprovider/nsfileprovideritemcapabilities/allowsaddingsubitems)があり、利用者が [Mac のファイル選択画面](https://developer.apple.com/documentation/security/accessing-files-from-the-macos-app-sandbox)から書き込み可能な保存先を選べる場合には、通常のファイル保存を検討できる。実際にスマホのフォルダが公開されるかは未検証。保存の完了だけでは、端末での受信承認・保存完了は判定できない。
- **その他の登録**　本体に `vivo-pcsuite` URL スキームがある。既存調査で確認したのはノートの取り込み。補助アプリの `NSAppleScriptEnabled` は有効だが、バンドル内に `.sdef`、`.appintents`、`.intentdefinition` の公開定義は見当たらない。ファイル送信コマンドや、端末連携を他アプリから利用する契約は確認できなかった。

## 開発者向け資料と既存実装

- vivo の[互传联盟開発者ページ](https://developers.vivo.com/product/d/connectedAlliance)は、加盟メーカーのシステム統合、Bluetooth 探索、Wi-Fi Direct 転送を説明している。[CatShare](https://github.com/kmod-midori/CatShare)の試験表で vivo は双方向に成功しているが、送信側は Android と Shizuku を使う。Mac から既存 LAN 上で送れるという証拠は得られない。
- [BlueOS の端末間 API](https://developers-watch.vivo.com.cn/api/connect/brief-introduction/) はスマホの Java アプリとウェアラブルのアプリ向け。Mac が Office Kit の接続済みセッションを取得する API は確認できなかった。
- [Google の Quick Share](https://support.google.com/android/answer/9286773?hl=en) は一部の vivo 端末と Apple 製品の互換性に言及する。Apple の [AirDrop 共有サービス](https://developer.apple.com/documentation/appkit/nssharingservice/name/sendviaairdrop)を開いても、vivo 互传が対応するとは判定できない。対象の共有方式と異なるため anDrop の候補には加えない。

## anDrop の送信判定

1. [通常の宛先一覧](../../Sources/vivo_native.py)では、公開範囲が「所有人」の間に PC 探索と約 0.5 秒後の探索専用通知を送る。応答の `pcsuite`、`share_only`、`pc_share` と `lan_vivo_probe_reply` はサービス表示の手掛かり。通知より先に応答する端末もあり得る。これらから送信可能な端末や接続許可を作らない。
2. [純正 Mac の旧検索画面](vivo-mac-sharing.md)には探索した WLAN 端末を選んだ後の処理が残る。通常操作からの到達は未確認。Finder の候補には連携済みの状態やログイン後に取得した対応端末が必要。anDrop にはその連携結果を受け取る公開手段が未確認。[Apple 向け送信試験](vivo-apple-vdfs.md)は認証済みの模擬セッションから始まり、[vivo から Mac への受信](vivo-native-pc.md)は逆方向。
3. 既存の [互传联盟の送信判定](../../Sources/union_sender.py)では、利用者が選んだ Bluetooth 接続で `9999` と必要な特性の組み合わせを確認した場合にだけ、別途 OShare の LAN 送信に進める。vivo 実機でそのサービスを検出した証拠はない。`9955` だけの端末や、別の機器かもしれない LAN 応答はこの条件を満たさない。

実機の判定では、端末発見、スマホの「连接」、ファイルごとの「接收」、受信端末での保存を分けて記録する。探索の成功や、連携済みの Finder からのコピーを anDrop の転送成功に含めない。
