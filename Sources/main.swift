// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import AppKit
import SwiftUI
import CoreBluetooth
import UserNotifications
import ServiceManagement
import CoreWLAN

var applicationVersion: String {
    Bundle.main.object(forInfoDictionaryKey: "anDropDisplayVersion") as? String
        ?? Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "1.0.0"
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
    var paths: [String] = []
    var savedCount: Int?
    var deviceIdentifier: String?
    var transportIdentifier: String?
    var deviceKind: String?
    var deviceBrand: String?
    var date = Date()
    var photosImport: PhotosImporter.Progress?
    var active: Bool { !["complete", "failed", "declined", "cancelled"].contains(state) }
    var progress: TransferProgress { TransferProgress(state: state, completed: completed, total: total) }
    #if VENDOR_BETA
    var vivoDownload: VivoDownload?

    mutating func updateVivoSave(_ event: [String: Any], language: String) {
        savedCount = nil
        if state == "transferring" {
            if event["count"] != nil { vivoDownload = VivoDownload(start: event) }
            return
        }
        defer { vivoDownload = nil }
        guard let vivoDownload, vivoDownload.count == count, deviceIdentifier == nil, transportIdentifier == nil,
              let saved = vivoDownload.savedCount(at: event) else { return }
        savedCount = saved
        detail = savedFilesMessage(saved: saved, total: count, language: language)
        if state == "failed", let reason = vivoSaveFailureReason(event["detail"] as? String) {
            detail += "\n" + reason
        }
    }

    var vivoOfferSummary: String? {
        deviceBrand == "vivo" && offerLimit != nil ? firstFileSummary : nil
    }
    #endif
    #if VENDOR_BETA || XIAOMI_BETA
    var offerLimit: Int? {
        guard direction == "receive", state == "request", deviceIdentifier == nil, transportIdentifier == nil else { return nil }
        switch deviceBrand {
        case "Xiaomi": return 256
        #if VENDOR_BETA
        case "vivo": return 10_000
        #endif
        default: return nil
        }
    }

    var firstFileSummary: String {
        let size = ByteCountFormatter.string(fromByteCount: total, countStyle: .file)
        guard ReceiveOffer.validName(name) else { return size }
        if count == 1 { return "\(name) · \(size)" }
        return L("First file: \(name) · Total: \(size)", "第一个文件为 \(name) · 共 \(size)")
    }

    var offerQuestion: String {
        let size = ByteCountFormatter.string(fromByteCount: total, countStyle: .file)
        #if VENDOR_BETA
        if vivoOfferSummary != nil {
            return L("Accept \(fileCountLabel(count)) (\(size)) within 30 seconds?",
                     "请在 30 秒内确认是否接收 \(count) 个文件（共 \(size)）。")
        }
        #endif
        return L("Accept \(fileCountLabel(count)) (\(size))?", "接收 \(count) 个文件（共 \(size)）？")
    }
    #endif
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
        case "verifying": L("Verifying sender", "正在核对发送设备")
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

#if VENDOR_BETA || XIAOMI_BETA
// Request-only data. Never put the offered names in Codable Transfer or saved paths.
struct ReceiveOffer {
    struct File: Equatable {
        let name: String
        let bytes: Int
    }

    let notificationID: String?
    let files: [File]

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

    // Validate the original JSON numbers before Swift bridges booleans or doubles to Int.
    // A missing or inconsistent list falls back as a whole to the legacy summary.
    static func checkedFiles(_ event: [String: Any], for transfer: Transfer, forConfirmation: Bool = false) -> [File] {
        guard let limit = transfer.offerLimit, event["state"] as? String == "request",
              event["direction"] as? String == "receive", event["id"] as? String == transfer.id,
              event["device_brand"] as? String == transfer.deviceBrand,
              event["device_identifier"] as? String == "", event["transport_identifier"] as? String == "",
              let count = DiagnosticsStore.integer(event["count"], in: 2...limit), count == transfer.count,
              let total = DiagnosticsStore.integer(event["total"], in: 0...Int.max), total == transfer.total,
              transfer.deviceBrand != "Xiaomi" || total <= 16 * 1_024 * 1_024 * 1_024,
              let first = event["name"] as? String, first.utf8.elementsEqual(transfer.name.utf8),
              let rows = event["offeredFiles"] as? [Any], rows.count == count else { return [] }
        var remaining = total
        // Even vivo's largest two-list offer must fit a 192 KiB control frame.
        var nameBudget = 192 * 1_024
        var files: [File] = []
        files.reserveCapacity(count)
        for row in rows {
            guard let pair = row as? [Any], pair.count == 2,
                  let name = pair[0] as? String, name.utf8.count <= nameBudget,
                  !files.isEmpty || name.utf8.elementsEqual(first.utf8),
                  let bytes = DiagnosticsStore.integer(pair[1], in: 0...remaining),
                  let label = checkedName(name, confirmationBrand: forConfirmation ? transfer.deviceBrand : nil) else { return [] }
            nameBudget -= name.utf8.count
            remaining -= bytes
            files.append(File(name: label, bytes: bytes))
        }
        guard remaining == 0 else { return [] }
        return files
    }
}
#endif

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
final class AppModel: NSObject, ObservableObject, NSApplicationDelegate, @preconcurrency CBPeripheralManagerDelegate, UNUserNotificationCenterDelegate, NSSharingServiceDelegate, NSMenuDelegate, NSWindowDelegate {
    private lazy var huaweiLAN = HuaweiLANDiscovery(receive: { [weak self] host, port, local, data in
        self?.command(["command": "huawei_datagram", "host": host, "port": port, "local": local, "data": data.base64EncodedString()])
    }, report: { [weak self] phase, number in
        // Structured transport diagnostics only. No user-visible error is set,
        // so an unrelated transfer in progress is never interrupted.
        var entry: [String: Any] = ["event": "diagnostic", "detail": "huawei_transport_failed", "phase": phase]
        if let number { entry["error_type"] = "OSError"; entry["errno"] = number }
        self?.diagnostics.record(entry)
    })
    let updates = AppUpdates()
    #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
    fileprivate let xiaomiLink = XiaomiLinkModel()
    private var linkedEngine: XiaomiLinkedEngine?
    private var bindingChannelDisabled = false

    @objc private func retryLockedXiaomiRead(_ notification: Notification) {
        xiaomiLink.retryLockedRead()
    }

    private func withdrawXiaomiBinding() {
        peers.removeAll { $0.id.hasPrefix("lyra:") }
        for transfer in transfers where transfer.deviceBrand == "Xiaomi" && transfer.offerLimit != nil {
            withdrawReceiveOffer(transfer.id)
        }
    }
    #endif
    private let fileAccess = FileAccess()
    private var destinationReady = false
    private let diagnostics = DiagnosticsStore(folder: FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("anDrop/Diagnostics"))
    private var logWindow: NSWindow?
    private var pickerLoggedCandidate = false
    @Published private(set) var trial = TransferTrialState() {
        didSet {
            #if VENDOR_BETA
            if (oldValue.running || oldValue.log.started != trial.log.started), let result = trial.finishedResult {
                diagnostics.recordTransferTest(result)
            }
            #endif
        }
    }
    #if VENDOR_BETA || XIAOMI_BETA
    private var receiverConflict = false
    @Published private(set) var receiveOffers: [String: ReceiveOffer] = [:]
    #endif
    #if VENDOR_BETA
    let vendorSession = Session()
    // A PC Suite announcement can be used for a manual connection request
    // only. Never turn it into a Peer or pass it to the file sender.
    struct VivoTarget: Identifiable, Equatable {
        let id: String
        let name: String
        let address: String
        let tablet: Bool
    }
    @Published private(set) var vivoTargets: [VivoTarget] = []
    private enum VivoRequest {
        case expired
        case selected(VivoTarget, attempt: String, status: VivoRequestStatus)
    }
    @Published private var vivoRequest: VivoRequest?
    var vivoAttempt: String? {
        guard case let .selected(_, attempt, status)? = vivoRequest, status.isPending else { return nil }
        return attempt
    }
    var vivoRequestMessage: String? {
        switch vivoRequest {
        case nil: nil
        case .expired: VivoRequestStatus.expired.message
        case let .selected(target, _, status): "\(target.address) · \(status.message)"
        }
    }
    private var canUseVendorPicker: Bool {
        engineReady && !trustedOnly && !busy &&
        !asleep && !terminating && !checkingLAN && !trial.running && !vendorSession.running &&
        !radioStage.running && !selectedFiles.isEmpty && outgoing.isEmpty && betaRadioAvailable
    }
    private var mayRequestVivo: Bool {
        recipientPanel?.isVisible == true && canUseVendorPicker
    }

    private static func isPrivateAddress(_ address: String) -> Bool {
        guard address.utf8.count <= 15 else { return false }
        let parts = address.split(separator: ".", omittingEmptySubsequences: false).compactMap { UInt8($0) }
        guard parts.count == 4, parts.map(String.init).joined(separator: ".") == address else { return false }
        return parts[0] == 10 || (parts[0] == 172 && (16...31).contains(parts[1])) ||
            (parts[0] == 192 && parts[1] == 168)
    }

    private func updateVivoTargets(_ raw: Any?) {
        var next: [VivoTarget] = []
        defer { if next != vivoTargets { vivoTargets = next } }
        guard raw != nil || vivoRequest != nil else { return }
        guard mayRequestVivo else {
            if vivoRequest != nil { clearVivoAttempt() }
            return
        }
        guard let rows = raw as? [[String: String]], rows.count <= 8 else { return }
        var found: [VivoTarget] = []
        for row in rows {
            guard row["brand"] == "vivo", let kind = row["kind"], ["phone", "tablet"].contains(kind),
                  let id = row["id"], id.hasPrefix("vivo:"), id.utf8.count == 37,
                  id.utf8.dropFirst(5).allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }),
                  let address = row["address"], Self.isPrivateAddress(address),
                  let name = row["name"], !name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  name.utf8.count <= 128, name.rangeOfCharacter(from: .controlCharacters.union(.newlines)) == nil,
                  !found.contains(where: { $0.id == id || $0.address == address }) else { return }
            let target = VivoTarget(id: id, name: name, address: address, tablet: kind == "tablet")
            // take() removes the selected row before the reply arrives. Its
            // absence is normal, but never show a result against a reused IP.
            if case let .selected(selected, _, _)? = vivoRequest, selected != target,
               selected.address == address || selected.id == id {
                clearVivoAttempt()
                if selected.id == id { return }
            }
            guard !vivoTargets.contains(where: { $0.id == id && $0 != target }) else { return }
            found.append(target)
        }
        next = found
    }

    func confirmVivoRequest(_ target: VivoTarget) {
        guard mayRequestVivo, vivoAttempt == nil, vivoTargets.contains(target) else { return }
        let dialog = NSAlert()
        dialog.messageText = L("Request a connection to \(target.address)?", "向 \(target.address) 请求连接？")
        dialog.informativeText = L("Check the Wi-Fi address on your device. Its identity is unverified. This sends only a connection request with the name “anDrop” and a temporary ID. No filenames or files are sent.",
                                   "请先核对设备的 Wi-Fi 地址，设备身份尚未验证。本次仅发送带有「anDrop」名称和临时标识的连接请求，不发送文件名或文件。")
        dialog.addButton(withTitle: L("Cancel", "取消"))
        dialog.addButton(withTitle: L("Request Connection", "请求连接"))
        if dialog.runModal() == .alertSecondButtonReturn { requestVivo(target) }
    }

    func requestVivo(_ target: VivoTarget) {
        guard mayRequestVivo, vivoAttempt == nil else { return }
        guard vivoTargets.contains(target) else {
            vivoRequest = .expired
            return
        }
        let attempt = UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
        vivoRequest = .selected(target, attempt: attempt, status: .connecting)
        if !command(["command": "vivo_request", "id": target.id, "attempt": attempt, "confirmed": true]) {
            updateVivoRequest(attempt, .unavailable)
        }
    }

    private func updateVivoRequest(_ attempt: String, _ status: VivoRequestStatus) {
        guard case let .selected(target, current, previous)? = vivoRequest,
              current == attempt, previous.isPending else { return }
        guard mayRequestVivo else { resetVivoRequest(); return }
        vivoRequest = .selected(target, attempt: attempt, status: status)
    }

    private func clearVivoAttempt() {
        if let attempt = vivoAttempt { command(["command": "vivo_request_cancel", "attempt": attempt]) }
        vivoRequest = nil
    }

    private func resetVivoRequest() {
        clearVivoAttempt()
        vivoTargets = []
    }

    // An incoming discovery request is not a file offer or a trusted peer.
    // Keep addresses and one-use handles in memory. The banner only navigates
    // to the ordinary Transfers window, never to an allow or receive action.
    @Published private(set) var vivoRequests: [String: String] = [:]
    @Published private(set) var vivoStatus: (message: String, until: TimeInterval)?
    private enum VivoListenerProblem: String {
        case portBusy = "port_busy"
        case permission, unavailable

        var message: String {
            switch self {
            case .portBusy: VivoPortWarning.message
            case .permission: L("vivo Share · Check Local Network access in System Settings",
                                "vivo 互传 · 请在系统设置中检查本地网络权限")
            case .unavailable: L("vivo Share · Check Wi-Fi and use one local network",
                                 "vivo 互传 · 请检查 Wi-Fi，只连接一个局域网")
            }
        }
    }
    @Published private var vivoListenerProblem: VivoListenerProblem?
    var vivoListenerIssue: String? { vivoListenerProblem?.message }
    @Published private var vivoConnectionPortBusy = false

    fileprivate enum VivoPortWarningSource: Int { case listener, picker }
    private enum VivoPortHelpState: Equatable {
        case prompting(VivoPortWarningSource), invalidated, opening
    }
    private var vivoPortHelpState: VivoPortHelpState?
    private var vivoPortHelp = VivoPortHelp.system

    fileprivate func vivoPortWarning(for source: VivoPortWarningSource) -> VivoPortWarning? {
        guard showsVivoPortWarning(source) else { return nil }
        return VivoPortWarning { [weak self] in self?.showVivoPortHelp(source) }
    }

    private func showsVivoPortWarning(_ source: VivoPortWarningSource) -> Bool {
        switch source {
        case .listener:
            mayAnswerDiscovery && (vivoConnectionPortBusy || (vivoListenerProblem == .portBusy && vivoRequests.isEmpty))
        case .picker: lanSignals.contains("vivo_port_busy") && mayRequestVivo
        }
    }

    private func showVivoPortHelp(_ source: VivoPortWarningSource) {
        guard vivoPortHelpState == nil, showsVivoPortWarning(source) else { return }
        vivoPortHelpState = .prompting(source)
        let help = vivoPortHelp
        guard help.present(VivoPortHelp.instructions()) == .alertFirstButtonReturn,
              vivoPortHelpState == .prompting(source), showsVivoPortWarning(source) else {
            vivoPortHelpState = nil
            return
        }
        vivoPortHelpState = .opening
        guard help.copy(VivoPortHelp.serviceName) else {
            _ = help.present(VivoPortHelp.failure(copyFailed: true))
            vivoPortHelpState = nil
            return
        }
        help.open(VivoPortHelp.activityMonitor) { [weak self] opened in
            guard let self else { return }
            if !opened { _ = help.present(VivoPortHelp.failure(copyFailed: false)) }
            self.vivoPortHelpState = nil
        }
    }

    @objc private func openVivoPortHelp(_ row: NSMenuItem) {
        guard let source = VivoPortWarningSource(rawValue: row.tag) else { return }
        showVivoPortHelp(source)
    }
    private var discoveryBannerID: String?
    private var lastDiscoveryBanner = -TimeInterval.infinity
    private var discoveryFamiliesWithArrival = Set<DiscoveryFamily>()
    @Published private(set) var honorRequests: [String: String] = [:]
    @Published private(set) var honorStatus: (message: String, until: TimeInterval)?

    fileprivate enum DiscoveryFamily: String, CaseIterable {
        case vivo, honor
        var category: String { rawValue + "-discovery" }
        var title: String {
            self == .vivo ? L("vivo Share is looking for a Mac", "vivo 互传正在查找 Mac")
                          : L("HONOR Share is looking for a Mac", "荣耀分享正在查找 Mac")
        }
        var explanation: String {
            switch self {
            case .vivo: L("Check your phone’s Wi-Fi IP address. The device is unverified. Allow Once shares this Mac’s sharing name and a temporary ID. You’ll confirm the files separately.",
                          "请核对手机的 Wi-Fi IP 地址。设备身份尚未验证。允许一次会向该设备发送 Mac 的共享名称和临时标识。接收文件前还需单独确认。")
            case .honor: L("Verify the Wi-Fi address on your phone. Allow Once shares the name “anDrop” and a temporary ID. For 30 seconds this Mac will wait for a connection and check the first request. No pairing or file transfer.",
                           "请核对手机的 Wi-Fi 地址。允许一次会发送名称「anDrop」和临时标识。Mac 将等待连接 30 秒，并检查首次请求的格式。本次不会配对或传输文件。")
            }
        }
    }

    fileprivate func requests(for family: DiscoveryFamily) -> [String: String] {
        family == .vivo ? vivoRequests : honorRequests
    }
    private var pendingDiscovery: DiscoveryFamily? {
        DiscoveryFamily.allCases.first { !requests(for: $0).isEmpty }
    }
    private func isCurrentDiscoveryBanner(_ id: String) -> Bool {
        guard id == discoveryBannerID, mayAnswerDiscovery,
              let family = DiscoveryFamily.allCases.first(where: { id.hasPrefix($0.category + "-") }) else { return false }
        return !requests(for: family).isEmpty
    }
    fileprivate var honorReceiveHint: String? {
        guard mayAnswerDiscovery, let status = honorStatus,
              status.until > ProcessInfo.processInfo.systemUptime else { return nil }
        return status.message
    }
    fileprivate var mayAnswerDiscovery: Bool {
        receiveSwitchIsOn && engineReady && !trustedOnly && !busy && !asleep && !terminating &&
        !checkingLAN && !trial.running && !vendorSession.running && !radioStage.running &&
        recipientPanel?.isVisible != true && betaRadioAvailable
    }

    private func clearDiscoveryRequests() {
        if !honorRequests.isEmpty { honorRequests.removeAll() }
        if honorStatus != nil { honorStatus = nil }
        if !vivoRequests.isEmpty { vivoRequests.removeAll() }
        if vivoStatus != nil { vivoStatus = nil }
        if vivoListenerProblem != nil { vivoListenerProblem = nil }
        if vivoConnectionPortBusy { vivoConnectionPortBusy = false }
        refreshDiscoveryMenu()
    }

    var vivoReceiveHint: String? {
        guard vivoRequests.isEmpty, mayAnswerDiscovery else { return nil }
        if vivoConnectionPortBusy { return VivoPortWarning.message }
        if let issue = vivoListenerIssue { return issue }
        if let status = vivoStatus, status.until > ProcessInfo.processInfo.systemUptime {
            return status.message
        }
        return nil
    }

    private func updateVivoListener(_ code: String) {
        if code == "ready" {
            vivoListenerProblem = nil
        } else if mayAnswerDiscovery, let problem = VivoListenerProblem(rawValue: code) {
            vivoListenerProblem = problem
        } else { return }
        refreshDiscoveryMenu()
    }

    private func clearDiscoveryBanner() {
        guard let id = discoveryBannerID else { return }
        discoveryBannerID = nil
        Self.removeDiscoveryBanner(id)
    }

    private static func removeDiscoveryBanner(_ id: String) {
        let center = UNUserNotificationCenter.current()
        center.removePendingNotificationRequests(withIdentifiers: [id])
        center.removeDeliveredNotifications(withIdentifiers: [id])
    }

    private static func discoveryBanner(id: String) -> UNNotificationRequest {
        let content = UNMutableNotificationContent()
        let family: DiscoveryFamily = id.hasPrefix("honor-discovery-") ? .honor : .vivo
        content.title = family.title
        content.body = L("Sending from your phone? Click to check its Wi-Fi address and allow discovery.",
                         "正在从手机发送文件？点击核对手机的 Wi-Fi 地址，允许手机发现此 Mac。")
        content.categoryIdentifier = family.category
        return UNNotificationRequest(identifier: id, content: content, trigger: nil)
    }

    private func announceDiscoveryRequest(for arrival: DiscoveryFamily? = nil,
                                          now: TimeInterval = ProcessInfo.processInfo.systemUptime) {
        // A shared network can have many phones. Notify quietly once for the
        // group and throttle new groups, including across short interruptions.
        guard notificationsAllowed, !menuTracking, mayAnswerDiscovery,
              let family = arrival ?? pendingDiscovery, !requests(for: family).isEmpty,
              discoveryBannerID == nil, now - lastDiscoveryBanner >= 60,
              transferWindow?.isKeyWindow != true, window?.isKeyWindow != true else { return }
        let id = family.category + "-" + UUID().uuidString
        lastDiscoveryBanner = now
        discoveryBannerID = id
        UNUserNotificationCenter.current().add(Self.discoveryBanner(id: id)) { [weak self] error in
            let failed = error != nil
            Task { @MainActor [weak self] in
                guard let self, self.discoveryBannerID == id else {
                    Self.removeDiscoveryBanner(id)
                    return
                }
                if failed { self.discoveryBannerID = nil }
            }
        }
    }

    // Queries have a short lifetime. A user who already has the menu open
    // must not have to close it and guess when to look again.
    private func refreshDiscoveryMenu() {
        if case let .prompting(source) = vivoPortHelpState, !showsVivoPortWarning(source) {
            vivoPortHelpState = .invalidated
        }
        let family = mayAnswerDiscovery ? pendingDiscovery : nil
        let portBusy = showsVivoPortWarning(.listener) || showsVivoPortWarning(.picker)
        discoveryFamiliesWithArrival = discoveryFamiliesWithArrival.filter { !requests(for: $0).isEmpty }
        if let id = discoveryBannerID, !isCurrentDiscoveryBanner(id) { clearDiscoveryBanner() }
        let hint = portBusy ? VivoPortWarning.message : family?.title ?? "anDrop " + applicationVersion
        if let button = item?.button, button.toolTip != hint {
            let symbol = portBusy ? "exclamationmark.triangle" : (family == nil ? "paperplane" : "paperplane.fill")
            button.image = NSImage(systemSymbolName: symbol, accessibilityDescription: hint)
            button.image?.isTemplate = true
            button.toolTip = hint
        }
        if let menu = item?.menu { updateDiscoveryRows(in: menu) }
    }

    private func updateDiscoveryRows(in menu: NSMenu) {
        for family in DiscoveryFamily.allCases { updateDiscoveryRows(in: menu, family: family) }
    }

    private func updateDiscoveryRows(in menu: NSMenu, family: DiscoveryFamily) {
        let marker = NSUserInterfaceItemIdentifier(family.rawValue + "Discovery")
        let warningSource: VivoPortWarningSource? = if family != .vivo { nil }
            else if showsVivoPortWarning(.listener) { .listener }
            else if showsVivoPortWarning(.picker) { .picker }
            else { nil }
        let hint = if warningSource != nil { VivoPortWarning.message }
            else { family == .vivo ? vivoReceiveHint : honorReceiveHint }
        let current = mayAnswerDiscovery ? requests(for: family) : [:]
        // Leave existing rows under the pointer bound to their original
        // one-time selection. Never retarget a row to a different phone.
        var visible = Set<String>()
        for row in menu.items where row.identifier == marker {
            if let id = row.representedObject as? String, current[id] != nil {
                visible.insert(id)
            } else { menu.removeItem(row) }
        }
        guard hint != nil || !current.isEmpty else { return }
        guard let start = menu.items.firstIndex(where: { $0.action == #selector(recentLogs) }) else { return }
        var position = start + 1 + menu.items.dropFirst(start + 1).prefix {
            $0.identifier?.rawValue == "vivoDiscovery" || $0.identifier?.rawValue == "honorDiscovery"
        }.count
        if let hint {
            let row = NSMenuItem(title: hint, action: nil, keyEquivalent: "")
            row.isEnabled = false
            row.identifier = marker
            menu.insertItem(row, at: position)
            position += 1
        }
        if let warningSource {
            let row = NSMenuItem(title: VivoPortWarning.buttonTitle, action: #selector(openVivoPortHelp(_:)), keyEquivalent: "")
            row.target = self
            row.identifier = marker
            row.tag = warningSource.rawValue
            menu.insertItem(row, at: position)
            position += 1
        }
        for (id, address) in current.sorted(by: { $0.value < $1.value }) where !visible.contains(id) {
            let title = family == .vivo
                ? L("vivo Share · Allow discovery by \(address)…", "vivo 互传 · 允许 \(address) 发现此 Mac…")
                : L("HONOR Share · Allow discovery by \(address)…", "荣耀分享 · 允许 \(address) 发现此 Mac…")
            let action = family == .vivo ? #selector(answerVivo(_:)) : #selector(answerHonor(_:))
            let row = NSMenuItem(title: title, action: action, keyEquivalent: "")
            row.target = self
            row.identifier = marker
            row.representedObject = id
            menu.insertItem(row, at: position)
            position += 1
        }
    }

    private func updateDiscoveryRequests(_ raw: Any?, family: DiscoveryFamily, announce: Bool = true) {
        let previous = requests(for: family)
        defer {
            refreshDiscoveryMenu()
            // A silent refresh doesn't count as the group's first arrival.
            // Replays and removals must not turn restored rows into alerts.
            if announce, requests(for: family).keys.contains(where: { previous[$0] == nil }),
               discoveryFamiliesWithArrival.insert(family).inserted {
                announceDiscoveryRequest(for: family)
            }
        }
        if family == .vivo { vivoRequests.removeAll() } else { honorRequests.removeAll() }
        guard let rows = raw as? [[String: String]], rows.count <= 8, mayAnswerDiscovery else { return }
        if rows.isEmpty {
            if !previous.isEmpty {
                if family == .vivo { updateVivoStatus("expired") }
                else if honorStatus == nil { updateHonorStatus("expired") }
            }
            return
        }
        var next = [String: String]()
        for row in rows {
            guard let id = row["id"], id.utf8.count == 32, id.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }),
                  let address = row["address"], address.utf8.count <= 15, next[id] == nil,
                  !next.values.contains(address), previous[id] == nil || previous[id] == address else { return }
            guard Self.isPrivateAddress(address) else { return }
            next[id] = address
        }
        if family == .vivo {
            vivoStatus = nil
            vivoListenerProblem = nil
            vivoRequests = next
        } else {
            honorStatus = nil
            honorRequests = next
        }
    }

    private func updateHonorStatus(_ code: String) {
        guard mayAnswerDiscovery else { return }
        let text: String
        switch code {
        case "sent":
            text = L("HONOR Share · One “anDrop” on your phone? Tap it now. More than one? Don’t tap any. Mac waits up to 30s. No file transfer.",
                     "荣耀分享 · 手机上只出现一个「anDrop」时立即点选。若有多个同名项，请勿选择。Mac 最多等待连接 30 秒，不传输文件。")
        case "contact":
            text = L("HONOR Share · Connected. No authentication request confirmed.",
                     "荣耀分享 · 已收到连接，尚未确认认证请求。")
        case "hello", "hello_extended", "hello_extra":
            text = L("HONOR Share · Initial authentication request detected. This beta stops before authentication. No files received.",
                     "荣耀分享 · 已识别首次认证请求。此版本在完成认证前停止，未接收文件。")
        case "origin_changed":
            text = L("HONOR Share · The device ID changed after discovery. Connection closed. Search again on the phone.",
                     "荣耀分享 · 连接时的设备标识与搜索时不一致。已断开连接，请在手机上重新搜索。")
        case "silent":
            text = L("HONOR Share · Connected, but no request arrived in time.",
                     "荣耀分享 · 已收到连接，未在规定时间内收到请求。")
        case "unrecognized":
            text = L("HONOR Share · Connected. The first request was incomplete or unrecognized.",
                     "荣耀分享 · 已收到连接，首次请求不完整或格式无法识别。")
        case "busy":
            text = L("HONOR Share · A connection check is already in progress.",
                     "荣耀分享 · 正在检查另一项连接。")
        case "no_contact":
            text = L("HONOR Share · No connection arrived within 30 seconds.", "荣耀分享 · 30 秒内未收到连接。")
        case "expired":
            text = L("HONOR Share · Search expired. Search again on the phone.", "荣耀分享 · 请求已过期，请在手机上重新搜索。")
        case "permission":
            text = L("HONOR Share · Check Local Network access.", "荣耀分享 · 请检查本地网络权限。")
        case "port_busy":
            text = L("HONOR Share · Another app is using the connection port.", "荣耀分享 · 连接端口已被其他应用占用。")
        case "stopped":
            text = L("HONOR Share · Stopped waiting for a connection.", "荣耀分享 · 已停止等待连接。")
        case "unavailable":
            text = L("HONOR Share · Check Wi-Fi and try again.", "荣耀分享 · 请检查 Wi-Fi 后重试。")
        default: return
        }
        honorStatus = (text, ProcessInfo.processInfo.systemUptime + 35)
        refreshDiscoveryMenu()
    }

    @objc private func answerHonor(_ sender: NSMenuItem) {
        guard let id = sender.representedObject as? String, mayAnswerDiscovery, let address = honorRequests[id] else { return }
        let dialog = NSAlert()
        dialog.messageText = L("Let \(address) find this Mac?", "允许 \(address) 发现这台 Mac？")
        dialog.informativeText = DiscoveryFamily.honor.explanation
        dialog.addButton(withTitle: L("Cancel", "取消"))
        dialog.addButton(withTitle: L("Allow Once", "允许一次"))
        guard dialog.runModal() == .alertSecondButtonReturn else { return }
        allowHonorDiscovery(id: id, address: address)
        if mayAnswerDiscovery { showWindow() }
    }

    func allowHonorDiscovery(id: String, address: String) {
        guard mayAnswerDiscovery, honorRequests[id] == address else { return }
        honorRequests.removeAll()
        refreshDiscoveryMenu()
        if !command(["command": "honor_accept", "id": id, "confirmed": true]) { updateHonorStatus("unavailable") }
    }

    private func updateVivoStatus(_ code: String) {
        defer { refreshDiscoveryMenu() }
        guard mayAnswerDiscovery else { clearDiscoveryRequests(); return }
        let message: String
        switch code {
        case "waiting":
            // The engine emits waiting after binding and listening on the connection port.
            vivoConnectionPortBusy = false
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
            vivoConnectionPortBusy = true
            vivoStatus = nil
            return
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
        logActivity("vivo_native_allowed")
        vivoRequests.removeAll()
        refreshDiscoveryMenu()
        if !command(["command": "vivo_accept", "id": id, "allow_offer": true]) { updateVivoStatus("unavailable") }
        rebuildMenu()
    }

    #endif
    #if VENDOR_BETA || XIAOMI_BETA
    // Radio.stop calls onStop synchronously. Publish the conflict before any
    // callback can try to restore advertising. Keep the engine alive for a
    // transfer in progress, but do not invite a new one while we wait.
    private func reconcileBetaReceiver() {
        let conflict = otherReceiverRunning
        let changed = receiverConflict != conflict
        receiverConflict = conflict
        #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
        xiaomiLink.setReceiverConflict(conflict)
        #endif
        #if VENDOR_BETA
        if conflict { clearDiscoveryRequests(); resetVivoRequest() }
        #endif
        let shouldReceive = !conflict
        let reconfigure = receiving != shouldReceive && !busy && !trial.running
        if reconfigure { receiving = shouldReceive }
        #if VENDOR_BETA
        if vendorSession.radio.running && (conflict || !radioIdle) { vendorSession.stop(conflict ? .conflict : .busy) }
        if vendorSession.checkingOpening && vendorSession.running && (conflict || busy) { vendorSession.stop(conflict ? .conflict : .busy) }
        #endif
        if reconfigure { configureEngine() }
        if reconfigure || changed { advertise() }
    }

    private var betaRadioAvailable: Bool {
        // The sheet may have opened before another copy launched. Recheck at
        // the action itself, independently of the environment refresh timer.
        receiving && !receiverConflict && !otherReceiverRunning
    }

    #endif
    #if VENDOR_BETA
    func beginVendorCheck(phone: String?, opening: Bool = false) -> String? {
        vendorSession.onResult = { [weak self] result in self?.diagnostics.recordConnectionTest(result) }
        guard !asleep, !terminating, !busy, !trial.running, !radioStage.running, !checkingLAN,
              !vendorSession.running, recipientPanel?.isVisible != true else {
            vendorSession.blocked(.busy, phone: phone, opening: opening)
            return L("Finish the current transfer or test first.", "请先结束当前传输或测试。")
        }
        if opening && !betaRadioAvailable {
            vendorSession.blocked(.conflict, phone: phone, opening: opening)
            return L("Quit other copies of anDrop and Petal, then wait 10 seconds and retry.",
                     "请退出其他 anDrop 和鸿蒙星河互联，等待 10 秒后重试。")
        }
        if vendorSession.vendor == .honor {
            guard radioIdle, betaRadioAvailable else {
                vendorSession.blocked(.conflict, phone: phone, opening: opening)
                return L("Quit other copies of anDrop and Petal, then wait 10 seconds and retry.",
                         "请退出其他 anDrop 和鸿蒙星河互联，等待 10 秒后重试。")
            }
            // Keep the current receive setting. Only the advertisement is paused.
            stopOppoAdvertisement()
            vendorSession.radio.onStop = { [weak self] in self?.advertise() }
        }
        vendorSession.start(phone: phone, opening: opening)
        if vendorSession.vendor == .honor && !vendorSession.running { advertise() }
        return nil
    }
    #endif
    @Published private(set) var radioStage: RadioStage = .idle
    @Published private(set) var canStartRadioTrial = false
    private var rotation = AdvertisementRotation()
    private var lastConflictCheck = 0.0
    private var radioTask: Task<Void, Never>?
    private var beacon: RadioTrialBeacon?
    private var lastReceiveContact: TimeInterval?
    private var subscriptions = Set<String>()
    private var oppoConfirmed = false
    private var asleep = false
    @Published private(set) var checkingLAN = false
    @Published private(set) var lanSummary = ""
    @Published private(set) var diagnosticText = ""
    @Published private(set) var diagnosticFile: URL?
    @Published private(set) var downloadedLog: URL?
    @Published private(set) var diagnosticSelection: String?
    @Published var diagnosticMessage = ""
    private var reportMailService: NSSharingService?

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
    @Published var peers: [Peer] = []
    @Published private(set) var xiaomiUnionVisible = false
    @Published private(set) var huaweiSenderVisible = false
    @Published private(set) var nearbyBrands: [String] = []
    @Published private(set) var lanSignals: Set<String> = [] {
        didSet {
            #if VENDOR_BETA
            if oldValue.contains("vivo_port_busy") != lanSignals.contains("vivo_port_busy") {
                refreshDiscoveryMenu()
            }
            #endif
        }
    }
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
    func canRetry(_ transfer: Transfer) -> Bool { ["failed", "declined"].contains(transfer.state) }
    func outgoingTransfer(for peer: Peer) -> Transfer? { outgoing.first { $0.peer.id == peer.id }.flatMap { item in transfers.first { $0.id == item.id } } }
    var recipientFiles: [URL] { outgoing.first?.files ?? selectedFiles }
    var showXiaomiDetection: Bool { xiaomiUnionVisible && peers.isEmpty && outgoing.isEmpty && lanDiscoveryHint == nil }
    var discoveryBrands: [String] {
        guard peers.isEmpty, outgoing.isEmpty else { return [] }
        var brands = Set(nearbyBrands)
        if !lanSignals.isDisjoint(with: ["honor", "honor_limited", "honor_rechecked", "honor_searching"]) { brands.insert("HONOR") }
        if !lanSignals.isDisjoint(with: ["vivo", "vivo_suite"]) { brands.insert("vivo") }
        return ["Xiaomi", "REDMI", "POCO", "OPPO", "OnePlus", "realme", "vivo", "iQOO", "JOVI", "HONOR", "Huawei"]
            .filter(brands.contains)
    }
    var lanDiscoveryHint: String? {
        guard outgoing.isEmpty else { return nil }
        #if VENDOR_BETA
        if lanSignals.contains("vivo_port_busy") {
            return VivoPortWarning.message
        }
        if lanSignals.contains("vivo_denied") {
            return L("Check Local Network access for anDrop Beta in System Settings, then reopen this list.",
                     "请在系统设置中检查 anDrop Beta 的本地网络权限，再重新打开此列表。")
        }
        if lanSignals.contains("huawei_onehop"), peers.isEmpty {
            return L("Huawei Share responded, but no file receiver is available yet. anDrop can’t pair through OneHop.",
                     "已收到华为分享的响应，暂未发现可接收文件的设备。anDrop 尚不支持通过 OneHop 配对。")
        }
        #endif
        if lanSignals.contains("honor_limited") {
            if lanSignals.contains("honor") || !peers.isEmpty {
                return L("Some HONOR devices limit visibility. In HONOR Share, choose Everyone for up to 10 minutes if available.",
                         "部分荣耀设备限制了可见范围。如有「所有人可见」选项，可在「荣耀分享」中开启（最长 10 分钟）。")
            }
            return L("Visibility is limited. In HONOR Share, choose Everyone for up to 10 minutes if available. Keep this list open.",
                     "可见范围受限。请在「荣耀分享」中选择「所有人可见」（如有，最长 10 分钟），并保持此列表打开。")
        }
        guard peers.isEmpty else { return nil }
        // A reply from one phone doesn't resolve another phone's search.
        if lanSignals.contains("honor_searching") {
            return L("An HONOR device is searching nearby. To receive on the phone, close its send screen and keep HONOR Share on.",
                     "收到荣耀设备的搜索请求。如要用手机接收文件，请退出发送页面并保持「荣耀分享」开启。")
        }
        if lanSignals.contains("honor_rechecked") {
            return L("An HONOR device responded again. Waiting for a compatible file receiver.",
                     "已再次收到荣耀设备的响应。仍在等待兼容的文件接收服务。")
        }
        if lanSignals.contains("vivo") {
            return L("vivo PC sharing responded. To send from the phone, close this list and open vivo Share on the phone.",
                     "已收到 vivo 电脑互传响应。若要从手机发送，请关闭此列表，在手机上打开「vivo 互传」。")
        }
        if lanSignals.contains("honor") {
            return L("HONOR responded on Wi-Fi. Waiting for a compatible receiver before sending.",
                     "已收到荣耀设备的局域网响应。仍在等待可接收文件的设备。")
        }
        if lanSignals.contains("vivo_suite") {
            return L("vivo Office Kit responded. To send from the phone, close this list and open vivo Share on the phone.",
                     "已检测到 vivo 办公套件。若要从手机发送，请关闭此列表，在手机上打开「vivo 互传」。")
        }
        return nil
    }
    // Keep discoverable recipients clickable and retain every started transfer.
    var visiblePeers: [Peer] {
        let candidates = candidatePeers
        let visibleIDs = Set(candidates.map(\.id))
        return candidates + outgoing.map(\.peer).filter { !visibleIDs.contains($0.id) }
    }
    @Published var selectedFiles: [URL] = []
    private var selectedPreserveOriginals = false
    func canSend(to peer: Peer) -> Bool {
        #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
        if peer.id.hasPrefix("lyra:") && !xiaomiLink.canUseBinding { return false }
        #endif
        #if VENDOR_BETA
        guard vivoAttempt == nil else { return false }
        #endif
        return receiving && engineReady && !recipientFiles.isEmpty
            && !transfers.contains { $0.direction == "receive" && $0.active }
            && !outgoing.contains { $0.peer.id == peer.id }
            && candidatePeers.contains { $0.id == peer.id }
    }
    @Published var tab = 0
    @Published var bluetooth = L("Preparing Bluetooth", "正在准备蓝牙")
    @Published var error = ""
    @Published var petalRunning = false
    @Published var petalRepairing = false
    private var petalRecommendationPending = false
    private var petalRecommendationAlert: NSAlert?
    private var huaweiSizeReview: (id: String, prompt: String, alert: NSAlert)?
    private var petalIsRunning: Bool {
        NSWorkspace.shared.runningApplications.contains { $0.bundleIdentifier == "com.EMUIInterconnect.app" }
    }
    private var compactName = false
    #if VENDOR_BETA || XIAOMI_BETA
    @Published private(set) var receiving = false
    #else
    let receiving = true
    #endif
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
    private var lastPeerUpdate: ContinuousClock.Instant?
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
    var busy: Bool { authorizingPhotosImport || pendingPhotosImports > 0 || transfers.contains(where: \.active) }
    var activePhotosImports: [Transfer] { transfers.filter { $0.photosImport?.active == true } }
    var byteFormat: ByteCountFormatter { let f = ByteCountFormatter(); f.countStyle = .file; return f }

    func applicationDidFinishLaunching(_ notification: Notification) {
        do { destination = try fileAccess.restoreDestination().path; destinationReady = true }
        catch {
            logActivity("destination_access_failed")
            self.error = L("Choose the save folder again to allow receiving files.", "请重新选择保存文件夹，以允许接收文件。")
        }
        if let data = UserDefaults.standard.data(forKey: "history"), let history = try? JSONDecoder().decode([Transfer].self, from: data) { transfers = history }
        stopInterruptedPhotosImports()
        refreshPhotosAuthorization()
        removeLegacyHistoryOnce()
        setupMenus()
        setupNotifications()
        clearExpiredTransferNotifications()
        activity = ProcessInfo.processInfo.beginActivity(options: [.userInitiatedAllowingIdleSystemSleep], reason: L("Receive files from nearby devices", "接收附近设备的文件"))
        startAtLogin = SMAppService.mainApp.status == .enabled
        #if VENDOR_BETA || XIAOMI_BETA
        receiverConflict = otherReceiverRunning
        receiving = !receiverConflict
        #endif
        #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
        xiaomiLink.onBindingLost = { [weak self] in self?.withdrawXiaomiBinding() }
        xiaomiLink.setReceiverConflict(receiverConflict)
        // Notifications are hints only. Always repeat the protected read and verification.
        NSWorkspace.shared.notificationCenter.addObserver(self, selector: #selector(retryLockedXiaomiRead),
            name: NSWorkspace.sessionDidBecomeActiveNotification, object: nil)
        DistributedNotificationCenter.default().addObserver(self, selector: #selector(retryLockedXiaomiRead),
            name: Notification.Name("com.apple.screenIsUnlocked"), object: nil)
        #endif
        startEngine()
        peripheral = CBPeripheralManager(delegate: self, queue: nil)
        refreshEnvironment()
        updates.start(hasActiveTransfers: { [weak self] in self?.busy ?? false })
        timer = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.refreshEnvironment() }
        }
        NSWorkspace.shared.notificationCenter.addObserver(self, selector: #selector(sleeping), name: NSWorkspace.willSleepNotification, object: nil)
        NSWorkspace.shared.notificationCenter.addObserver(self, selector: #selector(woke), name: NSWorkspace.didWakeNotification, object: nil)
        if Bundle.main.object(forInfoDictionaryKey: "anDropShowSettingsOnLaunch") as? Bool == true { showSettings() }
        NSApp.servicesProvider = self
    }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool { showSettings(); return false }
    func applicationDidBecomeActive(_ notification: Notification) {
        refreshPhotosAuthorization()
        #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
        xiaomiLink.retryLockedRead()
        #endif
    }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        return updates.installing && busy ? .terminateCancel : .terminateNow
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
    func applicationWillTerminate(_ notification: Notification) {
        dismissPetalRecommendation()
        stopCompletedRecipientDismissal()
        cancelOutgoingRetry()
        notificationCleanupTimer?.invalidate()
        terminating = true
        #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
        xiaomiLink.shutdown()
        linkedEngine?.close()
        linkedEngine = nil
        #endif
        #if VENDOR_BETA || XIAOMI_BETA
        for id in receiveOffers.keys { withdrawReceiveOffer(id) }
        #endif
        #if VENDOR_BETA
        clearDiscoveryRequests()
        vendorSession.stop(.termination)
        #endif
        disableRadioTrial(); huaweiLAN.stop(); peripheral?.stopAdvertising(); input?.closeFile(); process?.terminate(); saveHistory()
        fileAccess.close()
    }
    func application(_ application: NSApplication, open urls: [URL]) {
        var files: [URL] = []
        for url in urls {
            if url.isFileURL { files.append(url) }
            else if url.scheme == shareURLScheme, url.host == "control" {
                // Legacy control URLs now open the ordinary settings window.
                showSettings()
                return
            }
            else if url.scheme == shareURLScheme, let parts = URLComponents(url: url, resolvingAgainstBaseURL: false), parts.host == "share" {
                guard let items = parts.queryItems, !items.isEmpty, items.allSatisfy({ $0.name == "bookmark" && $0.value != nil }) else {
                    error = L("URL and text sharing are not supported. Choose files to send.", "不支持 URL 或文本共享，请选择文件发送。"); showWindow(); return
                }
                do { files += try fileAccess.resolveShared(items.compactMap(\.value)) }
                catch { self.error = L("Could not access the shared files. Share them again.", "无法访问共享文件，请重新共享。"); showWindow(); return }
            }
        }
        if !files.isEmpty { selectFiles(files) }
    }
    func application(_ sender: NSApplication, openFiles filenames: [String]) {
        selectFiles(filenames.map { URL(fileURLWithPath: $0) })
        sender.reply(toOpenOrPrint: .success)
    }
    // Finder Services supplies the selected file URLs directly, before the
    // Share menu's Automatic format can render HEIC photos as metadata-free PNGs.
    @objc func sendOriginalFiles(_ pasteboard: NSPasteboard, userData: String?, error serviceError: AutoreleasingUnsafeMutablePointer<NSString?>) {
        guard let urls = pasteboard.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL],
              !urls.isEmpty, urls.count <= 10_000 else {
            serviceError.pointee = L("Choose files to send.", "请选择要发送的文件。") as NSString
            return
        }
        selectFiles(urls, preserveOriginals: true)
    }
    @objc func sleeping() {
        asleep = true
        #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
        xiaomiLink.sleep()
        #endif
        #if VENDOR_BETA
        clearDiscoveryRequests()
        resetVivoRequest()
        #endif
        #if VENDOR_BETA || XIAOMI_BETA
        command(["command": "observer_sleep", "value": true])
        #endif
        #if VENDOR_BETA
        vendorSession.stop(.sleep)
        #endif
        disableRadioTrial()
        stopOppoAdvertisement()
        #if VENDOR_BETA || XIAOMI_BETA
        recordHostState()
        #endif
    }
    @objc func woke() {
        asleep = false
        clearExpiredTransferNotifications()
        clearPeers()
        refreshEnvironment()
        #if VENDOR_BETA || XIAOMI_BETA
        command(["command": "observer_sleep", "value": false])
        #endif
        #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
        xiaomiLink.wake()
        #endif
        advertise()
    }
    private func setupMenus() {
        let menu = NSMenu(); let appItem = NSMenuItem(); menu.addItem(appItem)
        let appMenu = NSMenu(); appItem.submenu = appMenu
        appMenu.addItem(withTitle: L("About anDrop", "关于 anDrop"), action: #selector(about), keyEquivalent: "")
        appMenu.addItem(withTitle: L("Transfers", "传输"), action: #selector(showWindow), keyEquivalent: "")
        if updates.isAvailable { appMenu.addItem(withTitle: L("Check for Updates…", "检查更新…"), action: #selector(checkForUpdates), keyEquivalent: "") }
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: L("Quit anDrop", "退出 anDrop"), action: #selector(quit), keyEquivalent: "q")
        for entry in appMenu.items where entry.action != nil { entry.target = self }
        let editItem = NSMenuItem(); menu.addItem(editItem); let editMenu = NSMenu(title: L("Edit", "编辑")); editItem.submenu = editMenu
        editMenu.addItem(withTitle: L("Copy", "拷贝"), action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: L("Paste", "粘贴"), action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        NSApp.mainMenu = menu
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item?.button?.image = NSImage(systemSymbolName: "paperplane", accessibilityDescription: "anDrop")
        item?.button?.image?.isTemplate = true
        #if VENDOR_BETA || XIAOMI_BETA
        item?.button?.toolTip = "anDrop " + applicationVersion
        #endif
        let statusMenu = NSMenu(); statusMenu.autoenablesItems = false; statusMenu.delegate = self; item?.menu = statusMenu
        rebuildMenu()
    }
    @objc func checkForUpdates() { updates.checkForUpdates() }
    @objc func about() {
        let alert = NSAlert()
        alert.messageText = "anDrop \(applicationVersion)"
        alert.informativeText = L("File sharing for the Mutual Transfer Alliance (互传联盟) ecosystem.\nNo prior connection. Use the same Wi-Fi.\n\n© 2026 anDrop contributors\nGPL-3.0-only · No warranty.\nRedistribution is permitted under the license.", "面向互传联盟生态的文件共享。\n无需预先连接，请使用同一 Wi-Fi。\n\n© 2026 anDrop contributors\nGPL-3.0-only · 不提供担保。\n可按许可证条款再分发。")
        alert.addButton(withTitle: L("Close", "关闭"))
        alert.addButton(withTitle: L("Licenses…", "许可证…"))
        if alert.runModal() == .alertSecondButtonReturn, let resources = Bundle.main.resourceURL {
            NSWorkspace.shared.activateFileViewerSelecting([resources.appendingPathComponent("LICENSE"), resources.appendingPathComponent("NOTICE.md"), resources.appendingPathComponent("ThirdPartyNotices")])
        }
    }
    @objc func quit() { NSApp.terminate(nil) }
    @objc func selectTrustedOnly() { changeTrustedOnly(true) }
    @objc func selectEveryone() { changeTrustedOnly(false) }
    func changeTrustedOnly(_ value: Bool) {
        #if VENDOR_BETA
        if value { clearDiscoveryRequests(); resetVivoRequest() }
        #endif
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
    @objc func showSendProgress() { showRecipients() }
    @objc func cancelMenu(_ sender: NSMenuItem) { if let id = sender.representedObject as? String, let t = transfers.first(where: { $0.id == id }) { cancel(t) } }
    @objc func diagnosticsMenu(_ sender: NSMenuItem) { showDiagnostics(for: sender.representedObject as? String) }
    @objc func recentLogs() { showDiagnostics() }
    @objc func revealMenu(_ sender: NSMenuItem) { if let id = sender.representedObject as? String, let t = transfers.first(where: { $0.id == id }) { reveal(t) } }
    @objc func acceptMenu(_ sender: NSMenuItem) { if let id = sender.representedObject as? String, let t = transfers.first(where: { $0.id == id }) { decide(t, accept: true) } }
    @objc func declineMenu(_ sender: NSMenuItem) { if let id = sender.representedObject as? String, let t = transfers.first(where: { $0.id == id }) { decide(t, accept: false) } }
    func menuWillOpen(_ menu: NSMenu) { rebuildMenu(); menuTracking = true }
    func menuDidClose(_ menu: NSMenu) { menuTracking = false }
    private func rebuildMenu() {
        guard !menuTracking, let menu = item?.menu else { return }
        menu.removeAllItems()
        func add(_ title: String, _ selector: Selector? = nil, id: String? = nil) {
            let row = NSMenuItem(title: title, action: selector, keyEquivalent: ""); row.target = self; row.representedObject = id; row.isEnabled = selector != nil; menu.addItem(row)
        }
        #if VENDOR_BETA || XIAOMI_BETA
        add("anDrop " + applicationVersion)
        #endif
        add(L("Trusted Devices Only", "仅限受信任的设备"), #selector(selectTrustedOnly)); menu.items.last?.state = trustedOnly ? .on : .off
        add(L("Everyone", "所有人"), #selector(selectEveryone)); menu.items.last?.state = trustedOnly ? .off : .on
        add(receiving ? L("Discoverable as: \(displayName)", "显示名称：\(displayName)") : L("Sharing is off", "文件共享已关闭"))
        if petalRunning { add(L("Petal coexistence · Experimental", "与鸿蒙星河互联同时运行 · 实验性支持")); add(L("Repair Discovery with Petal…", "修复与鸿蒙星河互联的发现冲突…"), #selector(repairPetal)); menu.items.last?.isEnabled = !busy && !petalRepairing }
        menu.addItem(.separator()); add(L("Send Files…", "发送文件…"), #selector(pickAndSend)); menu.items.last?.isEnabled = receiving && !busy
        add(L("Logs & Feedback…", "日志与反馈…"), #selector(recentLogs))
        #if VENDOR_BETA
        refreshDiscoveryMenu()
        #endif
        for t in transfers.filter(\.active) {
            menu.addItem(.separator())
            let progress = t.state == "transferring" ? t.progress.percent.map { " \($0)%" } ?? "" : ""
            add("\(t.peer) — \(t.label)\(progress)")
            if t.direction == "send", outgoing.contains(where: { $0.id == t.id }) { add(L("Show Progress…", "查看进度…"), #selector(showSendProgress)) }
            if canDecide(t) { add(L("Accept \(fileCountLabel(t.count))", "接收 \(t.count) 个文件"), #selector(acceptMenu(_:)), id: t.id); add(L("Decline", "拒绝"), #selector(declineMenu(_:)), id: t.id) }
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
                let saved = t.savedCount.map {
                    " · " + savedFilesMessage(saved: $0, total: t.count, language: language, compact: true)
                } ?? ""
                let label = "\(t.historyName) — \(t.label)" + saved + (t.photosImport.map { " · " + $0.label(chinese: appLanguage() == "zh") } ?? "")
                let entry = NSMenuItem(title: label, action: t.state == "failed" || (t.state == "complete" && t.paths.isEmpty) ? #selector(diagnosticsMenu(_:)) : (t.paths.isEmpty ? nil : #selector(revealMenu(_:))), keyEquivalent: ""); entry.target = self; entry.representedObject = t.id
                entry.image = NSImage(systemSymbolName: t.historySymbol, accessibilityDescription: t.direction == "send" ? L("Sent", "已发送") : L("Received", "已接收"))
                entry.image?.size = NSSize(width: 18, height: 18)
                submenu.addItem(entry)
            }
            submenu.addItem(.separator())
            let all = NSMenuItem(title: L("Show All Transfers…", "显示全部传输…"), action: #selector(showWindow), keyEquivalent: "")
            all.target = self
            submenu.addItem(all)
            menu.addItem(row)
        }
        if !error.isEmpty { menu.addItem(.separator()); add(String(error.prefix(100))) }
        menu.addItem(.separator()); add(L("Settings…", "设置…"), #selector(showSettings))
        if updates.isAvailable {
            add(L("Check for Updates…", "检查更新…"), #selector(checkForUpdates))
            menu.items.last?.isEnabled = !busy && (updates.canCheck || updates.readyVersion != nil)
        }
        add(L("Quit anDrop", "退出 anDrop"), #selector(quit))
    }
    @objc func repairPetal() {
        guard !petalRepairing, !busy, let petal = NSWorkspace.shared.runningApplications.first(where: { $0.bundleIdentifier == "com.EMUIInterconnect.app" }), let url = petal.bundleURL else { return }
        petalRepairing = true; compactName = true; disableRadioTrial(); stopOppoAdvertisement()
        NSApp.setActivationPolicy(.regular)
        NSApp.activate(ignoringOtherApps: true)
        guard petal.terminate() else { petalRepairing = false; advertise(); error = L("Please quit and reopen Petal to restore discovery.", "请退出并重新打开鸿蒙星河互联，以恢复设备发现。"); return }
        Task { @MainActor in
            for _ in 0..<100 {
                if petal.isTerminated { break }
                try? await Task.sleep(for: .milliseconds(100))
            }
            if petal.isTerminated {
                try? await Task.sleep(for: .milliseconds(700))
                // Foreground priority is evaluated when the advertisement is registered.
                // The user may have switched apps while Petal was closing.
                NSApp.activate(ignoringOtherApps: true)
                try? await Task.sleep(for: .milliseconds(200))
                advertise()
                try? await Task.sleep(for: .seconds(1))
                let configuration = NSWorkspace.OpenConfiguration()
                configuration.activates = false
                do { _ = try await NSWorkspace.shared.openApplication(at: url, configuration: configuration); error = "" }
                catch { self.error = L("Please reopen Petal Interconnect.", "请重新打开鸿蒙星河互联。") }
            } else { error = L("Petal is still open. Finish any transfer, then try again.", "鸿蒙星河互联仍在运行。请完成传输后重试。") }
            try? await Task.sleep(for: .seconds(2))
            petalRepairing = false; advertise(); refreshEnvironment()
        }
    }
    @objc func showWindow() {
        if transferWindow == nil {
            let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 460, height: 480), styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false)
            w.title = L("anDrop Transfers", "anDrop 传输"); w.isReleasedWhenClosed = false
            w.contentMinSize = NSSize(width: 380, height: 260)
            w.contentView = NSHostingView(rootView: TransferListView(model: self)); w.center(); transferWindow = w
        }
        transferWindow?.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true)
    }
    #if VENDOR_BETA || XIAOMI_BETA
    private func recordHostState(wifi: Bool? = CWWiFiClient.shared().interface()?.powerOn()) {
        let bluetooth: DiagnosticsStore.HostState.Bluetooth
        switch peripheral?.state {
        case .poweredOn: bluetooth = .on
        case .poweredOff: bluetooth = .off
        case .unauthorized: bluetooth = .unauthorized
        case .unsupported: bluetooth = .unsupported
        case .resetting: bluetooth = .resetting
        default: bluetooth = .unknown
        }
        diagnostics.observeHost(.init(bluetooth: bluetooth, wifi: wifi.map { $0 ? .on : .off } ?? .unknown,
            receiverConflict: receiverConflict, destinationReady: destinationReady, engineReady: engineReady,
            receiveEnabled: receiveSwitchIsOn, asleep: asleep, advertising: oppoAdvertising))
    }
    #endif
    private func refreshRadioAvailability() {
        let wifi = CWWiFiClient.shared().interface()?.powerOn()
        let available = peripheral?.state == .poweredOn && wifi == true
        if radiosAvailable != available {
            radiosAvailable = available
            #if VENDOR_BETA
            if !available { clearDiscoveryRequests() }
            #endif
            configureEngine(); advertise()
            if !available { clearPeers() }
        }
        #if VENDOR_BETA || XIAOMI_BETA
        recordHostState(wifi: wifi)
        #endif
    }
    @objc func showSettings() {
        if window == nil {
            let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 460, height: min(640, (NSScreen.main?.visibleFrame.height ?? 740) - 100)), styleMask: [.titled, .closable], backing: .buffered, defer: false)
            w.title = L("anDrop Settings", "anDrop 设置"); w.isReleasedWhenClosed = false
            #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
            w.delegate = self
            #endif
            w.contentView = NSHostingView(rootView: SettingsView(model: self)); w.center(); window = w
        }
        #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
        // The settings window is reused. Bringing it forward must not interrupt registration.
        if window?.isVisible != true { xiaomiLink.restore() }
        #endif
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
    func showRecipients(fileHandoff: Bool = false) {
        #if VENDOR_BETA
        // The engine knows whether discovery is already open, even when the
        // panel is hidden while Finder hands us the next selection.
        let refresh = fileHandoff && canUseVendorPicker && vivoAttempt == nil
        clearDiscoveryRequests()
        vendorSession.stop(.busy)
        #endif
        stopRadioTrial()
        if recipientPanel?.isVisible != true {
            clearPeers(reopeningPicker: true)
            pickerLoggedCandidate = false
            logActivity("picker_started")
        }
        #if VENDOR_BETA
        var scan: [String: Any] = ["command": "scan", "value": true]
        if refresh { scan["file_handoff"] = true }
        command(scan)
        #else
        command(["command": "scan", "value": true])
        #endif
        if recipientPanel == nil {
            let panel = RecipientPanel(contentRect: NSRect(x: 0, y: 0, width: 460, height: 280), styleMask: [.borderless], backing: .buffered, defer: false)
            panel.title = L("Choose a Recipient", "选择接收设备"); panel.isReleasedWhenClosed = false; panel.hidesOnDeactivate = false; panel.delegate = self
            panel.isOpaque = false; panel.backgroundColor = .clear; panel.hasShadow = true
            panel.isMovableByWindowBackground = true
            panel.isFloatingPanel = false; panel.level = .normal
            let hosting = NSHostingView(rootView: RecipientView(model: self))
            hosting.sizingOptions = []
            hosting.autoresizingMask = [.width, .height]
            panel.contentView = hosting; panel.center(); recipientPanel = panel
        }
        recipientPanel?.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true)
        updateCompletedRecipientDismissal()
    }
    func peerTitle(_ peer: Peer) -> String { peer.title(aliases: peerAliases, chinese: appLanguage() == "zh") }
    func peerSubtitle(_ peer: Peer) -> String { peer.subtitle(aliases: peerAliases, chinese: appLanguage() == "zh") }
    func peerIsAmbiguous(_ peer: Peer) -> Bool { peer.isAmbiguous(among: candidatePeers, aliases: peerAliases, chinese: appLanguage() == "zh") }
    // Hidden devices are filtered out of sending only; receiving is unaffected.
    var candidatePeers: [Peer] { hiddenDevices.visible(sortedPeers) }
    var sortedPeers: [Peer] {
        peers.sorted { lhs, rhs in
            let left = peerSubtitle(lhs) + peerTitle(lhs), right = peerSubtitle(rhs) + peerTitle(rhs)
            return left == right ? lhs.id < rhs.id : left.localizedStandardCompare(right) == .orderedAscending
        }
    }
    var maximumRecipientGridHeight: CGFloat {
        let visibleHeight = recipientPanel?.screen?.visibleFrame.height ?? NSScreen.main?.visibleFrame.height ?? 720
        var reserved: CGFloat = 220
        #if VENDOR_BETA
        if !vivoTargets.isEmpty || vivoRequestMessage != nil { reserved += 200 }
        #endif
        return min(300, max(96, visibleHeight - reserved))
    }
    func resizeRecipientPanel(to size: CGSize) {
        guard let panel = recipientPanel, panel.isVisible, size.width > 0, size.height > 0 else { return }
        let screen = panel.screen?.visibleFrame ?? NSScreen.main?.visibleFrame ?? panel.frame
        let width = min(ceil(size.width), screen.width - 24)
        let height = min(ceil(size.height), screen.height - 24)
        guard abs(panel.frame.width - width) > 0.5 || abs(panel.frame.height - height) > 0.5 else { return }
        var origin = NSPoint(x: panel.frame.minX, y: panel.frame.maxY - height)
        origin.x = min(max(origin.x, screen.minX + 12), screen.maxX - width - 12)
        origin.y = min(max(origin.y, screen.minY + 12), screen.maxY - height - 12)
        panel.setFrame(NSRect(origin: origin, size: NSSize(width: width, height: height)), display: true)
    }
    func renamePeer(_ peer: Peer) {
        guard !busy, !peer.isSessionOnly else { return }
        renamingPeer = peer
    }
    func savePeerName(_ text: String, for peer: Peer) -> Bool {
        guard !peer.isSessionOnly, let name = Peer.normalizedAlias(text) else { return false }
        if name.isEmpty { peerAliases.removeValue(forKey: peer.aliasKey) }
        else { peerAliases[peer.aliasKey] = name }
        UserDefaults.standard.set(peerAliases, forKey: "peerAliases")
        renamingPeer = nil
        return true
    }
    func hidePeer(_ peer: Peer) {
        guard !busy, !peer.isSessionOnly else { return }
        hiddenDevices.hide(peer)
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
        #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
        if let closed = notification.object as? NSWindow, closed === window {
            xiaomiLink.cancel()
        }
        #endif
        if let closed = notification.object as? NSWindow, closed === logWindow {
            logWindow = nil
        }
        if let closed = notification.object as? NSWindow, closed === huaweiSizeReview?.alert.window {
            finishHuaweiSizeReview(accept: false)
        }
        if let closed = notification.object as? NSWindow, closed === petalRecommendationAlert?.window {
            dismissPetalRecommendation()
        }
        if let closed = notification.object as? NSWindow, closed === recipientPanel {
            logPickerStatus()
            logActivity("picker_ended")
            #if VENDOR_BETA
            resetVivoRequest()
            #endif
            stopCompletedRecipientDismissal(); cancelOutgoingRetry(); renamingPeer = nil
            clearPeers(); command(["command": "scan", "value": false])
            if !outgoingActive { outgoing = []; selectedFiles = [] }
        }
    }
    private func clearPeers(reopeningPicker: Bool = false) {
        #if VENDOR_BETA
        if !vivoTargets.isEmpty { vivoTargets = [] }
        if vivoRequest != nil && !(reopeningPicker ? canUseVendorPicker : mayRequestVivo) { clearVivoAttempt() }
        #endif
        peers = []; lastPeerUpdate = nil
        xiaomiUnionVisible = false
        huaweiSenderVisible = false
        nearbyBrands = []
        lanSignals = []
    }
    private func logActivity(_ code: String) {
        diagnostics.record(["event": "diagnostic", "detail": code])
    }
    private func logPickerStatus() {
        #if VENDOR_BETA
        if candidatePeers.isEmpty && (!vivoTargets.isEmpty || vivoRequestMessage != nil) {
            logActivity("picker_connection_only")
            return
        }
        #endif
        if candidatePeers.isEmpty {
            logActivity(peers.isEmpty ? "picker_empty" : "picker_hidden")
        } else if !pickerLoggedCandidate {
            pickerLoggedCandidate = true
            logActivity("picker_found")
        }
    }
    private func expirePeerUpdates() {
        if let lastPeerUpdate, lastPeerUpdate.duration(to: .now) >= .seconds(6) { clearPeers() }
    }
    static func engineProcess() -> Process {
        let p = Process()
        p.executableURL = Bundle.main.resourceURL?.appendingPathComponent("Engine/anDropEngine")
        // Python's Path.home()/tempfile must use this app's container too.
        var environment = ProcessInfo.processInfo.environment
        environment["HOME"] = NSHomeDirectory()
        environment["TMPDIR"] = NSTemporaryDirectory()
        environment["ANDROP_SANDBOXED"] = "1"
        p.environment = environment
        return p
    }
    private func startEngine() {
        #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
        // The no-channel launch must be the same sealed account edition as
        // the linked launch. A bad signature or edition is never retried as another mode.
        Task { [weak self] in
            guard let url = XiaomiEngineTrust.bundledURL,
                  await XiaomiEngineTrust.sealedEngine(at: url) != nil else {
                self?.error = L("Could not verify the sharing service.", "无法验证共享服务。")
                return
            }
            guard let self, !self.terminating, self.process == nil else { return }
            self.launchEngine()
        }
        #else
        launchEngine()
        #endif
    }
    private func launchEngine() {
        clearPeers(); outputBuffer.removeAll()
        let p = Self.engineProcess()
        let stdin = Pipe(); let stdout = Pipe()
        p.standardInput = stdin; p.standardOutput = stdout
        #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
        // A missing endpoint disables only account sharing. Never put a
        // registration into the ordinary configure or transfer commands.
        guard let url = XiaomiEngineTrust.bundledURL, p.executableURL == url else { return }
        p.standardError = FileHandle.nullDevice
        let channel = bindingChannelDisabled ? nil : XiaomiLinkedEngine(p)
        if !bindingChannelDisabled, channel == nil { xiaomiLink.bindingChannelUnavailable() }
        #else
        let stderr = Pipe()
        p.standardError = stderr
        #endif
        input = stdin.fileHandleForWriting
        #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
        stdout.fileHandleForReading.readabilityHandler = { [weak self, weak p] handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil; return }
            DispatchQueue.main.async { [weak self, weak p] in
                guard let self, let p, self.process === p, p.isRunning, !self.terminating else { return }
                self.consume(data)
            }
        }
        #else
        stdout.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil; return }
            Task { @MainActor [weak self] in self?.consume(data) }
        }
        // Keep protocol data off system logs; unexpected errors are surfaced by termination state.
        stderr.fileHandleForReading.readabilityHandler = { handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil }
        }
        #endif
        p.terminationHandler = { [weak self] proc in
            let code = proc.terminationStatus
            Task { @MainActor [weak self] in
                guard let self, !self.terminating else { return }
                #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
                guard self.process === proc else { return }
                let retryWithoutBinding = XiaomiLinkedEngine.channelFailedAtLaunch(
                    linked: self.linkedEngine != nil, ready: self.engineReady,
                    reason: proc.terminationReason, status: code)
                self.xiaomiLink.engineStopped()
                self.linkedEngine?.close()
                self.linkedEngine = nil
                self.process = nil
                self.input = nil
                if retryWithoutBinding {
                    self.bindingChannelDisabled = true
                    self.xiaomiLink.bindingChannelUnavailable()
                    self.startEngine()
                    return
                }
                #endif
                self.engineReady = false; self.advertise(); self.clearPeers()
                #if VENDOR_BETA
                self.resetVivoRequest()
                self.clearDiscoveryRequests()
                #endif
                #if VENDOR_BETA || XIAOMI_BETA
                self.recordHostState()
                #endif
                finishHuaweiSizeReview(accept: nil)
                if let id = self.trial.session {
                    self.trial.consume(["session": id, "code": "trial_disconnected", "finished": true])
                }
                if self.checkingLAN {
                    self.checkingLAN = false
                    self.lanSummary = L("Check interrupted. Try again.", "检测中断，请重试。")
                }
                for transfer in self.transfers.filter(\.active) {
                    self.diagnostics.record(["event": "diagnostic", "transfer_id": transfer.id, "detail": "engine_stopped", "errno": Int(code)])
                    self.updateTransfer(["id": transfer.id, "state": "failed", "detail": L("The connection restarted. Please try again.", "连接已重新启动，请重试。")])
                }
                self.error = L("Sharing service stopped (\(code))", "共享服务已停止（\(code)）")
                self.saveHistory()
                if self.restartCount < 2 { self.restartCount += 1; self.startEngine() }
            }
        }
        do {
            try p.run()
            #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
            channel?.didLaunch()
            linkedEngine = channel
            #endif
            process = p
            configureEngine()
        }
        catch {
            #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
            channel?.close()
            #endif
            diagnostics.record(["event": "diagnostic", "detail": "engine_start_failed", "phase": "preparing"])
            self.error = L("Could not start sharing: \(error.localizedDescription)", "无法启动共享：\(error.localizedDescription)")
        }
    }
    @discardableResult
    func command(_ value: [String: Any]) -> Bool {
        guard let input, let bytes = try? JSONSerialization.data(withJSONObject: value) else { return false }
        do { try input.write(contentsOf: bytes + Data([10])); return true }
        catch { self.error = L("Could not connect to the sharing service.", "无法连接到共享服务。"); return false }
    }
    func configureEngine() {
        configuredName = sharingName
        var configuration: [String: Any] = ["command": "configure", "name": configuredName, "language": appLanguage(), "trusted_only": trustedOnly, "auto_accept_trusted": autoAcceptTrusted, "trusted_ids": trustedDevices.map(\.id), "huawei_enabled": receiving && destinationReady]
        configuration["huawei_size_review"] = true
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
                logActivity("destination_access_failed")
                advertise()
                configuration["huawei_enabled"] = false
                self.error = L("Choose the save folder again to allow receiving files.", "请重新选择保存文件夹，以允许接收文件。")
            }
        }
        #if VENDOR_BETA || XIAOMI_BETA
        configuration["observer_sleep"] = asleep
        #endif
        command(configuration)
        command(["command": "enabled", "value": receiveSwitchIsOn])
    }
    private func consume(_ data: Data) {
        outputBuffer.append(data)
        if outputBuffer.count > 4_194_304 { outputBuffer.removeAll(); error = L("The sharing service returned an invalid response.", "共享服务返回了无效响应。"); return }
        while let end = outputBuffer.firstIndex(of: 10) {
            let line = outputBuffer[..<end]; outputBuffer.removeSubrange(...end)
            guard let value = try? JSONSerialization.jsonObject(with: line) as? [String: Any], let event = value["event"] as? String else { continue }
            #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
            if event == "xiaomi_binding" {
                xiaomiLink.receiveBinding(value, line: line)
                continue
            }
            #endif
            #if VENDOR_BETA
            // Do not forward temporary per-phone addresses or handles to any logger.
            if event.hasPrefix("direct_") { continue }
            if event == "vivo_listener" { updateVivoListener(value["code"] as? String ?? ""); continue }
            if event == "vivo_candidates" || event == "honor_candidates" {
                updateDiscoveryRequests(value["candidates"], family: event == "vivo_candidates" ? .vivo : .honor,
                                        announce: value["refresh"] as? Bool != true)
                continue
            }
            if event == "honor_progress" { updateHonorStatus(value["code"] as? String ?? ""); continue }
            if event == "vivo_progress" { updateVivoStatus(value["code"] as? String ?? ""); continue }
            if event == "vivo_request_status" {
                let status = VivoRequestStatus(rawValue: value["code"] as? String ?? "") ?? .unexpected
                updateVivoRequest(value["attempt"] as? String ?? "", status)
                continue
            }
            if event == "diagnostic", trial.running, trial.log.observeTransport(value) { continue }
            #endif
            // updateTransfer merges partial engine events with native state.
            // Record each progress observation once, after that merge.
            if event != "transfer" { diagnostics.record(value) }
            if event == "diagnostic", let detail = value["detail"] as? String,
               DiagnosticsStore.huaweiSendRoutes.contains(detail) { continue }
            #if XIAOMI_BETA
            // Keep Lyra diagnostics in the filtered store only. Legacy status
            // files copy the original detail and the advertised device name.
            if event == "diagnostic", let detail = value["detail"] as? String,
               detail.hasPrefix("lan_lyra_") { continue }
            #endif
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
            case "huawei_size_request":
                showHuaweiSizeReview(value)
            case "huawei_size_closed":
                if let review = huaweiSizeReview, value["id"] as? String == review.id,
                   value["prompt"] as? String == review.prompt {
                    finishHuaweiSizeReview(accept: nil)
                }
            case "trial":
                trial.consume(value)
            case "lan_result":
                guard checkingLAN else { continue }
                checkingLAN = false
                let codes = Set(value["codes"] as? [String] ?? [])
                lanSummary = DiagnosticsStore.lanSummary(codes)
            case "ready":
                #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
                if !engineReady, let linkedEngine { xiaomiLink.engineReady(linkedEngine) }
                #endif
                engineReady = true
                if destinationReady { error = "" }
                advertise()
                #if VENDOR_BETA || XIAOMI_BETA
                recordHostState()
                #endif
                if recipientPanel?.isVisible == true { command(["command": "scan", "value": true]) }
            case "ble_read":
                if let obj = value["value"] { readValue = (try? JSONSerialization.data(withJSONObject: obj)) ?? Data() }
            case "ble_notify":
                if let encoded = value["data"] as? String, let bytes = Data(base64Encoded: encoded) { notifyQueue.append((bytes, value["central"] as? String)); flushNotifications() }
            case "peers":
                guard recipientPanel?.isVisible == true, receiving, engineReady else { clearPeers(); continue }
                lastPeerUpdate = .now
                xiaomiUnionVisible = value["xiaomi_union_visible"] as? Bool == true
                huaweiSenderVisible = value["huawei_sender_visible"] as? Bool == true
                nearbyBrands = value["brand_hints"] as? [String] ?? []
                lanSignals = Set(value["lan_signals"] as? [String] ?? [])
                #if VENDOR_BETA
                updateVivoTargets(value["vivo_requests"])
                #endif
                peers = (value["peers"] as? [[String: String]] ?? []).compactMap { obj in
                    guard let id = obj["id"], let name = obj["name"] else { return nil }
                    #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
                    if id.hasPrefix("lyra:") && !xiaomiLink.canUseBinding { return nil }
                    #endif
                    return Peer(id: id, name: name, brand: obj["brand"] ?? "", kind: Peer.Kind(rawValue: obj["kind"] ?? "") ?? .unknown)
                }
                if !pickerLoggedCandidate && !candidatePeers.isEmpty { logPickerStatus() }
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
    private func showHuaweiSizeReview(_ value: [String: Any]) {
        guard huaweiSizeReview == nil, let id = value["id"] as? String,
              let prompt = value["prompt"] as? String,
              let transfer = transfers.first(where: { $0.id == id && $0.direction == "receive" && $0.active }),
              let count = value["count"] as? Int, count == transfer.count,
              let original = value["original"] as? Int64, original == transfer.total,
              let revised = value["revised"] as? Int64, revised >= 0, original != revised else { return }
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = L("Huawei Share reported a different size", "华为分享的文件总大小有变化")
        alert.informativeText = L(
            "\(fileCountLabel(count)) from \(transfer.peer)\nInitially reported \(original.formatted()) bytes\nFile list total \(revised.formatted()) bytes\n\nContinue only if you expected these files and the new size.",
            "来自 \(transfer.peer) 的 \(count) 个文件\n最初申报 \(original.formatted()) 字节\n文件清单合计 \(revised.formatted()) 字节\n\n请确认文件和新的总大小符合预期后再继续接收。")
        let decline = alert.addButton(withTitle: L("Decline", "拒绝"))
        let accept = alert.addButton(withTitle: L("Accept New Size", "按新大小接收"))
        for button in [decline, accept] {
            button.target = self
            button.action = #selector(decideHuaweiSize(_:))
        }
        huaweiSizeReview = (id, prompt, alert)
        // Keep reading engine events so a timeout or cancellation closes this exact prompt.
        alert.window.delegate = self
        alert.layout()
        alert.window.center()
        NSApp.activate(ignoringOtherApps: true)
        alert.window.makeKeyAndOrderFront(nil)
    }
    @objc private func decideHuaweiSize(_ sender: NSButton) {
        guard let review = huaweiSizeReview, sender.window === review.alert.window else { return }
        finishHuaweiSizeReview(accept: sender === review.alert.buttons.last)
    }
    private func finishHuaweiSizeReview(accept: Bool?) {
        guard let review = huaweiSizeReview else { return }
        huaweiSizeReview = nil
        review.alert.window.orderOut(nil)
        if let accept {
            command(["command": "huawei_size_decision", "id": review.id, "prompt": review.prompt, "accept": accept])
        }
    }
    private func updateTransfer(_ obj: [String: Any]) {
        guard let id = obj["id"] as? String else { return }
        let index: Int
        if let found = transfers.firstIndex(where: { $0.id == id }) { index = found }
        else { transfers.insert(Transfer(id: id), at: 0); index = 0 }
        let previous = transfers[index].state
        if let v = obj["direction"] as? String { transfers[index].direction = v }
        if let v = obj["peer"] as? String { transfers[index].peer = v }
        if let v = obj["state"] as? String { transfers[index].state = v }
        if transfers[index].active {
            #if VENDOR_BETA
            vendorSession.stop(.busy)
            #endif
            stopRadioTrial()
        }
        if let v = obj["name"] as? String { transfers[index].name = v }
        if let v = obj["count"] as? Int { transfers[index].count = v }
        if let v = obj["total"] as? Int64 { transfers[index].total = v }
        if let v = obj["completed"] as? Int64 { transfers[index].completed = v }
        if let v = obj["detail"] as? String { transfers[index].detail = v }
        if let files = obj["files"] as? [[String: Any]] { transfers[index].paths = files.compactMap { $0["path"] as? String } }
        if let identifier = obj["device_identifier"] as? String {
            if ReceiveAccessPolicy.persistentID(identifier) { transfers[index].deviceIdentifier = identifier }
            else if let uuid = UUID(uuidString: identifier) { transfers[index].deviceIdentifier = uuid.uuidString }
        }
        if let identifier = obj["transport_identifier"] as? String, let uuid = UUID(uuidString: identifier) { transfers[index].transportIdentifier = uuid.uuidString }
        if let v = obj["device_kind"] as? String { transfers[index].deviceKind = v }
        if let v = obj["device_brand"] as? String { transfers[index].deviceBrand = v }
        #if VENDOR_BETA
        transfers[index].updateVivoSave(obj, language: language)
        #endif
        let t = transfers[index]
        #if VENDOR_BETA || XIAOMI_BETA
        if previous == "request" { withdrawReceiveOffer(id) }
        #endif
        if !t.active, huaweiSizeReview?.id == id { finishHuaweiSizeReview(accept: nil) }
        // UI-generated failures (including engine restarts) follow the same log path.
        var progress: [String: Any] = ["event": "transfer", "id": t.id, "direction": t.direction, "state": t.state]
        progress["completed"] = obj["completed"]
        progress["total"] = obj["total"]
        diagnostics.record(progress)
        let filenames: [String]
        if t.direction == "send", let item = outgoing.first(where: { $0.id == t.id }) { filenames = item.files.map(\.lastPathComponent) }
        else if !t.paths.isEmpty { filenames = t.paths.map { URL(fileURLWithPath: $0).lastPathComponent } }
        else { filenames = [t.name].filter { ![L("Files", "文件"), "Files", "文件"].contains($0) } }
        #if VENDOR_BETA || XIAOMI_BETA
        let apps: [DiagnosticsStore.RunningApp] = []
        #else
        let apps = diagnostics.needsAppSnapshot(id: t.id, state: t.state) ? NSWorkspace.shared.runningApplications
            .filter { $0.activationPolicy != .prohibited }
            .map { DiagnosticsStore.RunningApp(name: $0.localizedName ?? "Unknown", bundleID: $0.bundleIdentifier) }
            .sorted { ($0.bundleID ?? $0.name) < ($1.bundleID ?? $1.name) } : []
        #endif
        diagnostics.recordContext(id: t.id, direction: t.direction, state: t.state, filenames: filenames, count: t.count,
            allTypesKnown: !filenames.isEmpty && (t.count == 1 || filenames.count == t.count), brand: t.deviceBrand, kind: t.deviceKind, apps: apps,
            savedCount: t.savedCount)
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
                presentStandardOffer(t, event: obj)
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
                recommendQuittingPetal()
            } else if t.state == "cancelled", t.savedCount != nil {
                sendNotification(t, category: "cancelled", title: t.label, body: t.detail, quiet: true)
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
                #if VENDOR_BETA
                // The engine can resume listening before Photos finishes. Ask
                // once after the queue drains, without retaining old handles.
                if self.mayAnswerDiscovery { self.command(["command": "refresh_discovery_requests"]) }
                #endif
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
    private func selectFiles(_ urls: [URL], preserveOriginals: Bool = false) {
        // Each Finder/share/picker handoff is a new selection. Share providers
        // stage another URL for the same file, so URL deduplication cannot keep
        // a previous unsubmitted selection from being sent a second time.
        selectedFiles = []
        addFiles(urls, preserveOriginals: preserveOriginals)
        #if VENDOR_BETA
        if !selectedFiles.isEmpty && vivoAttempt == nil && vivoRequest != nil { vivoRequest = nil }
        #endif
        showRecipients(fileHandoff: true)
    }
    @objc func pickAndSend() {
        let panel = NSOpenPanel(); panel.canChooseDirectories = false; panel.allowsMultipleSelection = true; panel.message = L("Choose files to send", "选择要发送的文件"); panel.prompt = L("Select", "选择")
        guard panel.runModal() == .OK else { return }
        let urls = panel.urls
        guard urls.contains(where: \.isFileURL) else { return }
        selectFiles(urls)
    }
    func chooseDestination() {
        guard !busy else { return }
        let panel = NSOpenPanel(); panel.canChooseFiles = false; panel.canChooseDirectories = true; panel.prompt = L("Use This Folder", "使用此文件夹"); panel.directoryURL = URL(fileURLWithPath: destination)
        if panel.runModal() == .OK, let url = panel.url {
            do {
                try fileAccess.selectDestination(url)
                destination = url.path; destinationReady = true; error = ""; configureEngine(); advertise()
            } catch {
                logActivity("destination_access_failed")
                self.error = L("Could not keep access to this folder. Choose it again.", "无法保留此文件夹的访问权限，请重新选择。")
            }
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
        var label = [peerTitle(peer), peer.deviceLabel(chinese: appLanguage() == "zh")].filter { !$0.isEmpty }.joined(separator: " · ")
        if peerIsAmbiguous(peer) { label += " · " + peer.distinguishingCode(among: peers) }
        let id = UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
        let item = OutgoingPresentation(id: id, peer: peer, files: files, preserveOriginals: preserveOriginals)
        if let previousID, let index = outgoing.firstIndex(where: { $0.id == previousID }) { outgoing[index] = item }
        else { outgoing.append(item) }
        transfers.insert(Transfer(id: id, direction: "send", peer: label, state: "preparing", name: files[0].lastPathComponent, count: files.count, deviceKind: peer.kind.rawValue, deviceBrand: peer.brand), at: 0)
        error = ""
        let bookmarks: [String]
        do { bookmarks = try files.map(FileBookmarks.encode) }
        catch {
            diagnostics.record(["event": "diagnostic", "transfer_id": id, "detail": "lan_trace",
                                "lan_step": "prepare", "lan_outcome": "access_denied", "phase": "preparing"])
            updateTransfer(["id": id, "state": "failed", "detail": L("Choose the files again to allow access.", "请重新选择文件，以允许访问。")]); return
        }
        if !command(["command": "send", "request_id": id, "peer": peer.id, "peer_label": label, "paths": files.map(\.path), "bookmarks": bookmarks, "preserve_originals": preserveOriginals]) {
            diagnostics.record(["event": "diagnostic", "transfer_id": id, "detail": "engine_start_failed", "phase": "preparing"])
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
    func retryOutgoing(_ id: String) {
        guard let item = outgoing.first(where: { $0.id == id }),
              let transfer = transfers.first(where: { $0.id == id }), canRetry(transfer),
              !transfers.contains(where: { $0.direction == "receive" && $0.active }),
              receiving, engineReady, !pendingRetryIDs.contains(id) else { return }
        #if VENDOR_BETA || XIAOMI_BETA
        let lyra = item.peer.id.hasPrefix("lyra:")
        let expiredUnion = item.peer.id.hasPrefix("union:") && !candidatePeers.contains { $0.id == item.peer.id }
        if lyra || expiredUnion {
            // A new discovery handle requires a fresh selection, even for
            // the same display name. Never send to a replacement by name.
            if lyra { command(["command": "lyra_refresh"]) }
            if outgoing.count == 1 && selectedFiles.isEmpty {
                selectedFiles = item.files
                selectedPreserveOriginals = item.preserveOriginals
                outgoing.removeAll()
            } else {
                updateTransfer(["id": id, "detail": L("Select the phone again to send these files.", "请重新选择手机以发送这些文件。")])
            }
            return
        }
        #endif
        pendingRetryIDs.insert(id)
        clearPeers()
        command(["command": "scan", "value": true])
        retryTimeouts[id] = Task { [weak self] in
            do { try await Task.sleep(for: .seconds(15)) } catch { return }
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
                  let peer = candidatePeers.first(where: { $0.id == item.peer.id }) else { continue }
            cancelOutgoingRetry(item.id)
            beginSend(to: peer, files: item.files, preserveOriginals: item.preserveOriginals, replacing: item.id)
        }
        updateCompletedRecipientDismissal()
    }
    #if VENDOR_BETA || XIAOMI_BETA
    private static func removeOfferNotification(_ identifier: String) {
        let center = UNUserNotificationCenter.current()
        center.removePendingNotificationRequests(withIdentifiers: [identifier])
        center.removeDeliveredNotifications(withIdentifiers: [identifier])
    }

    private func withdrawReceiveOffer(_ id: String) {
        guard let offer = receiveOffers.removeValue(forKey: id) else { return }
        if let identifier = offer.notificationID { Self.removeOfferNotification(identifier) }
        // The menu is normally rebuilt only when it opens. Retire live actions too.
        if menuTracking, let menu = item?.menu {
            for row in menu.items where row.representedObject as? String == id &&
                (row.action == #selector(acceptMenu(_:)) || row.action == #selector(declineMenu(_:))) {
                menu.removeItem(row)
            }
        }
    }
    #endif

    func canDecide(_ t: Transfer) -> Bool {
        #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
        if t.deviceBrand == "Xiaomi", t.offerLimit != nil, !xiaomiLink.canUseBinding { return false }
        #endif
        #if VENDOR_BETA || XIAOMI_BETA
        if t.offerLimit != nil { return receiveOffers[t.id] != nil }
        #endif
        return t.state == "request"
    }

    private func presentStandardOffer(_ t: Transfer, event: [String: Any] = [:]) {
        #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
        if t.deviceBrand == "Xiaomi", t.offerLimit != nil, !xiaomiLink.canUseBinding {
            command(["command": "decision", "id": t.id, "accept": false])
            return
        }
        #endif
        var question = L("Accept \(fileCountLabel(t.count))?", "接收 \(t.count) 个文件？")
        #if VENDOR_BETA || XIAOMI_BETA
        if t.offerLimit != nil {
            // Keep consuming cancellation/deadline events even without notifications.
            receiveOffers[t.id] = ReceiveOffer(notificationID: notificationsAllowed ? "offer-" + UUID().uuidString : nil,
                                               files: ReceiveOffer.checkedFiles(event, for: t, forConfirmation: true))
            guard notificationsAllowed else { showWindow(); return }
            question = t.offerQuestion
        }
        #endif
        sendNotification(t, category: "receive", title: L("Files from \(t.peer)", "来自 \(t.peer) 的文件"), body: question)
        if !notificationsAllowed {
            let alert = NSAlert()
            alert.messageText = L("\(fileCountLabel(t.count)) from \(t.peer)", "来自 \(t.peer) 的 \(t.count) 个文件")
            alert.informativeText = L("Save these files to your selected folder?", "将这些文件保存到所选文件夹？")
            alert.addButton(withTitle: L("Accept", "接收"))
            alert.addButton(withTitle: L("Decline", "拒绝"))
            NSApp.activate(ignoringOtherApps: true)
            decide(t, accept: alert.runModal() == .alertFirstButtonReturn)
        }
    }
    func decide(_ transfer: Transfer, accept: Bool) {
        guard let current = transfers.first(where: { $0.id == transfer.id }),
              current.direction == "receive", canDecide(current) else { return }
        let decision: [String: Any] = ["command": "decision", "id": transfer.id, "accept": accept]
        #if VENDOR_BETA || XIAOMI_BETA
        if current.offerLimit != nil {
            if command(decision) { withdrawReceiveOffer(transfer.id) }
            return
        }
        #endif
        command(decision)
        UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [transfer.id])
    }
    func cancel(_ transfer: Transfer) { command(["command": "cancel", "id": transfer.id]) }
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
                NSApp.yieldActivation(toApplicationWithBundleIdentifier: "com.apple.finder")
                if let finder = NSRunningApplication.runningApplications(withBundleIdentifier: "com.apple.finder").first {
                    finder.activate(from: .current, options: [])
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
            appMenu.items[0].title = L("About anDrop", "关于 anDrop")
            appMenu.items[1].title = L("Transfers", "传输")
            appMenu.items.first(where: { $0.action == #selector(checkForUpdates) })?.title = L("Check for Updates…", "检查更新…")
            appMenu.items.last?.title = L("Quit anDrop", "退出 anDrop")
        }
        if let edit = NSApp.mainMenu?.items.last { edit.title = L("Edit", "编辑"); edit.submenu?.title = edit.title; edit.submenu?.items.first?.title = L("Copy", "拷贝"); edit.submenu?.items.last?.title = L("Paste", "粘贴") }
        window?.title = L("anDrop Settings", "anDrop 设置"); recipientPanel?.title = L("Choose a Recipient", "选择接收设备")
    }
    func changeLogin(_ value: Bool) {
        do { if value { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }; startAtLogin = value }
        catch { self.error = L("Could not change login settings: \(error.localizedDescription)", "无法更改登录设置：\(error.localizedDescription)") }
    }
    private func refreshEnvironment() {
        #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
        xiaomiLink.expireIfNeeded()
        #endif
        refreshPhotosAuthorization()
        #if VENDOR_BETA || XIAOMI_BETA
        reconcileBetaReceiver()
        #endif
        #if VENDOR_BETA
        if let status = honorStatus, status.until <= ProcessInfo.processInfo.systemUptime {
            honorStatus = nil
            refreshDiscoveryMenu()
        }
        if let status = vivoStatus, status.until <= ProcessInfo.processInfo.systemUptime {
            vivoStatus = nil
            refreshDiscoveryMenu()
        }
        #endif
        refreshRadioAvailability()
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
        refreshTrialReadiness()
        flushNotifications(); rebuildMenu()
    }
    // Trial frames never enter the OPPO name cache, history or engine.
    private func stopOppoAdvertisement() {
        oppoConfirmed = false
        advertisedName = ""
        if peripheral?.state == .poweredOn { peripheral?.stopAdvertising() }
    }
    private var advertisingAvailable: Bool {
        #if VENDOR_BETA || XIAOMI_BETA
        guard betaRadioAvailable else { return false }
        #endif
        return !terminating && !asleep && receiveSwitchIsOn && serviceReady && engineReady && peripheral?.state == .poweredOn
    }
    private func advertise() {
        #if VENDOR_BETA
        guard !vendorSession.radio.running else { return }
        #endif
        guard advertisingAvailable else {
            disableRadioTrial()
            stopOppoAdvertisement()
            return
        }
        guard !rotation.ownsRadio else { return }
        let name = discoveryID + "B" + displayName
        guard name != advertisedName || peripheral?.isAdvertising != true else { return }
        stopOppoAdvertisement(); advertisedName = name
        peripheral?.startAdvertising([CBAdvertisementDataLocalNameKey: name, CBAdvertisementDataServiceUUIDsKey: [CBUUID(string: "8881")]])
    }
    func peripheralManagerDidUpdateState(_ peripheral: CBPeripheralManager) {
        defer { refreshRadioAvailability() }
        guard peripheral.state == .poweredOn else {
            bluetooth = peripheral.state == .unauthorized ? L("Allow Bluetooth access in System Settings.", "请在系统设置中允许使用蓝牙。") : L("Turn on Bluetooth.", "请打开蓝牙。")
            clearPeers(); serviceReady = false; advertisedName = ""; oppoConfirmed = false
            subscriptions.removeAll(); lastReceiveContact = nil
            disableRadioTrial()
            return
        }
        bluetooth = L("Ready to share with nearby Android devices", "可以与附近的安卓设备共享文件"); peripheral.removeAllServices(); chars.removeAll()
        let service = CBMutableService(type: CBUUID(string: "9999"), primary: true)
        for (uuid, properties): (String, CBCharacteristicProperties) in [("9898", [.read]), ("9896", [.write, .writeWithoutResponse]), ("9895", [.notify]), ("9984", [.notify]), ("9998", [.read])] {
            chars[uuid] = CBMutableCharacteristic(type: CBUUID(string: uuid), properties: properties, value: nil, permissions: [.readable, .writeable])
        }
        service.characteristics = Array(chars.values); peripheral.add(service)
    }
    func peripheralManager(_ peripheral: CBPeripheralManager, didAdd service: CBService, error: (any Error)?) {
        guard error == nil else {
            logActivity("ble_service_failed")
            self.error = L("Could not start Bluetooth receiving.", "无法启动蓝牙接收。")
            return
        }
        serviceReady = true; refreshEnvironment(); advertise()
    }
    func peripheralManagerDidStartAdvertising(_ peripheral: CBPeripheralManager, error: (any Error)?) {
        guard peripheral === self.peripheral, !rotation.ownsRadio,
              advertisingAvailable, !advertisedName.isEmpty else { return }
        oppoConfirmed = error == nil
        #if VENDOR_BETA || XIAOMI_BETA
        recordHostState()
        if error != nil { diagnostics.observeContact("ble_advertising_failed") }
        #endif
        refreshTrialReadiness()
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
            diagnostics.observeContact("ble_access_rejected")
            peripheral.respond(to: request, withResult: .insufficientAuthorization); return
        }
        noteReceiveContact()
        let data = request.characteristic.uuid == CBUUID(string: "9898") ? readValue : Data()
        guard request.offset <= data.count else {
            diagnostics.observeContact("ble_invalid_offset")
            peripheral.respond(to: request, withResult: .invalidOffset); return
        }
        if !data.isEmpty { diagnostics.observeContact("ble_read") }
        request.value = data.subdata(in: request.offset..<data.count); peripheral.respond(to: request, withResult: .success)
    }
    func peripheralManager(_ peripheral: CBPeripheralManager, didReceiveWrite requests: [CBATTRequest]) {
        // Reject the whole ATT batch before retaining fragments or sending commands.
        if requests.contains(where: { !mayAccessReceiveControl($0.central.identifier.uuidString) }) {
            diagnostics.observeContact("ble_access_rejected")
            if let first = requests.first { peripheral.respond(to: first, withResult: .insufficientAuthorization) }
            return
        }
        if !requests.isEmpty { noteReceiveContact() }
        for request in requests {
            let central = request.central.identifier.uuidString; centrals[central] = request.central
            let key = central + request.characteristic.uuid.uuidString
            if request.offset == 0 { writes[key] = Data() }
            guard var value = writes[key], request.offset == value.count, value.count + (request.value?.count ?? 0) <= 65536 else {
                diagnostics.observeContact("ble_invalid_fragment")
                continue
            }
            value.append(request.value ?? Data()); writes[key] = value
            if (try? JSONSerialization.jsonObject(with: value)) != nil {
                diagnostics.observeContact("ble_write")
                command(["command": "write", "uuid": request.characteristic.uuid.uuidString, "central": central, "data": value.base64EncodedString()]); writes[key] = nil
            }
        }
        if let request = requests.first { peripheral.respond(to: request, withResult: .success) }
    }
    func peripheralManager(_ peripheral: CBPeripheralManager, central: CBCentral, didSubscribeTo characteristic: CBCharacteristic) {
        // CoreBluetooth has no API to reject subscription itself; send no application data.
        guard mayAccessReceiveControl(central.identifier.uuidString) else {
            diagnostics.observeContact("ble_access_rejected")
            return
        }
        diagnostics.observeContact("ble_subscribed")
        subscriptions.insert(central.identifier.uuidString + characteristic.uuid.uuidString)
        noteReceiveContact()
        centrals[central.identifier.uuidString] = central; command(["command": "subscribe", "central": central.identifier.uuidString, "uuid": characteristic.uuid.uuidString])
    }
    func peripheralManager(_ peripheral: CBPeripheralManager, central: CBCentral, didUnsubscribeFrom characteristic: CBCharacteristic) {
        subscriptions.remove(central.identifier.uuidString + characteristic.uuid.uuidString)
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
            guard peripheral.updateValue(first.0, for: char, onSubscribedCentrals: target) else { return }; notifyQueue.removeFirst()
        }
    }
    // Only a user-initiated test can emit the fixed Radio 0.2 payloads.
    // The normal OPPO service stays registered throughout the cycle.
    let radioTrialAvailable = Bundle.main.object(forInfoDictionaryKey: "anDropRadioLab") as? Bool == true
    private var radioIdle: Bool {
        !busy && !checkingLAN && !trial.running && !petalRepairing && !petalRunning
            && recipientPanel?.isVisible != true && subscriptions.isEmpty && notifyQueue.isEmpty
            && (lastReceiveContact.map { ProcessInfo.processInfo.systemUptime - $0 >= 10 } ?? true)
    }
    private var oppoAdvertising: Bool {
        oppoConfirmed && peripheral?.isAdvertising == true && !advertisedName.isEmpty
    }
    private func refreshTrialReadiness() {
        let ready = radioTrialAvailable && !rotation.stage.running && advertisingAvailable && radioIdle && oppoAdvertising
        if canStartRadioTrial != ready { canStartRadioTrial = ready }
    }
    private var otherReceiverRunning: Bool {
        let ownPID = ProcessInfo.processInfo.processIdentifier
        return NSWorkspace.shared.runningApplications.contains { app in
            guard app.processIdentifier != ownPID, !app.isTerminated,
                  let id = app.bundleIdentifier else { return false }
            #if VENDOR_BETA || XIAOMI_BETA
            if id == "local.androp.ConnectLab" { return true }
            #endif
            return id == "local.androp.RadioLab" || id == "com.takeruf.anDrop" || (id.hasPrefix("com.takeruf.anDrop.") &&
                app.executableURL?.lastPathComponent == "anDrop")
        }
    }
    private func noteReceiveContact() {
        lastReceiveContact = ProcessInfo.processInfo.systemUptime
        #if VENDOR_BETA
        if vendorSession.radio.running || vendorSession.checkingOpening { vendorSession.stop(.busy) }
        #endif
        stopRadioTrial()
    }
    func beginRadioTrial() {
        guard radioTrialAvailable, !rotation.stage.running else { return }
        refreshTrialReadiness()
        lastConflictCheck = ProcessInfo.processInfo.systemUptime
        rotation.begin(now: lastConflictCheck, ready: canStartRadioTrial,
                       conflict: otherReceiverRunning)
        publishRotation()
        guard rotation.stage.running else { return }
        radioTask = Task { @MainActor [weak self] in
            while !Task.isCancelled {
                do { try await Task.sleep(for: .milliseconds(150)) } catch { return }
                guard !Task.isCancelled, let self, self.rotation.stage.running else { return }
                self.advanceRadioTrial()
            }
        }
    }
    private func advanceRadioTrial() {
        guard advertisingAvailable else { disableRadioTrial(); stopOppoAdvertisement(); return }
        let now = ProcessInfo.processInfo.systemUptime
        if !radioIdle { stopRadioTrial() }
        else if now - lastConflictCheck >= 1 {
            lastConflictCheck = now
            if otherReceiverRunning { interruptRadioTrial(.conflict) }
        }
        let actions = rotation.tick(now: now, oppoOn: oppoAdvertising,
                                    sampleOn: beacon?.isAdvertising == true)
        applyRotation(actions)
    }
    func stopRadioTrial() { interruptRadioTrial(.cancelled) }
    private func interruptRadioTrial(_ reason: RadioStage) {
        guard rotation.stage.running else { return }
        let actions = rotation.stop(reason, now: ProcessInfo.processInfo.systemUptime)
        applyRotation(actions)
    }
    private func disableRadioTrial() {
        guard rotation.stage.running else { return }
        let actions = rotation.disable()
        applyRotation(actions)
    }
    private func publishRotation() {
        if radioStage != rotation.stage { radioStage = rotation.stage }
        if !rotation.stage.running { radioTask?.cancel(); radioTask = nil; beacon = nil }
        refreshTrialReadiness()
    }
    private func applyRotation(_ actions: [AdvertisementRotation.Action]) {
        for action in actions {
            switch action {
            case .pauseOppo:
                stopOppoAdvertisement()
            case .start(let sample):
                guard !otherReceiverRunning else { interruptRadioTrial(.conflict); return }
                guard peripheral?.isAdvertising == false, beacon == nil else {
                    interruptRadioTrial(.failed)
                    return
                }
                let advertiser = RadioTrialBeacon(sample: sample)
                beacon = advertiser
                advertiser.start { [weak self, weak advertiser] success in
                    guard let self, let advertiser, self.beacon === advertiser else { return }
                    guard success else { self.interruptRadioTrial(.failed); return }
                    self.rotation.sampleStarted(now: ProcessInfo.processInfo.systemUptime)
                }
            case .stopSample:
                beacon?.stop()
            case .resumeOppo:
                beacon = nil
                if !oppoConfirmed && peripheral?.isAdvertising == true { stopOppoAdvertisement() }
                advertise()
            }
        }
        publishRotation()
    }

    func beginTrial(_ action: String) {
        guard !trial.running, !radioStage.running, engineReady else { return }
        #if VENDOR_BETA
        guard betaRadioAvailable else {
            trial = TransferTrialState(code: "trial_conflict")
            return
        }
        guard !asleep, !terminating, !busy, !checkingLAN, !vendorSession.running,
              recipientPanel?.isVisible != true else {
            trial = TransferTrialState(code: "trial_busy")
            return
        }
        #endif
        let id = UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
        let first: String = switch action {
        case "nearby": "nearby_scanning"
        case "scan": "union_scanning"
        default: "trial_starting"
        }
        trial = TransferTrialState(session: id, code: first)
        if !command(["command": "trial", "action": action, "session": id]) {
            trial = TransferTrialState(code: "trial_failed")
        }
    }
    func decideTrial(_ prompt: String, accept: Bool) {
        guard let id = trial.session, prompt == trial.prompt else { return }
        trial.prompt = nil
        trial.check = ""
        if !command(["command": "trial", "action": "decision", "session": id, "prompt": prompt, "accept": accept]) {
            trial.consume(["session": id, "code": "trial_disconnected", "finished": true])
        }
    }
    #if VENDOR_BETA
    func checkHuawei(_ choice: String?, opening: Bool) {
        guard trial.code == "nearby_choose", let id = trial.session, let choice,
              let peer = trial.choices.first(where: { $0.id == choice }),
              !opening || peer.supportsOpening else { return }
        guard betaRadioAvailable, !busy, !asleep, !terminating, recipientPanel?.isVisible != true else {
            stopTrial(keepResult: true)
            return
        }
        trial.choices.removeAll()
        if !command(["command": "trial", "action": "nearby_select", "session": id,
                     "id": choice, "opening": opening]) {
            trial.consume(["session": id, "code": "trial_disconnected", "finished": true])
        }
    }
    #endif
    func chooseTrial(_ choice: String?, send: Bool, sample: TrialSample = .text) {
        guard trial.code == "union_choose", let id = trial.session, let choice,
              trial.choices.contains(where: { $0.id == choice }) else { return }
        #if VENDOR_BETA
        guard betaRadioAvailable else {
            command(["command": "trial", "action": "stop", "session": id])
            trial.consume(["session": id, "code": "trial_conflict", "finished": true])
            return
        }
        #endif
        trial.choices.removeAll()
        var request: [String: Any] = ["command": "trial", "action": "select", "session": id, "id": choice, "send": send]
        #if VENDOR_BETA
        if send {
            trial.sample = sample
            request["sample"] = sample.rawValue
        }
        #endif
        if !command(request) {
            trial.consume(["session": id, "code": "trial_disconnected", "finished": true])
        }
    }
    func stopTrial(keepResult: Bool = false) {
        if let id = trial.session {
            command(["command": "trial", "action": "stop", "session": id])
            trial.consume(["session": id, "code": "trial_stopped", "finished": true])
            if keepResult { return }
        }
        trial = TransferTrialState()
    }
    func checkVendorLAN() {
        guard !checkingLAN, !radioStage.running, engineReady, command(["command": "lan_check"]) else { return }
        checkingLAN = true
        lanSummary = L("Open sharing on your phone. Listening for 20 seconds…", "请打开手机互传，正在监听 20 秒…")
    }
    func showDiagnostics(for transferID: String? = nil) {
        // An empty picker and a phone that never reached the Mac have no
        // transfer ID. Never substitute an unrelated historical failure.
        if transferID == nil {
            #if VENDOR_BETA || XIAOMI_BETA
            recordHostState()
            #endif
            if recipientPanel?.isVisible == true { logPickerStatus() }
            logActivity(receiveSwitchIsOn ? "receive_listening" : "receive_disabled")
            logActivity(trustedOnly ? "receive_trusted_only" : "receive_everyone")
        }
        saveDiagnosticReport(for: transferID)
        let panel = logWindow ?? NSWindow(contentRect: NSRect(x: 0, y: 0, width: 532, height: 446),
                                         styleMask: [.titled, .closable, .miniaturizable, .resizable],
                                         backing: .buffered, defer: false)
        panel.title = L("anDrop Logs & Feedback", "anDrop 日志与反馈")
        panel.isReleasedWhenClosed = false
        panel.delegate = self
        panel.contentMinSize = NSSize(width: 510, height: 370)
        panel.contentView = NSHostingView(rootView: DiagnosticsView(model: self))
        if logWindow == nil { panel.center(); logWindow = panel }
        panel.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }
    func closeDiagnostics() { logWindow?.close() }
    func addPhoneToReport(_ phone: ReportedPhone) {
        guard phone.valid else { return }
        saveDiagnosticReport(for: diagnosticSelection, phone: phone)
    }
    private func saveDiagnosticReport(for id: String?, phone: ReportedPhone? = nil) {
        diagnosticSelection = id
        diagnosticMessage = ""
        downloadedLog = nil
        do {
            let version = applicationVersion + " (" + (Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "") + ")"
            let report = try diagnostics.makeReport(transfer: id, appVersion: version, phone: phone, feedback: true)
            diagnosticFile = report.url
            diagnosticText = report.text
        } catch {
            diagnosticFile = nil; diagnosticText = ""
            diagnosticMessage = L("Could not save the log. Check disk space and folder access.", "无法保存日志，请检查磁盘空间和文件夹访问权限。")
        }
    }
    func logAttachment() -> URL? {
        guard let file = diagnosticFile, DiagnosticsStore.matchesPreview(file, text: diagnosticText) else {
            diagnosticMessage = L("This file changed or was moved. Open Logs & Feedback again.", "文件已更改或移动，请重新打开“日志与反馈”。")
            return nil
        }
        return file
    }
    func revealDiagnosticLog() {
        guard let file = logAttachment() else { return }
        NSWorkspace.shared.activateFileViewerSelecting([file])
    }
    func downloadDiagnosticLog() {
        guard let source = logAttachment() else { return }
        do {
            let target: URL
            if let downloadedLog, DiagnosticsStore.matchesPreview(downloadedLog, text: diagnosticText) {
                target = downloadedLog
            } else {
                let folder = try FileManager.default.url(for: .downloadsDirectory, in: .userDomainMask,
                                                        appropriateFor: nil, create: false)
                target = try DiagnosticsStore.exportLog(source, text: diagnosticText, to: folder)
                downloadedLog = target
            }
            diagnosticMessage = L("Saved in Downloads → anDrop Logs.", "已保存到“下载”→ anDrop Logs。")
            NSWorkspace.shared.activateFileViewerSelecting([target])
        } catch {
            diagnosticMessage = L("Couldn’t save a copy. Drag the file above into your email or use Show in Finder.",
                                  "无法保存副本。可将上方文件拖入邮件，或点“在访达中显示”。")
        }
    }
    func copyDiagnosticFile() {
        guard let file = logAttachment() else { return }
        NSPasteboard.general.clearContents()
        diagnosticMessage = NSPasteboard.general.writeObjects([file as NSURL])
            ? L("File copied. Paste it into your email.", "文件已复制，可粘贴到邮件中。")
            : L("Couldn’t copy the file. Drag it into your email.", "无法复制文件，请将文件拖入邮件。")
    }
    private var mailUnavailable: String {
        L("No draft opened. Drag the file into your email and send it to support@takeruf.com.",
          "未能打开草稿，请将文件拖入邮件，发送至 support@takeruf.com。")
    }
    func reportBug() {
        guard let file = logAttachment() else { return }
        let body = L("Please describe which device was sending and what happened. Include the phone model and OS version if known.\n\n\nPlease review the attached anDrop log before sending.",
                     "请简单说明由哪台设备发起传输、是否找到了对方，以及实际结果。如方便，请填写手机型号和系统版本。\n\n\n发送前请检查附件中的 anDrop 日志。")
        guard let service = NSSharingService(named: .composeEmail), service.canPerform(withItems: [body, file]) else {
            diagnosticMessage = mailUnavailable
            return
        }
        service.recipients = ["support@takeruf.com"]
        service.subject = "anDrop " + applicationVersion + L(" — Transfer feedback", " — 传输反馈")
        service.delegate = self
        reportMailService = service
        diagnosticMessage = L("Check the attachment in the draft before sending.", "请确认草稿中已附上日志，再自行发送。")
        service.perform(withItems: [body, file])
    }
    func sharingService(_ sharingService: NSSharingService, didFailToShareItems items: [Any], error: any Error) {
        guard sharingService === reportMailService else { return }
        diagnosticMessage = mailUnavailable
        reportMailService = nil
    }
    func sharingService(_ sharingService: NSSharingService, didShareItems items: [Any]) {
        if sharingService === reportMailService { reportMailService = nil }
    }
    private func notificationCategories() -> Set<UNNotificationCategory> {
        [
            UNNotificationCategory(identifier: "receive", actions: [UNNotificationAction(identifier: "accept", title: L("Accept", "接收")), UNNotificationAction(identifier: "decline", title: L("Decline", "拒绝"))], intentIdentifiers: []),
            UNNotificationCategory(identifier: "failed", actions: [UNNotificationAction(identifier: "logs", title: L("Logs & Feedback", "日志与反馈"), options: [.foreground])], intentIdentifiers: []),
            // Finder owns the foreground for this action. Activating anDrop as
            // well can trigger applicationShouldHandleReopen and show Settings.
            UNNotificationCategory(identifier: "complete", actions: [UNNotificationAction(identifier: "reveal", title: L("Show in Finder", "在访达中显示"))], intentIdentifiers: []),
            UNNotificationCategory(identifier: "cancelled", actions: [UNNotificationAction(identifier: "reveal", title: L("Show in Finder", "在访达中显示"))], intentIdentifiers: []),
            UNNotificationCategory(identifier: "photos-imported", actions: [UNNotificationAction(identifier: "open-photos", title: L("Open Photos", "打开“照片”"))], intentIdentifiers: []),
            UNNotificationCategory(identifier: "photos-imported-with-files", actions: [UNNotificationAction(identifier: "open-photos", title: L("Open Photos", "打开“照片”")), UNNotificationAction(identifier: "reveal", title: L("Show in Finder", "在访达中显示"))], intentIdentifiers: []),
            UNNotificationCategory(identifier: "reveal-failed", actions: [], intentIdentifiers: []),
            UNNotificationCategory(identifier: "photos-import-failed", actions: [UNNotificationAction(identifier: "reveal", title: L("Show in Finder", "在访达中显示"))], intentIdentifiers: []),
            UNNotificationCategory(identifier: "photos-importing", actions: [UNNotificationAction(identifier: "stop-photos-import", title: L("Stop Import", "停止导入")), UNNotificationAction(identifier: "reveal", title: L("Show in Finder", "在访达中显示"))], intentIdentifiers: [], options: [.customDismissAction]),
            UNNotificationCategory(identifier: "manage", actions: [UNNotificationAction(identifier: "manage", title: L("Show Transfers", "查看传输")), UNNotificationAction(identifier: "cancel", title: L("Cancel", "取消"))], intentIdentifiers: [], options: [.customDismissAction])
        ]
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
        #if VENDOR_BETA || XIAOMI_BETA
        // Late delivery/cleanup of a withdrawn request must not touch progress.
        let transferID = transfer.id
        let offerID = category == "receive" ? receiveOffers[transferID]?.notificationID : nil
        let identifier = offerID ?? (isResult ? "result-" + transferID : transferID)
        #else
        let identifier = isResult ? "result-" + transfer.id : transfer.id
        #endif
        if isResult {
            UNUserNotificationCenter.current().removePendingNotificationRequests(withIdentifiers: [transfer.id])
            UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [transfer.id])
        }
        let request = UNNotificationRequest(identifier: identifier, content: content, trigger: nil)
        UNUserNotificationCenter.current().add(request) { [weak self] error in
            let failed = error != nil
            Task { @MainActor [weak self] in
                #if VENDOR_BETA || XIAOMI_BETA
                if let offerID {
                    guard self?.receiveOffers[transferID]?.notificationID == offerID else {
                        Self.removeOfferNotification(offerID)
                        return
                    }
                    if failed { self?.showWindow() }
                    return
                }
                #endif
                guard !failed else { return }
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
        guard category == "complete" || category == "failed" || category == "cancelled" || category == "reveal-failed" || category == "photos-import-failed" || category == "photos-imported" || category == "photos-imported-with-files" else { return nil }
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
        #if VENDOR_BETA
        case "vivo-discovery", "honor-discovery": return !isCurrentDiscoveryBanner(id)
        #endif
        case "manage": return !showProgressNotifications || transfer?.active != true
        case "photos-importing": return !showProgressNotifications || transfer?.photosImport?.active != true
        case "receive":
            guard let transfer else { return true }
            return !canDecide(transfer)
        default: return false
        }
    }
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification, withCompletionHandler completionHandler: @escaping @Sendable (UNNotificationPresentationOptions) -> Void) {
        #if VENDOR_BETA || XIAOMI_BETA
        let identifier = notification.request.identifier
        if identifier.hasPrefix("offer-") {
            let id = Self.notificationTransferID(notification.request)
            Task { @MainActor in
                completionHandler(self.receiveOffers[id]?.notificationID == identifier ? [.banner, .sound] : [])
            }
            return
        }
        #endif
        #if VENDOR_BETA
        if ["vivo-discovery", "honor-discovery"].contains(notification.request.content.categoryIdentifier) {
            completionHandler([.banner])
            return
        }
        #endif
        completionHandler(notification.request.content.userInfo["progressUpdate"] as? Bool == true ? [.banner, .list] : [.banner, .sound])
    }
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse, withCompletionHandler completionHandler: @escaping @Sendable () -> Void) {
        let id = Self.notificationTransferID(response.notification.request)
        #if VENDOR_BETA || XIAOMI_BETA
        let identifier = response.notification.request.identifier
        #endif
        let action = response.actionIdentifier
        let category = response.notification.request.content.categoryIdentifier
        Task { @MainActor in
            defer { completionHandler() }
            #if VENDOR_BETA || XIAOMI_BETA
            if identifier.hasPrefix("offer-"), self.receiveOffers[id]?.notificationID != identifier { return }
            #endif
            self.handleNotificationAction(id: id, action: action, category: category)
        }
    }
    private func handleNotificationAction(id: String, action: String, category: String) {
        #if VENDOR_BETA
        if category == "vivo-discovery" || category == "honor-discovery" {
            guard action == UNNotificationDefaultActionIdentifier, id.hasPrefix(category + "-"),
                  isCurrentDiscoveryBanner(id) else { return }
            clearDiscoveryBanner()
            logActivity(category == "honor-discovery" ? "honor_native_review" : "vivo_native_review")
            showWindow()
            return
        }
        #endif
        guard action != UNNotificationDismissActionIdentifier else {
            if category == "manage" || category == "photos-importing" { self.dismissedProgressNotifications.insert(id) }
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

#if VENDOR_BETA
@MainActor
private struct VivoPortHelp {
    static let serviceName = "VivoConnService"
    static let activityMonitor = URL(fileURLWithPath: "/System/Applications/Utilities/Activity Monitor.app", isDirectory: true)

    let present: (NSAlert) -> NSApplication.ModalResponse
    let copy: (String) -> Bool
    let open: (URL, @escaping @MainActor (Bool) -> Void) -> Void

    static let system = Self(
        present: { alert in
            NSApp.activate(ignoringOtherApps: true)
            return alert.runModal()
        },
        copy: { name in
            let pasteboard = NSPasteboard.general
            pasteboard.clearContents()
            return pasteboard.setString(name, forType: .string)
        },
        open: { url, completion in
            let configuration = NSWorkspace.OpenConfiguration()
            configuration.activates = true
            NSWorkspace.shared.openApplication(at: url, configuration: configuration) { app, error in
                let opened = app != nil && error == nil
                Task { @MainActor in completion(opened) }
            }
        }
    )

    static func instructions() -> NSAlert {
        let alert = NSAlert()
        alert.alertStyle = .informational
        alert.messageText = VivoPortWarning.message
        alert.informativeText = L(
            "VivoConnService may keep running after you close vivo PC Suite. Finish any transfers first.\n\nIn Activity Monitor, press ⌘F, then ⌘V. Select the matching row, click Stop, then choose Quit. If there’s no match, another app may be using the port.\n\nTo try sending again, reopen the recipient list.",
            "关闭 vivo 办公套件后，VivoConnService 可能仍在运行。请先完成正在进行的传输。\n\n在活动监视器中按 ⌘F，再按 ⌘V。选中对应行，点击停止，然后选择「退出」。如果找不到，端口可能被其他应用占用。\n\n要再次发送，请重新打开接收设备列表。"
        )
        alert.addButton(withTitle: L("Copy Name and Open Activity Monitor", "复制名称并打开活动监视器"))
        alert.addButton(withTitle: L("Cancel", "取消")).keyEquivalent = "\u{1b}"
        return alert
    }

    static func failure(copyFailed: Bool) -> NSAlert {
        let alert = NSAlert()
        alert.messageText = copyFailed
            ? L("Couldn’t copy the service name", "无法复制服务名称")
            : L("Couldn’t open Activity Monitor", "无法打开活动监视器")
        alert.informativeText = L(
            "Open Activity Monitor from Spotlight and search for \(serviceName).",
            "请通过聚焦搜索打开活动监视器，并搜索 \(serviceName)。"
        )
        alert.addButton(withTitle: L("OK", "好"))
        return alert
    }
}

private struct VivoPortWarning: View {
    static var message: String { L("vivo Share · Port in use", "vivo 互传 · 端口被占用") }
    static var buttonTitle: String { L("Quit Service…", "退出服务…") }
    let openHelp: () -> Void

    var body: some View {
        HStack(spacing: 8) {
            Label(Self.message, systemImage: "exclamationmark.triangle")
                .font(.callout)
                .fixedSize(horizontal: false, vertical: true)
            Button(Self.buttonTitle, action: openHelp)
                .controlSize(.small)
        }
    }
}

private struct VivoRequestView: View {
    @ObservedObject var model: AppModel

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(L("vivo / iQOO · Connection only", "vivo / iQOO · 仅请求连接"))
                .font(.subheadline.weight(.semibold))
            if let message = model.vivoRequestMessage {
                HStack(spacing: 8) {
                    if model.vivoAttempt != nil { ProgressView().controlSize(.small) }
                    Text(message).font(.callout).fixedSize(horizontal: false, vertical: true)
                }
            }
            if !model.vivoTargets.isEmpty && model.vivoAttempt == nil {
                ScrollView {
                    VStack(spacing: 0) {
                        ForEach(model.vivoTargets) { target in
                            HStack(spacing: 10) {
                                Image(systemName: target.tablet ? "ipad" : "iphone")
                                    .imageScale(.large).foregroundStyle(.secondary).frame(width: 24)
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(verbatim: target.name).lineLimit(1).truncationMode(.middle)
                                    Text(verbatim: target.address).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                                }
                                Spacer(minLength: 4)
                                Button(L("Request Connection…", "请求连接…")) { model.confirmVivoRequest(target) }
                            }.frame(height: 46)
                        }
                    }
                }.scrollBounceBehavior(.basedOnSize)
                    .frame(height: CGFloat(min(3, model.vivoTargets.count)) * 46)
            }
        }.frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 12)
    }
}
#endif

struct RecipientView: View {
    @ObservedObject var model: AppModel
    private var showVivoRequest: Bool {
        #if VENDOR_BETA
        return model.outgoing.isEmpty && (!model.vivoTargets.isEmpty || model.vivoRequestMessage != nil)
        #else
        return false
        #endif
    }
    private var otherLANHint: String? {
        #if VENDOR_BETA
        if model.vivoPortWarning(for: .picker) != nil { return nil }
        #endif
        return model.lanDiscoveryHint
    }
    private let columns = Array(repeating: GridItem(.flexible(), spacing: 12, alignment: .top), count: 4)
    @State private var gridHeight: CGFloat = 124

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                Image(nsImage: NSApplication.shared.applicationIconImage)
                    .resizable().frame(width: 42, height: 42)
                VStack(alignment: .leading, spacing: 3) {
                    Text("anDrop").font(.system(size: 19, weight: .semibold))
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
            #if VENDOR_BETA
            if showVivoRequest {
                VivoRequestView(model: model)
                if !model.visiblePeers.isEmpty { Divider() }
            }
            #endif
            if model.visiblePeers.isEmpty && !showVivoRequest {
                VStack(spacing: 8) {
                    let brands = model.discoveryBrands
                    if !brands.isEmpty {
                        HStack(spacing: 8) {
                            ForEach(brands.prefix(5), id: \.self) { brand in
                                BrandMark(brand: brand, size: 46)
                            }
                            if brands.count > 5 { Text("+\(brands.count - 5)").foregroundStyle(.secondary) }
                        }
                        .accessibilityElement(children: .ignore)
                        .accessibilityLabel(brands.joined(separator: ", "))
                        .help(brands.joined(separator: ", "))
                    } else {
                        ProgressView().controlSize(.small)
                    }
                    if model.showXiaomiDetection {
                        Text(L("Xiaomi Share detected", "已检测到小米互传")).font(.subheadline)
                        #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
                        XiaomiBindingStatus(model: model.xiaomiLink)
                            .font(.caption).foregroundStyle(.secondary).multilineTextAlignment(.center).frame(maxWidth: 300)
                        #elseif VENDOR_BETA || XIAOMI_BETA
                        Text(L("Keep Xiaomi Share on and connect both devices to the same Wi-Fi. Waiting for a receiver…", "请开启小米互传，并将两台设备连接到同一 Wi-Fi。正在等待接收设备…"))
                            .font(.caption).foregroundStyle(.secondary).multilineTextAlignment(.center).frame(maxWidth: 300)
                        #else
                        Text(L("anDrop can’t send files in this mode yet.", "anDrop 暂不支持通过这种方式发送文件。"))
                            .font(.caption).foregroundStyle(.secondary).multilineTextAlignment(.center).frame(maxWidth: 300)
                        #endif
                    } else if let hint = otherLANHint {
                        Text(L("Local network discovery", "局域网发现")).font(.subheadline)
                        Text(hint).font(.caption).foregroundStyle(.secondary)
                            .multilineTextAlignment(.center).frame(maxWidth: 310)
                    } else if brands == ["Huawei"] {
                        Text(L("Huawei Share signal detected", "已检测到华为分享信号")).font(.subheadline)
                        Text(L("Waiting for a compatible receiver on the same Wi-Fi. Bluetooth alone can’t start a transfer.", "正在等待同一 Wi-Fi 下的兼容接收设备。仅检测到蓝牙信号时无法发送。"))
                            .font(.caption).foregroundStyle(.secondary).multilineTextAlignment(.center).frame(maxWidth: 310)
                    } else if !brands.isEmpty {
                        Text(L("Nearby sharing detected", "已检测到附近的互传信号")).font(.subheadline)
                        Text(L("anDrop can’t send using these signals. Keep the receiving device unlocked and discoverable.", "anDrop 暂不支持通过这些信号发送。请保持接收设备解锁并允许附近设备发现。"))
                            .font(.caption).foregroundStyle(.secondary).multilineTextAlignment(.center).frame(maxWidth: 310)
                    } else if model.huaweiSenderVisible && model.peers.isEmpty {
                        Text(L("Huawei Share sender detected", "已检测到华为分享发送信号")).font(.subheadline)
                        Text(L("To receive on the phone, leave its send screen and keep Huawei Share on.",
                               "要用手机接收文件，请退出手机上的发送页面，并保持华为分享开启。"))
                            .font(.caption).foregroundStyle(.secondary).multilineTextAlignment(.center).frame(maxWidth: 310)
                    } else {
                        Text(L("Looking for devices…", "正在查找设备…")).font(.subheadline)
                        // Otherwise a fully hidden list looks like a discovery failure.
                        Text(model.peers.isEmpty
                             ? L("Turn on 互传 or Huawei Share and allow nearby discovery. Use the same Wi-Fi.", "请开启互传或华为分享并允许附近设备发现，同时连接同一 Wi-Fi。")
                             : L("Every nearby device is hidden. Restore them in Settings.", "附近设备均已隐藏，可在设置中恢复显示。"))
                            .font(.caption).foregroundStyle(.secondary).multilineTextAlignment(.center).frame(maxWidth: 270)
                    }
                }.frame(maxWidth: .infinity).frame(height: 128)
            } else if !model.visiblePeers.isEmpty {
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
                .scrollIndicators(.visible)
                .scrollBounceBehavior(.basedOnSize)
                .frame(height: min(gridHeight, model.maximumRecipientGridHeight))
                .clipped()
                .onPreferenceChange(RecipientGridHeightKey.self) { height in
                    if height > 0, abs(gridHeight - height) > 0.5 { gridHeight = height }
                }
                if let hint = otherLANHint, !showVivoRequest {
                    Text(hint).font(.caption).foregroundStyle(.secondary)
                        .multilineTextAlignment(.center).padding(.bottom, 8)
                }
            }
            #if VENDOR_BETA
            if let warning = model.vivoPortWarning(for: .picker) {
                warning.padding(.bottom, 8)
            }
            #endif
            Divider()
            HStack(alignment: .center, spacing: 16) {
                if !model.outgoing.isEmpty {
                    Text(!model.pendingRetryIDs.isEmpty ? L("Looking for devices to retry…", "正在查找设备以重试…") : model.outgoingActive
                         ? L("Click another device to send the same files.", "点击其他设备即可继续发送相同文件。")
                         : L("Sent to \(model.outgoingTransfers.filter { $0.state == "complete" }.count) of \(model.outgoing.count) devices.", "已发送到 \(model.outgoingTransfers.filter { $0.state == "complete" }.count)/\(model.outgoing.count) 台设备。"))
                        .font(.caption).foregroundStyle(.secondary).lineLimit(3)
                    Spacer(minLength: 0)
                } else if showVivoRequest {
                    Text(L("A PC connection request sends no files.", "请求连接电脑不会发送文件。"))
                        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 0)
                } else if !model.discoveryBrands.isEmpty {
                    ProgressView().controlSize(.small)
                    Text(L("Looking for compatible devices…", "正在查找兼容设备…"))
                        .font(.caption).foregroundStyle(.secondary)
                    Spacer(minLength: 0)
                } else {
                    Text(model.candidatePeers.contains(where: model.peerIsAmbiguous)
                         ? L("Same name? Right-click a device icon to rename or hide it.", "设备重名？右键点击设备图标即可重命名或隐藏。")
                         : L("Click a device to send. You can send to others too.", "点击设备即可发送，也可继续点击其他设备。"))
                        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 0)
                }
                Button(L("Logs…", "日志…")) {
                    model.showDiagnostics(for: model.outgoing.count == 1 ? model.outgoing.first?.id : nil)
                }.help(L("Logs & Feedback", "日志与反馈"))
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
        _draft = State(initialValue: model.peerAliases[peer.aliasKey] ?? "")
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
        [model.peerTitle(peer), peer.deviceLabel(chinese: appLanguage() == "zh"), model.peerIsAmbiguous(peer) ? peer.distinguishingCode(among: model.peers) : ""]
            .filter { !$0.isEmpty }.joined(separator: ", ")
    }
    private var avatar: some View {
        RecipientAvatar(peer: peer)
            .background { if let transfer { RecipientProgressRing(progress: transfer.progress) } }
            .padding(6)
    }
    private var name: some View {
        Text(model.peerTitle(peer)).font(.system(size: 12, weight: .medium))
            .multilineTextAlignment(.center).lineLimit(2)
    }
    private func send() { model.send(to: peer) }
    @ViewBuilder private var commands: some View {
        if !peer.isSessionOnly {
            Button(L("Rename Device…", "重命名设备…")) { model.renamePeer(peer) }.disabled(model.busy)
            Button(L("Hide from Candidates", "从候选设备中隐藏")) { model.hidePeer(peer) }.disabled(model.busy)
        }
    }
    private func transferPresentation(_ transfer: Transfer) -> some View {
        VStack(spacing: 6) {
            avatar.accessibilityHidden(true)
            name.accessibilityLabel(accessibleName)
            Text(retrying ? L("Looking for device…", "正在查找设备…") : transfer.progress.label(chinese: appLanguage() == "zh"))
                .font(.system(size: 11)).monospacedDigit()
                .foregroundStyle(!retrying && model.canRetry(transfer) ? Color.red : Color.blue)
                .lineLimit(2).multilineTextAlignment(.center)
            if model.canRetry(transfer), !retrying {
                Text(L("Click to retry", "点击重试")).font(.system(size: 10)).foregroundStyle(.secondary)
            }
        }
    }
    var body: some View {
        VStack(spacing: 6) {
            if let transfer {
                if model.canRetry(transfer) {
                    Button { model.retryOutgoing(transfer.id) } label: { transferPresentation(transfer) }
                        .buttonStyle(.plain)
                        .disabled(!model.receiving || !model.engineReady || retrying)
                        .accessibilityLabel(L("Retry sending to \(accessibleName)", "重试发送到 \(accessibleName)"))
                } else {
                    transferPresentation(transfer)
                }
                if transfer.active {
                    Button(L("Cancel", "取消")) { model.cancel(transfer) }.font(.caption).buttonStyle(.plain)
                }
                if !transfer.detail.isEmpty, model.canRetry(transfer) {
                    Text(transfer.detail).font(.system(size: 10)).foregroundStyle(.secondary)
                        .lineLimit(3).multilineTextAlignment(.center).help(transfer.detail)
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
                if peer.id.hasPrefix("lyra:") {
                    #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
                    Text(L("Wi-Fi · Xiaomi Account", "局域网 · 小米账号"))
                        .font(.system(size: 10)).foregroundStyle(.secondary)
                        .help(L("Choose your own phone. Registration alone doesn’t verify this device.",
                                "请选择本人的手机。账号注册不代表已验证这台设备。"))
                    #else
                    Text(L("Wi-Fi · Unverified", "局域网 · 身份未验证"))
                        .font(.system(size: 10)).foregroundStyle(.secondary)
                        .help(L("Use a trusted Wi-Fi network. Confirm this is the intended phone.", "仅在可信 Wi-Fi 中使用。请确认对方手机无误。"))
                    #endif
                } else if peer.isSessionOnly {
                    Text(L("Check & send", "检查兼容性并发送"))
                        .font(.system(size: 10)).foregroundStyle(.secondary)
                        .help(L("Checks for compatible Wi-Fi sharing before sending.", "先检查是否支持局域网互传，兼容时发送文件。"))
                }
            }
            if model.peerIsAmbiguous(peer) {
                Text(peer.distinguishingCode(among: model.peers)).font(.system(size: 10, design: .monospaced)).foregroundStyle(.secondary)
            }
        }
        .frame(maxWidth: .infinity).padding(.vertical, 4)
        .help([model.peerTitle(peer), model.peerSubtitle(peer)].filter { !$0.isEmpty }.joined(separator: " · "))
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

private struct RecipientAvatar: View {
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

#if VENDOR_BETA
private struct DiscoveryRequestsView: View {
    @ObservedObject var model: AppModel

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if model.mayAnswerDiscovery {
                ForEach(AppModel.DiscoveryFamily.allCases, id: \.self) { family in
                    let requests = model.requests(for: family)
                    let warning = family == .vivo ? model.vivoPortWarning(for: .listener) : nil
                    if let warning { warning }
                    if !requests.isEmpty {
                        prompt(family, requests)
                    } else if warning == nil, let hint = family == .vivo ? model.vivoReceiveHint : model.honorReceiveHint {
                        Label(hint, systemImage: family == .vivo && model.vivoListenerIssue != nil
                              ? "exclamationmark.triangle" : "info.circle")
                            .font(.callout).fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
        }
    }

    private func prompt(_ family: AppModel.DiscoveryFamily, _ requests: [String: String]) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(family.title, systemImage: "wifi").font(.headline)
            Text(family.explanation)
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            ScrollView {
                VStack(spacing: 6) {
                    ForEach(requests.sorted(by: { $0.value < $1.value }), id: \.key) { request in
                        HStack {
                            Text(request.value).monospacedDigit()
                            Spacer()
                            Button(L("Allow Once", "允许一次")) {
                                switch family {
                                case .vivo: model.allowVivoDiscovery(id: request.key, address: request.value)
                                case .honor: model.allowHonorDiscovery(id: request.key, address: request.value)
                                }
                            }
                            .accessibilityLabel(L("Allow discovery by \(request.value) once", "允许 \(request.value) 发现一次"))
                        }.frame(height: 28)
                    }
                }
            }
            .frame(height: CGFloat(min(3, requests.count) * 34))
            .scrollBounceBehavior(.basedOnSize)
        }
        .padding(12).background(.quaternary, in: RoundedRectangle(cornerRadius: 10))
    }
}
#endif

#if VENDOR_BETA || XIAOMI_BETA
private struct ReceiveOfferView: View {
    let transfer: Transfer
    let offer: ReceiveOffer

    var body: some View {
        if offer.files.isEmpty {
            Text(verbatim: transfer.firstFileSummary).font(.callout).fixedSize(horizontal: false, vertical: true)
        } else {
            let size = ByteCountFormatter.string(fromByteCount: transfer.total, countStyle: .file)
            Text(L("Offered files · \(size) total", "对方提供的文件 · 共 \(size)")).font(.callout)
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 6) {
                    ForEach(offer.files.indices, id: \.self) { index in
                        let file = offer.files[index]
                        HStack(alignment: .firstTextBaseline) {
                            Text(verbatim: "\(index + 1).").foregroundStyle(.secondary)
                            Text(verbatim: file.name).lineLimit(nil).fixedSize(horizontal: false, vertical: true)
                                .frame(maxWidth: .infinity, alignment: .leading)
                            Text(verbatim: "\(file.bytes.formatted()) B").fixedSize()
                        }
                    }
                }.font(.callout.monospacedDigit()).padding(.trailing, 8)
            }
            .frame(height: CGFloat(min(offer.files.count, 6)) * 23)
            .id(transfer.id)
        }
        if transfer.deviceBrand == "Xiaomi" {
            Text(L("Accept only if you initiated this transfer.", "仅当你刚刚在手机上发起了这次传输时才接收。"))
                .font(.caption).foregroundStyle(.secondary)
        }
    }
}
#endif

struct TransferListView: View {
    @ObservedObject var model: AppModel
    private var showEmptyState: Bool {
        #if VENDOR_BETA
        if !model.vivoRequests.isEmpty || model.vivoReceiveHint != nil ||
            !model.honorRequests.isEmpty || model.honorReceiveHint != nil { return false }
        #endif
        return model.transfers.isEmpty
    }
    private var entries: [Transfer] {
        model.transfers.filter { $0.active || $0.photosImport?.active == true }
            + model.transfers.filter { !$0.active && $0.photosImport?.active != true }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if !model.error.isEmpty {
                Text(model.error).font(.callout).foregroundStyle(.red).padding()
            }
            #if VENDOR_BETA
            DiscoveryRequestsView(model: model).padding(.horizontal).padding(.top, 10)
            #endif
            if showEmptyState {
                Text(L("No transfers yet", "暂无传输记录")).foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                List(entries) { transfer in
                    VStack(alignment: .leading, spacing: 6) {
                        #if VENDOR_BETA || XIAOMI_BETA
                        Label(transfer.offerLimit == nil ? transfer.historyName : fileCountLabel(transfer.count),
                              systemImage: transfer.historySymbol).font(.headline).lineLimit(2)
                        #else
                        Label(transfer.historyName, systemImage: transfer.historySymbol).font(.headline).lineLimit(2)
                        #endif
                        Text(transfer.peer).font(.callout).foregroundStyle(.secondary)
                        Text(transfer.active ? transferProgressTitle(transfer) : transfer.label)
                            .font(.callout).monospacedDigit()
                        #if VENDOR_BETA || XIAOMI_BETA
                        if transfer.offerLimit != nil, let offer = model.receiveOffers[transfer.id] {
                            ReceiveOfferView(transfer: transfer, offer: offer)
                        }
                        #endif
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
                            if model.canDecide(transfer) {
                                Button(L("Accept", "接收")) { model.decide(transfer, accept: true) }
                                Button(L("Decline", "拒绝")) { model.decide(transfer, accept: false) }
                            } else if transfer.active {
                                Button(L("Cancel", "取消")) { model.cancel(transfer) }
                            }
                            if transfer.photosImport?.active == true {
                                Button(L("Stop Import", "停止导入")) { model.stopPhotosImport(transfer) }
                            }
                            if !transfer.active {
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

struct SettingsView: View {
    @ObservedObject var model: AppModel
    @State private var editingSharingName = false
    #if !XIAOMI_BETA
    @State private var testingTransfers = false
    #endif
    @State private var managingTrustedDevices = false
    @State private var managingHiddenDevices = false
    var body: some View {
        ScrollView {
        VStack(alignment: .leading, spacing: 20) {
            HStack {
                #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
                VStack(alignment: .leading, spacing: 2) {
                    Text("anDrop").font(.title2.bold())
                    Text(applicationVersion).font(.subheadline).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                #else
                Text("anDrop").font(.title2.bold())
                #if VENDOR_BETA || XIAOMI_BETA
                Text(applicationVersion).font(.headline).foregroundStyle(.secondary)
                #endif
                #endif
                Spacer()
                Button { model.showDiagnostics() } label: {
                    Label(L("Logs & Feedback…", "日志与反馈…"), systemImage: "doc.text")
                }
            }
            #if VENDOR_BETA || XIAOMI_BETA
            if !model.receiving {
                Text(L("Quit other copies of anDrop to enable sharing.", "请退出其他正在运行的 anDrop 版本后再收发文件。"))
                    .font(.callout).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
            }
            #endif
            #if VENDOR_BETA
            DiscoveryRequestsView(model: model)
            #endif
            if let incoming = model.transfers.first(where: { model.canDecide($0) }) {
                VStack(alignment: .leading, spacing: 8) {
                    Text(L("\(fileCountLabel(incoming.count)) from \(incoming.peer)", "来自 \(incoming.peer) 的 \(incoming.count) 个文件")).font(.headline)
                    #if VENDOR_BETA || XIAOMI_BETA
                    if let offer = model.receiveOffers[incoming.id] {
                        ReceiveOfferView(transfer: incoming, offer: offer)
                    }
                    #endif
                    HStack { Button(L("Accept", "接收")) { model.decide(incoming, accept: true) }; Button(L("Decline", "拒绝")) { model.decide(incoming, accept: false) } }
                }
            }
            #if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
            XiaomiLinkSettings(model: model.xiaomiLink)
            #endif
            VStack(alignment: .leading, spacing: 8) { Text(L("Save received files to", "接收文件保存位置")).font(.headline); HStack { Text(model.destination).font(.callout).lineLimit(1).truncationMode(.middle); Spacer(); Button(L("Change…", "更改…"), action: model.chooseDestination).disabled(model.busy) }; Text(L("Existing files are never overwritten.", "同名文件不会被覆盖。")).font(.caption).foregroundStyle(.secondary) }
            VStack(alignment: .leading, spacing: 8) {
                Toggle(L("Automatically import pictures and videos to Photos", "自动将照片和视频导入“照片”"), isOn: Binding(get: { model.autoImportToPhotos }, set: model.changeAutoImportToPhotos))
                    .disabled(model.authorizingPhotosImport)
                if model.authorizingPhotosImport {
                    ProgressView(L("Requesting Photos permission…", "正在请求照片图库许可…")).controlSize(.small)
                }
                Text(L("Off by default. Requires permission to add to Photos. Successfully imported pictures, videos and Live Photos are kept only in Photos; their copies are removed from the save folder. Other files and unsuccessful imports stay in the save folder. Turning this off stops after the current item.", "默认关闭，需先允许添加到照片图库。成功导入的照片、视频和实况照片仅保留在“照片”，并从接收文件夹移除副本；其他文件及未成功导入的媒体仍保留。关闭后，完成当前一项即停止。"))
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                if !model.photosImportError.isEmpty {
                    Text(model.photosImportError).font(.caption).foregroundStyle(.red).fixedSize(horizontal: false, vertical: true)
                }
                ForEach(model.activePhotosImports) { transfer in
                    if let progress = transfer.photosImport {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(transfer.historyName).font(.caption.bold()).lineLimit(1)
                            Text(progress.label(chinese: appLanguage() == "zh")).font(.caption).foregroundStyle(.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                            if progress.active {
                                ProgressView(value: progress.fraction).controlSize(.small)
                                Button(L("Stop Import", "停止导入")) { model.stopPhotosImport(transfer) }.font(.caption)
                            }
                        }
                    }
                }
            }
            VStack(alignment: .leading, spacing: 8) {
                Picker(L("Allow Requests From", "接收范围"), selection: Binding(get: { model.trustedOnly }, set: model.changeTrustedOnly)) {
                    Text(L("Trusted Devices Only", "仅限受信任的设备")).tag(true)
                    Text(L("Everyone", "所有人")).tag(false)
                }
                #if XIAOMI_BETA
                Text(L("Xiaomi Share requires Everyone on a trusted Wi-Fi network. Confirm each incoming transfer.",
                       "请在可信 Wi-Fi 下选择「所有人」以接收小米互传文件。每次接收都需确认。"))
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                #endif
                Toggle(L("Automatically accept from trusted devices", "自动接收受信任设备的文件"), isOn: Binding(get: { model.autoAcceptTrusted }, set: model.changeAutoAcceptTrusted))
                Text(L("On by default in both receive modes. Turn off to approve each transfer from trusted devices. Other devices always need approval in Everyone mode.", "默认开启，适用于两种接收范围。关闭后，受信任设备的每次传输也需确认。在“所有人”模式下，其他设备始终需要确认。"))
                    .font(.caption).foregroundStyle(.secondary)
                HStack(alignment: .top, spacing: 12) {
                    VStack(alignment: .leading, spacing: 8) {
                        if model.trustedDevices.isEmpty {
                            Text(L("No trusted devices", "尚未添加受信任的设备"))
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        ForEach(model.trustedDevices) { device in
                            HStack(spacing: 8) {
                                RecipientAvatar(peer: device.peer)
                                    .scaleEffect(0.5).frame(width: 36, height: 36)
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(model.peerTitle(device.peer))
                                        .lineLimit(2).fixedSize(horizontal: false, vertical: true)
                                        .help(model.peerTitle(device.peer))
                                    if device.peer.isAmbiguous(among: model.trustedDevices.map(\.peer), aliases: model.peerAliases, chinese: appLanguage() == "zh") {
                                        Text(device.peer.distinguishingCode(among: model.trustedDevices.map(\.peer)))
                                            .font(.caption.monospaced()).foregroundStyle(.secondary)
                                    }
                                }
                                Spacer(minLength: 0)
                            }
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading)
                    Button(L("Trusted Devices…", "受信任的设备…")) { managingTrustedDevices = true }
                }
                Text(L("Other devices can still see this Mac. In Trusted Devices Only mode, their transfer requests are rejected.", "未受信任的设备仍可发现此 Mac；选择“仅限受信任的设备”后，其传输请求会被拒绝。"))
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                Text(L("To trust a Huawei device, receive a file in Everyone mode, then add it in Trusted Devices.", "添加华为设备前，请在“所有人”模式下接收一次文件，再到“受信任的设备”中添加。"))
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text(L("Hidden Devices", "已隐藏的设备")).font(.headline)
                    Spacer()
                    Button(L("Hidden Devices…", "已隐藏的设备…")) { managingHiddenDevices = true }
                }
                Text(model.hiddenDevices.devices.isEmpty
                     ? L("No hidden devices", "尚未隐藏任何设备")
                     : L("\(model.hiddenDevices.devices.count) hidden", "已隐藏 \(model.hiddenDevices.devices.count) 台"))
                    .font(.caption).foregroundStyle(.secondary)
                Text(L("Hidden devices are left out of the recipient list on this Mac. Receiving is not affected.", "隐藏的设备不会出现在本机的发送候选列表中，不影响接收。"))
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            Picker(L("Language", "语言"), selection: Binding(get: { model.language }, set: model.changeLanguage)) {
                Text(L("System Default", "跟随系统")).tag("system")
                Text("English").tag("en")
                Text("简体中文").tag("zh")
            }
            Divider()
            Toggle(L("Open at Login", "登录时启动"), isOn: Binding(get: { model.startAtLogin }, set: model.changeLogin))
            VStack(alignment: .leading, spacing: 8) {
                Toggle(L("Show progress notifications", "显示进度通知"), isOn: Binding(get: { model.showProgressNotifications }, set: model.changeProgressNotifications))
                Text(L("On by default. Turn off to keep only transfer requests and results. Transfer and Photos import progress remain available in anDrop.", "默认开启。关闭后仅保留接收确认和结果通知，仍可在 anDrop 中查看传输及照片导入进度。"))
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            HStack { Text(model.notificationsAllowed ? L("Notifications: On", "通知：已开启") : L("Notifications: Off", "通知：已关闭")); Spacer(); Button(L("Notification Settings…", "通知设置…")) { if let url = URL(string: "x-apple.systempreferences:com.apple.Notifications-Settings.extension") { NSWorkspace.shared.open(url) } } }
            Text(L("To keep transfer progress on screen, choose Persistent for anDrop in macOS Notification Settings.", "若要让传输进度持续显示在屏幕上，请在 macOS 通知设置中将 anDrop 的提醒样式设为“持续”。"))
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            VStack(alignment: .leading, spacing: 6) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text(model.petalRunning ? L("With Petal · Nearby name “A”", "鸿蒙星河互联运行中 · 附近设备名称“A”") : L("Discoverable as “\(model.displayName)”", "在附近设备中显示为“\(model.displayName)”"))
                    Button { editingSharingName = true } label: { Image(systemName: "pencil") }
                        .buttonStyle(.borderless)
                        .help(L("Change sharing name", "更改共享名称"))
                        .accessibilityLabel(L("Change sharing name", "更改共享名称"))
                        .disabled(model.busy)
                    Spacer(minLength: 0)
                }
                Text(L("Nearby device names: up to 15 UTF-8 bytes (15 ASCII characters or typically 5 Chinese characters). Transfer confirmations use the full sharing name. Leave the custom name blank to use the Mac name.", "附近设备名称上限：15 个 UTF-8 字节（15 个 ASCII 字符（英文、数字等），或通常 5 个汉字）。传输确认使用完整共享名称。自定义名称留空时使用系统电脑名称。"))
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                if model.petalRunning {
                    Text(L("anDrop handles Huawei Share file transfers on its own. We recommend quitting Petal Interconnect before sharing. Coexistence is experimental and may cause discovery or transfer failures. Finish any Petal transfers before quitting it.", "anDrop 已可独立通过华为分享收发文件，建议共享前退出鸿蒙星河互联。共存仍属实验性支持，可能导致设备发现或传输失败。退出前请先完成鸿蒙星河互联中的传输。"))
                        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
            }
            if model.petalRunning {
                Text(L("The Dock icon is shown only while Petal is running to preserve Bluetooth discovery. It hides again after Petal quits.", "仅在鸿蒙星河互联运行期间保留 Dock 图标，以维持蓝牙设备发现；退出鸿蒙星河互联后会自动隐藏。"))
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            if model.petalRunning { Button(model.petalRepairing ? L("Restarting Petal…", "正在重启鸿蒙星河互联…") : L("Repair Discovery with Petal", "修复与鸿蒙星河互联的发现冲突"), action: model.repairPetal).disabled(model.busy || model.petalRepairing) }
            UpdateSettingsView(updates: model.updates, chinese: appLanguage() == "zh", busy: model.busy)
            #if !XIAOMI_BETA
            if model.radioTrialAvailable {
                Button(L("Transfer tests…", "互传测试…")) { testingTransfers = true }
                    .disabled(!model.engineReady || model.busy || model.checkingLAN)
            }
            #endif
            HStack { Button(L("Clear Transfer History", "清除传输记录"), action: model.clearHistory); Spacer(); Text(applicationVersion).font(.caption).foregroundStyle(.secondary) }
            Text(L("Mutual Transfer Alliance · Huawei Share · Same Wi-Fi required.", "互传联盟 · 华为分享 · 需连接同一 Wi-Fi。")).font(.caption).foregroundStyle(.secondary)
            HStack(spacing: 16) {
                Link(L("Privacy Policy", "隐私政策"), destination: URL(string: "https://takeruf.com/\(appLanguage() == "zh" ? "zh" : "en")/projects/androp/privacy")!)
                Link(L("License (GPL-3.0)", "许可证（GPL-3.0）"), destination: URL(string: "https://github.com/TakeruF/androp/blob/main/LICENSE")!)
                Link(L("GitHub Repository", "GitHub 仓库"), destination: URL(string: "https://github.com/TakeruF/androp")!)
            }.font(.caption)
        }.padding(24)
        }.frame(width: 460, height: min(640, (NSScreen.main?.visibleFrame.height ?? 740) - 100))
            .sheet(isPresented: $editingSharingName) {
                SharingNameView(model: model)
            }
            .sheet(isPresented: $managingTrustedDevices) { TrustedDevicesView(model: model) }
            .sheet(isPresented: $managingHiddenDevices) { HiddenDevicesView(model: model) }
            #if !XIAOMI_BETA
            .sheet(isPresented: $testingTransfers) { TransferTrialView(model: model) }
            #endif
    }
}

struct DiagnosticPhoneFields: View {
    @Binding var phone: ReportedPhone
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                TextField(L("Phone model (optional)", "手机型号（选填）"), text: $phone.model)
                TextField(L("OS and version (optional)", "系统及版本（选填）"), text: $phone.os)
            }
            if !phone.valid {
                Text(L("Use a short model and OS version. Omit addresses, IDs and account details.",
                       "请仅填写简短的型号及系统版本，不要填写地址、设备标识或账号信息。"))
                    .font(.caption).foregroundStyle(.orange)
            }
        }
    }
}

struct DiagnosticsView: View {
    @ObservedObject var model: AppModel
    @State private var phone = ReportedPhone()
    @State private var applied = ReportedPhone()
    @State private var editingPhone = false
    @State private var preview = false

    private var ready: Bool { model.diagnosticFile != nil && phone == applied }

    var body: some View {
        VStack(spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 15) {
                    Text(model.diagnosticSelection == nil
                         ? L("Recent transfers and device discovery", "最近的传输与设备查找")
                         : L("Log for this transfer", "本次传输日志"))
                        .font(.title2.bold())
                    if let file = model.diagnosticFile {
                        VStack(alignment: .leading, spacing: 12) {
                            HStack(spacing: 12) {
                                Image(nsImage: NSWorkspace.shared.icon(forFile: file.path))
                                    .resizable().scaledToFit().frame(width: 42, height: 42)
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(verbatim: file.lastPathComponent).font(.headline).lineLimit(1)
                                        .truncationMode(.middle).help(file.lastPathComponent)
                                    Text(ByteCountFormatter.string(fromByteCount: Int64(model.diagnosticText.utf8.count),
                                                                    countStyle: .file) +
                                         L(" · Drag this file into your email", " · 可直接拖入邮件作为附件"))
                                        .font(.callout).foregroundStyle(.secondary)
                                }
                                Spacer(minLength: 0)
                            }
                            .contentShape(Rectangle())
                            .onDrag {
                                guard ready, let item = model.logAttachment() else { return NSItemProvider() }
                                return NSItemProvider(object: item as NSURL)
                            }
                            HStack {
                                Button(L("Show in Finder", "在访达中显示"), action: model.revealDiagnosticLog)
                                Button(L("Copy File", "复制文件"), action: model.copyDiagnosticFile)
                                Spacer()
                                Button(action: model.downloadDiagnosticLog) {
                                    Label(model.downloadedLog == nil
                                          ? L("Save to Downloads", "保存到下载")
                                          : L("Show Saved Copy", "显示已保存的副本"),
                                          systemImage: "arrow.down.to.line")
                                }
                            }.disabled(!ready)
                            Text(L("Save location  ·  Downloads → anDrop Logs", "副本位置  ·  下载 → anDrop Logs"))
                                .font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
                        }.padding(14).background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 12))
                    }
                    VStack(alignment: .leading, spacing: 4) {
                        Text(L("Send feedback to", "反馈邮箱")).font(.headline)
                        Text(verbatim: "support@takeruf.com").textSelection(.enabled)
                        Text(L("Review the log before sending. It may include device models, OS versions, discovery signals, file types and transfer results. Nothing is sent automatically.",
                               "发送前请检查日志。内容可能包括设备型号、系统版本、发现信号、文件类型和传输结果。不会自动发送。"))
                            .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    }
                    DisclosureGroup(L("Add phone details (optional)", "补充手机信息（选填）"), isExpanded: $editingPhone) {
                        VStack(alignment: .leading, spacing: 6) {
                            DiagnosticPhoneFields(phone: $phone)
                            HStack {
                                Button(L("Update Log", "更新日志")) {
                                    model.addPhoneToReport(phone)
                                    if model.diagnosticFile != nil { applied = phone }
                                }.disabled(!phone.valid || phone == applied)
                                if phone != applied {
                                    Button(L("Discard Changes", "放弃更改")) { phone = applied }
                                }
                            }
                        }.padding(.top, 8)
                    }
                    if !editingPhone && phone != applied {
                        Button(L("Review unsaved phone details", "查看尚未保存的手机信息")) { editingPhone = true }
                    }
                    if let file = model.diagnosticFile {
                        DisclosureGroup(L("Preview log and path", "预览日志与文件路径"), isExpanded: $preview) {
                            VStack(alignment: .leading, spacing: 6) {
                                Text(verbatim: file.path).textSelection(.enabled).font(.caption)
                                    .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                                ScrollView([.vertical, .horizontal]) {
                                    Text(verbatim: model.diagnosticText).font(.system(size: 11, design: .monospaced))
                                        .textSelection(.enabled).padding(8)
                                }.frame(maxWidth: .infinity).frame(height: 190)
                                    .background(Color(nsColor: .textBackgroundColor), in: RoundedRectangle(cornerRadius: 6))
                            }.padding(.top, 6)
                        }
                    }
                }.padding(20).frame(maxWidth: .infinity, alignment: .leading)
            }.scrollBounceBehavior(.basedOnSize)
            Divider()
            VStack(alignment: .leading, spacing: 8) {
                if !model.diagnosticMessage.isEmpty {
                    Text(model.diagnosticMessage).font(.callout).fixedSize(horizontal: false, vertical: true)
                }
                HStack {
                    Button(L("Done", "完成"), action: model.closeDiagnostics).keyboardShortcut(.cancelAction)
                    Spacer()
                    Button(action: model.reportBug) {
                        Label(L("New Email with Log…", "新建邮件并附上日志…"), systemImage: "envelope")
                    }.keyboardShortcut(.defaultAction).disabled(!ready)
                }
            }.padding(.horizontal, 20).padding(.vertical, 14)
        }.background(Color(nsColor: .windowBackgroundColor))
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

#if VENDOR_BETA
if CommandLine.arguments.dropFirst().elementsEqual(["--beta-offline-check"]) {
    let session = Session()
    precondition(!session.running && !session.started && applicationVersion.hasSuffix("-beta"))
    session.select(.vivo)
    session.start(phone: "invalid-address")
    precondition(session.signal == .invalid && !session.report.contains("address"))
    session.select(.honor)
    precondition(!session.started && !session.radio.running)
    precondition(shareURLScheme == "androp-beta")
    precondition(Signal.decodeReport("share_service+partial_denied", vendor: .xiaomi, reply: false)
                 == (.share_service, .partial_denied))
    precondition(Signal.decodeReport("pc_share+private", vendor: .vivo, reply: false) == (.failed, nil))
    precondition(Signal.decodeReport("request_no_port", vendor: .vivo, reply: true, opening: true)
                 == (.request_no_port, nil))
    precondition(Signal.decode("request_no_port", vendor: .vivo, reply: true) == .failed)
    let host = DiagnosticHost.current
    let sample = DiagnosticsStore.sanitized(["event": "diagnostic", "detail": "ble_nearby_shape",
        "ble_shape": ["source": "fe35", "kind": "advb", "length": 4, "headerBytes": 1,
                      "layout": "complete", "fields": [["tag": 4, "bytes": 2, "value": "sensitive"]]]])
    precondition(sample?.bleShape?.fields == [.init(tag: 4, bytes: 2)])
    let encoded = try JSONEncoder().encode(sample)
    precondition(!String(decoding: encoded, as: UTF8.self).contains("sensitive"))
    precondition(DiagnosticsStore.sanitized(["event": "diagnostic", "detail": "huawei_transport_failed",
        "phase": "transport_bind", "errno": EADDRINUSE])?.failureKind == .portInUse)
    print("Diagnostic host: model available=\(host.macModel != nil), macOS=\(host.macOS)")
    var testTrace = TransferTrialState(session: "session", code: "union_scanning")
    let fixtureID = UUID().uuidString
    testTrace.consume(["session": "session", "code": "union_lan_preparing", "transfer_id": fixtureID,
                       "probe": ["service9999": "one", "callbacks": 5, "brand": "vivo", "key": "sensitive"]])
    precondition(testTrace.log.observeTransport(["event": "diagnostic", "detail": "lan_trace",
        "transfer_id": fixtureID, "lan_step": "receipt", "lan_outcome": "timeout", "idle_ms": 120000]))
    testTrace.consume(["session": "session", "code": "union_lan_failed", "finished": true])
    precondition(testTrace.report.contains("120000") && !testTrace.report.contains("sensitive"))
    precondition(!testTrace.report.contains(fixtureID.lowercased()) && testTrace.report.contains("service9999"))
    try Session.checkPackagedWorker()
    // The signed engine inherits this app's sandbox. Exercise it through
    // the packaged host, including the offline Huawei discovery fixtures.
    let huaweiCheck = Process()
    huaweiCheck.executableURL = Bundle.main.resourceURL?.appending(path: Session.workerName)
    huaweiCheck.arguments = ["--huawei-check"]
    huaweiCheck.standardInput = FileHandle.nullDevice
    try huaweiCheck.run()
    huaweiCheck.waitUntilExit()
    guard huaweiCheck.terminationStatus == 0 else { exit(1) }
    print("anDrop \(applicationVersion) offline check passed")
    exit(0)
}
#endif
#if XIAOMI_BETA
#if XIAOMI_ACCOUNT_BETA
// A malformed diagnostic invocation must never launch the account UI.
if CommandLine.arguments.dropFirst().contains(where: { $0 == "--beta-offline-check" || $0.hasPrefix("--beta-offline-check=") }),
   !CommandLine.arguments.dropFirst().elementsEqual(["--beta-offline-check"]) { exit(2) }
#endif
if CommandLine.arguments.dropFirst().elementsEqual(["--beta-offline-check"]) {
    precondition(Bundle.main.bundleIdentifier == "com.takeruf.anDrop.beta")
    #if XIAOMI_ACCOUNT_BETA
    precondition(applicationVersion == "1.4.0-xiaomi-account-beta.4")
    precondition(Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String == "14035")
    #else
    precondition(applicationVersion == "1.4.0-xiaomi-beta.2")
    precondition(Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String == "14031")
    #endif
    precondition(shareURLScheme == "androp-beta")
    precondition(Bundle.main.object(forInfoDictionaryKey: "anDropRadioLab") as? Bool != true)
    let fixtureID = UUID().uuidString.lowercased()
    for code in ["lan_lyra_share_wlan", "lan_lyra_medium_missing", "lan_lyra_search_retry"] {
        let discovery = DiagnosticsStore.sanitized(["event": "diagnostic", "detail": code, "transfer_id": fixtureID])
        precondition(discovery?.code == code && discovery?.transfer == nil)
    }
    let negotiation = DiagnosticsStore.sanitized(["event": "diagnostic", "detail": "lan_lyra_trust_mismatch",
        "transfer_id": fixtureID, "phase": "verifying", "destination": "private-sample"])
    precondition(negotiation?.code == "lan_lyra_trust_mismatch" && negotiation?.transfer == fixtureID)
    precondition(DiagnosticsStore.sanitized(["event": "diagnostic", "detail": "lan_lyra_dest_unknown",
        "transfer_id": fixtureID])?.code == nil)
    let sample = DiagnosticsStore.sanitized(["event": "diagnostic", "detail": "lan_trace",
        "transfer_id": fixtureID, "lan_step": "lyra_save", "lan_outcome": "ok",
        "name": "private-sample", "address": "private-address"])
    precondition(sample?.lanStep == "lyra_save" && sample?.lanOutcome == "ok")
    let encoded = try JSONEncoder().encode([negotiation, sample])
    precondition(!String(decoding: encoded, as: UTF8.self).contains("private-"))
    #if XIAOMI_ACCOUNT_BETA
    Task { @MainActor in
        guard await XiaomiBindingSocket.checkPackagedBinding() else { exit(1) }
        print("anDrop \(applicationVersion) offline check passed")
        exit(0)
    }
    dispatchMain()
    #else
    let engine = AppModel.engineProcess()
    engine.arguments = ["--xiaomi-offline-check"]
    engine.standardInput = FileHandle.nullDevice
    let output = Pipe()
    engine.standardOutput = output
    try engine.run()
    let result = output.fileHandleForReading.readDataToEndOfFile()
    engine.waitUntilExit()
    guard engine.terminationStatus == 0,
          String(decoding: result, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines) == "Xiaomi offline check passed"
    else { exit(1) }
    print("anDrop \(applicationVersion) offline check passed")
    exit(0)
    #endif
}
#endif
configureBundleLanguage()
let app = NSApplication.shared
let model = AppModel()
app.setActivationPolicy(NSWorkspace.shared.runningApplications.contains { $0.bundleIdentifier == "com.EMUIInterconnect.app" } ? .regular : .accessory)
app.delegate = model
app.run()
