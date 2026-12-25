// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors
import Foundation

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
        var sizeRelation: String?
        var metadataCount: Int?
        var metadataComplete: Bool?
        var sizeDeltaBucket: String?
        var reviewOutcome: String?
        var messageType: String?
        var protocolAction: String?
        var probeResult: String?
        var probeBytes: Int?
        var probePackets: Int?
        var probeWaitMs: Int?
        var offerFields: [String]?
        var offerKind: String?
        var elapsedMs: Int?
        var lanStep: String?
        var lanOutcome: String?
        var httpStatus: Int?
        var idleMs: Int?
        var progressPct: Int?
        var sinceProgressMs: Int?
        var longestGapMs: Int?
        var sizeBand: String?
        var reportedAndroidMajor: Int?
        var reportedModel: String?
        var declaredMIME: String?
        var declarationChannel: String?
        var previewType: String?
        var run: Int?
        var offsetMs: Int?
        var hostState: HostState?
        var bleShape: BLEShape?
        var coapShape: CoAPShape?
        var failureKind: FailureKind?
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
        var savedCount: Int?
        var fileTypesScope: String
        var peerBrand: String
        var peerKind: String
        // A peer's optional Dalvik header is a self-report, never a verified
        // identity. Never treat a protocol version as an OS release.
        var peerOS = "not_provided_by_protocol"
        var peerModel: String?
        var peerPlatformSource: String?
        var appsAtStart: [RunningApp]
        var appsAtFailure: [RunningApp]?
    }
    struct Report: Codable {
        var formatVersion = 2
        var macModel: String?
        var capturedHost: DiagnosticHost?
        var reportedPhone: ReportedPhone?
        var created: String
        var appVersion: String
        var macOS: String
        var architecture: String
        var selectedTransfer: String?
        var detailedLogAvailable: Bool
        var context: Context?
        var events: [Event]
        // Metadata for the most recent ordinary transfer in a general log.
        // Discovery can occur with no transfer ID at all.
        var recentTransfer: Context?
        var currentHostState: HostState?
        var surroundings: [Event]?
        var outcomes: [Outcome]?
        var comparison: Comparison?
        #if VENDOR_BETA
        var transferTest: TransferTestResult?
        var connectionTest: CapturedConnection?
        #endif
    }
    let folder: URL
    private(set) var events: [Event] = []
    // The latest completed or failed transfer is frozen before a later discovery attempt.
    // Keep explicit "Show Logs" requests pinned to the selected transfer.
    func reportTarget(selected: String?, lastFailure: String?) -> String? {
        if let selected { return selected }
        // A background listener restart does not begin a new user attempt.
        let latest = events.last { $0.event == "transfer" || ($0.code != "vivo_native_ready" && Self.scanCodes.contains($0.code ?? "")) }
        if latest?.phase == "discovery" { return nil }
        if latest?.state == "complete" { return latest?.transfer }
        return lastFailure
    }
    private var contexts: [String: Context] = [:]
    private var clocks: [String: TransferClock] = [:]
    private var pending: [String: [Event]] = [:]
    private var surroundings: [String: [Event]] = [:]
    private var run = 1
    private var runStart: TimeInterval?
    private var hostState: HostState?
    private var lastContact: [String: TimeInterval] = [:]
    private let fileManager = FileManager.default
    private let encoder: JSONEncoder = {
        let encoder = JSONEncoder(); encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]; return encoder
    }()
    static let states: Set<String> = ["preparing", "waiting", "verifying", "connecting", "request", "transferring", "confirming", "complete", "failed", "declined", "cancelled"]
    nonisolated static let terminalStates: Set<String> = ["complete", "failed", "declined", "cancelled"]
    static let trialCodes: Set<String> = [
        "nearby_scanning", "nearby_scan_failed", "nearby_choose", "nearby_none", "nearby_incomplete",
        "nearby_changed", "nearby_no_name", "nearby_not_connectable", "nearby_expired", "nearby_duplicate",
        "nearby_overflow", "nearby_other_version", "nearby_connecting", "nearby_connect_failed",
        "nearby_profile", "nearby_profile_ready", "nearby_profile_mismatch", "nearby_subscribing",
        "nearby_opening", "nearby_waiting", "nearby_mode_one", "nearby_no_reply", "nearby_partial",
        "nearby_unexpected", "nearby_timeout",
        "union_scanning", "union_choose", "union_none", "union_scan_failed", "union_connecting",
        "union_bluetooth_denied", "union_bluetooth_off", "union_incomplete", "union_format",
        "union_no_name", "union_lab_seen", "union_duplicate", "union_changed", "union_overflow",
        "trial_local_offer", "trial_local_transferring", "trial_local_verified", "trial_local_declined",
        "trial_local_incomplete",
        "union_reading", "union_ready", "union_expired", "union_connect_failed", "union_service_missing",
        "union_ambiguous", "union_status_missing", "union_handoff_missing", "union_read_failed",
        "union_status_invalid", "union_busy", "union_unsupported", "union_timeout",
        "union_lan_preparing", "union_lan_connecting", "union_lan_negotiating", "union_lan_offered", "union_lan_waiting", "union_lan_thumbnail", "union_lan_transferring",
        "union_lan_confirming", "union_lan_complete", "union_lan_failed", "union_lan_cancelled", "union_lan_declined",
        "trial_conflict", "trial_starting", "trial_listening", "trial_tls", "trial_compare", "trial_unpaired", "trial_version",
        "trial_offer", "trial_phone_declined", "trial_download", "trial_phone_saved", "trial_return_offer",
        "trial_mac_declined", "trial_verify", "trial_mismatch", "trial_verified", "trial_disconnected",
        "trial_stopped", "trial_timeout", "trial_failed", "trial_invalid", "trial_no_lan", "trial_busy", "trial_network_error"
    ]
    static func lanSummary(_ codes: Set<String>) -> String {
        func result(_ family: String, _ label: String) -> String {
            let prefix = "lan_" + family + "_"
            var signals: [String] = []
            for kind in ["query", "advertisement", "txt", "pc_share", "pc_share_query",
                         "connect_info", "share_bitmap", "share_service", "share_wlan", "only_shared", "phone_search",
                         "mobile_pcsuite", "pad_pcsuite", "mobile_pc_share", "pad_pc_share",
                         "response", "apple_query", "apple_response",
                         "mobile_share_only", "pad_share_only", "search", "peer", "limited", "search_failed",
                         "probe", "probe_failed", "probe_reply", "scope_opened", "scope_limited",
                         "recheck", "rechecked", "recheck_failed", "recheck_timeout"] {
                guard scanCodes.contains(prefix + kind) else { continue }
                let ipv6 = family == "lyra" && codes.contains(prefix + "ipv6_" + kind)
                guard ipv6 || codes.contains(prefix + kind) else { continue }
                let message: String
                switch kind {
                case "query": message = L("query", "查询")
                case "txt": message = L("Lyra TXT record", "Lyra TXT 记录")
                case "pc_share": message = L("PC sharing service", "电脑互传服务")
                case "pc_share_query": message = L("PC sharing query", "电脑互传查询")
                case "connect_info": message = L("Lyra connection info", "Lyra 连接信息")
                case "share_bitmap": message = L("sharing flag", "共享标记")
                case "share_service": message = L("sharing service data", "共享服务数据")
                case "share_wlan": message = L("sharing and WLAN port advertised", "已广播共享标记和局域网端口")
                case "phone_search": message = L("phone search request", "手机搜索请求")
                case "only_shared": message = L("sharing range flag", "共享范围标记")
                case "mobile_pcsuite": message = L("phone · Office Kit", "手机 · 办公套件")
                case "pad_pcsuite": message = L("tablet · Office Kit", "平板 · 办公套件")
                case "mobile_pc_share": message = L("phone · PC sharing", "手机 · 电脑互传")
                case "pad_pc_share": message = L("tablet · PC sharing", "平板 · 电脑互传")
                case "mobile_share_only": message = L("phone · sharing only", "手机 · 仅互传")
                case "pad_share_only": message = L("tablet · sharing only", "平板 · 仅互传")
                case "response": message = L("phone response", "手机响应")
                case "apple_query": message = L("Apple query", "Apple 设备查询")
                case "apple_response": message = L("Apple response", "Apple 设备响应")
                case "search": message = L("search sent", "已发出搜索请求")
                case "peer": message = L("matching reply", "收到匹配的响应")
                case "limited": message = L("restricted visibility", "可见范围受限")
                case "probe": message = L("discovery notice sent", "已发出发现通知")
                case "probe_failed": message = L("discovery notice failed", "发现通知发送失败")
                case "probe_reply": message = L("probe marker received", "收到探测标记")
                case "scope_opened": message = L("restriction flag cleared", "可见范围限制标记已消失")
                case "scope_limited": message = L("restriction flag appeared", "出现可见范围限制标记")
                case "recheck": message = L("direct check sent", "已发出单独复查请求")
                case "rechecked": message = L("direct reply received", "收到单独复查响应")
                case "recheck_failed": message = L("direct check failed", "单独复查发送失败")
                case "recheck_timeout": message = L("direct check timed out", "单独复查超时")
                case "search_failed": message = L("search failed", "搜索失败")
                default: message = family == "vivo" ? L("response", "响应") : L("advertisement", "广播")
                }
                signals.append(ipv6 ? message + (codes.contains(prefix + kind) ? " (IPv4 + IPv6)" : " (IPv6)") : message)
            }
            if codes.contains(prefix + "denied") { signals.append(L("access denied", "访问被拒绝")) }
            if codes.contains(prefix + "port_busy") { signals.append(L("port in use", "端口已被占用")) }
            if codes.contains(prefix + "partial_denied") { signals.append(L("access denied on some networks", "部分网络访问被拒绝")) }
            if codes.contains(prefix + "partial_busy") { signals.append(L("port in use on some networks", "部分网络端口已被占用")) }
            if codes.contains(prefix + "partial") { signals.append(L("only some networks checked", "仅检测了部分网络")) }
            if codes.contains(prefix + "unavailable") { signals.append(L("unavailable", "无法检测")) }
            if signals.isEmpty { signals.append(L("none seen", "未发现")) }
            return label + " · " + signals.joined(separator: L(", ", "、"))
        }
        return [result("lyra", "Xiaomi Lyra"), result("vivo", "vivo"), result("honor", "HONOR")]
            .joined(separator: "   ")
    }

    #if VENDOR_BETA
    private static let vivoSuiteReplyCodes: Set<String> = [
        "vivo_request_phone_busy", "vivo_request_phone_cloud_busy", "vivo_request_phone_auth_failed"
    ]
    #else
    private static let vivoSuiteReplyCodes: Set<String> = []
    #endif

    static let scanCodes: Set<String> = trialCodes.union(lyraDiscoveryCodes).union(vivoSuiteReplyCodes).union([
        "honor_native_query", "honor_native_review", "honor_native_allowed", "honor_native_sent",
        "honor_native_contact", "honor_native_no_contact", "honor_native_stopped", "honor_native_expired",
        "honor_native_hello", "honor_native_hello_extended", "honor_native_hello_extra",
        "honor_native_origin_consistent", "honor_native_origin_changed", "honor_native_origin_unknown",
        "honor_native_unrecognized", "honor_native_silent",
        "honor_native_permission", "honor_native_busy", "honor_native_port_busy", "honor_native_unavailable",
        "huawei_nearby_coap_non", "huawei_legacy_query_seq",
        "huawei_service_msg_seen", "huawei_summary_no_port",
        "huawei_onehop_invalid", "huawei_onehop_other", "huawei_onehop_unmatched", "huawei_onehop_repeated",
        "huawei_onehop_limited", "huawei_onehop_mainctrl",
        "huawei_onehop_mainctrl_no_route", "huawei_onehop_mainctrl_id_mismatch", "huawei_onehop_mainctrl_conflict",
        "huawei_onehop_protected", "huawei_onehop_start", "huawei_onehop_reply", "huawei_onehop_receipt",
        "vivo_native_ready", "vivo_native_review", "vivo_native_allowed",
        "vivo_native_query", "vivo_native_waiting", "vivo_native_expired", "vivo_native_busy",
        "vivo_native_permission", "vivo_native_port_busy", "vivo_native_unavailable", "vivo_native_timeout",
        "vivo_native_mismatch", "vivo_native_invalid", "vivo_native_request_no_port",
        "vivo_native_request_port", "vivo_native_alternate_port", "vivo_native_stopped",
        "vivo_native_unsupported_port", "vivo_native_connecting",
        "vivo_request_connecting", "vivo_request_sent", "vivo_request_accepted", "vivo_request_declined",
        "vivo_request_invalid", "vivo_request_busy", "vivo_request_expired", "vivo_request_timeout",
        "vivo_request_no_reply", "vivo_request_mismatch", "vivo_request_unexpected", "vivo_request_cancelled",
        "vivo_request_refused", "vivo_request_permission", "vivo_request_closed", "vivo_request_unavailable",
        "picker_started", "picker_found", "picker_empty", "picker_hidden", "picker_ended", "picker_connection_only",
        "receive_listening", "receive_disabled", "receive_trusted_only", "receive_everyone",
        "ble_nearby_shape", "huawei_discovery_shape", "ble_failure_denied", "ble_failure_powered_off", "ble_failure_unsupported",
        "ble_failure_unavailable", "ble_failure_busy", "ble_failure_timeout", "ble_failure_other",
        "ble_service_failed", "ble_advertising_failed", "ble_read", "ble_write", "ble_subscribed",
        "ble_access_rejected", "ble_invalid_fragment", "ble_invalid_offset", "destination_access_failed",
        "ble_nearby_listening", "ble_nearby_listen_failed", "ble_nearby_listen_end",
        "ble_nearby_adva", "ble_nearby_advb", "ble_nearby_name", "ble_nearby_pair",
        "ble_nearby_pair_split", "ble_nearby_hash20", "ble_nearby_hash16", "ble_nearby_companion",
        "ble_nearby_v4", "ble_nearby_v5", "ble_nearby_v9", "ble_nearby_v9_extended",
        "ble_nearby_other_version", "ble_nearby_no_ble",
        "ble_nearby_connect_unknown",
        "ble_scan_started", "ble_scan_failed", "ble_3333_receiver",
        "ble_fe35_manufacturer", "huawei_other_source_port", "huawei_legacy_filtered",
        "ble_fe35_service_data", "ble_nearby_sender", "ble_nearby_receiver", "huawei_nearby_announce", "huawei_query_only",
        "ble_nearby_split", "ble_nearby_company_only", "ble_nearby_service_adva",
        "ble_nearby_hash_shape", "ble_nearby_connectable", "ble_nearby_nonconnectable",
        "huawei_legacy_query", "huawei_legacy_peer", "huawei_legacy_reply",
        "huawei_nearby_coap_seen", "huawei_nearby_coap_sent",
        "huawei_nearby_coap_publish", "huawei_nearby_coap_check", "huawei_nearby_coap_confirmed",
        "ble_union_partial", "ble_union_full", "ble_union_xiaomi", "ble_8181_receiver",
        "ble_vivo_apple_on", "ble_vivo_apple_off",
        "ble_xiaomi_fc66", "ble_xiaomi_fc66_data", "ble_lyra_uuid_name",
        "ble_honor_fcf8", "ble_honor_fcf8_name",
        "lan_lyra_query", "lan_lyra_advertisement", "lan_lyra_ipv6_query", "lan_lyra_ipv6_advertisement",
        "lan_lyra_advertising", "lan_lyra_listener_failed", "lan_lyra_incoming", "lan_lyra_no_route",
        "lan_lyra_listening", "lan_lyra_search", "lan_lyra_no_peer", "lan_lyra_peer",
        "lan_lyra_txt", "lan_lyra_ipv6_txt",
        "lan_lyra_connect_info", "lan_lyra_ipv6_connect_info",
        "lan_lyra_share_bitmap", "lan_lyra_ipv6_share_bitmap",
        "lan_lyra_share_service", "lan_lyra_ipv6_share_service",
        "lan_vivo_mobile_pcsuite", "lan_vivo_pad_pcsuite", "lan_vivo_mobile_pc_share", "lan_vivo_pad_pc_share",
        "lan_vivo_search", "lan_vivo_search_failed", "lan_vivo_mobile_share_only", "lan_vivo_pad_share_only",
        "lan_honor_response", "lan_honor_apple_query", "lan_honor_apple_response",
        "lan_honor_search", "lan_honor_peer", "lan_honor_limited", "lan_honor_search_failed",
        "lan_vivo_probe", "lan_vivo_probe_failed", "lan_vivo_probe_reply",
        "lan_honor_recheck", "lan_honor_rechecked", "lan_honor_recheck_failed",
        "lan_honor_recheck_timeout", "lan_honor_scope_opened", "lan_honor_scope_limited", "lan_honor_phone_search",
        "lan_lyra_share_wlan", "lan_lyra_ipv6_share_wlan", "lan_honor_listening", "lan_honor_only_shared",
        "direct_service_failed", "direct_advertising", "direct_advertising_failed", "direct_read",
        "direct_write", "direct_rejected", "direct_invalid", "direct_proposal_received", "direct_not_approved",
        "direct_invalid_group", "direct_busy", "direct_location_denied", "direct_return_unavailable",
        "direct_target_unavailable", "direct_join_failed", "direct_connected", "direct_route_failed",
        "direct_restored", "direct_restore_failed", "direct_interrupted",
        "lan_vivo_query", "lan_vivo_advertisement", "lan_vivo_pc_share", "lan_vivo_pc_share_query", "lan_honor_query",
        "lan_check_finished", "connection_test_finished", "transfer_test_finished"
    ]).union(["lyra", "vivo", "honor"].flatMap { family in
        ["unavailable", "denied", "port_busy", "partial_denied", "partial_busy", "partial"].map {
            "lan_" + family + "_" + $0
        }
    })
    static let codes: Set<String> = ["oshare_gatt_mismatch", "oshare_gatt_ready", "huawei_peer_discovered", "huawei_discovery_rejected", "huawei_incoming_rejected", "huawei_runtime_stopped", "huawei_receive_failed", "huawei_send_failed", "huawei_identity_unavailable", "huawei_transport_failed","receive_connect_attempt", "receive_connect_interrupted", "receive_route_wait", "receive_route_expired", "receive_untrusted_sender", "receive_endpoint_replaced", "receive_network_offer", "receive_udp_probe_unavailable", "receive_udp_probe_result", "receive_connected", "receive_negotiating", "receive_download_start", "receive_save_start", "receive_failed", "send_failed", "send_idle_timeout", "send_status_early", "send_status_invalid_type", "send_status_wrong_task", "send_offer_fields", "control_message", "control_action", "live_photo_converted", "live_photo_conversion_failed", "live_photo_cleanup_failed", "live_photo_imported", "live_photo_import_failed", "engine_stopped", "engine_start_failed", "ignored_unrelated_invalid_write", "WebSocket connected", "Bandwidth probes sent"]
    /// Native Huawei UDP transport phases. Each value is a fixed token chosen by
    /// the transport itself, never a host, interface or OS message.
    static let transportPhases: Set<String> = ["transport_enumerate", "transport_interface", "transport_socket", "transport_broadcast", "transport_interface_bind", "transport_bind", "transport_multicast_join", "transport_multicast_interface", "transport_nonblocking", "transport_receive", "transport_send", "transport_send_partial", "transport_payload", "transport_target", "transport_unavailable"]
    static let huaweiPhases: Set<String> = [
        "huawei_standard_auth", "huawei_other_session", "huawei_opening", "huawei_capabilities",
        "huawei_public_key", "huawei_key_challenge", "huawei_offer", "huawei_hbn_no_tcp_route"
    ]
    static let phases = states.union(transportPhases).union(huaweiPhases).union(["discovery", "busy", "undiscovered_peer", "connect", "bandwidth", "negotiate", "download", "save", "bind", "discovery_address", "discovery_coap", "discovery_resource", "discovery_record", "discovery_port", "discovery_identity", "malformed", "receive", "receive_preview", "receive_preview_frame", "receive_metadata", "receive_data"])
    static let errorTypes: Set<String> = ["ClientConnectorError", "ClientConnectionError", "ClientConnectionResetError", "ClientOSError", "ClientPayloadError", "ServerDisconnectedError", "ServerTimeoutError", "ConnectionTimeoutError", "SocketTimeoutError", "TimeoutError", "OSError", "PermissionError", "ConnectionError", "ConnectionRefusedError", "ConnectionResetError", "BrokenPipeError", "FileNotFoundError", "ValueError", "TypeError", "UnicodeDecodeError", "TransferError", "BleakError", "BleakDBusError", "ClientSSLError", "ServerFingerprintMismatch", "WSServerHandshakeError", "BadZipFile", "ConnectionAbortedError", "SSLError", "OtherError"]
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
    // All builds must keep these out of the unfiltered legacy status files.
    static let huaweiSendRoutes: Set<String> = [
        "huawei_send_current", "huawei_send_legacy_seq", "huawei_send_legacy_other"
    ]
    static func sanitized(_ value: [String: Any], now: Date = Date()) -> Event? {
        guard let event = value["event"] as? String, ["transfer", "diagnostic", "ready", "error"].contains(event) else { return nil }
        func allowed(_ field: String, _ values: Set<String>) -> String? {
            guard let text = value[field] as? String, values.contains(text) else { return nil }; return text
        }
        if event == "diagnostic", let code = allowed("detail", huaweiSendRoutes) {
            #if VENDOR_BETA
            guard value["direction"] as? String == "send",
                  let id = transferID(value["transfer_id"] as? String) else { return nil }
            return Event(time: now.ISO8601Format(), event: event, transfer: id, direction: "send", code: code)
            #else
            return nil
            #endif
        }
        #if XIAOMI_BETA
        if event == "diagnostic", let code = allowed("detail", lyraNegotiationCodes) {
            guard let id = transferID(value["transfer_id"] as? String),
                  value["direction"] == nil || value["direction"] as? String == "receive" else { return nil }
            return Event(time: now.ISO8601Format(), event: event, transfer: id, direction: "receive",
                         code: code, phase: allowed("phase", states))
        }
        #endif
        // BLE endpoints may themselves be UUIDs. Never interpret one as a transfer ID.
        if event == "diagnostic", let code = allowed("detail", scanCodes) {
            var entry = Event(time: now.ISO8601Format(), event: event, code: code, phase: "discovery")
            if code == "ble_nearby_shape" {
                guard let shape = bleShape(value["ble_shape"]) else { return nil }
                entry.bleShape = shape
            } else if code == "huawei_discovery_shape" {
                guard let shape = coapShape(value["coap_shape"]) else { return nil }
                entry.coapShape = shape
            }
            switch code {
            case "ble_failure_denied": entry.failureKind = .permission
            case "ble_failure_timeout": entry.failureKind = .timeout
            case "ble_failure_busy": entry.failureKind = .busy
            default: break
            }
            return entry
        }
        let rawType = value["error_type"] as? String
        let isHuaweiReceive = event == "diagnostic" && value["detail"] as? String == "huawei_receive_failed"
        let isProbeResult = event == "diagnostic" && value["detail"] as? String == "receive_udp_probe_result"
        let previewFields: [PreviewField]? = {
            guard isHuaweiReceive, let fields = value["preview_fields"] as? [[String: Any]], fields.count <= 32 else { return nil }
            var result: [PreviewField] = []
            for field in fields {
                guard let tag = integer(field["tag"], in: 0...255),
                      let bytes = integer(field["bytes"], in: 0...1_048_576) else { return nil }
                result.append(PreviewField(tag: tag, bytes: bytes))
            }
            return result
        }()
        let routeEvent = event == "diagnostic" && value["phase"] as? String == "connect"
            && ["receive_connect_interrupted", "receive_route_wait", "receive_route_expired"].contains(value["detail"] as? String ?? "")
        var entry = Event(time: now.ISO8601Format(), event: event,
                     transfer: transferID(value["transfer_id"] as? String ?? value["id"] as? String),
                     direction: allowed("direction", ["send", "receive"]), state: allowed("state", states),
                     code: allowed("detail", codes), phase: allowed("phase", phases),
                     errorType: rawType.map { errorTypes.contains($0) ? $0 : "OtherError" },
                     errno: integer(value["errno"], in: -65535...65535),
                     connectionIssue: ["receive_connect_interrupted", "receive_route_wait", "receive_failed"].contains(value["detail"] as? String ?? "") && value["phase"] as? String == "connect"
                        ? allowed("connection_issue", ["local_address_family_mismatch", "multiple_socket_errors", "interface_unavailable", "errno_unavailable"]) : nil,
                     networkMode: routeEvent || value["detail"] as? String == "receive_network_offer" ? allowed("mode", ["lan", "direct"]) : nil,
                     attempt: routeEvent || value["detail"] as? String == "receive_connect_attempt" ? integer(value["attempt"], in: 1...4) : nil,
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
        let isSizeReview = event == "diagnostic" && value["detail"] as? String == "huawei_size_review"
        if isSizeReview || (isHuaweiReceive && value["size_relation"] != nil) {
            // Keep the comparison as one complete observation. If it is invalid,
            // an independent failure still retains its existing diagnostic fields.
            guard entry.phase == "receive_metadata", value["direction"] == nil || entry.direction == "receive",
                  let id = transferID(value["transfer_id"] as? String),
                  let relation = allowed("size_relation", ["larger", "smaller"]),
                  let count = integer(value["metadata_count"], in: 1...65_535),
                  let complete = value["metadata_complete"] as? NSNumber,
                  CFGetTypeID(complete) == CFBooleanGetTypeID(),
                  let bucket = allowed("size_delta_bucket", ["under_1k", "under_1m", "under_10m", "at_least_10m"]),
                  let outcome = allowed("review_outcome", ["requested", "accepted", "declined", "timeout",
                                                           "unavailable", "incomplete", "limit", "disk", "cancelled"])
            else { return isSizeReview ? nil : entry }
            if isSizeReview {
                entry = Event(time: entry.time, event: event, transfer: id, direction: "receive",
                              code: "huawei_size_review", phase: "receive_metadata")
            }
            entry.sizeRelation = relation
            entry.metadataCount = count
            entry.metadataComplete = complete.boolValue
            entry.sizeDeltaBucket = bucket
            entry.reviewOutcome = outcome
        }
        if event == "diagnostic", value["detail"] as? String == "file_declaration" {
            guard entry.transfer != nil, let channel = allowed("channel", ["bluetooth", "offer"]) else { return nil }
            entry.code = "file_declaration"
            entry.declarationChannel = channel
            entry.declaredMIME = allowed("mime", ["text/plain", "application/pdf", "application/zip",
                "application/vnd.android.package-archive", "application/octet-stream", "image/jpeg",
                "image/png", "image/heic", "image/heif", "image/webp", "image/*", "audio/*",
                "video/*", "document/*", "file/*", "*/*", "*"]) ?? "other"
            if channel == "offer" && entry.direction == "send" {
                entry.previewType = allowed("preview", ["image/jpeg", "image/png", "none"])
            }
        }
        if event == "diagnostic", value["detail"] as? String == "peer_platform" {
            guard entry.transfer != nil, let major = integer(value["android_major"], in: 8...20) else { return nil }
            entry.code = "peer_platform"
            entry.reportedAndroidMajor = major
            entry.reportedModel = allowed("peer_model", ["PLG110", "PD2224", "V2219", "I2501i", "REDMI K90", "Redmi K90"])
        }
        if event == "diagnostic", value["detail"] as? String == "lan_trace" {
            guard let step = allowed("lan_step", lanSteps), let outcome = allowed("lan_outcome", lanOutcomes) else { return nil }
            entry.code = "lan_trace"
            entry.lanStep = step
            entry.lanOutcome = outcome
            entry.attempt = integer(value["attempt"], in: 1...32)
            entry.httpStatus = integer(value["http_status"], in: 100...599)
            entry.idleMs = integer(value["idle_ms"], in: 0...86_400_000)
            entry.progressPct = integer(value["progress_pct"], in: 0...100)
        }
        if event == "diagnostic", let code = entry.code {
            switch code {
            case "huawei_transport_failed":
                entry.failureKind = FailureKind.transport(entry.errno)
            case "lan_trace", "receive_connect_interrupted", "receive_route_wait", "receive_udp_probe_unavailable",
                 "receive_udp_probe_result", "receive_failed", "send_failed", "huawei_send_failed",
                 "huawei_receive_failed", "huawei_identity_unavailable", "huawei_runtime_stopped", "huawei_incoming_rejected":
                if let kind = value["failure_kind"] as? String {
                    entry.failureKind = FailureKind(rawValue: kind)
                }
            default: break
            }
        }
        return entry
    }
    init(folder: URL) {
        self.folder = folder
        if let data = try? Data(contentsOf: folder.appendingPathComponent("recent.json")), data.count <= 524_288,
           let saved = try? JSONDecoder().decode([Event].self, from: data) {
            events = Array(saved.suffix(300))
            #if !VENDOR_BETA
            events.removeAll { Self.huaweiSendRoutes.contains($0.code ?? "") }
            #endif
            if let last = events.compactMap(\.run).max(), last > 0, last < Int.max { run = last + 1 }
        }
    }
    private let compactEncoder = JSONEncoder()
    private func write<T: Encodable>(_ value: T, to url: URL, compact: Bool = false) throws {
        try fileManager.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        try (compact ? compactEncoder : encoder).encode(value).write(to: url, options: .atomic)
        try fileManager.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
    }
    func record(_ value: [String: Any], uptime: TimeInterval = ProcessInfo.processInfo.systemUptime) {
        guard let entry = Self.sanitized(value) else { return }
        if entry.event == "diagnostic" && entry.code == nil { return }
        if entry.event == "transfer", let id = entry.transfer, let state = entry.state,
           Self.terminalStates.contains(state), isRepeatedTerminal(entry, id: id) { return }
        append(entry, raw: value, uptime: uptime)
    }
    private func isRepeatedTerminal(_ entry: Event, id: String) -> Bool {
        let recent = events.last { $0.transfer == id && $0.event == "transfer" }
        let previous = recent ?? savedSnapshot(id)?.events.last(where: { $0.transfer == id && $0.event == "transfer" })
        guard let previous, previous.run == run, previous.state == entry.state,
              previous.direction == entry.direction else { return false }
        // A detail-only UI update can repeat a failed state after the clock
        // was closed. Preserve the first terminal event and its snapshot.
        return (pending[id] ?? []).allSatisfy { Self.isFollowUp($0, after: previous, direction: entry.direction) }
    }
    func observeHost(_ state: HostState, uptime: TimeInterval = ProcessInfo.processInfo.systemUptime) {
        guard hostState != state else { return }
        hostState = state
        append(Event(time: Date().ISO8601Format(), event: "diagnostic", code: "host_state",
                     phase: "discovery", hostState: state), raw: [:], uptime: uptime)
    }
    /// ATT callbacks can repeat at packet rate. Keep the first of each kind
    /// per short window, before a transfer ID has even been allocated.
    func observeContact(_ code: String, uptime: TimeInterval = ProcessInfo.processInfo.systemUptime) {
        let interval: TimeInterval = code == "direct_advertising" ? 60 : 2
        guard Self.scanCodes.contains(code), uptime - (lastContact[code] ?? -.infinity) >= interval else { return }
        lastContact[code] = uptime
        record(["event": "diagnostic", "detail": code], uptime: uptime)
    }
    private func append(_ observation: Event, raw value: [String: Any], uptime: TimeInterval) {
        var entry = observation
        if runStart == nil { runStart = uptime }
        // Never record absolute system uptime or compare offsets across launches.
        let offset = Int((min(31_536_000, max(0, uptime - (runStart ?? uptime))) * 1000).rounded())
        entry.run = run
        entry.offsetMs = offset
        if entry.code == "send_idle_timeout" { entry.failureKind = .timeout }
        if let id = entry.transfer {
            if clocks[id] == nil, clocks.count >= 32, let oldest = clocks.min(by: { $0.value.start < $1.value.start }) {
                clocks.removeValue(forKey: oldest.key)
                pending.removeValue(forKey: oldest.key)
                surroundings.removeValue(forKey: oldest.key)
            }
            if clocks[id] == nil {
                entry.hostState = hostState
                surroundings[id] = Array(events.lazy.filter { [run] item in
                    item.run == run && (item.offsetMs ?? -1) >= max(0, offset - 120_000) &&
                        Self.isSurrounding(item)
                }.suffix(32))
            }
            guard clocks[id, default: TransferClock(start: uptime)].observe(&entry, raw: value, at: uptime) else { return }
            // The ACK can outlive the cancellation in the recent event ring.
            if entry.phase == "cancelled", entry.lanStep == "receipt",
               let previous = events.last(where: { $0.transfer == id }),
               var saved = savedSnapshot(id), saved.receiptFailure == nil,
               let failure = saved.interruptedReceiptFailure(in: [previous, entry]) {
                saved.receiptFailure = failure
                try? write(saved, to: folder.appendingPathComponent("cancelled-" + id + ".json"))
            }
            if entry.code == "peer_platform", let major = entry.reportedAndroidMajor {
                contexts[id]?.peerOS = "Android " + String(major)
                contexts[id]?.peerModel = entry.reportedModel
                contexts[id]?.peerPlatformSource = "unverified_download_header"
            }
            pending[id, default: []].append(entry)
            if (pending[id]?.count ?? 0) > 150 { pending[id]?.remove(at: 8) }
        } else if Self.isSurrounding(entry) {
            for id in clocks.keys {
                surroundings[id, default: []].append(entry)
                if (surroundings[id]?.count ?? 0) > 48 { surroundings[id]?.remove(at: 32) }
            }
        }
        events.append(entry); events = Array(events.suffix(300))
        try? write(events, to: folder.appendingPathComponent("recent.json"), compact: true)
    }
    private static func isSurrounding(_ item: Event) -> Bool {
        guard item.transfer == nil, let code = item.code, !trialCodes.contains(code) else { return false }
        return code.hasPrefix("ble_") || code.hasPrefix("huawei_") || code.hasPrefix("picker_")
            || code.hasPrefix("lan_") || code.hasPrefix("direct_") || code.hasPrefix("vivo_native_")
            || code.hasPrefix("vivo_request_") || code.hasPrefix("honor_native_")
            || code == "host_state" || code == "destination_access_failed"
    }
    func needsAppSnapshot(id: String, state: String) -> Bool {
        guard let id = Self.transferID(id) else { return false }
        return contexts[id] == nil || state == "failed"
    }
    func recordContext(id: String, direction: String, state: String, filenames: [String], count: Int, allTypesKnown: Bool, brand: String?, kind: String?, apps: [RunningApp],
                       savedCount: Int? = nil) {
        guard let id = Self.transferID(id) else { return }
        let terminal = Self.terminalStates.contains(state)
        if terminal {
            // A coalesced terminal update has no new operation to freeze.
            guard let end = pending[id]?.last, end.event == "transfer", end.state == state else { return }
        }
        let types = Array(Set(filenames.map(Self.fileType))).sorted()
        let uniqueApps = Array(Set(apps)).sorted { ($0.bundleID ?? "", $0.name) < ($1.bundleID ?? "", $1.name) }
        let brands: Set<String> = ["Apple", "OPPO", "OnePlus", "realme", "Xiaomi", "Redmi", "REDMI", "POCO", "vivo", "iQOO", "JOVI", "HONOR", "Huawei", "HUAWEI", "Meizu", "ZTE", "Nubia", "Lenovo", "Samsung"]
        if contexts[id] == nil {
            if contexts.count >= 32, let oldest = contexts.keys.first(where: { clocks[$0] == nil }) {
                contexts.removeValue(forKey: oldest)
            }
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
        contexts[id]?.savedCount = nil
        if brands.contains(brand ?? "") { contexts[id]?.peerBrand = brand! }
        if ["phone", "tablet", "computer"].contains(kind ?? "") { contexts[id]?.peerKind = kind! }
        guard terminal else { return }
        clocks.removeValue(forKey: id)
        let related = pending.removeValue(forKey: id) ?? events.filter { $0.transfer == id }
        let nearby = surroundings.removeValue(forKey: id)
        if direction == "receive", contexts[id]?.direction == direction, brand == "vivo",
           state == "failed" || state == "cancelled",
           let savedCount, (1...10_000).contains(count), (1...count).contains(savedCount),
           let end = related.last, end.event == "transfer", end.state == state, end.direction == direction {
            contexts[id]?.savedCount = savedCount
        }
        if let prefix = Self.snapshotKinds.first(where: { $0.state == state })?.prefix,
           state != "cancelled" || contexts[id]?.savedCount != nil {
            if state == "failed" { contexts[id]?.appsAtFailure = Array(uniqueApps.prefix(200)) }
            // Freeze only this operation. Concurrent transfers and nearby
            // discovery scans can otherwise obscure which request timed out.
            let snapshot = Snapshot(context: contexts[id], events: Array(related.suffix(150)), host: .current,
                                    surroundings: nearby)
            try? write(snapshot, to: folder.appendingPathComponent(prefix + id + ".json"))
            prune(prefix: prefix, keep: 20)
        }
    }
    // Saved cancellations have a separate retention limit. Ordinary stops
    // stay in the recent event ring and never displace a failure snapshot.
    private static let snapshotKinds = [
        (state: "failed", prefix: "failure-"), (state: "complete", prefix: "success-"),
        (state: "cancelled", prefix: "cancelled-")
    ]
    private struct Snapshot: Codable {
        var context: Context?
        var events: [Event]
        var host: DiagnosticHost?
        var surroundings: [Event]?
        var receiptFailure: Event?

        // vivo_receive._receipt commits cancellation before replying to the
        // phone. Only that single ACK can fail after a fully saved interruption.
        func interruptedReceiptFailure(in recent: [Event]) -> Event? {
            guard let context, context.direction == "receive", context.peerBrand == "vivo",
                  context.fileCount > 0, context.savedCount == context.fileCount,
                  let end = events.last, end.event == "transfer", end.state == "cancelled",
                  end.direction == "receive", let run = end.run, run > 0, let finish = end.offsetMs,
                  let stop = events.dropLast().last, stop.event == "diagnostic", stop.code == "lan_trace",
                  stop.direction == "receive", stop.phase == "transferring",
                  stop.lanStep == "receipt", stop.lanOutcome == "cancelled",
                  let reply = receiptFailure ?? recent.last, reply.transfer == end.transfer,
                  (recent.dropLast().last == end && recent.last == reply) ||
                    (receiptFailure != nil && (recent.isEmpty || recent == [reply])),
                  reply.run == run, let offset = reply.offsetMs, offset >= finish,
                  reply.event == "diagnostic", reply.direction == "receive", reply.state == nil,
                  reply.code == "lan_trace", reply.phase == "cancelled", reply.lanStep == "receipt",
                  ["closed", "timeout", "failed"].contains(reply.lanOutcome) else { return nil }
            return reply
        }
    }

    // vivo_receive.stop commits the local refusal before sending it. The
    // subsequent receive_failed has no direction and starts a new pending buffer.
    private static func refusalFailure(in recent: [Event], context: Context?) -> Event? {
        guard context?.direction == "receive", context?.peerBrand == "vivo",
              let reply = recent.last, reply.event == "diagnostic", reply.code == "receive_failed",
              reply.phase == "negotiate", reply.direction == nil, reply.state == nil, reply.errorType != nil,
              let end = recent.dropLast().last, end.event == "transfer", end.state == "declined",
              end.direction == "receive", let run = end.run, run > 0, reply.run == run,
              let finish = end.offsetMs, let offset = reply.offsetMs, offset >= finish,
              let decision = recent.dropLast(2).last, decision.code == "lan_trace", decision.direction == "receive",
              decision.phase == "request", decision.lanStep == "approval", decision.lanOutcome == "declined",
              let request = recent.dropLast(3).last, request.event == "transfer", request.state == "request",
              request.direction == "receive" else { return nil }
        return reply
    }
    // Wi-Fi cleanup finishes after the transfer snapshot has been frozen.
    // Keep that outcome with this operation even after recent.json rolls over.
    func recordDirectCleanup(id rawID: String, code: String) {
        guard ["direct_restored", "direct_restore_failed", "direct_interrupted"].contains(code),
              let id = Self.transferID(rawID) else { return }
        record(["event": "diagnostic", "detail": code])
        guard let event = events.last, event.code == code, var saved = savedSnapshot(id),
              let final = saved.events.last(where: { $0.event == "transfer" && $0.transfer == id }),
              final.direction == "receive", final.state == "complete" || final.state == "failed" else { return }
        let prefix = final.state == "complete" ? "success-" : "failure-"
        saved.surroundings = Array(((saved.surroundings ?? []) + [event]).suffix(48))
        try? write(saved, to: folder.appendingPathComponent(prefix + id + ".json"))
    }
    #if VENDOR_BETA
    // Only typed results are persisted. The live sheet contains ephemeral
    // connection details and must never be passed to the encoder.
    struct CapturedConnection: Codable {
        var host: DiagnosticHost
        var created: String
        var result: ConnectionTestResult
    }
    private var latestTransferTest: TransferTestResult?
    private var latestConnectionTest: CapturedConnection?
    func recordTransferTest(_ result: TransferTestResult) {
        latestTransferTest = result
        saveTest(result, prefix: "transfer-test-")
        record(["event": "diagnostic", "detail": "transfer_test_finished"])
    }
    func recordConnectionTest(_ result: ConnectionTestResult) {
        let captured = CapturedConnection(host: .current, created: Date().ISO8601Format(), result: result)
        latestConnectionTest = captured
        saveTest(captured, prefix: "connection-test-")
        record(["event": "diagnostic", "detail": "connection_test_finished"])
    }
    private func saveTest<T: Encodable>(_ result: T, prefix: String) {
        let path = folder.appendingPathComponent(prefix + UUID().uuidString.lowercased() + ".json")
        try? write(result, to: path)
        prune(prefix: prefix, keep: 20)
    }
    private func loadTest<T: Decodable>(_ prefix: String) -> T? {
        guard let file = recentFiles(prefix: prefix).first,
              let data = try? Data(contentsOf: file), data.count <= 131_072 else { return nil }
        return try? JSONDecoder().decode(T.self, from: data)
    }
    #endif
    private func recentFiles(prefix: String) -> [URL] {
        let files = (try? fileManager.contentsOfDirectory(at: folder, includingPropertiesForKeys: [.contentModificationDateKey])) ?? []
        return files.filter { $0.lastPathComponent.hasPrefix(prefix) && $0.pathExtension == "json" }.sorted {
            ((try? $0.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast) > ((try? $1.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast)
        }
    }
    private func prune(prefix: String, keep: Int) {
        for file in recentFiles(prefix: prefix).dropFirst(keep) { try? fileManager.removeItem(at: file) }
    }
    private func savedSnapshot(_ id: String) -> Snapshot? {
        guard let id = Self.transferID(id) else { return nil }
        for (_, prefix) in Self.snapshotKinds {
            let url = folder.appendingPathComponent(prefix + id + ".json")
            guard let data = try? Data(contentsOf: url), data.count <= 524_288,
                  var saved = try? JSONDecoder().decode(Snapshot.self, from: data) else { continue }
            #if !VENDOR_BETA
            saved.events.removeAll { Self.huaweiSendRoutes.contains($0.code ?? "") }
            #endif
            return saved
        }
        return nil
    }

    // A concurrent probe or media cleanup can report after the snapshot.
    // A new offer, transfer state or negotiation is not a follow-up.
    private static func isFollowUp(_ item: Event, after end: Event, direction: String?) -> Bool {
        guard item.event == "diagnostic", item.state == nil, item.transfer == end.transfer,
              item.direction == nil || item.direction == direction,
              let run = end.run, run > 0, item.run == run,
              let offset = item.offsetMs, let finish = end.offsetMs, offset >= finish else { return false }
        switch (direction, item.code) {
        case ("send", "Bandwidth probes sent"), ("receive", "receive_udp_probe_result"),
             ("receive", "receive_udp_probe_unavailable"):
            return item.phase == "bandwidth"
        case ("send", "lan_trace"):
            return item.lanStep == "bandwidth" && item.lanOutcome == "failed"
        case ("receive", "live_photo_imported"), ("receive", "live_photo_import_failed"),
             ("receive", "live_photo_cleanup_failed"):
            return true
        default: return false
        }
    }

    func makeReport(transfer rawID: String?, appVersion: String, phone: ReportedPhone? = nil,
                    feedback: Bool = false) throws -> (url: URL, text: String) {
        let id = Self.transferID(rawID)
        if feedback && rawID != nil && id == nil { throw CocoaError(.fileReadCorruptFile) }
        let snapshot = id.flatMap(savedSnapshot)
        var selected = snapshot?.events ?? (id == nil ? events : id.flatMap { pending[$0] } ?? events.filter { $0.transfer == id })
        if feedback {
            selected.removeAll { Self.trialCodes.contains($0.code ?? "") }
        }
        #if arch(arm64)
        let architecture = "arm64"
        #else
        let architecture = "x86_64"
        #endif
        var report = Report(macModel: DiagnosticHost.current.macModel, capturedHost: snapshot?.host,
            reportedPhone: phone?.supplied, created: Date().ISO8601Format(), appVersion: appVersion,
            macOS: ProcessInfo.processInfo.operatingSystemVersionString, architecture: architecture,
            selectedTransfer: id, detailedLogAvailable: !selected.isEmpty,
            context: snapshot?.context ?? id.flatMap { contexts[$0] }, events: selected)
        #if VENDOR_BETA
        if id == nil && !feedback {
            report.transferTest = latestTransferTest ?? loadTest("transfer-test-")
            report.connectionTest = latestConnectionTest ?? loadTest("connection-test-")
            report.detailedLogAvailable = !selected.isEmpty || report.transferTest != nil || report.connectionTest != nil
        }
        #endif
        if feedback {
            report.formatVersion = 3
            func terminal(_ item: Event) -> Bool {
                item.event == "transfer" && Self.terminalStates.contains(item.state ?? "")
            }
            // A reused ID may still have a snapshot of a different operation.
            // Detect aliases before requiring the store's canonical UUID form.
            let history = Dictionary(grouping: events) { Self.transferID($0.transfer) }
            func operation(_ key: String) -> (events: [Event], context: Context?, replyFailure: Event?)? {
                guard Self.transferID(key) == key, id == nil || id == key else { return nil }
                let frozen = id == nil ? savedSnapshot(key) : snapshot
                let recent = history[key] ?? []
                let context = frozen == nil ? contexts[key] : frozen?.context
                let refusal = frozen == nil ? Self.refusalFailure(in: recent, context: context) : nil
                let related = if refusal != nil {
                    Array(recent.dropLast().suffix(150))
                } else {
                    frozen?.events ?? (id == nil ? recent : pending[key] ?? recent)
                }
                guard let last = related.last, context == nil || context?.transfer == key,
                      let direction = context?.direction ?? last.direction,
                      direction == "send" || direction == "receive" else { return nil }
                let replyFailure = refusal ?? frozen?.interruptedReceiptFailure(in: recent)
                func matches(_ records: [Event]) -> Bool {
                    // The cancellation may have rolled off one event before its saved ACK.
                    if let replyFailure, records == [replyFailure] { return frozen?.receiptFailure == replyFailure }
                    guard let index = records.lastIndex(of: last), !records[..<index].contains(where: terminal),
                          records[(index + 1)...].allSatisfy({
                              $0 == replyFailure || (frozen != nil && Self.isFollowUp($0, after: last, direction: direction))
                          }) else { return false }
                    return records.allSatisfy {
                        $0.transfer == key && $0.run == last.run && ($0.direction == nil || $0.direction == direction) &&
                        !Self.scanCodes.contains($0.code ?? "")
                    }
                }
                guard matches(related), recent.isEmpty || matches(recent) else { return nil }
                if frozen != nil {
                    guard last.event == "transfer", let state = last.state,
                          state == "complete" || state == "failed" ||
                            (state == "cancelled" && direction == "receive" && context?.savedCount != nil) else { return nil }
                    for (result, prefix) in Self.snapshotKinds where result != state {
                        guard !fileManager.fileExists(atPath: folder.appendingPathComponent(prefix + key + ".json").path) else { return nil }
                    }
                }
                return (related, context, replyFailure)
            }
            if let id {
                if let source = operation(id) {
                    report.context = source.context
                    // Keep the reply error visible without changing the local outcome.
                    if let failure = source.replyFailure {
                        report.events = source.events
                        if report.events.count == 150 { report.events.remove(at: 8) }
                        report.events.append(failure)
                    }
                    // A failed refusal starts its own buffer after the request is over.
                    if snapshot != nil || source.replyFailure == nil,
                       let nearby = snapshot?.surroundings ?? surroundings[id], !nearby.isEmpty {
                        report.surroundings = nearby.filter(Self.isSurrounding)
                    }
                } else {
                    report.context = nil
                    report.capturedHost = nil
                    // A rejected snapshot cannot supply the selected log. A
                    // previous result can also outlive its snapshot in the ring.
                    let recent = history[id] ?? []
                    let previousResult = recent.dropLast().contains {
                        terminal($0) && ($0.run != recent.last?.run || $0.state == "complete" || $0.state == "failed")
                    }
                    if snapshot != nil || previousResult {
                        var details = recent[...]
                        for index in recent.indices.reversed() where terminal(recent[index]) {
                            let end = recent[index]
                            let next = recent[(index + 1)...].drop {
                                Self.isFollowUp($0, after: end, direction: end.direction)
                            }
                            if !next.isEmpty {
                                details = next
                                break
                            }
                        }
                        report.events = Array(details.filter {
                            $0.transfer == id && $0.run == recent.last?.run && !Self.scanCodes.contains($0.code ?? "")
                        }.suffix(150))
                        report.detailedLogAvailable = !report.events.isEmpty
                    }
                }
            } else {
                report.currentHostState = hostState
                if let recent = selected.last(where: { $0.event == "transfer" })?.transfer {
                    report.recentTransfer = operation(recent)?.context
                }
            }
            var seen = Set<String>()
            var outcomes: [Outcome] = []
            for item in report.events.reversed() where terminal(item) {
                guard let key = item.transfer, seen.insert(key).inserted,
                      let source = operation(key), source.events.last == item else { continue }
                // A live pending buffer can outlast the 300-event ring.
                // Only the retained events can support a context-free summary.
                let outcome = source.context.flatMap { Outcome(context: $0, events: source.events) }
                    ?? Self.recoveredSendStop(history[key] ?? [])
                guard let outcome else { continue }
                outcomes.append(outcome)
                if outcomes.count == 12 { break }
            }
            if !outcomes.isEmpty {
                report.outcomes = Array(outcomes.reversed())
                report.comparison = Comparison.latest(in: report.outcomes ?? [])
            }
            // The ordinary email export has no application inventory, even
            // when the local snapshot was captured by a previous build.
            report.context?.appsAtStart = []
            report.context?.appsAtFailure = nil
            report.recentTransfer?.appsAtStart = []
            report.recentTransfer?.appsAtFailure = nil
        }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyyMMdd-HHmmss"
        let stamp = formatter.string(from: Date())
        let name = "anDrop-report-" + stamp + "-" + UUID().uuidString.prefix(8).lowercased() + ".json"
        let url = folder.appendingPathComponent(name)
        try write(report, to: url); prune(prefix: "anDrop-report-", keep: 10)
        return (url, String(decoding: try encoder.encode(report), as: UTF8.self))
    }

    /// Only a deliberate export creates a user-visible copy. Use an exclusive
    /// create so neither existing files nor symbolic links are overwritten.
    static func exportLog(_ source: URL, text: String, to downloads: URL) throws -> URL {
        let directory = downloads.appendingPathComponent("anDrop Logs", isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        let info = try directory.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
        guard info.isDirectory == true, info.isSymbolicLink != true else { throw CocoaError(.fileWriteNoPermission) }
        let target = directory.appendingPathComponent(source.lastPathComponent)
        let data = Data(text.utf8)
        guard !data.isEmpty, source.pathExtension == "json", source.lastPathComponent.hasPrefix("anDrop-report-")
        else { throw CocoaError(.fileWriteInvalidFileName) }
        try data.write(to: target, options: .withoutOverwriting)
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: target.path)
        return target
    }

    static func matchesPreview(_ file: URL, text: String) -> Bool {
        guard !text.isEmpty,
              let info = try? file.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey]),
              info.isRegularFile == true, info.isSymbolicLink != true, info.fileSize == text.utf8.count,
              let stored = try? Data(contentsOf: file) else { return false }
        return stored.elementsEqual(text.utf8)
    }
}
