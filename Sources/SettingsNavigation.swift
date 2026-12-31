// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import Foundation

enum SettingsPane: String, CaseIterable {
    case general, transfers, devices, help, developer

    var titles: (en: String, zh: String) {
        switch self {
        case .general: ("General", "通用")
        case .transfers: ("Transfers", "传输")
        case .devices: ("Devices", "设备")
        case .help: ("Help", "帮助")
        case .developer: ("Developer", "开发者")
        }
    }
}

struct SettingsNavigation {
    private(set) var pane = SettingsPane.general
    private var previous: [SettingsPane] = []
    private var next: [SettingsPane] = []

    var canGoBack: Bool { !previous.isEmpty }
    var canGoForward: Bool { !next.isEmpty }

    mutating func select(_ target: SettingsPane) {
        guard target != pane else { return }
        previous.append(pane)
        if previous.count > 64 { previous.removeFirst() }
        next.removeAll()
        pane = target
    }

    mutating func back() {
        guard let target = previous.popLast() else { return }
        next.append(pane)
        pane = target
    }

    mutating func forward() {
        guard let target = next.popLast() else { return }
        previous.append(pane)
        pane = target
    }
}

enum SettingsSection: CaseIterable {
    case updates, finder, startup, notifications, requests, xiaomiAccount, vivoSuite, destination, photos, history
    case name, trusted, hidden, compatibility, support, version, developerMode

    var pane: SettingsPane {
        switch self {
        case .updates, .finder, .startup, .notifications: .general
        case .requests, .xiaomiAccount, .vivoSuite, .destination, .photos, .history: .transfers
        case .name, .trusted, .hidden: .devices
        case .compatibility, .support, .version: .help
        case .developerMode: .developer
        }
    }

    var labels: (en: String, zh: String, keywords: String) {
        switch self {
        case .xiaomiAccount: ("Xiaomi Account", "小米账号", "mi account sign in login QR link unlink 70036 registration certificate MacBook tablet device profile same account 扫码 登录 二维码 关联 解除 注册 证书 同账号 平板 设备身份")
        case .finder: ("Finder Share Menu", "访达共享菜单", "sharing extension set up enable right click 共享扩展 右键 设置 启用")
        case .startup: ("Language & Startup", "语言与启动", "open at login english chinese system default 登录时启动 开机 自启 中文 英文 跟随系统")
        case .notifications: ("Notifications", "通知", "show progress persistent alerts banners 显示进度通知 横幅 提醒 持续")
        case .requests: ("Receiving", "接收", "allow requests from everyone trusted devices only automatically accept xiaomi share 接收范围 所有人 仅限受信任的设备 自动接收 小米互传")
        case .destination: ("Save Location", "保存位置", "change destination folder downloads received files 接收文件保存位置 文件夹 下载 更改")
        case .vivoSuite: ("vivo Office Kit", "vivo 办公套件", "PC Suite iQOO pause resume port vivo Share 互传 暂停 立即恢复 端口")
        case .photos: ("Photos", "照片", "automatically import live photos pictures videos permissions library 自动导入 实况照片 图片 视频 权限 图库")
        case .history: ("Transfer History", "传输记录", "clear recent files 清除 历史 记录")
        case .name: ("Sharing Name", "共享名称", "rename mac discovery petal harmonyos 名字 修改 发现 鸿蒙星河互联")
        case .trusted: ("Trusted Devices", "受信任的设备", "manage add forget remove trust 管理 添加 忘记 移除 信任")
        case .hidden: ("Hidden Devices", "已隐藏的设备", "manage restore recipients show 管理 恢复 显示 发送候选")
        case .compatibility: ("Device Compatibility", "设备兼容性", "table survey wi-fi compatible 兼容表 调查 问卷")
        case .version: ("About anDrop", "关于 anDrop", "version privacy policy license GPL GitHub repository 版本 隐私政策 许可证 仓库")
        case .updates: ("Updates", "更新", "check now automatically install download sparkle 自动 立即检查 检查更新 安装 下载")
        case .developerMode: ("Developer Mode", "开发者模式", "debug build engine diagnostics failed bluetooth BLE GATT UUID log 蓝牙 日志 调试 构建 引擎 诊断 失败")
        case .support: ("Diagnostics & Feedback", "诊断与反馈", "bug report logs troubleshooting 诊断与问题反馈 报告 日志")
        }
    }

    @MainActor static var autoAcceptTitle: String {
        L("Automatically accept from trusted devices", "自动接收受信任设备的文件")
    }

    @MainActor static var autoAcceptPath: String {
        let section = Self.requests
        let pane = section.pane.titles
        return [L(pane.en, pane.zh), L(section.labels.en, section.labels.zh), autoAcceptTitle]
            .joined(separator: " → ")
    }

    static func matches(_ query: String, updatesAvailable: Bool, xiaomiAvailable: Bool = true,
                        vivoSuiteAvailable: Bool = false) -> [Self] {
        let terms = query.split(whereSeparator: \.isWhitespace)
        guard !terms.isEmpty else { return [] }
        return allCases.filter { section in
            if section == .updates && !updatesAvailable { return false }
            if section == .xiaomiAccount && !xiaomiAvailable { return false }
            if section == .vivoSuite && !vivoSuiteAvailable { return false }
            let (en, zh, keywords) = section.labels
            let index = [en, zh, keywords, section.pane.titles.en, section.pane.titles.zh].joined(separator: " ")
            return terms.allSatisfy { index.localizedStandardContains(String($0)) }
        }
    }
}
