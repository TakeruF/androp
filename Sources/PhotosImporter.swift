// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import Foundation
import AVFoundation
import CoreLocation
import Darwin
import ImageIO
import Photos
import UniformTypeIdentifiers

@MainActor
enum PhotosImporter {
    enum Failure: Error, Equatable {
        case invalidPackage
        case permissionDenied
        case importFailed
    }

    struct Resource: Sendable, Equatable {
        enum Kind: Sendable, Equatable {
            case photo, video, pairedVideo

            nonisolated var resourceType: PHAssetResourceType {
                switch self {
                case .photo: .photo
                case .video: .video
                case .pairedVideo: .pairedVideo
                }
            }
        }
        let kind: Kind
        let url: URL
    }

    struct Plan: Sendable, Equatable {
        let source: URL
        let resources: [Resource]
        var retainedOriginal: URL? = nil
    }

    /// Capture the exact received files before Photos starts copying them.
    /// A changed/replaced file is kept, and package cleanup never recurses
    /// into an unexpected file added while the import was running.
    struct OriginalsSnapshot {
        struct Item {
            let url: URL
            let type: FileAttributeType
            let device: UInt64
            let inode: UInt64
            let size: UInt64
            let modified: Date

            init?(_ url: URL, type: FileAttributeType) {
                guard let attributes = try? FileManager.default.attributesOfItem(atPath: url.path),
                      attributes[.type] as? FileAttributeType == type,
                      let device = attributes[.systemNumber] as? NSNumber,
                      let inode = attributes[.systemFileNumber] as? NSNumber,
                      let size = attributes[.size] as? NSNumber,
                      let modified = attributes[.modificationDate] as? Date else { return nil }
                self.url = url; self.type = type; self.device = device.uint64Value
                self.inode = inode.uint64Value; self.size = size.uint64Value; self.modified = modified
            }
            func matches(identityOnly: Bool = false) -> Bool {
                guard let current = Item(url, type: type), current.device == device, current.inode == inode else { return false }
                return identityOnly || (current.size == size && current.modified == modified)
            }
        }
        let files: [Item]
        let directory: Item?
        let complete: Bool

        init(plan: Plan) {
            var urls = plan.resources.map(\.url)
            let isPackage = plan.resources.contains { $0.kind == .pairedVideo }
            directory = isPackage ? Item(plan.source, type: .typeDirectory) : nil
            if isPackage { urls.append(plan.source.appendingPathComponent("metadata.plist")) }
            var valid = !isPackage || directory != nil
            if let original = plan.retainedOriginal, FileManager.default.fileExists(atPath: original.path) {
                if original.deletingLastPathComponent().resolvingSymlinksInPath().path == plan.source.deletingLastPathComponent().resolvingSymlinksInPath().path {
                    urls.append(original)
                } else { valid = false }
            }
            let unique = Set(urls)
            files = unique.compactMap { Item($0, type: .typeRegular) }
            complete = valid && files.count == unique.count
        }

        func remove() -> Bool {
            guard complete, files.allSatisfy({ $0.matches() }) else { return false }
            if let directory {
                guard directory.matches(identityOnly: true),
                      let children = try? FileManager.default.contentsOfDirectory(at: directory.url, includingPropertiesForKeys: nil),
                      Set(children.map(\.lastPathComponent)) == Set(files.filter { $0.url.deletingLastPathComponent().path == directory.url.path }.map { $0.url.lastPathComponent })
                else { return false }
            }
            var removed = true
            for file in files {
                guard file.matches() else { removed = false; continue }
                do { try FileManager.default.removeItem(at: file.url) }
                catch { removed = false }
            }
            if let directory {
                // rmdir refuses nonempty directories, including newly added
                // files; never recursively delete the package after import.
                if !directory.matches(identityOnly: true) || rmdir(directory.url.path) != 0 { removed = false }
            }
            return removed
        }
    }

    nonisolated struct CaptureLocation: Sendable, Equatable {
        let latitude: Double
        let longitude: Double
        let altitude: Double?

        init?(latitude: Double, longitude: Double, altitude: Double? = nil) {
            guard latitude.isFinite, longitude.isFinite,
                  (-90...90).contains(latitude), (-180...180).contains(longitude) else { return nil }
            self.latitude = latitude
            self.longitude = longitude
            self.altitude = altitude.flatMap { $0.isFinite ? $0 : nil }
        }
    }

    struct Result: Equatable {
        var importedCount = 0
        var failedCount = 0
        var remainingCount = 0
        var wasStopped = false
        var originalsRetained = false
    }

    struct Progress: Codable, Equatable, Sendable {
        enum Phase: String, Codable, Sendable { case queued, importing, finished, stopped, permissionDenied }
        var phase: Phase = .queued
        var importedCount = 0
        var failedCount = 0
        var totalCount = 0
        var originalsRetained: Bool? = nil
        var processedCount: Int { importedCount + failedCount }
        var active: Bool { phase == .queued || phase == .importing }
        var fraction: Double? { totalCount > 0 ? min(1, Double(processedCount) / Double(totalCount)) : nil }

        func label(chinese: Bool) -> String {
            let text = switch phase {
            case .queued: chinese ? "等待导入“照片” · \(totalCount) 项" : "Waiting to add to Photos · \(totalCount) items"
            case .importing: chinese ? "正在导入“照片” · \(processedCount)/\(totalCount)" : "Adding to Photos · \(processedCount)/\(totalCount)"
            case .stopped: chinese ? "照片导入已停止 · 已添加 \(importedCount)，失败 \(failedCount)，剩余 \(max(0, totalCount - processedCount))" : "Photos import stopped · \(importedCount) added, \(failedCount) failed, \(max(0, totalCount - processedCount)) remaining"
            case .permissionDenied: chinese ? "照片导入已停止 · 需要照片图库许可" : "Photos import stopped · Photos permission required"
            case .finished:
                if failedCount > 0 {
                    chinese ? "照片导入结果 · 已添加 \(importedCount)，失败 \(failedCount)" : "Photos · \(importedCount) added, \(failedCount) failed"
                } else {
                    chinese ? "已添加到“照片” · \(importedCount) 项" : "Added to Photos · \(importedCount) items"
                }
            }
            return originalsRetained == true && !active
                ? text + (chinese ? "\n部分原始文件未能移除，可在保存文件夹中查看。" : "\nSome originals could not be removed. You can find them in the save folder.")
                : text
        }
    }

    // Tests replace only the OS boundary, without changing a personal library.
    struct Dependencies {
        var authorize: @MainActor () async -> PHAuthorizationStatus
        var create: @MainActor (Plan) async throws -> Void
        var status: @MainActor () -> PHAuthorizationStatus = { PHPhotoLibrary.authorizationStatus(for: .addOnly) }
        var removeOriginals: @MainActor (OriginalsSnapshot) -> Bool = { _ in true }

        static var system: Self {
            Self(authorize: {
                let status = PHPhotoLibrary.authorizationStatus(for: .addOnly)
                return status == .notDetermined ? await PHPhotoLibrary.requestAuthorization(for: .addOnly) : status
            }, create: { plan in
                guard PHAssetCreationRequest.supportsAssetResourceTypes(plan.resources.map {
                    NSNumber(value: $0.kind.resourceType.rawValue)
                }) else { throw Failure.importFailed }
                let capturedAt = await creationDate(for: plan)
                let coordinates = await location(for: plan)
                // PhotoKit invokes this block on its own serial queue. Keep it
                // Sendable so it cannot inherit the caller's MainActor isolation.
                try await PHPhotoLibrary.shared().performChanges { @Sendable in
                    // A separate transaction per asset prevents one unsupported
                    // or corrupt file from failing the rest of a mixed batch.
                    // Both Live Photo resources belong to the same asset.
                    let asset = PHAssetCreationRequest.forAsset()
                    // Adding file resources alone can use the received file's
                    // creation date instead of the embedded capture date.
                    if let capturedAt { asset.creationDate = capturedAt }
                    if let coordinates {
                        asset.location = CLLocation(coordinate: CLLocationCoordinate2D(latitude: coordinates.latitude, longitude: coordinates.longitude),
                            altitude: coordinates.altitude ?? 0, horizontalAccuracy: -1, verticalAccuracy: -1,
                            timestamp: capturedAt ?? Date())
                    }
                    for resource in plan.resources {
                        let options = PHAssetResourceCreationOptions()
                        options.shouldMoveFile = false
                        asset.addResource(with: resource.kind.resourceType, fileURL: resource.url, options: options)
                    }
                }
            }, removeOriginals: { $0.remove() })
        }
    }

    static func creationDate(for plan: Plan) async -> Date? {
        // The still is authoritative for a Live Photo; the paired movie may
        // have been remuxed later. Never infer capture time from a filename or
        // the received file's creation/modification date.
        for resource in plan.resources where resource.kind == .photo {
            guard let source = CGImageSourceCreateWithURL(resource.url as CFURL, nil),
                  CGImageSourceGetCount(source) > 0,
                  let properties = CGImageSourceCopyPropertiesAtIndex(source, CGImageSourceGetPrimaryImageIndex(source), nil) as? [String: Any]
            else { continue }
            if let date = imageCreationDate(properties) { return date }
        }
        for resource in plan.resources where resource.kind != .photo {
            let asset = AVURLAsset(url: resource.url)
            if let item = try? await asset.load(.creationDate) {
                if let date = try? await item.load(.dateValue) { return date }
                if let value = try? await item.load(.stringValue), let date = movieCreationDate(value) { return date }
            }
        }
        return nil
    }

    static func imageCreationDate(_ properties: [String: Any], defaultTimeZone: TimeZone = .current) -> Date? {
        let exif = properties[kCGImagePropertyExifDictionary as String] as? [String: Any] ?? [:]
        let tiff = properties[kCGImagePropertyTIFFDictionary as String] as? [String: Any] ?? [:]
        let candidates = [
            (exif[kCGImagePropertyExifDateTimeOriginal as String], exif[kCGImagePropertyExifOffsetTimeOriginal as String], exif[kCGImagePropertyExifSubsecTimeOriginal as String]),
            (exif[kCGImagePropertyExifDateTimeDigitized as String], exif[kCGImagePropertyExifOffsetTimeDigitized as String], exif[kCGImagePropertyExifSubsecTimeDigitized as String]),
            (tiff[kCGImagePropertyTIFFDateTime as String], exif[kCGImagePropertyExifOffsetTime as String], exif[kCGImagePropertyExifSubsecTime as String])
        ]
        for (value, offset, fraction) in candidates {
            guard let value = value as? String,
                  value.range(of: #"^\d{4}:\d{2}:\d{2} \d{2}:\d{2}:\d{2}$"#, options: .regularExpression) != nil else { continue }
            let zone: TimeZone
            if let offset = offset as? String {
                guard offset.range(of: #"^[+-]\d{2}:\d{2}$"#, options: .regularExpression) != nil,
                      let hours = Int(offset.dropFirst().prefix(2)), let minutes = Int(offset.suffix(2)),
                      hours <= 14, minutes < 60, hours != 14 || minutes == 0,
                      let explicitZone = TimeZone(secondsFromGMT: (offset.hasPrefix("-") ? -1 : 1) * (hours * 3600 + minutes * 60))
                else { continue }
                zone = explicitZone
            } else { zone = defaultTimeZone }
            let formatter = DateFormatter()
            formatter.locale = Locale(identifier: "en_US_POSIX")
            formatter.calendar = Calendar(identifier: .gregorian)
            formatter.timeZone = zone
            formatter.dateFormat = "yyyy:MM:dd HH:mm:ss"
            formatter.isLenient = false
            guard let date = formatter.date(from: value) else { continue }
            if let fraction = fraction as? String, !fraction.isEmpty,
               fraction.allSatisfy({ $0.isASCII && $0.isNumber }),
               let seconds = Double("0." + fraction.prefix(9)) {
                return date.addingTimeInterval(seconds)
            }
            return date
        }
        return nil
    }

    static func location(for plan: Plan) async -> CaptureLocation? {
        for resource in plan.resources where resource.kind == .photo {
            guard let source = CGImageSourceCreateWithURL(resource.url as CFURL, nil), CGImageSourceGetCount(source) > 0,
                  let properties = CGImageSourceCopyPropertiesAtIndex(source, CGImageSourceGetPrimaryImageIndex(source), nil) as? [String: Any]
            else { continue }
            if let location = imageLocation(properties) { return location }
        }
        for resource in plan.resources where resource.kind != .photo {
            let asset = AVURLAsset(url: resource.url)
            guard let formats = try? await asset.load(.availableMetadataFormats) else { continue }
            for format in formats {
                guard let items = try? await asset.loadMetadata(for: format) else { continue }
                for item in items {
                    let identifier = item.identifier
                    let raw = identifier?.rawValue.lowercased()
                    guard identifier == .quickTimeMetadataLocationISO6709 || identifier == .quickTimeUserDataLocationISO6709 ||
                          identifier == .commonIdentifierLocation || raw == "uiso/%a9xyz" else { continue }
                    if let value = try? await item.load(.stringValue), let location = iso6709Location(value) { return location }
                    // Android MP4 files can expose ©xyz as ISO user data, with
                    // a two-byte text length and two-byte language header.
                    if let data = try? await item.load(.dataValue), let location = movieUserDataLocation(data) { return location }
                }
            }
        }
        return nil
    }

    static func imageLocation(_ properties: [String: Any]) -> CaptureLocation? {
        guard let gps = properties[kCGImagePropertyGPSDictionary as String] as? [String: Any],
              var latitude = (gps[kCGImagePropertyGPSLatitude as String] as? NSNumber)?.doubleValue,
              var longitude = (gps[kCGImagePropertyGPSLongitude as String] as? NSNumber)?.doubleValue else { return nil }
        if (gps[kCGImagePropertyGPSLatitudeRef as String] as? String)?.uppercased() == "S" { latitude = -abs(latitude) }
        if (gps[kCGImagePropertyGPSLongitudeRef as String] as? String)?.uppercased() == "W" { longitude = -abs(longitude) }
        var altitude = (gps[kCGImagePropertyGPSAltitude as String] as? NSNumber)?.doubleValue
        if (gps[kCGImagePropertyGPSAltitudeRef as String] as? NSNumber)?.intValue == 1 { altitude = altitude.map { -abs($0) } }
        return CaptureLocation(latitude: latitude, longitude: longitude, altitude: altitude)
    }

    static func iso6709Location(_ value: String) -> CaptureLocation? {
        guard value.utf8.count <= 256,
              let expression = try? NSRegularExpression(pattern: #"^([+-]\d{2}(?:\.\d+)?)([+-]\d{3}(?:\.\d+)?)([+-]\d+(?:\.\d+)?)?/?$"#),
              let match = expression.firstMatch(in: value, range: NSRange(value.startIndex..., in: value)),
              let latitudeRange = Range(match.range(at: 1), in: value), let longitudeRange = Range(match.range(at: 2), in: value),
              let latitude = Double(value[latitudeRange]), let longitude = Double(value[longitudeRange]) else { return nil }
        let altitude = Range(match.range(at: 3), in: value).flatMap { Double(value[$0]) }
        return CaptureLocation(latitude: latitude, longitude: longitude, altitude: altitude)
    }

    static func movieUserDataLocation(_ data: Data) -> CaptureLocation? {
        guard data.count <= 1024 else { return nil }
        if let text = String(data: data, encoding: .utf8), let location = iso6709Location(text) { return location }
        guard data.count >= 4 else { return nil }
        let bytes = [UInt8](data)
        let length = Int(bytes[0]) * 256 + Int(bytes[1])
        guard length > 0, length <= bytes.count - 4,
              let text = String(bytes: bytes[4..<(4 + length)], encoding: .utf8) else { return nil }
        return iso6709Location(text)
    }

    static func movieCreationDate(_ value: String) -> Date? {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = formatter.date(from: value) { return date }
        formatter.formatOptions = [.withInternetDateTime]
        return formatter.date(from: value)
    }

    static func isAuthorized(_ status: PHAuthorizationStatus) -> Bool { status == .authorized || status == .limited }

    static func importReceived(files: [[String: Any]], enabled: Bool,
                               using dependencies: Dependencies = .system,
                               shouldContinue: @MainActor () -> Bool = { true },
                               progress: @MainActor (Progress) -> Void = { _ in }) async throws -> Result {
        guard enabled else { return Result() }
        let selection = selection(for: files)
        var result = Result(failedCount: selection.failedCount)
        let total = selection.plans.count + selection.failedCount
        func report(_ phase: Progress.Phase) {
            progress(Progress(phase: phase, importedCount: result.importedCount, failedCount: result.failedCount, totalCount: total,
                              originalsRetained: result.originalsRetained))
        }
        func stop() -> Result {
            result.remainingCount = max(0, total - result.importedCount - result.failedCount)
            result.wasStopped = true
            report(.stopped)
            return result
        }
        guard !selection.plans.isEmpty else { report(.finished); return result }
        guard shouldContinue() else { return stop() }
        let status = await dependencies.authorize()
        guard shouldContinue() else { return stop() }
        guard isAuthorized(status) else { throw Failure.permissionDenied }
        report(.importing)
        for plan in selection.plans {
            // Finish an in-flight PhotoKit transaction, then honor OFF/Stop
            // before starting another asset. Never roll back imported assets.
            guard shouldContinue() else { return stop() }
            do {
                let originals = OriginalsSnapshot(plan: plan)
                try await dependencies.create(plan)
                result.importedCount += 1
                // Only a confirmed PhotoKit success authorizes removing the
                // received copy. Failure, cancellation and unstarted items keep it.
                if !dependencies.removeOriginals(originals) { result.originalsRetained = true }
            } catch {
                result.failedCount += 1
            }
            report(.importing)
        }
        report(.finished)
        return result
    }

    static func selection(for files: [[String: Any]]) -> (plans: [Plan], failedCount: Int, hasOtherFiles: Bool) {
        var result: [Plan] = []
        var seen = Set<URL>()
        var originals = Set<URL>()
        var failedCount = 0
        var hasOtherFiles = false
        for file in files where file["kind"] as? String == "live_photo" {
            do {
                for var plan in try livePhotoPlans(for: [file]) where seen.insert(plan.source).inserted {
                    plan.retainedOriginal = localURL(file["original_path"])
                    result.append(plan)
                    // A converted Motion Photo retains its downloaded original.
                    // Import the validated pair once, without another still asset.
                    if let original = localURL(file["original_path"]) { originals.insert(original.resolvingSymlinksInPath()) }
                }
            } catch { failedCount += 1 }
        }
        for file in files where file["kind"] as? String != "live_photo" {
            guard let url = localURL(file["path"]) else { hasOtherFiles = true; continue }
            let canonical = url.resolvingSymlinksInPath()
            // A retained Motion Photo/transport original belongs to its Live
            // Photo, even when its original extension is not an image type.
            guard !originals.contains(canonical) else { continue }
            guard let type = UTType(filenameExtension: url.pathExtension),
                  type != .svg, type != .pdf else { hasOtherFiles = true; continue }
            let kind: Resource.Kind
            if type.conforms(to: .image) { kind = .photo }
            else if type.conforms(to: .movie) { kind = .video }
            else { hasOtherFiles = true; continue }
            guard seen.insert(canonical).inserted else { continue }
            guard isType(url, .typeRegular) else { failedCount += 1; continue }
            result.append(Plan(source: canonical, resources: [Resource(kind: kind, url: canonical)]))
        }
        return (result, failedCount, hasOtherFiles)
    }

    /// Only locally generated, PhotoKit-validated packages carry this marker.
    /// An arbitrary received .pvt path never authorizes package traversal.
    static func livePhotoPlans(for files: [[String: Any]]) throws -> [Plan] {
        var packages = Set<URL>()
        var result: [Plan] = []
        for file in files where file["kind"] as? String == "live_photo" {
            guard let path = file["path"] as? String, path.hasPrefix("/"), !path.contains("\0") else {
                throw Failure.invalidPackage
            }
            let package = URL(fileURLWithPath: path, isDirectory: true).standardizedFileURL
            guard package.pathExtension.lowercased() == "pvt", isType(package, .typeDirectory) else {
                throw Failure.invalidPackage
            }
            let canonical = package.resolvingSymlinksInPath()
            guard packages.insert(canonical).inserted else { continue }
            result.append(try plan(for: canonical))
        }
        return result
    }

    private static func isType(_ url: URL, _ expected: FileAttributeType) -> Bool {
        // FileManager's attributesOfItem uses the link itself; a symlink never
        // passes as either a regular resource or a package directory.
        (try? FileManager.default.attributesOfItem(atPath: url.path)[.type] as? FileAttributeType) == expected
    }

    private static func plan(for package: URL) throws -> Plan {
        do {
            let children = try FileManager.default.contentsOfDirectory(at: package, includingPropertiesForKeys: nil)
            guard children.count == 3, children.allSatisfy({ isType($0, .typeRegular) }) else {
                throw Failure.invalidPackage
            }
            let images = children.filter { ["jpg", "jpeg", "heic", "heif"].contains($0.pathExtension.lowercased()) }
            let videos = children.filter { $0.pathExtension.lowercased() == "mov" }
            guard images.count == 1, videos.count == 1, let image = images.first, let video = videos.first,
                  image.deletingPathExtension().lastPathComponent == video.deletingPathExtension().lastPathComponent else {
                throw Failure.invalidPackage
            }
            let stem = image.deletingPathExtension().lastPathComponent
            guard stem.hasPrefix("anDrop-"), UUID(uuidString: String(stem.dropFirst(7))) != nil else {
                throw Failure.invalidPackage
            }
            guard let metadata = children.first(where: { $0.lastPathComponent == "metadata.plist" }),
                  let attributes = try? FileManager.default.attributesOfItem(atPath: metadata.path),
                  let metadataSize = attributes[.size] as? NSNumber, metadataSize.int64Value <= 65_536 else {
                throw Failure.invalidPackage
            }
            let data = try Data(contentsOf: metadata)
            let values = try PropertyListSerialization.propertyList(from: data, format: nil) as? [String: String]
            guard values?["PFVideoComplementMetadataVersionKey"] == "1" else { throw Failure.invalidPackage }
            return Plan(source: package, resources: [Resource(kind: .photo, url: image.resolvingSymlinksInPath()),
                                                     Resource(kind: .pairedVideo, url: video.resolvingSymlinksInPath())])
        } catch {
            throw Failure.invalidPackage
        }
    }

    private static func localURL(_ value: Any?) -> URL? {
        guard let path = value as? String, path.hasPrefix("/"), !path.contains("\0") else { return nil }
        return URL(fileURLWithPath: path).standardizedFileURL
    }

    static func message(for error: Error) -> String {
        switch error as? Failure {
        case .permissionDenied:
            L("The received files are saved. Allow anDrop to add photos and videos in System Settings → Privacy & Security → Photos.",
              "收到的文件已保存。请在“系统设置 → 隐私与安全性 → 照片”中允许 anDrop 添加照片和视频。")
        default:
            L("Some photos or videos could not be added to Photos. Those originals remain in the save folder for manual import.",
              "部分照片或视频无法添加到“照片”，这些原始文件仍保存在接收文件夹，可手动导入。")
        }
    }
}
