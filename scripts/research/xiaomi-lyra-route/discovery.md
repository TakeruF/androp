# Xiaomi・Redmi でアカウントを連携していない場合の端末発見

2026-12-16 JST。通常のファイル共有で MiShare の探索サービス `00270525` が有効であり、Mac の広告がそのサービスのものとして解析された場合、**アカウントの一致は最初の候補更新の必須条件ではない**。これは純正の探索設定、ネイティブコードの分岐、合成した端末情報の受け渡しから得た結果である。未ログイン端末の実画面、初回認証、転送の成功までは確認していない。

## どこを検証したか

| 区間 | 確認方法と結果 |
| --- | --- |
| MiShare → MiConnect の探索設定 | MiShare の公開 Builder に通常の指定を再現し、Parcel を MiConnect の公開 CREATOR で読み取った。LOW と HIGH の両方で通常設定の 3 つの制限は無効。同一アカウント限定を明示する対照条件も区別した |
| BLE と mDNS → サービス ID | BLE では MiConnect の純正スキャンレコード処理を実行。mDNS は Android の値オブジェクトと anDrop の受動診断で確認。純正 SDK のサービス対応付けは静的に確認した |
| サービスと媒体 → 候補に加える媒体 | Android と Mac の標本それぞれで arm64 命令の分岐先を読み取り、手作業で対応させた条件で 512 通りずつ照合した。ネイティブコードは実行しない |
| MiConnect → MiShare の端末情報 | 合成した DeviceInfo について MiConnect の公開 AIDL プロキシで発見・変更・消失を送出。同じプロセス内の試験用 Binder が受け、MiShare の公開 CREATOR で復号。旧形式と V2 の双方で実行した |
| DeviceInfo → 候補更新 | MiShare の一致判定を呼び出し、アプリのデータベースなどに依存する変換部分のみ試験側で補った。MiShare の判定・更新処理へ渡し、更新回数とチャネル選択を照合した |

[MiDiscovery.java](../virtual-union/codec/MiDiscovery.java) と [MiCandidate.java](../virtual-union/codec/MiCandidate.java) は隔離した API 36・37 で `mac_models_ble_mdns_change_aidl_1_2_account_wlan_p2p_both` まで通過した。MiConnect と MiShare のパッケージ内限定リスナーは呼び出さず、試験用 Binder で通知種別とフィールドを照合する。システムサービスへの登録、権限判定、接続、アカウント照会を行わない。v1 と V2 の選択は試験側で固定する。

## 調査根拠

対象は [MiShare 5.5.0](../xiaomi-union.md)、[MiConnect 6.0.456.10](../xiaomi-connect-dex.md)、[Mac 4.0.0 の micontinuity_sdk](../xiaomi-apple-path.md)。以下は Android の libmicontinuity.so と Mac の arm64 仮想アドレスである。

1. MiShare の `u1.v$d.g` が BLE、mDNS、BLE_APPLE を合わせた `0x20006` を返す。`u1.l.j` はデータ種別 NORMAL、頻度 LOW または HIGH、環境が整うまで待つ設定を指定する。`isSameAccount`、`isSameGroup`、`isSameNoGroup` はすべて false、距離設定は 0。MiConnect の `NetbusServiceImpl.startDiscoveryV2` は呼び出し元の権限確認後に nativeStartDiscovery へ渡す。実機でこの段階まで進めるかは別途確認が必要。
2. Mac の `DiscoveryProtocolMdns::ParseServiceData`（0x10da20–0x10da58）は型 0x25 のようなシステム型を、ローカルの ServiceIdCache に従って bitmap に加える。未登録の戻り値 0xff なら加えない。`DiscoveryDataNormal::GetServiceIds` がシステム bitmap を展開し（0xf90dc–0xf90e8）、登録済みのサービス ID を得られなければ飛ばす（0xf946c–0xf9480）。短縮型の照合は 0xf9224。従って [TXT のサービス手掛かり](../xiaomi-apple-mdns.md) 単独から、スマホ側で対応するアプリが有効だとは判定できない。
3. Android の `DiscoveryDataNormal::GetFoundServiceInfos`（関数名 0x19f3a0 参照、0x5953cc–0x5953ec）では、ローカルのアカウント値が非ゼロで一致する場合に比較結果を立てる。0x5954dc–0x595578 で、観測された媒体と登録された探索媒体に重なる項目を選ぶ。3 制限がすべて無効なら集計へ進む。有効な制限があれば、そのうち少なくとも 1 つに一致する場合だけ加算する。Mac の対応箇所は 0xfce94–0xfcf10 と 0xfcfe4–0xfd05c。Android の後続の距離判定は 0x5955e4 から 0x5956c0 を呼び、BLE 系を含まない場合と距離設定 0 の場合は通過する（0x595714–0x595730、0x59579c–0x5957b8）。
4. MiShare の `d2.i.L` はローカルも相手も null、空文字列、0000、異なるダミー値の各条件で false を返し、非ゼロの同じダミー値で true を返した。5 条件と 6 通りの媒体を旧形式・V2 の双方で組み合わせた。MacBook 種別 14 に対し、媒体 0 では更新なし、BLE_APPLE、BLE_APPLE と mDNS、mDNS、BLE、BLE と mDNS はすべて更新ありとなった。通常共有とホームからのアプリ共有には[後段のフィルターの違い](README.md)がある。

## 媒体の消失と接続経路の再判定

### mDNS は 3 種類の値を区別する

| 用途 | 合成例 | 純正 SDK による扱い |
| --- | --- | --- |
| 探索媒体 | mDNS の 4 | 受信した広告の探索ビットとして設定 |
| ローカルの受信インターフェース | WLAN の 128 | 有効な 8 値のいずれかか確認し、その広告 ID に対して無効な媒体とも照合 |
| 相手が TXT に含めた接続媒体 | `MediumType=128` | 数値に変換して、ローカルと別の欄に保持 |

初期のテストでは TXT の `MediumType` も 4 にしていた。Mac で WLAN を使う試験用の値を 128 に改めた。受信側が最初に 8 値を照合するのはローカルの媒体であり、TXT の 4 だけで失敗するという意味ではない。受動診断のテストにはキー検出用の値 4 も残してある。

- Mac の `MdnsAdvertising::OnAddPrivateTxt`（0x4c4f28–0x4c4f48）はインターフェースに対応する整数を文字列にして `MediumType=` を付加する。`MdnsUtils::ToDeviceInfo`（0x4c86d8–0x4c87cc）と Android の 0x54a740–0x54a7e0 は、`AppData`、`MediumType`、`CH`、`TS` の値をそれぞれ構造体の +0x48、+0x64、+0x88、+0x80 に格納する。合成 TXT の CH と TS は固定の試験値で、時刻やリンク状態の妥当性は扱っていない。
- Mac の `DiscoveryPlatformMdns::OnDeviceFound`（0x10e93c–0x10e9d8）と Android の 0x59eb38–0x59eb78 は +0x60 のローカル媒体を検査し、探索媒体を 4 とする。接続媒体は +0x60 と +0x64 から別々に変換する。Mac の比較定数表 0x855f00 と Android の比較命令 0x7125d8–0x712614 を機械的に照合し、32、64、128、256、8192、16384、32768、1048576 が一致した。広告 ID ごとの無効媒体との照合は Mac の 0x10ea20–0x10ea38、0x10ed58–0x10ed60 と Android の 0x59ebbc–0x59ec0c にある。

### 同じ広告 ID の媒体を追加・削除した場合

ローカル端末と同じ広告 ID は追加前に除外する（Android 0x591778–0x5917cc、Mac 0xf7aa0–0xf7b40）。[追加時の OR](README.md) に対して、削除には媒体ごとの違いがある。Android 0x592994–0x5929cc と Mac 0xfb1e8–0xfb218 の `RemoveDeviceDiscoveryMediumType` は、BLE または BLE_APPLE を消すとき `0xfffdfffd` との AND で **両方の BLE ビットをまとめて消す**。mDNS の削除はその 1 ビットに限定される。ここでは SDK が削除を決定した後を扱う。スキャンが 1 回途切れると削除されるとは限らない。

iMac、MacBook、Mac Studio、Mac mini、Mac Pro に対応する種別 13〜17 は両 APK の列挙値を照合した。各機種で 1 つの広告 ID に対し、次のマスクを持つ端末情報を AIDL の旧形式と V2 で順次渡し、MiShare の候補処理に再入力した。削除の計算は Python、各段階の復号と経路の判定は Android で検査する。1 機種ごとのすべてのマスクで通常候補の更新があり、Xiaomi 限定フィルター `d2.i.U` は false となった。

| 操作 | 更新後の媒体 | この時点で選択した場合 |
| --- | --- | --- |
| BLE_APPLE を発見 | 0x20000 | 基本チャネル |
| mDNS を追加 | 0x20004 | WLAN |
| BLE を追加 | 0x20006 | WLAN |
| BLE を削除 | 4 | WLAN |
| BLE_APPLE を再追加 | 0x20004 | WLAN |
| mDNS を削除 | 0x20000 | 基本チャネル |
| 最後の媒体を削除 | 0 | 消失通知を復号。画面からの削除は未確認 |

### 送信側で参照される時点

`T1.G` の作成時に `d2.i.Z` が基本チャネルの要否を決め、後で `J1.s.e` が `d2.i.e` を呼んで P2P または WLAN を選ぶ。`J1.n.O` は保持した RemoteDevice を渡す。[3 版の候補保持試験](versions.md)では、同じ ID の更新で発見リスナーが参照する候補が入れ替わり、先に作成した送信設定は従来の端末参照を保持した。[DiscoveryReplay](xiaomi_discovery.py) の `select()` は選択時点の値を返す。[モデル](mishare_route.py)の `advanced_medium` は 2 回目の判定で実際に見えたと仮定する媒体である。省略時は初回の値を維持する。基本チャネルでは承認前に次のチャネルへ進めない。承認後の再判定で mDNS が加われば WLAN を選び、BLE のままなら P2P を選ぶ。媒体がすべて失われた場合の停止は試験側の保護策とした。

5 機種ごとに MiShare の `J1.s.K` で P2P と WLAN の接続設定を作り、MiConnect の `ClientChannelOptionsV2.CREATOR` で復号した。媒体、制限時間（75 秒と 15 秒）、信頼レベル設定値 48 を照合した。信頼レベルの設定値から実際の認証結果は判断できない。

この版の `J1.s.e` は Apple 系に `com.xiaomi.hyperConnect` を使用する。`J1.s$a$a.onChannelCreateFailed` の P2P 失敗時の WLAN 再試行やエラー 17007 の再試行は、相手のパッケージが自アプリ名と等しい場合に限られる。Mac 向けではこの分岐を期待できない。`J1.s$b.onChannelCreateFailed` も直前の P2P 失敗がなければ WLAN 失敗をそのまま通知する。他の層での再試行は調査範囲外。この再試行条件は 5.5.0 の静的な読解結果。異なる HyperOS 版や Redmi 機種間の差は未確認。

## 追試

リポジトリ直下で実行する。Mac SDK がない場合は 1 行目の `--mac` 以降を省略する。照合対象はサイズと SHA-256 で固定している。

~~~sh
build/sandbox-venv/bin/python -B scripts/research/xiaomi-lyra-route/xiaomi_discovery.py --apk build/lightweight-13907/MiConnect.apk --mac '/Applications/小米互联服务.app/Contents/Resources/hyperconnect-addon/frameworks/micontinuity_sdk.framework/Versions/A/micontinuity_sdk'
PYTHONPATH=tests build/sandbox-venv/bin/python -B -m unittest test_xiaomi_discovery test_xiaomi_transfer test_xiaomi_lyra_route test_lyra_apple test_lyra_discovery test_xiaomi_versions
~~~

[分岐照合](xiaomi_discovery.py)は媒体 4 種、観測媒体集合 2 種、制限の組合せ 8 種、各比較結果の組合せ 8 種の直積である。媒体ごとの判定を対象とし、グループ比較はローカルのグループ値が非ゼロの場合を仮定した。通常の探索設定は制限なしの 1 通りに該当する。Python は関連 70 件通過。AVD 試験は[実行手順](offline-transfer.md)を参照。

実際の電波から純正ネイティブ処理が返す DeviceInfo、サービスの登録状態、広告の有効期限、端末選択後のユーザー確認と認証が残っている。通常版への広告送信機能や自動承認は追加していない。
