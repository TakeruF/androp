// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

// Runs outside App Sandbox because launchctl cannot reach another vendor's
// job from inside it. It handles no network data, files or user input.
import Foundation
import Security

private enum Job {
    #if VIVO_SUITE_TEST
    // Only the isolated helper test compiles this stand-in.
    static let label = "com.takeruf.anDrop.test.vivo-stand-in"
    static let plist = Bundle.main.object(forInfoDictionaryKey: "StandInPlist") as? String ?? ""
    static let owner = getuid()
    #else
    static let label = "com.vivo.pcsuite.ConnService"
    static let plist = "/Library/LaunchAgents/com.vivo.pcsuite.VivoConnService.plist"
    static let owner: uid_t = 0
    #endif
    static let domain = "gui/\(getuid())"
    static var target: String { domain + "/" + label }
}

private final class Service: NSObject, VivoSuiteControl, NSXPCListenerDelegate, @unchecked Sendable {
    // One launchd change at a time, including across a reconnecting host.
    private let queue = DispatchQueue(label: "vivo-suite")
    private let requirement: String
    // launchd may otherwise retire this helper together with a dead host.
    private var paused = false {
        didSet {
            if paused && !oldValue { xpc_transaction_begin() }
            if !paused && oldValue { xpc_transaction_end() }
        }
    }

    init(requirement: String) { self.requirement = requirement }

    func status(reply: @escaping @Sendable (String) -> Void) {
        queue.async {
            let result: VivoSuiteReply = Self.loaded ? .running : Self.installed ? .stopped : .absent
            // A manual restart or uninstall ends our ownership of this pause.
            if result != .stopped { self.paused = false }
            reply(result.rawValue)
        }
    }

    func pause(reply: @escaping @Sendable (String) -> Void) {
        queue.async {
            // Already off, by the user's own choice. There is nothing to restore.
            guard Self.loaded else { reply(VivoSuiteReply.absent.rawValue); return }
            // Never stop a job that we could not start again.
            guard Self.installed else { reply(VivoSuiteReply.failed.rawValue); return }
            self.paused = true
            Self.launchctl("bootout", Job.target)
            // bootout can return before the job has left its ports.
            let stopped = Self.wait(12) { !Self.loaded }
            if !stopped { self.paused = false }
            reply((stopped ? VivoSuiteReply.stopped : .failed).rawValue)
        }
    }

    func resume(reply: @escaping @Sendable (String) -> Void) {
        queue.async { reply(self.restore().rawValue) }
    }

    private func restore() -> VivoSuiteReply {
        if Self.loaded { paused = false; return .running }
        guard Self.installed else { paused = false; return .absent }
        for attempt in 0..<4 {
            if attempt > 0 { Thread.sleep(forTimeInterval: 0.5) }
            Self.launchctl("bootstrap", Job.domain, Job.plist)
            if Self.loaded { paused = false; return .running }
        }
        return .failed
    }

    // Covers a crashed or killed host. An ordinary quit asks for resume first.
    private func hostLeft() {
        queue.async { if self.paused { _ = self.restore() } }
    }

    func listener(_ listener: NSXPCListener, shouldAcceptNewConnection connection: NSXPCConnection) -> Bool {
        // NSXPCListener.service() cannot carry a requirement itself. Foundation
        // checks this one before it delivers each message.
        connection.setCodeSigningRequirement(requirement)
        connection.exportedInterface = NSXPCInterface(with: VivoSuiteControl.self)
        connection.exportedObject = self
        connection.invalidationHandler = { [weak self] in self?.hostLeft() }
        connection.resume()
        return true
    }

    private static var loaded: Bool { launchctl("print", Job.target) == 0 }

    /// Load only the exact file launchd itself would load at the next login:
    /// a regular file which no ordinary process can have replaced.
    private static var installed: Bool {
        var info = stat()
        guard lstat(Job.plist, &info) == 0, info.st_mode & S_IFMT == S_IFREG,
              info.st_uid == Job.owner, info.st_mode & (S_IWGRP | S_IWOTH) == 0,
              let data = FileManager.default.contents(atPath: Job.plist),
              let plist = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any]
        else { return false }
        return plist["Label"] as? String == Job.label
    }

    private static func wait(_ seconds: TimeInterval, until done: () -> Bool) -> Bool {
        let deadline = ProcessInfo.processInfo.systemUptime + seconds
        while !done() {
            guard ProcessInfo.processInfo.systemUptime < deadline else { return false }
            Thread.sleep(forTimeInterval: 0.2)
        }
        return true
    }

    @discardableResult
    private static func launchctl(_ arguments: String...) -> Int32 {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        process.arguments = arguments
        process.environment = [:]
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        let finished = DispatchSemaphore(value: 0)
        process.terminationHandler = { _ in finished.signal() }
        guard (try? process.run()) != nil else { return -1 }
        guard finished.wait(timeout: .now() + 10) == .success else { process.terminate(); return -1 }
        return process.terminationStatus
    }
}

@main
private enum Main {
    /// Accept only the app that contains this helper, signed by the same team.
    /// An ad-hoc development build has no team and can only match by name.
    static func hostRequirement() -> String? {
        guard let bundle = Bundle.main.bundleIdentifier, bundle.hasSuffix(vivoSuiteServiceSuffix) else { return nil }
        let host = String(bundle.dropLast(vivoSuiteServiceSuffix.count))
        var code: SecCode?
        var file: SecStaticCode?
        var details: CFDictionary?
        guard SecCodeCopySelf([], &code) == errSecSuccess, let code,
              SecCodeCopyStaticCode(code, [], &file) == errSecSuccess, let file,
              SecCodeCopySigningInformation(file, SecCSFlags(rawValue: kSecCSSigningInformation), &details) == errSecSuccess,
              let details = details as? [String: Any] else { return nil }
        let team = details[kSecCodeInfoTeamIdentifier as String] as? String
        let parts = [host, team].compactMap(\.self)
        guard parts.allSatisfy({ $0.utf8.allSatisfy { byte in
            (48...57).contains(byte) || (65...90).contains(byte) || (97...122).contains(byte) || byte == 45 || byte == 46
        } }) else { return nil }
        let identifier = "identifier \"\(host)\""
        guard let team else { return identifier }
        return identifier + " and anchor apple generic and certificate leaf[subject.OU] = \"\(team)\""
    }

    static func main() {
        guard let requirement = hostRequirement() else { exit(1) }
        let service = Service(requirement: requirement)
        let listener = NSXPCListener.service()
        listener.delegate = service
        withExtendedLifetime(service) { listener.resume() }
    }
}
