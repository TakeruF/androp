// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import AppKit
import Combine
import CryptoKit
import Darwin
import ImageIO
import SwiftUI

nonisolated enum XiaomiLinkFailure: String, Error {
    case invalid, expired, denied, network, timeout, unavailable, keychain, cancelled
    case locked, keychainLocked, changed, outdated, qrRequestFailed, qrLoginFailed, qrExpired, approvalUnknown, registrationTimeout

    @MainActor var message: String {
        switch self {
        case .invalid: L("Couldn’t verify the response or registration.", "无法验证服务响应或注册信息。")
        case .expired: L("Registration expired.", "注册已过期。")
        case .qrRequestFailed: L("Couldn’t get the Xiaomi Account sign-in QR code. Click “Link Account” to try again.",
                                 "无法获取登录二维码。请点「关联账号」重试。")
        case .qrLoginFailed: L("Xiaomi couldn’t complete QR sign-in (70036). Click “Link Account” for a new code and scan it in Xiaomi Account on your phone.",
                               "扫码登录失败（70036）。请点「关联账号」获取新二维码，再用手机上的「小米账号」扫码。")
        case .qrExpired: L("QR approval timed out. Click “Link Account” to get a new code.",
                           "扫码登录超时。请点「关联账号」获取新二维码。")
        case .approvalUnknown: L("Time ran out before anDrop could confirm whether you approved on your phone.",
                                 "等待超时，无法确认手机端是否已授权。")
        case .registrationTimeout: L("Registration timed out after approval. Xiaomi may have registered this Mac. anDrop won’t retry automatically.",
                                     "注册超时。小米可能已完成注册，anDrop 不会自动重试。")
        case .denied: L("Xiaomi declined authorization or requires further verification.", "小米未授权登录，或需要进一步验证。")
        case .network: L("Xiaomi is busy or unreachable.", "小米服务繁忙或无法连接。")
        case .timeout: L("The request timed out.", "请求超时。")
        case .unavailable: L("Account helper unavailable.", "账号服务不可用。")
        case .keychain: L("Keychain operation failed. Check the saved registration.", "钥匙串操作失败，请检查已保存的注册信息。")
        case .keychainLocked: L("Unlock this Mac to check the registration.", "请解锁这台 Mac 后重试。")
        case .cancelled: L("Cancelled.", "已取消。")
        case .locked: L("Can’t change the registration right now. Close any other copy of anDrop and try again.",
                        "暂时无法更改注册信息。请关闭其他正在运行的 anDrop 后重试。")
        case .outdated: L("This version identifies itself to Xiaomi devices as a Mac. Unlink, then scan a new QR code to link again.",
                          "此版本改用 Mac 身份连接小米设备。请先解除关联，再重新扫码关联一次。")
        case .changed: L("The saved registration changed. Check Keychain again before unlinking.",
                         "注册信息已更改。请先重新检查钥匙串，再解除关联。")
        }
    }
}

protocol XiaomiLinkStorage: Actor {
    func load() throws -> XiaomiLinkRecord?
    func save(_ record: XiaomiLinkRecord) throws
    func remove() throws
}

extension XiaomiLinkKeychain: XiaomiLinkStorage {}

enum XiaomiAccountRequest {
    case link
    case check(XiaomiLinkRecord)

    var input: Data {
        switch self {
        case .link: Data("{\"command\":\"link\",\"consent\":true}\n".utf8)
        case .check(let record):
            Data("{\"command\":\"check\",\"record\":\"\(record.data.base64EncodedString())\"}\n".utf8)
        }
    }
}

@MainActor protocol XiaomiAccountRunning: AnyObject {
    func run(_ request: XiaomiAccountRequest, qr: (CGImage) -> Void,
             approved: () -> Void) async throws -> XiaomiLinkRecord?
    func stop()
}

// State belongs to one invocation only. A terminal line is provisional until clean EOF and exit 0.
@MainActor struct XiaomiAccountReply {
    private enum Phase { case fetching, waiting, registering, checking }
    private static let maxPNG = 256 * 1024
    private let now: () -> ContinuousClock.Instant
    private let limit: ContinuousClock.Instant
    let inputDeadline: ContinuousClock.Instant
    private var deadline: ContinuousClock.Instant
    private var phase: Phase
    private var pending = Data()
    private var complete = false
    private var failed = false
    private var record: XiaomiLinkRecord?

    init(_ request: XiaomiAccountRequest, timeout: Duration = .seconds(660),
         now: @escaping () -> ContinuousClock.Instant = { .now }) {
        self.now = now
        let start = now()
        limit = start + timeout
        inputDeadline = min(limit, start + .seconds(15))
        switch request {
        case .link:
            phase = .fetching
            deadline = min(limit, start + .seconds(60))
        case .check:
            phase = .checking
            deadline = inputDeadline
        }
    }

    private func timeoutFailure(reportedByHelper: Bool) -> XiaomiLinkFailure {
        switch phase {
        // The helper can already be registering while its approval line is unread.
        case .waiting: reportedByHelper ? .qrExpired : .approvalUnknown
        case .registering: .registrationTimeout
        case .fetching, .checking: .timeout
        }
    }

    // Sample the old deadline and start the next phase at the same instant.
    // A suspended Mac or a delayed main actor must not resurrect a stale QR.
    @discardableResult func checkDeadline() throws -> ContinuousClock.Instant {
        try Task.checkCancellation()
        let instant = now()
        guard instant < deadline else { throw timeoutFailure(reportedByHelper: false) }
        return instant
    }

    mutating func receive(_ bytes: Data, approved: () throws -> Void = {},
                          qr: (CGImage, Int) throws -> Void) throws {
        guard !failed else { throw XiaomiLinkFailure.invalid }
        // A framing or callback failure permanently invalidates this invocation.
        failed = true
        var rest = bytes[...]
        while !rest.isEmpty {
            let end = rest.firstIndex(of: 10) ?? rest.endIndex
            let sizeLimit = phase == .fetching ? 352_000 : (phase == .registering ? 22_000 : 256)
            guard !complete, pending.count + rest.distance(from: rest.startIndex, to: end) <= sizeLimit else {
                throw XiaomiLinkFailure.invalid
            }
            pending.append(rest[..<end])
            guard end != rest.endIndex else { break }
            try parse(approved: approved, qr: qr)
            pending = Data()
            rest = rest[rest.index(after: end)...]
        }
        failed = false
    }

    private mutating func parse(approved: () throws -> Void, qr: (CGImage, Int) throws -> Void) throws {
        // All allowed string values are ASCII tokens or base64. No value contains a colon.
        guard pending.allSatisfy({ (32...126).contains($0) || $0 == 9 }),
              let object = try? JSONSerialization.jsonObject(with: pending) as? [String: Any],
              pending.count(where: { $0 == 58 }) == object.count,
              pending.count(where: { $0 == 44 }) == object.count - 1,
              let event = object["event"] as? String else { throw XiaomiLinkFailure.invalid }
        switch event {
        case "qr" where phase == .fetching:
            guard object.count == 3, let text = object["png"] as? String,
                  let seconds = object["seconds"] as? NSNumber,
                  ["i", "q", "s"].contains(String(cString: seconds.objCType)),
                  (1...180).contains(seconds.intValue),
                  let png = Data(base64Encoded: text), png.count <= Self.maxPNG,
                  let image = Self.image(png) else { throw XiaomiLinkFailure.invalid }
            let received = try checkDeadline()
            deadline = min(limit, received + .seconds(seconds.intValue))
            phase = .waiting
            try qr(image, seconds.intValue)
        case "approved" where phase == .waiting && object.count == 1:
            let received = try checkDeadline()
            deadline = min(limit, received + .seconds(90))
            phase = .registering
            try approved()
        case "registered" where phase == .registering:
            guard object.count == 2, let text = object["record"] as? String,
                  let data = Data(base64Encoded: text), data.count <= 16_384,
                  let value = try? XiaomiLinkRecord(validating: data) else { throw XiaomiLinkFailure.invalid }
            guard value.expiresAt > Date() else { throw XiaomiLinkFailure.expired }
            try checkDeadline()
            record = value
            complete = true
        case "valid" where phase == .checking && object.count == 1:
            try checkDeadline()
            complete = true
        case "failed":
            guard object.count == 2, let reason = object["reason"] as? String,
                  let error = XiaomiLinkFailure(rawValue: reason),
                  [.invalid, .expired, .denied, .network, .timeout, .unavailable].contains(error)
                    || (error == .qrLoginFailed && (phase == .fetching || phase == .waiting))
            else { throw XiaomiLinkFailure.invalid }
            if phase == .fetching && error == .denied { throw XiaomiLinkFailure.qrRequestFailed }
            if error == .timeout { throw timeoutFailure(reportedByHelper: true) }
            throw error
        default: throw XiaomiLinkFailure.invalid
        }
    }

    private static func image(_ png: Data) -> CGImage? {
        guard png.count >= 45,
              png.starts(with: [137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 13, 73, 72, 68, 82]),
              png.suffix(12).elementsEqual([0, 0, 0, 0, 73, 69, 78, 68, 174, 66, 96, 130]) else { return nil }
        let side = png[16..<20].reduce(0) { $0 * 256 + Int($1) }
        guard (64...1024).contains(side), png[16..<20] == png[20..<24],
              let source = CGImageSourceCreateWithData(png as CFData, nil),
              CGImageSourceGetCount(source) == 1,
              let image = CGImageSourceCreateImageAtIndex(source, 0,
                  [kCGImageSourceShouldCacheImmediately: true] as CFDictionary),
              CGImageSourceGetStatusAtIndex(source, 0) == .statusComplete,
              image.width == side, image.height == side else { return nil }
        return image
    }

    func finish(success: Bool) throws -> XiaomiLinkRecord? {
        guard success else { throw XiaomiLinkFailure.unavailable }
        guard !failed, complete, pending.isEmpty else { throw XiaomiLinkFailure.invalid }
        try checkDeadline()
        return record
    }
}

@MainActor final class XiaomiAccountProcess: XiaomiAccountRunning {
    private var child: Process?
    private let timeout: Duration

    init(timeout: Duration = .seconds(660)) {
        self.timeout = timeout
    }

    func stop() {
        guard let child else { return }
        self.child = nil
        // Termination notifications cannot wait for a grace period or a cooperative helper.
        if child.isRunning { _ = Darwin.kill(child.processIdentifier, SIGKILL) }
    }

    func run(_ request: XiaomiAccountRequest, qr: (CGImage) -> Void,
             approved: () -> Void) async throws -> XiaomiLinkRecord? {
        try Task.checkCancellation()
        guard child == nil, let executable = XiaomiEngineTrust.bundledURL,
              let trust = await XiaomiEngineTrust.sealedEngine(at: executable),
              child == nil else { throw XiaomiLinkFailure.unavailable }
        try Task.checkCancellation()
        let process = Process(), input = Pipe(), output = Pipe()
        process.executableURL = executable
        process.arguments = ["--xiaomi-account"]
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        let writer = input.fileHandleForWriting, reader = output.fileHandleForReading
        defer {
            if child === process { stop() }
            try? reader.close()
            try? writer.close()
        }
        // Avoid both blocking the UI on a stalled pipe and changing SIGPIPE for the whole app.
        for handle in [writer, reader] {
            let fd = handle.fileDescriptor
            guard fcntl(fd, F_SETFL, O_NONBLOCK) == 0 else { throw XiaomiLinkFailure.unavailable }
        }
        guard fcntl(writer.fileDescriptor, F_SETNOSIGPIPE, 1) == 0 else { throw XiaomiLinkFailure.unavailable }
        var reply = XiaomiAccountReply(request, timeout: timeout)
        do { try process.run() } catch { throw XiaomiLinkFailure.unavailable }
        child = process
        let pid = process.processIdentifier
        guard await trust.accepts(pid: pid), child === process, process.isRunning,
              process.processIdentifier == pid else { throw XiaomiLinkFailure.unavailable }
        try Task.checkCancellation()
        guard ContinuousClock.now < reply.inputDeadline else { throw XiaomiLinkFailure.timeout }
        let command = request.input
        var sent = 0, eof = false
        var buffer = [UInt8](repeating: 0, count: 8192)
        while true {
            guard child === process else { throw CancellationError() }
            try reply.checkDeadline()
            if sent < command.count {
                guard ContinuousClock.now < reply.inputDeadline else { throw XiaomiLinkFailure.timeout }
                guard process.isRunning, process.processIdentifier == pid else { throw XiaomiLinkFailure.unavailable }
                let n = command.withUnsafeBytes { bytes in
                    Darwin.write(writer.fileDescriptor, bytes.baseAddress?.advanced(by: sent), bytes.count - sent)
                }
                if n > 0 {
                    sent += n
                    if sent == command.count { try writer.close() }
                } else if errno != EAGAIN && errno != EINTR { throw XiaomiLinkFailure.unavailable }
            }
            if !eof {
                let n = Darwin.read(reader.fileDescriptor, &buffer, buffer.count)
                if n > 0 {
                    guard sent == command.count else { throw XiaomiLinkFailure.invalid }
                    try reply.receive(Data(buffer.prefix(n)), approved: approved) { image, _ in qr(image) }
                    continue
                }
                if n == 0 { eof = true }
                else if errno != EAGAIN && errno != EINTR { throw XiaomiLinkFailure.unavailable }
            }
            if eof && !process.isRunning {
                return try reply.finish(success: process.terminationReason == .exit && process.terminationStatus == 0)
            }
            try await Task.sleep(for: .milliseconds(25))
        }
    }
}

enum XiaomiBindingCommand {
    case bind(XiaomiLinkRecord)
    case clear

    var line: Data {
        switch self {
        case .bind(let record):
            Data("{\"command\":\"bind\",\"record\":\"\(record.data.base64EncodedString())\"}\n".utf8)
        case .clear:
            Data("{\"command\":\"clear\"}\n".utf8)
        }
    }
}

@MainActor protocol XiaomiBindingSink: AnyObject {
    func verifyRecipient() async -> Bool
    func write(_ command: XiaomiBindingCommand) -> Bool
    func close()
}

// Only Process.standardError is remapped to the child's endpoint. Both original
// descriptors must disappear at exec, including in every other helper.
@MainActor final class XiaomiBindingSocket {
    let child: FileHandle
    private let parent: FileHandle
    private var closed = false

    init?() {
        var fds: [Int32] = [-1, -1]
        guard socketpair(AF_UNIX, SOCK_STREAM, 0, &fds) == 0 else { return nil }
        var enabled: Int32 = 1, capacity: Int32 = 65_536
        let size = socklen_t(MemoryLayout<Int32>.size)
        guard fds.allSatisfy({ $0 > STDERR_FILENO && fcntl($0, F_SETFD, FD_CLOEXEC) == 0 }),
              setsockopt(fds[0], SOL_SOCKET, SO_NOSIGPIPE, &enabled, size) == 0,
              setsockopt(fds[0], SOL_SOCKET, SO_SNDBUF, &capacity, size) == 0 else {
            for fd in fds { Darwin.close(fd) }
            return nil
        }
        parent = FileHandle(fileDescriptor: fds[0], closeOnDealloc: true)
        child = FileHandle(fileDescriptor: fds[1], closeOnDealloc: true)
        // Bootloader errors may precede the child's dup and redirection to /dev/null.
        // Discard them unconditionally. Only ordinary stdout can report binding state.
        parent.readabilityHandler = { handle in
            if (try? handle.read(upToCount: 8192))?.isEmpty != false { handle.readabilityHandler = nil }
        }
    }

    func write(_ command: XiaomiBindingCommand) -> Bool {
        writeLine(command.line)
    }

    private func writeLine(_ line: Data) -> Bool {
        guard !closed else { return false }
        // Never wait on the shared engine. On backpressure close the stream so
        // an incomplete frame cannot be joined to a subsequent bind or clear.
        let ok = line.count <= 24_000 && line.withUnsafeBytes { bytes in
            var offset = 0
            while offset < bytes.count {
                let n = Darwin.send(parent.fileDescriptor, bytes.baseAddress?.advanced(by: offset),
                                    bytes.count - offset, MSG_DONTWAIT)
                if n > 0 { offset += n }
                else if n < 0 && errno == EINTR { continue }
                else { return false }
            }
            return true
        }
        if !ok { close() }
        return ok
    }

    func close() {
        guard !closed else { return }
        closed = true
        _ = shutdown(parent.fileDescriptor, SHUT_WR)
        parent.readabilityHandler = nil
        try? parent.close()
        try? child.close()
    }

}

@MainActor final class XiaomiLinkedEngine: XiaomiBindingSink {
    private let process: Process
    private let socket: XiaomiBindingSocket
    private var verifiedPID: pid_t?

    // The account worker reserves 78 for failure to set up its private fd.
    // Wrong edition/arguments (2), signals and running engines are excluded.
    static func channelFailedAtLaunch(linked: Bool, ready: Bool, reason: Process.TerminationReason,
                                      status: Int32) -> Bool {
        linked && !ready && reason == .exit && status == 78
    }

    init?(_ process: Process) {
        guard let url = XiaomiEngineTrust.bundledURL, process.executableURL == url,
              process.arguments?.isEmpty != false, !process.isRunning,
              let socket = XiaomiBindingSocket() else { return nil }
        self.process = process
        self.socket = socket
        process.arguments = ["--xiaomi-linked-engine"]
        process.standardError = socket.child
    }

    func didLaunch() { try? socket.child.close() }

    func verifyRecipient() async -> Bool {
        verifiedPID = nil
        guard process.isRunning, let url = process.executableURL,
              let trust = await XiaomiEngineTrust.sealedEngine(at: url), process.isRunning else { return false }
        let pid = process.processIdentifier
        guard await trust.accepts(pid: pid), !Task.isCancelled, process.isRunning else { return false }
        verifiedPID = pid
        return true
    }

    func write(_ command: XiaomiBindingCommand) -> Bool {
        defer { verifiedPID = nil }
        guard process.isRunning else { return false }
        if case .bind(let record) = command {
            guard verifiedPID == process.processIdentifier, record.expiresAt > Date() else { return false }
        }
        return socket.write(command)
    }

    func close() {
        verifiedPID = nil
        socket.close()
    }
}

@MainActor final class XiaomiLinkModel: ObservableObject {
    static var isAvailable: Bool {
        Bundle.main.object(forInfoDictionaryKey: "anDropXiaomiRegistration") as? Bool == true
    }
    enum BindingIssue { case timedOut, unavailable }
    enum State: Equatable {
        case unknown, empty, unverified, expired, linked(Date)
    }
    enum Activity {
        case idle, checking, linking, waitingForApproval, registering, verifying, saving, removing

        var canCancelLink: Bool {
            switch self {
            case .linking, .waitingForApproval, .registering, .verifying: true
            default: false
            }
        }
    }
    enum BindingState: String { case ready, off, invalid, expired }

    @Published private(set) var state: State = .unknown
    @Published private(set) var activity: Activity = .idle
    @Published private(set) var failure: XiaomiLinkFailure?
    @Published private(set) var qr: CGImage?
    @Published private(set) var registrationMayExist = false
    @Published private(set) var showingPairing = false
    @Published private(set) var needsConsent = false
    @Published private(set) var confirmingRemoval = false
    @Published private(set) var bindingReady = false
    @Published private(set) var bindingIssue: BindingIssue?
    var canUseBinding: Bool { bindingReady && isLinked && !sleeping }
    var onBindingLost: (() -> Void)?
    var busy: Bool { activity != .idle }
    var isLinked: Bool {
        if case .linked(let expiry) = state { return expiry > Date() }
        return false
    }

    private let storage: any XiaomiLinkStorage
    private let helper: any XiaomiAccountRunning
    private let lockDirectory: URL
    private var operationLock: FileHandle?
    // This lease covers verification, handoff and the child's entire use of
    // the record. Withdrawing the UI alone does not revoke the child's copy.
    private var bindingLock: FileHandle?
    private let stopTimeout: Duration
    // Compare the exact displayed record without retaining credentials or exposing an ID.
    private var displayedRecord: SHA256.Digest?
    private var work: Task<Void, Never>?
    private var expiryTask: Task<Void, Never>?
    private var termination: AnyCancellable?
    private var generation = 0
    private var engine: (any XiaomiBindingSink)?
    private var bindingWork: Task<Void, Never>?
    private var bindingGeneration = 0
    private var bindingRequested = false
    private var sentRecord: SHA256.Digest?
    private var waitingForOff = false
    private var channelClosed: Bool { bindingIssue != nil }
    private let bindingTimeout: Duration
    private var bindingWait: (deadline: ContinuousClock.Instant, task: Task<Void, Never>)? {
        willSet { bindingWait?.task.cancel() }
    }
    private var sleeping = false
    private var receiverConflict = false
    private var retryAfterUnlock = false
    private var unlinkRequested = false

    convenience init() {
        self.init(storage: XiaomiLinkKeychain(), helper: XiaomiAccountProcess(),
                  lockDirectory: FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("com.takeruf.anDrop.xiaomi-link"))
    }

    init(storage: any XiaomiLinkStorage, helper: any XiaomiAccountRunning, lockDirectory: URL,
         stopTimeout: Duration = .seconds(5), bindingTimeout: Duration = .seconds(5)) {
        self.storage = storage
        self.helper = helper
        self.lockDirectory = lockDirectory
        self.stopTimeout = stopTimeout
        self.bindingTimeout = bindingTimeout
        termination = NotificationCenter.default.publisher(for: NSApplication.willTerminateNotification)
            .sink { [weak self] _ in self?.shutdown() }
    }

    func bindingChannelUnavailable() {
        guard engine == nil else { return }
        bindingIssue = .unavailable
    }

    // Called once for each normal engine's ready event, never by the QR helper.
    func engineReady(_ channel: any XiaomiBindingSink) {
        // A new ready event alone cannot prove the previous engine stopped using its copy.
        guard engine !== channel, sentRecord == nil, !waitingForOff else { return }
        engineStopped()
        bindingIssue = nil
        engine = channel
        requestBinding()
    }

    func engineStopped() {
        cancelPreparation()
        forgetBinding()
        engine?.close()
        engine = nil
        waitingForOff = false
        releaseBindingLockIfUnused()
    }

    // A second copy must be able to unlink. Suspend participation while
    // receivers conflict, then start from the current Keychain item.
    func setReceiverConflict(_ conflict: Bool) {
        guard receiverConflict != conflict else { return }
        receiverConflict = conflict
        if conflict {
            cancelPreparation()
            clearBinding()
        } else {
            requestBinding()
        }
    }

    func retryLockedRead() {
        guard retryAfterUnlock, !sleeping, !unlinkRequested, !busy else { return }
        retryAfterUnlock = false
        if engine != nil && !receiverConflict { requestBinding() }
        else { restore() }
    }

    func sleep() {
        sleeping = true
        retryAfterUnlock = false
        cancelPreparation()
        clearBinding()
        cancel()
    }

    func wake() {
        guard sleeping else { return }
        sleeping = false
        expireIfNeeded()
        requestBinding()
    }

    func shutdown() {
        sleep()
        // Closing the socket is not proof that the child has stopped.
        engine?.close()
    }

    private func releaseBindingLockIfUnused() {
        guard sentRecord == nil, !waitingForOff, bindingWork == nil else { return }
        try? bindingLock?.close()
        bindingLock = nil
    }

    private func cancelPreparation() {
        // Wake or conflict resolution resumes a pending off wait. Unlink has its own deadline.
        if sleeping || receiverConflict || unlinkRequested { bindingWait = nil }
        bindingRequested = false
        bindingGeneration += 1
        guard let task = bindingWork else { return }
        bindingWork = nil
        task.cancel()
        if activity == .checking && work == nil {
            generation += 1
            helper.stop()
            activity = .idle
        }
        releaseBindingLockIfUnused()
    }

    private func requestBinding() {
        guard engine != nil, !sleeping, !receiverConflict, !unlinkRequested, !channelClosed,
              sentRecord == nil else { return }
        bindingRequested = true
        if waitingForOff { waitForBindingReply() }
        prepareIfIdle()
    }

    private func prepareIfIdle() {
        guard bindingRequested, !busy, !needsConsent, !confirmingRemoval, !sleeping,
              !receiverConflict, !unlinkRequested, !waitingForOff, !channelClosed, bindingWork == nil,
              let engine else { return }
        bindingRequested = false
        let token = bindingGeneration
        bindingWork = Task { [weak self] in
            guard let self, token == bindingGeneration else { return }
            defer {
                if token == bindingGeneration {
                    bindingWork = nil
                    releaseBindingLockIfUnused()
                    prepareIfIdle()
                }
            }
            do {
                // This is also the startup restore. Re-read after a QR save or
                // settings restore, once the registration lock has been released.
                bindingLock = try registrationLock(exclusive: false)
                let record = try await validatedRecord()
                guard token == bindingGeneration, self.engine === engine else { return }
                let digest = SHA256.hash(data: record.data)
                guard sentRecord != digest else { return }
                let trusted = await engine.verifyRecipient()
                guard token == bindingGeneration, self.engine === engine, !Task.isCancelled,
                      displayedRecord == digest, !sleeping, !unlinkRequested else { return }
                guard trusted else { failure = .unavailable; return }
                // Also catch a change made outside the cooperating processes.
                let current = try await load()
                guard token == bindingGeneration, self.engine === engine, !Task.isCancelled else { return }
                guard let current, current.data == record.data else {
                    displayedRecord = nil
                    state = current == nil ? .empty : .unknown
                    failure = current == nil ? nil : .changed
                    return
                }
                expireIfNeeded()
                guard isLinked, record.expiresAt > Date() else { return }
                guard !waitingForOff, !confirmingRemoval else { bindingRequested = true; return }
                guard engine.write(.bind(record)) else {
                    bindingIssue = .unavailable
                    engine.close()
                    failure = .unavailable
                    return
                }
                sentRecord = digest
                waitForBindingReply()
            } catch {
                guard token == bindingGeneration else { return }
                clearBinding()
                failure = state == .empty ? nil : (error as? XiaomiLinkFailure ?? .unavailable)
            }
        }
    }

    private func waitForBindingReply() {
        guard bindingWait == nil, !sleeping, !receiverConflict, !unlinkRequested, !channelClosed else { return }
        let deadline = ContinuousClock.now + bindingTimeout
        bindingWait = (deadline, Task { [weak self] in
            do { try await Task.sleep(until: deadline, clock: .continuous) }
            catch { return }
            guard !Task.isCancelled else { return }
            self?.expireBindingWait()
        })
    }

    private func expireBindingWait() {
        guard let bindingWait, ContinuousClock.now >= bindingWait.deadline else { return }
        self.bindingWait = nil
        // Retire this stream. Only off or a confirmed exit can release its lease.
        bindingIssue = .timedOut
        clearBinding()
        engine?.close()
    }

    private func forgetBinding() {
        bindingWait = nil
        let hadRegistration = sentRecord != nil
        sentRecord = nil
        bindingReady = false
        if hadRegistration { onBindingLost?() }
    }

    private func clearBinding() {
        guard sentRecord != nil, let engine else { return }
        forgetBinding()
        // An off acknowledgement is a barrier between generations on the
        // same stream. An earlier ready must never authorize the next record.
        waitingForOff = true
        if engine.write(.clear) {
            waitForBindingReply()
        } else if !channelClosed {
            bindingIssue = .unavailable
            engine.close()
        }
    }

    func receiveBinding(_ value: [String: Any], line: Data) {
        guard value.count == 2, value["event"] as? String == "xiaomi_binding",
              let raw = value["state"] as? String, let state = BindingState(rawValue: raw),
              line.count <= 256, line.allSatisfy({ (32...126).contains($0) || $0 == 9 }),
              line.count(where: { $0 == 58 }) == 2, line.count(where: { $0 == 44 }) == 1
        else { clearBinding(); return }
        receiveBinding(state)
    }

    func receiveBinding(_ state: BindingState) {
        // A queued reply can run before the timer resumes on the main actor.
        expireBindingWait()
        if waitingForOff {
            guard state == .off else { return }
            bindingWait = nil
            waitingForOff = false
            releaseBindingLockIfUnused()
            prepareIfIdle()
            return
        }
        guard let sentRecord, !sleeping, !unlinkRequested else { return }
        switch state {
        case .ready:
            guard displayedRecord == sentRecord, isLinked else { clearBinding(); return }
            bindingWait = nil
            bindingReady = true
        case .off, .invalid, .expired:
            forgetBinding()
            releaseBindingLockIfUnused()
            if state == .expired { self.state = .expired }
            if state == .invalid { self.state = .unverified; failure = .invalid }
        }
    }

    func expireIfNeeded(now: Date = Date()) {
        guard case .linked(let expiry) = state, expiry <= now else { return }
        state = .expired
        cancelPreparation()
        clearBinding()
    }

    func restore() {
        guard !sleeping, !busy, !needsConsent, !confirmingRemoval, bindingWork == nil else { return }
        start(.checking) {
            self.operationLock = try self.registrationLock(exclusive: false)
            _ = try await self.readVerified()
        }
    }

    // Showing this prompt grants no permission. Only its explicit approval starts a link.
    func begin() {
        guard !sleeping, !busy, state == .empty else { return }
        needsConsent = true
        showingPairing = true
    }

    func confirmLink() {
        guard needsConsent, !sleeping, !busy, state == .empty else { return }
        needsConsent = false
        start(.linking) {
            self.operationLock = try self.registrationLock(exclusive: true)
            // Another instance may already have registered while the user was reading.
            guard try await self.readVerified() == nil else { return }
            try Task.checkCancellation()
            let token = self.generation
            var invalidProgress = false
            let value = try await self.helper.run(.link) { [weak self] image in
                guard let self, self.generation == token, !Task.isCancelled else { return }
                guard self.activity == .linking else { invalidProgress = true; return }
                self.qr = image
                self.activity = .waitingForApproval
            } approved: { [weak self] in
                guard let self, self.generation == token, !Task.isCancelled else { return }
                guard self.activity == .waitingForApproval, self.qr != nil else { invalidProgress = true; return }
                self.qr = nil
                self.activity = .registering
            }
            try Task.checkCancellation()
            guard !invalidProgress, let value, self.activity == .registering else { throw XiaomiLinkFailure.invalid }
            self.activity = .verifying
            try await self.verify(value)
            try Task.checkCancellation()
            // Once the atomic Keychain add starts, never undo it by deleting an unknown item.
            self.activity = .saving
            do { try await self.storage.save(value) }
            catch { self.state = .unknown; throw XiaomiLinkFailure.keychain }
            self.unlinkRequested = false
            self.markLinked(value)
        }
    }

    func cancel() {
        showingPairing = false
        needsConsent = false
        confirmingRemoval = false
        // Closing settings must not cancel startup / wake verification or
        // undo an already confirmed removal.
        guard activity.canCancelLink || (activity == .checking && work != nil)
        else { prepareIfIdle(); return }
        generation += 1
        work?.cancel()
        helper.stop()
        finish(.cancelled)
    }

    func beginUnlink() {
        guard !busy, !needsConsent, !confirmingRemoval, displayedRecord != nil else { return }
        confirmingRemoval = true
        // A pending signature check or final read must not replace the
        // displayed item while the user decides. Cancel resumes from storage.
        if bindingWork != nil {
            cancelPreparation()
            bindingRequested = true
        }
    }

    func unlink() {
        guard confirmingRemoval, !busy, let expected = displayedRecord else { return }
        confirmingRemoval = false
        unlinkRequested = true
        retryAfterUnlock = false
        cancelPreparation()
        clearBinding()
        start(.removing) {
            let deadline = ContinuousClock.now + self.stopTimeout
            while self.waitingForOff && !self.channelClosed && ContinuousClock.now < deadline {
                try await Task.sleep(for: .milliseconds(20))
            }
            guard !self.waitingForOff else {
                if !self.channelClosed {
                    self.bindingIssue = .timedOut
                    self.engine?.close()
                }
                throw XiaomiLinkFailure.unavailable
            }
            self.operationLock = try await self.removalLock(until: deadline)
            if let current = try await self.load() {
                guard SHA256.hash(data: current.data) == expected else {
                    self.displayedRecord = nil
                    self.state = .unknown
                    throw XiaomiLinkFailure.changed
                }
                do { try await self.storage.remove() }
                catch { throw XiaomiLinkFailure.keychain }
            }
            // Another copy may already have removed it while the prompt was open.
            self.expiryTask?.cancel()
            self.displayedRecord = nil
            self.state = .empty
            self.unlinkRequested = false
        }
    }

    // For the dedicated, authenticated endpoint only. Never publish the bytes.
    func validatedRecord() async throws -> XiaomiLinkRecord {
        guard !busy, !needsConsent, !confirmingRemoval, !sleeping, !unlinkRequested else {
            throw XiaomiLinkFailure.unavailable
        }
        activity = .checking
        let token = generation
        defer { if generation == token { activity = .idle } }
        do {
            let readLock = try bindingLock == nil ? registrationLock(exclusive: false) : nil
            defer { try? readLock?.close() }
            let value = try await readVerified()
            guard generation == token else { throw CancellationError() }
            guard let value else { throw XiaomiLinkFailure.invalid }
            failure = nil
            return value
        } catch {
            guard generation == token, !Task.isCancelled else { throw CancellationError() }
            let reason = error as? XiaomiLinkFailure ?? .unavailable
            failure = state == .empty ? nil : reason
            throw reason
        }
    }

    private func load() async throws -> XiaomiLinkRecord? {
        let token = generation
        retryAfterUnlock = false
        let record: XiaomiLinkRecord?
        do { record = try await storage.load() }
        catch {
            guard token == generation, !Task.isCancelled else { throw CancellationError() }
            clearBinding()
            displayedRecord = nil
            state = .unknown
            if error as? XiaomiLinkKeychainError == .locked, activity == .checking || bindingWork != nil,
               !unlinkRequested, !sleeping {
                retryAfterUnlock = true
                throw XiaomiLinkFailure.keychainLocked
            }
            throw XiaomiLinkFailure.keychain
        }
        try Task.checkCancellation()
        guard token == generation else { throw CancellationError() }
        return record
    }

    private func readVerified() async throws -> XiaomiLinkRecord? {
        let token = generation
        guard let record = try await load() else {
            clearBinding()
            displayedRecord = nil
            state = .empty
            return nil
        }
        if let sentRecord, sentRecord != SHA256.hash(data: record.data) { clearBinding() }
        do { try await verify(record) }
        catch {
            guard token == generation, !Task.isCancelled else { throw CancellationError() }
            clearBinding()
            displayedRecord = SHA256.hash(data: record.data)
            state = error as? XiaomiLinkFailure == .expired ? .expired : .unverified
            throw error
        }
        guard token == generation else { throw CancellationError() }
        markLinked(record)
        return record
    }

    private func verify(_ record: XiaomiLinkRecord) async throws {
        guard record.isMac else { throw XiaomiLinkFailure.outdated }
        guard record.expiresAt > Date() else { throw XiaomiLinkFailure.expired }
        _ = try await helper.run(.check(record), qr: { _ in }, approved: {})
        try Task.checkCancellation()
        guard record.expiresAt > Date() else { throw XiaomiLinkFailure.expired }
    }

    private func markLinked(_ record: XiaomiLinkRecord) {
        registrationMayExist = false
        displayedRecord = SHA256.hash(data: record.data)
        let expiry = record.expiresAt
        expiryTask?.cancel()
        state = .linked(expiry)
        expiryTask = Task { [weak self] in
            while expiry > Date() {
                do { try await Task.sleep(for: .seconds(min(3600, max(0, expiry.timeIntervalSinceNow)))) }
                catch { return }
                guard self?.state == .linked(expiry) else { return }
            }
            guard !Task.isCancelled else { return }
            self?.expireIfNeeded()
        }
    }

    // Allow the other receiver's next conflict check and clear to complete.
    // Never upgrade a shared flock or block the main actor.
    private func removalLock(until deadline: ContinuousClock.Instant) async throws -> FileHandle {
        while ContinuousClock.now < deadline {
            do { return try registrationLock(exclusive: true) }
            catch XiaomiLinkFailure.locked where receiverConflict {
                try await Task.sleep(for: .milliseconds(100))
            }
        }
        throw XiaomiLinkFailure.locked
    }

    // One stable, empty inode per sandbox. Never unlink it or pass the descriptor to the helper.
    // flock is nonblocking and tied to the open file description, independent of the task's thread.
    private func registrationLock(exclusive: Bool) throws -> FileHandle {
        do {
            try FileManager.default.createDirectory(at: lockDirectory, withIntermediateDirectories: true,
                                                    attributes: [.posixPermissions: 0o700])
        } catch { throw XiaomiLinkFailure.locked }
        let dir = open(lockDirectory.path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        guard dir >= 0 else { throw XiaomiLinkFailure.locked }
        defer { close(dir) }
        var info = stat()
        guard fstat(dir, &info) == 0, info.st_uid == geteuid(), info.st_mode & 0o077 == 0 else {
            throw XiaomiLinkFailure.locked
        }
        let fd = openat(dir, "registration.lock", O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK, 0o600)
        guard fd >= 0 else { throw XiaomiLinkFailure.locked }
        guard fstat(fd, &info) == 0, info.st_mode & S_IFMT == S_IFREG, info.st_uid == geteuid(),
              info.st_mode & 0o077 == 0, info.st_nlink == 1, info.st_size == 0,
              flock(fd, (exclusive ? LOCK_EX : LOCK_SH) | LOCK_NB) == 0 else {
            close(fd)
            throw XiaomiLinkFailure.locked
        }
        return FileHandle(fileDescriptor: fd, closeOnDealloc: true)
    }

    private func start(_ activity: Activity, action: @escaping @MainActor () async throws -> Void) {
        self.activity = activity
        failure = nil
        let token = generation
        work = Task {
            do {
                try Task.checkCancellation()
                try await action()
                if token == generation { finish(nil) }
            } catch {
                if token == generation { finish(error as? XiaomiLinkFailure ?? .unavailable) }
            }
        }
    }

    private func finish(_ reason: XiaomiLinkFailure?) {
        try? operationLock?.close()
        operationLock = nil
        qr = nil
        work = nil
        switch (reason, activity) {
        case (.timeout, .waitingForApproval): failure = .approvalUnknown
        case (.timeout, .registering), (.timeout, .verifying): failure = .registrationTimeout
        default: failure = reason
        }
        if let failure, failure != .denied,
           failure == .approvalUnknown || activity == .registering || activity == .verifying || activity == .saving {
            // The service may already have processed the request, even if the
            // response, local verification or save was interrupted.
            registrationMayExist = true
        }
        activity = .idle
        if reason == nil && isLinked && sentRecord == nil { requestBinding() }
        else {
            if reason != nil && reason != .cancelled { bindingRequested = false }
            prepareIfIdle()
        }
    }
}

extension XiaomiLinkModel {
    var activityLabel: String {
        switch activity {
        case .linking: L("Getting QR code…", "正在获取二维码…")
        case .waitingForApproval: L("Waiting for approval…", "等待手机确认…")
        case .registering: L("Registering this Mac…", "正在注册这台 Mac…")
        case .checking, .verifying: L("Verifying locally…", "正在本地验证…")
        case .saving: L("Saving to Keychain…", "正在保存到钥匙串…")
        case .removing: L("Removing from this Mac…", "正在解除关联…")
        case .idle: ""
        }
    }
}

// Match the painted bounds of AppIcon.icns (35 pt inside a 40 pt frame).
private struct XiaomiArtwork: View {
    let logo: NSImage
    let size: CGFloat

    var body: some View {
        Image(nsImage: logo).resizable().interpolation(.high).scaledToFit()
            .frame(width: size, height: size)
            .clipShape(RoundedRectangle(cornerRadius: size * 0.22, style: .circular))
    }
}

struct XiaomiLinkSettings<Artwork: View>: View {
    @ObservedObject var model: XiaomiLinkModel
    let logo: NSImage?
    let artwork: Artwork
    let autoAcceptTrusted: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 10) {
                if let logo {
                    XiaomiArtwork(logo: logo, size: 31)
                        .frame(width: 38, height: 38)
                        .accessibilityHidden(true)
                }
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 6) {
                        Text(L("Xiaomi Account", "小米账号")).font(.headline)
                        if model.busy {
                            ProgressView().controlSize(.small).accessibilityHidden(true)
                        } else if model.isLinked {
                            Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
                                .accessibilityLabel(L("Linked", "已关联"))
                        }
                    }
                    Text(model.busy ? model.activityLabel : status)
                        .font(.callout).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 0)
                if model.busy {
                    if model.activity.canCancelLink {
                        Button(L("Cancel", "取消"), action: model.cancel).fixedSize()
                    }
                } else {
                    controls.fixedSize()
                }
            }
            if !model.showingPairing, let failure = model.failure, failure != .cancelled,
               failure != .expired || model.state != .expired {
                Text(failure.message).font(.callout).foregroundStyle(.red)
            }
            if !model.showingPairing && model.registrationMayExist && !model.busy && model.failure != .registrationTimeout {
                Text(L("Xiaomi may already have registered this Mac. anDrop won’t retry automatically.",
                       "小米可能已完成注册，anDrop 不会自动重试。")).font(.callout).foregroundStyle(.secondary)
            }
        }
        .fixedSize(horizontal: false, vertical: true)
        .sheet(isPresented: Binding(get: { model.showingPairing }, set: { visible in
            if !visible && model.showingPairing { model.cancel() }
        })) {
            XiaomiPairingSheet(model: model, logo: logo, artwork: artwork, autoAcceptTrusted: autoAcceptTrusted)
        }
        .alert(L("Unlink on this Mac?", "解除小米账号关联？"),
               isPresented: Binding(get: { model.confirmingRemoval }, set: { _ in })) {
            Button(L("Cancel", "取消"), role: .cancel, action: model.cancel)
            Button(L("Unlink", "解除关联"), role: .destructive, action: model.unlink)
        } message: {
            Text(L("This removes local credentials only. The PC may remain registered with Xiaomi.",
                   "只会删除这台 Mac 上的凭据。小米仍可能保留这台 Mac 的注册记录。"))
        }
    }

    private var status: String {
        switch model.state {
        case .empty: L("Link this Mac using Xiaomi Account on your phone.",
                       "用手机上的「小米账号」扫码关联。")
        case .unknown: L("Account status unknown", "尚未确认关联状态")
        case .unverified where model.failure == .outdated: L("Link this Mac again", "需要重新关联")
        case .unverified: L("Verification required", "需要重新验证")
        case .linked where model.canUseBinding: L("Verified devices on this account are trusted.", "已信任该账号下通过验证的设备。")
        case .linked where model.isLinked: L("Linked. Account verification is unavailable.", "已关联，账号验证暂不可用。")
        case .linked, .expired: L("Registration expired. Unlink before registering again.", "注册已过期。请解除关联后重新扫码。")
        }
    }

    @ViewBuilder private var controls: some View {
        switch model.state {
        case .empty:
            Button(L("Link Account", "关联账号"), action: model.begin)
                .accessibilityLabel(L("Link Xiaomi Account", "关联小米账号"))
        case .unknown:
            Button(L("Check Keychain", "检查钥匙串"), action: model.restore)
        case .linked, .expired, .unverified:
            VStack(alignment: .trailing, spacing: 6) {
                if model.state == .unverified && model.failure != .outdated {
                    Button(L("Verify again", "重新验证"), action: model.restore)
                }
                Button(L("Unlink", "解除关联"), role: .destructive, action: model.beginUnlink)
                    .accessibilityLabel(L("Unlink on this Mac", "在这台 Mac 上解除关联"))
            }
        }
    }
}

private struct XiaomiPairingSheet<Artwork: View>: View {
    @ObservedObject var model: XiaomiLinkModel
    let logo: NSImage?
    let artwork: Artwork
    let autoAcceptTrusted: Bool

    var body: some View {
        VStack(spacing: 0) {
            VStack(spacing: 14) {
                HStack(spacing: 9) {
                    artwork
                    ForEach(0..<3, id: \.self) { _ in
                        Circle().fill(.tertiary).frame(width: 4, height: 4)
                    }
                    if let logo {
                        XiaomiArtwork(logo: logo, size: 35)
                            .frame(width: 40, height: 40)
                    }
                }
                .accessibilityHidden(true)
                Text(title).font(.title2.bold()).accessibilityAddTraits(.isHeader)
                content
            }
            .multilineTextAlignment(.center)
            .fixedSize(horizontal: false, vertical: true)
            .padding(24)
            .frame(maxWidth: .infinity)
            Divider()
            HStack(spacing: 10) {
                Spacer()
                actions
            }
            .buttonBorderShape(.capsule)
            .padding(.horizontal, 18).padding(.vertical, 14)
        }
        .frame(width: 440)
        .interactiveDismissDisabled(model.busy && !model.activity.canCancelLink)
    }

    private var title: String {
        if model.needsConsent { return L("Link Xiaomi Account", "关联小米账号") }
        if model.qr != nil { return L("Scan to link this Mac", "扫码关联这台 Mac") }
        if model.busy { return model.activityLabel }
        if model.isLinked { return L("Xiaomi Account linked", "已关联小米账号") }
        return L("Couldn’t link this Mac", "未能关联这台 Mac")
    }

    private var receiveHint: some View {
        VStack(alignment: model.needsConsent ? .leading : .center, spacing: 4) {
            Text(autoAcceptTrusted
                 ? L("Files from verified devices on this account are accepted automatically.",
                     "自动接收同一账号下已验证设备发来的文件。")
                 : L("You’ll be asked to accept files even from verified devices on this account.",
                     "接收同一账号下已验证设备发来的文件时，仍需确认。"))
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(SettingsSection.autoAcceptPath)
                    .foregroundStyle(.secondary)
                HStack(spacing: 3) {
                    Image(systemName: autoAcceptTrusted ? "checkmark.circle.fill" : "xmark.circle.fill")
                        .accessibilityHidden(true)
                    Text(autoAcceptTrusted ? L("On", "已开启") : L("Off", "已关闭"))
                }
                .foregroundStyle(autoAcceptTrusted ? Color.green : Color.secondary)
                .fixedSize()
            }
            .font(.callout)
            .accessibilityElement(children: .combine)
        }
        .fixedSize(horizontal: false, vertical: true)
    }

    @ViewBuilder private var content: some View {
        if model.needsConsent {
            Text(L("Use your own Xiaomi Account to register this Mac as a PC.",
                   "登录后，这台 Mac 将注册到你的小米账号。"))
            VStack(alignment: .leading, spacing: 12) {
                Label(L("anDrop will request a QR code from Xiaomi. Scan it and confirm sign-in on your phone.",
                        "anDrop 会连接小米获取二维码。请用自己的小米账号扫码登录。"), systemImage: "qrcode")
                Label(L("Credentials are saved only in this Mac’s Keychain. Xiaomi may keep the PC registration even if you cancel or unlink.",
                        "登录凭据只保存在这台 Mac 的钥匙串中。取消或解除关联后，小米仍可能保留这台 Mac 的注册记录。"), systemImage: "lock")
                Label { receiveHint } icon: { Image(systemName: "arrow.up.arrow.down") }
            }
            .multilineTextAlignment(.leading).labelStyle(.titleAndIcon)
            .font(.callout).padding(16).frame(maxWidth: .infinity, alignment: .leading)
            .background(.primary.opacity(0.045), in: RoundedRectangle(cornerRadius: 12))
        } else if let image = model.qr {
            Text(L("On your phone, go to Settings → Xiaomi Account → Scan.\nScan this code and confirm sign-in.",
                   "在手机上打开「设置 → 小米账号 → 扫一扫」，扫码确认登录。"))
            Image(decorative: image, scale: 1).interpolation(.none).resizable()
                .frame(width: 220, height: 220).padding(12)
                .background(.white, in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.black.opacity(0.08)))
                .privacySensitive()
            Text(L("Keep this QR code private.", "请勿分享此二维码。"))
                .font(.callout).foregroundStyle(.secondary)
        } else if model.busy {
            ProgressView().controlSize(.regular).padding(12)
        } else if model.isLinked {
            Image(systemName: "checkmark.circle.fill").font(.largeTitle).foregroundStyle(.green)
            receiveHint
        } else {
            Text((model.failure ?? .expired).message)
            if model.registrationMayExist && model.failure != .registrationTimeout {
                Text(L("Xiaomi may already have registered this Mac. anDrop won’t retry automatically.",
                       "小米可能已完成注册，anDrop 不会自动重试。"))
                    .font(.callout).foregroundStyle(.secondary)
            }
        }
    }

    @ViewBuilder private var actions: some View {
        if model.needsConsent {
            Button(L("Cancel", "取消"), action: model.cancel).keyboardShortcut(.cancelAction)
            Button(L("Agree and Connect to Xiaomi", "同意并连接小米"), action: model.confirmLink)
                .buttonStyle(.borderedProminent)
        } else if model.busy {
            Button(L("Cancel", "取消"), action: model.cancel)
                .keyboardShortcut(.cancelAction).disabled(!model.activity.canCancelLink)
        } else if !model.isLinked && model.state == .empty {
            Button(L("Close", "关闭"), action: model.cancel).keyboardShortcut(.cancelAction)
            Button(L("Link Account", "关联账号"), action: model.begin).buttonStyle(.borderedProminent)
        } else {
            Button(L("Done", "完成"), action: model.cancel).keyboardShortcut(.defaultAction)
        }
    }
}
