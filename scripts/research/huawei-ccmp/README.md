# HwNearby 11.1 の制御フレーム

[CcmpSession](../../../Sources/huawei_ccmp.py) は、標準ファイル共有の制御路で使う
CCMP（Channel Create Manager Protocol）のうち、非車載・共通版 4 の往復をオフラインで検証する。
HwNearby 11.1.0.009 の静的調査が根拠で、HarmonyOS 4.2 搭載機での確認は未実施。
Wi-Fi の暗号規格 CCMP とは区別する。

## 標準ファイル共有の経路

対象標本の `com/huawei/nearby/` を基準に位置を示す。標本は同梱していない。

- `DTCP/session/SendSession.smali` 5908–5935、7413–7440 と
  `controller/NearbyController.smali` 3035–3071 で、`DTCP:Cmd` と `DTCP:Data` は
  ともに business ID 1、チャンネル 3（P2P）を指定する。
- `transfertype/resource/ResourceManager$a.smali` 827–866、1040–1091、1168–1294 では
  既存の制御路を優先する。一般の新規接続では Bluetooth MAC があり BLE 側の
  BluetoothDevice がない場合に BR、それ以外は BLE を選ぶ。Nearby 1.0、特殊な PC、
  USB の分岐はこの実装の対象外。
- `ble/api/c.smali` 43–109 と `ble/api/d$1.smali` 2265–2280、2410–2474 に
  FE35、2A00（読み書き）、2A01（通知・指示）、2902 がある。
  `channel/d/k.smali` 268 は CCMP 完了前の他モジュールを拒否する。
  完了後に必要な module 4 のデータ経路交渉、P2P の確立、ユーザー承認、
  [DTCP](../huawei-nearby.md) は別々の段階として扱う。

## 制御路の確認範囲

| 順序 | 調査で確認した内容 | 根拠 |
| --- | --- | --- |
| 1 | module 0、mode 0 でタグ 1・3・5。値は版 4、6 バイトを大文字 16 進で表す 12 桁、設定値 2 | `channel/d/h.smali` 2951–3070、`ble/api/b.smali` 5286–5436、`ble/b.smali` 965–1049 |
| 2 | 返信 2・4・6 から mode 1。パラメータはタグ 1 の乱数 8 バイト。本文と CRC の前に EA 形式の長さが入る | `channel/d/h.smali` 1352–1472、2492–2520、`channel/d/k.smali` 378–386、637–664、`channel/d/e.smali` 1272–1683、`util/a.smali` 982–1004 |
| 3 | タグ 11・12 で対応版を交換。この実装は標本と同じ一覧 1・2・3・4 のみ受け付ける | `channel/d/h.smali` 45–73、1560–1771 |
| 4 | タグ 9・10 で RSA 公開鍵を交換。公開鍵から作る照合値は 20 バイト | `channel/d/h.smali` 1771–2072、`util/g.smali` 1666–1713、`util/a.smali` 695–724、`util/d.smali` 554、1121 |
| 5 | タグ 13・14 は RSA-OAEP（SHA-256、MGF1 SHA-1）。開始側が生成した乱数 16 バイトを、応答の復号結果 48 バイトの末尾と照合する | `channel/d/h.smali` 1916–1970、2142–2284、2358–2421、`util/d.smali` 1354–1378、1551–1584 |

[honor_ble](../../../Sources/honor_ble.py) の EA、TLV、CRC16 と初回フレームを共用する。
CRC は破損検出に限る。応答から先の mode 1 はメーカー提供の暗号処理が必要なため、
正規プロバイダがない状態で処理すると `mode1_unavailable` で終了する。
平文への切り替え、メーカー鍵の複製、自動的な相手の信頼登録は行わない。

相手の公開鍵 DER（SPKI）の SHA-256 と端末の 20 バイトの照合値を両方向で必須とした。
前者は信頼できる別経路で確認しておく必要がある。後者だけで端末の本人確認はできない。
開始側の `established` は乱数照合まで、応答側の `response_sent` は返信フレーム作成までを表す。
この時点では相手が返信を復号したかはわからない。セッション鍵の出力やファイル送信の許可は行わない。

## 再検証

```sh
.venv/bin/python -B -m unittest discover -s tests -p 'test_huawei_ccmp.py'
```

[単体試験](../../../tests/test_huawei_ccmp.py) では毎回新しく用意する鍵と独立した試験用暗号処理を使う。
実機やメーカーの暗号実装との相互運用を証明する試験は含まない。
