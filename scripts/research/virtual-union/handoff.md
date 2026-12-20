# 仮想 Bluetooth で接続情報を渡し、Wi-Fi Direct でファイルを送る

同日夜の[OPPO 実機から Mac への試験](../link-lab/README.md)では、受信側の Mac が実際の Wi-Fi 接続を担当した。実機での広告は専用の FFF0 で、以下の 3331 と 9955 を使用する仮想試験とは発見条件が異なる。

2026-12-14 JST。対象は [Mi Share、VivoShare、HnNearby の標本](oem.md)と Mac のソース版 anDrop。Android は各社の ROM を入れた端末ではない。Android SDK のエミュレーターで、署名と SHA-256 を照合した APK の一部を、通信権限のない[試験アプリ](codec/Probe.java)から呼び出した。実機の OPPO で Mac を一時グループに参加させた[別の試験](../virtual-p2p/device/README.md)とは分けて扱う。

表の Android 16 は API 36（4 KiB ページ）、Android 17 は API 37（16 KiB ページ）。いずれもグループ所有側は Android 16 で、Android から始める試験ではこの所有側が送信元となる。13 バイトの試験データは改行なしの `anDropFixture`。SHA-256 は `dfc935044cbbecf8aad83eb9391e7d0be7fda9dc7dd51b34185b5a9e1246b193`。

## Mac から接続を始める試験

[Mac 側の処理](handoff_trial.py)は、Android の模擬広告を受け、9955 サービスの 9954 で一時公開鍵を読んで、9953 に 7 項目の JSON を書き込む。Android が復元した 6 項目を照合して Wi-Fi Direct に参加し、13 バイトの anDropFixture.txt を往復する。下記の成功例では、両端の SHA-256 が一致し、往復の完了通知と 4 接続の中継完了を確認した。時間は 9954 の読み取り開始から 9953 の応答を受け取るまでの単発計測で、グループ参加やファイル転送を含まない。

| Android 参加側 | HONOR | Xiaomi | vivo |
| --- | ---: | ---: | ---: |
| Android 16 | 295 B、50 ms | 295 B、70 ms | 295 B、50 ms |
| Android 17 | 295 B、40 ms | 295 B、50 ms | 295 B、50 ms |

~~~text
Mac → 仮想 BLE → Android 参加側の 9955 サービス
Mac ⇄ ADB ⇄ Android 所有側 ⇄ Wi-Fi Direct ⇄ Android 参加側
              TCP 中継          TLS のまま
~~~

- [所有側](handoff/owner/Owner.java)は各回に新しいグループを作る。Mac の調整用プロセスは所有側から接続情報を取得する。参加側には照合用ダイジェストと試験用 TLS 証明書のフィンガープリントを別経路で与える。SSID とパスフレーズは仮想 BLE で渡す。
- [参加側](handoff/client/Join.java)は WifiP2pManager によって SSID とパスフレーズで参加する。Android がマスクする所有者アドレスには試験値を使い、接続後の所有者 IP は Android から取得する。
- [送受信アプリ](wire/Link.java)はソケットを P2P インターフェースに固定する。ADB のポート転送は所有側だけに設定する。中継先、接続数、容量を制限する。往路・復路はそれぞれ TLS の WebSocket と HTTPS の 2 接続を使う。anDrop の送信を開始するため、[試験アダプター](wire_trial.py)で 9999 の接続処理を模擬する。
- 初期試験で使った専用形式 ADP1 は廃止した。拒否試験では HONOR 向けの JSON に含まれるポートを変更して照合に失敗させるケースと、9954 を読んでから 5 秒間書き込まないケースを扱う。Android 17 の試験でどちらもグループ参加前に停止した。ポートが異なるケースでは BLE の書き込み応答まで成功した。純正端末のエラー応答は測定していない。

## Android から接続を始める試験

[逆方向の試験](incoming_trial.py)では新しいグループを作る。Mac が先に送ったファイルへの返送を必要としない。Android 所有側が送信元、参加側が Mac の Wi-Fi 接続を代行する。ACK と保存内容に加え、2 接続の中継終了までを成功条件に含める。

| Android 参加側 | HONOR | Xiaomi | vivo |
| --- | ---: | ---: | ---: |
| Android 16 | 298 B、1,417 ms | 335 B、323 ms | 297 B、142 ms |
| Android 17 | 297 B、830 ms | 332 B、85 ms | 297 B、92 ms |

表のサイズは 9953 で受け取った接続情報。時間は仮想 Mac の 9954 読み取り処理から 9953 の照合完了まで。鍵などのランダム値と JSON のエスケープによりバイト数は変わり得る。上記の全件で、Android から開始した 1 件の受信、ファイル照合、送信元の完了、参加側の中継終了を確認した。

~~~text
Android 所有側 → 仮想 BLE → Mac の 9955 サービス
Android 所有側 ⇄ Wi-Fi Direct ⇄ Android 参加側 ⇄ ADB ⇄ Mac の anDrop
                 TLS のまま       TCP 中継
~~~

1. Mac の [IncomingTrial](../../../Sources/union_handoff.py) は 1 回分の一時鍵を生成する。Mac が事前に受け取るグループ情報は 6 項目をまとめた SHA-256 だけ。Android の [Central](handoff/owner/Central.java) が仮想広告と Mac の公開鍵のハッシュを照合する。
2. Android は新規の接続情報を生成して 9953 に書き込む。Mac は 9954 を読んだ相手による 5 秒以内の 1 回の書き込みだけを受け付ける。復元後にダイジェストが一致しなければ接続に進まない。一時鍵や接続情報はログに出力しない。
3. 照合に成功して初めて、Mac は仮想 Wi-Fi 参加側に接続情報を標準入力経由で渡す。参加側は読み取り時にそのファイルを削除し、グループ参加後に[中継処理](handoff/client/ReturnPath.java)を開始する。ADB の転送先は参加側だけ。所有側は P2P のアドレスで待ち受ける。
4. Mac の Engine.receive が受信要求を処理する。試験データの名前、件数、サイズが一致する場合だけ承認し、保存内容を照合する。[ファイル形式の検証](wire.md)も参照。

初回の HONOR 試験では、Mac のファイル照合と送信元の完了後に中継の終了処理が例外を返した。HTTP 応答に Connection: close を指定し、完全な TLS レコードの末尾まで通った後の出力終了時に、相手がすでに未接続であることを示す ENOTCONN のみを許容した。再試験は成功したが、初回の例外の直接原因は記録不足で未確定。中継でのレコード欠落や時間切れは今も失敗として扱う。

## 標本別の検証範囲

| 対象 | 接続情報の処理 | Android から返すデータ |
| --- | --- | --- |
| [HONOR](codec/HonorGroup.java) | HnNearby の公開メソッドで受信鍵の生成、グループの復元、[送信 JSON の生成](honor-evidence.md) | 試験アプリが標準 ZIP を生成 |
| [Xiaomi](codec/MiGroup.java) | Mi Share の P2pInfo と h1.d で受信と送信。送信時の G、M、P、transfer_mode の既定値を検査 | 標準 ZIP の項目名に 0/ を付ける |
| [vivo](codec/VivoGroup.java) | PD2224 版 APK の鍵生成、共有鍵の導出、3 項目の暗号化と復元を実行。7 項目の JSON は試験側で構築 | [純正の書き出し処理](codec/VivoArchive.java)が生成したバイト列をそのまま転送 |

vivo のサービスが追加する name、count、条件付きの v_f と https は再現していない。HONOR の標本は開発用イメージ由来。Xiaomi の標本が報告者の REDMI K90 と同じ版かは不明。

## 実機で残る課題

[Apple の公開 API](https://developer.apple.com/documentation/corebluetooth/cbperipheralmanager/startadvertising%28_%3A%29) では、広告の指定項目はローカル名とサービス UUID に限られる。仮想環境では専用の netsim 経由で 6 バイトと 27 バイトの Service Data を含めた。次の条件は手元の APK の該当経路で確認した。

- Mi Share は MiBleDevice.fromScanResult がスキャン記録の位置 23、24、25〜30、33〜34、35〜44、45〜60、61 を参照する。仮想 Android の ScanResult をこの純正メソッドに渡し、getNickName が Virtual Fixture を返すことを確認した。短い記録では必要な情報を読み取れない。長さだけでは候補登録の可否は決まらない。
- VivoShare は DeviceCache.o から q に進む Union 経路で、同じスキャン結果に 2 件の Service Data があり、ID と端末名が取り出せることを求める。
- HnNearby は kx0.T で短い側のメーカー値が 140 なら MTA 情報の設定前に終了する。bi.e は MTA の種別と末尾の値を確認する。逆方向の仮想 Mac には 02fe と 0000 の試験値を使用する。02fe は試験専用に選んだ値で、正式なメーカー割当の主張はしない。

Mac の物理無線によるこの広告の送出、Mac 自身の Wi-Fi Direct グループ作成、メーカー固有の接続制御や承認画面、市販端末との相互検出は未検証。別経路での照合はラボ独自の制約であり、純正の本人確認や承認条件を示さない。通常版で実機への 9953 書き込みや Wi-Fi の自動切り替えは有効にしない。

## 再現

[wire のビルド条件](wire.md)と [仮想 BLE の依存関係](README.md)を使用する。HANDOFF_LIB に Bumble が入っている Python の site-packages を指定できる。既定は [oem.sh](oem.sh) 参照。所有側は API 36、参加側は引数で指定。専用の新規 AVD 2 台を使い、外部経路がないことを確認して試験後に削除する。個人用の仮想端末と実機には接続しない。両方向を続けて試す場合は both を指定する。専用ポートを共用するためコマンドは順に実行する。

~~~sh
bash scripts/research/virtual-union/oem.sh 36 build/lightweight-13907 handoff
bash scripts/research/virtual-union/oem.sh 36 build/lightweight-13907 reverse
bash scripts/research/virtual-union/oem.sh 37 build/lightweight-13907 both
~~~
