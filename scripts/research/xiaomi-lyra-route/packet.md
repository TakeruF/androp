# MiShare 純正 Packet のオフライン試験

2026-12-17 JST。MiShare 5.5.0 で送信用のファイルを作り、純正のストリームから全バイトを読み出した。Android 16・17 の隔離した仮想端末で、3 件の往復と、100 MiB の途中破棄・再試行・再読込を確認した。ファイルへの書き込みは試験コードが担当した。受信した Packet が純正アプリで保存されるか、実機と接続できるかは未確認。

後続の[純正受信処理の試験](receive.md)では、保存完了と完了要求の順序を変え、純正コードが応答する条件を 8 通り確認した。

## 純正コードを実行した範囲

[MiShare の標本](README.md) の DEX では `Packet.fromFileStream` が `NPacket.fromInputStream` に長さ −1、ファイル名、ファイル ID を渡す（0x3f5664）。`NObject` のクラス初期化で `micontinuity_sdk` を読み込む（0x3f99b8）。[呼び出し側](offline-transfer.md)の送信処理と同じ公開 API を使用した。

無改変の MiShare.apk は検証前にハッシュと署名を照合する。試験アプリは [Probe](../virtual-union/codec/Probe.java) で APK のハッシュを再確認し、端末にインストールした標本から公開クラスと arm64-v8a の `libmicontinuity_sdk.so` を読み込む。ライブラリの SHA-256 は `2dc9f9d598ea947826c4d945fba7e0765200a7aed0d1f0a152d7b862d06d5df4`。試験プログラムに APK やライブラリを同梱しない。

| [純正 Packet の呼び出し](../virtual-union/codec/MiPacket.java) | 確認した結果 |
| --- | --- |
| `fromBytes` → `asBytes` | 種別 1。P1.d の制御データの長さと全バイトが一致 |
| `fromFileStream` → `asInputStream` | 種別 2。名前と ID が一致。長さは −1 のため実際に読んだバイト数を検査 |
| `fromFile` → `asInputStream` | 種別 2。保存したファイルの名前、ID、長さ、全バイトが一致 |
| `asFile` と `asOutput` | 別々の送信用 Packet に対し、1 秒後の確認でファイル作成なし、出力 0 バイト |
| ファイルの `discard` | `isDiscarded` が false から true へ変化。受信を示す `isReceived` は false のまま |

今回の観察からは、受信側で生成された Packet の `asFile` がどのタイミングで保存を完了するかは判断できない。

## 合成データでの試験

- [3 件の往復](../virtual-union/mi_exchange.py)はテキスト 2 件と ZIP の計 559 バイト。[試験アプリ](../virtual-union/codec/MiBatch.java)は制御メッセージを純正のバイト用 Packet に通す。Mac からのデータは試験用配列を検査してから送信用 Packet を作り、そこから読み出した内容をアプリ専用領域に保存する。逆方向は保存済みのファイルから純正 Packet を作り直し、読み出したバイト列を Mac に返す。順序変更、重複、不足、未知の ID、内容違い、古い完了通知・応答を判定するのは試験コード。仮想端末と Mac をつなぐのは専用の ADB 経路。
- [100 MiB の試験](../virtual-union/codec/MiPacketLarge.java)は仮想端末内で完結する。[Mac 側](../virtual-union/mi_packet.py)からは合成データの先頭 64 KiB だけを渡す。端末でブロックの SHA-256 を確認し、各ブロック冒頭の 8 バイトを開始位置に置き換えて 1,600 個並べる。[従来の Python 試験](xiaomi_transfer.py)と同じデータになる。
- 32 MiB まで読んだ時点で明示的に `discard` し、試験コードが書きかけのファイルの長さを検査して削除する。別 ID の新しい Packet を作って先頭から読み直し、100 MiB を保存して同期する。純正 `fromFile` で開き直した内容も含め、長さと SHA-256 を照合した。最後に別プロセスの `stat` と `sha256sum` で 104,857,600 バイト、`06cbdec499146797c3f68760a97e87a1db7f53057cc34ffdbf6706c1a1ede1c3` を確認し、試験用ファイルを削除する。

この試験では NetBus の接続・認証や通信上のフレームを扱わない。純正の受信画面、転送速度、電波が途切れた際の再試行、大学の Wi-Fi での改善を確認するには別の試験が必要。

## 再現

[隔離環境の手順](../virtual-union/oem.md)に従い、確認済みの MiShare.apk と MiConnect.apk を用意する。他の AVD 試験と同時に実行しない。Python は `build/sandbox-venv/bin/python`、または `WIRE_PYTHON` で指定したものを使う。アカウント、QR、実機は不要。

```sh
MI_PACKET=1 bash scripts/research/virtual-union/oem.sh 37 build/lightweight-13907 xiaomi-candidate
MI_PACKET=1 bash scripts/research/virtual-union/oem.sh 36 build/lightweight-13907 xiaomi-candidate
PYTHONPATH=tests build/sandbox-venv/bin/python -B -m unittest test_xiaomi_packet test_xiaomi_batch
```

AVD の成功時は `mi_packet_sender_no_output_1s_discarded` と `mi_packet_32_discard_100_retry_reread` に続き、3 ファイル試験の成功と `file readback and discard verified` が出る。最後の Python 単体試験はホスト側の計測と判定、ローカル標本がある場合は JNI 関数の存在も検査する。純正コードの実行には AVD が必要。
