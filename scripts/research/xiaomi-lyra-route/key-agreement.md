# Xiaomi・Redmi の通常共有で要求される認証

2026-12-19 JST。MiShare の通常のファイル共有から Mac を選ぶ方向を調べた。既存の [Android 仮想試験](../virtual-union/codec/MiDiscovery.java)では、送信設定を MiConnect の `ClientChannelOptionsV2` として読み直し、`getTrustLevel() == 48` を確認している。今回の照合では純正 SDK をファイルとして読み、鍵の計算には新規に生成したテスト用鍵だけを使った。

**レベル 48 でも認証が必要。** 同じアカウントでの認証以外に、鍵合意を使う分岐がある。ただし端末の状態によって先に別方式が選択され得る。この結果から初回接続で選ばれる方式、ログインの要否、本人確認の方法、ユーザーによる承認の成否は決められない。Mac から Android への送信でも同じ条件が適用されるかは未確認。

## 両 SDK の静的照合

対象ファイルは [探索フィルターの照合](xiaomi_discovery.py)と同じ SHA-256 に固定した。以下の位置は Mac 用 micontinuity_sdk と MiConnect APK 内の `lib/arm64-v8a/libmicontinuity.so` のバイトオフセット。

| 処理 | Mac | Android |
| --- | --- | --- |
| レベルから認証方式を絞る分岐 | `0x495ab0`、表 `0x8935c6` | `0x77ac1c`、表 `0x20a088` |
| レベル 48 の入口 | `0x495b70` | `0x77ac84` |
| セッション用 HKDF の引数 | `0x5a7cf8–0x5a7d6c` | `0x7633ec–0x763418` |
| 照合用 HKDF の引数 | `0x5a7e2c–0x5a7e9c` | `0x763448–0x763474` |

Mac の `LogiConnUtils::AuthRequired`（`0x1a1258`）は 64 以外で真になる。レベル 48 が選ぶマスクは構造体の 3 個の条件で変わる。Mac の +4 の最下位 bit、+0x81、+0x80 に対応する箇所は Android で +4 の最下位 bit、+0x91、+0x90。ゼロと非ゼロの 8 通りで両者のマスクは一致し、値は 8、14、16、22、46、54 のいずれかになる。これは固定した命令列から読み取った計算。実際の 3 条件の値は不明。

Mac の `ClientAuthHandler::MakeHandshake` は bit 2、5、1 の判定を経てから bit 4 と 3 を判定する（`0x5b76d0–0x5b7ccc`）。後者では別々の引数で `MakeKeyAgreeHandshake(bool)` を呼ぶ。マスクに bit 4 か 3 があることだけでは、鍵合意の選択やアカウント間での互換性は確定しない。

## オフラインで検査した範囲

- Mac の `KeyAgreeHandshake` から `EcdhKeyAgree` に進む呼び出しは `0x5a8fac`、`0x5a9318`。使用する mbedTLS グループ 3 が `secp256r1` であることを同 SDK の曲線表（`0xa1a568`）で照合した。共有値の出力は 32 バイト（`0x760720–0x760748`）。
- Mac の `GenerateRandom` は 32 バイトを指定。役割に応じて自分と相手の乱数の順序を入れ替え、クライアント、サーバーの順に並べる。セッション用と照合用に別々の 32 バイトの固定 salt を利用し、両方とも Android と一致した。Mac の `Hkdf256` は `SHA256` を選び、`0x75e550` で `mbedtls_hkdf_adapter` を呼ぶ。
- [検査スクリプト](xiaomi_key_agree.py)は 2 組の P-256 一時鍵を生成し、一方は cryptography の HKDF、他方は [RFC 5869 §2](https://www.rfc-editor.org/rfc/rfc5869.html#section-2) の 1 ブロック分を HMAC-SHA256 で計算する。両出力の一致と乱数の順序を入れ替えた場合の不一致を確認する。照合用出力の URL 用 Base64 先頭 6 文字の英字を大文字にする処理も検査する。鍵、乱数、比較文字列は表示・保存しない。

純正 SDK の動作試験、実際の通信の再生、純正の確認画面の表示試験はいずれも含まない。特に `ClientNotify`、`ServerNotify`、`ClientFinished`、`ServerFinished` の送受信、最後の AES-GCM 検証、相手の承認、アプリの接続先選択とファイル転送までの一連の処理は未検証。認証結果や権限をアプリに渡す処理はない。

## 再現

リポジトリ直下から、ローカルに対象ファイルがある場合に実行する。純正アプリの起動は不要。

```sh
build/sandbox-venv/bin/python -B scripts/research/xiaomi-lyra-route/xiaomi_key_agree.py \
  --apk build/lightweight-13907/MiConnect.apk \
  --mac '/Applications/小米互联服务.app/Contents/Resources/hyperconnect-addon/frameworks/micontinuity_sdk.framework/Versions/A/micontinuity_sdk'
PYTHONPATH=tests build/sandbox-venv/bin/python -B -m unittest test_xiaomi_key_agree test_vendor_lan test_lyra_discovery test_lyra_apple test_xiaomi_discovery
```
