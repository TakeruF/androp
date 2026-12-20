# anDrop Link Lab 0.2 β

2026-12-14 JST。OPPO PLG110（Android 17）から Apple Silicon Mac に13バイトの試験ファイルを送った。Mac は [anDrop の受信処理](../../../Sources/engine.py)をソースから実行。Android はこの試験専用のアプリを使用した。主な確認点は、Bluetooth での接続情報の受け渡しと、Android が作った Wi-Fi Direct グループを通るファイル転送を一続きにできるかどうか。

## 実機での結果

| 時刻 | 試験条件 | 最後に確認できた段階 |
| --- | --- | --- |
| 22:17 | 0.1、FFF0 と試験用の短い名前 | Mac で保存内容の SHA-256 が一致。Android で受信完了通知を確認 |
| 22:22 | 同じ 0.1、再試行 | Android のスキャンが時間切れ。Wi-Fi 切り替え前に終了 |
| 22:26 | 0.2、FFF0 と試験ごとの 128 ビット UUID、名前の照合なし | ファイルを照合。さらに Mac で完了応答の種類と番号の一致まで確認 |

0.1 の2回目も Mac は名前を指定していた。Android にその名前が届いたかは不明。0.2 では名前を必要としないようにした。新版の成功は1回であり、再現率はまだ測定していない。実機試験では通常の anDrop と従来の Union Lab を終了していない。

成功した2回とも DHCP の応答元と Android 側が報告した所有者アドレスが一致した。Core WLAN だけでは接続できず、macOS の networksetup による通常の Wi-Fi 接続を使用した。Mac は試験後に以前のゲートウェイと DHCP サーバーに復帰し、試験用ネットワーク名は保存済みの一覧に残っていなかった。OPPO で完了表示、グループ解除、試験用の一時ファイル削除を確認した。手動でのパスワード入力はなかった。

## どの経路を使ったか

1. [Mac 側の試験制御](receive.py)が1回限りの鍵を用意する。[Mac のヘルパー](../union-radio/LinkBeacon.swift)は試験用の FFF0 と公開鍵の SHA-256 の先頭128ビットを UUID として広告する。Android は両方を同じ通知で発見してから接続する。名前は指定しない。
2. [Android のアプリ](android/LinkActivity.java)は、画面の開始操作後に一時的な Wi-Fi Direct グループを作る。既存グループがある場合は開始しない。接続情報は画面や記録に出さない。
3. USB は試験開始、相互照合、接続先の確認、完了確認に使う。Mac の公開鍵の完全なハッシュと試験用の一時鍵を送り、Android からはグループ情報のダイジェスト、所有者の IP、TLS 証明書のハッシュを受け取る。Wi-Fi 名、パスワード、待ち受けポートはこの USB 経路から取得しない。
4. [Android の BLE クライアント](android/LinkClient.java)が FFF0 内の 9954 を読んで公開鍵全体の照合を行う。9953 へ7項目を送り、[受信側](../../../Sources/union_handoff.py)が復元してダイジェストを照合する。試験では従来のフィールド暗号化に加え、[AES-GCM による外側の保護](android/Envelope.java)と分割用ヘッダーを使用する。これらは試験専用。
5. Mac は [参加と復帰の処理](../virtual-p2p/device/mac_test.py)で Wi-Fi を一時的に切り替える。DHCP 応答、USB で確認した相手、経路、送信元のインターフェースを照合する。端末により所有者のアドレスは異なるため固定値にしない。
6. [Android の試験サーバー](../virtual-union/wire/ReturnServer.java)は [OPPO の他社宛て送信](../oppo-cross-brand.md)の順序を再現する。Mac は最初の WebSocket から証明書を照合し、固定の 1 件だけを自動承認する。実機の本文は Wi-Fi 経由の HTTPS で届く。Mac で一時フォルダに保存し、ハッシュを照合して削除する。Android から返る完了応答は 0.2 から Mac 側でも厳密に検査する。

試験ファイルは `anDropFixture.txt`、内容は改行なしの `anDropFixture`。SHA-256 は `dfc935044cbbecf8aad83eb9391e7d0be7fda9dc7dd51b34185b5a9e1246b193`。

## 適用範囲

- 通常の anDrop の受信設定や信頼リストには触れない。端末の一般ファイルの選択、恒久保存、製品版からの Wi-Fi 切り替え機能はない。
- この構成ではスマホがグループ所有者である。Mac がグループを作成してスマホを参加させる処理は検証していない。
- [macOS の広告の制約](../union-radio/README.md)により純正の 3331 広告や通常の 9955 サービスを再現したものではない。純正 OShare の共有先一覧、Xiaomi・vivo・HONOR の市販機、USB を外した状態での認証は未検証。
- 試験 APK は USB デバッグで照合する開発専用ビルド。テスト端末と信頼する Mac の間だけで使う。ネットワークの切り替えはほかの通信を中断し得る。

## 再現

リポジトリ直下で実行する。[既存の通信試験の依存関係](../virtual-union/wire.md)と Mac の Swift 6、JDK 17、Android SDK 36 が必要。署名用ディレクトリは公開しない。

```sh
bash scripts/research/link-lab/build.sh
mkdir -p build/handoff-13907
xcrun swiftc -swift-version 6 scripts/research/virtual-p2p/device/JoinGroup.swift -o build/handoff-13907/JoinGroup
```

USB 接続した試験用 PLG110 にビルドした APK を入れる。ロック解除後、Mac で [Run.command](Run.command) を開き、元の Wi-Fi 名を入力する。Mac の Bluetooth と Android の「付近のデバイス」の権限が必要。開始操作は USB 経由で行う。途中で止めるときは Android の「停止」を使う。試験終了後は Mac の接続先と Android の状態を確認する。

仮想試験には [専用の仮想端末](../virtual-union/README.md)と同じ SDK、Bumble を使う。単独の使い捨てゲストで Bluetooth は netsim を利用する。Android はグループを作成するが、HTTPS はゲストのループバックに限定し、ADB で中継する。Mac の無線は使用しない。2台での P2P 経路は [別の試験](../virtual-union/handoff.md)を参照。

```sh
bash scripts/research/link-lab/guest.sh 36
bash scripts/research/link-lab/guest.sh 37
```

2026-12-14 JST の最終試験では API 36 と 37 の両方で 0.2 の照合に成功した。試験用の MTU 185 で接続情報を3分割し、9954 の読み取り、9953 の復元、TLS 証明書と本文の照合、完了応答、Android のグループ解除を確認した。予備試験で API 36 の起動直後に通信サービスの準備やグループ解除の確認に失敗したため、単独ゲストの割当を増やし、無線状態が落ち着くまで待ってから再試験した。

実機に入れた 0.2 β の SHA-256 は `a90705d935f4792f2bd7af6d8d84782b76084c7e2fa750ad15a13dc4dc00d436`。パッケージは `local.androp.linklab`、バージョンコードは 2。試験用の署名鍵と端末から取得した純正 APK は配布しない。
