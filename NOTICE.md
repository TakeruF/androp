# 声明与致谢

简体中文 · [English](NOTICE.en.md)

Copyright (c) 2026 anDrop contributors。anDrop按GPL-3.0-only分发，不担保，全文LICENSE；第三方声明不改变各组件许可。

## 协议研究与开发沿革

小米互传的局域网访客模式采用了 [niu541412 在 PR #4 中贡献的实现](https://github.com/TakeruF/androp/pull/4)（`f964409`）。感谢作者在 Redmi K90 Pro Max 上验证原版 PR 的双向单文件传输。

- [mtapy](https://github.com/est/mtapy)，est及贡献者，GPL-3.0，revision `b771d752914c3e8af718f9f5f1374478a760eaae`。早期接收原型用其协议模块，当前engine自行实现helper且不导入／同捆。原许可留ThirdPartyNotices/mtapy-LICENSE记录沿革。
- [CatShare](https://github.com/kmod-midori/CatShare)，Copyright2025 Midori Kochiya，MIT，revision `067348d3d9207206e120b2afe2837c6101f73f41`。作为协议参考，原声明留ThirdPartyNotices/CatShare-LICENSE。
- [TabletConnect](https://github.com/E7G/TabletConnect/tree/ee07bd5576b20cb2f880dc302116da4435b755e5)，E7G 及贡献者，GPL-3.0。用于参考 Lyra 局域网发送协议格式。

2026-10-16开发修改包括原生Mac发现/GATT、菜单栏/Finder、通知、本地化、同LAN编排和文件处理；致谢不表示背书。

## 依赖与素材

ThirdPartyNotices/README.txt记录实际开发包版本，旁边为原许可／声明，包括Sparkle2.10.0（MIT与内含第三方）、Python、aiohttp依赖、Bleak、PyObjC、cryptography依赖、PyInstaller/native运行库。

icon.swift生成原创anDrop图标。Resources/BrandLogos来自各厂商官网及维基共享资源（REDMI），版权商标归权利人，排除GPL授权；见[来源](Resources/BrandLogos/README.md)及manifest.json，不主张背书或通用再分发许可。手机／平板／电脑角标运行时用Apple SF Symbols，不以独立源码素材再分发。

`Resources/FileIcons` 下的 10 个基础图标来自所提供的 `078 文件格式图标集/svg/图标2.svg` 中 y=924 的一行（含 y=926 的文件夹）。基础文件图标中的标记均水平居中，垂直位置以 PDF 标记为准。ZIP 专用图标沿用该行的纸张轮廓和折角，结合 `图标.svg` 中 ZIP-File 的拉链，调整了颜色、比例和位置。文件夹沿用原始轮廓，配色取自 macOS 默认文件夹的浅蓝色。项目不主张拥有这些素材的再分发许可。
