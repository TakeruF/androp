# anDropMi {version}（{build}）

anDropMi 是 anDrop 附带的独立辅助程序，用于小米同账号设备的发现和局域网互传。它按 **AGPL-3.0-only** 发布，不提供任何担保。许可全文见 `Mi-AGPL.txt`。

- **上游项目**　[XiaomiInterconnect]({url}) {upstream_version}，提交 `{commit}`，AGPL-3.0-only。作者为 YunZiA 及贡献者（依据上游仓库和提交记录，上游文件未另附版权声明）。该项目与小米公司无关，也未为 anDrop 背书。
- **修改者**　marktiwnzhao（[PR #10](https://github.com/TakeruF/androp/pull/10)）和 anDrop contributors。
- **修改日期**　2026-12-30。构建时选取部分文件传输和账号登录代码，仅保留同账号局域网互传，并加入独立进程接口、接收确认、自动接收和保存处理。逐项说明见源码中的 `NativeMi/CHANGES.md`。
- **源代码**　应用内的 `Mi-source.zip` 包含 anDropMi 的全部代码、上游 SDK 和构建说明。附带全部 Rust 依赖源码的完整包可在此免费下载：{page}
- **第三方组件**　见 `ThirdPartyNotices/anDropMi`。

anDrop 主程序采用 GPL-3.0-only 许可，见 `LICENSE` 和 `NOTICE.md`。

---

anDropMi is a separate helper program included with anDrop. It finds devices signed in to the same Xiaomi account and transfers files over the local network. It is licensed under **AGPL-3.0-only** and comes without any warranty. The full license is in `Mi-AGPL.txt`.

- **Upstream**: [XiaomiInterconnect]({url}) {upstream_version}, commit `{commit}`, AGPL-3.0-only, by YunZiA and contributors. This attribution follows the upstream repository and commit history; its files carry no separate copyright line. The project is not affiliated with Xiaomi and does not endorse anDrop.
- **Modified by**: marktiwnzhao ([PR #10](https://github.com/TakeruF/androp/pull/10)) and anDrop contributors.
- **Modified on**: 2026-12-30. The build selects parts of the file transfer and account sign-in code and limits them to same-account transfers on the local network. It adds a separate process interface, receive confirmation, automatic receiving and save handling. `NativeMi/CHANGES.md` in the source lists each change.
- **Source code**: `Mi-source.zip` in the app contains all anDropMi code, the upstream SDK and build instructions. The complete archive, including the source of every Rust dependency, is available free of charge at: {page}
- **Third-party components**: see `ThirdPartyNotices/anDropMi`.

The anDrop app itself is licensed under GPL-3.0-only. See `LICENSE` and `NOTICE.md`.
