// SPDX-License-Identifier: GPL-3.0-only
import CoreBluetooth
import Foundation
import Observation

enum Vendor: String, CaseIterable {
    case xiaomi = "Xiaomi / Redmi"
    case vivo = "vivo / iQOO"
    case honor = "HONOR"
}

enum Signal: String {
    case idle, waiting, stopped, timeout, failed, invalid, unavailable, denied, silent
    case port_busy, partial, partial_denied, partial_busy
    case query, advertisement, txt, connect_info, share_bitmap, share_service
    case pc_share_query, pc_share, mobile_pcsuite, pad_pcsuite, mobile_pc_share, pad_pc_share
    case no_query, replied
    case no_tcp, link_changed, frame_incomplete, frame_invalid, sender_mismatch, other_frame
    case request_port, request_no_port

    static func decode(_ value: String, vendor: Vendor, reply: Bool, opening: Bool = false) -> Self {
        guard let result = Self(rawValue: value), !opening || (reply && vendor == .vivo) else { return .failed }
        switch result {
        case .unavailable, .denied, .port_busy, .failed: return result
        case .invalid, .no_query: return reply && vendor == .vivo ? result : .failed
        case .replied: return reply && vendor == .vivo && !opening ? result : .failed
        case .no_tcp, .link_changed, .frame_incomplete, .frame_invalid, .sender_mismatch, .other_frame,
             .request_port, .request_no_port: return opening ? result : .failed
        case .query, .advertisement, .silent, .partial, .partial_denied, .partial_busy:
            return !reply && vendor != .honor ? result : .failed
        case .txt, .connect_info, .share_bitmap, .share_service:
            return !reply && vendor == .xiaomi ? result : .failed
        case .pc_share_query, .pc_share, .mobile_pcsuite, .pad_pcsuite, .mobile_pc_share, .pad_pc_share:
            return !reply && vendor == .vivo ? result : .failed
        default: return .failed
        }
    }

    // A listener can fail after receiving a packet, or while another interface
    // is still listening. Preserve both the observation and the coverage warning.
    static func decodeReport(_ value: String, vendor: Vendor, reply: Bool, opening: Bool = false) -> (Signal, Signal?) {
        let fields = value.split(separator: "+", omittingEmptySubsequences: false)
        guard let first = fields.first else { return (.failed, nil) }
        let signal = decode(String(first), vendor: vendor, reply: reply, opening: opening)
        if fields.count == 1 { return (signal, nil) }
        guard fields.count == 2, !reply, vendor != .honor,
              [.query, .advertisement, .txt, .connect_info, .share_bitmap, .share_service,
               .pc_share_query, .pc_share, .mobile_pcsuite, .pad_pcsuite,
               .mobile_pc_share, .pad_pc_share].contains(signal),
              let issue = Signal(rawValue: String(fields[1])),
              [.unavailable, .denied, .port_busy, .partial, .partial_denied, .partial_busy].contains(issue)
        else { return (.failed, nil) }
        return (signal, issue)
    }
}

/// Host and listener both use monotonic time, each relative to its own start.
/// Signals from the two channels must not be attributed to a single phone.
struct ConnectionTestResult: Codable, Equatable {
    struct Mark: Codable, Equatable {
        let code: String
        let ms: Int
    }
    let mode: String
    let stage: String
    let bluetooth: String?
    let lan: String?
    let warning: String?
    let elapsedMs: Int
    let host: [Mark]
    let listener: [Mark]
    var auth = "not_tested"
    var transfer = "not_tested"

    var summary: String {
        func times(_ marks: [Mark]) -> String {
            marks.map { $0.code + ":" + String($0.ms) }.joined(separator: ",")
        }
        var detail = "mode=\(mode) | elapsed_ms=\(elapsedMs) | host_ms=" + times(host)
        if !listener.isEmpty { detail += " | listener_ms=" + times(listener) }
        return detail
    }
}

/// Revalidate every fixed code from the helper, even when the verdict itself
/// parsed correctly. Never echo an unrecognized line or any stderr output.
struct ListenerResult {
    let signal: Signal
    let warning: Signal?
    let marks: [ConnectionTestResult.Mark]

    init?(_ data: Data, vendor: Vendor, reply: Bool, opening: Bool) {
        guard vendor != .honor, (!reply || vendor == .vivo), !opening || reply,
              data.count <= 1024, data.last == 10,
              data.dropLast().allSatisfy({ (32...126).contains($0) }) else { return nil }
        let fields = String(decoding: data.dropLast(), as: UTF8.self).split(separator: "|", omittingEmptySubsequences: false)
        guard let first = fields.first, fields.count <= 31 else { return nil }
        (signal, warning) = Signal.decodeReport(String(first), vendor: vendor, reply: reply, opening: opening)
        guard signal != .failed || first == "failed" else { return nil }
        var allowed: Set<String>
        if reply {
            allowed = ["route", "reserve_tcp", "bind_udp", "join_udp", "wait_query", "datagram", "query", "send_reply", "reply_sent"]
            allowed.formUnion(["query_encoding", "query_framing", "query_fields", "query_service"])
            if opening {
                allowed.formUnion(["listen", "accepted", "header", "body", "parse", "eof", "read_timeout", "disconnected"])
                allowed.formUnion(["header_prefix", "header_size", "body_json", "body_fields", "body_port"])
            }
        } else {
            allowed = ["interfaces", "no_link"]
            let kinds = vendor == .xiaomi
                ? ["txt", "connect_info", "share_bitmap", "share_service"]
                : ["pc_share_query", "pc_share", "mobile_pcsuite", "pad_pcsuite", "mobile_pc_share", "pad_pc_share"]
            let steps = kinds + ["query", "advertisement", "listening", "on_link", "join_denied", "join_port_busy",
                                 "join_unavailable", "receive_denied", "receive_port_busy", "receive_unavailable"]
            for prefix in vendor == .xiaomi ? ["v4_", "v6_"] : ["v4_"] {
                allowed.formUnion(steps.map { prefix + $0 })
            }
        }
        var parsed: [ConnectionTestResult.Mark] = []
        for part in fields.dropFirst() {
            let pair = part.split(separator: ":", omittingEmptySubsequences: false)
            guard pair.count == 2, let code = allowed.remove(String(pair[0])),
                  let ms = Int(pair[1]), String(ms) == pair[1],
                  (parsed.last?.ms ?? 0) <= ms, ms <= 120_000 else { return nil }
            parsed.append(.init(code: code, ms: ms))
        }
        marks = parsed
    }
}

/// Selected on demand. No list of peers and no address or name retention.
@Observable @MainActor
final class Nearby: NSObject, @preconcurrency CBCentralManagerDelegate {
    enum State: String { case idle, preparing, scanning, unavailable, denied, off, stopped, silent, fc66, data }
    @ObservationIgnored var onMilestone: ((String) -> Void)?
    @ObservationIgnored var onFinished: (() -> Void)?
    private(set) var state: State = .idle {
        didSet { onMilestone?(state.rawValue) }
    }
    private var manager: CBCentralManager?
    private var deadline: Task<Void, Never>?
    var running: Bool { deadline != nil }
    private let uuid = CBUUID(string: "FC66")

    func start() {
        guard !running else { return }
        state = .preparing
        // A LAN bind error can end the listener immediately. BLE has its
        // own window and must not report silence on that error.
        deadline = Task { [weak self] in
            do { try await Task.sleep(for: .seconds(20)) } catch { return }
            self?.finishWindow()
        }
        manager = CBCentralManager(delegate: self, queue: .main,
                                   options: [CBCentralManagerOptionShowPowerAlertKey: false])
    }

    func centralManagerDidUpdateState(_ central: CBCentralManager) {
        guard central === manager else { return }
        switch central.state {
        case .poweredOn:
            guard state == .preparing else { return }
            state = .scanning
            central.scanForPeripherals(withServices: [uuid])
        case .unknown, .resetting:
            onMilestone?(central.state == .resetting ? "resetting" : "unknown")
            if state != .preparing { state = .unavailable; stop() }
        case .poweredOff:
            state = .off
            stop()
        default:
            state = central.state == .unauthorized ? .denied : .unavailable
            stop()
        }
    }

    func centralManager(_ central: CBCentralManager, didDiscover peripheral: CBPeripheral,
                        advertisementData: [String: Any], rssi RSSI: NSNumber) {
        guard central === manager else { return }
        onMilestone?("callback")
        let fields = advertisementData[CBAdvertisementDataServiceDataKey] as? [CBUUID: Data]
        if fields?[uuid]?.isEmpty == false {
            state = .data
            stop()
        } else if (advertisementData[CBAdvertisementDataServiceUUIDsKey] as? [CBUUID])?.contains(uuid) == true {
            state = .fc66
        }
    }

    private func finishWindow() {
        onMilestone?("window_end")
        if state == .preparing { state = .unavailable }
        if state == .scanning { state = .silent }
        stop()
    }

    func stop() {
        guard running else { return }
        deadline?.cancel()
        deadline = nil
        if state == .preparing || state == .scanning { state = .stopped }
        if manager?.isScanning == true { manager?.stopScan() }
        manager?.delegate = nil
        manager = nil
        onFinished?()
    }
}

@Observable @MainActor
final class Session {
    enum Blocked: String { case busy, conflict }
    enum StopReason: String { case stopped, sleep, conflict, busy, closing, termination, engine }
    @ObservationIgnored var onResult: ((ConnectionTestResult) -> Void)?
    @ObservationIgnored private var origin: TimeInterval?
    @ObservationIgnored private var host: [ConnectionTestResult.Mark] = []
    @ObservationIgnored private var listener: [ConnectionTestResult.Mark] = []
    private(set) var result: ConnectionTestResult?
    private(set) var vendor: Vendor = .xiaomi
    private(set) var signal: Signal = .idle
    private(set) var warning: Signal?
    private(set) var radio = Radio()
    private(set) var nearby = Nearby()
    private(set) var replying = false
    private(set) var checkingOpening = false
    private var job: Process?
    private var deadline: Task<Void, Never>?
    var running: Bool { radio.running || job != nil || nearby.running }
    var started: Bool { radio.status != .idle || signal != .idle }

    func select(_ newValue: Vendor) {
        guard !running, newValue != vendor else { return }
        vendor = newValue
        signal = .idle
        warning = nil
        radio = Radio()
        nearby = Nearby()
        replying = false
        checkingOpening = false
        result = nil
    }

    private func begin(phone: String?, opening: Bool) {
        origin = ProcessInfo.processInfo.systemUptime
        host.removeAll()
        listener.removeAll()
        result = nil
        signal = .idle
        warning = nil
        replying = vendor == .vivo && phone != nil
        checkingOpening = vendor == .vivo && opening
    }

    private var elapsedMs: Int {
        guard let origin else { return 0 }
        return min(120_000, max(0, Int((ProcessInfo.processInfo.systemUptime - origin) * 1000)))
    }

    private func mark(_ code: String) {
        guard origin != nil, host.count < 32, !host.contains(where: { $0.code == code }) else { return }
        host.append(.init(code: code, ms: elapsedMs))
    }

    // A LAN bind failure can be immediate, while the independent BLE scan
    // still has twenty seconds left. Publish once, after both have finished.
    private func publishIfFinished() {
        guard origin != nil, !running, signal != .waiting else { return }
        let mode: String = switch vendor {
        case .honor: "honor_ble"
        case .xiaomi: "xiaomi_lyra"
        case .vivo: checkingOpening ? "vivo_opening" : (replying ? "vivo_reply" : "vivo_listen")
        }
        let bluetooth: String? = switch vendor {
        case .honor: radio.status.rawValue
        case .xiaomi: nearby.state.rawValue
        case .vivo: nil
        }
        let final = ConnectionTestResult(mode: mode, stage: checkpoint, bluetooth: bluetooth,
                                         lan: vendor == .honor ? nil : signal.rawValue, warning: warning?.rawValue,
                                         elapsedMs: elapsedMs, host: host, listener: listener)
        origin = nil
        result = final
        onResult?(final)
    }

    func blocked(_ reason: Blocked, phone: String?, opening: Bool) {
        guard !running else { return }
        begin(phone: phone, opening: opening)
        radio = Radio()
        nearby = Nearby()
        mark("blocked_" + reason.rawValue)
        end(.failed)
    }

    func start(phone: String? = nil, opening: Bool = false) {
        guard !running else { return }
        begin(phone: phone, opening: opening)
        guard !opening || replying else { mark("invalid_mode"); end(.invalid); return }
        if vendor == .honor {
            radio.onMilestone = { [weak self] event in self?.mark("ble_" + event) }
            radio.onFinished = { [weak self] in self?.publishIfFinished() }
            radio.start()
            if !radio.running { mark("radio_start_failed"); publishIfFinished() }
            return
        }
        if replying {
            guard let phone, (7...15).contains(phone.utf8.count),
                  phone.utf8.allSatisfy({ $0 == 46 || (48...57).contains($0) }) else {
                mark("invalid_input")
                end(.invalid)
                return
            }
        }
        let command = replying ? (opening ? "open " : "reply ") + (phone ?? "") : (vendor == .xiaomi ? "lyra" : "vivo")
        signal = .waiting
        if vendor == .xiaomi {
            nearby.onMilestone = { [weak self] event in self?.mark("ble_" + event) }
            nearby.onFinished = { [weak self] in self?.mark("ble_end"); self?.publishIfFinished() }
            nearby.start()
        }
        guard let path = Bundle.main.resourceURL?.appending(path: Self.workerName) else {
            mark("worker_missing")
            end(.failed)
            return
        }
        let process = Process()
        let input = Pipe(), output = Pipe()
        process.executableURL = path
        process.arguments = Self.workerArguments
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        process.terminationHandler = { [weak self] finished in
            let data = output.fileHandleForReading.readDataToEndOfFile()
            Task { @MainActor in
                guard let self, self.job === finished else { return }
                guard finished.terminationReason == .exit, finished.terminationStatus == 0 else {
                    self.mark(finished.terminationReason == .exit ? "worker_error" : "worker_signal")
                    self.end(.failed)
                    return
                }
                guard let parsed = ListenerResult(data, vendor: self.vendor, reply: self.replying,
                                                  opening: self.checkingOpening) else {
                    self.mark("worker_invalid")
                    self.end(.failed)
                    return
                }
                self.listener = parsed.marks
                self.end(parsed.signal, warning: parsed.warning)
            }
        }
        job = process
        do {
            try process.run()
            mark("worker_started")
            try input.fileHandleForWriting.write(contentsOf: Data(("trace " + command + "\n").utf8))
            try input.fileHandleForWriting.close()
        } catch {
            mark(process.isRunning ? "worker_input" : "worker_launch")
            end(.failed)
            return
        }
        let limit = opening ? 85 : (replying ? 55 : 30)
        deadline = Task { [weak self] in
            do { try await Task.sleep(for: .seconds(limit)) } catch { return }
            self?.end(.timeout)
        }
    }

    func stop(_ cause: StopReason = .stopped) {
        mark("stop_" + cause.rawValue)
        if radio.running { radio.stop() }
        nearby.stop()
        if job != nil { end(.stopped) }
    }

    private func end(_ outcome: Signal, warning: Signal? = nil) {
        deadline?.cancel()
        deadline = nil
        if let job, job.isRunning { job.terminate() }
        job = nil
        signal = outcome
        self.warning = warning
        if vendor != .honor { mark("lan_" + outcome.rawValue) }
        publishIfFinished()
    }

    // Only fixed milestones, numeric durations and software versions cross
    // the clipboard boundary. Never serialize the worker command or errors.
    #if VENDOR_BETA
    static let workerName = "Engine/anDropEngine"
    static let workerArguments = ["--vendor-diagnosis"]
    static var version: String {
        let build = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String
        return "anDrop " + applicationVersion + (build.map { " (" + $0 + ")" } ?? "")
    }
    #else
    static let workerName = "Engine/Listen"
    static let workerArguments: [String] = []
    static let version = "anDrop Connect Lab 0.5 β"
    #endif

    // Report observed milestones only. A radio signal, a peer ID or a CRC
    // does not establish a trusted connection.
    var checkpoint: String {
        if vendor == .honor {
            switch radio.status {
            case .opening, .extendedOpening: return "opening"
            case .subscribed, .noWrite: return "ble_subscription"
            case .fragment, .interrupted, .control, .other, .malformed, .invalid, .unsupported: return "ble_write"
            case .advertising, .noSubscription: return "advertising"
            default: return "unconfirmed"
            }
        }
        if vendor == .xiaomi && [.fc66, .data].contains(nearby.state) { return "discovery" }
        switch signal {
        case .request_port, .request_no_port: return "opening"
        case .other_frame, .frame_incomplete, .frame_invalid, .sender_mismatch: return "tcp"
        case .replied, .no_tcp, .link_changed: return "reply_sent"
        case .query, .advertisement, .txt, .connect_info, .share_bitmap, .share_service, .pc_share_query,
             .pc_share, .mobile_pcsuite, .pad_pcsuite, .mobile_pc_share, .pad_pc_share: return "discovery"
        default: return "unconfirmed"
        }
    }
    var headline: String {
        var summary = Self.version + " | " + vendor.rawValue
        switch vendor {
        case .honor: summary += " | BLE " + radio.status.rawValue
        case .xiaomi: summary += " | BLE " + nearby.state.rawValue + " | mDNS " + signal.rawValue
        case .vivo: summary += (checkingOpening ? " | open " : (replying ? " | reply " : " | SSDP ")) + signal.rawValue
        }
        if let warning { summary += " + " + warning.rawValue }
        return summary + " | stage=" + checkpoint + " | auth=not_tested | transfer=not_tested"
    }
    var report: String {
        guard let result else { return headline }
        let os = ProcessInfo.processInfo.operatingSystemVersion
        return headline + " | macOS=\(os.majorVersion).\(os.minorVersion).\(os.patchVersion) | " + result.summary
    }
}
