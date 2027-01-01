// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors
import Foundation
import zlib

/// Export only structured diagnostic fields. Never attach the legacy status
/// files, which may contain names, addresses, paths or raw protocol messages.
@MainActor
final class DiagnosticsStore {
    struct PreviewField: Codable, Equatable {
        let tag: Int
        let bytes: Int
    }
    struct Event: Codable, Equatable {
        var time: String
        var event: String
        var transfer: String?
        var direction: String?
        var state: String?
        var code: String?
        var phase: String?
        var errorType: String?
        var errno: Int?
        var connectionIssue: String?
        var networkMode: String?
        var attempt: Int?
        var previewIssue: String?
        var previewFields: [PreviewField]?
        var receiveModule: String?
        var receiveLine: Int?
        var messageType: String?
        var protocolAction: String?
        var probeResult: String?
        var probeBytes: Int?
        var probePackets: Int?
        var probeWaitMs: Int?
        var offerFields: [String]?
        var offerKind: String?
    }
    struct RunningApp: Codable, Hashable {
        var name: String
        var bundleID: String?
    }
    struct Context: Codable {
        var transfer: String
        var direction: String
        var fileTypes: [String]
        var fileCount: Int
        var fileTypesScope: String
        var peerBrand: String
        var peerKind: String
        // The current protocol does not expose the Android/ColorOS version.
        // Its protocol version must never be presented as an OS version.
        var peerOS = "not_provided_by_protocol"
        var appsAtStart: [RunningApp]
        var appsAtFailure: [RunningApp]?
    }
    struct Environment: Codable {
        let appVersion: String
        let macOS: String
        let architecture: String
        let bluetooth: String
        let wifiPowered: Bool?
        let advertising: Bool
        let engineReady: Bool
    }

    struct FailureLog: Codable {
        let capturedAt: String
        let environment: Environment
        let beforeAndFailure: [String]
        var after: [String]
        var devices: [String]
    }

    struct DeveloperReport: Codable {
        let environment: Environment
        let stages: [Event]
        let failure: FailureLog?
        let trace: [String]
        let wire: [String]?
        let devices: [String]
    }

    private struct Pending {
        let snapshot: FailureLog
        let session: String
        let lastEntry: Int
        let trace: DeveloperTrace
        let task: Task<Void, Never>
    }
    private var pending: [String: Pending] = [:]
    private func traceURL(_ id: String) -> URL {
        folder.appendingPathComponent("trace-\(id).json")
    }

    // Save the opt-in snapshot immediately. The regular report never loads this file.
    func captureFailure(_ rawID: String, trace: DeveloperTrace, environment: Environment) {
        guard let id = Self.transferID(rawID), let session = trace.session,
              let last = trace.entries.last?.id, pending[id] == nil else { return }
        if pending.count >= 20, let oldest = pending.min(by: { $0.value.lastEntry < $1.value.lastEntry })?.key {
            finishCapture(oldest)
        }
        let window = Array(trace.entries.suffix(150))
        let snapshot = FailureLog(capturedAt: Date().ISO8601Format(), environment: environment,
                                  beforeAndFailure: window.map(\.fullLine), after: [], devices: DeveloperTrace.deviceDetails(window))
        try? write(snapshot, to: traceURL(id))
        prune(prefix: "trace-", keep: 20)
        let task = Task { [weak self] in
            do { try await Task.sleep(nanoseconds: 10_000_000_000) } catch { return }
            self?.finishCapture(id)
        }
        pending[id] = Pending(snapshot: snapshot, session: session, lastEntry: last, trace: trace, task: task)
    }

    private func capture(_ item: Pending) -> FailureLog {
        var log = item.snapshot
        if item.trace.session == item.session {
            let tail = Array(item.trace.reportEntries.lazy.filter { $0.id > item.lastEntry }.prefix(50))
            log.after = tail.map(\.fullLine)
            let existing = Set(log.devices)
            log.devices += DeveloperTrace.deviceDetails(tail).filter { !existing.contains($0) }
        }
        return log
    }

    private func finishCapture(_ id: String) {
        guard let item = pending.removeValue(forKey: id) else { return }
        item.task.cancel()
        try? write(capture(item), to: traceURL(id))
        prune(prefix: "trace-", keep: 20)
    }

    func finishCaptures() {
        for id in Array(pending.keys) { finishCapture(id) }
    }

    private func failureLog(_ id: String) -> FailureLog? {
        if let item = pending[id] { return capture(item) }
        guard let data = try? Data(contentsOf: traceURL(id)), data.count <= 524_288 else { return nil }
        return try? JSONDecoder().decode(FailureLog.self, from: data)
    }

    private static func stages(_ events: [Event], id: String?) -> [Event] {
        guard let id else { return [] }
        var previous: String?
        var previousPhase: String?
        return events.filter { event in
            guard event.transfer == id else { return false }
            if let state = event.state {
                guard previous != state || previousPhase != event.phase else { return false }
                previous = state
                previousPhase = event.phase
                return true
            }
            return event.code != nil || event.phase != nil || event.errorType != nil
        }
    }

    struct Report: Codable {
        var formatVersion = 1
        var created: String
        var appVersion: String
        var macOS: String
        var architecture: String
        var selectedTransfer: String?
        var detailedLogAvailable: Bool
        var context: Context?
        var events: [Event]
        var developer: DeveloperReport?
    }
    let folder: URL
    private(set) var events: [Event] = []
    private var contexts: [String: Context] = [:]
    private let fileManager = FileManager.default
    private let encoder: JSONEncoder = {
        let encoder = JSONEncoder(); encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]; return encoder
    }()
    static let states: Set<String> = ["preparing", "waiting", "verifying", "connecting", "request", "transferring", "confirming", "complete", "failed", "declined", "cancelled"]
    // Keep these finite even for discovery. Neither protocol extensions nor
    // vendor-provided strings should become fields in a shareable report.
    static let vivoCapabilityCodes: Set<String> = [
        "vivo_cap_invalid", "vivo_cap_conflict", "vivo_cap_srp_missing", "vivo_cap_srp_disabled",
        "vivo_cap_srp_type", "vivo_cap_version_missing", "vivo_cap_version_invalid",
        "vivo_cap_version_old", "vivo_cap_version_int", "vivo_cap_version_text"
    ]
    static let nearbyDiscoveryCodes: Set<String> = [
        "huawei_onehop_observed", "lan_honor_listening", "lan_honor_unavailable",
        "lan_honor_peer", "lan_honor_limited", "lan_honor_search", "lan_honor_phone_search",
        "lan_honor_recheck", "lan_honor_rechecked", "lan_honor_recheck_failed", "lan_honor_recheck_timeout",
        "lan_honor_scope_limited", "lan_honor_scope_opened", "honor_native_sent",
        "honor_native_hello", "honor_native_hello_extended", "honor_native_hello_extra",
        "honor_native_no_contact", "honor_native_port_busy", "honor_native_expired",
        "honor_native_unrecognized", "honor_native_permission", "honor_native_unavailable"
    ]
    static let unionCodes: Set<String> = {
        let steps = ["service_9999", "service_9955", "read_9954", "read_9897", "write_9896",
                     "subscribe_9898", "wlan_reply", "wlan_request", "file_offer", "control", "version", "bandwidth"]
        let results = ["ok", "unsupported", "ambiguous", "missing", "direct_only", "start", "timeout", "failed",
                       "busy", "bad_key", "catshare", "invalid", "out_of_order", "duplicate"]
        return Set(steps.flatMap { step in results.map { "union_" + step + "_" + $0 } })
    }()
    static let huaweiDiscoveryCodes: Set<String> = [
        "huawei_query_only", "huawei_hbn_observed", "huawei_legacy_reply",
        "huawei_hbn_reply", "huawei_query_match", "huawei_query_reply"
    ]
    static let huaweiDiscoveryReasons: Set<String> = [
        "discovery_source", "discovery_ip", "discovery_business", "discovery_service_missing",
        "discovery_service_type", "discovery_service_length", "discovery_service_empty",
        "discovery_port_missing", "discovery_port_multiple", "discovery_port_format",
        "discovery_port_zero", "discovery_port_range", "discovery_query_invalid", "discovery_summary_invalid"
    ]
    static let vivoCodes: Set<String> = Set([
        "vivo_native_ready", "vivo_native_query", "vivo_native_busy", "vivo_native_expired",
        "vivo_native_waiting", "vivo_native_stopped", "vivo_native_connecting", "vivo_native_request_port",
        "vivo_native_request_no_port", "vivo_native_alternate_port", "vivo_native_timeout",
        "vivo_native_mismatch", "vivo_native_unsupported_port", "vivo_native_invalid",
        "vivo_native_unavailable", "vivo_native_port_busy", "vivo_native_permission",
        "lan_vivo_search", "lan_vivo_probe", "lan_vivo_probe_reply", "lan_vivo_port_busy",
        "lan_vivo_denied", "lan_vivo_search_failed", "lan_vivo_probe_failed",
        "lan_vivo_mobile_share_only", "lan_vivo_mobile_pcsuite", "lan_vivo_mobile_pc_share",
        "lan_vivo_pad_share_only", "lan_vivo_pad_pcsuite", "lan_vivo_pad_pc_share",
        "lan_vivo_compat_services", "lan_vivo_compat_id", "lan_vivo_compat_version",
        "lan_vivo_compat_port", "lan_vivo_compat_name",
        "lan_vivo_drop_id", "lan_vivo_drop_services", "lan_vivo_drop_packet",
        "lan_vivo_drop_stale", "lan_vivo_drop_conflict", "lan_vivo_drop_used", "lan_vivo_drop_limit",
        "lan_vivo_withdrawn", "lan_vivo_ui_inactive", "lan_vivo_ui_unavailable",
        "lan_vivo_ui_busy", "lan_vivo_ui_invalid", "lan_vivo_ui_filtered",
        "vivo_start", "vivo_ok", "vivo_missing", "vivo_expired", "vivo_busy", "vivo_unconfirmed",
        "vivo_declined", "vivo_peer_error", "vivo_peer_mismatch", "vivo_timeout", "vivo_cancelled",
        "vivo_failed", "vivo_invalid", "vivo_other", "vivo_closed", "vivo_phone_busy",
        "vivo_phone_cloud_busy", "vivo_phone_auth_failed"
    ] + (0...8).flatMap { ["lan_vivo_candidates_\($0)", "lan_vivo_ui_\($0)"] }).union(vivoCapabilityCodes)
    static let vivoPhases: Set<String> = [
        "vivo_selection", "vivo_local_route", "vivo_websocket", "vivo_version", "vivo_file_offer",
        "vivo_approval", "vivo_http_download", "vivo_archive", "vivo_receipt", "vivo_save",
        "vivo_connect", "vivo_auth", "vivo_capability", "vivo_prepare", "vivo_upload"
    ]
    static let codes: Set<String> = vivoCodes.union(unionCodes).union(["receive_route_wait", "receive_route_expired", "send_status_early", "send_status_wrong_task", "send_status_invalid_type", "lyra_receive_failed", "lyra_listening", "xiaomi_link_ready", "xiaomi_link_closed", "xiaomi_link_mismatch", "xiaomi_share_requested", "xiaomi_share_failed", "huawei_peer_discovered", "huawei_discovery_rejected", "huawei_incoming_rejected", "huawei_runtime_stopped", "huawei_receive_failed", "huawei_send_failed", "huawei_identity_unavailable", "huawei_transport_failed","receive_connect_attempt", "receive_connect_interrupted", "receive_untrusted_sender", "receive_endpoint_replaced", "receive_network_offer", "receive_udp_probe_unavailable", "receive_udp_probe_result", "receive_connected", "receive_negotiating", "receive_download_start", "receive_save_start", "receive_failed", "send_failed", "send_offer_fields", "control_message", "control_action", "live_photo_converted", "live_photo_conversion_failed", "live_photo_cleanup_failed", "live_photo_imported", "live_photo_import_failed", "engine_stopped", "engine_start_failed", "ignored_unrelated_invalid_write", "WebSocket connected", "Bandwidth probes sent"])
    /// Native Huawei UDP transport phases. Each value is a fixed token chosen by
    /// the transport itself, never a host, interface or OS message.
    static let transportPhases: Set<String> = ["transport_enumerate", "transport_interface", "transport_socket", "transport_broadcast", "transport_interface_bind", "transport_bind", "transport_multicast_join", "transport_multicast_interface", "transport_nonblocking", "transport_receive", "transport_send", "transport_send_partial", "transport_payload", "transport_target", "transport_unavailable"]
    /// Checks on a same-account phone's first reply. Names only, never its values.
    static let linkOpenPhases: Set<String> = [
        "link_open_write", "link_open_frame", "link_open_sync_fields", "link_open_sync_auth", "link_open_sync_medium",
        "link_open_sync_medium_dup", "link_open_sync_id", "link_open_sync_time",
        "link_open_network_info", "link_open_device_fields", "link_open_device_type",
        "link_open_device_version", "link_open_account_hint", "link_open_account_hint_absent", "link_open_account_hint_form",
        "link_open_account_hint_device", "link_open_device_id", "link_open_candidate_type",
        "link_open_candidate_id"
    ]
    /// Fixed labels only. Do not include account, channel or certificate values.
    static let linkSetupPhases: Set<String> = [
        "proof_frame", "proof_envelope", "proof_channel", "proof_sync", "proof_account",
        "proof_exchange", "proof_certificate", "proof_finished", "proof_identity",
        "registry_open", "registry_record", "registry_device", "xiaomi_guest_fallback"
    ]
    static let phases = states.union(vivoPhases).union(transportPhases).union(linkOpenPhases).union(linkSetupPhases).union(["listen", "sync", "negotiation", "agreement", "service", "lyra_file_channel", "link_open", "link_proof", "link_service", "link_registry", "ack", "express", "associated", "invitation", "approval", "tcp", "stream", "blocks", "finish", "discovery", "busy", "undiscovered_peer", "connect", "bandwidth", "negotiate", "download", "save", "bind", "discovery_address", "discovery_coap", "discovery_resource", "discovery_record", "discovery_port", "discovery_identity", "malformed", "receive", "receive_preview", "receive_preview_frame", "receive_metadata", "receive_data"])
    static let errorTypes: Set<String> = ["ProtocolError", "ClientConnectorError", "ClientConnectionError", "ClientConnectionResetError", "ClientOSError", "ClientPayloadError", "ServerDisconnectedError", "ServerTimeoutError", "ConnectionTimeoutError", "SocketTimeoutError", "TimeoutError", "OSError", "PermissionError", "ConnectionError", "ConnectionRefusedError", "ConnectionResetError", "BrokenPipeError", "FileNotFoundError", "ValueError", "TypeError", "UnicodeDecodeError", "TransferError", "BleakError", "BleakDBusError", "ClientSSLError", "ServerFingerprintMismatch", "WSServerHandshakeError", "BadZipFile"]
    static let networkOfferFields: Set<String> = ["wlan", "wlan_accept", "ip", "port", "ssid", "psk", "reuse", "key", "state", "number", "type", "taskId", "id", "status", "reason"]
    static let extensions: Set<String> = ["txt", "pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "csv", "json", "xml", "md", "html", "css", "js", "py", "swift", "log", "jpg", "jpeg", "png", "gif", "webp", "heic", "heif", "avif", "svg", "tif", "tiff", "bmp", "raw", "dng", "mp4", "mov", "mkv", "avi", "webm", "m4v", "mp3", "m4a", "aac", "wav", "flac", "ogg", "zip", "7z", "rar", "gz", "tar", "dmg", "pkg", "apk", "bin", "epub"]
    static func fileType(_ filename: String) -> String {
        let ext = (filename as NSString).pathExtension.lowercased()
        return ext.isEmpty ? "no_extension" : extensions.contains(ext) ? ext : "other"
    }
    static func transferID(_ raw: String?) -> String? {
        guard let raw, let uuid = UUID(uuidString: raw) ?? UUID(uuidString: raw.count == 32 ? "\(raw.prefix(8))-\(raw.dropFirst(8).prefix(4))-\(raw.dropFirst(12).prefix(4))-\(raw.dropFirst(16).prefix(4))-\(raw.suffix(12))" : "") else { return nil }
        return uuid.uuidString.lowercased()
    }
    static func sanitized(_ value: [String: Any], now: Date = Date()) -> Event? {
        guard let event = value["event"] as? String, ["transfer", "diagnostic", "ready", "error"].contains(event) else { return nil }
        func allowed(_ field: String, _ values: Set<String>) -> String? {
            guard let text = value[field] as? String, values.contains(text) else { return nil }; return text
        }
        // Discovery is never associated with a transfer. Even a UUID-shaped
        // device ID must not be copied into a report as a transfer ID.
        if let code = allowed("detail", huaweiDiscoveryCodes.union(nearbyDiscoveryCodes)) {
            guard event == "diagnostic", value["phase"] as? String == "discovery" else { return nil }
            return Event(time: now.ISO8601Format(), event: event, code: code, phase: "discovery")
        }
        if value["detail"] as? String == "huawei_discovery_reason" {
            guard event == "diagnostic", let reason = allowed("phase", huaweiDiscoveryReasons) else { return nil }
            return Event(time: now.ISO8601Format(), event: event, code: "huawei_discovery_reason", phase: reason)
        }
        if value["phase"] as? String == "vivo_capability" || allowed("detail", vivoCapabilityCodes) != nil {
            guard event == "diagnostic", value["phase"] as? String == "vivo_capability",
                  let code = allowed("detail", vivoCapabilityCodes) else { return nil }
            return Event(time: now.ISO8601Format(), event: event,
                         transfer: transferID(value["transfer_id"] as? String),
                         direction: allowed("direction", ["send", "receive"]), code: code, phase: "vivo_capability")
        }
        let rawType = value["error_type"] as? String
        let isHuaweiReceive = event == "diagnostic" && value["detail"] as? String == "huawei_receive_failed"
        let isProbeResult = event == "diagnostic" && value["detail"] as? String == "receive_udp_probe_result"
        let previewFields: [PreviewField]? = {
            guard isHuaweiReceive, let fields = value["preview_fields"] as? [[String: Any]], fields.count <= 32 else { return nil }
            var result: [PreviewField] = []
            for field in fields {
                guard let tag = field["tag"] as? Int, (0...255).contains(tag),
                      let bytes = field["bytes"] as? Int, (0...1_048_576).contains(bytes) else { return nil }
                result.append(PreviewField(tag: tag, bytes: bytes))
            }
            return result
        }()
        return Event(time: now.ISO8601Format(), event: event,
                     transfer: transferID(value["transfer_id"] as? String ?? value["id"] as? String),
                     direction: allowed("direction", ["send", "receive"]), state: allowed("state", states),
                     code: allowed("detail", codes), phase: allowed("phase", phases),
                     errorType: rawType.map { errorTypes.contains($0) ? $0 : "OtherError" },
                     errno: (value["errno"] as? Int).flatMap { (-65535...65535).contains($0) ? $0 : nil },
                     connectionIssue: ["receive_connect_interrupted", "receive_failed"].contains(value["detail"] as? String ?? "") && value["phase"] as? String == "connect"
                        ? allowed("connection_issue", ["local_address_family_mismatch", "multiple_socket_errors", "interface_unavailable", "errno_unavailable"]) : nil,
                     networkMode: value["detail"] as? String == "receive_network_offer" ? allowed("mode", ["lan", "direct"]) : nil,
                     attempt: value["detail"] as? String == "receive_connect_attempt" ? (value["attempt"] as? Int).flatMap { (1...4).contains($0) ? $0 : nil } : nil,
                     previewIssue: isHuaweiReceive ? allowed("preview_issue", ["field_layout", "name_size", "thumbnail_size", "metadata_size", "repeated_preview"]) : nil,
                     previewFields: previewFields,
                     receiveModule: isHuaweiReceive ? allowed("receive_module", ["channels", "batch", "transfer", "auth", "offer", "runtime"]) : nil,
                     receiveLine: isHuaweiReceive ? (value["receive_line"] as? Int).flatMap { (1...10000).contains($0) ? $0 : nil } : nil,
                     messageType: value["detail"] as? String == "control_message" ? allowed("message_type", ["text", "binary", "close", "closed", "closing", "error"]) : nil,
                     protocolAction: value["detail"] as? String == "control_action" ? allowed("protocol_action", ["wlanBandwidth", "versionNegotiation", "sendRequest", "status", "other"]) : nil,
                     probeResult: isProbeResult ? allowed("probe_result", ["complete", "partial", "unavailable"]) : nil,
                     probeBytes: isProbeResult ? (value["probe_bytes"] as? Int).flatMap { (0...524_288).contains($0) ? $0 : nil } : nil,
                     probePackets: isProbeResult ? (value["probe_packets"] as? Int).flatMap { (0...262_144).contains($0) ? $0 : nil } : nil,
                     probeWaitMs: isProbeResult ? (value["probe_wait_ms"] as? Int).flatMap { (0...10_000).contains($0) ? $0 : nil } : nil,
                     offerFields: value["detail"] as? String == "send_offer_fields" ? (value["offer_fields"] as? [String]).flatMap { $0.count <= 32 ? Array(Set($0).intersection(networkOfferFields)).sorted() : nil } : nil,
                     offerKind: value["detail"] as? String == "send_offer_fields" ? allowed("offer_kind", ["lan_request", "lan_accepted", "lan_rejected", "direct_request", "reuse_request", "other"]) : nil)
    }
    init(folder: URL) {
        self.folder = folder
        if let data = try? Data(contentsOf: folder.appendingPathComponent("recent.json")), data.count <= 524_288,
           let saved = try? JSONDecoder().decode([Event].self, from: data) { events = Array(saved.suffix(300)) }
    }
    private func write<T: Encodable>(_ value: T, to url: URL) throws {
        try fileManager.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        try encoder.encode(value).write(to: url, options: .atomic)
        try fileManager.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
    }
    func record(_ value: [String: Any]) {
        guard let entry = Self.sanitized(value) else { return }
        if entry.event == "transfer", let previous = events.last,
           previous.event == entry.event, previous.transfer == entry.transfer,
           previous.state == entry.state, previous.phase == entry.phase { return }
        events.append(entry); events = Array(events.suffix(300))
        try? write(events, to: folder.appendingPathComponent("recent.json"))
    }
    func needsAppSnapshot(id: String, state: String) -> Bool {
        guard let id = Self.transferID(id) else { return false }
        return contexts[id] == nil || state == "failed"
    }
    func recordContext(id: String, direction: String, state: String, filenames: [String], count: Int, allTypesKnown: Bool, brand: String?, kind: String?, apps: [RunningApp]) {
        guard let id = Self.transferID(id) else { return }
        let types = Array(Set(filenames.map(Self.fileType))).sorted()
        let uniqueApps = Array(Set(apps)).sorted { ($0.bundleID ?? "", $0.name) < ($1.bundleID ?? "", $1.name) }
        let brands: Set<String> = ["Apple", "OPPO", "OnePlus", "realme", "Xiaomi", "Redmi", "vivo", "iQOO", "HONOR", "Huawei", "HUAWEI", "Meizu", "ZTE", "Nubia", "Lenovo", "Samsung"]
        if contexts[id] == nil {
            if contexts.count >= 30 { contexts.removeAll() }
            contexts[id] = Context(transfer: id, direction: direction == "send" ? "send" : "receive", fileTypes: types,
                fileCount: max(0, min(count, 10000)), fileTypesScope: types.isEmpty ? "not_available" : allTypesKnown ? "all_files" : "first_file_only",
                peerBrand: brands.contains(brand ?? "") ? brand! : "unknown", peerKind: ["phone", "tablet", "computer"].contains(kind ?? "") ? kind! : "unknown",
                appsAtStart: Array(uniqueApps.prefix(200)))
        }
        if !types.isEmpty, allTypesKnown || contexts[id]?.fileTypesScope != "all_files" {
            contexts[id]?.fileTypes = types
            contexts[id]?.fileTypesScope = allTypesKnown ? "all_files" : "first_file_only"
        }
        contexts[id]?.fileCount = max(0, min(count, 10000))
        if brands.contains(brand ?? "") { contexts[id]?.peerBrand = brand! }
        if ["phone", "tablet", "computer"].contains(kind ?? "") { contexts[id]?.peerKind = kind! }
        if state == "failed" {
            contexts[id]?.appsAtFailure = Array(uniqueApps.prefix(200))
            try? write(Snapshot(context: contexts[id], events: Array(events.suffix(150))), to: failureURL(id))
            prune(prefix: "failure-", keep: 20)
        }
    }
    private struct Snapshot: Codable { var context: Context?; var events: [Event] }
    private func failureURL(_ id: String) -> URL { folder.appendingPathComponent("failure-\(id).json") }
    private func prune(prefix: String, keep: Int) {
        let files = (try? fileManager.contentsOfDirectory(at: folder, includingPropertiesForKeys: [.contentModificationDateKey])) ?? []
        let sorted = files.filter { $0.lastPathComponent.hasPrefix(prefix) && ["json", "zip"].contains($0.pathExtension) }.sorted {
            ((try? $0.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast) > ((try? $1.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast)
        }
        for file in sorted.dropFirst(keep) { try? fileManager.removeItem(at: file) }
    }
    func makeReport(transfer rawID: String?, appVersion: String,
                    environment: Environment? = nil, trace: DeveloperTrace? = nil) throws
        -> (url: URL, text: String, report: Report) {
        let id = Self.transferID(rawID)
        let snapshot: Snapshot? = id.flatMap { id in
            guard let data = try? Data(contentsOf: failureURL(id)), data.count <= 524_288 else { return nil }
            return try? JSONDecoder().decode(Snapshot.self, from: data)
        }
        let selected = snapshot?.events ?? (id == nil ? events : events.filter { $0.transfer == id })
        #if arch(arm64)
        let architecture = "arm64"
        #else
        let architecture = "x86_64"
        #endif
        let developer = environment.map {
            DeveloperReport(environment: $0, stages: Self.stages(selected, id: id),
                            failure: id.flatMap(failureLog), trace: trace?.reportEntries.map(\.fullLine) ?? [],
                            wire: trace?.detailed == true ? trace?.packets : nil,
                            devices: DeveloperTrace.deviceDetails(trace?.reportEntries ?? []))
        }
        let report = Report(created: Date().ISO8601Format(), appVersion: appVersion,
            macOS: ProcessInfo.processInfo.operatingSystemVersionString, architecture: architecture,
            selectedTransfer: id, detailedLogAvailable: !selected.isEmpty,
            context: snapshot?.context ?? id.flatMap { contexts[$0] }, events: selected, developer: developer)
        let json = try encoder.encode(report)
        if developer?.wire != nil {
            let url = folder.appendingPathComponent("anDrop-report-" + UUID().uuidString + ".zip")
            try fileManager.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            try Self.archive(json).write(to: url, options: .atomic)
            try fileManager.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
            prune(prefix: "anDrop-report-", keep: 10)
            return (url, String(decoding: json, as: UTF8.self), report)
        }
        let url = folder.appendingPathComponent("anDrop-report-\(UUID().uuidString.lowercased()).json")
        try write(report, to: url); prune(prefix: "anDrop-report-", keep: 10)
        return (url, String(decoding: try encoder.encode(report), as: UTF8.self), report)
    }

    /// Deterministic single-entry ZIP. Regenerate from the preview before composing mail.
    static func archive(_ json: Data) throws -> Data {
        let name = Data("anDrop-report.json".utf8)
        var length = compressBound(UInt(json.count))
        var compressed = Data(count: Int(length))
        let result = compressed.withUnsafeMutableBytes { dst in
            json.withUnsafeBytes { src in
                compress2(dst.bindMemory(to: Bytef.self).baseAddress, &length,
                          src.bindMemory(to: Bytef.self).baseAddress, UInt(json.count), Z_BEST_SPEED)
            }
        }
        guard result == Z_OK, length >= 6 else { throw CocoaError(.fileWriteUnknown) }
        let checksum = json.withUnsafeBytes { crc32(0, $0.bindMemory(to: Bytef.self).baseAddress, UInt32(json.count)) }
        var output = Data()
        func write<T: FixedWidthInteger>(_ value: T) {
            withUnsafeBytes(of: value.littleEndian) { output.append(contentsOf: $0) }
        }
        func header() {
            for value: UInt16 in [20, 0, 8, 0, 33] { write(value) }
            write(UInt32(checksum))
            write(UInt32(length - 6))
            write(UInt32(json.count))
            write(UInt16(name.count))
            write(UInt16(0))
        }
        write(UInt32(0x04034b50))
        header()
        output.append(name)
        // ZIP uses the raw DEFLATE stream without zlib's header and Adler-32 trailer.
        output.append(compressed[2..<(Int(length) - 4)])
        let offset = UInt32(output.count)
        write(UInt32(0x02014b50))
        write(UInt16(20))
        header()
        output.append(Data(count: 14))
        output.append(name)
        let size = UInt32(output.count) - offset
        write(UInt32(0x06054b50))
        for value: UInt16 in [0, 0, 1, 1] { write(value) }
        write(size)
        write(offset)
        write(UInt16(0))
        return output
    }
}
