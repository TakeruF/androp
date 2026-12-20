# HONOR 通常共有の候補が現れる条件と消える条件

2026-12-19 JST。中国版 BKQ の HnNearby 16.0.0.21、HonorShare 17.0.0.24 と HonorConnect 1.0.1662 arm64 の静的照合。試験は合成データのみ。[前回](honor-pc-14027.md)の仮想端末での通知・表示名・初回要求の間に残っていた分岐を確認した。純正アプリの起動、設定・利用者情報の参照、実機での表示・通信の確認はしていない。

## スマホで Mac を選ぶまで

1. 画面点灯、Bluetooth、共有サービスの公開、同じ LAN 上での探索が前提。[前回の探索試験](virtual-union/codec/HonorDispatch.java)のリスナーは候補をその場で記録していた。純正の `c2.W → na2.d → mb1.d` の後は `NearbyController$i` が要約 ID をメッセージ 1102 で送り、ハンドラーが `DeviceStore` を引き直す。候補が残り、公開側の値が −1 ではなく、DTCP と共有サービスのリスナーが有効な場合に通知が進む。種別10用の接続判定は種別7に適用されない。
2. `WidgetService.onDeviceFound` は冒頭の `v0.n.Q` で MagicRing との重複を調べる。種別7では空でない Bluetooth アドレスが登録済みのものと一致すると通常通知前に戻る。空ならこの重複判定は偽。端末上の利用同意、登録済み画面コールバック、通常の NearbyDevice、表示中の共有ビューが必要。メッセージ2から `InstantshareView.j` の非循環分岐を通り、一覧とグリッドのどちらも要約 ID で重複を調べ、新規項目を追加する。後段の別の Share API の種別7除外はここには掛からない。
3. **表示とタップ後の送信は別判定。** 通常の URI 経路 `InstantshareView.r` は最低版 0 を渡し、`g0$b.b` は URI リストが空ならメッセージ5でビューを無効にする。第三者共有の `s` は最低版を引数から渡す。anDrop の 0x57 は Nearby 版5・種別7。非 MTA・非循環の `g0$b.z` は最低版が指定され版5を超えると送信を止める。版の書き換えはしない。
4. `ContentUsersItemView.q` の送信操作 200 を受ける `g0$b.e` は、経路選択より先に `DeviceP2PManager.isWifiP2PDisabled` を確認する。真ならメッセージ31を出して戻る。これは端末側の禁止判定で、WLAN 共有に Wi-Fi 切り替えが必要という意味ではない。偽でもビューと SendBean が必要で、プライバシー処理への分岐がある。通常の直接分岐は `prepareSend → send`。DTCP 側の `SendSession.E1/G1` が再度端末表と探索経路を確認する。WLAN のみならチャンネル8へ進む。経路が空なら止まる。BLE 併用時の選択は[別条件](honor-lan-entry.md)。

### 一度の返信は30秒の掲載を保証しない

`na2.p` は通常の PC に対して `na2.i` 後に生存確認を予約する。`c2.d0` が決める間隔は 4,000〜10,000 ms。`InnerNearbyDevice.removeTimeoutDisInfo` は確認時に最終更新から **間隔以上** の経路を除く。合成時計で両端の直前・一致・直後、更新あり、別経路ありの計10通りを照合した。実際の表示秒数には処理遅延や他経路も影響する。

全経路消失で `na2.e → mb1.e → 1103 → onDeviceLost`。共有側の `WidgetService.h` は状態管理表にある相手に消失フラグを立て、表にない通常候補では消失通知からメッセージ4、`InstantshareView.H → W.f` で項目を外す。表示が残っても送信時の経路を保証しない。

[anDrop の30秒](../../Sources/honor_contact.py)は接続待ちの上限。**スマホの通常共有画面を先に開き、Mac で一度許可したら、表示された anDrop をすぐ選ぶ**のがこの分岐に沿った確認手順。掲載や転送の実証はまだない。許可を自動延長せず、返信は1回のまま。次の画面改修では「30秒以内に選択」を接続待ちの説明と分ける。今回の編集範囲外の Swift は変更していない。

## Mac がスマホを探す方向

- 受信待機中の `yo$g.onRequestReceived` は PC 種別7を許す。安定した内部状態1に限り、履歴もアカウント属性もない要求がこの判定を通る。状態0は既知相手、2は履歴または追加照合で、属性がなければ履歴に戻る。3で属性がない場合は `yo.D` が偽を返す。−1は停止。[全員公開の表示](honor-phone-visibility.md)と内部状態の一致は実機未確認。スマホからの GET だけでは受信待機を判断できない。
- Mac 純正の `libhonorshare` は WLAN で `ReportDevice` に進む。公開制限ビットがある場合は追加のアカウント・既知相手判定を持つ。新規登録時は `FillInnerDevice` がコンパクト属性3を `SetBtName` に渡し、0x127c90 の `GetBtName` で空なら 0x127e94 の破棄側へ進み、0x127ca8 の `AddDeviceToTable` に届かない。ニックネームは別属性。Mac の UI は通知された要約 ID で既存候補を更新または追加する。
- [修正](../../Sources/honor_native.py)では、名前のない応答も「応答あり」として残し、個別照会は制限なしの STA 応答で、既知形式の6バイト公開 ID と空でない BtName が一つずつある場合に限定した。0x0f 内の任意属性を長さで読み飛ばし、名前自体は復元・保存しない。同じ IP・トークンでも ID 変化や名前欠落があれば、予約、照会中のトークン、再確認済み表示を取り消す。比較用の乱数付きダイジェストは一覧を閉じると破棄する。認証・信頼登録・ファイル宛先には使わない。
- [合成試験](../../tests/test_honor_native.py)では修正前に不完全な応答が個別照会枠4件を占有し、公開 ID が変わっても再確認済みになった。修正後は同じ不完全な入力による個別照会0件。後から来た名前付きの候補は再照会でき、異なる ID へ確認を引き継がない。未確認の広告形式では応答の観測までにとどまる。

### 第2巡　名前の一時欠落と送信元の上限

通常の送信先一覧を開き、同一 LAN の模擬端末が現在の一斉探索に応答する条件で比較した。表の件数は Mac が送った個別照会。修正後はその全件で、同じ送信元・公開 ID・個別照会トークンを持つ名前付き応答を返し、一覧への通知に `honor_rechecked` が含まれることも確認した。

| 合成した応答の順序 | 第2巡の修正前 | 修正後 |
|---|---:|---:|
| 同一 IP・同一 ID で名前あり → なし → あり | 0回 | 1回 |
| 名前なし16台 → 名前付き1台 | 0回 | 1回 |
| 名前なし16台 → 名前付き4台 | 0回 | 4回 |
| 名前なし16台 → 公開制限あり1台 | 0回・制限表示なし | 0回・制限表示あり |

名前が欠けた時点で予約・照会中のトークン・再確認済み表示を取り消し、比較用のダイジェストは残す。同じ ID の名前が戻れば未送信の分だけ再予約する。別 ID や照合不能な属性が途中に入った場合は同じ一斉探索の遅延応答では復帰させない。公開制限も次の一斉探索への応答まで維持する。

送信元は照会履歴を含め最大16件。満席なら名前付きの候補や公開制限のために、観測だけの枠を一つ譲る。16件とも保護対象なら新しい送信元は追加しない。個別照会は同一 IP に1回、一覧全体で最大4回。応答は送信後2秒未満に限り、探索開始から25秒で表示も破棄する。

[合成試験](../../tests/test_honor_native.py)では名前欠落4形式、STA 値2種、他の名前なし端末0・15・16・17・64・128台、到着順3種の144通りすべてで対象の1台を再確認した。別 IP、古いトークン、期限一致、一覧を閉じた後の再探索も検査した。結果は Mac 側の探索表示まで。実機での発見率、選択可能なファイル宛先、認証や転送の成否は未確認。

## 通常の未ペアリング端末と認証

[既存の SDK 調査](honor-sdk-assessment.md)の範囲では、Android の通常共有はファイルを純正画面に渡す入口で、Nearby・DTCP のサービスには署名・特権権限がある。Finder 拡張からの送信先選択も公式アプリ内で完結する。Mac の共有タスクは `global.getSdkInstance().SendIPCMsgCreateTask` 経由。共有プラグインは `libhonorshare` の Publish、RegisterReceiveListener、SendFile を参照し、両ライブラリから DeviceAuthSDK への直接依存はない。

プラグインの 0x4489c から 0x430d8 で呼ぶ引数なしの `DtcpApi::StartAuthentication()` は、受信プレビュー処理中のログイン済み分岐にある。内部では DTCP サービス、Nearby アダプター、Nearby サービス、ResourceManager へ進み、アダプターと既存の内部端末オブジェクトの欠落を判定する。未ログイン時にこの呼び出しを通らずプレビュー処理が進むことから、初回接続の認証不要とは判断できない。第三者が初回要求を渡し、正規の保護応答や認証済みセッションを受け取る公開 API・配布許諾は手元の資料で確認できなかった。

次工程は HONOR が第三者の macOS アプリに許諾する初回認証と DTCP の連携手段、必要な署名・権限および未連携機器の対応条件の確認。正規の認証後、同じ接続でプレビュー、利用者の承認、保存、内容一致、完了通知を両方向で検証する。探索応答やユーザーの受信確認で初回認証を代用しない。

## 再実行

リポジトリ直下で実行する。第2巡は次の合成試験のみを実施した。受信側は実ソケットで UDP を送受信する試験を除いた。

~~~sh
.venv/bin/python -B scripts/research/honor_lan_entry.py
.venv/bin/python -B -m unittest tests.test_honor_native tests.test_honor_discovery tests.test_honor_apple tests.test_honor_opening tests.test_honor_ble tests.test_honor_route tests.test_honor_dtcp
.venv/bin/python -B -m unittest discover -s tests -p 'test_honor_responder.py' -k test_only -k test_excludes -k test_restriction -k test_no_ -k test_bounded -k test_approval -k test_send_error -k test_user_field -k test_reply_framing
~~~

前巡の[静的検査](honor-night.py)は `.venv/bin/python -B scripts/research/honor-night.py` で手元の固定 APK 2件と Mac バンドルのコードを読み、ハッシュ・呼び出し位置・分岐を照合する。時計試験はこの比較条件を使ったモデルで、Android の実行結果ではない。
