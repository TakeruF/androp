// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import AppKit
import SwiftUI

enum SettingsPane: String, CaseIterable {
    case general, transfers, devices, about

    var title: String {
        switch self {
        case .general: L("General", "通用")
        case .transfers: L("Transfers", "传输")
        case .devices: L("Devices", "设备")
        case .about: L("About", "关于")
        }
    }

    var symbol: String {
        switch self {
        case .general: "gearshape"
        case .transfers: "arrow.up.arrow.down"
        case .devices: "desktopcomputer"
        case .about: "info.circle"
        }
    }
}

struct SettingsView: View {
    @ObservedObject var model: AppModel
    @FocusState private var focusedPane: SettingsPane?
    @State private var editingSharingName = false
    @State private var managingTrustedDevices = false
    @State private var managingHiddenDevices = false

    static var windowSize: NSSize {
        let screen = NSScreen.main?.visibleFrame
        return NSSize(width: min(658, (screen?.width ?? 698) - 40),
                      height: min(492, (screen?.height ?? 592) - 100))
    }

    var body: some View {
        HStack(spacing: 0) {
            sidebar
            Divider()
            VStack(alignment: .leading, spacing: 0) {
                if let request = model.transfers.first(where: { $0.state == "request" }) {
                    incomingRequest(request)
                    Divider()
                }
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        Text(model.settingsPane.title).font(.title2.bold()).accessibilityAddTraits(.isHeader)
                        switch model.settingsPane {
                        case .general: general
                        case .transfers: transfers
                        case .devices: devices
                        case .about: about
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(20)
                }
                .id(model.settingsPane)
            }
        }
        .frame(width: Self.windowSize.width, height: Self.windowSize.height)
        .sheet(isPresented: $editingSharingName) { SharingNameView(model: model) }
        .sheet(isPresented: $managingTrustedDevices) { TrustedDevicesView(model: model) }
        .sheet(isPresented: $managingHiddenDevices) { HiddenDevicesView(model: model) }
        .sheet(isPresented: $model.showingDiagnostics) { DiagnosticsView(model: model) }
    }

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 34, height: 34)
                    .accessibilityHidden(true)
                Text(applicationDisplayName).font(.headline)
            }
            .padding(.horizontal, 14).padding(.top, 15).padding(.bottom, 12)
            VStack(spacing: 3) {
                ForEach(SettingsPane.allCases, id: \.self) { pane in
                    let selected = model.settingsPane == pane
                    Button { model.settingsPane = pane } label: {
                        HStack(spacing: 9) {
                            Image(systemName: pane.symbol)
                                .frame(width: 18)
                                .foregroundStyle(selected ? Color.white : Color.accentColor)
                                .accessibilityHidden(true)
                            Text(pane.title).fontWeight(selected ? .semibold : .regular)
                        }
                        .foregroundStyle(selected ? Color.white : Color.primary)
                        .padding(.horizontal, 10)
                        .frame(maxWidth: .infinity, minHeight: 34, alignment: .leading)
                        .background(selected ? Color.accentColor : Color.clear, in: RoundedRectangle(cornerRadius: 8))
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .focused($focusedPane, equals: pane)
                    .accessibilityAddTraits(selected ? .isSelected : [])
                }
            }
            .padding(.horizontal, 10)
            .onMoveCommand { direction in
                let panes = SettingsPane.allCases
                guard direction == .up || direction == .down,
                      let index = panes.firstIndex(of: focusedPane ?? model.settingsPane) else { return }
                let next = index + (direction == .up ? -1 : 1)
                guard panes.indices.contains(next) else { return }
                model.settingsPane = panes[next]
                focusedPane = panes[next]
            }
            Spacer()
        }
        .frame(width: 156)
        .background(.regularMaterial)
    }

    private func incomingRequest(_ request: Transfer) -> some View {
        HStack(spacing: 10) {
            Text(L("\(fileCountLabel(request.count)) from \(request.peer)", "来自 \(request.peer) 的 \(request.count) 个文件"))
                .font(.headline).lineLimit(2).help(request.peer)
            Spacer(minLength: 0)
            Button(L("Decline", "拒绝")) { model.decide(request, accept: false) }
            Button(L("Accept", "接收")) { model.decide(request, accept: true) }
                .buttonStyle(.borderedProminent)
        }
        .padding(.horizontal, 20).padding(.vertical, 12)
    }

    private func group<Content: View>(@ViewBuilder content: () -> Content) -> some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 9, content: content)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(7)
        }
    }

    private func hint(_ text: String) -> some View {
        Text(text).font(.callout).foregroundStyle(.secondary)
            .fixedSize(horizontal: false, vertical: true)
    }

    private func settingSwitch(_ title: String, isOn: Binding<Bool>) -> some View {
        Toggle(isOn: isOn) {
            Text(title).frame(maxWidth: .infinity, alignment: .leading)
        }.toggleStyle(.switch)
    }

    @ViewBuilder private var general: some View {
        group {
            HStack {
                Text(L("Language", "语言"))
                Spacer()
                Picker(L("Language", "语言"), selection: Binding(get: { model.language }, set: model.changeLanguage)) {
                    Text(L("System Default", "跟随系统")).tag("system")
                    Text("English").tag("en")
                    Text("简体中文").tag("zh")
                }.labelsHidden().fixedSize()
            }
            Divider()
            if #available(macOS 13, *) {
                settingSwitch(L("Open at Login", "登录时启动"), isOn: Binding(get: { model.startAtLogin }, set: model.changeLogin))
            } else {
                hint(L("To open anDrop at login, add it in System Preferences → Users & Groups → Login Items.",
                       "如需登录时启动，请在「系统偏好设置 → 用户与群组 → 登录项」中点击「+」添加 anDrop。"))
            }
        }
        group {
            FinderSharingSettings(status: model.finderSharingStatus, openSettings: model.openFinderSharingSettings)
        }
        group {
            HStack {
                Text(L("Notifications", "通知")).font(.headline)
                Text(model.notificationsAllowed ? L("On", "已开启") : L("Off", "已关闭")).foregroundStyle(.secondary)
                Spacer()
                Button(L("Notification Settings…", "通知设置…")) {
                    if let url = URL(string: "x-apple.systempreferences:com.apple.Notifications-Settings.extension") {
                        NSWorkspace.shared.open(url)
                    }
                }
            }
            Divider()
            settingSwitch(L("Show progress notifications", "显示进度通知"), isOn: Binding(
                get: { model.showProgressNotifications }, set: model.changeProgressNotifications
            ))
            hint(model.showProgressNotifications
                 ? L("Choose Persistent in macOS Notification Settings to keep progress on screen.",
                     "在系统通知设置中将提醒样式设为“持续”，即可让进度保留在屏幕上。")
                 : L("Only requests and results appear in notifications. Check progress in anDrop.",
                     "仅通知接收请求和结果。你仍可在 anDrop 中查看进度。"))
        }
    }

    @ViewBuilder private var transfers: some View {
        group {
            HStack {
                Text(L("Allow Requests From", "接收范围")).font(.headline)
                Spacer()
                Picker(L("Allow Requests From", "接收范围"), selection: Binding(get: { model.trustedOnly }, set: model.changeTrustedOnly)) {
                    Text(L("Trusted Devices Only", "仅限受信任的设备")).tag(true)
                    Text(L("Everyone", "所有人")).tag(false)
                }.labelsHidden().fixedSize()
            }
            hint(model.trustedOnly
                 ? L("Other devices may still see this Mac. Their requests are rejected. To receive via Xiaomi Share, choose Everyone.",
                     "其他设备仍可能看到这台 Mac，但其请求会被拒绝。使用小米互传接收时，请选择“所有人”。")
                 : L("Anyone can send a request. Xiaomi Share always requires approval.",
                     "所有设备均可请求传输。小米互传每次都需要确认。"))
            Divider()
            settingSwitch(L("Automatically accept from trusted devices", "自动接收受信任设备的文件"), isOn: Binding(
                get: { model.autoAcceptTrusted }, set: model.changeAutoAcceptTrusted
            ))
        }
        group {
            HStack {
                Text(L("Save received files to", "接收文件保存位置")).font(.headline)
                Spacer()
                Button(L("Change…", "更改…"), action: model.chooseDestination).disabled(model.busy)
            }
            Label(model.destination, systemImage: "folder")
                .lineLimit(1).truncationMode(.middle).help(model.destination)
            hint(L("Existing files are never overwritten.", "同名文件不会被覆盖。"))
            Divider()
            photos
        }
        HStack {
            hint(L("Clearing history keeps your files.", "清除记录会保留已接收的文件。"))
            Spacer()
            Button(L("Clear Transfer History", "清除传输记录"), action: model.clearHistory)
        }
    }

    @ViewBuilder private var photos: some View {
        settingSwitch(L("Automatically import pictures and videos to Photos", "自动将照片和视频导入“照片”"), isOn: Binding(
            get: { model.autoImportToPhotos }, set: model.changeAutoImportToPhotos
        )).disabled(model.authorizingPhotosImport)
        hint(L("Requires permission to add to Photos. After import, pictures, videos and Live Photos are removed from the save folder. Other files and unsuccessful imports stay there.",
               "需要添加到照片图库的权限。成功导入的照片、视频和实况照片会从接收文件夹移除。其他文件及未成功导入的媒体仍会保留。"))
        if model.authorizingPhotosImport {
            ProgressView(L("Requesting Photos permission…", "正在请求照片图库许可…")).controlSize(.small)
        }
        if !model.photosImportError.isEmpty {
            Text(model.photosImportError).font(.caption).foregroundStyle(.red).fixedSize(horizontal: false, vertical: true)
        }
        ForEach(model.activePhotosImports) { transfer in
            if let progress = transfer.photosImport {
                VStack(alignment: .leading, spacing: 4) {
                    Text(transfer.historyName).font(.caption.bold()).lineLimit(1)
                    hint(progress.label(chinese: appLanguage() == "zh"))
                    ProgressView(value: progress.fraction).controlSize(.small)
                    Button(L("Stop Import", "停止导入")) { model.stopPhotosImport(transfer) }
                }
            }
        }
        if !model.activePhotosImports.isEmpty {
            hint(L("Stopping lets the current item finish.", "停止后会先完成当前一项。"))
        }
    }

    @ViewBuilder private var devices: some View {
        group {
            HStack(spacing: 8) {
                Text(L("Sharing Name", "共享名称")).font(.headline)
                Spacer()
                Text(model.petalRunning ? "A" : model.displayName).lineLimit(1).truncationMode(.middle)
                Button { editingSharingName = true } label: { Image(systemName: "pencil") }
                    .buttonStyle(.borderless)
                    .help(L("Change sharing name", "更改共享名称"))
                    .accessibilityLabel(L("Change sharing name", "更改共享名称"))
                    .disabled(model.busy)
            }
            if model.petalRunning {
                hint(L("Petal coexistence is experimental. While Petal runs, nearby devices see “A” and the Dock icon stays visible. Finish any Petal transfers before quitting it or repairing discovery.",
                       "与鸿蒙星河互联同时运行仍属实验性支持。此时附近设备看到的名称为“A”，程序坞会保留图标。建议先完成鸿蒙星河互联的传输，再退出该应用或修复发现冲突。"))
                Button(model.petalRepairing ? L("Restarting Petal…", "正在重启鸿蒙星河互联…") : L("Repair Discovery with Petal", "修复与鸿蒙星河互联的发现冲突"), action: model.repairPetal)
                    .disabled(model.busy || model.petalRepairing)
            } else {
                hint(L("Nearby devices see up to 15 UTF-8 bytes. Transfer confirmations use the full name.",
                       "附近设备最多显示 15 个 UTF-8 字节，传输确认时显示完整名称。"))
            }
        }
        group {
            HStack {
                Text(L("Trusted Devices", "受信任的设备")).font(.headline)
                Spacer()
                Button(L("Manage…", "管理…")) { managingTrustedDevices = true }
                    .accessibilityLabel(L("Manage Trusted Devices", "管理受信任的设备"))
            }
            if model.trustedDevices.isEmpty {
                hint(L("To add a device, first receive a file from it in Everyone mode.", "请先在“所有人”模式下接收一次文件，再添加该设备。"))
            } else {
                ForEach(model.trustedDevices.prefix(3)) { device in
                    HStack(spacing: 8) {
                        RecipientAvatar(peer: device.peer).scaleEffect(0.5).frame(width: 36, height: 36)
                        Text(model.peerTitle(device.peer)).lineLimit(2)
                            .help(model.peerTitle(device.peer))
                        if device.peer.isAmbiguous(among: model.trustedDevices.map(\.peer), aliases: model.peerAliases, chinese: appLanguage() == "zh") {
                            Text(device.peer.distinguishingCode(among: model.trustedDevices.map(\.peer)))
                                .font(.caption.monospaced()).foregroundStyle(.secondary)
                        }
                    }
                }
                if model.trustedDevices.count > 3 {
                    Button(L("View all \(model.trustedDevices.count) devices", "查看全部 \(model.trustedDevices.count) 台设备")) {
                        managingTrustedDevices = true
                    }.buttonStyle(.link)
                }
            }
        }
        group {
            HStack {
                Text(L("Hidden Devices", "已隐藏的设备")).font(.headline)
                Text("\(model.hiddenDevices.devices.count)").foregroundStyle(.secondary)
                Spacer()
                Button(L("Manage…", "管理…")) { managingHiddenDevices = true }
                    .accessibilityLabel(L("Manage Hidden Devices", "管理已隐藏的设备"))
            }
            hint(L("Hiding a device removes it from the recipient list. Your receiving rules stay the same.",
                   "隐藏设备后，它不会出现在发送候选列表中。接收规则保持不变。"))
        }
    }

    @ViewBuilder private var about: some View {
        group {
            HStack(spacing: 14) {
                Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 60, height: 60)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 4) {
                    Text(applicationDisplayName).font(.title3.bold())
                    Text(L("Version \(applicationDisplayVersion)", "版本 \(applicationDisplayVersion)")).foregroundStyle(.secondary)
                }
            }
            HStack(spacing: 16) {
                let table = L("compatibility.en.md", "compatibility.md")
                Link(L("View Device Compatibility", "查看设备兼容表"),
                     destination: URL(string: "https://github.com/TakeruF/androp/blob/main/docs/\(table)")!)
                Link(L("Compatibility Survey (Chinese)", "参与兼容性调查"),
                     destination: URL(string: "https://docs.qq.com/form/page/DR2VPakpsTG1uUXFa")!)
            }.font(.callout)
            hint(L("Connect both devices to the same Wi-Fi.", "请将两台设备连接到同一 Wi-Fi。"))
        }
        if model.updates.isAvailable {
            group {
                UpdateSettingsView(updates: model.updates, chinese: appLanguage() == "zh", busy: model.busy)
            }
        }
        Button(L("Diagnostics & Bug Report…", "诊断与问题反馈…")) { model.showDiagnostics() }
        HStack(spacing: 16) {
            Link(L("Privacy Policy", "隐私政策"), destination: URL(string: "https://takeruf.com/\(appLanguage() == "zh" ? "zh" : "en")/projects/androp/privacy")!)
            Link(L("License (GPL-3.0)", "许可证（GPL-3.0）"), destination: URL(string: "https://github.com/TakeruF/androp/blob/main/LICENSE")!)
            Link(L("GitHub Repository", "GitHub 仓库"), destination: URL(string: "https://github.com/TakeruF/androp")!)
        }.font(.callout)
    }
}

private struct FinderSharingSettings: View {
    let status: FinderSharing.Status
    let openSettings: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Label(L("Finder Share Menu", "访达共享菜单"), systemImage: "square.and.arrow.up").font(.headline)
                if status == .ready {
                    Label(L("On", "已开启"), systemImage: "checkmark.circle.fill")
                        .font(.callout).foregroundStyle(.green)
                }
                Spacer()
                if status != .missing {
                    Button(status == .ready ? L("Manage…", "管理…") : L("Set Up…", "设置…"), action: openSettings)
                }
            }
            Text(instructions).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
    }

    private var instructions: String {
        switch status {
        case .ready:
            L("Right-click a file in Finder and choose Share → \(applicationDisplayName).",
              "在访达中右键点按文件，选择“共享 → \(applicationDisplayName)”。")
        case .needsSetup:
            L("Turn on \(applicationDisplayName) here or choose Share → Edit Extensions… in Finder.",
              "在共享设置中开启 \(applicationDisplayName)，也可以在访达中选择“共享 → 编辑扩展…”。")
        case .missing:
            L("The Share extension is missing. Reinstall \(applicationDisplayName) or use Send Files from the menu bar.",
              "找不到共享扩展。请重新安装 \(applicationDisplayName)，或从菜单栏选择“发送文件”。")
        }
    }
}
