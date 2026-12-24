// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import AppKit
import SwiftUI

extension SettingsPane {
    var title: String { L(titles.en, titles.zh) }
}

private extension SettingsPane {
    var symbol: String {
        switch self {
        case .general: "gear"
        case .transfers: "arrow.up.arrow.down"
        case .devices: "laptopcomputer.and.iphone"
        case .help: "questionmark"
        case .developer: "hammer.fill"
        }
    }
    var tint: Color {
        switch self {
        case .general: .gray
        case .transfers: .blue
        case .devices: .purple
        case .help: .teal
        case .developer: Color(nsColor: .systemGray)
        }
    }

    var symbolSize: CGFloat {
        switch self {
        case .general: 13
        case .devices, .developer: 11
        case .help, .transfers: 12
        }
    }

    var icon: some View {
        Image(systemName: symbol)
            .font(.system(size: symbolSize, weight: .semibold))
            .foregroundStyle(.white)
            .frame(width: 20, height: 20)
            .background(LinearGradient(colors: [tint.opacity(0.73), tint], startPoint: .top, endPoint: .bottom),
                        in: RoundedRectangle(cornerRadius: 5))
            .overlay(RoundedRectangle(cornerRadius: 5).strokeBorder(.black.opacity(0.08)))
            .shadow(color: .black.opacity(0.13), radius: 1, y: 1)
            .accessibilityHidden(true)
    }
}

private extension SettingsSection {
    var title: String { L(labels.en, labels.zh) }
}

private extension View {
    @ViewBuilder func settingsButtonShape() -> some View {
        if #available(macOS 14, *) { buttonBorderShape(.capsule) }
        else { self }
    }
}

func settingSwitch(_ title: String, isOn: Binding<Bool>) -> some View {
    Toggle(isOn: isOn) {
        Text(title).font(.body).frame(maxWidth: .infinity, alignment: .leading)
    }.toggleStyle(.switch).controlSize(.small)
}

struct SettingsView: View {
    @ObservedObject var model: AppModel
    @FocusState private var focusedPane: SettingsPane?
    @FocusState private var searching: Bool
    @AppStorage("developerMode") private var developerMode = false
    @State private var query = ""
    @State private var target: SettingsSection?
    @State private var editingSharingName = false
    @State private var managingTrustedDevices = false
    @State private var managingHiddenDevices = false
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast

    static let minimumSize = NSSize(width: 660, height: 396)
    static var windowSize: NSSize {
        let screen = NSScreen.main?.visibleFrame
        return NSSize(width: min(752, (screen?.width ?? 792) - 40),
                      height: min(592, (screen?.height ?? 652) - 60))
    }

    private var results: [SettingsSection] {
        SettingsSection.matches(query, updatesAvailable: model.updates.isAvailable)
    }
    private var filtering: Bool { !query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
    private var selection: Color { .primary.opacity(contrast == .increased ? 0.2 : (scheme == .dark ? 0.11 : 0.065)) }

    static func makeWindow(model: AppModel) -> NSWindow {
        let host = NSHostingController(rootView: SettingsView(model: model))
        if #available(macOS 13, *) { host.sizingOptions = [] }
        let window = NSWindow(contentViewController: host)
        window.styleMask = [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView]
        window.toolbarStyle = .unified
        window.titlebarSeparatorStyle = .none
        window.titlebarAppearsTransparent = true
        window.title = model.settingsPane.title
        window.setAccessibilityTitle(L("\(applicationDisplayName) Settings", "\(applicationDisplayName) 设置"))
        window.isReleasedWhenClosed = false
        window.contentMinSize = minimumSize
        window.setContentSize(windowSize)
        return window
    }

    private var navigation: AnyView {
        if #available(macOS 14, *) {
            return AnyView(NavigationSplitView(columnVisibility: .constant(.all)) {
                sidebar
                    .navigationSplitViewColumnWidth(210)
                    .toolbar(removing: .sidebarToggle)
            } detail: {
                page.toolbarBackground(.hidden, for: .windowToolbar)
            })
        }
        return AnyView(NavigationView {
            sidebar
            page
        })
    }

    var body: some View {
        navigation
            .task(id: model.settingsSearchRequest) {
                if model.settingsSearchRequest > 0 { searching = true }
            }
            .sheet(isPresented: $editingSharingName) { SharingNameView(model: model) }
            .sheet(isPresented: $managingTrustedDevices) { TrustedDevicesView(model: model) }
            .sheet(isPresented: $managingHiddenDevices) { HiddenDevicesView(model: model) }
            .sheet(isPresented: $model.showingDiagnostics) { DiagnosticsView(model: model) }
    }

    private var page: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let request = model.transfers.first(where: { $0.state == "request" }) {
                incomingRequest(request)
                Divider()
            }
            detail
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .toolbar {
            ToolbarItemGroup(placement: .navigation) {
                history(true)
                history(false)
            }
        }
    }

    private var detail: some View {
        ScrollViewReader { reader in
            ScrollView {
                VStack(alignment: .leading, spacing: model.settingsPane == .general ? 18 : 24) {
                    switch model.settingsPane {
                    case .general: general
                    case .transfers: transfers
                    case .devices: devices
                    case .help: help
                    case .developer: developer
                    }
                }
                .frame(maxWidth: 660, alignment: .leading)
                .frame(maxWidth: .infinity)
                .padding(.horizontal, 20).padding(.top, 10).padding(.bottom, 24)
            }
            .settingsButtonShape()
            .id(model.settingsPane)
            .task(id: target) {
                guard let target else { return }
                await Task.yield()
                guard !Task.isCancelled else { return }
                reader.scrollTo(target, anchor: .center)
                try? await Task.sleep(nanoseconds: 1_750_000_000)
                if !Task.isCancelled { self.target = nil }
            }
        }
    }

    private func navigate(_ pane: SettingsPane, section: SettingsSection? = nil) {
        searching = false
        query = ""
        model.settingsPane = pane
        target = section
    }

    private func history(_ back: Bool) -> some View {
        let label = back ? L("Back", "后退") : L("Forward", "前进")
        return Button {
            searching = false
            query = ""
            target = nil
            if back { model.settingsNavigation.back() } else { model.settingsNavigation.forward() }
        } label: {
            Image(systemName: back ? "chevron.backward" : "chevron.forward")
                .accessibilityLabel(label)
        }
        .keyboardShortcut(back ? "[" : "]", modifiers: .command)
        .disabled(back ? !model.settingsNavigation.canGoBack : !model.settingsNavigation.canGoForward)
    }

    private var searchField: some View {
        let label = L("Search Settings", "搜索设置")
        return HStack(spacing: 6) {
            Image(systemName: "magnifyingglass").font(.body.weight(.medium)).foregroundStyle(.secondary)
                .accessibilityHidden(true)
            TextField(label, text: $query)
                .textFieldStyle(.plain)
                .focused($searching)
                .accessibilityLabel(label)
                .onSubmit { if let hit = results.first { navigate(hit.pane, section: hit) } }
                .onExitCommand { query = ""; searching = false }
            if !query.isEmpty {
                Button { query = ""; searching = true } label: {
                    Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary)
                }
                .buttonStyle(.plain)
                .accessibilityLabel(L("Clear Search", "清除搜索"))
            }
        }
        .padding(.horizontal, 10).frame(height: 28)
        .background(selection, in: Capsule())
        .overlay(Capsule().strokeBorder(searching ? Color.accentColor : .clear, lineWidth: 2))
    }

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 0) {
            searchField.padding(.top, 10).padding(.bottom, 12)
            ScrollView {
                if filtering {
                    searchResults
                } else {
                    appStatus
                    categories
                }
            }
        }
        .padding(.horizontal, 10)
        .frame(minWidth: 210, idealWidth: 210, maxWidth: 210)
    }

    private var appStatus: some View {
        HStack(spacing: 8) {
            Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 34, height: 34)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text(applicationDisplayName).fontWeight(.medium)
                Text(model.engineReady ? L("Running", "运行中") : L("Not ready", "未就绪"))
                    .font(.caption).foregroundStyle(.secondary)
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 7).padding(.vertical, 6).padding(.bottom, 11)
    }

    private var categories: some View {
        VStack(spacing: 3) {
            ForEach(SettingsPane.allCases, id: \.self) { pane in
                let selected = model.settingsPane == pane
                Button { navigate(pane) } label: {
                    HStack(spacing: 8) {
                        pane.icon
                        Text(pane.title).fontWeight(selected ? .semibold : .regular)
                    }
                    .foregroundStyle(.primary)
                    .padding(.horizontal, 10)
                    .frame(maxWidth: .infinity, minHeight: 32, alignment: .leading)
                    .background(selected ? selection : .clear, in: RoundedRectangle(cornerRadius: 8))
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .focused($focusedPane, equals: pane)
                .accessibilityAddTraits(selected ? .isSelected : [])
                .padding(.top, pane == .help ? 12 : 0)
            }
        }
        .onMoveCommand { direction in
            let panes = SettingsPane.allCases
            guard direction == .up || direction == .down,
                  let index = panes.firstIndex(of: focusedPane ?? model.settingsPane) else { return }
            let next = index + (direction == .up ? -1 : 1)
            guard panes.indices.contains(next) else { return }
            navigate(panes[next])
            focusedPane = panes[next]
        }
    }

    private var searchResults: some View {
        VStack(alignment: .leading, spacing: 4) {
            if results.isEmpty {
                hint(L("No matching settings", "未找到匹配的设置")).padding(9)
            }
            ForEach(results, id: \.self) { hit in
                Button { navigate(hit.pane, section: hit) } label: {
                    HStack(spacing: 8) {
                        hit.pane.icon
                        VStack(alignment: .leading, spacing: 2) {
                            Text(hit.title).fixedSize(horizontal: false, vertical: true)
                            Text(hit.pane.title).font(.caption).foregroundStyle(.secondary)
                        }
                    }
                    .padding(.horizontal, 9).padding(.vertical, 6)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .contentShape(Rectangle())
                }.buttonStyle(.plain)
            }
        }.frame(maxWidth: .infinity, alignment: .leading)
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

    private func group<Content: View>(_ section: SettingsSection, heading: Bool = true,
                                      @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 9) {
            if heading {
                Text(section.title).font(.headline).padding(.horizontal, 10)
                    .accessibilityAddTraits(.isHeader)
            }
            VStack(alignment: .leading, spacing: 9, content: content)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 11).padding(.vertical, 10)
                .background(Color.primary.opacity(scheme == .dark ? 0.065 : 0.045),
                            in: RoundedRectangle(cornerRadius: 12))
                .overlay {
                    RoundedRectangle(cornerRadius: 12)
                        .strokeBorder(target == section ? Color.accentColor :
                                      .primary.opacity(contrast == .increased ? 0.32 : 0),
                                      lineWidth: target == section ? 2 : 1)
                }
        }
        .id(section)
    }

    private func hint(_ text: String) -> some View {
        Text(text).font(.callout).foregroundStyle(.secondary)
            .fixedSize(horizontal: false, vertical: true)
    }

    @ViewBuilder private var general: some View {
        if model.updates.isAvailable {
            group(.updates, heading: false) {
                UpdateSettingsView(updates: model.updates, busy: model.busy)
            }
        }
        group(.finder, heading: false) {
            FinderSharingSettings(status: model.finderSharingStatus, openSettings: model.openFinderSharingSettings)
        }
        group(.startup) {
            HStack {
                Text(L("Language", "语言"))
                Spacer()
                Picker(L("Language", "语言"), selection: Binding(get: { model.language }, set: { model.changeLanguage($0) })) {
                    Text(L("System Default", "跟随系统")).tag("system")
                    Text("English").tag("en")
                    Text("简体中文").tag("zh")
                }.labelsHidden().fixedSize()
            }
            Divider()
            if #available(macOS 13, *) {
                settingSwitch(L("Open at Login", "登录时启动"), isOn: Binding(get: { model.startAtLogin }, set: { model.changeLogin($0) }))
            } else {
                hint(L("To open anDrop at login, add it in System Preferences → Users & Groups → Login Items.",
                       "如需登录时启动，请在「系统偏好设置 → 用户与群组 → 登录项」中点击「+」添加 anDrop。"))
            }
        }
        group(.notifications) {
            HStack {
                Text(L("Allow Notifications", "允许通知"))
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
                get: { model.showProgressNotifications }, set: { model.changeProgressNotifications($0) }
            ))
            hint(model.showProgressNotifications
                 ? L("Choose Persistent in macOS Notification Settings to keep progress on screen.",
                     "在系统通知设置中将提醒样式设为“持续”，即可让进度保留在屏幕上。")
                 : L("Only requests and results appear in notifications. Check progress in anDrop.",
                     "仅通知接收请求和结果。你仍可在 anDrop 中查看进度。"))
        }
    }

    @ViewBuilder private var transfers: some View {
        group(.requests) {
            HStack {
                Text(L("Allow Requests From", "接收范围"))
                Spacer()
                Picker(L("Allow Requests From", "接收范围"), selection: Binding(get: { model.trustedOnly }, set: { model.changeTrustedOnly($0) })) {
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
                get: { model.autoAcceptTrusted }, set: { model.changeAutoAcceptTrusted($0) }
            ))
        }
        group(.destination) {
            HStack {
                Label(model.destination, systemImage: "folder.fill")
                    .lineLimit(1).truncationMode(.middle).help(model.destination)
                Spacer()
                Button(L("Change…", "更改…"), action: model.chooseDestination).disabled(model.busy)
            }
            hint(L("Existing files are never overwritten.", "同名文件不会被覆盖。"))
        }
        group(.photos) { photos }
        group(.history, heading: false) {
            HStack {
                hint(L("Clearing history keeps your files.", "清除记录会保留已接收的文件。"))
                Spacer()
                Button(L("Clear Transfer History", "清除传输记录"), action: model.clearHistory)
            }
        }
    }

    @ViewBuilder private var photos: some View {
        settingSwitch(L("Automatically import pictures and videos to Photos", "自动将照片和视频导入“照片”"), isOn: Binding(
            get: { model.autoImportToPhotos }, set: { model.changeAutoImportToPhotos($0) }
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
        group(.name, heading: false) {
            HStack(spacing: 8) {
                Text(SettingsSection.name.title).font(.headline)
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
        group(.trusted, heading: false) {
            let peers = model.trustedDevices.map(\.peer)
            let visiblePeers = peers.prefix(10)
            HStack {
                Text(SettingsSection.trusted.title).font(.headline)
                Text("\(peers.count)").foregroundStyle(.secondary)
                Spacer()
                Button(L("Manage…", "管理…")) { managingTrustedDevices = true }
                    .accessibilityLabel(L("Manage Trusted Devices", "管理受信任的设备"))
            }
            if peers.isEmpty {
                hint(L("To add a device, first receive a file from it in Everyone mode.", "请先在“所有人”模式下接收一次文件，再添加该设备。"))
            } else {
                ForEach(visiblePeers) { peer in
                    Divider()
                    HStack(spacing: 8) {
                        RecipientAvatar(peer: peer).scaleEffect(0.5).frame(width: 36, height: 36)
                        Text(model.peerTitle(peer)).lineLimit(2)
                            .help(model.peerTitle(peer))
                        if peer.isAmbiguous(among: peers, aliases: model.peerAliases, chinese: appLanguage() == "zh") {
                            Text(peer.distinguishingCode(among: peers))
                                .font(.caption.monospaced()).foregroundStyle(.secondary)
                        }
                    }
                }
                if peers.count > visiblePeers.count {
                    Button(L("View all \(peers.count) devices", "查看全部 \(peers.count) 台设备")) {
                        managingTrustedDevices = true
                    }.buttonStyle(.link)
                }
            }
        }
        group(.hidden, heading: false) {
            HStack {
                Text(SettingsSection.hidden.title).font(.headline)
                Text("\(model.hiddenDevices.devices.count)").foregroundStyle(.secondary)
                Spacer()
                Button(L("Manage…", "管理…")) { managingHiddenDevices = true }
                    .accessibilityLabel(L("Manage Hidden Devices", "管理已隐藏的设备"))
            }
            hint(L("Hiding a device removes it from the recipient list. Your receiving rules stay the same.",
                   "隐藏设备后，它不会出现在发送候选列表中。接收规则保持不变。"))
        }
    }

    private var developer: some View {
        group(.developerMode, heading: false) {
            Toggle(isOn: Binding(get: { developerMode }, set: { enabled in
                if !enabled {
                    model.enableCombinedDiagnostics(false)
                    model.clearDeveloperTrace()
                    model.developerTrace.includeLocal = false
                }
                developerMode = enabled
            })) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(SettingsSection.developerMode.title)
                    hint(L("Show build details, transfer status and diagnostic tools.",
                           "显示构建信息、传输状态和诊断工具。"))
                }.frame(maxWidth: .infinity, alignment: .leading)
            }.toggleStyle(.switch).controlSize(.small)
            if developerMode {
                Divider()
                Toggle(isOn: Binding(get: { model.combinedDiagnostics }, set: { model.enableCombinedDiagnostics($0) })) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(L("Enable All Diagnostics", "一键开启全部诊断"))
                        hint(L("Starts a new recording. Reports include nearby device names and Bluetooth UUIDs, stages, system details and failure logs in one attachment.",
                               "开始新记录。反馈附件会包含附近设备名称、蓝牙 UUID、传输阶段、系统环境和失败前后的日志。"))
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }.toggleStyle(.switch).controlSize(.small)
                if model.combinedDiagnostics {
                    Button(L("Preview Report & Email…", "预览报告并反馈…")) { model.showDiagnostics() }
                }
                Divider()
                DeveloperTraceView(model: model, trace: model.developerTrace)
                Divider()
                if let build = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String {
                    statusRow(L("Build", "构建版本"), applicationDisplayVersion + " (" + build + ")")
                }
                statusRow(L("Transfer engine", "传输引擎"),
                          model.engineReady ? L("Running", "运行中") : L("Not ready", "未就绪"))
                statusRow(L("Active transfers", "进行中的传输"), String(model.transfers.filter { $0.active }.count))
                statusRow(L("Failed transfers in history", "历史记录中的失败次数"),
                          String(model.transfers.filter { $0.state == "failed" }.count))
                Divider()
                if !model.combinedDiagnostics {
                    Button(L("Diagnostics & Bug Report…", "诊断与问题反馈…")) { model.showDiagnostics() }
                }
            }
        }
    }

    private func statusRow(_ label: String, _ value: String) -> some View {
        HStack {
            Text(label)
            Spacer()
            Text(value).foregroundStyle(.secondary).monospacedDigit()
        }.accessibilityElement(children: .combine)
    }

    @ViewBuilder private var help: some View {
        group(.compatibility) {
            let table = L("compatibility.en.md", "compatibility.md")
            Link(destination: URL(string: "https://github.com/TakeruF/androp/blob/main/docs/\(table)")!) {
                Label(L("View Device Compatibility", "查看设备兼容表"), systemImage: "list.bullet.rectangle")
            }
            hint(L("Connect both devices to the same Wi-Fi.", "请将两台设备连接到同一 Wi-Fi。"))
            Divider()
            Link(destination: URL(string: "https://docs.qq.com/form/page/DR2VPakpsTG1uUXFa")!) {
                Label(L("Compatibility Survey (Chinese)", "参与兼容性调查"), systemImage: "square.and.pencil")
            }
        }
        group(.support) {
            HStack {
                hint(L("Preview the log before reporting a problem.", "提交问题前可先预览诊断日志。"))
                Spacer()
                Button(L("Diagnostics & Bug Report…", "诊断与问题反馈…")) { model.showDiagnostics() }
            }
        }
        group(.version) {
            HStack(spacing: 10) {
                Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 44, height: 44)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 3) {
                    Text(applicationDisplayName).font(.headline)
                    Text(L("Version \(applicationDisplayVersion)", "版本 \(applicationDisplayVersion)"))
                        .font(.callout).foregroundStyle(.secondary)
                }
            }
            Divider()
            HStack(spacing: 16) {
                Link(L("Privacy Policy", "隐私政策"), destination: URL(string: "https://takeruf.com/\(appLanguage() == "zh" ? "zh" : "en")/projects/androp/privacy")!)
                Link(L("License (GPL-3.0)", "许可证（GPL-3.0）"), destination: URL(string: "https://github.com/TakeruF/androp/blob/main/LICENSE")!)
                Link(L("GitHub Repository", "GitHub 仓库"), destination: URL(string: "https://github.com/TakeruF/androp")!)
            }.font(.callout)
        }
    }
}

private struct DeveloperTraceView: View {
    let model: AppModel
    @ObservedObject var trace: DeveloperTrace
    @State private var saveError = false

    private func export() {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = "anDrop-Trace.txt"
        let report = trace.report
        panel.begin { result in
            guard result == .OK, let url = panel.url else { return }
            do { try report.write(to: url, atomically: true, encoding: .utf8) }
            catch { saveError = true }
        }
    }

    var body: some View {
        let recording = trace.session != nil
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(L("Discovery & Transfer Log", "发现与传输日志")).font(.headline)
                Spacer()
                if recording {
                    Label(L("Recording", "记录中"), systemImage: "record.circle").foregroundStyle(.red)
                }
                Button(recording ? L("Stop", "停止记录") : L("Start Recording", "开始记录")) {
                    if recording { model.stopDeveloperTrace() } else { model.startDeveloperTrace() }
                }
            }
            if model.combinedDiagnostics {
                Text(L("Shows the latest 500 events. Up to 10,000 events go into the report. Recording stops at the limit, after 10 minutes or when Settings closes.",
                       "显示最近 500 条，报告包含本次全部记录。满 1 万条、10 分钟后或关闭设置时停止。"))
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            } else {
                Text(L("Tracks Bluetooth, LAN and transfers. Open the recipient picker for nearby devices. Recording stops after 10 minutes or when Settings closes. Only the last 500 events are kept.",
                   "记录蓝牙、局域网和传输事件。打开接收设备选择窗口可查看附近设备。10 分钟后或关闭设置时自动停止，仅保留最近 500 条记录。"))
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                Toggle(L("Show device names and Bluetooth UUIDs locally", "在本机显示设备名称和蓝牙 UUID"),
                       isOn: $trace.includeLocal)
                    .toggleStyle(.checkbox).disabled(recording)
            }
            if !trace.entries.isEmpty {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 7) {
                        ForEach(trace.entries.reversed()) { item in
                            VStack(alignment: .leading, spacing: 2) {
                                Text(verbatim: item.line)
                                if trace.includeLocal, let label = item.local {
                                    Text(verbatim: label).foregroundStyle(.secondary)
                                }
                            }
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading).padding(8)
                }
                .font(.system(.caption, design: .monospaced)).textSelection(.enabled)
                .frame(height: 164)
                .background(Color(nsColor: .textBackgroundColor), in: RoundedRectangle(cornerRadius: 7))
                HStack {
                    Button(L("Clear", "清除"), action: model.clearDeveloperTrace)
                    Spacer()
                    Button(L("Export Redacted Log…", "导出脱敏日志…"), action: export)
                }
                Text(L("The redacted text export omits names, device IDs and payloads.",
                       "单独导出的脱敏文本不含名称、设备标识和原始通信内容。"))
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
        }
        .alert(L("Could not save the log.", "无法保存日志。"), isPresented: $saveError) {
            Button(L("OK", "好"), role: .cancel) {}
        }
    }
}

private struct FinderSharingSettings: View {
    let status: FinderSharing.Status
    let openSettings: () -> Void

    private static let finderIcon = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.apple.finder")
        .map { NSWorkspace.shared.icon(forFile: $0.path) }

    var body: some View {
        HStack(spacing: 10) {
            if let icon = Self.finderIcon {
                Image(nsImage: icon).resizable().frame(width: 38, height: 38)
                    .accessibilityHidden(true)
            }
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text(SettingsSection.finder.title).font(.headline)
                    if status == .ready {
                        Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
                            .accessibilityLabel(L("On", "已开启"))
                    }
                }
                Text(instructions).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
            if status != .missing {
                Button(status == .ready ? L("Manage…", "管理…") : L("Set Up…", "设置…"), action: openSettings)
                    .fixedSize()
            }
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
