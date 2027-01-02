# 发行许可步骤

简体中文 · [English](RELEASE_COMPLIANCE.en.md)

测试版和正式版都按这些步骤处理。审查结果和条款整理见 [LICENSE_AUDIT](LICENSE_AUDIT.md)。

## 工作方式

1. `build.py` 按允许列表（`scripts/source_manifest.py`）计算构建输入的摘要，连同提交一起写入 `Contents/Resources/Source.json`，并在签名前把许可文件放入应用。
2. 使用 Developer ID 签名时，如果构建输入有未提交的修改，构建会停止。构建期间文件发生变化时也会停止。
3. `package-corresponding-source.py` 使用同一份允许列表，从提交而不是工作目录生成源码包。
4. `check-license-compliance.py` 确认应用、源码包、提交和下载页的信息一致。

新增构建所需的文件后，请同时更新 `scripts/source_manifest.py` 中的允许列表。

| 脚本 | 用途 |
| --- | --- |
| `scripts/check-engine.py` | 核对复用的 Python 引擎与源代码。`build.py --ui-only` 会自动运行 |
| `scripts/build-mi.py` | 构建 anDropMi，生成 `Mi-source.zip` 和许可声明 |
| `scripts/collect-rust-licenses.py` | 收集所链接 Rust crate 的声明，检查许可兼容性 |
| `scripts/fetch-dependency-sources.py` | 获取、校验并保存第三方源代码 |
| `scripts/package-corresponding-source.py` | 生成对应源代码、元数据和发行说明中的源代码部分 |
| `scripts/check-license-compliance.py` | 发布前和发布后的检查 |
| `scripts/test-source-build.py` | 把源码包解压到空文件夹，确认可以构建 |

下面的示例使用这些值：

```sh
V=1.4.1 B=14155
ARM=/path/to/arm64/anDrop.app
INTEL=/path/to/x86_64/anDrop.app
```

## 1. 更新依赖时

- **Rust**　更新 `NativeMi/Cargo.lock` 后构建。遇到未知许可或缺少许可全文时会停止。确认内容后，再更新 `ACCEPTED` 或 `NativeMi/licenses/`。
- **上游 SDK**　同时更新 `NativeMi/prepare.py` 中的提交、`NativeMi/upstream-files.txt` 和 `NativeMi/CHANGES.md`，并写明修改日期和内容。
- **Python 与运行环境**　在实际构建环境中运行 `collect-licenses.py`，更新 `ThirdPartyNotices/RUNTIMES.txt` 和 `scripts/dependency-sources.json`。然后用新名称生成源码包，并更新 `release.json` 中的 `third_party_source`。

```sh
python3 scripts/fetch-dependency-sources.py --output build/source/anDrop-$V-third-party-sources.zip
```

## 2. 构建

请先提交修改。许可文件和源代码会在签名前放入应用。**签名后不要再改动应用。**

```sh
# 一次构建两种架构的 anDropMi
python3 scripts/build-mi.py --arch arm64 --arch x86_64 --version $V --build $B --output build/mi-$B

# 签名和公证方式不变。两个应用使用同一份 anDropMi 输出
ANDROP_VERSION=$V ANDROP_BUILD=$B ANDROP_MI_DIR=build/mi-$B .venv/bin/python build.py
```

`build.py` 为当前 Mac 的架构构建，两个应用需要分别在对应环境中生成。只有 `--xiaomi-dev` 会包含 anDropMi。用 `--ui-only` 复用引擎时，如果字节码与当前源代码不一致，Developer ID 构建会停止。

## 3. 生成并检查对应源代码

正式版由 `scripts/release.py package` 执行这些步骤。测试版请运行：

```sh
python3 scripts/build-mi.py --vendor-only build/mi-vendor
python3 scripts/package-corresponding-source.py --version $V --build $B --app "$ARM" --app "$INTEL" \
    --mi-source "$ARM/Contents/Resources/Mi-source.zip" --vendor build/mi-vendor --output build/source/$B
python3 scripts/check-license-compliance.py --version $V --build $B --app "$ARM" --app "$INTEL" \
    --source build/source/$B --release
python3 scripts/test-source-build.py build/source/$B/anDrop-$V-$B-source.zip \
    --mi-source build/source/$B/anDropMi-$V-$B-source.zip --python .venv/bin/python
```

不含 anDropMi 的构建请省略 `--mi-source` 和 `--vendor`。

| 输出 | 用途 |
| --- | --- |
| `anDrop-$V-$B-source.zip` | 公开 |
| `anDropMi-$V-$B-source.zip` | 公开 |
| `source-$B.json` | 用于更新下载网站 |
| `source-$B.md` | 追加到发行说明 |

## 4. 发布

请按以下顺序发布。顺序颠倒会让下载页的链接暂时失效。

1. 把 DMG 和对应源代码添加到发行版。如果更新了第三方源代码，也要添加该源码包。
2. 把 `source-$B.md` 追加到发行说明。
3. 在 `TakeruF/me` 中运行以下命令，确认修改后部署。旧链接会保留。

   ```sh
   node scripts/update-androp-beta.mjs source-$B.json <两个 DMG 所在的文件夹>
   npm run lint && npm run build:edgeone && npm run verify:export
   ```

4. 发布后检查实际下载的文件。

   ```sh
   python3 scripts/check-license-compliance.py --version $V --build $B --source build/source/$B \
       --site /path/to/me/src/lib/androp-beta.json --online
   ```

只要仍在分发某个版本的二进制文件，就不要删除该版本的公开源代码。停止分发后还需保留多久，请按第 6 条确定。

## 5. 发布前检查清单

自动检查：

- [ ] 二进制文件、`Source.json` 和源码包的版本与构建号一致
- [ ] 已记录构建所用的提交，且没有未提交的修改
- [ ] 源码包内容与提交及应用中的摘要一致
- [ ] 上游 SDK 的全部文件与固定提交一致
- [ ] 应用与源码包中的 `Cargo.lock` 一致，且包含所有 crate 的源代码
- [ ] 包含 GPL 与 AGPL 全文、NOTICE 和第三方声明
- [ ] ZIP 没有损坏，并且只包含允许的文件
- [ ] 不含私钥、令牌、签名者姓名、MAC 地址或用户主目录路径
- [ ] arm64 与 x86_64 均已提供
- [ ] SHA-256 和大小与元数据及下载页一致

人工检查：

- [ ] 已查看待公开文件的列表和内容。自动检查只能发现已知格式
- [ ] 已在 `NativeMi/CHANGES.md` 中写明本次修改和日期
- [ ] 已先把源代码添加到发行版，再发布下载页
- [ ] 不含 `dist/<版本>/private/`、签名或公证记录
- [ ] 出现新的依赖类型或分发方式时，已按需咨询专业人士

## 6. 旧构建

14154 及更早的应用没有 `Source.json`，检查时请使用 `--legacy`。仅凭这项检查无法证明源代码与二进制文件对应。14149～14154 的核对方法和结果见审查记录。

```sh
python3 scripts/check-license-compliance.py --legacy --version 1.4.1 --build 14154 \
    --source build/source/14154 --app "$ARM" --app "$INTEL"
```

如果无法确定某个版本的准确构建来源，不得把相近版本的源代码当作对应源代码公开。
