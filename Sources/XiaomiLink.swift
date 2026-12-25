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
    case locked, keychainLocked, changed, qrRequestFailed, qrLoginFailed, qrExpired, approvalUnknown, registrationTimeout

    @MainActor var message: String {
        switch self {
        case .invalid: L("Couldn’t verify the response or registration.", "无法验证服务响应或注册信息。")
        case .expired: L("Registration expired.", "注册已过期。")
        case .qrRequestFailed: L("Couldn’t get the Xiaomi Account sign-in QR code. Click “Link Account” to try again.",
                                 "小米账号登录二维码请求失败。请点击“关联账号”重试。")
        case .qrLoginFailed: L("Xiaomi couldn’t complete QR sign-in (70036). Click “Link Account” for a new code and scan it in Xiaomi Account on your phone.",
                               "小米账号扫码登录失败（70036）。请点击“关联账号”获取新二维码，用手机「小米账号」中的扫一扫重试。")
        case .qrExpired: L("QR approval timed out. Click “Link Account” to get a new code.",
                           "二维码授权超时。请点击“关联账号”获取新二维码。")
        case .approvalUnknown: L("Time ran out before anDrop could confirm whether you approved on your phone.",
                                 "等待超时，anDrop 无法确认你是否已在手机上授权。")
        case .registrationTimeout: L("Registration timed out after approval. Xiaomi may have registered this Mac. anDrop won’t retry automatically.",
                                     "授权后注册超时。小米可能已注册这台 Mac，anDrop 不会自动重试。")
        case .denied: L("Xiaomi declined authorization or requires further verification.", "小米拒绝了授权或要求进一步验证。")
        case .network: L("Xiaomi is busy or unreachable.", "小米服务繁忙或无法连接。")
        case .timeout: L("The request timed out.", "请求超时。")
        case .unavailable: L("Account helper unavailable.", "账号服务不可用。")
        case .keychain: L("Keychain operation failed. Check the saved registration.", "钥匙串操作失败，请检查已保存的注册信息。")
        case .keychainLocked: L("Unlock this Mac to check the registration.", "请解锁这台 Mac 以检查注册信息。")
        case .cancelled: L("Cancelled.", "已取消。")
        case .locked: L("Can’t change the registration right now. Close any other copy of anDrop and try again.",
                        "暂时无法更改注册信息。请关闭其他正在运行的 anDrop 后重试。")
        case .changed: L("The saved registration changed. Check Keychain again before unlinking.",
                         "已保存的注册信息有变。请重新检查钥匙串后再解除关联。")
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

@MainActor final class XiaomiLinkModel: ObservableObject {
    static var isAvailable: Bool {
        Bundle.main.object(forInfoDictionaryKey: "anDropXiaomiRegistration") as? Bool == true
    }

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

    @Published private(set) var state: State = .unknown
    @Published private(set) var activity: Activity = .idle
    @Published private(set) var failure: XiaomiLinkFailure?
    @Published private(set) var qr: CGImage?
    @Published private(set) var registrationMayExist = false
    @Published private(set) var showingPairing = false
    @Published private(set) var needsConsent = false
    @Published private(set) var confirmingRemoval = false
    var busy: Bool { activity != .idle }
    var isLinked: Bool {
        if case .linked(let expiry) = state { return expiry > Date() }
        return false
    }

    private let storage: any XiaomiLinkStorage
    private let helper: any XiaomiAccountRunning
    private let lockDirectory: URL
    private var operationLock: FileHandle?
    // Compare the exact displayed record without retaining credentials or exposing an ID.
    private var displayedRecord: SHA256.Digest?
    private var work: Task<Void, Never>?
    private var expiryTask: Task<Void, Never>?
    private var termination: AnyCancellable?
    private var generation = 0
    private var sleeping = false

    convenience init() {
        self.init(storage: XiaomiLinkKeychain(), helper: XiaomiAccountProcess(),
                  lockDirectory: FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("com.takeruf.anDrop.xiaomi-link"))
    }

    init(storage: any XiaomiLinkStorage, helper: any XiaomiAccountRunning, lockDirectory: URL) {
        self.storage = storage
        self.helper = helper
        self.lockDirectory = lockDirectory
        termination = NotificationCenter.default.publisher(for: NSApplication.willTerminateNotification)
            .sink { [weak self] _ in self?.shutdown() }
    }

    func sleep() {
        sleeping = true
        cancel()
    }

    func wake() {
        sleeping = false
        expireIfNeeded()
    }

    func shutdown() {
        sleeping = true
        expiryTask?.cancel()
        cancel()
        helper.stop()
    }

    func expireIfNeeded(now: Date = Date()) {
        guard case .linked(let expiry) = state, expiry <= now else { return }
        state = .expired
    }

    func restore() {
        guard !sleeping, !busy, !needsConsent, !confirmingRemoval else { return }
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
            self.markLinked(value)
        }
    }

    func cancel() {
        showingPairing = false
        needsConsent = false
        confirmingRemoval = false
        // Never interrupt a committed Keychain save or removal.
        guard activity.canCancelLink || (activity == .checking && work != nil)
        else { return }
        generation += 1
        work?.cancel()
        helper.stop()
        finish(.cancelled)
    }

    func beginUnlink() {
        guard !busy, !needsConsent, !confirmingRemoval, displayedRecord != nil else { return }
        confirmingRemoval = true
    }

    func unlink() {
        guard confirmingRemoval, !busy, let expected = displayedRecord else { return }
        confirmingRemoval = false
        start(.removing) {
            self.operationLock = try self.registrationLock(exclusive: true)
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
        }
    }

    private func load() async throws -> XiaomiLinkRecord? {
        let token = generation
        let record: XiaomiLinkRecord?
        do { record = try await storage.load() }
        catch {
            guard token == generation, !Task.isCancelled else { throw CancellationError() }
            displayedRecord = nil
            state = .unknown
            if error as? XiaomiLinkKeychainError == .locked {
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
            displayedRecord = nil
            state = .empty
            return nil
        }
        do { try await verify(record) }
        catch {
            guard token == generation, !Task.isCancelled else { throw CancellationError() }
            displayedRecord = SHA256.hash(data: record.data)
            state = error as? XiaomiLinkFailure == .expired ? .expired : .unverified
            throw error
        }
        guard token == generation else { throw CancellationError() }
        markLinked(record)
        return record
    }

    private func verify(_ record: XiaomiLinkRecord) async throws {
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
        case .removing: L("Removing from this Mac…", "正在从这台 Mac 移除…")
        case .idle: ""
        }
    }
}

struct XiaomiLinkSettings<Artwork: View>: View {
    @ObservedObject var model: XiaomiLinkModel
    let logo: NSImage?
    let artwork: Artwork

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 10) {
                if let logo {
                    Image(nsImage: logo).resizable().interpolation(.high).scaledToFit()
                        .frame(width: 31, height: 31)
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
                       "小米可能已注册这台 Mac，anDrop 不会自动重试。")).font(.callout).foregroundStyle(.secondary)
            }
        }
        .fixedSize(horizontal: false, vertical: true)
        .sheet(isPresented: Binding(get: { model.showingPairing }, set: { visible in
            if !visible && model.showingPairing { model.cancel() }
        })) {
            XiaomiPairingSheet(model: model, logo: logo, artwork: artwork)
        }
        .alert(L("Unlink on this Mac?", "在这台 Mac 上解除关联？"),
               isPresented: Binding(get: { model.confirmingRemoval }, set: { _ in })) {
            Button(L("Cancel", "取消"), role: .cancel, action: model.cancel)
            Button(L("Unlink", "解除关联"), role: .destructive, action: model.unlink)
        } message: {
            Text(L("This removes local credentials only. The PC may remain registered with Xiaomi.",
                   "仅删除本机凭据，不会远程注销小米账号下的电脑。"))
        }
    }

    private var status: String {
        switch model.state {
        case .empty: L("Scan with Xiaomi Account on your phone to link this Mac.",
                       "用手机上的「小米账号」扫码关联这台 Mac。")
        case .unknown: L("Check account status", "检查账号状态")
        case .unverified: L("Verify this Mac again", "请重新验证这台 Mac")
        case .linked where model.isLinked: L("Linked. Transfers still require approval.", "已关联，接收文件仍需确认。")
        case .linked, .expired: L("Registration expired. Unlink before registering again.", "注册已过期，请先解除关联再重新注册。")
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
                if model.state == .unverified {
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

    var body: some View {
        VStack(spacing: 0) {
            VStack(spacing: 14) {
                HStack(spacing: 9) {
                    artwork
                    ForEach(0..<3, id: \.self) { _ in
                        Circle().fill(.tertiary).frame(width: 4, height: 4)
                    }
                    if let logo {
                        Image(nsImage: logo).resizable().interpolation(.high).scaledToFit()
                            .frame(width: 32, height: 32).frame(width: 40, height: 40)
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

    @ViewBuilder private var content: some View {
        if model.needsConsent {
            Text(L("Use your own Xiaomi Account to register this Mac as a PC.",
                   "使用你在手机上登录的本人小米账号，将这台 Mac 注册为电脑。"))
            VStack(alignment: .leading, spacing: 12) {
                Label(L("anDrop will contact Xiaomi to get a QR code. Approve sign-in on your phone.",
                        "anDrop 将连接小米获取二维码。请在手机上扫码并确认登录。"), systemImage: "qrcode")
                Label(L("Credentials are saved only in this Mac’s Keychain. Xiaomi may keep the PC registration even if you cancel or unlink.",
                        "凭据仅保存在本机钥匙串中。即使取消或解除关联，小米仍可能保留电脑注册记录。"), systemImage: "lock")
                Label(L("File transfers still require approval.",
                        "接收文件仍需确认。"), systemImage: "arrow.up.arrow.down")
            }
            .multilineTextAlignment(.leading).labelStyle(.titleAndIcon)
            .font(.callout).padding(16).frame(maxWidth: .infinity, alignment: .leading)
            .background(.primary.opacity(0.045), in: RoundedRectangle(cornerRadius: 12))
        } else if let image = model.qr {
            Text(L("On your phone, open Xiaomi Account, scan this code and approve sign-in.",
                   "打开手机上的「小米账号」，用「扫一扫」扫描下方二维码并确认登录。"))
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
            Text(L("This Mac is registered. File transfers still require approval.",
                   "这台 Mac 已注册。接收文件仍需确认。"))
        } else {
            Text((model.failure ?? .expired).message)
            if model.registrationMayExist && model.failure != .registrationTimeout {
                Text(L("Xiaomi may already have registered this Mac. anDrop won’t retry automatically.",
                       "小米可能已注册这台 Mac，anDrop 不会自动重试。"))
                    .font(.callout).foregroundStyle(.secondary)
            }
        }
    }

    @ViewBuilder private var actions: some View {
        if model.needsConsent {
            Button(L("Cancel", "取消"), action: model.cancel).keyboardShortcut(.cancelAction)
            Button(L("I agree · Connect to Xiaomi", "本人同意并连接小米"), action: model.confirmLink)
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
