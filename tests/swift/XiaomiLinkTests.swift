// SPDX-License-Identifier: GPL-3.0-only
import Darwin
import Foundation
import ImageIO
import Testing
@testable import anDropIdentity

@MainActor final class XiaomiLinkTests {
    private let lockDirectory = URL.temporaryDirectory.appending(component: UUID().uuidString)
    deinit { try? FileManager.default.removeItem(at: lockDirectory) }

    // Only single-byte placeholders inside the PEM envelopes.
    private func fixture(expired: Bool = false, deviceType: Int = 14) throws -> XiaomiLinkRecord {
        let expires = expired ? 42 : Int(Date().timeIntervalSince1970) + 3600
        let json = #"{"version":1,"userID":"123","deviceID":"androp-mac-00000000000000000000000000000000","deviceType":\#(deviceType),"privateKey":"-----BEGIN PRIVATE KEY-----\nQQ==\n-----END PRIVATE KEY-----\n","issuer":"-----BEGIN CERTIFICATE-----\nQg==\n-----END CERTIFICATE-----\n","certificate":"-----BEGIN CERTIFICATE-----\nQw==\n-----END CERTIFICATE-----\n","expiresAt":\#(expires)}"#
        return try XiaomiLinkRecord(validating: Data(json.utf8))
    }

    private actor Memory: XiaomiLinkStorage {
        var value: XiaomiLinkRecord?
        var fault: String?
        var removals = 0
        var reads = 0
        let lockDirectory: URL?
        init(_ value: XiaomiLinkRecord? = nil, checkingLockIn lockDirectory: URL? = nil) {
            self.value = value
            self.lockDirectory = lockDirectory
        }
        private func checkExclusiveAccess() throws {
            guard let lockDirectory else { return }
            let fd = open(lockDirectory.appending(component: "registration.lock").path, O_RDWR | O_CLOEXEC)
            try #require(fd >= 0)
            defer { close(fd) }
            let blocked = flock(fd, LOCK_SH | LOCK_NB) == -1 && errno == EWOULDBLOCK
            try #require(blocked)
        }
        func fail(_ name: String?) { fault = name }
        func replace(with record: XiaomiLinkRecord?) { value = record }
        func load() throws -> XiaomiLinkRecord? {
            reads += 1
            if fault == "locked" { throw XiaomiLinkKeychainError.locked }
            if fault == "denied" { throw XiaomiLinkKeychainError.denied }
            guard fault != "load" else { throw XiaomiLinkFailure.keychain }
            return value
        }
        func save(_ record: XiaomiLinkRecord) throws {
            try checkExclusiveAccess()
            guard value == nil, fault != "save" else { throw XiaomiLinkFailure.keychain }
            value = record
        }
        func remove() throws {
            try checkExclusiveAccess()
            removals += 1
            guard fault != "remove" else { throw XiaomiLinkFailure.keychain }
            value = nil
        }
    }

    enum LinkStep: Sendable { case qr, approved }

    private final class Fake: XiaomiAccountRunning {
        let record: XiaomiLinkRecord
        var links = 0, checks = 0, stops = 0, completedRuns = 0
        var linkReply: Data?
        var nextRead: (delay: Duration, bytes: Data)?
        var linkSteps: [LinkStep] = [.qr, .approved]
        var holdLinkAt: XiaomiLinkModel.Activity?
        var holdCheck = false
        var checkFailure: XiaomiLinkFailure?
        var pending: CheckedContinuation<Void, Never>?
        init(_ record: XiaomiLinkRecord) { self.record = record }
        func stop() { stops += 1 }
        func run(_ request: XiaomiAccountRequest, qr: (CGImage) -> Void,
                 approved: () -> Void) async throws -> XiaomiLinkRecord? {
            defer { completedRuns += 1 }
            switch request {
            case .link:
                links += 1
                if let linkReply {
                    var now = ContinuousClock.now
                    var reply = XiaomiAccountReply(request, now: { now })
                    try reply.receive(linkReply, approved: approved) { image, _ in qr(image) }
                    if let nextRead {
                        now += nextRead.delay
                        // The process checks the deadline before reading buffered output.
                        try reply.checkDeadline()
                        try reply.receive(nextRead.bytes, approved: approved) { image, _ in qr(image) }
                    }
                    return try reply.finish(success: true)
                }
                // A cancelled run can return while its replacement is suspended.
                let pause = holdLinkAt
                if pause == .linking { await withCheckedContinuation { pending = $0 } }
                for step in linkSteps {
                    switch step {
                    case .qr:
                        qr(try XiaomiLinkTests.square())
                        if pause == .waitingForApproval { await withCheckedContinuation { pending = $0 } }
                    case .approved:
                        approved()
                        if pause == .registering { await withCheckedContinuation { pending = $0 } }
                    }
                }
                return record
            case .check:
                checks += 1
                if holdCheck { await withCheckedContinuation { pending = $0 } }
                if let checkFailure { throw checkFailure }
                return nil
            }
        }
    }

    private final class Engine: XiaomiBindingSink {
        var trusted = true, writable = true, hold = false
        var verification: CheckedContinuation<Void, Never>?
        var checks = 0, binds = 0, clears = 0
        var closed = false
        var expected: XiaomiLinkRecord?
        init(_ expected: XiaomiLinkRecord? = nil) { self.expected = expected }

        func verifyRecipient() async -> Bool {
            checks += 1
            if hold { await withCheckedContinuation { verification = $0 } }
            return trusted
        }

        func write(_ command: XiaomiBindingCommand) -> Bool {
            #expect(!closed)
            switch command {
            case .bind(let value):
                let matches = value.data == expected?.data
                #expect(matches)
                binds += 1
            case .clear: clears += 1
            }
            return writable
        }

        func close() { closed = true }
    }

    private static func square() throws -> CGImage {
        let context = CGContext(data: nil, width: 96, height: 96, bitsPerComponent: 8,
                                bytesPerRow: 96, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: 0)
        return try #require(context?.makeImage())
    }

    private func png() throws -> Data {
        let data = NSMutableData()
        let output = try #require(CGImageDestinationCreateWithData(data, "public.png" as CFString, 1, nil))
        CGImageDestinationAddImage(output, try Self.square(), nil)
        try #require(CGImageDestinationFinalize(output))
        return data as Data
    }

    private func waitFor(_ ready: () -> Bool) async throws {
        let limit = ContinuousClock.now + .seconds(2)
        while !ready(), ContinuousClock.now < limit { try await Task.sleep(for: .milliseconds(2)) }
        try #require(ready())
    }

    @Test func onlyPrivateChannelStartupFailureAllowsAnUnboundRestart() {
        func retry(_ code: Int32, linked: Bool = true, ready: Bool = false,
                   reason: Process.TerminationReason = .exit) -> Bool {
            XiaomiLinkedEngine.channelFailedAtLaunch(linked: linked, ready: ready, reason: reason, status: code)
        }
        #expect(retry(78))
        #expect(!retry(78, linked: false))
        #expect(!retry(78, ready: true))
        #expect(!retry(78, reason: .uncaughtSignal))
        for code: Int32 in [0, 1, 2, 77, 79] { #expect(!retry(code)) }
    }

    @Test(arguments: [false, true])
    func otherCopyWaitsForRevocationAndCannotReviveDeletedRegistration(exit: Bool) async throws {
        let record = try fixture(), first = Engine(record), store = Memory(record, checkingLockIn: lockDirectory)
        let a = XiaomiLinkModel(storage: store, helper: Fake(record), lockDirectory: lockDirectory)
        let b = XiaomiLinkModel(storage: store, helper: Fake(record), lockDirectory: lockDirectory)
        a.engineReady(first)
        try await waitFor { first.binds == 1 }
        a.receiveBinding(.ready)
        b.setReceiverConflict(true)
        b.restore()
        try await waitFor { !b.busy }
        b.beginUnlink()
        b.unlink()
        try await Task.sleep(for: .milliseconds(25))
        #expect(b.busy && a.canUseBinding)
        a.setReceiverConflict(true)
        a.receiveBinding(.ready)
        #expect(first.clears == 1 && !a.canUseBinding)
        try await Task.sleep(for: .milliseconds(120))
        #expect(b.busy)
        #expect(await store.removals == 0)
        if exit { a.engineStopped() } else { a.receiveBinding(.off) }
        try await waitFor { !b.busy }
        #expect(b.state == .empty && b.failure == nil)
        #expect(await store.removals == 1)
        let next = Engine(record)
        if exit { a.engineReady(next) }
        a.setReceiverConflict(false)
        try await waitFor { a.state == .empty }
        a.receiveBinding(.ready)
        #expect(!a.canUseBinding && first.binds == 1 && next.binds == 0)
    }

    @Test(arguments: [false, true])
    func otherCopyCannotUnlinkDuringValidationOrSignatureCheck(checkingSignature: Bool) async throws {
        let record = try fixture(), store = Memory(record), fake = Fake(record), engine = Engine(record)
        let a = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        let b = XiaomiLinkModel(storage: store, helper: Fake(record), lockDirectory: lockDirectory,
                                stopTimeout: .milliseconds(50))
        b.restore()
        try await waitFor { !b.busy }
        engine.hold = checkingSignature
        fake.holdCheck = !checkingSignature
        a.engineReady(engine)
        try await waitFor { fake.pending != nil || engine.verification != nil }
        b.setReceiverConflict(true)
        b.beginUnlink()
        b.unlink()
        try await waitFor { !b.busy }
        #expect(b.failure == .locked && b.state != .empty)
        #expect(await store.removals == 0)
        a.setReceiverConflict(true)
        b.beginUnlink()
        b.unlink()
        try await waitFor { b.state == .empty }
        fake.pending?.resume()
        engine.verification?.resume()
        a.setReceiverConflict(false)
        try await waitFor { a.state == .empty }
        #expect(engine.binds == 0 && !a.canUseBinding)
        #expect(await store.removals == 1)
    }

    @Test func cancellingUnlinkDuringSignatureCheckRestartsFromStorage() async throws {
        let record = try fixture(), store = Memory(record), engine = Engine(record)
        let model = XiaomiLinkModel(storage: store, helper: Fake(record), lockDirectory: lockDirectory)
        engine.hold = true
        model.engineReady(engine)
        try await waitFor { engine.verification != nil }
        model.beginUnlink()
        let other = try replacement(record)
        await store.replace(with: other)
        engine.expected = other
        engine.hold = false
        engine.verification?.resume()
        model.cancel()
        try await waitFor { engine.binds == 1 }
        #expect(engine.checks == 2 && !model.confirmingRemoval)
        #expect(await store.removals == 0)
    }

    @Test(arguments: [false, true])
    func missingOffTimesOutButRetainsLockUntilStopIsConfirmed(exit: Bool) async throws {
        let record = try fixture(), store = Memory(record), engine = Engine(record)
        let a = XiaomiLinkModel(storage: store, helper: Fake(record), lockDirectory: lockDirectory,
                                stopTimeout: .milliseconds(40))
        let b = XiaomiLinkModel(storage: store, helper: Fake(record), lockDirectory: lockDirectory)
        a.engineReady(engine)
        try await waitFor { engine.binds == 1 }
        a.receiveBinding(.ready)
        a.beginUnlink()
        a.unlink()
        try await waitFor { !a.busy }
        #expect(a.failure == .unavailable && !a.canUseBinding && engine.closed)
        b.restore()
        try await waitFor { !b.busy }
        b.beginUnlink()
        b.unlink()
        try await waitFor { !b.busy }
        #expect(b.failure == .locked)
        #expect(await store.removals == 0)
        if exit {
            a.engineStopped()
            a.engineReady(Engine(record))
        } else {
            a.receiveBinding(.off)
        }
        a.retryLockedRead()
        #expect(await store.removals == 0)
        b.beginUnlink()
        b.unlink()
        try await waitFor { !b.busy }
        #expect(b.state == .empty && !a.canUseBinding)
        #expect(await store.removals == 1)
    }

    @Test(arguments: [false, true])
    func silentBindRetainsLeaseUntilOffOrExit(exit: Bool) async throws {
        let record = try fixture(), store = Memory(record, checkingLockIn: lockDirectory)
        let engine = Engine(record), fake = Fake(record)
        let a = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory,
                                bindingTimeout: .milliseconds(40))
        let b = XiaomiLinkModel(storage: store, helper: Fake(record), lockDirectory: lockDirectory)
        var withdrawn = 0
        a.onBindingLost = { withdrawn += 1 }
        a.engineReady(engine)
        try await waitFor { a.bindingIssue == .timedOut }
        #expect(engine.closed && engine.clears == 1 && withdrawn == 1)
        a.engineReady(engine)
        a.engineReady(Engine(record)) // A new ready event is not a stop acknowledgement.
        a.retryLockedRead()
        a.restore()
        try await waitFor { !a.busy }
        for late in [XiaomiLinkModel.BindingState.ready, .invalid, .expired] { a.receiveBinding(late) }
        #expect(a.isLinked && !a.canUseBinding && a.bindingIssue == .timedOut)
        #expect(engine.binds == 1 && fake.links == 0 && fake.checks == 2)
        b.restore()
        try await waitFor { !b.busy }
        b.beginUnlink()
        b.unlink()
        try await waitFor { !b.busy }
        #expect(b.failure == .locked)
        #expect(await store.removals == 0)
        if exit { a.engineStopped() } else { a.receiveBinding(.off) }
        a.receiveBinding(.ready)
        b.beginUnlink()
        b.unlink()
        try await waitFor { b.state == .empty }
        #expect(!a.canUseBinding && engine.binds == 1 && withdrawn == 1)
        #expect(await store.removals == 1)
    }

    @Test func bindTimeoutDuringRecheckRequiresFreshEngineVerification() async throws {
        let record = try fixture(), store = Memory(record), fake = Fake(record), first = Engine(record)
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory,
                                    bindingTimeout: .milliseconds(150))
        model.engineReady(first)
        try await waitFor { first.binds == 1 }
        fake.holdCheck = true
        model.restore()
        try await waitFor { fake.pending != nil && model.bindingIssue == .timedOut }
        fake.holdCheck = false
        fake.pending?.resume()
        try await waitFor { !model.busy }
        model.receiveBinding(.ready)
        #expect(model.bindingIssue == .timedOut && !model.canUseBinding && first.binds == 1)
        model.engineStopped()
        let other = try replacement(record)
        await store.replace(with: other)
        let next = Engine(other)
        model.engineReady(next)
        try await waitFor { next.binds == 1 }
        #expect(model.bindingIssue == nil && !model.canUseBinding && next.checks == 1)
        #expect(fake.checks == 3 && fake.links == 0)
        model.receiveBinding(.ready)
        try await Task.sleep(for: .milliseconds(220))
        #expect(model.canUseBinding && !next.closed && next.clears == 0)
        model.engineStopped()
    }

    @Test(arguments: [false, true], [false, true])
    func interruptedBindWaitsForOffAfterResume(conflict: Bool, responds: Bool) async throws {
        let record = try fixture(), fake = Fake(record), engine = Engine(record)
        let model = XiaomiLinkModel(storage: Memory(record), helper: fake, lockDirectory: lockDirectory,
                                    bindingTimeout: .milliseconds(100))
        model.engineReady(engine)
        try await waitFor { engine.binds == 1 }
        if conflict { model.setReceiverConflict(true) } else { model.sleep() }
        try await Task.sleep(for: .milliseconds(160))
        #expect(model.bindingIssue == nil && !engine.closed && engine.clears == 1)
        if conflict { model.setReceiverConflict(false) } else { model.wake() }
        model.receiveBinding(.ready)
        #expect(!model.canUseBinding && engine.binds == 1)
        if responds {
            model.receiveBinding(.off)
            try await waitFor { engine.binds == 2 }
            #expect(!model.canUseBinding && engine.checks == 2 && fake.checks == 2)
            model.receiveBinding(.ready)
            #expect(model.canUseBinding)
        } else {
            // Expiry cancels preparation, but cannot cancel a pending off deadline.
            if conflict { model.expireIfNeeded(now: record.expiresAt) }
            try await waitFor { model.bindingIssue == .timedOut }
            model.receiveBinding(.off)
            model.receiveBinding(.ready)
            #expect(!model.canUseBinding && engine.closed && engine.binds == 1 && engine.clears == 1)
        }
        model.engineStopped()
    }

    @Test func missingChannelSurvivesRestoreUntilRelaunch() async throws {
        let record = try fixture(), store = Memory(record), fake = Fake(record)
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        model.bindingChannelUnavailable()
        model.restore()
        try await waitFor { !model.busy }
        model.receiveBinding(.ready)
        #expect(model.isLinked && !model.canUseBinding && model.bindingIssue == .unavailable)
        let fresh = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        let engine = Engine(record)
        fresh.engineReady(engine)
        try await waitFor { engine.binds == 1 }
        #expect(fresh.bindingIssue == nil && !fresh.canUseBinding && engine.checks == 1)
        fresh.receiveBinding(.ready)
        #expect(fresh.canUseBinding && fake.links == 0 && fake.checks == 2)
        fresh.engineStopped()
    }

    @Test func alreadyRemovedWhilePromptIsOpenDoesNotDeleteAgain() async throws {
        let record = try fixture(), store = Memory(record, checkingLockIn: lockDirectory)
        let a = XiaomiLinkModel(storage: store, helper: Fake(record), lockDirectory: lockDirectory)
        let b = XiaomiLinkModel(storage: store, helper: Fake(record), lockDirectory: lockDirectory)
        a.restore()
        b.restore()
        try await waitFor { !a.busy && !b.busy }
        a.beginUnlink()
        b.beginUnlink()
        b.unlink()
        try await waitFor { b.state == .empty }
        a.unlink()
        try await waitFor { !a.busy }
        #expect(a.state == .empty && !a.confirmingRemoval)
        #expect(await store.removals == 1)
    }

    @Test func lockedFinalReadRetriesWithFreshVerificationAfterWake() async throws {
        let record = try fixture(), store = Memory(record), engine = Engine(record), fake = Fake(record)
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        engine.hold = true
        model.engineReady(engine)
        try await waitFor { engine.verification != nil }
        await store.fail("locked")
        engine.hold = false
        engine.verification?.resume()
        try await waitFor { model.failure == .keychainLocked }
        #expect(engine.binds == 0)
        model.sleep()
        await store.fail(nil)
        model.retryLockedRead()
        #expect(engine.checks == 1 && fake.checks == 1)
        model.wake()
        try await waitFor { engine.binds == 1 }
        #expect(engine.checks == 2 && fake.checks == 2)
    }

    @Test(arguments: ["locked", "denied", "load"])
    func onlyLockedWakeRetriesOnActivation(fault: String) async throws {
        let record = try fixture(), fake = Fake(record), engine = Engine(record), store = Memory(record)
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        model.engineReady(engine)
        try await waitFor { engine.binds == 1 }
        model.receiveBinding(.ready)
        model.sleep()
        await store.fail(fault)
        model.wake()
        model.receiveBinding(.off)
        try await waitFor { model.failure != nil }
        #expect(model.failure == (fault == "locked" ? .keychainLocked : .keychain))
        #expect(!model.canUseBinding)
        let reads = await store.reads
        await store.fail(nil)
        model.retryLockedRead()
        model.retryLockedRead()
        if fault == "locked" {
            try await waitFor { engine.binds == 2 }
            model.receiveBinding(.ready)
            #expect(model.canUseBinding && fake.checks == 2)
        } else {
            try await Task.sleep(for: .milliseconds(25))
            #expect(!model.canUseBinding && engine.binds == 1)
            #expect(await store.reads == reads)
        }
        #expect(fake.links == 0)
    }

    @Test func privateSocketFramesAndDiscardedStderr() throws {
        // In-process mock of fd 2. No process, network or signing calls.
        let socket = try #require(XiaomiBindingSocket())
        defer { socket.close() }
        let fd = socket.child.fileDescriptor
        #expect(fcntl(fd, F_GETFD) & FD_CLOEXEC != 0)
        let record = try fixture()
        let bytes = record.data + Data(repeating: 32, count: 16_384 - record.data.count)
        let padded = try XiaomiLinkRecord(validating: bytes)
        let expected = Data("{\"command\":\"bind\",\"record\":\"\(bytes.base64EncodedString())\"}\n".utf8)
        let clear = Data("{\"command\":\"clear\"}\n".utf8)
        let fakeNotification = Data("{\"event\":\"xiaomi_binding\",\"state\":\"ready\"}\n".utf8)
        try socket.child.write(contentsOf: fakeNotification)
        try #require(socket.write(.bind(padded)))
        try #require(socket.write(.clear))
        var buffer = [UInt8](repeating: 0, count: 48_000)
        let n = recv(fd, &buffer, buffer.count, MSG_DONTWAIT)
        try #require(n == expected.count + clear.count)
        let matches = Data(buffer.prefix(n)) == expected + clear
        #expect(matches)
        #expect(expected.count <= 24_000)
        try socket.child.close()
        #expect(!socket.write(.clear))
    }

    @Test func startupAndRestartBindOnceWithoutUserInteraction() async throws {
        let record = try fixture(), fake = Fake(record), first = Engine(record), next = Engine(record)
        let model = XiaomiLinkModel(storage: Memory(record), helper: fake, lockDirectory: lockDirectory)
        model.engineReady(first)
        model.engineReady(first)
        try await waitFor { first.binds == 1 }
        #expect(!model.canUseBinding && model.isLinked && fake.links == 0 && fake.checks == 1)
        model.receiveBinding(.ready)
        model.cancel()
        #expect(model.canUseBinding && first.clears == 0)
        model.restore()
        try await waitFor { !model.busy }
        #expect(first.binds == 1 && first.clears == 0 && fake.checks == 2)
        model.engineStopped()
        model.receiveBinding(.ready)
        #expect(first.closed && !model.canUseBinding)
        model.engineReady(next)
        try await waitFor { next.binds == 1 }
        #expect(fake.checks == 3 && next.checks == 1 && !model.canUseBinding)
        model.receiveBinding(.ready)
        model.shutdown()
        #expect(next.clears == 1 && next.closed && !model.canUseBinding)
    }

    @Test func emptyStartupAndQRRequireSaveAndFreshCheck() async throws {
        let record = try fixture(), fake = Fake(record), engine = Engine(record)
        let store = Memory(checkingLockIn: lockDirectory)
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        model.engineReady(engine)
        try await waitFor { model.state == .empty && !model.busy }
        #expect(model.failure == nil && fake.links == 0 && engine.binds == 0)
        await store.fail("save")
        model.begin()
        model.confirmLink()
        try await waitFor { !model.busy }
        #expect(engine.binds == 0 && model.failure == .keychain)
        await store.fail(nil)
        model.restore()
        try await waitFor { !model.busy }
        model.begin()
        model.confirmLink()
        try await waitFor { engine.binds == 1 }
        #expect(fake.links == 2 && fake.checks == 3 && engine.checks == 1)
        #expect(await store.value != nil)
        #expect(!model.canUseBinding)
    }

    @Test func readyDuringRestoreAndClosingSettingsCoalesce() async throws {
        let record = try fixture(), fake = Fake(record), engine = Engine(record)
        let model = XiaomiLinkModel(storage: Memory(record), helper: fake, lockDirectory: lockDirectory)
        fake.holdCheck = true
        model.restore()
        try await waitFor { fake.pending != nil }
        model.engineReady(engine)
        model.engineReady(engine)
        let old = fake.pending
        fake.pending = nil
        old?.resume()
        try await waitFor { fake.pending != nil }
        model.cancel()
        #expect(fake.stops == 0 && engine.binds == 0)
        fake.pending?.resume()
        try await waitFor { engine.binds == 1 }
        #expect(fake.checks == 2 && engine.checks == 1)
    }

    @Test func signatureFailureAndStaleVerificationNeverWrite() async throws {
        let record = try fixture(), fake = Fake(record)
        let denied = Engine(record), slow = Engine(record), live = Engine(record)
        let model = XiaomiLinkModel(storage: Memory(record), helper: fake, lockDirectory: lockDirectory)
        denied.trusted = false
        model.engineReady(denied)
        try await waitFor { model.failure == .unavailable }
        #expect(denied.binds == 0 && !model.canUseBinding)
        slow.hold = true
        model.engineReady(slow)
        try await waitFor { slow.verification != nil }
        model.engineStopped()
        model.engineReady(live)
        slow.verification?.resume()
        try await waitFor { live.binds == 1 }
        #expect(denied.closed && slow.closed && slow.binds == 0)
    }

    @Test func unlinkedDuringVerificationIgnoresLateSuccess() async throws {
        let record = try fixture(), fake = Fake(record), engine = Engine(record)
        let store = Memory(record, checkingLockIn: lockDirectory)
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        engine.hold = true
        model.engineReady(engine)
        try await waitFor { engine.verification != nil }
        model.beginUnlink()
        model.unlink()
        engine.verification?.resume()
        try await waitFor { model.state == .empty }
        #expect(engine.binds == 0 && !model.canUseBinding)
        #expect(await store.removals == 1)
    }

    @Test(arguments: ["replace", "remove", "denied"])
    func changedWhileCheckingRecipientCannotBind(change: String) async throws {
        let record = try fixture(), fake = Fake(record), engine = Engine(record)
        let store = Memory(record)
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        engine.hold = true
        model.engineReady(engine)
        try await waitFor { engine.verification != nil }
        if change == "denied" { await store.fail("denied") }
        else { await store.replace(with: change == "remove" ? nil : try replacement(record)) }
        engine.verification?.resume()
        try await waitFor { !model.isLinked }
        #expect(!model.canUseBinding && engine.binds == 0)
        #expect(model.state == (change == "remove" ? .empty : .unknown))
    }

    @Test(arguments: [false, true]) func socketFailureStopsOnlyBinding(duringClear: Bool) async throws {
        let record = try fixture(), fake = Fake(record), engine = Engine(record), store = Memory(record)
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        engine.writable = duringClear
        model.engineReady(engine)
        try await waitFor { engine.binds == 1 }
        if duringClear {
            model.receiveBinding(.ready)
            engine.writable = false
            model.beginUnlink()
            model.unlink()
            try await waitFor { !model.busy }
        }
        model.receiveBinding(.ready)
        #expect(engine.closed && !model.canUseBinding && model.failure == .unavailable)
        #expect(model.bindingIssue == .unavailable)
        model.sleep()
        model.wake()
        try await Task.sleep(for: .milliseconds(15))
        #expect(engine.binds == 1)
        #expect(await store.removals == 0)
        #expect(fake.links == 0)
    }

    @Test func sleepCancelsLateCheckAndWakeUsesFreshRecord() async throws {
        let record = try fixture(), fake = Fake(record), engine = Engine(record), store = Memory(record)
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        fake.holdCheck = true
        model.engineReady(engine)
        try await waitFor { fake.pending != nil }
        model.sleep()
        let other = try replacement(record)
        await store.replace(with: other)
        engine.expected = other
        fake.holdCheck = false
        fake.pending?.resume()
        model.wake()
        try await waitFor { engine.binds == 1 }
        #expect(fake.stops == 1 && fake.checks == 2 && engine.checks == 1)
    }

    @Test(arguments: ["ok", "remove", "changed"]) func unlinkStopsBeforeDeletion(outcome: String) async throws {
        let record = try fixture(), fake = Fake(record), engine = Engine(record)
        let store = Memory(record, checkingLockIn: lockDirectory)
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        var withdrawn = 0
        model.onBindingLost = { withdrawn += 1 }
        model.engineReady(engine)
        try await waitFor { engine.binds == 1 }
        model.receiveBinding(.ready)
        model.beginUnlink()
        if outcome == "remove" { await store.fail("remove") }
        if outcome == "changed" { await store.replace(with: try replacement(record)) }
        model.unlink()
        model.cancel()
        model.receiveBinding(.ready)
        #expect(engine.clears == 1 && withdrawn == 1 && !model.canUseBinding && model.busy)
        #expect(await store.removals == 0)
        model.receiveBinding(.off)
        try await waitFor { !model.busy }
        #expect(await store.removals == (outcome == "changed" ? 0 : 1))
        #expect((model.state == .empty) == (outcome == "ok"))
        #expect(!model.canUseBinding && engine.binds == 1)
        if outcome != "ok" {
            model.sleep()
            model.wake()
            #expect(engine.binds == 1 && !model.canUseBinding)
        }
    }

    private func replacement(_ original: XiaomiLinkRecord) throws -> XiaomiLinkRecord {
        let bytes = String(decoding: original.data, as: UTF8.self).replacingOccurrences(of: "Qw==", with: "RA==")
        return try XiaomiLinkRecord(validating: Data(bytes.utf8))
    }

    @Test func replacedBindingWaitsForOffAndRechecksAfterWake() async throws {
        let record = try fixture(), fake = Fake(record), engine = Engine(record)
        let store = Memory(record), other = try replacement(record)
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        model.engineReady(engine)
        try await waitFor { engine.binds == 1 }
        model.receiveBinding(.ready)
        await store.replace(with: other)
        engine.expected = other
        model.restore()
        try await waitFor { !model.busy }
        model.receiveBinding(.ready)
        #expect(engine.clears == 1 && engine.binds == 1 && !model.canUseBinding)
        model.receiveBinding(.off)
        try await waitFor { engine.binds == 2 }
        model.receiveBinding(.ready)
        #expect(model.canUseBinding)
        model.sleep()
        model.wake()
        model.receiveBinding(.ready)
        #expect(!model.canUseBinding && engine.clears == 2 && engine.binds == 2)
        model.receiveBinding(.off)
        try await waitFor { engine.binds == 3 }
        #expect(fake.checks == 4 && engine.checks == 3)
        model.receiveBinding(.ready)
        model.expireIfNeeded(now: other.expiresAt)
        #expect(engine.clears == 3 && !model.canUseBinding && model.state == .expired)
    }

    @Test(arguments: ["invalid", "expired", "off", "badShape", "check", "denied", "gone"])
    func invalidationDropsBindingWithoutFallback(reason: String) async throws {
        let record = try fixture(), fake = Fake(record), engine = Engine(record), store = Memory(record)
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        model.engineReady(engine)
        try await waitFor { engine.binds == 1 }
        func emit(_ text: String) throws {
            let data = Data(text.utf8)
            let value = try #require(JSONSerialization.jsonObject(with: data) as? [String: Any])
            model.receiveBinding(value, line: data)
        }
        try emit(#"{"event":"xiaomi_binding","state":"ready"}"#)
        #expect(model.canUseBinding)
        switch reason {
        case "badShape":
            try emit(#"{"event":"xiaomi_binding","state":"off","state":"ready"}"#)
        case "invalid", "expired", "off":
            try emit("{\"event\":\"xiaomi_binding\",\"state\":\"\(reason)\"}")
        default:
            if reason == "check" { fake.checkFailure = .invalid }
            if reason == "denied" { await store.fail("denied") }
            if reason == "gone" { await store.replace(with: nil) }
            model.restore()
            try await waitFor { !model.busy }
        }
        model.receiveBinding(.ready)
        #expect(!model.canUseBinding && engine.binds == 1 && fake.links == 0)
        if ["badShape", "check", "denied", "gone"].contains(reason) { #expect(engine.clears == 1) }
    }

    @Test func consentAndFreshVerification() async throws {
        let store = Memory(checkingLockIn: lockDirectory), fake = Fake(try fixture())
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        model.restore()
        try await waitFor { !model.busy }
        model.confirmLink()
        model.begin()
        #expect(model.showingPairing && model.needsConsent && fake.links == 0)
        model.cancel()
        model.confirmLink()
        #expect(!model.showingPairing && !model.busy && fake.links == 0)
        model.begin()
        model.confirmLink()
        model.confirmLink()
        try await waitFor { !model.busy }
        #expect(model.showingPairing && model.isLinked && model.qr == nil)
        model.cancel()
        #expect(!model.showingPairing && model.isLinked)
        #expect(fake.links == 1 && fake.checks == 1)
        model.restore()
        try await waitFor { !model.busy }
        #expect(fake.checks == 2)
        fake.checkFailure = .invalid
        model.restore()
        try await waitFor { !model.busy }
        #expect(model.failure == .invalid)
        #expect(!model.isLinked && model.state == .unverified)
        model.begin()
        #expect(!model.needsConsent)
        model.beginUnlink()
        model.unlink()
        try await waitFor { !model.busy }
        #expect(await store.value == nil)
    }

    @Test(arguments: [false, true]) func cancellationIgnoresLateRegistration(duringCheck: Bool) async throws {
        let store = Memory(), fake = Fake(try fixture())
        if !duringCheck { fake.holdLinkAt = .waitingForApproval }
        fake.holdCheck = duringCheck
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        model.restore()
        try await waitFor { !model.busy }
        model.begin()
        model.confirmLink()
        try await waitFor { fake.pending != nil }
        #expect((model.qr == nil) == duringCheck)
        model.cancel()
        #expect(model.qr == nil && !model.busy && fake.stops == 1)
        let next = Fake(try fixture())
        next.holdLinkAt = .waitingForApproval
        let other = XiaomiLinkModel(storage: store, helper: next, lockDirectory: lockDirectory)
        other.restore()
        try await waitFor { !other.busy }
        other.begin()
        other.confirmLink()
        try await waitFor { next.pending != nil }
        fake.pending?.resume()
        model.begin()
        model.confirmLink()
        try await waitFor { !model.busy }
        #expect(model.failure == .locked && fake.links == 1)
        #expect(await store.value == nil)
        #expect(!model.isLinked && fake.checks == (duringCheck ? 1 : 0))
        next.pending?.resume()
        try await waitFor { !other.busy }
        #expect(other.isLinked)
    }

    @Test(arguments: [XiaomiLinkModel.Activity.linking, .waitingForApproval, .registering, .verifying], [false, true])
    func cancelledAttemptCannotAdvanceReissuedQR(phase: XiaomiLinkModel.Activity, sleep: Bool) async throws {
        let store = Memory(checkingLockIn: lockDirectory), fake = Fake(try fixture())
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        fake.holdLinkAt = phase
        fake.holdCheck = phase == .verifying
        model.restore()
        try await waitFor { !model.busy }
        model.begin()
        model.confirmLink()
        try await waitFor { fake.pending != nil }
        #expect(model.activity == phase && model.activity.canCancelLink && !model.isLinked)
        #expect((model.qr != nil) == (phase == .waitingForApproval))
        #expect(await store.value == nil)
        let completed = fake.completedRuns
        let checks = phase == .verifying ? 1 : 0
        #expect(fake.checks == checks)

        // Keep the old helper suspended until the same model displays a fresh QR.
        do {
            let old = try #require(fake.pending)
            fake.pending = nil
            defer { old.resume() }
            if sleep { model.sleep(); model.wake() } else { model.cancel() }
            #expect(!model.busy && model.qr == nil && model.failure == .cancelled && fake.stops == 1)
            #expect(model.registrationMayExist == (phase == .registering || phase == .verifying))
            model.confirmLink()
            #expect(!model.showingPairing && !model.busy && !model.needsConsent && fake.links == 1)
            fake.holdLinkAt = .waitingForApproval
            fake.holdCheck = false
            model.begin()
            model.confirmLink()
            try await waitFor { fake.pending != nil }
        }
        do {
            let current = try #require(fake.pending)
            defer { current.resume() }
            let image = try #require(model.qr)
            try await waitFor { fake.completedRuns > completed }
            #expect(model.activity == .waitingForApproval && model.qr === image && model.failure == nil)
            #expect(fake.links == 2 && fake.checks == checks)
            #expect(await store.value == nil)
        }
        try await waitFor { !model.busy }
        #expect(model.isLinked && model.qr == nil && model.failure == nil)
        #expect(!model.registrationMayExist)
        #expect(fake.checks == checks + 1 && fake.links == 2)
        #expect(await store.value != nil)
    }

    @Test func concurrentConsentStartsOnlyOneRegistration() async throws {
        let store = Memory(), first = Fake(try fixture()), second = Fake(try fixture())
        first.holdCheck = true
        let a = XiaomiLinkModel(storage: store, helper: first, lockDirectory: lockDirectory)
        let b = XiaomiLinkModel(storage: store, helper: second, lockDirectory: lockDirectory)
        a.restore()
        b.restore()
        try await waitFor { !a.busy && !b.busy }
        a.begin()
        b.begin()
        a.confirmLink()
        try await waitFor { first.pending != nil }
        b.confirmLink()
        try await waitFor { !b.busy }
        #expect(b.failure == .locked && second.links == 0)
        first.pending?.resume()
        try await waitFor { !a.busy }
        b.begin()
        b.confirmLink()
        try await waitFor { !b.busy }
        #expect(a.isLinked && b.isLinked && first.links == 1 && second.links == 0)
        let file = lockDirectory.appending(component: "registration.lock")
        #expect(try file.resourceValues(forKeys: [.fileSizeKey]).fileSize == 0)
    }

    @Test func staleUnlinkCannotRemoveReplacementWithSameExpiry() async throws {
        let original = try fixture()
        let replacement = try replacement(original)
        let store = Memory(original, checkingLockIn: lockDirectory), fake = Fake(replacement)
        let stale = XiaomiLinkModel(storage: store, helper: Fake(original), lockDirectory: lockDirectory)
        let other = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        stale.restore()
        other.restore()
        try await waitFor { !stale.busy && !other.busy }
        stale.beginUnlink()
        other.beginUnlink()
        other.unlink()
        try await waitFor { !other.busy }
        fake.holdLinkAt = .waitingForApproval
        other.begin()
        other.confirmLink()
        try await waitFor { fake.pending != nil }
        stale.unlink()
        try await waitFor { !stale.busy }
        #expect(stale.failure == .locked)
        stale.beginUnlink()
        fake.pending?.resume()
        try await waitFor { !other.busy }
        stale.restore()
        #expect(stale.confirmingRemoval && !stale.busy && other.isLinked)
        stale.unlink()
        try await waitFor { !stale.busy }
        #expect(stale.failure == .changed && stale.state == .unknown)
        #expect(await store.removals == 1)
        #expect(await store.value != nil)
        stale.beginUnlink()
        #expect(!stale.confirmingRemoval)
        stale.restore()
        try await waitFor { !stale.busy }
        stale.beginUnlink()
        stale.cancel()
        stale.unlink()
        #expect(!stale.busy && !stale.confirmingRemoval)
        #expect(await store.removals == 1)
    }

    @Test func deniedRechecksNeverStartOrRemove() async throws {
        let store = Memory(), fake = Fake(try fixture())
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        model.restore()
        try await waitFor { !model.busy }
        model.begin()
        await store.fail("denied")
        model.confirmLink()
        try await waitFor { !model.busy }
        #expect(model.failure == .keychain && model.state == .unknown && fake.links == 0)
        await store.fail(nil)
        try await store.save(fixture(expired: true))
        model.restore()
        try await waitFor { !model.busy }
        model.beginUnlink()
        await store.fail("denied")
        model.unlink()
        try await waitFor { !model.busy }
        #expect(model.failure == .keychain && model.state == .unknown)
        #expect(await store.removals == 0)
    }

    @Test func symlinkLockFailsClosed() async throws {
        try FileManager.default.createDirectory(at: lockDirectory, withIntermediateDirectories: false,
                                               attributes: [.posixPermissions: 0o700])
        let destination = lockDirectory.appending(component: "other")
        try Data().write(to: destination)
        try FileManager.default.createSymbolicLink(at: lockDirectory.appending(component: "registration.lock"),
                                                  withDestinationURL: destination)
        let fake = Fake(try fixture())
        let model = XiaomiLinkModel(storage: Memory(), helper: fake, lockDirectory: lockDirectory)
        model.restore()
        try await waitFor { !model.busy }
        model.begin()
        model.confirmLink()
        try await waitFor { !model.busy }
        #expect(model.failure == .locked && fake.links == 0)
    }

    @Test func expiredRequiresExplicitRemoval() async throws {
        let store = Memory(try fixture(expired: true)), fake = Fake(try fixture())
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        model.restore()
        try await waitFor { !model.busy }
        model.begin()
        #expect(model.state == .expired && !model.needsConsent && fake.links == 0 && fake.checks == 0)
        await store.fail("remove")
        model.beginUnlink()
        model.unlink()
        try await waitFor { !model.busy }
        #expect(model.state == .expired && model.failure == .keychain)
        await store.fail(nil)
        model.beginUnlink()
        model.unlink()
        try await waitFor { !model.busy }
        #expect(model.state == .empty)
    }

    @Test func registrationAsGenericPCMustBeLinkedAgain() async throws {
        // Builds up to 14146 registered type 21. Never hand such a record to the engine.
        let current = try fixture()
        let store = Memory(try fixture(deviceType: 21)), fake = Fake(current), engine = Engine(current)
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        model.engineReady(engine)
        try await waitFor { model.failure != nil && !model.busy }
        #expect(model.state == .unverified && model.failure == .outdated)
        #expect(fake.checks == 0 && engine.binds == 0 && !model.canUseBinding)
        model.beginUnlink()
        model.unlink()
        try await waitFor { !model.busy }
        #expect(model.state == .empty && model.failure == nil)
        model.begin()
        model.confirmLink()
        try await waitFor { engine.binds == 1 }
        #expect(model.isLinked && fake.links == 1)
        #expect(throws: XiaomiLinkKeychainError.invalidRecord) { try self.fixture(deviceType: 4) }
    }

    @Test func failedStorageAndConcurrentRegistration() async throws {
        let store = Memory(), fake = Fake(try fixture())
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        await store.fail("load")
        model.restore()
        try await waitFor { !model.busy }
        model.begin()
        #expect(!model.needsConsent && model.failure == .keychain)
        await store.fail("save")
        model.restore()
        try await waitFor { !model.busy }
        model.begin()
        model.confirmLink()
        try await waitFor { !model.busy }
        #expect(model.failure == .keychain && !model.isLinked)
        await store.fail(nil)
        model.restore()
        try await waitFor { !model.busy }
        model.begin()
        try await store.save(fixture(expired: true))
        model.confirmLink()
        try await waitFor { !model.busy }
        #expect(model.state == .expired && fake.links == 1)
    }

    private func qrLine(_ png: Data, seconds: String = "60") -> Data {
        Data("{\"event\":\"qr\",\"png\":\"\(png.base64EncodedString())\",\"seconds\":\(seconds)}\n".utf8)
    }

    private let approvedLine = Data("{\"event\":\"approved\"}\n".utf8)

    private func registeredLine(_ record: XiaomiLinkRecord) -> Data {
        Data("{\"event\":\"registered\",\"record\":\"\(record.data.base64EncodedString())\"}\n".utf8)
    }

    private func failedLine(_ failure: XiaomiLinkFailure) -> Data {
        Data("{\"event\":\"failed\",\"reason\":\"\(failure.rawValue)\"}\n".utf8)
    }

    @Test(arguments: [false, true])
    func deniedLinkRequiresFreshConsentToRetry(afterQR: Bool) async throws {
        let denied = failedLine(.denied)
        try await expectFreshConsent(afterQR ? qrLine(try png()) + denied : denied,
                                     failure: afterQR ? .denied : .qrRequestFailed)
    }

    @Test func qrLoginFailureOnlyAppliesBeforeApproval() async throws {
        let failure = failedLine(.qrLoginFailed)
        let qr = try qrLine(png())
        try await expectFreshConsent(failure, failure: .qrLoginFailed)
        try await expectFreshConsent(qr + failure, failure: .qrLoginFailed)
        try await expectFreshConsent(qr + approvedLine + failure, failure: .invalid,
                                     registrationMayExist: true)
        var check = XiaomiAccountReply(.check(try fixture()))
        #expect(throws: XiaomiLinkFailure.invalid) { try check.receive(failure) { _, _ in } }
    }

    @Test(arguments: [XiaomiLinkFailure.timeout, .qrExpired, .registrationTimeout])
    func linkTimeoutDependsOnProgressAndRequiresNewConsent(expected: XiaomiLinkFailure) async throws {
        var progress = Data()
        if expected != .timeout { progress += qrLine(try png(), seconds: "1") }
        if expected == .registrationTimeout { progress += approvedLine }
        try await expectFreshConsent(progress + failedLine(.timeout), failure: expected,
                                     registrationMayExist: expected == .registrationTimeout)
    }

    @Test(arguments: [1999, 2000, 2001])
    func unreadApprovalAtLocalDeadlineDoesNotSuggestReissue(milliseconds: Int) async throws {
        let buffered = approvedLine + failedLine(.timeout)
        try await expectFreshConsent(qrLine(try png(), seconds: "2"),
                                     failure: milliseconds < 2000 ? .registrationTimeout : .approvalUnknown,
                                     registrationMayExist: true, nextRead: (.milliseconds(milliseconds), buffered))
    }

    @Test(arguments: [XiaomiLinkFailure.denied, .network, .invalid])
    func failureAfterApprovalPreservesReasonAndRequiresNewConsent(reason: XiaomiLinkFailure) async throws {
        try await expectFreshConsent(qrLine(try png()) + approvedLine + failedLine(reason),
                                     failure: reason, registrationMayExist: reason != .denied)
    }

    private func expectFreshConsent(_ reply: Data, failure: XiaomiLinkFailure, registrationMayExist: Bool = false,
                                    nextRead: (delay: Duration, bytes: Data)? = nil) async throws {
        let store = Memory(), fake = Fake(try fixture())
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        fake.linkReply = reply
        fake.nextRead = nextRead
        model.restore()
        try await waitFor { !model.busy }
        model.begin()
        model.confirmLink()
        try await waitFor { !model.busy }
        #expect(model.failure == failure && model.state == .empty && model.qr == nil)
        #expect(model.registrationMayExist == registrationMayExist)
        #expect(!model.needsConsent)
        #expect(await store.value == nil)
        #expect(fake.links == 1 && fake.checks == 0)

        fake.linkReply = nil
        model.confirmLink()
        #expect(!model.busy && fake.links == 1 && fake.checks == 0)
        model.begin()
        #expect(model.needsConsent && fake.links == 1)
        model.confirmLink()
        try await waitFor { !model.busy }
        #expect(model.isLinked && model.failure == nil && fake.links == 2 && fake.checks == 1)
        #expect(!model.registrationMayExist)
    }

    @Test(arguments: [[LinkStep.qr], [.approved], [.approved, .qr, .approved],
                      [.qr, .qr, .approved], [.qr, .approved, .approved], [.qr, .approved, .qr]])
    func modelRejectsRecordWithInvalidProgress(steps: [LinkStep]) async throws {
        let store = Memory(), fake = Fake(try fixture())
        fake.linkSteps = steps
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        model.restore()
        try await waitFor { !model.busy }
        model.begin()
        model.confirmLink()
        try await waitFor { !model.busy }
        #expect(model.failure == .invalid && model.state == .empty && model.qr == nil)
        #expect(fake.links == 1 && fake.checks == 0)
        #expect(await store.value == nil)
    }

    @Test(arguments: [XiaomiLinkFailure.invalid, .timeout])
    func approvedRecordStillRequiresSuccessfulLocalVerification(reason: XiaomiLinkFailure) async throws {
        let store = Memory(), fake = Fake(try fixture())
        let model = XiaomiLinkModel(storage: store, helper: fake, lockDirectory: lockDirectory)
        fake.linkReply = qrLine(try png()) + approvedLine + registeredLine(fake.record)
        fake.checkFailure = reason
        model.restore()
        try await waitFor { model.state == .empty && !model.busy }
        model.begin()
        model.confirmLink()
        try await waitFor { !model.busy }
        #expect(model.failure == (reason == .timeout ? .registrationTimeout : .invalid))
        #expect(model.registrationMayExist && model.state == .empty && model.qr == nil)
        #expect(fake.links == 1 && fake.checks == 1)
        #expect(await store.value == nil)
    }

    @Test func boundedFramesAndTerminalStatus() throws {
        let value = try fixture()
        let registered = registeredLine(value)
        let qr = qrLine(try png())
        var reply = XiaomiAccountReply(.link)
        var events: [String] = []
        for byte in qr + approvedLine + registered {
            try reply.receive(Data([byte]), approved: { events.append("approved") }) { _, seconds in
                events.append("qr \(seconds)")
            }
        }
        #expect(events == ["qr 60", "approved"])
        let matches = try reply.finish(success: true)?.data == value.data
        #expect(matches)
        #expect(throws: XiaomiLinkFailure.unavailable) { try reply.finish(success: false) }
        #expect(throws: XiaomiLinkFailure.invalid) { try reply.receive(registered) { _, _ in } }
        for bytes in [registered, qr + qr, qr + registered, qr + registered.dropLast(),
                      qr + approvedLine, qr + approvedLine + registered.dropLast(),
                      Data(repeating: 65, count: 352_001)] {
            var other = XiaomiAccountReply(.link)
            #expect(throws: XiaomiLinkFailure.invalid) {
                try other.receive(bytes) { _, _ in }
                _ = try other.finish(success: true)
            }
        }
    }

    @Test func falseOrRepeatedApprovalCannotAdvanceTheLink() throws {
        let qr = qrLine(try png()), registered = registeredLine(try fixture())
        let extra = Data("{\"event\":\"approved\",\"seconds\":90}\n".utf8)
        let duplicate = Data("{\"event\":\"approved\",\"event\":\"approved\"}\n".utf8)
        let wrong = Data("{\"event\":\"valid\"}\n".utf8)
        for bytes in [approvedLine, qr + extra, qr + duplicate, qr + wrong, qr + registered] {
            var reply = XiaomiAccountReply(.link)
            #expect(throws: XiaomiLinkFailure.invalid) {
                try reply.receive(bytes, approved: { Issue.record("Unexpected approval") }) { _, _ in }
            }
        }
        for suffix in [approvedLine, qr, registered + approvedLine, registered + Data([32])] {
            var reply = XiaomiAccountReply(.link)
            var approvals = 0
            #expect(throws: XiaomiLinkFailure.invalid) {
                try reply.receive(qr + approvedLine + suffix, approved: { approvals += 1 }) { _, _ in }
            }
            #expect(approvals == 1)
            #expect(throws: XiaomiLinkFailure.invalid) { try reply.finish(success: true) }
        }
    }

    @Test func fetchingAndLocalCheckKeepSeparateTimeouts() throws {
        let start = ContinuousClock.now
        var now = start
        var link = XiaomiAccountReply(.link, now: { now })
        var check = XiaomiAccountReply(.check(try fixture()), now: { now })
        now = start + .seconds(15)
        #expect(throws: XiaomiLinkFailure.timeout) {
            try check.receive(Data("{\"event\":\"valid\"}\n".utf8)) { _, _ in }
        }
        try link.checkDeadline()
        now = start + .seconds(60)
        #expect(throws: XiaomiLinkFailure.timeout) {
            try link.receive(qrLine(try png())) { _, _ in Issue.record("Late QR displayed") }
        }
    }

    @Test(arguments: [1, 180])
    func timelyApprovalStartsANewNinetySecondWindow(seconds: Int) throws {
        let qr = qrLine(try png(), seconds: String(seconds))
        let record = try fixture()
        var now = ContinuousClock.now
        var reply = XiaomiAccountReply(.link, now: { now })
        var durations: [Int] = [], approvals = 0
        now += .seconds(45)
        try reply.receive(qr) { _, value in durations.append(value) }
        now += .seconds(seconds) - .milliseconds(1)
        try reply.receive(approvedLine, approved: { approvals += 1 }) { _, _ in Issue.record("Repeated QR") }
        #expect(durations == [seconds] && approvals == 1)
        now += .seconds(90) - .milliseconds(1)
        try reply.checkDeadline()
        try reply.receive(registeredLine(record)) { _, _ in Issue.record("Repeated QR") }
        let matches = try reply.finish(success: true)?.data == record.data
        #expect(matches)
    }

    @Test(arguments: [1, 180], [false, true])
    func bufferedApprovalCannotReviveAnExpiredQR(seconds: Int, split: Bool) throws {
        var now = ContinuousClock.now
        var reply = XiaomiAccountReply(.link, now: { now })
        try reply.receive(qrLine(try png(), seconds: String(seconds))) { _, _ in }
        now += .seconds(seconds) - .milliseconds(1)
        var approvals = 0
        if split { try reply.receive(approvedLine.dropLast(), approved: { approvals += 1 }) { _, _ in } }
        now += .milliseconds(1)
        #expect(throws: XiaomiLinkFailure.approvalUnknown) { try reply.checkDeadline() }
        // A buffered registration in the same read must not turn this into success.
        let tail = (split ? Data([10]) : approvedLine) + registeredLine(try fixture())
        #expect(throws: XiaomiLinkFailure.approvalUnknown) {
            try reply.receive(tail, approved: { approvals += 1 }) { _, _ in }
        }
        #expect(approvals == 0)
        #expect(throws: XiaomiLinkFailure.invalid) { try reply.finish(success: true) }
    }

    @Test(arguments: [false, true], [false, true])
    func registrationAndEOFRespectBothDeadlines(capped: Bool, receivedRecord: Bool) throws {
        let start = ContinuousClock.now
        var now = start
        var reply = XiaomiAccountReply(.link, timeout: .seconds(capped ? 7 : 660), now: { now })
        try reply.receive(qrLine(try png(), seconds: "180")) { _, _ in }
        now += .seconds(1)
        try reply.receive(approvedLine) { _, _ in }
        let registered = registeredLine(try fixture())
        now = start + .seconds(capped ? 7 : 91) - .milliseconds(1)
        try reply.checkDeadline()
        if receivedRecord { try reply.receive(registered) { _, _ in } }
        now += .milliseconds(1)
        #expect(throws: XiaomiLinkFailure.registrationTimeout) { try reply.checkDeadline() }
        if receivedRecord {
            #expect(throws: XiaomiLinkFailure.registrationTimeout) { try reply.finish(success: true) }
        } else {
            #expect(throws: XiaomiLinkFailure.registrationTimeout) { try reply.receive(registered) { _, _ in } }
        }
    }

    @Test(arguments: [false, true])
    func cancellationWinsOverBufferedEvents(afterApproval: Bool) async throws {
        var reply = XiaomiAccountReply(.link)
        try reply.receive(qrLine(try png())) { _, _ in }
        if afterApproval { try reply.receive(approvedLine) { _, _ in } }
        let tail = (afterApproval ? Data() : approvedLine) + registeredLine(try fixture())
        // Both tasks use the main actor. Cancel before yielding to the pending read.
        let read = Task<Void, Never> { @MainActor in
            #expect(throws: CancellationError.self) {
                try reply.receive(tail, approved: { Issue.record("Approval after cancellation") }) { _, _ in }
            }
        }
        read.cancel()
        await read.value
        #expect(throws: XiaomiLinkFailure.invalid) { try reply.finish(success: true) }
    }

    @Test func invalidImagesAndDurations() throws {
        let image = try png()
        var huge = image, rectangle = image
        huge[16] = 1
        rectangle[23] = 65
        for bytes in [Data(), Data("GIF89a".utf8), huge, rectangle, image.dropLast(), Data(repeating: 0, count: 262_145)] {
            var reply = XiaomiAccountReply(.link)
            #expect(throws: XiaomiLinkFailure.invalid) { try reply.receive(qrLine(bytes)) { _, _ in } }
        }
        for seconds in ["true", "0", "1.0", "1e2", "\"1\"", "181", "600", "601", "-1"] {
            var reply = XiaomiAccountReply(.link)
            #expect(throws: XiaomiLinkFailure.invalid) {
                try reply.receive(qrLine(image, seconds: seconds)) { _, _ in Issue.record("Invalid duration displayed") }
            }
        }
    }

    @Test func checkOnlyAcceptsValidAndKnownFailures() throws {
        let request = XiaomiAccountRequest.check(try fixture())
        let valid = Data("{\"event\":\"valid\"}\n".utf8)
        var reply = XiaomiAccountReply(request)
        try reply.receive(valid) { _, _ in }
        #expect(try reply.finish(success: true) == nil)
        for bytes in [valid + valid, try qrLine(png()), approvedLine, try registeredLine(fixture()),
                      Data("{\"event\":\"valid\",\"event\":\"valid\"}\n".utf8),
                      Data("{\"event\":\"failed\",\"reason\":\"untrusted\"}\n".utf8), Data([255, 10])] {
            var other = XiaomiAccountReply(request)
            #expect(throws: XiaomiLinkFailure.invalid) {
                try other.receive(bytes, approved: { Issue.record("Approval during check") }) { _, _ in }
            }
        }
        for error in [XiaomiLinkFailure.invalid, .expired, .denied, .network, .timeout, .unavailable] {
            var other = XiaomiAccountReply(request)
            let bytes = failedLine(error)
            #expect(throws: error) { try other.receive(bytes) { _, _ in } }
            var link = XiaomiAccountReply(.link)
            let expected = error == .denied ? XiaomiLinkFailure.qrRequestFailed : error
            #expect(throws: expected) { try link.receive(bytes) { _, _ in } }
        }
        for error in [XiaomiLinkFailure.locked, .keychainLocked, .changed, .keychain, .cancelled,
                      .qrRequestFailed, .qrExpired, .approvalUnknown, .registrationTimeout] {
            var other = XiaomiAccountReply(request)
            let bytes = failedLine(error)
            #expect(throws: XiaomiLinkFailure.invalid) { try other.receive(bytes) { _, _ in } }
            var link = XiaomiAccountReply(.link)
            #expect(throws: XiaomiLinkFailure.invalid) { try link.receive(bytes) { _, _ in } }
        }
    }
}
