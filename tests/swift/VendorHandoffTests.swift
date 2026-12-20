// SPDX-License-Identifier: GPL-3.0-only
import Foundation
import Testing
@testable import anDropIdentity

@MainActor
struct VendorHandoffTests {
    private let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    private let id = UUID().uuidString.lowercased()
    private let peer = UUID().uuidString.lowercased()

    private func cancelledReceive(saved: Int = 2, step: String = "receipt") -> DiagnosticsStore {
        let store = DiagnosticsStore(folder: folder)
        func transfer(_ state: String, saved: Int? = nil) {
            store.record(["event": "transfer", "id": id, "direction": "receive", "state": state])
            store.recordContext(id: id, direction: "receive", state: state, filenames: ["private.jpg", "private.pdf"],
                                count: 2, allTypesKnown: true, brand: "vivo", kind: nil, apps: [], savedCount: saved)
        }
        func trace(_ step: String, _ outcome: String, _ phase: String) {
            store.record(["event": "diagnostic", "transfer_id": id, "direction": "receive", "detail": "lan_trace",
                          "phase": phase, "lan_step": step, "lan_outcome": outcome])
        }
        for code in ["vivo_native_allowed", "vivo_native_waiting", "vivo_native_request_port", "vivo_native_connecting"] {
            store.record(["event": "diagnostic", "detail": code, "id": peer, "address": "192.0.2.7"])
        }
        transfer("verifying")
        trace("approval", "start", "verifying")
        transfer("request")
        trace("approval", "ok", "request")
        transfer("transferring")
        if step == "receipt" {
            trace("archive", "ok", "transferring")
            trace("receipt", "start", "transferring")
        }
        // vivo_receive._receipt commits the interruption before writing its ACK.
        trace(step, "cancelled", "transferring")
        transfer("cancelled", saved: saved)
        return store
    }

    private func reply(_ outcome: String) -> [String: Any] {
        ["event": "diagnostic", "transfer_id": id, "direction": "receive", "detail": "lan_trace",
         "phase": "cancelled", "lan_step": "receipt", "lan_outcome": outcome,
         "message": "private message", "token": "private token", "device_identifier": peer, "address": "192.0.2.7"]
    }

    private func report(_ store: DiagnosticsStore, selected: String?) throws -> DiagnosticsStore.Report {
        let export = try store.makeReport(transfer: selected, appVersion: "test", feedback: true)
        let data = try Data(contentsOf: export.url)
        #expect(data == Data(export.text.utf8))
        #expect(!export.text.contains("private") && !export.text.contains(peer) && !export.text.contains("192.0.2.7"))
        return try JSONDecoder().decode(DiagnosticsStore.Report.self, from: data)
    }

    private func declinedReceive() -> DiagnosticsStore {
        let store = DiagnosticsStore(folder: folder)
        func transfer(_ state: String) {
            let files = state == "verifying" ? [] : ["private.txt"]
            store.record(["event": "transfer", "id": id, "direction": "receive", "state": state])
            store.recordContext(id: id, direction: "receive", state: state, filenames: files, count: 1,
                                allTypesKnown: !files.isEmpty, brand: "vivo", kind: nil, apps: [])
        }
        func trace(_ step: String, _ outcome: String, _ phase: String) {
            store.record(["event": "diagnostic", "transfer_id": id, "direction": "receive", "detail": "lan_trace",
                          "phase": phase, "lan_step": step, "lan_outcome": outcome])
        }
        // LocalDecision.check_reply in test_vivo_pc_withdraw.py, from the validated offer onward.
        transfer("verifying")
        trace("file_offer", "ok", "verifying")
        trace("approval", "start", "verifying")
        transfer("request")
        trace("approval", "declined", "request")
        transfer("declined")
        return store
    }

    private func refusalFailure(_ error: String) -> [String: Any] {
        ["event": "diagnostic", "transfer_id": id, "detail": "receive_failed", "phase": "negotiate",
         "error_type": error, "failure_kind": error == "TimeoutError" ? "timeout" : "disconnected",
         "message": "private message", "device_identifier": peer]
    }

    @Test(arguments: ["ConnectionResetError", "TimeoutError"])
    func refusalDeliveryFailureKeepsLocalFileDecision(_ error: String) throws {
        defer { try? FileManager.default.removeItem(at: folder) }
        let store = declinedReceive()
        let decision = try #require(try report(store, selected: id).outcomes?.first)
        var other = refusalFailure("TimeoutError")
        other["transfer_id"] = UUID().uuidString
        store.record(other)
        store.record(["event": "diagnostic", "detail": "picker_started"])
        store.record(refusalFailure(error))
        for source in [store, DiagnosticsStore(folder: folder)] {
            let general = try report(source, selected: nil)
            let pinned = try report(source, selected: id)
            #expect(pinned.events == general.events.filter { $0.transfer == id })
            #expect(pinned.events.compactMap(\.state) == ["verifying", "request", "declined"])
            #expect(pinned.events.filter { $0.lanStep == "approval" }.compactMap(\.lanOutcome) == ["start", "declined"])
            #expect(pinned.events.dropLast().last?.state == "declined")
            #expect(pinned.events.last?.code == "receive_failed" && pinned.events.last?.errorType == error)
            #expect(pinned.events.last?.phase == "negotiate" && pinned.events.last?.direction == nil)
            #expect(pinned.surroundings == nil)
            #expect(general.outcomes == pinned.outcomes)
            if source === store {
                #expect(pinned.outcomes == [decision])
                #expect(pinned.context?.fileCount == 1 && general.recentTransfer?.fileCount == 1)
            } else {
                #expect(pinned.context == nil && general.recentTransfer == nil && pinned.outcomes == nil)
            }
        }
        #expect(decision.result == "declined" && decision.lastStep == "approval" && decision.lastOutcome == "declined")
        #expect(decision.savedCount == nil && decision.failureCode == nil && decision.failureKind == nil)
    }

    @Test(arguments: ["laterRun", "duplicate", "newRequest", "wrongPhase", "send"])
    func unrelatedFailureCannotBorrowLocalDecision(_ conflict: String) throws {
        defer { try? FileManager.default.removeItem(at: folder) }
        let store = declinedReceive()
        var event = refusalFailure("ConnectionResetError")
        if conflict == "send" { event["direction"] = "send" }
        if conflict == "wrongPhase" { event["phase"] = "request" }
        if conflict == "duplicate" { store.record(event) }
        if conflict == "newRequest" {
            store.record(["event": "transfer", "id": id, "direction": "receive", "state": "verifying"])
        }
        let source = conflict == "laterRun" ? DiagnosticsStore(folder: folder) : store
        source.record(event)
        let pinned = try report(source, selected: id)
        let general = try report(source, selected: nil)
        #expect(pinned.context == nil && pinned.outcomes == nil && general.outcomes == nil && general.recentTransfer == nil)
        #expect(!pinned.events.contains { $0.state == "declined" })
    }

    @Test func interruptedReceiptSurvivesRecentEventRollover() throws {
        defer { try? FileManager.default.removeItem(at: folder) }
        let store = cancelledReceive()
        store.record(reply("closed"))
        let original = try report(store, selected: id)
        for count in 1...300 {
            store.record(["event": "diagnostic", "detail": "picker_started"])
            guard count >= 298 else { continue }
            let restored = DiagnosticsStore(folder: folder)
            let pinned = try report(restored, selected: id)
            #expect(pinned.context?.savedCount == 2 && pinned.outcomes == original.outcomes, "after \(count)")
            #expect(pinned.events == original.events, "after \(count)")
            let general = try report(restored, selected: nil)
            #expect(general.events.count == 300)
            #expect(general.outcomes == (count == 298 ? original.outcomes : nil))
        }
    }

    @Test(arguments: ["closed", "timeout", "failed"])
    func interruptedReceiptKeepsSavedCancellationAndReplyFailure(_ fault: String) throws {
        defer { try? FileManager.default.removeItem(at: folder) }
        let store = cancelledReceive()
        var other = reply("timeout")
        other["transfer_id"] = UUID().uuidString
        store.record(other)
        store.record(reply(fault))
        for code in ["honor_native_allowed", "huawei_onehop_receipt", "vivo_request_accepted"] {
            store.record(["event": "diagnostic", "detail": code, "id": peer])
        }
        for source in [store, DiagnosticsStore(folder: folder)] {
            let general = try report(source, selected: nil)
            let pinned = try report(source, selected: id)
            #expect(general.recentTransfer?.savedCount == 2)
            #expect(pinned.context?.savedCount == 2)
            #expect(pinned.surroundings?.compactMap(\.code) == [
                "vivo_native_allowed", "vivo_native_waiting", "vivo_native_request_port", "vivo_native_connecting"])
            #expect(pinned.events == general.events.filter { $0.transfer == id })
            #expect(pinned.events.compactMap(\.state) == ["verifying", "request", "transferring", "cancelled"])
            #expect(pinned.events.filter { $0.lanStep == "approval" }.compactMap(\.lanOutcome) == ["start", "ok"])
            #expect(pinned.events.filter { $0.lanStep == "receipt" }.compactMap(\.lanOutcome) == ["start", "cancelled", fault])
            #expect(general.outcomes == pinned.outcomes)
            let outcome = try #require(pinned.outcomes?.first)
            #expect(outcome.result == "cancelled" && outcome.savedCount == 2 && outcome.fileCount == 2)
            #expect(outcome.lastStep == "receipt" && outcome.lastOutcome == "cancelled")
        }
    }

    @Test(arguments: ["laterRun", "send", "approval", "ok", "duplicate", "wrongPhase", "partial", "archive"])
    func unrelatedReceiptCannotBorrowSavedFiles(_ conflict: String) throws {
        defer { try? FileManager.default.removeItem(at: folder) }
        let store = cancelledReceive(saved: conflict == "partial" ? 1 : 2, step: conflict == "archive" ? "archive" : "receipt")
        var event = reply("closed")
        if conflict == "send" { event["direction"] = "send" }
        if conflict == "approval" { event["lan_step"] = "approval" }
        if conflict == "wrongPhase" { event["phase"] = "transferring" }
        if conflict == "ok" { event["lan_outcome"] = "ok" }
        if conflict == "duplicate" { store.record(event) }
        let source = conflict == "laterRun" ? DiagnosticsStore(folder: folder) : store
        source.record(event)
        let restored = DiagnosticsStore(folder: folder)
        let pinned = try report(restored, selected: id)
        #expect(pinned.context == nil && pinned.outcomes == nil && pinned.surroundings == nil)
        #expect(try report(restored, selected: nil).recentTransfer == nil)
    }
}
