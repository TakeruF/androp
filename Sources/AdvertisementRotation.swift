// SPDX-License-Identifier: GPL-3.0-only
import Foundation

nonisolated enum RadioStage: Equatable {
    case idle, oppo, xiaomiShort, xiaomiSplit, honor, restoring
    case completed, cancelled, failed, unavailable, conflict, restoreFailed

    var running: Bool {
        switch self {
        case .oppo, .xiaomiShort, .xiaomiSplit, .honor, .restoring: true
        default: false
        }
    }
}

/// These are exactly the three Radio 0.2 fixtures. They are not a vendor
/// identity or an invitation to transfer. No private file/peer data is used.
nonisolated enum RadioSample: CaseIterable, Equatable {
    case xiaomiShort, xiaomiSplit, honor

    var stage: RadioStage {
        switch self {
        case .xiaomiShort: .xiaomiShort
        case .xiaomiSplit: .xiaomiSplit
        case .honor: .honor
        }
    }
    var service: UUID? {
        switch self {
        case .xiaomiShort: UUID(uuidString: "01020304-0506-0708-0900-000000000048")
        case .xiaomiSplit: UUID(uuidString: "01020304-0506-0708-090a-0b0c0d0e0f21")
        case .honor: nil
        }
    }
    var name: String {
        switch self {
        case .xiaomiShort: "Lab"
        case .xiaomiSplit: "EBES"
        case .honor: "\u{7f}\u{04}\u{17}\u{01}ABLab"
        }
    }
}

/// Monotonic, one-shot rotation. Only one advertiser can own a slot. A
/// successful start callback, not a timer tick, begins the sample dwell.
nonisolated struct AdvertisementRotation {
    enum Action: Equatable {
        case pauseOppo, start(RadioSample), stopSample, resumeOppo
    }
    private enum Phase {
        case idle, oppo, drainingOppo, starting, showing, drainingSample, restoring
    }

    private var phase = Phase.idle
    private var slot = 0
    private var until = 0.0
    private var deadline = 0.0
    private var finish: RadioStage?
    private var retriedRestore = false
    private(set) var stage: RadioStage = .idle
    var ownsRadio: Bool {
        switch phase {
        case .drainingOppo, .starting, .showing, .drainingSample: true
        default: false
        }
    }

    mutating func begin(now: TimeInterval, ready: Bool, conflict: Bool) {
        guard !stage.running else { return }
        self = Self()
        guard !conflict else { stage = .conflict; return }
        guard ready else { stage = .unavailable; return }
        deadline = now + 39
        holdOppo(now: now)
    }

    private mutating func holdOppo(now: TimeInterval) {
        retriedRestore = false
        phase = .oppo
        stage = .oppo
        until = now + 3
    }

    mutating func sampleStarted(now: TimeInterval) {
        guard phase == .starting, now < until, now < deadline else { return }
        phase = .showing
        until = now + 6
    }

    /// A cancelled/failed session always gives ownership back. Do not wait
    /// for CoreBluetooth callbacks when the whole radio or engine is offline.
    mutating func disable() -> [Action] {
        guard stage.running else { return [] }
        let actions: [Action] = ownsRadio ? [.stopSample] : []
        phase = .idle
        stage = .unavailable
        return actions
    }

    mutating func stop(_ reason: RadioStage, now: TimeInterval) -> [Action] {
        guard stage.running else { return [] }
        if phase == .oppo {
            phase = .idle
            stage = reason
            return []
        }
        if finish == nil || finish == .completed { finish = reason }
        if phase == .restoring || phase == .drainingSample { return [] }
        return drain(now: now)
    }

    private mutating func drain(now: TimeInterval) -> [Action] {
        phase = .drainingSample
        stage = .restoring
        until = now + 0.4
        return [.stopSample]
    }

    mutating func tick(now: TimeInterval, oppoOn: Bool, sampleOn: Bool) -> [Action] {
        guard stage.running else { return [] }
        if now >= deadline && finish == nil {
            let actions = stop(.failed, now: now)
            if !actions.isEmpty || !stage.running { return actions }
        }
        switch phase {
        case .idle: break
        case .oppo:
            if !oppoOn {
                phase = .restoring
                stage = .restoring
                finish = .failed
                until = now + 4
                return [.resumeOppo]
            }
            if now >= until {
                phase = .drainingOppo
                stage = RadioSample.allCases[slot].stage
                until = now + 0.4
                return [.pauseOppo]
            }
        case .drainingOppo:
            guard now >= until else { break }
            guard !oppoOn else { return stop(.failed, now: now) }
            phase = .starting
            until = now + 4
            return [.start(RadioSample.allCases[slot])]
        case .starting:
            if now >= until || oppoOn { return stop(.failed, now: now) }
        case .showing:
            guard sampleOn && !oppoOn else { return stop(.failed, now: now) }
            if now >= until {
                slot += 1
                if slot == RadioSample.allCases.count { finish = .completed }
                return drain(now: now)
            }
        case .drainingSample:
            guard now >= until else { break }
            if sampleOn {
                if now >= until + 3 {
                    phase = .idle
                    stage = .restoreFailed
                    return [.stopSample]
                }
                break
            }
            phase = .restoring
            until = now + 4
            return [.resumeOppo]
        case .restoring:
            if oppoOn {
                if let finish { phase = .idle; stage = finish }
                else { holdOppo(now: now) }
            } else if now >= until {
                if !retriedRestore {
                    retriedRestore = true
                    until = now + 4
                    return [.resumeOppo]
                }
                phase = .idle
                stage = .restoreFailed
            }
        }
        return []
    }
}
