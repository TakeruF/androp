# anDrop Beta の Xiaomi アカウント連携

**1.4.0-xiaomi-account-beta.4（14035）／macOS 14 以降。未発表・未配布。** 本人が QR で承認した Mac の登録を、通常の送受信画面で再利用する検証版です。実際の QR 登録と純正「小米互传」との双方向転送は未確認です。

## 登録と表示の見方

「Settings…」→「Xiaomi Account · Beta」→「Link Xiaomi Account…」で PC 登録に同意すると、Xiaomi に接続します。本人のスマホで、同じ Xiaomi アカウントを使って QR を読み取り、承認します。設定を開くだけで新規登録は始まりません。QR は共有しないでください。

| 設定の表示 | 確認できたこと |
| --- | --- |
| PC registration verified locally. | この Mac で保存済みの登録情報を検証できました。 |
| Registration ready for Xiaomi Share. Each phone still needs verification. | 通常の転送エンジンが登録を受け付けました。相手端末の認証は接続ごとに行います。 |

どちらの表示も、スマホでの検出やファイル転送の成功を意味しません。

## 通常画面での送受信

本人の Mac とスマホを信頼できる同一 LAN に接続し、スマホで「小米互传」をオンにします。Mac で受信するときは送信先一覧を閉じ、受信範囲を一時的に「Everyone」にします。**終了後は両端末の公開・受信設定を元に戻してください。**

- **Mac から**　「Send Files…」でファイルを選び、「Wi-Fi · Xiaomi Account」と表示された自分のスマホを選択し、スマホで受信を承認します。端末を識別できない場合は中止します。
- **スマホから**　「共有」→「小米互传」でこの Mac を選び、anDrop で内容を確認して毎回「Accept」を押す流れを目指しています。受信先は `com.takeruf.anDrop.beta:miLyraShareTransfer` に限定しています。純正アプリがこの独自の宛先を呼び出す根拠はまだ確認できていません。

## 登録情報の扱いと解除

[Swift ホスト](../../../Sources/XiaomiLink.swift)だけが登録情報を [Keychain](../../../Sources/XiaomiLinkKeychain.swift) に保存します。この Mac のロック解除中だけ利用でき、他の端末には同期しません。QR、パスワード、Cookie、一時トークンは保存しません。起動時、スリープ復帰時、設定を開いたときに鍵と端末証明書、発行元、アカウント、端末 ID、有効期限を再照合します。期限切れの登録は自動更新しません。

ホストは同梱実行ファイルの署名、実行パス、PID とコードハッシュを照合します。秘密鍵を含む登録情報は、[登録・検証用の子プロセス](xiaomi_link.py)とは匿名パイプで、同梱の通常転送エンジンには専用の匿名 Unix ソケットで受け渡します。通常のコマンドやログには出しません。転送時は同じ発行元の端末証明書で同一アカウントと相手端末を相互に確認し、認証失敗時は未認証の経路に切り替えません。

「Unlink on this Mac…」で解除を確定すると、転送エンジンでの利用を止め、この Mac の登録情報だけを削除します。Xiaomi 側に PC 登録が残る場合があります。再登録には解除後に再度の同意と QR 承認が必要です。

## 対象ビルドと検証範囲

[ビルド](../../../build.py)の指定は `--xiaomi-beta --xiaomi-account-beta`、出力先はリポジトリ基準で `build/xiaomi-account-beta-4/anDrop Beta.app` です。連携には正規の Developer ID Application 署名、ベータ用プロファイルと専用の Keychain 権限が必要です。アプリ ID は `com.takeruf.anDrop.beta`、端末は Mac（登録種別 `OTHER_PC` 21、Darwin 5）です。

この版だけに [`lyra_account_binding`](lyra_account_binding.py)（登録の受け渡し）、[`lyra_account_auth`](lyra_account_auth.py)（端末認証）、[`lyra_account_channel`](lyra_account_channel.py)（転送接続）の 3 モジュールを同梱します。

[合成試験](../../../tests/test_lyra_account_roundtrip.py)では、模擬登録した Mac 2 台の間で、自社宛ての接続、受取承認、保存、逆方向の転送を確認しました。通常のスマホ選択画面は通していません。別の試験で、署名済みベータの権限を使い、合成データ 1 件の Keychain 保存・別プロセスでの読込・削除を確認しました。実アカウントの登録情報では未検証です。
