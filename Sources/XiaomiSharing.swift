// SPDX-License-Identifier: GPL-3.0-only
import AppKit
import SwiftUI

extension XiaomiProblem {
    @MainActor var message: String {
        switch self {
        case .unavailable: L("Could not start Xiaomi sharing.", "小米互传组件未能启动，请重新开启。")
        case .incompatible: L("Unexpected response.", "互传组件响应异常。")
        case .signIn: L("Sign in with your phone’s Xiaomi account.", "请用手机上的小米账号扫码登录。")
        case .startSharing: L("Service unavailable.", "服务未启动。")
        case .offline: L("Device offline. Select it again.", "设备已离线，请重新选择。")
        case .invalidFile: L("Select non-empty local files.", "请重新选择非空本地文件，暂不支持文件夹或链接。")
        case .uncertain: L("Check the other device before retrying.", "结果未确认，请在对端核对后再试。")
        case .failed: L("Transfer failed. Check the local network.", "传输失败，请检查两台设备的局域网连接。")
        }
    }
}

@MainActor final class XiaomiSharing: ObservableObject {
    private static let optIn = "xiaomiCompatibilityEnabled"
    private var discovery: Task<Void, Never>?
    private var generation = UUID()
    private var sending: [String: Task<Void, Never>] = [:]
    @Published private(set) var devices: [XiaomiDevice] = []
    @Published private(set) var status = ""
    @Published private(set) var enabled = false

    private let service: XiaomiService
    private let defaults: UserDefaults
    var publicDiscoveryChanged: (() -> Void)?
    // Never publish a public endpoint while restoring a saved account. Losing
    // a peer or timing out on the helper pipe is not a sign-out.
    private(set) var allowsPublicDiscovery = true {
        didSet {
            if oldValue != allowsPublicDiscovery { publicDiscoveryChanged?() }
        }
    }

    var peers: [Peer] {
        devices.map { Peer(id: $0.peerID, name: $0.device_name, brand: "Xiaomi", kind: $0.isTablet ? .tablet : .phone) }
    }

    init(service: XiaomiService = XiaomiService(), defaults: UserDefaults = .standard) {
        self.service = service
        self.defaults = defaults
        #if XIAOMI_DEV
        // 迁移首版测试开关，不解析或保留原来的整个目录书签。
        if defaults.object(forKey: "xiaomiServiceFolder") != nil {
            defaults.set(true, forKey: Self.optIn)
            defaults.removeObject(forKey: "xiaomiServiceFolder")
        }
        let active = defaults.bool(forKey: Self.optIn)
        enabled = active
        allowsPublicDiscovery = !active
        #endif
    }

    @Published private(set) var qr: NSImage?
    @Published private(set) var phase = ""
    @Published private(set) var received = 0
    @Published private(set) var receiving = false
    @Published private(set) var mode: String?
    @Published private(set) var hasMacBook = false
    @Published private(set) var certificateType: Int?
    @Published private(set) var switching = false
    @Published private(set) var switchError = ""
    var enrolling: Bool { ["start", "scan", "register"].contains(phase) }
    var busy: Bool { receiving || switching || !sending.isEmpty }
    private var lastOffer: String?

    func configure(_ value: Bool) {
        guard !busy, phase != "register", value != enabled else { return }
        enabled = value
        defaults.set(value, forKey: Self.optIn)
        if value {
            allowsPublicDiscovery = false
            refresh()
        } else {
            stop(erase: false)
        }
    }

    private func beginTransition() {
        generation = UUID()
        discovery?.cancel()
        discovery = nil
        switching = true
        devices = []
        switchError = ""
    }

    func stop(erase: Bool) {
        guard !busy, phase != "register" else { return }
        beginTransition()
        status = ""
        qr = nil
        phase = ""
        received = 0
        mode = nil
        hasMacBook = false
        certificateType = nil
        lastOffer = nil
        let helper = service
        Task {
            do {
                try await Task.detached(priority: .userInitiated) { try helper.stop(erase: erase) }.value
                allowsPublicDiscovery = !enabled || erase
            } catch {
                status = L("Could not remove the local identity.", "未能删除本机登录信息。")
            }
            switching = false
            // A cancelled scan restores the previous profile only after the old
            // child has exited. Never race its shutdown with a new snapshot.
            if enabled && !erase { refresh() }
        }
    }

    func login() {
        guard enabled, !busy, !enrolling else { return }
        beginTransition()
        let helper = service
        Task {
            do {
                try await Task.detached(priority: .userInitiated) { try helper.login() }.value
                phase = "start"
            } catch { status = XiaomiProblem.unavailable.message }
            switching = false
            refresh()
        }
    }

    func cancelScan() {
        // Cancelling a second QR must never delete the existing device profiles.
        stop(erase: false)
    }

    func changeIdentity() {
        guard let mode, !busy, !enrolling else { return }
        beginTransition()
        let helper = service
        let apply = !hasMacBook
        Task {
            do {
                try await Task.detached(priority: .userInitiated) {
                    if apply { try helper.enrollMac() }
                    else { try helper.selectMac(mode != "macbook") }
                }.value
                if apply { phase = "start" }
            } catch {
                switchError = L("Could not switch profiles. Check transfers and try again.", "身份切换失败，请在传输结束后重试。")
            }
            switching = false
            refresh()
        }
    }

    func refresh() {
        guard enabled, !switching, discovery == nil else { return }
        let generation = self.generation
        let service = self.service
        discovery = Task {
            let request = Task.detached(priority: .utility) {
                Result { try service.snapshot() }
            }
            let result = await withTaskCancellationHandler { await request.value } onCancel: { request.cancel() }
            guard self.generation == generation else { return }
            switch result {
            case .success(let snapshot):
                receiving = snapshot.receiving == true || snapshot.offer != nil
                devices = (try? snapshot.recipients()) ?? []
                received = snapshot.received ?? 0
                mode = snapshot.mode
                hasMacBook = snapshot.has_macbook ?? false
                certificateType = snapshot.certificate_type
                phase = snapshot.phase ?? ""
                // The SDK can report logged_in=false during registration or a
                // failed restore. Only known signed-out states allow publishing.
                allowsPublicDiscovery = !snapshot.logged_in &&
                    ["", "start", "scan", "failed", "expired"].contains(phase)
                qr = snapshot.qr.flatMap { Data(base64Encoded: $0) }.flatMap { NSImage(data: $0) }
                switch phase {
                case "ready": status = devices.isEmpty ? L("Signed in. Waiting for devices…", "已登录，正在等待同账号设备…") :
                    L("Authenticated devices: \(devices.count)", "已认证设备 \(devices.count) 台")
                case "start": status = L("Requesting QR code…", "正在获取登录二维码…")
                case "scan": status = L("Scan with Xiaomi Account and confirm on your phone.", "请用小米账号扫码并在手机上确认。")
                case "register": status = L("Registering this Mac…", "正在注册这台 Mac…")
                case "failed": status = L("Sign-in failed or expired. Try again.", "登录失败或二维码已失效，请重新扫码。")
                case "wrongAccount": status = L("Use the same Xiaomi account. No certificate was requested.", "扫码账号与当前账号不一致，未申请证书。")
                case "switchFailed": status = L("Certificate saved. Select MacBook again after transfers finish.", "证书已保存，请在传输结束后重新切换。")
                case "registrationFailed" where mode != nil: status = L("MacBook enrollment failed. Tablet mode remains available.", "MacBook 证书申请失败，仍可使用平板模式。")
                case "broken", "registrationFailed": status = L("Unable to use this device identity. Sign out and retry.", "设备身份注册或加载失败，请退出登录后重新扫码。")
                default: status = XiaomiProblem.signIn.message
                }
                if let offer = snapshot.offer, lastOffer != offer.id {
                    // Keep the poll occupied and the controls locked until the
                    // decision returns and a fresh snapshot confirms completion.
                    await confirm(offer)
                    discovery = nil
                    refresh()
                    return
                }
            case .failure(let error):
                if error as? XiaomiProblem == .unavailable { receiving = false }
                devices = []
                qr = nil
                phase = ""
                status = XiaomiProblem.unavailable.message
            }
            discovery = nil
        }
    }

    private func confirm(_ offer: XiaomiSnapshot.Offer) async {
        lastOffer = offer.id
        let alert = NSAlert()
        alert.messageText = L("Receive in Downloads?", "接收到「下载」文件夹？")
        alert.informativeText = [offer.sender, offer.name, ByteCountFormatter.string(fromByteCount: offer.size, countStyle: .file)].joined(separator: "\n")
        alert.addButton(withTitle: L("Decline", "拒绝"))
        alert.addButton(withTitle: L("Receive", "接收"))
        NSApp.activate(ignoringOtherApps: true)
        let timer = Timer(timeInterval: 24, repeats: false) { _ in
            MainActor.assumeIsolated { NSApp.abortModal() }
        }
        RunLoop.main.add(timer, forMode: .modalPanel)
        let yes = alert.runModal() == .alertSecondButtonReturn
        timer.invalidate()
        let helper = service
        try? await Task.detached(priority: .userInitiated) {
            try helper.decide(offer.id, accept: yes)
        }.value
    }

    func owns(_ id: String) -> Bool { sending[id] != nil }

    func cancel(_ id: String) { sending[id]?.cancel() }

    func send(_ id: String, peer: Peer, files: [URL], update: @escaping @MainActor ([String: Any], [URL]?) -> Void) {
        guard enabled, let target = devices.first(where: { $0.peerID == peer.id }) else {
            update(["id": id, "state": "failed", "detail": XiaomiProblem.offline.message], files)
            return
        }
        let service = self.service
        sending[id] = Task {
            let stage = FileManager.default.temporaryDirectory.appendingPathComponent("Mi-" + UUID().uuidString)
            defer {
                sending[id] = nil
                try? FileManager.default.removeItem(at: stage)
            }
            var ids = [String]()
            do {
                let request = Task.detached(priority: .userInitiated) {
                    // Open-panel access belongs to the host. Hand the child a private snapshot.
                    let staged = try files.enumerated().map { index, url in
                        try Task.checkCancellation()
                        let values = try url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey])
                        guard url.isFileURL, values.isRegularFile == true, values.isSymbolicLink == false,
                              (values.fileSize ?? 0) > 0 else { throw XiaomiProblem.invalidFile }
                        let folder = stage.appendingPathComponent(String(index))
                        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
                        let copy = folder.appendingPathComponent(url.lastPathComponent)
                        try FileManager.default.copyItem(at: url, to: copy)
                        return copy
                    }
                    return try service.submit(target, files: staged)
                }
                ids = try await withTaskCancellationHandler { try await request.value } onCancel: { request.cancel() }
                let batch = ids
                var last: XiaomiProgress?
                var requestedCancel = false
                while true {
                    let cancel = Task.isCancelled && !requestedCancel
                    let progress = try await Task.detached(priority: .utility) {
                        try service.progress(batch, cancelling: cancel)
                    }.value
                    requestedCancel = requestedCancel || cancel
                    if progress != last {
                        let retry = progress.retryIndices.map { files[$0] }
                        var detail = progress.state == "failed" ? XiaomiProblem.failed.message : ""
                        if progress.deliveredCount > 0 && progress.state != "complete" {
                            detail = L("Sent \(progress.deliveredCount) of \(files.count).", "已发送 \(progress.deliveredCount)/\(files.count) 个文件。")
                            if !retry.isEmpty && progress.state != "cancelled" {
                                detail += L(" Retry only unsent files.", "仅重试未发送的文件。")
                            }
                        }
                        update(["id": id, "state": progress.state, "completed": progress.completed, "total": progress.total,
                                "detail": detail], progress.terminal ? retry : nil)
                        last = progress
                    }
                    if progress.terminal { return }
                    // After cancellation the parent is permanently cancelled.
                    // Continue pacing polls until any pending receipt arrives.
                    if requestedCancel {
                        try await Task.detached { try await Task.sleep(nanoseconds: 650_000_000) }.value
                    } else {
                        try? await Task.sleep(nanoseconds: 650_000_000)
                    }
                }
            } catch is CancellationError {
                // Only staging or preflight can be cancelled before submission.
                update(["id": id, "state": "cancelled"], [])
            } catch {
                let issue = ids.isEmpty ? (error as? XiaomiProblem ?? .invalidFile) : .uncertain
                update(["id": id, "state": "failed", "detail": issue.message], issue == .uncertain ? [] : files)
            }
        }
    }
}

struct XiaomiSharingSettings: View {
    @ObservedObject var sharing: XiaomiSharing
    let busy: Bool
    private var blocked: Bool { busy || sharing.busy }
    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            Toggle(L("Xiaomi account compatibility mode", "小米同账号兼容模式"), isOn: Binding(get: { sharing.enabled }, set: { sharing.configure($0) }))
                .disabled(blocked || sharing.phase == "register")
            if !sharing.enabled {
                Text(L("If devices are missing, try a separate QR sign-in. Your existing link is kept.", "找不到设备时，可单独扫码尝试兼容模式。原有小米账号关联会保留。"))
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            if sharing.enabled {
                Text(L("Uses a separate sign-in. Turn off to resume your usual link. Accept files individually in Downloads.", "使用独立登录，关闭后恢复原关联。仅限局域网，逐次确认接收并保存到「下载」。"))
                    .font(.caption).foregroundStyle(.secondary)
                if let mode = sharing.mode, let kind = sharing.certificateType {
                    HStack {
                        let name = mode == "macbook" ? "MacBook" : L("Tablet compatibility", "平板兼容")
                        Text(L("\(name) · Certificate type \(kind)", "\(name) · 证书类型 \(kind)"))
                        if !sharing.enrolling {
                            Spacer()
                            let label = !sharing.hasMacBook ? L("Request MacBook certificate…", "申请 MacBook 证书…") :
                                (mode == "macbook" ? L("Switch to tablet", "切回平板模式") : L("Switch to MacBook", "切换到 MacBook"))
                            Button(label) { sharing.changeIdentity() }.disabled(blocked)
                        }
                    }
                    if !sharing.hasMacBook {
                        Text(L("Scan with the same account to request a separate type 14 certificate from Xiaomi. The tablet profile is retained.", "用同一账号扫码后将向小米申请独立的类型 14 证书，原平板身份会保留。"))
                            .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    }
                }
                if !sharing.switchError.isEmpty { Text(sharing.switchError).foregroundStyle(.red) }
                if let image = sharing.qr {
                    Image(nsImage: image).interpolation(.none).resizable().scaledToFit()
                        .frame(width: 168, height: 168).padding(8).background(.white)
                }
                if sharing.received > 0 {
                    Button(L("Show Downloads · \(sharing.received) received this session", "打开下载 · 本次已接收 \(sharing.received) 个文件")) {
                        NSWorkspace.shared.open(FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask)[0])
                    }.buttonStyle(.link)
                }
                Text(sharing.receiving ? L("Receiving files…", "正在接收文件…") :
                    sharing.switching ? L("Please wait…", "请稍候…") : sharing.status)
                    .font(.callout).fixedSize(horizontal: false, vertical: true)
                HStack {
                    if sharing.enrolling {
                        Button(L("Cancel scan", "取消扫码")) { sharing.cancelScan() }
                            .disabled(sharing.phase == "register" || blocked)
                    } else if sharing.mode != nil || ["broken", "registrationFailed"].contains(sharing.phase) {
                        Button(L("Sign out on this Mac", "退出本机登录")) { sharing.stop(erase: true) }
                            .disabled(blocked)
                    } else {
                        Button(L("Sign in with Xiaomi", "小米账号扫码登录")) { sharing.login() }.disabled(blocked)
                    }
                    Button(L("Refresh", "刷新")) { sharing.refresh() }
                }
            }
        }
        .onAppear { sharing.refresh() }
    }
}
