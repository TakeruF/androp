// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import Foundation
import CryptoKit

struct Peer: Identifiable, Equatable {
    enum Kind: String, Codable { case phone, tablet, computer, unknown }
    struct Lyra: Equatable {
        enum Medium: String { case medium128 = "128", medium256 = "256" }
        let group: String
        let medium: Medium
        let rank: Int?
    }
    enum PickerIdentity: Hashable {
        case endpoint(String)
        case lyra(group: String, kind: Kind, name: String)
    }
    let id: String
    let name: String
    var brand = ""
    var kind: Kind = .unknown
    var lyra: Lyra?

    var pickerIdentity: PickerIdentity {
        guard let lyra else { return .endpoint(id) }
        return .lyra(group: lyra.group, kind: kind, name: name)
    }

    func pickerRoutes(in peers: [Peer]) -> [Peer] {
        guard lyra != nil else { return [self] }
        return [self] + peers.filter { $0.id != id && $0.pickerIdentity == pickerIdentity }
            .sorted { $0.id < $1.id }
    }

    static func pickerCandidates(_ peers: [Peer], excluding selected: [Peer] = []) -> [Peer] {
        let selectedIDs = Set(selected.map(\.id))
        let selectedRows = Set(selected.map(\.pickerIdentity))
        var candidates: [PickerIdentity: Peer] = [:]
        for peer in peers where !selectedIDs.contains(peer.id) && !selectedRows.contains(peer.pickerIdentity) {
            if let previous = candidates[peer.pickerIdentity] {
                let rank = peer.lyra?.rank
                let previousRank = previous.lyra?.rank
                if rank == previousRank {
                    guard peer.id < previous.id else { continue }
                } else {
                    guard let rank, previousRank.map({ rank < $0 }) ?? true else { continue }
                }
            }
            candidates[peer.pickerIdentity] = peer
        }
        return Array(candidates.values)
    }

    // Hash the advertised device identity (or Bluetooth endpoint fallback), never the account/display name.
    var aliasKey: String {
        SHA256.hash(data: Data(id.uppercased().utf8)).map { String(format: "%02x", $0) }.joined()
    }
    var symbol: String {
        switch kind {
        case .phone: "smartphone"
        case .tablet: "ipad.landscape"
        case .computer: "desktopcomputer"
        case .unknown: "rectangle.on.rectangle"
        }
    }
    func deviceLabel(chinese: Bool) -> String {
        let type: String
        switch kind {
        case .phone: type = chinese ? "手机" : "Phone"
        case .tablet: type = chinese ? "平板" : "Tablet"
        case .computer: type = chinese ? "电脑" : "Computer"
        case .unknown: type = ""
        }
        return [brand, type].filter { !$0.isEmpty }.joined(separator: " ")
    }
    // Older transfer history saved anDrop's generated type suffix with the name.
    // Localize that exact suffix using metadata, while keeping user names/aliases.
    func localizedName(chinese: Bool) -> String {
        guard kind != .unknown else { return name }
        for label in [deviceLabel(chinese: false), deviceLabel(chinese: true)] {
            let suffix = " · " + label
            if !label.isEmpty, name.hasSuffix(suffix) {
                return String(name.dropLast(suffix.count)) + " · " + deviceLabel(chinese: chinese)
            }
        }
        return name
    }
    func title(aliases: [String: String], chinese: Bool) -> String {
        if let alias = aliases[aliasKey], !alias.isEmpty { return alias }
        let label = deviceLabel(chinese: chinese)
        return name.isEmpty ? label : localizedName(chinese: chinese)
    }
    func subtitle(aliases: [String: String], chinese: Bool) -> String {
        details(excluding: title(aliases: aliases, chinese: chinese), chinese: chinese)
    }
    // Device type and discovered name, minus whatever is already shown as the title.
    func details(excluding title: String, chinese: Bool) -> String {
        [deviceLabel(chinese: chinese), localizedName(chinese: chinese)].reduce(into: [String]()) { result, value in
            if !value.isEmpty, value != title, !result.contains(value) { result.append(value) }
        }.joined(separator: " · ")
    }
    func isAmbiguous(among peers: [Peer], aliases: [String: String], chinese: Bool) -> Bool {
        peers.contains { other in
            other.id != id && other.title(aliases: aliases, chinese: chinese) == title(aliases: aliases, chinese: chinese)
                && other.deviceLabel(chinese: chinese) == deviceLabel(chinese: chinese)
        }
    }
    func distinguishingCode(among peers: [Peer]) -> String {
        let key = aliasKey
        var count = 6
        while count < key.count && peers.contains(where: { $0.id != id && $0.aliasKey.prefix(count) == key.prefix(count) }) { count += 2 }
        return String(key.prefix(count)).uppercased()
    }
    static func normalizedAlias(_ text: String) -> String? {
        let result = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard result.count <= 40, !result.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) else { return nil }
        return result
    }
}

extension Peer {
    init?(advertisement: [String: String]) {
        guard let id = advertisement["id"], !id.hasPrefix("vivo:"), !id.hasPrefix("mi-account:"), let name = advertisement["name"] else { return nil }
        if id.hasPrefix("union:") {
            guard id.utf8.count == 38, id.utf8.dropFirst(6).allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }),
                  ["HONOR", "vivo", "iQOO", "JOVI"].contains(advertisement["brand"] ?? "") else { return nil }
        }
        self.init(id: id, name: name, brand: advertisement["brand"] ?? "",
                  kind: Kind(rawValue: advertisement["kind"] ?? "") ?? .unknown)
        if id.hasPrefix("lyra:"), brand == "Xiaomi", kind == .phone || kind == .tablet,
           let group = advertisement["lyra_group"], !group.isEmpty,
           let value = advertisement["lyra_medium"], let medium = Lyra.Medium(rawValue: value) {
            let rank: Int? = Int(advertisement["lyra_rank"] ?? "").flatMap { $0 >= 0 ? $0 : nil }
            lyra = Lyra(group: group, medium: medium, rank: rank)
        }
    }
}

// A device the user keeps out of the recipient list on this Mac.
// Stored under the hashed identity with display metadata only, never the raw ID,
// so the list can be shown and restored while the device is offline.
struct HiddenDevice: Codable, Identifiable, Equatable {
    let id: String
    var name = ""
    var brand = ""
    var kind: Peer.Kind = .unknown
    var matchingAliasKeys: [String]?

    init(peer: Peer, matching peers: [Peer] = []) {
        id = peer.aliasKey; name = peer.name; brand = peer.brand; kind = peer.kind
        let keys = peer.pickerRoutes(in: peers).dropFirst().map(\.aliasKey)
        matchingAliasKeys = keys.isEmpty ? nil : keys
    }
    // Metadata for the avatar and the labels; carries no identity.
    var displayPeer: Peer { Peer(id: "", name: name, brand: brand, kind: kind) }
    func title(aliases: [String: String], chinese: Bool) -> String {
        if let alias = aliases[id], !alias.isEmpty { return alias }
        return displayPeer.title(aliases: [:], chinese: chinese)
    }
    func subtitle(aliases: [String: String], chinese: Bool) -> String {
        displayPeer.details(excluding: title(aliases: aliases, chinese: chinese), chinese: chinese)
    }
    func isAmbiguous(among devices: [HiddenDevice], aliases: [String: String], chinese: Bool) -> Bool {
        devices.contains { other in
            other.id != id && other.title(aliases: aliases, chinese: chinese) == title(aliases: aliases, chinese: chinese)
        }
    }
    func distinguishingCode(among devices: [HiddenDevice]) -> String {
        var count = 6
        while count < id.count && devices.contains(where: { $0.id != id && $0.id.prefix(count) == id.prefix(count) }) { count += 2 }
        return String(id.prefix(count)).uppercased()
    }
}

// Hiding is always an explicit choice: discovering a device again never clears a record.
struct HiddenDevices: Codable, Equatable {
    private(set) var devices: [HiddenDevice]

    init(devices: [HiddenDevice] = []) { self.devices = devices }
    func contains(_ peer: Peer) -> Bool {
        let key = peer.aliasKey
        return devices.contains { $0.id == key || $0.matchingAliasKeys?.contains(key) == true }
    }
    func visible(_ peers: [Peer]) -> [Peer] {
        guard !devices.isEmpty else { return peers }
        let hiddenRows = Set(peers.filter(contains).map(\.pickerIdentity))
        return peers.filter { !hiddenRows.contains($0.pickerIdentity) }
    }
    mutating func hide(_ peer: Peer, matching peers: [Peer] = []) {
        guard !contains(peer) else { return }
        devices.insert(HiddenDevice(peer: peer, matching: peers), at: 0)
    }
    mutating func show(_ device: HiddenDevice) { devices.removeAll { $0.id == device.id } }
}

// These are single-use picker handles. They must never be used for persistent
// trust, aliases or a silent retry against a newly discovered device.
extension Peer {
    var isUnion: Bool { id.hasPrefix("union:") }
    var isTemporary: Bool { isUnion || isVivoSuite }
    var isVivoSuite: Bool { id.hasPrefix("vivo:") }

    static func privateIPv4(_ address: String) -> Bool {
        guard address.utf8.count <= 15 else { return false }
        let parts = address.split(separator: ".", omittingEmptySubsequences: false).compactMap { UInt8($0) }
        guard parts.count == 4, parts.map(String.init).joined(separator: ".") == address else { return false }
        return parts[0] == 10 || (parts[0] == 172 && (16...31).contains(parts[1])) ||
            (parts[0] == 192 && parts[1] == 168)
    }

    // A bad label must not hide other devices. Keep joined emoji intact and
    // apply the byte limit at a character boundary, never to the picker handle.
    private static func vivoDisplayName(_ raw: String?) -> String {
        var text = ""
        for scalar in (raw ?? "").unicodeScalars {
            if scalar.properties.isWhitespace {
                if !text.isEmpty && text.unicodeScalars.last != " " { text.append(" ") }
            } else if scalar == "\u{200D}" || !CharacterSet.controlCharacters.contains(scalar) {
                text.unicodeScalars.append(scalar)
            }
        }
        let edges = CharacterSet(charactersIn: " \u{200D}")
        var name = ""
        for character in text.trimmingCharacters(in: edges) {
            guard name.utf8.count + character.utf8.count <= 128 else { break }
            name.append(character)
        }
        guard name.unicodeScalars.contains(where: {
            !$0.properties.isWhitespace && !$0.properties.isDefaultIgnorableCodePoint
        }) else { return "vivo" }
        return name.trimmingCharacters(in: edges)
    }

    static func vivoSuitePeers(_ rows: [[String: String]]) -> [Peer] {
        guard rows.count <= 8 else { return [] }
        var addresses = Set<String>()
        var peers = [Peer]()
        for row in rows {
            guard row["brand"] == "vivo",
                  let raw = row["kind"], let kind = Kind(rawValue: raw), kind == .phone || kind == .tablet,
                  let id = row["id"], id.hasPrefix("vivo:"), id.utf8.count == 37,
                  id.utf8.dropFirst(5).allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }),
                  let address = row["address"], privateIPv4(address), addresses.insert(address).inserted,
                  !peers.contains(where: { $0.id == id }) else { return [] }
            peers.append(Peer(id: id, name: vivoDisplayName(row["name"]), brand: "vivo", kind: kind))
        }
        return peers
    }
}
