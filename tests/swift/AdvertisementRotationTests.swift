// SPDX-License-Identifier: GPL-3.0-only
import Foundation
import CoreBluetooth
import Testing
@testable import anDropIdentity

private typealias Action = AdvertisementRotation.Action

private func step(_ rotation: inout AdvertisementRotation, _ now: TimeInterval,
                  oppo: Bool, sample: Bool = false, expect actions: [Action] = []) {
    let received = rotation.tick(now: now, oppoOn: oppo, sampleOn: sample)
    #expect(received == actions, "Unexpected radio action at \(now) seconds")
}

@Test func radioFixturesMatchTheThreeAndroidSamplesExactly() {
    #expect(RadioSample.allCases == [.xiaomiShort, .xiaomiSplit, .honor])
    #expect(RadioSample.xiaomiShort.name == "Lab")
    #expect(RadioSample.xiaomiShort.service?.uuidString == "01020304-0506-0708-0900-000000000048")
    #expect(RadioSample.xiaomiSplit.name == "EBES")
    #expect(RadioSample.xiaomiSplit.service?.uuidString == "01020304-0506-0708-090A-0B0C0D0E0F21")
    #expect(RadioSample.honor.service == nil)
    let expected: [UInt8] = [0x7f, 0x04, 0x17, 0x01, 0x41, 0x42, 0x4c, 0x61, 0x62]
    #expect(Array(RadioSample.honor.name.utf8) == expected)
}

@Test func radioRotatesOnceWithOppoBetweenSamplesAndRestoresBeforeCompletion() {
    var rotation = AdvertisementRotation()
    #expect(rotation.stage == .idle)
    rotation.begin(now: 0, ready: true, conflict: false)
    let slots: [(RadioSample, RadioStage)] = [
        (.xiaomiShort, .xiaomiShort), (.xiaomiSplit, .xiaomiSplit), (.honor, .honor)
    ]
    for (index, slot) in slots.enumerated() {
        let base = TimeInterval(index * 11)
        #expect(rotation.stage == .oppo)
        #expect(rotation.stage.running && !rotation.ownsRadio)
        rotation.sampleStarted(now: base + 1)  // stale callback during the OPPO interval
        step(&rotation, base + 2.99, oppo: true)
        step(&rotation, base + 3, oppo: true, expect: [.pauseOppo])
        #expect(rotation.ownsRadio && rotation.stage == slot.1)
        step(&rotation, base + 3.39, oppo: false)
        step(&rotation, base + 3.41, oppo: false, expect: [.start(slot.0)])
        step(&rotation, base + 3.9, oppo: false)
        rotation.sampleStarted(now: base + 4)
        rotation.sampleStarted(now: base + 5) // duplicate callback must not extend the dwell
        rotation.begin(now: base + 6, ready: false, conflict: true) // ignore a double start
        step(&rotation, base + 9.99, oppo: false, sample: true)
        #expect(rotation.ownsRadio && rotation.stage == slot.1)
        step(&rotation, base + 10, oppo: false, sample: true, expect: [.stopSample])
        #expect(rotation.ownsRadio && rotation.stage == .restoring)
        step(&rotation, base + 10.39, oppo: false)
        step(&rotation, base + 10.41, oppo: false, expect: [.resumeOppo])
        #expect(!rotation.ownsRadio && rotation.stage.running)
        step(&rotation, base + 10.9, oppo: false)
        #expect(rotation.stage == .restoring)
        step(&rotation, base + 11, oppo: true)
    }
    #expect(rotation.stage == .completed)
    #expect(!rotation.ownsRadio && !rotation.stage.running)
    step(&rotation, 500, oppo: true)
    #expect(rotation.stage == .completed)
}

// Snapshots of the OPPO, drain, pending callback, active sample, return drain and
// restore phases. No real timers, radios or peripheral managers participate.
private func activePhases() -> [(rotation: AdvertisementRotation, time: TimeInterval)] {
    var r = AdvertisementRotation()
    r.begin(now: 0, ready: true, conflict: false)
    var phases: [(AdvertisementRotation, TimeInterval)] = [(r, 0)]
    step(&r, 3, oppo: true, expect: [.pauseOppo])
    phases.append((r, 3))
    step(&r, 3.5, oppo: false, expect: [.start(.xiaomiShort)])
    phases.append((r, 3.5))
    r.sampleStarted(now: 4)
    phases.append((r, 4))
    step(&r, 10, oppo: false, sample: true, expect: [.stopSample])
    phases.append((r, 10))
    step(&r, 10.5, oppo: false, expect: [.resumeOppo])
    phases.append((r, 10.5))
    return phases
}

@Test func radioStopIsIdempotentAndRestoresOnlyOnceFromEveryPhase() {
    for reason in [RadioStage.cancelled, .failed, .conflict] {
        for (index, phase) in activePhases().enumerated() {
            var r = phase.rotation
            let time = phase.time
            let first = r.stop(reason, now: time)
            let expected: [Action] = (1...3).contains(index) ? [.stopSample] : []
            #expect(first == expected)
            let second = r.stop(.cancelled, now: time + 0.1)
            #expect(second.isEmpty)
            r.sampleStarted(now: time + 0.2)
            if index > 0 {
                #expect(r.stage == .restoring)
                if index < 5 {
                    step(&r, time + 0.3, oppo: false)
                    step(&r, time + 0.5, oppo: false, expect: [.resumeOppo])
                }
                step(&r, time + 0.6, oppo: true)
            }
            #expect(r.stage == reason)
            #expect(!r.ownsRadio && !r.stage.running)
            step(&r, 60, oppo: true)
        }
    }
}

@Test func radioDisablePreventsLateCallbacksOrWakeFromRestartingTheTest() {
    for (index, phase) in activePhases().enumerated() {
        var r = phase.rotation
        let stopped = r.disable()
        let expected: [Action] = (1...4).contains(index) ? [.stopSample] : []
        #expect(stopped == expected)
        #expect(!r.ownsRadio && r.stage == .unavailable)
        r.sampleStarted(now: phase.time + 1)
        step(&r, 100, oppo: false, sample: true)
        step(&r, 101, oppo: true)
        let again = r.disable()
        #expect(again.isEmpty && r.stage == .unavailable)
        r.begin(now: 102, ready: true, conflict: false)
        #expect(r.stage == .oppo)
        step(&r, 105, oppo: true, expect: [.pauseOppo])
        step(&r, 105.5, oppo: false, expect: [.start(.xiaomiShort)])
    }
}

@Test func radioRejectsConflictingAndUnavailableStartsWithoutTouchingOppo() {
    var r = AdvertisementRotation()
    for ready in [true, false] {
        r.begin(now: 0, ready: ready, conflict: true)
        #expect(r.stage == .conflict && !r.ownsRadio)
        step(&r, 4, oppo: true)
    }
    r.begin(now: 5, ready: false, conflict: false)
    #expect(r.stage == .unavailable && !r.stage.running)
    step(&r, 10, oppo: true)
    r.begin(now: 11, ready: true, conflict: false)
    #expect(r.stage == .oppo)
}

@Test func radioDoesNotAssumeStartOrRestorationWithoutConfirmation() {
    var r = activePhases()[2].rotation
    // isAdvertising by itself cannot stand in for the didStart callback.
    step(&r, 7.49, oppo: false, sample: true)
    step(&r, 7.5, oppo: false, sample: true, expect: [.stopSample])
    r.sampleStarted(now: 7.6)
    step(&r, 8, oppo: false, expect: [.resumeOppo])
    step(&r, 11.99, oppo: false)
    step(&r, 12, oppo: false, expect: [.resumeOppo])
    #expect(r.stage == .restoring)
    step(&r, 16, oppo: false)
    #expect(r.stage == .restoreFailed && !r.stage.running)
    step(&r, 17, oppo: true)
    #expect(r.stage == .restoreFailed)
}

@Test @MainActor func radioFieldsAreIsolatedAndUseOnlyLabServices() {
    for sample in RadioSample.allCases {
        let fields = RadioTrialBeacon.fields(sample)
        #expect(fields.count == 2)
        let ids = fields[CBAdvertisementDataServiceUUIDsKey] as? [CBUUID]
        let expected = ["FFF0"] + [sample.service?.uuidString].compactMap { $0 }
        #expect(ids?.map(\.uuidString) == expected)
        #expect(fields[CBAdvertisementDataLocalNameKey] as? String == sample.name)
    }
}

@Test func radioIgnoresLateCallbacksAndWaitsForActualSampleStop() {
    var pending = activePhases()[2].rotation
    pending.sampleStarted(now: 7.51)
    step(&pending, 7.52, oppo: false, sample: true, expect: [.stopSample])
    step(&pending, 8, oppo: false, sample: true)
    var stuck = pending
    step(&stuck, 11, oppo: false, sample: true, expect: [.stopSample])
    #expect(stuck.stage == .restoreFailed)
    step(&pending, 8.1, oppo: false, expect: [.resumeOppo])
    step(&pending, 12.2, oppo: false, expect: [.resumeOppo])
    step(&pending, 12.3, oppo: true)
    #expect(pending.stage == .failed)
}

@Test func radioUnexpectedOverlapSignalLossAndClockJumpsAbortTheCycle() {
    let phases = activePhases()
    var oppoLost = phases[0].rotation
    step(&oppoLost, 1, oppo: false, expect: [.resumeOppo])
    step(&oppoLost, 2, oppo: true)
    #expect(oppoLost.stage == .failed)
    let faults: [(Int, TimeInterval, Bool, Bool)] = [
        (1, 3.5, true, false), // previous advertisement never stopped
        (2, 4, true, false),   // OPPO restarted while awaiting callback
        (3, 5, false, false),  // sample disappeared
        (3, 5, true, true),    // overlapping advertisers
        (3, 39, false, true)   // global deadline while suspended
    ]
    for (phase, time, oppo, sample) in faults {
        var r = phases[phase].rotation
        step(&r, time, oppo: oppo, sample: sample, expect: [.stopSample])
        step(&r, time + 0.5, oppo: false, expect: [.resumeOppo])
        step(&r, time + 1, oppo: true)
        #expect(r.stage == .failed && !r.ownsRadio)
    }
}
