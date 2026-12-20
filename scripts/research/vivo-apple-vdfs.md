# vivo 互伝の Apple 端末向け探索と同一 LAN 転送

2026-12-18 JST。通常の共有画面から相手を選ぶ方式を調べた。[vivo の X200s FAQ 第 7 項](https://www.vivo.com.cn/service/questions/all?categoryId=158&questionId=1913)は、一部機種で内蔵の vivo 互伝と iPhone アプリ 5.0 以降の間で双方向に送信する手順を案内している。第 8 項の NFC、第 9 項の同一アカウントによる双機連携、[Mac 版 PC Suite の探索](vivo-apple-discovery.md)は対象外。

**初回調査時点**　この節ではスマホの広告の分類を扱う。14018 の LAN 探索と認証後の送信試験は末尾に記載した。 別の共有先として表示せず、接続や広告送信も開始しない。下記の通信状態は純正コードの静的解析による。実機での送受信、ユーザー承認、macOS の無線出力は未検証。

## 検証元

[iQOO canoe の公開 ROM](https://github.com/el-vertedero/iqoo_canoe_dump/tree/qssi_64-user-17-CP2A.260330.023-260521075149-release-keys/system/system) の同じツリーで 3 パッケージを照合した。第三者のアーカイブで、VivoShare は海外試験版。中国向け製品版での採用状況は不明。ツリーの SHA は `e73f73042dee4591810c3727bb2d7d84b233bd96`。

| パッケージ | 版 | APK の SHA-256 |
| --- | --- | --- |
| `priv-app/VivoShare/VivoShare.apk` | 5.0.61000.1_V2_0511_ex_fortest (2047003) | `792fb5799bbb915226ac3119bc40c5f3b4c5b1d7cd6ca4ee5e3b4d4de5ab5dbc` |
| `app/vdfs/vdfs.apk` | 3.0.8.0 (30000800) | `9aea8255882a00186bb4d8f37147dcfbba204b6ee20217cb47cff9c935ab10af` |
| `priv-app/ConnBase/ConnBase.apk` | 3.0.8.0 (3080) | `14fa60d71a39032f8bb45558a97190ffe974b93205fb63332a293c03ef1966d6` |

`apksigner` で 3 件とも署名と証明書 SHA-256 `bcc35d4d3606f154f0402ab7634e8490c0b244c2675c3c6238986987024f0c02` を照合。`aapt` のメタデータは VDFS サービス版 25、ConnBase SDK 版 11。VivoShare `n2/f` の判定はそれぞれ 13 以上、6 以上。JADX 1.5.7 の復元エラーは表の順に 84、10、18 件。誤復元のあった転送分岐は下記の通り DEX でも確認した。APK や復元ソースは配布しない。

## Android から Mac に届く広告

1. VivoShare `p2/b` 318、961、1081、1111 行は `com.vivo.share.device.IOS` の広告の開始・停止。VDFS `k2/l1.n` は画面点灯と BLE 有効を確認して ConnBase に渡す。
2. ConnBase `assets/advertising_version.json` の `common_mapping` はこの共有サービスをビット 10 に割り当てる。`com/vivo/connbase/advertise/i.f,k` はメーカー ID 2103 (0x0837) に 24 バイトを載せ、先頭 `85`、8–9 番目の 2 バイトにサービス群、23 番目の最下位ビットに共有スイッチを格納する。添字は 0 始まり。`i.g` は同じメーカー ID に 14 バイトのスキャン応答を載せる。`V3AdvertiseParser.f` は同じ ID の複数レコードを順に連結する。
3. `com/vivo/handoff/core/o5/a` 31、157–166、201–207 行と `LeDiscoveryProxy` 664 行ではセッションを残したまま共有スイッチを変える。サービスのビットだけでは有効か判定できない。`V3AdvertiseParser` 自体も Android 向けサービスとしての転送を除外している。
4. [anDrop の分類](../../Sources/vivo_apple.py)は、一つの BLE 通知で 24 バイトか 38 バイトが届き、既知の形式と上記ビット 10 が一致する場合だけ `ble_vivo_apple_on` または `ble_vivo_apple_off` を返す。14 バイト単独や名前だけで判定しない。6 桁の ID は新規生成時の 16 進形式だけを許容するため、移行済みの別形式は見落とし得る。名前・識別子・アカウント断片・アドレスは返さない。複数の端末の存在や状態変化で両ラベルが記録され得る。端末単位の対応付けはできない。

### 中国版 X300 Pro の追加フラグ（14021）

[中国版での照合](rom-share.md)で ConnBase 3.1.1.1 の 24 バイト目に追加のフラグがあることを確認した。
`0x08` はシェイク操作に関連する広告、`0x10` はその中で転送場面を示す。
従来の 3 ビットに加えて `0x08` と `0x18` の組み合わせを受理する。
`0x10` 単独と未確認の上位ビットは受け付けない。
共有スイッチの診断は引き続き最下位ビットのみ。周辺広告だけでは送信先を追加しない。

## Apple から Android に届く広告

- ConnBase `com/vivo/finddevice/b.B,C,L` 401–410、1057–1061、1177–1199 行では画面点灯時に短いサービス UUID 0837、0839、またはメーカー ID 2103 の条件でレガシー広告を検索する。`com/vivo/connbase/advertise/a.b` の最初の解析器は `f` (IosAdvertiseV2Parser)。海外版では解析器の有効フラグの初期値が真で、国内版は `com/vivo/handoff/core/t4/f.g` の `multi_device_link` も参照する。
- `f.g,k,b` 96–227 行は短縮名または完全名の AD から先頭が `!` で 10 バイト以上の UTF-8 名を探す。2 バイト目は上位 3 ビットが版、次のビットが追加情報の有無、下位 4 ビットがサービスの状態。続く 8 または 12 文字は Base64 で、復号後に 3 バイト ID、種別、名前長と省略フラグがある。その後ろの表示名の長さを検査する。UUID と名前は [Core Bluetooth の広告 API](https://developer.apple.com/documentation/corebluetooth/cbperipheralmanager/startadvertising%28_%3A%29) で指定できる。実際の分割・切り詰め、UUID の選択、相手の共有画面に現れる条件は未確定。
- VDFS `k2/x0` 129–153、231–246 行は `com.vivo.vdfs.device.IOS` を `setCheckVivoAccount(false)` で探索。`f3/x.b` の種別 7、8 は 512、1024 になり、VivoShare `p2/b.d0` 1135–1159 行が名前、電波強度、同一アカウント・連携済みの別を渡す。探索時の指定だけで初回接続時の認証要件は判定できない。

## 正規の接続と転送の境界

1. ConnBase `com/vivo/connbase/bluetooth/RxGattServerImpl.I` 605–637 行では端末の Bluetooth 実装から取得したフラグにより iOS 用 GATT サービスを構成する。`com/vivo/handoff/core/o5/v1` 83–100、1651 行と `n5/f` 119–135 行は独自の通知・書き込み特性を使う。`p5/o` 561–634 行にセキュリティ検証結果とボンディング要求の分岐、`n5/f.q` にセッション暗号化処理がある。広告 ID や共有スイッチから信頼関係を作らない。正規の接続確立、鍵の検証、ユーザー承認が今後の実装条件になる。
2. VivoShare `p2/b.A,P` は VDFS の業務番号 18、BLE 接続種別 33554432 で接続・メッセージ送信。VDFS `DdsConstants` と `BusinessToPkgUtils` で意味を照合した。`VivoShareServicePool` 327–349 行は `mType=0`、`pVer=2`、`sType=0`、名前、容量、件数、MIME、待受ポート、HTTPS と公開鍵に関する項目などを渡す。`b3/j.q0,X0` は件数、既存の転送、プライバシー同意を確認し受信処理へ進む。応答 `mType=1` の `rStatus=0` が承認。
3. `p2/b.D` は JADX が条件を誤復元した。`classes2.dex` の `dexdump -d` でコード位置 `0x3f369c` の相対命令 `00a4–00d3` を照合。`sType=1,2` は別処理へ進む。通常の `sType=0` で、送信開始時は `A`、承認応答時は `P`、ファイル共有なら続いて `z` を呼ぶ。反対方向は `p2/b.E` で承認応答を受けて `z` へ進む。
4. `p2/b.N,K,z` は対向の `ip` 配列にある IPv4 とマスク `m` を自端末のネットワークと比較する。`pVer` が 1 以下なら P2P、2 以上でも既存の P2P・AP 接続があればそちらを優先する。既存接続がなく同じネットワークを確認できたとき、Android が相手の `https://…/checkLan` へ JSON を送る。`p2/b.B,i` の要求は `deviceId`、照合する応答は `deviceID`。ポートは相手の申告値を使い、未指定時は 10178。失敗時は純正側が P2P に分岐する。
5. LAN が確認できると `p2/b.Q` が `mType=6`、自端末 ID、ポート、IP とマスク、一時値 `lan_tk` を VDFS で返す。内部通知は `c_type=6, c_state=1`。`b3/j` 1490–1502、1640–1649 行の後、`AsyncService` 2281–2294、`utils/n0` 226–251、`HttpConst.Router` で Android から `/share` と `/share_task_status` に `X-Share-Token`、`X-Share-DeviceId` を送る経路を確認。逆方向の `TaskController` と `FileController` は LAN 用に受け取ったトークンを照合する。`utils/k0` 137–142、168、205、249–255 行で `sKey` の生成はサーバー公開鍵の符号化バイト列の SHA-256 を Base64 化する。受信した秘密値や相手の IP を診断へ出さない。

## 既存の Android 互伝との違い

`3331` 広告と `9955` での受信状態確認は[従来の Wi-Fi Direct 経路](lan-compatibility.md)を使う。[3 版の VivoShare](union-apk-evidence.json) では PD2224 `y5/a`、V2219 `com/vivo/share/services/a/a`、I2501i `b3/a` が空白を除く印字可能 ASCII 全 94 文字から ID を構成できる。通常版の送信先判定で記号を許容し、同一通知の 6 + 27 バイトの組を引き続き要求する。V2219 の `BluetoothLeService` 1885–1893 行にある `state,band,mac,v_apf,v_str` の応答は鍵がない旧形式として診断だけを行う。I2501i は `BluetoothLeService` 2312–2342 行で `9954` に応答する前に最大 5 秒間の初期化待ちがあるため、通常の送信ではこの系統に 8 秒を割り当てた。`9954` に応答しても `9953` への書き込みやファイル提供は行わない。

合成広告の試験は [test_vivo_apple_ble.py](../../tests/test_vivo_apple_ble.py) で実行する。通常版の選択、古い候補の失効、読取専用の状態確認、別途互換 LAN サービスがある場合のループバック転送は [test_union_sender.py](../../tests/test_union_sender.py) を参照。

~~~sh
python3 -B -m unittest discover -s tests -p 'test_vivo_apple_ble.py'
~~~

## 2026-12-19 の追試と実装

Mac の通常の宛先一覧で PC 共有の LAN 探索を行うようにした。Apple 向けの送信は、VDFS 認証が済んだ後の転送部分を実装し、模擬相手で確認した。実機と VDFS の認証を開始する手段は未確定のため、14018 の配布用 ZIP には VDFS 送信部分を含めていない。

### 通常の宛先一覧で得られる情報

- ConnBase 3080 の `l7/b.a`、`l7/c`、`k7/d` 99–128、279–368 行に基づき、[探索パケット](../../Sources/vivo_discovery.py)は UDP 2200 の短い CRLF 形式を使用する。空の openId、一時 PC ID、PC Suite と CONNECT_PC のサービス名だけを送る。端末名、アカウント、ファイル名は含まない。
- [VivoReceiver](../../Sources/vivo_native.py) は受信待機と宛先一覧で同じ UDP ポートを排他的に使用する。通常の受信待機では探索要求を送らない。宛先一覧の一回の表示で探索要求は一回、TTL は 1、返答の待機は最長 20 秒。経路が一意のプライベート IPv4 に限る。転送中、信頼済みのみ、スリープ中は探索しない。
- `lan_vivo_search` は送信済み、`lan_vivo_search_failed` は開始失敗。応答は `mobile` と `pad` ごとに、`pcsuite` は PC 連携単独、`pc_share` は両方、`share_only` は CONNECT_PC 単独を示す。他の PC とスマホからの探索要求を除外し、相手の IP、ID、アカウント、ポートを診断に渡さない。各応答は認証済みの宛先を作らない。
- PD2224 4.x の ConnectBaseService 479–506 行と iQOO 5.x の同 1032 行以降を比較した。CONNECT_PC の着信開始時にはログを記録する。接続結果で PC の選択状態を検査するので、スマホからの送信と対称な PC 送信の入口を確認できなかった。

### 14019 での探索専用通知

14019 では、上記の送信先一覧で M-SEARCH の約 0.5 秒後に同じ経路と公開設定を再確認する。
同じソケットと一時 ID から [探索専用の PC 通知](mac-share-20261219.md)を 1 回だけ追加で送る。
共有名は固定の anDrop、ポートは 0。応答の待ち時間は両方合わせて最長 20 秒のまま。
`lan_vivo_probe_reply` は既知のスマホまたはタブレットの応答に探査印がある場合に記録する。
探索通知より先に観測することもあり、通知が返信を引き起こしたことまでは分からない。
この通知は VDFS の認証を開始しない。

### Apple 向け同一 LAN の送信部分

[送信コード](../../Sources/vivo_vdfs.py) は認証済みの VDFS セッションを引数に取る。VDFS の認証確立、相手 ID と IP の対応付け、セッション終了は呼び出し元の責務。通常の探索情報をこの引数に変換する経路はない。

1. 一時的な HTTPS 証明書を作り、公開鍵の DER の SHA-256 を Base64 で表して `sKey` とする。`mType=0` で件数、合計サイズ、MIME、LAN の IPv4 とマスク、待受ポートを提示する。`b3/j.q0` 1647–1649 行は到着時に `lan_tk` を保存し、`X()` がその値を返す。これをもとに、今回の Mac からの提案で専用の一時トークンを渡す仮説を試した。純正 iOS アプリが送った実際の値や長さは未確認。
2. `b3/j` 196–230 行の承認、`p2/b` 357–398 行の `/checkLan`、1034–1051 行の LAN 確定を順に照合する。確認要求が BLE 通知を追い越した場合だけ短時間待つ。双方向でトークンを区別し、受け取ったアドレスやポートへの接続は行わない。
3. `AsyncService` 2281–2348 行、`m1/d` 57–67、183–216 行より、端末は `GET /share` の応答を `m1/c.b` 経由で `o1/b` の ZIP リーダーに渡す。送信時は一度だけ同じ相手に ZIP を提供する。端末の状態通知は `utils/n0` 156–166、205–251 行を参照し、全バイト提供後の `POST /share_task_status` の `status=8` を要求する。相手からの完了通知自体は端末上のハッシュ照合を保証しない。

### 再現と検証範囲

[送信試験](../../tests/test_vivo_vdfs.py)では VDFS の認証済み状態とメッセージを合成し、Mac のループバックで実際に HTTPS を使用した。公開鍵と証明書、承認、別トークンの拒否、経路の変更、再ダウンロード拒否、完了通知を確認した。[逆方向の試験](../../tests/test_vivo_receive.py)では PC 共有の WSS と HTTPS で、承認、実保存、送信元への結果と ACK を確認した。両方向で 100 MiB の位置情報付き合成データを使用し、解凍後の SHA-256 は `5fb2b1b6ac834da3bdfd7b954fb5970d98d6be12cbdba2d03906a418dec7282b` に一致した。実機での速度は測っていない。

```sh
build/sandbox-venv/bin/python -B -m unittest discover -s tests -p 'test_vivo*.py'
build/sandbox-venv/bin/python -B scripts/research/vivo_vdfs_archive.py /path/to/jadx-output/sources
```

2 行目は上の iQOO VivoShare APK のハッシュが一致することを確認後、JADX 1.5.7 の `--no-res` 出力（復元エラー 84 件）を使った[別のオフライン試験](vivo_vdfs_archive.py)。SHA-256 で固定した `o1/a,b,d` の Java 3 クラスに限り、外部定数を同じ APK の値に置き換え、保護フィールド参照の基底型キャストを取り除いて JDK 17 で再コンパイルした。anDrop の ZIP 4 件の順序、名前、サイズ、SHA-256 が一致した。未変更 DEX や実機での実行を証明するものではない。

### 正規の接続を開始できるか

[vivo 公式の互伝連盟](https://developers.vivo.com/product/d/connectedAlliance) は Bluetooth 探索と Wi-Fi Direct を案内し、[BlueXlink](https://developers-watch.vivo.com.cn/api/connect/brief-introduction/) はウェアラブル向けの説明である。[公式コミュニティの PC 連携ガイド](https://bbs.vivo.com.cn/newbbs/thread/38781473)には未ログイン時の同一ネットワーク検索接続があるが、[Mac 版 7.2.1 の通常画面](vivo-mac-entry-721.md)は旧検索操作を QR に切り替える。これらから macOS で Apple 向け VDFS ファイル共有の認証を開始する公開 API は確認できなかった。

Mac 版 PC Suite 7.2.1 の Info.plist ではファイル受け渡し用の Services、AppleScript、対応書類型を確認できなかった。登録 URL の `vivo-pcsuite://` は同梱の main.js の `OPEN_URL_PATH` で `link-share/import`、renderer.js の該当処理でノートの取り込みを扱う。付属の拡張は FinderSync。任意のファイルを anDrop から純正の承認画面に渡す公開された呼び出しは見つからなかった。アプリの起動、内部 IPC、アカウント、保存済み資格情報はいずれも使用していない。

### 中国版 X300 Pro の送信取り消し

中国版の `e7.j.q0` が取り消しを構成し、`s6.e.N` が認証済みのローカル ID を設定する。相手側の `e7.j.x0` にはこれに対する応答処理がある。[研究用の送信処理](../../Sources/vivo_vdfs.py)では、認証済みの同一セッションで提案送出後から送信完了前に利用者が取り消した場合、呼び出し側が `task.cancel(vivo_vdfs.USER_CANCEL)` を指定する。HTTP の許可を取り消して進行中の送信を停止し、経路とセッションが変わっていない場合のみ `mType=2`、`status=1` を通知する。経路の再確認と通知は合計 0.5 秒で打ち切り、応答は待たない。通常のタスク終了やタイムアウトでは取り消し通知を送らない。

[模擬セッションの試験](../../tests/test_vivo_vdfs.py)で承認待ち、転送中、送出後の取り消しを区別した。14022 のベータには初回連携を要する VDFS 送信は同梱していない。実機での通知や画面表示は未確認。
