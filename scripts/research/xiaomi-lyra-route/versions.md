# MiShare の世代別比較

2026-12-16 JST。対象は `com.miui.mishare.connectivity` の署名済み APK 3 本。Android SDK の apksigner で署名を検証した上で、各 APK の `classes.dex` を静的に比較した。公開配布の [4.0.7.global と 4.1.1](https://apkandroidstorage.com/apps/mi-share/) および[保管済みの 5.5.0](../xiaomi-union.md)を使用した。配布サイトの版名と実際の APK 内の版名は照合済み。ROM との組み合わせや機種ごとの機能フラグは不明で、特定の HyperOS 版や端末の挙動までは保証できない。

## 比較結果

別アカウント用の探索サービス `00270525` に対応するコードが全標本にある。すでに Apple 端末として認識された Mac への転送で、転送チャネル作成時に探索媒体のビット集合が正の値かつ `0x20002` の部分集合（BLE 系のみ）なら P2P 32 に進む。mDNS 4 が同じ候補に加わると WLAN 128 に進む。4.x ではこの分岐を DEX の条件ジャンプと呼び出し先の両方で照合した。

| アプリ内の版名 | versionCode | target SDK | Basic 開設 | P2P 開設 | WLAN 開設 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 4.0.7.global | 40007 | 35 | 10 秒 | 10 秒 | 10 秒 |
| 4.1.1 | 40101 | 35 | 10 秒 | 10 秒 | 10 秒 |
| 5.5.0_20261029_1004 | 50500 | 36 | 15 秒 | 75 秒 | 15 秒 |

時間は `ClientChannelOptionsV2.setTimeout` への入力値をミリ秒から換算したもの。4.x は転送媒体で分岐する前に共通値を設定し、5.5.0 は Apple 向け P2P を長く待つ。ファイル本体の転送制限時間はこの比較から判断できない。3 版で共通の最初の試験は BLE と mDNS が同じ候補に集約されるかの観察。MiConnect の版差、実際の探索サービスの有効化、未連携時の候補表示、承認、接続・送受信は別途検証が必要。global 版に同じコードがあっても有効とは限らない。

## BLE の後から mDNS が届く場合

[MiVersions.java](../virtual-union/codec/MiVersions.java) は MiConnect 6.0.456.10 の AIDL v1 と v2 を同一プロセス内で再生し、MiShare 各版の Parcelable 復号処理、発見リスナー、送信設定、経路判定を呼ぶ。Mac の種別 13～17 ごとに相手の UID ハッシュが欠ける場合と、異なる場合を試す。ローカル側の値は合成の固定値。4.x の `t0.a` は `TextUtils.equals`、5.5.0 の `u1.b0.a` は空や `0000` を弾く `d2.i.L` を使うため、4.x の両側欠損を本人確認の根拠には使えない。端末内のユーザー情報を取得する部分は実行せず、該当する比較と RemoteDevice の構築だけを試験側でつないだ。

| 受信した更新 | 発見リスナーが保持する現在の候補 | 更新前に選んだ送信設定 | 再選択時の判定 |
| --- | --- | --- | --- |
| 最初の Apple BLE | `0x20000` | 未選択 | 基本チャネル、承認後に P2P |
| 別 ID の mDNS | 元の候補は `0x20000` | BLE のまま | 元の候補は BLE のまま |
| 同じ ID で mDNS 追加 | `0x20004` | BLE のまま | WLAN |
| 同じ ID から mDNS 消失 | `0x20000` | mDNS 併存時の選択は WLAN のまま | 基本チャネル、承認後に P2P |

3 版とも同じ ID の更新でリスナーのマップに新しい RemoteDevice が入る。更新前と後は ID による等価判定が真でも別のインスタンスである。5.5.0 では後段の発見元統合 `t1.e.c` と `t1.e.h` でも最新の候補を照合する。4.x の発見元統合はアプリ専用のログ処理を必要とするため、発見リスナーのマップと下記の画面用モデルを別々に照合した。

4.0.7.global の `h2.x.c` は種別だけを検査し、媒体 0 の合成 Mac もリスナーを通る。4.1.1 と 5.5.0 は Apple の媒体が 0 または 128 だけなら通さない。128 は WLAN の接続媒体の値で、mDNS の探索媒体は 4。媒体 0 からの接続は試さない。

各版の送信設定には実際の MiShareTask を渡す。4.x は端末参照、5.5.0 はタスク経由で端末を読む。送信モジュールの生成、無線通信、認証は行わない。実機試験では mDNS の追加後に Mac を選び直した場合と、BLE だけの時点で選んだ場合を分ける。

| DEX の確認箇所（16 進） | 4.0.7.global | 4.1.1 | 5.5.0 |
| --- | --- | --- | --- |
| 初回検査の code_item | 312cb0 | 33d4cc | 51bc34 |
| リスナー Map.put | 310694 | 33be86 | 51a422 |
| 送信設定の保存 / 読出し | z2.l$a 48f56c / 48f42c | a3.l$a 147f60 / 148028 | T1.r$a 1cebcc / 1cec2c |
| 基本接続で保持 / 後続接続へ渡す | q2.k 45537c / 45540a | r2.k 47a1c0 / 47a24e | J1.n 1a7bd0 / 1a7c72 |

最後の行は静的な命令照合。5.5.0 の `T1.r$a.c` は `s1.l.f` を介して MiShareTask.device を読む。`J1.n.e` が保持するのはこの時点の端末参照で、`J1.n.O` は同じフィールドを参照する。[DiscoveryReplay](xiaomi_discovery.py) では `select()` で選択時点の値を保持し、同じ相手に `update()` 後に `select()` し直した場合に新しい経路を返す。

### 一覧の更新と送信処理の境界

2026-12-17 JST。3 版とも通常の `MiShareTransferView` から Lyra に送る経路では、**新しいタスクを作成した時点の一覧の端末情報**を使う。既存タスクに対して Lyra 送信直前に探索マップを再検索する命令は、この経路には見つからなかった。mDNS が通知済みでも、一覧への反映が終わっているかが重要になる。

1. 各版の一覧アダプターは端末 ID（候補の `c`）が一致すると既存行の `p` を呼ぶ。候補の `b` が新しい RemoteDevice に置き換わる。5.5.0 では `i$g.run` → `b1.c.I` → `b1.b.d` が更新を一時保留する場合がある。反映時は `b1.c.e` の親呼び出しで `a1.a.I` → `a1.a.b0` に進む。
2. 画面の送信処理は候補の `b` を読み、新しい MiShareTask の `device` に代入する。サービスの通常送信分岐でタスク管理側が端末情報を書き込む際も、値の出所は渡されたタスクの `device`。5.5.0 の `MiShareService.q0` は Lyra と互伝連盟で呼び出し先が分かれる。後者の `v1.c$f$g` で見つかったマップ参照とタスク更新（`52bb84`、`52bb90`）は受信側の処理である。
3. [MiVersions](../virtual-union/codec/MiVersions.java) では実際の候補クラスの `p` を実行した。名前やモデルを一定にすると戻り値は false でも `b` は更新された。更新後の行から作成したタスクは WLAN 判定、先に作成したタスクは引き続き BLE 限定と判定した。mDNS 消失時は逆の組み合わせになった。発見から画面に届く時間、表示、タップ、システムサービスによる送信は再現していない。行とタスクの間は以下の命令をもとに試験側で接続した。

| classes.dex 中の命令（16 進） | 4.0.7.global | 4.1.1 | 5.5.0 |
| --- | --- | --- | --- |
| 行の更新呼び出し / 端末の代入 | 43138c / 452a38 | 45ce58 / 4778a8 | 2071b0 / 4693d8 |
| 行から読んでタスクへ代入 | 2b8bf4 / 2b8bf8 | 2c2d54 / 2c2d58 | 3e7cdc / 3e7ce0 |
| タスク管理での読出し / 書込み | 306722 / 306e4e | 3330c2 / 3337ee | 50e2cc / 50efb2 |
| サービスから Lyra へ / 送信設定に反映 | 289f1c / 3151ba | 2940c0 / 340f1a | 3a2cfa / 5201cc |
| 設定参照の呼び出し / タスク端末の取得 | 48fa3a / 305d80 | 14858e / 332700 | 1cfc0c / 50cc68 |

[自動照合](../../../tests/test_xiaomi_versions.py)では上表の呼び出し命令、フィールド番号、行からタスクに渡すレジスタを比較する。分岐の意味と呼び出し先の確認は DEX の静的読解に基づく。NFC、OneHop、外部共有画面など別経路への一般化はできない。

## 複数ファイルの送信要求

[共通の合成ファイル](../batch_fixture.py)の「日本語.txt」「中文.txt」「資料 文件夹.zip」を使用。ZIP は日本語と中国語のテキスト、空フォルダ、空ファイルを含む 532 バイト。ZIP 単体の要求は 208 バイト、3 件の FileInfo を含む要求は 477 バイト。3 版の純正コーデック（`v2.d`、`w2.d`、`P1.d`）で、順序、名前、サイズ、ID、SHA-256、MIME を復号し、再符号化と純正 builder からの生成でも同一バイト列になることを照合する。最後の 1 バイトが欠けた入力は拒否を期待する。[MiFileSend.java](../virtual-union/codec/MiFileSend.java) の対象は転送前のオファー。ファイル本体の転送や保存は[別の模擬試験](offline-transfer.md)で扱う。

## 隔離環境での追試

```sh
PYTHONPATH=tests build/sandbox-venv/bin/python -B -m unittest test_xiaomi_versions
MI_VERSIONS=1 bash scripts/research/virtual-union/oem.sh 36 build/lightweight-13907 xiaomi-candidate
MI_VERSIONS=1 bash scripts/research/virtual-union/oem.sh 37 build/lightweight-13907 xiaomi-candidate
```

旧版の APK は下記の配置を使う。試験専用アプリには署名とハッシュを検証した旧 2 版の先頭 DEX を読み込み、各版を独立したクラスローダーで実行する。API 36・37 で 3 版とも複数ファイルのオファー、一覧の行の更新、送信設定の保持を含む試験が成功し、`mac_407g_411_550_no_uid_ble_mdns_retained` を確認した。API 36、37 は仮想 Android の OS 世代で、HyperOS の版を表すものではない。

## 命令の根拠

表の値は `classes.dex` 先頭からのバイトオフセット（16 進）。`if-eqz` は BLE のみの判定が偽なら WLAN の呼び出しへ分岐する。真なら 4.x は直後の `goto` から P2P、5.5.0 は直後に P2P を呼び出す。4.x の `P` はコールバックを経由する。

| 観察箇所 | 4.0.7.global | 4.1.1 | 5.5.0 |
| --- | --- | --- | --- |
| BLE のみの判定マスク | 4181a4 | 4403fc | 46ad50 |
| 転送媒体の if-eqz | 456788 | 47b5dc | 1a92f8 |
| P2P 呼び出し | 456796 q2.o.P | 47b5ee r2.o.P | 1a92fc J1.s.L |
| WLAN 呼び出し | 45678e q2.o.Q | 47b5e6 r2.o.Q | 1a9304 J1.s.M |
| P2P 32 / WLAN 128 | 455cfe / 4568b2 | 47ab42 / 47b70a | 1a8744 / 1a944e |
| Basic 待ち時間 | 453de8 | 478c58 | 1a6426 |
| P2P / WLAN 待ち時間 | 4563fa 共通 | 47b23e 共通 | 1a8f22 / 1a8f30 |

4.x の探索媒体は `h2.r$c.n`（311870）と `i2.s$d.g`（33d1d8）がどちらも `MediumType.mergeType(2, 4, 131072)` を返す。5.5.0 の受理条件と時系列は[個別の調査](README.md)を参照。

## 標本と再現

署名証明書 SHA-256 は 3 本とも `c9009d01ebf9f5d0302bc71b2fe9aa9a47a432bba17308a3111b75d7b2149025`。APK は Git 管理外で、配布しない。

| 版 | APK SHA-256 | classes.dex SHA-256 |
| --- | --- | --- |
| 4.0.7.global | `052ff63b0b5fcdda409f3f46cb4adc0b6c6224c7a974fa6b5d8665d35dd506b7` | `f0faa34d9e29763fbd9bd1d3cdc40c5f961a161a2ad0ec14b0725947c4b9921f` |
| 4.1.1 | `51dc1720c9fccafe1910cd0205943ba98cd868cb83e291632a8560850e542135` | `f374463522fa569c43b57f2a1a7a13b0ec02cdc826a54d105aaa4dc25214bd79` |
| 5.5.0 | `2af77172c368557f85df2286c955a9122de05210e9ccd340de2bf4d75c9209f8` | `32bbf222c29560a9b7c71945076bcf5e5e56c39a6423329d15b423dce010f3ff` |

リポジトリのルートで次を実行する。使用した Android SDK Build Tools は 36.0.0。インストールや起動は不要。

```sh
export JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"
sdk="$HOME/Library/Android/sdk/build-tools/36.0.0"
scratch=$(mktemp -d) || exit 1
trap 'rm -f "$scratch/classes.dex"; rmdir "$scratch"' EXIT
for apk in build/xiaomi-versions/MiShare407g.apk build/xiaomi-versions/MiShare40101.apk build/lightweight-13907/MiShare.apk
do
    "$sdk/apksigner" verify --print-certs "$apk" || exit 1
    "$sdk/aapt2" dump badging "$apk" | grep -E '^(package:|targetSdkVersion:)'
    shasum -a 256 "$apk"
    unzip -p "$apk" classes.dex > "$scratch/classes.dex" || exit 1
    shasum -a 256 "$scratch/classes.dex"
    case "$apk" in
        *407g.apk) offsets='4181a4|45678.|456796|455cfe|4568b2|453de8|4563fa' ;;
        *40101.apk) offsets='4403fc|47b5d.|47b5e.|47ab42|47b70a|478c58|47b23e' ;;
        *) offsets='46ad50|1a92f.|1a9304|1a8744|1a944e|1a6426|1a8f22|1a8f30' ;;
    esac
    "$sdk/dexdump" -d "$scratch/classes.dex" | grep -aE "^($offsets):"
done
```
