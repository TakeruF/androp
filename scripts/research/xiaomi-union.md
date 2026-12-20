# Redmi K90 と anDrop の相互検出調査

2026-12-14 JST。対象は HyperOS 4 / Android 17 で「互いに見えない」という報告。端末の正確な ROM、地域、システムアプリの版、実際の電波は未取得。K90 での転送は未検証。

[続報　小米の Mac 向け LAN 経路、vivo・荣耀などの比較と検証結果](lan-compatibility.md)

## 14015 の確認範囲

[Windows 用 Tandem の PC 経路](https://github.com/wumai2580/tandem/blob/main/tandem/mtapc.py)は WinRT から会社 ID 911（`0x038f`）を含むメーカー固有データを送る。[CoreBluetooth の公開広告 API](https://developer.apple.com/documentation/corebluetooth/cbperipheralmanager/startadvertising(_:)) が受け付ける項目はローカル名とサービス UUID に限られる。Mac から同じ形式の送出を前提にせず、受信した 3331 の候補とユーザーが選択した相手のサービスを別々に確認する。[MiConnect の Apple 分岐](xiaomi-connect-dex.md)やアカウントを使う Lyra 経路の可否は、この Windows 向け方式の成否からは判定できない。

## 結論

anDrop 1.3.8 の送信画面は 3333 を探し、Mac の受信待機は 8881 と短い名前を広告する。調べた小米互伝と CatShare は別の 128 ビット UUID と追加データを使う。この経路を端末が使っていれば、両方向とも一覧に出ない現象を説明できる。さらに接続後の Wi-Fi Direct という別の課題がある。

報告の JSON は 1.3.8 (13800) / arm64。12 月 13 日のイベントは ready のみ。12 月 7 日の huawei_transport_failed (errno 65) を今回の証拠には使えない。プロキシやルーターの変更を勧める根拠はない。

[小米公式の「小米设备与苹果设备互传文件」](https://hyperos.mi.com/continuity/abilities/ab0016)では、HyperOS 2 以降の対応端末と同じ LAN にある Mac で「小米互联服务」を開き、Bluetooth を有効にして双方向転送する。Mac からはアプリの「小米互传」、スマホからは写真やファイルの「发送」で Apple デバイスを選ぶ。これは別アプリを使う回避策。K90 の AirDrop 直接対応は確認できていない。

## ① CatShare を使った比較

物理 OPPO の ADB 接続は USB と無線の両方で未検出。専用 Android 17 API 37 arm64 AVD、[Bumble の Android Emulator 接続](https://google.github.io/bumble/transports/android_emulator.html)、[CatShare 1.6](https://github.com/kmod-midori/CatShare/tree/034a52b67fd1a5834c9cb3de2656dc244f3c3b3b)を使った。通常のデバッグ版でブランド 255、6 / 27 バイト、同一トークン、版 1、GATT サービス 9955、9954 の待機状態、9953 の存在を確認した。

エミュレーター用ビルドの送信画面で次の 4 パターンを順に各 7 秒流し、各区間で UI 階層と画面を記録した。受信端末一覧を作る [deviceScanner](https://github.com/kmod-midori/CatShare/blob/034a52b67fd1a5834c9cb3de2656dc244f3c3b3b/app/src/main/java/moe/reimu/catshare/ShareActivity.kt#L216) の判定は維持した。実際の Mac の電波をキャプチャしたものではない。

| 仮想 BLE 広告 | CatShare 画面 |
| --- | --- |
| 現行相当 8881 と 6 桁の ID、B、名前 | 探索中 |
| Union の UUID と広告内の短い名前 | 探索中 |
| Union の UUID とスキャン応答に入れた名前 | 探索中 |
| Union の UUID と 6 / 27 バイトのサービスデータ | anDrop、Xiaomi と表示 |

[Apple の公開 API](https://developer.apple.com/documentation/corebluetooth/cbperipheralmanager/startadvertising(_:)) が広告に指定できるキーはローカル名とサービス UUID。上記のサービスデータをそのまま追加するキーはない。UUID だけを追加しても CatShare では足りない。

仮想転送は専用ビルドの Wi-Fi Direct をエミュレーターのホスト別名とループバックに置換した。実際の Android 通知の承認、GATT での引き渡し、TLS、WebSocket、ZIP、MediaStore を通した。Mac 送信側は実験スクリプトで anDrop のアーカイブ処理などを利用。受信側は仮想 GATT の後に anDrop の Engine.receive を使用し、テストファイル名・個数・サイズが一致するときだけ自動承認した。既存の anDrop.app の無線往復は試していない。

| ファイル | 両方向で一致した SHA-256 |
| --- | --- |
| 13 B | dfc935044cbbecf8aad83eb9391e7d0be7fda9dc7dd51b34185b5a9e1246b193 |
| 4,194,307 B | ba9d292eb500bc95c8c314b8356da63bd091453a232ddcca69f80f2da482bb01 |

Android で拒否したときは拒否応答を受信し、ファイルのダウンロードが発生しなかった。

### 実機での補足検証（OPPO の BLE Lab → Mac の BLE Check）

ユーザーが共有した 2 回の診断結果。いずれも 20 秒の探索が完了し、候補の打ち切りはなかった。2 回目は OPPO シェアをオフにする手順を案内した後の結果。設定の状態自体はレポートに含まれない。

| 観測項目 | 初回 | 再試行 |
| --- | --- | --- |
| 候補数 | 3 | 1 |
| 選択した候補 | 小米型 3331 | 小米型 3331 |
| 6 / 27 バイトが同一コールバックで一致 | はい | はい |
| 9955、9954、9953 | すべて検出 | すべて検出 |
| 9954 の読み取り | 成功、状態 0、key と mac あり | 成功、状態 0、key と mac あり |
| catShare フィールド | なし | あり |

実際の Mac が小米形式の模擬広告を受信し、再試行では BLE Lab の想定に合う応答を取得した。両方とも formatVersion 1。catShare の有無だけが分かり、値や応答元は未確認。候補数は同一端末の GATT サービス数とは別の指標。初回の応答を OPPO 標準機能が返したかどうかは確定できない。必要に応じて診断版 0.2 以降の service9955Count、labAdvertisement、labResponse で再検証できる。

### 実機の送信画面（OPPO の BLE Lab → anDrop Union Lab）

2026-12-14 00:19:52 JST、検証版の recent.json に ble_scan_started → ble_union_partial → ble_union_full → ble_union_xiaomi が同じ秒に記録された。ユーザー提供の実画面でも「已检测到小米互传」と案内が表示された。部分検出の記録だけで失敗と判断せず、後続イベントも確認する。匿名ログは個々の広告を同一端末に結びつけない。

この環境では通常版も同時に動作し、通常版が Huawei Share 用 UDP 5684 を使用中だった。検証版の huawei_transport_failed / transport_bind (errno 48) はこの経路の競合。小米型の BLE 検出は成功している。

確認できたのは、Mac 診断ツールでの状態読み取りと、検証版本体での小米型広告の受信・案内表示。9953 への書き込み、Wi-Fi Direct、実機ファイル転送、K90 自体の広告と K90 による Mac の検出は未検証。

## ② MobileOSLab での調査方法を使った静的解析

ローカルに K90 用 HyperOS 4 ROM はなく、HyperOS 3 のプロファイルにも起動手順がない。ROM 全体を扱うための空き容量にも届かなかったため、小米互伝 APK を解析した。HyperOS 4 自体は起動していない。

- [配布ページ](https://www.downkuai.com/android/175828.html)は第三者サイト。対象は com.miui.mishare.connectivity 5.5.0_20261029_1004、50500、target SDK 36。APK の SHA-256 は 2af77172c368557f85df2286c955a9122de05210e9ccd340de2bf4d75c9209f8。署名証明書の SHA-256 は c9009d01ebf9f5d0302bc71b2fe9aa9a47a432bba17308a3111b75d7b2149025。対象機の搭載版とは照合できていない。
- JADX には一部復元エラーがある。関連する識別子は DEX 側でも照合。MiShareService.E0、P1/f からは初回同意、権限、公開範囲、時間制限、画面状態が検出に関係する。スイッチを有効にしたという情報だけでは実際の公開状態が分からない。
- p044h1/d と MiBleDevice.fromScanResult では 00003331-0000-1000-8000-008123456789 とサービスデータを扱う。Bluetooth 標準の 16 ビット 3331 とは異なる。p068l1/a.g ではブランド値 30〜39 のうち 32 を除外。機種名やアカウントを信頼の根拠にできない。
- p050i1/a、ble/central/b、ConnectivityService、F1/f.n で通常の受け渡しを追った。9954 を読み 9953 でグループ情報を渡す。送信側が Wi-Fi Direct のグループを作り、受信側が接続して所有者を照合する。通常の P2pInfo に現行 anDrop の LAN 提案をそのまま渡せる根拠は見つからなかった。ファイル転送交渉は versionNegotiation から始められる。
- Mac に入っていた小米互联服务 4.0.0 (524) も起動せず確認。Info.plist に _lyra-mdns._udp.、同梱 SDK に MiShare 関連の識別子と FileSendProtocol があった。共有拡張のファイルはあったが、システムの登録一覧に小米の共有サービスは見つからなかった。識別子だけから通信方法や外部アプリからの利用可否は確定できない。

## 開発版での切り分け

- 送信画面を開いた間に 3333 と上記 128 ビット UUID を探索する。同一の観測で 6 / 27 バイトが各 1 個、版が 1 の場合に両方の受信を記録する。小米型と CatShare 型では従来どおり 2 バイトの一致も確認する。小米型でも送信先や信頼済み端末には追加しない。10 秒更新が途絶えたら案内を消す。

- 設定の診断で ble_scan_started はスキャン開始、ble_scan_failed は開始または実行の失敗。ble_3333_receiver は既存経路の受信候補。ble_union_partial は一部しか届かない場合や形式の不一致、ble_union_full は完全な組、ble_union_xiaomi はその中の小米型。記録は種類ごとに一度。周辺機器名やアドレス、データ本体はこのイベントに保存しない。
- [Android 検証 APK](union-android/README.md) を OPPO などで開き、0.4 では Xiaomi を選び、近くのデバイスを許可し、画面を維持。[Mac の診断ツール](union-mac/README.md) で 20 秒スキャンする。anDropLab、xiaomi、matchingPairInOneCallback が true なら Mac で必要な組を取得できた。自分の検証端末と確認できた場合だけ 9954 を一度読める。Android は 120 秒で停止する。実際の小米を調べるときは模擬 APK を停止する。
- 実機で 6 / 27 バイトが別々にしか届かないケースは本体では部分検出となる。小米型の診断で両サイズが見えても matchingPairInOneCallback が false ならこのケースや版・トークン不一致を調べる。K90 で 3333 が見える場合は既存の候補判定も再確認する。実機で判定が取れるまで小米への直接互換は未確認。

## 仮想実験を再現する

専用 AVD のみを起動し、物理端末の Bluetooth は使用しない。SDK の system-images;android-37.0;google_apis_playstore_ps16k;arm64-v8a、JDK 17、Gradle 9.4.1 を使用。AVD の ini で target が android-37.0 になっていることを確認する。以下はリポジトリ直下からの例。CatShare は上記のコミットを含むローカルチェックアウトを指定する。生成先は新規ディレクトリに限定している。

```sh
.venv/bin/python scripts/research/union_prepare_emulator.py /path/to/CatShare
gradle -p build/catshare-lab/emulator-project :app:assembleDebug
export ANDROID_SERIAL=emulator-5576
adb emu avd name
adb shell getprop ro.hardware
adb install -g build/catshare-lab/emulator-project/app/build/outputs/apk/debug/app-debug.apk
adb shell am start -W -n moe.reimu.catshare.andropemu/moe.reimu.catshare.MainActivity
```

Python 3.14 の検証環境に anDrop 本体の依存と bumble==0.0.236、grpcio==1.86.0、protobuf==7.37.0 を使う。以下の python はその環境を指定。Android 側で検出可能にして通知の許可を有効にする。

```sh
export PYTHONPATH="$PWD/Sources"
python scripts/research/union_netsim.py
python scripts/research/union_transfer_lab.py send
python scripts/research/union_transfer_lab.py reject
python scripts/research/union_transfer_lab.py send --large
adb shell sha256sum /sdcard/Download/CatShare/anDropFixture.txt /sdcard/Download/CatShare/anDropBulk.bin
```

send は通知で Accept、reject は Reject。逆方向では Android の受信を止め、専用 AVD のみで次を実行。転送ポートの確保に失敗した場合はそのポートを使用しない。

```sh
adb shell am force-stop moe.reimu.catshare.andropemu
adb shell content query --uri content://media/external/downloads --projection _id:_display_name:_size
adb forward --no-rebind tcp:38627 tcp:38627
python scripts/research/union_transfer_lab.py receive
```

別のターミナルから同じ AVD の ShareActivity を開く。ID は照会したテストファイルに合わせる。anDropLab を選ぶ。大きいファイルなら receive に --large を付け MIME を application/octet-stream に替える。広告だけ比較する場合は受信スクリプトの代わりに送信先一覧を開いた状態で union_advertising_lab.py --seconds 7 を実行する。

```sh
adb -s emulator-5576 shell am start -W -n moe.reimu.catshare.andropemu/moe.reimu.catshare.ShareActivity -a android.intent.action.SEND -t text/plain --grant-read-uri-permission --eu android.intent.extra.STREAM content://media/external/downloads/ID
adb -s emulator-5576 forward --remove tcp:38627
```

生成した CatShare 改変版は専用エミュレーター用。実機へのインストールや配布は想定していない。上記の Android 検証 APK は広告と読み取り応答のみの別アプリ。
