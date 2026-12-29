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
        defaults.set(true, forKey: "xiaomiAccountEnabled")
        let helper = XiaomiService(executable: folder.appendingPathComponent("mock"), directory: root)
        let sharing = XiaomiSharing(service: helper, defaults: defaults)
        var changes: [Bool] = []
        sharing.publicDiscoveryChanged = { [weak sharing] in changes.append(sharing!.allowsPublicDiscovery) }
        func waitFor(_ phase: String, count: Int) async throws {
            for _ in 0..<200 {
                if sharing.phase == phase && sharing.devices.count == count && !sharing.status.isEmpty { return }
                try await Task.sleep(for: .milliseconds(10))
            }
            fatalError("Missing discovery update")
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
        sharing.stop(erase: true)
        precondition(sharing.enabled && sharing.allowsPublicDiscovery)
        precondition(!FileManager.default.fileExists(atPath: root.path))
        sharing.refresh()
        try await waitFor("", count: 0)
        sharing.login()
        try await waitFor("ready", count: 0)
        sharing.configure(false)
        precondition(changes == [true, false, true])
        precondition(!sharing.enabled && sharing.allowsPublicDiscovery)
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
        precondition(rejected.state == "declined")
        try service.cancel(ids)
        try expect(.incompatible) { _ = try service.snapshot().recipients() }
        try expect(.uncertain) { _ = try service.submit(rows[1], files: [file]) }
        try await checkDiscovery(url)
        print("Xiaomi account LAN, identity and discovery transition checks passed")
    }
}
