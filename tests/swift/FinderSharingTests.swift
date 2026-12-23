// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import Foundation
import Testing
@testable import anDropIdentity

@MainActor
private struct FinderSharingTests {
    func withHost(pluginID: String = "org.androp.test.beta.Share",
                  _ check: @MainActor (Bundle, URL, UserDefaults) async throws -> Void) async throws {
        let name = UUID().uuidString
        let app = FileManager.default.temporaryDirectory.appendingPathComponent(name + ".app")
        let plugin = app.appendingPathComponent("Contents/PlugIns/anDropShare.appex")
        let executable = plugin.appendingPathComponent("Contents/MacOS/anDropShare")
        let defaults = try #require(UserDefaults(suiteName: name))
        defer {
            defaults.removePersistentDomain(forName: name)
            try? FileManager.default.removeItem(at: app)
        }
        try FileManager.default.createDirectory(at: executable.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data().write(to: executable)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: executable.path)
        func write(_ info: [String: Any], to bundle: URL) throws {
            let data = try PropertyListSerialization.data(fromPropertyList: info, format: .xml, options: 0)
            try data.write(to: bundle.appendingPathComponent("Contents/Info.plist"))
        }
        try write(["CFBundleIdentifier": "org.androp.test.beta", "CFBundlePackageType": "APPL"], to: app)
        try write(["CFBundleIdentifier": pluginID, "CFBundlePackageType": "XPC!",
                   "CFBundleExecutable": "anDropShare",
                   "NSExtension": ["NSExtensionPointIdentifier": "com.apple.share-services"]], to: plugin)
        try await check(#require(Bundle(url: app)), plugin, defaults)
    }

    @Test func registrationRetriesFailureButNeverOverridesLaterOptOut() async throws {
        try await withHost { host, expected, defaults in
            let sharing = try #require(FinderSharing(host: host))
            var calls = 0
            for _ in 0..<3 {
                await sharing.registerIfNeeded(status: .needsSetup, defaults: defaults) { url in
                    #expect(url.path == expected.path)
                    calls += 1
                    return calls > 1
                }
            }
            #expect(calls == 2)
        }
    }

    @Test func alreadyEnabledAtUpgradeThenDisabled() async throws {
        try await withHost { host, _, defaults in
            let sharing = try #require(FinderSharing(host: host))
            for status in [FinderSharing.Status.ready, .needsSetup] {
                await sharing.registerIfNeeded(status: status, defaults: defaults) { _ in
                    Issue.record("Unexpected registration")
                    return false
                }
            }
        }
    }

    @Test func betaCannotRegisterProductionExtension() async throws {
        try await withHost(pluginID: "org.androp.test.Share") { host, _, _ in
            #expect(FinderSharing(host: host) == nil)
        }
    }

    @Test(arguments: [12, 14, 15, 26, 27])
    func opensSharingPane(major: Int) {
        let url = FinderSharing.settingsURL(majorVersion: major)
        #expect(url.scheme == "x-apple.systempreferences")
        #expect(url.path == "com.apple.ExtensionsPreferences")
        #expect(url.query == (major >= 15 ? "extensionPointIdentifier=com.apple.share-services" : "Sharing"))
    }
}
