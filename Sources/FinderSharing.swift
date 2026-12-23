// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import AppKit

@MainActor
struct FinderSharing {
    enum Status { case missing, needsSetup, ready }

    private let plugin: Bundle

    init?(host: Bundle) {
        guard let identifier = host.bundleIdentifier,
              let plugins = host.builtInPlugInsURL,
              let plugin = Bundle(url: plugins.appendingPathComponent("anDropShare.appex")),
              plugin.bundleIdentifier == identifier + ".Share",
              let info = plugin.object(forInfoDictionaryKey: "NSExtension") as? [String: Any],
              info["NSExtensionPointIdentifier"] as? String == "com.apple.share-services",
              let executable = plugin.executableURL,
              FileManager.default.isExecutableFile(atPath: executable.path) else { return nil }
        self.plugin = plugin
    }

    // Resolve by identifier so a Beta or another service with the same title cannot match.
    var status: Status {
        guard let id = plugin.bundleIdentifier else { return .missing }
        return NSSharingService(named: .init(id)) == nil ? .needsSetup : .ready
    }

    func registerIfNeeded(status: Status, defaults: UserDefaults = .standard,
                          register: @MainActor (URL) async -> Bool = registerPlugin) async {
        let key = "finderShareExtensionRegistered"
        guard !defaults.bool(forKey: key), status != .missing else { return }
        if status == .needsSetup {
            guard await register(plugin.bundleURL) else { return }
        }
        defaults.set(true, forKey: key)
    }

    // Register only our bundled extension. Never change the user's Share menu selection.
    private static func registerPlugin(at url: URL) async -> Bool {
        await withCheckedContinuation { continuation in
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/pluginkit")
            process.arguments = ["-a", url.path]
            process.terminationHandler = { task in
                continuation.resume(returning: task.terminationStatus == 0)
            }
            do { try process.run() }
            catch { continuation.resume(returning: false) }
        }
    }

    static func settingsURL(majorVersion: Int = ProcessInfo.processInfo.operatingSystemVersion.majorVersion) -> URL {
        let anchor = majorVersion >= 15 ? "extensionPointIdentifier=com.apple.share-services" : "Sharing"
        return URL(string: "x-apple.systempreferences:com.apple.ExtensionsPreferences?" + anchor)!
    }
}
