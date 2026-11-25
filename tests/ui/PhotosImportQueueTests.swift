// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import Foundation
import Photos

@main struct PhotosImportQueueTests {
    @MainActor static func main() async throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        let contents = Data("received media fixture".utf8)
        let dependencies = PhotosImporter.Dependencies.system
        // Exercise the production creation closure directly. Planning and
        // authorization are covered by the importer and AppModel tests.
        var expectedTransactions = 0
        for count in [1, 200, 360, 368] {
            let urls = (0..<count).map { folder.appendingPathComponent("\(count)-\($0)." + ($0.isMultiple(of: 3) ? "mp4" : "jpg")) }
            for url in urls { try contents.write(to: url) }
            for url in urls {
                try await dependencies.create(.init(source: url, resources: [
                    .init(kind: url.pathExtension == "mp4" ? .video : .photo, url: url)
                ]))
            }
            expectedTransactions += count
            precondition(PhotosImportQueueProbe.transactionCount() == expectedTransactions)
            precondition(PhotosImportAssetProbe.resourceCount() == expectedTransactions)
            for url in urls {
                let saved = try Data(contentsOf: url)
                precondition(saved == contents)
            }
            print("PhotoKit queue boundary passed: \(count) items")
        }
    }
}
