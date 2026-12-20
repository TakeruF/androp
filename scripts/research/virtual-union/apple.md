# Apple 向け Bluetooth 広告を Android で受信する

2026-12-14 JST。[小米互联服务](../xiaomi-apple-path.md)と[HONOR の iOS 分岐](../honor-apple-path.md)から、公開 API で表現できる広告を試した。[Android 間の互伝と Wi-Fi Direct](handoff.md)の試験とは別の経路を扱う。

## 確認できたこと

Mac の [Swift コード](AppleAdvertising.swift)は Core Bluetooth のサービス UUID 一覧とローカル名だけを組み立てる。[試験ドライバー](apple_trial.py)がこの辞書からレガシー広告の配置を一通り作り、隔離した Android Emulator の netsim に渡す。Mac の物理 Bluetooth は使わない。

| 合成入力 | 広告長 | Android 16、4 KiB | Android 17、16 KiB |
| --- | ---: | --- | --- |
| Xiaomi、FC66 と可変 UUID、名前 Lab | 30 バイト | 純正パーサーで UUID と名前一致 | 純正パーサーで UUID と名前一致 |
| Xiaomi、FC66 と可変 UUID、末尾を EBES に分割 | 31 バイト | 純正パーサーで UUID と名前一致 | 純正パーサーで UUID と名前一致 |
| HONOR、FCF8 と旧 17 | 18 バイト | IOS、Lab、7、PC 用キーなし | IOS、Lab、7、PC 用キーなし |
| HONOR、FCF8 と新 12 | 18 バイト | IOS、Lab、種別 2、転記後 1 | IOS、Lab、種別 2、転記後 1 |
| HONOR、FCF8 → 8881 と新 12 | 広告 9 ＋応答 11 バイト | IOS、Lab、候補の格納・照合 | IOS、Lab、候補の格納・照合 |
| HONOR、8881 → FCF8 と新 12 | 広告 9 ＋応答 11 バイト | IOS、Lab、候補の格納・照合 | IOS、Lab、候補の格納・照合 |

[受信側](apple/Receiver.java)が同じ ScanRecord 内の UUID と名前の生バイトを照合する。続いて次の範囲を確認する。

- Xiaomi は受信した広告全体を [Mi Connect のパーサー](codec/MiApple.java)に渡す。バックグラウンドスキャン用の `parseFromBytes` が返す名前と2個の UUID、通常のスキャンで使う `BtUtils.asBytes` が返す16バイトすべてを照合する。短いデータのゼロ埋めは試験上の仮定。アプリの広告形式として読み取れても、中のデータが有効なサービスとして扱われるかは分からない。
- HONOR は受信した名前をハッシュと署名を照合した HnNearby の[名前解析メソッド](codec/HonorApple.java)に渡し、機器種別、表示名、コマンド種別を確認する。

2026-12-15 夜の追試では、[Mac の送信側ログと OPPO の判定結果](../apple-radio/README.md) をもとに通常版の 8881 と FCF8 が並ぶ場合を追加。名前はスキャン応答に載せ、FCF8 のみのスキャン条件で受信した。受信した UUID の順序も照合する。2 つの配置は合成例で、実機で順序や配置まで記録したものではない。6 回目のスキャンが初回に時間切れとなり、5 回ごとに開始間隔を空けて再試験した。

追加の Android 17 試験では、新 12 の各入力を使い、HnNearby 16.0.0.21 の `na2.d` で候補を格納し、仮想 BLE 端末のキーから同じオブジェクトを取得した。続いて `DeviceStore.addDeviceToTable` と `getDeviceInTable` で要約値による格納と参照を確認した。ここまでは各メソッドを個別に呼び出した。

2026-12-16 JST、Android 16・17 で[候補通知までの試験](codec/HonorDispatch.java)を追加した。仮の Data リスナーを登録し、`h2.q → bi.e → bi.i → c2.W` に同じ仮想スキャン結果を渡した。探索無効時は登録も通知も 0 件。`c2.b0` で IOS を選び、公開開始後の状態をメモリ上で再現すると、新 12 の 3 配置すべてで Lab が候補に入った。種別は 2 から 1 になり、同一アカウント扱いは false、同一入力を繰り返しても通知は 1 件だった。実際の公開開始と共有画面は動かしていない。

別途、署名・ハッシュを照合した MiShare 5.5.0 の[探索条件とコールバック処理](codec/MiApple.java)を同じ仮想端末で実行した。異なるアカウント向けの探索マスクは `0x20006`（BLE、BLE_APPLE、mDNS）。復号済みと仮定した合成入力 `01 02` はビット 0 と 9 に変換された。NetBus が実際の広告を認識するかは未検証。

[実機での広告確認用アプリ](../apple-radio/README.md)では汎用 Radio Lab は FFF0、HONOR Lab は FCF8 と新 12 を使う。2026-12-15 に Android 16・17 の仮想端末で Radio 0.4 の画面も確認した。仮想試験では、macOS による広告の分割・省略、実機での候補表示、正規の接続と認証、ユーザー承認、ファイルの到着を確認できない。vivo の [PC 共有サービスの探索](../vivo-native-receiver.md)は別に検証している。

## HONOR の仮想 GATT 試験

2026-12-16 JST、Android 16 と 17 の両方で次の 3 ケースを確認した。広告の照合後、[検証用クライアント](apple/HonorGatt.java)が FCF8 配下の 2A01 の通知を有効化し、2902 への書き込み完了後、2A00 への書き込みを順に行う。[検証用サーバー](apple_trial.py)が通知を登録した接続でのみ受け付ける。[純正の生成・復元処理](codec/HonorChannel.java)に通した合成フレームと [Python 側](../../../Sources/honor_ble.py)の出力を、往路と復路で比較した。

| 広告 | 分割幅 | Android からの書き込み | Android への通知 |
| --- | ---: | ---: | ---: |
| FCF8 単独 | 固定 20 バイト | 137 バイト、7 回 | 141 バイト、8 回 |
| FCF8 → 8881 | 固定 20 バイト | 開始要求 27 バイト、2 回 | 応答 27 バイト、2 回 |
| 8881 → FCF8 | MTU 503 を要求し、交渉後の幅は 503 バイト | 16,400 バイト、33 回 | 271 バイト、1 回 |

サービス選択と GATT 操作は試験コードが実行する。純正の共有画面や Mac の CoreBluetooth による発信、認証メッセージやファイル本体は含まない。個別の HnNearby メソッドが成功しても実機で同じ経路が選択されるかは不明。次の実機確認には [HONOR Link Lab](../apple-radio/README.md) を使う。

## HONOR の初回要求を Mac と照合する

[3 社の first-link 試験](../offline-transfers.md)では、仮想 GATT と別に [HonorHello](codec/HonorHello.java) を実行する。メモリ上の送信先を用意して HnNearby の `lk.r(false)` で開始し、双方の `lk.x` を順に呼ぶと、応答のタグ 2、4、6 の後にタグ 11 にバージョン 1、2、3、4、6 が並んだ。この時点で双方とも未認証。

標準 Android にない [HONOR の環境情報](metadata) は試験用の機種名やアクセスポイント停止状態で補う。`lk.r(true)` が使う Wi-Fi Direct マネージャーは隔離環境で初期化できなかった。そこで拡張例は `lk.Q()` の機能情報、固定の AirLink 情報（11.0.0.4、1472、0）、純正の TLV とフレーム生成処理で組み立てた。基本形とこの拡張例を [Mac 版の解析器](../apple-radio/HonorLink.swift) に渡し、分割幅を変えて識別を比較する。識別は外側の項目と CRC までで、拡張形の自動生成や実機の初回認証を検証するものではない。

## 再現

[仮想端末の前提](oem.md)に加え、ローカルの MiShare.apk、[MiConnect.apk](../xiaomi-connect-dex.md)、BKQ-HnNearby.apk と [仮想 BLE 試験環境](handoff.md)を使用する。データ接続のない使い捨て端末で実行し、終了時にその端末だけを削除する。

```sh
bash scripts/research/virtual-union/oem.sh 36 build/lightweight-13907 apple
bash scripts/research/virtual-union/oem.sh 37 build/lightweight-13907 apple
```

anDrop 本体の診断は受信専用。実機で共有画面を開き、受信候補の探索と、設定にある20秒の LAN 診断を別々に行う。[固定コードの意味](../../../docs/diagnostics.en.md)を確認する。探索が一致しても相手を自動選択しない。
