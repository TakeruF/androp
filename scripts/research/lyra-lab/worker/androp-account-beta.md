# anDrop Beta 用 Lyra ワーカーのオフライン検証

2026 年 12 月 20 日変更。独立した NekoDrop ワーカー向けの[開発用追加差分](androp-account-beta.patch)。元のライセンスとこの差分は [GPL-2.0-only](LICENSE)。上流のライセンスとプロトコル定義の帰属表示を維持する。既存 Lab のビルド、通常版、Beta の同梱対象には追加しない。

**実通信は両方向とも無効。** 適用後の実行ファイルは引数を解釈せず無出力で 78 を返す。ライブラリの Lyra 入口とセッション開始も、資格読込・探索・接続に先立って拒否する。環境変数や引数で解除できない。実際の Beta ホスト、本人の承認、登録の正当性、選んだ一台の完全な所有・同一性をここでは証明できない。将来の対象は macOS 14 以降で `XIAOMI_BETA` と `XIAOMI_ACCOUNT_BETA` を明示した実アプリだけ。フラグだけで本人性や所有を証明することはできない。

## 合成試験で確認する範囲

- 送信サービス要求と受信成功応答の共通の自己情報は、実アプリ ID `com.takeruf.anDrop.beta`、Darwin 5、版 1。受信成功応答は直列化のみを試す。物理・ネットワークの端末種別は登録済み OTHER_PC 21 だけを許し、他の値を変換しない。表示は Mac、媒体は既存の物理 LAN と同じ 128 に限定。ファイル提示には固定版のスキーマにある端末名を使用する。
- `00150323` はネットワーク参加先でユーザーデータは空。Android の共有サービスは送信先専用。自分が提供するサービス一覧は空。anDrop への割り当てを確認できた受信先はゼロのため、自己 ID を含め全宛先を拒否する。同期先の不一致、サービス拒否、成功値の欠落、異種応答はそこで停止する。
- ファイル制御は版 1、期待するタグ、明示された非空本文を要求する。タグ 1 と 7 は同一の正の要求 ID とジョブ、2 と 8 は同一要求 ID を照合する。固定スキーマでは 2 と 8 にジョブ欄がない。2 は明示された 0 が承諾、1 が辞退。8 は action なしだけを認める。未知欄・重複欄を黙って落とさないよう、ファイル制御は Prost の再符号化とバイト一致する形に限定した。意味が同じでも欄順の違う実装は拒否し得る。
- ローカル承認は一覧検査後に受信ジョブごとに一度だけ作る。実験用の `asked` に含む `approval` とジョブ `id` の両方が一致し、`accept` が真偽値の回答だけを一回消費する。旧 Lab とは連結しない。

## 手元での再現

リポジトリ直下で実行する。参照元は NekoDrop `583ee5bcac07503a1f341a458d14b8ecdbc17167` に [selected-peer.patch](selected-peer.patch) だけを適用済みのソース。未適用の上流から始める場合は専用コピー内で先にその差分を一度適用する。既存の build.sh は使わない。事前配置された Rust とローカルキャッシュのコピーだけを使う。

~~~sh
set -eu
umask 077
base="$PWD/build/native-13910"
worker="$PWD/scripts/research/lyra-lab/worker"
job="$PWD/build/overnight-1219/job254"
mkdir -p "$job"
work="$(mktemp -d "$job/check.XXXXXXXX")"
mkdir -p "$work/src" "$work/home" "$work/tmp" "$work/cache"
rsync -a --exclude=.git/ "$base/nekodrop/" "$work/src/"
cp -R "$base/cargo-cache/registry" "$work/cache/"
cd "$work/src"
patch -p1 -F 0 -R -f --dry-run < "$worker/selected-peer.patch"
mkdir -p rust/crates/nekodrop-xiaomi/src/lyra/beta
patch -p1 -F 0 -f < "$worker/androp-account-beta.patch"
cd rust
offline_cargo() {
    env -i PATH="$base/rust-kit/bin:/usr/bin:/bin:/usr/sbin:/sbin" \
        HOME="$work/home" TMPDIR="$work/tmp" CARGO_HOME="$work/cache" \
        CARGO_TARGET_DIR="$work/target" CARGO_NET_OFFLINE=true \
        CARGO_PROFILE_DEV_DEBUG=0 CARGO_PROFILE_TEST_DEBUG=0 \
        CARGO_PROFILE_DEV_STRIP=none CARGO_INCREMENTAL=0 \
        cargo "$@" --locked --offline -j 4 -p nekodrop-xiaomi
}
offline_cargo test --lib lyra::beta::tests::
offline_cargo build --bin nekodrop-xiaomi
rc=0
"$work/target/debug/nekodrop-xiaomi" --lyra </dev/null >"$work/out" 2>"$work/err" || rc=$?
test "$rc" = 78 && test ! -s "$work/out" && test ! -s "$work/err"
~~~

対象はソケットを開かない新規 9 件のみ。全件実行には上流のループバック試験が含まれるため、この手順では実行しない。実機の受理、サービス利用許諾、到着時刻を含む通信順序、認証済みの端末間転送、ホストでの最終保存と受領通知は未検証。Swift の登録・Keychain・匿名パイプや通常 UI はこの差分に含まない。
