// SPDX-License-Identifier: GPL-3.0-only
import Foundation
import Testing
@testable import anDropIdentity

@MainActor
private func feedback(_ store: DiagnosticsStore, _ id: String? = nil) throws -> DiagnosticsStore.Report {
    let export = try store.makeReport(transfer: id, appVersion: "beta", feedback: true)
    #expect(!export.text.contains("private"))
    #expect(DiagnosticsStore.matchesPreview(export.url, text: export.text))
    return try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(export.text.utf8))
}

private let beforeLogicalSync = [
    "lan_lyra_before_logical_sync_service_request", "lan_lyra_before_logical_sync_service_response",
    "lan_lyra_before_logical_sync_ack", "lan_lyra_before_logical_sync_close",
    "lan_lyra_before_logical_sync_auth"
]

private let lyraQUCodes = [
    "lan_lyra_qu_sent", "lan_lyra_qu_reply", "lan_lyra_qu_candidate", "lan_lyra_qu_unavailable"
]

@MainActor @Test func lyraBetaFeedbackKeepsDiscoverySeparateFromTheReceivingTransfer() throws {
    let discovery = [
        "lan_lyra_txt_lyra", "lan_lyra_txt_mi", "lan_lyra_medium_missing", "lan_lyra_medium_other",
        "lan_lyra_medium_duplicate", "lan_lyra_port_missing", "lan_lyra_port_invalid",
        "lan_lyra_share_128_port_missing", "lan_lyra_share_256_port_missing", "lan_lyra_share_256_port_valid",
        "lan_lyra_legacy_share_hint",
        "lan_lyra_source_port_other", "lan_lyra_ambiguous", "lan_lyra_route_rejected",
        "lan_lyra_type_excluded", "lan_lyra_search_retry"
    ] + lyraQUCodes
    let negotiation = [
        "lan_lyra_dest_apple", "lan_lyra_dest_android", "lan_lyra_dest_networking",
        "lan_lyra_dest_other", "lan_lyra_dest_missing",
        "lan_lyra_trust_mismatch", "lan_lyra_frame_mismatch", "lan_lyra_slot_mismatch",
        "lan_lyra_service_mismatch", "lan_lyra_negotiation_invalid"
    ] + beforeLogicalSync
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    let id = UUID().uuidString.lowercased()
    let endpoint = UUID().uuidString.lowercased()
    for code in discovery + negotiation {
        store.record(["event": "diagnostic", "detail": code, "phase": "verifying",
                      "transfer_id": id.replacingOccurrences(of: "-", with: ""), "id": endpoint,
                      "name": "private", "address": "192.0.2.13", "destination": "private",
                      "port": 54321, "source_port": 5353, "instance": "private.local", "txt": "private",
                      "payload": "private", "service": "00150323", "error_type": "private", "errno": 61])
        store.record(["event": "diagnostic", "detail": code + "_private", "transfer_id": id])
    }
    for unknown in ["lan_lyra_share_256_port_54321", "lan_lyra_share_512_port_valid",
                    "lan_lyra_share_128_port_valid", "lan_lyra_ipv6_share_256_port_missing",
                    "lan_lyra_legacy_share_hint_1", "lan_lyra_ipv6_legacy_share_hint",
                    "lan_lyra_qu_unknown", "lan_lyra_qu_reply_5353", "lan_lyra_ipv6_qu_reply"] {
        store.record(["event": "diagnostic", "detail": unknown, "transfer_id": id])
    }
    let recent = folder.appendingPathComponent("recent.json")
    #if XIAOMI_BETA
    let data = try Data(contentsOf: recent)
    let logs = try #require(JSONSerialization.jsonObject(with: data) as? [[String: Any]])
    #expect(logs.compactMap { $0["code"] as? String } == discovery + negotiation)
    let allowed: Set<String> = ["time", "event", "code", "phase", "run", "offsetMs"]
    for item in logs.prefix(discovery.count) {
        #expect(Set(item.keys) == allowed)
        #expect(item["phase"] as? String == "discovery")
    }
    for item in logs.dropFirst(discovery.count) {
        #expect(Set(item.keys) == allowed.union(["transfer", "direction", "elapsedMs"]))
    }
    let text = String(decoding: data, as: UTF8.self)
    #expect(!text.contains("private") && !text.contains(endpoint) && !text.contains("192.0.2.13"))
    #expect(!text.contains("00150323"))
    store.record(["event": "transfer", "id": id, "direction": "receive", "state": "failed"])
    store.recordContext(id: id, direction: "receive", state: "failed", filenames: [], count: 0,
                        allTypesKnown: false, brand: "Xiaomi", kind: "phone", apps: [])
    let restored = DiagnosticsStore(folder: folder)
    let general = try feedback(restored)
    #expect(general.events.compactMap(\.code) == discovery + negotiation)
    let pinned = try feedback(restored, id)
    #expect(pinned.surroundings?.compactMap(\.code) == discovery)
    #expect(pinned.surroundings?.allSatisfy { $0.transfer == nil && $0.phase == "discovery" } == true)
    #expect(pinned.events.compactMap(\.code) == negotiation)
    #expect(try !String(decoding: JSONEncoder().encode(pinned), as: UTF8.self).contains("00150323"))
    #expect(pinned.events.allSatisfy { $0.transfer == id && $0.direction == "receive" })
    #expect(pinned.events.dropLast().allSatisfy { $0.phase == "verifying" })
    #expect(general.events.allSatisfy { $0.errno == nil && $0.errorType == nil })
    #expect(try !String(decoding: JSONEncoder().encode(general), as: UTF8.self).contains(endpoint))
    #else
    #expect(store.events.isEmpty)
    #expect(!FileManager.default.fileExists(atPath: recent.path))
    #expect(try feedback(store).events.isEmpty)
    #endif
}

@MainActor @Test func lyraQUFeedbackStaysInSendSurroundings() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    let id = UUID().uuidString.lowercased()
    for code in lyraQUCodes {
        store.record(["event": "diagnostic", "detail": code, "direction": "send", "transfer_id": id,
                      "query_id": 12345, "interface": "private", "address": "private"], uptime: 1)
    }
    store.record(["event": "transfer", "id": id, "direction": "send", "state": "preparing"], uptime: 121)
    let report = try feedback(store, id)
    #expect(report.events.map(\.state) == ["preparing"] && report.outcomes == nil)
    let nearby = report.surroundings ?? []
    #if XIAOMI_BETA
    #expect(nearby.map(\.code) == lyraQUCodes)
    #expect(nearby.allSatisfy { $0.phase == "discovery" && $0.transfer == nil && $0.direction == nil })
    #else
    #expect(nearby.isEmpty)
    #endif
}

@MainActor @Test func lyraLegacyShareHintAloneIsOnlyADiscoveryEvent() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    let code = "lan_lyra_legacy_share_hint"
    store.record(["event": "diagnostic", "detail": code, "phase": "discovery",
                  "apps": [1, 16381], "appsData": "private", "txt": "private._mi-connect._udp.local",
                  "address": "192.0.2.13", "port": 54321], uptime: 1)
    let restored = DiagnosticsStore(folder: folder)
    let log = try restored.makeReport(transfer: nil, appVersion: "beta")
    let report = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(log.text.utf8))
    #expect(!log.text.contains("private") && !log.text.contains("192.0.2.13"))
    let general = try feedback(restored)
    #expect(general.events == report.events)
    #expect(general.outcomes == nil && general.recentTransfer == nil && general.context == nil)
    #if XIAOMI_BETA
    let event = try #require(report.events.first)
    let expected = DiagnosticsStore.Event(time: event.time, event: "diagnostic", code: code,
                                          phase: "discovery", run: 1, offsetMs: 0)
    #expect(report.events == [expected])
    #expect(restored.reportTarget(selected: nil, lastFailure: UUID().uuidString) == nil)
    #else
    #expect(report.events.isEmpty)
    #endif
}

#if XIAOMI_BETA
@MainActor @Test func lyraLegacyShareHintRespectsPreTransferLimits() throws {
    let code = "lan_lyra_legacy_share_hint"
    for (laterScans, age, retained) in [(31, 120.0, true), (32, 120.0, false), (0, 120.001, false)] {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: folder) }
        let store = DiagnosticsStore(folder: folder)
        store.record(["event": "diagnostic", "detail": code], uptime: 1)
        for _ in 0..<laterScans {
            store.record(["event": "diagnostic", "detail": "lan_lyra_search"], uptime: 2)
        }
        let id = UUID().uuidString.lowercased()
        store.record(["event": "transfer", "id": id, "direction": "send", "state": "preparing"], uptime: 1 + age)
        let pinned = try feedback(store, id)
        let nearby = pinned.surroundings?.compactMap(\.code) ?? []
        #expect(nearby.contains(code) == retained)
        #expect(nearby.count == laterScans + (retained ? 1 : 0))
        #expect(pinned.events.map(\.state) == ["preparing"] && pinned.outcomes == nil)
    }
}
#endif

@MainActor @Test(arguments: ["lan_lyra_dest_apple", "lan_lyra_dest_networking"] + beforeLogicalSync)
func lyraNegotiationRequiresAnExplicitLocalTransferID(code: String) {
    let endpoint = UUID().uuidString
    let base = ["event": "diagnostic", "detail": code, "id": endpoint]
    let id = UUID().uuidString
    let event = DiagnosticsStore.sanitized(base.merging(["transfer_id": id]) { _, new in new })
    #if XIAOMI_BETA
    #expect(event?.code == code && event?.transfer == id.lowercased() && event?.direction == "receive")
    #else
    #expect(event?.code == nil)
    #endif
    for fields in [[:], ["transfer_id": "private"], ["transfer_id": endpoint, "direction": "send"]] {
        #expect(DiagnosticsStore.sanitized(base.merging(fields) { _, new in new })?.code == nil)
    }
}

@MainActor @Test func lyraNegotiationRejectsUnlistedCodes() {
    let endpoint = UUID().uuidString
    for code in ["lan_lyra_dest_unknown", "lan_lyra_ipv6_txt_mi", "lan_lyra_port_12345",
                 "00150323", "lan_lyra_dest_00150323", "lan_lyra_dest_networking_00150323",
                 "lan_lyra_slot_mismatch_private", "lan_lyra_before_logical_sync_1",
                 "lan_lyra_before_logical_sync_service_request_888"] {
        #expect(DiagnosticsStore.sanitized(["event": "diagnostic", "detail": code, "transfer_id": endpoint])?.code == nil)
    }
}

@MainActor @Test func vivoAppleAdvertisementOnlyRecordsFixedSwitchLabels() throws {
    for code in ["ble_vivo_apple_on", "ble_vivo_apple_off"] {
        let event = try #require(DiagnosticsStore.sanitized(["event": "diagnostic", "detail": code,
            "phase": "discovery", "name": "private", "address": "private", "payload": "private"]))
        let text = try String(decoding: JSONEncoder().encode(event), as: UTF8.self)
        #expect(text.contains(code))
        #expect(!text.contains("private"))
    }
    let unknown = DiagnosticsStore.sanitized(["event": "diagnostic", "detail": "ble_vivo_apple_private"])
    #expect(unknown?.code == nil)
    #expect(try !String(decoding: JSONEncoder().encode(unknown), as: UTF8.self).contains("private"))
}

@MainActor @Test func bleStructureKeepsOrderWithoutPreservingValues() throws {
    let shape: [String: Any] = [
        "source": "fe35", "kind": "advb", "length": 7, "headerBytes": 1, "layout": "complete",
        "fields": [["tag": 7, "bytes": 3, "raw": "private"], ["tag": 3, "bytes": 1]]
    ]
    func parse(_ overrides: [String: Any]) -> DiagnosticsStore.Event? {
        DiagnosticsStore.sanitized(["event": "diagnostic", "detail": "ble_nearby_shape",
            "transfer_id": UUID().uuidString, "name": "private", "ble_shape": shape.merging(overrides) { _, b in b }])
    }
    let event = try #require(parse([:]))
    #expect(event.bleShape?.fields.map(\.tag) == [7, 3])
    #expect(event.transfer == nil)
    #expect(try !String(decoding: JSONEncoder().encode(event), as: UTF8.self).contains("private"))
    for malformed: [String: Any] in [
        ["kind": "private"], ["layout": "private"], ["source": "private"], ["length": 6],
        ["length": 7.0], ["headerBytes": true], ["fields": [["tag": false, "bytes": 5]]],
        ["fields": [["tag": 8, "bytes": 5]]], ["fields": [["tag": 0, "bytes": 5]]],
        ["fields": [["tag": 2, "bytes": 3], ["tag": 2, "bytes": 1]]],
        ["length": 32], ["kind": "adva", "headerBytes": 9],
    ] {
        #expect(parse(malformed) == nil)
    }
    let repeated = [["tag": 2, "bytes": 3], ["tag": 2, "bytes": 1]]
    #expect(parse(["layout": "invalid", "fields": repeated])?.bleShape?.fields.map(\.tag) == [2, 2])
    #expect(parse(["layout": "truncated", "length": 10])?.bleShape?.fields.count == 2)
    #expect(DiagnosticsStore.bleShape(["kind": "other", "source": "027d", "length": 9,
        "layout": "opaque", "fields": []])?.layout == "opaque")
    #expect(DiagnosticsStore.bleShape(["kind": "hash16", "source": "027d", "length": 22,
        "layout": "complete", "fields": []]) == nil)
}

@MainActor @Test func coapLogsOnlyRecognizedDiscoveryStructure() throws {
    let options = [["tag": 3, "bytes": 11], ["tag": 11, "bytes": 15], ["tag": 42, "bytes": 0]]
    let fields = ["mode", "other", "wlanIp", "other"]
    let shape: [String: Any] = ["options": options, "payloadBytes": 72, "fields": fields,
                               "address": "private", "payload": "private"]
    let event = try #require(DiagnosticsStore.sanitized(["event": "diagnostic", "detail": "huawei_discovery_shape",
        "id": UUID().uuidString, "coap_shape": shape]))
    #expect(event.transfer == nil && event.coapShape?.fields == fields)
    #expect(event.coapShape?.options.map(\.tag) == [3, 11, 42])
    #expect(try !String(decoding: JSONEncoder().encode(event), as: UTF8.self).contains("private"))
    for invalid: [String: Any] in [
        ["options": Array(options.reversed())], ["fields": ["private"]], ["payloadBytes": true],
        ["options": [options[0]]], ["options": [options[1], options[1]]],
        ["options": options + [["tag": 65536, "bytes": 0]]],
        ["payloadBytes": 8192], ["fields": Array(repeating: "other", count: 25)]
    ] {
        #expect(DiagnosticsStore.coapShape(shape.merging(invalid) { _, b in b }) == nil)
    }
}

@MainActor @Test func pinnedFeedbackSeparatesSurroundingSignalsAndOtherTransfersAcrossLaunches() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let old = DiagnosticsStore(folder: folder)
    old.observeContact("ble_service_failed", uptime: 2)
    let store = DiagnosticsStore(folder: folder)
    let id = UUID().uuidString.lowercased()
    let foreign = UUID().uuidString.lowercased()
    let host = DiagnosticsStore.HostState(bluetooth: .on, wifi: .on, receiverConflict: false,
        destinationReady: true, engineReady: true, receiveEnabled: true, asleep: false, advertising: true)
    store.observeHost(host, uptime: 12)
    store.observeHost(host, uptime: 13)
    store.observeContact("ble_invalid_fragment", uptime: 14)
    store.observeContact("ble_read", uptime: 135)
    store.observeContact("ble_read", uptime: 135.3)
    store.record(["event": "diagnostic", "detail": "trial_disconnected"], uptime: 135.4)
    store.record(["event": "transfer", "state": "request", "id": id], uptime: 136)
    store.record(["event": "transfer", "state": "connecting", "id": foreign], uptime: 136.01)
    store.record(["event": "diagnostic", "detail": "huawei_transport_failed", "phase": "transport_bind",
                  "errno": EADDRINUSE, "host": "private"], uptime: 136.1)
    store.record(["event": "diagnostic", "detail": "lan_trace", "transfer_id": id,
                  "lan_step": "websocket", "lan_outcome": "timeout", "failure_kind": "timeout"], uptime: 136.2)
    store.record(["event": "transfer", "state": "failed", "id": id], uptime: 136.3)
    store.recordContext(id: id, direction: "receive", state: "failed", filenames: ["private.apk"],
                        count: 1, allTypesKnown: true, brand: "Huawei", kind: "phone", apps: [])
    store.observeContact("ble_write", uptime: 137)
    let restored = DiagnosticsStore(folder: folder)
    let pinned = try feedback(restored, id)
    #expect(pinned.formatVersion == 3 && pinned.currentHostState == nil)
    #expect(pinned.events.allSatisfy { $0.transfer == id && $0.run == 2 })
    #expect(pinned.events.first?.hostState == host)
    #expect(pinned.surroundings?.compactMap(\.code) == ["ble_read", "huawei_transport_failed"])
    #expect(pinned.surroundings?.map(\.offsetMs) == [123000, 124100])
    #expect(pinned.surroundings?.last?.failureKind == .portInUse)
    #expect(pinned.events.map(\.offsetMs) == [124000, 124200, 124300])
    #expect(pinned.outcomes?.first?.failureKind == .timeout && pinned.comparison == nil)
    #expect(try !restored.makeReport(transfer: id, appVersion: "beta", feedback: true).text.contains(foreign))
    let general = try feedback(store)
    #expect(general.currentHostState == host)
    #expect(general.events.filter { $0.code == "host_state" }.count == 1)
    #expect(general.events.filter { $0.code == "ble_read" }.count == 1)
}

@MainActor @Test func comparableResultsShowFirstDifferentStepButDoNotMergePeers() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    func finish(_ state: String, _ direction: String = "send", _ brand: String = "OPPO",
                _ ext: String = "pdf", partial: Bool = false) -> String {
        let id = UUID().uuidString.lowercased()
        store.record(["event": "transfer", "state": "connecting", "id": id, "direction": direction])
        store.record(["event": "diagnostic", "detail": "lan_trace", "transfer_id": id,
                      "lan_step": "ble_connect", "lan_outcome": "ok"])
        store.record(["event": "diagnostic", "detail": "lan_trace", "transfer_id": id,
                      "lan_step": "websocket", "lan_outcome": "failed", "failure_kind": "refused"])
        if state == "complete" {
            store.record(["event": "diagnostic", "detail": "lan_trace", "transfer_id": id,
                          "lan_step": "websocket", "lan_outcome": "ok"])
            store.record(["event": "transfer", "id": id, "state": "transferring", "total": 100, "completed": 35])
        }
        store.record(["event": "transfer", "id": id, "state": state, "direction": direction])
        store.recordContext(id: id, direction: direction, state: state, filenames: ["private." + ext],
                            count: 1, allTypesKnown: !partial, brand: brand, kind: "phone", apps: [])
        return id
    }
    let success = finish("complete")
    _ = finish("failed", "receive")
    _ = finish("failed", "send", "Huawei")
    _ = finish("failed", "send", "OPPO", "zip")
    _ = finish("failed", partial: true)
    #expect(try feedback(store).comparison == nil)
    let failure = finish("failed")
    let report = try feedback(DiagnosticsStore(folder: folder))
    let pair = try #require(report.comparison)
    #expect(pair.failure == failure && pair.success == success && pair.commonStages == 3)
    #expect(pair.nextOnSuccess == "transferring" && pair.nextOnFailure == "failed")
    #expect(report.outcomes?.first?.progressPct == 100 && report.outcomes?.first?.failureKind == nil)
    #expect(report.outcomes?.last?.failureKind == .refused)
    let pinned = try feedback(store, failure)
    #expect(pinned.comparison == nil && pinned.outcomes?.map(\.transfer) == [failure])

    // The UDP task may finish after the terminal event. Its own failure
    // must not replace the transfer's last stage or failure classification.
    store.record(["event": "diagnostic", "transfer_id": success, "detail": "Bandwidth probes sent",
                  "phase": "bandwidth"])
    store.record(["event": "diagnostic", "transfer_id": failure, "detail": "lan_trace", "direction": "send",
                  "phase": "failed", "lan_step": "bandwidth", "lan_outcome": "failed", "failure_kind": "other"])
    for source in [store, DiagnosticsStore(folder: folder)] {
        let general = try feedback(source)
        #expect(general.outcomes == report.outcomes && general.comparison == pair)
        #expect(general.recentTransfer?.transfer == failure && general.events == store.events)
        let single = try feedback(source, failure)
        #expect(single.events == pinned.events && single.outcomes == pinned.outcomes)
        #expect(single.context?.transfer == failure && single.capturedHost == pinned.capturedHost)
    }

    // Reusing the ID in this launch must leave the previous probe behind too.
    store.record(["event": "transfer", "id": success, "direction": "send", "state": "preparing"])
    let restarted = try feedback(DiagnosticsStore(folder: folder), success)
    #expect(restarted.events.map(\.state) == ["preparing"])
    #expect(restarted.context == nil && restarted.outcomes == nil && restarted.capturedHost == nil)
    let ringOnly = folder.appendingPathComponent("ring")
    try FileManager.default.createDirectory(at: ringOnly, withIntermediateDirectories: true)
    try FileManager.default.copyItem(at: folder.appendingPathComponent("recent.json"),
                                     to: ringOnly.appendingPathComponent("recent.json"))
    let pruned = try feedback(DiagnosticsStore(folder: ringOnly), success)
    #expect(pruned.events == restarted.events && pruned.outcomes == nil)
}

@MainActor @Test(arguments: ["complete", "failed"])
func feedbackKeepsReceiveSnapshotThroughCleanup(result: String) throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    let id = UUID().uuidString.lowercased()
    for state in ["connecting", result] {
        store.record(["event": "transfer", "id": id, "direction": "receive", "state": state])
        store.recordContext(id: id, direction: "receive", state: state, filenames: ["private.jpg"], count: 1,
                            allTypesKnown: true, brand: "OPPO", kind: "phone", apps: [])
    }
    let original = try feedback(store, id)
    store.record(["event": "diagnostic", "transfer_id": id, "detail": "receive_udp_probe_result",
                  "phase": "bandwidth", "probe_result": "partial"])
    store.record(["event": "diagnostic", "transfer_id": id, "detail": "destination_access_failed"])
    store.recordDirectCleanup(id: id, code: "direct_restored")
    let restored = DiagnosticsStore(folder: folder)
    let pinned = try feedback(restored, id)
    #expect(pinned.events == original.events && pinned.outcomes == original.outcomes)
    #expect(pinned.context?.transfer == id && pinned.capturedHost == original.capturedHost)
    #expect(pinned.surroundings?.compactMap(\.code) == ["direct_restored"])
    let general = try feedback(restored)
    #expect(general.outcomes == original.outcomes && general.recentTransfer?.transfer == id)
    #expect(general.events == store.events)
}

@MainActor @Test func failureKindsAreFiniteAndFastCompletionHasSizeAndProgress() throws {
    for (number, kind): (Int32, DiagnosticsStore.FailureKind) in [
        (EACCES, .permission), (ECONNREFUSED, .refused), (ETIMEDOUT, .timeout),
        (EADDRINUSE, .portInUse), (EHOSTUNREACH, .unreachable), (ENETDOWN, .networkDown)] {
        #expect(DiagnosticsStore.FailureKind.transport(Int(number)) == kind)
    }
    for code in ["huawei_send_failed", "send_failed", "huawei_receive_failed", "receive_failed"] {
        let raw: [String: Any] = ["event": "diagnostic", "detail": code, "failure_kind": "private"]
        #expect(DiagnosticsStore.sanitized(raw)?.failureKind == nil)
        #expect(DiagnosticsStore.sanitized(raw.merging(["failure_kind": "permission"]) { _, b in b })?.failureKind == .permission)
    }
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    store.record(["event": "transfer", "id": UUID().uuidString, "state": "complete", "total": 13, "completed": 13])
    #expect(store.events.last?.progressPct == 100 && store.events.last?.sizeBand == "under_1_MiB")
}

@MainActor @Test func feedbackRestoresSendStopsWithoutSavingTheirContext() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    // A service rejection is a failure. A stop before or during approval is
    // recorded as peer_error, including indistinguishable control replies.
    let cases = [
        ("lyra_service", "peer_error", "failed"), ("approval", "declined", "declined"),
        ("lyra_express", "peer_error", "declined"), ("approval", "peer_error", "declined"),
        ("approval", "peer_error", "declined"), ("approval", "peer_error", "declined"),
        ("lyra_service", "failed", "failed"), ("lyra_service", "timeout", "failed"),
        ("approval", "cancelled", "cancelled")
    ]
    var ids: [String] = []
    var expectedFiles: Set<String> = ["recent.json"]
    for (step, outcome, result) in cases {
        let id = UUID().uuidString.lowercased()
        ids.append(id)
        let phase = step == "approval" ? "waiting" : "connecting"
        func state(_ state: String) {
            store.record(["event": "transfer", "id": id, "direction": "send", "state": state])
        }
        func trace(_ step: String, _ outcome: String, phase: String = "connecting") {
            var value = ["event": "diagnostic", "detail": "lan_trace", "direction": "send",
                         "transfer_id": id.replacingOccurrences(of: "-", with: ""),
                         "lan_step": step, "lan_outcome": outcome, "phase": phase]
            if outcome == "declined" { value["failure_kind"] = "peer_declined" }
            store.record(value)
        }
        state("preparing")
        trace("lyra_kcp", "start", phase: "preparing")
        state("connecting")
        for name in ["lyra_sync", "lyra_negotiate", "lyra_key_agree", "lyra_service",
                     "lyra_proxy", "lyra_channel", "lyra_express"] {
            trace(name, "start")
            if name == step { break }
        }
        if phase == "waiting" {
            trace("lyra_express", "ok")
            trace("file_offer", "start")
            store.record(["event": "diagnostic", "detail": "file_declaration", "transfer_id": id,
                          "direction": "send", "channel": "offer", "mime": "text/plain"])
            trace("file_offer", "ok")
            trace("approval", "start")
            state("waiting")
        }
        trace(step, outcome, phase: phase)
        store.record(["event": "diagnostic", "detail": "lan_lyra_advertising", "transfer_id": id])
        store.record(["event": "diagnostic", "detail": "trial_phone_declined", "transfer_id": id])
        if result == "failed" {
            expectedFiles.insert("failure-" + id + ".json")
            store.record(["event": "diagnostic", "detail": "send_failed", "transfer_id": id, "phase": phase])
        }
        state(result)
        store.recordContext(id: id, direction: "send", state: result, filenames: ["private.txt"], count: 1,
                            allTypesKnown: true, brand: "Xiaomi", kind: "phone",
                            apps: [.init(name: "private", bundleID: "private.app")])
    }
    let files = try FileManager.default.contentsOfDirectory(atPath: folder.path)
    #expect(Set(files) == expectedFiles)
    let recent = folder.appendingPathComponent("recent.json")
    let data = try Data(contentsOf: recent)
    let text = String(decoding: data, as: UTF8.self)
    #expect(!text.contains("private") && !text.contains("Xiaomi") && !text.contains("fileCount"))
    let live = try feedback(store)
    #expect(live.outcomes?.last?.brand == "Xiaomi" && live.outcomes?.last?.fileTypes == ["txt"])
    let restored = DiagnosticsStore(folder: folder)
    let report = try feedback(restored)
    #expect(live.outcomes?.map(\.transfer) == ids)
    #expect(report.events == live.events && report.comparison == nil && report.recentTransfer == nil)
    let outcomes = try #require(report.outcomes)
    try #require(outcomes.map(\.transfer) == ids)
    for (index, item) in outcomes.enumerated() {
        let (step, outcome, result) = cases[index]
        let single = try feedback(restored, ids[index])
        #expect(single.outcomes == [item] && single.comparison == nil)
        #expect(single.events == report.events.filter { $0.transfer == ids[index] })
        #expect(item.direction == "send" && item.result == result)
        #expect(item.lastStep == step && item.lastOutcome == outcome)
        let original = try #require(live.outcomes?[index])
        if result == "failed" {
            #expect(item == original && item.failureCode == "send_failed")
        } else {
            #expect(single.context == nil && single.surroundings == nil)
            #expect(item.brand == "unknown" && item.fileTypesScope == "not_available")
            #expect(item.fileTypes.isEmpty && item.fileCount == 0)
            #expect(item.stages == original.stages && item.elapsedMs == original.elapsedMs)
            #expect(item.failureKind == nil && item.failureCode == nil && item.failurePhase == nil)
        }
    }
    #expect(try Data(contentsOf: recent) == data)
}

@MainActor @Test func feedbackNeedsAnUnambiguousTraceAndTerminalInOneRun() throws {
    typealias Event = DiagnosticsStore.Event
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let id = UUID().uuidString.lowercased()
    let store = DiagnosticsStore(folder: folder)
    store.record(["event": "diagnostic", "transfer_id": id, "detail": "lan_trace", "direction": "send",
                  "phase": "connecting", "lan_step": "file_offer", "lan_outcome": "peer_error"], uptime: 2)
    store.record(["event": "transfer", "id": id, "direction": "send", "state": "declined"], uptime: 2.01)
    let trace = try #require(store.events.first)
    let end = try #require(store.events.last)
    let restored = try feedback(DiagnosticsStore(folder: folder), id)
    #expect(restored.outcomes?.first?.stages == ["file_offer", "declined"])
    func changed<T>(_ event: Event, _ field: WritableKeyPath<Event, T>, _ value: T) -> Event {
        var copy = event
        copy[keyPath: field] = value
        return copy
    }
    let invalid: [[Event]] = [
        [end], [trace], [end, trace], [trace, trace, end], [trace, end, end],
        [trace, end, trace, end], [trace, end, changed(end, \.state, "connecting")],
        [changed(trace, \.transfer, UUID().uuidString.lowercased()), end],
        [changed(trace, \.transfer, "bad"), changed(end, \.transfer, "bad")],
        [changed(end, \.transfer, id.replacingOccurrences(of: "-", with: "")), trace, end],
        [changed(trace, \.direction, "receive"), end], [trace, changed(end, \.direction, nil)],
        [changed(trace, \.direction, "receive"), changed(end, \.direction, "receive")],
        [changed(trace, \.direction, nil), end], [changed(trace, \.phase, "waiting"), end],
        [changed(trace, \.phase, nil), end], [changed(trace, \.attempt, 1), end],
        [changed(trace, \.run, nil), end], [trace, changed(end, \.run, 2)],
        [changed(trace, \.offsetMs, nil), end], [trace, changed(end, \.elapsedMs, nil)],
        [changed(trace, \.offsetMs, 11), end], [trace, changed(end, \.elapsedMs, 0)],
        [changed(trace, \.code, "lan_lyra_advertising"), end], [changed(trace, \.code, "trial_failed"), end],
        [changed(trace, \.lanStep, "lyra_service"), end], [changed(trace, \.lanStep, nil), end],
        [changed(trace, \.lanOutcome, "declined"), end], [changed(trace, \.lanOutcome, "ok"), end],
        [changed(trace, \.failureKind, .peerDeclined), end], [trace, changed(end, \.state, "cancelled")],
        [trace, changed(end, \.state, "failed")], [trace, changed(end, \.state, "complete")],
        [changed(trace, \.lanOutcome, "ok"), trace, end]
    ]
    for (i, records) in invalid.enumerated() {
        try JSONEncoder().encode(records).write(to: folder.appendingPathComponent("recent.json"))
        let report = try feedback(DiagnosticsStore(folder: folder))
        #expect(report.outcomes == nil && report.comparison == nil, "case \(i)")
    }
}

@MainActor @Test func feedbackDoesNotBorrowAnOlderSnapshotForAReusedID() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let old = DiagnosticsStore(folder: folder)
    let reused = UUID().uuidString.lowercased(), other = UUID().uuidString.lowercased()
    for (id, state) in [(reused, "complete"), (other, "failed")] {
        old.record(["event": "transfer", "id": id, "direction": "send", "state": state])
        old.recordContext(id: id, direction: "send", state: state, filenames: ["private.pdf"], count: 1,
                          allTypesKnown: true, brand: "Xiaomi", kind: "phone", apps: [])
    }
    let next = DiagnosticsStore(folder: folder)
    #expect(try feedback(next).comparison?.success == reused)
    next.record(["event": "diagnostic", "detail": "lan_trace", "transfer_id": reused, "direction": "send",
                 "lan_step": "approval", "lan_outcome": "cancelled", "phase": "waiting"])
    next.record(["event": "transfer", "id": reused, "direction": "send", "state": "cancelled"])
    let restored = DiagnosticsStore(folder: folder)
    let general = try feedback(restored)
    #expect(general.outcomes?.map(\.transfer) == [other] && general.comparison == nil)
    #expect(general.recentTransfer == nil)
    let pinned = try feedback(restored, reused)
    #expect(pinned.outcomes == nil && pinned.comparison == nil)
    #expect(pinned.context == nil && pinned.capturedHost == nil)
    #expect(general.events.filter { $0.transfer == reused }.compactMap(\.state) == ["complete", "cancelled"])
    #expect(pinned.events == general.events.filter { $0.transfer == reused && $0.run == 2 })
    #expect(pinned.detailedLogAvailable && pinned.surroundings == nil)

    // Both snapshot files can outlive the conflicting events in the ring.
    restored.record(["event": "transfer", "id": reused, "direction": "send", "state": "failed"])
    restored.recordContext(id: reused, direction: "send", state: "failed", filenames: ["private.pdf"],
                           count: 1, allTypesKnown: true, brand: "Xiaomi", kind: "phone", apps: [])
    try JSONEncoder().encode(restored.events.suffix(1)).write(to: folder.appendingPathComponent("recent.json"))
    let conflict = try feedback(DiagnosticsStore(folder: folder), reused)
    #expect(conflict.context == nil && conflict.outcomes == nil)
    #expect(conflict.events.compactMap(\.state) == ["failed"])
    try JSONEncoder().encode([DiagnosticsStore.Event]()).write(to: folder.appendingPathComponent("recent.json"))
    let empty = try feedback(DiagnosticsStore(folder: folder), reused)
    #expect(empty.events.isEmpty && !empty.detailedLogAvailable && empty.outcomes == nil)
}

@MainActor @Test func recoveredStopsRespectBothFeedbackLimits() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    let ids = (0..<13).map { _ in UUID().uuidString.lowercased() }
    for id in ids {
        store.record(["event": "diagnostic", "detail": "lan_trace", "transfer_id": id, "direction": "send",
                      "lan_step": "approval", "lan_outcome": "declined", "phase": "waiting"])
        store.record(["event": "transfer", "id": id, "direction": "send", "state": "declined"])
    }
    let restored = DiagnosticsStore(folder: folder)
    #expect(try feedback(restored).outcomes?.map(\.transfer) == Array(ids.suffix(12)))
    let id = try #require(ids.last)
    func advertise() { store.record(["event": "diagnostic", "detail": "lan_lyra_advertising"]) }
    for _ in 0..<298 { advertise() }
    #expect(store.events.count == 300)
    #expect(try feedback(DiagnosticsStore(folder: folder), id).outcomes?.first?.lastOutcome == "declined")
    advertise()
    // Even if recordContext has not run, pending events cannot extend the ring.
    #expect(try feedback(store, id).outcomes == nil)
    let partial = try feedback(DiagnosticsStore(folder: folder), id)
    #expect(partial.events.map(\.state) == ["declined"] && partial.outcomes == nil)
    advertise()
    let expired = try feedback(DiagnosticsStore(folder: folder), id)
    #expect(expired.events.isEmpty && !expired.detailedLogAvailable && expired.outcomes == nil)
}

@MainActor @Test func repeatedTerminalUpdateKeepsHuaweiFailureAndDiscovery() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    let id = UUID().uuidString.lowercased()
    let peer = UUID().uuidString
    func transfer(_ state: String) {
        store.record(["event": "transfer", "id": id, "direction": "send", "state": state])
        store.recordContext(id: id, direction: "send", state: state, filenames: ["private.pdf"],
                            count: 1, allTypesKnown: true, brand: "Huawei", kind: "phone", apps: [])
    }

    store.record(["event": "diagnostic", "detail": "huawei_summary_no_port", "id": peer, "name": "private"])
    transfer("preparing")
    store.record(["event": "diagnostic", "detail": "huawei_send_legacy_other",
                  "direction": "send", "transfer_id": id])
    store.record(["event": "diagnostic", "detail": "huawei_send_failed", "transfer_id": id,
                  "phase": "huawei_offer", "failure_kind": "timeout"])
    transfer("failed")
    let original = try feedback(store, id)
    let failure = try #require(original.outcomes?.first)
    #expect(failure.failurePhase == "huawei_offer")

    store.record(["event": "diagnostic", "detail": "lan_honor_search"])
    // A picker retry can update the failed row's detail without starting a new transfer.
    transfer("failed")
    let restored = DiagnosticsStore(folder: folder)
    let pinned = try feedback(restored, id)
    #expect(pinned.events == original.events && pinned.outcomes == [failure])
    #expect(pinned.surroundings?.compactMap(\.code) == ["huawei_summary_no_port"])
    let general = try feedback(restored)
    #expect(general.outcomes == [failure])
    #expect(general.events.filter { $0.transfer == id }.compactMap(\.state) == ["preparing", "failed"])
    #expect(general.events.last?.code == "lan_honor_search")
    #expect(!String(decoding: try JSONEncoder().encode(general), as: UTF8.self).contains(peer))
}

@MainActor @Test(arguments: ["vivo_route", "send_idle", "advisory_udp"])
func feedbackPreservesTheSpecificFailureBeforeTheEngineSummary(sequence: String) throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    let id = UUID().uuidString.lowercased()
    let receive = sequence == "vivo_route"
    let direction = receive ? "receive" : "send"
    let phase = sequence == "send_idle" ? "confirming" : "connecting"
    func trace(_ step: String, _ outcome: String, _ kind: String?, phase: String?) {
        var event: [String: Any] = ["event": "diagnostic", "detail": "lan_trace", "transfer_id": id,
                                    "direction": direction, "lan_step": step, "lan_outcome": outcome]
        event["failure_kind"] = kind
        event["phase"] = phase
        store.record(event)
    }

    switch sequence {
    case "vivo_route":
        store.record(["event": "diagnostic", "detail": "vivo_native_connecting", "address": "192.0.2.2"])
        // check_route fails before the first transfer state. stop emits a
        // generic receive_failed after LANTrace suppresses a second trace.
        trace("local_route", "missing", "address_unavailable", phase: nil)
        store.record(["event": "diagnostic", "detail": "receive_failed", "transfer_id": id,
                      "phase": "connect", "failure_kind": "other", "error_type": "ConnectionError"])
    case "send_idle":
        store.record(["event": "transfer", "id": id, "direction": direction, "state": phase])
        trace("receipt", "timeout", "timeout", phase: phase)
        store.record(["event": "diagnostic", "detail": "send_idle_timeout", "transfer_id": id, "phase": phase])
        store.record(["event": "diagnostic", "detail": "send_failed", "transfer_id": id,
                      "phase": phase, "failure_kind": "timeout", "error_type": "TimeoutError"])
    default:
        store.record(["event": "transfer", "id": id, "direction": direction, "state": phase])
        trace("bandwidth", "failed", "permission", phase: phase)
        store.record(["event": "diagnostic", "detail": "send_failed", "transfer_id": id,
                      "phase": phase, "failure_kind": "other", "error_type": "ConnectionError"])
    }
    store.record(["event": "transfer", "id": id, "direction": direction, "state": "failed"])
    store.recordContext(id: id, direction: direction, state: "failed", filenames: ["private.pdf"],
                        count: 1, allTypesKnown: true, brand: receive ? "vivo" : "HONOR", kind: "phone", apps: [])

    let restored = DiagnosticsStore(folder: folder)
    let report = try feedback(restored, id)
    let outcome = try #require(report.outcomes?.first)
    #expect(try feedback(restored).outcomes == [outcome])
    switch sequence {
    case "vivo_route":
        #expect(outcome.lastStep == "local_route" && outcome.lastOutcome == "missing")
        #expect(outcome.failureCode == "lan_trace" && outcome.failurePhase == "local_route")
        #expect(outcome.failureKind == .addressUnavailable)
        #expect(report.surroundings?.compactMap(\.code) == ["vivo_native_connecting"])
    case "send_idle":
        #expect(outcome.failureCode == "send_idle_timeout" && outcome.failurePhase == phase)
        #expect(outcome.failureKind == .timeout)
    default:
        #expect(outcome.failureCode == "send_failed" && outcome.failureKind == .other)
    }
}

@MainActor @Test func repeatedVivoStopPreservesSavedCountAndIndependentSuccess() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    let id = UUID().uuidString.lowercased()
    let other = UUID().uuidString.lowercased()
    func update(_ key: String, _ direction: String, _ state: String, saved: Int? = nil) {
        store.record(["event": "transfer", "id": key, "direction": direction, "state": state])
        store.recordContext(id: key, direction: direction, state: state, filenames: ["private.pdf"],
                            count: 2, allTypesKnown: false, brand: "vivo", kind: "phone", apps: [], savedCount: saved)
    }
    update(id, "receive", "transferring")
    store.record(["event": "diagnostic", "detail": "receive_failed", "transfer_id": id,
                  "phase": "transferring", "failure_kind": "io"])
    update(id, "receive", "failed", saved: 1)
    // The UI may repeat the state with a detail update after the saved list was consumed.
    update(id, "receive", "failed")
    update(other, "send", "preparing")
    update(other, "send", "complete")
    let restored = DiagnosticsStore(folder: folder)
    let failed = try feedback(restored, id)
    #expect(failed.context?.savedCount == 1)
    #expect(failed.outcomes?.first?.failureKind == .io)
    #expect(failed.outcomes?.first?.savedCount == 1)
    let success = try feedback(restored, other)
    #expect(success.outcomes?.first?.result == "complete")
    #expect(success.outcomes?.first?.failureKind == nil)
    #expect(success.outcomes?.first?.savedCount == nil)
}

@MainActor @Test func reusedIDNewFailureRemainsVisibleWithoutOldOutcome() throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: folder) }
    let store = DiagnosticsStore(folder: folder)
    let id = UUID().uuidString.lowercased()
    func finish(_ kind: String) {
        store.record(["event": "diagnostic", "detail": "send_failed", "transfer_id": id,
                      "phase": "preparing", "failure_kind": kind])
        store.record(["event": "transfer", "id": id, "direction": "send", "state": "failed"])
        store.recordContext(id: id, direction: "send", state: "failed", filenames: ["private.pdf"],
                            count: 1, allTypesKnown: true, brand: "Huawei", kind: "phone", apps: [])
    }
    finish("timeout")
    // A preflight failure can be reported without a preceding progress state.
    finish("permission")
    let report = try feedback(DiagnosticsStore(folder: folder), id)
    #expect(report.events.contains { $0.code == "send_failed" && $0.failureKind == .permission })
    #expect(report.outcomes?.contains { $0.failureKind == .timeout } != true)
}
