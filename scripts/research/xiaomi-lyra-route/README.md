# Xiaomi・Redmi から Mac を選んだときの接続経路

2026-12-19 JST。[14017 で本体ベータに組み込んだ Lyra の送受信と試験範囲](../offline-transfers.md#14017-の-xiaomi-共有)を追記した。

2026-12-19 JST。[認証条件と鍵導出](key-agreement.md)で純正 SDK 2 本の認証分岐と、合成鍵によるオフライン照合の範囲を記録した。[共有先を探す際の WLAN 判定](../xiaomi-apple-mdns.md)も参照。

2026-12-17 JST。[PDF、写真、混在時の MIME とプレビュー](formats.md)には、本体の Union 試験で使う宣言形式、Lyra との違い、仮想端末上での保存処理を記載した。

2026-12-17 JST。[MiShare 4.0.7.global・4.1.1・5.5.0 の比較と再現手順](versions.md)では、3 版とも通常のファイル共有画面から送信タスクを作る際に、その時点の候補の端末参照をコピーすることを確認した。合成した BLE 候補に mDNS が加わると、既存の送信設定は BLE のまま残り、更新後の候補から新しく作った設定は WLAN 判定になった。[3 件のファイル保存と完了応答](offline-transfer.md)は、MiShare 5.5.0 の制御メッセージを使った別の仮想試験で確認した。

2026-12-16 JST。MiShare 5.5.0_20261029_1004 の別アカウント用探索で、**Mac を選んで送信設定を作成した時点の探索媒体が接続経路を左右する**。同一 LAN で試すなら、Apple BLE の受信と並んで、同じ端末に mDNS の探索結果が紐付いたかを優先して確認する価値がある。

[標本](../xiaomi-union.md)の APK SHA-256 は `2af77172c368557f85df2286c955a9122de05210e9ccd340de2bf4d75c9209f8`。以下のオフセットは `classes.dex` 先頭からのバイト数。DEX の静的読解と[オフラインモデル](mishare_route.py)の結果で、純正コードやスマホの実行結果ではない。再現に QR、アカウント、ネットワークは使わない。

## 1. 最初の端末更新

- `u1.L`（`0x51ff24`）が `u1.H.j`（`0x51d184`）で Lyra 探索の有効性を判定する。MiConnect の対応情報、`global.PERMISSION_MISHARE` 機能、一部機種の拡張 BLE 広告対応が関わる。無効なら別アカウント用の実装は空の `u1.M` になる。
- [サービス 00270525](../xiaomi-apple-path.md)の `u1.b0.a`（`0x5227ac`）は NetBus の DeviceInfo から探索媒体と端末種別を取得する。アカウント一致フラグは別に設定する。端末種別 13～17 は順に iMac、MacBook、Mac Studio、Mac mini、Mac Pro（`0x404e26–0x404e86`）。
- `u1.w.e`（`0x51bc34`）と `u1.f.b`（`0x51a1dc`）では Apple 端末 11～17 に対し、媒体と `0x20006` の積集合が空なら破棄する。種別 21 の OTHER_PC には mDNS が必要。初回の `u1.f.m`（`0x51a31c`）で端末更新に進む際、Mac では DiscoveryData や TurboMode の到着を待たない。種別 1、2 にはこの待機がある。
- 初見かつ競合する発見元のない Lyra 端末を想定する。`t1.e.c`（`0x515d70`）の発見元の優先順位、`t1.b.r`（`0x515880`）と `d2.i.U`（`0x46b2bc`）の呼び出し元別フィルターが後続する。ホームからのアプリ共有など `scan_only_xiaomi_device` が有効な場合は Apple 端末が除外される。実機で試す場合は通常のファイル共有から始める。

## 2. スマホが Mac に送信する場合

NetBus が空でない端末 ID を返し、選択から接続まで媒体が変わらない場合の予測。時間はチャネル作成オプションの設定値で、転送全体の制限時間は示さない。

| 復号済み探索媒体 | 最初のチャネル | 送信要求への応答後 |
| --- | --- | --- |
| BLE のみ、BLE_APPLE のみ、または両方 | miShareBasic、媒体指定 0、15 秒 | 承認で miLyraShareTransfer の P2P、媒体 32、75 秒。拒否時は進まない |
| mDNS のみ、または mDNS と BLE の組み合わせ | miLyraShareTransfer の WLAN、媒体 128、15 秒 | 基本チャネルからの切り替えは不要。転送には承認が必要 |

1. `T1.G`（`0x1cfbfc`、`0x1cf64c`）は `d2.i.Z`（`0x46b38c`）で接続方式を選ぶ。`d2.i.e`（`0x46ad28`）は媒体が正で `0x20002` に含まれるビットのみかを検査する。他のビットが混ざれば BLE 限定の分岐から外れる。WLAN を選ぶことだけから mDNS 検出を逆算できない。
2. BLE 限定の `J1.n.P`（`0x1a7c80`）は既定で miShareBasic を選ぶ。`T1.l.B`（`0x1ce0d4`）は [FileSendRequestResponse](../virtual-union/xiaomi-proto.md) の rejectReason が 0 のときのみ承認として通知する。基本チャネル上で承認後、`T1.G.d`（`0x1d01d8`）から `J1.n.O`（`0x1a7bdc`）を呼ぶ。
3. それ以外の `J1.x.e`（`0x1aa434`）は接続開始を Bluetooth と記録するが、`J1.g.G`（`0x1a6688`）で端末 ID がすでにあれば検索や Bluetooth 接続を省き `J1.x.N`（`0x1aa394`）へ進める。
4. `J1.s.e`（`0x1a927c`）で Apple 向けの媒体を再判定する。`J1.s.K`（`0x1a8ee4`）のタイムアウト、`J1.s$a.a`（`0x1a85c4`）と `J1.s.M`（`0x1a9418`）の媒体指定を照合した。基本・転送双方に信頼レベルの設定がある。別アカウント探索から未ログインでの接続可否は判断できない。

## 3. BLE と mDNS が同じ候補として扱われる手がかり

**探索媒体の集計キーは、正規化した広告の共通ヘッダーにある 32 ビットの広告 ID**。Mac SDK と Android MiConnect の双方で、このキーに対して媒体ビットを OR する処理を確認した。これは広告ごとの解析と受理を経た後の処理で、名前やサービス ID が等しいだけでは同じ候補と判断できない。32 ビット値は衝突や変化の可能性があり、物理的な同一性や本人性の証明には使えない。

### 静的な根拠

- [Mac SDK の標本 M](../xiaomi-apple-path.md)（SHA-256 `fce84d12b2b8507a73d0a6966d41677781b7a455821465af37cd26ce68c4d12f`）の arm64 ロード前仮想アドレスを使用。Apple 用と通常用の広告生成は `0xd0a04` と `0xd0d44` から共通の `GenerateCommon` を呼ぶ。`0xd1288–0xd1308` で端末種別 1 バイト、続けて 32 ビット値を上位から書き出す。`IsMacDeviceType`（`0x4f4400`）も 13～17 を Mac と判定する。
- 同じ M の `GetAdvertisingDeviceId`（`0x10a928`）は共通ヘッダーの最小長を 7 バイトとし、先頭を 0 としてオフセット 3～6 の値をビッグエンディアンで読む。`ParseAdvertisingData`（`0x10abe0–0x10ac04`）は端末種別を構造体の +0x46、広告 ID を +0x48 に格納する。`OnNewAdvertisingReceived` は `0xf7830` で解析し、`0xf7b44–0xf7b50` で同じ構造体の +0x48 と +0 を `AddDeviceDiscoveryMediumType(unsigned int, DiscoveryMediumType)` に渡す。`0xf7e48–0xf7e54` が ID 照合、`0xf7eb0–0xf7eb8` が既存媒体と今回の媒体の OR と書き戻しに相当する。
- [Android MiConnect 6.0.456.10](../xiaomi-connect-dex.md) の `lib/arm64-v8a/libmicontinuity.so`（SHA-256 `37a67158cee923276fe51ceed5d9b88886f64e5a5a77e031e3404baac1adcb35`）の ELF 仮想アドレスを使用。`0x5915c0–0x59161c` で解析結果の先頭を SP+0x1a0 に設定し、`0x59df30` から `0x59d8c0` へ進む。`0x59d9cc–0x59d9e0` で +0x60 に共通部を配置し、`0x59d83c–0x59d884` はオフセット 3～6 の値をバイト反転して共通部の +4 に格納する。`0x5917d8–0x591808` は SP+0x204 の ID で要素を取得し、SP+0x1a0 の媒体を OR して書き戻す。対応するログ文字列は `0x167970` の `OnNewAdvertisingReceived` と `0x19f2c9` の `AddDeviceDiscoveryMediumType(DeviceID, DiscoveryMediumType)`。

[媒体が消えた場合と接続時の再判定](discovery.md#媒体の消失と接続経路の再判定)も照合した。

### 合成試験の解釈

`compare_mac_headers` は同じ探索期間にサービス 00270525 として個別に受理されたと仮定し、正規化後の共通ヘッダー 7 バイトだけを 2 件受け取る。生の UUID や TXT を直接渡さない。実機の識別情報は収集せず、判定結果にも含めない。

| 入力 | BLE 候補の扱い | モデル上の結果 |
| --- | --- | --- |
| 機種と非ゼロ ID が同じで媒体固有のフラグは異なる | 同じ広告 ID | BLE_APPLE と mDNS を合算して 0x20004、WLAN |
| 同じ機種で ID が 1 ビットでも異なる | 別の広告 ID | BLE 側は 0x20000 のまま、基本チャネルから開始 |
| 欠落、サイズ違い、コマンド形式、ゼロ ID、Mac 範囲外、同じ ID で機種が矛盾 | 情報不足 | 経路判断を保留 |

最後の行は試験側が安全のために置いた制約。純正の集計処理で機種一致まで検査するとは限らない。Apple BLE の内部変換後に ID が維持されるか、時差・通知の失効や同じ ID の衝突がある場合にどう処理されるかは未検証。通常版の受動診断は引き続き端末 ID を抽出せず、複数の広告を結合しない。

## 再現

リポジトリ直下で実行する。標本がない場合、1 行目の `--apk` 以降を省ける。標本のある環境では DEX の長さ・SHA-256 と該当命令の定数を照合する。分岐の順序と呼び出し関係、Mac SDK と Android MiConnect のネイティブ処理は手動で読解した。

~~~sh
python3 -B scripts/research/xiaomi-lyra-route/mishare_route.py --apk build/lightweight-13907/MiShare.apk
PYTHONPATH=tests build/sandbox-venv/bin/python -B -m unittest test_xiaomi_lyra_route test_lyra_apple test_lyra_discovery
~~~

[13 件の試験](../../../tests/test_xiaomi_lyra_route.py)と既存 20 件が通過。実際の広告から DeviceInfo への変換、共有画面への表示、ユーザーの承認、認証と転送は未検証。Mac からスマホへの送信経路もこのモデルの対象外。

続いて[合成広告、送受信制御、保存](offline-transfer.md)と、[アカウントを連携していない端末の探索条件と通知](discovery.md)を検証した。
