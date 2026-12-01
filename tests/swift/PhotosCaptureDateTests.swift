// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import AVFoundation
import CoreGraphics
import Foundation
import ImageIO
import Testing
import UniformTypeIdentifiers
@testable import anDropIdentity

private func captureProperties(original: String = "2026:11:27 14:46:33", offset: String? = "+09:00") -> [String: Any] {
    var exif: [String: Any] = [kCGImagePropertyExifDateTimeOriginal as String: original,
                               kCGImagePropertyExifSubsecTimeOriginal as String: "3200"]
    exif[kCGImagePropertyExifOffsetTimeOriginal as String] = offset
    return [kCGImagePropertyExifDictionary as String: exif,
            kCGImagePropertyGPSDictionary as String: [kCGImagePropertyGPSLatitude as String: 35.7,
                                                       kCGImagePropertyGPSLatitudeRef as String: "N",
                                                       kCGImagePropertyGPSLongitude as String: 139.7,
                                                       kCGImagePropertyGPSLongitudeRef as String: "E"]]
}

private func captureImage(_ url: URL) throws {
    let provider = try #require(CGDataProvider(data: Data([0, 0, 0, 255]) as CFData))
    let image = try #require(CGImage(width: 1, height: 1, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: 4,
                                   space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.noneSkipLast.rawValue),
                                   provider: provider, decode: nil, shouldInterpolate: false, intent: .defaultIntent))
    let destination = try #require(CGImageDestinationCreateWithURL(url as CFURL, UTType.jpeg.identifier as CFString, 1, nil))
    CGImageDestinationAddImage(destination, image, captureProperties() as CFDictionary)
    #expect(CGImageDestinationFinalize(destination))
}

@Test @MainActor func photoImportUsesEmbeddedCaptureDateAndLeavesReceivedBytesUntouched() async throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: folder) }
    let image = folder.appendingPathComponent("received.jpg")
    try captureImage(image)
    let receivedAt = try #require(PhotosImporter.movieCreationDate("2026-12-01T12:28:08+09:00"))
    try FileManager.default.setAttributes([.creationDate: receivedAt, .modificationDate: receivedAt], ofItemAtPath: image.path)
    let original = try Data(contentsOf: image)
    let plan = PhotosImporter.Plan(source: image, resources: [.init(kind: .photo, url: image)])
    let date = try #require(await PhotosImporter.creationDate(for: plan))
    let expected = try #require(PhotosImporter.movieCreationDate("2026-11-27T14:46:33.320+09:00"))
    #expect(abs(date.timeIntervalSince(expected)) < 0.001)
    #expect(date != receivedAt)
    #expect(try Data(contentsOf: image) == original)
}

@Test @MainActor func livePhotoUsesStillCaptureDateBeforePairedMovie() async throws {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: folder) }
    let image = folder.appendingPathComponent("still.jpg")
    try captureImage(image)
    let movie = folder.appendingPathComponent("paired.mov")
    try Data("invalid paired video must not override still metadata".utf8).write(to: movie)
    let plan = PhotosImporter.Plan(source: folder, resources: [.init(kind: .photo, url: image), .init(kind: .pairedVideo, url: movie)])
    let actual = try #require(await PhotosImporter.creationDate(for: plan))
    let expected = try #require(PhotosImporter.movieCreationDate("2026-11-27T14:46:33.320+09:00"))
    #expect(abs(actual.timeIntervalSince(expected)) < 0.001)
}

@Test @MainActor func exifDateWithoutOffsetUsesTheSpecifiedLocalTimeZone() throws {
    let zone = try #require(TimeZone(secondsFromGMT: -5 * 3600))
    let date = PhotosImporter.imageCreationDate(captureProperties(offset: nil), defaultTimeZone: zone)
    let actual = try #require(date)
    let expected = try #require(PhotosImporter.movieCreationDate("2026-11-27T14:46:33.320-05:00"))
    #expect(abs(actual.timeIntervalSince(expected)) < 0.001)
}

@Test @MainActor func digitizedDateIsUsedWhenOriginalDateIsMissing() {
    let properties: [String: Any] = [kCGImagePropertyExifDictionary as String: [
        kCGImagePropertyExifDateTimeDigitized as String: "2026:11:27 14:46:33",
        kCGImagePropertyExifOffsetTimeDigitized as String: "+09:00"]]
    #expect(PhotosImporter.imageCreationDate(properties) == PhotosImporter.movieCreationDate("2026-11-27T14:46:33+09:00"))
}

@Test(arguments: ["2026:02:30 14:46:33", "0000:00:00 00:00:00", "not a date"])
@MainActor func invalidEmbeddedDatesAreNotInvented(_ value: String) {
    #expect(PhotosImporter.imageCreationDate(captureProperties(original: value)) == nil)
}

@Test @MainActor func receivedFileDateIsNotUsedWhenCaptureMetadataIsAbsent() async throws {
    let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".jpg")
    try Data("no capture metadata".utf8).write(to: file)
    defer { try? FileManager.default.removeItem(at: file) }
    #expect(await PhotosImporter.creationDate(for: .init(source: file, resources: [.init(kind: .photo, url: file)])) == nil)
}

@Test @MainActor func movieImportUsesQuickTimeCaptureDate() async throws {
    let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".mov")
    defer { try? FileManager.default.removeItem(at: file) }
    let writer = try AVAssetWriter(outputURL: file, fileType: .mov)
    let capture = AVMutableMetadataItem()
    capture.identifier = .quickTimeMetadataCreationDate
    capture.value = "2026-11-27T14:46:33+09:00" as NSString
    let location = AVMutableMetadataItem()
    location.identifier = .quickTimeMetadataLocationISO6709
    location.value = "+35.7000+139.7000+12.5/" as NSString
    writer.metadata = [capture, location]
    let input = AVAssetWriterInput(mediaType: .video, outputSettings: [AVVideoCodecKey: AVVideoCodecType.h264,
                                                                    AVVideoWidthKey: 16, AVVideoHeightKey: 16])
    let adapter = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input,
        sourcePixelBufferAttributes: [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32ARGB,
                                     kCVPixelBufferWidthKey as String: 16, kCVPixelBufferHeightKey as String: 16])
    writer.add(input)
    #expect(writer.startWriting())
    writer.startSession(atSourceTime: .zero)
    var buffer: CVPixelBuffer?
    #expect(CVPixelBufferCreate(kCFAllocatorDefault, 16, 16, kCVPixelFormatType_32ARGB, nil, &buffer) == kCVReturnSuccess)
    let pixel = try #require(buffer)
    for _ in 0..<1000 where !input.isReadyForMoreMediaData { await Task.yield() }
    #expect(adapter.append(pixel, withPresentationTime: .zero))
    input.markAsFinished()
    await writer.finishWriting()
    #expect(writer.status == .completed)
    let plan = PhotosImporter.Plan(source: file, resources: [.init(kind: .video, url: file)])
    #expect(await PhotosImporter.creationDate(for: plan) == PhotosImporter.movieCreationDate("2026-11-27T14:46:33+09:00"))
    #expect(await PhotosImporter.location(for: plan) == PhotosImporter.CaptureLocation(latitude: 35.7, longitude: 139.7, altitude: 12.5))
}

@Test @MainActor func androidMovieUserDataLocationRetainsItsCoordinates() {
    let text = Data("+35.7000+139.7000/".utf8)
    // ©xyz's length/language prefix is returned by AVFoundation as raw data.
    var data = Data([0, UInt8(text.count), 0x15, 0xC7])
    data.append(text)
    #expect(PhotosImporter.movieUserDataLocation(data) == PhotosImporter.CaptureLocation(latitude: 35.7, longitude: 139.7))
    #expect(PhotosImporter.movieUserDataLocation(Data(data.dropLast())) == nil)
}

@Test(arguments: ["+91.0+139.7/", "+35.7+181.0/", "not a location", "+35.7/", "NaN+139.7/"])
@MainActor func invalidVideoLocationsAreNotInvented(_ value: String) {
    #expect(PhotosImporter.iso6709Location(value) == nil)
}

@Test @MainActor func photoLocationRespectsSouthWestAndBelowSeaLevel() {
    let properties: [String: Any] = [kCGImagePropertyGPSDictionary as String: [
        kCGImagePropertyGPSLatitude as String: 35.7, kCGImagePropertyGPSLatitudeRef as String: "S",
        kCGImagePropertyGPSLongitude as String: 139.7, kCGImagePropertyGPSLongitudeRef as String: "W",
        kCGImagePropertyGPSAltitude as String: 10, kCGImagePropertyGPSAltitudeRef as String: 1]]
    #expect(PhotosImporter.imageLocation(properties) == PhotosImporter.CaptureLocation(latitude: -35.7, longitude: -139.7, altitude: -10))
    #expect(PhotosImporter.imageLocation([:]) == nil)
}
