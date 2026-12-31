// SPDX-License-Identifier: GPL-3.0-only
import Foundation
import Testing
@testable import anDropIdentity

struct XiaomiDeliveryTests {
    private let base = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    private var host: XiaomiDelivery { XiaomiDelivery(root: base.appendingPathComponent("MiDelivery")) }
    private var ready: URL { host.root.appendingPathComponent("Ready") }
    private var destination: URL { base.appendingPathComponent("saved") }

    init() throws {
        for url in [ready, destination] {
            try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        }
    }

    @Test func policyContainsOnlyTheCurrentHostsPreferences() throws {
        defer { try? FileManager.default.removeItem(at: base) }
        let fm = FileManager.default
        for auto in [true, false] {
            let value = XiaomiDelivery.Preferences(name: "我的电脑", automatic: auto, receive: true)
            try host.publish(value)
            let data = try Data(contentsOf: host.preferences)
            #expect(try JSONDecoder().decode(XiaomiDelivery.Preferences.self, from: data) == value)
            let json = try #require(try JSONSerialization.jsonObject(with: data) as? [String: Any])
            #expect(Set(json.keys) == ["name", "automatic", "receive"])
        }
        host.revoke()
        #expect(!fm.fileExists(atPath: host.preferences.path))
    }

    @Test func pendingEntriesSurviveSignOutAndNeverSweepUncommittedFiles() throws {
        defer { try? FileManager.default.removeItem(at: base) }
        let fm = FileManager.default
        let identity = base.appendingPathComponent("Mi")
        let pending = host.root.appendingPathComponent("Incoming")
        let batch = ready.appendingPathComponent(UUID().uuidString)
        for url in [identity, pending, batch] { try fm.createDirectory(at: url, withIntermediateDirectories: true) }
        let uncommitted = pending.appendingPathComponent("report.jpg")
        try Data([1]).write(to: uncommitted)
        #expect(!host.hasPending)
        let original = batch.appendingPathComponent("not-a-live-photo.pvt")
        try Data([2, 3]).write(to: original)
        try fm.removeItem(at: identity)
        #expect(host.hasPending)
        #expect(host.collect(to: ready).failed)
        let delivered = host.collect(to: destination)
        #expect(!delivered.failed)
        let receipt = try #require(delivered.completed.first)
        #expect(receipt.size == 2)
        let files = try #require(receipt.event(peer: "Xiaomi")["files"] as? [[String: String]])
        #expect(files == [["path": receipt.url.path]])
        #expect(!host.hasPending)
        #expect(host.collect(to: destination).completed.isEmpty)
        #expect(fm.fileExists(atPath: uncommitted.path))
    }

    @Test func refusesSymlinkedQueueEntries() throws {
        defer { try? FileManager.default.removeItem(at: base) }
        let outside = base.appendingPathComponent("not-the-inbox")
        try FileManager.default.createDirectory(at: outside, withIntermediateDirectories: true)
        let file = outside.appendingPathComponent("do-not-move.txt")
        try Data([42]).write(to: file)
        let link = ready.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: outside)
        let result = host.collect(to: destination)
        #expect(result.completed.isEmpty && result.failed)
        #expect(FileManager.default.fileExists(atPath: file.path))
    }

    @Test func publicationFailureStaysVisibleUntilManualRecovery() throws {
        defer { try? FileManager.default.removeItem(at: base) }
        let incoming = host.root.appendingPathComponent("Incoming")
        try FileManager.default.createDirectory(at: incoming, withIntermediateDirectories: true)
        let file = incoming.appendingPathComponent("sample.part")
        try Data([1]).write(to: file)
        try Data([1]).write(to: host.root.appendingPathComponent("delivery-error"))
        #expect(host.hasPending)
        let result = host.collect(to: destination)
        #expect(result.failed && result.completed.isEmpty)
        try FileManager.default.removeItem(at: file)
        #expect(!host.collect(to: destination).failed)
        #expect(!host.hasPending)
    }
}
