// SPDX-License-Identifier: GPL-3.0-only
#if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
import Foundation
import Security
import Testing
import os
@testable import anDropIdentity

nonisolated struct XiaomiLinkKeychainTests {
    // Synthetic PEM bodies deliberately contain no keys or certificates.
    private let json = #"{"version":1,"userID":"123","deviceID":"androp-beta-0123456789abcdef0123456789abcdef","deviceType":21,"privateKey":"-----BEGIN PRIVATE KEY-----\nQQ==\n-----END PRIVATE KEY-----\n","issuer":"-----BEGIN CERTIFICATE-----\nQg==\n-----END CERTIFICATE-----\n","certificate":"-----BEGIN CERTIFICATE-----\nQw==\n-----END CERTIFICATE-----\n","expiresAt":42}"#

    @Test func preservesBytesAndAcceptsExpiredRecords() throws {
        let data = Data(json.utf8)
        let record = try XiaomiLinkRecord(validating: data)
        #expect(record.data == data)
        #expect(record.expiresAt == Date(timeIntervalSince1970: 42))
        let escaped = json.replacingOccurrences(of: "userID", with: #"user\u0049D"#)
        _ = try XiaomiLinkRecord(validating: Data(escaped.utf8))
    }

    @Test func helperFormatBoundaries() throws {
        for count in [1, 32] {
            let changed = json.replacingOccurrences(of: #""123""#, with: "\"" + String(repeating: "9", count: count) + "\"")
            _ = try XiaomiLinkRecord(validating: Data(changed.utf8))
        }
        let line = String(repeating: "A", count: 64) + #"\n"#
        let wrapped = json.replacingOccurrences(of: "QQ==", with: line + "QQ==")
        _ = try XiaomiLinkRecord(validating: Data(wrapped.utf8))
        let oversized = json.replacingOccurrences(of: "QQ==", with: String(repeating: line, count: 7) + "QQ==")
        #expect(throws: XiaomiLinkKeychainError.invalidRecord) {
            try XiaomiLinkRecord(validating: Data(oversized.utf8))
        }
    }

    @Test func requiresOneUTF8LineWithinByteLimit() throws {
        let data = Data(json.utf8)
        let limit = data + Data(repeating: 32, count: 16_384 - data.count)
        _ = try XiaomiLinkRecord(validating: limit)
        let utf16 = try #require(json.data(using: .utf16LittleEndian))
        let utf32 = try #require(json.data(using: .utf32BigEndian))
        let invalidRecords: [Data] = [
            Data(), limit + Data([32]), data + Data([10]), Data([13]) + data,
            data + data, data + Data([0xff]), Data([0xef, 0xbb, 0xbf]) + data,
            utf16, utf32,
        ]
        for invalid in invalidRecords {
            #expect(throws: XiaomiLinkKeychainError.invalidRecord) {
                try XiaomiLinkRecord(validating: invalid)
            }
        }
    }

    @Test(arguments: [
        (#""version":1"#, #""version":2"#),
        (#""version":1"#, #""version":true"#),
        (#""version":1"#, #""version":1.0"#),
        (#""version":1"#, #""version":1e0"#),
        (#""version":1"#, #""version":"1""#),
        (#""version":1,"#, ""),
        (#""version":1"#, #""version":1,"version":1"#),
        (#""version":1"#, #""version":1,"\u0076ersion":1"#),
        ("privateKey", #"private\u212Aey"#),
        (#""version":1"#, #""version":1,"cookie":"unused""#),
        (#""version":1"#, #""version":1,"qr":{}"#),
        (#""version":1"#, #""version":1,"token":"unused""#),
        (#""version":1"#, #""version":1,"password":"unused""#),
        (#""userID":"123""#, #""userID":123"#),
        (#""123""#, #""0""#), (#""123""#, #""0123""#), (#""123""#, #""-1""#),
        (#""123""#, #""""#), (#""123""#, #""123456789012345678901234567890123""#),
        (#""123""#, #""\uFF11""#), (#""123""#, #""123\n""#),
        ("androp-beta-", "androp-lab-"), ("01234567", "0123456"),
        ("89abcdef", "89abcdeF"), ("89abcdef", "89abcdeg"),
        (#""deviceType":21"#, #""deviceType":4"#),
        (#""deviceType":21"#, #""deviceType":21.0"#),
        ("BEGIN PRIVATE KEY", "BEGIN CERTIFICATE"),
        ("BEGIN PRIVATE KEY", #"BEGIN PRIVATE \u212AEY"#),
        ("END CERTIFICATE", "END PRIVATE KEY"),
        (#"\n"#, #"\r\n"#), (#"KEY-----\n""#, #"KEY-----""#),
        (#"CERTIFICATE-----\n""#, #"CERTIFICATE-----\n\n""#),
        ("QQ==", #"AAAA\nQQ=="#), ("QQ==", "QR=="), ("QQ==", "QQ"),
        ("QQ==", ""), ("QQ==", "QQ==="), ("QQ==", #"QQ==\nQQ=="#),
        ("Qg==", #"Qg==\n-----END CERTIFICATE-----\n-----BEGIN CERTIFICATE-----\nQg=="#),
        ("Qw==", #"Qw==\nCookie: unused"#),
        (#""expiresAt":42"#, #""expiresAt":null"#),
        (":42}", ":42,}"), (":42}", ":42.0}"), (":42}", ":42E0}"),
        (":42}", ":042}"), (":42}", ":9223372036854775808}"),
        (":42}", ":0}"), (":42}", ":-1}"),
    ])
    func rejectsInvalidRecords(original: String, replacement: String) {
        let changed = json.replacingOccurrences(of: original, with: replacement)
        #expect(throws: XiaomiLinkKeychainError.invalidRecord) {
            try XiaomiLinkRecord(validating: Data(changed.utf8))
        }
    }

    @Test func onlySignedPrivateAppIDIsEligible() {
        let appID = FakeSecurity.appID
        let team = "TESTTEAM01"
        func scope(_ bundle: String? = "com.takeruf.anDrop.beta",
                   signing: [String: Any] = FakeSecurity.signing,
                   grants: [String: Any] = FakeSecurity.grants) -> XiaomiLinkKeychainScope? {
            XiaomiLinkKeychainScope(bundleID: bundle, signingInfo: signing, entitlements: grants)
        }
        #expect(scope()?.accessGroup == appID)
        #expect(scope(nil) == nil)
        #expect(scope("com.takeruf.anDrop") == nil)
        #expect(scope(signing: [:]) == nil)
        #expect(scope(grants: [:]) == nil)
        for (key, value) in [
            (kSecCodeInfoIdentifier as String, "com.takeruf.anDrop" as Any),
            (kSecCodeInfoFlags as String, SecCodeSignatureFlags.adhoc.rawValue),
            (kSecCodeInfoFlags as String, SecCodeSignatureFlags.linkerSigned.rawValue),
            (kSecCodeInfoTeamIdentifier as String, "OTHERTEAM1"),
        ] {
            var signing = FakeSecurity.signing
            signing[key] = nil
            #expect(scope(signing: signing) == nil)
            signing[key] = value
            #expect(scope(signing: signing) == nil)
        }
        let appKey = "com.apple.application-identifier"
        let teamKey = "com.apple.developer.team-identifier"
        #expect(scope(grants: [teamKey: team]) == nil)
        #expect(scope(grants: [appKey: appID]) == nil)
        #expect(scope(grants: ["application-identifier": appID, teamKey: team]) == nil)
        #expect(scope(grants: [appKey: appID, "application-identifier": "other", teamKey: team]) == nil)
        for invalid in ["com.takeruf.anDrop.beta", "TESTPREFIX.*", "TESTPREFIX.com.takeruf.anDrop",
                        "TESTPREFIX0.com.takeruf.anDrop.beta", appID + ".helper", "testprefix.com.takeruf.anDrop.beta"] {
            #expect(scope(grants: [appKey: invalid, teamKey: team]) == nil)
        }
        var grants = FakeSecurity.grants
        grants["keychain-access-groups"] = [appID]
        #expect(scope(grants: grants)?.accessGroup == appID)
        for invalid: Any in [[], [appID, "shared"], ["shared", appID], ["shared"], ["*"], [appID, appID], appID, 1] {
            grants["keychain-access-groups"] = invalid
            #expect(scope(grants: grants) == nil)
        }
        grants = FakeSecurity.grants
        grants["com.apple.security.application-groups"] = ["group.shared"]
        #expect(scope(grants: grants) == nil)
    }

    @Test func adHocHostCannotReportAnEmptyKeychain() async {
        let fake = FakeSecurity()
        let store = XiaomiLinkKeychain(scope: {
            var info = FakeSecurity.signing
            info[kSecCodeInfoFlags as String] = SecCodeSignatureFlags.adhoc.rawValue
            return XiaomiLinkKeychainScope(bundleID: "com.takeruf.anDrop.beta", signingInfo: info, entitlements: [:])
        }, security: fake.call)
        await #expect(throws: XiaomiLinkKeychainError.denied) { try await store.load() }
        #expect(fake.calls.isEmpty)
    }

    @Test func developerIDRequirementsAreBoundToTheGrantedTeam() throws {
        let scope = try #require(FakeSecurity.scope())
        for host in [false, true] {
            let rule = scope.developerIDRequirement(host: host)
            #expect(rule.contains("anchor apple generic"))
            #expect(rule.contains("certificate 1[field.1.2.840.113635.100.6.2.6] exists"))
            #expect(rule.contains("certificate leaf[field.1.2.840.113635.100.6.1.13] exists"))
            #expect(rule.contains("certificate leaf[subject.OU] = \"TESTTEAM01\""))
            #expect(rule.contains("identifier \"com.takeruf.anDrop.beta\"") == host)
        }
    }

    @Test func onlyTheAccountEditionCanLaunchTheLinkedEngine() {
        let id = "com.takeruf.anDrop.beta"
        let version = "1.4.0-xiaomi-account-beta.4", build = "14035"
        let oldVersion = "1.4.0-xiaomi-account-beta.3", oldBuild = "14034"
        #expect(XiaomiEngineTrust.isAccountEdition(bundleID: id, version: version, build: build))
        #expect(!XiaomiEngineTrust.isAccountEdition(bundleID: "com.takeruf.anDrop", version: version, build: build))
        #expect(!XiaomiEngineTrust.isAccountEdition(bundleID: id, version: oldVersion, build: oldBuild))
        #expect(!XiaomiEngineTrust.isAccountEdition(bundleID: id, version: oldVersion, build: build))
        #expect(!XiaomiEngineTrust.isAccountEdition(bundleID: id, version: version, build: oldBuild))
        #expect(!XiaomiEngineTrust.isAccountEdition(bundleID: id, version: "1.4.0-xiaomi-beta.2", build: build))
        #expect(!XiaomiEngineTrust.isAccountEdition(bundleID: id, version: version, build: "14031"))
        #expect(!XiaomiEngineTrust.isAccountEdition(bundleID: id, version: nil, build: nil))
    }

    @Test func engineRequiresHardenedCodeAtSealedPathWithMatchingIdentity() {
        let path = "/synthetic/Test.app/Contents/Resources/Engine/anDropEngine"
        let hash = Data(repeating: 17, count: 20)
        let flags = SecCodeSignatureFlags.runtime
        let info: [String: Any] = [
            kSecCodeInfoTeamIdentifier as String: "TESTTEAM01",
            kSecCodeInfoMainExecutable as String: URL(fileURLWithPath: path),
            kSecCodeInfoUnique as String: hash,
            kSecCodeInfoFlags as String: flags.rawValue
        ]
        func accepted(_ value: [String: Any]) -> Bool {
            XiaomiEngineTrust.matches(value, team: "TESTTEAM01", path: path, hash: hash)
        }
        #expect(accepted(info))
        for (key, replacement): (String, Any) in [
            (kSecCodeInfoTeamIdentifier as String, "OTHERTEAM1"),
            (kSecCodeInfoFlags as String, UInt32(0)),
            (kSecCodeInfoFlags as String, flags.union(.adhoc).rawValue),
            (kSecCodeInfoFlags as String, flags.union(.linkerSigned).rawValue),
            (kSecCodeInfoMainExecutable as String, URL(fileURLWithPath: path + ".other")),
            (kSecCodeInfoUnique as String, Data(repeating: 18, count: 20))
        ] {
            var bad = info
            bad[key] = nil
            #expect(!accepted(bad))
            bad[key] = replacement
            #expect(!accepted(bad))
        }
    }

    @Test func missingScopeDeniesEveryOperationBeforeItemAccess() async throws {
        let fake = FakeSecurity()
        let granted = OSAllocatedUnfairLock(initialState: true)
        let store = XiaomiLinkKeychain(scope: {
            granted.withLock { $0 } ? FakeSecurity.scope() : nil
        }, security: fake.call)
        let record = try XiaomiLinkRecord(validating: Data(json.utf8))
        #expect(try await store.load() == nil)
        granted.withLock { $0 = false }
        await #expect(throws: XiaomiLinkKeychainError.denied) { try await store.load() }
        await #expect(throws: XiaomiLinkKeychainError.denied) { try await store.save(record) }
        await #expect(throws: XiaomiLinkKeychainError.denied) { try await store.remove() }
        #expect(fake.calls == [.copyMatching])
    }

    @Test func addOnlyUntilExplicitRemoval() async throws {
        let fake = FakeSecurity()
        let store = XiaomiLinkKeychain(scope: FakeSecurity.scope, security: fake.call)
        let old = try XiaomiLinkRecord(validating: Data(json.utf8))
        let new = try XiaomiLinkRecord(validating: Data(json.replacingOccurrences(of: ":42}", with: ":43}").utf8))
        #expect(try await store.load() == nil)
        try await store.save(old)
        await #expect(throws: XiaomiLinkKeychainError.duplicate) { try await store.save(new) }
        #expect(try await store.load()?.data == old.data)
        try await store.remove()
        #expect(try await store.load() == nil)
        await #expect(throws: XiaomiLinkKeychainError.missing) { try await store.remove() }
        try await store.save(new)
        #expect(try await store.load()?.data == new.data)
        #expect(fake.calls == [.copyMatching, .add, .add, .copyMatching, .delete, .copyMatching, .delete, .add, .copyMatching])
    }

    @Test func concurrentRegistrationHasOneWinner() async throws {
        let fake = FakeSecurity()
        let record = try XiaomiLinkRecord(validating: Data(json.utf8))
        @Sendable func register() async throws -> Bool {
            do {
                try await XiaomiLinkKeychain(scope: FakeSecurity.scope, security: fake.call).save(record)
                return true
            } catch XiaomiLinkKeychainError.duplicate {
                return false
            }
        }
        async let a = register()
        async let b = register()
        let winners = try await [a, b].filter { $0 }
        #expect(winners.count == 1)
        #expect(fake.calls == [.add, .add])
    }

    @Test(arguments: [
        (errSecInteractionNotAllowed, XiaomiLinkKeychainError.locked),
        (errSecInteractionRequired, .locked), (errSecAuthFailed, .denied),
        (errSecMissingEntitlement, .denied), (errSecUserCanceled, .denied),
        (errSecNotAvailable, .unavailable), (errSecDecode, .invalidRecord),
        (errSecParam, .unexpectedStatus(errSecParam)),
    ])
    func failuresNeverLookLikeAnEmptyKeychain(status: OSStatus, expected: XiaomiLinkKeychainError) async throws {
        let store = XiaomiLinkKeychain(scope: FakeSecurity.scope) { _, _ in (status, nil) }
        let record = try XiaomiLinkRecord(validating: Data(json.utf8))
        await #expect(throws: expected) { try await store.load() }
        await #expect(throws: expected) { try await store.save(record) }
        await #expect(throws: expected) { try await store.remove() }
    }

    @Test func invalidStoredBytesNeverTriggerRepairOrDeletion() async {
        for payload in [nil, Data("{}".utf8), Data(repeating: 32, count: 16_385)] {
            let store = XiaomiLinkKeychain(scope: FakeSecurity.scope) { operation, _ in
                #expect(operation == .copyMatching)
                return (errSecSuccess, payload)
            }
            await #expect(throws: XiaomiLinkKeychainError.invalidRecord) { try await store.load() }
        }
    }
}

private nonisolated final class FakeSecurity: Sendable {
    // The App ID prefix is intentionally distinct from the signing team.
    static let appID = "TESTPREFIX.com.takeruf.anDrop.beta"
    static var signing: [String: Any] {
        [kSecCodeInfoIdentifier as String: "com.takeruf.anDrop.beta",
         kSecCodeInfoTeamIdentifier as String: "TESTTEAM01",
         kSecCodeInfoFlags as String: NSNumber(value: 0)]
    }
    static var grants: [String: Any] {
        ["com.apple.application-identifier": appID, "com.apple.developer.team-identifier": "TESTTEAM01"]
    }
    static func scope() -> XiaomiLinkKeychainScope? {
        XiaomiLinkKeychainScope(bundleID: "com.takeruf.anDrop.beta", signingInfo: signing, entitlements: grants)
    }

    typealias Operation = XiaomiLinkKeychain.Operation
    private struct State: Sendable {
        var data: Data?
        var calls: [Operation] = []
    }
    private let state = OSAllocatedUnfairLock(initialState: State())
    var calls: [Operation] { state.withLock { $0.calls } }

    func call(_ operation: Operation, _ query: [String: Any]) -> (OSStatus, Data?) {
        let value = query[kSecValueData as String] as? Data
        var expected: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrAccessGroup as String: Self.appID,
            kSecAttrService as String: "com.takeruf.anDrop.beta.xiaomi-link",
            kSecAttrAccount as String: "linked-device",
            kSecUseDataProtectionKeychain as String: true,
            kSecAttrSynchronizable as String: false,
            kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
        ]
        switch operation {
        case .copyMatching:
            expected[kSecMatchLimit as String] = kSecMatchLimitOne
            expected[kSecReturnData as String] = true
        case .add:
            #expect(value != nil)
            expected[kSecValueData as String] = value
        case .delete: break
        }
        let matches = NSDictionary(dictionary: query).isEqual(to: expected)
        #expect(matches)
        return state.withLock { state in
            state.calls.append(operation)
            switch operation {
            case .copyMatching:
                return (state.data == nil ? errSecItemNotFound : errSecSuccess, state.data)
            case .add:
                guard state.data == nil else { return (errSecDuplicateItem, nil) }
                state.data = value
            case .delete:
                guard state.data != nil else { return (errSecItemNotFound, nil) }
                state.data = nil
            }
            return (errSecSuccess, nil)
        }
    }
}
#endif
