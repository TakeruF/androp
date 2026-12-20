# 共有 APK の一部を標準 Android で検証する

[HONOR の PC 候補通知と Wi-Fi 初回要求](../honor-pc-14027.md)は `honor-wlan` モードで検証する。従来の `first-link` の HONOR 試験は BLE のチャンネル 1、今回の対象は PC へのチャンネル 8。

`honor-wlan` で `HONOR_PICKER_APK` に同じファームから取得した BKQ-HonorShare.apk を指定すると、[候補名の生成も検証する](../honor-sdk-assessment.md)。表示用のデータを純正の2つのアプリのクラス間で受け渡す。共有画面の描画や初回認証の成功は試験に含まない。

[`vivo-wlan` の検証](../vivo-wlan-14023.md)では、中国版 X300 Pro の PC 連携への内部通知から、同意・拒否・無操作時の処理を実行する。未改変の PcSuite アプリを仮想端末へ通常権限で入れる起動確認と、独立したテストプロセスでの動作確認を分けている。

[2026-12-19 の探索試験](../mac-share-20261219.md)で、`codec` に HONOR の属性生成と応答判定、
別モードの `vivo-discovery` に ConnBase の読み取りと再出力を追加した。
両モードとも本体の Python モジュールを読み込むため、開発用の `build/sandbox-venv/bin/python` を使う。
環境が異なる場合は `WIRE_PYTHON` に実行ファイルの絶対パスを指定する。

2026-12-14 JST、Apple Silicon の Mac で実施。使用した [APK の版、入手元、SHA-256、署名証明書](../union-apk-evidence.json) は前回の静的解析と同じ。この時点ではメーカーの ROM は取得していない。

12 月 19 日に追加した [中国版 ROM の試験](../rom-share.md) は `cn-rom` で実行する。中国版の ConnBase、PcSuite、VivoShare と 2 版の HnNearby からハッシュを照合したクラスだけを隔離環境で使う。後述する既存の `codec` とは標本も実行範囲も異なる。

ここでは固定データを使う codec モードを扱う。実際に Mac で生成した送信要求とファイルを渡す手順は [wire モードの往復試験](wire.md)を参照。新しい [仮想 Bluetooth と Wi-Fi Direct の試験](handoff.md)では、Mac から始める場合と Android から始める場合の両方で APK の接続処理を呼び出している。

## 共有処理のうち何を実行したか

専用の仮想端末に未改変の APK を通常のユーザーアプリとして入れる。[検証アプリ](codec/Probe.java)はインストール済み APK の SHA-256 を再確認し、公開メソッドから以下の処理を呼び出す。基本の codec モードでは検証アプリに Android の権限を一つも宣言していない。テスト用データには実在の接続先、パスフレーズ、ユーザーファイルを含めない。

| 標本 | 実行した処理 | 照合結果 |
| --- | --- | --- |
| Xiaomi Mi Share 5.5.0_20261029_1004 | `P2pInfo` に架空のグループ情報を与え、再出力した JSON と比較 | id、mac、port、freq、ssid、psk の 6 項目が一致。省略した G、M、P は 1、1、2 |
| vivo PD2224 向け VivoShare 4.0.90000.4 | [anDrop の試験送信](../../../Sources/engine.py)と同じ形の sendRequest 本文を APK 同梱の Gson で `TaskInfo` に読み込み、Parcel の値を比較 | id、senderId、senderName、fileName、mimeType、fileCount、totalSize の 7 項目が一致。1 件・13 バイトという宣言値を確認 |
| HONOR HNBKQ 向け HnNearby 16.0.0.21 | `com.hihonor.nearby.channel.p2p.a` で架空のグループ情報を読み取り、変換後の値を比較 | goMac、ssid、password と、保存された id、port、freq が一致 |
| 同 HnNearby の追加試験（2026-12-16） | [平文フレームの生成と復元、ファイル一覧の読み書き](codec/HonorChannel.java) | Android 16・17 で 5 種類のフレームが一致。20 バイト分割で復元し、[DTCP 700 の 115 バイトと逆方向の 156 バイト](../honor-dtcp.md)も照合 |

Xiaomi と HONOR には鍵を含めない試験データを渡した。鍵交換、暗号化、Wi-Fi Direct の実接続、BLE からの引き渡しはこの試験では行わない。vivo ではファイル自体を送っておらず、WebSocket 受信処理や承認画面も経由していない。[仮想 BLE](README.md) と [Wi-Fi Direct の疎通](../virtual-p2p/README.md)もそれぞれ独立した試験である。

別の試験で [Xiaomi の候補更新と送受信制御](../xiaomi-lyra-route/offline-transfer.md)、[vivo の接続要求と送信](../vivo-pc-link.md)、[HONOR の DFile と仮想 Android の相互転送](../honor-dfile/README.md) を検証した。実機の共有画面での発見や認証は未確認。

`dfile` モードでは、3 社の APK のインストールと照合を省き、Mac の DFile と仮想 Android の公開 T2Stack の間で転送だけを試す。専用の仮想端末を使う条件は変わらない。[中継の遅延を変えた試験](../honor-dfile/README.md)は、いずれかの転送に失敗すると比較を終えてから非ゼロで終了する。

3 本だけを使用した再試験では、Android 16（4 KiB ページ）と Android 17（16 KiB ページ）の両方で全 3 項目が一致した。終了直前に計測した作業ディレクトリの使用量は順に 1,088,408 KiB、1,144,284 KiB。事前に導入済みの SDK、Android システムイメージ、入力 APK は別に必要で、この数値はピーク使用量を示さない。

## 初回接続の追加試験

[`vivo-pc` モード](../vivo-pc-guest.md)は ConnBase に与えた探索応答が VivoShare の候補に反映されるかを調べる。続いて、独立した試験で VivoShare の PC 向け送信要求と ZIP を Mac の受信処理に渡す。[`MI_PACKET=1`](../xiaomi-lyra-route/packet.md) を `xiaomi-candidate` または `first-link` に加えると、MiShare の送信用 Packet の読み出し、破棄、ファイルからの再読込を検証する。

[3 社合同の first-link モード](../offline-transfers.md)では、[Apple 向け仮想広告の試験](apple.md)に、vivo の PC 連携、Xiaomi の探索通知、HONOR の初回要求と Mac 側の照合を加える。apple と first-link の検証アプリには HnNearby の初期化時に Wi-Fi 状態を取得するための `ACCESS_WIFI_STATE` を宣言する。インターネット接続権限や Wi-Fi 変更権限は加えない。仮想 BLE の受信には別の検証アプリを使う。

## 地域と版の確認

- PD2224 は中国国内向けの旧版。海外版 V2219 と海外試験版 iQOO I2501i は画面の起動比較に限った。PD2224 での結果を現行 OriginOS 6 の結果として扱わない。
- Xiaomi 標本はバージョンと署名を照合した。中国本土向け REDMI K90 の相談者が使用中のビルド、Mi Share のバージョン、ROM 地域との一致は未確認。
- HONOR の HNBKQ は開発用イメージに由来する。[標本の由来](../lan-compatibility.md)を参照。市販の中国版 MagicOS に関する結論は出せない。

遠隔実機を使う場合も、中国向け ROM と確認できる機種・OS の詳細ビルド、システム共有アプリのバージョンを結果に添える。表示言語、端末の販売名、貸し出しサイトの国だけで ROM の地域を決めない。遠隔端末の画面確認と、手元の Mac との近距離通信は別々に記録する。

## アプリを通常起動した場合

Android 16 と 17 で、Mi Share は `miui.os.Build`、VivoShare の 3 標本はいずれも `android.os.FtBuild`、HNBKQ の HonorShare 17.0.0.24 は `com.hihonor.android.os.SystemPropertiesEx` を解決できず、試した画面が起動中に停止。これらは最初に観測した不足項目であり、追加すれば共有できるかは未確認。旧 HNBKQ 向け 2 本は `INSTALL_FAILED_SHARED_USER_INCOMPATIBLE` でインストールできなかった。

中国国内版 EasyShare 7.4.2.14 は Android 17 でプライバシーに関する画面を検出し、同意操作の前に終了した。このアプリのパッケージは `com.vivo.easyshare`。標準の `com.vivo.share` とは別である。

## 再現手順

JDK 17、Android SDK の platform-tools、emulator、cmdline-tools/latest、build-tools/36.0.0、platforms/android-36 を使う。Android 16 は android-36 の google_apis、Android 17 は android-37.0 の google_apis_playstore_ps16k、いずれも arm64-v8a。2 台を同時には起動しない。

最小構成では `MiShare.apk`、`vivo_pd2224_dump.apk`、`BKQ-HnNearby.apk` の計 82,266,339 バイト（約 78.46 MiB）を同じフォルダに置く。APK 本体を Git に含めない。リポジトリ直下から次を実行する。

~~~sh
bash scripts/research/virtual-union/oem.sh 36 build/lightweight-13907
bash scripts/research/virtual-union/oem.sh 37 build/lightweight-13907
~~~

既定の codec モードは 3 標本すべての照合に成功した場合のみ正常終了する。末尾に `ui` を付けると、指定フォルダにある [比較対象](oem.py) について、インストール、公開画面の起動、例外を記録する。ui モードの正常終了は観測完了を表す。起動成功の判断には、個別結果の crashed、resumed、uiNodes も確認する。

専用の仮想端末を作成し、機内モードと IPv4・IPv6 経路の切断を確認してから導入する。端末のシステム領域、署名、特権は変更しない。終了時に仮想端末と検証アプリの一時ビルドを削除し、入力 APK は保持する。

### vivo PC 探索のデータ形式だけを確認する

Mac 版 PC Suite 7.2.1 に同梱された connbase.apk 1.0.5.5 を使用する。対象バージョン、署名、DEX が一致しないときは中止する。アカウントや実機は使用しない。[判定範囲と結果](../vivo-native-receiver.md)を参照。

~~~sh
bash scripts/research/virtual-union/oem.sh 36 /Applications/pcsuite.app/Contents/Resources/updateApk vivo-lan
bash scripts/research/virtual-union/oem.sh 37 /Applications/pcsuite.app/Contents/Resources/updateApk vivo-lan
~~~
