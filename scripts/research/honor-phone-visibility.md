# 荣耀分享の公開範囲と探索応答

2026-12-19 JST。HNBKQ の同一ファームから採取したスマホ側アプリの静的照合。
アプリのインストールや実行、実機の設定読み取り・変更、探索送信は行っていない。

**初めて Mac から探す場合、スマホ側の三択に「所有人可见」があればこれを選び、残り時間内に探索する。**
これは発見を許す設定で、同一アカウントの条件や本人確認、ファイル受信の承認とは別に判定される。
[Mac の共有タブ](honor-mac-sharing.md)には同じ手動スイッチを前提にしない。

## 設定画面の根拠

BKQ-HonorShare.apk 17.0.0.24 の `res/xml/preference_tristate.xml` 8 行、
`res/xml/preference_with_ios_tristate.xml` 9 行の `SpinnerPreference` は
`hwshare` に対して同一の項目配列 `0x7f030009` と値配列 `0x7f03000a` を指定する。
両配列を同じ順で組にし、`zh-rCN` の表示を確認した。

| 表示 | 値 | resource ID | 意味 |
|---|---:|---|---|
| 所有人可见 (%1$s) | 1 | 0x7f1101e7 | 全員に公開、括弧内は残り時間 |
| 仅分享过设备可见 | 0 | 0x7f1101e6 | 以前共有した端末に限定 |
| 接收关闭 | −1 | 0x7f1101e5 | 受信オフ |

以下の行番号は JADX 1.5.7 で出力した `honor/sources/com/hihonor/android/hwshare/` 配下。

1. `ui/hnsync/a.java` 41、757–768 行は三択の有効時に上記 XML を選ぶ。
   `common/m.java` 16、107–113 行と `honor/sources/O0/k.java` 104–106 行によると、
   製品の既定言語が zh、地域が cn、かつ `msc.super_device.honor_share_config` が 1（既定値）の場合に有効。
   現在の表示言語だけでは判断できない。市販端末での出荷値は未確認。
2. `ui/hnsync/a.java` 207–223、550–567 行で選択値を整数に変換し、値 1 の場合は
   `ui/hnsync/b.java` 356–372 行の公開開始、0 は 412–426 行の過去の端末への限定、
   −1 は 332–347 行の停止に進む。初回の権限や端末の状態により別の処理に入る場合がある。
3. `service/SwitcherService.java` 288、370、105 行は順に 1、0、−1 を
   `common/p.java` の L に渡す。同 71–77、168–193 行で `instantshare_state` を
   上記の三値に限定し、M で `instantshare_ui_state` に反映する。
   `ui/hnsync/a.java` 845–864 行で両状態の参照、593–600 行で三択の表示更新を確認した。
   UI 用にはほかに 2 と −2 もある（`SwitcherService.java` 119、152–166 行）。
   これらは選択肢ではない。なお同 H メソッドには復元上の条件重複があり、遷移の詳細は未確定。
4. `ui/hnsync/a.java` 575–578、604–637 行では公開時間を更新し、
   `common/C0257c.java` 244–249、293–304、602–604 行では、既存の有効期限があれば残り時間、
   なければ 600,000 ミリ秒を使う。[MagicOS 製品担当者の公式回答](https://club-api.c.honor.com/thread-30171352-1-1.html)
   もスマホ側の全員公開は10分、過去に共有した端末への限定は常時可としている。

## HnNearby と照合する際の限界

BKQ-HonorShare と BKQ-HnCrossDeviceServiceShare 15.0.0.008 の DEX からは
`share_switch_state` という独立した文字列を確認できなかった。公開設定と同じ値が
`instantshare_ui_state` に反映される根拠はあるが、HnNearby が別の状態を優先する場合や
サービス内部の 2・3 を、この画面の選択値だけで判断できない。
「全員に公開」と [探索応答](honor-apple-lan.md) の両方を確認しても、端末の認証成功は未確認。

## 標本と追試

[標本台帳](union-apk-evidence.json) の両 APK は同じ GitLab プロジェクト 88336044 の
固定版 `d0cebd5919fd69df85e2ab8f5edbadc789d43ed4` から取得した。
リポジトリ直下から以下の順で照合できる。両ファイルで SHA-256 と署名者の SHA-256 が一致した。
JADX はそれぞれ 9 件、5 件の変換エラーを報告したため、設定の表示値は aapt2 でも直接照合した。

~~~sh
out=build/beta-checks/honor-visibility-1219
tools="$HOME/Library/Android/sdk/build-tools/36.0.0"
python3 - "$out" "$tools" <<'PY'
import hashlib, json, pathlib, subprocess, sys
dest, tools = map(pathlib.Path, sys.argv[1:])
table = json.loads(pathlib.Path("scripts/research/union-apk-evidence.json").read_text())
for name in ("BKQ-HonorShare.apk", "BKQ-HnCrossDeviceServiceShare.apk"):
    path, info = dest / name, table[name]
    if hashlib.sha256(path.read_bytes()).hexdigest() != info["sha256"]:
        raise SystemExit("unexpected APK")
    result = subprocess.check_output([tools / "apksigner", "verify", "--print-certs", path], text=True)
    if info["signerSHA256"] not in result:
        raise SystemExit("unexpected signer")
    print(name, "verified")
PY
cd "$out"
"$tools/aapt2" dump resources BKQ-HonorShare.apk > honor-res.txt
for xml in preference_tristate preference_with_ios_tristate; do
    "$tools/aapt2" dump xmltree BKQ-HonorShare.apk --file "res/xml/$xml.xml"
done
jadx --no-res --threads-count 3 -d honor BKQ-HonorShare.apk
jadx --no-res --threads-count 3 -d cross BKQ-HnCrossDeviceServiceShare.apk
~~~
