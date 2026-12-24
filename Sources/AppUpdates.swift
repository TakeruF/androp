// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors
import AppKit
import SwiftUI
import Combine
import UserNotifications
#if canImport(Sparkle) && !APP_STORE && !PR4_MULTI_BETA
import Sparkle
#endif

@MainActor
final class AppUpdates: NSObject, ObservableObject {
    #if APP_STORE || PR4_MULTI_BETA
    let isAvailable = false
    #else
    let isAvailable = true
    #endif
    @Published private(set) var automaticallyChecks = UserDefaults.standard.object(forKey: "SUEnableAutomaticChecks") as? Bool ?? true
    @Published private(set) var automaticallyDownloads = UserDefaults.standard.object(forKey: "SUAutomaticallyUpdate") as? Bool ?? true
    enum CheckStatus: Equatable {
        case idle, checking, current, unavailable, available(String), failed
    }
    @Published var checkStatus: CheckStatus = .idle
    @Published var lastCheckDate: Date?
    @Published private(set) var canCheck = false
    @Published private(set) var readyVersion: String?
    private var hasActiveTransfers: () -> Bool = { false }
    private var readyInstall: (() -> Void)?
    private var postponedInstall: (() -> Void)?
    private var didPresentReadyAlert = false
    private(set) var installing = false
    static let notificationID = "org.androp.update"
    private static let pendingVersionKey = "anDropPendingUpdateVersion"
    #if canImport(Sparkle) && !APP_STORE && !PR4_MULTI_BETA
    private var controller: SPUStandardUpdaterController?
    #endif

    func start(hasActiveTransfers: @escaping () -> Bool) {
        self.hasActiveTransfers = hasActiveTransfers
        #if canImport(Sparkle) && !APP_STORE && !PR4_MULTI_BETA
        guard controller == nil else { return }
        let controller = SPUStandardUpdaterController(startingUpdater: false, updaterDelegate: self, userDriverDelegate: self)
        self.controller = controller
        controller.updater.publisher(for: \.canCheckForUpdates).receive(on: RunLoop.main).assign(to: &$canCheck)
        controller.updater.publisher(for: \.automaticallyChecksForUpdates).receive(on: RunLoop.main).assign(to: &$automaticallyChecks)
        controller.updater.publisher(for: \.automaticallyDownloadsUpdates).receive(on: RunLoop.main).assign(to: &$automaticallyDownloads)
        controller.startUpdater()
        lastCheckDate = controller.updater.lastUpdateCheckDate
        // Honor the user's persisted setting; do not reset defaults on launch.
        if controller.updater.automaticallyChecksForUpdates {
            controller.updater.checkForUpdatesInBackground()
        }
        #endif
        #if !PR4_MULTI_BETA
        notifyIfJustUpdated()
        #endif
    }

    func setAutomaticallyChecks(_ value: Bool) {
        #if canImport(Sparkle) && !APP_STORE && !PR4_MULTI_BETA
        controller?.updater.automaticallyChecksForUpdates = value
        #endif
        automaticallyChecks = value
    }
    func setAutomaticallyDownloads(_ value: Bool) {
        #if canImport(Sparkle) && !APP_STORE && !PR4_MULTI_BETA
        controller?.updater.automaticallyDownloadsUpdates = value
        #endif
        automaticallyDownloads = value
    }
    func checkForUpdates() {
        guard !hasActiveTransfers() else { return }
        if readyInstall != nil { presentReadyUpdate(force: true); return }
        #if canImport(Sparkle) && !APP_STORE && !PR4_MULTI_BETA
        controller?.checkForUpdates(nil)
        #endif
    }
    func transferStateDidChange() {
        guard !hasActiveTransfers() else { return }
        if let postponedInstall {
            self.postponedInstall = nil
            installing = true
            postponedInstall()
        } else if readyInstall != nil {
            installReadyUpdate()
        }
    }
    func notificationClicked() {
        if readyInstall != nil { presentReadyUpdate(force: true); return }
        #if canImport(Sparkle) && !APP_STORE && !PR4_MULTI_BETA
        controller?.checkForUpdates(nil)
        #endif
    }
    /// Automatic updates install as soon as no transfer is running, so the
    /// user only sees a notification instead of a restart prompt.
    private func installReadyUpdate() {
        guard !hasActiveTransfers(), let readyInstall, let readyVersion else { return }
        UserDefaults.standard.set(readyVersion, forKey: Self.pendingVersionKey)
        installing = true
        readyInstall()
    }
    private func notifyIfJustUpdated() {
        guard let pending = UserDefaults.standard.string(forKey: Self.pendingVersionKey) else { return }
        UserDefaults.standard.removeObject(forKey: Self.pendingVersionKey)
        guard pending == Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String else { return }
        postNotification(L("anDrop updated to \(pending)", "anDrop 已更新到 \(pending)"), L("The latest version is installed and running.", "新版本已安装并正在运行。"))
    }
    private func postNotification(_ title: String, _ body: String) {
        let content = UNMutableNotificationContent(); content.title = title; content.body = body
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: Self.notificationID, content: content, trigger: nil))
    }
    private func removeNotification() {
        UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [Self.notificationID])
    }
    private func presentReadyUpdate(force: Bool = false) {
        guard !hasActiveTransfers(), let readyInstall, let readyVersion, force || !didPresentReadyAlert else { return }
        didPresentReadyAlert = true
        let alert = NSAlert()
        alert.messageText = L("anDrop \(readyVersion) is ready to install", "anDrop \(readyVersion) 已下载完成")
        alert.informativeText = L("The update has been verified. Restart anDrop to install it, or keep using the app and install when you quit.", "更新已通过验证。你可以立即重启 anDrop 安装，也可以稍后退出应用时安装。")
        alert.addButton(withTitle: L("Restart and Update", "重启并更新"))
        alert.addButton(withTitle: L("Later", "稍后"))
        NSApp.activate(ignoringOtherApps: true)
        if alert.runModal() == .alertFirstButtonReturn {
            if hasActiveTransfers() { postponedInstall = readyInstall }
            else { installing = true; readyInstall() }
        }
    }
}

#if canImport(Sparkle) && !APP_STORE && !PR4_MULTI_BETA
extension AppUpdates: SPUUpdaterDelegate {
    func updater(_ updater: SPUUpdater, mayPerform updateCheck: SPUUpdateCheck) throws {
        if hasActiveTransfers() {
            throw NSError(domain: "org.androp.update", code: 1, userInfo: [NSLocalizedDescriptionKey: L("Finish the current transfer before checking for updates.", "请先完成当前传输，再检查更新。")])
        }
        checkStatus = .checking
    }
    func updater(_ updater: SPUUpdater, didFindValidUpdate item: SUAppcastItem) {
        checkStatus = .available(item.displayVersionString)
        lastCheckDate = Date()
    }
    func updaterDidNotFindUpdate(_ updater: SPUUpdater, error: Error) {
        // A newer build can exist but be incompatible with this Mac.
        let number = (error as NSError).userInfo[SPUNoUpdateFoundReasonKey] as? NSNumber
        switch number.flatMap({ SPUNoUpdateFoundReason(rawValue: $0.int32Value) }) {
        case .onLatestVersion, .onNewerThanLatestVersion: checkStatus = .current
        default: checkStatus = .unavailable
        }
        lastCheckDate = Date()
    }
    func updater(_ updater: SPUUpdater, didFinishUpdateCycleFor updateCheck: SPUUpdateCheck, error: Error?) {
        // Sparkle also reports "no update" as an error after the result callback.
        if checkStatus == .checking {
            checkStatus = error == nil ? .idle : .failed
        }
        lastCheckDate = updater.lastUpdateCheckDate ?? lastCheckDate
    }
    func updater(_ updater: SPUUpdater, shouldPostponeRelaunchForUpdate item: SUAppcastItem, untilInvokingBlock installHandler: @escaping () -> Void) -> Bool {
        guard hasActiveTransfers() else { installing = true; return false }
        postponedInstall = installHandler
        return true
    }
    func updater(_ updater: SPUUpdater, willInstallUpdateOnQuit item: SUAppcastItem, immediateInstallationBlock immediateInstallHandler: @escaping () -> Void) -> Bool {
        readyVersion = item.displayVersionString
        readyInstall = immediateInstallHandler
        didPresentReadyAlert = false
        if hasActiveTransfers() {
            postNotification(L("anDrop \(item.displayVersionString) is ready", "anDrop \(item.displayVersionString) 已就绪"), L("It will install automatically after the current transfer finishes.", "当前传输完成后将自动安装。"))
        } else {
            postNotification(L("Updating anDrop to \(item.displayVersionString)", "正在将 anDrop 更新到 \(item.displayVersionString)"), L("anDrop will restart in a moment.", "anDrop 将很快重新启动。"))
            Task { @MainActor [weak self] in self?.installReadyUpdate() }
        }
        return true
    }
    func updater(_ updater: SPUUpdater, didAbortWithError error: Error) {
        installing = false
        readyInstall = nil
        postponedInstall = nil
        readyVersion = nil
        UserDefaults.standard.removeObject(forKey: Self.pendingVersionKey)
    }
}

// Scheduled checks without automatic installation post a notification
// instead of opening Sparkle's alert behind other apps.
extension AppUpdates: SPUStandardUserDriverDelegate {
    var supportsGentleScheduledUpdateReminders: Bool { true }
    func standardUserDriverShouldHandleShowingScheduledUpdate(_ update: SUAppcastItem, andInImmediateFocus immediateFocus: Bool) -> Bool { false }
    func standardUserDriverWillHandleShowingUpdate(_ handleShowingUpdate: Bool, forUpdate update: SUAppcastItem, state: SPUUserUpdateState) {
        guard !handleShowingUpdate else { return }
        postNotification(L("anDrop \(update.displayVersionString) is available", "anDrop \(update.displayVersionString) 可供更新"), L("Click to view and install the update.", "点按查看并安装更新。"))
    }
    func standardUserDriverDidReceiveUserAttention(forUpdate update: SUAppcastItem) { removeNotification() }
}
#endif

struct UpdateSettingsView: View {
    @ObservedObject var updates: AppUpdates
    let busy: Bool

    private var title: String {
        if let version = updates.readyVersion {
            return L("anDrop \(version) is ready to install", "anDrop \(version) 已下载完成")
        }
        switch updates.checkStatus {
        case .idle: return "\(applicationDisplayName) \(applicationDisplayVersion)"
        case .checking: return L("Checking for updates…", "正在检查更新…")
        case .current: return L("anDrop is up to date", "anDrop 已是最新版本")
        case .unavailable: return L("No compatible updates", "暂无适用的更新")
        case .available(let version): return L("anDrop \(version) is available", "anDrop \(version) 可供更新")
        case .failed: return L("Couldn’t check for updates", "无法检查更新")
        }
    }

    private func lastChecked(_ date: Date, now: Date) -> String {
        let format = RelativeDateTimeFormatter()
        format.locale = Locale(identifier: appLanguage() == "zh" ? "zh-Hans" : "en")
        let time = format.localizedString(for: date, relativeTo: now)
        return L("Last checked \(time)", "上次检查于 \(time)")
    }

    @ViewBuilder private var subtitle: some View {
        if busy {
            Text(L("Updates wait until transfers finish.", "传输完成后才能更新。"))
        } else if let date = updates.lastCheckDate {
            TimelineView(.periodic(from: .now, by: 15)) { context in
                Text(lastChecked(date, now: context.date))
            }
        } else {
            Text(updates.checkStatus == .checking ? L("Version \(applicationDisplayVersion)", "版本 \(applicationDisplayVersion)") : L("Not checked yet", "尚未检查更新"))
        }
    }

    var body: some View {
        HStack(spacing: 10) {
            Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 38, height: 38)
                .overlay(alignment: .bottomTrailing) {
                    if updates.checkStatus == .current && updates.readyVersion == nil {
                        Image(systemName: "checkmark.circle.fill").font(.system(size: 17, weight: .semibold))
                            .symbolRenderingMode(.palette).foregroundStyle(.white, .green)
                            .background(Circle().fill(.white))
                    }
                }
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(.headline)
                subtitle.font(.callout).foregroundStyle(.secondary)
            }
            Spacer(minLength: 0)
            Button(updates.readyVersion == nil ? L("Check Now", "立即检查") : L("Install Update…", "安装更新…"),
                   action: updates.checkForUpdates)
                .disabled(busy || (!updates.canCheck && updates.readyVersion == nil))
                .fixedSize()
        }
        Divider()
        settingSwitch(L("Check for updates automatically", "自动检查更新"), isOn: Binding(
            get: { updates.automaticallyChecks }, set: updates.setAutomaticallyChecks
        ))
        .help(L("Get notified when a new version is available.", "有新版本时会通过通知提醒你。"))
        Divider()
        settingSwitch(L("Install updates automatically", "自动安装更新"), isOn: Binding(
            get: { updates.automaticallyDownloads }, set: updates.setAutomaticallyDownloads
        ))
        .disabled(!updates.automaticallyChecks)
        .help(L("Verified updates install when no transfer is running. You’ll get a notification when anDrop updates.",
                "更新通过验证后，会在没有传输时自动安装，并通过通知告知你。"))
    }
}
