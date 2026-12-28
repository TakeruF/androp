// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import Foundation

/// PC Suite's background service keeps UDP 2200 even after PC Suite quits.
/// Pause it only for the user's vivo transfer, and always bring it back.
///
/// While that service is loaded the engine must not open the port at all. If
/// anDrop binds first, both appear to work and each misses part of the traffic.
@MainActor final class VivoSuite {
    enum State: Equatable {
        case absent     // Nothing installed or loaded. Listen as usual.
        case running    // Loaded. Leave the port alone.
        case pausing, paused, resuming
        case stranded   // Paused, but could not be started again.
    }
    enum Request { case status, pause, resume }

    static let plist = "/Library/LaunchAgents/com.vivo.pcsuite.VivoConnService.plist"
    static let initialWindow: TimeInterval = 300
    static let closingWindow: TimeInterval = 60
    static let checkInterval: TimeInterval = 60
    private static let marker = "vivoSuitePaused"

    private(set) var state = State.absent {
        didSet { if state != oldValue { onChange?(oldValue, state) } }
    }
    var onChange: ((State, State) -> Void)?
    var releasePort: () async -> Bool = { true }
    private(set) var pauseFailed = false
    /// The engine may use the port only when nothing else needs it.
    var portIsOurs: Bool { state == .absent || state == .paused }

    private let send: (Request) async -> VivoSuiteReply
    private let installed: () -> Bool
    private let defaults: UserDefaults
    private var deadline = Date.distantPast
    private var transferring = false
    private var nextCheck = Date.distantPast
    private var wasInstalled = false
    private var checking = false

    init(installed: @escaping () -> Bool = {
             guard let id = Bundle.main.bundleIdentifier else { return false }
             let service = Bundle.main.bundleURL.appendingPathComponent("Contents/XPCServices/\(id)\(vivoSuiteServiceSuffix).xpc")
             return FileManager.default.fileExists(atPath: service.path) && FileManager.default.fileExists(atPath: VivoSuite.plist)
         },
         defaults: UserDefaults = .standard,
         send: @escaping (Request) async -> VivoSuiteReply = { await VivoSuiteClient.shared.send($0) }) {
        self.installed = installed
        self.defaults = defaults
        self.send = send
        // Yield from the first moment. The helper confirms it shortly after.
        if installed() { state = .running }
    }

    /// Ask the helper only where PC Suite is installed. A pause that a crash
    /// left behind is undone here, at the next launch.
    func check() async {
        guard !checking, [.absent, .running, .stranded].contains(state) else { return }
        guard installed() else {
            defaults.removeObject(forKey: Self.marker)
            state = .absent
            return
        }
        checking = true
        defer { checking = false }
        let reply = await send(.status)
        guard [.absent, .running, .stranded].contains(state) else { return }
        switch reply {
        case .running:
            defaults.removeObject(forKey: Self.marker)
            state = .running
        case .stopped where defaults.bool(forKey: Self.marker):
            await resume()
        case .failed:
            // An XPC failure isn't evidence that the port is free.
            if defaults.bool(forKey: Self.marker) { state = .stranded }
        case .stopped, .absent:
            defaults.removeObject(forKey: Self.marker)
            state = .absent
        }
    }

    func pause(now: Date = .now) async {
        guard state == .running else { return }
        pauseFailed = false
        state = .pausing
        // Remember first. A crash between the two must not strand the service.
        defaults.set(true, forKey: Self.marker)
        switch await send(.pause) {
        case .stopped:
            deadline = now + Self.initialWindow
            transferring = false
            state = .paused
        case .absent:
            defaults.removeObject(forKey: Self.marker)
            state = .absent
        case .running, .failed:
            // The marker stays until a check sees the service loaded. Check on
            // the next tick: the user may now turn the service off by hand,
            // and we must not mistake that for our own unfinished pause.
            nextCheck = .distantPast
            pauseFailed = true
            state = .running
        }
    }

    func resume() async {
        guard state == .paused || state == .stranded || defaults.bool(forKey: Self.marker),
              state != .pausing, state != .resuming else { return }
        state = .resuming
        guard await releasePort() else { state = .stranded; return }
        switch await send(.resume) {
        case .running:
            defaults.removeObject(forKey: Self.marker)
            state = .running
        case .absent:
            defaults.removeObject(forKey: Self.marker)
            state = .absent
        case .stopped, .failed:
            state = .stranded
        }
    }

    /// The user opened the picker again while the pause was running out.
    func extend(now: Date = .now) {
        if state == .paused { deadline = max(deadline, now + Self.closingWindow) }
    }

    // Capture both edges even when a small file finishes within a single
    // engine read, before the next timer or asynchronous status reply.
    func observeTransfer(_ active: Bool, now: Date = .now) {
        guard state == .paused, transferring != active else { return }
        transferring = active
        if !active { deadline = now + Self.closingWindow }
    }

    /// Called every two seconds. A phone that is asking for this Mac holds
    /// the pause, as does an active transfer.
    func tick(now: Date = .now, transferring: Bool, waiting: Bool, usable: Bool) async {
        if state == .paused {
            observeTransfer(transferring, now: now)
            if transferring { return }
            if waiting { extend(now: now) }
            if !usable || now >= deadline { await resume(); return }
        }
        // The service can be turned on or off in System Settings at any time.
        let present = installed()
        if present != wasInstalled || (present && now >= nextCheck) {
            wasInstalled = present
            nextCheck = now + Self.checkInterval
            if state == .paused {
                // PC Suite may have been opened manually in the meantime.
                let reply = await send(.status)
                guard state == .paused else { return }
                if reply == .running || reply == .absent {
                    defaults.removeObject(forKey: Self.marker)
                    state = reply == .running ? .running : .absent
                }
            } else {
                await check()
            }
        }
    }

    var needsRestoreAtExit: Bool { [.pausing, .paused, .resuming, .stranded].contains(state) }
}

/// The helper lives inside this app and starts on demand.
nonisolated final class VivoSuiteClient: @unchecked Sendable {
    static let shared = VivoSuiteClient()
    private let lock = NSLock()
    private var connection: NSXPCConnection?

    func send(_ request: VivoSuite.Request) async -> VivoSuiteReply {
        await withCheckedContinuation { continuation in
            deliver(request) { continuation.resume(returning: $0) }
        }
    }

    /// The app is about to exit. Wait briefly on this thread, and let the
    /// helper finish on its own if launchd needs longer.
    func restoreBeforeExit() {
        let done = DispatchSemaphore(value: 0)
        deliver(.resume) { _ in done.signal() }
        _ = done.wait(timeout: .now() + 5)
    }

    private func deliver(_ request: VivoSuite.Request, then finish: @escaping @Sendable (VivoSuiteReply) -> Void) {
        let once = Once(finish)
        let proxy = open().remoteObjectProxyWithErrorHandler { @Sendable _ in once(.failed) } as? VivoSuiteControl
        guard let proxy else { once(.failed); return }
        let reply: @Sendable (String) -> Void = { once(VivoSuiteReply(rawValue: $0) ?? .failed) }
        switch request {
        case .status: proxy.status(reply: reply)
        case .pause: proxy.pause(reply: reply)
        case .resume: proxy.resume(reply: reply)
        }
    }

    private func open() -> NSXPCConnection {
        lock.withLock {
            if let connection { return connection }
            let next = NSXPCConnection(serviceName: (Bundle.main.bundleIdentifier ?? "") + vivoSuiteServiceSuffix)
            next.remoteObjectInterface = NSXPCInterface(with: VivoSuiteControl.self)
            next.invalidationHandler = { [weak self] in self?.lock.withLock { self?.connection = nil } }
            next.resume()
            connection = next
            return next
        }
    }

    /// A lost connection can report its error after, or instead of, a reply.
    private final class Once: @unchecked Sendable {
        private let lock = NSLock()
        private var finish: (@Sendable (VivoSuiteReply) -> Void)?
        init(_ finish: @escaping @Sendable (VivoSuiteReply) -> Void) { self.finish = finish }
        func callAsFunction(_ reply: VivoSuiteReply) {
            let next = lock.withLock { let next = finish; finish = nil; return next }
            next?(reply)
        }
    }
}
