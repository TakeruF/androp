// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors
import Foundation

/// The PC receiver emits the validated manifest count when the approved GET
/// starts. Progress events and the final stop normally omit that count.
@MainActor
struct VivoDownload: Codable {
    let id: String
    let count: Int

    private static func isPCReceive(_ event: [String: Any]) -> Bool {
        // Engine.update emits both empty identifiers for this one-shot session.
        // A display name or a vivo brand on a Bluetooth transfer is insufficient.
        event["direction"] as? String == "receive" && event["device_brand"] as? String == "vivo"
            && event["device_identifier"] as? String == "" && event["transport_identifier"] as? String == ""
    }

    init?(start: [String: Any]) {
        guard Self.isPCReceive(start), start["state"] as? String == "transferring",
              let id = DiagnosticsStore.transferID(start["id"] as? String),
              let count = DiagnosticsStore.integer(start["count"], in: 1...10_000) else { return nil }
        self.id = id
        self.count = count
    }

    func savedCount(at end: [String: Any]) -> Int? {
        guard Self.isPCReceive(end), DiagnosticsStore.transferID(end["id"] as? String) == id,
              let state = end["state"] as? String, state == "failed" || state == "cancelled",
              end["count"] == nil || DiagnosticsStore.integer(end["count"], in: 1...10_000) == count,
              let files = end["files"] as? [[String: Any]], !files.isEmpty, files.count <= count else { return nil }
        // _publish appends one record after readback and exclusive linking.
        // Reject inconsistent lists as a whole. Never infer saves from bytes.
        var paths = Set<String>()
        for file in files {
            guard let path = file["path"] as? String, path.hasPrefix("/"), !path.hasSuffix("/"),
                  !path.contains("\0"), paths.insert(path).inserted,
                  DiagnosticsStore.integer(file["bytes"], in: 0...Int.max) != nil,
                  let digest = file["sha256"] as? String, digest.wholeMatch(of: /[0-9a-f]{64}/) != nil
            else { return nil }
        }
        return files.count
    }
}

extension DiagnosticsStore {
    #if XIAOMI_BETA
    // Discovery can precede any transfer. Negotiation belongs only to the
    // local transfer that observed it, never to another nearby device.
    static let lyraDiscoveryCodes: Set<String> = [
        "lan_lyra_txt_lyra", "lan_lyra_txt_mi", "lan_lyra_medium_missing", "lan_lyra_medium_other",
        "lan_lyra_medium_duplicate", "lan_lyra_port_missing", "lan_lyra_port_invalid",
        // Each describes one sharing TXT. A valid port is only an advertised number in range.
        "lan_lyra_share_128_port_missing", "lan_lyra_share_256_port_missing", "lan_lyra_share_256_port_valid",
        // A legacy MiConnect TXT hint alone establishes neither a peer nor a transfer.
        "lan_lyra_legacy_share_hint",
        "lan_lyra_source_port_other", "lan_lyra_ambiguous", "lan_lyra_route_rejected",
        "lan_lyra_type_excluded", "lan_lyra_search_retry",
        // A matching QU reply alone does not establish a selectable peer.
        "lan_lyra_qu_sent", "lan_lyra_qu_reply", "lan_lyra_qu_candidate", "lan_lyra_qu_unavailable"
    ]
    static let lyraNegotiationCodes: Set<String> = [
        "lan_lyra_dest_apple", "lan_lyra_dest_android", "lan_lyra_dest_networking",
        "lan_lyra_dest_other", "lan_lyra_dest_missing",
        "lan_lyra_trust_mismatch", "lan_lyra_frame_mismatch", "lan_lyra_slot_mismatch",
        "lan_lyra_service_mismatch", "lan_lyra_negotiation_invalid",
        "lan_lyra_before_logical_sync_service_request", "lan_lyra_before_logical_sync_service_response",
        "lan_lyra_before_logical_sync_ack", "lan_lyra_before_logical_sync_close",
        "lan_lyra_before_logical_sync_auth"
    ]
    #else
    static let lyraDiscoveryCodes: Set<String> = []
    #endif

    // Keep these in sync with the finite labels in engine.LANTrace. Do not let
    // a peer's HTTP body, explanation, field value or action become a label.
    static let lanSteps: Set<String> = [
        "lyra_kcp", "lyra_sync", "lyra_negotiate", "lyra_key_agree", "lyra_service",
        "lyra_proxy", "lyra_channel", "lyra_express", "lyra_stream", "lyra_save",
        "prepare", "ble_connect", "service_9955", "read_9954", "service_9999", "read_9897", "write_9896", "subscribe_9898",
        "receiver_offer", "local_route", "listener", "wlan_reply", "websocket", "bandwidth",
        "version", "file_offer", "approval", "thumbnail", "http_download", "archive", "receipt", "control"
    ]
    static let lanOutcomes: Set<String> = [
        "start", "ok", "failed", "timeout", "declined", "cancelled", "busy", "missing", "ambiguous",
        "unsupported", "invalid", "bad_key", "no_cccd", "closed", "out_of_order", "peer_mismatch",
        "task_mismatch", "count_mismatch", "size_mismatch", "no_space", "name_rejected", "corrupt", "manifest_mismatch",
        "headers_only", "duplicate", "peer_error", "other", "access_denied", "wrong_index", "wrong_type",
        "direct_only", "catshare"
    ]

    static func integer(_ raw: Any?, in range: ClosedRange<Int>) -> Int? {
        // JSON booleans and integral doubles both bridge to Int via NSNumber.
        guard let number = raw as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID(),
              !["d", "f"].contains(String(cString: number.objCType)),
              let value = number as? Int, range.contains(value) else { return nil }
        return value
    }

    static func milliseconds(_ seconds: TimeInterval) -> Int {
        Int((min(max(0, seconds), 86_400) * 1_000).rounded())
    }

    /// Parsed for diagnostics only. No variable supplied by a peer becomes a
    /// label, and an invalid field never leaves a plausible partial record.
    struct BLEShape: Codable, Equatable {
        let source: String
        let kind: String
        let length: Int
        let headerBytes: Int?
        let layout: String
        let fields: [PreviewField]
    }
    static func bleShape(_ raw: Any?) -> BLEShape? {
        guard let data = raw as? [String: Any],
              let source = data["source"] as? String, ["fe35", "027d"].contains(source),
              let kind = data["kind"] as? String, let layout = data["layout"] as? String,
              let length = integer(data["length"], in: 1...31),
              let fields = data["fields"] as? [[String: Any]], fields.count <= 15 else { return nil }
        var header: Int?
        var ordered: [PreviewField] = []
        switch kind {
        case "hash20", "hash16", "other":
            guard fields.isEmpty, data["headerBytes"] == nil else { return nil }
            if kind == "other" {
                guard layout == "opaque" else { return nil }
            } else {
                guard layout == "complete", length == (kind == "hash20" ? 22 : 18) else { return nil }
            }
        case "adva", "advb":
            guard let prefix = integer(data["headerBytes"], in: 1...length),
                  kind == "adva" ? [9, 11].contains(prefix) : prefix == 1 else { return nil }
            header = prefix
            var remaining = length - prefix
            var tags: Set<Int> = []
            var invalid = false
            for field in fields {
                guard let tag = integer(field["tag"], in: 0...7),
                      let bytes = integer(field["bytes"], in: 1...29),
                      remaining >= 1 + bytes else { return nil }
                if !tags.insert(tag).inserted || (tag == 0 && bytes != 6) || (tag == 1 && bytes != 7) {
                    invalid = true
                }
                remaining -= 1 + bytes
                ordered.append(PreviewField(tag: tag, bytes: bytes))
            }
            switch layout {
            case "complete" where !ordered.isEmpty && remaining == 0 && !invalid: break
            case "truncated" where remaining > 0 || ordered.isEmpty: break
            case "invalid" where invalid || remaining > 0: break
            default: return nil
            }
        default: return nil
        }
        return BLEShape(source: source, kind: kind, length: length, headerBytes: header,
                        layout: layout, fields: ordered)
    }

    enum FailureKind: String, Codable {
        case permission, refused, unreachable, disconnected, timeout, tls, busy, io, other
        case portInUse = "port_in_use", addressUnavailable = "address_unavailable"
        case networkDown = "network_down", noSpace = "no_space", peerDeclined = "peer_declined"
        case invalidProtocol = "protocol"

        static func transport(_ number: Int?) -> Self? {
            guard let number else { return nil }
            switch Int32(clamping: number) {
            case EPERM, EACCES: return .permission
            case ECONNREFUSED: return .refused
            case EHOSTUNREACH, ENETUNREACH, EHOSTDOWN: return .unreachable
            case ECONNRESET, ECONNABORTED, ENOTCONN, EPIPE: return .disconnected
            case ETIMEDOUT: return .timeout
            case EADDRINUSE: return .portInUse
            case EADDRNOTAVAIL: return .addressUnavailable
            case ENETDOWN: return .networkDown
            case EBUSY: return .busy
            case ENOSPC: return .noSpace
            default: return nil
            }
        }
    }

    struct CoAPShape: Codable, Equatable {
        let options: [PreviewField]
        let payloadBytes: Int
        let fields: [String]
    }
    static func coapShape(_ raw: Any?) -> CoAPShape? {
        let allowed: Set<String> = ["deviceId", "devicename", "type", "hicomversion", "mode",
            "deviceHash", "serviceData", "extendServiceData", "wlanIp", "capabilityBitmap",
            "bType", "bData", "seqNo", "coapUri", "other"]
        guard let data = raw as? [String: Any],
              let fields = data["fields"] as? [String], fields.count <= 24,
              fields.allSatisfy(allowed.contains),
              let bytes = integer(data["payloadBytes"], in: 0...8192),
              let options = data["options"] as? [[String: Any]], (1...16).contains(options.count)
        else { return nil }
        var ordered: [PreviewField] = []
        var minimumLength = 4 + bytes + (bytes == 0 ? 0 : 1)
        for option in options {
            guard let tag = integer(option["tag"], in: 0...65535),
                  tag >= (ordered.last?.tag ?? 0),
                  let length = integer(option["bytes"], in: 0...8192) else { return nil }
            minimumLength += 1 + length
            ordered.append(PreviewField(tag: tag, bytes: length))
        }
        guard minimumLength <= 8192,
              ordered.filter({ $0.tag == 11 }) == [PreviewField(tag: 11, bytes: 15)] else { return nil }
        return CoAPShape(options: ordered, payloadBytes: bytes, fields: fields)
    }

    struct HostState: Codable, Equatable {
        enum Bluetooth: String, Codable { case on, off, unauthorized, unsupported, resetting, unknown }
        enum WiFi: String, Codable { case on, off, unknown }
        let bluetooth: Bluetooth
        let wifi: WiFi
        let receiverConflict: Bool
        let destinationReady: Bool
        let engineReady: Bool
        let receiveEnabled: Bool
        let asleep: Bool
        let advertising: Bool
    }

    /// Summaries use only the events that belong to this operation. A prior
    /// retry error must never look like the cause of a later success.
    struct Outcome: Codable, Equatable {
        let transfer: String
        let direction: String
        let brand: String
        let fileTypes: [String]
        let fileCount: Int
        let savedCount: Int?
        let fileTypesScope: String
        let result: String
        let stages: [String]
        let elapsedMs: Int?
        let longestGapMs: Int?
        let progressPct: Int?
        let sizeBand: String?
        let lastStep: String?
        let lastOutcome: String?
        let failurePhase: String?
        let failureCode: String?
        let failureKind: FailureKind?

        init?(context: Context, events: [Event]) {
            guard let end = events.last(where: { $0.event == "transfer" }),
                  let state = end.state, DiagnosticsStore.terminalStates.contains(state),
                  events.allSatisfy({ $0.transfer == context.transfer }) else { return nil }
            transfer = context.transfer
            direction = context.direction
            brand = context.peerBrand
            fileTypes = context.fileTypes
            fileCount = context.fileCount
            savedCount = context.savedCount
            fileTypesScope = context.fileTypesScope
            result = state
            var path: [String] = []
            for item in events {
                let marker = item.event == "transfer" ? item.state : item.lanStep
                if let marker, path.last != marker { path.append(marker) }
            }
            stages = path
            elapsedMs = end.elapsedMs
            longestGapMs = events.compactMap(\.longestGapMs).max()
            progressPct = end.progressPct
            sizeBand = end.sizeBand
            let lan = events.last { $0.lanStep != nil }
            lastStep = lan?.lanStep
            lastOutcome = lan?.lanOutcome
            let failure = state == "failed" ? Self.finalFailure(in: events) : nil
            failurePhase = failure?.phase ?? failure?.lanStep
            failureCode = failure?.code
            failureKind = failure?.failureKind
        }

        private static func finalFailure(in events: [Event]) -> Event? {
            guard let index = events.lastIndex(where: {
                $0.failureKind != nil || $0.code?.hasSuffix("_failed") == true ||
                $0.code == "engine_stopped" || $0.code == "send_idle_timeout"
            }) else { return nil }
            let summary = events[index]
            guard let detail = events[..<index].last, detail.event == "diagnostic" else { return summary }
            // The engine emits a general timeout after the dedicated idle timeout.
            if summary.code == "send_failed", summary.failureKind == .timeout,
               detail.code == "send_idle_timeout", detail.phase == summary.phase {
                return detail
            }
            // vivo's route check reports the missing route before throwing a
            // ConnectionError whose generic classification is "other".
            if summary.code == "receive_failed", summary.failureKind == .other,
               detail.direction == "receive", detail.code == "lan_trace",
               detail.lanStep == "local_route", detail.lanOutcome == "missing",
               detail.failureKind == .addressUnavailable {
                return detail
            }
            return summary
        }
    }

    /// Send declines and cancellations have no snapshot. Only reconstruct the
    /// observed send path through approval, never a peer or file inventory.
    static func recoveredSendStop(_ events: [Event]) -> Outcome? {
        guard let end = events.last, end.event == "transfer", let id = end.transfer,
              end.code == nil, end.lanStep == nil, end.lanOutcome == nil, end.failureKind == nil,
              transferID(id) == id, let run = end.run, run > 0,
              let trace = events.dropLast().last, trace.event == "diagnostic", trace.code == "lan_trace",
              trace.state == nil, let step = trace.lanStep else { return nil }
        // lyra_transfer.send_selected distinguishes a file rejection from
        // a control stop. In particular lyra_service/peer_error ends in failure.
        switch (end.state, trace.lanOutcome) {
        case ("declined", "declined") where step == "approval" &&
            (trace.failureKind == nil || trace.failureKind == .peerDeclined): break
        case ("declined", "peer_error"), ("cancelled", "cancelled"):
            guard trace.failureKind == nil else { return nil }
        default: return nil
        }
        guard (step == "approval" && trace.phase == "waiting") ||
              (["lyra_express", "file_offer"].contains(step) && trace.phase == "connecting")
        else { return nil }

        // Offset and elapsed times round independently to milliseconds.
        var offset = 0, elapsed = 0
        var origin: Int?
        for event in events {
            guard event.transfer == id, event.direction == "send", event.run == run,
                  event.attempt == nil, event.progressPct == nil, event.sizeBand == nil,
                  event.longestGapMs == nil, event.sinceProgressMs == nil, event.httpStatus == nil,
                  let time = event.offsetMs, (offset...31_536_000_000).contains(time),
                  let age = event.elapsedMs, (elapsed...86_400_000).contains(age), age <= time else { return nil }
            if let origin, abs(origin - (time - age)) > 1 { return nil }
            if origin == nil { origin = time - age }
            offset = time
            elapsed = age
        }
        // The ring may start mid-operation. Match only a suffix of the
        // sender's sequence and never fill in the missing stages.
        enum Marker: Equatable { case state(String), start(String), ok(String), declaration }
        var path: [Marker] = [
            .state("preparing"), .start("lyra_kcp"), .state("connecting"), .start("lyra_sync"),
            .start("lyra_negotiate"), .start("lyra_key_agree"), .start("lyra_service"),
            .start("lyra_proxy"), .start("lyra_channel"), .start("lyra_express")
        ]
        if step != "lyra_express" { path += [.ok("lyra_express"), .start("file_offer"), .declaration] }
        if step == "approval" { path += [.ok("file_offer"), .start("approval"), .state("waiting")] }
        let prefix = events.dropLast(2)
        guard prefix.count <= path.count else { return nil }
        for (event, expected) in zip(prefix, path.suffix(prefix.count)) {
            guard event.failureKind == nil else { return nil }
            if event.event == "transfer", let state = event.state, event.lanStep == nil, event.code == nil {
                guard expected == .state(state) else { return nil }
            } else if event.event == "diagnostic", event.code == "lan_trace", let name = event.lanStep,
                      event.phase == (name == "lyra_kcp" ? "preparing" : "connecting") {
                guard (event.lanOutcome == "start" && expected == .start(name)) ||
                      (event.lanOutcome == "ok" && expected == .ok(name)) else { return nil }
            } else if event.event == "diagnostic", event.code == "file_declaration",
                      event.lanStep == nil, event.declarationChannel == "offer" {
                guard expected == .declaration else { return nil }
            } else { return nil }
        }
        // Zero with not_available means no known count. Never attach this
        // placeholder to context/recentTransfer or save it in the store.
        let unknown = Context(transfer: id, direction: "send", fileTypes: [], fileCount: 0,
                              fileTypesScope: "not_available", peerBrand: "unknown", peerKind: "unknown", appsAtStart: [])
        return Outcome(context: unknown, events: events)
    }

    struct Comparison: Codable, Equatable {
        let success: String
        let failure: String
        let commonStages: Int
        let nextOnSuccess: String?
        let nextOnFailure: String?

        // Compare only like operations. This does not identify the device
        // or assert why the paths separated.
        static func latest(in outcomes: [Outcome]) -> Self? {
            for index in outcomes.indices.reversed() {
                let newer = outcomes[index]
                guard newer.brand != "unknown", newer.fileTypesScope == "all_files",
                      newer.fileCount > 0, !newer.fileTypes.isEmpty,
                      !newer.fileTypes.contains("other"), !newer.fileTypes.contains("no_extension"),
                      ["complete", "failed"].contains(newer.result),
                      let older = outcomes[..<index].last(where: {
                          $0.direction == newer.direction && $0.brand == newer.brand && $0.fileTypesScope == "all_files" &&
                          $0.fileTypes == newer.fileTypes && $0.fileCount == newer.fileCount &&
                          $0.result == (newer.result == "complete" ? "failed" : "complete")
                      }) else { continue }
                let (ok, failed) = newer.result == "complete" ? (newer, older) : (older, newer)
                let common = zip(ok.stages, failed.stages).prefix { $0 == $1 }.count
                return Self(success: ok.transfer, failure: failed.transfer, commonStages: common,
                            nextOnSuccess: ok.stages.dropFirst(common).first,
                            nextOnFailure: failed.stages.dropFirst(common).first)
            }
            return nil
        }
    }

    /// Track running counters in memory only. Log state changes, coarse
    /// checkpoints and a final measurement even when progress never reached 10%.
    struct TransferClock {
        let start: TimeInterval
        private var state: String?
        private var sizeBand: String?
        private var furthest = 0
        private var lastAdvance: TimeInterval?
        private var longestGap = 0
        private var percent: Int?
        private var lastCheckpoint: TimeInterval?
        private var lastDecile: Int?

        init(start: TimeInterval) { self.start = start }

        @MainActor
        mutating func observe(_ entry: inout Event, raw: [String: Any], at now: TimeInterval) -> Bool {
            entry.elapsedMs = milliseconds(now - start)
            if entry.code == "huawei_size_review", entry.reviewOutcome == "accepted" {
                // Earlier progress used the original offer. The next sample
                // must use the newly approved denominator, even if its
                // percentage is lower. Do not count approval time as a stall.
                sizeBand = nil
                percent = nil
                lastDecile = nil
                lastAdvance = nil
            }
            guard entry.event == "transfer", let current = entry.state else { return true }
            let changed = state != current
            state = current

            if ["transferring", "complete", "failed"].contains(current),
               let total = integer(raw["total"], in: 1...Int.max),
               let completed = integer(raw["completed"], in: 0...total) {
                if sizeBand == nil {
                    switch total / 1_048_576 {
                    case 0: sizeBand = "under_1_MiB"
                    case 1..<10: sizeBand = "1_to_10_MiB"
                    case 10..<100: sizeBand = "10_to_100_MiB"
                    case 100..<1024: sizeBand = "100_to_1024_MiB"
                    default: sizeBand = "at_least_1_GiB"
                    }
                }
                if lastAdvance == nil { lastAdvance = now }
                if completed > furthest {
                    longestGap = max(longestGap, milliseconds(now - (lastAdvance ?? now)))
                    lastAdvance = now
                    furthest = completed
                }
                let value = completed == total ? 100 : min(99, Int(Double(completed) / Double(total) * 100))
                percent = max(percent ?? 0, value)
            }

            // Small transfers can finish between progress callbacks. The
            // engine's terminal confirmation supersedes the last checkpoint.
            if current == "complete" { percent = 100 }
            let decile = percent.map { $0 / 10 }
            guard changed || (current == "transferring" && percent != nil &&
                              (decile != lastDecile || now - (lastCheckpoint ?? start) >= 30)) else { return false }
            lastCheckpoint = now
            lastDecile = decile
            entry.sizeBand = sizeBand
            entry.progressPct = percent
            if let lastAdvance {
                let gap = milliseconds(now - lastAdvance)
                entry.sinceProgressMs = gap
                entry.longestGapMs = max(longestGap, gap)
            }
            return true
        }
    }
}

/// Only product family and OS version. No host name, serial number, network
/// identifier or peer display name is consulted here.
struct DiagnosticHost: Codable, Equatable {
    let macModel: String?
    let macOS: String
    let appVersion: String?
    let build: String?

    private static let hardware: String? = {
        var bytes = [CChar](repeating: 0, count: 64)
        var length = bytes.count
        guard sysctlbyname("hw.model", &bytes, &length, nil, 0) == 0,
              length > 1, length <= bytes.count, bytes[length - 1] == 0 else { return nil }
        let code = String(decoding: bytes.prefix(length - 1).map { UInt8(bitPattern: $0) }, as: UTF8.self)
        guard code.wholeMatch(of: /(?:Mac|iMac|VirtualMac)[A-Za-z]{0,16}[0-9]{1,3},[0-9]{1,3}/) != nil else { return nil }
        return code
    }()

    static let current: DiagnosticHost = {
        let os = ProcessInfo.processInfo.operatingSystemVersion
        let info = Bundle.main.infoDictionary
        return DiagnosticHost(macModel: hardware,
                              macOS: "\(os.majorVersion).\(os.minorVersion).\(os.patchVersion)",
                              appVersion: (info?["anDropDisplayVersion"] ?? info?["CFBundleShortVersionString"]) as? String,
                              build: info?["CFBundleVersion"] as? String)
    }()
}

/// Optional tester input only. Never fill these from a nearby name, a service
/// version or a device identifier, and never reuse them for another report.
struct ReportedPhone: Codable, Equatable {
    var model = ""
    var os = ""
    private(set) var source = "user_entered"

    var isEmpty: Bool { model.isEmpty && os.isEmpty }
    var valid: Bool {
        [model, os].allSatisfy { field in
            field.isEmpty || (field.utf8.count <= 96 && field.count <= 48 &&
                field.contains(where: { $0.isLetter || $0.isNumber }) &&
                field.allSatisfy { $0.isLetter || $0.isNumber || " ._+-()/".contains($0) } &&
                field.firstMatch(of: /[0-9]{7}|(?:[0-9]{1,3}\.){3}[0-9]{1,3}|\/\/|\.\./) == nil &&
                !field.hasPrefix("/") && !field.contains("/Users/"))
        }
    }
    var supplied: Self? { valid && !isEmpty ? self : nil }
    var clipboardSuffix: String {
        guard let supplied, let data = try? JSONEncoder().encode(supplied) else { return "" }
        return " | reportedPhone=" + String(decoding: data, as: UTF8.self)
    }
}
