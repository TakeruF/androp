// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import AppKit
import UniformTypeIdentifiers

/// Recipient picker artwork from 图标2.svg, with ZIP details from 图标.svg.
@MainActor enum FileIcons {
    enum Kind: String {
        case document, presentation, spreadsheet, pdf, video
        case audio, generic, image, zip, archive, folder, apk
        case installer, windows, ios, harmony, ebook, code, font, contact, calendar
    }

    private static var images: [Kind: NSImage] = [:]

    static func image(for url: URL) -> NSImage {
        let values = try? url.resourceValues(forKeys: [.contentTypeKey, .isDirectoryKey, .isPackageKey])
        let ext = url.pathExtension.lowercased()
        let directory = values?.isDirectory ?? url.hasDirectoryPath
        if directory && (ext == "app" || values?.contentType?.conforms(to: .applicationBundle) == true) {
            return NSWorkspace.shared.icon(forFile: url.path)
        }
        let kind: Kind = directory && values?.isPackage != true
            ? .folder
            : Self.kind(extension: ext, type: values?.contentType ?? UTType(filenameExtension: ext))
        if let image = images[kind] { return image }
        guard let resource = Bundle.main.url(forResource: kind.rawValue, withExtension: "svg", subdirectory: "FileIcons"),
              let image = NSImage(contentsOf: resource), image.isValid else {
            return NSWorkspace.shared.icon(for: directory ? .folder : .data)
        }
        images[kind] = image
        return image
    }

    static func kind(extension ext: String, type: UTType?) -> Kind {
        // Resolve known formats even without a registered application.
        switch ext {
        case "apk", "aab", "apks", "xapk", "apkm": return .apk
        case "dmg", "pkg": return .installer
        case "exe", "msi": return .windows
        case "ipa": return .ios
        case "hap": return .harmony
        case "epub", "mobi", "azw3": return .ebook
        case "ttf", "otf": return .font
        case "vcf": return .contact
        case "ics": return .calendar
        case "pdf": return .pdf
        case "doc", "docx", "docm", "dot", "dotx", "pages", "odt", "rtf", "rtfd", "txt", "md": return .document
        case "xls", "xlsx", "xlsm", "xlsb", "numbers", "ods", "csv", "tsv": return .spreadsheet
        case "ppt", "pptx", "pptm", "pps", "ppsx", "key", "odp": return .presentation
        case "jpg", "jpeg", "png", "heic", "heif", "gif", "webp", "avif", "tif", "tiff", "bmp", "svg", "raw", "dng": return .image
        case "mp4", "mov", "m4v", "mkv", "avi", "webm", "mpg", "mpeg", "3gp", "mts": return .video
        case "mp3", "m4a", "aac", "wav", "flac", "aiff", "aif", "ogg", "opus", "wma": return .audio
        case "zip": return .zip
        case "7z", "rar", "tar", "gz", "bz2", "xz", "tgz", "zst": return .archive
        case "swift", "py", "js", "jsx", "ts", "tsx", "json", "html", "htm", "css", "scss", "xml", "yaml", "yml", "toml", "sh", "zsh", "bash", "c", "h", "cpp", "hpp", "rs", "go", "java", "kt", "kts", "rb", "php", "sql": return .code
        default: break
        }
        guard let type else { return .generic }
        if type.conforms(to: .pdf) { return .pdf }
        if type.conforms(to: .spreadsheet) { return .spreadsheet }
        if type.conforms(to: .presentation) { return .presentation }
        if type.conforms(to: .image) { return .image }
        if type.conforms(to: .movie) { return .video }
        if type.conforms(to: .audio) { return .audio }
        if type == .zip { return .zip }
        if type.conforms(to: .archive) { return .archive }
        if type.conforms(to: .font) { return .font }
        if type.conforms(to: .sourceCode) || type.conforms(to: .script) { return .code }
        if type.conforms(to: .text) { return .document }
        return .generic
    }
}
