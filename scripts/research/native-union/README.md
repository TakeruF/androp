# anDrop Native Lab 0.2 β

> **2026-12-15　実機試験の案内を取り下げました。** 実際の Mac でサービスデータの指定が拒否され、Android の診断にも必要な 2 件がありませんでした。[観測記録](../union-radio/README.md)を参照。通常版の待機を停止したり、追加データのチェックを切り替えたりして再試験する必要はありません。以下は当時の手順の記録です。次は [HONOR の発見試験](../apple-radio/README.md)と [vivo の LAN 探索](../vivo-native-receiver.md)を個別に扱います。

2026-12-15 JST。vivo・iQOO の「vivo 互传」、HONOR の「荣耀分享」から、標準の互传联盟（MTA）を使って Mac に送るための独立した試験。Mac 用メーカーアプリ、スマホへの追加アプリ、QR、アカウント、USB デバッグは不要。製品版の受信設定・自動許可リスト・Wi-Fi は試験開始時に変更しない。**市販端末の共有先への表示、実機での受信、実際の Mac の一時接続と復帰は未検証。** この版は Mac からの送信に対応しない。

## 試すとき

Mac で転送中のファイルがないことを確認し、通常版 anDrop の受信待機を使っている場合は試験中だけ停止して終了後に戻す。複数アプリの広告を macOS がまとめると vivo が要求する UUID の順序が崩れる可能性がある。試験アプリから通常版を停止する操作は行わない。

Apple Silicon、macOS 14 以上を対象にローカル署名した試験版で、公証はしていない。開発用のビルドは `build/native-union-13912/anDrop Native Lab.app`。同じフォルダの ZIP にはアプリ、[中国語の試験手順](test.zh-CN.md)、13 バイトの `anDropFixture.txt` が入る。OS が起動をブロックする場合は保護を解除せず、そこで試験を止める。

1. **発見だけの試験**。Mac とスマホで Bluetooth と Wi-Fi を有効にする。Mac の試験アプリでメーカーを選び、追加の BLE データをオンにしたまま「受信テストを開始」。スマホでファイルの共有先を開き、Mac に出る今回の `anDrop-XXXX` と同じ名前が見えるかを確認する。見えなければ約 75 秒後に結果をコピーし、追加データをオフにしてもう一度。発見確認だけなら位置情報の許可も Wi-Fi の切り替えも不要。候補名が不明なら選択しない。
2. **受信の試験**。スマホに試験ファイルを用意する。内容は改行・BOM なしの `anDropFixture`。Mac は保存済みの信頼できる Wi-Fi に接続し、試験前に「Wi-Fi名の確認を許可」を押す。位置情報の許可は macOS が非表示にしている Wi-Fi 名の取得に使う。アプリから座標は要求しない。転送中の作業を終えてから始める。
3. スマホの標準共有で今回の名前を選ぶ。**接続要求だけでは相手を認証できない。** 自分で操作した直後だけ、Mac で一時接続を承認する。元のネットワーク名や保存済み設定を確認できなければ切り替えない。接続中は他の通信が中断することがある。復帰が終わるまで Mac をスリープさせない。復帰に失敗したらシステムの Wi-Fi メニューで元の接続先を選ぶ。
4. テスト用ファイルは一時領域で SHA-256 を照合し、確認後に削除する。ユーザーのダウンロードフォルダには残らない。「結果をコピー」に含めるのはバージョン、選択した試験方式、段階名だけ。追加で必要な情報は機種、OS バージョン、スマホでの候補表示の有無。Wi-Fi 名、接続情報、画面全体のスクリーンショットは送らない。

## 結果の読み方

| 最後に確認した段階 | 検証できたこと |
| --- | --- |
| advertising | macOS が広告の開始を返した。サービスデータが送出されたかは不明 |
| read / 9954 | セントラルから状態の読み取りがあった |
| write / 9953 | 同じセントラルから接続要求を受け取った。復号成功は offered |
| connected | 選択したグループの DHCP サーバーに対し WSS を開始できた |
| request | 送信要求が到着。ファイル名・件数・サイズの確認前 |
| verified | 試験ファイル名と13バイトすべてが一致 |
| ack | 送信側の完了応答が一致 |
| complete | 上記に加えて元の Wi-Fi 名・ゲートウェイ・DHCP サーバーの復帰を確認 |

## 既存試験との差と制限

- [mtapy の Mac 実装](https://github.com/est/mtapy/blob/main/src/mtapy/drivers/macos.py#L209-L244)を参考に、[Radio.swift](Radio.swift) は独自 128 ビット UUID と名前に加えて 6・27 バイトのサービスデータを要求する試験と対照試験を用意した。[Apple の公開 API](https://developer.apple.com/documentation/corebluetooth/cbperipheralmanager/startadvertising(_:)) が送信に対応すると明記しているのは名前とサービス UUID だけ。[vivo と HONOR の解析対象](../lan-compatibility.md) はサービスデータ 2 件を要求する。Mac の広告に欠けた場合、両モードで未検出になり得る。
- [Native Lab の受信処理](native_receive.py) は従来の Link Lab 専用外装や USB 経由の鍵交換を使わない。1 回限りの P-256 公開鍵と仮の識別子を送る。暗号化された接続情報は相手の本人確認には使えない。最初の WSS 接続で取得した証明書を HTTPS 取得時に照合する。リダイレクトを拒否し、vivo と HONOR で明示的に異なるアーカイブ処理を使う。
- [接続制御](bridge.py) は明示的な承認後だけ動く。Core WLAN で要求と同名のネットワークが 1 件に絞れたときだけ参加し、DHCP・経路・Wi-Fi インターフェースを照合する。復帰先は通常の Wi-Fi 名から取得する。ネットワークの鍵をコマンドラインや結果に含めない。強制終了・停電などの場合は復帰を保証できない。
- [外付けアダプター用の実験](bumble_radio.py) は別の Python モジュールで、配布用試験 ZIP には含まない。テストは Bumble 0.0.236 の仮想コントローラー 2 台で実施。MTU 23・64・517 で GATT の読み書き、分割、別の相手の拒否、停止を確認。仮想環境ではスキャン応答がそのまま再現されないため 31＋31 バイトは送信側のバッファで照合した。実 USB ハードウェアでは未試験。
- [HONOR の互換対応](../honor-mta.md)と [vivo の ZIP 形式](../virtual-union/wire.md)も参照。メーカー自身の PC 連携はこの試験に含めない。

## 開発用の再現手順

既存の anDrop ビルド環境を使用し、リポジトリ直下で実行する。仮想 Android 試験には[追加の準備](../virtual-union/wire.md)が必要。

~~~sh
build/sandbox-venv/bin/python -B scripts/research/native-union/build.py
PYTHONPATH=tests:build/mi-union-lab/env/lib/python3.14/site-packages build/sandbox-venv/bin/python -B -m unittest test_native_union_receive test_native_union_bridge test_native_union_radio test_honor_mta test_vivo_union_archive
bash scripts/research/virtual-union/oem.sh 36 build/lightweight-13907 wire
bash scripts/research/virtual-union/oem.sh 37 build/lightweight-13907 wire
ANDROP_NATIVE_TRIAL=1 bash scripts/research/virtual-union/oem.sh 36 build/lightweight-13907 reverse
~~~

Android 16 と 17 の単独ゲストで、Android の試験サーバーと Mac の新規受信処理を ADB 経由で接続。両方で vivo の通常名・絶対パス・MediaStore URI と HONOR 形式の計 4 種が SHA-256 と完了応答まで一致した。vivo は PD2224 のアーカイブ生成部分を実行し、HONOR は Android 標準 ZIP で再現した。共有先一覧や物理無線の成功を示す試験ではない。

## 0.2 の変更と仮想試験

2026-12-15 JST。[vivo の広告判定](../vivo-native-receiver.md)と [HONOR の接続条件](../honor-native-receiver.md)を調べた。0.1 の短い UUID `01ff` は両標本で暗号化のビットが 0 となる。9954 で公開鍵を返しても、スマホ側が 9953 に公開鍵を含めず、この試験版が要求を拒否する組み合わせだった。0.2 では次の条件で試す。

- 短い方を `02ff`（広告上は `ff 02`）に変更。暗号化対応を示し、5 GHz 対応を宣言しない。長い方は `ffff`。試験ごとの 14 桁の小文字 16 進数に先頭 2 文字を繰り返した 16 文字を 6 + 10 バイトに分ける。残りは表示名の 16 バイト欄と末尾の 01。平文の接続情報は引き続き拒否する。
- 初回の 9954 読み取りから 20 秒間、同じ相手から 1 回だけ書き込みを受け付ける。広告待ちの終了間際に読み取られた場合も同じ。再読で延長しない。
- [Android 診断アプリ 0.3](../apple-radio/README.md)で、同一通知に必要なデータが揃っているかを検査できる。通常のユーザーに診断アプリの導入は不要。

### 発見から完了応答まで

隔離した Android 16 の仮想端末 2 台と Mac の Python 受信処理で `ANDROP_NATIVE_TRIAL=1` を指定した。前回は仮想試験専用の `02fe` と `0000` を使用した。今回は [Bumble 側の送信処理](bumble_radio.py)から同じ固定例を広告とスキャン応答に分けて送信した。Swift のオフライン試験でも同じ ID と名前で 2 つのデータを照合した。CoreBluetooth の電波は計測していない。

仮想 Android の [試験クライアント](../virtual-union/handoff/owner/Central.java)が固定例だけを選び、9954 を読み取った後、実際の Android の ScanResult を [検証用アプリ](../virtual-union/codec/Probe.java)に渡した。署名と SHA-256 を照合した未改変 APK の処理で以下の判定が通らなければ 9953 に進まない。実際の共有画面を起動した試験ではなく、純正アプリの通常の呼び出し順や選択操作も再現していない。

| 対象 | 純正 APK で確認した範囲 | 最終試験の 9953 | Mac の受信結果 |
| --- | --- | --- | --- |
| [vivo PD2224](../virtual-union/codec/VivoGroup.java) | DeviceCache の候補追加コールバック、ID・名前、2.4 GHz と暗号化のフラグ、鍵処理、フィールド暗号化、アーカイブ生成 | 299 バイト、342 ms | SHA-256 と完了応答が一致 |
| [HONOR HnNearby](../virtual-union/codec/HonorGroup.java) | 2 つのサービスデータの選択と MTA の解析、ID・名前、メーカー、版、2.4 GHz と暗号化のフラグ、接続情報の生成 | 295 バイト、775 ms | SHA-256 と完了応答が一致 |

時間は 9954 から 9953 までの 1 回の観測値。通信全体の所要時間ではない。最初の試行は送信側ゲストへの APK 導入で停止した。作り直した環境で転送を確認し、その次の試行で上記の純正広告判定も組み込んで完了した。対照の Xiaomi は従来の仮想試験で成功した。今回の Native Lab に Xiaomi の動作モードは含まない。

[試験制御](../virtual-union/incoming_trial.py)で、同じ 9953 を実験版と仮想試験の両方で復号し、送信側で事前に作成したダイジェストを照合してから参加する。vivo の JSON 組み立て、HONOR の標準 ZIP 作成、両社の送信制御は試験側の実装。Wi-Fi Direct は Android 同士で使い、Mac へは TLS のまま ADB で中継した。Mac からスマホへ送る際に必要な [グループの作成と通常の AP の比較](../virtual-p2p/README.md) は別試験。

### 残る実機確認

1. Mac の広告に 2 つのサービスデータが実際に入るか。対照の名前だけの広告は純正共有での発見を期待できない。
2. 市販機の共有画面に第三者のメーカー値 `ff` の候補が表示されるか。選択後に同じ相手から暗号化された要求が来るか。
3. Mac が通常の Wi-Fi 端末として参加した場合にスマホがグループを維持するか。特に vivo は 9954 で返す一時アドレスを参加者と照合する可能性がある。13 バイト、完了応答、元の Wi-Fi への復帰を個別に記録する。

ローカル ZIP の SHA-256 は `5f87c95b2caf8b3f9c2908245120a156c57bbaf9e08a98f534dd05fb78f64064`。展開後の署名とバージョン、試験ファイル、Swift の広告と ATT、同梱の受信処理が両社の模擬要求を読み取って接続辞退時に切り替えないことを確認。関連する Python 回帰試験 211 件が成功した。
