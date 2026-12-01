// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import Foundation
import CoreGraphics
import ImageIO
import Photos
import UniformTypeIdentifiers

@main struct PhotosImportQueueTests {
    @MainActor static func main() async throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        let contents = Data("received media fixture".utf8)
        let dependencies = PhotosImporter.Dependencies.system
        // Exercise the production creation closure directly. Planning and
        // authorization are covered by the importer and AppModel tests.
        // Verify the capture date assignment on PhotoKit's callback queue.
        let image = folder.appendingPathComponent("capture-date.jpg")
        let provider = CGDataProvider(data: Data([0, 0, 0, 255]) as CFData)!
        let pixel = CGImage(width: 1, height: 1, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: 4,
                            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.noneSkipLast.rawValue),
                            provider: provider, decode: nil, shouldInterpolate: false, intent: .defaultIntent)!
        let destination = CGImageDestinationCreateWithURL(image as CFURL, UTType.jpeg.identifier as CFString, 1, nil)!
        CGImageDestinationAddImage(destination, pixel, [kCGImagePropertyExifDictionary as String: [
            kCGImagePropertyExifDateTimeOriginal as String: "2026:11:27 14:46:33",
            kCGImagePropertyExifOffsetTimeOriginal as String: "+09:00"],
            kCGImagePropertyGPSDictionary as String: [kCGImagePropertyGPSLatitude as String: 35.7,
                kCGImagePropertyGPSLatitudeRef as String: "N", kCGImagePropertyGPSLongitude as String: 139.7,
                kCGImagePropertyGPSLongitudeRef as String: "E"]] as CFDictionary)
        precondition(CGImageDestinationFinalize(destination))
        let original = try Data(contentsOf: image)
        try await dependencies.create(.init(source: image, resources: [.init(kind: .photo, url: image)]))
        let expectedCapture = PhotosImporter.movieCreationDate("2026-11-27T14:46:33+09:00")!
        precondition(PhotosImportAssetProbe.lastCreationTimestamp() == expectedCapture.timeIntervalSince1970,
                     "PhotoKit must receive the embedded capture date on its own queue")
        let coordinate = PhotosImportAssetProbe.lastCoordinate()
        precondition(abs(coordinate.latitude - 35.7) < 0.000001 && abs(coordinate.longitude - 139.7) < 0.000001,
                     "PhotoKit must receive the embedded location on its own queue")
        let after = try Data(contentsOf: image)
        precondition(after == original)
        let importedOnly = folder.appendingPathComponent("only-in-Photos.jpg")
        let document = folder.appendingPathComponent("keep.pdf")
        try original.write(to: importedOnly)
        try contents.write(to: document)
        var managed = dependencies
        managed.authorize = { .authorized }
        let result = try await PhotosImporter.importReceived(files: [["path": importedOnly.path], ["path": document.path]],
                                                             enabled: true, using: managed)
        precondition(result.importedCount == 1 && !result.originalsRetained)
        precondition(!FileManager.default.fileExists(atPath: importedOnly.path),
                     "Remove the received copy only after the PhotoKit completion callback succeeds")
        precondition(FileManager.default.fileExists(atPath: document.path), "Documents must remain in the save folder")
        var expectedTransactions = 2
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
