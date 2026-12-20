# 小米 Lyra の mDNS 受動診断

2026-12-14 JST。[Mac 共有経路の調査](mac-share.md)と同じ小米互联服务 4.0.0 (524) のバンドルを静的に調べた。[記録済みのハッシュ](mac-share-evidence.json)と arm64 版 `micontinuity_sdk` の SHA-256 が一致した。アプリや SDK を起動せず、ネットワーク上の実測も行っていない。

## Mac 側で確認した箇所

- `Info.plist` の `NSBonjourServices` に `_lyra-mdns._udp.`、SDK に `_lyra-mdns._udp.local` がある。
- SDK の `_open_ipv4_multicast` と `_open_ipv6_multicast` 付近に `224.0.0.251` と `FF02::FB` があり、アドレス `0x4c2534` と `0x4c2ba0` でネットワーク順の UDP 5353 に対応する定数を使用する。[RFC 6762 §5](https://www.rfc-editor.org/rfc/rfc6762.html#section-5) の mDNS 宛先と一致する。
- `MdnsDiscovery::StartDiscovery` と `UpdateDiscovery` から `MdnsStartQuery` を呼ぶ際、`0x4cbe10` と `0x4cc45c` で種類に12 (PTR) を渡す。`__encode_response` の `0x4d2818` 以降に PTR・SRV・TXT の生成処理がある。`__encode_goodbye` も同じ種類のレコードを扱う。

## 判定範囲

[パーサー](../../Sources/lyra_discovery.py)は受け取った UDP ペイロード1件だけを処理する。ソケットを開かず、質問・広告を送信しない。DNS名は[圧縮規則](https://www.rfc-editor.org/rfc/rfc1035.html#section-4.1.4)に従って既に解析したラベル先頭への参照だけを許可する。判定に使うラベル以外の文字列を保持せず、TXT は各項目の長さと既知のキーの有無を検査する。送信元、名前、アドレス、ポート、TXT の内容を出力しない。

| 結果 | 条件 |
| --- | --- |
| `query` | サービス型に対する PTR / ANY またはインスタンスに対する SRV / TXT / ANY の質問 |
| `advertisement` | 応答の回答欄または追加情報欄に、同じ型のインスタンスを示す PTR、あるいはインスタンスの SRV / TXT があり、TTL が正 |
| `txt` | 有効な広告のうち、同一の TXT に値が空でない `AppData=`、`MediumType=`、`CH=`、`TS=` の4項目がある。複数レコード間では結合しない |
| `None` | 関係ない通信、解釈できない形式、不完全なパケット、終了通知のみなど |

インスタンス形式は [DNS-SD の規則](https://www.rfc-editor.org/rfc/rfc6763.html#section-4.1)に合わせた。質問中の[既知の回答](https://www.rfc-editor.org/rfc/rfc6762.html#section-7.1)や [TTL がゼロの終了通知](https://www.rfc-editor.org/rfc/rfc6762.html#section-10.1)は広告として数えない。

観測できるのはこの型がネットワーク上に現れた事実のみ。[手動診断](../../Sources/vendor_lan.py)では IPv4 とリンクローカル IPv6 を区別し、自機のアドレスを除いて20秒間だけ受信する。別の PC やアプリの発信でも一致し得る。[Mac 版の TXT 生成処理と BLE 形式](xiaomi-apple-path.md)も参照。特定の小米端末の存在、ファイル転送の可否、承認やアカウント状態は判定できない。短時間の無検出も非対応の証拠にはならない。

合成データだけの再現には `build/sandbox-venv/bin/python -B -m unittest discover -s tests -p test_lyra_discovery.py` を使用する。
