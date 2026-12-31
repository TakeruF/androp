// SPDX-License-Identifier: GPL-3.0-only
import Foundation

/// Scope the helper's old opt-in preference to one application session. A
/// confirmed registration in MiUnified is the only persistent startup signal.
/// Never migrate or change the settings used by older versions of anDrop.
nonisolated private final class XiaomiSessionPreferences: UserDefaults, @unchecked Sendable {
    private let domain = "anDrop.XiaomiSession." + UUID().uuidString

    override func object(forKey key: String) -> Any? { volatileDomain(forName: domain)[key] }
    override func bool(forKey key: String) -> Bool { object(forKey: key) as? Bool ?? false }
    override func set(_ value: Bool, forKey key: String) {
        setVolatileDomain([key: value], forName: domain)
    }
}

extension XiaomiSharing {
    static var unifiedAvailable: Bool {
        Bundle.main.object(forInfoDictionaryKey: "anDropXiaomiRegistration") as? Bool == true
    }

    static func unified(directory: URL? = nil, executable: URL? = nil) -> XiaomiSharing {
        // A sibling of Mi keeps the existing MiDelivery inbox. Neither the old
        // SDK profile nor the previous Keychain registration can sign us in.
        let profile = directory ?? FileManager.default.urls(for: .applicationSupportDirectory,
            in: .userDomainMask)[0].appendingPathComponent("anDrop/MiUnified", isDirectory: true)
        let preferences = XiaomiSessionPreferences()
        preferences.set(FileManager.default.fileExists(atPath: profile.appendingPathComponent("account").path),
                        forKey: "xiaomiCompatibilityEnabled")
        return XiaomiSharing(service: XiaomiService(executable: executable, directory: profile),
                             defaults: preferences)
    }

    var unifiedSignedIn: Bool { enabled && mode != nil }
    var restoringUnifiedAccount: Bool {
        enabled && phase.isEmpty && status.isEmpty && !allowsPublicDiscovery && !switching
    }

    func startUnifiedLogin() {
        guard !busy, !enrolling, !unifiedSignedIn, !restoringUnifiedAccount else { return }
        if !enabled { configure(true) }
        login()
    }

    func unlinkUnifiedAccount() {
        guard !busy, !enrolling else { return }
        stop(erase: true)
    }
}
