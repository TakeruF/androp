# vivo 办公套件で Mac がスマホとタブレットの応答を選ぶ条件

[2026-12-19 の追加試験](mac-share-20261219.md)で、ConnBase の探索要求と
探索先に返信を促す通知の違いを確認した。

2026-12-15 JST。Mac 版 7.2.1 の `VivoConnService`（arm64）で、UDP 2200 に届く応答の処理を調べた。実行ファイルの SHA-256 は[前回の標本](mac-share-evidence.json)と一致した。アプリの実行や電波の送信、実機の通信内容の取得は行っていない。

## 連携とファイル共有の区別

同じネットワークに別の Mac があると、その Mac の応答にも `com.vivo.share.CONNECT_PC` が入る。[従来の分類](vivo-lan.md)の `pc_share` だけでは、スマホが見つかったか分からない。また、Mac 版は端末一覧への取り込みに進む前に `com.vivo.pcsuite.SERVICE` を検査している。二つのサービス名は別々に判定する必要がある。

以下の位置はこの版の Mach-O の仮想アドレス。別の版では異なる可能性がある。

- `serviceId.rawValue` の 0x10009986c で分岐し、値 0 は 0x100099878 の `com.vivo.pcsuite.SERVICE`、値 1 は 0x1000998a0 の `com.vivo.share.CONNECT_PC` に対応する。
- `SsdpSocket.udpSocket` は 0x1000c9444–0x1000c9548 で `compatGsonStr:` の存在と空行（CRLF 2 組）がないことを検査する。0x1000c9504 の文字列の包含判定は 0x1000c951c で反転する。0x1000c9788 以降で改行を取り除き、0x1000c992c で Base64 を復号する。
- 復号後、0x1000c9cb8–0x1000c9d84 で空白のない `"deviceType":"mobile"` または `"deviceType":"pad"` を検索する。0x1000c9ddc–0x1000c9e0c でサービス値 0 の文字列を検索し、0x1000c9e4c で該当しない応答を除外する。この段階の検査にサービス値 1 は使っていない。
- `SsdpSocket.parserResponseData` は 0x1000c6550 で JSON を解析する。0x1000c7448–0x1000c7544 では `mobile` を `phone` として扱い、0x1000c7590 以降で `pad` を区別する。旧形式は別の処理を使う。今回の対象は `compatGsonStr` のある応答に限る。

## anDrop の診断

[`classify_vivo_ssdp(packet, detailed=True)`](../../Sources/vivo_discovery.py) は、既存の検査に合格したデータに対し、上記の文字列条件と JSON 最上位の `deviceType`、`serviceRecord` を照合する。誤判定を抑えるため、二つのハイフンで区切った完全なサービス名だけを使う。端末名、入れ子の項目、サービス名の部分一致だけでは詳細判定しない。

| 応答内の端末種別 | PC 連携 | PC ファイル共有 | 詳細コード | 既定のコード |
| --- | --- | --- | --- | --- |
| mobile | あり | あり | `mobile_pc_share` | `pc_share` |
| pad | あり | あり | `pad_pc_share` | `pc_share` |
| mobile | あり | なし | `mobile_pcsuite` | `advertisement` |
| pad | あり | なし | `pad_pcsuite` | `advertisement` |

PC 自身の応答、共有用サービスだけの応答、文字列条件を満たさない応答は従来の分類を維持する。検索要求も従来どおり `query` とする。

各コードが示すのは応答に記載された情報まで。機種の特定、アカウント照合、相手の承認、ファイル転送の成立は判定できない。所有者を確認した接続情報をどのように受け取るかは [PC 受信実験](mac-share.md)で引き続き調べる必要がある。診断から自動的に接続や応答を行う処理はない。

## 再現

[合成データの試験](../../tests/test_vivo_apple.py)で端末種別とサービスの組合せ、Base64 の折り返し、不要な空白や空行、重複キー、入れ子、検索要求を確認する。Mac 版や補助 APK、USB 接続は不要。

~~~sh
python3 -B -m unittest discover -s tests -p 'test_vivo_apple.py'
~~~
