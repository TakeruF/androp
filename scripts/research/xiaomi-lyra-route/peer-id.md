# 通常のMiShareで、宛先と相手のアプリIDを誰が見るか

2026-12-19 JST、codex2、job38。対象は同一Wi-Fiの通常ファイル共有。判定は保存済みの純正コードと合成入力に基づく。実機での受理・拒否は観測していない。

**Mac → スマホ**　K90 5.4.4を含む7本・6版の通常受信リスナーで、Apple側のアプリIDに明示的な制限がある。Darwinのプラットフォーム値5と、製品版 `com.takeruf.anDrop` またはベータ版 `com.takeruf.anDrop.beta` がそのまま届くと、両方とも不一致で **888** を選ぶ。正しい宛先を指定しても、この判定は残る。調べた範囲に第三者が自分のIDを登録する入口は見当たらない。正規の対応にはメーカーが提供する第三者向けの許可・連携手段が必要。IDの置換による修正は行わない。

**スマホ → Mac**　同じ7本のWLAN送信コールバックにはこの判定がない。K90の下位処理は応答のステータスと相手情報を別々に読む。相手情報に宛先と同じIDを要求する証拠は得られなかった。SDK全体がanDropを受理するか、各欄を省略できるかは未確定。[先行記録](night-order.md)の `lyra_negotiate` 停止は、anDropが自分のIDを返す前の段階。逆向きの888で説明できない。

## 受信リスナーまでの照合

以下は各 `classes.dex` 先頭からの16進バイト位置。版・由来とSHA-256は[標本一覧](package-history.md)および `package_history.py` を参照。通知は `miLyraShareTransfer` の登録定数、判定はメソッド先頭、呼出は受信側の判定呼出命令、結果は拒否コードを管理クラスに渡す命令、送信はWLAN側 `onChannelConfirmV2` のメソッド先頭。

| 標本 | 通知 | 判定 | 呼出 | 結果 | 送信 |
|---|---|---|---|---|---|
| annibale 4.0.3.global | 2966b0 | i0.b 286e28 | 45a0c0 | 45a1e8 | 45c6f8 |
| 4.0.7.global | 29b37c | n0.b 286e4c | 453584 | 453712 | 455dec |
| 4.1.1 | 2a558c | n0.b 290fdc | 4783f4 | 478582 | 47ac30 |
| mist 4.13.7 | 2b1a3e | p0.b 29c80c | 48bae4 | 48bc72 | 48e360 |
| K90・venice 各5.4.4 | 3ad8a6 | g0.b 394020 | 1a1f9c | 1a2140 | 1a49bc |
| 5.5.0 | 3b9776 | E0.b 39f230 | 1a5b68 | 1a5d14 | 1a8830 |

1. K90の `LyraShareListenerService.onNotify` はリスナーを登録する。初期コールバックから `RECEIVE_FROM_LYRA`、`onStartCommand` の `service_name` → `S1.n`（3ad1fc、3ad228）→ `S1.n.u0` の `S1.v`（1c7910）へ進む。起動しただけでは受理にならない。
2. `S1.v.c0`（1c7c00）で `miShareBasic` 以外の通常転送は `J1.t`。同クラスの `B` が `J1.d` を作り（1a58b4）、`f` がリスナー登録（1a5962）。`K1.p.w` が保留中の確認を再配信（1aba40）する。4.0.3でも `a3/d.C0 → s2/r.G,f → s2/d`。OneHop専用のリスナーから推定していない。
3. `J1.d.onChannelConfirmV2` は `g0.b` を呼ぶ。`getAppPackage` と `getDevicePlatformType`（394030、394038）からAppleの場合に **空でなく、`com.xiaomi.hyperConnect` で始まり、プラットフォームが5** という条件を評価する（39406a–394090）。大文字小文字を区別する前方一致。別プラットフォームの判定はDarwinに適用されない。偽なら1a1fa8で888をセットし受理処理を飛ばす。`K1.p.q → A` からExpressの `confirmChannel`（1abace）へ渡す。888はこの層のコードで、通信上の値や画面のエラー表示との一致は未確認。真でも利用状況、正規の認証・利用者確認などが別途必要。

## どの欄をどこまで確認したか

| 層 | 値と役割 | 根拠と限界 |
|---|---|---|
| 広告・同期 | [広告](../../../Sources/lyra_advertise.py)の `_lyra-mdns._udp`、機能番号 `00270525`、媒体128。同期の端末情報は欄2が短い端末ID、5がMacBook種別14、6が表示名 | 合成TXTと同期で一致。K90の端末種別11～17がApple宛先の選択に使われる。14はアプリのプラットフォーム値5とは別 |
| 宛先 | 交渉の欄4とサービス要求の欄2。Android宛は `com.miui.mishare.connectivity:miLyraShareTransfer`、Apple宛は `com.xiaomi.hyperConnect:miLyraShareTransfer` | K90 `J1.q.e/M`（1a5394、1a5522、1a5532）。[anDrop](../../../Sources/lyra_channel.py)は受信で両宛先を認識し、途中の変更は拒否。旧4.xにもApple分岐がある |
| 発信元・応答元 | サービス要求の欄3、応答の欄2の中にある `UserInfo`。内側の欄1がプラットフォーム、2がアプリID。anDropはどちらの役でも5と実行中の自分のID、欄5にExpress用データを入れる | [起動側](../../../Sources/main.swift)は `Resources/Engine/anDropEngine` を使う。通常の埋め込み配置で `bundle_id()` が読むホストIDをメモリ上だけで再現。通常呼出しはIDを上書きしない。欄3の署名情報の要否、欄4・5の実際のペイロードと必須性は確定していない |
| ファイル提示 | [送信](../../../Sources/lyra_transfer.py)の `FileSendRequest` 欄2は表示名、7は `androidAction`、10は `pkgName`。欄10にも自分のIDが入る | K90 `T1.l.G`（1c9492、1c94be）と `U1.h.p/c`（1cd1f0、1cd008、1cd0b8）ではTapデータがなければ7・10は不要。受信 `S1.j.y`（1c5b68–1c5c42）は通常クリックでAppleかつ本体の版欄14が1未満ならTap解釈を省き、`F` が一覧を読む（1c6214）。anDropの外側の版1と本体の省略値0を区別。4.0.3の通常一覧読出は140d1a、4.13.7には既に本体版の判定（14b3b8）がある |

### K90のMiConnect 6.0.456.10での裏付け

- `mi_connect_service.apk` 内の `lib/arm64-v8a/libmicontinuity.so` のファイル位置。要求では615a9cがサービス名の欄2、615ac4がデータ欄3。応答では615fd4、615fdc→615ff4→79c540、616008でステータス欄1、データ欄2、版欄3に対応する。送信側 `LogiStateRequestRemoteConfirm::HandleReceiveConnectData` は5dac10–5dac40で版を保存し、空のデータならコピーだけを飛ばし、非ゼロのステータスは失敗側に分岐する。空で後続を通れるとまでは言えない。
- 同ライブラリの `UserInfoProto.UserInfo.appId`（fc0e2）は70581c–705838で欄2。欄1のタグ8は705800→79ebb0。受信側 `ChannelServerHandler::HandleServerConfirm`（68d0e4）と送信側 `ChannelClientHandler::HandleConfirmRequired` 内の処理（68a580→7c1f18）が同じ変換（7044cc）を使う。704508–70452cでIDは構造体の+4へ最大127バイト、整数は+132へ入る。JNI側の `setAppId`、`setPlatformType` に渡す位置も128バイト離れる（531d10、531d74）。
- 同APKのDEXでは `ChannelListenerProxy.onChannelConfirm` が `ConfirmInfoInner.getAppInfo().getAppId()/getPlatformType()` を読み（2c4fb2、2c4fd2）、`ConfirmInfoV2` の `mAppPackage/mDevicePlatformType` に渡す（2c4ffc→2cd232、2cd23a）。`ServiceName.parse` は別引数（2c5012）。V2通知は2c501a。端末種別も別（2c4ff2）。MiShare側の受け渡しにはContinuity SDKとExpress JNIが介在する。全中間処理での値の保存や実際の通信列は未実証。旧版のMiConnectは今回の照合対象外。

### スマホ送信時のMac応答

K90の `J1.q$b.onChannelConfirmV2`（1a49bc）は確認情報を保持し、1a4a2c–1a4a2eでチャネル確認コード0を管理側へ渡す。7本の対応メソッド内に受信側の判定呼出・ID比較・条件分岐はない。この結果はファイル受諾を示さない。チャネル作成後も `J1.s.a` は端末IDから `DeviceInfo` を必要とする（1a56ec）。anDropはサービス応答でステータス0・自分の情報・版1を返す。純正が期待する相手情報の完全な形式や宛先とIDの一致要否は下位SDKも含めて未確定。

実際のファイル判断はさらに後。`FileSendRequestResponse` は欄1が要求ID、2がタスクID、3が拒否理由。K90 `T1.l.A`（1c9380）は拒否理由を読む。4.0.3の `b3/g0.p0`（1eaeb4）も同様。[Mac受信](../../../Sources/lyra_receive.py)は利用者の判断に従い要求IDと拒否理由を返す。この応答にアプリID欄はない。

## Mac送信時の診断の読み方

2026-12-20 JST、job67。通常の送信で同じ転送IDの `lan_step` と `lan_outcome` を組にして読む。画面の状態、認証、承認、受理条件、再送や保存の処理は変更していない。

| 診断 | 確認できること |
|---|---|
| 各段階の `failed` / `timeout` | 接続失敗・切断・時間切れや、既存の検査に通らなかった応答。これだけで相手の拒否とは判定できない |
| `lyra_service/peer_error` | ファイル提示前。セッション照合と暗号化レコードの認証を通過した既知の形式で、サービス応答の欄1に非ゼロの整数が明示された。欄2は省略またはバイト列、欄3は省略または1。原因やアプリID判定との関係は不明。純正内部の888が通信に載るとは仮定しない |
| `approval/declined` | 提示後のタグ2で要求IDが一致し、タスクIDは省略または一致。既知の枠と版（既定値0または1）で[確認済みの拒否理由1](../virtual-union/xiaomi-proto.md)を受信。合成試験では受信側の拒否と確認期限切れが同じ応答になり、操作は特定できない |
| Express以降の `peer_error` | タグ3・4・5による中止、または従来から停止扱いの応答で理由・版・任意欄などが不明または不整合。要求IDの欠落・不一致や重複欄など、従来の検査で失敗するものは引き続き `failed` |

[合成試験](../../../tests/test_lyra_rejection_stage.py)は `.venv/bin/python -B -m unittest tests.test_lyra_rejection_stage` で再現できる。相手の値や例外文は診断に追加しない。実機の応答や通常画面での送受信成否は未確認。

## 再検査と自IDの検証

初回調査ではリポジトリ直下で[独立試験](peer-id.py)10件と既存3件が通過。APKはハッシュ照合後に静的に読んだ。経路はメモリ内のキュー、ホスト情報は合成値。ファイル送信は要求の組み立て直後で停止。設定・実端末・電波・実際の同意操作・転送成否は対象外。

```sh
.venv/bin/python -B scripts/research/xiaomi-lyra-route/peer-id.py
.venv/bin/python -B -m unittest \
  tests.test_lyra_night_dex.MiShareCallSites.test_destination_from_share_task_and_sdk_across_versions \
  tests.test_lyra_night_dex.MiShareCallSites.test_service_separator_reaches_native_client_and_listener \
  tests.test_lyra_channel.ChannelTests.test_sender_rejects_apple_destination_in_reply
```

- 通常配置の両IDでサービス要求・応答・ファイル提示を確認。不正な自IDは送出前、宛先の途中変更はサービス段階で拒否。Mac側の相手ID長は0・129バイトで拒否、1・127・128で通過。これはanDropの入力条件。MiConnectのコピー長と同じ意味ではない。

**2026-12-20 自IDの再検証**　`.venv/bin/python -B scripts/research/xiaomi-lyra-route/peer-id.py Synthetic` の合成試験5件のみを実行し、全件通過。通常配置の `bundle_id()` は製品版・ベータ版の各ホストIDと、形式に合う127バイトの合成IDをそのまま返す。配置不正、128バイトの自ID、ホストと異なる明示IDは拒否する。送受信とも `lyra_sync` で停止し、最初のメッセージも送らない。

通常配置の製品版・ベータ版が伝えるIDは従来と同じで、この修正は相手側の受理・拒否に影響しない。K90 5.4.4の既存調査で示した888の条件は残る。

**2026-12-19 実機報告（UTC+8）**　Redmi K90 Pro Max 5.5.2ではMacの候補一覧が空で、選択後の判定への到達は未確認。スマホ → Macの `lyra_negotiate` 停止の原因も未確定。

**2026-12-20 仮想試験（JST）**　[報告と同じ版名の5.5.2での検証](k90-pro-max-552.md)では、Android 16・17とも純正の受信判定が製品版・ベータ版の両IDに `false` を返した。内部コード888と実機での受理・拒否は未実測。
