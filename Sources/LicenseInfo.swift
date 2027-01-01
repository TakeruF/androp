// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026-2027 anDrop contributors

import AppKit
import SwiftUI

/// Licenses and source code of exactly this build. The build writes Source.json.
@MainActor enum LicenseInfo {
    private struct Source: Decodable { let page: URL }

    /// Some builds do not include the Xiaomi helper. Never claim that they do.
    static let includesMi = FileManager.default.isExecutableFile(
        atPath: Bundle.main.bundleURL.appendingPathComponent("Contents/MacOS/anDropMi").path)

    static var licenses: String {
        "anDrop — GPL-3.0-only" + (includesMi ? "\nanDropMi — AGPL-3.0-only" : "")
    }

    static let sourcePage: URL = {
        guard let file = Bundle.main.url(forResource: "Source", withExtension: "json"),
              let source = try? JSONDecoder().decode(Source.self, from: Data(contentsOf: file)),
              source.page.scheme == "https"
        else { return URL(string: "https://github.com/TakeruF/androp")! }
        return source.page
    }()

    static func showLicenses() {
        reveal(["LICENSE", "NOTICE.md", "NOTICE.en.md", "Mi-AGPL.txt", "Mi-Notice.md", "Mi-source.zip", "ThirdPartyNotices"])
    }

    static func showMiLicenses() { reveal(["Mi-AGPL.txt", "Mi-Notice.md", "Mi-source.zip"]) }

    static func showSource() { NSWorkspace.shared.open(sourcePage) }

    private static func reveal(_ names: [String]) {
        guard let resources = Bundle.main.resourceURL else { return }
        NSWorkspace.shared.activateFileViewerSelecting(names.map(resources.appendingPathComponent)
            .filter { FileManager.default.fileExists(atPath: $0.path) })
    }
}

/// Shown below the Xiaomi account settings, next to the feature that uses the helper.
struct MiLicenseLinks: View {
    var body: some View {
        if LicenseInfo.includesMi {
            HStack(spacing: 14) {
                Text(L("Uses anDropMi (AGPL-3.0-only)", "使用 anDropMi 组件（AGPL-3.0-only）"))
                    .foregroundStyle(.secondary)
                Button(L("Licenses…", "许可证…"), action: LicenseInfo.showMiLicenses)
                    .accessibilityLabel(L("anDropMi Licenses", "anDropMi 许可证"))
                Button(L("Source Code…", "源代码…"), action: LicenseInfo.showSource)
                    .accessibilityLabel(L("anDropMi Source Code", "anDropMi 源代码"))
            }
            .buttonStyle(.link)
            .font(.caption)
        }
    }
}
