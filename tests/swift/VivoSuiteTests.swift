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
    var pauseFailed = false
    var released = true
    var log = [String]()
    lazy var suite = controller()

    func controller() -> VivoSuite {
        let service = VivoSuite(installed: { [unowned self] in installed }, defaults: defaults) { [unowned self] request in
            switch request {
            case .status: return loaded ? .running : .stopped
            case .pause:
                log.append("pause")
                if pauseFailed { return .failed }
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
    func tick(_ seconds: TimeInterval) async {
        await suite.tick(now: start + seconds)
    }
    func quit(success: Bool = true) {
        suite.restoreBeforeExit {
            log.append("quit-restore")
            guard success else { return .failed }
            loaded = true
            return .running
        }
    }
    func cleanup() { defaults.removePersistentDomain(forName: id) }
}

@MainActor @Test func vivoPauseLastsUntilManualResume() async {
    let f = SuiteFixture()
    defer { f.cleanup() }
    #expect(!f.suite.portIsOurs)
    await f.suite.pause()
    await f.suite.pause()
    for second in [60, 299, 300, 360, 3_600, 86_400, 604_800] {
        await f.tick(TimeInterval(second))
        #expect(f.suite.state == .paused && !f.loaded)
    }
    #expect(f.suite.needsRestoreAtExit && f.suite.portIsOurs)
    await f.suite.resume()
    #expect(f.suite.state == .running)
    #expect(!f.suite.needsRestoreAtExit && !f.suite.portIsOurs)
    f.quit()
    #expect(f.log == ["pause", "release", "resume"])
}

@MainActor @Test func vivoQuitRestoresOnceAndClearsRecoveryMarker() async {
    let f = SuiteFixture()
    defer { f.cleanup() }
    await f.suite.pause()
    await f.tick(86_400)
    f.quit()
    #expect(f.loaded && !f.suite.needsRestoreAtExit)
    f.quit()
    f.loaded = false // The user stopped PC Suite while anDrop was closed.
    await f.controller().check()
    #expect(!f.loaded)
    #expect(f.log == ["pause", "quit-restore"])
}

@MainActor @Test func vivoQuitNeverStartsAnUnconfirmedPause() async {
    for failed in [false, true] {
        let f = SuiteFixture()
        defer { f.cleanup() }
        f.pauseFailed = failed
        f.loaded = false // The previous status still showed it as running.
        var pendingRestore = false
        f.suite.onChange = { [unowned f] _, state in
            if state == .pausing { pendingRestore = f.suite.needsRestoreAtExit }
        }
        await f.suite.pause()
        #expect(!pendingRestore && !f.suite.needsRestoreAtExit)
        f.quit()
        await f.controller().check()
        #expect(!f.loaded && f.log == ["pause"])
    }
}

@MainActor @Test func vivoFailedQuitRestoreCanRecoverOnNextLaunch() async {
    let f = SuiteFixture()
    defer { f.cleanup() }
    await f.suite.pause()
    f.quit(success: false)
    #expect(f.suite.needsRestoreAtExit && !f.loaded)
    await f.controller().check()
    #expect(f.loaded && !f.suite.needsRestoreAtExit)
    #expect(f.log == ["pause", "quit-restore", "release", "resume"])
}

@MainActor @Test func vivoPauseRetriesOnlyAfterPortIsFree() async {
    let f = SuiteFixture()
    defer { f.cleanup() }
    await f.suite.pause()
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
    f.quit()
    #expect(f.log.isEmpty)
    f.loaded = true
    await f.suite.check()
    await f.suite.pause()
    let restarted = f.controller()
    await restarted.check()
    #expect(restarted.state == .running)
    f.loaded = false
    await restarted.check()
    #expect(restarted.state == .absent)
    #expect(f.log == ["pause", "release", "resume"])
}

@MainActor @Test func vivoPauseDetectsExternalRestart() async {
    let f = SuiteFixture()
    defer { f.cleanup() }
    f.installed = false
    #expect(f.suite.state == .absent)
    f.installed = true
    await f.tick(0)
    await f.suite.pause()
    f.loaded = true
    await f.tick(60)
    #expect(f.suite.state == .running)
    f.loaded = false
    f.quit()
    #expect(!f.loaded)
    #expect(f.log == ["pause"])
}

@MainActor @Test func vivoPauseSettingsAreSearchableOnlyWhenAvailable() {
    for query in ["PC Suite", "暂停", "立即恢复"] {
        #expect(!SettingsSection.matches(query, updatesAvailable: true).contains(.vivoSuite))
        #expect(SettingsSection.matches(query, updatesAvailable: true, vivoSuiteAvailable: true).contains(.vivoSuite))
    }
}

@MainActor @Test func vivoRemovalWhilePausedDropsRestoreMarker() async {
    let f = SuiteFixture()
    defer { f.cleanup() }
    await f.suite.pause()
    f.installed = false
    #expect(!f.suite.isInstalled)
    await f.tick(1)
    #expect(f.suite.state == .absent && !f.suite.needsRestoreAtExit)
    f.quit()
    #expect(f.log == ["pause"])
}
