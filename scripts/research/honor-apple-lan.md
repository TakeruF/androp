# HONOR の Mac 版とスマホ版の探索を区別する

[判定関数](../../Sources/honor_discovery.py) の `classify_honor_lan(packet)` は選択した LAN の UDP データグラム 1 件を受け取り、次の分類または `None` を返す。送信、問い合わせ、機器の記録、認証を行わない。呼び出し側では UDP 宛先 5700 と自機送信の除外を維持する。

| 広告の構造 | NON GET、パス `share_discover` | NON 2.05、オプションなし |
|---|---|---|
| [スマホの長さ先頭の形式](honor-lan.md) | `query` | `response` |
| HonorConnect の Mac 形式 | `apple_query` | `apple_response` |

既存の `is_honor_discovery_request` は `query` だけに一致する。応答にはパスがなく、トークンも突き合わせないため、探索に似た形式が届いたことまでしか分からない。[CoAP の応答](https://www.rfc-editor.org/rfc/rfc7252.html#section-5.2.3) は要求の送信元へ返る。スマホ側は送信元ポートを自動割り当てするため、5700 だけの受動監視で応答がゼロでも異常とは判定できない。自分の Mac の送信を除外した場合、同じ Mac の純正アプリの送信も集計されない。

## 照合した範囲

手元の HonorConnect 1.0.1662 の arm64 を静的に確認した。旧版の [採取記録](mac-share-evidence.json) とは版が異なる。以下の位置は新しい版の各ライブラリ内のアドレス。

- `OfficeCenter/libhonorshare.dylib` の SHA-256 は `dacaf57c17770f8a09386720f16e05f962655936ef35e91f4861b76ce4283ebc`。パス文字列は 0x10e9c8。要求の組み立て、16 進変換と type 1 / code 1 は 0x10fd9c–0x10fde0、応答側の組み立てと変換は 0x111670–0x111684。受信側で 0x45 を照合して 16 進文字列を広告に戻す処理は 0x110db0–0x111088。
- `AssembleCoapAndOtherPCBLEAdv` は 0x1222b8–0x122304、0x1225fc–0x122718 で先頭のタグ 0x7f、長さ、種別 0x57、フラグ 0 または 1、各 7 ビットの 2 バイトと長さ付きの属性を構成する。ローカル種別は 0x1b0410 の 7。各属性はタグ、長さ、値の順に並ぶ。OS は 0x70、値 2（0x122b6c）、無線種別は 0x71、値 0〜5（0x122cc4–0x122d80）、ブランドは 0x72、固定文字列 `Apple`（0x122e54）。次に任意の 0x75 と必須の 0x73 が続く。両者は境界だけを検査する。末尾の名前は 0x12273c–0x122838 で別途追加するため、先頭の長さに含まれない。現判定では 1〜20 バイトの空白だけでない UTF-8 を要求する。
- `OfficeCenter/libCoapResourceManager.dylib` の SHA-256 は `e64e491a21923b8d9fdf91ff56cdd32099a788be54624f6f4285b8fc87cef036`。要求側の `SessionAdapter::SendData` は 0x2c268 で Uri-Path を指定し 0x2c2ec で文字列長を渡す。応答側の `EndpointAdapter::HandleRequest` は 0x28c40 でコードを設定し 0x28c58–0x28c68 で文字列長に 1 を足す。このため応答に限り末尾の NUL 1 個を許容する。ASCII の `00` は別の値であり削除しない。
- [HnNearby 16.0.0.21](union-apk-evidence.json) の `classes3.dex` では `yo` の要求（0x1cc874–0x1cc884）とコールバック内の応答（0x1cb4ee、0x1cb664–0x1cb6c6）にスマホの広告構成処理と 16 進変換がある。

公開の [HONOR 案内](https://www.honor.com/cn/support/content/zh-cn15886296/) では Mac との共有に同じ LAN、同じアカウント、Bluetooth が必要になる。[iOS 向け BLE](honor-apple-path.md) と区別する。上の判定に一致してもユーザーの認証、相手の承認、ファイル転送の成功や機器の製造元は判定できない。別の版やオプション構成を取りこぼす可能性もある。

## オフライン試験

合成パケットのみを使う。実機での受信は未確認。

~~~sh
PYTHONPATH=tests build/sandbox-venv/bin/python -B -m unittest test_honor_discovery test_honor_apple test_vendor_lan
~~~

## 通常の送信画面からの探索（2026-12-19）

[ベータ本体](../../Sources/native_discovery.py)の送信画面で公開探索を許可している間に、
[HONOR 待ち受け](../../Sources/honor_native.py)が同じ UDP 5700 から NON GET を送る。
受信待機だけのときと、診断用の受動観測では送らない。1 つに確定した直結 LAN 内に限り、
TTL は 1。送信直前に経路を再確認し、切り替わったら中止する。
サブネットへの一斉送信は開始時、約 5 秒後、約 10 秒後の最大 3 回が基本。
14019 では制限を示す応答または探索要求を観測し、制限が残っている場合だけさらに最大 2 回。
14022 では通常の Wi-Fi でスマホが送信先を探している間も、同じ追加枠を使う。スマホを受信待機に戻した後に、次の一斉探索で応答できるようにする。
探索開始から 25 秒を上限とする。スマホからの探索に Mac を受信可能と知らせる返信や TCP 接続は行わない。

同じ送信元から制限の印が届いた場合は個別照会を取り消し、次の一斉送信への応答まで制限表示を維持する。
要求だけで制限を解除しない。現在のトークンに一致し、既知の順の属性で WLAN が 0 または 1、制限値が 0 の場合は、
同じ送信元の UDP 5700 に別のトークンで NON GET を一度送る。受信パケットが使ったポートは転用しない。
個別照会は一覧の 1 回の探索で最大 4 件。2 秒の応答待ちを確保できない場合は送らない。
送信元・新トークン・属性がすべて一致した場合だけ再確認済みと表示する。
送信元の区別は最大 16 件、探索中のメモリのみ。Bluetooth の選択や本人確認には使わない。

要求は 95 バイト。先頭は NON GET、乱数の Message ID と 8 バイトのトークン、
`share_discover` の Uri-Path、0xff。本文は 33 バイトの広告を 66 文字の 16 進表現にしたもの。
PC 種別 7、OS 2、WLAN 0 または 1、Apple、探索中のみ有効なローカル管理形式の一時 ID と固定名
`anDrop` を送る。端末名、アカウント、ハードウェアアドレス、送信ファイル情報は含めない。
同じ探索では ID を維持し、パケットごとに新しいトークンを生成する。

14020 では CoreWLAN から現在の周波数帯が取得できるとき、5 GHz と 6 GHz では 0、
2.4 GHz では 1 を送る。不明なら従来どおり 1。チャネル番号のみで周波数帯を推定しない。
スマホ側で 0 は帯域のほかに経路不明時にも返るため、この値だけで接続先を決めない。
[Android 側の判断と合成試験](honor-lan-entry.md)も参照。

| 診断 | 確認できること |
|---|---|
| `lan_honor_search` | OS が探索データグラムを受け付けた |
| `lan_honor_search_failed` | ソケット設定または送信に失敗した |
| `lan_honor_response` | 同じ LAN の別の IPv4 からスマホ形式の応答が到着した。探索との対応は不明 |
| `lan_honor_peer` | 上の応答が有効な最新トークンと一致し、HONOR の既知の属性順で公開制限ビットが 0 |
| `lan_honor_limited` | 同じ条件で公開範囲を制限する値 4 を確認した |
| `lan_honor_phone_search` | スマホ形式の探索要求で WLAN 値 0 または 1 を検出。Mac への応答や受信許可を意味しない |
| `lan_honor_only_shared` | スマホからの探索要求に制限値 4 があった。Mac の要求への応答を意味しない |
| `lan_honor_scope_opened` / `lan_honor_scope_limited` | 同じ送信元で制限の印が消えた、または現れた |
| `lan_honor_recheck` / `lan_honor_rechecked` | 個別照会を送った、または対応する応答があった |
| `lan_honor_recheck_failed` / `lan_honor_recheck_timeout` | 個別照会を送れなかった、または時間内に対応する応答がなかった |

応答の判定では、別端末からの要求、Mac 形式の広告、他の探索や終了済みの画面の
トークンは使わない。版によっては応答のトークンや項目が異なり、検出できない可能性がある。
一致は宛先の本人確認、共有画面への表示、ユーザーの承認、転送を保証しない。
アドレス、ID、名前、トークン、アカウント関連情報、受信バイト列は診断に記録しない。

### スマホ側の条件

HnNearby 16.0.0.21 の `yo.g.onRequestReceived` は `yo.u/C` で要求の種別を判定する。
可視状態 1 ではアカウント情報なしでもこの段階を通る。状態 0・2・3 には既知の相手や
アカウントの条件があり、anDrop はその識別情報を送らない。応答は `yo.g.a` のコード 69、
`DiscoverAdvertiser.g0` の WLAN、OS、ブランド、任意の利用者属性、公開範囲という順を確認した。
[同じファームの HonorShare](honor-phone-visibility.md) では「所有人可见」が 1 に対応する。
HnNearby が優先する別の設定値もあるため、販売端末で実際にこの状態が使われるかは未確認。
[追加の仮想試験](mac-share-20261219.md)では純正の属性生成関数による 16 通りを照合した。

純正スマホが送信者になる場合、`SendSession.h2/E1` では WLAN のみで発見した相手には
チャンネル 8、BLE のみなら P2P のチャンネル 3 を選択する。両方で発見した場合は
端末種別、10,000,000 バイト・100,000,000 バイトを境にしたサイズ、周波数や接続形態で変わる。
iOS の専用経路は別にチャンネル 5 を使う。
`G1`、`cc3.h0/i0/u0` から同一 LAN の制御接続先は TCP 5700、
`ChannelManager.registerChannel`、`yx2`、`lk.r` から CCMP の開始手順を確認した。
応答の保護に必要な正規の認証が未確立のため、[DTCP](honor-dtcp.md) への接続は有効にしていない。

[MagicOS 10 の案内](https://www.honor.com/cn/support/content/zh-cn15886296/) は
Mac 版の公式アプリ、同一アカウント、Bluetooth、同一 LAN を要件に挙げる。
[別の案内](https://www.honor.com/cn/support/content/zh-cn15880301/) では
同一 LAN と公式アプリが挙がっているが、アカウント無しでの認証を保証しない。
[旧 HONOR 20・20 Pro・View 20](https://consumer.huawei.com/uk/support/content/en-gb15769079/)
の Huawei Share は近距離探索に Bluetooth、転送に Wi-Fi Direct を使う。
[現行の Huawei との互換性](https://www.honor.com/cn/tech/connect/) については、
`kx0.R` と `lk.h` に H 形式の識別、`ChannelManager.b` に P2P の処理がある。
型番だけで Huawei の同一 LAN 経路に送らない。

### 本体が生成した要求の照合

2026-12-19 JST、専用の Android 16（API 36、4 KiB ページ）で機内モードと IPv4・IPv6 の
経路断を確認し、SHA-256 と署名証明書を照合した HnNearby 16.0.0.21 を使用した。
[oem.py](virtual-union/oem.py) が本体と同じ関数で作った 95 バイトの要求を
[検証アプリ](virtual-union/codec/HonorLan.java)に渡した。
結果は `honor_lan_androp_wlan_route`、従来の固定試料でも `honor_lan_pc_wlan_route`。

- 検証アプリが CoAP 外枠と固定項目をチェックし、純正の `z83.x0` で 16 進の広告を復元。
  `kx0.V` による PC 形式の解釈と `InnerNearbyDevice` への変換で、種別 7、名前
  `anDrop`、生成した一時 ID の一致を確認した。PC 種別の異なる試料と ID 欄のない試料は拒否された。
- 架空の両端アドレスを設定し、純正の `uj.f` が WLAN の両端を選択したことを確認した。
  `kx0.V` は PC 広告形式の検証用であり、スマホ側の CoAP サーバーと可視範囲の判定、
  送信先一覧への登録、実際の探索応答は実行していない。
- 同じ試験で DTCP 700 の 10 形式と MTA の 10 形式も一致した。仮想端末の HMTP は
  `native_unavailable`。ファイル転送、端末の本人確認、実機の同一 LAN 到達性は未確認。

再試験では下記のコマンドを使用する。仮想端末用の標本は [取得時の記録](union-apk-evidence.json)
と [オフライン試験の手順](virtual-union/oem.md)に従う。

~~~sh
PYTHONPATH=tests build/sandbox-venv/bin/python -B -m unittest test_honor_native test_honor_apple test_honor_discovery test_native_discovery test_vendor_lan
bash scripts/research/virtual-union/oem.sh 36 build/lightweight-13907 codec
~~~
