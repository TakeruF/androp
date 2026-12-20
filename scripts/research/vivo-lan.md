# vivo 办公套件の LAN 探索と PC 共有の受動診断

2026-12-14 JST。Mac 版 办公套件 7.2.1 の VivoConnService（arm64）を静的に調べ、[記録済みの SHA-256](mac-share-evidence.json) と一致することを確認した。以下はこの標本の処理と [anDrop の判定](../../Sources/vivo_discovery.py) の記録。スマホとの接続試験や通信の採取は行っていない。

## 診断で見分けるもの

| 結果 | 観測した形式 | 判定の限界 |
| --- | --- | --- |
| query | UDP 2200 の vivo_connect 探索 | 探索を始めた機器の種類やファイル共有の可否は不明 |
| advertisement | 端末情報を含む vivo 形式の応答 | 発信元は別の Mac の可能性もある |
| pc_share | 応答の serviceRecord に com.vivo.share.CONNECT_PC が独立した要素として含まれる | PC 共有サービスの記載まで。接続、同じアカウントかどうか、転送許可、受信待機は未確認 |

従来の検索判定は各行が CRLF で、最後に空行があることを求めていた。Mac 版 sendSearchData の文字列は各行が LF で、最後だけ CRLF が 1 組となる。この形式を従来の判定が見落とす。新しい判定では、Mac 形式は Host、Man、MX、ST に加え deviceId、openId、Service の行を確認し、従来の CRLF 形式も引き続き認識する。検索に Service があっても pc_share としては数えない。

## 実行ファイルの根拠

位置は読み込む前の Mach-O の仮想アドレス。オフセットはバージョンに依存する。

- SsdpSocketManager.sendSearchData（0x100038ed4）は、0x100038f68 で M-SEARCH、Host の 239.255.255.250 と UDP 2200、Man、MX、ST の vivo_connect、deviceId までを設定する。0x100038fe0、0x100039038、0x100039090 で openId、Service、終端を追加する。SsdpSocket.sendMsg は文字列からデータを作り、0x1000c4688 で UDP 送信を呼び出す。
- VivoAdapterManager.sendSsdp のクロージャーは 0x1000406c4〜0x100040744 で serviceId の値 0 と 1 を二つのハイフンで結合する。serviceId.rawValue（0x100099850）から得る文字列は com.vivo.pcsuite.SERVICE と com.vivo.share.CONNECT_PC。0x1000407c0〜0x1000407d0 のメソッド呼び出しは SsdpSocketManager のメタデータ 0x100341138 に 0x80 を足した位置にあり、参照先は sendResponseData（0x1000380cc）。第 5 引数は serviceRecord に入る。
- sendResponseData は deviceType を pc にし、port に整数 10191 を入れる。これは応答内の値であり、[ファイル転送](mac-share.md)の接続先はこの情報だけでは決まらない。0x1000389b4、0x100038ac0、0x100038b3c の順で JSON を UTF-8、Base64 に変換する。0x100038bb0、0x100038c1c、0x100038d14 に RESPONSE * HTTP/1.1、DATE、compatGsonStr、終端 CRLF の固定部分がある。
- SsdpSocket.udpSocket の受信処理では 0x1000c9444 以降で compatGsonStr を取り出し、CRLF を除いて 0x1000c992c で Base64 を復号する。0x1000c9cb8 と 0x1000c9d44 では mobile と pad を確認する。旧形式を読む処理もあるが、送信時の全体構成が不明な旧形式は今回の検出対象に含めていない。市販端末からの応答がこの PC 版と同じヘッダーを使うかは未検証。

## 実装と試験

1 パケットを最大 4096 バイトに制限する。応答の重複 JSON キー、破損した Base64、型の合わない値は棄却する。端末名・識別子・アカウントの値は記録も返却もしない。PC 共有の判定では最上位の serviceRecord だけを二つのハイフンで分割して完全一致を確認する。応答を送ったり接続を開始したりする処理は持たない。

実行ファイルから読み出した固定部分に架空の値を補い、3 区分を判定できることを確認した。[単体試験](../../tests/test_vivo_discovery.py)では、空の openId、折り返された Base64、重複・破損・過大な入力、端末名や入れ子のキーへの混入、部分一致も検査する。以下の試験はインストール済みのメーカーアプリやネットワークを必要としない。

~~~sh
python3 -B -m unittest discover -s tests -p test_vivo_discovery.py
~~~
