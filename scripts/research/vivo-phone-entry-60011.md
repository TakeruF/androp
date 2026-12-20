# 中国版 X300 Pro の PC 接続確認とファイル受信

2026-12-19 JST。中国版 OriginOS の X300 Pro（PD2502_A_16.0.28.20.W10.V000L1）から抽出した `com.vivo.pcsuite` 6.0.0.11（60011、vivo办公套件）と、同じ ROM の VivoShare 5.0.60000.1 を静的に照合した。PcSuite.apk の SHA-256 は `45e6e7116f83e5f8ded1fa9105922defe69557fd389e6c2b8f0f9f4b2a0ad81a`。

**Mac からスマホを選んで接続を求め、スマホで手動承認する処理がある。** 一方、未連携の Mac から「vivo 互传」に直接ファイルを送り、スマホでそのファイルを承認できるかは未確認。接続の許可とファイル単位の受信許可は区別して扱う。

## どの入口を使うか

| 操作 | 標本から分かること |
| --- | --- |
| スマホの「vivo 互传」で PC を探す | VivoShare が `com.vivo.share.CONNECT_PC` を探索する。この探索は同一アカウントを要求しない。スマホから Mac へ送る経路。 |
| Mac の办公套件からスマホを選ぶ | 中国語の案内は、同じネットワークに接続してスマホをロック解除・点灯し、Mac 左下の「手机」から選択してスマホで接続を許可する手順。案内文のボタン名は「连接」、端末の接続確認レイアウトでは「同意」「不同意」。 |
| スマホの办公套件で未ログインのまま接続する | 「暂不登录，扫码连接」を選ぶと QR スキャナーへ進む。今回の直接共有の対象外。 |
| 接続済み PC からスマホにファイルをドロップする | 办公套件がファイルの一覧と本体を受け取り、保存、進捗通知、結果応答を行う。通常の共有候補に表示されるかは別途確認が必要。 |

Mac の説明は中国語リソース `pcsuite_connect_detail_mac` と `pcsuite_connect_detail2_mac`。スマホ側の `activity.DeviceListActivity` 867–889、993–1007 行はログインの有無で表示を切り替え、未ログインの選択肢から `util.d.V` 199–208 行の `scan_code` を呼ぶ。`pcsuite_device_list_phone_tip` は同一アカウント・同一ネットワークでの**自動接続**を説明している。

## 探索と通知の登録

- PcSuite の AndroidManifest.xml 304–325 行で `onlineId=1`、`vivoshare=1`、`support.version=12`。344–358 行の接続センターの対象には PC が含まれる。497–514 行にシステム設定向けの入口がある。この標本に通常のホーム画面用 `MAIN/LAUNCHER` は見当たらない。端末で有効になっているかは未確認。
- VivoShare 側の `q6.e.c` 58–63 行は国内版で `onlineId >= 1` を確認する。`ShareLinkService.f1` 1599–1606 行から `ConnectBaseService` 578–579、618–619、1195–1207 行の広告と探索へ進む。探索は `setCheckVivoAccount(false)` とチャネル 1 を指定。`onFound` 157–166 行は 12 文字未満の ID を除外する。`q6.e.b` 52–55 行の `support.version >= 12` は `ShareLinkService` 1592–1597 行の監視開始に使われる別の条件。
- PcSuite 側は `PcSuiteApplication.onCreate` 1377–1404 行で主プロセスを確認し、`m1.a.a` 11–17 行で探索結果のリスナーを登録する。登録はログイン状態の読み取りより前。1418–1421 行では別の初期化にユーザーのロック解除と規約同意を要求する。リスナーの登録だけでは探索が動作中とは判断できない。
- AndroidManifest.xml 877–889 行の `FoundDeviceService` はシステムから探索結果を受け取るサービスで、`connbase_support=true`。`com.vivo.aiengine.find.device.sdk.impl.FoundDeviceService.onBind` 12–15 行、`com.vivo.connect.sdk.a.a` 476–492、145–150 行を経て `PcSuiteApplication.f.onFoundService` 531–559 行が `connect.ConnectControlModel.startConnect(ScanInfo)` を呼ぶ。サービス名は同クラス 87 行の `com.vivo.pcsuite.SERVICE`。スマホ側のアプリが結果を受け取った後の処理を確認した。未ログイン時にシステム側が任意の Mac を発見して結果を渡すかは未確認。

## 端末の承認と制約

1. `ConnectControlModel.startConnect` 1563–1604 行はサブユーザー、接続済み、別の接続処理中、クラウド転送中などを区別する。`util.k` 68–105 行と `sub_account_not_support`、`pcsuite_not_support_son_user` は機主モードでのみ利用できる旨を示す。Android の端末ユーザーと vivo アカウントは別の判定。
2. 同クラス 1642–1661 行に同一アカウント等の自動接続判定がある。手動確認に進む場合、1662–1702 行で機器名等を設定して確認ダイアログを出し、同意と拒否を別々に処理する。既に確認中の場合は重ねて表示しない。127、772–790、1285–1291、1541–1543 行から確認待ちの初期値は 30 秒で、実行時に変更できる。
3. `i2.h` 318–345、504–518、549–558 行は `dialog_pc_request_connect` を表示し、接続とキャンセルに別のリスナーを割り当てる。スマホ版レイアウト `res/a9.xml` に「是否同意连接电脑？」（`pcsuite_connect_confirm`）、「同意」（`pcsuite_agree_string`）、「不同意」（`pcsuite_disagree_string`）。同意後は `ConnectControlModel.n` 850–896 行から接続処理（804–806 行）へ進む。
4. `activity.SplashActivity` 484–486、581–584、624–636、120–130、346–380 行には初回の規約同意画面がある。WLAN での手動承認から送る `connect_type` は 3（`ConnectControlModel` 877 行）。`service.PcSuiteObserver` 1202–1203、1262–1294 行の初回同意画面への分岐は 0、2、4、1 に限られる。WLAN の初回要求で必ず規約同意画面も出るかは断定できない。

## PC からのドロップ受信と通常の共有

- `common.netty.HttpServerConnectInitializer` 69 行は一覧の POST を `controller.DropUploadInfoController`、本体を `controller.DropUploadController` に割り当てる。DEX の同クラス初期化処理 0x00a2–0x00ae でも確認した。[anDrop の送信処理](../../Sources/vivo_pc_upload.py)は既に連携済みの通信路を前提にしている。
- `DropUploadInfoController` 35–59 行は空の一覧や書き込めない指定先を拒否し、受信後に **100 MiB** 以上の空きが残る場合だけタスクを登録する。`DropUploadController` 349–403 行はタスクを取得して保存可否を調べる。`common.filemanager.utils.i` 52–71 行が組み立てる既定ディレクトリは中国語設定で `Download/vivo办公套件/`（`app_name`）。個別に指定された保存先や全ファイルの最終配置は未確認。
- `DropUploadController` 107–146、194–224、273–285 行は受信の進捗、ファイル保存の結果、必要なメディア更新と結果応答を処理する。`common.AtomNotificationFactory` 357–359、2368–2392、2500–2519 行の「正在接收」「接收成功」通知は機能対応時のみ。`com.vivo.castsdk.common.SupportVersionCheck.isSupportAtomNotification` 59–64 行では PC 版のバージョンを `4.9.9` と比較する。通知が出ない場合もあり、この比較をファイル受信全体の対応下限とは判断できない。
- 逆方向の `sdk.VivoShareTransFileService.getDeviceInfo` 34–52 行には接続中の相手を `win` と `mac` に分け、同一アカウント情報も返す処理がある。`sdk.VivoShareTransManager.setForwardFileInfo` 60–99 行はスマホで選択した URI の転送を扱う。別の共有入口 `activity.TransFileActivity` 545–577、628–659 行にも接続済みの PC に送る処理があり、フォルダ選択時は `5.9.9` とのバージョン比較が加わる。これらから Mac 発の個別ファイルが「vivo 互传」の受信確認に届くとは判断できない。

## 照合方法と未確認部分

Java の位置は jadx 1.5.7 の `-r --single-class` 出力。特記のないクラスは `com.vivo.pcsuite` 配下。大文字・小文字を区別しない環境では `util.d` と `util.D` の出力先を分けた。Manifest は `aapt dump xmltree` の元 XML 行番号を使い、中国語の表示文言は `aapt dump --values resources` とレイアウトを照合した。

この調査ではメーカーアプリの起動、端末の操作、実通信を行っていない。実機では、Mac の検索結果、スマホの接続確認、承認後の接続成立、受信通知、保存済みファイルをそれぞれ独立に確認する必要がある。[旧標本との比較](vivo-pc-link.md)と[画面の先行調査](vivo-lan-entry.md)も参照。
