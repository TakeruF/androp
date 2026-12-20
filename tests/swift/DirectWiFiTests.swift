// SPDX-License-Identifier: GPL-3.0-only
import Foundation
import Testing
@testable import anDropIdentity

// Purely synthetic. No test constructs a system radio or location manager.
private actor Radio: DirectWiFiRadio {
    enum Scenario {
        case success, noRestoreTool, publicLAN, savedTarget, missingOriginal, unreadable, wrongInterface
        case zeroMatches, twoMatches, differentSSID, openAP, redactedAP, movedDuringScan
        case failedAfterSwitch, droppedDuringJoin, staleLease, publicLease, wrongAP, restoreError
    }
    private let scenario: Scenario
    private let home = Data("Home".utf8)
    private let target = Data("DIRECT-AA-Lab".utf8)
    private let ap = "02:aa:bb:cc:dd:ee"
    private var current: DirectWiFi.Link?
    private var deleted = false
    private(set) var events = [String]()

    init(_ scenario: Scenario = .success) {
        self.scenario = scenario
        current = .init(interface: scenario == .wrongInterface ? "utun2" : "en2",
                        ssid: home, bssid: "aa:bb:cc:dd:ee:ff",
                        address: scenario == .publicLAN ? "198.51.100.7" : "10.1.2.3")
    }

    func restorationAvailable() async -> Bool {
        events.append("tool")
        return scenario != .noRestoreTool
    }

    func link() -> DirectWiFi.Link? {
        events.append("check")
        return current
    }

    func saved() -> [Data]? {
        events.append("profiles")
        if scenario == .unreadable { return nil }
        if scenario == .missingOriginal || deleted { return [] }
        return scenario == .savedTarget ? [home, target] : [home]
    }

    func scan(_ subject: Data) throws -> [(network: Int, ssid: Data?, bssid: String?, secure: Bool)] {
        events.append("scan")
        #expect(subject == target)
        if scenario == .movedDuringScan { selectOtherNetwork() }
        if scenario == .zeroMatches { return [] }
        return (0..<(scenario == .twoMatches ? 2 : 1)).map {
            ($0, scenario == .differentSSID ? home : target, scenario == .redactedAP ? nil : ap, scenario != .openAP)
        }
    }

    func associate(_ network: Int, psk: String) throws {
        events.append("associate")
        #expect(network == 0)
        #expect(psk == "fixture-only")
        if scenario == .droppedDuringJoin {
            current = .init(interface: "en2", ssid: nil, bssid: nil, address: nil)
            throw MockError.system
        }
        current = .init(interface: "en2", ssid: target, bssid: scenario == .wrongAP ? "unselected" : ap,
                        address: scenario == .staleLease ? "10.1.2.3"
                            : scenario == .publicLease ? "192.0.2.1" : "192.168.49.2")
        if scenario == .failedAfterSwitch { throw MockError.system }
    }

    func selectOtherNetwork() {
        current = .init(interface: "en2", ssid: Data("Other".utf8), bssid: "other", address: "172.16.0.3")
    }

    func removeOriginal() { deleted = true }

    func receive() { events.append("receive") }

    func rejoin(interface: String, original: String) async {
        events.append("restore")
        #expect(!Task.isCancelled)
        #expect(interface == "en2" && original == "Home")
        if scenario != .restoreError {
            current = .init(interface: "en2", ssid: home, bssid: "aa:bb:cc:dd:ee:ff", address: "10.1.2.3")
        }
    }

    func pause() async throws { try Task.checkCancellation() }
}

private enum MockError: Error { case system, receive }

@MainActor @Suite(.serialized) struct DirectWiFiTests {
    private typealias Failure = DirectWiFi.Failure

    private func run(_ radio: Radio, _ receive: @MainActor () async throws -> Void = {}) async throws {
        try await DirectWiFi.run(ssid: "DIRECT-AA-Lab", psk: "fixture-only", approved: true,
                                 radio: radio, authorize: { true }) { interface in
            #expect(interface == "en2")
            await radio.receive()
            try await receive()
        }
    }

    @Test func noAccessBeforeApprovalAndValidation() async {
        let radio = Radio()
        for (approved, ssid, password, expected) in [
            (false, "DIRECT-AA-Lab", "fixture-only", Failure.notApproved),
            (true, "Hotel", "fixture-only", Failure.invalidGroup),
            (true, "DIRECT-AA-\n", "fixture-only", Failure.invalidGroup),
            (true, "DIRECT-AA-Lab", "short", Failure.invalidGroup),
            (true, "DIRECT-AA-Lab", "fixture-only", Failure.locationDenied)
        ] {
            var requested = false
            await #expect(throws: expected) {
                try await DirectWiFi.run(ssid: ssid, psk: password, approved: approved,
                                         radio: radio, authorize: { requested = true; return false }) { _ in
                    Issue.record("Unexpected receiver start")
                }
            }
            #expect(requested == (expected == .locationDenied))
        }
        #expect(await radio.events.isEmpty)
    }

    @Test func requiresUniqueProtectedGroupAndUnchangedSavedReturnNetwork() async {
        for scenario in [Radio.Scenario.noRestoreTool, .publicLAN, .savedTarget, .missingOriginal, .unreadable, .wrongInterface,
                         .zeroMatches, .twoMatches, .differentSSID, .openAP, .redactedAP, .movedDuringScan] {
            let radio = Radio(scenario)
            await #expect(throws: Failure.self) { try await run(radio) }
            let events = await radio.events
            #expect(!events.contains("associate") && !events.contains("restore") && !events.contains("receive"))
        }
    }

    @Test func normalTransferExcludesOtherTransfersUntilRestored() async throws {
        let radio = Radio()
        let other = Radio()
        try await run(radio) {
            await #expect(throws: Failure.busy) { try await run(other) }
            #expect(await other.events.isEmpty)
            #expect(await !radio.events.contains("restore"))
        }
        let events = await radio.events.filter { !["check", "profiles"].contains($0) }
        #expect(events == ["tool", "scan", "associate", "receive", "restore"])
    }

    @Test func restoresWhenAssociationFailsOrDHCPIsStale() async {
        for scenario in [Radio.Scenario.failedAfterSwitch, .droppedDuringJoin, .staleLease, .publicLease] {
            let radio = Radio(scenario)
            await #expect(throws: Failure.joinFailed) { try await run(radio) }
            #expect(await radio.events.filter { $0 == "restore" }.count == 1)
            #expect(await !radio.events.contains("receive"))
        }
    }

    @Test func preservesManualSelectionAndProfileRemoval() async {
        for changeNetwork in [true, false] {
            let radio = Radio()
            await #expect(throws: Failure.restoreFailed) {
                try await run(radio) {
                    if changeNetwork { await radio.selectOtherNetwork() } else { await radio.removeOriginal() }
                }
            }
            #expect(await !radio.events.contains("restore"))
        }
        let changedAP = Radio(.wrongAP)
        await #expect(throws: Failure.restoreFailed) { try await run(changedAP) }
        #expect(await !changedAP.events.contains("receive"))
        #expect(await !changedAP.events.contains("restore"))
    }

    @Test func restorationFailureTakesPriorityOverTransferError() async {
        let radio = Radio(.restoreError)
        await #expect(throws: Failure.restoreFailed) { try await run(radio) { throw MockError.receive } }
        #expect(await radio.events.filter { $0 == "restore" }.count == 1)
    }

    @Test func propagatesTransferErrorAndCancellationOnlyAfterCleanup() async {
        let failed = Radio()
        await #expect(throws: MockError.receive) { try await run(failed) { throw MockError.receive } }
        #expect(await failed.events.contains("restore"))
        let cancelled = Radio()
        let transfer = Task {
            try await run(cancelled) {
                withUnsafeCurrentTask { $0?.cancel() }
                try Task.checkCancellation()
            }
        }
        await #expect(throws: CancellationError.self) { try await transfer.value }
        #expect(await cancelled.events.filter { $0 == "restore" }.count == 1)
    }
}
