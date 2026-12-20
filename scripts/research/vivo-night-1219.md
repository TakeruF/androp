# vivo の LAN 接続確認とスマホ発の共有　2026-12-19

中国版 X300 Pro（PD2502_A_16.0.28.20.W10.V000L1）の ConnBase 3111、PcSuite 60011、VivoShare 5.0.60000.1 と Mac 版办公套件 7.2.1 が対象。**未連携の PC に対してスマホが接続確認を出せる条件付きの処理はある。標準状態でその条件が揃うか、ファイルの受信許可まで進むかは未確認。** iQOO の別 ROM には適用を断定しない。

[要求のデコード](vivo-request-14024.md)と[合成通知からの処理](vivo-wlan-14023.md)の間を、純正 APK の命令、呼び出し先、分岐先で追った。位置は各メソッド先頭から数えた 16 ビット単位の十六進数。検査はハッシュ固定のコードを読み、anDrop が生成した要求と合成した状態値で個別の条件分岐を評価する。OS の戻り値は仮定であり、Android や Binder、認証、画面の実行結果は含まない。

## Mac からスマホの接続確認まで

1. ConnBase の `d7.d$b.handleMessage` は UDP 2200 で端末 ID、版 4、ポート 10179 を広告する。WLAN 用の接続先は送信元 IP の 10191。既存の探索と手動要求は同じ一時 PC ID を使う。要求の `bytes=[0]` は `n5.u2$b.onReceivedPayload → z0 → u0` に進む。`extra_info="{}"` は自動接続を指定しない。画面消灯時の自動要求を止める `a1` と、探索自体が可能な条件は別に扱う。
2. `u0` はコールバックを検索し、必要時に `finddevice.c.w` を経て再検索する。`ConnectSessionManagerImpl.D → F` で端末 ID とサービスに対応するセッションを作れなければ終了する。通信相手の IP とソケットを保持し、`0116` で純正の認証判定を呼ぶ。失敗時は `f1(28)` を呼び `0126` で終了。継続時は PC 種別 4、名前、一時 ID、IP、追加情報等を通知に組み立てる。空の `open_Id` は同一アカウント扱いにならない。
3. `u0@01cb → w4.t.b` はスキャナーと通知担当のオブジェクト、`getServiceScanner().D(service)` の登録を必要とする。`finddevice.c.O → v` には有効性・利用資格の判定がある。Suite の登録がなければ通知できない。BLE スキャナーへの参照だけでは無線通信の発生は分からない。通知の成否にかかわらず呼び出し元はソケット管理とタイマー設定に進む。無応答から承認待ちとは判定できない。
4. `q7.e.r` は種別 3、`config_json`、時刻を詰める。宛先パッケージが必要で、`q7.e$b.i` が `SCAN_RESULT_SERVICE` に接続する。未接続なら一旦キューに入り、`onServiceConnected → n → l` で再処理する。生きた Binder に対する `l@007e` が `IFoundDevice.onDevice` を呼ぶ。PcSuite の `FoundDeviceService`、SDK の種別 3 配信、登録済みの `PcSuiteApplication$f.onFoundService` を経て、`businessName` が空の通常要求は `00dc` で `startConnect` に届く。
5. [スマホの画面処理](vivo-phone-entry-60011.md)で、新規接続、端末の所有者ユーザー、通常分岐の `F1.g.S()=false`、待機状態 `-1`、同一アカウント判定が偽、`connectType=0`、`PcSuiteApplication.S()=false`、`F1.y.N()=false`、既存ダイアログなしを前提にすると、`ConnectControlModel$10.run` が同意と拒否のリスナーを設定する。`i2.h.B` が再度状態とダイアログの存在・未表示を確認し、`0091` で `Dialog.show` を呼ぶ。実際の描画、本人の選択、ペアリング、ファイル許可は各々未確認。

[Mac 版の手動操作](vivo-mac-entry-721.md)も再照合した。未ログインでは候補を消去し、オンライン時は QR、オフライン時は USB に進む。この版で未連携のまま通常画面から LAN 送信を完了できる根拠は得られなかった。

## 実装した応答差分

| 純正の条件 | 応答 | ベータ版の通常の送信先一覧 | 診断コード |
| --- | --- | --- | --- |
| 通常分岐で状態 1、または状態 0 で別端末の接続中か接続情報なし | `rejectBusyConnect` の 11 | 送信先が使用中 | `vivo_request_phone_busy` |
| 通常分岐で状態 50、クラウド転送中 | `rejectCloudBusyConnect` の 13 | 送信先がクラウド転送中 | `vivo_request_phone_cloud_busy` |
| ConnBase が認証失敗で要求を終了 | 28 | 送信先で認証失敗 | `vivo_request_phone_auth_failed` |
| [スマホ側からの明示拒否](vivo-pc-link.md) | 2 | 相手が接続要求を拒否 | `vivo_request_declined` |
| Mac 内で別の要求が進行中 | 送信前に Mac で判定 | この Mac で別の要求を処理中 | `vivo_request_busy` |

同じ端末への接続が既に進行中の場合は既存処理を継続する分岐がある。11 と 13 は SDK の `rejectConnectionParamError` からアプリの権限・対象セッションを確認し、`l5.c.D → n5.u2.D → f1` へ進む。`u6.c.run` は送信時に端末自身の ID を `target_id` に入れる。

第 1 巡で[デコーダー](../../Sources/vivo_connbase.py)が Suite 限定で 11・13・28 を識別できるようになった。第 2 巡では[要求処理](../../Sources/vivo_request.py)が 11・13 を Mac 内の競合、28 を明示拒否にまとめていたことを合成試験で再現し、上表のように分離した。送信元 ID の完全一致、サービス、フレーム検査を維持し、不一致は `mismatch`、未定義値は `unexpected` で停止する。最初の応答で終了し、再送・信頼登録・アップロードを行わない。正規の利用者確認と認証が前提で、応答だけから実際の画面操作や本人性は確認できない。

[送信先一覧](../../Sources/main.swift)は選択・確認後の要求だけを追跡する。送信直前に使用済み候補が消えても応答待ちを続け、同じアドレスに別の候補 ID が現れた場合や待受に戻った場合は前の表示を消す。終了済み・別要求の通知で上書きしない。[英語と簡体字中国語](../../Sources/Localization.swift)で区別し、[診断](../../Sources/Diagnostics.swift)には固定の段階コードだけを渡す。通常版、受信側の案内、探索と初回要求の形式は変更していない。

### 接続要求を送った後の経路失効（12 月 20 日追記）

最後の候補を使うと一覧の経路監視が止まり、探索側が経路を失効させた後も、遅れて届いた同意が画面用イベントの `accepted` になっていた。[要求の応答待ち](../../Sources/vivo_request.py)では最初の 1 フレームだけを読み、[同じ LAN 経路の確認](../../Sources/vivo_native.py)を待機中は 5 秒ごと、返答の判定前にも行う。元のインターフェース、ローカルアドレス、ネットワーク、送信元への経路の一意性を確認できなければ `expired` で終了し、一覧の開き直しを案内する。経路が変わらなければ、候補の表示期限を過ぎても送信後の応答期限は 35 秒のまま。

[合成試験](../../tests/test_vivo_request.py)では、応答が途中で止まり経路が消えた例で、旧処理の無応答から経路失効に変わった。再探索後も古い選択では接続できず、新しい候補を選んで確認した場合だけ再度要求できた。経路の一致は本人確認やファイル送信の許可を示さない。

## スマホの通常共有から Mac へ

1. VivoShare の `ShareServiceProxy.onBind → queryBinder → IVivoShareWholeService` に候補通知の登録、`startScan()`、`startTransmit(id, Intent)` がある。探索は `VivoShareServicePool.N0 → e7.j.f1 → ShareLinkService.f1` に届く。国内版で `onlineId >= 1` の場合、`ConnectBaseService.n0/m0` が `com.vivo.share.CONNECT_PC` をチャネル 1 で広告・探索する。探索の同一アカウント照合はオフ。別途 `t6.a.d` がアプリ利用許可を非同期に確認し、条件により純正の `openAuthorization` に進む。
2. ConnBase の `m5.l.o` はサービス一致と自端末除外を確認。`ConnectBaseService$b.onFound` は 11 文字を除外し、12 文字なら区切りを挿入する。`Device.t` は種別 4、機能 0 と 3 を設定する。新規候補は `connect.c.o → b` でキャッシュに入り、登録済みの監視先に `ShareLinkService.M0` が機能の共通部分を通知する。機能 0 では `a7.a$d → e7.j.y0 → e7.c.c` のイベント 1000 から `e7.b.f` の `IDeviceCallback.onDeviceDiscoveryV2` へ進む。anDrop は確認済みの相手に一時 ID 12 桁の PC 応答を返す。
3. 送信時は `VivoShareServicePool.P0` が候補を照合する。送信可能で HTTP 待受ポートの確保に成功すると、`$s.run` の種別 4 は接続済み PC 一覧の参照より先に `e7.j.J0` に進む。`pcConnectByConnectBase` で再照合し、`S0` で占有できた場合に `ConnectBaseService.Q` が選んだポート、チャネル 1、待ち時間 10 秒で接続を要求する。応答も `n5.u2.t0` で端末 ID とサービスに対応するセッションが必要。PC 連携用の承認とは別の経路である。

### 同一 Wi-Fi での取得と完了判定（12 月 20 日追記）

**純正実行（既報）**　[仮想 Android 16・17](rom-share.md) で模擬通知から PC 候補を登録。別試験で X300 Pro の純正処理が作った要求と ZIP を Mac 内で再生し、保存した 2 件の SHA-256 が一致した。

**純正コードの静的条件**　上記の 10 秒は接続オプション。接続結果通知 `e7.j.w0` は結果待ちの 30 秒を解除し、送信時に別の 30 秒を予約する。WSS の `onConnect` が解除するのは予約済みの後者だけ。`sendRequest` の ACK（5 秒待ち）は一覧の受領まで。

**[ベータ版の GET 条件](../../Sources/vivo_receive.py)**　正規の認証と相手選択が前提。Mac で直近 15 秒の探索に一度だけ応答を許可し、応答後 30 秒以内に同じ送信元・ID の `CONNECT_PC` 要求を照合。WSS の版 1 交渉・一覧検査（計 20 秒以内）、別途の受信承認（30 秒以内）、空き容量・経路・WSS の再確認を経て、同じタスクの HTTPS `GET /download` に進む。IP・ポート（8080〜8084 の指定値、省略時 8080）・証明書は WSS と同一。証明書だけでは本人性は分からない。

**[修正と合成試験](../../Sources/vivo_pc.py)**

- **許可待ち**　`onConnect` 先行時は一覧 ACK 後もタイマーが残り、Mac の期限の 210 ms 前に中断した例がある（仮想時刻）。中止・切断を検知済みなら確認を出さず、待機中の拒否・中止・期限切れも返信前に確定する。
- **早期切断**　HTTP EOF 前に CLOSE 返信を止めた 5 条件で、保存は各 2 件から 0 件に。中止と同時に GET が始まった例でも保存は 0 件。ZIP 全量到着だけでは EOF としない。EOF 後の検証中に WSS が閉じた場合、実際の CLOSE 1000 と全件の一覧照合・CRC 検査・保存・読み戻しが必要。保存後も閉鎖理由が不明なら最大 2 秒で判定を打ち切り失敗とする。
- **保存と応答**　2 件中、途中中止で 1 件、Mac の完了通知（`status` の `"1"`）の書き込み失敗で 2 件が残った。再承認して再送すると同名分は別名で増える。通知を書ければ相手の `ack:2:status` が 2 秒以内に届かなくても Mac は完了できる。
- **片側成功**　スマホ役の試験送信器 `send_pc_offer` は早期終了を読むと次の書き込みを止める（GET 前なら 0 バイト）。完了 ACK は返さない。完了通知の到達直後に Mac の書き込みが失敗すると送信側だけ、EOF 到達直後に送信側の書き込みが失敗すると受信側だけ成功した。

**製品の Mac → vivo は接続要求と初回応答まで。** ファイル送信には進まない。標準状態でのサービス・許可、OS 共有画面の候補表示と選択内容の引き渡し、実機での通知順・認証・双方向の保存と相手の完了は未確認。

一覧・確認待ち・制御順序・保存の単体試験 64 件が通過。時刻例と片側障害は別の合成試験。

```sh
(cd tests && ../.venv/bin/python -B -m unittest -q test_vivo_pc_control_order test_vivo_pc_transfer \
  test_vivo_pc_withdraw test_vivo_pc_offer_limit test_vivo_pc_archive test_vivo_pc_document_labels)
```

## 第 2 巡のローカル再検証

修正前は合成した 11・13・28 の 3 ケースが表示用イベントと診断コードの照合で失敗した。修正後は下記の 47 件が成功。合成ストリームで通常のエンジンから送信先一覧へ渡す 4 種の応答、Mac 内の競合、待受復帰時の中断、旧 ID の失効を確認し、Swift の 2 言語の文言と診断コードは静的に照合した。[ベータホスト試験](../../tests/ui/BetaReceiverTests.swift)にも同じイベント列と ID 変更・遅延応答の検査を追加した。今回はビルド、GUI 試験、実機での認証・双方向転送は実施していない。

```sh
(cd tests && ../.venv/bin/python -B -m unittest test_vivo_connbase test_vivo_discovery test_vivo_suite_replies)
.venv/bin/python -B -m unittest discover -s tests -p 'test_vivo_request.py' -k local_busy -k return_to_listening -k consent -k beta_only -k no_sent -k pending_selection
.venv/bin/python -B -m unittest discover -s tests -p 'test_vivo_native.py' -k picker -k query_is_limited -k selection_expires -k changed_route_and_conflicts -k prompts_cannot_start -k idle_watch -k probe_marker
.venv/bin/python -B -m unittest discover -s tests -p 'test_beta_receiver.py' -k vivo_suite_picker_codes
```

## 第 1 巡のローカル再検証

リポジトリ直下で実行。純正 3 APK の 141 メソッド・454 箇所と合成入力による 74 分岐例、Mac 版の画面定義が一致。拒否値、状態分岐、表示呼び出しの期待値をメモリ上で個別に変えた対照 3 件はすべて不一致を検出した。単体試験は 42 件成功。[追加試験](../../tests/test_vivo_suite_replies.py)は分割・連結、途中切断、未知値、別サービス、ID 違い、確認前と選択の再利用も扱う。

```sh
.venv/bin/python -B scripts/research/vivo-night-check.py build/rom-compare-14020/vivo --mac
(cd tests && ../.venv/bin/python -B -m unittest test_vivo_connbase test_vivo_discovery test_vivo_suite_replies)
.venv/bin/python -B -m unittest discover -s tests -p 'test_vivo_native.py' -k picker -k query_is_limited -k supported_request -k initial_messages -k selection_expires -k changed_route_and_conflicts -k prompts_cannot_start -k idle_watch -k probe_marker
```
