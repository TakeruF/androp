// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import Foundation

/// The helper never needs a folder bookmark, access to Photos, or any
/// credentials from the normal Xiaomi link. Only SDK-committed files appear
/// in Ready, each in a fresh UUID folder. Never enumerate the user's Downloads.
nonisolated struct XiaomiDelivery: Sendable {
    struct Preferences: Codable, Equatable, Sendable {
        let name: String
        let automatic: Bool
        let receive: Bool
    }

    struct Receipt: Sendable {
        let id: UUID
        let url: URL
        let size: Int64

        func event(peer: String) -> [String: Any] {
            // No live_photo marker: only the regular engine validates packages.
            ["id": "mi-incoming:" + id.uuidString, "direction": "receive", "state": "complete",
             "peer": peer, "device_brand": "Xiaomi", "name": url.lastPathComponent, "count": 1,
             "total": size, "completed": size, "files": [["path": url.path]]]
        }
    }

    struct Batch: Sendable {
        var completed: [Receipt] = []
        var failed = false
    }

    let root: URL
    var preferences: URL {
        root.appendingPathComponent("preferences-\(ProcessInfo.processInfo.processIdentifier).json")
    }
    private var ready: URL { root.appendingPathComponent("Ready", isDirectory: true) }
    private var warning: URL { root.appendingPathComponent("delivery-error") }

    init(root: URL = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("anDrop/MiDelivery", isDirectory: true)) {
        self.root = root
    }

    func revoke() {
        // Remove the old authorization even when a new write cannot fit.
        guard (try? isDirectory(root)) == true else { return }
        _ = unlink(preferences.path)
    }

    func publish(_ value: Preferences) throws {
        let fm = FileManager.default
        try fm.createDirectory(at: root, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        guard try isDirectory(root) else { throw CocoaError(.fileWriteNoPermission) }
        do {
            try JSONEncoder().encode(value).write(to: preferences, options: .atomic)
        } catch {
            revoke()
            throw error
        }
    }

    var hasPending: Bool {
        let fm = FileManager.default
        guard (try? isDirectory(root)) == true else { return false }
        if fm.fileExists(atPath: warning.path) { return true }
        guard (try? isDirectory(ready)) == true,
              let entries = try? fm.contentsOfDirectory(atPath: ready.path) else { return false }
        return entries.contains { entry in
            guard UUID(uuidString: entry) != nil else { return false }
            let folder = ready.appendingPathComponent(entry)
            return (try? isDirectory(folder)) != true ||
                (try? fm.contentsOfDirectory(atPath: folder.path).isEmpty) != true
        }
    }

    private func isDirectory(_ url: URL) throws -> Bool {
        try FileManager.default.attributesOfItem(atPath: url.path)[.type] as? FileAttributeType == .typeDirectory
    }

    func collect(to destination: URL) -> Batch {
        let fm = FileManager.default
        var result = Batch()
        let to = destination.resolvingSymlinksInPath().standardizedFileURL.pathComponents
        guard !to.starts(with: root.resolvingSymlinksInPath().standardizedFileURL.pathComponents),
              (try? isDirectory(root)) == true,
              (try? isDirectory(ready)) == true,
              let folders = try? fm.contentsOfDirectory(at: ready, includingPropertiesForKeys: nil) else {
            result.failed = true
            return result
        }

        // If the helper could not publish a committed file, do not guess
        // which item in Incoming is safe to move. After manual recovery an
        // empty folder clears the warning. Never import from Incoming.
        if fm.fileExists(atPath: warning.path) {
            let incoming = root.appendingPathComponent("Incoming")
            if (try? isDirectory(incoming)) == true,
               let files = try? fm.contentsOfDirectory(atPath: incoming.path),
               files.allSatisfy({ $0 == ".DS_Store" }) {
                _ = unlink(warning.path)
            }
            result.failed = fm.fileExists(atPath: warning.path)
        }

        for folder in folders {
            guard let id = UUID(uuidString: folder.lastPathComponent) else { continue }
            do {
                guard try isDirectory(folder) else { throw CocoaError(.fileReadInvalidFileName) }
                let names = try fm.contentsOfDirectory(atPath: folder.path)
                // The callback creates a directory just before its atomic rename.
                // Do not delete an empty directory owned by an active callback.
                guard let name = names.first else { continue }
                guard names.count == 1 else { throw CocoaError(.fileReadCorruptFile) }
                let url = try XiaomiInbox.deliver(name: name, from: folder, to: destination)
                let bytes = (try? fm.attributesOfItem(atPath: url.path)[.size] as? NSNumber)?.int64Value ?? 0
                result.completed.append(Receipt(id: id, url: url, size: bytes))
                // Never recursively remove a queue entry. Cleanup failure
                // after a successful publish must not trigger another import.
                if rmdir(folder.path) != 0 {
                    let done = ready.appendingPathComponent(".delivered-" + id.uuidString)
                    try? fm.moveItem(at: folder, to: done)
                }
            } catch {
                // Retain the committed original for a retry, including after sign-out.
                result.failed = true
            }
        }
        return result
    }
}
