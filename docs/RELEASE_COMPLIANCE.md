# リリース時のライセンス対応手順

ベータ版と正式版に共通の手順です。監査結果と条文の整理は [LICENSE_AUDIT.md](LICENSE_AUDIT.md) にあります。

## 仕組み

1. `build.py` は、許可リスト（`scripts/source_manifest.py`）にあるビルド入力の要約値とコミットを `Contents/Resources/Source.json` に記録し、ライセンス一式と一緒に署名前のアプリへ入れます。
2. Developer ID で署名するビルドは、入力に未コミットの変更があると停止します。ビルド中にファイルが変わった場合も停止します。
3. `package-corresponding-source.py` は、同じ許可リストを使い、作業フォルダーではなくコミットからアーカイブを作ります。
4. `check-license-compliance.py` は、アプリ、アーカイブ、コミット、配布ページの情報が一致することを確認します。

ビルドに必要なファイルを追加したら、`scripts/source_manifest.py` の許可リストも更新してください。

| スクリプト | 役割 |
| --- | --- |
| `scripts/check-engine.py` | 再利用する Python エンジンとソースの照合。`build.py --ui-only` が自動で実行 |
| `scripts/build-mi.py` | anDropMi のビルド、`Mi-source.zip`、告知の生成 |
| `scripts/collect-rust-licenses.py` | リンクされる Rust クレートの告知収集と互換性の確認 |
| `scripts/fetch-dependency-sources.py` | 第三者ソースの取得、検証、保存 |
| `scripts/package-corresponding-source.py` | 対応ソース、メタデータ、リリース本文の節の生成 |
| `scripts/check-license-compliance.py` | 公開前と公開後の検査 |
| `scripts/test-source-build.py` | 空のフォルダーに展開したソースからのビルド確認 |

以下の例では次の値を使います。

```sh
V=1.4.1 B=14155
ARM=/path/to/arm64/anDrop.app
INTEL=/path/to/x86_64/anDrop.app
```

## 1. 依存関係を更新したとき

- **Rust**　`NativeMi/Cargo.lock` を更新してビルドします。未知のライセンスや全文の欠落があると停止します。内容を確認してから `ACCEPTED` または `NativeMi/licenses/` を更新してください。
- **上流 SDK**　`NativeMi/prepare.py` のコミット、`NativeMi/upstream-files.txt`、`NativeMi/CHANGES.md` を一緒に更新します。改変した日付と内容も書きます。
- **Python と実行環境**　`collect-licenses.py` を実際のビルド環境で実行し、`ThirdPartyNotices/RUNTIMES.txt` と `scripts/dependency-sources.json` を更新します。続けて新しい名前でアーカイブを作り、`release.json` の `third_party_source` を更新します。

```sh
python3 scripts/fetch-dependency-sources.py --output build/source/anDrop-$V-third-party-sources.zip
```

## 2. ビルド

変更をコミットしてから実行します。ライセンスとソースは署名前に入ります。**署名後のアプリには手を加えないでください。**

```sh
# 両アーキテクチャの anDropMi を一度に作る
python3 scripts/build-mi.py --arch arm64 --arch x86_64 --version $V --build $B --output build/mi-$B

# 署名と公証は従来どおり。両方のアプリに同じ anDropMi の出力を渡す
ANDROP_VERSION=$V ANDROP_BUILD=$B ANDROP_MI_DIR=build/mi-$B .venv/bin/python build.py
```

Apple Silicon で Intel 版の Swift 部分を作る場合は `ANDROP_ARCH=x86_64` と `--ui-only` を使います。`ANDROP_ENGINE_APP` には Intel 用のエンジンを含むアプリを指定します。エンジンのバイトコードが現在のソースと一致しなければ、Developer ID のビルドは停止します。

## 3. 対応ソースの生成と検査

正式版は `scripts/release.py package` がこの手順を実行します。ベータ版では次を実行します。

```sh
python3 scripts/build-mi.py --vendor-only build/mi-vendor
python3 scripts/package-corresponding-source.py --version $V --build $B --app "$ARM" --app "$INTEL" \
    --mi-source "$ARM/Contents/Resources/Mi-source.zip" --vendor build/mi-vendor --output build/source/$B
python3 scripts/check-license-compliance.py --version $V --build $B --app "$ARM" --app "$INTEL" \
    --source build/source/$B --release
python3 scripts/test-source-build.py build/source/$B/anDrop-$V-$B-source.zip \
    --mi-source build/source/$B/anDropMi-$V-$B-source.zip --python .venv/bin/python
```

anDropMi を含まないビルドでは、`--mi-source` と `--vendor` を省きます。

| 出力 | 用途 |
| --- | --- |
| `anDrop-$V-$B-source.zip` | 公開する |
| `anDropMi-$V-$B-source.zip` | 公開する |
| `source-$B.json` | 配布サイトの更新に使う |
| `source-$B.md` | リリース本文に追記する |

## 4. 公開

公開は必ず次の順に行います。逆にすると、配布ページのリンクが一時的に切れます。

1. リリースに DMG と対応ソースを追加します。第三者ソースを更新した場合は、そのアーカイブも追加します。
2. リリース本文に `source-$B.md` を追記します。
3. `TakeruF/me` で次を実行し、変更を確認してデプロイします。過去のリンクは残ります。

   ```sh
   node scripts/update-androp-beta.mjs source-$B.json <両方の DMG があるフォルダー>
   npm run lint && npm run build:edgeone && npm run verify:export
   ```

4. 公開後に、実際のダウンロードを検査します。

   ```sh
   python3 scripts/check-license-compliance.py --version $V --build $B --source build/source/$B \
       --site /path/to/me/src/lib/androp-beta.json --online
   ```

公開したソースは、そのバージョンのバイナリを配布している間、削除しないでください。バイナリの配布を終えた後の保存期間は、第 6 条に照らして決めます。

## 5. 公開前チェックリスト

自動で確認される項目：

- [ ] バイナリ、`Source.json`、アーカイブのバージョンとビルド番号が一致する
- [ ] ビルド元のコミットが記録され、未コミットの変更がない
- [ ] アーカイブの内容がコミットとアプリの要約値に一致する
- [ ] 上流 SDK の全ファイルが固定コミットと一致する
- [ ] アプリとアーカイブの `Cargo.lock` が一致し、全クレートのソースがある
- [ ] GPL と AGPL の全文、NOTICE、第三者の告知がある
- [ ] ZIP が破損しておらず、許可したファイルだけを含む
- [ ] 秘密鍵、トークン、署名者名、MAC アドレス、ホームフォルダーのパスがない
- [ ] arm64 と x86_64 の両方がある
- [ ] SHA-256 とサイズがメタデータ、配布ページと一致する

人が確認する項目：

- [ ] 公開するファイルの一覧と中身を見た。自動検査は既知の形式しか検出しない
- [ ] `NativeMi/CHANGES.md` に今回の改変と日付を書いた
- [ ] ソースをリリースに追加してから、配布ページを公開した
- [ ] `dist/<版>/private/`、署名、公証の記録を含めていない
- [ ] 新しい種類の依存関係や配布方法について、必要なら専門家に確認した

## 6. 過去のビルド

`Source.json` がない 14154 以前のアプリには `--legacy` を使います。この検査だけでは、ソースとバイナリの対応は証明できません。14149〜14154 の照合方法と結果は監査記録にあります。

```sh
python3 scripts/check-license-compliance.py --legacy --version 1.4.1 --build 14154 \
    --source build/source/14154 --app "$ARM" --app "$INTEL"
```

正確なビルド元を確保できないバージョンについて、近いバージョンのソースを対応ソースとして公開してはいけません。
