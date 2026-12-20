// SPDX-License-Identifier: GPL-3.0-only
import SwiftUI

enum TrialSample: String, CaseIterable {
    case text, pdf, photo, images, mixed
    case pdfFirst = "pdf_first"

    var title: String {
        switch self {
        case .text: "TXT · 13 B"
        case .pdf: "PDF"
        case .photo: "JPEG"
        case .images: "JPEG + PNG"
        case .mixed: "JPEG + PDF"
        case .pdfFirst: "PDF + JPEG"
        }
    }

    var filenames: String {
        switch self {
        case .text: "anDropFixture.txt"
        case .pdf: "anDrop.pdf"
        case .photo: "anDrop.jpg"
        case .images: "anDrop.jpg + anDrop.png"
        case .mixed: "anDrop.jpg + anDrop.pdf"
        case .pdfFirst: "anDrop.pdf + anDrop.jpg"
        }
    }
}

#if VENDOR_BETA
/// A copy-safe, per-run projection. Identity-bearing live IPC state never
/// conforms to Codable. The LAN task ID is used only to correlate events.
struct TransferTestResult: Codable {
    struct Stage: Codable {
        let code: String
        let ms: Int
    }
    struct Probe: Codable {
        let counts: [String: Int]
        let observations: [String: String]
        let fields: [String]?

        init(_ input: [String: Any]) {
            let services: Set<String> = ["none", "one", "multiple"]
            let faults: Set<String> = ["denied", "off", "bluetooth", "timeout", "permission", "disconnected", "io", "invalid", "other"]
            let capabilities: Set<String> = ["none", "supported", "unsupported", "multiple"]
            let choices: [String: Set<String>] = [
                "brand": ["Xiaomi", "REDMI", "POCO", "vivo", "iQOO", "JOVI", "HONOR", "Huawei"],
                "mode": ["check", "send", "opening"],
                "role": ["sender", "receiver", "both"],
                "advVersion": ["3", "4", "5", "other"],
                "companion": ["seen", "unseen"],
                "pair": ["together", "split"],
                "gatt": ["fe35", "disconnected", "legacy_046a", "services_unavailable",
                         "missing_fe35", "duplicate_fe35", "missing_write", "duplicate_write",
                         "missing_notify", "duplicate_notify", "write_properties", "notify_properties",
                         "missing_cccd", "duplicate_cccd", "gatt_ownership", "invalid_mtu"],
                "service9955": services, "service9999": services,
                "char9954": capabilities, "char9953": capabilities,
                "status": ["length", "json", "object", "state", "extra", "busy", "reason", "optional",
                           "missing_key", "mac", "key", "ready"],
                "fault": faults, "cleanup": faults
            ]
            var labels: [String: String] = [:]
            for (key, values) in choices {
                if let token = input[key] as? String, values.contains(token) { labels[key] = token }
            }
            observations = labels
            var totals: [String: Int] = [:]
            let counters = labels["brand"] == "Huawei"
                ? ["callbacks", "adva", "advb", "paired", "hashShape", "sender", "receiver", "connectable", "candidates"]
                : ["callbacks", "uuid3331", "primary6", "response27", "paired", "valid", "candidates"]
            for key in counters {
                totals[key] = DiagnosticsStore.integer(input[key], in: 0...65535)
            }
            if labels["gatt"] == "fe35" {
                totals["capacity"] = DiagnosticsStore.integer(input["capacity"], in: 20...500)
            }
            counts = totals
            let allowed: Set<String> = ["state", "mac", "key", "reason", "frequency", "band", "dName",
                                        "catShare", "version", "pv", "transferLab", "other"]
            if let keys = input["fields"] as? [String], keys.count <= 16 {
                fields = Array(allowed.intersection(keys)).sorted()
            } else { fields = nil }
        }
    }

    var host = DiagnosticHost.current
    var created = Date().ISO8601Format()
    var sample: String?
    var reportedPhone: ReportedPhone?
    var stage = "setup"
    var elapsedMs = 0
    var steps: [Stage] = []
    var probe: Probe?
    var transport: [DiagnosticsStore.Event] = []
    var omitted = 0
}

struct TrialLog {
    let started = ProcessInfo.processInfo.systemUptime
    var result = TransferTestResult()
    private var transfer: String?

    private var elapsed: Int {
        DiagnosticsStore.milliseconds(ProcessInfo.processInfo.systemUptime - started)
    }

    mutating func observe(_ message: [String: Any], code: String) {
        if let probe = message["probe"] as? [String: Any] {
            result.probe = .init(probe)
        }
        if transfer == nil, code.hasPrefix("union_lan_") {
            transfer = DiagnosticsStore.transferID(message["transfer_id"] as? String)
        }
        result.elapsedMs = elapsed
        guard result.steps.last?.code != code else { return }
        if result.steps.count == 32 { result.steps.remove(at: 1); result.omitted += 1 }
        result.steps.append(.init(code: code, ms: result.elapsedMs))
    }

    mutating func observeTransport(_ message: [String: Any]) -> Bool {
        guard let transfer, message["event"] as? String == "diagnostic",
              DiagnosticsStore.transferID(message["transfer_id"] as? String) == transfer else { return false }
        guard var event = DiagnosticsStore.sanitized(message), event.transfer == transfer,
              let code = event.code, !DiagnosticsStore.scanCodes.contains(code) else { return true }
        event.transfer = nil
        event.elapsedMs = elapsed
        if result.transport.count == 48 { result.transport.remove(at: 4); result.omitted += 1 }
        result.transport.append(event)
        return true
    }
}
#endif

/// Private, in-memory state for the current sheet. Never serialize this value.
struct TransferTrialState {
    struct Choice: Identifiable {
        let id: String
        let name: String
        let brand: String
        let supportsOpening: Bool
    }
    var session: String?
    var code = ""
    private(set) var history: [String] = []
    var sample: TrialSample?
    #if VENDOR_BETA
    var log = TrialLog()
    #endif
    var previous: String { history.last ?? "" }
    var choices: [Choice] = []
    var endpoint = ""
    var pin = ""
    var check = ""
    var prompt: String?
    var running: Bool { session != nil }

    mutating func consume(_ message: [String: Any]) {
        guard let session, message["session"] as? String == session,
              let next = message["code"] as? String,
              DiagnosticsStore.trialCodes.contains(next) else { return }
        let ended = message["finished"] as? Bool == true
        var prior = history
        if next != code && DiagnosticsStore.trialCodes.contains(code) { prior.append(code) }
        history = Array(prior.suffix(15))
        choices = []
        endpoint = ""
        pin = ""
        check = ""
        prompt = nil
        #if VENDOR_BETA
        if log.result.steps.isEmpty && DiagnosticsStore.trialCodes.contains(code) {
            log.result.steps.append(.init(code: code, ms: 0))
        }
        log.observe(message, code: next)
        #endif
        code = next
        if ended { self.session = nil; return }
        switch next {
        case "union_choose", "nearby_choose":
            choices = (message["choices"] as? [[String: String]] ?? []).prefix(20).compactMap {
                guard let id = $0["id"], let name = $0["name"], let brand = $0["brand"] else { return nil }
                return Choice(id: id, name: name, brand: brand,
                              supportsOpening: next == "nearby_choose" && brand == "Huawei" && $0["opening"] == "yes")
            }
        case "trial_listening":
            endpoint = message["endpoint"] as? String ?? ""
            pin = message["pin"] as? String ?? ""
        case "trial_compare", "trial_return_offer", "trial_local_offer":
            check = message["check"] as? String ?? ""
            prompt = message["prompt"] as? String
        default: break
        }
    }

    #if VENDOR_BETA
    // These are stages attempted, not blanket claims of successful pairing or delivery.
    // The report includes only sanitized observations and no prompt or selection handle.
    private var reportCodes: [String] {
        (history + [code]).filter { DiagnosticsStore.trialCodes.contains($0) || $0 == "trial_conflict" }
    }

    var phase: (key: String, title: String) {
        for event in reportCodes.reversed() {
            switch event {
            case "nearby_scanning", "nearby_choose":
                return ("discovery", L("Huawei Share discovery", "发现华为分享设备"))
            case "nearby_connecting", "nearby_profile", "nearby_profile_ready", "nearby_subscribing":
                return ("bluetooth", L("Huawei Bluetooth service", "华为蓝牙服务"))
            case "nearby_opening", "nearby_waiting", "nearby_mode_one":
                return ("nearby_opening", L("Huawei Share initial reply", "华为分享首次响应"))
            case "union_scanning", "union_choose":
                return ("discovery", L("Discovery", "发现设备"))
            case "union_connecting", "union_reading", "union_ready":
                return ("bluetooth", L("Bluetooth connection and status", "蓝牙连接与接收状态"))
            case "union_lan_preparing", "union_lan_connecting", "trial_listening", "trial_tls":
                return ("connection", L("LAN connection", "局域网连接"))
            case "union_lan_negotiating", "trial_version":
                return ("negotiation", L("Protocol negotiation", "协议协商"))
            case "trial_compare", "trial_unpaired":
                return ("lab_pairing", L("Transfer Lab code check", "Transfer Lab 配对码确认"))
            case "union_lan_waiting", "union_lan_offered", "union_lan_thumbnail", "union_lan_declined", "trial_offer", "trial_phone_declined":
                return ("offer", L("File offer", "接收确认"))
            case "union_lan_transferring", "trial_download":
                return ("transfer", L("File transfer", "文件传输"))
            case "union_lan_confirming", "union_lan_complete", "trial_phone_saved":
                return ("receipt", L("Receipt check", "核对手机回执"))
            case "trial_return_offer", "trial_mac_declined", "trial_verify", "trial_mismatch", "trial_verified":
                return ("return", L("Transfer Lab return check", "Transfer Lab 回传校验"))
            case let value where value.hasPrefix("trial_local_"):
                return ("local", L("Mac self-test", "Mac 本地测试"))
            default: continue
            }
        }
        return ("setup", L("Setup", "准备"))
    }

    var finishedResult: TransferTestResult? {
        guard !running, let last = reportCodes.last else { return nil }
        var result = log.result
        if result.steps.isEmpty { result.steps = [.init(code: last, ms: 0)] }
        result.sample = sample?.rawValue
        result.stage = phase.key
        return result
    }

    var report: String { copyReport() }
    func copyReport(phone: ReportedPhone? = nil) -> String {
        guard var result = finishedResult else { return "" }
        result.reportedPhone = phone?.supplied
        let selected = sample.map { " | sample=" + $0.rawValue } ?? ""
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        let trace = (try? encoder.encode(result)).map { String(decoding: $0, as: UTF8.self) } ?? ""
        return Session.version + selected + " | stage=" + phase.key + " | " + reportCodes.joined(separator: " > ") + "\n" + trace
    }
    #endif

    var explanation: String {
        switch code {
        case "nearby_scanning": L("Keep Huawei Share open on your phone. Scanning for up to 20 seconds…", "请保持手机的华为分享页面打开。正在查找，最长 20 秒…")
        case "nearby_none": L("No Huawei Share broadcast detected. On the phone, select a file and open Huawei Share.", "未检测到华为分享广播。请在手机上选择文件并打开华为分享。")
        case "nearby_scan_failed": L("Couldn’t scan. Check Bluetooth access on the Mac.", "无法查找。请检查 Mac 的蓝牙权限。")
        case "nearby_incomplete": L("Only part of a Nearby broadcast arrived. Keep sharing open and scan again.", "只收到部分广播。请保持华为分享页面打开并重新查找。")
        case "nearby_no_name": L("A sharing signal arrived without a usable device name. No connection attempted.", "收到分享信号，但无法确认设备名称。未尝试连接。")
        case "nearby_not_connectable": L("A sharing signal arrived without a connectable advertisement.", "检测到分享信号，未收到可连接的蓝牙广播。")
        case "nearby_duplicate", "nearby_changed", "nearby_overflow":
            L("Couldn’t identify a unique phone. Enable sharing only on your own phone and retry.", "无法唯一确定手机。请仅在自己的手机上开启华为分享并重试。")
        case "nearby_choose": L("Select your own phone within 30 seconds. Skip the test if the name is unfamiliar.", "请在 30 秒内选择自己的手机。无法确认设备名称时请停止。")
        case "nearby_expired": L("The signal expired. Scan again with Huawei Share open.", "信号已过期。请保持华为分享页面打开并重新查找。")
        case "nearby_other_version": L("This broadcast version only supports a service check.", "此广播版本仅支持检查蓝牙服务。")
        case "nearby_connecting": L("Connecting to the selected phone…", "正在连接所选手机…")
        case "nearby_profile": L("Checking the Huawei Bluetooth service…", "正在检查华为蓝牙服务…")
        case "nearby_profile_mismatch": L("The expected Huawei Bluetooth service or characteristics were missing or different. No greeting sent.", "华为蓝牙服务或特征与预期不符。未发送连接请求。")
        case "nearby_profile_ready": L("The Bluetooth service matches. No greeting or file was sent.", "蓝牙服务匹配。未发送连接请求或文件。")
        case "nearby_subscribing": L("Enabling notifications from the phone…", "正在启用手机端蓝牙通知…")
        case "nearby_opening": L("Sending one Huawei Share greeting…", "正在发送一次华为分享连接请求…")
        case "nearby_waiting": L("Waiting for the initial reply…", "正在等待首次响应…")
        case "nearby_mode_one": L("Received a reply in the expected encrypted format. Authentication and file transfer were not tested.", "收到符合预期加密格式的响应。未进行身份认证或文件传输。")
        case "nearby_partial": L("Only part of the reply arrived.", "仅收到部分响应。")
        case "nearby_unexpected": L("The reply had an unexpected format or timing. The check stopped.", "响应格式或时序不符，检查已停止。")
        case "nearby_no_reply": L("The greeting was written. No reply arrived within five seconds.", "连接请求已写入，五秒内未收到响应。")
        case "nearby_timeout", "nearby_connect_failed": L("The Bluetooth check couldn’t finish. Copy the result to see the last stage.", "蓝牙检查未完成。请复制结果查看最后阶段。")
        case "union_scanning": L("Looking for phones for 20 seconds…", "正在查找手机，持续 20 秒…")
        case "union_none": L("No matching Bluetooth signal reached the app. Open sharing on the phone and scan again.", "应用未收到匹配的蓝牙信号。请打开手机的互传页面后重新查找。")
        case "union_bluetooth_denied": L("Bluetooth access was denied. Check Privacy & Security on the Mac.", "蓝牙访问被拒绝。请检查 Mac 的“隐私与安全性”设置。")
        case "union_bluetooth_off": L("Turn on Bluetooth on the Mac and scan again.", "请打开 Mac 的蓝牙后重新查找。")
        case "union_incomplete": L("A sharing signal arrived without both required parts together. Move the phone closer and scan again.", "收到互传信号，但同一次通知中缺少必要的数据。请靠近手机后重新查找。")
        case "union_format": L("A sharing signal used an unrecognized format. Copy the result code below for feedback.", "收到互传信号，但格式无法识别。反馈时请复制下方结果代码。")
        case "union_no_name": L("A receiver had no readable name. Check the phone’s sharing name and scan again.", "接收设备的名称缺失或无法读取。请检查手机的互传名称后重新查找。")
        case "union_lab_seen": L("A test signal was excluded. Close the Lab app on the phone and open built-in sharing.", "已排除测试信号。请关闭手机上的 Lab 应用，打开系统互传。")
        case "union_duplicate": L("Several receivers had the same brand and name. Leave sharing on only for your phone and scan again.", "发现多台同品牌同名设备。请仅保留目标手机的互传功能，再次查找。")
        case "union_changed": L("Receiver details changed during the scan. Keep sharing open and scan again.", "查找期间接收设备的信息发生变化。请保持互传页面打开，重新查找。")
        case "union_overflow": L("The scan exceeded the receiver limit. Try again with fewer devices nearby.", "查找时超过设备数量上限。请在附近设备较少的地方重试。")
        case "union_choose": L("Choose only your own phone within 30 seconds. A connection can briefly start Wi-Fi Direct on the phone.", "请在 30 秒内仅选择自己的手机。连接可能使手机短暂启动 Wi-Fi 直连。")
        case "union_expired": L("Selection expired. Scan again.", "选择已过期，请重新查找。")
        case "union_connecting", "union_lan_preparing": L("Connecting to your phone…", "正在连接手机…")
        case "union_reading": L("Reading receiver status…", "正在读取接收状态…")
        case "union_ready": L("Receiver status read. This route needs a Wi-Fi Direct group. No file sent.", "已读取接收状态。此通道需要 Wi-Fi 直连群组，未发送文件。")
        case "union_busy": L("The phone is busy. Retry later.", "手机正忙，请稍后重试。")
        case "union_scan_failed": L("Scan failed. Check Bluetooth access.", "查找失败，请检查蓝牙权限。")
        case "union_service_missing", "union_handoff_missing", "union_status_missing", "union_ambiguous":
            L("Required Bluetooth services are unavailable or ambiguous.", "所需蓝牙服务不可用或无法唯一确定。")
        case "union_unsupported", "union_status_invalid": L("Unrecognized receiver status. No file sent.", "无法识别接收状态，未发送文件。")
        case "union_connect_failed", "union_read_failed": L("Could not connect or read the receiver status.", "连接或读取接收状态失败。")
        case "union_lan_connecting", "union_lan_negotiating": L("Checking the phone’s LAN connection…", "正在检查手机的局域网连接…")
        case "union_lan_waiting", "union_lan_offered": L("Review the sample on the phone.", "请在手机上确认测试文件。")
        case "union_lan_thumbnail": L("The phone requested a preview. Check the image on the phone.", "手机已请求预览，请查看手机上是否显示图片。")
        case "union_lan_transferring": L("Transferring the sample…", "正在传输测试文件…")
        case "union_lan_confirming": L("Waiting for transfer confirmation…", "正在等待传输完成确认…")
        case "union_lan_complete": L("The phone reported success. Check the sample on the phone.", "手机已报告接收完成，请在手机上核对文件。")
        case "union_lan_failed" where previous == "union_lan_confirming":
            L("Couldn’t confirm receipt. Check the phone for the sample before retrying.", "未能确认接收结果。重试前请先检查手机上是否已有测试文件。")
        case "union_lan_failed": L("The LAN test failed. The codes below show the last stage.", "局域网测试失败。下方代码显示最后的测试阶段。")
        case "union_lan_declined", "trial_phone_declined": L("The phone declined the transfer.", "手机已拒绝接收。")
        case "trial_starting": L("Starting…", "正在启动…")
        case "trial_local_offer": L("Run the 13-byte test on this Mac? No phone will be contacted.", "在此 Mac 上运行 13 字节的本地测试？不会连接手机。")
        case "trial_local_transferring": L("Checking the local test file and receipt…", "正在核对本地测试文件和回执…")
        case "trial_local_verified": L("Local test passed. The saved file and receipt match. No phone was tested.", "本地测试通过，保存的文件和回执均匹配。未测试手机连接。")
        case "trial_local_declined": L("Local test declined.", "已拒绝本地测试。")
        case "trial_local_incomplete": L("Local test failed to verify the saved file and receipt.", "本地测试未能核实保存的文件和回执。")
        case "trial_listening": L("On the phone, tap Pair Wi-Fi and enter both values within 3 minutes.", "在手机上点击 Pair Wi-Fi，3 分钟内输入以下地址和配对码。")
        case "trial_compare": L("Only approve if these six digits also appear on your phone.", "仅在手机也显示以下 6 位数字时确认。")
        case "trial_return_offer": L("Accept the same 13-byte file back for verification? The Mac deletes the test copy automatically.", "接收发回的 13 字节文件并校验？Mac 完成后会自动清理测试副本。")
        case "trial_offer": L("Tap Accept or Reject on the phone.", "请在手机上点击 Accept 或 Reject。")
        case "trial_phone_saved": L("Saved on the phone. Tap Send back to test the return trip.", "手机已保存，请点击 Send back 测试回传。")
        case "trial_tls": L("Waiting for the phone’s pairing check…", "正在等待手机发来配对校验码…")
        case "trial_version": L("Checking the protocol version…", "正在检查协议版本…")
        case "trial_download": L("The phone requested the test file.", "手机已请求测试文件。")
        case "trial_verify": L("Checking the returned file…", "正在核对回传文件…")
        case "trial_mac_declined": L("Return declined. The phone kept the test copy.", "Mac 已拒绝回传，手机保留测试副本。")
        case "trial_verified": L("Round trip verified. Both SHA-256 checks passed.", "往返传输完成，两端 SHA-256 校验通过。")
        case "trial_no_lan", "trial_network_error": L("Check private Wi-Fi and Local Network access.", "请检查私人 Wi-Fi 和本地网络权限。")
        case "trial_unpaired": L("Pairing declined.", "已拒绝配对。")
        case "trial_stopped", "union_lan_cancelled": L("Stopped.", "已停止。")
        case "trial_busy": L("Close the recipient picker, finish other transfers and enable anDrop.", "请关闭设备选择窗口，完成其他传输并开启 anDrop。")
        #if VENDOR_BETA
        case "trial_conflict": L("Quit the other copy of anDrop and wait a few seconds before trying again.", "请退出其他版本的 anDrop，等待几秒后重试。")
        #endif
        case "trial_timeout", "union_timeout": L("Timed out. Start a new test.", "已超时，请重新测试。")
        case "trial_mismatch": L("The returned file did not match.", "回传文件校验失败。")
        case "trial_disconnected": L("The phone disconnected.", "手机已断开连接。")
        default: L("Test failed. See the stage below and the diagnostic report.", "测试未完成。请查看下方阶段和诊断报告。")
        }
    }
}

struct TransferTrialView: View {
    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    private var trial: TransferTrialState { model.trial }
    @State private var selection: String?
    #if VENDOR_BETA
    @State private var sample = TrialSample.text
    @State private var copied = false
    @State private var phone = ReportedPhone()
    #endif

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(L("Transfer tests", "互传测试")).font(.title2.bold())
            if model.radioTrialAvailable && !trial.running {
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        radioSection
                        if !model.radioStage.running { transferTests }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .frame(height: min(540, max(160, (NSScreen.main?.visibleFrame.height ?? 740) - 220)))
            } else {
                transferTests.disabled(model.radioStage.running)
            }
            #if VENDOR_BETA
            if !trial.report.isEmpty && !model.radioStage.running {
                DiagnosticPhoneFields(phone: $phone)
                Text(L("Optional details are included when you copy. Omit names, addresses and IDs.",
                       "选填内容将随结果复制。请勿填写姓名、地址或设备标识。"))
                    .font(.caption).foregroundStyle(.secondary)
            }
            #endif
            Divider()
            HStack {
                if model.radioStage.running {
                    Button(L("Stop", "停止")) { model.stopRadioTrial() }
                } else if trial.running {
                    Button(L("Stop", "停止")) { model.stopTrial(keepResult: true) }
                }
                #if VENDOR_BETA
                if !trial.report.isEmpty && !model.radioStage.running {
                    Button(copied ? L("Copied", "已复制") : L("Copy result", "复制结果")) {
                        NSPasteboard.general.clearContents()
                        copied = NSPasteboard.general.setString(trial.copyReport(phone: phone), forType: .string)
                    }.disabled(!phone.valid)
                }
                #endif
                Spacer()
                Button(L("Done", "完成")) { dismiss() }
            }
        }.padding(22).frame(width: 466)
            #if VENDOR_BETA
            .onChange(of: trial.report) { _, _ in copied = false; phone = ReportedPhone() }
            .onChange(of: phone) { _, _ in copied = false }
            #endif
            .onDisappear {
                if model.radioStage.running { model.stopRadioTrial() }
                model.stopTrial()
            }
    }

    private var radioSection: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 8) {
                Text(L("Automatic Bluetooth rotation", "蓝牙广播自动切换")).font(.headline)
                Text(L("Start a 45-second scan in anDrop Radio 0.2 on Android. This Mac will broadcast fixed samples between normal OPPO discovery intervals. The test sends no files.",
                       "先在 Android 端的 anDrop Radio 0.2 开始 45 秒扫描。Mac 会在正常的 OPPO 发现广播之间轮流广播固定测试数据。此测试不传输文件。"))
                Text(L("OPPO → Xiaomi (short) → OPPO → Xiaomi (split) → OPPO → HONOR → OPPO",
                       "OPPO → 小米（短名称）→ OPPO → 小米（分段）→ OPPO → 荣耀 → OPPO"))
                    .font(.caption).foregroundStyle(.secondary)
                if !radioStatus.isEmpty {
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        if model.radioStage.running { ProgressView().controlSize(.small) }
                        Text(radioStatus)
                    }
                }
                if !model.radioStage.running {
                    Button(L("Start rotation", "开始自动切换")) { model.beginRadioTrial() }
                        .disabled(!model.canStartRadioTrial || trial.running)
                }
            }
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading).padding(6)
        }
    }

    private var radioStatus: String {
        switch model.radioStage {
        case .idle:
            model.canStartRadioTrial ? "" : L("Finish other tests and check Bluetooth and Wi-Fi.", "请先结束其他测试，并检查蓝牙和 Wi-Fi。")
        case .oppo: L("Normal OPPO discovery interval…", "正在使用常规 OPPO 发现广播…")
        case .xiaomiShort: L("1 of 3 · Xiaomi short sample", "1/3 · 小米短名称样本")
        case .xiaomiSplit: L("2 of 3 · Xiaomi split sample", "2/3 · 小米分段样本")
        case .honor: L("3 of 3 · HONOR sample", "3/3 · 荣耀样本")
        case .restoring: L("Restoring OPPO discovery…", "正在恢复 OPPO 发现广播…")
        case .completed: L("Rotation finished. Check anDrop Radio on Android for the results.", "切换已结束。请在 Android 端的 anDrop Radio 查看接收结果。")
        case .cancelled: L("Rotation stopped.", "已停止自动切换。")
        case .failed: L("Rotation failed. Check Bluetooth and try again.", "切换失败。请检查蓝牙后重试。")
        case .unavailable: L("Finish other transfers and check Bluetooth and Wi-Fi.", "请先完成其他传输，并检查蓝牙和 Wi-Fi。")
        case .conflict: L("Quit other copies of anDrop and close anDrop Radio Lab on this Mac, then try again.", "请退出这台 Mac 上的其他 anDrop 实例并关闭 anDrop Radio Lab，然后重试。")
        case .restoreFailed: L("Couldn’t restore OPPO discovery. Check Bluetooth and reopen anDrop.", "无法恢复 OPPO 发现广播。请检查蓝牙并重新打开 anDrop。")
        }
    }

    @ViewBuilder private var transferTests: some View {
        if !trial.running {
            #if VENDOR_BETA
            GroupBox {
                VStack(alignment: .leading, spacing: 8) {
                    Text(L("Huawei Share · HarmonyOS 4.2 and earlier", "华为分享 · HarmonyOS 4.2 及以下")).font(.headline)
                    Text(L("Start scanning here, then select a file on your phone and open Huawei Share. Scanning won’t connect or send the file.",
                           "先在这里开始查找，再在手机上选择文件并打开华为分享。查找时不会自动连接或发送文件。"))
                        .fixedSize(horizontal: false, vertical: true)
                    Button(L("Find Huawei phones", "查找华为手机")) { selection = nil; model.beginTrial("nearby") }
                }.frame(maxWidth: .infinity, alignment: .leading).padding(6)
            }
            #endif
            GroupBox {
                VStack(alignment: .leading, spacing: 8) {
                    Text(L("Built-in sharing", "系统互传")).font(.headline)
                    Text(L("Unlock your Xiaomi, vivo or HONOR phone and enable sharing. Scanning alone won’t connect.", "解锁小米、vivo 或荣耀手机并开启互传。查找时不会自动连接。"))
                        .fixedSize(horizontal: false, vertical: true)
                    #if VENDOR_BETA
                    Picker(L("Test sample", "测试样本"), selection: $sample) {
                        ForEach(TrialSample.allCases, id: \.self) { Text(verbatim: $0.title).tag($0) }
                    }.fixedSize()
                    Text(L("Uses built-in samples only. Images contain color bars.", "仅使用内置样本，图片为彩条测试图。"))
                        .font(.callout).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                    #endif
                    Button(L("Scan for phones", "查找手机")) { selection = nil; model.beginTrial("scan") }
                }.frame(maxWidth: .infinity, alignment: .leading).padding(6)
            }
            GroupBox {
                VStack(alignment: .leading, spacing: 8) {
                    Text("Transfer Lab 0.2").font(.headline)
                    Text(L("Use the test APK on the same private Wi-Fi to send 13 bytes and return them. This tests the companion app independently of built-in sharing.", "在同一私人 Wi-Fi 下使用测试 APK 往返传输 13 字节。此项单独测试辅助应用，不代表系统互传已兼容。"))
                        .fixedSize(horizontal: false, vertical: true)
                    Button(L("Start round trip", "开始往返测试")) { model.beginTrial("pair") }
                }.frame(maxWidth: .infinity, alignment: .leading).padding(6)
            }
        }
        if !trial.code.isEmpty {
            #if VENDOR_BETA
            Text(trial.phase.title).font(.headline)
            if let selected = trial.sample {
                Text(verbatim: selected.filenames).font(.callout).foregroundStyle(.secondary)
            }
            #endif
            HStack {
                if trial.running && trial.prompt == nil && trial.choices.isEmpty { ProgressView().controlSize(.small) }
                Text(trial.explanation).fixedSize(horizontal: false, vertical: true)
            }
            if !trial.endpoint.isEmpty {
                Text(trial.endpoint).font(.title3.monospaced())
                Text(trial.pin).font(.title.monospacedDigit())
                Text(L("Keep the address and code private.", "请勿分享地址和配对码。")).foregroundStyle(.secondary)
            }
            if !trial.check.isEmpty { Text(trial.check).font(.title.monospacedDigit()) }
            if let prompt = trial.prompt {
                HStack {
                    Button(L("Decline", "拒绝")) { model.decideTrial(prompt, accept: false) }
                    Button(trial.code == "trial_compare" ? L("Numbers match", "数字一致") : L("Accept return", "接收回传")) {
                        model.decideTrial(prompt, accept: true)
                    }
                }
            }
            if !trial.choices.isEmpty {
                List(trial.choices, selection: $selection) { peer in
                    Text(verbatim: peer.brand + " · " + peer.name).lineLimit(1).tag(peer.id)
                }.frame(height: 130)
                #if VENDOR_BETA
                if trial.code == "nearby_choose" {
                    let selected = trial.choices.first { $0.id == selection }
                    Text(L("Check service connects without sending data. Test reply also sends one greeting with a temporary ID. No files, pairing or Wi-Fi changes.",
                           "检查服务时仅连接蓝牙。测试响应时还会使用临时标识发送一次连接请求。不会传输文件、配对或切换 Wi-Fi。"))
                        .fixedSize(horizontal: false, vertical: true)
                    HStack {
                        Button(L("Check service", "检查服务")) { model.checkHuawei(selection, opening: false) }
                            .disabled(selected == nil)
                        Button(L("Test reply", "测试响应")) { model.checkHuawei(selection, opening: true) }
                            .disabled(selected?.supportsOpening != true)
                    }
                    if selected?.supportsOpening == false {
                        Text(L("Only the service check is available for this broadcast.", "当前广播仅支持检查服务。"))
                            .foregroundStyle(.secondary)
                    }
                } else {
                    Text(verbatim: sample.filenames).font(.headline)
                    Text(L("Only a compatible LAN receiver will get the sample offer. Other phones get one Bluetooth status check.",
                           "仅向支持局域网传输的接收端发送样本请求。其他设备仅检查一次蓝牙接收状态。"))
                        .fixedSize(horizontal: false, vertical: true)
                    HStack {
                        Button(L("Check connection", "检测连接")) { model.chooseTrial(selection, send: false) }
                        Button(L("Offer sample", "请求发送样本")) { model.chooseTrial(selection, send: true, sample: sample) }
                    }.disabled(selection == nil)
                }
                #else
                Text(L("Try sending offers anDropFixture.txt (13 bytes) only when the compatible LAN service is present. Otherwise it checks Bluetooth status once.", "尝试发送时，仅在发现兼容的局域网服务后才请求发送 anDropFixture.txt（13 字节）。否则仅检查一次蓝牙接收状态。"))
                HStack {
                    Button(L("Check connection", "检测连接")) { model.chooseTrial(selection, send: false) }
                    Button(L("Try sending 13 bytes", "尝试发送 13 字节")) { model.chooseTrial(selection, send: true) }
                }.disabled(selection == nil)
                #endif
            }
            Text([trial.previous,trial.code].filter { !$0.isEmpty }.joined(separator: " → "))
                .font(.caption.monospaced()).foregroundStyle(.secondary).textSelection(.enabled)
        }
    }
}
