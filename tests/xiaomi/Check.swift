// SPDX-License-Identifier: GPL-3.0-only
import Foundation

@main struct Check {
    static func expect(_ expected: XiaomiProblem, _ work: () throws -> Void) throws {
        do { try work(); fatalError("unexpected success") }
        catch let problem as XiaomiProblem { precondition(problem == expected) }
    }

    @MainActor static func checkDiscovery(_ folder: URL) async throws {
        let root = folder.appendingPathComponent("test-identity")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        let suite = "local.androp.discovery-test." + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        defaults.set(true, forKey: "xiaomiCompatibilityEnabled")
        let helper = XiaomiService(executable: folder.appendingPathComponent("mock"), directory: root)
        let sharing = XiaomiSharing(service: helper, defaults: defaults)
        var changes: [Bool] = []
        sharing.publicDiscoveryChanged = { [weak sharing] in changes.append(sharing!.allowsPublicDiscovery) }
        func waitFor(_ phase: String, count: Int) async throws {
            for _ in 0..<200 {
                if sharing.phase == phase && sharing.devices.count == count && !sharing.status.isEmpty { return }
                try await Task.sleep(nanoseconds: 10_000_000)
            }
            fatalError("Missing discovery update")
        }
        func waitForStop() async throws {
            for _ in 0..<200 {
                if !sharing.switching { return }
                try await Task.sleep(nanoseconds: 10_000_000)
            }
            fatalError("Helper shutdown did not finish")
        }
        precondition(!sharing.allowsPublicDiscovery)
        sharing.refresh()
        try await waitFor("ready", count: 2)
        sharing.refresh()
        try await waitFor("ready", count: 0)
        sharing.refresh()
        try await waitFor("broken", count: 0)
        sharing.refresh()
        try await waitFor("ready", count: 2)
        precondition(sharing.mode == "pad" && !sharing.hasMacBook)
        sharing.changeIdentity()
        try await waitFor("scan", count: 2)
        precondition(sharing.certificateType == 4 && !sharing.allowsPublicDiscovery)
        sharing.cancelScan()
        precondition(sharing.switching)
        // A periodic refresh during shutdown must not reuse the old child.
        sharing.refresh()
        try await waitFor("ready", count: 2)
        precondition(sharing.mode == "pad" && !sharing.hasMacBook)
        sharing.changeIdentity()
        try await waitFor("scan", count: 2)
        sharing.refresh()
        try await waitFor("ready", count: 2)
        precondition(sharing.mode == "macbook" && sharing.certificateType == 14)
        sharing.changeIdentity()
        try await waitFor("ready", count: 2)
        precondition(sharing.mode == "pad" && sharing.certificateType == 4 && sharing.hasMacBook)
        sharing.changeIdentity()
        try await waitFor("ready", count: 2)
        precondition(sharing.mode == "macbook" && sharing.certificateType == 14)
        precondition(changes.isEmpty)
        // The prompt is already gone and another file has completed, but the
        // helper still owns an incoming stream. All disruptive actions must wait.
        sharing.refresh()
        try await waitFor("ready", count: 0)
        precondition(sharing.receiving && sharing.busy && sharing.received == 1)
        sharing.stop(erase: true)
        sharing.configure(false)
        sharing.changeIdentity()
        precondition(!sharing.switching && sharing.enabled && sharing.mode == "macbook")
        precondition(defaults.bool(forKey: "xiaomiCompatibilityEnabled"))
        precondition(FileManager.default.fileExists(atPath: root.path) && changes.isEmpty)
        sharing.refresh()
        try await waitFor("ready", count: 2)
        precondition(!sharing.busy && sharing.received == 2)
        sharing.stop(erase: true)
        try await waitForStop()
        precondition(sharing.enabled && sharing.allowsPublicDiscovery)
        precondition(!FileManager.default.fileExists(atPath: root.path))
        sharing.refresh()
        try await waitFor("", count: 0)
        sharing.login()
        try await waitFor("ready", count: 0)
        sharing.configure(false)
        try await waitForStop()
        precondition(changes == [true, false, true])
        precondition(!sharing.enabled && sharing.allowsPublicDiscovery)
    }

    @MainActor static func checkSending(_ folder: URL) async throws {
        let suite = "local.androp.send-test." + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        defaults.set(true, forKey: "xiaomiCompatibilityEnabled")
        let helper = XiaomiService(executable: folder.appendingPathComponent("mock"),
                                   directory: folder.appendingPathComponent("test-send"))
        let sharing = XiaomiSharing(service: helper, defaults: defaults)
        sharing.refresh()
        for _ in 0..<200 where sharing.peers.isEmpty { try await Task.sleep(for: .milliseconds(10)) }
        let peer = sharing.peers[0]
        let a = folder.appendingPathComponent("sample.txt")
        let b = folder.appendingPathComponent("second.txt")
        try FileManager.default.copyItem(at: a, to: b)
        func run(_ files: [URL], cancel: Bool = false) async throws -> (String, [URL]?) {
            let id = UUID().uuidString
            var state = ""
            var pending: [URL]?
            sharing.send(id, peer: peer, files: files) { event, retry in
                state = event["state"] as! String
                pending = retry
                if cancel && state == "transferring" { sharing.cancel(id) }
            }
            for _ in 0..<300 where sharing.owns(id) { try await Task.sleep(for: .milliseconds(10)) }
            precondition(!sharing.owns(id))
            return (state, pending)
        }
        let partial = try await run([a, b])
        precondition(partial == ("failed", [b]))
        let retry = try await run(partial.1!)
        precondition(retry == ("complete", []))
        let late = try await run([a, b], cancel: true)
        precondition(late == ("complete", []))
        let cancelled = try await run([a, b], cancel: true)
        precondition(cancelled == ("cancelled", []))
        let ambiguous = try await run([a, b])
        precondition(ambiguous == ("failed", []))
    }

    @MainActor static func main() async throws {
        let url = URL(fileURLWithPath: CommandLine.arguments[1])
        let service = XiaomiService(executable: url.appendingPathComponent("mock"), directory: url)
        let file = url.appendingPathComponent("sample.txt")
        try service.login()
        try service.decide("test", accept: false)
        let rows = try service.snapshot().recipients()
        precondition(rows.count == 2 && rows[0].device_name == rows[1].device_name)
        precondition(rows[0].peerID != rows[1].peerID && rows[1].isTablet)
        try expect(.invalidFile) { _ = try service.submit(rows[0], files: [url]) }
        try expect(.signIn) { _ = try service.snapshot().recipients() }
        try expect(.startSharing) { _ = try service.snapshot().recipients() }
        try expect(.offline) { _ = try service.submit(rows[0], files: [file]) }
        let ids = try service.submit(rows[1], files: [file, file])
        let inFlight = try service.progress(ids)
        precondition(inFlight == XiaomiProgress(state: "transferring", completed: 13, total: 20))
        try expect(.uncertain) { _ = try service.progress(ids) }
        let done = try service.progress(ids)
        precondition(done.state == "complete" && done.completed == 20)
        let rejected = try service.progress(ids)
        precondition(rejected.state == "declined" && rejected.retryIndices == [1] && rejected.deliveredCount == 1)
        try expect(.uncertain) { _ = try service.progress(ids, cancelling: true) }
        try expect(.incompatible) { _ = try service.snapshot().recipients() }
        try expect(.uncertain) { _ = try service.submit(rows[1], files: [file]) }
        try await checkSending(url)
        try await checkDiscovery(url)
        print("Xiaomi account LAN, identity and discovery transition checks passed")
    }
}
