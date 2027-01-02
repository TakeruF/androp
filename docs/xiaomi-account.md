# 小米同账号局域网互传

简体中文 · [English](xiaomi-account.en.md)

此功能使用独立组件 anDropMi，默认关闭。以下版本附带该组件：

| 版本 | anDropMi |
| --- | --- |
| 1.4.1 测试版，构建 14153 及以后 | 附带 |
| 用 `build.py --xiaomi-dev` 在本地构建的 anDrop Xiaomi Dev | 附带 |
| 1.4.0 及更早的正式版、构建 14152 及更早的测试版 | 不附带 |

anDropMi 基于社区项目 [XiaomiInterconnect v0.1.0](https://github.com/YunZiA/xiaomi-interconnect/tree/652d13943ac0f30c24e37d1416797ce376a53195) 的部分代码修改而成。该项目并非小米官方 SDK。

## 登录和发现

1. 在设置中打开「小米同账号设备」，点「小米账号扫码登录」。使用手机上已登录的小米账号扫码并确认。登录和注册设备需要联网。
2. 两端打开蓝牙，连接到可互访的同一局域网。手机可以保持「仅同账号可见」。蓝牙用于发现和建立连接，文件通过局域网传输。此模式不支持 Wi-Fi Direct。
3. 登录后，anDrop 暂停小米公开发现，避免同一台电脑重复出现。关闭同账号功能或退出登录后，将按原接收设置恢复公开发现。华为分享等其他通道的设置不变。

## 收发文件

- **从 Mac 发送**　选择带「同账号」标记的设备。可一次发送多个非空的本地普通文件。发送时会在沙盒中暂存原件，任务结束后清理。此通道不转换实况照片。
- **从手机发送**　在小米互传中选择同账号的电脑。每次接收都需要在 Mac 上确认，超时自动拒绝。文件保存在「下载」目录。其他通道的自动接收、保存目录和照片导入设置不适用于此通道。

## 设备身份

首次登录默认使用平板兼容模式（类型 4）。如需使用 Apple 电脑图标，点「申请 MacBook 证书…」并用同一账号扫码确认。组件向小米申请独立的类型 14 证书，核验账号、证书类型、设备档案和证书链后才切换身份。分享面板使用固定名称「Mac mini」，具体样式由手机系统决定。

两份身份分别保存，每次只启用一份。没有传输任务时可切换模式。MacBook 身份无法启动时，应用会尝试恢复平板身份。部分系统版本会要求直连，遇到这种情况可尝试平板模式。

## 隐私和退出登录

扫码认证由组件直接向小米发起。登录二维码只用于当次展示。设备身份保存在应用沙盒内的 `Library/Application Support/anDrop/Mi`。请勿分享该目录、登录二维码或凭据。

关闭同账号功能会停止组件并保留身份。选择「退出本机登录」将清除两份本机档案和组件记录，保留已下载的文件和云端账号。之后需要重新扫码注册。

## 构建

需要 macOS、Xcode 26 或更高版本、Python 3.14、Git 和稳定版 Rust，不需要 Apple 开发者账号或已有的 anDrop 应用。先按[构建说明](building.md)安装 Python 依赖，再运行：

```sh
.venv/bin/python build.py --xiaomi-dev
python3 scripts/check-sandbox.py 'build/anDrop Xiaomi Dev.app'
python3 tests/xiaomi/check.py
```

首次构建会下载固定提交的 SDK 源码和 Cargo.lock 锁定的依赖。如果使用发行页的完整 anDropMi 源代码包，可将其中的 `build/mi-upstream/` 和 `vendor/` 放入源码目录，离线构建该组件。

设置 `ANDROP_ENGINE_APP` 可复用构建号相同的已有 anDrop 应用中的引擎和图标，省去引擎构建。

anDropMi 是继承宿主沙盒的独立子进程，通过私有管道与主程序通信。无需安装独立客户端。此集成未启用剪贴板、投屏、远程文件管理或云同步。

## 许可和源代码

- **anDrop 主程序**　GPL-3.0-only，全文见应用内 `LICENSE`。
- **anDropMi**　AGPL-3.0-only，全文见应用内 `Mi-AGPL.txt`。上游作者为 YunZiA 及贡献者，修改者为 marktiwnzhao 和 anDrop contributors，修改日期为 2026-12-30。逐项修改见 [NativeMi/CHANGES.md](../NativeMi/CHANGES.md)。
- **Rust 依赖**　许可和版权声明见应用内 `ThirdPartyNotices/anDropMi`。

两者均不提供任何担保。

获取当前版本的源代码：

1. 在应用中打开“关于 anDrop → 源代码…”，或在小米账号设置下方点“源代码…”，前往该版本的下载页。其中提供 anDrop 和 anDropMi 的完整对应源代码。
2. 应用内的 `Contents/Resources/Mi-source.zip` 包含 anDropMi 的代码、上游 SDK 和构建说明，不含 Rust 依赖的源码。
3. `Contents/Resources/Source.json` 记录构建所用的提交和源文件摘要，可与下载的源代码核对。

再分发应用时，请一并提供许可文件和对应源代码。
