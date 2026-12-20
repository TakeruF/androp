// SPDX-License-Identifier: GPL-3.0-only
#if XIAOMI_BETA && XIAOMI_ACCOUNT_BETA
import Foundation
import LocalAuthentication
import Security

nonisolated enum XiaomiLinkKeychainError: Error, Equatable {
    case invalidRecord, missing, duplicate, locked, denied, unavailable
    case unexpectedStatus(OSStatus)
}

nonisolated struct XiaomiLinkRecord: Sendable {
    let data: Data
    let expiresAt: Date

    private struct Fields: Decodable {
        let version: Int
        let userID: String
        let deviceID: String
        let deviceType: Int
        let privateKey: String
        let issuer: String
        let certificate: String
        let expiresAt: Int
    }

    init(validating data: Data) throws {
        guard data.count <= 16_384, Self.hasStrictShape(data),
              let fields = try? JSONDecoder().decode(Fields.self, from: data),
              fields.version == 1, fields.deviceType == 21,
              fields.expiresAt > 0,
              fields.userID.wholeMatch(of: /[1-9][0-9]{0,31}/) != nil,
              fields.deviceID.wholeMatch(of: /androp-beta-[0-9a-f]{32}/) != nil,
              fields.privateKey.utf8.count <= 512,
              Self.isPEM(fields.privateKey, label: "PRIVATE KEY"),
              Self.isPEM(fields.issuer, label: "CERTIFICATE"),
              Self.isPEM(fields.certificate, label: "CERTIFICATE")
        else { throw XiaomiLinkKeychainError.invalidRecord }

        self.data = data
        expiresAt = Date(timeIntervalSince1970: TimeInterval(fields.expiresAt))
    }

    // JSONDecoder coalesces duplicate keys and can decode 1.0 or 1e0 as Int.
    // Seven separators plus eight required scalar fields leave no room for
    // duplicates (including escaped names), extras or a trailing comma.
    private static func hasStrictShape(_ data: Data) -> Bool {
        var quoted = false
        var commas = 0
        var bytes = data.makeIterator()
        while let byte = bytes.next() {
            // Every permitted field is ASCII. Reject BOM, UTF-16/32 and raw line breaks.
            let character = Unicode.Scalar(byte)
            guard (" "..."~").contains(character) || character == "\t" else { return false }
            if character == "\"" {
                quoted.toggle()
            } else if quoted && character == "\\" {
                guard let escape = bytes.next() else { return false }
                // Swift compares canonically equivalent strings as equal. Keep
                // escaped non-ASCII aliases out of field names and PEM labels.
                if escape == UInt8(ascii: "u") {
                    guard bytes.next() == UInt8(ascii: "0"), bytes.next() == UInt8(ascii: "0"),
                          let high = bytes.next(), ("0"..."7").contains(Unicode.Scalar(high))
                    else { return false }
                }
            } else if !quoted {
                switch character {
                case ",": commas += 1
                case "\t", " ", "-", "0"..."9", ":", "{", "}": break
                default: return false
                }
            }
        }
        return !quoted && commas == 7
    }

    // The dedicated helper verifies the certificates, key and effective expiry.
    private static func isPEM(_ value: String, label: String) -> Bool {
        // The helper compares PEM to its canonical serialization, including the final LF.
        guard value.last == "\n", !value.utf8.contains(13) else { return false }
        let lines = value.dropLast().split(separator: "\n", omittingEmptySubsequences: false)
        guard lines.count >= 3, lines.first == "-----BEGIN \(label)-----",
              lines.last == "-----END \(label)-----" else { return false }
        let body = lines.dropFirst().dropLast()
        guard let last = body.last, (1...64).contains(last.utf8.count),
              body.dropLast().allSatisfy({ $0.utf8.count == 64 }) else { return false }
        let encoded = body.joined()
        return Data(base64Encoded: encoded)?.base64EncodedString() == encoded
    }
}

nonisolated struct XiaomiLinkKeychainScope: Sendable {
    static let bundleID = "com.takeruf.anDrop.beta"
    private static let appIDKey = "com.apple.application-identifier"
    private static let teamKey = "com.apple.developer.team-identifier"
    private static let groupsKey = "keychain-access-groups"
    private static let appGroupsKey = "com.apple.security.application-groups"

    let accessGroup: String
    let team: String

    // A legacy App ID prefix can differ from the signing team. Use the exact
    // App ID granted to the running task, never a group inferred from the team.
    init?(bundleID: String?, signingInfo: [String: Any], entitlements: [String: Any]) {
        guard bundleID == Self.bundleID,
              signingInfo[kSecCodeInfoIdentifier as String] as? String == Self.bundleID,
              let flags = signingInfo[kSecCodeInfoFlags as String] as? UInt32,
              SecCodeSignatureFlags(rawValue: flags).isDisjoint(with: [.adhoc, .linkerSigned]),
              let team = signingInfo[kSecCodeInfoTeamIdentifier as String] as? String,
              team.utf8.count == 10, team.wholeMatch(of: /[A-Z0-9]{10}/) != nil,
              let grantedTeam = entitlements[Self.teamKey] as? String,
              grantedTeam.utf8.elementsEqual(team.utf8),
              let appID = entitlements[Self.appIDKey] as? String,
              appID.utf8.count == 11 + Self.bundleID.utf8.count,
              appID.prefix(10).wholeMatch(of: /[A-Z0-9]{10}/) != nil,
              appID.dropFirst(10) == ".\(Self.bundleID)"
        else { return nil }

        if let alias = entitlements["application-identifier"] {
            guard let alias = alias as? String, alias.utf8.elementsEqual(appID.utf8) else { return nil }
        }
        if let groups = entitlements[Self.groupsKey] {
            guard let groups = groups as? [String], groups.count == 1,
                  groups[0].utf8.elementsEqual(appID.utf8) else { return nil }
        }
        if let groups = entitlements[Self.appGroupsKey] {
            guard groups as? [String] == [] else { return nil }
        }
        accessGroup = appID
        self.team = team
    }

    static func current() -> Self? { current(checkResources: false) }

    fileprivate static func current(checkResources: Bool) -> Self? {
        var code: SecCode?
        var staticCode: SecStaticCode?
        var info: CFDictionary?
        let keys = [appIDKey, "application-identifier", teamKey, groupsKey, appGroupsKey]
        let signingFlags = SecCSFlags(rawValue: kSecCSSigningInformation)
        guard SecCodeCopySelf([], &code) == errSecSuccess, let code,
              SecCodeCheckValidity(code, .noNetworkAccess, nil) == errSecSuccess,
              SecCodeCopyStaticCode(code, [], &staticCode) == errSecSuccess, let staticCode,
              SecCodeCopySigningInformation(staticCode, signingFlags, &info) == errSecSuccess,
              let signingInfo = info as? [String: Any],
              let task = SecTaskCreateFromSelf(nil),
              let entitlements = SecTaskCopyValuesForEntitlements(task, keys as CFArray, nil) as? [String: Any],
              let scope = Self(bundleID: Bundle.main.bundleIdentifier, signingInfo: signingInfo, entitlements: entitlements),
              XiaomiEngineTrust.hardened(signingInfo),
              let requirement = scope.requirement(host: true),
              SecCodeCheckValidity(code, .noNetworkAccess, requirement) == errSecSuccess,
              !checkResources || SecStaticCodeCheckValidity(staticCode, XiaomiEngineTrust.strict, requirement) == errSecSuccess
        else { return nil }
        return scope
    }

    func developerIDRequirement(host: Bool) -> String {
        // The only variable is the validated ten-character team above.
        "anchor apple generic and certificate 1[field.1.2.840.113635.100.6.2.6] exists " +
        "and certificate leaf[field.1.2.840.113635.100.6.1.13] exists " +
        "and certificate leaf[subject.OU] = \"\(team)\"" +
        (host ? " and identifier \"\(Self.bundleID)\"" : "")
    }

    fileprivate func requirement(host: Bool) -> SecRequirement? {
        var result: SecRequirement?
        guard SecRequirementCreateWithString(developerIDRequirement(host: host) as CFString, [], &result) == errSecSuccess
        else { return nil }
        return result
    }
}

// Both the one-shot registration helper and the normal engine must be the exact
// executable sealed into this running app. A path or a team alone is insufficient.
nonisolated struct XiaomiEngineTrust: Sendable {
    private let scope: XiaomiLinkKeychainScope
    private let path: String
    private let hash: Data

    fileprivate static let strict = SecCSFlags(rawValue: kSecCSStrictValidate | kSecCSCheckAllArchitectures)
        .union(.noNetworkAccess)

    static func isAccountEdition(bundleID: String?, version: String?, build: String?) -> Bool {
        bundleID == XiaomiLinkKeychainScope.bundleID &&
        version == "1.4.0-xiaomi-account-beta.4" && build == "14035"
    }

    static var bundledURL: URL? {
        let bundle = Bundle.main
        guard isAccountEdition(bundleID: bundle.bundleIdentifier,
                               version: bundle.object(forInfoDictionaryKey: "anDropDisplayVersion") as? String,
                               build: bundle.object(forInfoDictionaryKey: "CFBundleVersion") as? String),
              let executable = bundle.resourceURL?.appendingPathComponent("Engine/anDropEngine") else { return nil }
        let expected = bundle.bundleURL.resolvingSymlinksInPath()
            .appendingPathComponent("Contents/Resources/Engine/anDropEngine")
        guard executable.resolvingSymlinksInPath().path.utf8.elementsEqual(expected.path.utf8) else { return nil }
        return executable
    }

    fileprivate static func hardened(_ info: [String: Any]) -> Bool {
        guard let raw = info[kSecCodeInfoFlags as String] as? UInt32 else { return false }
        let flags = SecCodeSignatureFlags(rawValue: raw)
        return flags.contains(.runtime) && flags.isDisjoint(with: [.adhoc, .linkerSigned])
    }

    static func matches(_ info: [String: Any], team: String, path: String, hash: Data) -> Bool {
        guard hardened(info), info[kSecCodeInfoTeamIdentifier as String] as? String == team,
              let url = info[kSecCodeInfoMainExecutable as String] as? URL, url.isFileURL,
              url.path.utf8.elementsEqual(path.utf8), !hash.isEmpty,
              info[kSecCodeInfoUnique as String] as? Data == hash else { return false }
        return true
    }

    // Check the resource seal off the UI thread, before starting the one-shot
    // helper's short input deadline. Pin that exact binary for the live check.
    @concurrent static func sealedEngine(at executable: URL) async -> Self? {
        var disk: SecStaticCode?
        var diskInfo: CFDictionary?
        let flags = SecCSFlags(rawValue: kSecCSSigningInformation)
        guard !Task.isCancelled, let url = bundledURL, executable == url,
              let scope = XiaomiLinkKeychainScope.current(),
              let requirement = scope.requirement(host: false),
              SecStaticCodeCreateWithPath(url as CFURL, [], &disk) == errSecSuccess, let disk,
              SecStaticCodeCheckValidity(disk, strict, requirement) == errSecSuccess,
              SecCodeCopySigningInformation(disk, flags, &diskInfo) == errSecSuccess,
              let info = diskInfo as? [String: Any], let hash = info[kSecCodeInfoUnique as String] as? Data,
              let host = XiaomiLinkKeychainScope.current(checkResources: true),
              host.team == scope.team, host.accessGroup == scope.accessGroup, bundledURL == url else { return nil }
        let path = url.resolvingSymlinksInPath().path
        guard matches(info, team: scope.team, path: path, hash: hash) else { return nil }
        return Self(scope: scope, path: path, hash: hash)
    }

    @concurrent func accepts(pid: pid_t) async -> Bool {
        var guest: SecCode?, running: SecStaticCode?
        var guestInfo: CFDictionary?
        let attributes = [kSecGuestAttributePid as String: NSNumber(value: pid)]
        let flags = SecCSFlags(rawValue: kSecCSSigningInformation)
        guard pid > 0, !Task.isCancelled, let requirement = scope.requirement(host: false),
              SecCodeCopyGuestWithAttributes(nil, attributes as CFDictionary, [], &guest) == errSecSuccess, let guest,
              SecCodeCheckValidity(guest, .noNetworkAccess, requirement) == errSecSuccess,
              SecCodeCopyStaticCode(guest, [], &running) == errSecSuccess, let running,
              SecCodeCopySigningInformation(running, flags, &guestInfo) == errSecSuccess,
              let info = guestInfo as? [String: Any] else { return false }
        return Self.matches(info, team: scope.team, path: path, hash: hash)
    }
}

actor XiaomiLinkKeychain {
    enum Operation: Sendable { case copyMatching, add, delete }
    typealias SecurityCall = @Sendable (Operation, [String: Any]) -> (OSStatus, Data?)

    private let scope: @Sendable () -> XiaomiLinkKeychainScope?
    private let security: SecurityCall

    init() {
        scope = XiaomiLinkKeychainScope.current
        security = Self.callSecurity
    }

    init(scope: @escaping @Sendable () -> XiaomiLinkKeychainScope?, security: @escaping SecurityCall) {
        self.scope = scope
        self.security = security
    }

    private func item() throws -> [String: Any] {
        // Without a verified private group even a not-found result is ambiguous.
        guard let scope = scope() else { throw XiaomiLinkKeychainError.denied }
        return [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrAccessGroup as String: scope.accessGroup,
            kSecAttrService as String: "com.takeruf.anDrop.beta.xiaomi-link",
            kSecAttrAccount as String: "linked-device",
            kSecUseDataProtectionKeychain as String: true,
            kSecAttrSynchronizable as String: false,
            kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
        ]
    }

    func load() throws -> XiaomiLinkRecord? {
        var query = try item()
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        let (status, data) = security(.copyMatching, query)
        if status == errSecItemNotFound { return nil }
        try check(status)
        guard let data else { throw XiaomiLinkKeychainError.invalidRecord }
        return try XiaomiLinkRecord(validating: data)
    }

    func save(_ record: XiaomiLinkRecord) throws {
        var attributes = try item()
        attributes[kSecValueData as String] = record.data
        // Add is atomic across processes. Even an expired link requires explicit unlink.
        try check(security(.add, attributes).0)
    }

    func remove() throws {
        try check(security(.delete, item()).0)
    }

    private func check(_ status: OSStatus) throws {
        switch status {
        case errSecSuccess: return
        case errSecItemNotFound: throw XiaomiLinkKeychainError.missing
        case errSecDuplicateItem: throw XiaomiLinkKeychainError.duplicate
        case errSecInteractionNotAllowed, errSecInteractionRequired: throw XiaomiLinkKeychainError.locked
        case errSecAuthFailed, errSecUserCanceled, errSecMissingEntitlement, errSecNoAccessForItem,
             errSecRestrictedAPI, errSecReadOnly: throw XiaomiLinkKeychainError.denied
        case errSecNotAvailable, errSecDataNotAvailable: throw XiaomiLinkKeychainError.unavailable
        case errSecDecode: throw XiaomiLinkKeychainError.invalidRecord
        default: throw XiaomiLinkKeychainError.unexpectedStatus(status)
        }
    }

    private static func callSecurity(_ operation: Operation, _ attributes: [String: Any]) -> (OSStatus, Data?) {
        let context = LAContext()
        context.interactionNotAllowed = true
        var query = attributes
        query[kSecUseAuthenticationContext as String] = context
        switch operation {
        case .copyMatching:
            var result: CFTypeRef?
            let status = SecItemCopyMatching(query as CFDictionary, &result)
            return (status, result as? Data)
        case .add:
            return (SecItemAdd(query as CFDictionary, nil), nil)
        case .delete:
            return (SecItemDelete(query as CFDictionary), nil)
        }
    }
}
#endif
