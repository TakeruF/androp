// SPDX-License-Identifier: GPL-3.0-only
import Foundation

/// Each launch uses a fresh model and the child in check_unified.py. Only the
/// synthetic application-support directory survives a launch boundary.
@main struct UnifiedCheck {
    @MainActor static func main() async throws {
        let root = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
        let action = CommandLine.arguments[2]
        let profile = root.appendingPathComponent("MiUnified", isDirectory: true)
        let account = profile.appendingPathComponent("account")
        let legacy = root.appendingPathComponent("Mi/account")
        let helper = root.deletingLastPathComponent().appendingPathComponent("mock")
        let sharing = XiaomiSharing.unified(directory: profile, executable: helper)

        func checkLegacy() throws {
            let contents = try String(contentsOf: legacy, encoding: .utf8)
            precondition(contents == "111111", "The previous Xiaomi profile changed")
        }

        func setSnapshot(_ state: String) throws {
            try state.write(to: root.appendingPathComponent("snapshot"), atomically: true, encoding: .utf8)
        }

        func waitFor(_ description: String, until matches: () -> Bool) async throws {
            for _ in 0..<300 {
                if matches() { return }
                sharing.refresh()
                try await Task.sleep(for: .milliseconds(15))
            }
            fatalError("Timed out waiting for \(description) during \(action), phase \(sharing.phase)")
        }

        func checkReady() async throws {
            try await waitFor("authenticated discovery") {
                sharing.unifiedSignedIn && sharing.phase == "ready" && sharing.peers.count == 2 && !sharing.busy
            }
            precondition(sharing.qr == nil && !sharing.allowsPublicDiscovery)
            precondition(Set(sharing.peers.map(\.name)) == ["Phone", "Tablet"])
            precondition(sharing.peers.allSatisfy { $0.id.hasPrefix("mi-account:") })
            let value = try String(contentsOf: account, encoding: .utf8)
            precondition(value == "222222")
            try checkLegacy()
        }

        try checkLegacy()
        sharing.refresh()
        switch action {
        case "cancel", "login":
            // Deliberately do not configure the old compatibility switch.
            precondition(!sharing.enabled && !sharing.unifiedSignedIn && sharing.peers.isEmpty)
            sharing.startUnifiedLogin()
            sharing.startUnifiedLogin()  // a second click during startup
            try await waitFor("QR") { sharing.phase == "scan" && sharing.qr != nil }
            precondition(!sharing.unifiedSignedIn && sharing.peers.isEmpty)
            if action == "cancel" {
                sharing.cancelScan()
                try await waitFor("cancel") { !sharing.switching && !sharing.enrolling && sharing.qr == nil }
                precondition(!sharing.unifiedSignedIn && sharing.peers.isEmpty)
                precondition(!FileManager.default.fileExists(atPath: account.path))
            } else {
                try setSnapshot("register")
                try await waitFor("registration") { sharing.phase == "register" }
                precondition(!sharing.unifiedSignedIn && sharing.peers.isEmpty)
                try setSnapshot("online")
                try await checkReady()
            }

        case "restore":
            // There is no login call on this path, even after losing discovery.
            try await checkReady()
            try setSnapshot("offline")
            try await waitFor("offline") { sharing.peers.isEmpty }
            precondition(!sharing.allowsPublicDiscovery && sharing.qr == nil)
            try setSnapshot("broken")
            try await waitFor("unavailable account") { sharing.phase == "broken" }
            precondition(sharing.peers.isEmpty && !sharing.allowsPublicDiscovery)
            try setSnapshot("receiving")
            try await waitFor("active receive") { sharing.receiving && sharing.busy }
            sharing.unlinkUnifiedAccount()
            precondition(!sharing.switching && sharing.unifiedSignedIn)
            try setSnapshot("online")
            try await checkReady()
            sharing.unlinkUnifiedAccount()
            try await waitFor("unlink") {
                !sharing.switching && !sharing.unifiedSignedIn && sharing.peers.isEmpty &&
                    !FileManager.default.fileExists(atPath: account.path)
            }
            precondition(sharing.allowsPublicDiscovery)

        case "unlinked":
            precondition(!sharing.enabled && !sharing.unifiedSignedIn && sharing.peers.isEmpty)
            precondition(!FileManager.default.fileExists(atPath: account.path))
        default:
            fatalError("Unexpected test step")
        }
        try checkLegacy()
    }
}
