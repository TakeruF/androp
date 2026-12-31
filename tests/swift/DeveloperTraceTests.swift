// SPDX-License-Identifier: GPL-3.0-only
import Foundation
import Testing
@testable import anDropIdentity

@MainActor
struct DeveloperTraceTests {
    @Test func localDetailsNeverEnterReport() throws {
        let log = DeveloperTrace()
        let id = UUID()
        log.includeLocal = true
        log.start()
        let session = try #require(log.session)
        log.radio(.advertising, name: "private-host")
        log.gatt(.writeReceived, "9896", id, data: Data(#"{"pv":4,"secret":"private-payload"}"#.utf8))
        log.receivedName("private-name", from: id)
        log.consume(["session": session, "action": "advertisement", "peer": 2, "flags": 11,
                     "local_name": "private-label", "local_uuid": id.uuidString, "keys": ["state","private-key"],
                     "brand": "private-brand", "uuid": "private-service", "control": "private-control"])
        log.engine(["event":"diagnostic","detail":"receive_failed","phase":"connect","error_type":"private-error"])
        log.stop()
        let local = log.entries.compactMap(\.local).joined()
        #expect(local.contains("private-name"))
        #expect(local.contains("private-label"))
        #expect(local.contains(id.uuidString))
        #expect(!log.report.contains("private"))
        #expect(!log.report.contains(id.uuidString))
        #expect(!log.report.contains(session))
        #expect(log.report.contains("0x0B"))
        #expect(log.report.contains("receive_failed  connect"))
        #expect(log.report.contains("pv"))
    }

    @Test func boundedOptInAndNoStaleEvents() throws {
        let log = DeveloperTrace()
        log.radio(.advertising)
        #expect(log.entries.isEmpty)
        log.start()
        let old = try #require(log.session)
        log.start()
        log.consume(["session":old,"action":"scanning"])
        #expect(log.entries.count == 1)
        for _ in 0..<550 { log.radio(.advertising, name:"private") }
        #expect(log.entries.count == 500)
        #expect(log.entries.allSatisfy { $0.local == nil })
        log.stop()
        log.clear()
        log.gatt(.subscribe, "9895", UUID())
        #expect(log.entries.isEmpty)
    }

    @Test func vivoDiscoveryAndStagesAreCorrelatedAndRedacted() throws {
        let log = DeveloperTrace()
        let id = String(repeating: "a", count: 32)
        let peer = Peer(id: "vivo:" + String(repeating: "c", count: 32), name: "private", brand: "vivo", kind: .phone)
        log.includeLocal = true
        log.start()
        log.vivo(.picker)
        log.discovered([peer])
        log.sending(to: peer, id: id)
        log.engine(["event":"diagnostic", "transfer_id":id, "direction":"send", "phase":"vivo_auth",
                    "detail":"vivo_failed", "address":"192.168.1.5", "token":"private"])
        log.engine(["event":"diagnostic", "phase":"discovery", "detail":"lan_vivo_mobile_share_only"])
        log.engine(["event":"diagnostic", "phase":"discovery", "detail":"lan_vivo_compat_id"])
        log.engine(["event":"diagnostic", "phase":"discovery", "detail":"lan_vivo_candidates_1"])
        log.engine(["event":"diagnostic", "phase":"discovery", "detail":"lan_vivo_ui_1"])
        log.engine(["event":"diagnostic", "phase":"discovery", "detail":"lan_vivo_drop_private"])
        log.engine(["event":"diagnostic", "phase":"vivo_private", "detail":"vivo_native_private"])
        #expect(log.lastVivoStage?.phase == "vivo_auth")
        #expect(log.report.contains("vivo LAN  picker"))
        #expect(log.report.contains("DISCOVERY  vivo PC Suite  phone"))
        #expect(log.report.contains("T1  send  vivo PC Suite"))
        #expect(log.report.contains("T1  diagnostic  send  vivo_failed  vivo_auth"))
        #expect(log.report.contains("lan_vivo_mobile_share_only"))
        #expect(log.report.contains("lan_vivo_compat_id"))
        #expect(log.report.contains("lan_vivo_candidates_1"))
        #expect(log.report.contains("lan_vivo_ui_1"))
        for secret in [id, peer.id, "private", "192.168.1.5", "BLE"] {
            #expect(!log.report.contains(secret))
        }
        log.clear()
        #expect(log.lastVivoStage == nil)
    }

    @Test func huaweiDiscoveryReportsOnlyKnownCodesAndReasons() throws {
        let log = DeveloperTrace()
        log.start()
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: folder) }
        let store = DiagnosticsStore(folder: folder)
        let device = UUID().uuidString.lowercased()
        func send(_ detail: String, _ phase: String) {
            let event = ["event": "diagnostic", "detail": detail, "phase": phase,
                         "id": device, "transfer_id": device, "summary": "private", "host": "192.168.1.7"]
            store.record(event)
            log.engine(event)
        }
        for code in DiagnosticsStore.huaweiDiscoveryCodes {
            send(code, "discovery")
            #expect(log.report.contains("ENGINE  diagnostic  \(code)  discovery"))
        }
        for reason in DiagnosticsStore.huaweiDiscoveryReasons {
            send("huawei_discovery_reason", reason)
            #expect(log.report.contains("ENGINE  diagnostic  huawei_discovery_reason  \(reason)"))
        }
        send("huawei_query_only", "discovery_port_zero")
        send("huawei_discovery_reason", "discovery_private")
        let report = try DiagnosticsStore(folder: folder).makeReport(transfer: nil, appVersion: "test")
        let observations = report.report.events.filter { $0.phase == "discovery" }
        let reasons = report.report.events.filter { $0.code == "huawei_discovery_reason" }
        #expect(report.report.events.count == 20)
        #expect(Set(observations.compactMap(\.code)) == DiagnosticsStore.huaweiDiscoveryCodes)
        #expect(Set(reasons.compactMap(\.phase)) == DiagnosticsStore.huaweiDiscoveryReasons)
        for secret in [device, "private", "192.168.1.7"] {
            #expect(!report.text.contains(secret))
            #expect(!log.report.contains(secret))
        }
    }

    @Test func vivoCapabilityDiagnosticsPreserveTheSpecificFailureOnly() throws {
        let log = DeveloperTrace()
        log.start()
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: folder) }
        let store = DiagnosticsStore(folder: folder)
        let transfer = UUID().uuidString.lowercased()
        let device = UUID().uuidString.lowercased()
        func send(_ code: String, phase: String = "vivo_capability") {
            let event = ["event": "diagnostic", "detail": code, "phase": phase, "direction": "send",
                         "transfer_id": transfer, "id": device, "version": "private", "payload": "192.168.1.7"]
            store.record(event)
            log.engine(event)
        }
        send("vivo_failed", phase: "vivo_auth")
        for code in DiagnosticsStore.vivoCapabilityCodes {
            send(code)
            #expect(log.report.contains("T1  diagnostic  send  \(code)  vivo_capability"))
        }
        send("vivo_cap_version_text")
        send("vivo_cap_srp_missing")
        send("vivo_cap_private")
        send("vivo_cap_srp_type", phase: "vivo_auth")
        #expect(log.lastVivoStage?.code == "vivo_cap_srp_missing")
        let report = try DiagnosticsStore(folder: folder).makeReport(transfer: transfer, appVersion: "test")
        let codes = report.report.events.filter { $0.phase == "vivo_capability" }.compactMap(\.code)
        #expect(Set(codes) == DiagnosticsStore.vivoCapabilityCodes)
        #expect(codes.count == 12)
        #expect(report.report.events.last?.code == "vivo_cap_srp_missing")
        #expect(!log.report.contains(transfer))
        for secret in [device, "private", "192.168.1.7"] {
            #expect(!report.text.contains(secret))
            #expect(!log.report.contains(secret))
        }
    }

    @Test func transfersKeepTheirNumberWithoutExposingTheirID() {
        let log = DeveloperTrace()
        let id = UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
        log.start()
        let peer = Peer(id:"huawei:private", name:"private", brand:"Huawei", kind:.phone)
        log.discovered([peer])
        log.sending(to:peer, id:id)
        for _ in 0..<5 { log.engine(["event":"transfer","id":id,"direction":"send","state":"connecting"]) }
        #expect(log.report.contains("T1  send  Huawei LAN"))
        #expect(log.report.contains("T1  transfer  send  connecting"))
        #expect(log.entries.count == 4)
        #expect(!log.report.contains(id))
        #expect(!log.report.contains("private"))
    }
}
