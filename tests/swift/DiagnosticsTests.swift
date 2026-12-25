// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors
import Foundation
import Testing
@testable import anDropIdentity

@MainActor @Test func huaweiSendRoutesRequireVendorSendAndExplicitTransferID() throws {
    let id = UUID().uuidString
    for code in ["huawei_send_current", "huawei_send_legacy_seq", "huawei_send_legacy_other"] {
        let input: [String: Any] = [
            "event": "diagnostic", "detail": code, "direction": "send", "transfer_id": id,
            "id": UUID().uuidString, "name": "private", "seqNo": 1234, "state": "complete",
            "phase": "connect", "errno": 61, "error_type": "OSError", "address": "192.0.2.1"
        ]
        #if VENDOR_BETA
        let event = try #require(DiagnosticsStore.sanitized(input))
        #expect(event.code == code && event.direction == "send" && event.transfer == id.lowercased())
        let fields = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(event)) as? [String: Any])
        #expect(Set(fields.keys) == ["time", "event", "code", "transfer", "direction"])
        #else
        #expect(DiagnosticsStore.sanitized(input) == nil)
        #endif
        for (key, value) in [("direction", "receive"), ("direction", nil), ("transfer_id", "invalid"), ("transfer_id", nil)] {
            var invalid = input
            invalid[key] = value
            #expect(DiagnosticsStore.sanitized(invalid) == nil)
        }
        var unknown = input
        unknown["detail"] = code + "_private"
        #expect(DiagnosticsStore.sanitized(unknown)?.code == nil)
    }
}

@MainActor @Test func huaweiSendRoutesStayWithTheirTransferAfterReloadAndFeedback() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    let cases = [(UUID().uuidString.lowercased(), "huawei_send_current", "complete"),
                 (UUID().uuidString.lowercased(), "huawei_send_legacy_seq", "failed")]
    func progress(_ id: String, _ state: String) {
        store.record(["event": "transfer", "id": id, "direction": "send", "state": state])
        store.recordContext(id: id, direction: "send", state: state, filenames: [], count: 1,
                            allTypesKnown: false, brand: "Huawei", kind: "phone", apps: [])
    }
    for (id, _, _) in cases { progress(id, "preparing") }
    for (id, code, _) in cases {
        store.record(["event": "diagnostic", "detail": code, "direction": "send",
                      "transfer_id": id.replacingOccurrences(of: "-", with: ""), "name": "private"])
    }
    for (id, _, state) in cases.reversed() { progress(id, state) }
    let restored = DiagnosticsStore(folder: folder)
    for (id, code, state) in cases {
        let file = try restored.makeReport(transfer: id, appVersion: "test", feedback: true)
        let report = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(contentsOf: file.url))
        #expect(!file.text.contains("private"))
        #expect(report.events.last?.state == state && report.selectedTransfer == id)
        #expect(report.events.allSatisfy { $0.transfer == id && $0.direction == "send" })
        #if VENDOR_BETA
        let expected = [code]
        #else
        let expected: [String] = []
        #endif
        #expect(restored.events.filter { $0.transfer == id }.compactMap(\.code) == expected)
        #expect(report.events.compactMap(\.code) == expected)
    }
}

@MainActor @Test func ignoredSendStatusesKeepOnlyTheFixedReasonAndPhase() throws {
    for code in ["send_status_wrong_task", "send_status_invalid_type", "send_status_early"] {
        let event = try #require(DiagnosticsStore.sanitized([
            "event": "diagnostic", "detail": code, "phase": "transferring",
            "taskId": "phone-task", "type": true, "reason": "phone-reason", "name": "private.pdf"
        ]))
        #expect(event.code == code)
        #expect(event.phase == "transferring")
        let fields = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(event)) as? [String: Any])
        #expect(Set(fields.keys) == ["event", "time", "phase", "code"])
    }
}

@MainActor @Test func sendIdleTimeoutIncludesPhaseWithoutByteCounts() throws {
    for phase in ["connecting", "transferring", "confirming"] {
        let event = try #require(DiagnosticsStore.sanitized([
            "event": "diagnostic", "detail": "send_idle_timeout", "phase": phase,
            "completed": 1234567, "total": 8912345, "name": "private.apk"
        ]))
        #expect(event.code == "send_idle_timeout")
        #expect(event.phase == phase)
        let fields = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(event)) as? [String: Any])
        #expect(Set(fields.keys) == ["event", "time", "phase", "code"])
    }
}

@MainActor @Test func bluetoothDiscoveryReportsKeepOnlyFixedCodesAndTime() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    let codes = ["ble_scan_started", "ble_scan_failed", "ble_3333_receiver",
                 "ble_fe35_manufacturer", "huawei_other_source_port", "huawei_legacy_filtered",
                 "ble_fe35_service_data", "ble_nearby_sender", "ble_nearby_receiver", "huawei_nearby_announce", "huawei_query_only",
                 "ble_nearby_split", "ble_nearby_company_only", "ble_nearby_service_adva",
                 "ble_nearby_hash_shape", "ble_nearby_connectable", "ble_nearby_nonconnectable",
                 "huawei_legacy_query", "huawei_legacy_peer", "huawei_legacy_reply",
                 "huawei_nearby_coap_publish", "huawei_nearby_coap_check", "huawei_nearby_coap_confirmed",
                 "ble_union_partial", "ble_union_full", "ble_union_xiaomi", "ble_8181_receiver",
                 "ble_xiaomi_fc66", "ble_xiaomi_fc66_data", "ble_lyra_uuid_name",
                 "ble_honor_fcf8", "ble_honor_fcf8_name",
                 "lan_lyra_query", "lan_lyra_advertisement", "lan_lyra_ipv6_query", "lan_lyra_ipv6_advertisement",
                 "lan_lyra_txt", "lan_lyra_ipv6_txt",
                 "lan_vivo_query", "lan_vivo_advertisement", "lan_vivo_pc_share", "lan_honor_query",
                 "lan_vivo_search", "lan_vivo_search_failed", "lan_vivo_mobile_share_only", "lan_vivo_pad_share_only",
                 "lan_honor_search", "lan_honor_peer", "lan_honor_limited", "lan_honor_search_failed",
                 "lan_vivo_probe", "lan_vivo_probe_failed", "lan_vivo_probe_reply",
                 "lan_honor_recheck", "lan_honor_rechecked", "lan_honor_recheck_failed",
                 "lan_honor_recheck_timeout", "lan_honor_scope_opened", "lan_honor_scope_limited", "lan_honor_phone_search",
                 "lan_lyra_unavailable", "lan_vivo_unavailable", "lan_honor_unavailable", "lan_check_finished"]
    let peripheral = UUID().uuidString
    for code in codes {
        store.record([
            "event": "diagnostic", "detail": code, "id": peripheral, "transfer_id": peripheral,
            "name": "private name", "address": "00:11:22:33:44:55", "phase": "connect",
            "service_data": "private advertisement", "errno": 61, "direction": "send",
            "error_type": "private scanner message"
        ])
    }
    let report = try store.makeReport(transfer: nil, appVersion: "test")
    let saved = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(report.text.utf8))
    #expect(saved.events.compactMap(\.code) == codes)
    for event in saved.events {
        let fields = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(event)) as? [String: Any])
        #expect(Set(fields.keys) == ["event", "time", "phase", "code", "run", "offsetMs"])
        #expect(event.phase == "discovery")
    }
    #expect(!report.text.contains("private"))
    #expect(!report.text.lowercased().contains(peripheral.lowercased()))
    #expect(DiagnosticsStore.sanitized(["event": "diagnostic", "detail": "ble_union_private-name"])?.code == nil)
}

@MainActor @Test func newDiscoveryIsNotHiddenByAnOldFailureSnapshot() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    let id = UUID().uuidString
    let failure: [String: Any] = ["event": "transfer", "state": "failed", "id": id]
    store.record(failure)
    #expect(store.reportTarget(selected: nil, lastFailure: id) == id)
    store.record(["event": "diagnostic", "detail": "ble_scan_started"])
    store.record(["event": "ready"])
    let restored = DiagnosticsStore(folder: folder)
    let target = restored.reportTarget(selected: nil, lastFailure: id)
    #expect(target == nil)
    #expect(try restored.makeReport(transfer: target, appVersion: "test").text.contains("ble_scan_started"))
    #expect(restored.reportTarget(selected: id, lastFailure: nil) == id)
    restored.record(failure)
    #expect(restored.reportTarget(selected: nil, lastFailure: id) == id)
}

@MainActor @Test func bandwidthProbeResultsPreserveOnlyBoundedMeasurementFields() throws {
    let event = try #require(DiagnosticsStore.sanitized([
        "event": "diagnostic", "detail": "receive_udp_probe_result", "phase": "bandwidth",
        "probe_result": "partial", "probe_bytes": 32_768, "probe_packets": 8, "probe_wait_ms": 301,
        "ip": "192.168.3.9", "data": "private packet contents"
    ]))
    #expect(event.code == "receive_udp_probe_result")
    #expect(event.probeResult == "partial")
    #expect(event.probeBytes == 32_768 && event.probePackets == 8 && event.probeWaitMs == 301)
    let encoded = String(decoding: try JSONEncoder().encode(event), as: UTF8.self)
    #expect(!encoded.contains("192.168") && !encoded.contains("private"))
    let invalid = try #require(DiagnosticsStore.sanitized([
        "event": "diagnostic", "detail": "receive_udp_probe_result", "probe_result": "private text",
        "probe_bytes": 524_289, "probe_packets": -1, "probe_wait_ms": 10_001
    ]))
    #expect(invalid.probeResult == nil && invalid.probeBytes == nil && invalid.probePackets == nil && invalid.probeWaitMs == nil)
    let unrelated = try #require(DiagnosticsStore.sanitized([
        "event": "diagnostic", "detail": "receive_connected", "probe_result": "complete", "probe_bytes": 1
    ]))
    #expect(unrelated.probeResult == nil && unrelated.probeBytes == nil)
}

@MainActor @Test func receiveConnectionContextIsBoundedAndPrivate() throws {
    let id = UUID().uuidString
    let offer = try #require(DiagnosticsStore.sanitized([
        "event": "diagnostic", "detail": "receive_network_offer", "transfer_id": id,
        "mode": "direct", "host": "192.168.3.9", "ssid": "private network", "psk": "private password"
    ]))
    #expect(offer.networkMode == "direct")
    #expect(offer.transfer == id.lowercased())
    let attempt = try #require(DiagnosticsStore.sanitized([
        "event": "diagnostic", "detail": "receive_connect_attempt", "attempt": 4
    ]))
    #expect(attempt.attempt == 4)
    #expect(DiagnosticsStore.sanitized(["event": "diagnostic", "detail": "receive_connect_attempt", "attempt": 5])?.attempt == nil)
    for code in ["receive_connect_interrupted", "receive_route_wait", "receive_route_expired"] {
        let entry = try #require(DiagnosticsStore.sanitized([
            "event": "diagnostic", "detail": code, "phase": "connect", "mode": "lan",
            "attempt": 2, "transfer_id": id, "host": "private.example"
        ]))
        #expect(entry.code == code && entry.networkMode == "lan" && entry.attempt == 2)
        #expect(entry.transfer == id.lowercased())
        let encoded = try JSONEncoder().encode(entry)
        #expect(!String(decoding: encoded, as: UTF8.self).contains("private.example"))
    }
    // Older stored reports omit these fields and must remain readable.
    let decoded = try JSONDecoder().decode(DiagnosticsStore.Event.self, from: Data("{\"time\":\"2026-10-21T11:12:27Z\",\"event\":\"diagnostic\",\"code\":\"receive_failed\"}".utf8))
    #expect(decoded.connectionIssue == nil && decoded.networkMode == nil && decoded.attempt == nil)
    for issue in ["local_address_family_mismatch", "multiple_socket_errors", "interface_unavailable", "errno_unavailable"] {
        let failure = try #require(DiagnosticsStore.sanitized([
            "event": "diagnostic", "detail": "receive_connect_interrupted", "phase": "connect",
            "connection_issue": issue, "error_type": "ClientConnectorError"
        ]))
        #expect(failure.connectionIssue == issue)
    }
    let rejected = try #require(DiagnosticsStore.sanitized([
        "event": "diagnostic", "detail": "receive_failed", "phase": "connect",
        "connection_issue": "private host 192.168.3.9", "mode": "private network", "attempt": 1
    ]))
    #expect(rejected.connectionIssue == nil && rejected.networkMode == nil && rejected.attempt == nil)
    #expect(DiagnosticsStore.sanitized(["event": "diagnostic", "detail": "receive_failed", "phase": "download", "connection_issue": "errno_unavailable"])?.connectionIssue == nil)
    let encoded = String(decoding: try JSONEncoder().encode([offer, attempt, rejected]), as: UTF8.self)
    #expect(!encoded.contains("private")); #expect(!encoded.contains("192.168"))
}

@MainActor @Test func huaweiFailureSourceIsBoundedAndDropsPrivateText() throws {
    var raw: [String: Any] = ["event": "diagnostic", "detail": "huawei_receive_failed",
        "receive_module": "batch", "receive_line": 421]
    let event = try #require(DiagnosticsStore.sanitized(raw))
    #expect(event.receiveModule == "batch" && event.receiveLine == 421)
    raw["receive_module"] = "/private/user/file.py"
    raw["receive_line"] = 10001
    #expect(DiagnosticsStore.sanitized(raw)?.receiveModule == nil)
    #expect(DiagnosticsStore.sanitized(raw)?.receiveLine == nil)
    raw["detail"] = "huawei_send_failed"
    raw["receive_module"] = "batch"; raw["receive_line"] = 421
    #expect(DiagnosticsStore.sanitized(raw)?.receiveModule == nil)
    #expect(DiagnosticsStore.sanitized(raw)?.receiveLine == nil)
}

@MainActor @Test func controlAndNetworkOfferDiagnosticsExcludePayloadValues() throws {
    let event = try #require(DiagnosticsStore.sanitized([
        "event": "diagnostic", "detail": "send_offer_fields", "offer_kind": "lan_request",
        "offer_fields": ["wlan", "ip", "private@example.invalid", "ssid"],
        "ip": "192.168.3.9", "ssid": "private network", "psk": "private password"
    ]))
    #expect(event.offerFields == ["ip", "ssid", "wlan"])
    #expect(event.offerKind == "lan_request")
    let text = String(decoding: try JSONEncoder().encode(event), as: UTF8.self)
    #expect(!text.contains("private")); #expect(!text.contains("192.168"))
    #expect(DiagnosticsStore.sanitized(["event": "diagnostic", "detail": "control_message", "message_type": "binary"])?.messageType == "binary")
    #expect(DiagnosticsStore.sanitized(["event": "diagnostic", "detail": "control_message", "message_type": "private payload"])?.messageType == nil)
    #expect(DiagnosticsStore.sanitized(["event": "diagnostic", "detail": "control_action", "protocol_action": "sendRequest"])?.protocolAction == "sendRequest")
    #expect(DiagnosticsStore.sanitized(["event": "diagnostic", "detail": "control_action", "protocol_action": "private action"])?.protocolAction == nil)
    for error in ["TypeError", "SocketTimeoutError", "ConnectionTimeoutError", "ConnectionError", "UnicodeDecodeError"] {
        #expect(DiagnosticsStore.sanitized(["event": "diagnostic", "detail": "receive_failed", "error_type": error])?.errorType == error)
    }
    for code in ["live_photo_converted", "live_photo_conversion_failed", "live_photo_cleanup_failed"] {
        let converted = try #require(DiagnosticsStore.sanitized(["event": "diagnostic", "detail": code,
            "path": "/private/photo.jpg", "error": "private conversion error", "identifier": "private identifier"]))
        #expect(converted.code == code)
        #expect(!String(decoding: try JSONEncoder().encode(converted), as: UTF8.self).contains("private"))
    }
}

@MainActor @Test func diagnosticEventsExcludePrivatePayloads() throws {
    let secret = "private-name@example.invalid /Users/private/file.pdf 192.168.3.9 secret-key"
    let event = try #require(DiagnosticsStore.sanitized([
        "event": "diagnostic", "detail": secret, "peer": secret, "name": secret,
        "ip": secret, "key": secret, "error_type": secret, "phase": secret, "transfer_id": secret,
        "files": [["path": secret]], "errno": 61
    ]))
    let text = String(decoding: try JSONEncoder().encode(event), as: UTF8.self)
    #expect(!text.contains("private")); #expect(!text.contains("192.168"))
    #expect(event.errno == 61); #expect(event.errorType == "OtherError")
    #expect(event.transfer == nil); #expect(event.code == nil)
    #expect(DiagnosticsStore.sanitized(["event": "ble_notify", "data": secret]) == nil)
}
@MainActor @Test func transportFailuresKeepOnlyFixedPhaseAndBoundedErrno() throws {
    for phase in DiagnosticsStore.transportPhases {
        let event = try #require(DiagnosticsStore.sanitized([
            "event": "diagnostic", "detail": "huawei_transport_failed", "phase": phase,
            "error_type": "OSError", "errno": 49
        ]))
        #expect(event.code == "huawei_transport_failed")
        #expect(event.phase == phase)
        #expect(event.errorType == "OSError")
        #expect(event.errno == 49)
    }
    // A failure without a usable errno still records the phase.
    let bare = try #require(DiagnosticsStore.sanitized(["event": "diagnostic", "detail": "huawei_transport_failed", "phase": "transport_target"]))
    #expect(bare.errno == nil); #expect(bare.errorType == nil)

    // Anything the transport must never emit is dropped rather than stored.
    let leak = try #require(DiagnosticsStore.sanitized([
        "event": "diagnostic", "detail": "huawei_transport_failed",
        "phase": "transport_send to 192.168.3.9 (Pura 70): Can't assign requested address",
        "host": "192.168.3.9", "local": "192.168.3.4", "name": "private Pura 70",
        "data": "AAECAwQFBgc=", "key": "0123456789abcdef", "message": "No route to host",
        "errno": 999_999
    ]))
    #expect(leak.phase == nil); #expect(leak.errno == nil)
    let text = String(decoding: try JSONEncoder().encode(leak), as: UTF8.self)
    #expect(!text.contains("192.168")); #expect(!text.contains("Pura"))
    #expect(!text.contains("AAECAwQFBgc")); #expect(!text.contains("0123456789abcdef"))
    #expect(!text.lowercased().contains("route")); #expect(!text.lowercased().contains("address"))
    #expect(DiagnosticsStore.sanitized(["event": "diagnostic", "detail": "huawei_transport_failed", "phase": "transport_arbitrary"])?.phase == nil)
}
@MainActor @Test func reportPreservesFailureContextAcrossRestart() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let id = UUID().uuidString
    let store = DiagnosticsStore(folder: folder)
    let startApps = [DiagnosticsStore.RunningApp(name: "Fixture App", bundleID: "org.example.fixture")]
    let failureApps = startApps + [.init(name: "Other App", bundleID: "org.example.other")]
    store.record(["event": "transfer", "id": id, "direction": "send", "state": "preparing", "name": "private.pdf"])
    store.recordContext(id: id, direction: "send", state: "preparing", filenames: ["private.pdf", "private.JPG"], count: 2, allTypesKnown: true, brand: "OPPO", kind: "phone", apps: startApps)
    store.record(["event": "diagnostic", "transfer_id": id, "detail": "send_failed", "error_type": "OSError", "errno": 61, "phase": "connecting"])
    store.record(["event": "transfer", "id": id, "direction": "send", "state": "failed"])
    store.recordContext(id: id, direction: "send", state: "failed", filenames: ["private.pdf", "private.JPG"], count: 2, allTypesKnown: true, brand: "OPPO", kind: "phone", apps: failureApps)
    store.record(["event": "transfer", "id": UUID().uuidString, "state": "complete"])
    let restarted = DiagnosticsStore(folder: folder)
    let result = try restarted.makeReport(transfer: id, appVersion: "1.0.1 (10006)")
    let report = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(result.text.utf8))
    #expect(report.detailedLogAvailable)
    #expect(report.context?.fileTypes == ["jpg", "pdf"])
    #expect(report.context?.fileCount == 2)
    #expect(report.context?.peerBrand == "OPPO")
    #expect(report.context?.peerOS == "not_provided_by_protocol")
    #expect(report.context?.appsAtStart == startApps)
    #expect(report.context?.appsAtFailure == failureApps)
    #expect(report.events.last?.state == "failed")
    #expect(!result.text.contains("private.pdf"))
    let permissions = try FileManager.default.attributesOfItem(atPath: result.url.path)[.posixPermissions] as? NSNumber
    #expect(permissions?.intValue == 0o600)
}
@MainActor @Test func missingHistoricalLogIsExplicitAndCannotTraversePaths() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    let result = try store.makeReport(transfer: UUID().uuidString, appVersion: "test")
    let report = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(result.text.utf8))
    #expect(!report.detailedLogAvailable); #expect(report.context == nil)
    #expect(DiagnosticsStore.transferID("../../private") == nil)
    #expect(DiagnosticsStore.fileType("name.private-secret") == "other")
    #expect(DiagnosticsStore.fileType("name.PDF") == "pdf")
}
@MainActor @Test func logsAreBoundedAndProgressIsCoalesced() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    let id = UUID().uuidString
    for _ in 0..<100 { store.record(["event": "transfer", "id": id, "state": "transferring"]) }
    #expect(store.events.count == 1)
    for _ in 0..<350 { store.record(["event": "diagnostic", "detail": "receive_connect_attempt"]) }
    #expect(store.events.count == 300)
    for _ in 0..<12 { _ = try store.makeReport(transfer: nil, appVersion: "test") }
    let files = try FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)
    #expect(files.filter { $0.lastPathComponent.hasPrefix("anDrop-report-") }.count == 10)
}

@MainActor @Test func latePartialTypesDoNotOverwriteCompleteTypes() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    let id = UUID().uuidString
    let app = DiagnosticsStore.RunningApp(name: "Fixture", bundleID: "org.example.fixture")
    func update(_ names: [String], complete: Bool) {
        store.recordContext(id: id, direction: "receive", state: "connecting", filenames: names, count: 2, allTypesKnown: complete, brand: nil, kind: nil, apps: [app, app])
    }
    func context() throws -> DiagnosticsStore.Context? {
        let result = try store.makeReport(transfer: id, appVersion: "test")
        return try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(result.text.utf8)).context
    }
    update([], complete: false)
    update(["first.pdf"], complete: false)
    #expect(try context()?.fileTypesScope == "first_file_only")
    #expect(try context()?.appsAtStart.count == 1)
    update(["first.pdf", "second.jpg"], complete: true)
    update(["first.pdf"], complete: false)
    #expect(try context()?.fileTypesScope == "all_files")
    #expect(try context()?.fileTypes == ["jpg", "pdf"])
}

@MainActor @Test func huaweiReceiveFailuresKeepFixedStageAndDropPrivateText() throws {
    for phase in ["receive", "receive_preview", "receive_preview_frame", "receive_metadata", "receive_data"] {
        let event = try #require(DiagnosticsStore.sanitized(["event": "diagnostic", "detail": "huawei_receive_failed", "phase": phase]))
        #expect(event.phase == phase)
    }
    let event = try #require(DiagnosticsStore.sanitized(["event": "diagnostic", "detail": "huawei_receive_failed", "phase": "receive_preview /private/photo.jpg 192.168.0.4", "preview": "private thumbnail"]))
    #expect(event.phase == nil)
    let text = String(decoding: try JSONEncoder().encode(event), as: UTF8.self)
    #expect(!text.contains("private")); #expect(!text.contains("192.168")); #expect(!text.contains("thumbnail"))
}

@MainActor @Test func huaweiPreviewDiagnosticsKeepOnlyBoundedNumbers() throws {
    var raw: [String: Any] = ["event": "diagnostic", "detail": "huawei_receive_failed", "preview_issue": "thumbnail_size",
                              "preview_fields": [["tag": 11, "bytes": 18, "value": "private.jpg"], ["tag": 12, "bytes": 60001]]]
    let event = try #require(DiagnosticsStore.sanitized(raw))
    #expect(event.previewIssue == "thumbnail_size")
    #expect(event.previewFields == [.init(tag: 11, bytes: 18), .init(tag: 12, bytes: 60001)])
    #expect(!String(decoding: try JSONEncoder().encode(event), as: UTF8.self).contains("private"))
    for fields: [[String: Any]] in [[ ["tag": 11, "bytes": -1] ], [ ["tag": 256, "bytes": 1] ],
                                   [ ["tag": 12, "bytes": 1_048_577] ], [ ["tag": 11, "bytes": "private.jpg"] ],
                                   Array(repeating: ["tag": 11, "bytes": 1], count: 33)] {
        raw["preview_fields"] = fields
        #expect(DiagnosticsStore.sanitized(raw)?.previewFields == nil)
    }
    raw["preview_issue"] = "private.jpg"
    #expect(DiagnosticsStore.sanitized(raw)?.previewIssue == nil)
    let legacy = Data(#"{"time":"2026-10-17T10:56:47Z","event":"diagnostic","code":"huawei_receive_failed"}"#.utf8)
    let restored = try JSONDecoder().decode(DiagnosticsStore.Event.self, from: legacy)
    #expect(restored.previewFields == nil)
    #expect(restored.previewIssue == nil)
}


@MainActor @Test func huaweiSizeReviewAcceptsOnlyBoundedMetadataForThisReceive() throws {
    let id = UUID().uuidString
    let raw: [String: Any] = [
        "event": "diagnostic", "detail": "huawei_size_review", "phase": "receive_metadata", "transfer_id": id,
        "size_relation": "larger", "metadata_count": 24, "metadata_complete": true,
        "size_delta_bucket": "under_1m", "review_outcome": "requested",
        "name": "private.jpg", "path": "/private", "review_token": "secret", "errno": 42,
        "accepted_total_bytes": 12345678, "metadata_total_bytes": 12456789, "size_delta": 111111
    ]
    let decoded = try #require(JSONSerialization.jsonObject(with: JSONSerialization.data(withJSONObject: raw)) as? [String: Any])
    let review = try #require(DiagnosticsStore.sanitized(decoded))
    #expect(review.code == "huawei_size_review" && review.transfer == id.lowercased())
    #expect(review.sizeRelation == "larger" && review.metadataCount == 24 && review.metadataComplete == true)
    #expect(review.sizeDeltaBucket == "under_1m" && review.reviewOutcome == "requested")
    let fields = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(review)) as? [String: Any])
    #expect(Set(fields.keys) == ["event", "time", "transfer", "direction", "code", "phase",
                                 "sizeRelation", "metadataCount", "metadataComplete", "sizeDeltaBucket", "reviewOutcome"])
    for outcome in ["accepted", "declined", "timeout", "unavailable", "incomplete", "limit", "disk", "cancelled"] {
        var input = raw
        input["review_outcome"] = outcome
        input["metadata_complete"] = outcome != "incomplete"
        #expect(DiagnosticsStore.sanitized(input)?.reviewOutcome == outcome)
    }
    for (count, bucket) in [(1, "under_1k"), (65_535, "under_10m"), (30, "at_least_10m")] {
        var input = raw
        input["metadata_count"] = count
        input["size_delta_bucket"] = bucket
        let entry = try #require(DiagnosticsStore.sanitized(input))
        #expect(entry.metadataCount == count && entry.sizeDeltaBucket == bucket)
    }
    let rejected: [(String, Any)] = [
        ("size_relation", "private"), ("metadata_count", 0), ("metadata_count", 65_536),
        ("metadata_count", true), ("metadata_count", 24.0), ("metadata_count", "24"),
        ("metadata_complete", 0), ("metadata_complete", 1), ("metadata_complete", "true"),
        ("size_delta_bucket", "111111"), ("review_outcome", "private"), ("phase", "receive_data"),
        ("transfer_id", "invalid"), ("direction", "send")
    ]
    for (key, value) in rejected {
        var input = raw
        input[key] = value
        #expect(DiagnosticsStore.sanitized(input) == nil)
        input["detail"] = "huawei_receive_failed"
        input["receive_module"] = "batch"
        let failure = try #require(DiagnosticsStore.sanitized(input))
        #expect(failure.code == "huawei_receive_failed" && failure.receiveModule == "batch")
        #expect(failure.sizeRelation == nil && failure.metadataCount == nil && failure.metadataComplete == nil)
        #expect(failure.sizeDeltaBucket == nil && failure.reviewOutcome == nil)
    }
    var other = raw
    other["detail"] = "huawei_send_failed"
    #expect(DiagnosticsStore.sanitized(other)?.reviewOutcome == nil)
    other["detail"] = "huawei_size_review"
    other["id"] = id
    other["transfer_id"] = nil
    #expect(DiagnosticsStore.sanitized(other) == nil)
}

@MainActor @Test func huaweiSizeReviewSurvivesSuccessAndFailureSnapshotsSeparately() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    let success = UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
    let failure = UUID().uuidString.lowercased()
    func record(_ id: String, _ state: String) {
        store.record(["event": "transfer", "id": id, "direction": "receive", "state": state])
        store.recordContext(id: id, direction: "receive", state: state, filenames: [], count: 24,
                            allTypesKnown: false, brand: "HUAWEI", kind: "phone", apps: [])
    }
    record(success, "request")
    record(failure, "request")
    var observation: [String: Any] = [
        "event": "diagnostic", "detail": "huawei_size_review", "phase": "receive_metadata", "transfer_id": success,
        "size_relation": "smaller", "metadata_count": 24, "metadata_complete": true,
        "size_delta_bucket": "under_1m", "review_outcome": "requested",
        "accepted_total_bytes": 456789123, "metadata_total_bytes": 456789012, "name": "private.jpg"
    ]
    store.record(observation)
    observation["review_outcome"] = "accepted"
    store.record(observation)
    observation["transfer_id"] = failure
    observation["detail"] = "huawei_receive_failed"
    observation["size_relation"] = "larger"
    observation["metadata_count"] = 11
    observation["metadata_complete"] = false
    observation["review_outcome"] = "incomplete"
    observation["receive_module"] = "batch"
    observation["receive_line"] = 443
    store.record(observation)
    record(failure, "failed")
    record(success, "complete")
    let restored = DiagnosticsStore(folder: folder)
    func read(_ id: String) throws -> DiagnosticsStore.Report {
        let file = try restored.makeReport(transfer: id, appVersion: "test")
        #expect(!file.text.contains("private.jpg") && !file.text.contains("456789123") && !file.text.contains("456789012"))
        let report = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(contentsOf: file.url))
        #expect(report.capturedHost != nil)
        let expected = DiagnosticsStore.transferID(id)
        #expect(report.events.allSatisfy { $0.transfer == expected })
        return report
    }
    let accepted = try read(success)
    #expect(accepted.events.compactMap(\.reviewOutcome) == ["requested", "accepted"])
    #expect(accepted.events.compactMap(\.sizeRelation) == ["smaller", "smaller"])
    let failed = try read(failure)
    #expect(failed.events.compactMap(\.reviewOutcome) == ["incomplete"])
    let event = try #require(failed.events.first { $0.code == "huawei_receive_failed" })
    #expect(event.sizeRelation == "larger" && event.metadataCount == 11 && event.metadataComplete == false)
    #expect(event.sizeDeltaBucket == "under_1m" && event.receiveModule == "batch" && event.receiveLine == 443)
}

@MainActor @Test func approvedHuaweiSizeUpdateRecalculatesReportingProgress() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    let id = UUID().uuidString
    func progress(_ total: Int, _ seconds: Double) {
        store.record(["event": "transfer", "direction": "receive", "state": "transferring",
                      "id": id, "total": total, "completed": 500_000], uptime: seconds)
    }
    progress(1_000_000, 1)
    store.record(["event": "diagnostic", "detail": "huawei_size_review", "phase": "receive_metadata",
                  "transfer_id": id, "size_relation": "larger", "metadata_count": 24, "metadata_complete": true,
                  "size_delta_bucket": "under_1m", "review_outcome": "accepted"], uptime: 10)
    progress(2_000_000, 11)
    #expect(store.events.compactMap(\.progressPct) == [50, 25])
    #expect(store.events.compactMap(\.sizeBand) == ["under_1_MiB", "1_to_10_MiB"])
    #expect(store.events.last?.elapsedMs == 10_000 && store.events.last?.sinceProgressMs == 0)
}

@MainActor @Test func trialReportsExcludeAllTransientFields() throws {
    for code in DiagnosticsStore.trialCodes {
        let entry = try #require(DiagnosticsStore.sanitized([
            "event": "diagnostic", "detail": code, "session": "opaque", "endpoint": "private",
            "check": "654321", "pin": "123456789012", "choices": [["name": "private"]]
        ]))
        let fields = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(entry)) as? [String: Any])
        #expect(Set(fields.keys) == ["event", "time", "phase", "code"])
        #expect(entry.code == code)
    }
    #expect(DiagnosticsStore.sanitized(["event":"trial", "code":"trial_compare", "check":"123456"]) == nil)
}

@MainActor @Test func lanDiscoveryKeepsBothQueryAndResponseWithoutExposingPayloads() {
    let summary = DiagnosticsStore.lanSummary([
        "lan_vivo_query", "lan_vivo_advertisement", "lan_vivo_pc_share",
        "lan_lyra_query", "lan_lyra_ipv6_query", "lan_lyra_ipv6_advertisement",
        "lan_honor_unavailable", "lan_honor_pc_share", "private-address"
    ])
    #expect(summary.contains("IPv4 + IPv6"))
    #expect(summary.contains(L("advertisement", "广播") + " (IPv6)"))
    #expect(summary.contains("vivo · " + L("query, response, PC sharing service", "查询、响应、电脑互传服务")))
    #expect(summary.contains("HONOR · " + L("unavailable", "无法检测")))
    #expect(!summary.contains("private-address"))
    let txt = DiagnosticsStore.lanSummary(["lan_lyra_ipv6_txt"])
    #expect(txt.contains(L("Lyra TXT record", "Lyra TXT 记录") + " (IPv6)"))
}

@MainActor @Test func lanDiscoveryShowsOnlyKnownServiceShapes() {
    let inputs = ["lan_lyra_connect_info", "lan_lyra_ipv6_connect_info",
                  "lan_vivo_pc_share_query",
                  "lan_vivo_search", "lan_vivo_search_failed", "lan_vivo_mobile_share_only", "lan_vivo_pad_share_only",
                  "lan_lyra_share_service", "lan_vivo_mobile_pc_share", "lan_vivo_pad_pcsuite",
                  "lan_honor_response", "lan_honor_apple_query", "lan_honor_apple_response",
                  "lan_honor_search", "lan_honor_peer", "lan_honor_limited", "lan_honor_search_failed",
                  "lan_vivo_probe", "lan_vivo_probe_failed", "lan_vivo_probe_reply",
                  "lan_honor_recheck", "lan_honor_rechecked", "lan_honor_recheck_failed",
                  "lan_honor_recheck_timeout", "lan_honor_scope_opened", "lan_honor_scope_limited", "lan_honor_phone_search",
                  "huawei_nearby_coap_publish", "huawei_nearby_coap_check", "huawei_nearby_coap_confirmed"]
    let summary = DiagnosticsStore.lanSummary(Set(inputs + ["lan_honor_mobile_pcsuite", "lan_vivo_private"]))
    #expect(summary.contains("IPv4 + IPv6"))
    #expect(summary.contains(L("sharing service data", "共享服务数据")))
    #expect(summary.contains(L("PC sharing query", "电脑互传查询")))
    #expect(summary.contains(L("phone · PC sharing", "手机 · 电脑互传")))
    #expect(summary.contains(L("phone · sharing only", "手机 · 仅互传")))
    #expect(summary.contains(L("Apple response", "Apple 设备响应")))
    #expect(summary.contains(L("matching reply", "收到匹配的响应")))
    #expect(summary.contains(L("phone search request", "手机搜索请求")))
    #expect(summary.contains(L("restricted visibility", "可见范围受限")))
    #expect(summary.contains(L("probe marker received", "收到探测标记")))
    #expect(summary.contains(L("restriction flag cleared", "可见范围限制标记已消失")))
    #expect(summary.contains(L("direct reply received", "收到单独复查响应")))
    #expect(summary.contains(L("direct check timed out", "单独复查超时")))
    #expect(!summary.contains(L("phone · Office Kit", "手机 · 办公套件")))
    #expect(!summary.contains("private"))
    for code in inputs {
        let event = DiagnosticsStore.sanitized(["event": "diagnostic", "detail": code, "name": "private", "address": "private"])
        #expect(event?.code == code)
    }
}

@MainActor @Test func lanFailuresPreservePartialResultsWithoutReportingSilence() {
    let summary = DiagnosticsStore.lanSummary(["lan_lyra_partial_denied", "lan_lyra_ipv6_query",
                                               "lan_vivo_port_busy", "lan_honor_denied"])
    #expect(summary.contains("IPv6"))
    #expect(summary.contains(L("access denied on some networks", "部分网络访问被拒绝")))
    #expect(summary.contains(L("port in use", "端口已被占用")))
    #expect(summary.contains("HONOR · " + L("access denied", "访问被拒绝")))
    #expect(!summary.contains(L("none seen", "未发现")))
    for family in ["lyra", "vivo", "honor"] {
        for issue in ["denied", "unavailable", "port_busy", "partial", "partial_busy", "partial_denied"] {
            let code = "lan_" + family + "_" + issue
            #expect(DiagnosticsStore.sanitized(["event": "diagnostic", "detail": code])?.code == code)
            #expect(!DiagnosticsStore.scanCodes.contains(code + "_private"))
        }
    }
}

@MainActor @Test func lyraReportsKeepStagesWithoutPeerOrTransportIdentifiers() throws {
    let id = UUID().uuidString
    for code in ["lan_lyra_advertising", "lan_lyra_incoming", "lan_lyra_listener_failed", "lan_lyra_no_route",
                 "lan_lyra_listening", "lan_lyra_search", "lan_lyra_no_peer", "lan_lyra_peer"] {
        #expect(DiagnosticsStore.sanitized(["event": "diagnostic", "detail": code])?.code == code)
        #expect(!DiagnosticsStore.scanCodes.contains(code + "_private"))
    }
    for step in ["lyra_kcp", "lyra_sync", "lyra_negotiate", "lyra_key_agree", "lyra_service",
                 "lyra_proxy", "lyra_channel", "lyra_express", "lyra_stream", "lyra_save"] {
        let event = try #require(DiagnosticsStore.sanitized([
            "event": "diagnostic", "transfer_id": id, "detail": "lan_trace",
            "lan_step": step, "lan_outcome": "ok", "endpoint": "10.20.30.4",
            "name": "private.pdf", "peer": "lyra:private", "key": "private-key"
        ]))
        #expect(event.lanStep == step && event.lanOutcome == "ok")
        let encoded = String(decoding: try JSONEncoder().encode(event), as: UTF8.self)
        #expect(!encoded.contains("private") && !encoded.contains("10.20.30.4"))
    }
    #expect(Peer(id: "lyra:" + id, name: "Test").isSessionOnly)
}

@MainActor @Test func transferTraceRejectsUnboundedAndUnrecognizedPayloads() throws {
    var raw: [String: Any] = ["event": "diagnostic", "transfer_id": UUID().uuidString,
                             "detail": "lan_trace", "lan_step": "http_download",
                             "lan_outcome": "timeout", "attempt": 2, "progress_pct": 71,
                             "idle_ms": 120015, "http_status": 503, "uri": "192.0.2.1/private",
                             "name": "private.pdf", "error_type": "peer supplied message"]
    let event = try #require(DiagnosticsStore.sanitized(raw))
    #expect(event.lanStep == "http_download" && event.lanOutcome == "timeout")
    #expect(event.httpStatus == 503 && event.idleMs == 120015 && event.progressPct == 71 && event.attempt == 2)
    let encoded = String(decoding: try JSONEncoder().encode(event), as: UTF8.self)
    #expect(!encoded.contains("private") && !encoded.contains("192.0.2") && !encoded.contains("peer supplied"))
    raw.merge(["progress_pct": 101, "idle_ms": -1, "http_status": 600, "attempt": true]) { _, new in new }
    let invalid = try #require(DiagnosticsStore.sanitized(raw))
    #expect(invalid.progressPct == nil && invalid.idleMs == nil && invalid.httpStatus == nil && invalid.attempt == nil)
    raw["lan_step"] = "private.pdf"
    #expect(DiagnosticsStore.sanitized(raw) == nil)
    raw["detail"] = "peer_platform"
    raw["android_major"] = 17
    raw["peer_model"] = "private-name"
    #expect(DiagnosticsStore.sanitized(raw)?.reportedModel == nil)
    raw["peer_model"] = "REDMI K90"
    let peer = try #require(DiagnosticsStore.sanitized(raw))
    #expect(peer.reportedModel == "REDMI K90" && peer.reportedAndroidMajor == 17)
    #expect(peer.lanStep == nil && peer.httpStatus == nil)
    for invalid: Any in [7, 21, "Android 17", 17.0, false] {
        raw["android_major"] = invalid
        #expect(DiagnosticsStore.sanitized(raw) == nil)
    }
}

@MainActor @Test func transferClocksPreserveStallAndProgressAcrossFailure() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    let id = UUID().uuidString
    func step(_ state: String, _ seconds: Double, _ completed: Int = 0) {
        store.record(["event": "transfer", "direction": "send", "state": state, "id": id,
                      "completed": completed, "total": 100_000_000], uptime: 50 + seconds)
    }
    step("preparing", 0)
    step("transferring", 2)
    step("transferring", 8, 11_000_000)
    step("transferring", 9, 17_000_000)
    step("transferring", 11, 17_000_000)
    step("transferring", 12, 1)
    store.record(["event": "diagnostic", "detail": "send_idle_timeout", "phase": "transferring",
                  "transfer_id": id], uptime: 129)
    step("failed", 129)
    #expect(store.events.count == 5)
    let last = try #require(store.events.last)
    #expect(last.progressPct == 17 && last.sizeBand == "10_to_100_MiB")
    #expect(last.elapsedMs == 129_000 && last.sinceProgressMs == 120_000 && last.longestGapMs == 120_000)
    let text = try store.makeReport(transfer: id, appVersion: "test").text
    #expect(!text.contains("100000000") && !text.contains("17000000"))
}

@MainActor @Test func successfulReportsSurviveRestartAndConcurrentFailures() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    let success = UUID().uuidString, failure = UUID().uuidString
    func finish(_ id: String, _ outcome: String) {
        store.record(["event": "transfer", "id": id, "direction": "receive", "state": outcome], uptime: 20)
        store.recordContext(id: id, direction: "receive", state: outcome, filenames: ["private.pdf"], count: 1,
                            allTypesKnown: true, brand: "OPPO", kind: "phone", apps: [])
    }
    store.record(["event": "transfer", "id": success, "state": "connecting"], uptime: 5)
    store.record(["event": "diagnostic", "transfer_id": failure, "detail": "receive_failed"], uptime: 10)
    store.record(["event": "diagnostic", "transfer_id": success, "detail": "lan_trace",
                  "lan_step": "receipt", "lan_outcome": "ok"], uptime: 18)
    finish(failure, "failed")
    finish(success, "complete")
    #expect(store.reportTarget(selected: nil, lastFailure: failure) == success.lowercased())
    for _ in 0..<21 { finish(UUID().uuidString, "failed") }
    let restored = DiagnosticsStore(folder: folder)
    let result = try restored.makeReport(transfer: success, appVersion: "newer")
    let report = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(result.text.utf8))
    #expect(report.formatVersion == 2 && report.context?.fileTypes == ["pdf"] && report.context?.appsAtFailure == nil)
    #expect(report.events.count == 3 && report.events.allSatisfy { $0.transfer == success.lowercased() })
    #expect(report.events.last?.state == "complete" && report.events.last?.elapsedMs == 15_000)
    #expect(report.capturedHost?.macOS == DiagnosticHost.current.macOS)
    #expect(!result.text.contains(failure.lowercased()) && !result.text.contains("private.pdf"))
    let files = try FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)
    #expect(files.filter { $0.lastPathComponent.hasPrefix("failure-") }.count == 20)
    let file = try #require(files.first { $0.lastPathComponent.hasPrefix("success-") })
    let mode = try FileManager.default.attributesOfItem(atPath: file.path)[.posixPermissions] as? NSNumber
    #expect(mode?.intValue == 0o600)
}

@MainActor @Test func optionalPhoneInfoIsScopedToOneExport() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    var phone = ReportedPhone()
    phone.model = "Redmi K90"
    phone.os = "澎湃OS 4 / Android 17"
    let json = try store.makeReport(transfer: nil, appVersion: "test", phone: phone).text
    let report = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(json.utf8))
    #expect(report.reportedPhone == phone && json.contains("user_entered"))
    #expect(!store.events.contains { $0.code == "peer_platform" })
    #expect(try !store.makeReport(transfer: nil, appVersion: "test").text.contains("Redmi"))
    for unsafe in ["192.0.2.1", "https://example.org", "secret@example.org", "123456789012", "/Users/private",
                   "a\naddress", "a|stage", "FS:00:00", String(repeating: "x", count: 49)] {
        phone.model = unsafe
        #expect(!phone.valid && phone.supplied == nil && phone.clipboardSuffix.isEmpty)
    }
}

@MainActor @Test func automaticPlatformHintsAndDeclarationsRemainSeparateFromTesterInput() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    let id = UUID().uuidString
    func context(_ state: String) {
        store.record(["event": "transfer", "id": id, "state": state, "direction": "send"])
        store.recordContext(id: id, direction: "send", state: state, filenames: ["private.jpg"], count: 1,
                            allTypesKnown: true, brand: "Xiaomi", kind: "phone", apps: [])
    }
    context("preparing")
    store.record(["event": "diagnostic", "detail": "file_declaration", "transfer_id": id,
                  "direction": "send", "channel": "bluetooth", "mime": "image/jpeg", "preview": "private"])
    store.record(["event": "diagnostic", "detail": "file_declaration", "transfer_id": id,
                  "direction": "send", "channel": "offer", "mime": "image/*", "preview": "image/png"])
    store.record(["event": "diagnostic", "detail": "peer_platform", "transfer_id": id,
                  "android_major": 17, "peer_model": "REDMI K90", "header": "private-header"])
    context("complete")
    let restored = DiagnosticsStore(folder: folder)
    var input = ReportedPhone()
    input.os = "HyperOS 4"
    let report = try restored.makeReport(transfer: id, appVersion: "test", phone: input)
    let json = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(report.text.utf8))
    #expect(json.context?.peerOS == "Android 17" && json.context?.peerModel == "REDMI K90")
    #expect(json.context?.peerPlatformSource == "unverified_download_header")
    #expect(json.reportedPhone?.os == "HyperOS 4" && json.reportedPhone?.source == "user_entered")
    #expect(json.events.compactMap(\.declaredMIME) == ["image/jpeg", "image/*"])
    #expect(json.events.compactMap(\.previewType) == ["image/png"])
    #expect(!report.text.contains("private"))
    let bad = DiagnosticsStore.sanitized(["event": "diagnostic", "detail": "file_declaration", "transfer_id": id,
        "direction": "send", "channel": "offer", "mime": "text/private-name", "preview": "private"])
    #expect(bad?.declaredMIME == "other" && bad?.previewType == nil)
}

@MainActor @Test func ordinaryFeedbackKeepsDiscoveryAlongsideTheLatestTransferAndExcludesAppNames() throws {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let store = DiagnosticsStore(folder: directory)
    let id = UUID().uuidString.lowercased()
    let apps = [DiagnosticsStore.RunningApp(name: "private-app", bundleID: "private.bundle")]
    for state in ["connecting", "failed"] {
        store.record(["event": "transfer", "id": id, "state": state, "direction": "send"])
        store.recordContext(id: id, direction: "send", state: state, filenames: ["secret.pdf"],
                            count: 1, allTypesKnown: true, brand: "Huawei", kind: "phone", apps: apps)
    }
    store.record(["event": "diagnostic", "detail": "nearby_profile_ready"])
    let codes = [
        "ble_nearby_listening", "ble_nearby_listen_failed", "ble_nearby_listen_end", "picker_started",
        "ble_nearby_adva", "ble_nearby_advb", "ble_nearby_name", "ble_nearby_pair", "ble_nearby_pair_split",
        "ble_nearby_hash20", "ble_nearby_hash16", "ble_nearby_companion", "ble_nearby_v4", "ble_nearby_v5",
        "ble_nearby_v9", "ble_nearby_v9_extended", "ble_nearby_other_version", "ble_nearby_no_ble",
        "ble_nearby_connect_unknown",
        "picker_found", "picker_hidden", "picker_empty", "picker_ended",
        "receive_listening", "receive_disabled", "receive_trusted_only", "receive_everyone"
    ]
    for code in codes {
        store.record(["event": "diagnostic", "detail": code, "name": "secret", "id": UUID().uuidString,
                      "address": "secret", "response": "secret", "hash": "secret"])
    }
    let restored = DiagnosticsStore(folder: directory)
    let general = try restored.makeReport(transfer: nil, appVersion: "beta", feedback: true)
    let report = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(general.text.utf8))
    #expect(report.selectedTransfer == nil)
    #expect(report.events.compactMap(\.code) == codes)
    #expect(report.recentTransfer?.fileTypes == ["pdf"])
    #expect(report.recentTransfer?.transfer == id)
    #expect(report.recentTransfer?.appsAtStart == [] && report.recentTransfer?.appsAtFailure == nil)
    let specific = try restored.makeReport(transfer: id, appVersion: "beta", feedback: true)
    let pinned = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(specific.text.utf8))
    #expect(pinned.selectedTransfer == id && pinned.recentTransfer == nil)
    #expect(pinned.events.map(\.state) == ["connecting", "failed"])
    #expect(pinned.context?.appsAtStart == [] && pinned.context?.appsAtFailure == nil)
    for log in [general, specific] {
        #expect(!log.text.contains("secret") && !log.text.contains("private"))
        #expect(DiagnosticsStore.matchesPreview(log.url, text: log.text))
    }
    #expect(throws: CocoaError.self) {
        try restored.makeReport(transfer: "invalid", appVersion: "beta", feedback: true)
    }
}

@MainActor @Test func honorContactAndLegacyHuaweiPersistOnlyDiscoveryStages() throws {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let store = DiagnosticsStore(folder: directory)
    let fields = ["address": "192.168.12.15", "id": String(repeating: "b", count: 32), "token": "private-token"]
    store.record(["event": "honor_candidates", "candidates": [fields]])
    store.record(["event": "honor_progress", "code": "contact"])
    let codes = ["query", "review", "allowed", "sent", "contact", "no_contact", "stopped", "expired",
                 "hello", "hello_extended", "hello_extra", "unrecognized", "silent",
                 "origin_consistent", "origin_changed", "origin_unknown",
                 "permission", "busy", "port_busy", "unavailable"].map { "honor_native_" + $0 }
        + ["huawei_legacy_query_seq", "huawei_nearby_coap_non",
           "huawei_service_msg_seen", "huawei_summary_no_port",
           "huawei_onehop_invalid", "huawei_onehop_other", "huawei_onehop_unmatched", "huawei_onehop_repeated",
           "huawei_onehop_limited", "huawei_onehop_mainctrl",
           "huawei_onehop_mainctrl_no_route", "huawei_onehop_mainctrl_id_mismatch", "huawei_onehop_mainctrl_conflict",
           "huawei_onehop_protected", "huawei_onehop_start", "huawei_onehop_reply", "huawei_onehop_receipt"]
    for code in codes + ["honor_native_private"] {
        store.record(fields.merging(["event": "diagnostic", "detail": code, "phase": "discovery"]) { _, v in v })
    }
    let restored = DiagnosticsStore(folder: directory)
    let general = try restored.makeReport(transfer: nil, appVersion: "beta", feedback: true)
    let report = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(general.text.utf8))
    #expect(report.events.compactMap(\.code) == codes)
    #expect(report.recentTransfer == nil)
    for value in fields.values { #expect(!general.text.contains(value)) }
}

@MainActor @Test func vivoOutboundRequestPersistsOnlyStages() throws {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let store = DiagnosticsStore(folder: directory)
    let codes = ["connecting", "sent", "accepted", "declined", "invalid", "busy", "expired",
                 "timeout", "no_reply", "mismatch", "unexpected", "cancelled", "refused", "permission",
                 "closed", "unavailable"].map { "vivo_request_" + $0 }
    let fields = ["address": "192.168.12.15", "name": "private-phone", "id": "vivo:" + String(repeating: "b", count: 32)]
    store.record(["event": "peers", "peers": [], "vivo_requests": [fields]])
    store.record(["event": "vivo_request_status", "attempt": fields["id"]!, "code": "accepted"])
    for code in codes + ["vivo_request_private"] {
        store.record(["event": "diagnostic", "detail": code, "attempt": fields["id"]!, "name": fields["name"]!])
    }
    let restored = DiagnosticsStore(folder: directory)
    let general = try restored.makeReport(transfer: nil, appVersion: "beta", feedback: true)
    let report = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(general.text.utf8))
    #expect(report.events.compactMap(\.code) == codes)
    #expect(report.recentTransfer == nil)
    for value in fields.values { #expect(!general.text.contains(value)) }
}

@MainActor @Test func nativeDiscoveryLogsOnlyFixedCodesAndPreservesTheActualStoppingPoint() throws {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let store = DiagnosticsStore(folder: directory)
    let id = UUID().uuidString.lowercased()
    let privateFields = ["address": "192.168.12.15", "token": String(repeating: "a", count: 32)]
    store.record(["event": "vivo_candidates", "candidates": [privateFields]])
    for code in ["ready", "query", "review", "allowed", "waiting", "request_no_port", "request_port", "alternate_port", "connecting", "unsupported_port", "unknown"] {
        store.record(["event": "diagnostic", "detail": "vivo_native_" + code,
                      "address": privateFields["address"]!, "id": privateFields["token"]!])
    }
    let restored = DiagnosticsStore(folder: directory)
    let general = try restored.makeReport(transfer: nil, appVersion: "beta", feedback: true)
    let events = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(general.text.utf8)).events
    #expect(events.compactMap(\.code) == ["vivo_native_ready", "vivo_native_query", "vivo_native_review",
                                         "vivo_native_allowed", "vivo_native_waiting",
                                         "vivo_native_request_no_port", "vivo_native_request_port",
                                         "vivo_native_alternate_port", "vivo_native_connecting", "vivo_native_unsupported_port"])
    restored.record(["event": "transfer", "id": id, "state": "connecting", "direction": "send"])
    restored.recordContext(id: id, direction: "send", state: "connecting", filenames: ["private.pdf"],
                           count: 1, allTypesKnown: true, brand: "Xiaomi", kind: "unknown", apps: [])
    for (step, outcome) in [("service_9955", "ok"), ("read_9954", "start"), ("read_9954", "direct_only")] {
        restored.record(["event": "diagnostic", "detail": "lan_trace", "transfer_id": id,
                         "lan_step": step, "lan_outcome": outcome, "address": privateFields["address"]!])
    }
    restored.record(["event": "transfer", "id": id, "state": "failed", "direction": "send"])
    restored.record(["event": "diagnostic", "detail": "vivo_native_ready"])
    #expect(restored.reportTarget(selected: nil, lastFailure: id) == id)
    let pinned = try restored.makeReport(transfer: id, appVersion: "beta", feedback: true)
    let result = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(pinned.text.utf8))
    #expect(result.outcomes?.last?.lastStep == "read_9954")
    #expect(result.outcomes?.last?.lastOutcome == "direct_only")
    #expect(result.events.compactMap(\.lanStep) == ["service_9955", "read_9954", "read_9954"])
    for secret in privateFields.values {
        #expect(!general.text.contains(secret) && !pinned.text.contains(secret))
    }
}

@MainActor @Test func downloadableLogMatchesPreviewAndNeverOverwritesOtherFiles() throws {
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: directory) }
    let store = DiagnosticsStore(folder: directory.appendingPathComponent("private"))
    let downloads = directory.appendingPathComponent("Downloads")
    store.record(["event": "diagnostic", "detail": "picker_empty"])
    let report = try store.makeReport(transfer: nil, appVersion: "beta", feedback: true)
    #expect(!FileManager.default.fileExists(atPath: downloads.path))
    let copy = try DiagnosticsStore.exportLog(report.url, text: report.text, to: downloads)
    #expect(copy.lastPathComponent == report.url.lastPathComponent)
    #expect(copy.deletingLastPathComponent().lastPathComponent == "anDrop Logs")
    #expect(DiagnosticsStore.matchesPreview(copy, text: report.text))
    let attrs = try FileManager.default.attributesOfItem(atPath: copy.path)
    #expect(attrs[.posixPermissions] as? Int == 0o600)
    try Data("changed".utf8).write(to: copy)
    #expect(!DiagnosticsStore.matchesPreview(copy, text: report.text))
    #expect(throws: (any Error).self) {
        try DiagnosticsStore.exportLog(report.url, text: report.text, to: downloads)
    }
    #expect(try Data(contentsOf: copy) == Data("changed".utf8))
    let link = downloads.appendingPathComponent("linked")
    try FileManager.default.createDirectory(at: link, withIntermediateDirectories: true)
    try FileManager.default.createSymbolicLink(at: link.appendingPathComponent("anDrop Logs"), withDestinationURL: directory)
    #expect(throws: (any Error).self) {
        try DiagnosticsStore.exportLog(report.url, text: report.text, to: link)
    }
    #expect(!FileManager.default.fileExists(atPath: directory.appendingPathComponent(report.url.lastPathComponent).path))
}

@MainActor @Test func vivoSavedCountsSurviveRestartWithoutFileDetails() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    let cases = [(UUID().uuidString, "cancelled", 1, "archive"), (UUID().uuidString, "failed", 2, "receipt")]
    for (id, state, saved, step) in cases {
        store.record(["event": "transfer", "id": id, "direction": "receive", "state": "transferring",
                      "completed": 4, "total": 4])
        store.record(["event": "diagnostic", "transfer_id": id, "detail": "lan_trace",
                      "lan_step": step, "lan_outcome": state])
        store.record(["event": "transfer", "id": id, "direction": "receive", "state": state,
                      "files": [["path": "/private/sensitive.txt", "sha256": "private-digest"]],
                      "detail": "private detail", "saved_count": 99])
        store.recordContext(id: id, direction: "receive", state: state, filenames: ["sensitive.txt"],
                            count: 2, allTypesKnown: false, brand: "vivo", kind: nil, apps: [], savedCount: saved)
    }
    // Both snapshots must stand on their own after the recent event ring rolls over.
    try Data("[]".utf8).write(to: folder.appendingPathComponent("recent.json"))
    let restored = DiagnosticsStore(folder: folder)
    for (id, state, saved, step) in cases {
        for feedback in [false, true] {
            let result = try restored.makeReport(transfer: id, appVersion: "test", feedback: feedback)
            let report = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(result.text.utf8))
            #expect(report.context?.fileCount == 2)
            #expect(report.context?.savedCount == saved)
            #expect(report.events.last?.state == state)
            #expect(!result.text.contains("sensitive") && !result.text.contains("private") && !result.text.contains("sha256"))
            if feedback {
                let outcome = try #require(report.outcomes?.first)
                #expect(outcome.savedCount == saved && outcome.fileCount == 2)
                #expect(outcome.result == state && outcome.lastStep == step && outcome.lastOutcome == state)
            }
        }
    }
}

@MainActor @Test func savedCountsRequireAValidVivoReceiveStop() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    for (state, direction, brand, total, saved) in [
        ("cancelled", "receive", "vivo", 2, 0), ("cancelled", "receive", "vivo", 2, 3),
        ("failed", "receive", "vivo", 10_001, 1), ("failed", "receive", "vivo", 0, 1),
        ("failed", "send", "vivo", 2, 2), ("cancelled", "receive", "Xiaomi", 2, 1),
        ("complete", "receive", "vivo", 2, 2), ("declined", "receive", "vivo", 2, 1)
    ] {
        let id = UUID().uuidString
        store.record(["event": "transfer", "id": id, "direction": direction, "state": state, "saved_count": 1])
        store.recordContext(id: id, direction: direction, state: state, filenames: [], count: total,
                            allTypesKnown: false, brand: brand, kind: nil, apps: [], savedCount: saved)
        let report = try store.makeReport(transfer: id, appVersion: "test", feedback: true)
        #expect(!report.text.contains("savedCount"))
    }
    let files = try FileManager.default.contentsOfDirectory(atPath: folder.path)
    #expect(!files.contains { $0.hasPrefix("cancelled-") })
}
