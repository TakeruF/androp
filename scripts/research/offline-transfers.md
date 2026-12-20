# 3 社のオフライン転送試験

[vivo と HONOR の追加試験](mac-share-20261219.md)では、Mac の送信操作とスマホの探索処理を照合し、
仮想 Android 16・17 で両方向の探索データを検査した。

2026-12-19 JST 更新。通常版で新しい受信待機や自動送信を有効にしていない。全試験で合成データを使用した。ユーザーのアカウント、純正アプリでの QR 接続、物理端末は使っていない。以下の列は独立した試験であり、端末の発見からファイル保存まで連続した実機試験はまだない。

| 対象 | 純正コードで確認した範囲 | 100 MiB の送受信を確認した構成 | 実機で最初に確認すること |
| --- | --- | --- | --- |
| [HONOR](honor-dfile/README.md) | HnNearby の [候補通知と接続開始](virtual-union/apple.md)、平文 5 種と [DTCP 700 のファイル一覧](honor-dtcp.md) の読み書き。Mac の純正 DFile で実際にファイルを送受信 | Mac 純正 DFile と Android 16・17 の改修版 T2Stack 間。書き込み進捗の通知と待ち行列を修正後、DTCP 連携で転送途中に遅延を入れても双方向で保存後の SHA-256 が一致。試験用の改修はベータに含めていない | 共有画面に Mac が現れ、広告の後に接続要求が来るか。合意した認証方式と HMTP の接続先は未確認 |
| [vivo](vivo-pc-link.md) | ConnBase の [探索応答と PC 情報](vivo-native-receiver.md)。[PC Suite の接続情報と SRP の相互確認](vivo-srp.md)を合成値で照合 | Mac 内で ZIP と TAR を双方向に模擬転送。Mac から仮想 Android 16・17 へは TAR を中継し、PC Suite の受信処理で中断と再送後の保存を確認。逆方向は [VivoShare の純正 ZIP](vivo-pc-guest.md) を Mac 内で再生して保存 | スマホが PC を探索するか、許可後に Mac が表示されるか、ファイルごとの受信承認まで進むか |
| [Xiaomi](xiaomi-lyra-route/offline-transfer.md) | MiConnect の BLE 解析、[AIDL の新旧 2 形式と MiShare の候補更新](xiaomi-lyra-route/discovery.md)、WLAN と P2P の設定、制御 10 種。mDNS の項目は Android の API で照合 | Python で双方向を模擬。別途、[仮想端末内で純正 Packet を読み戻し](xiaomi-lyra-route/packet.md)、途中破棄と再試行を確認 | アカウント連携のない相手に通知が来るか。実際の mDNS 受理、認証、NetBus の通信は未確認 |

## anDrop 本体 1.4.0-beta

[簡体字中国語の実機テスト手順](connect-lab/beta.zh-CN.md)

Apple Silicon、macOS 14 以降。ローカルで仮署名した未公証の検証版。外部公開、通常版の上書き、自動更新は行わない。メニューバーの紙飛行機から設定を開く。起動時にも設定を表示する。通常版と異なるアプリ ID、共有拡張、設定、URL スキームを使う。通常版や別の Lab が起動中なら終了してから試験する。ベータは競合を検出すると、進行中の転送を終えてから通常の送受信を休止し、競合の解消後に再度有効にする。

- 14022 の一般向けベータでは通常の送受信を使う。ログは紙飛行機メニューの「日志与反馈…」、送信先一覧の「日志…」、履歴の「查看日志」から開ける。端末が見つからなかった場合もログが残る。
- 「新建邮件并附上日志…」で下書きに JSON を添付する。手動で「保存到下载」を選ぶと「ダウンロード → anDrop Logs」に同じ内容を保存する。通常の受信待機中に華為の共有信号を継続観測し、Bluetooth と LAN の探索形式、転送の結果、失敗の分類を時系列で記録する。相手の名前や広告内容を保存しない。
- 仮想試験用 APK、メーカーのライブラリ、アカウント情報は含めない。以下の検証に使った広告、接続情報、承認応答はすべて合成データ。

### 14022 の受信完了と探索

- [中国版 vivo](vivo-native-pc.md) の HTTP 本文をすべて取得した後、ZIP の検証・保存・結果の通知までダウンロード接続を維持する。明示的なキャンセルには応答し、容量不足は独立して通知する。Android 16 と 17 で、[X300 Pro の純正コード](rom-share.md) が生成した探索要求・制御フレーム・2 ファイルの ZIP と、[PD2224 の 100 MiB 試験](vivo-pc-guest.md)を照合した。
- [HONOR](honor-apple-lan.md) はスマホの名前が空でも後続のレコードが正しい場合に限り探索を認識する。スマホが送信相手を探していた場合も、利用者が受信待機に戻せるように追加の探索を最大 2 回行う。全体で最長 25 秒。初回の CCMP 認証は未接続。
- Python 1,225 件成功。その後に研究用 VDFS の取り消し試験を追加し、関連 5 モジュールの 78 件も再実行して成功。ZIP から取り出した 13 モジュールでは 190 件成功。件数は重複している。ベータに未連携の VDFS 送信処理は同梱していない。
- 本体と共有拡張が 14022 であること、署名、App Sandbox、起動検査を確認。ローカルの `anDrop-1.4.0-beta-14022-arm64.zip` は 26,532,024 バイト。SHA-256 は `8b8cdf4e8bcde8c087bb8b8ac9737d96e735d445bf44bc362f874844d0064a07`。

### 14021 の中国版 ROM 検証

- [中国版の標本と再現手順](rom-share.md) を参照。vivo X300 Pro の共有広告に追加されたフラグを診断に反映し、MediaStore の番号に承認済みの表示名を付ける ZIP に対応した。端末の識別や送信許可には広告を使わない。
- Android 16・17 の隔離環境で、同じ中国版 ROM の ConnBase、VivoShare の一部を実行。Mac の受信処理と組み合わせて拒否・中断・成功を照合した。HONOR の 2 世代で PC の探索と LAN 経路の判定も確認。実機の発見と送受信、Mac から vivo の初回連携、HONOR の初回認証は未確認。
- 2026-12-19 JST に Python 1,213 件成功。配布候補 ZIP 内の 12 モジュールを開発環境に読み込んだ 162 件も成功した。件数には重複がある。本体と共有拡張は 14021。ローカルの `anDrop-1.4.0-beta-14021-arm64.zip` は 26,531,994 バイト。SHA-256 は `c98767465aef22106d5a1a19ec497ab462bac1d8ceeba90603d662aa0333b76c`。

### 14020 の初回接続と受信

- [vivo から Mac](vivo-native-pc.md)では利用者の接続許可と送信元の照合を経て、スマホが指定した 8080〜8084 の 1 ポートだけに接続する。指定がなければ 8080。受信を続けて行う場合とスマホからの取り消しも修正した。[Mac から vivo](vivo-lan-entry.md)の VDFS は初回連携が未接続。
- [HONOR](honor-lan-entry.md)は Wi-Fi の種別 0 と 1 を区別し、どちらも制限のない正しい応答に限り個別照会する。スマホからの探索要求は独立した表示とログに分けた。認証前の相手は送信先に登録しない。CCMP の初回認証と実機の送受信は未確認。

Android 16・17 とも、[vivo の組み合わせ試験](vivo-pc-guest.md)で 100 MiB を含む 3 件の受信と再読込、拒否、切断を確認。
[HONOR の純正コード](mac-share-20261219.md)で両方の WLAN 値を照合し、16 組のうち 4 組で模擬の個別照会が成功、12 組で送信しなかった。
純正の共有画面、実際の無線と端末連携はこの試験に含まない。

2026-12-19 JST に Python 1,211 件、Swift 129 件が成功した。ZIP 展開後の本体と共有拡張は 14020。
仮署名、サンドボックス、72 個の Mach-O、オフライン起動を確認した。
ZIP のエンジンから 10 モジュールをホストの Python に読み込んで関連 134 件を再実行した。
134 件は上記の Python テストの一部で、仮想端末の試験とは別。
ローカルの `anDrop-1.4.0-beta-14020-arm64.zip` は 26,530,127 バイト。
SHA-256 は `7d3bbbb3f10c3138d39d4549ece0157c5fcf4d957e8c64043034854180a99d3d`。

### 14019 の vivo と HONOR

受信を「所有人」に設定して通常の送信先一覧を開くと、同じ Wi-Fi 内で次の探索を行う。実機の到達性や初回認証は未確認。

- [vivo と iQOO](vivo-apple-vdfs.md) は短いサービス検索に続き、同じ一時 ID を使う探索専用通知を 1 回送る。Android 16・17 の仮想端末で ConnBase が両方を読み取った。電話からの返信を保証する結果ではない。
- [HONOR](honor-apple-lan.md) は制限の表示を応答元ごとに更新する。表示中にスマホの設定を変更したときのため、制限を検出した場合だけ最大 2 回探索を追加する。条件がそろった応答元には一度だけ個別に UDP で再確認する。応答だけで選択可能な宛先を追加しない。
- [通常の Bluetooth 送信](../../Sources/union_sender.py)で HONOR が互換 LAN サービスを提示しなければ 9954 を読まずに止める。9999 を併設した合成端末では別途互換性を検査し、ローカルで実データと受領応答まで確認した。候補が失効した後の再試行は同じファイルで相手を選び直す。
- 診断コードと利用者向けの注意点は[診断の説明](../../docs/diagnostics.md)を参照。HONOR の CCMP と Mac から vivo への VDFS の初回認証は未接続。既存の転送試験とは区別する。

2026-12-19 JST に Python 1,204 件、Swift 129 件が成功した。配布用 ZIP を展開して
本体と共有拡張のビルド番号、仮署名、サンドボックス、72 個の Mach-O、オフライン起動を確認した。
さらに ZIP のエンジンに格納された探索・送信の 6 モジュールをホストの Python に読み込み、
関連 93 件を再確認した。この 93 件は上記の再実行で、実機試験の件数には含めない。
ローカルの `anDrop-1.4.0-beta-14019-arm64.zip` は 26,528,944 バイト。
SHA-256 は `2fbac04a2f6c14502941a467f8941c10bcfa09e618a0a02c082eb008612e37a5`。

### 14018 の Huawei、vivo、HONOR、OnePlus と realme

- [旧 Huawei 向けの共有告知](huawei-nearby.md)は受信を有効にして全員に公開し、待機しているときに限って追加する。受信範囲の変更、停止、スリープ時は新しい方式の応答と再送も止める。TCP が先着した場合は、直前の告知と同じ LAN の送信元への問い合わせ結果を既存の認証に渡す。受信確認は省略しない。Bluetooth の再起動と送信先一覧の開閉を分け、一覧を閉じるかスリープすると旧候補を失効させる。100 MiB の合成ファイルで往復と保存内容を確認した。HarmonyOS 4.2 以前の実機が同じ経路を選ぶかは未確認。
- 全員公開で送信先一覧を表示すると [vivo](vivo-apple-vdfs.md) と [HONOR](honor-apple-lan.md) を同じ LAN で探索する。応答を受け取ると最長 20 秒間、一覧の空き領域に種類や可視範囲を表示する。端末 ID として保存せず、名前だけで別の Bluetooth 候補に結びつけない。実機で利用できる受信サービスはこの時点では確定しない。
- vivo から Mac への PC 共有は既存の一度限りの応答と保存前の承認を使う。逆方向は認証済み VDFS チャネルを模擬して HTTPS と完了通知を検証した。各方向の 100 MiB は別の通信方式で試験した。VDFS の初回認証は本体に接続していない。HONOR は仮想 Android 16 上で純正 HnNearby の広告解析と LAN 経路選択を照合した。HONOR の初回認証とファイル転送は未接続。
- [OnePlus と realme](wifi-direct.md) は 8181 と 3333 の受信広告を分けて確認した。realme の形式 11 にも GATT サービスの組合せ検査を適用。Mac 受信は 8881 の公開鍵取得に続く暗号化済み情報の書き込みから、承認、受領応答、保存先での内容照合までを試験した。無線部分と相手は合成した。100 MiB と空ファイルの組で両方向を確認し、別途拒否時にファイルを取得しないことを検証した。
- [受信のキャンセル試験](../../tests/test_receive_integration.py)で、進捗通知によるキャンセルが処理される前に WebSocket が成功を通知するケースを再現した。成功通知の直前にキャンセルを処理するよう変更し、模擬端末が成功状態を受け取らず、Mac も受領確認や完了を記録しないことを検証した。既に検証と保存を終えたファイルは残る場合がある。

再試験には開発用の Python 環境から次を実行する。

```sh
ANDROP_HUAWEI_100_MIB=1 python -B -m unittest discover -s tests -p 'test_huawei_native_compat.py'
ANDROP_OSHARE_100_MIB=1 python -B -m unittest discover -s tests -p 'test_*_integration.py' -k oneplus -k oshare_encrypted -k cancel_mid_download
python -B -m unittest discover -s tests -p 'test_vivo_*.py' -k test_100_mib
```

### 14017 の Xiaomi 共有

通常の「小米互传」と [Mac の送受信画面](connect-lab/beta.zh-CN.md)を使い、現在の LAN 上で Lyra の接続を試みる。通常版には組み込んでいない。スマホでのログインや QR 読み取りを前提にしない。ベータからは 9955 の受信広告、Wi-Fi の切り替え、位置情報権限を外した。一時ネットワークに参加する前にメーカーを特定できないため、受信の変更は他社にも適用される。

- **Mac 発**　[送信先一覧](../../Sources/native_discovery.py)を開いてから 20 秒間だけ [LAN の探索](../../Sources/vendor_lan.py)を行う。mDNS の送信元、インターフェース、共有サービス、WLAN ポートがそろった候補に一時的な選択 ID を割り当てる。名前や BLE の一致では接続しない。端末の所有者やブランドの確認には使えない。
- **スマホ発**　[受信待機](../../Sources/lyra_receive.py)は「所有人」で保存先が有効、接続先の IPv4 インターフェースが一意、送信先一覧を閉じているときに有効。Bonjour で共有名、一時 ID とサービスを知らせる。申告された名前、IP やセッションの鍵を永続的な信頼には使わない。承認後に専用フォルダへ一時保存し、ファイル ID、長さ、位置、終端とハッシュを確認する。完了要求がそろってから既存ファイルを上書きせず保存する。完了応答が届かない場合は、再送前に保存先を確認する。
- **相互運用**　[HyperConnectivity の送信経路](https://github.com/MartianJ666/HyperConnectivity/blob/bd9481576a16acc52a3546a7c715598b8985f08a/src/local/tabletshare/lyra/LyraSender.java)、HyperClix の Lyra・MiExpress メッセージ定義と手元の [MiShare 標本](xiaomi-lyra-route/versions.md)を参照した。受信側のアカウントなしでのサービス要求と応答は推定を含む。MiShare の世代や設定によっては Apple BLE、別の認証方式やアカウント連携を要求し、この方法で候補が出ない可能性がある。
- **確認範囲**　[模擬試験](../../tests/test_lyra_transfer.py)はアドレス選択と Bonjour を差し替えて Mac 内で UDP・KCP、鍵合意、サービス承認、暗号化した制御と TCP、100 MiB の読み戻しまで照合した。拒否、破損、誤った完了応答も検査した。別途、C の KCP とメッセージを往復し、HyperClix の protobuf 定義を使い独立に生成した通信相手と、接続の冒頭とファイル層を個別に照合した。実際の Bonjour 配信、純正画面への掲載、実機との鍵合意、承認と受領は未確認。

### 14016 のスマホから Mac への Wi-Fi Direct 受信（旧版のみ）

通常の受信範囲が「所有人」のときだけ、待機中に OPPO 用 8881 の広告を約 10 秒ごとに 2 秒間、独自の 128 ビット UUID 3331 とローカル名に切り替える。転送中や OPPO 応答中は切り替えない。[Apple が公開する広告 API](https://developer.apple.com/documentation/corebluetooth/cbperipheralmanager/startadvertising%28_%3A%29) では名前の長さや配置を保証できない。[以前の実測](union-radio/README.md)では 6 バイトと 27 バイトの Service Data の指定は拒否された。

1. [Android 16・17 と MiShare](virtual-union/codec/MiMacScan.java) で、受信記録の長さが 62 バイト未満なら解析に失敗することを確認した。62 バイトにパディングした 2 種類の配置を再現し、28 バイトのローカル名を使うと同じ ID と空でない名前が読めた。29 バイト目がバージョン欄に入る場合があるため、[本体](../../Sources/DirectContact.swift) は 28 バイトに制限する。短縮された場合は端末名が空になることがある。実際にスマホがどの配置で受け取るかは未確認。
2. 9955 の 9954 読み取りに応じて一時公開鍵を返す。同じ端末による 20 秒以内の 9953 書き込みを 1 回だけ検証する。[本体の受信処理](../../Sources/direct_receive.py)と純正の Xiaomi・HONOR の生成コードを接続し、周波数省略、無効なダミー情報、再利用拒否を試験した。vivo は純正のフィールド暗号と試験用の 7 項目の封筒を組み合わせた。
3. 暗号を復号できても相手を認証できない。本人がスマホでこの Mac を選んだ直後に「切换 Wi-Fi」を押した場合だけ[一時接続](../../Sources/DirectWiFi.swift)を試みる。位置情報権限は Wi-Fi 名の照合に使う。元の接続と保存済み設定を照合できなければ切り替えない。ネットワーク名とパスワードはアプリの履歴や診断に保存しない。転送の終了・失敗・キャンセル後に元の接続への復帰を試み、確認できない場合は手動での再接続を案内する。OS が切り替えと復帰を許可するかは未確認。
4. [ループバック試験](../../tests/test_direct_receive.py)で、切り替え後の DHCP サーバーに限定した接続先の検証、制御路とダウンロードの TLS 証明書照合、ファイル保存の別承認、拒否と中断を検証した。実際の無線、DHCP と Wi-Fi 復帰は合成入力。単一ファイルでは承認名と ZIP 内の名前を照合する。MiShare 純正の ZIP 書き込み処理が使う `0/ファイル名` も許可する。複数件は件数と合計サイズが確認対象になる。

同一 LAN では送信先一覧を開いた最初の 20 秒間に Xiaomi の WLAN 共有信号を、受信待機中に HONOR の共有探索を受動的に判定する。[HONOR の仮想試験](virtual-union/codec/HonorLan.java)で PC 形式から WLAN を選択する経路を確認した。市販端末の CCMP 初回認証は未確立なので、その経路で受信可能と広告しない。[Xiaomi の Lyra 鍵合意](xiaomi-lyra-route/key-agreement.md)も静的照合と合成鍵での検証まで。Mac が Wi-Fi Direct グループを作る逆方向は未実装。9955 しかない送信先への Mac からの送信は開始しない。

純正コードとの再現にはハッシュ確認済みのローカル試料とプロジェクトの仮想環境を使用する。機種や OS 世代を切り替えても無線条件を再現したことにはならない。

```sh
DIRECT_RECEIVE=1 PATH="$PWD/.venv/bin:$PATH" bash scripts/research/virtual-union/oem.sh 36 build/lightweight-13907 codec
DIRECT_RECEIVE=1 PATH="$PWD/.venv/bin:$PATH" bash scripts/research/virtual-union/oem.sh 37 build/lightweight-13907 codec
```

### 14015 で本体に組み込んだ範囲

- [通常の送信先一覧](../../Sources/union_sender.py)では、1 回の通知で 3331 と機種別の 6 バイト・27 バイトの組を確認する。名前やセッション識別子が重複した候補は除外し、古い選択は失効させる。ユーザーが選んだ接続で 9999 と必要な特性を確認できた場合に既存の LAN 送信に進む。9955 だけなら状態の読み取りまでで終了する。Wi-Fi のパスワードは使わない。vivo の旧型の鍵なし応答と、[Apple 向けサービスの広告](vivo-apple-vdfs.md)は別々に診断する。どちらも LAN 送信の条件には使わない。
- [送信の結合試験](../../tests/test_union_sender.py)では模擬 BLE とループバック TLS を使い、ZIP 内のファイルと受領通知を照合した。状態やバージョンの重複、応答順序の逆転、不一致のタスク ID も試験した。各社の実機に 9999 があるかは未確認。
- [vivo の受信待機](../../Sources/vivo_native.py)では信頼済み限定を解除している場合に、端末が発した PC 共有の探索を受ける。紙飛行機メニューで相手のアドレスを確認してユーザーが一度許可した場合にだけ、共有名と一時 ID で応答する。初回要求を同じ送信元の探索と照合し、[暗号化した接続でファイル情報を確認](vivo-native-pc.md)する。利用者が受信を承認すれば同じ証明書で ZIP を取得し、検証後に保存する。初回の機器の本人性は未確認で、自動受信は使えない。逆方向の PC Suite は[認証に必要な値の受け渡し](vivo-srp.md)が未確認。端末のアドレスと一時 ID はフィードバックに含めない。
- 華為については[旧形式の探索とファイル保存の結合試験](huawei-nearby.md)を参照。

```sh
build/sandbox-venv/bin/python -B build.py --vendor-beta
build/sandbox-venv/bin/python -B scripts/research/connect-lab/package_beta.py
```

出力先は `build/vendor-beta/anDrop-1.4.0-beta-arm64.zip`。1.4.0-beta（14015）。ZIP の SHA-256 は `fd2a1879b5bd4d29c79de99438c9f45a30621df40670b12e597b9789857efb95`。本体、共有拡張、同梱エンジンの署名と権限、同梱エンジンのオフライン起動を再展開後に確認した。合成データで中国語と英語のフィードバック画面、Bluetooth と LAN の構造解析から本体の JSON 保存まで、アプリ一覧や機器名の除外、添付前のファイル差し替え検知を検証した。メールの実送信や実機との通信は行っていない。

### 14015 の確認記録

- 全体試験は Python 1,040 件、Swift 117 件が通過した。Mac の Bluetooth や Wi-Fi を使った端末間の疎通は含まない。
- Android 16 と 17 のそれぞれで、純正 ConnBase の候補登録、ベータの応答の復元、純正 VivoShare による 3 件入り ZIP の作成を確認。Mac のエンジンで 100 MiB、空ファイル、MediaStore の 13 バイトを読み戻し、SHA-256 を照合した。拒否と 2 MiB での中断では保存 0 件。無線部分、端末の本人性、共有画面での操作は未確認。
- [華為の検証](huawei-nearby.md)で参照実装を Nearby に設定した場合、種別 3 の 81 条件が受理され、種別 0・5 の計 162 条件は除外された。この内訳は実機での成功率ではない。
- [HONOR の初期認証](honor-route.md)と [Xiaomi の PC 向け広告](xiaomi-union.md)にはそれぞれ未対応の要件がある。ユーザーが選んだ接続で 9955 しか利用できない場合、Wi-Fi Direct を開始せず終了する。

### 開発用の旧ベータで行った試験

以下の専用試験画面は旧ビルドの開発記録。14015 の一般向け画面には表示しない。

- LAN では権限拒否、ポート使用中、その他の受信失敗を区別する。一部の受信処理が失敗した場合は `partial_denied`、`partial_busy`、`partial` のいずれかを、受信済みの信号とともに残す。複数の原因があれば権限拒否、ポート使用中の順に優先する。受信可能で対象信号がなく、エラーも観測されなかった場合に限り `silent` を返す。OS がエラーを通知せずパケットが届かない場合、原因は判定できない。
- [ベータ本体の競合試験](../../tests/test_beta_receiver.py)では、プロセス一覧、Bluetooth 操作とエンジンへの指示を模擬した。HONOR 停止時は競合を先に記録し、広告の再開時も他の anDrop の有無を再確認する。診断のキャンセル、スリープ、アプリ終了、転送画面を開いた後の競合、転送中の受信待機の切り替えを確認した。実際の無線広告は測定していない。

以前の 14002 の回帰試験では Python 737 件と Swift 99 件が通過した。Android 16 の追加合同試験では最初に仮想端末のプロセスが途中終了した。原因は未確定。ビルドと同時に実行せず再試験し、最後の仮想 GATT の照合まで成功した。Android 16・17 の合同試験と、失敗を再現するための HONOR の遅延試験はこの件数に含めていない。ローカルで検証した ZIP の SHA-256 は `0c99173d07e69c85b0316ba8975a00ecde0b760cc5da63360f4ea97f51c3d8ad`。

### 14011 の旧端末向け華為共有

2026-12-18 JST。Python 914 件、Swift 108 件が通過。追加した実エンジンのイベントから Swift への診断保存・復元も個別に再確認した。再展開したベータ本体から同梱エンジンを起動し、合成した応答名と CCMP 初回メッセージのバイト列を照合。Apple Silicon 版 ZIP は 26,198,203 バイト。SHA-256 は `9e1cd2fabe90bc2ed78ea7d7c72a22807360822f6073f59a47b5ac448512e36f`。

ベータ限定で「互传测试」から旧端末の共有画面を検出し、選択した端末の FE35 サービスを照合できる。必要な広告がそろった場合に限り、初回メッセージを送って応答の形式を検査する。[操作手順](connect-lab/beta.zh-CN.md)と[試験範囲](huawei-nearby.md)を参照。旧端末による認証・実ファイルの送受信は未確認。

### 14010 の旧端末向け華為共有

[HwNearby 10・11 の静的調査と試験範囲](huawei-nearby.md)。本体では FE35 と 0x027D のどちらか一方でも、完全な共有ロールを認識する。受信側の信号だけの場合は送信先一覧に案内を表示する。接続可能な相手と混同しないよう選択はできない。受信端末の ID、公開鍵の照合値、Wi-Fi 設定は記録しない。

旧版の認証、Wi-Fi Direct、ソケット交渉の各処理は個別のオフライン試験。旧版の純正端末へ接続する本番経路は未開通。旧版の実装で見つけたストリームヘッダーと送信方向による方式の違いを反映したため、前回の 600 と 500 の往復試験は旧仕様の結果として扱う。

### 14009 の旧端末向け華為共有

2026-12-18 JST。[市販版の調査と再現手順](huawei-nearby.md)。FE35 がサービス一覧にない通知と、同一周辺機器から分かれて届く通知を扱う。送信または受信の手がかりに応じ、既存の LAN 告知・照会を早める。明示的な SHARE と検証済みの返信先を持つ、サービスデータがない問い合わせにも応答する。開いていないポートの告知を抑止。ポートのない相手は送信先に登録しない。[診断項目](../../docs/diagnostics.en.md)を追加した。

P40 由来の Java でファイル一覧 4 通り、市販系共有ライブラリでファイル本体の 12 通りを照合。ローカルで Java との 100 MiB 往復と SHA-256 を確認した。実機の純正共有画面の相互表示、Nearby 認証、Wi-Fi Direct、該当端末での保存は未確認。旧端末向け DTCP のセッションは試験用の認証済みストリームで検証しており、スマホへの自動接続経路には未接続。

Python 849 件、Swift 108 件が通過。ZIP 再展開後に署名と App Sandbox、72 個の Mach-O、同梱エンジンの探索と DTCP のオフライン試験を確認。26,107,222 バイト、SHA-256 は `d74403e1785fa8063b49826ee86fd8f181036f5fa69e9e0aa25e89254bd9f56e`。

### 14008 の華為共有の探索

2026-12-18 JST。HarmonyOS 4.2 以前の端末で双方に見えないという報告を受けた。該当する実機とログはない。[華為の旧版向け案内](https://consumer.huawei.com/cn/support/content/zh-cn16125239/)は Bluetooth による発見と WLAN 直結を説明している。[Mac 向けの公式案内](https://consumer.huawei.com/cn/support/content/zh-cn16118577/)のスマホ要件は HarmonyOS 6.0.0.112 以降。今回の対象は同一 LAN で応答する機器に限る。

[OpenHarmony 4.0 の探索アダプター](https://github.com/openharmony/communication_dsoftbus/blob/OpenHarmony-4.0-Release/core/discovery/coap/nstackx_coap/src/disc_nstackx_adapter.c)は業務種別 0 を使用する。[4.1 の SHARE 分岐](https://github.com/openharmony/communication_dsoftbus/blob/OpenHarmony-4.1-Release/core/discovery/coap/nstackx_coap/src/disc_coap_capability.c)は 5 を選ぶ。anDrop は 5 のみを受け付けていた。今回 0 または省略時は [SHARE ビット](https://github.com/openharmony/communication_dsoftbus/blob/OpenHarmony-4.0-Release/interfaces/kits/common/softbus_common.h#L320-L338)があるスマホ・タブレットだけを追加する。送信元、同一サブネット、ポートとモードを検証し、送信・受信の権限は従来どおり確認する。形式から OS のバージョンを決めない。

Mac から従来の探索と併せて旧形式の照会（mode 1）と受信待機（mode 10）を送る。旧形式の応答も mode 10 を使用。Mac 名は UTF-8 で 63 バイト以内に収める。新旧両方に応答した同一 ID の端末は現行形式を優先する。FE35 と 0x027D の同時観測は診断だけに使う。[実機での確認手順](connect-lab/beta.zh-CN.md)と[診断コード](../../docs/diagnostics.en.md#huawei-share-discovery-in-build-14008)を参照。

Python 836 件、Swift 108 件が通過。[旧形式の回帰試験](../../tests/test_huawei_discovery_legacy.py)とは別に、公開 OpenHarmony 4.0 の C 関数を使い、入出力、データベース等を代替した。合成照会 45 件が応答処理へ進み、待機・個別返信 90 件が機器一覧用のアドレスとポートを復元できた。従来形式 2 件も通過し、境界条件 14 件を確認した。公開実装と市販端末の挙動が同一であることや、旧端末で認証・転送が成立することは未確認。検証資材はローカルの `build/beta-checks/huawei-coap-reference/` のみに置いた。

ZIP 展開後、署名・サンドボックス・arm64 ライブラリを検査し、親アプリから継承するサンドボックス内で同梱エンジンの探索試験を実行した。ZIP は 26,086,789 バイト、SHA-256 は `e9a9626a627ce4b1aa1d4a4d347486aca7fed5854cf1358ca5fcd8394b8d2e7c`。未公証、未公開。

### 14007 の華為共有

受信時に全件の認証済み DFile ヘッダーがそろい、当初の申告と合計が異なる場合に、新しい合計を再確認する。信頼済みの送信元でも自動承認しない。件数、名前、ID、ファイル別の上限の検証は従来どおり行う。全件がそろう前に申告を超えた場合は停止する。再承認の前後で空き容量を確認し、拒否または時間切れの場合は公開しない。実機側が先に時間切れになる可能性がある。

2026-12-18 JST。Python 824 件、Swift 108 件が通過。24 件の合成データを用いた暗号化 DFile 通信、再確認とキャンセル、Mac 側の画面外でのボタン操作、診断の保存を確認した。華為実機での再承認後の受信は未確認。ZIP は 26,082,130 バイト、SHA-256 は `0417addd7ec5747ee4e1453a517c8e7b6611ba960e882f76db4e507a5e42369e`。未公証、未公開。

### 14006 の実機診断

通常送受信はメニューバーの **Recent Transfers → Show All Transfers… → Show Logs** から成功・失敗ごとに選ぶ。新しいスナップショットは対象の転送だけを含む。転送開始からの時間、進捗、停滞時間、サイズ帯、Bluetooth と送信要求それぞれの形式宣言、プレビューの有無、接続試行、HTTP、受領確認を同じ時系列で比較できる。成功と失敗は各 20 件を独立して保持する。

ベータの接続テストと互伝テストは各 20 件。テスト直後の一般診断では直近の両結果を別項目に入れる。同じ端末の結果とは限らない。互伝テストのコピーは要約と JSON の 2 行。失敗時も成功時も最後までコピーする。Mac の機種コードと OS は自動取得する。スマホ側の Android 主版と既知の機種名は、最初のダウンロード要求に対応する情報がある場合だけ相手の自己申告として扱う。Bluetooth の表示名やプロトコル版からは推測しない。任意入力はコピーまたは更新したレポートのみに付ける。[項目の定義と上限](../../docs/diagnostics.en.md)を参照。

2026-12-17 JST。Python 815 件、Swift 105 件が通過。Mac 内の TLS 通信、模擬 Bluetooth、検証用ホストでの試験で、実機の純正共有画面や実機からの機種情報の提供は未確認。ZIP は 26,062,254 バイト、SHA-256 は `bc2310497c0edebb236fb83db4406174522d729988627c011e30b113106fc914`。展開したベータで署名、サンドボックス、arm64 の実行ファイルとライブラリ 72 点、Mac 機種コードの取得、テスト結果の情報制限、同梱エンジンを確認した。未公証、未公開。

### 14005 の送信完了と端末選択の試験

2026-12-17 JST。通常の OShare 送信と互伝テストは[同じ送信処理](../../Sources/engine.py)を使う。14004 までのコードでは、ファイルの取得前に受け取った成功通知を覚えておき、ZIP の書き出し後に送信完了としていた。JSON の `true` と `1.0` も整数の `1` と同じ扱いだった。Mac 内の TLS 接続で両方の経路について再現した。

- 完了には、最後のデータ書き込み後に同じタスクの整数 `type=1` を受信し、HTTP の終了処理も成功する必要がある。aiohttp が最後のバイトを受け付けた後なら、書き込み処理から戻る前や HTTP の終了待ちに届いた正当な通知も保持する。通常送信の `HEAD` はヘッダーだけを返し、試験送信では従来どおり拒否する。どちらも取得開始や完了として数えない。メッセージ自体への ACK と転送の完了は区別する。
- 途中の成功通知、異なる型、タスクの不一致は理由ごとに 1 回だけ診断に残す。無効な通知では停止判定のタイマーを更新しない。遅れて正しい通知があれば完了できる。[送信の結合試験](../../tests/test_send_integration.py)では取得前、1 バイト送信後、型違い 2 通り、別のタスク、早い通知の後の再通知、HTTP 終了待ち、最終書き込みの完了待ち、ヘッダーのみの照会の 9 条件を 2 経路で検査した。
- 同じ結合試験で模擬 Bluetooth 広告に同名の他社の端末を混ぜ、2 番目の候補を選ぶ。アプリからの検索・選択コマンド、サービス判定、暗号化した形式宣言、TLS と WebSocket、プレビュー、ZIP の全項目、完了を連続して照合する。3 社 × 5 組と REDMI・POCO・iQOO・JOVI 各 1 組。9955 しかない場合は画像の生成や 9953 への書き込みを行わない。14017 の Xiaomi 系は 9954 の読み取りも行わない。

追加で 100,000,000 バイトの合成 APK を Mac 内の通常送信経路に通し、25、50、75 MB で受信側を各 0.75 秒止めた。最終修正後は 8.19 秒で全バイトの照合と完了通知まで通った。大学の Wi-Fi と同一の遅延や通信品質を再現した試験ではない。

検証済みの ZIP は 25,888,978 バイト、SHA-256 は `dd1a6c2d666ff3613da6090a61420e291cf73c8d76af3e5276c2ad4f8000211c`。再展開したベータ版で署名、App Sandbox、arm64 の実行ファイルとライブラリ 72 点、同梱エンジンでの受領判定、画像プレビューと形式宣言を検査した。Python の全体試験 796 件、Swift 100 件が通過した。後から追加した HONOR の待機条件を含め、関連する Python 14 件も再実行して通過した。ローカルの仮署名版で、Apple 公証と公開は行っていない。

#### Android 側での確認

- [仮想端末の受信と保存](virtual-union/wire.md)では、Android 16 と 17 でそれぞれ 3 社 × 5 組を検査。各 OS で 24 ファイルを MediaStore から開き直し、SHA-256 の一致、PDF または画像の読み取り、削除を確認した。プレビューの復号は各 7 件。保存中の中断を各 6 回再現し、試験中に作成した行だけを削除して再試行した。純正アプリの一部で要求や ZIP を照合したが、保存と MediaStore への登録を行ったのは試験用アプリ。メーカーのアルバムに自動で現れることまでは確認していない。
- Android 16 と 17 の追加各 15 組は [端末の選択](virtual-union/selection.py)から開始した。同名の別メーカーを含む模擬広告から選択し、ファイルの宣言、プレビュー取得、仮想 Android への転送、保存内容の照合、受領通知とその応答まで続けて確認した。最終書き込みの完了待ちと HEAD に関する追加修正後、両 OS とも 15 組すべてで成功した。各 OS で 3 社それぞれ 8 ファイルを保存して照合し、プレビューは Xiaomi 2 件、vivo 3 件、HONOR 2 件だった。Bluetooth と通信経路は試験用の代替手段を使う。
- [Xiaomi のセッション終了](xiaomi-lyra-route/receive.md#onehop-の上位セッションを含む追試)では Android 16 と 17 のそれぞれで MiShare 5.5.0 の受信処理単体 8 件に加え、純正 OneHop の上位処理を含む 5 件を検査。通常の解放後に再送しても完了応答は増えなかった。応答の送信完了を意図的に保留して解放前に再送すると、応答は 2 回、保存通知は各ファイル 1 回だった。別の要求 ID は無視された。この試験は本体の LAN 送信とは独立しており、実機で同じ順序になるかは分からない。
- [HONOR の低速転送](honor-dfile/README.md)では、Mac の純正 DFile から Android 17 の仮想端末に DTCP を使って 16・20 MiB を送り、追加 20 回のうち 17 回で保存後の SHA-256 が一致した。開始前の待機なしでは 3 回の起動でそれぞれ最初の大容量転送が失敗し、続く各 5 回は成功した。20 MiB の 1 回は全量送信前の ACK 待ち、16 MiB の 2 回は最終ブロック到着後の DONE 待ちで停止した。いずれも一時ファイルと公開先にファイルは残らなかった。別の 1 起動で初回だけ 30 秒待つと 16 MiB が 2 回とも成功した。原因は未確定で、本体には待機を追加していない。

### 14004 のファイル形式試験

**互传测试 / Transfer tests** でテキスト、PDF、JPEG、JPEG と PNG、JPEG と PDF、PDF と JPEG から選んで検索する。宛先を選び、画面のファイル名を確認してから送信を依頼する。対応する LAN サービスがなければ Bluetooth の状態確認で終わる。Transfer Lab アプリの往復確認は引き続き 13 バイトに限定する。

[本体の試験送信](../../Sources/transfer_trial.py)は、検索結果のメーカーを使って次の形式を選ぶ。左から右へファイルの順序を保持する。表は WebSocket の送信要求全体に設定する MIME を示す。BLE の最初の宣言は従来の OShare 形式を使用し、実データは ZIP のまま転送する。

| 送信する内容 | [Xiaomi / Redmi](xiaomi-lyra-route/formats.md) | [vivo / iQOO](vivo-formats.md) | [HONOR](honor-mta.md) |
| --- | --- | --- | --- |
| PDF | `application/pdf` | `document/*` | `application/pdf` |
| JPEG | `image/jpeg` | `image/*` | `image/jpeg` |
| JPEG ＋ PNG | `image/jpeg` | `image/*` | `image/*` |
| 写真と PDF の混在 | `*/*` | `application/octet-stream` | `*` |

vivo と HONOR はファイルごとの名称、MIME、サイズも渡す。vivo は種類別の件数と合計バイト数を加える。Xiaomi の URI 一覧には送信元のパスが含まれ得るため、送信要求に含めない。3 社とも試料に含まれる画像からだけ[縮小画像](../../Sources/photo_preview.py)を作る。Xiaomi は PNG、vivo と HONOR は JPEG。文字と PDF だけの場合、生成に失敗した場合、Xiaomi と HONOR で画像と文書が混ざる場合は省略する。vivo では混在時も先頭が写真なら送信対象になる。

試料は[固定データ](../../Sources/trial_samples.py)だけで、パスや内容を UI から受け付けない。画像は色見本で長辺 320 px、プレビューは長辺 200 px 以下、32 KiB 以下。画像処理は元画像のサムネイルを使わず新しいビットマップへ描画し、位置情報、EXIF、コメントを転記しない。プレビューは LAN 応答と制御接続で相手を照合し、送信要求を出してから本体のダウンロードを開始するまで、対象タスクの相手だけが要求できる。`union_lan_thumbnail` はリクエストの受信を示す。表示、保存、アルバム登録の成否はスマホでの確認が必要。

仮想 Android と純正コードでの照合は [vivo の TaskInfo](vivo-formats.md)、[Xiaomi の Union と Lyra](xiaomi-lyra-route/formats.md)、[HONOR の MTA](honor-mta.md) と [DTCP](honor-dtcp.md) を参照。確認した範囲はそれぞれ独立している。純正の本人確認や未確認の Wi-Fi Direct 経路を省略して実機に送る機能は設けていない。通常の送信先の範囲も変えていない。

2026-12-17 JST の確認結果

- Android 16・17 の各仮想端末で、Xiaomi は MiShare 3 版で各 7 組、vivo は 7 組 19 ファイル、HONOR は MTA と DTCP で各 10 組を照合した。HONOR の個別 MIME は試験側で与え、純正側の読み込みと集計を検査した。
- [送信の結合試験](../../tests/test_send_integration.py)では Bluetooth 相手を模擬し、暗号化した最初の形式宣言、Mac 内の TLS と WebSocket 上の送信要求、プレビューの有無、ZIP 内のファイルを 3 社それぞれ 5 組で確認。プレビューを生成できない場合も写真の本体を送れる。Python 785 件、Swift 99 件と [Live Photo の合成試料試験](../test-live-photo-native.py)が通過した。
- 署名後の ZIP を別の場所に展開し、arm64 の実行ファイルとライブラリ 72 点、App Sandbox、同梱エンジンからの JPEG と PNG 生成、3 社の混在時の宣言を確認した。ZIP は 25,885,224 バイト。SHA-256 は `9934d26776d956543984c55efefe24076c461e07a83e02ca512551de7c27397e`。ローカルの仮署名版で、Apple 公証と公開は行っていない。[中国語の実機試験手順](connect-lab/beta.zh-CN.md)を参照。

### 14003 で追加した確認

- [vivo / iQOO](vivo-pc-guest.md) では仮想 Android 16・17 で共有候補の選択処理を呼び、純正 SDK に LAN 接続が依頼されることを確認した。続く 166 バイトは ConnBase 1155 に沿って合成した。初回要求にポート情報がない場合も区別できる。端末の送信パケットを採取したものではない。
- [接続テスト](vivo-lab/vivo_lab.py)の追加オプションは、同じプライベートネットワークで指定したスマホの PC 共有探索に応答するときだけ TCP 10191 の待ち受けを始める。指定元からの最初の 1 フレームだけを 10 秒以内、全体で返信後 30 秒以内に読み、JSON 本文は最大 16 KiB。探索時の ID と照合して終了する。接続要求に含まれるポートには接続せず、認証・応答データも送らない。[試験](../../tests/test_vivo_opening.py)ではループバック上の TCP と合成した UDP 探索を使用した。
- [Xiaomi](xiaomi-lyra-route/receive.md) は仮想 Android 16・17 で各 8 ケースを確認。保存中に届いた完了要求には保存後に 1 回、未着のファイルがある場合と保存失敗時には 0 回応答した。終了後も同じ受信オブジェクトに再送を直接渡すと 2 回応答するケースは、試験側で重複を区別した。純正の上位処理にはセッションを解放する経路があり、実機での重複は未確認。
- [HONOR](honor-dfile/README.md) は Mac から仮想 Android 17 に同じ遅延を加え、5 サイズ、3 回ずつを比較した。保存後の SHA-256 一致は 8 MiB が 2 回、20 MiB が 1 回。16・24・32 MiB は各 0 回。20 MiB でも ACK 未着、完了通知未着、成功があり、容量の境界を特定できない。失敗した 12 件はすべて未完成のファイルを破棄した。
- 接続テストは確認した段階と、認証・転送を試していないことを区別して表示する。互伝テストは終了後に直近 16 件までの固定コードをコピーできる。中断時にも最後の段階を残し、端末名、IP、識別子、照合コードを含めない。
- Python 755 件、Swift 99 件、独立した vivo Lab の 4 件が通過。ベータ ZIP の SHA-256 は `22b437b9f45183863d4d9c80656ce23fa91ba9ee0a8ced1a4c31ea920ff37a05`。

### 14002 で追加した確認

- [Union の探索](../../Sources/union_probe.py)では、対象広告を受け取れなかった場合と、信号が不完全、形式が未対応、名前が不明、同名、同じ探索中に内容が変化、試験信号、上限超過を区別する。Bluetooth 無効とアクセス拒否も区別する。観測は複数の端末から届く可能性があり、選択できる候補がない場合に代表的な理由を一つ表示する。名前、アドレス、識別子を診断に含めず、異なる通知のデータも結合しない。
- [Xiaomi の接続診断](connect-lab/Session.swift)では、LAN がすぐに利用不能と判明しても BLE に独立した 20 秒の探索時間を与える。手動停止は無反応扱いにしない。テストでは Bluetooth の操作だけを模擬し、LAN エラーの後に BLE が継続することと、手動停止と満了時の違いを確認した。
- [本体と研究用処理の連携](vendor_trial.py)では、試験時だけ本体エンジンにローカル用の処理を渡す。13 バイトの合成データに限定し、承認要求、拒否または受領、保存内容と完了応答の確認を行う。Xiaomi は Python の Packet 境界の再生、vivo は Mac 内の HTTPS と WebSocket、HONOR は Mac 内の DTCP と隔離した純正 DFile を使う。3 社で拒否と成功を確認した。Xiaomi と vivo の実行イベントを [ベータの Swift 画面状態](../../tests/ui/BetaReceiverTests.swift) に渡し、終了後に古い承認要求を無視するところまで照合した。通常のエンジンは `offline` コマンドを受け付けず、ベータのメニューにも研究用処理を追加していない。

```sh
build/sandbox-venv/bin/python -B scripts/research/vendor_trial.py all
```

## 3 社の診断版

[anDrop Connect Lab 0.5 β](connect-lab/README.md) は通常版と別のアプリ。ビルドは
`bash scripts/research/connect-lab/build.sh`。出力先は `build/connect-lab-0.5/`。
ローカル仮署名の ZIP を展開し、親アプリのサンドボックスから診断処理を起動して
合成した 2 種の探索と vivo の初回要求を分類するテストを含む。試験用の APK やメーカーのライブラリを同梱しない。

単独診断版の Apple Silicon 用 ZIP は
展開後に署名検証と同梱の診断処理の起動試験を通過した。旧版 0.4 の日本語と簡体字中国語の各 3 画面は
オフスクリーン描画で確認した。いずれも実機からの電波の受信や、スマホ側の表示は調べていない。

| 選択 | 実機で調べる項目 | 判断できないこと |
| --- | --- | --- |
| Xiaomi / Redmi | 20 秒間の FC66 と Lyra mDNS を別々に受信。共有情報、接続情報、信号なし、利用不可を区別する | 同一端末か、Mac が候補に表示されるか |
| vivo / iQOO | 20 秒間の PC 共有と PC 連携の探索。希望時のみ 45 秒間、指定した同一 LAN の IPv4 からの PC 探索に 1 回応答。さらに選択すると、返信後 30 秒以内に届く最初の TCP 要求を確認 | Lab の表示、本人性、初回認証、転送 |
| HONOR | 30 秒間の Lab 広告、通知登録、最初の書き込み、接続開始の外側の項目と CRC | 本人性、初回の合意、Wi-Fi 接続 |

ボタンを押したときだけ選択中の診断を行い、コピーできる結果はメーカー、検査種別と固定コードのみ。
vivo の一度だけの返信と HONOR の広告は通常版には追加していない。
送受信の実験は以下の隔離環境で行う。

## 最初の接続を区間ごとに確認する

両方のコマンドに `MI_VERSIONS=1` を付け、[旧 2 版](xiaomi-lyra-route/versions.md)も比較した。旧版を置かない場合はこのオプションを省く。`VIVO_LARGE=1` を外すと PC Suite の 100 MiB 試験を省略できる。

[仮想端末の準備](virtual-union/oem.md)と [BLE 試験環境](virtual-union/handoff.md)が必要。MiShare.apk、MiConnect.apk、BKQ-HnNearby.apk と [iQOO の iqoo_connbase_3080.apk](vivo-srp.md) を検証用ディレクトリに置く。中国版 pcsuite.apk は Mac 版の updateApk、または `VIVO_APK_DIR` から読む。メーカーの APK は同梱しない。エミュレーターのポートを共用するので、上から 1 行ずつ実行する。

```sh
MI_PACKET=1 VIVO_LARGE=1 MI_VERSIONS=1 VIVO_MAC_CODEC=1 bash scripts/research/virtual-union/oem.sh 36 build/lightweight-13907 first-link
VIVO_LARGE=1 MI_VERSIONS=1 VIVO_MAC_CODEC=1 bash scripts/research/virtual-union/oem.sh 37 build/lightweight-13907 first-link
build/sandbox-venv/bin/python -B scripts/research/honor-dtcp-handoff.py
bash scripts/research/apple-radio/build.sh --honor-link
```

Mac 版 PC Suite 7.2.1 と Node.js を使った追加照合を省く場合は `VIVO_MAC_CODEC=1` を外す。
[HONOR の 100 MiB 再送試験](honor-dfile/README.md)を含める場合は、事前に試験用の Android ピアを
ビルドし `DFILE_PEERS=1 DFILE_FAULTS=1` を付ける。仮想端末は同時起動しない。

- **HONOR** は探索有効時だけ同一広告の候補を 1 回通知した。純正の応答側と合成の開始側で、試験用の鍵を使った乱数照合を通した後に [Wi-Fi の候補 76 バイト](honor-route.md)を確認し、[Mac 診断版 0.3 β](apple-radio/README.md) の判定を照合する。仮想環境では HMTP のネイティブ機能が使えず、`native_unavailable` と表示する。後段の別試験は、試験用通信路で標準ポートと変更後のポートの両方を使い、Mac 版 DFile で 13 バイトを保存する。
- **vivo / iQOO** は合成した接続要求と承認値を出発点に、仮想端末の ConnBase と PC Suite の処理を通し、Mac 内の模擬 HTTPS サーバーを経て [PC Suite 純正の受信処理](vivo-srp.md)に渡した。1 件 13 バイトと 5 件 561 バイトの両方で仮想端末の専用領域への保存、各ファイルの SHA-256、HTTP 200 と受領内容を確認した。別に純正 Mac 版の計算結果と仮想 Android の応答を照合した。実際のアカウント照合と承認画面は試験していない。
- **Xiaomi / Redmi** は探索サービスに対応付け済みの端末情報を使い、発見、更新、消失の各通知を照合した。Mac 5 機種の合成データで候補更新と媒体変更を確認した。別に MiShare の制御メッセージを仮想端末と交換し、両方向で 13 バイトを保存した。実機側が Mac の広告をこのサービスとして扱うかは未確認。

同じ ID の mDNS が後から届く場合、仮想 Android 16・17 の 3 版で、表示名が同じでも候補が参照する端末は更新された。[通常の共有画面から Lyra への経路](xiaomi-lyra-route/versions.md)では、送信タスク作成時に一覧の端末をコピーする。作成済みタスクは BLE の情報を保持し、一覧更新後の新しいタスクは LAN を選んだ。画面からの受け渡しは静的な命令照合と試験コードによる再現。実機では初回選択と、一覧が更新された後に選び直した場合を分けて記録する。

vivo の追加試験では、Mac 内の HTTPS で受けた TAR を ADB で隔離した仮想端末へ渡した。PC Suite の純正受信処理に 2 MiB まで渡して中断すると、両 OS とも失敗通知があり成功応答はなかった。新しいタスクで先頭から 100 MiB を再送し、保存後の SHA-256、HTTP 200、該当タスクの受領結果を確認した。Android 16 と 17 のどちらも、中断後の試験用保存先に対象ファイルは残っていなかった。

[MiShare 3 版の静的比較](xiaomi-lyra-route/versions.md)では、Apple 端末として認識された同じ候補について、BLE のみなら P2P、mDNS が加われば既存の LAN を選ぶ。4.0.7.global と 4.1.1 はどちらの経路も 10 秒、5.5.0 は P2P が 75 秒、LAN が 15 秒の接続待ちを設定する。これは接続を開く段階の設定であり、ファイルの転送途中に発生する時間切れとは区別する。

### 純正処理との追加照合

- [vivo の候補と逆方向の ZIP](vivo-pc-guest.md)では、アカウントが空の合成応答から、純正の発見通知と候補キャッシュへの登録を確認した。別試験で、純正 ZIP のラベルが絶対パスだったため Mac の受信処理が停止した。PC 共有専用に既知の Android 保存領域から承認済みの名前とサイズを照合して保存する処理を追加した。Android 16・17 の両方が出力した 100 MiB と空ファイルで、2 MiB での中断、拒否、受信とハッシュ一致、成功通知を確認した。通常の ZIP の絶対パス拒否は維持した。
- [MiShare の純正 Packet](xiaomi-lyra-route/packet.md)を 3 件の往復試験にも接続した。別途、仮想 Android 16・17 の端末内で 100 MiB のうち 32 MiB で破棄し、新しい Packet で先頭から再試行した。純正処理が読み出した内容を試験コードが保存し、再読込した。送信用 Packet の `asFile` と `asOutput` は 1 秒間の観測で出力がなく、純正受信側の保存は未確認。
- [HONOR の DTCP と DFile の連携](honor-dfile/README.md)では、制御の両端は Mac 内、データの一方は仮想 Android 17 で動かした。13 バイトは双方向で通過し、100 MiB は Android → Mac の再送が成功した。逆方向は制御あり・なし各 2 回とも ACK 待ちで停止し、受信側で転送中の ACK を送っていないことを記録した。制御と連携した場合、完了通知の欠落や切断時にファイルを公開しないことを確認した。Mac 内だけの 100 MiB は成功した。

## Mac 内の試験を再実行する

リポジトリのルートから 1 行ずつ実行する。HONOR については [署名済みアプリの版の条件](honor-dfile/README.md) がある。Android 側の試験には、別途 [オフライン仮想端末と照合済み APK](virtual-union/oem.md) を使う。

```sh
build/sandbox-venv/bin/python -B scripts/research/honor-dfile/trial.py
build/sandbox-venv/bin/python -B scripts/research/vivo_large_transfer.py
build/sandbox-venv/bin/python -B scripts/research/xiaomi-lyra-route/xiaomi_transfer.py --large-retry
```

- HONOR は Mac 内で受信拒否、期待ハッシュ不一致、一覧受領後の送信プロセス停止を検出し、受信先にファイルがないことを確認した。再送では 100 MiB と 13 バイトの 2 件を保存した。別途、仮想 Android 内で鍵が不一致の場合の明示的な受信失敗を確認した。
- vivo は両方向で拒否時に本体を送らず、約 2 MiB で HTTPS 接続を切った。新しいタスクで再送し、受信データの SHA-256 が一致した。
- Xiaomi は両方向で 32 MiB でストリームを中断し、一時ファイルを破棄した。新しい要求で再送し、保存後の SHA-256 が一致した。拒否は単体試験で検証した。

再送は毎回別の要求で先頭から行った。自動再開や大学 Wi-Fi 上の経過時間はこの試験で評価できない。実機ではまず 13 バイトの試験ファイルで、共有先への表示、接続、承認、送信完了、受信後の内容のどこまで進んだかを各方向で記録する。

## 複数ファイルとフォルダ

[共通の試験データ](batch_fixture.py)は日本語名、簡体字中国語名、階層付き ZIP の 3 件。計 559 バイトで、ZIP の中には 2 言語のパス、空ディレクトリ、0 バイトのファイルを含めた。フォルダは現行仕様に合わせて事前に ZIP 化した。未圧縮フォルダを直接送信する機能は追加していない。

| 試験 | 照合した範囲 |
| --- | --- |
| OPPO 系 | [本体の送信処理とローカル TLS 受信役](../../tests/test_send_integration.py)で 3 件の名前、サイズ、内容を確認 |
| HONOR | Mac 内で純正 DFile を使う 2 プロセス間で 3 件を転送。保存後の SHA-256 と隔離属性を照合 |
| vivo | Mac で TAR 内の 3 件を確認。仮想 Android では別の 5 件を純正処理で保存 |
| Xiaomi | 仮想 Android の MiShare 3 版で 3 件の送信要求と ZIP だけの要求を往復。5.5.0 の制御処理と[試験用中継](xiaomi-lyra-route/offline-transfer.md)で 3 件を両方向に保存して再読込し、順序変更、欠落、重複、破損、古い通知を検査。承認とファイルの配送・保存は試験側で再現 |

[共通試験](../../tests/test_vendor_batch.py)と [MiShare の比較](xiaomi-lyra-route/versions.md)を参照。ファイル一覧の解析だけでは、実際にファイルが届くかは分からない。

## 低速と途中停止の追加試験

```sh
build/sandbox-venv/bin/python -B scripts/research/slow_lan.py
build/sandbox-venv/bin/python -B scripts/research/vivo_large_transfer.py --paced
build/sandbox-venv/bin/python -B scripts/research/xiaomi-lyra-route/xiaomi_transfer.py --paced
DFILE_FAULTS=1 DFILE_JITTER=1 DFILE_COMPARE=1 bash scripts/research/virtual-union/oem.sh 37 build/lightweight-13907 dfile
DFILE_FAULTS=1 DFILE_JITTER=1 DFILE_COMPARE=slow bash scripts/research/virtual-union/oem.sh 37 build/lightweight-13907 dfile
```

- OPPO 系では Bluetooth の相手だけを模擬し、本体の送信処理からループバックの TLS クライアントに 100,000,000 バイトの合成ファイルを送った。受信側を 240 KiB/s に制限し、25、50、75 MB 経過時に順に 3、11、4 秒の休止を加えた。本体の進捗停止判定は 120 秒のまま。425.7 秒で完了応答を確認し、ファイル内容も全バイト一致した。大学 Wi-Fi の無線品質やネットワーク機器の設定は再現していない。
- vivo と Xiaomi は 100 MiB の途中で切断し、次の要求では最大 4 MiB/s に制限した。再送の 25、50、75 MiB でそれぞれ 350、1,250、650 ms 休止した。vivo は Mac 内の HTTPS 上で両方向に再送し、保存 / 展開後の照合に成功した。Xiaomi は Python の模擬データ列を両方向で保存し SHA-256 を確認した。
- [HONOR の中継条件の比較](honor-dfile/README.md)では、100 MiB の再送中に 350、150、500、250 ms の保留を予定した。12 月 16 日には、試験用の中継が 32 個ごとに 1,400 µs 待つ条件で仮想 Android 17 → Mac は完了し、Mac → 仮想 Android 17 は 2 回とも途中で停止した。700 µs では両方向で保存後の SHA-256 が一致した。17 日には 1,400 µs と 700 µs を交互に試し、Mac → 仮想 Android 17 は 4 回とも完了した。中継間隔だけで成否は決まらない。
- さらに遅い条件を含む `DFILE_COMPARE=slow` では、同じエラー通知 `events=82` が出た 2 件を Mac の送信側の記録で区別した。2,800 µs では 73,327 ブロック中 65,705 ブロックを送信後にデータの受領確認待ちで停止した。3,500 µs では全ブロックを送信後、受信側からの完了通知が期限に間に合わなかった。前後の対照 3 件は保存後の SHA-256 が一致した。この試験は転送失敗を検出すると非ゼロで終了する。受信側は公開 T2Stack の試験ビルドで、HONOR 実機での発生条件と 16 日の失敗理由は確定していない。
