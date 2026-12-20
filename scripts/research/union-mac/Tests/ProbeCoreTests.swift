// SPDX-License-Identifier: GPL-3.0-only
import Foundation
import Testing
@testable import ProbeCore

private func response(_ name: String) -> Data {
    var result = Data(repeating: 0, count: 27)
    result[8] = 0x23
    result[9] = 0x17
    let bytes = name.utf8.prefix(16)
    result.replaceSubrange(10..<(10 + bytes.count), with: bytes)
    result[26] = 1
    return result
}

private func peer(_ code: String) -> Candidate {
    var peer = Candidate()
    peer.merge(services: [Union.discovery.lowercased()],
               payloads: [code: Data([0x23, 0x17, 0, 0, 0, 0]), "FFFF": response("anDropLab")], localName: "Nearby")
    return peer
}

@Test(arguments: ["011e", "0127", "0000011E-0000-1000-8000-00805f9b34fb"])
func xiaomiBoundaries(_ code: String) {
    let device = peer(code)
    #expect(device.evidence == RadioEvidence(has3331: true, has6Bytes: true, has27Bytes: true, brand: .xiaomi, pairedLengthsInOneCallback: true, sawRevisionOnePair: true, matchingPairInOneCallback: true, labAdvertisement: Union.short(code) == 0x011e))
    #expect(device.name == "anDropLab")
}

@Test(arguments: ["0109", "0128", "018b", "0196", "01FF"])
func otherBrand(_ code: String) {
    #expect(peer(code).evidence.brand == .other)
}

@Test func unrelatedOrShortUUID() {
    var candidate = Candidate()
    candidate.merge(services: ["3331"], payloads: ["011e": Data(count: 6)], localName: "Unexpected")
    #expect(candidate.evidence == RadioEvidence())
    #expect(candidate.name == nil)
}

@Test func splitPacketsAndConflicts() {
    var candidate = Candidate()
    candidate.merge(services: [Union.discovery], payloads: ["011e": Data(count: 6)], localName: nil)
    candidate.merge(services: [], payloads: ["0120": response("测试\t")], localName: nil)
    #expect(candidate.name == "测试")
    #expect(candidate.evidence.brand == .xiaomi)
    #expect(candidate.evidence.has27Bytes)
    #expect(!candidate.evidence.matchingPairInOneCallback)
    candidate.merge(services: [], payloads: ["01ff": Data(count: 6)], localName: nil)
    #expect(candidate.evidence.brand == .unknown)
}

@Test func pairedRecordsNeedASharedTokenAndRevisionOne() {
    var candidate = Candidate()
    let primary = Data([0x23, 0x17, 0, 0, 0, 0])
    var secondary = response("test")
    candidate.merge(services: [Union.discovery], payloads: ["011e": Data(count: 6), "ffff": secondary], localName: nil)
    #expect(!candidate.evidence.matchingPairInOneCallback)
    secondary[26] = 2
    candidate.merge(services: [Union.discovery], payloads: ["011e": primary, "ffff": secondary], localName: nil)
    #expect(!candidate.evidence.matchingPairInOneCallback)
    secondary[26] = 1
    candidate.merge(services: [Union.discovery], payloads: ["011e": primary, "ffff": secondary], localName: nil)
    #expect(candidate.evidence.matchingPairInOneCallback)
}

@Test func partialFramesAndStandardScanner() {
    var candidate = Candidate()
    candidate.merge(services: ["3333"], payloads: ["3333": Data(count: 6), "3334": Data("Local".utf8)], localName: nil)
    #expect(candidate.name == "Local")
    #expect(candidate.evidence == RadioEvidence(has3333: true))
    var check = Check()
    #expect(check.begin(candidate.evidence) == false)
    candidate.merge(services: [Union.discovery], payloads: ["011e": Data(count: 5), "0120": Data(count: 26)], localName: nil)
    #expect(!candidate.evidence.has6Bytes)
    #expect(!candidate.evidence.has27Bytes)
}

@Test func duplicateCallbacksAndRedaction() throws {
    let candidate = peer("01FF")
    var check = Check()
    #expect(check.connected() == false)
    #expect(check.begin(candidate.evidence) == true)
    #expect(check.begin(candidate.evidence) == false)
    #expect(check.connected() == true)
    #expect(check.connected() == false)
    #expect(check.foundServices(count: 1) == true)
    #expect(check.foundServices(count: 1) == false)
    #expect(check.shouldRead(hasStatus: true, readable: true, hasP2P: true) == true)
    #expect(check.shouldRead(hasStatus: true, readable: true, hasP2P: true) == false)
    let raw = #"{"state":0,"mac":"00:11:22:33:44:55","key":"secret","name":"anDropLab","catShare":7,"arbitrary":"secret-raw","deviceId":"sensitive-id","version":"secret-revision"}"#
    check.received(Data(raw.utf8))
    check.received(nil)
    check.stop(.timeout)
    #expect(check.step == .success)
    #expect(check.status?.state == .zero)
    #expect(check.has9953 == true)
    #expect(check.status?.hasMac == true)
    #expect(check.status?.hasKey == true)
    #expect(check.status?.hasVersion == true)
    #expect(check.status?.hasCatShare == true)
    #expect(check.begin(candidate.evidence) == false)
    let report = Report(scan: .completed, scanSeconds: 20, truncated: false, candidates: [candidate.evidence], check: check)
    let json = try #require(report.json)
    for token in ["anDropLab", "secret", "00:11", "sensitive", "arbitrary", "Nearby", "01FF", "FFFF"] {
        #expect(!json.contains(token))
    }
    let object = try #require(JSONSerialization.jsonObject(with: Data(json.utf8)) as? [String: Any])
    #expect(Set(object.keys) == ["formatVersion", "scan", "scanSeconds", "truncated", "candidates", "check"])
}

@Test func noReadAfterCancelOrTimeout() {
    for reason in [Step.cancelled, .timeout, .disconnected, .failed] {
        var check = Check()
        #expect(check.begin(peer("011e").evidence) == true)
        #expect(check.connected() == true)
        #expect(check.foundServices(count: 1) == true)
        check.stop(reason)
        #expect(check.shouldRead(hasStatus: true, readable: true, hasP2P: true) == false)
        check.received(Data("{}".utf8))
        #expect(check.step == reason)
        #expect(check.interruptedAt == .characteristics)
        #expect(check.status == nil)
    }
}

@Test func failedReadDoesNotStartAnother() {
    var check = Check()
    #expect(check.begin(peer("011e").evidence) == true)
    #expect(check.connected() == true)
    #expect(check.foundServices(count: 1) == true)
    #expect(check.shouldRead(hasStatus: true, readable: true, hasP2P: false) == true)
    #expect(check.has9953 == false)
    check.received(Data("malformed".utf8))
    #expect(check.step == .invalidResponse)
    #expect(check.begin(peer("011e").evidence) == false)
}

@Test func missingCharacteristics() {
    for missing in [Step.missingService, .missingStatus, .notReadable] {
        var check = Check()
        #expect(check.begin(peer("011e").evidence) == true)
        #expect(check.connected() == true)
        if check.foundServices(count: missing != .missingService ? 1 : 0) {
            #expect(check.shouldRead(hasStatus: missing != .missingStatus, readable: false, hasP2P: false) == false)
        }
        #expect(check.step == missing)
        #expect(check.status == nil)
    }
}

@Test func limits() {
    #expect(StatusSummary(nil) == nil)
    #expect(StatusSummary(Data("[]".utf8)) == nil)
    #expect(StatusSummary(Data(repeating: 1, count: 4097)) == nil)
    #expect(StatusSummary(Data(#"{"state":true}"#.utf8))?.state == .other)
    #expect(StatusSummary(Data(#"{"state":1}"#.utf8))?.state == .one)
    #expect(StatusSummary(Data(#"{"state":12345}"#.utf8))?.state == .other)
    #expect(StatusSummary(Data("{}".utf8))?.state == .absent)
}


@Test func modelCodeDoesNotImplyLegacyService() {
    var candidate = Candidate()
    candidate.merge(services: [Union.discovery], payloads: ["011E": Data(count: 6), "3333": response("Test")], localName: nil)
    #expect(candidate.evidence.has3331)
    #expect(!candidate.evidence.has3333)
}

@Test func labSignalCanCoexistWithADifferentReadResponse() throws {
    let candidate = peer("011e")
    #expect(candidate.evidence.labAdvertisement)
    var check = Check()
    #expect(check.begin(candidate.evidence) == true)
    #expect(check.connected() == true)
    #expect(check.foundServices(count: 2) == true)
    #expect(check.shouldRead(hasStatus: true, readable: true, hasP2P: true) == true)
    check.received(Data(#"{"state":0,"mac":"private","key":"secret"}"#.utf8))
    #expect(check.step == .success)
    #expect(check.service9955Count == 2)
    #expect(check.status?.labResponse == false)
    let report = Report(scan: .completed, scanSeconds: 20, truncated: false, candidates: [candidate.evidence], check: check)
    let json = try #require(report.json)
    for value in ["secret", "private", "anDropLab", "011e", "FFFF"] {
        #expect(!json.contains(value))
    }
}

@Test func labMarkerRequiresPlaceholderAndExpectedVersion() {
    let match = Data(#"{"state":0,"mac":"02:00:00:00:00:00","key":"secret","catShare":7}"#.utf8)
    let other = Data(#"{"state":0,"mac":"02:00:00:00:00:00","key":"secret","catShare":8}"#.utf8)
    #expect(StatusSummary(match)?.labResponse == true)
    #expect(StatusSummary(other)?.labResponse == false)
    #expect(!peer("01FF").evidence.labAdvertisement)
}

@Test func vendorRangesAreUnsignedAndSpecificToUnion() {
    let cases: [(UInt8, UInt8, Brand)] = [
        (10,10,.oppo), (11,11,.realme), (12,19,.oppo), (20,20,.vivo),
        (21,21,.iqoo), (22,22,.jovi), (23,29,.vivo),
        (30,31,.xiaomi), (32,32,.blackShark), (33,39,.xiaomi), (41,45,.onePlus),
        (50,59,.meizu), (60,69,.nubia), (70,75,.samsung), (80,89,.zte),
        (90,95,.smartisan), (100,109,.lenovo), (110,119,.motorola),
        (120,129,.nio), (140,149,.honor)
    ]
    for code in UInt8.min...UInt8.max {
        let expected = cases.first { ($0.0...$0.1).contains(code) }?.2 ?? .other
        let device = peer(String(format: "5a%02x", Int(code)))
        #expect(device.evidence.brand == expected)
        #expect(!device.evidence.labAdvertisement)
        #expect(!device.evidence.saw3333Receiver)
    }
}

@Test func xiaomiSubBrandsRequirePairedModelKeys() {
    let primary = Data([0x23, 0x17, 0, 0, 0, 0])
    for (key, expected) in [("2210", Brand.redmi), ("0A0F", .poco), ("FFFF", .xiaomi), ("2410", .xiaomi)] {
        var candidate = Candidate()
        candidate.merge(services: [Union.discovery], payloads: ["011F": primary], localName: "POCO")
        candidate.merge(services: [Union.discovery], payloads: [key: response("REDMI")], localName: nil)
        #expect(candidate.evidence.brand == .xiaomi)
        candidate.merge(services: [Union.discovery], payloads: ["011F": Data(count: 6), key: response("POCO")], localName: nil)
        #expect(candidate.evidence.brand == .xiaomi)
        candidate.merge(services: [Union.discovery], payloads: ["011F": primary, key: response("Xiaomi")], localName: nil)
        candidate.merge(services: [Union.discovery], payloads: ["011F": primary], localName: nil)
        #expect(candidate.evidence.brand == expected)
        candidate.merge(services: [Union.discovery], payloads: ["011F": primary, "FFFF": response("POCO")], localName: nil)
        #expect(candidate.evidence.brand == .xiaomi)
    }
}

@Test func oshareVendorFlagsRequireMatchingServiceAndFormat() {
    let identity = Data("112233445566-r--1-11-9".utf8)
    for (key, expected) in [("3333", Brand.oppo), ("8181", .onePlus), ("8182", .unknown)] {
        var candidate = Candidate()
        candidate.merge(services: [key], payloads: [key: identity], localName: "realme")
        #expect(candidate.evidence.brand == expected)
    }
    var mixed = Candidate()
    mixed.merge(services: ["3333", "8181"], payloads: ["3333": identity, "8181": identity], localName: nil)
    #expect(mixed.evidence.brand == .unknown)
    for (flag, expected) in [(UInt8(4), Brand.oppo), (8, .onePlus), (16, .realme), (12, .unknown)] {
        let data = ["6666": Data([17]) + Data(count: 22) + Data([flag]), "6667": Data(count: 20)]
        var candidate = Candidate()
        candidate.merge(services: [], payloads: data, localName: nil)
        #expect(candidate.evidence == RadioEvidence())
        candidate.merge(services: ["6667"], payloads: data, localName: nil)
        #expect(candidate.evidence.brand == expected)
        var check = Check()
        #expect(check.begin(candidate.evidence) == false)
    }
}

@Test func receiverHintNeedsALegacyAdvertisementAndReceiverRole() throws {
    for role in ["r", "sr", "s", "x", ""] {
        var candidate = peer("018c")
        let identity = Data("112233445566-\(role)--1-11-9".utf8)
        candidate.merge(services: ["3333"], payloads: ["3333": identity, "3334": Data("Secret".utf8)], localName: nil)
        #expect(candidate.evidence.saw3333Receiver == (role == "r" || role == "sr"))
        #expect(candidate.evidence.brand == .honor)
        let output = try #require(Report(scan: .completed, scanSeconds: 20, truncated: false,
                                         candidates: [candidate.evidence], check: Check()).json)
        #expect(!output.contains("112233445566"))
        #expect(!output.contains("Secret"))
    }
    var onlyUnion = peer("0114")
    onlyUnion.merge(services: [Union.discovery], payloads: ["3333": Data("112233445566-r--1-11-9".utf8)], localName: nil)
    #expect(!onlyUnion.evidence.saw3333Receiver)
    #expect(onlyUnion.evidence.brand == .vivo)
}

@Test(arguments: ["8181", "8182", "3333"])
func scanOnlyServicesRequireTheirOwnRole(_ uuid: String) {
    let identity = Data("112233445566-sr--1-11-9".utf8)
    var candidate = Candidate()
    candidate.merge(services: ["0000\(uuid)-0000-1000-8000-00805f9b34fb"], payloads: [uuid: identity], localName: nil)
    let result = candidate.evidence
    #expect(result.hasScanOnlyService)
    #expect(result.saw8181Receiver == (uuid == "8181"))
    #expect(result.saw8182Receiver == (uuid == "8182"))
    #expect(result.saw3333Receiver == (uuid == "3333"))
    var check = Check()
    #expect(check.begin(result) == false)
    var collision = Candidate()
    collision.merge(services: [Union.discovery], payloads: [uuid: identity], localName: nil)
    #expect(!collision.evidence.hasScanOnlyService)
}

@Test func vivoFormatsAndNoRepeatedToken() throws {
    var candidate = Candidate()
    candidate.merge(services: [Union.vivo.lowercased()], payloads: ["B81C": Data(count: 6)], localName: "Private")
    var check = Check()
    #expect(check.begin(candidate.evidence) == false)
    #expect(candidate.evidence == RadioEvidence(hasVivoShare: true))
    var long = response("Private")
    long[26] = 2
    let first = Data("ABCDEF".utf8)
    candidate.merge(services: [Union.discovery], payloads: ["0315": first, "0000": long], localName: nil)
    #expect(candidate.evidence.pairedLengthsInOneCallback)
    #expect(!candidate.evidence.sawRevisionOnePair)
    long[26] = 1
    candidate.merge(services: [Union.discovery], payloads: ["0315": first, "0000": long], localName: nil)
    #expect(candidate.evidence.sawRevisionOnePair)
    #expect(!candidate.evidence.matchingPairInOneCallback)
    #expect(candidate.evidence.brand == .iqoo)
    #expect(candidate.evidence.hasVivoShare)
    let report = try #require(Report(scan: .completed, scanSeconds: 20, truncated: false,
                                     candidates: [candidate.evidence], check: check).json)
    #expect(!report.contains("Private"))
    #expect(!report.contains("ABCDEF"))
}

@Test func fe35IsAnOptionalScanWideObservation() throws {
    #expect(Union.hasFE35(services: [], dataKeys: ["0000fe35-0000-1000-8000-00805f9b34fb"]))
    #expect(!Union.hasFE35(services: [Union.discovery], dataKeys: ["FE35"]))
    #expect(!Union.hasFE35(services: ["FE35"], dataKeys: []))
    var report = Report(scan: .completed, scanSeconds: 20, truncated: false, candidates: [], check: Check())
    let regular = try #require(report.json)
    #expect(!regular.contains("sawFE35ServiceData"))
    report.sawFE35ServiceData = false
    let checked = try #require(report.json)
    #expect(checked.contains("sawFE35ServiceData"))
}

@Test func splitLabFixturesRemainDistinctFromMiShare() {
    let modes: [(String, String, Brand)] = [
        ("0314", "0000", .vivo), ("0315", "0000", .iqoo), ("038c", "0000", .honor),
        ("0332", "0100", .meizu), ("0342", "0034", .nubia), ("0164", "0703", .lenovo)
    ]
    for (code, key, family) in modes {
        var peer = Candidate()
        let primary = Data("AB1298".utf8)
        var secondary = response("anDropLab")
        secondary.replaceSubrange(0..<10, with: (family == .lenovo ? "AB12980123" : "01234567CD").utf8)
        peer.merge(services: [Union.discovery], payloads: [code: primary, key: secondary], localName: nil)
        #expect(peer.evidence.brand == family)
        #expect(peer.evidence.sawRevisionOnePair)
        #expect(peer.evidence.labAdvertisement)
        #expect(!peer.evidence.matchingPairInOneCallback)
        secondary[0] = 0
        #expect(!Union.labPair(Union.short(code), primary, Union.short(key), secondary))
    }
}

@Test func comparisonSeparatesAllKeysAndPasses() throws {
    var comparison = LabComparison()
    for model in ["0000", "FFFF"] {
        for code in ["011e", "0314", "038c"] {
            let mi = code == "011e"
            var b = response("anDropLab")
            if !mi { b.replaceSubrange(0..<10, with: "01234567CD".utf8) }
            let values = [code: mi ? Data([0x23, 0x17, 0, 0, 0, 0]) : Data("ABDEAD".utf8), model: b]
            for _ in 0..<2 { comparison.filtered.observe(services: [Union.discovery], data: values) }
        }
    }
    #expect(comparison.filtered.pairs == ["xiaomi-0000", "vivo-0000", "honor-0000", "xiaomi-FFFF", "vivo-FFFF", "honor-FFFF"])
    comparison.unfiltered = LabPass()
    comparison.unfiltered?.observe(services: [], data: ["1234": Data("Private".utf8)])
    #expect(comparison.unfiltered?.anyCallback == true)
    #expect(comparison.unfiltered?.pairs.isEmpty == true)
    let json = try #require(Report(scan: .completed, scanSeconds: 40, truncated: false, candidates: [],
                                   check: Check(), comparison: comparison).json)
    for value in ["anDropLab", "ABDEAD", "Private", "1234"] { #expect(!json.contains(value)) }
}

@Test func comparisonRejectsMixedAndIncompleteObservations() {
    let primary = Data("ABDEAD".utf8)
    var b = response("anDropLab")
    b.replaceSubrange(0..<10, with: "01234567CD".utf8)
    var pass = LabPass()
    pass.observe(services: [Union.discovery], data: ["038c": primary])
    pass.observe(services: [Union.discovery], data: ["0000": b])
    #expect(pass.sawSixByteKey && pass.sawLabResponse && pass.unionUUID)
    pass.observe(services: [Union.discovery], data: ["0314": primary, "0000": b, "FFFF": b])
    pass.observe(services: [Union.discovery], data: ["0314": primary, "038c": primary, "0000": b])
    pass.observe(services: [], data: ["038c": primary, "0000": b])
    #expect(pass.pairsWithoutUUID == ["honor-0000"])
    b[26] = 2
    pass.observe(services: [Union.discovery], data: ["038c": primary, "0000": b])
    #expect(pass.pairs.isEmpty)
}

@Test func comparisonDistinguishesStartAndActualDelivery() {
    #expect(Union.baselineServices == [Union.discovery, "3333"])
    var result = LabComparison()
    result.beginPass(active: false)
    result.sample(active: true, scanning: true)
    #expect(result.filtered.appActiveAtStart == false)
    #expect(result.filtered.appActiveDuringScan)
    #expect(result.filtered.sawScanning)
    #expect(!result.filtered.sawStopped)
    #expect(!result.receivedAnything)
    result.unfiltered = LabPass()
    result.beginPass(active: true)
    result.sample(active: false, scanning: false)
    #expect(result.unfiltered?.appActiveAtStart == true)
    #expect(result.unfiltered?.sawStopped == true)
    #expect(result.unfiltered?.sawScanning == false)
    #expect(!result.receivedAnything)
    result.unfiltered?.observe(services: [], data: [:])
    #expect(result.receivedAnything)
    #expect(!result.filtered.anyCallback)
}

@Test func comparisonWaitsForStableForeground() {
    var gate = ForegroundGate()
    let ready = [false, true, true, false, true, true, true, false].map { gate.sample(active: $0) }
    #expect(ready == [false, false, false, false, false, false, true, false])
}
