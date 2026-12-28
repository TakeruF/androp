// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import Foundation
import Testing
@testable import anDropIdentity

@MainActor private final class SuiteFixture {
    let id = "anDrop.test.vivo.\(UUID().uuidString)"
    lazy var defaults = UserDefaults(suiteName: id)!
    let start = Date(timeIntervalSince1970: 1000)
    var installed = true
    var loaded = true
    var released = true
    var log = [String]()
    lazy var suite = controller()

    func controller() -> VivoSuite {
        let service = VivoSuite(installed: { [unowned self] in installed }, defaults: defaults) { [unowned self] request in
            switch request {
            case .status: return loaded ? .running : .stopped
            case .pause:
                log.append("pause")
                guard loaded else { return .absent }
                loaded = false
                return .stopped
            case .resume:
                log.append("resume")
                loaded = true
                return .running
            }
        }
        service.releasePort = { [unowned self] in log.append("release"); return released }
        return service
    }
    func tick(_ seconds: TimeInterval, active: Bool = false, waiting: Bool = false, usable: Bool = true) async {
        await suite.tick(now: start + seconds, transferring: active, waiting: waiting, usable: usable)
    }
    func cleanup() { defaults.removePersistentDomain(forName: id) }
}

@MainActor @Test func vivoPauseTimeoutAndHandoffOrder() async {
    let f = SuiteFixture()
    defer { f.cleanup() }
    #expect(!f.suite.portIsOurs)
    await f.suite.pause(now: f.start)
    await f.suite.pause(now: f.start)
    await f.tick(299)
    #expect(f.suite.needsRestoreAtExit && f.suite.portIsOurs)
    await f.tick(300)
    #expect(f.suite.state == .running)
    #expect(!f.suite.needsRestoreAtExit && !f.suite.portIsOurs)
    #expect(f.log == ["pause", "release", "resume"])
}

@MainActor @Test func vivoPauseRespectsTransfersAndRequests() async {
    let f = SuiteFixture()
    defer { f.cleanup() }
    await f.suite.pause(now: f.start)
    await f.tick(300, waiting: true)
    await f.tick(359)
    #expect(f.suite.state == .paused)
    await f.tick(360, active: true)
    await f.tick(700, active: true)
    await f.tick(701)
    await f.tick(760)
    #expect(f.suite.state == .paused)
    await f.tick(761)
    #expect(f.suite.state == .running)
    await f.suite.pause(now: f.start)
    f.suite.observeTransfer(true, now: f.start + 1)
    f.suite.observeTransfer(false, now: f.start + 1)
    await f.tick(61)
    #expect(f.suite.state == .running)
}

@MainActor @Test func vivoPauseRetriesOnlyAfterPortIsFree() async {
    let f = SuiteFixture()
    defer { f.cleanup() }
    await f.suite.pause(now: f.start)
    f.released = false
    await f.suite.resume()
    #expect(f.suite.state == .stranded && f.suite.needsRestoreAtExit)
    #expect(f.log == ["pause", "release"])
    f.released = true
    await f.tick(61)
    #expect(f.suite.state == .running)
    #expect(f.log == ["pause", "release", "release", "resume"])
}

@MainActor @Test func vivoPauseRecoveryPreservesManualStops() async {
    let f = SuiteFixture()
    defer { f.cleanup() }
    f.loaded = false
    await f.suite.check()
    #expect(f.suite.state == .absent && f.suite.portIsOurs)
    #expect(f.log.isEmpty)
    f.loaded = true
    await f.suite.check()
    await f.suite.pause(now: f.start)
    let restarted = f.controller()
    await restarted.check()
    #expect(restarted.state == .running)
    f.loaded = false
    await restarted.check()
    #expect(restarted.state == .absent)
    #expect(f.log == ["pause", "release", "resume"])
}

@MainActor @Test func vivoPauseDetectsExternalRestartAndDisabledSharing() async {
    let f = SuiteFixture()
    defer { f.cleanup() }
    f.installed = false
    #expect(f.suite.state == .absent)
    f.installed = true
    await f.tick(0)
    await f.suite.pause(now: f.start)
    f.loaded = true
    await f.tick(60)
    #expect(f.suite.state == .running)
    #expect(f.log == ["pause"])
    await f.suite.pause(now: f.start)
    await f.tick(61, usable: false)
    #expect(f.suite.state == .running)
    #expect(f.log.last == "resume")
}

@MainActor @Test func vivoPauseSettingsAreSearchableOnlyWhenAvailable() {
    for query in ["PC Suite", "暂停", "立即恢复"] {
        #expect(!SettingsSection.matches(query, updatesAvailable: true).contains(.vivoSuite))
        #expect(SettingsSection.matches(query, updatesAvailable: true, vivoSuiteAvailable: true).contains(.vivoSuite))
    }
}
