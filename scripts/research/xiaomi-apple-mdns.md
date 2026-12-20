# Xiaomi の mDNS で転送サービスの手掛かりを区別する

2026-12-19 JST。ベータの共有先を探している間は [LAN 受信処理](../../Sources/vendor_lan.py) の `observe(families=('lyra',), active_lyra=True, on_lyra=...)` で IPv4 の同一サブネットと、同一インターフェースに限定した IPv6 リンクローカルの応答を観測する。自分のアドレスを除外し、同じ種類の判定を 1 回だけ通知する。14017 では 20 秒間の探索中に 2 回、リンク内に限定して PTR を問い合わせる。選択するまで端末には接続しない。通常の診断用の呼び出しは引き続き受動的な観測に限る。

この経路で UDP 5353 から届いた応答に限り、`detailed=True, picker=True` で次の条件が同じ有効な TXT レコードにそろえば、下表に優先して `share_wlan` を返す。

- システムサービスの bitmap に `0x80` がある。
- `MediumType=128` が 1 個だけあり、接続情報に 1024 以上のポートがある。1024 は観測を絞るための独自のしきい値。

結果は `lan_lyra_share_wlan` または `lan_lyra_ipv6_share_wlan`。どちらも応答側の申告内容であり、発見情報と BLE の同じ端末への紐付け、[相互認証](xiaomi-lyra-route/key-agreement.md)、到達性は未確認。応答がない場合もマルチキャストの制限と端末不在を区別できない。

2026-12-15 JST。[受信判定](../../Sources/lyra_discovery.py) の `classify_lyra_mdns(payload, detailed=True)` を合成した応答で検査した。通常の呼び出しは従来どおり TXT 値を復号しない。詳細モードも機器名、ID、接続先、ポート、TXT の値を出力せず、通信を開始しない。

| 詳細モードの追加判定 | 同じ TXT 内の AppData で確認した形 |
| --- | --- |
| `share_service` | システムサービスの bitmap に `0x80` が立ち、型 `0x25` に空でないデータもある |
| `share_bitmap` | 同じ bit が立つ。サービス固有データのない広告も含む |
| `connect_info` | 接続情報の型 `0x0a` の先頭フラグの bit 0 が立ち、続く 2 バイトが非ゼロ |

複数の条件が成立したら表の上から優先する。上の 2 判定からポートの存在は分からない。`_lyra-mdns._udp.local.` では一致しなければ従来の分類に戻る。`_mi-connect._udp.local.` は、この表に一致する TXT のみ詳細モードで対象にする。候補の判別に限り、相手の機種、本人性、接続可否、転送許可は判定しない。

## 純正 SDK の照合

対象は [Mac 4.0.0 (524) の H と M](xiaomi-apple-path.md)。以下はすべて arm64 の M 内の仮想アドレス。Mac・Android の両側にある探索用 ID `00270525` については [MiShare と MiConnect](xiaomi-connect-dex.md) も参照。

1. `NetbusUtils::TransServiceId`（`0x4f68c4`）は 16 進数で変換する。`ServiceIdParser`（`0x4dc4b8–0x4dc4ec`）で bit 24 が 0 なら system、下から 2 バイト目は bitmap 番号、最下位バイトは型。この ID ではそれぞれ 5 と `0x25`。
2. `AdvertisingProtocolBase::GenerateSystemServiceList`（`0xd1c8c–0xd1d94`）は番号が 30 未満なら `4 << 番号` を OR し、型 1 と 1〜4 バイトのビッグエンディアン整数を出力する。番号 5 は `0x80`。`ParseSystemServiceList`（`0x10b46c`）と `TransSystemServiceListBitmap`（`0x10c478–0x10c484`）の受信処理も一致する。番号の一意性は未確認。
3. `AdvertisingProtocolMdns::GenerateServiceData`（`0xd4ce4–0xd4e04`）はサービス固有の 2 つの欄がどちらも空ならその型を省略する。含める場合は型、長さ、値の順。追加データがあれば同じ型が繰り返される。従って型 `0x25` が無いだけでは対象外にできない。
4. `MdnsUtils::AddTxtDataByKey`（`0x4c8acc–0x4c8b54`）は Base64 化してからキー込み 200 バイトまでの項目に分ける。`_base64_encode`（`0x76af7c–0x76b0a8`）の標準文字集合と末尾 NUL の分岐を確認した。単一の TXT 内の値だけを順に連結し、末尾の NUL は最大 1 個許す。復号した本文は 1,024 バイト以下に限定した（M の `0xd4b50` から参照される `0x856010` の長さ設定）。
5. `DiscoveryProtocolBase::ParseAdvertisingData`（`0x10abe0–0x10ad60`）は 7 バイトの共通部に続く任意欄を先頭から 2 バイト目の下位 3 bit に従って 2、2、3 バイトずつ進める。上位 bit が立つ command 形式は対象外。`DiscoveryProtocolMdns::GetTypeLength`（`0x10d518`）は型と長さを各 1 バイトとして読む。`ParseConnectInfo`（`0x10d69c`）はフラグの後ろの 2 バイトを上位から読む。型 0 の拡張ヘッダー長も `ParseHeadExt`（`0x10d6e4`）と照合した。

[NekoDrop の探索](https://github.com/zheznanohana/nekodrop/blob/583ee5bcac07503a1f341a458d14b8ecdbc17167/rust/crates/nekodrop-xiaomi/src/lyra/runner.rs#L10-L75) と [HyperClix の探索](https://github.com/ZeroFormStudio/HyperClix/blob/4954d0adf03f790a4d55f21755813d9610dfbbbd/crates/hyperclix-core/src/transport/discovery.rs#L393-L436) は共通部と接続欄の位置で一致する。両者とも型 `0x0a` の値をポートと解釈する。SRV のポートは代用しない。両者の判定に他の TXT 3 キーは必須でなく、NekoDrop は別のサービス名も探索する。HyperClix はパディング省略も扱う。これらは相互運用の参考情報で、純正端末からの応答の実測ではない。

## オフラインでの再現

リポジトリ直下で `PYTHONPATH=tests build/sandbox-venv/bin/python -B -m unittest test_lyra_apple test_lyra_discovery` を実行する。[追加試験](../../tests/test_lyra_apple.py) はヘッダー全 8 通り、分割、本文長 1,024 バイトの境界、型と長さの不整合、SRV だけの応答、複数レコードを混ぜないこと、問い合わせ・削除通知の除外を含む。既存分と合わせ 20 件が通過した。
