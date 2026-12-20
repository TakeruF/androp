# Xiaomi・Redmi の通常 Wi-Fi 広告と Mac の WLAN 選択

2026-12-19 JST。**現行の [anDrop の候補判定](../../../Sources/lyra_discovery.py)は、通常の Wi-Fi 広告で `MediumType=128` と `256` の両方を受け付ける。** K90 の主 Wi-Fi が 256 を広告し得る経路を §1 で確認した。純正 Mac アプリが通常共有で要求する WLAN グループは 128 のまま（§2）。相手の TXT 値をそのまま接続 API に渡す根拠はない。

## beta.2 当時と現行の違い

[K90 の前回調査](k90-discovery.md)では広告の許可集合に 256 があったが、通常の主回線で使う条件と Mac の選択経路を確定できなかった。[当時の判定記録](../xiaomi-apple-mdns.md)と旧試験 `test_picker_snapshot` では、beta.2（14031）の候補は十進 128 のみで、ポートは 1024 以上。256 と 4660 を含む完全な合成応答でも `share_service` にとどまった。過去 4 回の集計で `share_wlan` が 0 件だったことから、実際の広告が 256 だったか、ポートが欠けていたかは特定できない。

現行は有効な応答の同じ TXT 内に、一意の十進 128 または 256、AppData の共有 bitmap の `0x80`、一意の型 `0x0a` の bit 0 と **1024〜65534** のポートを求める。先頭ゼロと末尾 NUL 1 個は許す。下限は anDrop 独自で、65535 は両 SDK の WLAN アドレス検査でも除外される（§4）。型 `0x25` のデータは省略でき、単独では共有 bit の代わりにならない。

ここで検証するのは未認証の候補まで。送信元 UDP 5353 と同一リンクの確認、有効期間の制限は呼び出し側の前提。正規の利用者確認・相互認証が必要で、共有画面での表示、到達性、認証、双方向の転送は実機未確認。

## 標本と読み方

A は `build/k90-ota/mi_connect_service.apk` 6.0.456.10 の `classes.dex` と arm64 `libmicontinuity.so`。H・E・M は [Mac 4.0.0 (524)](../xiaomi-apple-path.md) の HyperConnectSDK、miexpress、micontinuity_sdk。スクリプトでこの 5 本の SHA-256 を完全照合する。以下は DEX 先頭からのバイト位置またはロード前の arm64 仮想アドレス。関数の対応とデータフローは静的読解。試験は指定箇所の命令・表・分岐先と限定した合成モデルを照合する。純正バイナリは実行しない。

## 1. 256 は副回線専用か

**主回線だけで 256 が登録される経路がある。** MiShare 側の受信待ちでサービス `00270525` の通常 mDNS 広告が有効であることは別の前提。探索マスクの 4 と接続グループの 128 はこの表のキーとは別。

1. A の `NetworkMonitor.startMonitoringInner`（DEX `0x33825e–0x338288`）は Wi-Fi 有効時に 256 を enable に加え、`buildWifiLan1Detail` が非 null の場合だけ同じ 256 を connect に加える。`NetworkHelper.getWifiIpAddress`（`0x33d71c`）→ `getWlanNetworkDetailInfo`（`0x33d412–0x33d488`）は **wlan0** の IPv4 を探す。`buildWifiLan1Detail`（`0x335f78–0x336062`）は空と `0.0.0.0` を除外し、取得できたインターフェース名などを格納する。接続通知（`0x337c72–0x337c9e`）にも同じ経路がある。更新時（`0x3371b0–0x3371f0`）は詳細が null なら connect から外す。有効スイッチだけでは足りない。
2. 独立した `NetworkMonitor$4.onCapabilitiesChanged`（`0x334df4–0x334e92`）では transport 1、capability 6 なし、名前が非 null で `p2p` を含まず、IP 非 null の経路を追った。後続のラムダは `WifiInfo.isPrimary()` の取得成功時、真なら 256、偽なら 512（`0x334a3e–0x334a5c`、`0x334b18–0x334b48`）。WifiInfo が null の分岐は名前と `wlan0` の一致を使う（`0x334afa`）。名前・IP を設定し `x` → `addConnectNetworkInterface`（`0x334bc6–0x334c4e`、`0x336860`）。例外時には周波数等の別分岐があり、全経路を名前だけで分類できない。
3. `addConnectNetworkInterface` は connected を真にし、整数キーで `sInterfacesConnectDetail` に put（`0x336e48–0x336e7e`）。`getConnectNetworkInterfaceList` はその表を返す（`0x336714`）。初回通知だけに依存せず、広告側の読み直しを追った。A の `UpdateNetworkAddress`（`0x577268–0x57727c`）→ 仮想表 `0x7ea6f8+0x68` の `SystemEnvMonitorImpl::GetConnectNetworkInterfaceList`（`0x515924`）→ `0x7eaba8+0x68` の Android 実装（`0x519e00`）。JNI の Java 表キーは `intValue`（`0x790bc4`）で読み、`0x51a520–0x51a638` でノード +0x20 に保存する。
4. `0x5772d0–0x577320` は connected と `0x7ca9d0 → 0x7125d0` の許可集合を検査し、名前で引く表に元の整数を格納。`OnAddPrivateTxt`（`0x54a078–0x54a0bc`）はその名前にヒットした場合に十進化する。したがってこの経路では主回線の 256 が `MediumType=256` になり得る。副回線の 512 はここで落ちる。名前不一致や未接続からは 256 の送出を導けない。

## 2. Mac は相手の 256 をどう使うか

| 段階 | 確認した値と根拠 |
| --- | --- |
| 通常共有の要求 | H `beginTransfer` の非ネットワーク由来で探索 bit 2 が立つ分岐（`0x949638, 0x949674, 0x949664`）→ `createWifiChannel`。定数 `0xbd9530` の先頭 4 語は `128,48,0,0`。先頭 16 バイトを SP+0xb0 に置き、`deviceId` から作った文字列を x2、オプションを x4、仮想表 +0x20 で呼ぶ（`0x949f4c–0x949f7c`、`0x94a008–0x94a088`）。 |
| API 境界 | E `ExpressChannelManagerImpl::CreateChannel` の文字列版（`0x8dbc8 → 0x1a870`）が先頭 16 バイトをコピーして M に渡す（`0x1a954–0x1a958`、`0x1ab3c–0x1ab98`）。M の第 2 仮想表 `0x9cc828 → 0x38040 → 0x37f14` も端末 ID 版。`AssembleClientChannelOptions`（`0x3cbd0`）、`RtmChannelManagerStub`（`0x8f9a8`）、`ToNtbsClientChannelOptions`（`0x87a00`）から `ToConnectionMediumType`（`0xa6e5c–0xa6e9c`）へ。**32 より大きい入力では 128 と 262144 を通し、256 の直接指定は 0**。 |
| 自分の Wi-Fi | M `NetworkMonitorDarwin::NotifyNetworkStatusChanged`（`0x50b960–0x50b9b0`、`0x50bd50`）は Wi-Fi（種別 1、`0x50cb2c`）を新たに割り当てる分岐で既存の 256 がなければ 256、あれば 512。`GetConnectNetworkInterfaceList`（`0x50a5ec–0x50a64c`）→ `DiscoveryPlatformMdns::Init`（`0x10e22c–0x10e378`）は接続中の 256 を許し 512 を除く。 |
| 受けた TXT | M `MdnsUtils::ToDeviceInfo`（`0x4c872c–0x4c8744`）が相手値を +0x64 に格納。`OnMdnsQuery` は名前で引いた自分の値を +0x60 に入れる（`0x4c8f60–0x4c9018`）。`OnDeviceFound` の最初の検査と無効マスク照合は自分側（`0x10e93c`、`0x10e9e8`、`0x10ea2c`、`0x10ed5c`）。両方を個別に `GetValidConnMediumType` に通す（`0x10e9c8–0x10e9d8`）。表 `0x899a5c` は 128、256、512 をいずれも保持する。 |
| 媒体の組と接続先 | M `ParseAdvertisingData`（`0x10abb4–0x10abb8`）で入力 +4,+8 を解析結果 +8,+12 にコピー。順序は **自分、相手**。`GetConnectionLinkAddr`（`0xfc03c–0xfc044`）がリンクの先頭に書くのは +8 の自分側。グループ 128 なら相手 IP とポートをリンク +8,+0x30 に写す（`0xfc144–0xfc15c`）。`SyncToDeviceManager` は媒体の組とリンクを別引数にする（`0xf8298–0xf82cc`）。A も `0x59eb38–0x59eb78`、`0x59d9b8–0x59d9c4`、`0x598660–0x5986e8` が対応する。 |

### 通常共有の 128 はネットワークカードも固定するか

**確認した通常共有の呼び出しでは固定しない。** 媒体の先頭語とカード指定の追加オプションは別の引数領域にある。後者を 128 にする処理は、以下の経路に見当たらない。

1. H `createWifiChannel` はオプション先頭を SP+0xb0 とし、+0x30 の配列の begin/end をともにゼロにする（`0x949f14`、`0x949f34–0x949f48`）。E は空の配列を引き継ぐ（`0x1a988–0x1a998`）。`0x1a9c4` の追加処理は先頭語が 32 の場合だけ。M `AssembleClientChannelOptions` は配列をコピーしてキー 10000 を追加（`0x3cc04–0x3cc14`、`0x3cd20–0x3cd28`）。`ToNtbsChannelOptionalValues` でこのキーは型 7 となる（`0x87b50–0x87b5c`、`0x87c5c`、`0x8801c–0x88024`）。
2. M `ChannelClientHandler::CreateChannel` が別途作る表の挿入キーは 8、9、10、11（`0x3b3380`、`0x3b3498`、`0x3b3608`、`0x3b375c`）。`AssembleClientConnectionOptions` は先頭の媒体をコピーし、+0x28 のオプション表に別表の要素を追加する（`0x3b37e8`、`0x3b47e4–0x3b481c`、`0x3b4880–0x3b4900`）。`0x3b3b54–0x3b3b64` の x5 → 仮想表 `0x9dd748+0x18` の `ConnectionManagerWrapper::RequestConnection` → `0x127bd0–0x127bdc` の x4 → `ConnectionManager::RequestConnection` が +0x28 の表を論理接続用の +0x48 へコピーする（`0x11b044–0x11b0ac`）。
3. 非同期の呼び出し（`0x1221b4–0x1221d0`、仮想表 `0x9df178+0x50 → 0x144110`）から `LogiConnManager` の表コピー（`0x1445e8–0x1445f4`）、`LogiConnClient` の `SetOptionalValues`（`0x12d924–0x12d92c`）、`DoPrepareRequest` の `GetOptionalValues` → 入力 +0x48（`0x1323a0–0x132440`）をたどれる。`0x132670–0x132688` でコントローラーを選んで呼び出す。端末 ID 版では +0x48 から作業領域 +0x88 に表をコピー（`0x194ea8`、`0x194f0c–0x194f24`）。
4. `GetNetcardMediumType`（`0x195bcc–0x195bd4` → `0x1a78d8–0x1a7914`、`0x1a79a4–0x1a79cc`）はこの +0x88 の表から **キー 0、型 3、値あり** の場合だけカード指定を読む。欠落時は 0。`0x196188` は 0 ならペアとの比較を飛ばす。通常呼び出しで確認した追加キーのいずれも 0 ではない。他の呼び出し元や動的な追加指定まで排除するものではない。

### 選択の反証と要求までの追跡

- グループ 128 の判定（M `0x4f4f24`、A `0x712680`）だけでは 512 も通るため、広告の採用条件には使えない。M の WLAN コントローラーはキー 128 で登録（`0x1920c8–0x19212c`）。端末 ID があり明示リンクが空の分岐は `RequestByUserAndDeviceId`（`0x1949d4–0x194a30`、`0x194e4c`）。この経路で、仮想表 `0x9e5618` の +0xc0、+0xd0、+0x48 が順に採点、収集、選択を呼ぶ。途中の制限で終了する場合もある。
- `DeviceManagerImpl::AddDeviceInfo` が組をノード +0x1c、リンクを +0x24 に格納（`0x1e0738–0x1e07a0`）。`GetLinksAddr`（`0x1e337c`）→ `CollectDeviceLinkAddress`（`0x198498–0x19853c`）はリンクの妥当性を検査し、組の下位 32 bit、すなわち**自分側**でスコア表を引く。WLAN の新規作成側は自分 256 が 97、自分 128 が 95（`0x19e77c–0x19e7bc`、表 `0x865720`）。相手 256 が 128 より優先されるという解釈は誤り。
- `JudgeForReuseOrCreateByDeviceId`（`0x195bd0`、`0x196158–0x196244`、`0x1962f0–0x196300`）では、ネットワークカード指定があれば媒体の組のどちらかとの一致も必要。指定なし、他の検査通過、自分 256、比較先 96 なら相手 128・256 とも新規作成側の 97 が勝つ。同点 97 では置換しない。カード 128 指定なら組 (256,128) は通り、(256,256) は通らない。**常に交換可能とはいえない。**
- 新規作成時は `RequestConnectPhysServer`（`0x131e2c`、`0x131fa8–0x131fc8`、`0x131ec4`）→ `RequestLogiConnOnPhys`（`0x14b760–0x14b774`、`0x14b914`）→ `ConnectPhysConnServer`（`0x14bf00–0x14bf4c`）。物理要求の媒体は選ばれたリンク先頭の値。`PhysConnUtils::IsValid`（`0x1d2828`）はこの値の一致も要求し、`IsForbiddenMediumType`（`0x1d6284`）は 512 を除外する。`GetClientConnectionMediumInfo`（`0x1d36b0`、`0x1d3b18–0x1d3c44`）は自分 128 なら相手 IP からローカル IP を求め、自分 256 ならローカル表で 256 を引く。相手 TXT が 256 でもアプリからの要求は 128、物理要求は自分の回線次第となる。

## 3. いつ kcp_port が非ゼロになるか

1. **受信待ちとサーバー準備は別。** A `ConnectionManager::StartConnectionServer` はグループ化（`0x5ae2e4`）。`LogiConnServer::StartConnectionServer`（`0x5d1058`）の `0x5d116c` からの判定で、バックグラウンド利用者状態（`0x5162ec`）なら開始対象は 0。WLAN は `0x5d15bc` の追加判定と `IsNetworkingEnabled(128)`（`0x5f5040–0x5f50a4`、`0x51637c`）を通る必要がある。対象 0 なら `0x5d1238` の環境未成立側。対象ありでもサーバー状態を見て `StartServerInner` を呼ぶ（`0x5d1174–0x5d1188`）。追加判定の全フラグの意味、MiShare の広告開始とサーバー開始が同期する保証は未確認。
2. **最初の 0 はローカルの bind 要求。** A `PhysConnServer::StartServer` 内の `GetServerConnectionMediumInfo`（`0x5f7730–0x5f775c`、`0x5f787c–0x5f7898`、`0x5f7b48 → 0x5f7e18 → 0x7c6ba0`）は WLAN グループ 128 で `::` とポート 0 を渡す。`0x638354 → 0x7bab18` が transport 4（表 `0x807a78` の kcp）、`0x6381b8` がポートを格納。M も `0x1bf4c0–0x1bf53c`、`0x1d3114 → 0x1d364c`、`0x23f960` で同形。バインド対象の表現から IPv4/IPv6 の到達性は決められない。
3. A `CreateMptServer → CreateSocket`（`0x63d718 → 0x641670`）と M（`0x70240 → 0x724d8`）で、`AsyncKcpSocket::CreateServer` は要求 0 かつプロセス内の前回ローカルポートが非ゼロなら、まずその値をコピーして bind。失敗時は元の引数で再試行する。通常 bind が成功するとローカルアドレスから得たポートを保持する（A `0x641744–0x6417ec`、M `0x76534–0x76584`、`0x76638–0x76700`）。これは**自分の待受ポート**の再利用。相手ポートの補完には使えない。
4. 成功時のローカルアドレスをサーバー +0xb0 に保存（A `0x641860–0x641878`、M `0x72514–0x72520`）。M `OnCreateServerSuccess`（`0x71844 → 0x70e90`）は transport 4 の `TransAddr` へ変換（`0x70f38–0x70f90`、`0x758f0`）。A `PhysConnTransAgent::OnCreateServer`（`0x608234–0x608244`）は対象あり・結果 +8 が 0 の成功側で返却アドレスをコピー（`0x608310–0x608358`）。`0x60dcd8 → 0x7b6374` から成功通知に渡す。失敗通知を成功とみなさない。
5. A `PhysConnServer::OnConnTransServerCreated` はサーバー ID が引け、通知の transport が 4、サーバー側の**グループ**が 128 のときだけ通知 +0x40 の uint16 をローカル台帳の番号 101 に書く（`0x6056a0–0x6056fc`）。実際の戻りポートが非ゼロならここで非ゼロになり得る。明示的な非ゼロ検査はない。破棄通知は同じ組なら 0 を書く（`0x605a5c–0x605a9c`）。M は `0x1c2448–0x1c2478` と `0x1c2bf0–0x1c2c1c`、通知のポートは +0x28。ここで比較する 128 を TXT の 256 と混同しない。
6. A `LocalLedger` の数値設定（`0x7165b0`）→ 101 の getter/setter（`0x716978/0x716980`）→ 書き込み成功時に登録先へ通知（`0x716854–0x716890`）。`AdvertisingManager` は初期化時と `OnLocalInfoChanged` で 101 を再読し、成功時に広告設定 1006 を更新（`0x56b458–0x56b4b0`、`0x56f968–0x56f9ec`、M `0xc24b4–0xc250c`、`0xc763c–0xc7694`）。A 分岐表 `0x209956` の index 5 → `0x5723a4`、書き先 `0x84149c`。次の広告生成（`0x578d78 → 0x7cda88 → 0x572bec`）で 0 は省略、非ゼロは `0a 03 01 hi lo`。通知遅延や再生成の時刻は不明。

## 4. ポートが欠けていたら

- 通常広告ごとに受信構造体のポートを 0 で初期化する（A `0x591614`、M `0xf7818`）。型 10 の分岐は A `0x59d5ec → 0x59e4bc`、M `0x10b2b0 → 0x10d69c`。値長 0 はエラー、bit 0 がなければ書き込みなし、bit 0 があり長さ 3 未満はエラー。長さ 3 以上なら続く 2 バイトをビッグエンディアンで読む。解析エラーが広告全体に及ぶかは別問題。
- リンク +0x30 には A の +0xa0、M の +0x80 からコピーする。M の同一媒体ペアの更新は IP とポートも比較（`0x1e04fc`、`0x1e68ac–0x1e68c4`）。異なると 0x4f0 バイトのリンク単位で置換（`0x1e0c24–0x1e0c30`）。この経路で旧ポートだけを残す処理は見つからない。
- A `0x5ecdc4 → 0x6134c8`、M `0x1984ec → 0x1f2128` の WLAN 検査は IP 先頭が非 NUL かつ `uint32(uint16(port) - 1) < 0xfffe`。有効域は 1〜65534。さらに送信先組み立てでもポート 0 を除外（A `0x5fd0bc–0x5fd0f8`、M `0x1d3c08–0x1d3c44`）。M は他に有効なリンクや明示指定もなく未設定のエラー欄なら `0x3aa3` を格納（`0x19876c–0x19878c`）。既存接続の再利用や別の完全なリンクがある場合の挙動までは一般化しない。

## 合成応答での再検証

beta.2 欄は旧試験の記録で、旧バイナリは今回実行していない。旧試験を現行コードで動かすと、媒体 128・ポート 65535 で最初の不一致を再現できた。現行欄は[調査用試験](wlan_variants.py)で合成 mDNS 応答を `classify_lyra_mdns(payload, detailed=True, picker=True)` と `lyra_wlan_candidate(payload)` に渡した結果。表では共有 bit と非空の型 `0x25` を含めた。通常の詳細分類（`picker=False`）ではいずれも `share_service`。

| MediumType | 広告ポート | beta.2 の候補 | 現行の分類 | 現行の候補 |
| --- | --- | --- | --- | --- |
| 128 | 1024、4660、65534 | あり | `share_wlan` | 広告どおり |
| 256 | 1024、4660、65534 | なし | `share_wlan` | 広告どおり |
| 128 | 65535 | あり | `share_service` | なし |
| 256 | 65535 | なし | `share_service` | なし |
| 128、256 | 欄なし、明示的な 0、1、1023 | なし | `share_service` | なし |
| 512 | 4660 | なし | `share_service` | なし |

- **欠落と範囲外**　接続欄なし、または bit 0 が立たない場合は媒体別の `lan_lyra_share_128_port_missing` または `lan_lyra_share_256_port_missing`。明示的な 0 や 65535 は `lan_lyra_port_invalid`。256 の有効なポートは `lan_lyra_share_256_port_valid` で区別できる。これらは診断情報で、接続許可を示さない。
- **補完しない**　共有 bit とポートを別 TXT に分けると、順序を変えても候補は得られない。別サービスや SRV からも補わない。共有のみ → ポートのみ → 完全な広告 → 共有のみの順で別々に入力すると、候補が返るのは 3 回目だけ。
- **分類と候補は別**　同じインスタンスで 128 と 256 が混在したり、ポートが食い違ったりすると、個々の TXT が完全でも応答の分類は `share_wlan`、候補はなし。同じ TXT の複製なら短い TTL を採用する。媒体キーや接続欄の重複、途中で切れた応答、TTL 0 も新規候補にしない。

## 再現手順

リポジトリ直下で実行する。1 行目は合成試験だけで完結し、一時フォルダや SDK 標本を使わない。2 行目は同じ合成試験に §1〜4 の静的照合を加える。標本ファイルがない場合は静的照合のみスキップし、SHA-256 の不一致はエラーとする。通信やアプリの起動は行わない。

```sh
.venv/bin/python -B scripts/research/xiaomi-lyra-route/wlan_variants.py SyntheticChecks
.venv/bin/python -B scripts/research/xiaomi-lyra-route/wlan_variants.py
.venv/bin/python -B -m unittest discover -s tests -p 'test_lyra_discovery.py'
.venv/bin/python -B -m unittest discover -s tests -p 'test_lyra_apple.py'
.venv/bin/python -B -m unittest discover -s tests -p 'test_lyra_wlan.py' -k LyraWLANTests
```

今回の結果は調査 19 件（合成 9 件、静的照合 10 件）、既存 14 件・10 件・20 件がすべて通過。両 SDK の比較命令から減算値と上限を読み、各 65,536 値を照合した。現行 anDrop のポート試験は表の境界値と代表値を使った。
