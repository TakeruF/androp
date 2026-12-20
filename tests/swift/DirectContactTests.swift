// SPDX-License-Identifier: GPL-3.0-only
import Foundation
import Testing
@testable import anDropIdentity

struct DirectContactTests {
    let id = String(repeating: "a", count: 32)
    let status = Data(repeating: 7, count: 160)
    let peer = UUID()
    let other = UUID()
    let packet = Data(#"{"ssid":"a","psk":"b","mac":"c","key":"d","id":"e","port":4050}"#.utf8)

    @Test func advertisementMatchesOEMFixtures() {
        let name = DirectContact.advertisedName(id: "AB1234", name: "Studio")
        #expect(name == "anDrop--1234anDrop1234Studio")
        #expect(name.utf8.count == 28)
        #expect(DirectContact.advertisedName(id: "AB1234", name: "我的电脑").hasSuffix("我的"))
        #expect(DirectContact.advertisedName(id: "AB1234", name: "\n").hasSuffix("Mac"))
    }

    @Test func batchMustFollowReadAndStayOnOneCentral() {
        var c = DirectContact()
        c.install(token: id, status: status)
        #expect(c.write([(peer, 0, packet)], now: 1) == nil)
        #expect(c.read(peer: peer, offset: 1, now: 1) == nil)
        #expect(c.read(peer: peer, offset: 0, now: 1) == status)
        #expect(c.read(peer: other, offset: 0, now: 2) == nil)
        #expect(c.read(peer: peer, offset: 140, now: 2) == status.suffix(20))
        #expect(c.read(peer: peer, offset: 161, now: 2) == nil)
        #expect(c.write([(peer, 0, packet.prefix(20)), (other, 20, packet.dropFirst(20))], now: 3) == nil)
        #expect(c.write([(peer, 0, packet.prefix(20)), (peer, 21, packet.dropFirst(20))], now: 3) == nil)
        #expect(c.write([(peer, 0, packet.prefix(20))], now: 3) == nil)
        #expect(c.write([(peer, 0, packet + Data(repeating: 32, count: 512))], now: 3) == nil)
        let offer = c.write([(peer, 0, packet.prefix(20)), (peer, 20, packet.dropFirst(20))], now: 3)
        #expect(offer?.token == id)
        #expect(offer?.data == packet)
        #expect(!c.ready)
        #expect(c.write([(peer, 0, packet)], now: 4) == nil)
    }

    @Test func expiryAndRevocation() {
        var c = DirectContact()
        c.install(token: "abcd", status: status)
        #expect(!c.ready)
        c.install(token: id, status: Data(repeating: 1, count: 513))
        #expect(!c.ready)
        c.install(token: id, status: status)
        #expect(c.read(peer: peer, offset: 0, now: 1) != nil)
        #expect(c.write([(peer, 0, packet)], now: 21) == nil)
        #expect(c.read(peer: other, offset: 0, now: 22) != nil)
        c.install(token: nil, status: nil)
        #expect(c.write([(other, 0, packet)], now: 22) == nil)
    }

    @MainActor @Test func diagnosticsKeepWiFiOutcomeWithCorrectTransfer() throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: folder) }
        let store = DiagnosticsStore(folder: folder)
        let success = UUID().uuidString.lowercased()
        let failed = UUID().uuidString.lowercased()
        store.record(["event": "diagnostic", "detail": "direct_write", "group": "PRIVATE", "secret": "PRIVATE"])
        for id in [success, failed] {
            for state in ["connecting", id == success ? "complete" : "failed"] {
                store.record(["event": "transfer", "direction": "receive", "state": state, "id": id])
                store.recordContext(id: id, direction: "receive", state: state, filenames: ["PRIVATE.pdf"],
                                    count: 1, allTypesKnown: true, brand: nil, kind: nil, apps: [])
            }
        }
        store.recordDirectCleanup(id: success, code: "direct_restored")
        store.recordDirectCleanup(id: failed, code: "direct_restore_failed")
        let restored = DiagnosticsStore(folder: folder)
        for id in [success, failed] {
            let report = try restored.makeReport(transfer: id, appVersion: "beta", feedback: true)
            let pinned = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(report.text.utf8))
            #expect(pinned.surroundings?.compactMap(\.code) == ["direct_write", id == success ? "direct_restored" : "direct_restore_failed"])
            #expect(!report.text.contains("PRIVATE"))
        }
    }
}
