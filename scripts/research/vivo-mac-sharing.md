# vivo 办公套件 7.2.1 の Finder 送信と同一 LAN 探索

2026-12-19 JST。対象は Mac 版 7.2.1 のインストール済みパッケージ。アプリの起動、アカウントや設定の読み出し、内部 IPC の実行、通信の採取・送信は行っていない。以下はインストールファイルを使った静的な確認であり、実機での表示や送受信は未検証。

**Finder の「送る」に並ぶ候補と、未連携の端末を探す一覧は条件が違う。** Finder の既存ルートでは、端末に PC 連携の接続状態、またはログインして取得した連携候補が必要になる。通常の LAN 探索で受けたパケットだけを使って同じ手順を開始する公開 API は確認できなかった。

## 調べ方

```sh
build/sandbox-venv/bin/python -B scripts/research/vivo_mac_sharing.py
```

[検証コード](vivo_mac_sharing.py)は `app.asar`、FinderSync 拡張、VivoConnService の SHA-256 をファイルごとに照合し、版が違えば停止する。plist と asar 内のソースを読み、処理ごとに限った範囲で関連する識別子の出現順を検査する。JavaScript は実行しない。arm64 は `otool` でメソッド表と命令を読み、呼び出し先を照合する。末尾で架空の PC・スマホ・タブレットの応答を各 3 種類、計 9 件検査した。Mac 上で全検査を通過した。文字列の出現だけでは分岐条件や実行順を確定できないため、下記の条件は周囲の実装も読んで確認した。JavaScript の位置は `dist/electron` 配下の UTF-8 を復元した先頭からの文字数、ネイティブコードの位置は仮想アドレス。

## Finder から選択する場合

[vivo の更新案内](https://bbs.vivo.com.cn/newbbs/thread/39407128?show_title=1)には Windows と Mac での「跨端文件随心传」にログインとネットワーク接続が必要とある。[OriginOS 6 のコミュニティ解説](https://bbs.vivo.com.cn/newbbs/thread/38886525?show_title=1)は同じアカウントでログインした場合の入口として、右クリック、端末カードへのドラッグ、カードからのファイル選択を挙げている。これらは PC 連携済みでのファイル管理や、次節の初回探索とは区別する。

1. 同梱の `pcsuite_ex.appex` は FinderSync 拡張。arm64 の `menuForMenuKind:`（0x1000039d4）、`buildMenu`（0x100003a28）、`openSuite:`（0x100003e4c）、`buildArg:`（0x10000415c）を確認した。本体の Info.plist にファイル受け渡し用のサービス、文書型、AppleScript 定義はない。登録 URL は `link-share/import` の取り込みがあり、renderer.js 側はノートを扱う。
2. renderer.js 14589000–14590100 の `initRightMenu` は現在のスマホとタブレットを登録し、さらに `preConnectDevices` から重複しない `isSupportFree` の候補を未接続として追加する。この版の app-connection.js 196200–196820 では `ext.currentRomVersion` を OS の版に変換してから 6.0 と比較する。個々の市販機種への対応表ではない。
3. renderer.js 14592800–14593620 の `getPreDevices` は再探索後、未ログインなら 2 秒後に再確認し、未ログインのままであれば候補を反映しない。components-connection.js 317000–318250 の `deviceList` でも、現在の接続一覧に事前候補を足す条件はログインとネットワーク接続。ログアウト時のメニュー更新では現在の接続だけを使う。
4. main.js 1030300–1030950 でメニュー選択を画面側へ渡し、renderer.js 19744200–19747850 の `openFileManager`、`feelFreeTransfHandler` が振り分ける。未接続で事前候補があれば選択ファイルを追加し、見つからなければ QR、既定の項目ではログインや QR への分岐がある。この段階の成功は画面への引き渡しに限られる。
5. 接続済みは renderer.js 14576200–14577400 の `openFilemanger` で対象を再確認し、ファイル管理の準備ができるまで待つ。14943800–14945400 と 19836280–19838100 の処理は送信先の接続状態と重複操作を確認する。app-modules.js 1603970–1604330 と 3590640–3591300 は保存先、フォルダの有無、送信ファイルを渡してアップロードタスクを作る。main.js 4617106 付近の一覧送信と 4555062 付近の TAR 送信は既存の [PC Suite アップロード](../../Sources/vivo_pc_upload.py)の形式に対応する。全タスクが常に同じ転送を選ぶとは断定できない。

## 未連携の端末を検索する場合

[旧手順](https://bbs.vivo.com.cn/newbbs/thread/38781473)の検索画面の処理は残っていた。しかし、[7.2.1 の画面遷移](vivo-mac-entry-721.md)をたどると、検索を要求した 3 箇所とも QR に切り替わる。以下は検索画面を開けた場合の内部処理で、未ログインの利用者がこの画面にたどり着ける根拠は得られなかった。

components-connection.js 105500–106800 の更新操作から BLE と LAN の両方を開始する。app-connection.js 245000–247406 では Wi-Fi または有線 LAN が有効なときに探索を依頼し、結果を `localNetworkDevicesList` に格納する。これは前節の事前候補と別の一覧である。

今回特に区別できたのは **探索要求の組み立て・定期送信・画面への通知** の 3 点である。

| 位置 | 確認した動作 |
| --- | --- |
| 0x100038ed4 | `sendSearchData` は [既報の長い M-SEARCH](vivo-lan.md)を組み立てる。関数の存在だけでは利用を確定できない。 |
| 0x1000da834–0x1000da850 | `startSSDPScan` の処理で `WlanDetectedDeviceCompare` のメソッド表 0x100345ce0 + 0x88 を呼ぶ。値は 0x1000991f4 の `notifySubscribers`。表示側に検出情報を通知する。 |
| 0x100065188–0x1000651d0 | `ServiceWorker.ssdpInit` のループは `VivoAdapterManager` 0x100341228 + 0xf8 と + 0x108 の順でネットワーク状態確認と `sendSsdp` を呼び、5 秒待って繰り返す。 |
| 0x1000406c4–0x1000407d0 | PC Suite と CONNECT_PC を `--` で連結し、`SsdpSocketManager` 0x100341138 + 0x80 の `sendResponseData`（0x1000380cc）に渡す。+ 0x88 にある M-SEARCH の生成関数とは異なる。 |

以上の処理では、定期的な PC の RESPONSE と画面側の再照会が分かれている。他経路で M-SEARCH を送る可能性は残る。受信端末が表示された場合、components-connection.js 113100–114600 の端末選択では、事前候補にない WLAN 端末にも `doWlanConnect` を呼ぶ分岐がある。app-connection.js 247406–250980 は Mac が準備した接続用の値を使い、接続結果の IP を受け取ってから次の段階へ進む。43800–44240 の SRP 対応経路はセッションの接続情報と相手の証明を必要とする。実際のスマホの同意画面は未確認。[Android 側の初回承認の調査](vivo-srp.md)も参照。

## anDrop への反映判断

- [宛先一覧での短い問い合わせ](../../Sources/vivo_discovery.py)は Android ConnBase の形式。Mac の長い形式に一律置換する根拠は得られなかった。
- [受信待機](../../Sources/vivo_native.py)で Mac の名前を毎回通知したり、PC Suite のサービスまで常時名乗ったりする変更は行わない。anDrop は PC Suite の端末管理機能を提供しておらず、現在は利用者が選んだ相手へ CONNECT_PC だけを返す。
- 有用な追加検証は、端末で PC 共有機能を有効にした際、受動的な応答と短い問い合わせ後の応答のどちらが観測されるかを、時刻区分と固定のサービス分類だけで比較すること。応答の存在は初回認証の完了を示さない。
