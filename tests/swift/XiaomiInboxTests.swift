// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors
import Darwin
import Foundation
import Testing
@testable import anDropIdentity

struct XiaomiInboxTests {
    private let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    private var inbox: URL { root.appendingPathComponent("inbox") }
    private var destination: URL { root.appendingPathComponent("saved") }

    init() throws {
        for directory in [inbox, destination] {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        }
    }

    @Test func preservesUnicodeAndMarksDownload() throws {
        defer { try? FileManager.default.removeItem(at: root) }
        let name = "相册 🌤️ 100% #1.heic"
        let data = Data(repeating: 0x34, count: 1_100_000)
        let source = inbox.appendingPathComponent(name)
        try data.write(to: source)
        let saved = try XiaomiInbox.deliver(name: name, from: inbox, to: destination)
        #expect(saved.lastPathComponent == name)
        #expect(try Data(contentsOf: saved) == data)
        #expect(!FileManager.default.fileExists(atPath: source.path))
        #expect(getxattr(saved.path, "com.apple.quarantine", nil, 0, 0, XATTR_NOFOLLOW) > 0)
        #expect(try FileManager.default.contentsOfDirectory(atPath: destination.path) == [name])
    }

    @Test(arguments: ["", ".", "..", "../outside", "folder/file", "a/\u{301}b", "folder\\file", "a\0b", "/file"])
    func invalidBasenames(_ name: String) throws {
        defer { try? FileManager.default.removeItem(at: root) }
        let outside = root.appendingPathComponent("outside")
        try Data([42]).write(to: outside)
        try Data([7]).write(to: inbox.appendingPathComponent("a"))
        #expect(throws: CocoaError.self) {
            try XiaomiInbox.deliver(name: name, from: inbox, to: destination)
        }
        #expect(try Data(contentsOf: outside) == Data([42]))
        #expect(try FileManager.default.contentsOfDirectory(atPath: destination.path).isEmpty)
    }

    @Test func rejectsIndirectAndSpecialSources() throws {
        defer { try? FileManager.default.removeItem(at: root) }
        let fm = FileManager.default
        let outside = root.appendingPathComponent("outside")
        try Data([42]).write(to: outside)
        try fm.createSymbolicLink(at: inbox.appendingPathComponent("link"), withDestinationURL: outside)
        try fm.linkItem(at: outside, to: inbox.appendingPathComponent("hardlink"))
        try fm.createDirectory(at: inbox.appendingPathComponent("folder"), withIntermediateDirectories: false)
        try #require(mkfifo(inbox.appendingPathComponent("pipe").path, 0o600) == 0)
        for name in ["link", "hardlink", "folder", "pipe"] {
            #expect(throws: (any Error).self) {
                try XiaomiInbox.deliver(name: name, from: inbox, to: destination)
            }
        }
        #expect(try Data(contentsOf: outside) == Data([42]))
        #expect(try fm.contentsOfDirectory(atPath: inbox.path).count == 4)
        #expect(try fm.contentsOfDirectory(atPath: destination.path).isEmpty)
    }

    @Test func failedDeliveryRetainsOriginalForRetry() throws {
        defer { try? FileManager.default.removeItem(at: root) }
        let fm = FileManager.default
        let source = inbox.appendingPathComponent("retry")
        try Data([99]).write(to: source)
        let alias = root.appendingPathComponent("link", isDirectory: true)
        try fm.createSymbolicLink(at: alias, withDestinationURL: destination)
        for rejected in [root.appendingPathComponent("missing"), inbox, alias] {
            #expect(throws: (any Error).self) {
                try XiaomiInbox.deliver(name: "retry", from: inbox, to: rejected)
            }
            #expect(try Data(contentsOf: source) == Data([99]))
        }
        let saved = try XiaomiInbox.deliver(name: "retry", from: inbox, to: destination)
        #expect(try Data(contentsOf: saved) == Data([99]))
    }

    @Test func collisionAtNameLimitKeepsExtension() throws {
        defer { try? FileManager.default.removeItem(at: root) }
        let name = String(repeating: "a", count: 251) + ".jpg"
        let existing = destination.appendingPathComponent(name)
        try Data([1]).write(to: existing)
        try Data([2]).write(to: inbox.appendingPathComponent(name))
        let saved = try XiaomiInbox.deliver(name: name, from: inbox, to: destination)
        #expect(saved.lastPathComponent.hasSuffix(" (1).jpg"))
        #expect(try Data(contentsOf: existing) == Data([1]))
        #expect(try Data(contentsOf: saved) == Data([2]))
    }

    @Test func concurrentDeliveriesDoNotReplaceEachOtherOrFollowDestinationLinks() async throws {
        defer { try? FileManager.default.removeItem(at: root) }
        let fm = FileManager.default
        let name = "image.jpg"
        let existing = root.appendingPathComponent("existing")
        try Data([255]).write(to: existing)
        try fm.createSymbolicLink(at: destination.appendingPathComponent(name), withDestinationURL: existing)
        let target = destination
        let saved = try await withThrowingTaskGroup(of: URL.self) { group in
            for index in 0..<8 {
                let staging = inbox.appendingPathComponent(String(index))
                try fm.createDirectory(at: staging, withIntermediateDirectories: false)
                try Data([UInt8(index)]).write(to: staging.appendingPathComponent(name))
                group.addTask { try XiaomiInbox.deliver(name: name, from: staging, to: target) }
            }
            var urls: [URL] = []
            for try await result in group { urls.append(result) }
            return urls
        }
        #expect(Set(saved).count == 8)
        #expect(try saved.map { try Data(contentsOf: $0)[0] }.sorted() == (0..<8).map(UInt8.init))
        #expect(try Data(contentsOf: existing) == Data([255]))
        #expect(try fm.contentsOfDirectory(atPath: destination.path).count == 9)
    }
}
