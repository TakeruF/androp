# 仮想端末 2 台の Wi-Fi Direct 試験

続報として、[仮想 BLE からグループ参加と Mac の転送までをつなぐ試験](../virtual-union/handoff.md)と、[実機の OPPO で作ったグループに Mac が参加する試験](device/README.md)を実施した。

anDrop との共有に必要な Wi-Fi Direct のグループを Android の公開 API で作り、所有者（GO）のアドレスの見え方と TCP の疎通を調べる。アプリには INTERNET、ACCESS_WIFI_STATE、CHANGE_WIFI_STATE、NEARBY_WIFI_DEVICES を宣言し、インストール時に権限を付与する。システム特権は使わない。

## 実行結果

2026-12-14 JST。2 台を新規作成して実行し、次の 3 行を確認した。終了コードは 0。テスト用 AVD と一時 APK は削除済み。

```text
owner formed address=masked peer=false
owner formed address=masked peer=true p2p_bound_sha256_match_13
client formed address=unicast peer=false p2p_bound_sha256_match_13
```

作成側では参加の前後ともに GO 自身のアドレスは Android のマスク値 `02:00:00:00:00:00`。参加後のクライアントには GO のアドレスがユニキャスト形式で見えた。peer は `group.getClientList()` が空でないことを表す。接続後のアドレスが分かっても、接続前の GO から相手に知らせるためのアドレスを取得できたことにはならない。

この環境ではグループ名とパスフレーズのみの事前共有で接続でき、13 バイトの往復に成功した。メーカー純正の共有処理、実機間の電波、Mac への実ファイル転送、BLE での接続情報交換は未検証。エミュレーター同士の仮想ネットワークについては [Android 公式の説明](https://developer.android.com/studio/run/emulator-networking-interconnect) を参照。

## 通常のアクセスポイントとの比較

2026-12-15 JST。Mac が送信側になる場合、通常の WPA2 アクセスポイントを作るだけで代用できるかを調べた。[vivo](../vivo-native-receiver.md) と [HONOR](../honor-native-receiver.md) の調査対象では、接続したグループから送信者の IP アドレスを得る。

- Android 17 のローカルホットスポットは仮想端末で開始エラー 2。ここからは互換性を判断できなかった。同じ試験で Android 17 が実際に Wi-Fi Direct グループを作った場合、Android 16 が参加し、双方の P2P インターフェース上で 13 バイトの往復と SHA-256 の照合に成功した。
- そこで別の試験として、Android Emulator の netsim 内蔵アクセスポイントに、実行ごとに生成した `DIRECT-AB-…` とパスフレーズを設定した。実在のネットワーク情報は渡さない。外部通信を無効にした仮想空間で 2447 MHz のアクセスポイントを確認し、同じ 1 台のゲストで通常接続と Wi-Fi Direct を比較した。次のコマンドは排他的に実行する。

~~~sh
bash scripts/research/virtual-p2p/run.sh --netsim-control 36
bash scripts/research/virtual-p2p/run.sh --netsim-control 37
~~~

Android 16・17 で通常接続の認証は `COMPLETED`。IPv4 の取得は確認できていない。通常接続の設定を削除してから同じ情報で `WifiP2pManager.connect` を呼ぶと、要求を受理する `onSuccess` まで進んだ。Android 16 の初回比較は 33 回、17 は 40 回の約 1 秒間隔の観測で、グループ成立を確認できなかった。17 では再スキャンでもアクセスポイントは見え、P2P フラグの表示はなかった。実験スクリプトの終了コード 0 は比較が行えたことを示す。グループ成立の証拠は `client formed`。

[Android の標準実装](https://android.googlesource.com/platform/external/wpa_supplicant_8/+/refs/heads/main/wpa_supplicant/events.c#1493)には P2P 情報のない候補を除く条件がある。今回のログにはその条件で除外したという直接の記録はなかった。上記は通常の AP を代用できるという仮説を支持しない。IP 層の比較、実際の macOS の共有機能、各社 OS 独自の処理は未検証。

## 再現方法

Apple Silicon Mac、JDK 17、Android SDK の command-line tools、platform-tools、build-tools 36.0.0、platforms/android-36、Google APIs API 36 arm64-v8a のシステムイメージ、Android Emulator 37.1.11 で検証。SDK が標準の場所にない場合は ANDROID_HOME を指定する。設定に空きポート 5558～5561 と 26543 を使う。起動済みの端末のデータやスナップショットは利用しない。

```sh
bash scripts/research/virtual-p2p/run.sh
```

- [run.sh](run.sh) は一時ディレクトリを作り、[lab.sh](lab.sh) で仮想端末を順に起動する。GO の作成に失敗した場合は参加側を起動しない。専用の AVD、ユーザー設定、テンポラリディレクトリを使い、netsim で外部ネットワークへの転送とゲストからホストへの mDNS 転送を無効にする。終了時にテスト用の端末を停止して一時ディレクトリを削除する。
- [build.sh](build.sh) は 1 回限りのグループ名とパスフレーズを 2 台共通のテスト APK に組み込む。これは接続相手が事前に分かっている状態の試験。BLE での接続情報交換、ペアリング画面、メーカー間の互換性は対象外。
- [Probe.java](Probe.java) は [WifiP2pManager](https://developer.android.com/reference/android/net/wifi/p2p/WifiP2pManager) の `createGroup` と `connect` を使う。成功コールバックの後、両端で `requestGroupInfo` を呼び、グループ名の一致と役割、GO の参加者一覧を確認する。MAC は `group.getOwner().deviceAddress` の分類だけをアプリ内の状態欄に書く。マスク値以外のユニキャスト形式を `unicast` とする。物理端末固有の MAC とは判定しない。
- 両端で [グループのネットワークインターフェース](https://developer.android.com/reference/android/net/wifi/p2p/WifiP2pGroup#getInterface()) を取得する。名前が p2p で始まる有効なインターフェースだけを採用し、その IPv4 アドレスに待受側と接続側のソケットを明示的に bind する。GO の待受アドレスは `requestConnectionInfo` で得た所有者の IP と一致することを要求し、参加側は同 API が返す GO の IP に接続する。接続後にも両側のローカルアドレスを確認する。通常の LAN 接続や ADB のポート転送に切り替える処理はない。
- 参加側が ASCII の `anDropFixture` 13 バイトを送り、GO は 13 バイトと EOF と SHA-256 を照合した後、受け取ったデータをそのまま返す。参加側でも同じ検査をする。SHA-256 は `dfc935044cbbecf8aad83eb9391e7d0be7fda9dc7dd51b34185b5a9e1246b193`。ADB はテスト用 APK の導入・起動、仮想端末の管理、ローカル状態欄の読み出しに使用する。
