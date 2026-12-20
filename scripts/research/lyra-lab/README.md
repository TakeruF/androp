# anDrop Lyra Lab 0.1 β

2026-12-15 JST。Apple Silicon Mac 用の独立した試験アプリ。小米・Redmi の標準共有機能に対し、同一アカウント、同じ LAN 上で 13 バイトを往復する試験用。スマホに USB デバッグや検証 APK は不要。Mac に小米互联服务や Windows 版 NekoDrop をインストールする必要もない。

**市販端末での動作と Xiaomi の実際の QR 認可は未確認。** 端末が Lyra を広告しない場合、別アカウント同士、Wi-Fi Direct しか使えない環境、vivo と HONOR はこのアプリの対象外。[中国語の試験手順](test.zh-CN.md) も参照。

## 手順

1. Mac と対象端末を信頼できる同じ Wi-Fi に接続。スマホをロック解除し、Bluetooth と小米互传を有効にする。Mac 上で操作するのは `build/native-13910/anDrop Lyra Lab.app`。通常の anDrop は変更しない。
2. 「端末を検索」を押す。macOS にローカルネットワークの許可を求められたら内容を確認する。60 秒間、2 種類の Bonjour サービスを検索する。この時点ではアカウントを読み込まず、端末へ直接接続しない。表示名だけで本人性は保証されない。自分の端末を特定できなければ中止する。
3. 自分のスマホを選び、登録内容を確認する。「小米のQRを取得」を選んだときだけ Xiaomi のサービスに接続する。スマホの小米アカウントで QR を読み、表示された内容を確認して自分で許可する。パスワード入力を求める画面は Mac 側にない。QR や認証画面の画像は共有しない。
4. 同じ接続先を再発見したら「13バイトを送信」を押す。スマホで承認を求められたらファイル名を確認して許可する。MAC 側で送信の完了応答を確認後、スマホで受け取った `anDropFixture.txt` を小米互传の `anDrop Lab` に送り返す。同名ファイルが既にあってスマホが自動改名した場合、今回受け取ったファイル名を確認してから試す。
5. Mac で「受信して照合」を選ぶ。試験に通るのは指定名・サイズの 1 件で、受け取った中身が改行なしの `anDropFixture` と一致した場合。SHA-256 は `dfc935044cbbecf8aad83eb9391e7d0be7fda9dc7dd51b34185b5a9e1246b193`。受信単独での成功と、送信の完了応答を経た往復成功は区別する。

登録後の試験は最大 5 分。返信を待つ間に mDNS の更新が止まっても、既存の受信処理を維持する。受信前の辞退や想定外のファイルには拒否を返し、処理の終了を最大 3 秒待つ。相手が拒否を確認したという保証はない。

## データの扱い

- `en0` を優先し、ほかに使える候補が 1 つだけならそのインターフェースを使う。対象は RFC 1918 の同じ IPv4 サブネット（/16〜/30）。Mac の Wi-Fi 切り替えはない。探索には `_lyra-mdns._udp` と `_mi-connect._udp`、接続には AppData にあるポートを使う。名前が空・IP のみ、1024 未満のポート、異なるサブネット等を除外する。
- [画面](LyraLab.swift)と[制御処理](bridge.py)は標準入出力で通信する。UI は対象の IP、任意ファイルのパス、他アプリの資格情報を指定できない。選択した候補を短期のランダムな値で参照し、選択後のワーカーは許可された 1 件だけで同一アカウントの認証を試みる。名前と IP は認証の代用にならない。
- [認可処理](identity.py)の接続先は HTTPS の `account.xiaomi.com` と `idm.api.io.mi.com` に限定。認可を完了すると試験用の PC （OTHER_PC、種別 21）を新規登録する。Mac は認可用トークンをファイルに保存しない。アカウント ID、試験用 ID と証明書、鍵を専用の一時ディレクトリに置き、停止・終了時に受信データと一緒に削除する。強制終了やクラッシュによる残存はあり得る。試験ごとに再認可が必要。**Xiaomi アカウント側に登録が残る場合がある。** 再試行前には自分のアカウントで登録状況を確認する。
- 初期版の画面は日本語と中国語に対応。試験結果を自動送信しない。失敗時は機種、OS、小米互传の版、画面の段階名と経過時間だけを記録する。認証情報、機器名、アドレスを報告に含めない。

## 根拠と試験範囲

[NekoDrop の小米ワーカー](https://github.com/zheznanohana/nekodrop/tree/583ee5bcac07503a1f341a458d14b8ecdbc17167/rust/crates/nekodrop-xiaomi)を Apple Silicon 用にビルドした。GPL-2.0-only の[変更点、ライセンス、再現用差分](worker/README.md)は別に管理する。アプリとは独立した実行ファイル。アカウントの処理は [HyperClix](https://github.com/ZeroFormStudio/HyperClix/tree/4954d0adf03f790a4d55f21755813d9610dfbbbd/crates/hyperclix-core/src/identity) も参照した。[MIT 表示](LICENSE.hyperclix.txt)を同梱する。独立したローカル署名の実験ビルドであり、通常配布、ストア申請、アップデート配信の対象外。

| 試験 | 確認できたこと |
| --- | --- |
| 署名済みアプリの起動・停止 | サンドボックス内で本体、Python、Rust の各プロセスが起動。IPv4 のマルチキャスト参加と両サービスの検索開始後に停止 |
| [公開広告データの照合](../xiaomi-apple-mdns.md) | 合成 TXT と NekoDrop のテスト広告を解釈。後者では `connect_info` と判定 |
| [純正パーサー試験](../virtual-union/xiaomi-proto.md) | 仮想 Android 16・17 で MiShare 5.5.0 が送信要求、承認、拒否、完了を解釈。6 種類の入力を両プロジェクトの schema と照合 |
| [テスト用認証局と Rust の結合試験](check_worker.py) | テスト用の証明書を読める。別アカウント、端末秘密鍵欠落を拒否。Xiaomi へは接続しない |
| ワーカーのループバックと制御の模擬試験 | 1,300,001 バイトと空ファイルでローカルのデータ転送を確認。13 バイトの往復に関しては合成イベントで承認と照合を確認 |

純正共有先への表示、QR 認可、端末証明書の実発行、実機との通信は上記の結果からは分からない。NekoDrop の Windows 版とは端末登録方式に差がある。試験版は一時的な種別 21 の登録だけで送受信を試す。接続先が変わったときや未確認の認可 URL が返ったときは停止する。

## ビルドと再検査

anDrop の既存ビルド環境、Xcode、Apple Silicon、macOS 14 以降、Rust と Cargo が必要。作業用の専用ディレクトリは `build/native-13910`。Rust は 1.100.1 で試験。新規チェックアウト時はリポジトリ直下から以下を実行する。

~~~sh
base="$PWD/build/native-13910"
mkdir -p "$base"
git clone --filter=blob:none --sparse https://github.com/zheznanohana/nekodrop.git "$base/nekodrop"
git -C "$base/nekodrop" sparse-checkout set rust app/client/Protocols/xiaomi
git -C "$base/nekodrop" checkout --detach 583ee5bcac07503a1f341a458d14b8ecdbc17167
CARGO_HOME="$base/cargo-cache" cargo fetch --manifest-path "$base/nekodrop/rust/Cargo.toml" --locked --target aarch64-apple-darwin
~~~

準備後の再検査では既存のソースとキャッシュを使用する。

~~~sh
bash scripts/research/lyra-lab/worker/build.sh
build/sandbox-venv/bin/python -B -m unittest discover -s tests -p 'test_lyra*.py'
build/sandbox-venv/bin/python -B scripts/research/lyra-lab/check_worker.py
build/sandbox-venv/bin/python -B scripts/research/lyra-lab/build.py
codesign --verify --deep --strict 'build/native-13910/anDrop Lyra Lab.app'
~~~

次の試験だけは実際に LAN の mDNS 検索を開始する。端末を選択せず、QR 認可もしない。

~~~sh
'build/native-13910/anDrop Lyra Lab.app/Contents/MacOS/LyraLab' --check-discovery
~~~
