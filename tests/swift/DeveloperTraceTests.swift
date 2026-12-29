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
