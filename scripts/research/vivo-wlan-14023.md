# Mac → vivo の初回接続と Wi-Fi の検証

2026-12-19 JST。anDrop 1.4.0-beta 14023、中国版 X300 Pro、Mac 版 vivo 办公套件 7.2.1 が対象。iQOO、海外版、他の OriginOS へは一般化しない。

**14023 の anDrop は vivo の PC 連携用 LAN 応答を受けても、スマホに接続を要求しない。** X300 Pro 側には手動で承認し、受信済みの TCP 接続を使って返答する経路がある。ここまでの処理に Mac の一時 Wi-Fi 参加は出てこない。ファイルを最後まで受信できるか、転送中にも同じ無線 LAN に留まるかは未検証。

[vivo の公式 FAQ](https://www.vivo.com.cn/service/questions?categoryId=170) の「什么是vivo办公套件自动连接？」は Mac の自動接続の条件として同一アカウント、同一 LAN を挙げる。[2024 年のコミュニティ記事](https://bbs.vivo.com.cn/newbbs/thread/37465798)にある検索後の手動承認を、未ログインの Mac 版 7.2.1 から利用できるとは判断できない。

14024 で通常の送信画面に手動の接続要求を追加した。[実装と検証結果](vivo-request-14024.md)を参照。

## 何を実行したか

| 検証対象 | 入力 | 観測結果 |
| --- | --- | --- |
| [anDrop の通常送信画面](../../tests/test_beta_receiver.py) | スマホとタブレットに対し、办公套件だけ、互传だけ、両方の LAN 応答を合成。実装の探索、IPC のイベント処理、Swift の選択・送信処理に通した | 6 通りでサービス表示あり、選べる宛先 0 件、接続・送信コマンド 0 件。別途、同じ端末名の互換 BLE 信号を追加するとその候補だけを選択できた |
| [純正 Mac 版の画面処理](vivo_mac_manual_check.py) | ハッシュを固定したアーカイブの関数を抽出して実行。ログイン・接続状態と端末データを合成、遷移先を記録 | 未ログイン時は発見済みの 1 台を入れても 0 件。オンラインの手動ボタンは QR、オフラインでは USB。旧探索の入口 3 つも QR。ログイン相当で候補ありの対照では近距離接続要求に進んだ。Finder の未ログイン時は一覧 0 件、宛先なしでログイン要求 |
| 中国版 PcSuite 6.0.0.11 の未改変 APK | 新規のオフライン Android 16 と 17 に通常権限でインストールして公開 SplashActivity を起動 | 両方とも起動要求は受理。4 秒後に前面の画面や同意 UI は観測できなかった。AOSP の仮想端末には OriginOS の常駐サービスがない |
| [X300 Pro の端末内処理](virtual-union/wlan/WlanProbe.java) | 別プロセスで ConnBase 3.1.1.1 の形式で内部通知を生成。PC 連携側の配信関数と制御処理に入力 | 下表の結果。ここでは画面描画、ネットワーク利用可否、サービス起動先、SDK の最終呼び出し先をテスト用に差し替えた |
| OPPO PLG110 実機、Android 17 | Mac から既存 Wi-Fi 経由で TCP 接続。USB は相手の限定と試験の制御、照合結果の取得に使用。スマホ側で一時的な受信口を使い、内容をファイルに保存せずハッシュを計算 | 13 バイトと 8 MiB とも SHA-256 が送信元と一致。両試験で Mac の en0 と端末の wlan0 を前後に照合。Wi-Fi の切り替え、アプリの追加なし。vivo の認証・転送処理は使用していない |

## 端末内部の通知が届いた後

既存の登録情報がないテストプロセスを条件ごとに用意した。アカウント一致なし、トークンなしの合成通知を純正の SDK 内配信処理に渡し、PcSuiteApplication の onFoundService、ConnectControlModel の startConnect、そこから登録されたコールバックを実行した。画面に相当する呼び出しの時点では、承認・拒否の送出とサービス起動がどちらも 0 回であることを確認した。

| 入力 | Android 16 と 17 での結果 |
| --- | --- |
| 拒否 | rejectConnection を 1 回呼んだ。転送サービス起動要求なし |
| 同意、ネットワーク利用可 | connect_type=3 のサービス起動を要求し、同じ処理内で acceptConnection を 1 回呼んだ |
| 同意、ネットワーク利用不可 | 同じ起動要求。直後の呼び出しは 0 回、約 1 秒後に acceptConnection を 1 回呼んだ |
| 30 秒無操作 | 制限時間を変更せず待機。ダイアログを閉じる処理が走り、接続 SDK 呼び出しなし |

同意時の値 3 は PcSuiteObserver へ渡す Intent の接続種別で、WLAN の記録に使われる。入力側の自動接続指定は使っていない。利用不可でも呼び出しに進むため、acceptConnection の観測だけで接続成功とは判断できない。

別途、[元の DEX 33 メソッドの 100 か所](vivo_wlan_evidence.py) を照合した。対象 PC サービスで受信済みソケットが残る場合、応答はそのソケットの出力を使う。端末内通知より前に失敗して戻る分岐や、セッションが存在しない場合の中止もある。ファイルの受信には別の TCP サーバーと受信処理がある。今回の実験では、この手前の端末内通知を合成しており、未連携の Mac から無線でそこに到達した証明にはならない。

## 再現

試験用のコードと資料だけを追加・更新した。ベータの配布 ZIP、製品の接続処理、利用者の設定は変更していない。テスト中の OPPO に受信アプリやメーカー製 APK は入れていない。

リポジトリ直下で実行する。[元の ROM の準備](rom-share.md)と [Android 仮想環境](virtual-union/oem.md)が必要。Mac 版の試験は端末とアカウントの実データを使わず、対象版以外では停止する。仮想端末の試験は順に行う。OPPO はこれらのコマンドから操作しない。

```sh
build/sandbox-venv/bin/python -B scripts/research/vivo_mac_manual_check.py
python3 -B scripts/research/vivo_wlan_evidence.py build/rom-compare-14020/vivo
for api in 36 37; do
    bash scripts/research/virtual-union/oem.sh "$api" build/rom-compare-14020 vivo-wlan || exit 1
done
PYTHONPATH="tests:Sources:build/mi-union-lab/env/lib/python3.14/site-packages" VIVO_MAC_CODEC=1 \
    build/sandbox-venv/bin/python -B -m unittest test_beta_receiver test_vivo_mac_manual_check \
    test_vivo_wlan_evidence test_native_discovery test_vivo_discovery test_vivo_native \
    test_vivo_connbase test_vivo_lifecycle test_vivo_vdfs test_vivo_pc_upload
```
