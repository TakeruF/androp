# HarmonyOS 4.2 の華為共有、接続制御と転送

2026-12-19 JST、anDrop Beta 1.4.0（14029）。対象は[中国向け Pura 70 Pro / Pro+ の HBN 104.2.0.185](README.md)。4.2 より古い全機種に共通するとは限らない。

**実機での初回認証は未実装。** アプリは通常の待受と送信画面で LAN の応答と接続制御を識別し、条件がそろうと CoAP の受領応答を要求する。認証後のコードは試験用セッションと隔離した Android 内の純正 DMsg1 / DFile を使って検証した。実機と Mac が同一 LAN 上でこのセッションを確立する部分はまだつながっていない。

## 共有先を選んだ後の流れ

下表は上記 SYSTEM の静的調査。行番号は [README の手順](README.md#追試)で展開した smali、アドレスはこの版の ARM64 共有ライブラリを参照する。

| 段階 | 根拠と判断 |
|---|---|
| 接続要求 | HwNearby の `com/huawei/nearby/j/g` 1984–1996 から `HwConnection.connectDevice`。相手の deviceId とモジュール `com.huawei.android.instantshare+hwshare` を使う。HwConnection 981–987、Hicom の `ConnService$ConnServiceImpl` 603–653、760–763、`ConnService` 2941–2978、`NearFieldManager` 8478–8484、8811 へ進む。 |
| セッション | `libnf_onehop.so` 0x3ecd8 でモジュール登録を確認し、0x3ef9c で ConnectDeviceInner。0x38840 に既存接続の確認、0x38964 に OnehopSecureManager::EstablishConnection がある。新しい相手にいきなり StartServer を送る根拠はない。 |
| 制御 | 同ライブラリ 0x3b974–0x3b9b0、0x37c10–0x37c48。外側は宛先 rev、文字列 payload、必要に応じて iv。0x2c704–0x2c7f4 の DMsgServer 宛 StartServer は dmsgVersion 1 と接続先 IPv4 を含む。 |
| 待受 | 0x30ccc の StartListening が成功した後に 0x30cec の SendStartServerOkMsg。0x31230–0x31298 と 0x31354 は DMsgClient 宛 StartServerOK と port。0x3bf14 の候補は 63300–63427。0x2a45c–0x2a488 で読む。ここで決まるのは DMsg の接続先。 |
| 承認と本体 | HwNearby の `j/c` 38–147、`j/h` 594–706 の acceptConnect と、一覧を見てからの HuaweiShare の `service/h` 91–128、`common/d` 3783–3824 は別段階。[DTCP 901 の調査](dtcp.md)に一覧、確認、完了条件を記載。 |

[Huawei の公開 Share Engine](https://developer.huawei.com/consumer/cn/share-kit/) は Android、Linux、Windows の統合と Bluetooth での発見・認証、P2P Wi-Fi による転送を案内する。[OneHop Kit の Linux 例](https://developer.huawei.com/consumer/en/codelab/onehopkit-device-linux/) は NFC と P2P を使う。今回の macOS から既存の LAN で純正アプリと初回セッションを作れる公開インターフェースは、調べた資料では確認できなかった。端末認証を代替する仕組み、Wi-Fi を切り替える操作、QR、スマホへの追加インストールはアプリに入れていない。

## アプリが扱う範囲

- [huawei_runtime.py](../../../Sources/huawei_runtime.py) と [huawei_onehop.py](../../../Sources/huawei_onehop.py) は、ベータで「全員」公開中、待受が有効で、スリープ中・転送中でないときに処理する。同じ LAN の送信元、共有の形式、直近の探索時の端末識別子と送信元が一致するかを調べる。探索情報は信頼済み端末の登録には使わない。ポートのない直接応答は現在の探索でのみヒントを表示し、送信先や TCP の許可条件にしない。
- `libnstackx_ctrl.so` 0xe9bc–0xeb08、0xf414–0xf4b8、0xf500、0x159b4 と [公開 C 実装](https://github.com/openharmony/communication_t2stack/blob/31448e0839d111ff99213c7de15aea6622e7c300/nstackx_ctrl/core/coap_discover/coap_discover.c#L513-L652)を照合した。UDP 5684 で自分宛ての CON POST、Uri-Host、Uri-Path `service_msg` を確認。先頭に自身を含む 16 ビット総長。後は種別、16 ビット長、値の順で 3 個。長さはビッグエンディアン。1 はモジュール、2 は発信者の deviceId で末尾 NUL 込み上限 64、96 バイト。3 は 1–512 バイトのバイナリ。CoAP 2.01 は配送への応答に限る。
- `Negotiation` は認証済みの接続を持つ呼び出し元に限定し、開始後 15 秒以内の同じ接続で 1 回だけ処理する。これは anDrop 側の制限。保護された内容はアプリの LAN 処理で解釈しない。認証済みの提供元が存在しないので実機向けにこの関数を呼び出していない。
- [huawei_dtcp.py](../../../Sources/huawei_dtcp.py) の `send_901` と `receive_901` は同じ認証済み接続に結び付いた Cmd / Data、DFile の送受信処理を受け取る。通常の 901 同士の一括送信 1 回、既定ポート 63127 に限る。確認後に待受、転送へ進む。受信完了には実ファイルの検証と DfileFinishOk の両方が必要。実機の能力交渉、動的ポート、別バージョンとの組み合わせは試験対象外。

### 診断の読み方

| ログ | 意味 |
|---|---|
| huawei_summary_no_port / huawei_service_msg_seen | ポートなしの探索応答形式、または制御パスを観測。本人確認は未完了。 |
| huawei_onehop_invalid / other | 対象形式で読めなかった、または他モジュール・他の宛先。MainCtrl のような別用途もある。 |
| huawei_onehop_unmatched / repeated / limited | 最近の探索と一致しない、同じ送信元とメッセージ ID の再送、または処理上限に到達。 |
| huawei_onehop_protected / start / reply | 保護された内容、または StartServer / StartServerOK 形式を観測。認証や転送の成否は示さない。 |
| huawei_onehop_receipt | エンジンが Swift 側に受領応答を依頼した。相手への到達は未確認。 |

追加した診断は固定コードだけを保存する。IP、端末 ID、制御の中身、ファイル名をこれらのコードに含めない。

## 統合試験

[Mac の試験ドライバー](combined/transfer.py) が anDrop の送信・受信両方を実行した。[試験接続](control_trial.py)には一時証明書を使った相互 TLS を使い、制御の外枠は固定版の [C コード](reference/service_msg.py) と両方向で比較した。TLS は試験のためのもので、Huawei の初回認証や無線の実測を示さない。

Android API 36 ゲストの外部経路を停止し、[非 root の試験プログラム](combined/probe.c)内で純正 DMsg1 を 63300、DFile を 63127 に設定した。ネイティブの接続は両端ともゲスト内のループバック。Mac 側の 2 本の論理ストリームを試験ドライバーが 1 本の DMsg に順に通し、純正の受信コールバックから返ったバイトだけを次の処理に渡す。実機でのチャネル割り当てや純正 DTCP パーサは未検証。初回認証で決まるセッション情報には毎回ゲスト内の試験用乱数を使う。

| 条件 | DMsg の受信照合 | DFile |
|---|---:|---|
| 受信拒否 | 9 件 | 起動なし |
| 13 バイトの要求に空き 12 バイト | 9 件 | 起動なし |
| 13 バイトを許可 | 11 件 | 送受信完了、Mac で読み戻して一致 |

受信内容は固定の `anDropFixture`。SHA-256 は `dfc935044cbbecf8aad83eb9391e7d0be7fda9dc7dd51b34185b5a9e1246b193`。ログは `build/rom-huawei-42/combined-14029.log`。[DMsg 単独の 5 往復](dmsg/README.md)と [DFile 単独の往復](dfile/README.md)も別々に実行した。

### 再現手順

[抽出手順](README.md#追試)の 18 ファイルは ZIP から再抽出して一致し、さらに DFile の追加依存 12 本を検証済み SYSTEM から取り出した。現行の抽出スクリプトは全 30 ファイルのハッシュを固定する。公開 C 実装は `build/huawei-research/communication_t2stack` にコミット `31448e0839d111ff99213c7de15aea6622e7c300` を配置する。使い捨てゲストの要件は [DFile の手順](dfile/README.md)を参照。

```sh
base=build/rom-huawei-42
mkdir -p "$base/dmsg" "$base/dfile/libs"
while read -r hash name; do cp "build/hbn-replay/$name" "$base/dfile/libs/"; done < scripts/research/huawei42/dfile/sha256.txt
while read -r hash name; do cp "build/hbn-replay/$name" "$base/dmsg/"; done < scripts/research/huawei42/dmsg/sha256.txt
build/sandbox-venv/bin/python -B scripts/research/huawei42/control_trial.py
bash scripts/research/huawei42/dfile/run.sh --approve-combined-fixture
```

## ベータ 14036 の初回接続診断

HBN の `libnf_onehop.so` にある `MainCtrl` 宛ての分岐（0x37e18）から Wi-Fi P2P 情報の処理（0x37efc）へ進む例を確認した。実機で共有先をタップした直後にこれが届くかは不明。Mac の通常の診断で、次の段階を区別できる。

| 診断 | 確認できた段階 |
|---|---|
| `huawei_service_msg_seen` | サービス通知の外枠を検出 |
| `huawei_onehop_mainctrl` | 共有モジュールの有効な外枠が MainCtrl 宛てで、直近の探索相手と一致 |
| `huawei_onehop_start`、`huawei_onehop_reply` | DMsg の開始要求または応答の形式を認識 |
| `huawei_onehop_receipt` | 配送確認の送出を要求 |

[合成通知の試験](../../../tests/test_huawei_onehop_entry.py)で、MainCtrl への自動応答と接続開始がなく、本文や付加データが診断に入らないことを確認した。診断は重複を抑制する。上記のどの段階でも、初回認証・転送承認・ファイル保存の成功は判断できない。

## ベータ 14029 の検証

Python 1,340 件、Swift 131 件が成功。Apple Silicon、macOS 14 以降。本体と共有拡張のビルド番号は 14029、ローカル署名、未公証。ZIP 展開後に署名、サンドボックス、72 本の Mach-O、待受とオフライン自己診断を確認した。ZIP 内のエンジンと試験したソースの `huawei_onehop`、`huawei_runtime`、`huawei_dtcp` をコンパイルしたコードも照合した。Huawei のライブラリと Android 試験コードは同梱していない。

`anDrop-1.4.0-beta-14029-arm64.zip` の SHA-256 は `f33c0429958ff99a07f425a33dd681722929b06bc660384e5e88d188056d0520`。
