// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import AppKit
import SwiftUI
import CoreBluetooth
import UserNotifications
import ServiceManagement
import CoreWLAN
import ImageIO
import Combine

var applicationVersion: String { Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "1.0.0" }

#if PR4_MULTI_BETA
let applicationDisplayName = Bundle.main.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String ?? "anDrop Beta"
private let shareURLScheme = "androp-beta"
#else
let applicationDisplayName = "anDrop"
private let shareURLScheme = "androp"
#endif

var applicationDisplayVersion: String {
    #if PR4_MULTI_BETA
    return Bundle.main.object(forInfoDictionaryKey: "anDropDisplayVersion") as? String ?? applicationVersion
    #else
    return applicationVersion
    #endif
}

struct Transfer: Identifiable, Codable {
    var id: String
    var direction = "receive"
    var peer = "Android"
    var state = "connecting"
    var name = L("Files", "文件")
    var count = 1
    var total: Int64 = 0
    var completed: Int64 = 0
    var detail = ""
    var xiaomiGuestFallback: Bool?
    var paths: [String] = []
    var deviceIdentifier: String?
    var transportIdentifier: String?
    var deviceKind: String?
    var deviceBrand: String?
    var date = Date()
    var photosImport: PhotosImporter.Progress?
    var active: Bool { !["complete", "failed", "declined", "cancelled"].contains(state) }
    var progress: TransferProgress { TransferProgress(state: state, completed: completed, total: total) }
    var offerSummary: String {
        let size = ByteCountFormatter.string(fromByteCount: total, countStyle: .file)
        guard name != "Files", name != "文件", ReceiveOffer.validName(name) else { return size }
        if count == 1 { return "\(name) · \(size)" }
        return L("First file: \(name) · Total: \(size)", "首个文件：\(name) · 共 \(size)")
    }
    var historyName: String {
        if count != 1 || name == "1 files" || name == "1 file" || name == "1 个文件" {
            return fileCountLabel(count)
        }
        return name
    }
    var historySymbol: String {
        if direction == "send" {
            return count > 1 ? "square.and.arrow.up.on.square" : "square.and.arrow.up"
        }
        return count > 1 ? "square.and.arrow.down.on.square" : "square.and.arrow.down"
    }
    var label: String {
        switch state {
        case "request": L("Incoming files", "接收确认")
        case "preparing": L("Preparing", "正在准备")
        case "waiting": L("Waiting for acceptance", "等待对方接收")
        case "verifying": direction == "send" ? L("Verifying recipient", "正在验证接收设备") : L("Verifying sender", "正在核对发送设备")
        case "connecting": L("Connecting", "正在连接")
        case "confirming": L("Finishing", "正在确认完成")
        case "transferring": direction == "send" ? L("Sending", "正在发送") : L("Receiving", "正在接收")
        case "complete": direction == "send" ? L("Sent", "已发送") : L("Received", "已接收")
        case "declined": L("Declined", "已拒绝")
        case "cancelled": L("Cancelled", "已取消")
        default: L("Transfer failed", "传输失败")
        }
    }
}

struct RememberedDevice: Codable, Identifiable {
    var id: String
    var name: String
    var kind: String?
    var brand: String?
    var peer: Peer { Peer(id: id, name: name, brand: brand ?? "", kind: Peer.Kind(rawValue: kind ?? "") ?? .unknown) }
}

@MainActor
final class RecipientPanel: NSPanel {
    override var canBecomeKey: Bool { true }
}

@MainActor
final class AppModel: NSObject, ObservableObject, NSApplicationDelegate, @preconcurrency CBPeripheralManagerDelegate, @preconcurrency UNUserNotificationCenterDelegate, NSSharingServiceDelegate, NSMenuDelegate, NSWindowDelegate {
    private lazy var huaweiLAN = HuaweiLANDiscovery(receive: { [weak self] host, port, local, destination, data in
        var datagram: [String: Any] = ["command": "huawei_datagram", "host": host, "port": port,
                                      "local": local, "data": data.base64EncodedString()]
        if let destination { datagram["destination"] = destination }
        self?.command(datagram)
    }, report: { [weak self] phase, number in
        // Structured transport diagnostics only. No user-visible error is set,
        // so an unrelated transfer in progress is never interrupted.
        var entry: [String: Any] = ["event": "diagnostic", "detail": "huawei_transport_failed", "phase": phase]
        if let number { entry["error_type"] = "OSError"; entry["errno"] = number }
        self?.developerTrace.engine(entry)
        self?.diagnostics.record(entry)
    })
    let updates = AppUpdates()
    let developerTrace = DeveloperTrace()
    private var traceTimeout: Task<Void, Never>?

    @Published private(set) var combinedDiagnostics = false
    @Published private(set) var reportPreview: DiagnosticsStore.Report?
    private var latestRecordedTransfer: String?
    private var latestRecordedFailure: String?

    func enableCombinedDiagnostics(_ enabled: Bool) {
        if enabled {
            guard UserDefaults.standard.bool(forKey: "developerMode") else { return }
            guard !combinedDiagnostics else { return }
            stopDeveloperTrace()
            combinedDiagnostics = true
            developerTrace.includeLocal = true
            startDeveloperTrace(detailed: true)
        } else {
            if combinedDiagnostics { developerTrace.includeLocal = false }
            combinedDiagnostics = false
            stopDeveloperTrace()
        }
    }

    func clearDeveloperTrace() {
        diagnostics.finishCaptures()
        developerTrace.clear()
        latestRecordedTransfer = nil
        latestRecordedFailure = nil
    }

    private var diagnosticVersion: String {
        applicationVersion + " (" + (Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "") + ")"
    }

    private var diagnosticEnvironment: DiagnosticsStore.Environment {
        #if arch(arm64)
        let architecture = "arm64"
        #else
        let architecture = "x86_64"
        #endif
        let radio: String
        switch peripheral?.state {
        case .poweredOn: radio = "on"
        case .poweredOff: radio = "off"
        case .unauthorized: radio = "unauthorized"
        case .unsupported: radio = "unsupported"
        case .resetting: radio = "resetting"
        default: radio = "unknown"
        }
        return .init(appVersion: diagnosticVersion, macOS: ProcessInfo.processInfo.operatingSystemVersionString,
                     architecture: architecture, bluetooth: radio,
                     wifiPowered: CWWiFiClient.shared().interface()?.powerOn(),
                     advertising: peripheral?.isAdvertising ?? false, engineReady: engineReady)
    }

    struct LabPeer: Identifiable {
        let id: String
        let address: String
        let name: String
    }
    @Published private(set) var labMode = ""
    @Published private(set) var labStatus = ""
    @Published private(set) var labReceived = 0
    @Published private(set) var labPeers: [LabPeer] = []
    var canTest: Bool { engineReady && receiveSwitchIsOn && !trustedOnly && !busy }

    func setDetailedRecording(_ enabled: Bool) {
        guard combinedDiagnostics, enabled != (developerTrace.detailed && developerTrace.session != nil) else { return }
        stopDeveloperTrace()
        startDeveloperTrace(detailed: enabled)
    }

    func runLab(_ mode: String, peer: LabPeer? = nil) {
        guard canTest, developerTrace.detailed, let session = developerTrace.session else { return }
        var message: [String: Any] = ["command": "lab", "mode": mode, "session": session]
        if let peer {
            guard mode == labMode, labPeers.contains(where: { $0.id == peer.id && $0.address == peer.address }) else { return }
            message["id"] = peer.id
            message["confirmed"] = true
            message["attempt"] = UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
            developerTrace.capture(mode + " confirmed " + peer.address)
        }
        labPeers = []
        if peer == nil { labReceived = 0 }
        labMode = mode
        labStatus = command(message) ? "started" : "unavailable"
    }

    private func labEvent(_ value: [String: Any]) {
        guard let session = developerTrace.session, developerTrace.detailed,
              value["session"] as? String == session, value["mode"] as? String == labMode else { return }
        if let count = value["packets"] as? Int { labReceived = count }
        if let code = value["code"] as? String { labStatus = code }
        if let rows = value["candidates"] as? [[String: String]] {
            labPeers = rows.prefix(8).compactMap { row in
                guard let id = row["id"], let ip = row["address"] else { return nil }
                return LabPeer(id: id, address: ip, name: row["name"] ?? "")
            }
        }
    }

    func startDeveloperTrace(detailed: Bool = false) {
        guard UserDefaults.standard.bool(forKey: "developerMode"), developerTrace.session == nil else { return }
        clearDeveloperTrace()
        if combinedDiagnostics {
            developerTrace.start(detailed: detailed) { [weak self] in self?.stopDeveloperTrace() }
        } else {
            developerTrace.start()
        }
        developerTrace.radio(peripheral?.isAdvertising == true ? .advertising : .inactive,
                             name: advertisedName)
        developerTrace.vivo(vivoDiagnosticState)
        developerTrace.discovered(peers)
        if detailed { developerTrace.capture("START " + Date().ISO8601Format()) }
        if engineReady, let session = developerTrace.session, !command(["command": "ble_trace", "session": session, "local": developerTrace.includeLocal, "raw": developerTrace.detailed]) {
            developerTrace.radio(.engineStopped)
        }
        traceTimeout = Task { [weak self] in
            do { try await Task.sleep(nanoseconds: 600_000_000_000) } catch { return }
            self?.stopDeveloperTrace()
        }
    }

    func stopDeveloperTrace() {
        guard developerTrace.session != nil else { return }
        traceTimeout?.cancel()
        traceTimeout = nil
        diagnostics.finishCaptures()
        labMode = ""
        labPeers = []
        labStatus = ""
        developerTrace.stop()
        if process?.isRunning == true { command(["command": "ble_trace"]) }
    }

    private let fileAccess = FileAccess()
    private var destinationReady = false
    private let diagnostics = DiagnosticsStore(folder: FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("anDrop/Diagnostics"))
    let xiaomi = XiaomiSharing.unified()
    // An upgrade must not silently make a previously private Mac public.
    private var awaitingXiaomiRelink: Bool {
        let defaults = UserDefaults.standard
        return !defaults.bool(forKey: "xiaomiUnifiedLinked") &&
            (defaults.bool(forKey: "xiaomiCompatibilityEnabled") || defaults.object(forKey: "xiaomiServiceFolder") != nil)
    }
    private var miObservers = Set<AnyCancellable>()

    private let xiaomiDelivery = XiaomiDelivery()
    private var publishedXiaomiPreferences: XiaomiDelivery.Preferences?
    private var xiaomiDeliveryTask: Task<Void, Never>?
    @Published private(set) var xiaomiDeliveryFailed = false
    @Published private(set) var xiaomiPolicyFailed = false

    private func synchronizeXiaomiPreferences() {
        guard xiaomi.enabled, !terminating else {
            if publishedXiaomiPreferences != nil { xiaomiDelivery.revoke() }
            publishedXiaomiPreferences = nil
            if xiaomiPolicyFailed { xiaomiPolicyFailed = false }
            return
        }
        let value = XiaomiDelivery.Preferences(
            name: sharingName.utf8.count <= 63 ? sharingName : displayName,
            automatic: autoAcceptTrusted,
            receive: receiveSwitchIsOn && !xiaomiDeliveryFailed)
        guard publishedXiaomiPreferences != value else { return }
        do {
            try xiaomiDelivery.publish(value)
            publishedXiaomiPreferences = value
            if xiaomiPolicyFailed { xiaomiPolicyFailed = false }
        } catch {
            publishedXiaomiPreferences = nil
            if !xiaomiPolicyFailed { xiaomiPolicyFailed = true }
        }
    }

    // Collect on startup, on helper completion and after a folder is restored.
    // The current destination grant remains held while the model is busy.
    func collectXiaomiFiles() {
        guard !terminating, xiaomiDeliveryTask == nil else { return }
        guard xiaomiDelivery.hasPending else {
            if xiaomiDeliveryFailed { xiaomiDeliveryFailed = false; synchronizeXiaomiPreferences() }
            return
        }
        guard destinationReady else {
            xiaomiDeliveryFailed = true
            synchronizeXiaomiPreferences()
            return
        }
        let delivery = xiaomiDelivery
        let folder = URL(fileURLWithPath: destination, isDirectory: true)
        objectWillChange.send()
        xiaomiDeliveryTask = Task {
            let result = await Task.detached(priority: .utility) { delivery.collect(to: folder) }.value
            for receipt in result.completed {
                updateTransfer(receipt.event(peer: L("Xiaomi · Same account", "小米 · 同账号")))
            }
            xiaomiDeliveryTask = nil
            xiaomiDeliveryFailed = result.failed
            synchronizeXiaomiPreferences()
            updates.transferStateDidChange()
        }
    }

    func showXiaomiPendingFiles() {
        NSWorkspace.shared.open(xiaomiDelivery.root)
    }

    private func observeXiaomi() {
        xiaomi.publicDiscoveryChanged = { [weak self] in self?.configureEngine() }
        xiaomi.$enabled.dropFirst().sink { [weak self] _ in
            Task { @MainActor [weak self] in self?.configureEngine() }
        }.store(in: &miObservers)
        xiaomi.$mode.removeDuplicates().sink { [weak self] mode in
            if mode != nil {
                UserDefaults.standard.set(true, forKey: "xiaomiUnifiedLinked")
            } else if let self {
                // Never retry an old transfer under a different sign-in.
                for index in outgoing.indices where outgoing[index].peer.id.hasPrefix("mi-account:") {
                    cancelOutgoingRetry(outgoing[index].id)
                    outgoing[index].retryFiles = []
                }
            }
        }.store(in: &miObservers)
        xiaomi.$received.removeDuplicates().dropFirst().sink { [weak self] _ in
            Task { @MainActor [weak self] in self?.collectXiaomiFiles() }
        }.store(in: &miObservers)
        xiaomi.$devices.dropFirst().sink { [weak self] _ in
            Task { @MainActor [weak self] in self?.attemptOutgoingRetry() }
        }.store(in: &miObservers)
        xiaomi.objectWillChange.sink { [weak self] _ in self?.objectWillChange.send() }.store(in: &miObservers)
    }
    @Published var settingsNavigation = SettingsNavigation() {
        didSet { window?.title = settingsNavigation.pane.title }
    }
    @Published var settingsSearchRequest = 0
    var settingsPane: SettingsPane {
        get { settingsNavigation.pane }
        set { settingsNavigation.select(newValue) }
    }
    @Published var showingDiagnostics = false
    @Published private(set) var diagnosticText = ""
    @Published private(set) var diagnosticFile: URL?
    @Published var diagnosticMessage = ""
    private var reportMailService: NSSharingService?
    private let finderSharing = FinderSharing(host: .main)
    @Published var finderSharingStatus: FinderSharing.Status = .missing

    @Published private(set) var forgottenDeviceIdentifiers = Set(UserDefaults.standard.stringArray(forKey: "forgottenDeviceIdentifiers") ?? [])
    @Published private(set) var trustedOnly = UserDefaults.standard.bool(forKey: "trustedOnly")
    @Published private(set) var autoAcceptTrusted = UserDefaults.standard.object(forKey: "autoAcceptTrusted") as? Bool ?? true
    @Published private(set) var trustedDevices: [RememberedDevice] = {
        guard let data = UserDefaults.standard.data(forKey: "trustedDevices") else { return [] }
        return (try? JSONDecoder().decode([RememberedDevice].self, from: data)) ?? []
    }()
    @Published private(set) var rememberedDevices: [RememberedDevice] = {
        guard let data = UserDefaults.standard.data(forKey: "rememberedDevices") else { return [] }
        return (try? JSONDecoder().decode([RememberedDevice].self, from: data)) ?? []
    }()
    @Published private(set) var customSharingName = UserDefaults.standard.string(forKey: "customSharingName") ?? ""
    @Published var language = UserDefaults.standard.string(forKey: "language") ?? "zh"
    @Published private(set) var nearbyBrands: [String] = []
    @Published private(set) var receiveOffers: [String: ReceiveOffer] = [:]
    private var vivoSuite = VivoSuite()
    @Published private(set) var vivoSuiteState = VivoSuite.State.absent
    private var pendingVivoRelease: String?

    private func connectVivoSuite() {
        vivoSuiteState = vivoSuite.state
        vivoSuite.onChange = { [weak self] _, state in
            guard let self else { return }
            vivoSuiteState = state
            clearDiscoveryRequests()
            peers.removeAll(where: \.isVivoSuite)
            if state != .resuming {
                command(["command": "vivo_hold", "value": !vivoSuite.portIsOurs])
            }
            refreshDiscoveryMenu()
        }
        vivoSuite.releasePort = { [weak self] in
            guard let self, let process, process.isRunning else { return true }
            let token = UUID().uuidString
            pendingVivoRelease = token
            defer { pendingVivoRelease = nil }
            guard command(["command": "vivo_hold", "value": true, "release": token]) else { return false }
            for _ in 0..<100 {
                if pendingVivoRelease == nil || !process.isRunning { return true }
                try? await Task.sleep(for: .milliseconds(30))
            }
            return false
        }
    }

    private var suiteUsable: Bool {
        receiveSwitchIsOn && engineReady && !vivoSleeping && !terminating && !trustedOnly
    }
    var showSuiteControls: Bool { vivoSuiteState != .absent && vivoSuite.isInstalled }
    var showSuiteInPicker: Bool {
        outgoing.isEmpty && suiteUsable && showSuiteControls
    }
    var canChangeSuite: Bool {
        guard showSuiteControls, !busy, !terminating else { return false }
        switch vivoSuiteState {
        case .running: return suiteUsable
        case .paused, .stranded: return true
        default: return false
        }
    }
    var suiteAction: String? {
        switch vivoSuiteState {
        case .running: L("Pause", "暂停")
        case .paused, .stranded: L("Resume Now", "立即恢复")
        default: nil
        }
    }
    var suiteDetail: String {
        switch vivoSuiteState {
        case .absent: return ""
        case .running where vivoSuite.pauseFailed:
            return L("Couldn’t pause vivo Office Kit. Try again.", "未能暂停 vivo 办公套件，请重试。")
        case .running where trustedOnly:
            return L("Choose Everyone to use vivo Share.", "将接收范围设为「所有人」后可使用 vivo 互传。")
        case .running where !suiteUsable:
            return L("Turn on sharing to use vivo Share.", "开启文件共享后可使用 vivo 互传。")
        case .running:
            return L("Pausing interrupts Office Kit connections and transfers. It resumes when you quit anDrop.",
                     "暂停会中断办公套件的连接和传输，退出 anDrop 时自动恢复。")
        case .pausing: return L("Pausing vivo Office Kit…", "正在暂停 vivo 办公套件…")
        case .paused:
            return L("Paused until you choose Resume Now or quit anDrop.",
                     "已暂停。可手动恢复，退出 anDrop 时自动恢复。")
        case .resuming: return L("Resuming vivo Office Kit…", "正在恢复 vivo 办公套件…")
        case .stranded: return L("Couldn’t resume. anDrop will retry.", "未能恢复，anDrop 会自动重试。")
        }
    }
    func pauseVivoSuite() {
        guard canChangeSuite, vivoSuiteState == .running else { return }
        Task { await vivoSuite.pause() }
    }
    func resumeVivoSuite() {
        guard canChangeSuite, [.paused, .stranded].contains(vivoSuiteState) else { return }
        Task { await vivoSuite.resume() }
    }

    @objc private func confirmVivoSuiteChange(_ sender: NSMenuItem) {
        guard let pause = sender.representedObject as? Bool, canChangeSuite,
              pause == (vivoSuiteState == .running), NSApp.modalWindow == nil else { return }
        let dialog = NSAlert()
        if pause {
            dialog.messageText = L("Pause vivo Office Kit?", "暂停 vivo 办公套件？")
            dialog.informativeText = L("This interrupts Office Kit connections and transfers. You can resume it manually, or it will resume when you quit anDrop.",
                                       "这会中断办公套件的连接和传输。你可以手动恢复，退出 anDrop 时也会自动恢复。")
        } else {
            dialog.messageText = L("Resume vivo Office Kit?", "恢复 vivo 办公套件？")
            dialog.informativeText = L("To use vivo Share in anDrop again, pause Office Kit first.",
                                       "恢复后，如需在 anDrop 中使用 vivo 互传，请再次暂停办公套件。")
        }
        dialog.addButton(withTitle: L("Confirm", "确认"))
        dialog.addButton(withTitle: L("Cancel", "取消")).keyEquivalent = "\u{1b}"
        NSApp.activate()
        guard dialog.runModal() == .alertFirstButtonReturn else { return }
        // Keep the selected action and recheck eligibility after the dialog.
        if pause { pauseVivoSuite() } else { resumeVivoSuite() }
    }

    private func tickVivoSuite() {
        Task { await vivoSuite.tick() }
    }

    @Published private(set) var vivoRequests: [String: String] = [:]
    @Published private(set) var vivoStatus: (message: String, until: TimeInterval)?
    @Published private(set) var vivoListenerIssue: String?
    @Published private var vivoListenerReady = false

    var vivoDiagnosticState: DeveloperTrace.VivoState {
        guard radiosAvailable else { return .radiosOff }
        guard destinationReady else { return .destinationUnavailable }
        guard !trustedOnly else { return .trustedOnly }
        guard engineReady, !vivoSleeping, !terminating else { return .serviceUnavailable }
        guard !busy else { return .busy }
        if !vivoSuite.portIsOurs { return .officeKit }
        if recipientPanel?.isVisible == true {
            return candidatePeers.contains(where: \.isVivoSuite) ? .candidate : .picker
        }
        if !vivoRequests.isEmpty { return .request }
        if vivoListenerIssue != nil { return .listenerIssue }
        return vivoListenerReady ? .listening : .idle
    }

    private var vivoSleeping = false
    private var vivoNoticeID: String?
    private var lastVivoNotice = -Double.infinity
    private var canUseVivo: Bool {
        suiteUsable && vivoSuite.portIsOurs && !busy
    }
    private var mayAnswerDiscovery: Bool { canUseVivo && recipientPanel?.isVisible != true }

    private func clearVivoNotice() {
        guard let id = vivoNoticeID else { return }
        vivoNoticeID = nil
        let center = UNUserNotificationCenter.current()
        center.removePendingNotificationRequests(withIdentifiers: [id])
        center.removeDeliveredNotifications(withIdentifiers: [id])
    }

    private var honorRequests = [String: String]()
    private var honorStatus: (message: String, until: TimeInterval)?
    @Published private(set) var nearbyHint: String?
    private var mayAnswerHonor: Bool { suiteUsable && !busy && recipientPanel?.isVisible != true }

    private func updateHonorRequests(_ raw: Any?) {
        defer { refreshDiscoveryMenu() }
        let previous = honorRequests
        honorRequests = [:]
        guard mayAnswerHonor, let rows = raw as? [[String: String]], rows.count <= 8 else { return }
        var next = [String: String]()
        for row in rows {
            guard let id = row["id"], id.utf8.count == 32,
                  id.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }),
                  let address = row["address"], Peer.privateIPv4(address), next[id] == nil,
                  !next.values.contains(address), previous[id] == nil || previous[id] == address else { return }
            next[id] = address
        }
        honorRequests = next
        if !next.isEmpty { honorStatus = nil }
    }

    @objc private func answerHonor(_ sender: NSMenuItem) {
        guard mayAnswerHonor, let id = sender.representedObject as? String,
              let address = honorRequests[id], NSApp.modalWindow == nil else { return }
        let dialog = NSAlert()
        dialog.messageText = L("Let the HONOR device at \(address) find this Mac?", "允许 \(address) 的荣耀设备发现这台 Mac？")
        dialog.informativeText = L("Check the phone’s Wi-Fi address first. Its identity is unverified. This shares a temporary discovery response and checks the initial connection only. It cannot pair or receive files.",
                                   "请先核对手机的 Wi-Fi 地址，设备身份尚未验证。仅回复一次发现请求并检查初始连接，无法通过此方式配对或接收文件。")
        dialog.addButton(withTitle: L("Cancel", "取消"))
        dialog.addButton(withTitle: L("Allow Once", "允许一次"))
        guard dialog.runModal() == .alertSecondButtonReturn, mayAnswerHonor, honorRequests[id] == address else { return }
        honorRequests = [:]
        refreshDiscoveryMenu()
        _ = command(["command": "honor_accept", "id": id, "confirmed": true])
    }

    private func updateHonorStatus(_ code: String) {
        defer { refreshDiscoveryMenu() }
        honorStatus = nil
        guard mayAnswerHonor else { return }
        let text: String
        switch code {
        case "sent": text = L("HONOR · Select this Mac on the phone within 30 seconds", "荣耀分享 · 请在 30 秒内在手机上选择这台 Mac")
        case "hello", "hello_extended", "hello_extra": text = L("HONOR · Connected, pairing unavailable", "荣耀分享 · 已收到连接，暂不支持配对")
        case "permission": text = L("HONOR · Check Local Network access", "荣耀分享 · 请检查本地网络权限")
        case "port_busy": text = L("HONOR · Close other sharing apps and retry", "荣耀分享 · 请退出其他互传应用后重试")
        case "stopped": return
        default: text = L("HONOR · Reopen HONOR Share on the phone", "荣耀分享 · 请在手机上重新打开荣耀分享")
        }
        honorStatus = (text, ProcessInfo.processInfo.systemUptime + 30)
    }

    private func clearDiscoveryRequests() {
        honorRequests = [:]
        honorStatus = nil
        clearVivoNotice()
        vivoRequests = [:]
        vivoStatus = nil
        vivoListenerIssue = nil
        vivoListenerReady = false
    }

    private func updateVivoRequests(_ raw: Any?) {
        guard mayAnswerDiscovery, let rows = raw as? [[String:String]], !rows.isEmpty, rows.count <= 8 else {
            clearVivoNotice()
            vivoRequests = [:]
            rebuildMenu()
            return
        }
        var next = [String:String]()
        for row in rows {
            guard let id = row["id"], id.utf8.count == 32,
                  id.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }),
                  let address = row["address"], Peer.privateIPv4(address), next[id] == nil,
                  !next.values.contains(address), vivoRequests[id] == nil || vivoRequests[id] == address else {
                clearDiscoveryRequests()
                rebuildMenu()
                return
            }
            next[id] = address
        }
        let first = vivoRequests.isEmpty
        vivoRequests = next
        vivoStatus = nil
        vivoListenerIssue = nil
        refreshDiscoveryMenu()
        let now = ProcessInfo.processInfo.systemUptime
        guard first, notificationsAllowed, now - lastVivoNotice >= 60, transferWindow?.isKeyWindow != true else { return }
        lastVivoNotice = now
        let id = "vivo-discovery-" + UUID().uuidString
        vivoNoticeID = id
        let content = UNMutableNotificationContent()
        content.categoryIdentifier = "vivo-discovery"
        content.title = L("vivo Share is looking for a Mac", "vivo 互传正在查找 Mac")
        content.body = L("Review the request in Transfers.", "点击前往传输窗口查看请求。")
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: id, content: content, trigger: nil)) { [weak self] _ in
            Task { @MainActor in
                if self?.vivoNoticeID != id {
                    UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [id])
                }
            }
        }
    }

    private func refreshDiscoveryMenu() {
        guard let menu = item?.menu else { return }
        populateDiscoveryMenu(menu)
    }

    private func populateDiscoveryMenu(_ menu: NSMenu) {
        let tag = NSUserInterfaceItemIdentifier("vivoDiscovery")
        for row in menu.items where row.identifier == tag { menu.removeItem(row) }
        if showSuiteControls && (vivoSuiteState != .running || suiteUsable) {
            let title: String
            switch vivoSuiteState {
            case .running: title = L("Pause vivo Office Kit…", "暂停 vivo 办公套件…")
            case .paused, .stranded: title = L("Resume vivo Office Kit…", "恢复 vivo 办公套件…")
            default: title = suiteDetail
            }
            let row = NSMenuItem(title: title, action: canChangeSuite ? #selector(confirmVivoSuiteChange(_:)) : nil, keyEquivalent: "")
            row.representedObject = vivoSuiteState == .running
            row.target = self
            row.identifier = tag
            row.toolTip = suiteDetail
            row.isEnabled = canChangeSuite
            menu.insertItem(row, at: min(3, menu.items.count))
        }
        func addRow(_ title: String, id: String? = nil, honor: Bool = false) {
            let row = NSMenuItem(title: title, action: id == nil ? nil : (honor ? #selector(answerHonor(_:)) : #selector(answerVivo(_:))), keyEquivalent: "")
            row.target = self
            row.identifier = tag
            row.representedObject = id
            row.isEnabled = id != nil
            menu.insertItem(row, at: min(3, menu.items.count))
        }
        if mayAnswerHonor {
            if let status = honorStatus, status.until > ProcessInfo.processInfo.systemUptime { addRow(status.message) }
            for (id, address) in honorRequests.sorted(by: { $0.value > $1.value }) {
                addRow(L("HONOR · Allow discovery by \(address)…", "荣耀分享 · 允许 \(address) 发现此 Mac…"), id: id, honor: true)
            }
        }
        guard mayAnswerDiscovery else { return }
        if let hint = vivoReceiveHint { addRow(hint) }
        for (id, address) in vivoRequests.sorted(by: { $0.value > $1.value }) {
            addRow(L("vivo Share · Allow discovery by \(address)…", "vivo 互传 · 允许 \(address) 发现此 Mac…"), id: id)
        }
    }

    var vivoReceiveHint: String? {
        guard vivoRequests.isEmpty, vivoStatus != nil || vivoListenerIssue != nil, mayAnswerDiscovery else { return nil }
        if let issue = vivoListenerIssue { return issue }
        if let status = vivoStatus, status.until > ProcessInfo.processInfo.systemUptime {
            return status.message
        }
        return nil
    }

    private func updateVivoListener(_ code: String) {
        guard mayAnswerDiscovery else { return }
        switch code {
        case "ready": vivoListenerIssue = nil; vivoListenerReady = true
        case "port_busy":
            vivoListenerIssue = L("vivo Share · Close other PC sharing apps to free the port",
                                  "vivo 互传 · 端口被占用，请退出其他电脑互传应用")
        case "permission":
            vivoListenerIssue = L("vivo Share · Check Local Network access in System Settings",
                                  "vivo 互传 · 请在系统设置中检查本地网络权限")
        case "unavailable":
            vivoListenerIssue = L("vivo Share · Check Wi-Fi and use one local network",
                                  "vivo 互传 · 请检查 Wi-Fi，只连接一个局域网")
        default: return
        }
        if vivoListenerIssue != nil { vivoListenerReady = false }
        refreshDiscoveryMenu()
    }

    private func updateVivoStatus(_ code: String) {
        defer { refreshDiscoveryMenu() }
        guard mayAnswerDiscovery else { clearDiscoveryRequests(); return }
        let message: String
        switch code {
        case "waiting":
            let name = configuredName.isEmpty ? sharingName : configuredName
            message = L("vivo Share · Select “\(name)” on the phone within 30 seconds",
                        "vivo 互传 · 请在 30 秒内在手机上选择「\(name)」")
        case "connecting": vivoStatus = nil; return // The ordinary transfer view takes over.
        case "unsupported_port": message = L("vivo Share · Unsupported connection", "vivo 互传 · 暂不支持此连接方式")
        case "request_port", "request_no_port":
            message = L("vivo Share · Request received, authentication unavailable", "vivo 互传 · 收到连接请求，暂不支持认证")
        case "timeout", "expired":
            message = L("vivo Share · Request expired. Reopen vivo Share on the phone.",
                        "vivo 互传 · 请求已过期，请在手机上重新打开「vivo 互传」")
        case "mismatch", "invalid": message = L("vivo Share · Unrecognized connection", "vivo 互传 · 无法确认连接来源")
        case "permission": message = L("vivo Share · Check local network access", "vivo 互传 · 请检查本地网络权限")
        case "port_busy":
            message = L("vivo Share · Port in use. Close other PC sharing apps and retry.",
                        "vivo 互传 · 端口被占用，请退出其他电脑互传应用后重试")
        case "busy", "unavailable", "stopped": message = L("vivo Share · Connection unavailable", "vivo 互传 · 暂时无法连接")
        default: return
        }
        vivoStatus = (message, ProcessInfo.processInfo.systemUptime + 35)
    }

    @objc private func answerVivo(_ sender: NSMenuItem) {
        guard let id = sender.representedObject as? String, mayAnswerDiscovery, let address = vivoRequests[id] else { return }
        let dialog = NSAlert()
        dialog.messageText = L("Let \(address) find this Mac?", "允许 \(address) 发现这台 Mac？")
        dialog.informativeText = L("Check your phone’s Wi-Fi address first. The phone’s identity is unverified. Allowing it once shares your Mac’s sharing name and a temporary ID, then opens an encrypted connection to view the file offer. You’ll be asked again before receiving files.",
                                   "请先核对手机的 Wi-Fi 地址，设备身份尚未验证。允许一次后，Mac 将发送共享名称和临时标识，并通过加密连接查看发送请求。接收文件前还需单独确认。")
        dialog.addButton(withTitle: L("Cancel", "取消"))
        dialog.addButton(withTitle: L("Allow Once", "允许一次"))
        guard dialog.runModal() == .alertSecondButtonReturn else { return }
        allowVivoDiscovery(id: id, address: address)
        if mayAnswerDiscovery { showWindow() }
    }

    func allowVivoDiscovery(id: String, address: String) {
        guard mayAnswerDiscovery else { return }
        guard vivoRequests[id] == address else {
            if vivoRequests.isEmpty && vivoStatus == nil { updateVivoStatus("expired") }
            return
        }
        clearVivoNotice()
        vivoRequests.removeAll()
        refreshDiscoveryMenu()
        if !command(["command": "vivo_accept", "id": id, "allow_offer": true]) { updateVivoStatus("unavailable") }
        rebuildMenu()
    }

    @Published var peers: [Peer] = []
    @Published private(set) var peerAliases = UserDefaults.standard.dictionary(forKey: "peerAliases") as? [String: String] ?? [:]
    @Published private(set) var hiddenDevices: HiddenDevices = {
        guard let data = UserDefaults.standard.data(forKey: "hiddenRecipients") else { return HiddenDevices() }
        return (try? JSONDecoder().decode(HiddenDevices.self, from: data)) ?? HiddenDevices()
    }()
    @Published var transfers: [Transfer] = []
    @Published var outgoing: [OutgoingPresentation] = []
    @Published private(set) var pendingRetryIDs: Set<String> = []
    private var retryTimeouts: [String: Task<Void, Never>] = [:]
    var outgoingCanRetry: Bool { outgoingTransfers.contains { canRetry($0) } }
    @Published var renamingPeer: Peer?
    var outgoingTransfers: [Transfer] { outgoing.compactMap { item in transfers.first { $0.id == item.id } } }
    var outgoingActive: Bool { outgoingTransfers.contains(where: \.active) }
    var outgoingComplete: Bool { !outgoing.isEmpty && outgoingTransfers.count == outgoing.count && outgoingTransfers.allSatisfy { $0.state == "complete" } }
    func canRetry(_ transfer: Transfer) -> Bool {
        guard ["failed", "declined"].contains(transfer.state) else { return false }
        guard let item = outgoing.first(where: { $0.id == transfer.id }) else { return true }
        return item.retryFiles?.isEmpty != true && xiaomiPicker.allows(item.peer)
    }
    func outgoingTransfer(for peer: Peer) -> Transfer? { outgoing.first { $0.peer.id == peer.id }.flatMap { item in transfers.first { $0.id == item.id } } }
    var recipientFiles: [URL] { outgoing.first?.files ?? selectedFiles }
    var visiblePeers: [Peer] {
        let available = availablePeers
        let selected = outgoing.map(\.peer).map { peer in
            if peer.lyra != nil { return peer }
            return available.first { $0.id == peer.id } ?? peer
        }
        return sortedPickerPeers(Peer.pickerCandidates(available, excluding: selected) + selected)
    }
    @Published var selectedFiles: [URL] = []
    private var selectedPreserveOriginals = false
    private var canStartOutgoing: Bool {
        receiving && engineReady && !recipientFiles.isEmpty
            && !transfers.contains { $0.direction == "receive" && $0.active }
    }
    func canSend(to peer: Peer) -> Bool {
        canStartOutgoing && candidatePeers.contains { $0.id == peer.id && (!peer.isTemporary || $0 == peer) }
    }
    @Published var tab = 0
    @Published var bluetooth = L("Preparing Bluetooth", "正在准备蓝牙")
    @Published var error = ""
    @Published var petalRunning = false
    @Published var petalRepairing = false
    private var petalRecommendationPending = false
    private var petalRecommendationAlert: NSAlert?
    private var petalIsRunning: Bool {
        NSWorkspace.shared.runningApplications.contains { $0.bundleIdentifier == "com.EMUIInterconnect.app" }
    }
    private var compactName = false
    let receiving = true
    @Published private(set) var radiosAvailable = true
    var receiveSwitchIsOn: Bool { receiving && radiosAvailable && destinationReady }
    @Published var engineReady = false
    @Published var notificationsAllowed = false
    @Published private(set) var showProgressNotifications = UserDefaults.standard.object(forKey: "showProgressNotifications") as? Bool ?? true
    @Published var destination = UserDefaults.standard.string(forKey: "destination") ?? FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask)[0].path
    @Published private(set) var autoImportToPhotos = UserDefaults.standard.bool(forKey: "autoImportToPhotos")
    @Published private(set) var authorizingPhotosImport = false
    @Published private(set) var photosImportError = ""
    private var photosAuthorizationTask: Task<Void, Never>?
    private var photosImportGeneration = UUID()
    private var stoppedPhotosImports = Set<String>()
    private var photosImportTask: Task<Void, Never>?
    private var photosImportDependencies = PhotosImporter.Dependencies.system
    @Published private var pendingPhotosImports = 0
    @Published var startAtLogin = false
    private var window: NSWindow?
    private var transferWindow: NSWindow?
    private var item: NSStatusItem?
    private var recipientPanel: RecipientPanel?
    private var completedClickMonitors: [Any] = []
    private var menuTracking = false
    private var activity: NSObjectProtocol?
    private var peripheral: CBPeripheralManager?
    private var chars: [String: CBMutableCharacteristic] = [:]
    private var centrals: [String: CBCentral] = [:]
    private var notifyQueue: [(Data, String?)] = []
    private var writes: [String: Data] = [:]
    private var readValue = Data()
    private var process: Process?
    private var input: FileHandle?
    private var outputBuffer = Data()
    private var lastPeerUpdate: DispatchTime?
    private var timer: Timer?
    private var notificationCleanupTimer: Timer?
    private var progressNotificationGate = ProgressNotificationGate()
    private var dismissedProgressNotifications = Set<String>()
    private var serviceReady = false
    private var terminating = false
    private var restartCount = 0
    private var discoveryID = String(UUID().uuidString.replacingOccurrences(of: "-", with: "").prefix(6))
    private var advertisedName = ""
    private var configuredName = ""
    var deviceName: String { Host.current().localizedName ?? ProcessInfo.processInfo.hostName }
    var sharingName: String { customSharingName.isEmpty ? deviceName : customSharingName }
    var displayName: String {
        if compactName { return "A" }
        // Keep the protocol prefix and name inside a legacy BLE advertisement.
        var name = ""
        for character in sharingName {
            let next = name + String(character)
            if next.utf8.count > 15 { break }
            name = next
        }
        return name.isEmpty ? "Mac" : name
    }
    var busy: Bool { xiaomi.busy || xiaomiDeliveryTask != nil || authorizingPhotosImport || pendingPhotosImports > 0 || transfers.contains(where: \.active) }
    var activePhotosImports: [Transfer] { transfers.filter { $0.photosImport?.active == true } }
    var byteFormat: ByteCountFormatter { let f = ByteCountFormatter(); f.countStyle = .file; return f }

    func applicationDidFinishLaunching(_ notification: Notification) {
        observeXiaomi()
        connectVivoSuite()
        do { destination = try fileAccess.restoreDestination().path; destinationReady = true }
        catch { self.error = L("Choose the save folder again to allow receiving files.", "请重新选择保存文件夹，以允许接收文件。") }
        if let data = UserDefaults.standard.data(forKey: "history"), let history = try? JSONDecoder().decode([Transfer].self, from: data) { transfers = history }
        stopInterruptedPhotosImports()
        refreshPhotosAuthorization()
        removeLegacyHistoryOnce()
        refreshFinderSharing()
        if let finderSharing {
            Task {
                await finderSharing.registerIfNeeded(status: finderSharingStatus)
                refreshFinderSharing()
            }
        }
        setupMenus()
        setupNotifications()
        clearExpiredTransferNotifications()
        synchronizeXiaomiPreferences()
        collectXiaomiFiles()
        activity = ProcessInfo.processInfo.beginActivity(options: [.userInitiatedAllowingIdleSystemSleep], reason: L("Receive files from nearby devices", "接收附近设备的文件"))
        if #available(macOS 13, *) { startAtLogin = SMAppService.mainApp.status == .enabled }
        startEngine()
        peripheral = CBPeripheralManager(delegate: self, queue: nil)
        refreshEnvironment()
        updates.start(hasActiveTransfers: { [weak self] in self?.busy ?? false })
        timer = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.refreshEnvironment() }
        }
        NSWorkspace.shared.notificationCenter.addObserver(self, selector: #selector(xiaomiWillSleep), name: NSWorkspace.willSleepNotification, object: nil)
        NSWorkspace.shared.notificationCenter.addObserver(self, selector: #selector(woke), name: NSWorkspace.didWakeNotification, object: nil)
        if Bundle.main.object(forInfoDictionaryKey: "anDropShowSettingsOnLaunch") as? Bool == true { showSettings() }
        NSApp.servicesProvider = self
    }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool { showSettings(); return false }
    func applicationDidBecomeActive(_ notification: Notification) {
        refreshPhotosAuthorization()
        refreshFinderSharing()
    }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply { updates.installing && busy ? .terminateCancel : .terminateNow }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
    func applicationWillTerminate(_ notification: Notification) {
        dismissPetalRecommendation()
        clearDiscoveryRequests()
        stopCompletedRecipientDismissal()
        cancelOutgoingRetry()
        notificationCleanupTimer?.invalidate()
        diagnostics.finishCaptures()
        xiaomiDelivery.revoke()
        terminating = true; huaweiLAN.stop(); peripheral?.stopAdvertising(); input?.closeFile(); process?.terminate(); saveHistory()
        if vivoSuite.needsRestoreAtExit {
            // SIGTERM requests asynchronous cleanup. Give the engine time to
            // close its UDP socket before PC Suite tries to listen again.
            let until = ProcessInfo.processInfo.systemUptime + 2
            while process?.isRunning == true && ProcessInfo.processInfo.systemUptime < until {
                Thread.sleep(forTimeInterval: 0.02)
            }
            vivoSuite.restoreBeforeExit()
        }
        fileAccess.close()
    }
    func application(_ application: NSApplication, open urls: [URL]) {
        for url in urls {
            if url.isFileURL { addFiles([url]) }
            else if url.scheme == shareURLScheme, url.host == "share-failed" {
                // Never display arbitrary content from a URL handler.
                if let failure = ShareFailure(rawValue: url.lastPathComponent),
                   url.absoluteString == "\(shareURLScheme)://share-failed/\(failure.rawValue)" {
                    notifyShareFailure(failure)
                }
                return
            }
            else if url.scheme == shareURLScheme, url.host == "control" {
                // Legacy control URLs now open the ordinary settings window.
                showSettings()
                return
            }
            else if url.scheme == shareURLScheme, let parts = URLComponents(url: url, resolvingAgainstBaseURL: false), parts.host == "share" {
                guard let items = parts.queryItems, !items.isEmpty, items.allSatisfy({ $0.name == "bookmark" && $0.value != nil }) else {
                    notifyShareFailure(.empty); return
                }
                do { addFiles(try fileAccess.resolveShared(items.compactMap(\.value))) }
                catch { notifyShareFailure(.access); return }
            }
        }
        if !selectedFiles.isEmpty { showRecipients() }
    }
    func application(_ sender: NSApplication, openFiles filenames: [String]) {
        addFiles(filenames.map { URL(fileURLWithPath: $0) }); showRecipients(); sender.reply(toOpenOrPrint: .success)
    }
    // Finder Services supplies the selected file URLs directly, before the
    // Share menu's Automatic format can render HEIC photos as metadata-free PNGs.
    @objc func sendOriginalFiles(_ pasteboard: NSPasteboard, userData: String?, error serviceError: AutoreleasingUnsafeMutablePointer<NSString?>) {
        guard let urls = pasteboard.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL],
              !urls.isEmpty, urls.count <= 10_000 else {
            serviceError.pointee = L("Choose files to send.", "请选择要发送的文件。") as NSString
            return
        }
        addFiles(urls, preserveOriginals: true)
        showRecipients()
    }
    private func cancelXiaomiQRIfNeeded() {
        if !xiaomi.busy && ["start", "scan"].contains(xiaomi.phase) { xiaomi.cancelScan() }
    }
    @objc private func xiaomiWillSleep() {
        vivoSleeping = true
        clearDiscoveryRequests()
        clearPeers()
        command(["command": "observer_sleep", "value": true])
        cancelXiaomiQRIfNeeded()
    }
    @objc func woke() {
        vivoSleeping = false
        command(["command": "observer_sleep", "value": false])
        xiaomi.refresh()
        clearExpiredTransferNotifications(); clearPeers(); refreshEnvironment(); advertise()
    }
    private func setupMenus() {
        let menu = NSMenu(); let appItem = NSMenuItem(); menu.addItem(appItem)
        let appMenu = NSMenu(); appItem.submenu = appMenu
        appMenu.addItem(withTitle: L("About \(applicationDisplayName)", "关于 \(applicationDisplayName)"), action: #selector(about), keyEquivalent: "")
        appMenu.addItem(withTitle: L("Transfers", "传输"), action: #selector(showWindow), keyEquivalent: "")
        if updates.isAvailable { appMenu.addItem(withTitle: L("Check for Updates", "检查更新"), action: #selector(checkForUpdates), keyEquivalent: "") }
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: L("Quit \(applicationDisplayName)", "退出 \(applicationDisplayName)"), action: #selector(quit), keyEquivalent: "q")
        for entry in appMenu.items where entry.action != nil { entry.target = self }
        let editItem = NSMenuItem(); menu.addItem(editItem); let editMenu = NSMenu(title: L("Edit", "编辑")); editItem.submenu = editMenu
        editMenu.addItem(withTitle: L("Copy", "拷贝"), action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: L("Paste", "粘贴"), action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(.separator())
        let find = editMenu.addItem(withTitle: L("Search Settings", "搜索设置"), action: #selector(searchSettings), keyEquivalent: "f")
        find.target = self
        NSApp.mainMenu = menu
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item?.button?.image = NSImage(systemSymbolName: "paperplane", accessibilityDescription: applicationDisplayName)
        #if PR4_MULTI_BETA
        item?.button?.toolTip = applicationDisplayName
        #endif
        item?.button?.image?.isTemplate = true
        let statusMenu = NSMenu(); statusMenu.autoenablesItems = false; statusMenu.delegate = self; item?.menu = statusMenu
        rebuildMenu()
    }
    @objc func checkForUpdates() { updates.checkForUpdates() }
    @objc func about() {
        let alert = NSAlert()
        let description = L("File sharing for the Mutual Transfer Alliance (互传联盟) ecosystem.\nNo prior connection. Use the same Wi-Fi.\n\n© 2026 anDrop contributors\n\(LicenseInfo.licenses)\n\nNo warranty. Redistribution is permitted under these licenses.", "面向互传联盟生态的文件共享。\n无需预先连接，请使用同一 Wi-Fi。\n\n© 2026 anDrop contributors\n\(LicenseInfo.licenses)\n\n不提供担保。可按许可证条款再分发。")
        #if PR4_MULTI_BETA
        alert.messageText = applicationDisplayName
        alert.informativeText = applicationDisplayVersion + "\n\n" + description
        #else
        alert.messageText = "\(applicationDisplayName) \(applicationVersion)"
        alert.informativeText = description
        #endif
        alert.addButton(withTitle: L("Close", "关闭"))
        alert.addButton(withTitle: L("Licenses…", "许可证…"))
        alert.addButton(withTitle: L("Source Code…", "源代码…"))
        switch alert.runModal() {
        case .alertSecondButtonReturn: LicenseInfo.showLicenses()
        case .alertThirdButtonReturn: LicenseInfo.showSource()
        default: break
        }
    }
    @objc func quit() { NSApp.terminate(nil) }
    @objc func selectTrustedOnly() { changeTrustedOnly(true) }
    @objc func selectEveryone() { changeTrustedOnly(false) }
    func changeTrustedOnly(_ value: Bool) {
        trustedOnly = value; UserDefaults.standard.set(value, forKey: "trustedOnly"); configureEngine(); rebuildMenu()
    }
    func changeAutoAcceptTrusted(_ value: Bool) {
        autoAcceptTrusted = value; UserDefaults.standard.set(value, forKey: "autoAcceptTrusted"); configureEngine()
    }
    func changeProgressNotifications(_ value: Bool) {
        guard showProgressNotifications != value else { return }
        showProgressNotifications = value
        UserDefaults.standard.set(value, forKey: "showProgressNotifications")
        progressNotificationGate = ProgressNotificationGate()
        if value {
            for transfer in transfers {
                if let progress = transfer.photosImport, progress.active {
                    updatePhotosImport(transfer.id, progress: progress)
                } else if transfer.state == "transferring" || transfer.state == "confirming" {
                    updateTransferProgressNotification(transfer)
                }
            }
        } else {
            let center = UNUserNotificationCenter.current()
            center.getDeliveredNotifications { [weak self] notifications in
                let ids = notifications.filter {
                    ["manage", "photos-importing"].contains($0.request.content.categoryIdentifier)
                }.map { $0.request.identifier }
                Task { @MainActor [weak self] in
                    guard self?.showProgressNotifications == false else { return }
                    UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: ids)
                }
            }
            center.getPendingNotificationRequests { [weak self] requests in
                let ids = requests.filter {
                    ["manage", "photos-importing"].contains($0.content.categoryIdentifier)
                }.map { $0.identifier }
                Task { @MainActor [weak self] in
                    guard self?.showProgressNotifications == false else { return }
                    UNUserNotificationCenter.current().removePendingNotificationRequests(withIdentifiers: ids)
                }
            }
        }
    }
    func changeAutoImportToPhotos(_ value: Bool) {
        photosImportError = ""
        if !value {
            photosImportGeneration = UUID()
            photosAuthorizationTask?.cancel()
            authorizingPhotosImport = false
            autoImportToPhotos = false
            UserDefaults.standard.set(false, forKey: "autoImportToPhotos")
            updates.transferStateDidChange()
            return
        }
        guard !autoImportToPhotos, !authorizingPhotosImport else { return }
        let generation = photosImportGeneration
        authorizingPhotosImport = true
        photosAuthorizationTask = Task { [weak self] in
            guard let self else { return }
            let status = await self.photosImportDependencies.authorize()
            guard !Task.isCancelled, generation == self.photosImportGeneration else { return }
            self.authorizingPhotosImport = false
            self.autoImportToPhotos = PhotosImporter.isAuthorized(status)
            UserDefaults.standard.set(self.autoImportToPhotos, forKey: "autoImportToPhotos")
            if !self.autoImportToPhotos { self.photosImportError = self.photosPermissionMessage }
            self.updates.transferStateDidChange()
        }
    }
    private var photosPermissionMessage: String {
        L("Allow anDrop to add photos and videos in System Settings → Privacy & Security → Photos to enable automatic import.",
          "请在“系统设置 → 隐私与安全性 → 照片”中允许 anDrop 添加照片和视频，再开启自动导入。")
    }
    private func refreshPhotosAuthorization() {
        guard autoImportToPhotos, !PhotosImporter.isAuthorized(photosImportDependencies.status()) else { return }
        changeAutoImportToPhotos(false)
        photosImportError = photosPermissionMessage
    }
    private func stopInterruptedPhotosImports() {
        var changed = false
        for index in transfers.indices where transfers[index].photosImport?.active == true {
            transfers[index].photosImport?.phase = .stopped
            changed = true
        }
        if changed { saveHistory() }
    }
    func stopPhotosImport(_ transfer: Transfer) {
        guard transfer.photosImport?.active == true else { return }
        stoppedPhotosImports.insert(transfer.id)
    }
    var knownDevices: [RememberedDevice] {
        var seen = Set<String>()
        let history = transfers.compactMap { transfer -> RememberedDevice? in
            guard transfer.direction == "receive", transfer.state == "complete", let id = transfer.deviceIdentifier, ReceiveAccessPolicy.persistentID(id) else { return nil }
            return RememberedDevice(id: id, name: transfer.peer, kind: transfer.deviceKind, brand: transfer.deviceBrand)
        }
        return (rememberedDevices + history).filter { ReceiveAccessPolicy.persistentID($0.id) && !forgottenDeviceIdentifiers.contains($0.id) && seen.insert($0.id).inserted }.map { device in
            var result = device
            let detailed = history.first { $0.id == device.id && $0.kind != nil }
            result.kind = result.kind ?? detailed?.kind
            result.brand = result.brand ?? detailed?.brand
            return result
        }
    }
    func setTrusted(_ device: RememberedDevice, trusted: Bool) {
        if trusted {
            guard knownDevices.contains(where: { $0.id == device.id }) else { return }
            if !trustedDevices.contains(where: { $0.id == device.id }) { trustedDevices.append(device) }
        } else { trustedDevices.removeAll { $0.id == device.id } }
        if let data = try? JSONEncoder().encode(trustedDevices) { UserDefaults.standard.set(data, forKey: "trustedDevices") }
        configureEngine()
    }
    func forgetDevice(_ device: RememberedDevice) {
        setTrusted(device, trusted: false)
        rememberedDevices.removeAll { $0.id == device.id }
        forgottenDeviceIdentifiers.insert(device.id)
        UserDefaults.standard.set(Array(forgottenDeviceIdentifiers), forKey: "forgottenDeviceIdentifiers")
        if let data = try? JSONEncoder().encode(rememberedDevices) { UserDefaults.standard.set(data, forKey: "rememberedDevices") }
    }
    @objc func pickAndSend() { chooseFiles(); if !selectedFiles.isEmpty { showRecipients() } }
    @objc func showSendProgress() { showRecipients() }
    @objc func cancelMenu(_ sender: NSMenuItem) { if let id = sender.representedObject as? String, let t = transfers.first(where: { $0.id == id }) { cancel(t) } }
    @objc func diagnosticsMenu(_ sender: NSMenuItem) { showDiagnostics(for: sender.representedObject as? String) }
    @objc func revealMenu(_ sender: NSMenuItem) { if let id = sender.representedObject as? String, let t = transfers.first(where: { $0.id == id }) { reveal(t) } }
    @objc func acceptMenu(_ sender: NSMenuItem) { if let id = sender.representedObject as? String, let t = transfers.first(where: { $0.id == id }) { decide(t, accept: true) } }
    @objc func declineMenu(_ sender: NSMenuItem) { if let id = sender.representedObject as? String, let t = transfers.first(where: { $0.id == id }) { decide(t, accept: false) } }
    func menuWillOpen(_ menu: NSMenu) { refreshFinderSharing(); rebuildMenu(); menuTracking = true }
    func menuDidClose(_ menu: NSMenu) { menuTracking = false }
    private func rebuildMenu() {
        guard !menuTracking, let menu = item?.menu else { return }
        menu.removeAllItems()
        func add(_ title: String, _ selector: Selector? = nil, id: String? = nil) {
            let row = NSMenuItem(title: title, action: selector, keyEquivalent: ""); row.target = self; row.representedObject = id; row.isEnabled = selector != nil; menu.addItem(row)
        }
        add(L("Trusted Devices Only", "仅限受信任的设备"), #selector(selectTrustedOnly)); menu.items.last?.state = trustedOnly ? .on : .off
        add(L("Everyone", "所有人"), #selector(selectEveryone)); menu.items.last?.state = trustedOnly ? .off : .on
        add(receiving ? L("Discoverable as: \(displayName)", "显示名称：\(displayName)") : L("Sharing is off", "文件共享已关闭"))
        refreshDiscoveryMenu()
        if petalRunning { add(L("Petal coexistence · Experimental", "与鸿蒙星河互联同时运行 · 实验性支持")); add(L("Repair Discovery with Petal", "修复与鸿蒙星河互联的发现冲突"), #selector(repairPetal)); menu.items.last?.isEnabled = !busy && !petalRepairing }
        menu.addItem(.separator()); add(L("Send Files", "发送文件"), #selector(pickAndSend)); menu.items.last?.isEnabled = receiving && !busy
        if finderSharingStatus == .needsSetup {
            add(L("Add \(applicationDisplayName) to Finder’s Share Menu", "将 \(applicationDisplayName) 添加到访达共享菜单"), #selector(openFinderSharingSettings))
        }
        for t in transfers.filter(\.active) {
            menu.addItem(.separator())
            let progress = t.state == "transferring" ? t.progress.percent.map { " \($0)%" } ?? "" : ""
            add("\(t.peer) — \(t.label)\(progress)")
            if t.direction == "send", outgoing.contains(where: { $0.id == t.id }) { add(L("Show Progress", "查看进度"), #selector(showSendProgress)) }
            if t.state == "request" { add(L("Accept \(fileCountLabel(t.count))", "接收 \(t.count) 个文件"), #selector(acceptMenu(_:)), id: t.id); add(L("Decline", "拒绝"), #selector(declineMenu(_:)), id: t.id) }
            else { add(L("Cancel This Transfer", "取消此次传输"), #selector(cancelMenu(_:)), id: t.id) }
        }
        for t in transfers {
            guard let progress = t.photosImport, progress.active else { continue }
            menu.addItem(.separator())
            add("\(t.peer) — \(progress.label(chinese: appLanguage() == "zh"))")
            add(L("Stop Photos Import", "停止导入照片"), #selector(stopPhotosImportMenu(_:)), id: t.id)
        }
        let recent = transfers.filter { !$0.active && $0.photosImport?.active != true }.prefix(8)
        if !recent.isEmpty {
            menu.addItem(.separator())
            let row = NSMenuItem(title: L("Recent Transfers", "最近传输"), action: nil, keyEquivalent: ""); let submenu = NSMenu(); row.submenu = submenu
            for t in recent {
                let label = "\(t.historyName) — \(t.label)" + (t.photosImport.map { " · " + $0.label(chinese: appLanguage() == "zh") } ?? "")
                let entry = NSMenuItem(title: label, action: t.state == "failed" ? #selector(diagnosticsMenu(_:)) : (t.paths.isEmpty ? nil : #selector(revealMenu(_:))), keyEquivalent: ""); entry.target = self; entry.representedObject = t.id
                entry.image = NSImage(systemSymbolName: t.historySymbol, accessibilityDescription: t.direction == "send" ? L("Sent", "已发送") : L("Received", "已接收"))
                entry.image?.size = NSSize(width: 18, height: 18)
                submenu.addItem(entry)
            }
            menu.addItem(row)
        }
        if !error.isEmpty { menu.addItem(.separator()); add(String(error.prefix(100))) }
        menu.addItem(.separator()); add(L("Settings", "设置"), #selector(showSettings))
        add(L("Logs & Feedback…", "日志与反馈…"), #selector(diagnosticsMenu(_:)))
        if updates.isAvailable {
            add(L("Check for Updates", "检查更新"), #selector(checkForUpdates))
            menu.items.last?.isEnabled = !busy && (updates.canCheck || updates.readyVersion != nil)
        }
        add(L("Quit \(applicationDisplayName)", "退出 \(applicationDisplayName)"), #selector(quit))
    }
    @objc func repairPetal() {
        guard !petalRepairing, !busy, let petal = NSWorkspace.shared.runningApplications.first(where: { $0.bundleIdentifier == "com.EMUIInterconnect.app" }), let url = petal.bundleURL else { return }
        petalRepairing = true; compactName = true; peripheral?.stopAdvertising(); advertisedName = ""
        NSApp.setActivationPolicy(.regular)
        NSApp.activate(ignoringOtherApps: true)
        guard petal.terminate() else { petalRepairing = false; advertise(); error = L("Please quit and reopen Petal to restore discovery.", "请退出并重新打开鸿蒙星河互联，以恢复设备发现。"); return }
        Task { @MainActor in
            for _ in 0..<100 {
                if petal.isTerminated { break }
                try? await Task.sleep(nanoseconds: 100_000_000)
            }
            if petal.isTerminated {
                try? await Task.sleep(nanoseconds: 700_000_000)
                // Foreground priority is evaluated when the advertisement is registered.
                // The user may have switched apps while Petal was closing.
                NSApp.activate(ignoringOtherApps: true)
                try? await Task.sleep(nanoseconds: 200_000_000)
                advertise()
                try? await Task.sleep(nanoseconds: 1_000_000_000)
                let configuration = NSWorkspace.OpenConfiguration()
                configuration.activates = false
                do { _ = try await NSWorkspace.shared.openApplication(at: url, configuration: configuration); error = "" }
                catch { self.error = L("Please reopen Petal Interconnect.", "请重新打开鸿蒙星河互联。") }
            } else { error = L("Petal is still open. Finish any transfer, then try again.", "鸿蒙星河互联仍在运行。请完成传输后重试。") }
            try? await Task.sleep(nanoseconds: 2_000_000_000)
            petalRepairing = false; advertise(); refreshEnvironment()
        }
    }
    @objc func showWindow() {
        if transferWindow == nil {
            let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 460, height: 480), styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false)
            w.title = L("\(applicationDisplayName) Transfers", "\(applicationDisplayName) 传输"); w.isReleasedWhenClosed = false
            w.contentMinSize = NSSize(width: 380, height: 260)
            w.contentView = NSHostingView(rootView: TransferListView(model: self)); w.center(); transferWindow = w
        }
        transferWindow?.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true)
    }
    private func refreshRadioAvailability() {
        let available = peripheral?.state == .poweredOn && (CWWiFiClient.shared().interface()?.powerOn() ?? false)
        if radiosAvailable != available {
            radiosAvailable = available
            configureEngine(); advertise()
            if !available { clearPeers() }
        }
    }
    private func refreshFinderSharing() {
        let status = finderSharing?.status ?? .missing
        if finderSharingStatus != status { finderSharingStatus = status }
    }
    @objc func openFinderSharingSettings() {
        // The in-app instructions also work if macOS cannot open the settings pane.
        if !NSWorkspace.shared.open(FinderSharing.settingsURL()) {
            settingsPane = .general
            showSettings()
        }
    }
    @objc private func searchSettings() {
        showSettings()
        settingsSearchRequest += 1
    }
    @objc func showSettings() {
        refreshFinderSharing()
        if window == nil {
            let w = SettingsView.makeWindow(model: self)
            w.center()
            w.delegate = self
            window = w
        }
        window?.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true)
    }
    func closeRecipients() { recipientPanel?.close() }
    func cancelOrCloseRecipients() {
        let wasRetrying = !pendingRetryIDs.isEmpty
        cancelOutgoingRetry()
        let active = outgoingTransfers.filter(\.active)
        for transfer in active { cancel(transfer) }
        if active.isEmpty && !wasRetrying { closeRecipients() }
    }
    private func prepareRecipientPanel() {
        if recipientPanel == nil {
            let panel = RecipientPanel(contentRect: NSRect(x: 0, y: 0, width: 460, height: 280), styleMask: [.borderless], backing: .buffered, defer: false)
            panel.title = L("Choose a Recipient", "选择接收设备"); panel.isReleasedWhenClosed = false; panel.hidesOnDeactivate = false; panel.delegate = self
            panel.isOpaque = false; panel.backgroundColor = .clear; panel.hasShadow = true
            panel.animationBehavior = .none
            panel.isMovableByWindowBackground = true
            panel.isFloatingPanel = false; panel.level = .normal
            let hosting = NSHostingController(rootView: RecipientView(model: self))
            hosting.sizingOptions = []
            panel.contentViewController = hosting
            recipientPanel = panel
        }
        // Measure the current state before ordering the panel in. A reused
        // panel can still have the size of the previous device grid.
        if let panel = recipientPanel, !panel.isVisible,
           let hosting = panel.contentViewController as? NSHostingController<RecipientView> {
            let size = hosting.sizeThatFits(in: CGSize(width: 460, height: CGFloat.greatestFiniteMagnitude))
            resizeRecipientPanel(to: size, beforeShowing: true)
        }
    }
    func showRecipients() {
        if recipientPanel?.isVisible != true { clearPeers() }
        clearDiscoveryRequests()
        peers.removeAll(where: \.isVivoSuite)
        command(["command": "scan", "value": true, "refresh": true])
        let firstPresentation = recipientPanel == nil
        prepareRecipientPanel()
        if firstPresentation { recipientPanel?.center() }
        recipientPanel?.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true)
        updateCompletedRecipientDismissal()
    }
    func pickerAlias(for peer: Peer) -> String? {
        guard !peerAliases.isEmpty else { return nil }
        return peer.pickerRoutes(in: peers).lazy.compactMap { self.peerAliases[$0.aliasKey] }.first { !$0.isEmpty }
    }
    func peerTitle(_ peer: Peer) -> String {
        pickerAlias(for: peer) ?? peer.title(aliases: [:], chinese: appLanguage() == "zh")
    }
    func peerSubtitle(_ peer: Peer) -> String {
        if let route = xiaomiRouteLabel(peer) { return L("Xiaomi", "小米") + " · " + route }
        return peer.details(excluding: peerTitle(peer), chinese: appLanguage() == "zh")
    }
    func xiaomiRouteLabel(_ peer: Peer) -> String? {
        switch XiaomiGuestPicker.route(for: peer) {
        case .account: L("Same account", "同账号")
        case .guest: L("Guest", "访客")
        case nil: nil
        }
    }
    func peerIsAmbiguous(_ peer: Peer) -> Bool {
        let chinese = appLanguage() == "zh"
        let title = peerTitle(peer), label = peer.deviceLabel(chinese: chinese)
        return visiblePeers.contains {
            $0.pickerIdentity != peer.pickerIdentity && xiaomiRouteLabel($0) == xiaomiRouteLabel(peer)
                && peerTitle($0) == title && $0.deviceLabel(chinese: chinese) == label
        }
    }
    private var xiaomiPicker: XiaomiGuestPicker {
        XiaomiGuestPicker(accountReady: xiaomi.unifiedSignedIn && !xiaomi.switching,
                          guestReady: engineReady)
    }
    // The chosen peer, including its transport, stays with the transfer and
    // its retries. Selecting another device does not change that choice.
    var supportedRecipients: [Peer] {
        xiaomiPicker.recipients(publicPeers: peers, accountPeers: xiaomi.peers)
            .filter { !($0.kind == .computer && $0.brand == "Apple") }
    }
    private var availablePeers: [Peer] {
        hiddenDevices.visible(supportedRecipients).filter { !$0.isVivoSuite || (canUseVivo && outgoing.isEmpty) }
    }
    var candidatePeers: [Peer] { Peer.pickerCandidates(availablePeers, excluding: outgoing.map(\.peer)) }
    private func pickerSortKey(_ peer: Peer) -> String {
        if let route = XiaomiGuestPicker.route(for: peer) {
            return L("Xiaomi", "小米") + (route == .account ? "0" : "1") + peerTitle(peer)
        }
        return peerSubtitle(peer) + peerTitle(peer)
    }
    private func sortedPickerPeers(_ peers: [Peer]) -> [Peer] {
        peers.sorted { lhs, rhs in
            let left = pickerSortKey(lhs), right = pickerSortKey(rhs)
            let order = left.localizedStandardCompare(right)
            if order != .orderedSame { return order == .orderedAscending }
            let leftKey = lhs.lyra?.group ?? lhs.id, rightKey = rhs.lyra?.group ?? rhs.id
            return leftKey == rightKey ? lhs.id < rhs.id : leftKey < rightKey
        }
    }
    var maximumRecipientGridHeight: CGFloat {
        let visibleHeight = recipientPanel?.screen?.visibleFrame.height ?? NSScreen.main?.visibleFrame.height ?? 720
        return min(300, max(96, visibleHeight - 220))
    }
    func resizeRecipientPanel(to size: CGSize, beforeShowing: Bool = false) {
        guard let panel = recipientPanel, beforeShowing || panel.isVisible, size.width > 0, size.height > 0 else { return }
        let screen = panel.screen?.visibleFrame ?? NSScreen.main?.visibleFrame ?? panel.frame
        let width = min(ceil(size.width), screen.width - 24)
        let height = min(ceil(size.height), screen.height - 24)
        guard abs(panel.frame.width - width) > 0.5 || abs(panel.frame.height - height) > 0.5 else { return }
        var origin = NSPoint(x: panel.frame.minX, y: panel.frame.maxY - height)
        origin.x = min(max(origin.x, screen.minX + 12), screen.maxX - width - 12)
        origin.y = min(max(origin.y, screen.minY + 12), screen.maxY - height - 12)
        panel.setFrame(NSRect(origin: origin, size: NSSize(width: width, height: height)), display: !beforeShowing, animate: false)
    }
    func renamePeer(_ peer: Peer) {
        guard !busy else { return }
        renamingPeer = peer
    }
    func savePeerName(_ text: String, for peer: Peer) -> Bool {
        guard let name = Peer.normalizedAlias(text) else { return false }
        for route in peer.pickerRoutes(in: peers) {
            peerAliases[route.aliasKey] = name.isEmpty ? nil : name
        }
        UserDefaults.standard.set(peerAliases, forKey: "peerAliases")
        renamingPeer = nil
        return true
    }
    func hidePeer(_ peer: Peer) {
        guard !busy else { return }
        hiddenDevices.hide(peer, matching: peers)
        saveHiddenDevices()
        if renamingPeer?.id == peer.id { renamingPeer = nil }
    }
    func showHiddenDevice(_ device: HiddenDevice) {
        guard !busy else { return }
        hiddenDevices.show(device)
        saveHiddenDevices()
    }
    private func saveHiddenDevices() {
        if let data = try? JSONEncoder().encode(hiddenDevices) { UserDefaults.standard.set(data, forKey: "hiddenRecipients") }
    }
    private func stopCompletedRecipientDismissal() {
        for monitor in completedClickMonitors { NSEvent.removeMonitor(monitor) }
        completedClickMonitors.removeAll()
    }
    private func closeCompletedRecipients() {
        guard recipientPanel?.isVisible == true, outgoingComplete else { return }
        closeRecipients()
    }
    private func updateCompletedRecipientDismissal() {
        stopCompletedRecipientDismissal()
        guard recipientPanel?.isVisible == true, outgoingComplete else { return }
        let clicks: NSEvent.EventTypeMask = [.leftMouseDown, .rightMouseDown, .otherMouseDown]
        if let monitor = NSEvent.addLocalMonitorForEvents(matching: clicks, handler: { [weak self] event in
            MainActor.assumeIsolated {
                if let self, event.window !== self.recipientPanel { self.closeCompletedRecipients() }
            }
            return event
        }) { completedClickMonitors.append(monitor) }
        if let monitor = NSEvent.addGlobalMonitorForEvents(matching: clicks, handler: { [weak self] _ in
            MainActor.assumeIsolated { self?.closeCompletedRecipients() }
        }) { completedClickMonitors.append(monitor) }
    }
    func windowDidResignKey(_ notification: Notification) {
        if let resigned = notification.object as? NSWindow, resigned === recipientPanel { closeCompletedRecipients() }
    }
    func windowWillClose(_ notification: Notification) {
        if let closed = notification.object as? NSWindow, closed === window {
            cancelXiaomiQRIfNeeded()
            stopDeveloperTrace()
        }
        if let closed = notification.object as? NSWindow, closed === petalRecommendationAlert?.window {
            dismissPetalRecommendation()
        }
        if let closed = notification.object as? NSWindow, closed === recipientPanel {
            stopCompletedRecipientDismissal(); cancelOutgoingRetry(); renamingPeer = nil
            clearPeers(); command(["command": "scan", "value": false])
            if !outgoingActive { outgoing = []; selectedFiles = [] }
        }
    }
    // Peer snapshots repeat while scanning. Record only a change in the
    // picker's decision, without including the rows or their identifiers.
    private var lastVivoPickerCode: String?
    private func recordVivoPicker(_ code: String) {
        guard lastVivoPickerCode != code else { return }
        lastVivoPickerCode = code
        let event = ["event": "diagnostic", "phase": "discovery", "detail": code]
        diagnostics.record(event)
        developerTrace.engine(event)
    }

    private func clearPeers() {
        if lastVivoPickerCode != "lan_vivo_ui_inactive" { lastVivoPickerCode = nil }
        developerTrace.discovered([])
        nearbyHint = nil; nearbyBrands = []; peers = []; lastPeerUpdate = nil
    }
    private func expirePeerUpdates() {
        if let lastPeerUpdate, DispatchTime.now() >= lastPeerUpdate + .seconds(6) { clearPeers() }
    }
    private func failInterruptedTransfers(code: Int) {
        developerTrace.radio(.engineStopped)
        for transfer in transfers.filter(\.active) where !xiaomi.owns(transfer.id) {
            let failure: [String: Any] = ["event": "diagnostic", "transfer_id": transfer.id,
                                         "detail": "engine_stopped", "errno": code]
            developerTrace.engine(failure)
            diagnostics.record(failure)
            updateTransfer(["id": transfer.id, "state": "failed", "detail": L("The connection restarted. Please try again.", "连接已重新启动，请重试。")])
        }
        stopDeveloperTrace()
    }

    private func startEngine() {
        receiveOffers.removeAll()
        clearPeers(); outputBuffer.removeAll()
        guard let resource = Bundle.main.resourceURL else { return }
        let executable = resource.appendingPathComponent("Engine/anDropEngine")
        let p = Process(); p.executableURL = executable
        // Python's Path.home()/tempfile must use this app's container too.
        var environment = ProcessInfo.processInfo.environment
        environment["HOME"] = NSHomeDirectory()
        environment["TMPDIR"] = NSTemporaryDirectory()
        environment["ANDROP_BUNDLE_ID"] = Bundle.main.bundleIdentifier
        environment["ANDROP_SANDBOXED"] = "1"
        p.environment = environment
        let stdin = Pipe(); let stdout = Pipe(); let stderr = Pipe()
        p.standardInput = stdin; p.standardOutput = stdout; p.standardError = stderr
        input = stdin.fileHandleForWriting
        stdout.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil; return }
            Task { @MainActor [weak self] in self?.consume(data) }
        }
        // Keep protocol data off system logs; unexpected errors are surfaced by termination state.
        stderr.fileHandleForReading.readabilityHandler = { handle in
            if handle.availableData.isEmpty { handle.readabilityHandler = nil }
        }
        p.terminationHandler = { [weak self] proc in
            let code = proc.terminationStatus
            Task { @MainActor [weak self] in
                guard let self, !self.terminating else { return }
                guard self.process === proc else { return }
                self.engineReady = false
                self.clearDiscoveryRequests()
                self.failInterruptedTransfers(code: Int(code))
                self.clearPeers()
                self.error = L("Sharing service stopped (\(code))", "共享服务已停止（\(code)）")
                self.saveHistory()
                if self.restartCount < 2 { self.restartCount += 1; self.startEngine() }
            }
        }
        do { try p.run(); process = p; configureEngine() }
        catch { self.error = L("Could not start sharing: \(error.localizedDescription)", "无法启动共享：\(error.localizedDescription)") }
    }
    @discardableResult
    func command(_ value: [String: Any]) -> Bool {
        guard let input, let bytes = try? JSONSerialization.data(withJSONObject: value) else { return false }
        do { try input.write(contentsOf: bytes + Data([10])); return true }
        catch { self.error = L("Could not connect to the sharing service.", "无法连接到共享服务。"); return false }
    }
    func configureEngine() {
        // The engine starts with discovery disabled until the first configure.
        // Reserve the port for PC Suite before that command can start a listener.
        command(["command": "vivo_hold", "value": !vivoSuite.portIsOurs])
        configuredName = sharingName
        var configuration: [String: Any] = ["command": "configure", "name": configuredName, "language": appLanguage(), "trusted_only": trustedOnly, "auto_accept_trusted": autoAcceptTrusted, "trusted_ids": trustedDevices.map(\.id), "huawei_enabled": receiving && destinationReady]
        if destinationReady {
            do {
                let url = URL(fileURLWithPath: destination)
                // Downloads is already granted to host and inherited children.
                // Issuing an unnecessary extension can block first launch.
                if FileAccess.needsDestinationGrant(url) {
                    configuration["destination_bookmark"] = try FileBookmarks.encode(url)
                }
                configuration["destination"] = destination
            } catch {
                destinationReady = false
                configuration["huawei_enabled"] = false
                self.error = L("Choose the save folder again to allow receiving files.", "请重新选择保存文件夹，以允许接收文件。")
            }
        }
        synchronizeXiaomiPreferences()
        if receiving && destinationReady && !trustedOnly && !awaitingXiaomiRelink && xiaomi.allowsPublicDiscovery { configuration["lyra_name"] = displayName }
        if !receiveSwitchIsOn || trustedOnly {
            clearDiscoveryRequests()
            peers.removeAll(where: \.isVivoSuite)
            labMode = ""
            labStatus = ""
            labPeers = []
        }
        command(configuration)
        command(["command": "enabled", "value": receiveSwitchIsOn])
    }
    private func consume(_ data: Data) {
        outputBuffer.append(data)
        if outputBuffer.count > 4_194_304 { outputBuffer.removeAll(); error = L("The sharing service returned an invalid response.", "共享服务返回了无效响应。"); return }
        while let end = outputBuffer.firstIndex(of: 10) {
            let line = outputBuffer[..<end]; outputBuffer.removeSubrange(...end)
            guard let value = try? JSONSerialization.jsonObject(with: line) as? [String: Any], let event = value["event"] as? String else { continue }
            if event == "lab" { labEvent(value); continue }
            if event == "vivo_released" {
                if let token = value["token"] as? String, pendingVivoRelease == token { pendingVivoRelease = nil }
                continue
            }
            if event == "honor_candidates" { updateHonorRequests(value["candidates"]); continue }
            if event == "honor_progress" { updateHonorStatus(value["code"] as? String ?? ""); continue }
            if event == "vivo_candidates" { updateVivoRequests(value["candidates"]); continue }
            if event == "vivo_progress" { updateVivoStatus(value["code"] as? String ?? ""); continue }
            if event == "vivo_listener" { updateVivoListener(value["code"] as? String ?? ""); continue }
            if event == "wire_trace" {
                if let session = developerTrace.session, value["session"] as? String == session,
                   let text = value["text"] as? String { developerTrace.capture(text) }
                continue
            }
            if event == "ble_trace" { developerTrace.consume(value); continue }
            if event != "transfer" { developerTrace.engine(value) }
            diagnostics.record(value)
            if ["ready", "peers", "scan_status", "error", "transfer", "diagnostic"].contains(event) {
                let folder = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("anDrop")
                try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
                var summary: [String: Any] = ["event": event, "time": Date().ISO8601Format(), "bluetooth": bluetooth, "advertising": peripheral?.isAdvertising ?? false, "advertisedName": advertisedName, "error": error]
                if event == "peers" { summary["count"] = (value["peers"] as? [Any])?.count ?? 0 }
                else if event == "transfer" { summary["id"] = value["id"]; summary["state"] = value["state"]; summary["detail"] = value["detail"]; summary["completed"] = value["completed"]; summary["total"] = value["total"] }
                else { summary["detail"] = value["detail"]; for key in ["phase", "attempt", "error_type", "errno"] { summary[key] = value[key] } }
                if let data = try? JSONSerialization.data(withJSONObject: summary) {
                    let url = folder.appendingPathComponent("status.json")
                    try? data.write(to: url, options: .atomic)
                    if event == "transfer" { try? data.write(to: folder.appendingPathComponent("last-transfer.json"), options: .atomic) }
                    if event == "diagnostic" { try? data.write(to: folder.appendingPathComponent("last-protocol.json"), options: .atomic) }
                    try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
                }
            }
            switch event {
            case "ready":
                if let session = developerTrace.session, !engineReady {
                    command(["command": "ble_trace", "session": session, "local": developerTrace.includeLocal, "raw": developerTrace.detailed])
                }
                engineReady = true
                if destinationReady { error = "" }
                advertise()
                if recipientPanel?.isVisible == true { command(["command": "scan", "value": true]) }
            case "ble_read":
                if let obj = value["value"] { readValue = (try? JSONSerialization.data(withJSONObject: obj)) ?? Data() }
            case "ble_notify":
                if let encoded = value["data"] as? String, let bytes = Data(base64Encoded: encoded) { notifyQueue.append((bytes, value["central"] as? String)); flushNotifications() }
            case "peers":
                let hasVivo = value["vivo_requests"] != nil
                guard recipientPanel?.isVisible == true, receiving, engineReady else {
                    if hasVivo { recordVivoPicker("lan_vivo_ui_inactive") }
                    clearPeers()
                    continue
                }
                lastPeerUpdate = .now()
                nearbyBrands = value["brand_hints"] as? [String] ?? []
                let honor = value["honor_visibility"] as? [String] ?? []
                if honor.contains("honor_limited") {
                    nearbyHint = L("Set HONOR Share to Everyone temporarily, then search again.", "请将荣耀分享临时设为所有人可见，再重新搜索。")
                } else if !honor.isEmpty {
                    nearbyHint = L("HONOR detected. Keep the phone unlocked with Bluetooth and HONOR Share on. LAN discovery alone cannot send files.", "已发现荣耀设备。请保持手机解锁并开启蓝牙和荣耀分享，仅局域网发现无法发送文件。")
                } else if value["onehop"] as? Bool == true {
                    nearbyHint = L("Huawei OneHop detected. Enable Huawei Share on the phone to look for a file receiver.", "检测到华为一碰传。请在手机上开启华为分享，查找可接收文件的设备。")
                } else { nearbyHint = nil }
                var detected = (value["peers"] as? [[String: String]] ?? []).compactMap(Peer.init(advertisement:))
                var vivoIssue: String?
                if hasVivo {
                    if !outgoing.isEmpty || busy {
                        vivoIssue = "lan_vivo_ui_busy"
                    } else if !canUseVivo {
                        vivoIssue = "lan_vivo_ui_unavailable"
                    } else {
                        let suite = Peer.vivoSuitePeers(value["vivo_requests"] as? [[String: String]] ?? [])
                        if suite.isEmpty { vivoIssue = "lan_vivo_ui_invalid" }
                        detected += suite
                    }
                }
                peers = detected
                if let vivoIssue {
                    recordVivoPicker(vivoIssue)
                } else if hasVivo {
                    let count = candidatePeers.filter(\.isVivoSuite).count
                    recordVivoPicker(count == 0 ? "lan_vivo_ui_filtered" : "lan_vivo_ui_\(count)")
                } else if lastVivoPickerCode != nil {
                    recordVivoPicker("lan_vivo_ui_0")
                }
                developerTrace.discovered(peers)
                attemptOutgoingRetry()
            case "transfer": updateTransfer(value)
            case "huawei_discovery":
                if value["enabled"] as? Bool == true { huaweiLAN.start() } else { huaweiLAN.stop() }
            case "huawei_datagram":
                if let host = value["host"] as? String, let data = value["data"] as? String { huaweiLAN.send(host: host, encoded: data) }
            case "scan_status":
                clearPeers(); error = value["detail"] as? String ?? L("Check Bluetooth.", "请检查蓝牙。"); rebuildMenu()
            case "error": error = value["detail"] as? String ?? L("Something went wrong.", "发生错误。"); rebuildMenu()
            default: break
            }
        }
    }
    private func updateTransfer(_ obj: [String: Any], attemptedFiles: [URL]? = nil) {
        guard let id = obj["id"] as? String else { return }
        let index: Int
        if let found = transfers.firstIndex(where: { $0.id == id }) { index = found }
        else { transfers.insert(Transfer(id: id), at: 0); index = 0 }
        let previous = transfers[index].state
        let previousPeer = transfers[index].peer
        if let v = obj["direction"] as? String { transfers[index].direction = v }
        if let v = obj["peer"] as? String { transfers[index].peer = v }
        if let v = obj["state"] as? String { transfers[index].state = v }
        if let v = obj["name"] as? String { transfers[index].name = v }
        if let v = obj["count"] as? Int { transfers[index].count = v }
        if let v = obj["total"] as? Int64 { transfers[index].total = v }
        if let v = obj["completed"] as? Int64 { transfers[index].completed = v }
        if let v = obj["detail"] as? String { transfers[index].detail = v }
        if obj["xiaomi_guest_fallback"] as? Bool == true { transfers[index].xiaomiGuestFallback = true }
        if let files = obj["files"] as? [[String: Any]] { transfers[index].paths = files.compactMap { $0["path"] as? String } }
        if let identifier = obj["device_identifier"] as? String {
            if ReceiveAccessPolicy.persistentID(identifier) { transfers[index].deviceIdentifier = identifier }
            else if let uuid = UUID(uuidString: identifier) { transfers[index].deviceIdentifier = uuid.uuidString }
        }
        if let identifier = obj["transport_identifier"] as? String, let uuid = UUID(uuidString: identifier) { transfers[index].transportIdentifier = uuid.uuidString }
        if let v = obj["device_kind"] as? String { transfers[index].deviceKind = v }
        if let v = obj["device_brand"] as? String { transfers[index].deviceBrand = v }
        let t = transfers[index]
        // Offers are temporary: never encode the manifest or image into transfer history.
        if t.state == "request", t.direction == "receive" {
            receiveOffers[id] = ReceiveOffer(event: obj, transfer: t)
        } else {
            receiveOffers[id] = nil
        }
        if t.direction == "receive", t.state != previous || t.peer != previousPeer {
            developerTrace.receivedName(t.peer, from: t.transportIdentifier.flatMap(UUID.init(uuidString:)), transfer: t.id)
        }
        // UI-generated failures (including engine restarts) follow the same log path.
        let status = ["event": "transfer", "id": t.id, "direction": t.direction, "state": t.state]
        developerTrace.engine(status)
        diagnostics.record(status)
        if developerTrace.session != nil {
            latestRecordedTransfer = t.id
            if t.state == "failed", previous != "failed" {
                latestRecordedFailure = t.id
                if combinedDiagnostics {
                    diagnostics.captureFailure(t.id, trace: developerTrace, environment: diagnosticEnvironment)
                }
            }
        }
        let filenames: [String]
        if t.direction == "send", let item = outgoing.first(where: { $0.id == t.id }) { filenames = (attemptedFiles ?? item.files).map(\.lastPathComponent) }
        else if !t.paths.isEmpty { filenames = t.paths.map { URL(fileURLWithPath: $0).lastPathComponent } }
        else { filenames = [t.name].filter { ![L("Files", "文件"), "Files", "文件"].contains($0) } }
        let apps = diagnostics.needsAppSnapshot(id: t.id, state: t.state) ? NSWorkspace.shared.runningApplications
            .filter { $0.activationPolicy != .prohibited }
            .map { DiagnosticsStore.RunningApp(name: $0.localizedName ?? "Unknown", bundleID: $0.bundleIdentifier) }
            .sorted { ($0.bundleID ?? $0.name) < ($1.bundleID ?? $1.name) } : []
        diagnostics.recordContext(id: t.id, direction: t.direction, state: t.state, filenames: filenames, count: t.count,
            allTypesKnown: !filenames.isEmpty && (t.count == 1 || filenames.count == t.count), brand: t.deviceBrand, kind: t.deviceKind, apps: apps)
        if t.direction == "receive", t.state == "complete", let identifier = t.deviceIdentifier, ReceiveAccessPolicy.persistentID(identifier) {
            forgottenDeviceIdentifiers.remove(identifier)
            UserDefaults.standard.set(Array(forgottenDeviceIdentifiers), forKey: "forgottenDeviceIdentifiers")
            rememberedDevices.removeAll { $0.id == identifier }
            rememberedDevices.insert(RememberedDevice(id: identifier, name: t.peer, kind: t.deviceKind, brand: t.deviceBrand), at: 0)
            rememberedDevices = Array(rememberedDevices.prefix(50))
            if let trusted = trustedDevices.firstIndex(where: { $0.id == identifier }) {
                trustedDevices[trusted].kind = t.deviceKind ?? trustedDevices[trusted].kind
                trustedDevices[trusted].brand = t.deviceBrand ?? trustedDevices[trusted].brand
                if let data = try? JSONEncoder().encode(trustedDevices) { UserDefaults.standard.set(data, forKey: "trustedDevices") }
            }
            if let data = try? JSONEncoder().encode(rememberedDevices) { UserDefaults.standard.set(data, forKey: "rememberedDevices") }
        }
        if t.state != previous || t.state == "request" {
            if t.state == "request" {
                if previous != "request" { requestReceiveApproval(id: id) }
            } else if t.state == "complete" {
                UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [id])
                if t.direction == "receive" { refreshPhotosAuthorization() }
                let importing: Bool
                if t.direction == "receive", autoImportToPhotos, let files = obj["files"] as? [[String: Any]] {
                    importing = importReceivedMedia(files, transfer: t)
                } else { importing = false }
                if !importing {
                    sendNotification(t, category: "complete", title: t.label, body: L("\(t.peer) · \(fileCountLabel(t.count))", "\(t.peer) · \(t.count) 个文件"))
                }
            } else if t.state == "failed" {
                sendNotification(t, category: "failed", title: t.label, body: t.detail)
                if !xiaomi.owns(id) { recommendQuittingPetal() }
            } else if !t.active { UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [id]) }
        }
        if t.state == "transferring" || t.state == "confirming" { updateTransferProgressNotification(t) }
        if !t.active, t.state != "complete", t.state != "failed" {
            progressNotificationGate.remove(t.id)
            dismissedProgressNotifications.remove(t.id)
        }
        updateCompletedRecipientDismissal()
        if outgoing.contains(where: { $0.id == t.id }), outgoingCanRetry, recipientPanel?.isVisible == true {
            command(["command": "scan", "value": true])
        }
        if !t.active { saveHistory() }
        updates.transferStateDidChange()
        rebuildMenu()
    }
    private func importReceivedMedia(_ files: [[String: Any]], transfer: Transfer) -> Bool {
        let selection = PhotosImporter.selection(for: files)
        let total = selection.plans.count + selection.failedCount
        guard total > 0 else { return false }
        let hasOtherFiles = selection.hasOtherFiles
        let generation = photosImportGeneration
        pendingPhotosImports += 1
        updatePhotosImport(transfer.id, progress: .init(totalCount: total), hasOtherFiles: hasOtherFiles)
        let previousImport = photosImportTask
        photosImportTask = Task { [weak self] in
            // Serialize completion events so permission prompts and library writes
            // cannot race. Recheck the setting after any queued import finishes.
            await previousImport?.value
            guard let self else { return }
            defer {
                self.pendingPhotosImports -= 1
                self.stoppedPhotosImports.remove(transfer.id)
                self.updates.transferStateDidChange()
            }
            let shouldContinue: @MainActor () -> Bool = {
                self.refreshPhotosAuthorization()
                return self.autoImportToPhotos && generation == self.photosImportGeneration && !self.stoppedPhotosImports.contains(transfer.id)
            }
            guard shouldContinue() else {
                self.updatePhotosImport(transfer.id, progress: .init(phase: .stopped, totalCount: total), hasOtherFiles: hasOtherFiles)
                return
            }
            do {
                _ = try await PhotosImporter.importReceived(files: files, enabled: true, using: self.photosImportDependencies,
                    shouldContinue: shouldContinue, progress: { self.updatePhotosImport(transfer.id, progress: $0, hasOtherFiles: hasOtherFiles) })
            } catch {
                self.changeAutoImportToPhotos(false)
                self.photosImportError = self.photosPermissionMessage
                self.updatePhotosImport(transfer.id, progress: .init(phase: .permissionDenied, totalCount: total), hasOtherFiles: hasOtherFiles)
            }
        }
        return true
    }
    private func updatePhotosImport(_ id: String, progress: PhotosImporter.Progress, hasOtherFiles: Bool = false) {
        guard let index = transfers.firstIndex(where: { $0.id == id }) else { return }
        transfers[index].photosImport = progress
        if !progress.active {
            transfers[index].paths.removeAll { !FileManager.default.fileExists(atPath: $0) }
        }
        let transfer = transfers[index]
        let body = "\(transfer.peer) · \(fileCountLabel(transfer.count))\n" + progress.label(chinese: appLanguage() == "zh")
        if progress.active {
            let percent = progress.fraction.map { " \(Int(($0 * 100).rounded(.down)))%" } ?? ""
            let title = (progress.phase == .queued ? L("Waiting to add to Photos", "等待导入照片") : L("Adding to Photos", "正在导入照片")) + percent
            guard showProgressNotifications, !dismissedProgressNotifications.contains(id),
                  let quiet = progressNotificationGate.update(id: id, phase: "photos-" + progress.phase.rawValue,
                                                              value: title, now: ProcessInfo.processInfo.systemUptime) else {
                saveHistory(); rebuildMenu(); return
            }
            sendNotification(transfer, category: "photos-importing", title: title,
                             body: "\(transfer.peer) · \(fileCountLabel(transfer.count))", quiet: quiet)
        } else {
            let failure = progress.phase == .permissionDenied || progress.failedCount > 0
            let category: String
            if progress.importedCount > 0 {
                let remainingFiles = hasOtherFiles || failure || progress.originalsRetained == true || progress.processedCount < progress.totalCount
                category = remainingFiles ? "photos-imported-with-files" : "photos-imported"
            } else {
                category = failure ? "photos-import-failed" : "complete"
            }
            sendNotification(transfer, category: category, title: transfer.label,
                             body: body, quiet: progress.phase == .stopped)
        }
        saveHistory()
        rebuildMenu()
    }
    private func updateTransferProgressNotification(_ transfer: Transfer, now: TimeInterval = ProcessInfo.processInfo.systemUptime) {
        guard showProgressNotifications, !dismissedProgressNotifications.contains(transfer.id) else { return }
        let percent = transfer.state == "transferring" ? transfer.progress.percent.map { " \($0)%" } ?? "" : ""
        let title = transfer.label + percent
        let body = "\(transfer.peer) · \(fileCountLabel(transfer.count))"
        guard let quiet = progressNotificationGate.update(id: transfer.id, phase: transfer.state,
                                                          value: title, now: now) else { return }
        sendNotification(transfer, category: "manage", title: title, body: body, quiet: quiet)
    }
    private func recommendQuittingPetal() {
        guard !petalRecommendationPending, petalIsRunning else { return }
        petalRecommendationPending = true
        // Finish processing this event before presenting the alert. One
        // pending alert also covers failures from other concurrent recipients.
        DispatchQueue.main.async { [weak self] in
            guard let self else { return }
            guard !self.terminating, self.petalIsRunning else {
                self.petalRecommendationPending = false
                return
            }
            let alert = NSAlert()
            alert.messageText = L("Try quitting Petal Interconnect", "建议退出鸿蒙星河互联")
            alert.informativeText = L(
                "Petal Interconnect is running and may interfere with discovery or file transfers. anDrop can send and receive Huawei Share files on its own. Finish any transfers in Petal, quit it, then try again in anDrop.",
                "检测到鸿蒙星河互联正在运行，可能影响设备发现或文件传输。anDrop 已可独立通过华为分享收发文件。建议先完成鸿蒙星河互联中的传输，退出该应用后，再在 anDrop 中重试。")
            let button = alert.addButton(withTitle: L("OK", "知道了"))
            button.target = self
            button.action = #selector(self.dismissPetalRecommendation)
            self.petalRecommendationAlert = alert
            alert.window.delegate = self
            alert.layout()
            alert.window.center()
            // A standalone, nonmodal alert keeps other transfers and approval
            // windows usable while the recommendation is visible.
            NSApp.activate(ignoringOtherApps: true)
            alert.window.makeKeyAndOrderFront(nil)
        }
    }
    @objc private func dismissPetalRecommendation() {
        petalRecommendationAlert?.window.orderOut(nil)
        petalRecommendationAlert = nil
        petalRecommendationPending = false
    }
    func removeLegacyHistoryOnce() {
        guard !UserDefaults.standard.bool(forKey: "endpointHistoryMigrationComplete") else { return }
        transfers.removeAll { $0.deviceIdentifier == nil }
        saveHistory()
        UserDefaults.standard.set(true, forKey: "endpointHistoryMigrationComplete")
    }
    private func saveHistory() {
        let history = Array(transfers.filter { !$0.active }.prefix(100))
        if let data = try? JSONEncoder().encode(history) { UserDefaults.standard.set(data, forKey: "history") }
    }
    func clearHistory() { transfers.removeAll { !$0.active && $0.photosImport?.active != true }; saveHistory() }
    @objc private func stopPhotosImportMenu(_ sender: NSMenuItem) {
        if let id = sender.representedObject as? String, let transfer = transfers.first(where: { $0.id == id }) { stopPhotosImport(transfer) }
    }
    func addFiles(_ urls: [URL], preserveOriginals: Bool = false) {
        cancelOutgoingRetry()
        if !outgoingActive { outgoing = [] }
        selectedPreserveOriginals = selectedFiles.isEmpty ? preserveOriginals : selectedPreserveOriginals || preserveOriginals
        for url in urls where url.isFileURL { fileAccess.retain(url) }
        selectedFiles = Array(Set(selectedFiles + urls.filter(\.isFileURL))).sorted { $0.lastPathComponent < $1.lastPathComponent }; tab = 0
        fileAccess.releaseFiles(except: selectedFiles + outgoing.flatMap(\.files))
    }
    func chooseFiles() {
        let panel = NSOpenPanel(); panel.canChooseDirectories = false; panel.allowsMultipleSelection = true; panel.message = L("Choose files to send", "选择要发送的文件"); panel.prompt = L("Select", "选择")
        if panel.runModal() == .OK { addFiles(panel.urls) }
    }
    func chooseDestination() {
        guard !busy else { return }
        let panel = NSOpenPanel(); panel.canChooseFiles = false; panel.canChooseDirectories = true; panel.prompt = L("Use This Folder", "使用此文件夹"); panel.directoryURL = URL(fileURLWithPath: destination)
        if panel.runModal() == .OK, let url = panel.url {
            do {
                try fileAccess.selectDestination(url)
                destination = url.path; destinationReady = true; error = ""; configureEngine(); advertise()
                collectXiaomiFiles()
            } catch { self.error = L("Could not keep access to this folder. Choose it again.", "无法保留此文件夹的访问权限，请重新选择。") }
        }
    }
    func send(to requestedPeer: Peer) {
        expirePeerUpdates()
        guard canSend(to: requestedPeer),
              let peer = candidatePeers.first(where: { $0.id == requestedPeer.id }) else { return }
        let files = recipientFiles
        let preserveOriginals = outgoing.first?.preserveOriginals ?? selectedPreserveOriginals
        // The first click owns the batch. Later clicks send that same batch,
        // even if Finder has queued different files in the meantime.
        if outgoing.isEmpty { selectedFiles = []; selectedPreserveOriginals = false }
        beginSend(to: peer, files: files, preserveOriginals: preserveOriginals)
        updateCompletedRecipientDismissal()
    }
    private func beginSend(to peer: Peer, files: [URL], preserveOriginals: Bool = false, replacing previousID: String? = nil) {
        guard xiaomiPicker.allows(peer) else { return }
        var label = [peerTitle(peer), peer.deviceLabel(chinese: appLanguage() == "zh")].filter { !$0.isEmpty }.joined(separator: " · ")
        if peerIsAmbiguous(peer) { label += " · " + peer.distinguishingCode(among: visiblePeers) }
        let id = UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
        var item = OutgoingPresentation(id: id, peer: peer, files: files, preserveOriginals: preserveOriginals)
        if let previousID, let index = outgoing.firstIndex(where: { $0.id == previousID }) {
            item.retryFiles = outgoing[index].retryFiles
            guard item.retryFiles?.isEmpty != true else { return }
            outgoing[index] = item
        } else { outgoing.append(item) }
        let attempt = item.retryFiles ?? files
        transfers.insert(Transfer(id: id, direction: "send", peer: label, state: "preparing", name: attempt[0].lastPathComponent, count: attempt.count, deviceKind: peer.kind.rawValue, deviceBrand: peer.brand), at: 0)
        error = ""
        if peer.id.hasPrefix("mi-account:") {
            xiaomi.send(id, peer: peer, files: attempt) { [weak self] event, retry in
                guard let self else { return }
                if let retry, let index = outgoing.firstIndex(where: { $0.id == id }) {
                    outgoing[index].retryFiles = retry
                }
                updateTransfer(event, attemptedFiles: attempt)
            }
            return
        }
        let bookmarks: [String]
        do { bookmarks = try files.map(FileBookmarks.encode) }
        catch {
            developerTrace.localFailure(.fileAccess, id: id)
            updateTransfer(["id": id, "state": "failed", "detail": L("Choose the files again to allow access.", "请重新选择文件，以允许访问。")]); return
        }
        developerTrace.sending(to: peer, id: id)
        var request: [String:Any] = ["command": "send", "request_id": id, "peer": peer.id, "peer_label": label, "paths": files.map(\.path), "bookmarks": bookmarks, "preserve_originals": preserveOriginals]
        if peer.isVivoSuite { request["vivo_confirmed"] = true }
        if !command(request) {
            developerTrace.localFailure(.commandDelivery, id: id)
            updateTransfer(["id": id, "state": "failed", "detail": L("Could not connect to the sharing service.", "无法连接到共享服务。")])
        }
    }
    private func cancelOutgoingRetry(_ id: String? = nil) {
        let ids = id.map { [$0] } ?? Array(pendingRetryIDs)
        for id in ids {
            retryTimeouts.removeValue(forKey: id)?.cancel()
            pendingRetryIDs.remove(id)
        }
    }
    func reselectionPeer(for id: String) -> Peer? {
        guard !pendingRetryIDs.contains(id),
              let item = outgoing.first(where: { $0.id == id }), item.peer.lyra != nil,
              let transfer = transfers.first(where: { $0.id == id }), canRetry(transfer),
              !peers.contains(where: { $0.id == item.peer.id }) else { return nil }
        return Peer.pickerCandidates(availablePeers.filter { $0.pickerIdentity == item.peer.pickerIdentity }).first
    }
    func reselectOutgoing(_ id: String, to requestedPeer: Peer) {
        expirePeerUpdates()
        guard canStartOutgoing, let peer = reselectionPeer(for: id), peer.id == requestedPeer.id,
              let item = outgoing.first(where: { $0.id == id }) else { return }
        beginSend(to: peer, files: item.files, preserveOriginals: item.preserveOriginals, replacing: id)
        updateCompletedRecipientDismissal()
    }
    func retryOutgoing(_ id: String) {
        guard let item = outgoing.first(where: { $0.id == id }),
              let transfer = transfers.first(where: { $0.id == id }), canRetry(transfer),
              !transfers.contains(where: { $0.direction == "receive" && $0.active }),
              receiving, engineReady, !pendingRetryIDs.contains(id) else { return }
        if item.peer.isTemporary {
            guard !outgoingActive, selectedFiles.isEmpty else { return }
            selectedFiles = item.files
            selectedPreserveOriginals = item.preserveOriginals
            outgoing.removeAll()
            showRecipients()
            return
        }
        pendingRetryIDs.insert(id)
        clearPeers()
        command(["command": "scan", "value": true])
        retryTimeouts[id] = Task { [weak self] in
            do { try await Task.sleep(nanoseconds: 15_000_000_000) } catch { return }
            guard let self, pendingRetryIDs.contains(item.id) else { return }
            cancelOutgoingRetry(item.id)
            updateTransfer(["id": item.id, "detail": L("Could not find this device. Enable sharing on it, then click to retry.", "未找到此设备。请在对方设备上开启共享，然后点击重试。")])
        }
        attemptOutgoingRetry()
    }
    private func attemptOutgoingRetry() {
        guard receiving, engineReady else { return }
        expirePeerUpdates()
        for item in outgoing where pendingRetryIDs.contains(item.id) {
            guard let transfer = transfers.first(where: { $0.id == item.id }), canRetry(transfer),
                  let peer = availablePeers.first(where: { $0.id == item.peer.id }) else { continue }
            cancelOutgoingRetry(item.id)
            beginSend(to: peer, files: item.files, preserveOriginals: item.preserveOriginals, replacing: item.id)
        }
        updateCompletedRecipientDismissal()
    }
    func decide(_ transfer: Transfer, accept: Bool) {
        guard transfers.contains(where: { $0.id == transfer.id && $0.state == "request" }) else { return }
        if command(["command": "decision", "id": transfer.id, "accept": accept]) {
            receiveOffers[transfer.id] = nil
            UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [transfer.id])
        }
    }
    func cancel(_ transfer: Transfer) {
        if xiaomi.owns(transfer.id) { xiaomi.cancel(transfer.id); return }
        command(["command": "cancel", "id": transfer.id])
    }
    func reveal(_ transfer: Transfer) {
        let urls = transfer.paths.map { URL(fileURLWithPath: $0) }
        guard !urls.isEmpty else { return }
        let screen = NSScreen.screens.first { $0.frame.contains(NSEvent.mouseLocation) } ?? NSScreen.main
        guard let screen else { return }
        DispatchQueue.main.async { [weak self] in
            FinderReveal.reveal(urls, on: screen) { [weak self] errorCode in
                if let errorCode {
                    let message: String
                    if errorCode == -1743 || errorCode == -1744 {
                        message = L("Allow anDrop to control Finder in System Settings → Privacy & Security → Automation, then try again.", "请在系统设置 → 隐私与安全性 → 自动化中允许 anDrop 控制访达，然后重试。")
                    } else if errorCode == -10000 {
                        message = L("Finder could not finish selecting the received files. Try Show in Finder again.", "访达未能完成选中已接收的文件。请再次点击“在访达中显示”。")
                    } else {
                        message = L("Could not show the received files. They may have moved, or Finder may be unavailable.", "无法显示已接收的文件。文件可能已移动，或访达暂时不可用。")
                    }
                    self?.sendNotification(transfer, category: "reveal-failed", title: L("Could not show files in Finder", "无法在访达中显示文件"), body: message)
                    return
                }
                if let finder = NSRunningApplication.runningApplications(withBundleIdentifier: "com.apple.finder").first {
                    if #available(macOS 14, *) {
                        NSApp.yieldActivation(toApplicationWithBundleIdentifier: "com.apple.finder")
                        finder.activate(from: .current, options: [])
                    } else {
                        finder.activate(options: [.activateIgnoringOtherApps])
                    }
                }
            }
        }
    }
    @discardableResult
    func changeSharingName(_ value: String) -> Bool {
        let name = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !busy, name.utf8.count <= 15, !name.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) else { return false }
        customSharingName = name
        UserDefaults.standard.set(name, forKey: "customSharingName")
        configureEngine(); advertise(); rebuildMenu()
        return true
    }
    func changeLanguage(_ value: String) {
        language = value; UserDefaults.standard.set(value, forKey: "language"); configureBundleLanguage(); configureEngine(); setupNotifications(); rebuildMenu()
        if let appMenu = NSApp.mainMenu?.items.first?.submenu {
            appMenu.items[0].title = L("About \(applicationDisplayName)", "关于 \(applicationDisplayName)")
            appMenu.items[1].title = L("Transfers", "传输")
            appMenu.items.first(where: { $0.action == #selector(checkForUpdates) })?.title = L("Check for Updates", "检查更新")
            appMenu.items.last?.title = L("Quit \(applicationDisplayName)", "退出 \(applicationDisplayName)")
        }
        if let edit = NSApp.mainMenu?.items.last {
            edit.title = L("Edit", "编辑")
            edit.submenu?.title = edit.title
            let items = edit.submenu?.items ?? []
            items.first { $0.action == #selector(NSText.copy(_:)) }?.title = L("Copy", "拷贝")
            items.first { $0.action == #selector(NSText.paste(_:)) }?.title = L("Paste", "粘贴")
            items.first { $0.action == #selector(searchSettings) }?.title = L("Search Settings", "搜索设置")
        }
        window?.title = settingsPane.title
        window?.setAccessibilityTitle(L("\(applicationDisplayName) Settings", "\(applicationDisplayName) 设置"))
        recipientPanel?.title = L("Choose a Recipient", "选择接收设备")
    }
    @available(macOS 13, *)
    func changeLogin(_ value: Bool) {
        do { if value { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }; startAtLogin = value }
        catch { self.error = L("Could not change login settings: \(error.localizedDescription)", "无法更改登录设置：\(error.localizedDescription)") }
    }
    private func refreshEnvironment() {
        if xiaomiPolicyFailed { synchronizeXiaomiPreferences() }
        if xiaomi.enabled && !xiaomiDeliveryFailed { collectXiaomiFiles() }
        xiaomi.refresh()
        refreshPhotosAuthorization()
        refreshRadioAvailability()
        if let status = vivoStatus, status.until <= ProcessInfo.processInfo.systemUptime { vivoStatus = nil }
        if let status = honorStatus, status.until <= ProcessInfo.processInfo.systemUptime {
            honorStatus = nil
            refreshDiscoveryMenu()
        }
        tickVivoSuite()
        expirePeerUpdates()
        if configuredName != sharingName && !busy { configureEngine(); advertise() }
        let petal = petalIsRunning
        if petal != petalRunning {
            petalRunning = petal
            if !petalRepairing { compactName = petal }
            advertise()
        }
        // Launch Services can restore .regular after the pre-run policy was set.
        // Reconcile even when Petal's running state has not changed.
        let policy: NSApplication.ActivationPolicy = petal || petalRepairing ? .regular : .accessory
        if NSApp.activationPolicy() != policy { NSApp.setActivationPolicy(policy) }
        flushNotifications(); rebuildMenu()
    }
    private func advertise() {
        guard receiveSwitchIsOn else {
            if !advertisedName.isEmpty { developerTrace.radio(.stopped) }
            peripheral?.stopAdvertising(); advertisedName = ""; return
        }
        guard serviceReady, engineReady else { return }
        let name = discoveryID + "B" + displayName
        guard name != advertisedName || peripheral?.isAdvertising != true else { return }
        peripheral?.stopAdvertising(); advertisedName = name
        developerTrace.radio(.starting, name: name)
        peripheral?.startAdvertising([CBAdvertisementDataLocalNameKey: name, CBAdvertisementDataServiceUUIDsKey: [CBUUID(string: "8881")]])
    }
    func peripheralManagerDidUpdateState(_ peripheral: CBPeripheralManager) {
        defer { refreshRadioAvailability() }
        guard peripheral.state == .poweredOn else {
            bluetooth = peripheral.state == .unauthorized ? L("Allow Bluetooth access in System Settings.", "请在系统设置中允许使用蓝牙。") : L("Turn on Bluetooth.", "请打开蓝牙。")
            developerTrace.radio(.unavailable)
            clearPeers(); serviceReady = false; advertisedName = ""; return
        }
        bluetooth = L("Ready to share with nearby Android devices", "可以与附近的安卓设备共享文件"); peripheral.removeAllServices(); chars.removeAll()
        let service = CBMutableService(type: CBUUID(string: "9999"), primary: true)
        for (uuid, properties): (String, CBCharacteristicProperties) in [("9898", [.read]), ("9896", [.write, .writeWithoutResponse]), ("9895", [.notify]), ("9984", [.notify]), ("9998", [.read])] {
            chars[uuid] = CBMutableCharacteristic(type: CBUUID(string: uuid), properties: properties, value: nil, permissions: [.readable, .writeable])
        }
        service.characteristics = Array(chars.values); peripheral.add(service)
    }
    func peripheralManager(_ peripheral: CBPeripheralManager, didAdd service: CBService, error: (any Error)?) {
        guard error == nil else { developerTrace.radio(.serviceError); self.error = L("Could not start Bluetooth receiving.", "无法启动蓝牙接收。"); return }; serviceReady = true; refreshEnvironment(); advertise()
    }
    func peripheralManagerDidStartAdvertising(_ peripheral: CBPeripheralManager, error: (any Error)?) {
        developerTrace.radio(error == nil ? .advertising : .advertisingError, name: advertisedName)
        if let error { self.error = L("Could not make this Mac discoverable: \(error.localizedDescription)", "无法让附近设备发现此 Mac：\(error.localizedDescription)") }
    }
    private func mayAccessReceiveControl(_ centralID: String) -> Bool {
        let active = transfers.first { $0.direction == "receive" && ["verifying", "request", "connecting", "transferring", "confirming"].contains($0.state) }
        return ReceiveAccessPolicy.allows(centralID: centralID, enabled: receiveSwitchIsOn,
            trustedOnly: trustedOnly, trustedIDs: trustedDevices.map(\.id),
            activeReceiveID: active?.transportIdentifier ?? active?.deviceIdentifier)
    }
    func peripheralManager(_ peripheral: CBPeripheralManager, didReceiveRead request: CBATTRequest) {
        guard mayAccessReceiveControl(request.central.identifier.uuidString) else {
            developerTrace.gatt(.denied, request.characteristic.uuid.uuidString, request.central.identifier)
            peripheral.respond(to: request, withResult: .insufficientAuthorization); return
        }
        let data = request.characteristic.uuid == CBUUID(string: "9898") ? readValue : Data()
        guard request.offset <= data.count else {
            developerTrace.gatt(.invalidOffset, request.characteristic.uuid.uuidString, request.central.identifier)
            peripheral.respond(to: request, withResult: .invalidOffset); return
        }
        request.value = data.subdata(in: request.offset..<data.count)
        peripheral.respond(to: request, withResult: .success)
        developerTrace.gatt(.readResponse, request.characteristic.uuid.uuidString, request.central.identifier, data: request.value)
    }
    func peripheralManager(_ peripheral: CBPeripheralManager, didReceiveWrite requests: [CBATTRequest]) {
        // Reject the whole ATT batch before retaining fragments or sending commands.
        if requests.contains(where: { !mayAccessReceiveControl($0.central.identifier.uuidString) }) {
            if let first = requests.first {
                developerTrace.gatt(.denied, first.characteristic.uuid.uuidString, first.central.identifier)
                peripheral.respond(to: first, withResult: .insufficientAuthorization)
            }
            return
        }
        for request in requests {
            let central = request.central.identifier.uuidString; centrals[central] = request.central
            let key = central + request.characteristic.uuid.uuidString
            if request.offset == 0 { writes[key] = Data() }
            guard var value = writes[key], request.offset == value.count, value.count + (request.value?.count ?? 0) <= 65536 else {
                developerTrace.gatt(.invalidFragment, request.characteristic.uuid.uuidString, request.central.identifier)
                continue
            }
            developerTrace.gatt(.writeReceived, request.characteristic.uuid.uuidString, request.central.identifier, data: request.value)
            value.append(request.value ?? Data()); writes[key] = value
            if (try? JSONSerialization.jsonObject(with: value)) != nil {
                command(["command": "write", "uuid": request.characteristic.uuid.uuidString, "central": central, "data": value.base64EncodedString()]); writes[key] = nil
            }
        }
        if let request = requests.first { peripheral.respond(to: request, withResult: .success) }
    }
    func peripheralManager(_ peripheral: CBPeripheralManager, central: CBCentral, didSubscribeTo characteristic: CBCharacteristic) {
        // CoreBluetooth has no API to reject subscription itself; send no application data.
        guard mayAccessReceiveControl(central.identifier.uuidString) else { return }
        developerTrace.gatt(.subscribe, characteristic.uuid.uuidString, central.identifier)
        centrals[central.identifier.uuidString] = central; command(["command": "subscribe", "central": central.identifier.uuidString, "uuid": characteristic.uuid.uuidString])
    }
    func peripheralManager(_ peripheral: CBPeripheralManager, central: CBCentral, didUnsubscribeFrom characteristic: CBCharacteristic) {
        developerTrace.gatt(.unsubscribe, characteristic.uuid.uuidString, central.identifier)
        centrals[central.identifier.uuidString] = nil
    }
    func peripheralManagerIsReady(toUpdateSubscribers peripheral: CBPeripheralManager) { flushNotifications() }
    private func flushNotifications() {
        guard let char = chars["9895"], let peripheral else { return }
        while let first = notifyQueue.first {
            let target: [CBCentral]
            if let id = first.1 {
                guard mayAccessReceiveControl(id), let central = centrals[id] else { notifyQueue.removeFirst(); continue }
                target = [central]
            } else {
                // Never pass nil, which broadcasts to every subscribed central.
                target = Array(centrals.values).filter { mayAccessReceiveControl($0.identifier.uuidString) }
                if target.isEmpty { notifyQueue.removeFirst(); continue }
            }
            guard peripheral.updateValue(first.0, for: char, onSubscribedCentrals: target) else { return }
            if developerTrace.session != nil {
                for central in target { developerTrace.gatt(.notificationSent, "9895", central.identifier, data: first.0) }
            }
            notifyQueue.removeFirst()
        }
    }
    func showDiagnostics(for transferID: String? = nil) {
        prepareDiagnostics(for: transferID)
        showSettings(); showingDiagnostics = true
    }
    private func prepareDiagnostics(for transferID: String?) {
        diagnosticMessage = ""
        let id = transferID ?? (combinedDiagnostics
            ? latestRecordedFailure ?? latestRecordedTransfer
            : transfers.first(where: { $0.state == "failed" })?.id)
        reportPreview = nil
        do {
            let report = try diagnostics.makeReport(transfer: id, appVersion: diagnosticVersion,
                environment: combinedDiagnostics ? diagnosticEnvironment : nil,
                trace: combinedDiagnostics ? developerTrace : nil)
            reportPreview = report.report
            diagnosticFile = report.url; diagnosticText = report.text
        } catch {
            diagnosticFile = nil; diagnosticText = ""
            diagnosticMessage = L("Could not save the diagnostic report. Check available disk space and folder access.", "无法保存诊断报告，请检查可用磁盘空间及文件夹访问权限。")
        }
    }
    func revealDiagnosticLog() {
        if let diagnosticFile { NSWorkspace.shared.activateFileViewerSelecting([diagnosticFile]) }
    }
    func diagnosticMailItems() -> [Any]? {
        guard let file = diagnosticFile, let content = try? Data(contentsOf: file),
              content == (file.pathExtension == "zip" ? try? DiagnosticsStore.archive(Data(diagnosticText.utf8)) : Data(diagnosticText.utf8)) else { return nil }
        let body = L("What happened and how to reproduce it:\n\nExpected behavior:\n\nOther device model:\nOther device OS and version (if known; e.g. Android 16 / ColorOS 16):\nWas a VPN or a device-connectivity app running? If so, which one?\n\nThe attached anDrop diagnostic report includes file types, device metadata and running Mac apps. Please review it before sending.", "遇到的问题及复现步骤：\n预期结果：\n接收端设备型号：\n接收端系统及版本（如知道请填写，例如Android 17 / ColorOS 17）：\n当时是否开启了 VPN 或手机互联类应用（例如OPPO 互联）？如有，请填写名称：\n附件为 anDrop 诊断报告，包含文件类型、设备信息及 Mac 上运行的应用列表。发送前请先检查内容，确认不含敏感信息。")
        let extra = reportPreview?.developer == nil ? "" : L(
            "\n\nThe attachment also includes nearby device names and Bluetooth UUIDs when available, a trace, transfer stages, failure context and system information.",
            "\n\n附件还包含可获取的附近设备名称和蓝牙 UUID、发现与传输日志、传输阶段、失败前后记录及系统环境。")
        let raw = file.pathExtension == "zip" ? L("\nThe ZIP includes control messages, IP addresses, device IDs and file names.", "\nZIP 含控制通信、IP 地址、设备标识和文件名。") : ""
        return [body + extra + raw, file]
    }
    func reportBug() {
        guard let items = diagnosticMailItems() else {
            diagnosticMessage = L("The attachment changed. Reopen the report before sending.", "附件已更改，请重新打开报告后再发送。")
            return
        }
        guard let service = NSSharingService(named: .composeEmail), service.canPerform(withItems: items) else {
            diagnosticMessage = L("Could not open an email draft. Use Show in Finder and attach the log to an email to support@takeruf.com.", "无法打开邮件草稿。请点击“在访达中显示”，将日志作为附件发送至 support@takeruf.com。")
            return
        }
        service.recipients = ["support@takeruf.com"]
        service.subject = applicationDisplayName + " " + applicationVersion + L(" — Bug report", " — 问题反馈")
        service.delegate = self; reportMailService = service
        diagnosticMessage = L("Review the draft and attachment in Mail, then send it when ready.", "请在邮件中检查草稿和附件，确认后再发送。")
        service.perform(withItems: items)
    }
    func sharingService(_ sharingService: NSSharingService, didFailToShareItems items: [Any], error: any Error) {
        diagnosticMessage = L("The email draft could not be opened. Use Show in Finder and send the log to support@takeruf.com manually.", "未能打开邮件草稿。请在访达中找到日志，手动发送至 support@takeruf.com。")
        reportMailService = nil
    }
    private func notificationCategories() -> Set<UNNotificationCategory> {
        [
            UNNotificationCategory(identifier: "receive", actions: [UNNotificationAction(identifier: "accept", title: L("Accept", "接收")), UNNotificationAction(identifier: "decline", title: L("Decline", "拒绝"))], intentIdentifiers: []),
            UNNotificationCategory(identifier: "failed", actions: [UNNotificationAction(identifier: "logs", title: L("Show Logs", "查看日志"), options: [.foreground])], intentIdentifiers: []),
            // Finder owns the foreground for this action. Activating anDrop as
            // well can trigger applicationShouldHandleReopen and show Settings.
            UNNotificationCategory(identifier: "complete", actions: [UNNotificationAction(identifier: "reveal", title: L("Show in Finder", "在访达中显示"))], intentIdentifiers: []),
            UNNotificationCategory(identifier: "photos-imported", actions: [UNNotificationAction(identifier: "open-photos", title: L("Open Photos", "打开“照片”"))], intentIdentifiers: []),
            UNNotificationCategory(identifier: "photos-imported-with-files", actions: [UNNotificationAction(identifier: "open-photos", title: L("Open Photos", "打开“照片”")), UNNotificationAction(identifier: "reveal", title: L("Show in Finder", "在访达中显示"))], intentIdentifiers: []),
            UNNotificationCategory(identifier: "reveal-failed", actions: [], intentIdentifiers: []),
            UNNotificationCategory(identifier: "photos-import-failed", actions: [UNNotificationAction(identifier: "reveal", title: L("Show in Finder", "在访达中显示"))], intentIdentifiers: []),
            UNNotificationCategory(identifier: "photos-importing", actions: [UNNotificationAction(identifier: "stop-photos-import", title: L("Stop Import", "停止导入")), UNNotificationAction(identifier: "reveal", title: L("Show in Finder", "在访达中显示"))], intentIdentifiers: [], options: [.customDismissAction]),
            UNNotificationCategory(identifier: "manage", actions: [UNNotificationAction(identifier: "manage", title: L("Show Transfers", "查看传输")), UNNotificationAction(identifier: "cancel", title: L("Cancel", "取消"))], intentIdentifiers: [], options: [.customDismissAction])
        ]
    }
    private func requestReceiveApproval(id: String) {
        // Settings may have changed since launch. Do not post a second prompt
        // when a notification is merely delayed by Focus.
        UNUserNotificationCenter.current().getNotificationSettings { [weak self] settings in
            let authorized = settings.authorizationStatus == .authorized
            let alerts = settings.alertSetting == .enabled && settings.alertStyle != .none
            Task { @MainActor [weak self] in
                self?.presentReceiveRequest(id: id, authorized: authorized, alerts: alerts)
            }
        }
    }
    private func presentReceiveRequest(id: String, authorized: Bool, alerts: Bool) {
        notificationsAllowed = authorized
        guard let t = transfers.first(where: { $0.id == id && $0.state == "request" }) else { return }
        guard authorized && alerts else { showReceiveAlert(id: id); return }
        sendNotification(t, category: "receive", title: L("Files from \(t.peer)", "来自 \(t.peer) 的文件"),
                         body: L("Accept \(fileCountLabel(t.count))?", "接收 \(t.count) 个文件？"))
    }
    private func showReceiveAlert(id: String) {
        guard let t = transfers.first(where: { $0.id == id && $0.state == "request" }) else { return }
        let alert = NSAlert()
        alert.messageText = L("\(fileCountLabel(t.count)) from \(t.peer)", "来自 \(t.peer) 的 \(t.count) 个文件")
        alert.informativeText = t.offerSummary
        if let offer = receiveOffers[id], offer.hasContent {
            if !offer.files.isEmpty { alert.informativeText = ByteCountFormatter.string(fromByteCount: t.total, countStyle: .file) }
            let view = NSHostingView(rootView: ReceiveOfferView(offer: offer).frame(width: 340))
            view.setFrameSize(view.fittingSize)
            alert.accessoryView = view
        }
        alert.addButton(withTitle: L("Accept", "接收"))
        alert.addButton(withTitle: L("Decline", "拒绝"))
        NSApp.activate(ignoringOtherApps: true)
        decide(t, accept: alert.runModal() == .alertFirstButtonReturn)
    }
    private func setupNotifications() {
        let center = UNUserNotificationCenter.current(); center.delegate = self
        center.setNotificationCategories(notificationCategories())
        center.requestAuthorization(options: [.alert, .sound]) { [weak self] allowed, _ in Task { @MainActor [weak self] in self?.notificationsAllowed = allowed } }
    }
    private func openPhotos() {
        let workspace = NSWorkspace.shared
        guard let applicationURL = workspace.urlForApplication(withBundleIdentifier: "com.apple.Photos") else { return }
        let configuration = NSWorkspace.OpenConfiguration()
        Task { @MainActor in
            // Modern Photos can reveal Recently Saved without reading the
            // library or requesting additional Photos/Automation permissions.
            if #available(macOS 26, *), let target = URL(string: "photos://album?name=recently-saved") {
                do {
                    _ = try await workspace.open([target], withApplicationAt: applicationURL, configuration: configuration)
                    return
                } catch { /* Fall back to opening Photos normally. */ }
            }
            _ = try? await workspace.openApplication(at: applicationURL, configuration: configuration)
        }
    }
    private func sendNotification(_ transfer: Transfer, category: String, title: String, body: String, quiet: Bool = false) {
        let isProgress = category == "manage" || category == "photos-importing"
        guard !isProgress || showProgressNotifications else { return }
        let content = UNMutableNotificationContent(); content.title = title; content.body = body; content.categoryIdentifier = category; content.threadIdentifier = transfer.id
        content.userInfo = ["direction": transfer.direction, "progressUpdate": quiet, "transferID": transfer.id]
        // Silent replacements must remain eligible for desktop presentation.
        // Passive delivery would move an ongoing transfer into Notification Center.
        content.interruptionLevel = .active
        if category != "manage", category != "photos-importing", !quiet { content.sound = .default }
        if category != "manage", category != "photos-importing" {
            progressNotificationGate.remove(transfer.id)
            dismissedProgressNotifications.remove(transfer.id)
        }
        // Replacing an in-flight progress request can cancel the replacement
        // inside usernoted's delivery pipeline. Publish terminal results under
        // their own ID; actions still resolve through the original transfer ID.
        let isResult = Self.transferNotificationExpiration(category: category, deliveredAt: Date()) != nil
        let identifier = isResult ? "result-" + transfer.id : transfer.id
        if isResult {
            UNUserNotificationCenter.current().removePendingNotificationRequests(withIdentifiers: [transfer.id])
            UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [transfer.id])
        }
        let request = UNNotificationRequest(identifier: identifier, content: content, trigger: nil)
        postNotification(request, isProgress: isProgress)
    }

    private func notifyShareFailure(_ failure: ShareFailure) {
        let content = UNMutableNotificationContent()
        content.title = L("Couldn’t share files", "共享失败")
        content.body = failure.message
        content.categoryIdentifier = "share-failed"
        content.sound = .default
        postNotification(UNNotificationRequest(identifier: "share-failed", content: content, trigger: nil), isProgress: false)
    }

    private func postNotification(_ request: UNNotificationRequest, isProgress: Bool) {
        let identifier = request.identifier
        let category = request.content.categoryIdentifier
        UNUserNotificationCenter.current().add(request) { [weak self] error in
            guard error == nil else {
                if category == "receive" {
                    Task { @MainActor [weak self] in self?.showReceiveAlert(id: identifier) }
                }
                return
            }
            Task { @MainActor [weak self] in
                // A progress post already in flight must also honor OFF.
                if isProgress, self?.showProgressNotifications == false {
                    UNUserNotificationCenter.current().removePendingNotificationRequests(withIdentifiers: [identifier])
                    UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [identifier])
                    return
                }
                // Delivery can finish after the transfer has already ended.
                // Reconcile with current state once the notification pipeline settles.
                if isProgress { self?.scheduleNotificationCleanup(at: Date().addingTimeInterval(1)) }
                guard let deadline = Self.transferNotificationExpiration(category: category, deliveredAt: Date()) else { return }
                self?.scheduleNotificationCleanup(at: deadline)
            }
        }
    }
    private static func transferNotificationExpiration(category: String, deliveredAt: Date) -> Date? {
        // Both directions expire, including notifications from older versions
        // without userInfo. Requests and active transfers still need their actions.
        guard category == "share-failed" || category == "complete" || category == "failed" || category == "reveal-failed" || category == "photos-import-failed" || category == "photos-imported" || category == "photos-imported-with-files" else { return nil }
        return deliveredAt.addingTimeInterval(3 * 60)
    }
    private func scheduleNotificationCleanup(at deadline: Date) {
        if let timer = notificationCleanupTimer, timer.isValid, timer.fireDate <= deadline { return }
        notificationCleanupTimer?.invalidate()
        let timer = Timer(fire: deadline, interval: 0, repeats: false) { [weak self] _ in
            MainActor.assumeIsolated {
                self?.notificationCleanupTimer = nil
                self?.clearExpiredTransferNotifications()
            }
        }
        notificationCleanupTimer = timer
        // Menu tracking must not postpone removal until the menu closes.
        RunLoop.main.add(timer, forMode: .common)
    }
    private func clearExpiredTransferNotifications() {
        UNUserNotificationCenter.current().getDeliveredNotifications { [weak self] notifications in
            // Copy values before crossing to the main actor; UNNotification
            // itself is not Sendable under Swift 6 strict concurrency.
            let delivered = notifications.map {
                (id: $0.request.identifier, transferID: Self.notificationTransferID($0.request), category: $0.request.content.categoryIdentifier, date: $0.date)
            }
            Task { @MainActor [weak self] in
                let now = Date()
                var expired: [String] = []
                // Also catch delayed progress delivery and leftovers from an
                // earlier launch. A result-only expiry never visits those again.
                var nextDeadline = now.addingTimeInterval(15)
                for notification in delivered {
                    if self?.transferNotificationIsObsolete(id: notification.transferID, category: notification.category) == true {
                        expired.append(notification.id)
                        continue
                    }
                    guard let deadline = Self.transferNotificationExpiration(
                        category: notification.category,
                        deliveredAt: notification.date
                    ) else { continue }
                    if deadline <= now { expired.append(notification.id) }
                    else { nextDeadline = min(nextDeadline, deadline) }
                }
                if !expired.isEmpty { UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: expired) }
                self?.scheduleNotificationCleanup(at: nextDeadline)
            }
        }
    }
    private func transferNotificationIsObsolete(id: String, category: String) -> Bool {
        let transfer = transfers.first { $0.id == id }
        switch category {
        case "manage": return !showProgressNotifications || transfer?.active != true
        case "photos-importing": return !showProgressNotifications || transfer?.photosImport?.active != true
        case "vivo-discovery": return vivoNoticeID != id || vivoRequests.isEmpty
        case "receive": return transfer?.state != "request"
        default: return false
        }
    }
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification, withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler(notification.request.content.userInfo["progressUpdate"] as? Bool == true ? [.banner, .list] : [.banner, .sound])
    }
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse, withCompletionHandler completionHandler: @escaping @Sendable () -> Void) {
        let id = Self.notificationTransferID(response.notification.request)
        let action = response.actionIdentifier
        let category = response.notification.request.content.categoryIdentifier
        Task { @MainActor in
            defer { completionHandler() }
            self.handleNotificationAction(id: id, action: action, category: category)
        }
    }
    private func handleNotificationAction(id: String, action: String, category: String) {
        guard action != UNNotificationDismissActionIdentifier else {
            if category == "manage" || category == "photos-importing" { self.dismissedProgressNotifications.insert(id) }
            return
        }
        if category == "vivo-discovery" {
            if id == vivoNoticeID && mayAnswerDiscovery && !vivoRequests.isEmpty { showWindow() }
            return
        }
        if id == AppUpdates.notificationID { self.updates.notificationClicked(); return }
        // Navigation must work even if this old transfer has left the history.
        if action == "manage" || (action == UNNotificationDefaultActionIdentifier && category == "manage") {
            tab = 0; showWindow(); return
        }
        if action == "open-photos" || (action == UNNotificationDefaultActionIdentifier && (category == "photos-imported" || category == "photos-imported-with-files")) {
            self.openPhotos()
            return
        }
        if action == "logs" || (action != UNNotificationDismissActionIdentifier &&
            (category == "failed" || self.transfers.first(where: { $0.id == id })?.state == "failed")) {
            showDiagnostics(for: id)
        } else if let t = self.transfers.first(where: { $0.id == id }) {
            switch action {
            case "accept": decide(t, accept: true)
            case "decline": decide(t, accept: false)
            case "cancel": cancel(t)
            case "stop-photos-import": stopPhotosImport(t)
            case "reveal": if !t.paths.isEmpty { reveal(t) } else { showWindow() }
            default: tab = 0; showWindow()
            }
        } else { tab = 0; showWindow() }
    }
    nonisolated private static func notificationTransferID(_ request: UNNotificationRequest) -> String {
        request.content.userInfo["transferID"] as? String ?? request.identifier
    }
}

private struct RecipientGridHeightKey: PreferenceKey {
    nonisolated static let defaultValue: CGFloat = 0
    nonisolated static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) { value = max(value, nextValue()) }
}

private struct RecipientPopupSizeKey: PreferenceKey {
    nonisolated static let defaultValue = CGSize.zero
    nonisolated static func reduce(value: inout CGSize, nextValue: () -> CGSize) { let next = nextValue(); value = CGSize(width: max(value.width, next.width), height: max(value.height, next.height)) }
}

private extension View {
    @ViewBuilder func recipientScrolling() -> some View {
        if #available(macOS 13.3, *) {
            scrollIndicators(.visible).scrollBounceBehavior(.basedOnSize)
        } else {
            self
        }
    }
}

struct RecipientView: View {
    @ObservedObject var model: AppModel
    private let columns = Array(repeating: GridItem(.flexible(), spacing: 12, alignment: .top), count: 4)
    @State private var gridHeight: CGFloat = 124

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                AppArtwork(size: 42)
                VStack(alignment: .leading, spacing: 3) {
                    Text(applicationDisplayName).font(.system(size: 19, weight: .semibold))
                    Text(model.recipientFiles.count == 1 ? model.recipientFiles[0].lastPathComponent : L("\(model.recipientFiles.count) files", "\(model.recipientFiles.count) 个文件"))
                        .font(.subheadline).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                }
                Spacer(minLength: 12)
                if let file = model.recipientFiles.first {
                    Image(nsImage: FileIcons.image(for: file))
                        .renderingMode(.original).resizable().scaledToFit().frame(width: 40, height: 40)
                        .accessibilityHidden(true)
                }
            }.padding(.bottom, 12)
            Divider()
            if model.visiblePeers.isEmpty {
                VStack(spacing: 12) {
                    if model.nearbyBrands.isEmpty || !model.supportedRecipients.isEmpty {
                        ProgressView().controlSize(.small)
                    } else {
                        HStack(spacing: 8) {
                            ForEach(model.nearbyBrands.prefix(5), id: \.self) { brand in
                                BrandMark(brand: brand, size: 36)
                            }
                        }
                        .accessibilityElement(children: .ignore)
                        .accessibilityLabel(model.nearbyBrands.joined(separator: ", "))
                    }
                    Text(L("Looking for devices…", "正在查找设备…")).font(.subheadline)
                    // Otherwise a fully hidden list looks like a discovery failure.
                    Text(model.supportedRecipients.isEmpty
                         ? model.nearbyHint ?? L("Turn on 互传 or Huawei Share and allow nearby discovery. Use the same Wi-Fi.", "请开启互传或华为分享并允许附近设备发现，同时连接同一 Wi-Fi。")
                         : L("Every nearby device is hidden. Restore them in Settings.", "附近设备均已隐藏，可在设置中恢复显示。"))
                        .font(.caption).foregroundStyle(.secondary).multilineTextAlignment(.center).frame(maxWidth: 270)
                }.frame(maxWidth: .infinity).frame(height: 128)
            } else {
                ScrollView {
                    LazyVGrid(columns: columns, alignment: .leading, spacing: 16) {
                        ForEach(model.visiblePeers) { peer in
                            RecipientTile(model: model, peer: peer)
                        }
                    }.padding(.top, 12).padding(.bottom, 8)
                        .background(GeometryReader { geometry in
                            Color.clear.preference(key: RecipientGridHeightKey.self, value: geometry.size.height)
                        })
                }
                .recipientScrolling()
                .frame(height: min(gridHeight, model.maximumRecipientGridHeight))
                .clipped()
                .onPreferenceChange(RecipientGridHeightKey.self) { height in
                    if height > 0, abs(gridHeight - height) > 0.5 { gridHeight = height }
                }
            }
            Divider()
            HStack(alignment: .center, spacing: 16) {
                if !model.outgoing.isEmpty {
                    Text(!model.pendingRetryIDs.isEmpty ? L("Looking for devices to retry…", "正在查找设备以重试…") : model.outgoingActive
                         ? L("Click another device to send the same files.", "点击其他设备即可继续发送相同文件。")
                         : L("Sent to \(model.outgoingTransfers.filter { $0.state == "complete" }.count) of \(model.outgoing.count) devices.", "已发送到 \(model.outgoingTransfers.filter { $0.state == "complete" }.count)/\(model.outgoing.count) 台设备。"))
                        .font(.caption).foregroundStyle(.secondary).lineLimit(3)
                    Spacer(minLength: 0)
                } else if model.showSuiteInPicker && model.vivoSuiteState != .paused {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(L("vivo Office Kit", "vivo 办公套件")).font(.callout.weight(.medium))
                        Text(model.suiteDetail).font(.caption).foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 0)
                    VivoSuiteButton(model: model).buttonBorderShape(.capsule)
                } else if model.candidatePeers.contains(where: \.isVivoSuite) {
                    Text(L("vivo / iQOO · Use trusted Wi-Fi. The temporary pairing code is sent in plain text.",
                           "vivo / iQOO · 请仅在可信 Wi-Fi 下使用。\n临时配对码以明文传输。"))
                        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 0)
                } else {
                    Text(model.candidatePeers.contains(where: model.peerIsAmbiguous)
                         ? L("Same name? Right-click a device icon to rename or hide it.", "设备重名？右键点击设备图标即可重命名或隐藏。")
                         : L("Click a device to send. You can send to others too.", "点击设备即可发送，也可继续点击其他设备。"))
                        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 0)
                }
                Button(model.outgoingActive || !model.pendingRetryIDs.isEmpty ? L("Cancel All", "全部取消") : model.outgoing.isEmpty ? L("Cancel", "取消") : L("Done", "完成")) {
                    model.cancelOrCloseRecipients()
                }.keyboardShortcut(.cancelAction).controlSize(.large)

            }.padding(.top, 12)
        }.padding(20).frame(width: 460)
            .fixedSize(horizontal: false, vertical: true)
            .background(Color(nsColor: .windowBackgroundColor), in: RoundedRectangle(cornerRadius: 18))
            .background(GeometryReader { geometry in
                Color.clear.preference(key: RecipientPopupSizeKey.self, value: geometry.size)
            })
            .onPreferenceChange(RecipientPopupSizeKey.self) { size in
                Task { @MainActor in model.resizeRecipientPanel(to: size) }
            }
            .sheet(item: $model.renamingPeer) { peer in RenamePeerView(model: model, peer: peer) }
    }
}

private struct RenamePeerView: View {
    @ObservedObject var model: AppModel
    let peer: Peer
    @State private var draft: String
    @State private var invalid = false
    @FocusState private var nameFocused: Bool

    init(model: AppModel, peer: Peer) {
        self.model = model; self.peer = peer
        _draft = State(initialValue: model.pickerAlias(for: peer) ?? "")
    }
    private func save() {
        invalid = !model.savePeerName(draft, for: peer)
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(L("Name on This Mac", "在此 Mac 上的名称")).font(.headline)
            Text(L("Up to 40 characters. Leave blank to use device details. Saved only on this Mac.", "最多 40 个字符。留空时使用设备信息。此名称仅保存在本机。"))
                .font(.callout).foregroundStyle(.secondary)
            TextField(peer.deviceLabel(chinese: appLanguage() == "zh"), text: $draft)
                .textFieldStyle(.roundedBorder).focused($nameFocused)
                .accessibilityLabel(L("Device name", "设备名称"))
                .onSubmit(save)
            if invalid {
                Text(L("Use up to 40 characters on one line.", "请使用不超过 40 个字符的单行名称。"))
                    .font(.caption).foregroundStyle(.red)
            }
            HStack {
                Spacer()
                Button(L("Cancel", "取消")) { model.renamingPeer = nil }.keyboardShortcut(.cancelAction)
                Button(L("Save", "保存"), action: save).keyboardShortcut(.defaultAction)
            }
        }.padding(20).frame(width: 340)
            .task { nameFocused = true }
    }
}

private struct RecipientTile: View {
    @ObservedObject var model: AppModel
    let peer: Peer
    private var transfer: Transfer? { model.outgoingTransfer(for: peer) }
    private var retrying: Bool { transfer.map { model.pendingRetryIDs.contains($0.id) } ?? false }
    private var accessibleName: String {
        [model.peerTitle(peer), model.xiaomiRouteLabel(peer) ?? "", peer.deviceLabel(chinese: appLanguage() == "zh"), model.peerIsAmbiguous(peer) ? peer.distinguishingCode(among: model.visiblePeers) : ""]
            .filter { !$0.isEmpty }.joined(separator: ", ")
    }
    private var avatar: some View {
        RecipientAvatar(peer: peer)
            .background { if let transfer { RecipientProgressRing(progress: transfer.progress) } }
            .padding(6)
    }
    @ViewBuilder private var name: some View {
        if peer.isUnion {
            VStack(spacing: 2) {
                Text(model.peerTitle(peer)).font(.system(size: 12, weight: .medium)).lineLimit(1)
                Text(L("Check & send", "检查后发送")).font(.system(size: 11)).foregroundStyle(.secondary)
            }
        } else if let route = model.xiaomiRouteLabel(peer) {
            VStack(spacing: 2) {
                Text(model.peerTitle(peer)).font(.system(size: 12, weight: .medium)).lineLimit(1)
                Text(route).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
            }
        } else {
            Text(model.peerTitle(peer)).font(.system(size: 12, weight: .medium))
                .multilineTextAlignment(.center).lineLimit(2)
        }
    }
    private func send() { model.send(to: peer) }
    @ViewBuilder private var commands: some View {
        if !peer.isTemporary {
            Button(L("Rename Device", "重命名设备")) { model.renamePeer(peer) }.disabled(model.busy)
            Button(L("Hide from Candidates", "从候选设备中隐藏")) { model.hidePeer(peer) }.disabled(model.busy)
        }
    }
    private func transferPresentation(_ transfer: Transfer, selectingAgain: Bool = false) -> some View {
        VStack(spacing: 6) {
            avatar.accessibilityHidden(true)
            name.accessibilityLabel(accessibleName)
            let status = transfer.progress.recipientLabel(detail: transfer.detail, chinese: appLanguage() == "zh")
            Text(retrying ? L("Looking for device…", "正在查找设备…") : status)
                .font(.system(size: 11)).monospacedDigit()
                .foregroundStyle(!retrying && model.canRetry(transfer) ? Color.red : Color.blue)
                .lineLimit(2).multilineTextAlignment(.center)
            if peer.id.hasPrefix("mi-account:"), transfer.state == "failed", !model.canRetry(transfer) {
                Text(transfer.detail).font(.caption2).foregroundStyle(.secondary)
            }
            if transfer.xiaomiGuestFallback == true {
                Text(L("Guest mode", "访客模式")).font(.system(size: 10)).foregroundStyle(.secondary)
            }
            if model.canRetry(transfer), !retrying {
                Text(selectingAgain || peer.isTemporary ? L("Click to select again", "点击重新选择") : L("Click to retry", "点击重试"))
                    .font(.system(size: 10)).foregroundStyle(.secondary)
            }
        }
    }
    var body: some View {
        VStack(spacing: 6) {
            if let transfer {
                if model.canRetry(transfer) {
                    let replacement = model.reselectionPeer(for: transfer.id)
                    Button {
                        if let replacement { model.reselectOutgoing(transfer.id, to: replacement) }
                        else { model.retryOutgoing(transfer.id) }
                    } label: { transferPresentation(transfer, selectingAgain: replacement != nil) }
                    .id(replacement?.id ?? transfer.id)
                    .help(transfer.detail)
                    .accessibilityHint(transfer.detail)
                    .buttonStyle(.plain)
                    .disabled(!model.receiving || !model.engineReady || retrying)
                    .accessibilityLabel(replacement == nil
                        ? L("Retry sending to \(accessibleName)", "重试发送到 \(accessibleName)")
                        : L("Select \(accessibleName) again", "重新选择 \(accessibleName)"))
                } else {
                    transferPresentation(transfer)
                }
                if transfer.active {
                    Button(L("Cancel", "取消")) { model.cancel(transfer) }.font(.caption).buttonStyle(.plain)
                }
            } else {
                // One click starts this recipient without hiding or disabling others.
                Button(action: send) { avatar }
                    .buttonStyle(.plain).disabled(!model.canSend(to: peer))
                    .accessibilityLabel(accessibleName)
                    .contextMenu { commands }
                Button(action: send) { name }
                    .buttonStyle(.plain).disabled(!model.canSend(to: peer))
                    .accessibilityLabel(accessibleName)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if model.peerIsAmbiguous(peer) {
                Text(peer.distinguishingCode(among: model.visiblePeers)).font(.system(size: 10, design: .monospaced)).foregroundStyle(.secondary)
            }
        }
        .frame(maxWidth: .infinity).padding(.vertical, 4)
        .contextMenu { if transfer == nil { commands } }
    }
}

private struct RecipientProgressRing: View {
    let progress: TransferProgress
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        if progress.showsRing {
            ZStack {
                Circle().stroke(Color.blue.opacity(0.15), lineWidth: 3)
                if progress.isIndeterminate {
                    TimelineView(.animation(minimumInterval: 1 / 30, paused: reduceMotion)) { context in
                        Circle().trim(from: 0, to: 0.22)
                            .stroke(Color.blue, style: StrokeStyle(lineWidth: 3, lineCap: .round))
                            .rotationEffect(.degrees(reduceMotion ? -90 : context.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 1.4) / 1.4 * 360 - 90))
                    }
                } else {
                    Circle().trim(from: 0, to: progress.fraction ?? 0)
                        .stroke(Color.blue, style: StrokeStyle(lineWidth: 3, lineCap: .round))
                        .rotationEffect(.degrees(-90))
                        .animation(reduceMotion ? nil : .linear(duration: 0.2), value: progress.fraction)
                }
            }.frame(width: 72, height: 72).allowsHitTesting(false).accessibilityHidden(true)
        }
    }
}

private struct BrandMark: View {
    let brand: String
    let size: CGFloat

    var body: some View {
        Circle().fill(BrandLogos.background(for: brand).map { Color(nsColor: $0) } ?? (BrandLogos.image(for: brand) == nil ? Color(nsColor: .quaternaryLabelColor) : .white))
            .overlay {
                if brand == "Apple" {
                    Image(systemName: "apple.logo").font(.system(size: size * 30/62)).foregroundStyle(.primary)
                } else if let logo = BrandLogos.image(for: brand) {
                    if brand.lowercased() == "poco" {
                        Image(nsImage: logo).resizable().scaledToFit().frame(width: size * 1.2)
                            .frame(width: size, height: size).clipShape(Circle())
                    } else if brand.lowercased() == "xiaomi" {
                        Image(nsImage: logo).resizable().scaledToFill()
                            .frame(width: size, height: size).clipShape(Circle())
                    } else {
                        let isHuawei = brand.lowercased() == "huawei"
                        Image(nsImage: logo).renderingMode(BrandLogos.usesWhiteLogo(for: brand) ? .template : .original).resizable().scaledToFit()
                            .foregroundStyle(.white).frame(width: size * (isHuawei ? 44 : 50)/62, height: size * (isHuawei ? 38 : 44)/62)
                    }
                } else if brand == "JOVI" {
                    Text("JOVI").font(.system(size: size / 4, weight: .semibold))
                } else {
                    Image(systemName: "rectangle.on.rectangle").font(.system(size: 25)).foregroundStyle(.secondary)
                }
            }
            .frame(width: size, height: size)
            .overlay(Circle().strokeBorder(Color(nsColor: .separatorColor).opacity(0.35), lineWidth: 0.5))
    }
}

struct ReceiveOffer {
    struct File {
        let name: String
        let bytes: Int64
    }
    let files: [File]
    let thumbnail: NSImage?
    var hasContent: Bool { thumbnail != nil || !files.isEmpty }

    init(event: [String: Any], transfer: Transfer) {
        files = Self.checkedFiles(event, transfer)
        thumbnail = Self.image(event["offerThumbnail"] as? String)
    }

    private static func image(_ text: String?) -> NSImage? {
        guard let text, text.utf8.count <= 43_692, let bytes = Data(base64Encoded: text),
              bytes.count <= 32_768, let source = CGImageSourceCreateWithData(bytes as CFData, nil),
              CGImageSourceGetType(source) as String? == "public.jpeg",
              let props = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
              let w = props[kCGImagePropertyPixelWidth] as? Int, (1...256).contains(w),
              let h = props[kCGImagePropertyPixelHeight] as? Int, (1...256).contains(h),
              let bitmap = CGImageSourceCreateImageAtIndex(source, 0, nil) else { return nil }
        return NSImage(cgImage: bitmap, size: .zero)
    }

    private static func integer(_ raw: Any?) -> Int64? {
        guard let n = raw as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID(),
              ["i","s","l","q","I","S","L","Q"].contains(String(cString: n.objCType)) else { return nil }
        return Int64(n.stringValue)
    }

    private static func checkedFiles(_ event: [String: Any], _ transfer: Transfer) -> [File] {
        guard transfer.state == "request", transfer.direction == "receive",
              let brand = transfer.deviceBrand, ["vivo", "Xiaomi"].contains(brand),
              transfer.deviceIdentifier == nil, transfer.transportIdentifier == nil,
              event["id"] as? String == transfer.id, event["device_brand"] as? String == brand,
              event["state"] as? String == "request", event["direction"] as? String == "receive",
              integer(event["count"]) == Int64(transfer.count), integer(event["total"]) == transfer.total,
              let rows = event["offeredFiles"] as? [[Any]], rows.count == transfer.count,
              (2...(brand == "vivo" ? 10000 : 256)).contains(rows.count) else { return [] }
        var remaining = transfer.total
        var budget = 192 * 1024
        var files = [File]()
        for row in rows {
            guard row.count == 2, let name = row[0] as? String,
                  !files.isEmpty || name.utf8.elementsEqual(transfer.name.utf8),
                  let size = integer(row[1]), size >= 0, size <= remaining,
                  name.utf8.count <= budget,
                  let label = checkedName(name, confirmationBrand: brand) else { return [] }
            remaining -= size
            budget -= name.utf8.count
            files.append(File(name: label, bytes: size))
        }
        return remaining == 0 ? files : []
    }

    static func validName(_ name: String) -> Bool {
        checkedName(name, confirmationBrand: nil) != nil
    }

    private static func checkedName(_ name: String, confirmationBrand: String?) -> String? {
        guard (1...240).contains(name.utf8.count), name != ".", name != ".." else { return nil }
        let scalars = name.unicodeScalars
        var hasSeparator = false
        var visible = false
        for scalar in scalars {
            guard scalar != "/" && scalar != "\\" && scalar != ":" else { return nil }
            switch scalar.properties.generalCategory {
            case .control, .format: return nil
            case .lineSeparator, .paragraphSeparator: hasSeparator = true
            default:
                if !scalar.properties.isWhitespace && !scalar.properties.isDefaultIgnorableCodePoint { visible = true }
            }
        }
        if visible && !hasSeparator { return name }
        // Only the confirmation list can quote these names. Xiaomi rejects whitespace-only offers.
        guard let confirmationBrand,
              confirmationBrand == "vivo" || !scalars.allSatisfy({ $0.properties.isWhitespace }),
              hasSeparator || scalars.allSatisfy({ $0.properties.isWhitespace || $0 == "\u{FE0F}" || $0 == "\u{3164}" })
        else { return nil }
        // The colon cannot occur in a literal name, so a sender cannot imitate an escape.
        return scalars.map { scalar in
            guard scalar.properties.isWhitespace || scalar.properties.isDefaultIgnorableCodePoint else { return String(scalar) }
            return String(format: "[Unicode: U+%04X]", scalar.value)
        }.joined()
    }

}

struct ReceiveOfferView: View {
    let offer: ReceiveOffer
    var body: some View {
        if offer.hasContent {
            HStack(alignment: .top, spacing: 12) {
                if let image = offer.thumbnail {
                    Image(nsImage: image).resizable().scaledToFit().frame(width: 72, height: 72)
                        .clipShape(RoundedRectangle(cornerRadius: 8))
                        .accessibilityLabel(L("Sender preview", "对方提供的预览"))
                }
                if !offer.files.isEmpty {
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 6) {
                            ForEach(offer.files.indices, id: \.self) { index in
                                let file = offer.files[index]
                                HStack(alignment: .firstTextBaseline) {
                                    Text(verbatim: file.name).fixedSize(horizontal: false, vertical: true)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                    Text(verbatim: ByteCountFormatter.string(fromByteCount: file.bytes, countStyle: .file))
                                        .foregroundStyle(.secondary).fixedSize()
                                }
                            }
                        }.font(.callout).padding(.trailing, 6)
                    }.frame(height: CGFloat(min(offer.files.count, 5)) * 23)
                } else {
                    Text(L("Sender preview", "对方提供的预览")).font(.caption).foregroundStyle(.secondary)
                }
            }
        }
    }
}

struct RecipientAvatar: View {
    let peer: Peer
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        BrandMark(brand: peer.brand, size: 62)
            .overlay(alignment: .bottomTrailing) {
                Image(systemName: peer.symbol)
                    .font(.system(size: 13, weight: .medium))
                    .foregroundStyle(.primary)
                    .frame(width: 25, height: 25)
                    .background(colorScheme == .dark ? Color(white: 0.24) : .white, in: Circle())
                    .overlay(Circle().strokeBorder(Color(nsColor: .separatorColor), lineWidth: 0.5))
                    .offset(x: 3, y: 3)
            }
            .accessibilityHidden(true)
    }
}

struct TransferListView: View {
    @ObservedObject var model: AppModel
    private var entries: [Transfer] {
        model.transfers.filter { $0.active || $0.photosImport?.active == true }
            + model.transfers.filter { !$0.active && $0.photosImport?.active != true }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if !model.error.isEmpty {
                Text(model.error).font(.callout).foregroundStyle(.red).padding()
            }
            if model.showSuiteControls {
                VivoSuiteRow(model: model)
            }
            if !model.vivoRequests.isEmpty && !model.busy {
                VStack(alignment: .leading, spacing: 8) {
                    Text(L("vivo Share is looking for a Mac", "vivo 互传正在查找 Mac")).font(.headline)
                    Text(L("Check the phone’s Wi-Fi IP address. Allow Once shares this Mac’s name and a temporary ID. You’ll approve files separately.",
                           "请先核对手机的 Wi-Fi 地址。允许一次后会共享 Mac 名称和临时标识，接收文件前还需单独确认。"))
                        .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    ForEach(model.vivoRequests.keys.sorted(), id: \.self) { id in
                        if let address = model.vivoRequests[id] {
                            HStack {
                                Text(verbatim: address).monospacedDigit()
                                Spacer()
                                Button(L("Allow Once", "允许一次")) { model.allowVivoDiscovery(id: id, address: address) }
                            }
                        }
                    }
                }.padding()
                Divider()
            } else if let hint = model.vivoReceiveHint {
                Text(hint).font(.callout).foregroundStyle(.secondary).padding()
            }
            if entries.isEmpty {
                Text(L("No transfers yet", "暂无传输记录")).foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                List(entries) { transfer in
                    VStack(alignment: .leading, spacing: 6) {
                        Label(transfer.historyName, systemImage: transfer.historySymbol).font(.headline).lineLimit(2)
                        Text(transfer.peer).font(.callout).foregroundStyle(.secondary)
                        if transfer.state == "request", let offer = model.receiveOffers[transfer.id] {
                            if offer.files.isEmpty && transfer.count > 1 {
                                Text(verbatim: transfer.offerSummary).font(.caption).lineLimit(2)
                            }
                            ReceiveOfferView(offer: offer)
                        }
                        Text(transfer.active ? transferProgressTitle(transfer) : transfer.label)
                            .font(.callout).monospacedDigit()
                        if transfer.active, let fraction = transfer.progress.fraction {
                            ProgressView(value: fraction).controlSize(.small)
                        }
                        if let progress = transfer.photosImport {
                            Text(progress.label(chinese: appLanguage() == "zh")).font(.caption).foregroundStyle(.secondary)
                        }
                        if !transfer.detail.isEmpty {
                            Text(transfer.detail).font(.caption).foregroundStyle(.secondary)
                        }
                        HStack {
                            if transfer.state == "request" {
                                Button(L("Accept", "接收")) { model.decide(transfer, accept: true) }
                                Button(L("Decline", "拒绝")) { model.decide(transfer, accept: false) }
                            } else if transfer.active {
                                Button(L("Cancel", "取消")) { model.cancel(transfer) }
                            }
                            if transfer.photosImport?.active == true {
                                Button(L("Stop Import", "停止导入")) { model.stopPhotosImport(transfer) }
                            }
                            if transfer.state == "failed" || model.combinedDiagnostics {
                                Button(L("Show Logs", "查看日志")) { model.showDiagnostics(for: transfer.id) }
                            }
                            if transfer.direction == "receive", !transfer.paths.isEmpty {
                                Button(L("Show in Finder", "在访达中显示")) { model.reveal(transfer) }
                            }
                        }.controlSize(.small)
                    }.padding(.vertical, 6)
                }
            }
        }
    }
    private func transferProgressTitle(_ transfer: Transfer) -> String {
        if transfer.state == "transferring", let percent = transfer.progress.percent { return "\(transfer.label) \(percent)%" }
        return transfer.label
    }
}

private struct DiagnosticPreview: View {
    let details: DiagnosticsStore.DeveloperReport
    let text: String
    @State private var page = 3 // Full attachment

    private var devices: [String] {
        var seen = Set<String>()
        return (details.devices + (details.failure?.devices ?? [])).filter { seen.insert($0).inserted }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Picker("", selection: $page) {
                Text(L("Stages", "传输阶段")).tag(0)
                Text(L("Devices", "设备信息")).tag(1)
                Text(L("Environment", "系统环境")).tag(2)
                Text(L("Attachment", "完整附件")).tag(3)
            }.labelsHidden().pickerStyle(.segmented)
            ScrollView {
                VStack(alignment: .leading, spacing: 9) {
                    switch page {
                    case 0:
                        if details.stages.isEmpty {
                            Text(L("No transfer stages recorded. See the attachment for discovery events.",
                                   "暂无传输阶段记录。设备发现事件请查看完整附件。")).foregroundStyle(.secondary)
                        }
                        ForEach(details.stages.indices, id: \.self) { index in
                            stage(details.stages[index])
                        }
                    case 1:
                        if devices.isEmpty {
                            Text(L("No device identifiers recorded.", "未记录设备标识。")).foregroundStyle(.secondary)
                        }
                        ForEach(devices, id: \.self) { device in
                            Text(verbatim: device).font(.system(.callout, design: .monospaced))
                        }
                    case 2:
                        if let failure = details.failure {
                            Text(L("At failure", "失败时")).font(.headline)
                            environment(failure.environment)
                            Divider()
                        }
                        Text(L("At report creation", "生成报告时")).font(.headline)
                        environment(details.environment)
                    default:
                        Text(verbatim: text).font(.system(size: 11, design: .monospaced))
                    }
                }
                .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading).padding(12)
            }
            .frame(height: 222)
            .background(Color(nsColor: .textBackgroundColor), in: RoundedRectangle(cornerRadius: 8))
            Text(L("Log entries: \(details.trace.count)  ·  Saved around failure: \(failureCount)",
                   "日志 \(details.trace.count) 条  ·  失败前后保留 \(failureCount) 条"))
                .font(.caption).foregroundStyle(.secondary)
        }
    }

    private var failureCount: Int {
        guard let failure = details.failure else { return 0 }
        return failure.beforeAndFailure.count + failure.after.count
    }

    private func stage(_ event: DiagnosticsStore.Event) -> some View {
        let failed = !event.vivoAdvisoryReceipt && (event.state == "failed" || event.code?.hasSuffix("_failed") == true ||
            event.offerKind == "lan_rejected" || event.code == "engine_stopped" || event.code == "vivo_timeout")
        let stopped = event.state == "declined" || event.state == "cancelled" ||
            event.code == "vivo_cancelled" || event.code == "vivo_declined"
        let title = event.state.map { Transfer(id: "", direction: event.direction ?? "receive", state: $0).label }
            ?? event.vivoStageTitle
        let info = [event.code, event.phase, event.offerKind, event.protocolAction, event.errorType]
            .compactMap { $0 }.joined(separator: " · ")
        return HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: failed ? "xmark.circle.fill" : stopped ? "minus.circle" :
                    event.state == "complete" ? "checkmark.circle.fill" : "circle.fill")
                .foregroundStyle(failed ? Color.red : stopped ? Color.orange :
                                 event.state == "complete" ? Color.green : Color.secondary)
                .font(.caption)
            Text(verbatim: title ?? info).fixedSize(horizontal: false, vertical: true)
            Spacer()
            Text(String(event.time.dropFirst(11).prefix(8)) + " UTC")
                .font(.caption.monospacedDigit()).foregroundStyle(.secondary)
        }
    }

    private func environment(_ value: DiagnosticsStore.Environment) -> some View {
        let on = L("On", "开启"), off = L("Off", "关闭")
        return VStack(alignment: .leading, spacing: 5) {
            Text("anDrop " + value.appVersion + " · " + value.architecture)
            Text("macOS " + value.macOS)
            Text("Bluetooth " + value.bluetooth + " · Wi-Fi " +
                 (value.wifiPowered.map { $0 ? on : off } ?? L("Unknown", "未知")))
            Text(L("Advertising ", "蓝牙广播 ") + (value.advertising ? on : off) + " · " +
                 L("Engine ", "传输引擎 ") + (value.engineReady ? L("Running", "运行中") : L("Not ready", "未就绪")))
        }
    }
}

struct DiagnosticsView: View {
    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(L("Diagnostics & Bug Report", "诊断与问题反馈")).font(.headline)
            if let details = model.reportPreview?.developer {
                Text(L("Full report for support@takeruf.com. Includes recorded nearby device names, Bluetooth UUIDs, transfer logs, system information and running apps. Review the attachment before sending.",
                       "完整报告将作为邮件附件发给 support@takeruf.com，包含已记录的附近设备名称、蓝牙 UUID、传输日志、系统环境和运行中的应用。发送前请检查附件。"))
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                if details.wire != nil {
                    Text(L("ZIP preview · May include IP addresses, device IDs, file names and control data.",
                           "ZIP 内容预览 · 可能包含 IP 地址、设备标识、文件名和控制通信。")).font(.callout)
                }
                DiagnosticPreview(details: details, text: model.diagnosticText)
            } else {
                Text(L("Review this log before emailing support@takeruf.com. It contains transfer stages, errors, file types, device information and running Mac apps. File names, file contents, device names, network addresses and credentials are excluded.", "请检查日志内容后再发送至 support@takeruf.com。日志包含传输阶段、错误、文件类型、设备信息及 Mac 上运行的应用；不包含文件名、文件内容、设备名称、网络地址或密钥。"))
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                Text(L("Older failures may have no detailed log. Reproduce the issue to collect one.", "旧版或较早的失败记录可能没有详细日志，重现问题后可生成新日志。"))
                    .font(.caption).foregroundStyle(.secondary)
                ScrollView([.vertical, .horizontal]) {
                    Text(model.diagnosticText).font(.system(size: 11, design: .monospaced)).textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading).padding(8)
                }.frame(height: 220).background(Color(nsColor: .textBackgroundColor), in: RoundedRectangle(cornerRadius: 6))
            }
            if let file = model.diagnosticFile {
                Text((file.path as NSString).abbreviatingWithTildeInPath).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
            }
            if !model.diagnosticMessage.isEmpty { Text(model.diagnosticMessage).font(.callout).fixedSize(horizontal: false, vertical: true) }
            HStack {
                Button(L("Show in Finder", "在访达中显示"), action: model.revealDiagnosticLog).disabled(model.diagnosticFile == nil)
                Spacer()
                Button(L("Report a Bug", "向开发者报告问题"), action: model.reportBug).disabled(model.diagnosticFile == nil)
                Button(L("Done", "完成")) { dismiss() }.keyboardShortcut(.defaultAction)
            }
        }.padding(20).frame(width: 500)
    }
}

struct TrustedDevicesView: View {
    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(L("Trusted Devices", "受信任的设备")).font(.headline)
            Text(L("Devices you have received files from can be added as trusted devices.", "有接收记录的设备可添加为受信任的设备。"))
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    ForEach(model.trustedDevices) { device in deviceRow(device, trusted: true) }
                    ForEach(model.knownDevices.filter { device in !model.trustedDevices.contains { $0.id == device.id } }) { device in deviceRow(device, trusted: false) }
                    if model.trustedDevices.isEmpty && model.knownDevices.isEmpty { Text(L("No devices yet", "暂无设备")).foregroundStyle(.secondary).frame(maxWidth: .infinity, minHeight: 80) }
                }
            }.frame(height: 230)
            Text(L("Receive a file in Everyone mode first, including from Huawei devices. Huawei trust uses the transfer public key; other devices use a self-reported sender ID. This is not account pairing. If the key or ID changes, receive and add the device again.", "华为等新设备请先在“所有人”模式下接收一次文件。华为设备按传输公钥识别，其他设备按自行提供的发送者标识识别，均不等同于账号配对。公钥或标识变化后需重新接收并添加。"))
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack { Spacer(); Button(L("Done", "完成")) { dismiss() }.keyboardShortcut(.defaultAction) }
        }.padding(20).frame(width: 420)
    }
    private func deviceRow(_ device: RememberedDevice, trusted: Bool) -> some View {
        HStack {
            RecipientAvatar(peer: device.peer)
                .scaleEffect(0.64).frame(width: 44, height: 44).padding(.trailing, 6)
            VStack(alignment: .leading) {
                Text(model.peerTitle(device.peer)).lineLimit(2)
                Text(ReceiveAccessPolicy.persistentID(device.id) ? String(device.id.suffix(8)) : L("Receive a file to update this entry", "需重新接收文件并添加")).font(.caption.monospaced()).foregroundStyle(.secondary)
            }
            Spacer()
            Button(trusted ? L("Remove", "移除") : L("Add", "添加")) { model.setTrusted(device, trusted: !trusted) }
            if !trusted { Button { model.forgetDevice(device) } label: { Image(systemName: "trash") }.help(L("Forget Device", "忘记设备")) }
        }
    }
}

struct HiddenDevicesView: View {
    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    private var devices: [HiddenDevice] { model.hiddenDevices.devices }
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(L("Hidden Devices", "已隐藏的设备")).font(.headline)
            Text(L("Hidden devices are left out of the recipient list on this Mac. Restore one at any time, even while it is offline.", "隐藏的设备不会出现在本机的发送候选列表中。即使设备当前离线，也可随时恢复显示。"))
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    ForEach(devices) { device in deviceRow(device) }
                    if devices.isEmpty {
                        Text(L("No hidden devices", "尚未隐藏任何设备")).foregroundStyle(.secondary).frame(maxWidth: .infinity, minHeight: 80)
                    }
                }
            }.frame(height: 230)
            HStack { Spacer(); Button(L("Done", "完成")) { dismiss() }.keyboardShortcut(.defaultAction) }
        }.padding(20).frame(width: 420)
    }
    private func deviceRow(_ device: HiddenDevice) -> some View {
        let chinese = appLanguage() == "zh"
        let title = device.title(aliases: model.peerAliases, chinese: chinese)
        let subtitle = device.subtitle(aliases: model.peerAliases, chinese: chinese)
        return HStack {
            RecipientAvatar(peer: device.displayPeer)
                .scaleEffect(0.64).frame(width: 44, height: 44).padding(.trailing, 6)
            VStack(alignment: .leading, spacing: 2) {
                Text(title).lineLimit(2).fixedSize(horizontal: false, vertical: true)
                if !subtitle.isEmpty {
                    Text(subtitle).font(.caption).foregroundStyle(.secondary).lineLimit(2)
                }
                if device.isAmbiguous(among: devices, aliases: model.peerAliases, chinese: chinese) {
                    Text(device.distinguishingCode(among: devices)).font(.caption.monospaced()).foregroundStyle(.secondary)
                }
            }
            Spacer()
            Button(L("Show", "恢复显示")) { model.showHiddenDevice(device) }
                .disabled(model.busy)
                .accessibilityLabel(L("Show \(title) in the recipient list", "在候选设备中恢复显示 \(title)"))
        }
    }
}

struct SharingNameView: View {
    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @State private var name: String
    @FocusState private var nameFocused: Bool

    init(model: AppModel) {
        self.model = model
        _name = State(initialValue: model.customSharingName)
    }
    private var normalizedName: String { name.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var valid: Bool {
        normalizedName.utf8.count <= 15 && !normalizedName.unicodeScalars.contains { CharacterSet.controlCharacters.contains($0) }
    }
    private func save() { if model.changeSharingName(name) { dismiss() } }
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(L("Sharing Name", "共享名称")).font(.headline)
            Text(L("Visible to nearby devices. Leave blank to follow this Mac’s system name. This does not rename your Mac.", "附近设备可见。留空时跟随本机的系统名称，不会修改 Mac 的系统名称。"))
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            TextField(model.deviceName, text: $name).textFieldStyle(.roundedBorder).focused($nameFocused).onSubmit(save)
            Text(L("\(normalizedName.utf8.count)/15 UTF-8 bytes · 15 ASCII characters or typically 5 Chinese characters.", "\(normalizedName.utf8.count)/15 个 UTF-8 字节 · 15 个 ASCII 字符（英文、数字等）或通常 5 个汉字。"))
                .font(.caption).foregroundStyle(valid ? Color.secondary : Color.red).fixedSize(horizontal: false, vertical: true)
            if model.petalRunning {
                Text(L("While Petal runs, the nearby name remains “A”. Your sharing name is used in transfer confirmations and restored nearby when Petal quits.", "鸿蒙星河互联运行时，附近名称仍为“A”。传输确认使用此共享名称，退出鸿蒙星河互联后附近名称也会恢复。"))
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            HStack {
                Button(L("Use Mac Name", "使用 Mac 名称")) { name = "" }
                Spacer()
                Button(L("Cancel", "取消")) { dismiss() }.keyboardShortcut(.cancelAction)
                Button(L("Save", "保存"), action: save).keyboardShortcut(.defaultAction).disabled(!valid || model.busy)
            }
        }.padding(20).frame(width: 360).onAppear { nameFocused = true }
    }
}

configureBundleLanguage()
let app = NSApplication.shared
let model = AppModel()
app.setActivationPolicy(NSWorkspace.shared.runningApplications.contains { $0.bundleIdentifier == "com.EMUIInterconnect.app" } ? .regular : .accessory)
app.delegate = model
app.run()
