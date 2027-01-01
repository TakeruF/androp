# 声明与致谢

简体中文 · [English](NOTICE.en.md)

Copyright (c) 2026 anDrop contributors。anDrop按GPL-3.0-only分发，不担保，全文LICENSE；第三方声明不改变各组件许可。

## 协议研究与开发沿革

- [mtapy](https://github.com/est/mtapy)，est及贡献者，GPL-3.0，revision `b771d752914c3e8af718f9f5f1374478a760eaae`。早期接收原型用其协议模块，当前engine自行实现helper且不导入／同捆。原许可留ThirdPartyNotices/mtapy-LICENSE记录沿革。
- [CatShare](https://github.com/kmod-midori/CatShare)，Copyright2025 Midori Kochiya，MIT，revision `067348d3d9207206e120b2afe2837c6101f73f41`。作为协议参考，原声明留ThirdPartyNotices/CatShare-LICENSE。
- [TabletConnect](https://github.com/E7G/TabletConnect/tree/ee07bd5576b20cb2f880dc302116da4435b755e5)，E7G 及贡献者，GPL-3.0。用于参考 Lyra 局域网发送协议格式。

2026-10-16开发修改包括原生Mac发现/GATT、菜单栏/Finder、通知、本地化、同LAN编排和文件处理；致谢不表示背书。

## anDropMi（AGPL-3.0-only）

本节仅适用于包含 `Contents/MacOS/anDropMi` 的版本。未附带此程序的版本不含以下代码。

anDropMi 是小米同账号互传使用的独立辅助程序，采用 **AGPL-3.0-only** 许可，不提供任何担保。anDrop 主程序仍采用 GPL-3.0-only 许可。

- **上游项目**　[XiaomiInterconnect](https://github.com/YunZiA/xiaomi-interconnect) v0.1.0，提交 `652d13943ac0f30c24e37d1416797ce376a53195`，AGPL-3.0-only。作者为 YunZiA 及贡献者（依据上游仓库和提交记录，上游文件未另附版权声明）。
- **修改者和日期**　marktiwnzhao 与 anDrop contributors，2026-12-30。
- **修改内容**　选取文件传输和账号登录代码，仅保留同账号局域网互传，并加入独立进程接口、接收确认、自动接收和保存处理。逐项说明见 [NativeMi/CHANGES.md](https://github.com/TakeruF/androp/blob/main/NativeMi/CHANGES.md)，`Mi-source.zip` 中也有同一文件。
- **许可全文**　应用内 `Contents/Resources/Mi-AGPL.txt`。
- **第三方组件**　应用内 `Contents/Resources/ThirdPartyNotices/anDropMi`。

## 获取源代码

每个发行版本的下载页提供该版本的完整对应源代码，可免费下载。在应用中打开“关于 anDrop → 源代码…”即可前往。`Contents/Resources/Source.json` 记录构建所用的提交和源文件摘要。附带 anDropMi 的版本还在应用内提供 `Mi-source.zip`。

GitHub 在 TakeruF/me 的发行页自动生成的“Source code”是下载网站的源代码，不是 anDrop 的源代码。

## 依赖与素材

ThirdPartyNotices/README.txt记录实际开发包版本，旁边为原许可／声明，包括Sparkle2.10.0（MIT与内含第三方）、Python、aiohttp依赖、Bleak、PyObjC、cryptography依赖、PyInstaller/native运行库。两种处理器的运行库版本见ThirdPartyNotices/RUNTIMES.txt。

icon.swift生成原创anDrop图标。Resources/BrandLogos来自各官方站，版权商标归权利人，排除GPL授权；见[来源](Resources/BrandLogos/README.md)及manifest.json，不主张背书或通用再分发许可。手机／平板／电脑角标运行时用Apple SF Symbols，不以独立源码素材再分发。
