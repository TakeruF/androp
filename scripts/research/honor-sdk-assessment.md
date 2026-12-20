# HONOR の通常共有で anDrop を使うための条件

2026-12-19 JST。[問い合わせ案](honor-sdk-inquiry.zh-CN.txt)の3項目を公開資料と手元の標本で検証した。問い合わせの送信、開発者登録、加盟申請、アカウントの利用は行っていない。

目標は、スマホの「荣耀分享」と Mac の anDrop だけで、現在の Wi-Fi のまま双方向にファイルを送ること。初回も通常の宛先選択と受信確認で完結することを条件にした。

## 1. 第三者が Mac を送信元・受信先として登録できるか

**この用途の macOS 向け公開 API や申請枠は確認できなかった。** 公開されている近い仕組みにはそれぞれ異なる利用条件がある。

| 調査先 | 使える機能と制約 |
|---|---|
| ServiceSharing Kit の [PC 用デモ](https://github.com/HONORDevelopers/ServiceSharing-Kit-demo)、[導入](https://developer.honor.com/cn/docs/11031/guides/win-sdk-intergrate)、[初期化](https://developer.honor.com/cn/docs/11031/guides/win-flow) | MagicRing から別端末のアプリ機能を呼び出す。確認できた PC 版は Windows 用。PC Manager と [署名の登録](https://developer.honor.com/cn/docs/11031/guides/app-registration)、[権限申請](https://developer.honor.com/cn/docs/11031/guides/add-permission)が必要。Mac の共有相手を登録する手順は見つからない。 |
| [全局收藏](https://developer.honor.com/cn/docs/11035/guides/dev-overview)、[Share API](https://developer.honor.com/cn/docs/11035/reference/com.hihonor.collcenter.share/android-share-api) | 保存したコンテンツをアプリで扱う機能。[登録手順](https://developer.honor.com/cn/docs/11035/guides/app-registration)での macOS の記述は Android 署名情報の取得環境を指す。 |
| [互传联盟の定款](https://www.mta-trans.com/news/info?id=7)第7・9・10・12・17条、[加入手順](https://www.mta-trans.com/join) | HONOR も参加。登録済みの企業・機関・組織向けで、上級会員には理事会の全会一致承認が必要。正式加盟後にメーカー ID と通信仕様を提供し、技術資料や試験リソースへのアクセスもある。Mac の認証部品の提供やソース公開・再配布の可否は確認できない。 |
| [互传联盟の技術説明](https://developers.vivo.com/product/d/connectedAlliance) | 事前ペアリングや共通アカウントは不要。Bluetooth で発見し Wi-Fi Direct で転送する。[既存の検証](honor-mta.md)と同じ系統。メーカー ID の取得が Mac の同一 LAN 共有の初回認証を代替する根拠はない。 |

Android では [通常の共有](https://developer.android.com/training/sharing/send)からファイルを渡せる。HonorShare の3版で `ThirdShareActivity` が `SEND` と `SEND_MULTIPLE`、型 `*/*` を受け付ける。宣言上 `exported=true` のサービスは 16.0.0.110、17.0.0.24、17.0.0.33 の順に8、9、11件で、すべてに権限指定があった。WidgetService、ReceiveService、HnsyncService には [署名・特権アプリ向けの保護レベル](https://developer.android.com/guide/topics/manifest/permission-element) 3 が指定されている。HnCrossDeviceServiceShare 15.0.0.008 の2標本でも該当サービスの保護レベルは3。17.0.0.33 の2種類の AppFunctions 宣言にあるのは共有スイッチのオン・オフと状態取得の3操作だけだった。

## 2. 初対面でログインや事前ペアリングが必要か

**共有スイッチを入れた場合、一律に同一アカウントが必須とは判断できない。** 未ログイン、別アカウント、過去の共有履歴がない状態はそれぞれ違う。初回認証が通常の受信ボタンだけで完了する証拠は得られなかった。

| 場面 | 根拠 |
|---|---|
| スマホの共有スイッチを入れた通常共有 | [英語版の案内](https://www.honor.com/global/support/content/en-us15894818/)と [中国版の別手順](https://www.honor.com/cn/support/content/zh-cn15880301/)では公式アプリと同じネットワークを使用。手元の Mac 版の中国語ヘルプは共有スイッチ、画面点灯、Bluetooth、同じ WLAN、受信確認を挙げる。別項目の信頼リングには同じアカウントを明記。 |
| スイッチを省略する共有 | [MagicOS 10 の中国語版](https://www.honor.com/cn/support/content/zh-cn15886296/)の Mac 節で同一 ID、同一 LAN、Bluetooth、Mac 版 1.0.1440 以上を確認。スマホ側は画面点灯を求める。[Magic V2 の更新案内](https://club.honor.com/cn/thread-30309569-1-1.html)はこの版数と同一 ID を、共有スイッチを省略できる新機能の条件に挙げる。全経路・全機種共通の必須条件とは断定できない。 |
| タッチ共有、対応機種 | [製品案内](https://www.honor.com/cn/tech/connect/)と[機種別の注記](https://www.honor.com/cn/tech/honor-workstation/)で別機能。タッチ共有は同一 ID が条件。通常共有の例には Magic V5 の 9.0.1.126 以降、MagicPad3 の 9.0.1.122 以降と macOS 12 以降がある。これは公式アプリの対応範囲。 |
| 未ログイン・別 ID | [Mac 版で未ログインでも使えたという投稿](https://www.reddit.com/r/Honor/comments/1nufac6/honorworkstation_not_seeing_magic_v5/)が1件ある。投稿者の端末、版、転送方向、初回か、保存結果は不明。[製品担当者の回答](https://club.honor.com/cn/thread-29966326-1-1.html)は過去に共有した端末で別 ID の場合に確認が必要と説明。未連携の Mac に適用できるかは不明。 |

## 3. Mac の認証部品を anDrop に同梱できるか

**第三者向けの再配布条件、認証用のテスト署名登録、Mac と連携する試験サービスを確認できなかった。** 非公開の個別契約があるかは公開情報から確定できない。[クラウド実機の案内](https://developer.honor.com/cn/doc/guides/100201)にも手元の Mac と同じ BLE・LAN に接続する機能の説明は見つからない。

インストール済みの [HonorConnect](https://apps.apple.com/cn/app/id6742048745?mt=12) 1.0.1662 で以下を検査した。アプリを起動せず、アカウント情報、共有コンテナ内のファイルや通信内容は読み取っていない。

- 本体の URL スキームは `honorshareext`。共有用と通知用の拡張があり、共有拡張と本体は App Sandbox と共通の [App Group](https://developer.apple.com/documentation/xcode/configuring-app-groups) を宣言する。[Finder から本体にファイルを渡す処理](honor-mac-sharing.md)を確認。外部から認証結果を得る API の記載はなかった。
- `OfficeCenter` の実行ファイルと直下・`plugins` の dylib 計107件を arm64 と x86_64 で照合。同名の2ライブラリは依存先を合併して調査した。ファイル共有プラグインから静的にたどれる `@rpath` 名は起点を含む34件。両方のアーキテクチャで `libHnDeviceAuthSDK.dylib` を参照するのは `libSoftbus.dylib` だけで、いずれもこの34件に含まれない。プロセス間通信や動的ロードの可能性は残る。ファイル名から共有に必要な認証部品を特定することはできない。
- 同じディレクトリ内に開発用ヘッダー、Swift インターフェース、XCFramework は見当たらない。公式アプリ上の動作は、anDrop の署名・権限での利用可否や再配布の許可を示さない。
- arm64 の共有プラグインでログイン判定 `IsAccountLogin` への直接呼び出しは、プレビュー処理とローカルアカウント状態の取得の2か所。前者は未ログインでもプレビュー処理へ進む分岐を持つ。プレビューが届くまでの接続条件はここでは決まらない。

## スマホの通常共有で候補名が決まるまで

[HonorShare 3版の検査](honor_share_surface.py)で、`WidgetService.onDeviceFound` から、端末内での利用同意 `user_agree_permissions` を確認して通常の画面へ通知する経路を確認した。その後の別の Share API 分岐だけが種別6・7を明示的に除外していた。これを根拠に Mac の種別7を通常の共有一覧から除外する理由はない。

17.0.0.24 では、通常の受け取り先を示す `IWidgetCallback.onDeviceFound` から先も確認した。以下は DEX の静的照合で、画面操作は行っていない。

1. `ui/g0$h.onDeviceFound` は通常の NearbyDevice を `h2` へ渡す。メッセージ2を受ける `g0$d` は表示情報を補い、共有ビューがある場合に `InstantshareView.j` を呼ぶ。
2. 信頼リング以外の候補は `W.d` へ進む。`ContentUsersListView.d` は重複を調べ、新規項目ならビューを作り、クリック処理を設定して一覧に加える。
3. プリンター以外は `ContentUsersItemView.setSendDevice` が `O0.z.h` でタイトルを作る。種別7の場合は `v` が接続状態の表示を更新してからブランド番号 −2 を渡し、`H` がブランドと PC の表示を選ぶ。未接続時は接続済みの文字を消す処理がある。ここで通信の認証は実施しない。

### 仮想端末で実行した部分

Android 16（API 36、4 KB ページ）と Android 17（API 37、16 KB ページ）で各2通り、計4回の表示名生成が成功した。基本・拡張の初回要求は計8通りで照合した。HONOR 関連の Python テスト162件も通過した。これらは接続成功率を示す数値ではない。

[14027 の探索試験](honor-pc-14027.md)を拡張した。[HonorPicker.java](virtual-union/codec/HonorPicker.java) は HnNearby 16.0.0.21 の探索結果から、表示に必要な名前、アカウント表示名、同一アカウントのフラグ、種別と要約を同版の `NearbyDevice.Builder` に渡す。サービス内のモデル変換とリスナー登録は試験コードで再現。Android の Parcel を介して HonorShare 17.0.0.24 が読み取り、残りが0バイトであることを検査する。両者は同一ファームの[固定標本](union-apk-evidence.json)を別々のクラスローダーで使用する。端末の表示設定、デバッグログ設定、ファイル管理アプリの名前には仮の値または既定値を使った。

| 試験 | 結果と限界 |
|---|---|
| anDrop の広告を純正の探索処理に入力 | 種別7の候補が1件。重複入力でも1件、同一アカウントのフラグは偽 |
| 純正クラスによる受け渡しと表示名生成 | アカウント名が空、未接続、信頼リング以外。タイトル関数は `anDrop` を返した。種別7の分岐に対応する −2 をブランド関数に渡すと、標本内の Apple ロゴのリソース番号と一致した。アイコンは抽出・同梱していない |
| 同じ候補の接続要求 | WLAN 値0・1で基本・拡張の初回要求と探索時の公開 ID が一致。ID 相違、欠損、連結も判別した。受信役は保護モード1を要求したが、仮想環境では `missing_EfsContentChannel` で返信を生成できなかった。Mac に同じ部品が必要かは分からない |

実際の画面への追加、タップ、相手による認証応答の受理、ファイルの受諾・保存はこの試験の範囲外。[anDrop の受信処理](../../Sources/honor_contact.py)は初回要求の照合で終了し、認証応答は送信しない。逆向きの Mac → スマホについても、純正スマホが未連携の Mac から接続を受け入れることは未確認。各方向で接続の承認からプレビュー、受諾、保存、内容一致、完了通知までを通して確認する必要がある。

### 再現手順

[Android 標本](honor-phone-visibility.md)、[ROM 標本](rom-share.md)、[仮想端末の準備](virtual-union/oem.md)を参照。`HONOR_PICKER_APK` を省略すると従来の探索・初回要求試験を実行する。設定時はファイルのハッシュ、署名者、DEX のハッシュを照合し、使い捨てのオフライン端末内だけで使用する。

~~~sh
python3 -B scripts/research/honor_mac_sharing.py
python3 -B scripts/research/honor_share_surface.py
python3 -B scripts/research/honor_identity_check.py
for api in 36 37; do
    HONOR_PICKER_APK=build/beta-checks/honor-visibility-1219/BKQ-HonorShare.apk \
        bash scripts/research/virtual-union/oem.sh "$api" build/lightweight-13907 honor-wlan || exit 1
done
PYTHONPATH=tests:Sources:build/mi-union-lab/env/lib/python3.14/site-packages \
    build/sandbox-venv/bin/python -B -m unittest discover -s tests -p 'test_honor*.py'
~~~

## 12月20日追記　Mac の共有拡張とスマホの宛先登録

[HONOR の案内](https://www.honor.com/cn/tech/connect/)では Mac に「荣耀互联」が必要。HonorConnect 1.0.1662 の 9 バンドルを照合した。`com.apple.share-services` は Finder などから選択項目を純正アプリに渡す入口で、相手はその後に選ぶ（[登録と受け渡し](honor_mac_sharing.py) 30–40、122–126、146–148、macOS SDK `NSExtensionContext.h` 14–21）。

ファイル URL・画像・動画に適合する添付が 1〜999 件ある共有項目が一つでもあれば、拡張が候補になる。合成例では PDF 型だけなら対象外、同じ添付がファイル URL 型も示すと対象。この条件から転送上限は分からない。

スマホ側は HonorShare 3 版を含む 8 APK の公開フィルタ 203 件を照合。`SEND`・`SEND_MULTIPLE` は端末内での引き渡し（Android 36 `Intent.java` 1278–1365）、`honorshare` は別の `VIEW` 用。Mac の `honorshareext` と共通の宛先指定や、anDrop を通常の共有相手に登録して着信を引き継ぐ公開仕様は、この標本では確認できなかった。静的照合・合成試験 12 件通過。
