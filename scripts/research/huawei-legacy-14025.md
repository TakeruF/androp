# 旧版 Huawei Share の LAN 探索と送信元の照合

[ベータ 14028 の追試](huawei42/README.md)では、中国版 Pura 70 Pro / Pro+ の ROM から探索と候補管理の処理を取り出し、通常の種別 0 で必要な情報を確認した。

対象は純正の共有画面から同じ LAN 上でやりとりする β 版。HarmonyOS 4.2 以前の端末で両方向とも相手が見えないという報告に対し、公開実装と anDrop の双方を調べた。実機がどの世代の処理を採用しているかは未確認。

## 公開実装での再現

- [OpenHarmony 4.0 の JSON 生成](https://github.com/openharmony/communication_dsoftbus/blob/OpenHarmony-4.0-Release/components/nstackx/nstackx_ctrl/core/json_payload.c#L411-L464) と [応答処理](https://github.com/openharmony/communication_dsoftbus/blob/OpenHarmony-4.0-Release/components/nstackx/nstackx_ctrl/core/coap_discover/coap_discover.c#L297-L318) を抜き出し、環境と送信先を試験用に置き換えて C で実行した。探索中の携帯端末を設定すると、`mode=1` のまま `coapUri` がなく `serviceData` が空の CON 応答が作られた。従来の受信処理ではこの応答が送信元の照合に届かなかった。
- 新しい [t2stack の自動応答判定](https://github.com/openharmony/communication_t2stack/blob/31448e0839d111ff99213c7de15aea6622e7c300/nstackx_ctrl/core/nstackx_device.c#L119-L127) と [応答種別の選択](https://github.com/openharmony/communication_t2stack/blob/31448e0839d111ff99213c7de15aea6622e7c300/nstackx_ctrl/core/coap_discover/coap_discover.c#L261-L279) も、環境と入出力を置き換えて実行した。`bType=0` の探索は `seqNo` がないと自動応答に進まず、[16 ビットの連番](https://github.com/openharmony/communication_t2stack/blob/31448e0839d111ff99213c7de15aea6622e7c300/nstackx_ctrl/core/json_payload.c#L412-L430) を入れると NON の送信処理まで進んだ。`bType=3` では連番のない要求でも NON を選択した。旧 4.0 側は `bType=0` の両形式を受理し、応答を要求した。
- 比較用のローカル記録は `build/beta-checks/huawei-ref-14025/reference.log`。4.0 の応答 JSON は合成した CoAP ヘッダーで包み、anDrop に渡した。新しい実装について確認した範囲は受信処理の分岐と応答種別の選択まで。

## 実装と確認範囲

`Sources/huawei_runtime.py` で β 版の既存の旧形式の探索に連番を追加した。送信回数は同じ。`huawei_legacy_query_seq` はこの送信を表す。近距離共有の直接応答は従来の CON に加えて、正しい範囲の整数の連番を含む NON にも対応した。NON に ACK は返さない。`huawei_nearby_coap_non` は該当する受信を表し、送受信成功は表さない。

`mode=1` の直接応答は、同じ IP からの TCP 接続をすでに照合中の 350 ミリ秒だけ使う。送信元ポート、LAN、宛先、SHARE 能力、端末種別と ID の条件を保ち、ポート情報を送信先として使わず、一覧に端末を追加しない。ユーザーの受信許可と認証処理は従来どおり。

`tests/test_huawei_native_compat.py` に連番の折り返し、NON の受理・除外、照合専用の応答、ローカル接続から受信承認を経た 8192 バイトの保存を追加した。関連する 8 テストモジュールは 100 MiB の模擬往復を含め 130 件成功した。実行記録は `build/beta-checks/huawei-ref-14025/full.log`。

## OPPO を模擬相手にした同一 Wi-Fi での確認

Mac で起動中の anDrop が UDP 5684 を使用していたので、既存のアプリを停止せず、`HuaweiLANDiscovery.swift` の検証用コピーで Mac の受信ポートだけを 45684 に変更した。相手は USB 接続の OPPO PLG110。電話側の送信元は 5684。試験コードは送信元確認待ちの状態と直前の公開通知を模擬し、対象の端末アドレス宛ての確認要求だけを Wi-Fi で送った。電話側では nc で受けた要求を USB 経由で照合し、テスト用応答を返した。純正アプリでの送受信や実際の TCP 接続は行っていない。

- 同一ソケットで疎通を確認し、2 件の照合を 3 秒以上空けて行った。公開版 4.0 の C 関数が作った本文の IP を試験用に置き換えた CON は 24.7 ms、連番付きの合成 NON は 16.4 ms だった。どちらも USB 経由の処理を含めて 350 ms 以内。両方とも送信先の登録なし。CON だけで ACK を生成した。記録は `build/beta-checks/huawei-14025-pair.log`。
- 待受を毎回作り直す事前試験では、4 回のうち 2 回、応答形式の判定に入る前に確認用の信号が電話側で観測されなかった。作成間隔を 10 秒空けても再現した。試験用ソケット、端末の待受、無線環境のどこで止まったかは未確定。記録は `build/beta-checks/huawei-14025-warm.log` と `build/beta-checks/huawei-14025-spaced.log`。照合期限は変更していない。

実機で残る確認点は、純正の共有画面を開いた際にこの LAN 探索が発生するか、双方の一覧に表示されるか、承認とファイル保存まで進むか。BLE や Wi-Fi Direct だけで探索する端末に対する効果は未確認。
