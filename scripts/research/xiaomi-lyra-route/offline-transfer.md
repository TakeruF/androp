# Xiaomi・Redmi の広告からファイル保存までのオフライン試験

2026-12-17 JST。[純正 Packet の追加試験](packet.md)では、仮想 Android 内で 100 MiB の合成ファイルを途中破棄してから全量を再読込し、3 件の往復にも純正ストリームを使った。

2026-12-16 JST。固定の MacBook と小米端末の役割を入れ替え、13 バイトと 100 MiB の合成ファイルを受け取り、検証後に保存し、完了応答まで進めた。MiShare の純正コードで照合した範囲と、研究用プログラムの仮定を以下で分けている。実機、アカウント、QR、実通信は使わない。

| 段階 | 使った処理 | 確認した範囲 |
| --- | --- | --- |
| BLE | MiConnect の無改変 DEX 内の BackgroundScannerScanRecord と BtUtils | 30 バイトの合成レコードから FC66、可変 UUID、名前を取り出し、可変 UUID のバイト順が一致 |
| mDNS | anDrop の受動診断と Android の NsdServiceInfo | Python で TXT 応答全体を分類し、Android で AppData を値として往復。MiConnect のネイティブ受理は未検証 |
| [探索設定と通知](discovery.md) | 両 APK の公開 Parcelable と MiConnect の AIDL プロキシ | 合成した設定、発見、変更、消失を同一プロセスで受け渡し。実際の権限確認・サービス登録は対象外 |
| 端末更新 | MiShare の d2.i.L、u1.w.e、u1.f.m、d2.i.Z | 復号した端末情報から試験用 RemoteDevice を生成し、更新をコールバックで受領。BLE 限定と mDNS 併用の分岐を判別 |
| チャネル | MiShare の J1.s.K と MiConnect の ClientChannelOptionsV2 | 5 機種で P2P と WLAN の設定値を生成して別 APK で復号。接続は行わない |
| 制御 | MiShare の P1.d と公式 protobuf Builder | 10 種の入力について手組みデータを純正で復号・再符号化し、独立に純正 Builder から作ったデータとも全バイト照合 |
| データ本体・保存 | Python の合成送受信と仮想 Android の試験アプリ | 100 MiB は Mac 内、13 バイトと 3 件 559 バイトは仮想端末と往復。保存先は試験用の一時領域 |

## 再現方法と結果

リポジトリ直下で、以下の 2 行は実機・エミュレーター・標本なしでも実行できる。ローカルの MiShare 標本がない場合だけ DEX 定数照合 1 件をスキップする。

~~~sh
build/sandbox-venv/bin/python -B scripts/research/xiaomi-lyra-route/xiaomi_transfer.py --large-retry
PYTHONPATH=tests build/sandbox-venv/bin/python -B -m unittest test_xiaomi_transfer test_xiaomi_lyra_route test_lyra_apple test_lyra_discovery
~~~

両方向とも `complete`、標本ありで 53 件通過。100 MiB の試験は方向ごとに順次実行する。13 バイトだけ試す場合は 1 行目の `--large-retry` を省く。実行後に一時ファイルを削除する。Apple BLE と mDNS の生データを取り込む機能や、ファイルを外部へ送る機能はない。

純正パーサーを使う場合は[隔離環境の手順](../virtual-union/oem.md)に従い、ハッシュ確認済みの MiShare.apk と MiConnect.apk を用意する。以下の試験は他の AVD 試験と同時に実行しない。

~~~sh
bash scripts/research/virtual-union/oem.sh 36 build/lightweight-13907 xiaomi-candidate
bash scripts/research/virtual-union/oem.sh 37 build/lightweight-13907 xiaomi-candidate
~~~

[探索設定と AIDL の追加試験](discovery.md)を含む現行版の合格表示は `mac_models_ble_mdns_change_aidl_1_2_account_wlan_p2p_both`。2026-12-16 JST に Android 16・17（API 36・37）で現行版を確認し、[Python](xiaomi_fixture.py) と [Java](../virtual-union/codec/MiCandidate.java) の標本を結び付ける SHA-256 照合にも合格した。各項目に 2 バイトのビッグエンディアン長を付け、BLE、4 項目を含む TXT レコードのデータ部、制御 10 フレームの順で集計する。期待値は `baddeed01b04e919396c62de1863c39f61ff953bdb97173721e346ea9a23597b`。

## 仮想端末と Mac の間の 13 バイトの往復

[合同試験](../offline-transfers.md) の [Mac 側](../virtual-union/mi_exchange.py) は
[Android 側](../virtual-union/codec/MiExchange.java) と制御データを実際に交換する。
MiShare 5.5.0 の `P1.d` と protobuf のビルダーを使用した。端末のネットワークは隔離し、
実験アプリの専用領域と ADB を経由して固定試料だけを渡す。純正 Mac 版 SDK と Android の
システムサービスの登録・認証を行わず、承認は試験コードが固定の 13 バイトに限定して模擬する。

- Mac からの送信では 1 バイト不足した入力を拒否し、続いて遅れて到着したデータも拒否する。
  再度の試験承認後に 350 ms 待ち、正しいデータを保存して読み直した後の完了応答を照合した。
- 逆方向では Android からの申し出を Mac で受け、データの受領後に 350 ms 待ってから完了要求を処理する。
  Mac は保存内容を照合し、応答を Android の純正コーデックで検査した。

Android 16・17 の両方で通過した。中断や遅延の判定は試験コードに属する。実機の MiShare 自体が同じ条件で
拒否するかは未検証。NetBus の実ネットワーク上での制御・データ経路は引き続き未確認。

## 複数ファイルの往復と完了応答

2026-12-17 JST。[Mac の処理](../virtual-union/mi_exchange.py)と[仮想 Android の処理](../virtual-union/codec/MiBatch.java)で、[共通の試料](../batch_fixture.py) 3 件を往復した。Android 16・17 の両方で下表の全項目を確認した。日本語と中国語のテキストが 15、12 バイト、階層付き ZIP が 532 バイト。ZIP はひとつのファイルとして扱った。制御には MiShare 5.5.0 の純正 `P1.d` と FileSend ビルダーを使用した。複数件の送信要求については[旧 2 版も照合](versions.md)した。

| 操作 | 照合した結果 |
| --- | --- |
| Mac → 仮想 Android | 要求順と異なる順序で渡し、ID によって関連付け。各ファイルを専用領域に保存し、再読込後のサイズと SHA-256 が一致してから完了応答を返した |
| 仮想 Android → Mac | 前の試行で保存した 3 件を再読込し、逆順で返した。Mac で各ファイルの内容と保存後の全バイトが一致し、Android 側で完了応答を照合した |
| 件数不足・重複 ID・未知の ID・内容違い・前の要求の完了通知 | 試験アプリが拒否。受信ファイル、完了応答、保留中の承認が残らないことを確認した |
| 古い完了応答・消費済みの承認や完了応答の再利用 | 試験アプリが拒否。送信要求とジョブを変えた次の試行は完了した |

ADB 上の試験用配列はファイル ID とバイト列を運ぶ。NetBus のパケット形式は使っていない。承認、保存、重複や不正な順序の拒否は試験で定義した条件。純正アプリの受信画面や保存処理の動作は未確認。仮想端末での試験は [合同試験](../offline-transfers.md) の `first-link` で実行する。Mac だけで保存と不正入力の検査を再現するには以下を実行する。

```sh
PYTHONPATH=tests build/sandbox-venv/bin/python -B -m unittest test_xiaomi_batch
```

## 100 MiB での切断と再試行

Python のアプリ層で Mac → Xiaomi と Xiaomi → Mac を個別に試験した。両方で次の操作を確認した。Android 純正パーサーと照合する固定データは従来どおり 13 バイトの要求を用いる。

1. 合成端末を照合し、送信要求 43 に対する承認を再生する。64 KiB ずつ受信し、32 MiB（512 ブロック）で接続リセット例外を発生させる。
2. 失敗が返った時点で一時ディレクトリが既に空になっているかを調べる。転送終了時のディレクトリ自動削除に頼らず、途中ファイルが消えたことを確認する。
3. 要求 44 では jobId と FileInfo.id も変更し、新しい承認を要求する。初回の承認やファイルタグは拒否される。途中からの再開は行わず、先頭から 1,600 ブロックを送る。
4. 受信中のサイズ・SHA-256 検査後に保存する。保存済みファイルを再度 64 KiB ずつ読み出して 104,857,600 バイトとハッシュを照合する。最終ファイルが 1 個だけあることを確かめてから完了応答を再生する。

各ブロックの先頭 8 バイトには開始位置をビッグエンディアンで入れている。同じ長さでもブロックの重複や順序違いを区別できる。別計算した SHA-256 は `06cbdec499146797c3f68760a97e87a1db7f53057cc34ffdbf6706c1a1ede1c3`。実行後の試験用ファイルは両方向で 0 件。転送関数を単体で実行した際の Python の追跡対象メモリの最大値は、Mac 送信で 334,751 バイト、Xiaomi 送信で 333,294 バイトだった。プロセス全体や OS キャッシュを含む測定ではない。大学の Wi-Fi の遅延や実時間のタイムアウトはここでは再現していない。

## 広告の対応付け

[共通ヘッダーの調査](README.md)を用い、種別 14、架空の広告 ID 0x01020304 を両方に配置した。サービス 00270525 の短縮型は 2。Mac SDK の `GetShortTypeFlag`（0x4dc4f0）はビット 20〜23 とビット 25 を取り出す。`AddTypeLength`（0xd866c）が上位 5 ビットを型、下位 3 ビットを長さにする。`GetTypeLength`（0x10cc90）も同じ配置を読む。試験では短縮型 2 の値 1 バイト、型 30 のパディング 5 バイトで UUID の先頭 15 バイトを埋め、制御バイト 0x78 と分離した名前 Lab を使う。パディングの処理は 0xd83a8〜0xd8400 を参照した。

mDNS には[システム用ビットマップとサービスデータ](../xiaomi-apple-mdns.md)を置く。アカウント欄を含まない合成例で、短縮型の値自体は試験値。両方が個別に受理されたと仮定した場合に限り、同じ広告 ID は 0x20004、別 ID なら BLE 側を 0x20000 と評価する。欠損・形式矛盾なら判断を保留する。これらはサービスとの紐付けや本人性を保証しない。

## 制御とデータ本体

MiShare 5.5.0 の classes.dex のオフセット。前回の[外側 version 1 の試験](../virtual-union/xiaomi-proto.md)を保持し、今回は純正の `P1.d.b`（0x1bcc8c）と `P1.d.c`（0x1bca20）で実際にデータを往復した。純正エンコーダーは外側 version をデフォルトの 0 とし、フィールドを省略する。

| タグ | 役割 | 試験内容 |
| --- | --- | --- |
| 1 | 要求 | requestId 42、端末名 Lab、jobId、FileInfo 1 件 |
| 2 | 返答 | 承認 0、拒否 1 |
| 3、4 | キャンセルと確認 | 理由 0、1。要求した側と相手を入れ替えて確認 |
| 7 | 完了要求 | requestId と jobId を含む。T1.l.R（0x1ce7c8）参照 |
| 8 | 完了応答 | 通常と action が wifi の 2 種。ファイル受信の成功判定では通常のみ採用 |

`S1.v$a.c`（0x1cc800）は種別 1 を制御、種別 2 をファイルに振り分ける。`T1.l.t`（0x1cdd90）と `T1.l.L`（0x1cdadc）はファイルを開き `Packet.fromFileStream(stream, name, id)` を呼ぶ。0x3f5664 でネイティブの `NPacket.fromInputStream` に渡す。チャンネル内部のフレーミングはここから先で、試験では新たな形式を定義していない。

`S1.j.X`（0x1cb58c）と `S1.j.C`（0x1ca2b4）は Packet の tag を FileInfo.id と照合し、`T1.b.d`（0x1ccf88）は `Packet.asFile` で保存する。`S1.j.E`（0x1cacb8）と `S1.j.x`（0x1ca61c）は完了要求とファイル保存の両方を待つ。ハッシュは `T1.l.u`（0x1cd96c）で条件付き生成、`r1.a.b`（0x50a300）が SHA-256 を使用する。単体の再生プログラムはハッシュが存在する単一ファイルを扱う。

[再生プログラム](xiaomi_transfer.py)はこの境界に固定データを渡す。[回帰試験](../../../tests/test_xiaomi_transfer.py)は、完了が保存より先に届く場合、拒否、誤った宛先や ID、途中キャンセル、重複応答、破損、切断、容量不足、既存ファイルとの衝突を含む。保存はサイズ・SHA-256 の確認と完了要求を待ち、既存ファイルを上書きしない。固定のファイル名や全バイト一致を求める制限は研究用の保護策である。通常版に受信先や通信機能は追加していない。
