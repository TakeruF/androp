# 隔離された Android 仮想端末での DFile 試験

HONOR の `HnNearby` に含まれる `libhmtp_jni.so` は `libnstackx_dfile.so` などを介して、メーカー固有の `libimonitor.so` や `libhwlog.so` に依存する。ここでは公開実装の T2Stack を Android NDK でビルドする。メーカー製ライブラリや Android のシステムファイルは使用・変更しない。対象は合成データの転送で、実機の発見・認証・共有 UI は含まない。

## ビルド

次のソースを同一ディレクトリの下に用意する。ビルドスクリプトによるダウンロードは行わない。

| ディレクトリ | 照合したリビジョン |
| --- | --- |
| `t2` | [OpenHarmony communication_t2stack](https://github.com/openharmony/communication_t2stack/tree/fbf280db18092eb00bb065e59ce6676c7b85b8c9) |
| `bounds` | [OpenHarmony third_party_bounds_checking_function](https://github.com/openharmony/third_party_bounds_checking_function/tree/61baa7a3eb9347efca58397d1d0504faa96d79f0) |
| `mbedtls` | [Mbed TLS 2.28.10](https://github.com/Mbed-TLS/mbedtls/tree/2fc8413bfcb51354c8e679141b17b3f1a5942561) |

```sh
bash scripts/research/honor-android/build.sh /path/to/dependencies
```

macOS の Android SDK、NDK 28.2.13676358、CMake 3.22.1 を使用。出力先は `build/honor-android`、対象は arm64-v8a、API 33 以上。動的依存は `libc.so`、`libm.so`、`libdl.so` のみ。T2Stack の Linux 用構成で mbedTLS を有効にし、短い名前のループバックインターフェースも選べるよう `DFINDER_SUPPORT_MULTI_NIF` を指定した。

## 確認方法

試験は外部へ到達できない使い捨て AVD 内の専用作業ディレクトリで行う。全バイナリが IPv4 ループバックのみを指定し、ファイルの暗号化に 16 バイトの試験鍵を使う。鍵やファイル内容をログに出さない。

- `dfile-loopback` は単一プロセス内で鍵を生成し、13 バイトを送信する。送受信の両方の完了通知と保存内容を確認し、成功時に `verified=13` を返す。Android 17、API 37、16 KiB ページの AVD で `result=0 events=1e5a verified=13` を確認した。
- `dfile-key-check` は送信鍵と受信鍵を 1 ビットだけ変える。ファイル一覧の到着と明示的な受信失敗があり、ファイルの中身が保存されなかった場合だけ `rejected=1` になる。接続失敗やタイムアウトだけでは成功にしない。
- `dfile-peer receive` は標準入力から 16 バイトの試験鍵を読み、127.0.0.1 のポート 53441 で待機する。保存先は空の `./out`。準備・一覧・受信確認で順に `ready`、`list`、`received` を返し、送信側の完了を待って標準入力の `C` で終了する。
- `dfile-peer send` は同じ方法で鍵を受け取り、127.0.0.1 のポート 53442 宛に `anDropFixture.txt` の固定データ 13 バイトを送り、成功時に `sent` を返す。送受信の役割ごとに別の中継先を使うため、同じ端末でこの 2 コマンドを直接つなぐ構成にはしていない。
- [DTCP 連携試験](../honor-dtcp.md) では `dfile-peer-udp` の第 2 引数を `dtcp` にする。
  送信側は制御処理が決めたポートを鍵に続く 2 バイトで読み、この試験の中継先 53442 だけを受け付ける。
  受信側は開始時に専用の `out` ディレクトリを新規作成する。書き込み終了時に
  `NSTACKX_DFileClose` を呼んでから `closed` を返し、試験用の標準入力で判断を待つ。
  `P` なら通常ファイル・サイズ・全バイトを再検査し、新規ディレクトリ `published` へ移動する。
  `D` なら一時ファイルを破棄する。転送途中の中断は別途 `X` で通知し、受信成功として扱わない。
  これらは試験プロセス内の指示で、DTCP や DFile の通信に新しいコマンドを追加していない。

上記の既定は TCP。T2Stack の `nstackx_dfile.c` で `NSTACKX_DFileSetCapabilities` が引数を反映しないため、UDP 試験の `dfile-peer-udp` と `dfile-loopback-udp` だけ、ビルドディレクトリに作るコピーで `g_wlanCatagory` の初期値を `NSTACKX_WLAN_CAT_TCP` から `NSTACKX_WLAN_CAT_5G` に変更した。`CapsTcp` が偽になり、既存の UDP 処理が選択される。この変更で暗号処理や外部のソースツリーは変わらない。

## Mac の純正 DFile との接続試験

2026-12-19 の比較用に `dfile-peer-progress` を追加した。従来の `dfile-peer-udp` と同じ T2Stack の静的ライブラリを使い、単一転送ごとに終了する検証用プロセスにだけ次の処理を加える。ベータや実機用の追加ソフトには含まれない。

- [受信の進捗通知](legacy_progress.c) は T2Stack の受信状態とタイマーを利用する。`FileManagerGetTransUpdateInfo` で書き込み済みのバイト数が増え、かつファイル全体には達していない場合に限り、旧形式のデータ ACK を送る。転送の完了通知、書き込み成功の判定、ファイル公開の判断は元の処理のまま。
- `legacy_progress.c` の対象はこの実験の UDP セッション 1 件。公開実装の `nstackx_file_manager.c` で、受信した暗号文の検証、書き込み、`receivedBlockNum` の更新、`FileManagerGetTransUpdateInfo` から返す転送量の計算の順序を確認した。全体の SHA-256 は DTCP の公開直前と保存後に別途照合する。
- [仮想端末内の待ち行列](../honor-dfile/guest_window.h) では中継プログラムと試験プロセスだけで 1 個のカウンターを共有する。未読のデータグラムが 32 件に達したら、受信プロセスが読み取るまで送信を待つ。カウンターにはデータ本体も鍵も含めない。この配信制御は仮想環境のループバック区間に限る。中継は受領確認を生成しない。

再現方法と従来の試験結果は [Mac 側の検証記録](../honor-dfile/README.md) に記載した。

[再現コマンドと結果](../honor-dfile/README.md) を参照。`send-large` と `receive-large` は 100 MiB の合成ファイルを扱う。各 256 バイトの先頭に位置を記録し、受信時に EOF まで全バイトを照合する。`AVD_FAST_START=ON` を指定してビルドした場合だけ、UDP のビルド用コピーで、Wi-Fi 速度が得られなかった場合の初速推定を 3 MiB/s から 18 MiB/s に変更する。既定の OFF でビルドし直すと、元の推定に戻る。

2026-12-17 の追加計測では、試験用の `dfile-peer-udp` だけで `recvfrom` の戻り値を集計する。対象は仮想端末内の中継から受け取ったデータフレームだけ。件数、最後のブロック番号、連続しなかった回数、最初から最後までの時間を専用の一時領域に記録する。件数には重複が含まれ、番号の不連続には同じ番号の再送も含まれる。ファイル内容、接続元、鍵は記録しない。データや戻り値は変更しない。中断試験の集計値は約 200 ms 間隔の途中経過で、保存完了時は終了前にも更新する。

[サイズ別試験](../honor-dfile/README.md) では、試験用の `dfile-peer-udp` に
`receive-8m-large`、`receive-16m-large`、`receive-20m-large`、`receive-24m-large`、
`receive-32m-large` を追加した。これらは `dtcp` 指定時の受信に限定する。
既存の 100 MiB のバイト列から指定した長さまでを照合し、末尾に余分なデータがあれば拒否する。
サイズに応じて ACK の生成方法や終了条件を変える処理はない。
