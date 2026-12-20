# Xiaomi 通常共有のオフライン相互運用試験

2026-12-20 JST、job83・89 の合成試験から、独立実装との往復と旧版との差を再確認する部分を残した。**同期、アプリ制御、チャンクは別試験**。同期から認証済みの転送までをつなぐ試験はない。

## 再実行

リポジトリ直下で各スクリプトを直接実行する。どちらも末尾の `PASS` と終了コード 0 を確認する。

```sh
.venv/bin/python -B -I "$PWD/scripts/research/xiaomi-lyra-route/interop/check.py"
.venv/bin/python -B -I "$PWD/scripts/research/xiaomi-lyra-route/interop/compare.py"
```

- 共通で既存の Python 3.14 環境と `Sources/` を使う。仮想時計、メモリ内のデータグラム、標準入出力だけで試験する。実機、アプリの起動、実機ログ、無線、ループバックは不要。
- `check.py` は Apple Silicon Mac のローカル C コンパイラ、`build/native-13910/` 配下の `rust-kit/bin`、`cargo-cache/registry`（索引・アーカイブ・展開済み macOS arm64 版 protoc）、`HyperClix/crates`、`nekodrop/{rust/crates/nekodrop-xiaomi,app/client/Protocols/xiaomi}` を使う。`offline.py` が直接依存の版を固定し、専用の `build/overnight-1219/job102/` 内で試験相手だけを `cargo build --offline` する。依存キャッシュの作業用コピーと生成物は終了時に除去する。作業領域の上限は 300 MB。多重起動は避ける。
- `compare.py` は `tests/` の合成データ生成関数と `build/xiaomi-beta2-audit/before/Sources/` が必要。Rust は不要。旧版は job89 で beta.1（14030）と照合したソースを使い、対象9ファイルの連結 SHA-256 を固定した。配布物は読み込まない。比較中のソース変更は失敗として扱う。
- 自動取得や代替データでの成功扱いは行わない。上記のローカル資料がない場合は、不足パスまたはビルドエラーを確認する。Rust 資料と旧版ソースを個別に欠いた条件でも終了コード 1 を確認した。

## 独立実装と anDrop の照合

[試験相手](peer.rs) は [ビルド処理](build.rs) でローカル原典を参照する。HyperClix は同梱 C の KCP と Rust ラッパー、NekoDrop は `link.rs` の出力収集と初期化を通した `kcp 0.6.0` を使用。各データグラムを anDrop の `LyraKCP` と交換し、返信の各欄と KCP の送信待ち解消を確認する。KCP の ACK は配送の確認に限る。

| 試験単位 | 合成入力と実行結果 |
| --- | --- |
| HyperClix の物理・論理同期 | WLAN 128、端末種別1。trust 48 の Apple 宛て、Android 宛て、Apple の最大番号（255、4294967295）で両返信を検査し、`lyra_key_agree` 開始時に停止。trust 16 の Networking 先着と Apple 宛ては物理返信だけで交渉失敗。 |
| 両実装の MiExpress 制御 | 1件・256件のファイル提示を両方向で照合。複数パケットは逆順で渡して復元。257件は anDrop の一覧検査で拒否。ストリーム通知の番号・長さ・名前・ID は一致し、提示待ちに同じ通知を入れると拒否。版1の提示とタグ7単独の完了要求の ID 照合、HyperClix の取消も確認。 |
| NekoDrop のチャンク単体 | 毎回生成した試験用一時鍵だけをパイプで渡す。位置 2³² + 1 で終端の0、1、13、65536、262144 バイトを双方向照合。変更したレコードは双方が拒否し、途中切れも anDrop が拒否。 |

job96 で照合した K90 の `networking::ConnectionClassic::StartConnect` と独立実装が使う公開宛先は `00150323`。初回受信の論理同期（kind 5）で欄4がこの8バイトに完全一致した場合だけ、拒否理由を `lan_lyra_dest_networking` と記録する。値は記録せず、類似値や連結値は `lan_lyra_dest_other` のまま。trust 値から宛先や通常共有の送信順は推定できない。

制御試験では HyperClix の `mishare`、`express` と NekoDrop の `features.proto`、`transfer::envelope`、`express::frame`、`Frame::parse` 等を使う。欄の値と順序は試験側が指定する。比較点は **MiExpress の内側のフレーム**。独立した KCP に直接渡して制御処理を試し、実セッションの SDK 外枠や NekoDrop の UDP ループは実行しない。チャンク試験は別のメモリ内ストリームで既存の符号化・読取関数を使う。鍵合意の結果、利用者の承認、ファイル保存、受領成功は仮定しない。

## beta.1 と現行ソース

[比較試験](compare.py) は job89 の合成試料と長さ付きバイト列の SHA-256 が一致することを確認し、一度だけ作った入力を両版に渡す。受信は `LyraListener._opening`、KCP、`lyra_receive.receive` を通し、同期返信の全バイトとエンジンのイベント列を、探索は仮想 IPv4 上で `vendor_lan.observe` から候補の `rows / select` までを照合する。再実行で受信8組と探索6組が通過した。

| 同一入力 | beta.1 | 現行 |
| --- | --- | --- |
| Apple 宛て、通常・最大番号 | 交渉で OtherError | 鍵合意開始 |
| Android 宛て | 鍵合意開始 | 鍵合意開始 |
| trust 16、宛先なし、スロット0、サービス要求先着 | 交渉で OtherError | 同じ失敗に個別の診断が付く |
| 論理同期の末尾1バイト欠落 | 15秒でタイムアウト | 同左 |
| 有効な媒体128、ポート65534の例 | 選択可 | 選択可 |
| 有効な媒体256、20秒後に初出の媒体128 | 候補なし | 選択可 |
| ポートが別の TXT だけにある | 候補なし | 候補なし |
| ポート65535 | 選択可 | 候補なし |

旧実機7件の交渉停止（3〜8 ms）と同じ失敗分類は複数の合成条件で生じる。宛先・原因は未確定で、仮想時計の値から実機の時間は推定できない。探索は旧20秒・現行120秒の窓と表示時の選択可否を確認した。120秒直前の再質問は [既存試験](../../../../tests/test_lyra_final_query.py)、外部スキーマの詳細は [schema-check](../schema-check/README.md) に分けている。通常画面での双方向転送には、実機での正規の利用者確認と認証を含む検証が残る。
