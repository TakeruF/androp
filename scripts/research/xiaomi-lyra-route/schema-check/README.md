# Xiaomi Lyra の外部スキーマ照合

2026-12-19 夜、codex2。job45 の独立照合を job54 で拡張した。**合成した通常形では、交渉の型・欄番号・値・応答順に不一致は見つからなかった。** 両宛先とも、物理同期後に同じサービス名を `ServiceRequest` に入れて先に渡すと、Mac 受信側は `lyra_negotiate` で停止する。実機の旧ログ7件では最初の論理メッセージを識別できず、停止原因は未確定。

## 受信時の先着診断（job54）

物理同期後、受信側で最初の `LogicalSync` を待つ間だけ、次のいずれかを識別できれば固定コードを1件出し、続けて従来の `lan_lyra_frame_mismatch` を出す。**失敗段階、応答、受理条件は変わらない。** コードは未認証のメッセージの形だけを示す。端末の同一性、認証の成否、相手の意図やエラー理由は判定しない。

| 固定コード | 識別する形（kind と対応する本文欄） |
| --- | --- |
| `lan_lyra_before_logical_sync_service_request` | 1 / 2。既知の Apple または Android 宛て、trust 48、medium 128。version と flag はあれば 1。user_data は bytes、timeout_ms は整数で、どちらも省略可 |
| `lan_lyra_before_logical_sync_service_response` | 2 / 3。status が明示された整数。user_data は省略または bytes、version は省略または 1 |
| `lan_lyra_before_logical_sync_ack` | 3 / 4。明示された uint32 の status_code と任意の bytes の user_data。options 付きは対象外 |
| `lan_lyra_before_logical_sync_close` | 4 / 5。整数の reason のみ |
| `lan_lyra_before_logical_sync_auth` | 6 / 7。AuthExchange の kind が 1 で payload は空でない bytes。中身は検査しない |

kind と本文欄の対応はローカルの HyperClix `crates/hyperclix-proto/src/messages/lyra/logical.rs` の `LogicalBody::kind` と `encode_inner`、各欄の型は `lyra.proto` で照合した。上表は診断対象を絞る条件で、プロトコル全体の必須条件を示すものではない。

判定は既存のスロットと暗号化フラグの検査後に行う。外側から本文まで未知の欄、複数の本文、型違い、切断や重複があれば補足しない。空の ack、upgrade、未知の kind も従来の診断に留める。既存のパーサーが先に拒否した場合は `lan_lyra_negotiation_invalid` など元の診断を維持する。プロトコル上の値、宛先、status、reason、本文、例外の内容を補足ログに含めない。

独立試験では両宛先の要求とほかの4種を変更前後で比較した。変更前の6例は汎用コードだけ、変更後は各補足と汎用コードで、論理応答は全例0件。通常の `lyra_receive.receive` に合成経路とメモリ内の入力を渡し、`engine.emit` の JSON 行を Swift の `DiagnosticsStore.record` に入力した。5種と混在1例の計11件を `XIAOMI_BETA` で保存・再読込できた。混在例は汎用コードのみ。通常版、送信方向、転送 ID 欠落・不正、未登録コードは保存されなかった。GUI、実機、実際の通信は使用していない。

## 再検査

リポジトリ直下で実行する。独立試験13件、チャネル単体試験18件が通過した。`check.py` の末尾に `Negotiation` または `Documents` を付けると範囲を絞れる。

```sh
work="$PWD/build/overnight-1219/job54"
mkdir -p "$work"
TMPDIR="$work" .venv/bin/python -B "$PWD/scripts/research/xiaomi-lyra-route/schema-check/check.py" -v
TMPDIR="$work" .venv/bin/python -B "$PWD/tests/test_lyra_channel.py"
```

Swift は診断処理だけをローカルの `swiftc` で単体試験用にコンパイルした。job54 の一時試験が残っている間は、次のコマンドで同じバイナリを再検査できる。対象は [FeedbackTraceTests.swift](../../../../tests/swift/FeedbackTraceTests.swift) の `lyraNegotiation` 2試験と、合成 JSON から `recent.json` までの保存・再読込。実ホスト情報を取得するレポート生成は実行していない。

```sh
for flavor in beta standard; do
  TMPDIR="$work" .venv/bin/python -B "$work/trace_input.py" | TMPDIR="$work" "$work/trace-$flavor" "$work"
  TMPDIR="$work" "$work/$flavor/FeedbackTests" --filter lyraNegotiation
done
```

- [check.py](check.py) は `build/native-13910/HyperClix/crates/hyperclix-proto/proto/` の `lyra.proto` と `features.proto` を、既存の `build/lyra-kcp-interop/wire_peer.pb` と宣言単位で照合する。両 IDL の単純な proto2 宣言を対象とし、型・欄名・番号・optional / repeated が変われば停止する。相手側の生成・復号には既存の `build/mi-union-lab/env/lib/python3.14/site-packages` の Google protobuf 7.37.0 を使用した。
- `build/lyra-kcp-interop/wire_peer.py` は元ファイルを実行・import しない。内容をハッシュで確認し、TLV 関数だけ別コピーで使用する。コピーと合成ファイルは `build/overnight-1219/job54/` 内で試験後に除去。job45 で記録した元の `.pb` の SHA-256 は `305fcf7650ebc64b6582eee5cf7b21e6c8a4352fa033297a005ab3719d44ff20`。
- 相手側では anDrop の protobuf 関数も第2の LyraChannel も使わない。現行の [open / accept](../../../../Sources/lyra_channel.py) にメモリ内でバイト列を渡し、鍵合意に入る前の段階通知で試験を終了する。認証済みチャネルは作らない。
- job45 時点の SHA-256 先頭16桁は `lyra_channel.py` が `2a300c135bdb7c0b`、`lyra_receive.py` が `67dc8a16bf966650`、`lyra_transfer.py` が `595b5e6d359f475a`。再提示は `on_repeat` を使う版で再検査した。

## 最初のメッセージ

Apple は `com.xiaomi.hyperConnect:miLyraShareTransfer`、Android は `com.miui.mishare.connectivity:miLyraShareTransfer`。[既存の宛先調査](../night-order.md) と旧試験の WLAN 例を試験条件にした。IDL が定義するのは各欄の型と番号で、kind の意味、必須条件、応答順や実機のタイムアウト値までは規定しない。

| 合成した向き | 外部コーデックで確認した順序と欄 |
| --- | --- |
| スマホ → Mac、Apple / Android の各宛先 | `PhysicalSync` (kind 1、端末種別1、媒体256 / 128) → `PhysicalSyncReply` (2、種別14、媒体128、同じ ID・時刻) → heartbeat (4) → ack (5) → `LogicalSync` (5) への同じ宛先の `LogicalSync` 応答。最初の5バイトで分割し、heartbeat と要求は連結して投入した。 |
| Mac → スマホ、Android 宛て | `PhysicalSync` (1、種別14、媒体256 / 128) → heartbeat → ack → `PhysicalSyncReply` → `LogicalSync` → 相手の `LogicalSync`。Mac の初回は local=1、remote 省略、full は物理 ID + 1。Apple 宛ての応答は拒否。 |

Mac が出す論理同期は両方向とも `LogicalInner.kind=5`、欄6の `sync` に timeout_ms=10000、trust=48、service、**長さ0で存在する uid_feature** を持つ。key_index と cache は省略。外側の encrypted は省略。応答時は local=128、remote は相手の local、full はそのまま。proto2 の欄の有無も比較した。

| 合成入力 | 現行処理の結果 |
| --- | --- |
| Mac 受信、要求の timeout_ms=15000 または省略、uid_feature 省略または空、remote 省略または0 | 両宛先で応答。local=255、full=4294967295 も照合 |
| Mac 受信、物理同期より先に論理同期 | `lyra_sync` で拒否、返信なし |
| Mac 受信、物理同期の次が上記の `LogicalInner.kind=1 / service_request` | 両宛先で `lan_lyra_before_logical_sync_service_request` と `lan_lyra_frame_mismatch`。物理同期の応答だけを返した |
| Mac 受信、サービス省略・空、綴り違い、trust 不一致、local=0 / 256、full=0 | それぞれ宛先欠落・別宛先・信頼値・スロットの診断で停止 |
| Mac 送信、相手の論理同期応答の service | **省略は通過、明示した空文字は拒否**。要求時と応答時で省略の扱いが異なる |
| 論理同期本体の末尾を1バイト切り、外側の長さを再計算 | 標準コーデックは DecodeError。Mac 受信は `lan_lyra_negotiation_invalid` で停止 |

## 文書と受領の単体試験

- [Control.receive](../../../../Sources/lyra_transfer.py) と [受信側の文書照合](../../../../Sources/lyra_receive.py) に、外部 IDL で作った提示と開始ヘッダを入力。直接開始、Apple 宛て・version 省略・通番だけ +1 の同一 PDF 再提示1回は通過。再々提示、通番飛び、サイズ・ID変更、version=0 明示、Android 宛ての再提示、画像、完了先着は開始前に拒否。通常の読み取りで再提示を許容しないことも確認した。
- タグ7は同一 ID、旧版の 1 → 2、version 1 の次 ID とタグ単独を区別。別要求は照合不成立、別ジョブ・ID 欠落・0・負数は拒否。照合 ID を渡した現行のタグ8エンコーダー出力を標準コーデックで読み、version=1、ID 一致、action 省略を確認した。逆向きも action 省略・空・wifi を受信時に区別した。
- サイズ 0、16 GiB、上限 +1 は宣言だけで境界を確認。提示の切断、不正なハッシュ表記も拒否。別途、外部 IDL で宣言した SHA-256 と現行の保存処理を比較した。0 / 13 バイトは一致、同長の内容違い、短い内容、終端欠落は失敗した。この部分は既存のストリーム処理をそのまま使い、独立照合の対象は宣言と保存結果に限った。

文書の試験は承認や送受信セッションを作らず、文書判定・完了 ID・応答形式・一時保存を個別に試した。承認後の一連の動作、送信完了の判定全体、実機、無線、通常共有画面での到達性は未検証。job54 での製品変更は受信診断と Swift の許可リストに限る。
