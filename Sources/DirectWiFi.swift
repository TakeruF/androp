// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

#if VENDOR_BETA || SWIFT_PACKAGE
import Foundation
import Darwin

/// One user-approved switch. The receiver must finish all I/O before returning,
/// bind to the supplied interface and independently validate the phone's route.
enum DirectWiFi {
    enum Failure: String, Error {
        case invalidGroup = "invalid_group"
        case busy
        case notApproved = "not_approved"
        case locationDenied = "location_denied"
        case returnUnavailable = "return_unavailable"
        case targetUnavailable = "target_unavailable"
        case joinFailed = "join_failed"
        case restoreFailed = "restore_failed"
    }

    nonisolated struct Link: Sendable, Equatable {
        let interface: String
        let ssid: Data?
        let bssid: String?
        let address: String?

        var privateLAN: Bool {
            var raw = in_addr()
            guard let address, inet_pton(AF_INET, address, &raw) == 1 else { return false }
            let value = UInt32(bigEndian: raw.s_addr)
            return value >> 24 == 10 || value >> 20 == 0xac1 || value >> 16 == 0xc0a8
        }
    }

    nonisolated struct Switch: Sendable {
        let original: Link
        let target: Data
        let bssid: String
        let associated: Bool
    }

    // Keep the reservation through every suspension, including restoration.
    @MainActor private static var active = false

    @MainActor static func run(ssid: String, psk: String, approved: Bool,
                               radio: some DirectWiFiRadio,
                               authorize: @MainActor () async throws -> Bool,
                               operation: @MainActor (String) async throws -> Void) async throws {
        guard approved else { throw Failure.notApproved }
        guard !active else { throw Failure.busy }
        guard ssid.hasPrefix("DIRECT-"), ssid.count >= 9, ssid.utf8.count <= 32,
              ssid.rangeOfCharacter(from: .controlCharacters) == nil,
              (8...63).contains(psk.utf8.count), psk.utf8.allSatisfy({ (32...126).contains($0) })
        else { throw Failure.invalidGroup }
        active = true
        defer { active = false }
        try Task.checkCancellation()
        guard try await authorize() else { throw Failure.locationDenied }
        try Task.checkCancellation()
        guard await radio.restorationAvailable() else { throw Failure.returnUnavailable }
        let change = try await radio.begin(target: Data(ssid.utf8), psk: psk)
        var failure: (any Error)?
        do {
            try Task.checkCancellation()
            guard change.associated, try await radio.ready(change) else { throw Failure.joinFailed }
            try Task.checkCancellation()
            try await operation(change.original.interface)
        } catch { failure = error }

        // An association error may still leave the Mac disconnected. Always
        // await cleanup in a fresh task so cancellation cannot skip its waits.
        let cleanup = Task { await radio.restore(change) }
        guard await cleanup.value else { throw Failure.restoreFailed }
        if let failure { throw failure }
        try Task.checkCancellation()
    }
}

/// CoreWLAN scan and association are synchronous. Keep them off MainActor and
/// confine the non-Sendable CWNetwork to the same actor that found it.
nonisolated protocol DirectWiFiRadio: Actor {
    associatedtype Network
    func restorationAvailable() async -> Bool
    func link() -> DirectWiFi.Link?
    func saved() -> [Data]?
    func scan(_ target: Data) throws -> [(network: Network, ssid: Data?, bssid: String?, secure: Bool)]
    func associate(_ network: Network, psk: String) throws
    func rejoin(interface: String, original: String) async
    func pause() async throws
}

private extension DirectWiFiRadio {
    typealias Failure = DirectWiFi.Failure

    func begin(target: Data, psk: String) throws -> DirectWiFi.Switch {
        try Task.checkCancellation()
        guard let before = link(), before.privateLAN,
              before.interface.wholeMatch(of: /en[0-9]+/) != nil,
              let original = before.ssid, (1...32).contains(original.count),
              let name = String(data: original, encoding: .utf8), !name.hasPrefix("-"),
              !name.hasPrefix("DIRECT-"), name.rangeOfCharacter(from: .controlCharacters) == nil,
              let profiles = saved(), profiles.contains(original) else { throw Failure.returnUnavailable }
        guard !profiles.contains(target) else { throw Failure.targetUnavailable }
        guard let matches = try? scan(target), matches.count == 1, let match = matches.first,
              match.secure, match.ssid == target, let bssid = match.bssid, !bssid.isEmpty,
              bssid != "02:00:00:00:00:00", bssid != "00:00:00:00:00:00"
        else { throw Failure.targetUnavailable }
        guard link() == before, let current = saved(), current.contains(original),
              !current.contains(target) else { throw Failure.returnUnavailable }
        try Task.checkCancellation()
        let associated = (try? associate(match.network, psk: psk)) != nil
        return DirectWiFi.Switch(original: before, target: target, bssid: bssid, associated: associated)
    }

    func ready(_ change: DirectWiFi.Switch) async throws -> Bool {
        for _ in 0..<48 {
            try Task.checkCancellation()
            guard let now = link(), now.interface == change.original.interface else { return false }
            if now.ssid == change.target {
                guard now.bssid == change.bssid else { return false }
                if now.privateLAN && now.address != change.original.address { return true }
            } else if let ssid = now.ssid, ssid != change.original.ssid { return false }
            try await pause()
        }
        return false
    }

    func restore(_ change: DirectWiFi.Switch) async -> Bool {
        let before = change.original
        guard let original = before.ssid, let name = String(data: original, encoding: .utf8) else { return false }
        var requested = false
        var confirmed = false
        for _ in 0..<48 {
            guard let now = link(), now.interface == before.interface else { return false }
            if now.ssid == original {
                // Avoid treating a stale pre-association snapshot as a return.
                if confirmed && now.address == before.address { return true }
                confirmed = now.address == before.address
            } else {
                confirmed = false
                // Respect a different network chosen by the user or the OS.
                guard (now.ssid == change.target && now.bssid == change.bssid)
                        || (now.ssid == nil && now.bssid == nil) else { return false }
                if !requested {
                    guard saved()?.contains(original) == true, link() == now else { return false }
                    requested = true
                    await rejoin(interface: before.interface, original: name)
                    continue
                }
            }
            try? await pause()
        }
        return false
    }
}
#endif

#if VENDOR_BETA
import CoreLocation
import CoreWLAN
import SystemConfiguration

extension DirectWiFi {
    @MainActor static func withTemporaryGroup(ssid: String, psk: String, approved: Bool,
                                             operation: @MainActor (String) async throws -> Void) async throws {
        try await run(ssid: ssid, psk: psk, approved: approved, radio: SystemWiFi(),
                      authorize: authorizeSSID, operation: operation)
    }

    @MainActor private static func authorizeSSID() async throws -> Bool {
        let manager = CLLocationManager()
        if manager.authorizationStatus == .notDetermined { manager.requestWhenInUseAuthorization() }
        for _ in 0..<120 {
            switch manager.authorizationStatus {
            case .authorizedAlways, .authorizedWhenInUse: return true
            case .notDetermined: try await Task.sleep(for: .milliseconds(250))
            default: return false
            }
        }
        return false
    }
}

private actor SystemWiFi: DirectWiFiRadio {
    private var selected: String?

    private var wifi: CWInterface? {
        let client = CWWiFiClient.shared()
        guard let names = client.interfaceNames(), names.count == 1, let name = names.first,
              selected == nil || selected == name,
              let interface = client.interface(), interface.interfaceName == name,
              interface.powerOn(), interface.serviceActive() else { return nil }
        selected = name
        return interface
    }

    func link() -> DirectWiFi.Link? {
        guard let wifi, let name = wifi.interfaceName else { return nil }
        let ssid = wifi.ssidData()
        // An active but redacted network must never be treated as disconnected.
        guard ssid != nil || (wifi.interfaceMode() == .none && wifi.wlanChannel() == nil &&
                              wifi.security() == .unknown) else { return nil }
        let key = "State:/Network/Interface/\(name)/IPv4" as CFString
        let state = SCDynamicStoreCopyValue(nil, key) as? [String: Any]
        let addresses = state?["Addresses"] as? [String]
        return .init(interface: name, ssid: ssid, bssid: wifi.bssid(),
                     address: addresses?.count == 1 ? addresses?.first : nil)
    }

    func saved() -> [Data]? {
        guard let configuration = wifi?.configuration(), !configuration.requireAdministratorForAssociation,
              let profiles = configuration.networkProfiles.array as? [CWNetworkProfile] else { return nil }
        let names = profiles.compactMap(\.ssidData)
        return names.count == profiles.count ? names : nil
    }

    func scan(_ target: Data) throws -> [(network: CWNetwork, ssid: Data?, bssid: String?, secure: Bool)] {
        guard let wifi else { return [] }
        return try wifi.scanForNetworks(withSSID: target).map {
            ($0, $0.ssidData, $0.bssid, !$0.supportsSecurity(.none) &&
                ($0.supportsSecurity(.wpa2Personal) || $0.supportsSecurity(.wpa3Personal) ||
                 $0.supportsSecurity(.wpa3Transition)))
        }
    }

    func associate(_ network: CWNetwork, psk: String) throws {
        guard let wifi else { throw DirectWiFi.Failure.joinFailed }
        try wifi.associate(to: network, password: psk)
    }

    func restorationAvailable() async -> Bool {
        // Fail before association if the sandbox prohibits launching the tool.
        await networkSetup(["-version"], requireCleanStart: true)
    }

    func rejoin(interface: String, original: String) async {
        // Let the system reuse its saved credentials. Never ask for the
        // original key or pass the temporary passphrase to a child process.
        _ = await networkSetup(["-setairportnetwork", interface, original])
    }

    private func networkSetup(_ arguments: [String], requireCleanStart: Bool = false) async -> Bool {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/sbin/networksetup")
        process.arguments = arguments
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = FileHandle.nullDevice
        // Some restricted environments return 0 for -version even after an
        // authorization error. Fail closed before leaving the current network.
        let errors = Pipe()
        if requireCleanStart { process.standardError = errors }
        else { process.standardError = FileHandle.nullDevice }
        do { try process.run() } catch { return false }
        for _ in 0..<48 {
            if !process.isRunning {
                return process.terminationStatus == 0 &&
                    (!requireCleanStart || errors.fileHandleForReading.readDataToEndOfFile().isEmpty)
            }
            do { try await pause() } catch { break }
        }
        if process.isRunning { process.terminate() }
        return false
    }

    func pause() async throws { try await Task.sleep(for: .milliseconds(250)) }
}
#endif
