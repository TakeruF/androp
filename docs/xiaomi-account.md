# 小米同账号局域网互传

此功能使用独立组件 anDropMi，默认关闭。以下版本附带该组件：

| 版本 | anDropMi |
| --- | --- |
| 1.4.1 测试版，构建 14153 及以后 | 附带 |
| 用 `build.py --xiaomi-dev` 在本地构建的 anDrop Xiaomi Dev | 附带 |
| 1.4.0 及更早的正式版、构建 14152 及更早的测试版 | 不附带 |

anDropMi 基于社区项目 [XiaomiInterconnect v0.1.0](https://github.com/YunZiA/xiaomi-interconnect/tree/652d13943ac0f30c24e37d1416797ce376a53195) 的部分代码修改而成。该项目并非小米官方 SDK。

## 登录和发现

1. 在「设置 → 传输 → 小米账号」中点「关联账号」。使用手机上已登录的小米账号扫码并确认。登录和注册设备需要联网。
2. 两端打开蓝牙，连接到可互访的同一局域网。手机可以保持「仅同账号可见」。蓝牙用于发现和建立连接，文件通过局域网传输。此模式不支持 Wi-Fi Direct。
3. 登录后，小米互传仅接收同账号设备发来的文件。解除关联后恢复原接收设置。华为分享等其他通道的设置不变。

## 收发文件

- **从 Mac 发送**　选择带「同账号」标记的设备。可一次发送多个非空的本地普通文件。发送时会在沙盒中暂存原件，任务结束后清理。此通道不转换实况照片。
- **从手机发送**　在小米互传中选择同账号的电脑。自动接收和保存位置沿用 anDrop 的设置。未开启自动接收时，每次都需要在 Mac 上确认，超时自动拒绝。

## 设备身份

首次登录默认使用平板兼容模式（类型 4）。如需使用 Apple 电脑图标，在「设备身份」中点「申请 MacBook 证书…」并用同一账号扫码确认。组件向小米申请独立的类型 14 证书，核验账号、证书类型、设备档案和证书链后才切换身份。分享面板使用固定名称「Mac mini」，具体样式由手机系统决定。

两份身份分别保存，每次只启用一份。没有传输任务时可切换模式。MacBook 身份无法启动时，应用会尝试恢复平板身份。部分系统版本会要求直连，遇到这种情况可尝试平板模式。

## 隐私和解除关联

扫码认证由组件直接向小米发起。登录二维码只用于当次展示。设备身份保存在应用沙盒内的 `Library/Application Support/anDrop/Mi`。请勿分享该目录、登录二维码或凭据。

点「解除关联」将移除当前关联及其设备身份，保留已接收的文件和旧版本的注册信息。之后需要重新扫码。

## 构建

需要 macOS、Xcode 26 或更高版本、Python 3.14、Git 和稳定版 Rust，不需要 Apple 开发者账号或已有的 anDrop 应用。先按[构建说明](building.md)安装 Python 依赖，再运行：

```sh
ANDROP_BUNDLE_ID=local.androp.source .venv/bin/python build.py
python3 tests/xiaomi/check.py
```

首次构建会下载固定提交的 SDK 源码和 Cargo.lock 锁定的依赖。如果使用发行页的完整 anDropMi 源代码包，可将其中的 `build/mi-upstream/` 和 `vendor/` 放入源码目录，离线构建该组件。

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
