# 中国版 vivo と HONOR の純正共有を ROM から調べる

2026-12-19 JST。対象はスマホの標準共有画面と同じ Wi-Fi にある Mac。QR コード、スマホへの追加アプリ、アクセスポイントの切り替え、アカウント情報は使っていない。実機での相互運用は未確認。

| 方向 | 今回の到達点 | 次に確認すること |
| --- | --- | --- |
| vivo → Mac | 模擬の発見通知で中国版の候補一覧に LAN の PC を 1 件登録。別の試験で送信要求本文と ZIP をベータの受信処理に渡し、2 ファイルを保存。拒否と中断も確認 | 純正「vivo 互传」に Mac が現れるか。実際のスマホが接続を開始し、完了通知まで処理するか |
| Mac → vivo | [14023 の試験](vivo-wlan-14023.md)で LAN 応答 6 通りから選べる宛先は 0 件。X300 Pro の純正処理に内部通知を与えると、手動承認で WLAN 接続を要求した | 未連携の Mac から純正の承認画面を開く要求、初回連携、ファイルの保存を実機で確認すること |
| HONOR 双方向 | 2 世代の純正コードで PC の広告を読み、WLAN を選ぶ条件を検証 | 実機が PC を可視化するか。初回認証（CCMP）を含む接続と転送は未成立 |

初回接続については [vivo Mac 版の手動接続](vivo-mac-entry-721.md)、[中国版 X300 Pro の PC 連携承認](vivo-phone-entry-60011.md)、[HONOR の受信承認](honor-first-contact.md)を参照。PC 連携とファイル単位の受信確認では、利用者が許可する対象が異なる。

## 標本の出所と限界

[検証台帳](rom-share-evidence.json) に各 APK の入手元、版、サイズ、SHA-256、署名証明書と、再照合に使う部分取得の範囲を収録。全 9 APK の署名を Android SDK の `apksigner verify --print-certs` で検証し、パッケージ情報は `aapt2 dump badging` で確認した。署名の一致だけから市販機の動作は判断できない。

- [vivo X300 Pro V2502A](https://www.vivo.com.cn/vivo/param/x300pro) は [中国版 OTA](https://sysupcdn3dl.vivo.com.cn/upgrade/oem/files/20260619154532f00355efa4083c104607c13fd02db6e0.zip) の PD2502_A_16.0.28.20.W10.V000L1。OriginOS 6、Android 16。VivoShare 5.0.60000.1、ConnBase 3.1.1.1、PcSuite 6.0.0.11、VDFS 3.0.10.2 を同じ system から照合。以前の iQOO 海外試験版とは別標本。今回の結果を iQOO 全機種へ一般化しない。
- [HONOR Magic8 Pro BKQ-AN10](https://www.honor.com/cn/shop/product/10086048644581.html) は [開発者向けページ](https://developer.honor.com/cn/docs/adaptation_guide/guides/android_17_beta_guide) の [中国版ロールバック用パッケージ](https://iknow.service.hihonor.com/weknow/servlet/download/public?contextNo=W00059750)。外側の配布名は 10.0.0.155(SP6C00E155R401P1)。device_name.mbn は BKQ-AN10、system は Android 16。内側に汎用機種名や別の版表記、dev-keys も含むため、この組み合わせが市販機の稼働版と一致するかは未確認。HnNearby 15.0.0.001、HonorShare 16.0.0.110、別署名の HnCrossDeviceServiceShare 15.0.0.008 を区別した。
- [HONOR 700 Pro FAP-AN00](https://www.honor.com/cn/shop/product/10086284836044.html?cid=132367) は [第三者公開の開発版](https://gitlab.com/Van-Firmware-Dumps/honor/HNFAP_70092/-/tree/cf299bf8d6faba436e4ea7855d597325273f928d)。System 11.0.0(1QQ9)、Android 17。機種別 parent_cust.cfg が中国向け構成を参照する。HnNearby 16.0.0.27 と HonorShare 17.0.0.33 の署名者は上記 BKQ の同名 2 件と一致。公式配布の証明には使わない。

## 部分取得の再照合

約 14.19 GB と約 11.23 GB の ZIP 全体のダウンロードや展開を避け、必要なバイト範囲を HTTP 206 で取得した。台帳の `rangesForAPKVerification` は外側 ZIP の 0 起点の開始位置と長さ。APK の再照合用だけで vivo 約 263 MB、HONOR 約 100 MB。目次の確認や位置の探索用に取得した分は含まない。

vivo は ZIP 内のオフセット 61 にある payload から system の 11 操作を抽出。HONOR は配布 ZIP 内の DEFLATE 区間に含まれる格納形式の RAR5、update_full_base.zip、payload.bin の順に辿り、system の 38 操作を抽出した。どちらも取得したメタデータの METADATA_HASH と、[Android の更新マニフェスト](https://android.googlesource.com/platform/system/update_engine/+/android17-qpr2-release/update_metadata.proto) が指定する各操作の SHA-256 を照合した。配布 ZIP 全体のハッシュ、端末への適用可否は未検証。

[再照合用スクリプト](rom_share.py) はローカル原本の ZIP または台帳の part 名で保存した範囲から、該当 APK のハッシュを再計算する。元の標本が変わった場合は停止する。手元の MobileOSLab にある信頼済みの Python 読み取り処理、dump.erofs、zstd と、スパースファイル対応の一時領域が必要。下の引数は手元の取得時の一時ディレクトリ名。部分ファイルの代わりに原本 ZIP のパスを渡せる。

```sh
for brand in vivo honor; do
    python3 -B scripts/research/rom_share.py "$brand" "build/rom-compare-14020/$brand" \
        --reader ../MobileOSLab/scripts/payload-extract-partition.py || exit 1
done
```

## vivo の発見と受信

- `ConnectBaseService.m0` は `com.vivo.share.CONNECT_PC` とチャネル 1 で探索し、探索時の同一 vivo アカウント確認を無効にする。ShareLinkService と q6.e は海外版かどうかや PC 連携の要件を確認する。中国版 PcSuite の onlineId は 1、support.version は 12 で対象条件を満たす。探索の設定だけで全段階の認証が不要とは判断できない。
- 送信側が 8080〜8084 を順に試し、選んだポートを ConnBase が IP とともに渡す。省略時は 8080。既存の 14020 の受信処理が 8084 を扱う根拠を中国版でも確認した。別のポートを探す動作は追加していない。
- `ChunkedFile` は MediaStore の URI の後ろに表示名を付ける。`ChunkedCompressFilesPC` は通常ファイルの先頭のスラッシュを 1 個取り除く。旧版用の判定でこの混在 ZIP が失敗したため、14021 で [受信処理](../../Sources/android_files.py) を修正。表示名がある場合は承認済みの名前と完全一致させ、番号の重複や順序、サイズの不一致を拒否する。URI は参照せず、保存先にもログにも使わない。旧版の番号だけの形式も維持する。
- [ConnBase の広告](vivo-apple-vdfs.md) はメーカー ID 2103、先頭が 0x85。中国版の送信処理では 24 バイト目のビット 3 がシェイク操作、ビット 4 はその内側で設定される。上位 5 ビットをマスクした結果が 0x00、0x08、0x18 の場合のみ通す。24 バイトと連結 38 バイトで全 256 値を検査。これは診断用で、送信先を自動登録しない。

### PC 連携が始まる前と後

X300 Pro には共有の探索、PC 連携の接続通知、ファイルの送信要求のそれぞれに別の処理がある。

- ConnBase の `com.vivo.handoff.core.d7.d` 101–128、163–227、281–335 行では、PC からの問い合わせに合う登録サービスを探す。探索だけの PC 応答を受けても、スマホ側で広告するサービスがなければ探査への返信を出さない場合がある。応答がないときにログインや認証が失敗したとは断定できない。
- PC からの接続要求は ConnBase の `n5.u2.u0` 2678–2746 行で扱う。端末の状態や要求に応じたチェック、セッションの確保を経て初めて、端末内の通知を組み立てる。`w4.t.b` は通知先と当該サービスの広告設定を確認する。この段階に届かなければ [PcSuite の確認画面](vivo-phone-entry-60011.md) に進めない。
- [VivoFirstContact.java](virtual-union/codec/VivoFirstContact.java) は ConnBase 3111 の `m5.p` と `w4.h.C`、PcSuite 60011 の Gson と `ScanInfo` を別々に読み込む。PC 連携用と共有用の 2 種類のサービス名、追加情報なし・空・サンプルの 3 条件を組み合わせる。6 件すべてで端末名、ID、種別、IP、追加情報、同一アカウント判定が偽、トークンなしを照合した。サービス名の取り違えが起きないことも確認した。両方のサービスが実際に PcSuite に配信されるという意味ではない。
- 対照として anDrop の PC 応答と探索専用通知を使った。両方とも ConnBase の探索用リーダーで読める。その本文を直接 PcSuite の `ScanInfo` に渡すとサービスと端末の ID は空で、機種区分は 0 のまま。探索の `deviceId` と端末内通知の `device_id` などの項目が異なるため。この比較はデータ形式を切り分けるもので、実機での拒否理由を特定する試験ではない。

### vivo 互传から Mac を探す場合

`ConnectBaseService.m0` は同一アカウントの確認を要求しない LAN 探索を開始する。
発見後は `ConnectBaseService.b.onFound` 157–166 行、`Device.t` 338–341 行からキャッシュに進む。
`ShareLinkService.M0` 1181–1195 行は候補の対応機能と現在探索中の機能が重なるものだけを通知する。
`e7.j.y0` 1923–1966 行で共有用の候補を作り、`VivoShareServicePool` 1638–1695、2197–2203、484–517 行では、利用者が種別 4 の候補を選ぶと、送信の準備後に LAN 接続を要求する。
`ConnectBaseService.k.onConnectionInitiated` 372–374 行ではログを記録し、成功処理でも選択済みの相手を確認する。これを逆方向の Mac からの初回ファイル承認に使えるとは判断できない。

[VivoShareCandidate.java](virtual-union/codec/VivoShareCandidate.java) は、ConnBase の純正探索用リーダーで読み取り済みの anDrop の PC 応答から、端末名と ID を取り出す。送信元に見立てた文書用 IP と同一アカウント判定が偽の条件を加え、X300 Pro の VivoShare 5.0.60000.1 の SDK で模擬の探索通知を作る。Android のシステム配信とプロセス間の通知は試験コードで置き換え、`onFound`、PC の候補生成、キャッシュと機能別リストには同じ ROM の純正処理を使う。

- コールバックの先頭引数を 11 文字にすると通知は 0 回。実際の応答と同じ 12 文字の ID で 2 回渡すと、追加通知は合計 1 回だった。
- キャッシュ内の名前、区切りを含む ID、IP、LAN の種別 4、同一アカウント判定が偽の状態を確認した。機能 0 と 3 の一覧に同じオブジェクトが 1 件ずつ入った。
- 静的に照合すると、`ShareLinkService.f1` 1581–1591 行で機能 0 の新規探索を始めると 3 も登録する。`VivoShareServicePool` 1644 行の送信前の候補照合は `e7.j.b0` 1258–1267 行から `ShareLinkService.isDeviceInMatch` 912–913 行へ進む。ここで確認するのは、今回の試験でも使ったキャッシュの `f` で該当 ID を引けること。選択時に候補が消えていれば送信を開始しない。
- 電波の送受信、スマホ上のサービスの起動、システムが発見通知を実際に配信するか、共有画面が候補を描画するかは未検証。Mac からの送信可否や初回認証の成功を示す結果でもない。

[14023 の受信処理](../../Sources/vivo_native.py) では、通常の送信一覧を閉じ、信頼できる同じ Wi-Fi で受信範囲を「所有人」にして、スマホでファイルの共有を開始する。設定画面、転送画面、紙飛行機のメニューからアドレスを照合できる。通知から開くのは転送画面のみで、名前の開示には「允许一次」、ファイルの保存にはさらに「接收」を押す必要がある。[中国語の手順](connect-lab/beta.zh-CN.md) を参照。

Wi-Fi の変更を検出したら旧候補を破棄してすぐ待ち受けを作り直す。回線確認は最長約 15 秒間隔。待ち受けに失敗したときは 0.5、1、2、4、8、以降 12 秒間隔で再試行する。実機結果は次の順で読む。

| 診断記録 | その時点で確認できること |
| --- | --- |
| `vivo_native_ready` | Mac の待ち受け開始。スマホからの到達は未確認。再開だけで前の転送結果の選択を上書きしない。 |
| `vivo_native_query` | Mac が条件に合うスマホ側の問い合わせを観測した。まだ Mac 名は返していない。 |
| `vivo_native_review` | 利用者が探索通知をクリックした。設定画面やメニューから直接操作したときは残らない。 |
| `vivo_native_allowed` | 利用者がその候補に 1 回の応答を許可した。Mac が実際に応答を送ったかは次の行で確認する。 |
| `vivo_native_waiting` | 利用者が Mac で相手を選び、Mac がその宛先に応答を送信した。スマホの画面に表示されたかは分からない。 |
| `vivo_native_request_port` または `vivo_native_request_no_port` | 対応する接続要求を Mac が読み取った。まだファイルは保存されていない。 |
| `vivo_native_connecting` | Mac 側でファイル情報の取得に進む。受信の承認、保存と完了は後続記録で確認する。 |

`lan_vivo_probe_reply` は Mac の送信一覧側の記録で、上の順序には含まれない。応答後 30 秒の接続待ちが終了した場合、スマホが応答を受け取ったか、候補を表示したか、選択されたかは区別できない。ファイル情報を取得した後は、別の 30 秒の承認時間がある。`lanStep=approval` で `lanOutcome=timeout` は期限切れ、`declined` は拒否。保存結果は同じ転送の最終状態まで確認する。

## HONOR の探索と経路選択

両版とも共有の探索に UDP 5700 と CoAP を使う。PC 種別 7 を含むデータが解析され、WLAN だけが使える条件で LAN 経路が選ばれた。両方の経路がある場合は機器種別や転送量、周波数などの条件が加わる。Bluetooth の GATT サービス 9955 と特性 9954、9953 も確認。調べたコードでは OPPO 互換の 9999 サービスの併設を確認できなかった。

公式 BKQ では利用者属性 0x75 の追加がない。4 種類の WLAN 値と可視性 2 種類で 8 通り。FAP では属性の有無を合わせた 16 通りを純正コードから生成し、anDrop の通常の探索処理に通した。制限のない WLAN 0 と 1 だけでそれぞれ 2 件と 4 件の再照会が成立した。古い応答、別送信元、途中で切れた応答も照合した。CoAP の外枠と相手の応答は試験用。実機からの返信、認証、ファイル本体の送受信を示す結果ではない。

## Android 16・17 での再現

[隔離環境の準備](virtual-union/oem.md) 後、台帳と同じ `vivo/ConnBase.apk`、`vivo/PcSuite.apk`、`vivo/VivoShare.apk`、`honor/HnNearby.apk`、`hnfap/HnNearby.apk` を指定ディレクトリに置く。検証用 APK にだけ対象の DEX を一時収録し、ハッシュと署名を確認して使う。ベータ版にメーカーのコードは収録していない。

```sh
for api in 36 37; do
    bash scripts/research/virtual-union/oem.sh "$api" build/rom-compare-14020 cn-rom || exit 1
done
```

両方で上記の HONOR の判定と、以下の vivo の試験に成功した。

1. ConnBase が anDrop の PC 応答を読み取った。合成端末の接続要求はポート省略、8080、8081、8084 を受理し、8085 と送信元不一致を拒否。
2. [X300Archive.java](virtual-union/codec/X300Archive.java) が中国版の TaskInfo を用意し、純正 ZIP ライターに 409,613 バイトの通常ファイルと 13 バイトの MediaStore ファイルを渡した。
3. 14022 では ConnBase の探索要求と VivoShare の WebSocketServer が生成したバージョン交渉・送信要求のフレームもそのまま使用した。[Mac の試験](vivo_pc_guest.py) は通信相手と利用者の操作を模擬し、実際の受信エンジンで選択、承認、ループバック上の WSS と HTTPS、保存を実行した。接続要求は同じ ROM の ConnBase が作った 8084 指定を使用。2 ファイルの SHA-256 が一致し、拒否と中断で保存先に何も残らなかった。vivo の Status が拒否 3、中断 2、成功 1 を読めた。

標準 Android で対象クラスを実行した。メーカーの独自 OS、純正共有画面全体、実際の電波や端末間の通信は再現していない。
