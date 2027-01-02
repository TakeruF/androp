# 构建与发行 anDrop

简体中文 · [English](building.en.md)

## 环境与完整构建

- Xcode26+、Swift6.2+（`-default-isolation MainActor`）。记录发行环境为Apple Silicon/macOS27.0.1/Swift6.4。
- Python3.14与requirements.txt固定依赖；1.0.0使用python.org3.14.7及binary wheels。
- 构建机CPU需匹配目标，已发1.0.0仅arm64，Intel未测。
- 常规构建按release.json下载官方Sparkle2.10.0、验证固定SHA256并同捆，首次需网络。

部署目标macOS14.0。不能只改Info.plist让要求macOS26的Homebrew Python变兼容；用面向最低OS的Python／native wheels，如官方安装包。构建拒绝最低OS过高或load command引用构建机库的Mach-O。这是打包检查，不是macOS14实机测试。

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: -r requirements.txt
.venv/bin/python build.py
```

输出 `build/anDrop.app`：编译Swift host/Finder扩展、PyInstaller冻结engine、同捆Sparkle/许可证、由内到外签名并验证；临时staging避免扩展属性破坏签名。构建还会编译并签名基于 AVFoundation／ImageIO／PhotoKit 的 `anDropLivePhoto` 辅助程序。打包检查要求冻结引擎能找到并执行此程序。`python3 scripts/test-live-photo-native.py` 使用合成素材验证转换及产品发送／接收流程，不访问照片图库。

完整构建后 `build.py --ui-only`可复用engine，改engine/Python/依赖必须完整重建；UI-only仍检查运行库兼容。

release.json保存版本、单调build、最低OS和公开feed。ANDROP_VERSION/ANDROP_BUILD可本地覆盖；正式打包拒绝与配置不符。

### 许可与对应源代码

构建会把 `LICENSE`、`NOTICE.md`、第三方许可和 `Source.json` 放入应用，然后才签名。`Source.json` 记录版本、提交和源文件摘要。使用 Developer ID 签名时，源文件必须已提交，否则构建停止。本地临时签名不受此限制。

只有 `build.py --xiaomi-dev` 附带 anDropMi，并需要稳定版 Rust。它会调用 `scripts/build-mi.py`，并校验固定提交的上游文件。已有结果可通过 `ANDROP_MI_DIR` 复用。

发行前运行 `scripts/package-corresponding-source.py` 和 `scripts/check-license-compliance.py`。完整步骤见 [RELEASE_COMPLIANCE](RELEASE_COMPLIANCE.md)（日语）。

### GitHub Actions 双架构构建

“Build anDrop for macOS” 分别在 Intel 和 Apple Silicon 上原生构建，生成两个独立的 ZIP。推送到 `main` 或 `codex/macos-intel-actions`、向 `main` 提交 PR 时自动运行。工作流进入默认分支后，也可在 Actions 中选择 Run workflow。下载对应架构的 Artifact，解压其中的 ZIP 即可得到 anDrop.app。

GitHub Actions 构建以 macOS 12.0 为最低目标，常规发行配置仍为 macOS 14。macOS 12 上如需登录时启动，请打开「系统偏好设置 → 用户与群组 → 登录项」，点击「+」添加 anDrop。macOS 13 及以上可直接使用应用内开关。

CI 使用独立标识 `local.androp.ci`、临时签名和 `--app-store` 开关以排除上游自动更新。产物未经公证，不发布到 Release。构建时检查架构、最低系统版本、签名和沙盒权限。Intel 实机互传仍待验证。

在 Intel Mac 上本地构建时，先安装 Homebrew 和 Rust，使用支持 macOS 12 的 Python 3.14。以下命令替代上面的纯二进制安装流程。脚本会在缺少 OpenSSL 3 时通过 Homebrew 安装，并从源码构建固定版本的 cryptography 与 stream-unzip。

```sh
python3.14 -m venv .venv
source .venv/bin/activate
export MACOSX_DEPLOYMENT_TARGET=12.0 ANDROP_MIN_OS=12.0
bash scripts/install-intel-deps.sh
ANDROP_BUNDLE_ID=local.androp.ci python build.py --app-store
```

## 签名与更新

主程序与辅助工具现已接入 App Sandbox。文件授权、迁移、独立测试构建及待验证项目见 [沙盒说明](sandbox.md)。

默认ad-hoc，本地配置ANDROP_SIGN_IDENTITY用于Developer ID发行，启hardened runtime/安全时间戳。证书、identity、team ID、私钥不进tracked文件。发行bundle在release.json固定为 `com.takeruf.anDrop`，ANDROP_BUNDLE_ID仅用于本地隔离测试；升级保留发行ID，否则可能重置权限／设置／登录项／扩展注册。Developer ID证书标识签名者，匿名Git不能隐藏，上传前检查实际产物。

Ed25519公钥在Resources/UpdatePublicKey.txt，私钥存release.json账号对应login Keychain，不提交／导出。fork自行生成：

```sh
build/dependencies/Sparkle-2.10.0/bin/generate_keys --account org.example.your-app
```

Sparkle官方工具签更新包及appcast，要求feed签名与解包前验证。feed为公开GitHub latest资产appcast.xml。自动检查／安装默认开，保留既有选择；验证下载后无传输即安装重启，有传输则结束后，前后通知。关闭自动安装时定期检查用gentle reminder通知，点击开更新对话框。界面跟应用语言。`build.py --app-store`排除Sparkle/feed/更新UI，仅未来商店构建开关，不代表审核／合规完成。

两种分发构建均将 `LSApplicationCategoryType` 设为 `public.app-category.utilities`（工具），并在“设置 → 隐私政策”中按应用语言打开公开政策。英语地址为 `https://takeruf.com/en/projects/androp/privacy`，中文为 `/zh/projects/androp/privacy`。准备 App Store 页面时，使用此政策 URL，并在 App Store Connect 选择“工具”为主类别；构建不会自动修改商店页面。源文档为 `docs/privacy.en.md` 和 `docs/privacy.md`。数据处理变化时，同步更新 `TakeruF/me` 中的英语／中文副本（`src/content/androp/privacy.en.md` 与 `privacy.zh.md`）及日语／韩语翻译。

## 公证与DMG

helper不会发布，public资产与private签名／公证记录分离。先本地设ANDROP_SIGN_IDENTITY：

```sh
.venv/bin/python scripts/release.py prepare
.venv/bin/python scripts/release.py submit
.venv/bin/python scripts/release.py package
```

prepare --skip-build验证后复用已构建版。默认submit用Xcode既有账号、xcodebuild -exportArchive/-allowProvisioningUpdates；package用-exportNotarizedApp，签名/stapling/Gatekeeper未通过即拒绝，处理中稍后重跑。也可prepare前设既有ANDROP_NOTARY_PROFILE，submit改notarytool，package检查Accepted后staple。凭据留Keychain/Xcode，不放命令参数／源码，导出诊断私有。

helper将stapled app与Applications链接打DMG、签DMG、生成含中文说明的签名appcast与校验。**应用已公证并staple，DMG为Developer ID签名，不声称DMG单独公证。** 仅以下 `dist/<version>/public/`是资产：

- `anDrop-<version>-arm64.dmg`
- `appcast.xml`
- `SHA256SUMS.txt`
- `anDrop-<version>-<build>-source.zip` 和 `source-<build>.json`，附带 anDropMi 时还有 `anDropMi-<version>-<build>-source.zip`

GitHub release正文用 `docs/releases/<version>.md`，英语见同名.en.md。不上传private目录/archives/raw日志/ExportOptions/公证记录；单独明确发布前检查资产／隐私，仓库公开才可匿名下载更新。

## 安装与验证

退出旧版后替换整个Applications bundle，不能合并以免旧控制中心扩展残留。按正常OS流程授权蓝牙/本地网络/通知/目录，不关保护。

```sh
.venv/bin/python -m unittest discover -s tests -v
swift test
python3 scripts/check-runtime.py build/anDrop.app --minimum 14.0 --arch arm64
codesign --verify --deep --strict build/anDrop.app
```

在实际构建环境用collect-licenses.py刷新声明，核对native来源。见[许可证](licensing.md)、[发布隐私](publication.md)、[测试](testing.md)。正常构建排除原型，不创建控制中心扩展/App Intents metadata/control-state App Group。

## Huawei Share LAN适配器

完整engine含1.2.0正式Huawei支持的有界协议模块和显式GCM/RSA imports，打包前无网络执行 `anDropEngine --huawei-check`。UI-only必须用这些修改之后的engine。实机／发现／认证／恢复边界见[调查](huawei-share-research.md)。可本地单独ANDROP_BUNDLE_ID隔离验证以保留安装版设置。

1.3.2 使用 python-build-standalone 20260510 的 CPython 3.14.5，发行构建仍须通过最低 macOS 和本机库路径检查。使用该运行时时，以相同完整运行时归档中的 `python/licenses` 目录运行 `collect-licenses.py --python-standalone-licenses <目录>`；官方 python.org 安装包则使用 `--python-notices` 指向对应的软件许可说明。
