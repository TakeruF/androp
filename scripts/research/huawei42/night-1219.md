# 華為共有の探索から初回接続まで（codex2、12月19日）

対象は中国版 HBN 104.2.0.185、HwNearby 4.2.0.019、Huawei Share 14.2.0.110。通常の「华为分享」と同一 LAN の Mac を想定した。市販版 HarmonyOS 4.0 の資料は手元になく、旧版との比較に使ったのは公開版 **OpenHarmony 4.0** の C ソース。機種や OS はパケットから確定できない。

## 第3巡　通常の応答と HBN が同じ LAN に届いた場合

合成データによる `job48/review.py now` の差分試験で、修正前の2件を再現した。退避版と修正後はともに0件。併走する74件の単体試験は修正前にも通った。

| ベータへの入力 | 修正前 | 修正後 |
|---|---|---|
| `summary`・`nbVer:9`・ポート付きの CON 応答と連番付き NON 応答を別々に受信 | どちらも近接表示のみ。CON の ACK も消失 | 各1件が通常の共有先。CON にだけ同じメッセージ ID の空 ACK を返す |
| ポートなしの通常要求 A の 0.1 秒後または 2.1 秒後、同じ IP から別 ID の HBN 要求 B | A に再送し、受信照合にも A が残った | A への再送と照合候補は0件。B への個別返信は公開中かつ前回から2秒以上で NON 1回 |

[HBN と公開版 4.0 の静的照合](night_stages.py)では、HBN の個別応答は NON で `seqNo` の文字列がなく、公開版 4.0 は CON。[新しい t2stack](../huawei-legacy-14025.md) の手元の `json_payload.c` 412–430、456 行と `coap_discover.c` 261–279 行では、連番は16ビットで、個別応答に NON を選ぶ経路がある。両版で第2巡の通常版と同じ CoAP 形式を見分け、該当する NON の連番は整数 0〜65535 に限定した。ベータで従来から表示するポートなしの CON は探索ヒントに留める。HBN の共通サービス欄のポートは送受信に使わない。

宛先・端末情報・サービス欄を検査した HBN **要求**だけが、同一 IP の異なる ID に対する再送待ちとポートなしの照合記録を取り消す。通常版や返信を抑止中のベータでも取り消す。同じ ID、別 IP、不正な要求、個別応答では取り消さない。別途通知された通常のポートと期限は維持する。ID は探索記録の比較にのみ使い、本人確認や承認には使わない。

[回帰試験](../../../tests/test_huawei_hbn_discovery.py)を7件追加。第2巡末尾と同じ対象を一時領域 `job51` で実行し、計122件と静的照合・合成判定6件が通過した。共有画面の実表示、正規の初回認証、同一 Wi-Fi での実転送は未確認。差分試験と探索試験だけを再実行するにはリポジトリ直下で以下を使う。

```sh
mkdir -p build/overnight-1219/job51
TMPDIR="$PWD/build/overnight-1219/job51" .venv/bin/python -B "$PWD/build/overnight-1219/job48/review.py" now
.venv/bin/python -B -c 'import sys,unittest;sys.path.insert(0,"tests");unittest.main(module=None)' test_huawei_hbn_discovery
```

## 第2巡　通常版の TCP 候補とベータの探索画面

独立レビューの3件を修正前の合成データで再現し、同じ入力で再検証した。

| 入力 | 修正前 | 修正後 |
|---|---|---|
| 通常版で `port:33651,` を含む HBN の探索要求または個別応答を単独で受信 | どちらも送信候補1件、TCP 照合候補1件 | どちらも0件。照合待ちを起こさず、既存の宛先 2468 と期限も維持 |
| ベータで受信者の近接情報から探索し、直後に個別応答を受信 | 定期探索でしか表示されない | どちらの探索でも近接表示。送信者だけの通知や3秒未満の再送抑制では探索時刻を更新しない |
| 個別応答の直後に探索画面を閉じて同じ送信元・ID から `StartServer` が到着 | 表示は消えるが10秒未満なら `60 41` を返信 | 画面由来だけなら返信なし。探索の世代交代時も同じ |

通常版は種別 0 の共有ビット付き携帯端末で、トークンなしの NON、Uri-Host あり、Content-Format と `seqNo` なし、20バイトの大文字16進 `summary` と `nbVer:9` が揃う場合に限って除外する。[HBN と公開版 4.0 の照合](night_stages.py)と[連番付きの新しい形式](../huawei-legacy-14025.md)を参照。同じ拡張情報を持つ CON、連番付き NON、種別 5 は従来の TCP 候補に残る。通常版では OneHop を有効化しない。

ベータの近接表示には「全員」に公開中で待受可能な同一画面から実際に送った種別 0 の探索と、送信後10秒未満の Mac 宛て応答が必要。送信者の近接情報では Mac の受信待受を通知し、受信者の情報では探索する。スリープ、公開停止、待受終了で両経路の OneHop 記録を破棄する。画面を閉じた場合はスマホから来た公開待受への探索要求のみ、**その要求から10秒未満**有効。同一 IP・ID の個別応答でこの期限は延ばさない。同一 IP の別 ID による照合停止とメッセージ ID の重複抑止も画面を閉じて解除しない。`60 41` は配送受領のみで、認証・利用者の承認・転送開始を意味しない。

## 第1巡　14029 で再現した誤判定と修正

合成した種別 0、共有ビットあり、`summary` 20 バイト、`nbVer:9` の携帯端末を使用した。修正はベータのこの形式に限定した。

| 入力 | 修正前 | 修正後 |
|---|---|---|
| スマホから探索。サービス欄は空 | TCP の受信候補に入り、照合待ちの処理にも通知された | 公開中のみ探索に個別返信。TCP 照合には渡さない |
| 同じ形式の要求・応答に `port:33651` が同居 | 既存の TCP 宛先 2468 が 33651 に変わった | 宛先も有効期限も変更しない。別サービスの情報を含む応答も観測のみ |
| 有効な別項目だけがサービス欄にある | ポート不正で探索を破棄 | 範囲内の一意な項目を許容。重複、ポート範囲外、64 バイト以上は除外 |
| 公開制限中に探索し、制限解除直後に個別応答 | 種別 3 の探索時刻を根拠に種別 0 のヒントが出た | 公開中に出した種別 0 の探索と同じ画面で 10 秒未満に限定 |

`Hicom` の `NearFieldManager` 7721–8021、12163–12178 では複数のサービス情報を共通マップに集約する。華為共有の `publish` 10609–10834 は能力とモジュールを登録し、`connect` 8446–8811 は端末 ID とモジュールを使う。汎用ポートとこのサービスを結び付ける根拠はない。ネイティブの格納先はサービス 64、拡張 128 バイト（終端込み、`libnstackx_ctrl.so` 0x10e40、0x10f38）。

同ライブラリ 0xeed4–0xeee0 は双方のどちらかが種別 3 なら終了。0xf148 → 0xf99c–0xf9c8 → 0xdb70、0xdbb0、0xe2b8、0xe334 では個別探索応答の CoAP 種別が 1（NON）になる。上記の要求には NON で一度返信し、CON の再送待ちを作らない。`/service_msg` は 0xebe0–0xebec で 0（CON）のまま。公開版 4.0 の `coap_discover-4.0.c` 297–337 は個別応答が CON で、双方同じ業務種別なら 3 でも判定を通る。従来形式の CON と再送、種別 3・5、通常版の扱いは維持した。

## スマホから Mac

以下の行番号は [4.2 の既存展開](README.md)に対応する。確認できたのは分岐と呼び出し先まで。

1. `HwNearby` の `j/g` 1181–1362 は通常共有の探索を開始し、成功時は 5,500 ms 後の再探索を予約する。`EnvironmentManager.n` 968–1104 はアクティブな回線に Wi-Fi または Ethernet を要求する。`Hicom/NearFieldManager.startDiscovery` 12850–12909 はコールバック保存とモジュール登録の後で画面とネットワークを検査する。消灯・切断なら −6 で止まる。
2. `EnvironmentManager.r` 1355–1582 は端末自身の RSSI が −65 dBm 以上、Chload が 500 以下。取得失敗時の Chload は −1。Wi-Fi 情報自体がなければ失敗。`ShareCoapFormat.f` 718–944 は相手の RSSI が −65 以下なら除外するが、省略と −127 は例外。Mac の公開用 summary 付き通知は RSSI を捏造しない。
3. `j/f` 607–631 の二度目の判定では `wifi/c/c.Q` 5609–5661 が直近 5,000 ms 以内、または送信中の結果を再利用する。通常の `P` 5357–5606 は RSSI が −65 以上かつ接続チャネルの評価点が 65.0 以上。点数がなければ 0。前回の候補登録試験はこの判定を含まない。
4. `j/f` 818–834 の登録後、`controller/NearbyController$PublishReceiver$a` 146–302 で summary を再検索。リスナー、CoAP 情報、`DTCP/f$a` 715–827 の旧 PC 判定（内部種別 3 かつ Nearby 4 で Bluetooth 無効なら除外）を経由する。`HuaweiShare/service/WidgetService` 1066–1225、1820–1862、4297–4399 は共有が有効な場合に登録済み UI コールバックへ通知。`ui/k0$j` 271–340 からの画面処理や描画成功は未確認。
5. 選択後に既存チャネルがない場合、`transfertype/resource/ResourceManager$a` 3961–4242 は CoAP 記録と BLE 記録を区別する。CoAP 単独でも `P` を再実行し、弱い回線で BLE もなければ接続失敗。両方ある場合は 1,000,000,000 バイト超かどうかと P2P 関連の判定もある。`l/f/i` 1912–1952、`l/e/a` 164–263、`j/g` 1771–1996 から正規の `HwConnection.connectDevice` に進む。

## Mac からスマホと双方の初回承認

- スマホは `j/g.x` 1388–1462 で被発見側になる。画面イベントは 2273–2315 → 1076–1086 で公開を開始・停止。`NearFieldManager.publish` → `startDeviceFindAn` 12424–12461 にも画面とネットワークの条件がある。Mac は個別応答から接続可能な相手を作らない。
- `libnf_onehop.so` の直接呼び出しを同じ ELF の関数名で照合した。登録モジュール検索 0x3ecd8 → `ConnectDeviceInner` 0x3ef9c → 既存接続確認 0x38840 → `OnehopSecureManager.EstablishConnection` 0x38964。[待受とポート通知](onehop.md)は後段。配送受領、保護された制御の観測、未認証の StartServer からは開始しない。
- `j/c` 38–147、`j/h` 563–706 では相手モジュール一致と state 0 で `acceptConnect` を呼ぶ。別途 `HuaweiShare/common/d` 969 の通常の受信登録が必要。`HwNearby/DTCP/f` 487–670 の専用 CoAP 登録は廃止済み。`DTCP/b` 373–403、725–753、903–1007、1222–1349 は Data 業務 ID 1 にソケットリスナーを登録し、`DTCP:Cmd` より先の `DTCP:Data`、別タグ、重複受信を拒む。送信側は `SendSession` 8354–8360、5144–5150。
- [一覧](dtcp.md)は `service/h.onPreviewReceive` 91–128 へ届く。受信操作は `service/k$d.b` 574–676 → `common/d.K` 3783–3824 の `confirm`。拒否・キャンセルは別処理。**同一 Wi-Fi 維持にも未確認条件がある。** スマホ受信時、`k$d.f` 156–353 はプレビューのサイズが 1,000,000,000 バイトを超え、`common/d.E` の AP 業務判定が偽なら Wi-Fi モード 1005、1006 を要求する。現在モード 2 では別途 1008 の分岐がある。実際の切断有無は判断できない。

次工程は、既存 LAN でこの共有モジュールを登録できる正規の macOS 対応 SDK と利用条件を確認し、初回の利用者確認と接続結果を両方向で受け取ること。同一の認証済み相手に結び付いた DMsg と Cmd・Data の提供、一覧に対する明示的な承認、DFile 完了と保存照合が必要。手元の資料ではその SDK 経路を確認できず、代替認証や接続先の推測は実装していない。

## 再検証

リポジトリ直下で第2巡を実行。既存のローカル資料の静的照合・合成判定6件と Python 単体試験115件が通過した。後者には HBN 19件、エンジンの `scan` と `observer_sleep` による開閉・復帰、従来の DTCP 送受信と拒否を含む。合成データと同一プロセスのローカル socketpair のみを使用。ROM の実行、実機の共有先表示、初回認証、同一 Wi-Fi での実転送は未確認。

```sh
.venv/bin/python -B scripts/research/huawei42/night_stages.py
mkdir -p build/overnight-1219/job31
.venv/bin/python -B -c 'import sys,tempfile,unittest;from pathlib import Path;sys.path.insert(0,"tests");tempfile.tempdir=str(Path("build/overnight-1219/job31").resolve());unittest.main(module=None)' \
  test_huawei_hbn_discovery test_huawei_onehop test_huawei_lan_shapes test_huawei_discovery_legacy \
  test_huawei_native_compat.LegacyLAN test_huawei_native_compat.NearbyLAN test_huawei_runtime.DiscoveryValidation \
  test_huawei_nearby.Nearby.test_nearby_is_only_a_timing_hint_and_never_a_transfer_endpoint \
  test_huawei_nearby.Nearby.test_business_masks_are_per_direction \
  test_huawei_nearby.Nearby.test_listed_adva_in_either_field_without_pair_or_address_inference \
  test_huawei_nearby.Nearby.test_picker_only_shows_a_live_receiver_signal_never_a_recipient \
  test_huawei_nearby.Nearby.test_cancel_and_option_changes_drop_observations test_huawei_dtcp
```

## 12月20日追記　通常のタップで使う接続制御

[華為の案内](https://consumer.huawei.com/cn/support/content/zh-cn15861796/)は「华为分享」の近距離ファイル共有と多画面連携を区別する。HarmonyOS 4.2 を含む [Mac から共有フォルダを開く手順](https://consumer.huawei.com/cn/support/content/zh-cn15947796/)は「共享至电脑」に対応する別機能（HuaweiShare `hwsync/j` 1513・1660 の Samba 起動・停止）。

HBN 104.2.0.185 の通常タップ（操作 200）では、`sendFileByPackageName` に相手端末とファイル URI 一覧が必要。パッケージ名はプレビューの送信元情報に入る（HuaweiShare `ui/ContentUsersItemView` 2694–2697、`common/d` 1672–1726、HwNearby `DTCP/f` 985–1083、`DTCP/h/c` 7142–7161）。

HwNearby `transfertype/resource/ResourceManager$a.k` の待機状態からの新規接続を照合した。

- **CoAP 制御（3899–4272）**　旧 PC 等の先行分岐を除き、CoAP 記録のみで Wi-Fi 判定 `P()` が通れば、`j/g` 1996 の `HwConnection.connectDevice` → Hicom `ConnService` 2953–2978・3117 → `nearfieldonehop/NearFieldManager` 8811 の `nativeConnectDevice` に進む。判定が偽ならこの例では失敗。BLE 記録と BLE 端末もあり、`P()` 真・`i1(true)` 偽の合成例では、1,000,000,000 バイトで CoAP、1 バイト超過で BLE。
- **旧 PC（3233–3366）**　Nearby 1.0 の別処理を除き、内部種別 3・要求側 Nearby 版 5 未満では、相手の登録済み接続に BR があれば BR、なければ BLE を制御用に要求する。データ用は両方とも Wi-Fi P2P。構築エラー `0x20a` では失敗を通知して待機に戻る（8305–8456、10571–10576）。表示時の Bluetooth 無効による除外は種別 3・版 4 に限る（`DTCP/f$a` 715–827）。

`nearfieldonehop` の呼び出しだけで「一碰传」や多画面連携を選んだとは言えない。承認後のファイル本体は `SendSession$l` 283 → `HmtpClient$b` 193 の `sendFileListNative` へ進む。

静的照合・合成試験 35 件通過。[Share Engine](https://developer.huawei.com/consumer/cn/share-kit/) が案内するのは Android・Linux・Windows と Wi-Fi P2P。第三者の Mac アプリを同一 LAN の共有相手に登録する公開手順は未確認。旧 PC の要求から他の分岐や実機の Wi-Fi 切断の有無は判断できない。

## 12月20日追記　Pura 70 での通常の華為共有の探索

中国版 Pura 70（無印、HarmonyOS 7.0.0.130 SP6、华为分享 7.0.0.683）の画面を点灯し、USB は対象の特定にのみ使用した。通常アプリと異なり、検証ツールは同一 LAN の指定した1台だけに通常の探索を送り、Mac の転送ポートは通知せず、受信しても返信しなかった。

公開範囲が不明の時点と、利用者が「所有人可见（10分钟）」を選んだことを確認した後に、正順（表の上から）と逆順で各1回試した。各条件を3秒ずつ観測し、条件をまたぐ再送も除いた。数値は各条件の開始から初出までの時間（ms）で、通知は数値のある欄ごとに1件。

| 探索条件 | 範囲不明・正順 | 範囲不明・逆順 | 全員公開・正順 | 全員公開・逆順 |
|---|---:|---:|---:|---:|
| 待受のみ | なし | なし | なし | なし |
| 旧 NON・summary あり・連番なし | なし | なし | なし | なし |
| 旧 NON・summary あり・連番あり | 65 | 68 | 12 | 103 |
| 現行 CON | 237 | 112 | 18 | 125 |

- 受信した旧 NON はすべて連番・summary・ポート情報を含み、直接応答とは判定されなかった。SHARE ビットは旧 NON では全4回、現行 CON では全員公開を確認した後の2回だけ立っていた。
- 初出の通知を1件ずつ、毎回空の候補一覧で anDrop 本体の判定にかけると、旧 NON・現行 CON ともすべて単独で候補に入った。
- 4.2 HBN で想定する連番なしの NON は観測されず、連番の要否や 4.2 実機との互換性は判断できない。上表の探索試験では画面表示・接続・認証・転送は未試験。

### 旧形式だけでの TCP 接続試験

- 利用者が同じ端末を再び全員に公開した後、通常アプリとは別の検証ツールで旧形式だけを探索した。現行方式の探索送信もフォールバックも行っていない。
- 初回は検証ツールが過去の実測ポートだけを記載した通知に限定していたため、条件が合わず TCP 接続前に停止した。
- 2回目は同じ端末からの連番付き旧 NON（`mode:1`、`coapUri` なし）単独で anDrop 本体の候補判定を通過。その場で明示された共有ポートは1つで、過去の実測例とは異なった。TCP 接続が1回成立し、アプリデータを送受信せず切断した。
- 別途、合成入力で本体の送信処理が最新の通知先を起動引数に渡すことを確認した。過去の実測番号は本体の固定値ではない。
- この TCP 接続試験の時点では、通常 UI、初回認証、ファイルの承認・転送は未試験。連番なしの 4.2 HBN との互換性は未確認。

### 旧形式での開設と対応機能の応答確認

- 利用者が同じ Pura 70 の全員公開を更新した。USB は機種と LAN 上の対象の確認にのみ使用した。
- 同一 LAN 上で利用者の端末1台だけを対象に、連番付きの旧 NON のみで探索した。anDrop 本体は、同形式の通知でその都度示された唯一の共有先を候補と判定した。
- 別の検証ツールで試行ごとに新しい一時 ID を使用した。1回目は開設応答を受けて切断。2回目は新たに接続し、同一接続で開設と対応機能の両応答を受けて切断した。いずれの応答も製品と同じ判定基準を満たした。
- この旧形式限定の試験では、鍵交換・本人認証・ファイルの承認・転送、および連番なしの HarmonyOS 4.2 HBN 実機との互換性は未検証。

### 通常の Mac UI での往復転送

上記の旧形式限定試験とは別に、anDrop 通常版 `2ec648e`（`--app-store`、別 ID の独立したローカル検証用ビルド、同梱エンジン照合済み）で通常の候補選択を使った。同じ Pura 70（HarmonyOS 7.0.0.130 SP6）の純正「华为分享」を開始時に全員公開とし、往復とも同一 LAN を維持した。

| 方向 | 利用者が確認した操作と結果 | Mac の履歴 | 診断時間 |
|---|---|---|---:|
| Mac → Pura 70 | 合成テキスト1件（13 バイト）の受信確認画面で「接收」をタップし、受信を確認 | `Huawei phone 13/13 complete` | 6,055 ms |
| Pura 70 → Mac | 同じファイルを純正「华为分享」で送り返し、Mac で受信を確認 | `Huawei phone 13/13 complete` | 3,788 ms |

Mac のダウンロードフォルダに戻ったファイルは、元のファイルとバイト単位の比較でも SHA-256 でも一致した。診断時間は操作待ちを含む観測値で、転送速度の測定には使えない。

起動直後の探索中に `huawei_transport_failed`（`transport_send`、`errno 65`）が1回発生した。原因は不明だが、直後に候補を発見し、往復とも転送に成功した。通常の診断からは採用された探索形式を特定できず、旧形式だけでの転送と HarmonyOS 4.2 実機との互換性は引き続き未確認。

### 12月20日追試　Mac 側の探索を連番付き旧形式に限定

同じ Pura 70（HarmonyOS 7.0.0.130 SP6）の純正「华为分享」と、`bde2edb` を基にした別 ID のローカル検証版を使用した。Mac は現行形式（`bType=5`）の探索、応答、候補への採用を停止した。端末からの通知は `bType=0` の NON で整数の `seqNo` を持つものに限定し、Mac の送信には既存の `--protocol-v2-identity` を使用した。両ビルドとも同梱エンジンと試験対象の一致を確認した。認証と受取承認は通常の手順を維持した。

| 試行 | 条件と結果 |
|---|---|
| Mac → Pura 70 | 旧形式限定版で一覧から端末を選択。利用者が受信を確認し、Mac は 13/13 バイト完了（5,476 ms）。 |
| Pura 70 → Mac、通常待機 | 同じ検証版でスマホに Mac が表示された。送り返すと `huawei_incoming_rejected` の `undiscovered_peer` が計4回記録され、承認前に停止した。 |
| Pura 70 → Mac、探索中 | 同じ検証版で Mac の送信先一覧だけを開き、宛先を選ばずにスマホから再送。Mac で 13/13 バイト受信完了（2,057 ms）。 |
| Pura 70 → Mac、着信時の旧形式再探索 | 別 ID の再探索版は、起動直後の待機だけではスマホに Mac が表示されなかった。Mac で一覧を一度開き、閉じてから24秒後に `huawei_legacy_query_seq`、続いて `huawei_peer_discovered` を記録。受信確認を経て 13/13 バイト完了（8,450 ms）。 |

最後の試行では10秒間の候補保持期限を過ぎていた。再探索版は公開待機中の同一 LAN からの未照合の着信に対し、従来の350 ms の照合待ちの中で連番付きの旧探索を1回送る。探索は全体で3秒に1回までとし、接続元に対応する有効な旧形式の通知を必要とした。両方の受信ファイルはバイト単位でも SHA-256 でも原本と一致した。所要時間は承認待ちを含む Mac 側の診断値。

これで確認したのは Mac が連番付き旧形式だけを使ったときの往復と、いったん発見した後の再探索。スマホ内部での候補選択、初回待機だけでの発見、連番のない HarmonyOS 4.2 HBN の互換性は確認できていない。探索の制限と着信時の再探索はこの試験用の変更で、配布版の動作には含めていない。
