// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import AppKit
import SwiftUI

/// Use the original artwork rather than scaling an icon picked by Launch Services.
@MainActor
struct AppArtwork: View {
    let size: CGFloat
    @Environment(\.displayScale) private var scale

    private static let original: CGImage? = {
        guard let url = Bundle.main.url(forResource: "AppIcon", withExtension: "icns"),
              let image = NSImage(contentsOf: url) else { return nil }
        return image.representations.compactMap { $0 as? NSBitmapImageRep }
            .max { $0.pixelsWide < $1.pixelsWide }?.cgImage
    }()
    private static var cache: [Int: CGImage] = [:]

    static func artwork(pixels: Int) -> CGImage? {
        if let cached = cache[pixels] { return cached }
        guard let original, let context = CGContext(data: nil, width: pixels, height: pixels,
            bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
        context.interpolationQuality = .high
        context.draw(original, in: CGRect(x: 0, y: 0, width: pixels, height: pixels))
        let result = context.makeImage()
        cache[pixels] = result
        return result
    }

    var body: some View {
        Group {
            if let image = Self.artwork(pixels: Int((size * scale).rounded())) {
                Image(decorative: image, scale: scale).resizable().interpolation(.high)
            } else {
                Image(nsImage: NSApp.applicationIconImage).resizable().interpolation(.high)
            }
        }.frame(width: size, height: size)
    }
}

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
    @State private var topFadeHeight: CGFloat = 0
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
        SettingsSection.matches(query, updatesAvailable: model.updates.isAvailable,
                                xiaomiAvailable: XiaomiSharing.unifiedAvailable, vivoSuiteAvailable: model.vivoSuiteState != .absent)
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
                .onGeometryChange(for: CGFloat.self) { proxy in
                    // Measure the first row before padding, so the resting card stays opaque.
                    min(20, max(0, -proxy.frame(in: .named("settingsDetail")).minY))
                } action: { topFadeHeight = $0 }
                .padding(.horizontal, 20).padding(.top, 10).padding(.bottom, 24)
            }
            .coordinateSpace(name: "settingsDetail")
            .mask {
                VStack(spacing: 0) {
                    LinearGradient(colors: [.clear, .black], startPoint: .top, endPoint: .bottom)
                        .frame(height: topFadeHeight)
                    Color.black
                }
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
            AppArtwork(size: 34)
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
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 10) {
                Text(L("\(fileCountLabel(request.count)) from \(request.peer)", "来自 \(request.peer) 的 \(request.count) 个文件"))
                    .font(.headline).lineLimit(2).help(request.peer)
                Spacer(minLength: 0)
                Button(L("Decline", "拒绝")) { model.decide(request, accept: false) }
                Button(L("Accept", "接收")) { model.decide(request, accept: true) }
                    .buttonStyle(.borderedProminent)
            }
            if model.receiveOffers[request.id]?.files.isEmpty != false {
                Text(verbatim: request.offerSummary).lineLimit(2).font(.callout).foregroundStyle(.secondary)
            }
            if let offer = model.receiveOffers[request.id] {
                ReceiveOfferView(offer: offer)
            }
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
            let highlighted = target == section || (section == .requests && target == .xiaomiAccount)
            settingsCard(highlighted: highlighted, content: content)
        }
        .id(section)
    }

    private func settingsCard<Content: View>(highlighted: Bool = false,
                                              @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 9, content: content)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 11).padding(.vertical, 10)
            .background(Color.primary.opacity(scheme == .dark ? 0.065 : 0.045),
                        in: RoundedRectangle(cornerRadius: 12))
            .overlay {
                RoundedRectangle(cornerRadius: 12)
                    .strokeBorder(highlighted ? Color.accentColor :
                                  .primary.opacity(contrast == .increased ? 0.32 : 0),
                                  lineWidth: highlighted ? 2 : 1)
            }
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
                Button(L("Notification Settings", "通知设置")) {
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
                 ? L("Other devices may see this Mac, but only trusted devices can send files.",
                     "只有受信任的设备可以发送文件。其他设备仍可能看到这台 Mac。")
                 : L("Anyone can send a request. Guest transfers always need approval.",
                     "任何人都可以发送请求。接收访客发来的文件时，每次都需确认。"))
            Divider()
            settingSwitch(SettingsSection.autoAcceptTitle, isOn: Binding(
                get: { model.autoAcceptTrusted }, set: { model.changeAutoAcceptTrusted($0) }
            ))
            if XiaomiSharing.unifiedAvailable {
                Divider()
                VStack(alignment: .leading, spacing: 10) {
                    XiaomiAccountRow(sharing: model.xiaomi, destination: model.destination, busy: model.busy)
                    MiLicenseLinks()
                    if model.xiaomiPolicyFailed {
                        hint(L("Xiaomi receiving is paused. Couldn’t save the receive settings.",
                               "无法保存接收设置，小米同账号接收已暂停。"))
                    }
                    if model.xiaomiDeliveryFailed {
                        hint(L("Some Xiaomi files couldn’t be saved. They’re still on this Mac. Check the save folder and try again.",
                               "部分小米文件未能保存，已暂存于这台 Mac。请检查保存位置后重试。"))
                        HStack {
                            Button(L("Retry Saving", "重试保存"), action: model.collectXiaomiFiles).disabled(model.busy)
                            Button(L("Show Pending Files", "查看暂存文件"), action: model.showXiaomiPendingFiles)
                        }
                    }
                }.id(SettingsSection.xiaomiAccount)
            }
            if model.vivoSuiteState != .absent {
                Divider()
                VivoSuiteRow(model: model).id(SettingsSection.vivoSuite)
            }
        }
        group(.destination) {
            HStack {
                Label(model.destination, systemImage: "folder.fill")
                    .lineLimit(1).truncationMode(.middle).help(model.destination)
                Spacer()
                Button(L("Change", "更改"), action: model.chooseDestination).disabled(model.busy)
            }
            hint(L("Existing files are never overwritten.", "同名文件不会被覆盖。"))
        }
        group(.photos) { photos }
        group(.history, heading: false) {
            HStack {
                hint(L("Clearing history keeps your files.", "清除记录不会删除已接收的文件。"))
                Spacer()
                Button(L("Clear Transfer History", "清除传输记录"), action: model.clearHistory)
            }
        }
    }

    @ViewBuilder private var photos: some View {
        settingSwitch(L("Automatically import pictures and videos to Photos", "自动将照片和视频导入「照片」"), isOn: Binding(
            get: { model.autoImportToPhotos }, set: { model.changeAutoImportToPhotos($0) }
        )).disabled(model.authorizingPhotosImport)
        hint(L("Requires permission to add to Photos. After import, pictures, videos and Live Photos are removed from the save folder. Other files and unsuccessful imports stay there.",
               "请允许 anDrop 向图库添加照片和视频。导入成功后，照片、实况照片和视频会从接收文件夹中移除。其他文件和导入失败的项目会保留。"))
        if model.authorizingPhotosImport {
            ProgressView(L("Requesting Photos permission…", "正在请求图库访问权限…")).controlSize(.small)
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
            hint(L("Stopping lets the current item finish.", "当前项目导入完成后将停止。"))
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
                Button(L("Manage", "管理")) { managingTrustedDevices = true }
                    .accessibilityLabel(L("Manage Trusted Devices", "管理受信任的设备"))
            }
            if peers.isEmpty {
                hint(L("To add a device, first receive a file from it in Everyone mode.", "将接收范围设为「所有人」，收到对方发来的文件后即可添加该设备。"))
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
                Button(L("Manage", "管理")) { managingHiddenDevices = true }
                    .accessibilityLabel(L("Manage Hidden Devices", "管理已隐藏的设备"))
            }
            hint(L("Hiding a device removes it from the recipient list. Your receiving rules stay the same.",
                   "隐藏设备后，它不会出现在发送候选列表中。接收规则保持不变。"))
        }
    }

    @ViewBuilder private var developer: some View {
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
                        hint(L("Includes nearby device names, Bluetooth UUIDs, IP addresses and file names.",
                               "包含附近设备名称、蓝牙 UUID、IP 地址和文件名。"))
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }.toggleStyle(.switch).controlSize(.small)
                if model.combinedDiagnostics {
                    Divider()
                    ConnectionLabView(model: model, trace: model.developerTrace)
                }
            }
        }
        if developerMode {
            settingsCard {
                DeveloperTraceView(model: model, trace: model.developerTrace)
                Divider()
                VivoDiagnosticsView(model: model, trace: model.developerTrace)
            }
            settingsCard {
                if let build = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String {
                    statusRow(L("Build", "构建版本"), applicationDisplayVersion + " (" + build + ")")
                }
                statusRow(L("Transfer engine", "传输引擎"),
                          model.engineReady ? L("Running", "运行中") : L("Not ready", "未就绪"))
                statusRow(L("Active transfers", "进行中的传输"), String(model.transfers.filter { $0.active }.count))
                statusRow(L("Failed transfers in history", "历史记录中的失败次数"),
                          String(model.transfers.filter { $0.state == "failed" }.count))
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
                Button(L("Diagnostics & Bug Report", "诊断与问题反馈")) { model.showDiagnostics() }
            }
        }
        group(.version) {
            HStack(spacing: 10) {
                AppArtwork(size: 44)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 3) {
                    Text(applicationDisplayName).font(.headline)
                    Text(L("Version \(applicationDisplayVersion)", "版本 \(applicationDisplayVersion)"))
                        .font(.callout).foregroundStyle(.secondary)
                }
            }
            Text("© 2026 anDrop contributors\n" + LicenseInfo.licenses)
                .font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
            Divider()
            HStack(spacing: 16) {
                Link(L("Privacy Policy", "隐私政策"), destination: URL(string: "https://takeruf.com/\(appLanguage() == "zh" ? "zh" : "en")/projects/androp/privacy")!)
                Button(L("Licenses…", "许可证…"), action: LicenseInfo.showLicenses).buttonStyle(.link)
                Button(L("Source Code…", "源代码…"), action: LicenseInfo.showSource).buttonStyle(.link)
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
                Text(L("Transfer Log", "传输日志")).font(.headline)
                Spacer()
                if recording {
                    ViewThatFits {
                        Label(L("Recording", "记录中"), systemImage: "record.circle")
                        Image(systemName: "record.circle").accessibilityLabel(L("Recording", "记录中"))
                    }.foregroundStyle(.red)
                }
                Button(recording ? L("Stop", "停止记录") : L("Start Recording", "开始记录")) {
                    if recording { model.stopDeveloperTrace() } else { model.startDeveloperTrace() }
                }
                Button(L("Preview Report", "预览报告")) { model.showDiagnostics() }
                    .accessibilityLabel(model.combinedDiagnostics ? L("Preview Report & Email", "预览报告并反馈")
                                                                 : L("Diagnostics & Bug Report", "诊断与问题反馈"))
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
                    Button(L("Export Redacted Log", "导出脱敏日志"), action: export)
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
                Button(status == .ready ? L("Manage", "管理") : L("Set Up", "设置"), action: openSettings)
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

extension DiagnosticsStore.Event {
    // The phone's final acknowledgement on receive follows a validated
    // archive. Its absence is advisory. The send path requires a receipt.
    var vivoAdvisoryReceipt: Bool {
        direction == "receive" && phase == "vivo_receipt" &&
            ["vivo_closed", "vivo_timeout", "vivo_failed", "vivo_invalid", "vivo_other"].contains(code ?? "")
    }

    var vivoStageTitle: String? {
        guard event == "diagnostic", let phase, let code else { return nil }
        let step: String
        switch phase {
        case "vivo_selection": step = L("Recipient selection", "选择接收设备")
        case "vivo_local_route": step = L("Network connection", "局域网连接")
        case "vivo_connect": step = L("PC connection", "连接电脑")
        case "vivo_websocket": step = L("Control channel", "控制通道")
        case "vivo_version": step = L("Version check", "协议版本检查")
        case "vivo_approval": step = direction == "send" ? L("Phone approval", "手机确认") : L("Mac approval", "Mac 确认")
        case "vivo_auth": step = L("Authentication", "身份验证")
        case "vivo_capability": step = L("Compatibility check", "兼容性检查")
        case "vivo_prepare": step = L("File preparation", "准备文件")
        case "vivo_file_offer": step = L("File details", "文件信息")
        case "vivo_upload": step = L("Upload", "上传文件")
        case "vivo_http_download": step = L("Download request", "请求下载")
        case "vivo_archive": step = L("Download and verification", "下载并校验")
        case "vivo_receipt": step = L("Receipt", "传输回执")
        case "vivo_save": step = L("Save on Mac", "保存到 Mac")
        default: return nil
        }
        if vivoAdvisoryReceipt {
            return L("Files verified · No valid final reply", "文件已校验，未收到有效的最终回复")
        }
        let result: String
        switch code {
        case "vivo_start": result = L("In progress", "进行中")
        case "vivo_ok": result = L("Done", "完成")
        case "vivo_cancelled": result = L("Cancelled", "已取消")
        case "vivo_declined": result = L("Declined", "已拒绝")
        case "vivo_phone_busy", "vivo_phone_cloud_busy": result = L("Phone busy", "手机正忙")
        case "vivo_busy": result = L("Busy", "设备正忙")
        case "vivo_expired", "vivo_unconfirmed": result = L("Select the device again", "请重新选择设备")
        case "vivo_timeout": result = L("Timed out", "已超时")
        case "vivo_missing": result = L("Route unavailable", "网络不可用")
        case "vivo_peer_error": result = L("Phone returned an error", "手机返回错误")
        case "vivo_peer_mismatch": result = L("Device mismatch", "设备不匹配")
        case "vivo_phone_auth_failed": result = L("Phone authentication failed", "手机验证失败")
        case "vivo_cap_invalid": result = L("Invalid capability reply", "设备能力回复无效")
        case "vivo_cap_conflict": result = L("Conflicting capability fields", "设备能力信息不一致")
        case "vivo_cap_srp_missing": result = L("Missing SRP flag", "缺少 SRP 标记")
        case "vivo_cap_srp_disabled": result = L("SRP disabled", "未启用 SRP")
        case "vivo_cap_srp_type": result = L("Invalid SRP flag format", "SRP 标记格式异常")
        case "vivo_cap_version_missing": result = L("Missing protocol version", "缺少协议版本")
        case "vivo_cap_version_invalid": result = L("Invalid protocol version", "协议版本无效")
        case "vivo_cap_version_old": result = L("Protocol version too old", "协议版本过低")
        case "vivo_cap_version_int": result = L("Version ≥ 2501 (number)", "版本 ≥ 2501（数字）")
        case "vivo_cap_version_text": result = L("Version ≥ 2501 (text)", "版本 ≥ 2501（文本）")
        case "vivo_failed": result = L("Failed", "失败")
        default: return nil
        }
        return step + " · " + result
    }
}

private struct XiaomiAccountRow: View {
    @ObservedObject var sharing: XiaomiSharing
    let destination: String
    let busy: Bool
    @State private var confirmingUnlink = false

    private var blocked: Bool { busy || sharing.busy }
    private var needsUnlink: Bool {
        sharing.unifiedSignedIn || ["broken", "registrationFailed"].contains(sharing.phase)
    }

    private var subtitle: String {
        if sharing.restoringUnifiedAccount { return L("Checking sign-in…", "正在检查登录状态…") }
        if sharing.switching { return L("Please wait…", "请稍候…") }
        if sharing.receiving { return L("Receiving files…", "正在接收文件…") }
        if sharing.enrolling { return sharing.status }
        if sharing.unifiedSignedIn {
            return L("Xiaomi Share accepts files only from devices on this account.",
                     "小米互传仅接收同账号设备发来的文件。")
        }
        return L("Scan once after this update to stay signed in on this Mac.",
                 "更新后需重新扫码一次，之后会保持登录。")
    }

    private var issue: String? {
        if sharing.switching || sharing.enrolling { return nil }
        if !sharing.switchError.isEmpty { return sharing.switchError }
        switch sharing.phase {
        case "expired": return L("The QR code expired. Scan a new code.", "二维码已过期，请重新扫码。")
        case "failed", "wrongAccount", "switchFailed", "registrationFailed", "broken":
            return sharing.status
        case "" where !sharing.status.isEmpty && sharing.status != XiaomiProblem.signIn.message:
            return sharing.status
        default: return nil
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 10) {
                if let logo = BrandLogos.xiaomiAccount {
                    Image(nsImage: logo).resizable().interpolation(.high).scaledToFit()
                        .frame(width: 31, height: 31)
                        .clipShape(RoundedRectangle(cornerRadius: 7, style: .circular))
                        .frame(width: 38, height: 38).accessibilityHidden(true)
                }
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 6) {
                        Text(L("Xiaomi Account", "小米账号")).font(.headline)
                        if sharing.switching || sharing.phase == "start" || sharing.phase == "register" {
                            ProgressView().controlSize(.small).accessibilityHidden(true)
                        } else if sharing.unifiedSignedIn {
                            Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
                                .accessibilityLabel(L("Linked", "已关联"))
                        }
                    }
                    Text(subtitle).font(.callout).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 0)
                accountAction.fixedSize().disabled(blocked || sharing.restoringUnifiedAccount)
            }
            if let issue {
                Text(issue).font(.callout).foregroundStyle(.red)
            }
            if sharing.phase == "scan", let image = sharing.qr {
                Image(nsImage: image).interpolation(.none).resizable().scaledToFit()
                    .frame(width: 168, height: 168).padding(8).background(.white)
                    .frame(maxWidth: .infinity)
                    .accessibilityLabel(L("Xiaomi sign-in QR code", "小米账号登录二维码"))
            }
            if sharing.unifiedSignedIn, let mode = sharing.mode, let kind = sharing.certificateType {
                DisclosureGroup(L("Device Profile", "设备身份")) {
                    VStack(alignment: .leading, spacing: 5) { profile(mode, kind: kind) }
                        .padding(.top, 4)
                }
                .font(.callout)
            }
            if sharing.received > 0 {
                Button(L("Open Save Folder · \(sharing.received) received this session", "打开保存位置 · 本次已接收 \(sharing.received) 个文件")) {
                    NSWorkspace.shared.open(URL(fileURLWithPath: destination, isDirectory: true))
                }.buttonStyle(.link)
            }
        }
        .fixedSize(horizontal: false, vertical: true)
        .onAppear { sharing.refresh() }
        .onDisappear {
            if !blocked, sharing.phase == "start" || sharing.phase == "scan" { sharing.cancelScan() }
        }
        .alert(L("Unlink Xiaomi Account on this Mac?", "在这台 Mac 上解除小米账号关联？"),
               isPresented: $confirmingUnlink) {
            Button(L("Cancel", "取消"), role: .cancel) {}
            Button(L("Unlink", "解除关联"), role: .destructive) {
                guard !blocked, !sharing.enrolling, needsUnlink else { return }
                sharing.unlinkUnifiedAccount()
            }
        } message: {
            Text(L("This removes the current link and its device profiles. Received files and registrations from older versions are kept.",
                   "将移除当前关联及其设备身份。已接收的文件和旧版本的注册信息会保留。"))
        }
    }

    @ViewBuilder private var accountAction: some View {
        if sharing.enrolling {
            Button(L("Cancel", "取消"), action: sharing.cancelScan).disabled(sharing.phase == "register")
        } else if needsUnlink {
            Button(L("Unlink", "解除关联")) { confirmingUnlink = true }
        } else {
            Button(L("Link Account", "关联账号"), action: sharing.startUnifiedLogin)
                .accessibilityLabel(L("Link Xiaomi Account", "关联小米账号"))
        }
    }

    @ViewBuilder private func profile(_ mode: String, kind: Int) -> some View {
        let mac = mode == "macbook"
        let name = mac ? "MacBook" : L("Tablet", "平板")
        HStack {
            Text(L("\(name) · Certificate type \(kind)", "\(name) · 证书类型 \(kind)"))
            if !sharing.enrolling {
                Spacer(minLength: 8)
                let title = !sharing.hasMacBook ? L("Request MacBook Certificate…", "申请 MacBook 证书…") :
                    (mac ? L("Switch to Tablet", "切回平板模式") : L("Switch to MacBook", "切换到 MacBook"))
                Button(title, action: sharing.changeIdentity).disabled(blocked)
            }
        }
        if !sharing.hasMacBook {
            Text(L("A MacBook profile is optional. Scan with the same account to add one.",
                   "MacBook 身份为可选项。如需添加，请用同一账号扫码。"))
                .font(.callout).foregroundStyle(.secondary)
        }
    }
}

struct VivoSuiteButton: View {
    @ObservedObject var model: AppModel
    var body: some View {
        if let title = model.suiteAction {
            let pause = model.vivoSuiteState == .running
            Button(title) {
                if pause { model.pauseVivoSuite() } else { model.resumeVivoSuite() }
            }
                .fixedSize()
                .disabled(!model.canChangeSuite)
                .accessibilityLabel(L("vivo Office Kit", "vivo 办公套件") + " · " + title)
        } else if model.vivoSuiteState != .absent {
            ProgressView().controlSize(.small).accessibilityLabel(model.suiteDetail)
        }
    }
}

struct VivoSuiteRow: View {
    @ObservedObject var model: AppModel
    var body: some View {
        HStack(spacing: 10) {
            RoundedRectangle(cornerRadius: 7)
                .fill(Color(nsColor: BrandLogos.background(for: "vivo") ?? .systemBlue))
                .frame(width: 31, height: 31)
                .overlay {
                    if let logo = BrandLogos.image(for: "vivo") {
                        Image(nsImage: logo).renderingMode(.template).resizable().scaledToFit()
                            .frame(width: 25, height: 25).foregroundStyle(.white)
                    } else {
                        Image(systemName: "laptopcomputer").foregroundStyle(.white)
                    }
                }
                .frame(width: 38, height: 38).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 3) {
                Text(L("vivo Office Kit", "vivo 办公套件")).font(.headline)
                Text(model.suiteDetail).font(.callout).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
            VivoSuiteButton(model: model)
        }
    }
}

private struct VivoDiagnosticsView: View {
    @ObservedObject var model: AppModel
    @ObservedObject var trace: DeveloperTrace

    private var status: String {
        switch model.vivoDiagnosticState {
        case .radiosOff: return L("Turn on Bluetooth and Wi-Fi", "请开启蓝牙和 Wi-Fi")
        case .destinationUnavailable: return L("Check the download folder", "请检查接收文件夹")
        case .trustedOnly: return L("Set receiving to Everyone", "请将接收范围设为「所有人」")
        case .serviceUnavailable: return L("Transfer service unavailable", "传输服务暂不可用")
        case .busy: return L("Transfer in progress", "正在处理传输")
        case .picker: return L("Recipient picker open · Receiving paused", "正在选择接收设备，接收已暂停")
        case .candidate: return L("PC Suite recipient available", "已找到支持电脑互联的设备")
        case .request: return L("Open Transfers to review the request", "请在传输窗口查看请求")
        case .officeKit: return model.suiteDetail
        case .listenerIssue: return model.vivoListenerIssue ?? L("Check Wi-Fi", "请检查 Wi-Fi")
        case .listening: return model.vivoReceiveHint ?? L("Listening for phone searches", "正在等待手机搜索")
        case .idle: return L("Waiting for discovery to start", "正在等待启动设备发现")
        }
    }

    var body: some View {
        DisclosureGroup("vivo / iQOO") {
            VStack(alignment: .leading, spacing: 7) {
                Text(status).fontWeight(.medium)
                if let last = trace.lastVivoStage, let stage = last.vivoStageTitle {
                    let direction = last.direction == "send" ? L("Mac → Phone", "Mac → 手机") : L("Phone → Mac", "手机 → Mac")
                    Text(L("Last recorded", "最近记录") + " · " + direction + " · " + stage)
                        .textSelection(.enabled)
                }
                Text(L("Use the same trusted Wi-Fi. The temporary pairing code is sent in plain text. Start recording before testing and keep Settings open.",
                       "请连接同一可信 Wi-Fi，临时配对码以明文传输。测试前点击「开始记录」，保持设置窗口打开。"))
                Text(L("Mac → Phone · Open the PC connection screen in vivo Share. Choose the phone in anDrop and approve on the phone.",
                       "Mac → 手机 · 在「互传」中打开连接电脑页面。在 anDrop 中点选手机，再在手机上确认。"))
                Text(L("Phone → Mac · Close the recipient picker. Search for a computer in vivo Share, choose Allow Once in Transfers, select this Mac on the phone, then confirm the files on the Mac.",
                       "手机 → Mac · 关闭接收设备选择窗口，用「互传」搜索电脑。在传输窗口点「允许一次」，在手机上选择这台 Mac，再在 Mac 上确认接收文件。"))
                Text(L("The standard log includes discovery, approval, authentication, transfer and receipt. A Share-only reply cannot be used to send from the Mac.",
                       "普通日志会记录发现、确认、验证、传输和回执。仅收到 share_only 响应时，Mac 无法向该设备发送文件。"))
                    .foregroundStyle(.secondary)
            }
            .font(.callout).frame(maxWidth: .infinity, alignment: .leading).padding(.top, 6)
        }
        .fixedSize(horizontal: false, vertical: true)
    }
}

private struct ConnectionLabView: View {
    @ObservedObject var model: AppModel
    @ObservedObject var trace: DeveloperTrace
    @State private var selected: AppModel.LabPeer?
    @State private var expanded = false
    @State private var family = "honor"
    @State private var marked: DeveloperTrace.Marker?

    private var status: String {
        switch model.labStatus {
        case "ready": return L("Listening for the phone", "等待手机搜索")
        case "started", "lan_honor_search": return L("Searching…", "搜索中…")
        case "waiting", "sent": return L("Request sent · Check the phone", "已发出请求，请查看手机")
        case "declined": return L("Phone declined", "手机已拒绝")
        case "hello", "hello_extended", "hello_extra": return L("First authentication request seen · Test finished", "已识别首次认证请求，测试结束")
        case "expired": return L("Request expired · Search again", "请求已过期，请重新搜索")
        case "port_busy", "lan_honor_port_busy": return L("Port in use", "端口被占用")
        case "permission", "lan_honor_denied": return L("Check Local Network access", "请检查本地网络权限")
        case "no_reply", "no_contact", "timeout": return L("No response before timeout", "等待超时，未收到响应")
        default: return model.labStatus
        }
    }

    private func label(_ mark: DeveloperTrace.Marker) -> String {
        switch mark {
        case .phoneShare: L("Sharing on phone", "手机已发起分享")
        case .visible: L("Mac visible", "看到了 Mac")
        case .missing: L("Mac missing", "没看到 Mac")
        case .prompt: L("Prompt shown", "出现确认弹窗")
        case .accepted: L("Tapped Allow", "已点同意")
        case .rejected: L("Tapped Decline", "已点拒绝")
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            Toggle(isOn: Binding(
                get: { trace.detailed && trace.session != nil },
                set: { marked = nil; model.setDetailedRecording($0) }
            )) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(L("Record raw control data", "记录原始通信数据"))
                    Text(L("Changing this replaces the current recording.", "切换后将重新记录。"))
                        .font(.callout).foregroundStyle(.secondary)
                }.frame(maxWidth: .infinity, alignment: .leading)
            }.toggleStyle(.switch).controlSize(.small)
            if trace.detailed && trace.session != nil {
                Divider()
                DisclosureGroup(isExpanded: $expanded) {
                    VStack(alignment: .leading, spacing: 9) {
                        Picker(L("Phone brand", "手机品牌"), selection: $family) {
                            Text("HONOR").tag("honor")
                            Text(L("Other", "其他")).tag("other")
                        }.pickerStyle(.segmented).labelsHidden()
                        if family == "other" {
                            Text(L("Use the regular share menu to test Xiaomi, Huawei or OPPO devices in either direction. Keep Settings open.",
                                   "小米、华为、OPPO、一加、真我等请通过常规分享入口测试双向传输，保持设置窗口打开。"))
                        } else {
                            Text(L("Check discovery and the first authentication request only. No pairing or files.",
                                   "仅检查设备发现和首次认证请求，不配对、不传文件。"))
                            HStack {
                                Button(L("Listen for phone", "等待手机分享")) { model.runLab(family + "_rx") }
                                Button(L("Find phone", "从 Mac 搜索手机")) { model.runLab(family + "_tx") }
                            }.disabled(!model.canTest)
                            if !model.canTest {
                                Text(L("On a trusted LAN, enable receiving from Everyone and finish any active transfers first.",
                                       "请在可信网络下开启接收，将范围设为「所有人」，并等待当前传输结束。"))
                            }
                        }
                        if model.labMode.hasPrefix(family) {
                            let sending = model.labMode.hasSuffix("_tx")
                            let brand = "HONOR"
                            Text(brand + (sending ? L(" · Mac → Phone · ", " · Mac → 手机 · ") : L(" · Phone → Mac · ", " · 手机 → Mac · ")) + status)
                                .fontWeight(.medium).textSelection(.enabled)
                            Text(L("Discovery packets received", "收到的发现数据包") + " · " + String(model.labReceived)).foregroundStyle(.secondary)
                            ForEach(model.labPeers) { peer in
                                HStack {
                                    Text(verbatim: peer.name + "  " + peer.address).lineLimit(1)
                                    Spacer()
                                    Button(sending ? L("Request connection", "请求连接") : L("Allow once", "允许一次")) {
                                        selected = peer
                                    }.disabled(!model.canTest)
                                }
                            }
                        }
                        HStack {
                            Menu(L("Mark action", "标记操作")) {
                                ForEach(DeveloperTrace.Marker.allCases, id: \.rawValue) { item in
                                    Button(label(item)) { trace.mark(item); marked = item }
                                }
                            }.fixedSize()
                            if let marked { Text(label(marked)) }
                            Spacer()
                        }
                    }.font(.callout).padding(.top, 6)
                } label: {
                    HStack {
                        Text(L("Compatibility tests", "兼容性测试"))
                        Spacer()
                        Text(L("Records", "通信记录") + " " + String(trace.packets.count))
                            .foregroundStyle(.secondary).font(.callout).monospacedDigit()
                    }
                }
            }
        }
        .fixedSize(horizontal: false, vertical: true)
        .alert(item: $selected) { peer in
            Alert(title: Text(L("Check your phone’s Wi-Fi IP", "核对手机的 Wi-Fi 地址")),
                  message: Text(peer.address + L("\nOnly continue if the address matches your phone. The Mac will send a name and temporary ID. Receiving files requires separate approval.",
                                                "\n仅在地址与自己的手机完全一致时继续。Mac 会发送名称和临时标识。接收文件仍需另行确认。")),
                  primaryButton: .default(Text(L("Continue", "继续"))) { model.runLab(model.labMode, peer: peer) },
                  secondaryButton: .cancel())
        }
    }
}
