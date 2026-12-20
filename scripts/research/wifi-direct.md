# Wi-Fi Direct の接続条件と OnePlus・realme の再検証

[続報　メーカー公式 Mac アプリの共有経路](mac-share.md)

2026-12-14 JST。対象は [前回の標本](union-apk-evidence.json)から MiShare、VivoShare 2 版、HnNearby、OShare と、[今回追加した OShare 2 版](oshare-apk-evidence.json)。Android 端末の標準共有に対する新規の実機試験は行っていない。APK は実行せず、公開ファームウェアの一部を使った。ファイルの所在、版、SHA-256、証明書と DEX の一致は機種全体の互換性を保証しない。

## 優先して検証できる 2 社

[OnePlus OP595DL1](https://github.com/Klozz/oneplus_op595dl1_dump/blob/26ebc27d6362c13cfbb43468103c07a874c27cff/my_stock/priv-app/OShare/OShare.apk) の `com.oneplus.oshare` 16.8.46 と [realme RE6472L1](https://gitlab.com/Van-Firmware-Dumps/realme/RE6472L1_83832/-/blob/d098de53e26b76a7d9e0de875ba10d830962ec50/my_stock/priv-app/OShare/OShare.apk) の `com.coloros.oshare` 16.4.81 を取得。両ファイルとも Git の blob ID と照合し、Android SDK の apksigner で署名を検証した。証明書の SHA-256 は Find X9 Pro の OShare 17.2.36 の API 24〜36 用署名と一致。JADX 1.5.7 での復元エラーは順に 44、24 件。以下は各版の sources 以下の位置。

| 段階 | OnePlus 16.8.46 | realme 16.4.81 |
| --- | --- | --- |
| スマホが受信役を広告 | `fb/w:165`、`w7/b:94–111`、`x7/b:250–280,438` で OnePlus の場合は `8181`、形式 11。`x7/d0` のブランドビットは OPPO と共通の 8 | `z9/s:403`、`i7/b:70–87`、`j7/a:225–255,320`、`j7/q:82–86` で通常 `3333`、形式 8、realme ビット 16。NFC 時の `8182` は別 |
| Mac からの通信を受ける | `w7/c`、`x7/v:1266,1403,2204–2229` で `9999` 内に `9897` 読取・`9896` 書込・`9898` 通知 | `i7/c`、`j7/o:988,1143,1823–1846` に同じ組合せ |
| Mac からの LAN 提案 | `x7/v:989–1026,1848–1862,2441`、`connection/softap/a:282–294,333–340`、`f9/g:369` | `j7/o:555–582,861–875,1561`、`connection/softap/a:220–233,255–262`、`c8/g:348` |
| 速度測定の送信と返信 | `f9/n:818`、`f9/u:75` | `c8/n:575`、`c8/u:71` |
| スマホが Mac を探す | `x7/o:102,274,425–463` が `8881` とローカル名を処理 | `j7/i:89,270,380–408` に同じ形式 |

両版とも、通常の Apple 向け経路で Wi-Fi の IPv4 が非ゼロなら返信に `wlan` を加える。その後、Mac が渡す IP とポートから接続を試す。`wlan_accept` が成立するかは実機とネットワークに依存する。anDrop の `device_name,random_code,number,type` を扱う旧形式の受信処理も両方にある。端末の設定や OS でこの経路自体が有効になるかは未確認。

逆方向は [main.swift](../../Sources/main.swift) の `8881`、6 文字の ID、`B`、表示名という構成が両版の読取位置と一致する。ローカル名が 8 文字未満なら両方とも無視する。Mac の広告が実際に端末に届くか、一覧に出るか、転送が完了するかは別の確認事項。

## 変更前の入力試験

[再現スクリプト](oshare_route_replay.py)は合成データを [Engine.discovered](../../Sources/engine.py) に渡す。無線接続なし。同じ 12 桁の仮 ID を異なる 2 アドレスから続けて提示し、候補数とブランドを確認した。形式 5 組、追加フラグ 3 通り、役割 3 通りの計 45 パターン。端末名は全て同じ中立の文字列。

| 受信可能な役割 r / sr | 変更前の送信候補数 | 結果 |
| --- | ---: | --- |
| OPPO 3333、形式 11 | 1 | OPPO |
| OnePlus 8181、形式 11 | 0 | OnePlus のヒントだけを保持 |
| realme 3333、形式 8 | 2 | 端末名のみ。アドレス変更時に重複 |
| realme 3333、形式 11 の対照 | 1 | realme |
| NFC 8182 の対照 | 0 | 対象外 |

送信専用 `s` は全条件で候補 0 件。変更前の [peer_metadata.py](../../Sources/peer_metadata.py) は形式 11 に限定してブランドと重複排除用 ID を返す。実機のアドレスが必ず変わるという意味ではない。OnePlus は `8181` 単独の広告を変更前のコードが候補に登録しない段階で止まる。`3333` と同じ扱いへ一括で変更すると、ブランド誤認や NFC 経路との混同の恐れがある。

~~~sh
build/sandbox-venv/bin/python scripts/research/oshare_route_replay.py
PYTHONPATH=tests build/sandbox-venv/bin/python -m unittest test_discovery test_peer_metadata
~~~

既存の検出・識別テスト 30 件が成功。上表は変更前の挙動を調べるための結果であり、重複や候補除外を維持すべき仕様として固定していない。

## 通常の Union 接続を追った結果

**Mac → スマホ** では、スマホが Mac をグループ所有者として認識し、接続成功を OS から受け取る必要がある。**スマホ → Mac** では、スマホ側がグループを作る。ここでは Mac が通常の Wi-Fi 端末として参加できる可能性がある。どちらの方向でも同一 LAN 上の IP を交換するだけでは下記のイベントは発生しない。

### Xiaomi

- Mi Share 5.5.0 の `p118v1/C1235c:605–623` で通常の組合せは GATT、P2P、MIOV_HTTP。`F1/f:300–301,345,546–571` は `DIRECT-` に続く英数字 2 文字とパスフレーズを確認し、条件に応じて SSID・周波数指定かデバイス指定で `WifiP2pManager.connect` に進む。`F1/f:471–490` は通常、グループ所有者のデバイスアドレスも照合する。`KEY_SUPPORT_2_0` が立つ場合は例外。
- `connectivity/ConnectivityService:2207` は接続後の `groupOwnerAddress` と BLE で渡されたポートを使用。`F1/k:107–130` で `192.168.49.1` は旧 API 用の値。Mac から常にこの IP を使う根拠はない。
- 逆方向は `F1/f:490–518` がグループに加わった端末を通知。`ConnectivityService:911–932,4273–4285` で BLE 状態の P2P アドレスと結び付ける。JADX 上で空に見える比較は DEX の `D0` のオフセット `003b–0042` で不一致時に次の候補へ移ると確認した。候補不明時にも別の通知があり、不一致だけで必ず失敗とは言えない。`3723,3757,3770–3795` に 10 秒の接続待ちと成功時の解除がある。
- **AP 経路の条件**　`P2pInfo:78` は `M=2` を表現できる。一方 `ConnectivityService:774–798` の PC 用 BLE 依頼で別途 `WifiApTaskInfo` とタスク ID を登録し、`2946–3006` がこれを参照する。`874–884` の通常 GATT 受信ではこのタスクを作らない。種別の値だけを変えて通常の LAN に移れる根拠はない。

### vivo / iQOO

- 海外 iQOO 試験版 `connect/wifip2p/WifiP2pService:1358–1389` は Ext、Q、Classic の 3 分岐。`s2/f:22–35` と `WifiP2pService:158,907` に P2P 設定と接続。`392–396` はグループ形成と参加側であることを確認し、`connect/ShareLinkService:177–198` にグループ所有者 IP を渡す。中国版 PD2224 の `WifiP2pService:279–283` はさらに所有者アドレスを照合。
- 送信側では両版ともグループのクライアント一覧が空なら接続成功を通知しない。海外版 `WifiP2pService:320–357,1312–1326` と `ConnectOptions.ACCEPT_TIME_OUT` に参加待ち 30 秒、参加側に 20 秒のタイマーがある。中国版 `WifiP2pService:233–243` にも一覧検査がある。これらは全転送の制限時間ではない。

### HONOR

HnNearby 16.0.0.21 の `channel/p2p/P2pChannelStateMachine:3154–3169,3435–3459` では参加側が空き状態を返すと接続中フラグを立て、所有者情報を待つ 5 秒のタイマーを開始。`1498,1679,3812` でタイマーの役割と解除を確認。状態読取だけでも一時的に次の判定に影響し得るので、診断で連続読取を避ける。`3185–3200` は AirLink 側の接続結果 `peerIp,selfIp,selfInterface,freq` と BLE 由来のポートを使う。5 秒は転送全体の期限ではない。

## macOS で残る実験

追試で [OPPO PLG110 が作ったグループに Mac が参加](virtual-p2p/device/README.md)し、通常の Wi-Fi 端末として 13 バイトの TCP 往復に成功した。以下は追試前の SDK 調査時点の記録。別途 [仮想 Android 間のグループ形成と Mac のファイル往復](virtual-union/handoff.md)でも検証した。

- [Android のグループ作成 API](https://developer.android.com/reference/android/net/wifi/p2p/WifiP2pManager) は通常の Wi-Fi 端末の参加も想定している。[AOSP の接続処理](https://android.googlesource.com/platform/packages/modules/Wifi/+/refs/heads/main/service/java/com/android/server/wifi/p2p/WifiP2pServiceImpl.java#5929) には既知の P2P 端末一覧に未登録でもアドレスがあればグループに加える分岐がある。各社の実機でも同じ通知が出るかは不明。
- macOS 27.2 SDK で [Core WLAN の接続 API](https://developer.apple.com/documentation/corewlan/cwinterface/associate%28to%3Apassword%3A%29)、SSID 指定スキャン、サービスを指定した DHCP 情報の取得を Swift で型検査した。DHCP は `SystemConfiguration/SCDynamicStoreCopyDHCPInfo.h` の追加が必要だった。検査コードは呼び出していない。Wi-Fi の切替や接続は行っていない。これらの API で Mac を Android 互換のグループ所有者にする方法は確認できなかった。
- スマホから Mac を発見するには、[Core Bluetooth で指定できる広告キー](https://developer.apple.com/documentation/corebluetooth/cbperipheralmanager/startadvertising%28_%3A%29) に制約がある。グループへの参加が可能でもこの課題が残る。Android 側にテスト用のグループを作る場合は、まず通常クライアントの参加通知と接続先を確認し、標準共有の発見・接続試験と分ける。

## 判断

## 13906 の実装と検証

[エンジン](../../Sources/engine.py) に 8181 の受信役と realme 形式 8 の識別を追加。上記 45 パターンを再実行すると、受信可能な 4 系統は各 1 候補にまとまり、送信専用と NFC は全て 0 件。OnePlus は 8181 のサービス UUID とデータ、3334 の名前、形式 11 の有効な受信識別子とフラグがそろう場合に限定する。同一観測に別形式が含まれる場合は 8181 の新規経路を作らない。realme は 3333 の既存経路を使い、形式 8 で realme ビットが有効な場合だけ形式専用の ID を付ける。

選択後は両者とも 9999 の同一サービス内で 9897 の読取、9896 の書込、9898 の通知を確認。GATT が一致しない場合や状態が不正な場合にメタデータやキャンセルを書き込まない。LAN 承諾と接続元照合は既存の処理を維持した。[模擬 BLE とローカル TLS の試験](../../tests/test_send_integration.py) で承認・拒否、保存内容を確認した。スマホから Mac への 8881 は従来のまま。実機は両方向とも未確認。
