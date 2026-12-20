// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors
import Foundation
import CoreFoundation

enum Union {
    static let discovery = "00003331-0000-1000-8000-008123456789"
    static let vivo = "98EA3C4B-8100-40A3-ADA7-F19E7593E1ED"
    static let baselineServices = [discovery, "3333"]
    static let scanServices = [discovery, vivo, "3333", "8181", "8182", "6667"]
    static let seconds = 20
    static let maximumCandidates = 64

    // Accept the standard 16-bit representation and its Bluetooth base UUID.
    static func short(_ raw: String) -> UInt16? {
        let uuid = raw.uppercased()
        if uuid.count == 4 { return UInt16(uuid, radix: 16) }
        guard uuid.count == 36, uuid.hasPrefix("0000"), uuid.hasSuffix("-0000-1000-8000-00805F9B34FB") else { return nil }
        return UInt16(uuid.dropFirst(4).prefix(4), radix: 16)
    }

    // The HONOR stack uses service data without an advertised service UUID.
    // Never interpret a Union model code as this standalone observation.
    static func hasFE35(services: [String], dataKeys: [String]) -> Bool {
        !services.contains { $0.uppercased() == discovery } && dataKeys.contains { short($0) == 0xfe35 }
    }

    // Match only public BLE Lab patterns, including the 0.4 split records.
    static func labPair(_ key: UInt16?, _ a: Data, _ model: UInt16?, _ b: Data) -> Bool {
        guard a.count == 6, b.count == 27, b.last == 1,
              b.dropFirst(10).prefix(16) == Data("anDropLab".utf8) + Data(count: 7) else { return false }
        switch (key, model) {
        case (0x011e, 0xffff):
            return a.dropFirst(2).allSatisfy { $0 == 0 } && b.prefix(8).allSatisfy { $0 == 0 }
                && a.prefix(2) == b.dropFirst(8).prefix(2)
        case (0x0314, 0), (0x0315, 0), (0x038c, 0), (0x0332, 0x0100), (0x0342, 0x0034), (0x0164, 0x0703):
            let expected = key == 0x0164 ? a + Data("0123".utf8) : Data("01234567CD".utf8)
            return a.starts(with: "AB".utf8) && a.dropFirst(2).allSatisfy { (48...57).contains($0) || (65...70).contains($0) }
                && b.starts(with: expected)
        default: return false
        }
    }

    static func label(_ data: Data) -> String? {
        let bytes = data.prefix(48).prefix { $0 != 0 }
        guard let text = String(bytes: bytes, encoding: .utf8) else { return nil }
        let safe = text.unicodeScalars.filter {
            !CharacterSet.controlCharacters.contains($0) && !CharacterSet.illegalCharacters.contains($0)
                && !CharacterSet.newlines.contains($0)
        }
        let result = String(safe).trimmingCharacters(in: .whitespacesAndNewlines)
        return result.isEmpty ? nil : result
    }
}

enum Brand: String, Encodable {
    case redmi, poco, iqoo, jovi
    case xiaomi, vivo, honor, oppo, realme, onePlus, blackShark, meizu, nubia
    case samsung, zte, smartisan, lenovo, motorola, nio, other, unknown

    // Mi Share 5.5 display table. A 3331 family hint cannot establish
    // a model, identity, or support for any transfer route.
    static func union(_ byte: UInt8, modelKey: UInt16? = nil) -> Brand {
        switch byte {
        case 11: .realme
        case 10...19: .oppo
        case 21: .iqoo
        case 22: .jovi
        case 20...29: .vivo
        case 31 where modelKey == 0x2210: .redmi
        case 31 where modelKey == 0x0a0f: .poco
        case 32: .blackShark
        case 30...39: .xiaomi
        case 41...45: .onePlus
        case 50...59: .meizu
        case 60...69: .nubia
        case 70...75: .samsung
        case 80...89: .zte
        case 90...95: .smartisan
        case 100...109: .lenovo
        case 110...119: .motorola
        case 120...129: .nio
        case 140...149: .honor
        default: .other
        }
    }

    var label: String {
        switch self {
        case .honor, .oppo, .zte, .nio, .redmi, .poco, .jovi: rawValue.uppercased()
        case .iqoo: "iQOO"
        case .onePlus: "OnePlus"
        case .blackShark: "Black Shark"
        case .vivo, .realme, .nubia: rawValue
        default: rawValue.capitalized
        }
    }
}

// Keep the display name separate. Only this fixed schema is exportable.
struct RadioEvidence: Encodable, Equatable {
    var has3331 = false
    var has3333 = false
    var saw3333Receiver = false
    var has8181 = false
    var has8182 = false
    var has6667 = false
    var saw8181Receiver = false
    var saw8182Receiver = false
    var hasVivoShare = false
    var hasScanOnlyService: Bool { has3333 || has8181 || has8182 || has6667 || hasVivoShare }
    var has6Bytes = false
    var has27Bytes = false
    var brand: Brand = .unknown
    var pairedLengthsInOneCallback = false
    var sawRevisionOnePair = false
    var matchingPairInOneCallback = false
    var labAdvertisement = false
}

struct Candidate {
    private(set) var evidence = RadioEvidence()
    private(set) var name: String?
    private var lastBrand: UInt8?
    private var xiaomiHint: Brand?
    private var conflictingBrand = false

    // macOS can deliver the advertising packet and scan response separately.
    mutating func merge(services: [String], payloads: [String: Data], localName: String?) {
        let hasUnion = services.contains { $0.uppercased() == Union.discovery }
        if hasUnion { evidence.has3331 = true }
        let advertised = Set(services.compactMap(Union.short))
        if advertised.contains(0x3333) { evidence.has3333 = true }
        if advertised.contains(0x8181) { evidence.has8181 = true }
        if advertised.contains(0x8182) { evidence.has8182 = true }
        if advertised.contains(0x6667) { evidence.has6667 = true }
        if services.contains(where: { $0.uppercased() == Union.vivo }) { evidence.hasVivoShare = true }
        guard evidence.has3331 || evidence.hasScanOnlyService else { return }
        // Union data keys can coincide with another service's UUID. Only
        // interpret a role when the same callback advertises that service.
        let roleServices = advertised.intersection([0x3333, 0x8181, 0x8182])
        let records = payloads.filter { key, _ in
            guard let short = Union.short(key) else { return false }
            return !roleServices.contains(short) && (short != 0x3334 || roleServices.isEmpty)
        }
        if name == nil, let localName { name = Union.label(Data(localName.utf8)) }
        // Compare locally. The token and the payload never enter the report.
        var matchedModel: UInt16?
        var hints = Set<Brand>()
        if hasUnion {
            let primary = records.filter { $0.value.count == 6 }
            let response = records.filter { $0.value.count == 27 }
            if primary.count == 1, response.count == 1, let a = primary.first, let b = response.first {
                evidence.pairedLengthsInOneCallback = true
                if b.value.last == 1 { evidence.sawRevisionOnePair = true }
                if b.value.last == 1 && a.value.prefix(2) == b.value.dropFirst(8).prefix(2) {
                    evidence.matchingPairInOneCallback = true
                    matchedModel = Union.short(b.key)
                }
                evidence.labAdvertisement = evidence.labAdvertisement || Union.labPair(Union.short(a.key), a.value, Union.short(b.key), b.value)
            }
        }
        if advertised.contains(0x6667),
           let radio = payloads.first(where: { Union.short($0.key) == 0x6666 })?.value,
           radio.count == 24, radio.first == 17, let flags = radio.last,
           payloads.contains(where: { Union.short($0.key) == 0x6667 && $0.value.count == 20 }) {
            switch flags & 0x1c {
            case 4: hints.insert(.oppo)
            case 8: hints.insert(.onePlus)
            case 16: hints.insert(.realme)
            case 0: break
            default: hints.insert(.unknown)
            }
        }
        var sawUnionCode = false
        for (key, data) in payloads {
            guard let short = Union.short(key) else { continue }
            if roleServices.contains(short) {
                guard let value = String(data: data, encoding: .utf8), value.unicodeScalars.count >= 14 else { continue }
                let fields = value.split(separator: "-", omittingEmptySubsequences: false)
                guard fields.count >= 2, fields[1] == "r" || fields[1] == "sr" else { continue }
                switch short {
                case 0x3333: evidence.saw3333Receiver = true
                case 0x8181: evidence.saw8181Receiver = true
                case 0x8182: evidence.saw8182Receiver = true
                default: break
                }
                if data.count <= 128, data.allSatisfy({ $0 < 128 }), fields.count == 6,
                   fields[4] == "11", fields[5].allSatisfy(\.isNumber), let flags = UInt8(fields[5]) {
                    switch (short, flags & 0x18) {
                    case (0x3333, 8): hints.insert(.oppo)
                    case (0x3333, 16): hints.insert(.realme)
                    case (0x8181, 8): hints.insert(.onePlus)
                    default: break
                    }
                }
            } else if !roleServices.isEmpty && short == 0x3334 {
                if !hasUnion, let display = Union.label(data) { name = display }
            } else if hasUnion || (services.isEmpty && evidence.has3331 && !evidence.hasScanOnlyService) {
                if data.count == 6 {
                    evidence.has6Bytes = true
                    let code = UInt8(truncatingIfNeeded: short)
                    if let lastBrand, lastBrand != code { conflictingBrand = true }
                    lastBrand = code
                    sawUnionCode = true
                    if code == 31, let matchedModel {
                        let hint = Brand.union(code, modelKey: matchedModel)
                        // Conflicting pairs only establish the Xiaomi family.
                        xiaomiHint = xiaomiHint == nil || xiaomiHint == hint ? hint : .xiaomi
                    }
                    hints.insert(code == 31 ? (xiaomiHint ?? .xiaomi) : Brand.union(code))
                } else if data.count == 27 {
                    evidence.has27Bytes = true
                    if let display = Union.label(data.dropFirst(10).prefix(16)) { name = display }
                }
            }
        }
        // A subsequent legacy-only callback does not reclassify a Union code.
        guard sawUnionCode || lastBrand == nil, let hint = hints.first else { return }
        if hints.count > 1 || hint == .unknown { conflictingBrand = true }
        evidence.brand = conflictingBrand ? .unknown : hint
    }
}

enum StatusState: String, Encodable {
    case zero, one, other, absent
}

struct StatusSummary: Encodable, Equatable {
    let state: StatusState
    let hasKey: Bool
    let hasMac: Bool
    let hasVersion: Bool
    let hasPV: Bool
    let hasCatShare: Bool
    let labResponse: Bool

    init?(_ bytes: Data?) {
        guard let bytes, (2...4096).contains(bytes.count),
              let object = try? JSONSerialization.jsonObject(with: bytes) as? [String: Any] else { return nil }
        if let number = object["state"] as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID() {
            state = switch number.doubleValue {
            case 0: .zero
            case 1: .one
            default: .other
            }
        } else {
            state = object["state"] == nil ? .absent : .other
        }
        hasKey = object["key"] != nil
        hasMac = object["mac"] != nil
        hasVersion = object["version"] != nil
        hasPV = object["pv"] != nil
        hasCatShare = object["catShare"] != nil
        labResponse = object["catShare"] as? Int == 7
            && object["mac"] as? String == "02:00:00:00:00:00"
            && state == .zero && hasKey
    }
}

enum Scan: String, Encodable {
    case idle, waiting, scanning, completed, cancelled, poweredOff, unauthorized, unsupported, unavailable
}

enum Step: String, Encodable {
    case idle, connecting, services, characteristics, reading, success, failed, timeout, cancelled
    case missingService, missingStatus, notReadable, invalidResponse, disconnected

    var busy: Bool {
        [.connecting, .services, .characteristics, .reading].contains(self)
    }
}

struct Check: Encodable {
    private(set) var step = Step.idle
    private(set) var interruptedAt: Step?
    private(set) var selected: RadioEvidence?
    private(set) var has9955: Bool?
    private(set) var service9955Count: Int?
    private(set) var has9954: Bool?
    private(set) var has9953: Bool?
    private(set) var status: StatusSummary?

    // Only the explicit button action can start a check. One attempt per scan.
    mutating func begin(_ peer: RadioEvidence) -> Bool {
        guard step == .idle, peer.has3331 else { return false }
        selected = peer
        step = .connecting
        return true
    }

    mutating func connected() -> Bool {
        guard step == .connecting else { return false }
        step = .services
        return true
    }

    mutating func foundServices(count: Int) -> Bool {
        guard step == .services else { return false }
        service9955Count = count
        let found = count > 0
        has9955 = found
        step = found ? .characteristics : .missingService
        return found
    }

    mutating func shouldRead(hasStatus: Bool, readable: Bool, hasP2P: Bool) -> Bool {
        guard step == .characteristics else { return false }
        has9954 = hasStatus
        has9953 = hasP2P
        guard hasStatus else { step = .missingStatus; return false }
        guard readable else { step = .notReadable; return false }
        step = .reading
        return true
    }

    mutating func received(_ data: Data?) {
        guard step == .reading else { return }
        status = StatusSummary(data)
        step = status == nil ? .invalidResponse : .success
    }

    mutating func stop(_ reason: Step) {
        guard step.busy else { return }
        interruptedAt = step
        step = reason
    }
}

// Scan-wide flags only. No device references, addresses, names, counts of
// bystanders, or data from one callback joined to data from another.
struct LabPass: Encodable, Equatable {
    private(set) var appActiveAtStart: Bool?
    private(set) var appActiveDuringScan = false
    private(set) var sawScanning = false
    private(set) var sawStopped = false
    private(set) var anyCallback = false
    private(set) var unionUUID = false
    private(set) var sawSixByteKey = false
    private(set) var sawLabResponse = false
    private(set) var pairs: [String] = []
    private(set) var pairsWithoutUUID: [String] = []

    mutating func start(active: Bool) {
        appActiveAtStart = active
    }

    mutating func sample(active: Bool, scanning: Bool) {
        if active { appActiveDuringScan = true }
        if scanning { sawScanning = true } else { sawStopped = true }
    }

    mutating func observe(services: [String], data: [String: Data]) {
        anyCallback = true
        let advertised = services.contains { $0.uppercased() == Union.discovery }
        if advertised { unionUUID = true }
        var primary: (UInt16, Data)?
        var response: (UInt16, Data)?
        var ambiguous = false
        for (raw, bytes) in data {
            guard let key = Union.short(raw) else { continue }
            if bytes.count == 6 && [0x011e, 0x0314, 0x038c].contains(key) {
                sawSixByteKey = true
                if primary != nil { ambiguous = true }
                primary = (key, bytes)
            }
            if bytes.count == 27 && bytes.last == 1 && (key == 0 || key == 0xffff)
                && bytes.dropFirst(10).prefix(16) == Data("anDropLab".utf8) + Data(count: 7) {
                sawLabResponse = true
                if response != nil { ambiguous = true }
                response = (key, bytes)
            }
        }
        guard !ambiguous, let (code, a) = primary, let (key, b) = response else { return }
        // Normalize the experimental key solely to validate the public lab pattern.
        guard Union.labPair(code, a, code == 0x011e ? 0xffff : 0, b) else { return }
        let name = Brand.union(UInt8(truncatingIfNeeded: code)).rawValue + (key == 0 ? "-0000" : "-FFFF")
        if advertised {
            if !pairs.contains(name) { pairs.append(name) }
        } else if !pairsWithoutUUID.contains(name) {
            pairsWithoutUUID.append(name)
        }
    }
}

// Compare only while the operator has brought the window to the front.
// Wait for three consecutive active samples before each scan request.
struct ForegroundGate {
    private var consecutive = 0

    mutating func sample(active: Bool) -> Bool {
        consecutive = active ? min(3, consecutive + 1) : 0
        return consecutive == 3
    }
}

struct LabComparison: Encodable {
    var filtered = LabPass()
    var unfiltered: LabPass?

    var receivedAnything: Bool { filtered.anyCallback || unfiltered?.anyCallback == true }
    var phase: String { unfiltered == nil ? "1/2" : "2/2" }

    mutating func beginPass(active: Bool) {
        if unfiltered == nil {
            filtered.start(active: active)
        } else {
            unfiltered?.start(active: active)
        }
    }

    mutating func sample(active: Bool, scanning: Bool) {
        if unfiltered == nil {
            filtered.sample(active: active, scanning: scanning)
        } else {
            unfiltered?.sample(active: active, scanning: scanning)
        }
    }
}

struct Report: Encodable {
    let formatVersion = 6
    let scan: Scan
    let scanSeconds: Int
    let truncated: Bool
    let candidates: [RadioEvidence]
    let check: Check
    var sawFE35ServiceData: Bool? = nil
    var comparison: LabComparison? = nil

    var json: String? {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        guard let data = try? encoder.encode(self) else { return nil }
        return String(decoding: data, as: UTF8.self)
    }
}
