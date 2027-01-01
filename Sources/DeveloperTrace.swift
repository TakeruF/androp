// SPDX-License-Identifier: GPL-3.0-only
import Foundation
import Combine

/// Keep only a bounded, relative-time trace. Display and export share the same safe projection.
@MainActor
final class DeveloperTrace: ObservableObject {
    struct Entry: Identifiable {
        let id: Int
        let line: String
        let local: String?
        var fullLine: String { line + (local.map { "  ·  " + $0 } ?? "") }
    }

    @Published private(set) var entries: [Entry] = []
    @Published private(set) var lastVivoStage: DiagnosticsStore.Event?
    @Published private(set) var session: String?
    @Published var includeLocal = false
    @Published private(set) var detailed = false
    @Published private(set) var packets: [String] = []
    private var packetBytes = 0
    private var archive: [Entry] = []
    private var archiveLimit: (() -> Void)?
    var reportEntries: [Entry] { archive.isEmpty ? entries : archive }
    private var started = ProcessInfo.processInfo.systemUptime
    private var sequence = 0
    private var centrals: [UUID: Int] = [:]
    private static let characteristics = ["3333", "9894", "9895", "9896", "9897", "9898", "9984", "9998"]
    private static let keys = ["pv", "state", "version", "isFast", "wlan", "wlan_accept", "type", "number"]
    private static let actions = ["scanning", "scan_stopped", "scan_idle", "scan_error", "advertisement",
                                  "connecting", "connected", "read", "write", "notification", "subscribed",
                                  "subscribe_error", "disconnected", "connect_error", "read_error", "write_error"]

    func start(detailed: Bool = false, onArchiveLimit: (() -> Void)? = nil) {
        if session != nil { stop() }
        clear()
        self.detailed = detailed && includeLocal && onArchiveLimit != nil
        archiveLimit = onArchiveLimit
        started = ProcessInfo.processInfo.systemUptime
        session = UUID().uuidString
        append("START")
    }

    func stop() {
        let archived = archiveLimit != nil
        archiveLimit = nil
        append("STOP")
        if archived, let last = entries.last { archive.append(last) }
        session = nil
        centrals.removeAll()
        transferIDs.removeAll()
        transferStates.removeAll()
        seenPeers.removeAll()
    }

    func clear() {
        lastVivoStage = nil
        entries.removeAll()
        archive.removeAll()
        packets.removeAll()
        packetBytes = 0
    }

    private func append(_ text: String, local: String? = nil) {
        guard session != nil else { return }
        let elapsed = ProcessInfo.processInfo.systemUptime - started
        sequence += 1
        if entries.count >= 500 { entries.removeFirst() }
        let entry = Entry(id: sequence, line: String(format: "+%.3fs  ", elapsed) + text, local: includeLocal ? local : nil)
        entries.append(entry)
        if let stop = archiveLimit {
            archive.append(entry)
            if archive.count == 10_000 { stop() }
        }
    }

    func capture(_ text: String) {
        guard detailed, session != nil else { return }
        packetBytes += text.utf8.count
        guard packetBytes <= 4_194_304, packets.count < 10_000 else {
            append("WIRE LIMIT")
            archiveLimit?()
            return
        }
        packets.append(String(format: "+%.3fs  ", ProcessInfo.processInfo.systemUptime - started) + text)
    }

    enum Marker: String, CaseIterable {
        case phoneShare, visible, missing, prompt, accepted, rejected
    }

    func mark(_ marker: Marker) { append("MARK  " + marker.rawValue) }

    // Kept separate from the redacted text export. The prefixes match the timeline.
    static func deviceDetails(_ entries: [Entry]) -> [String] {
        var seen = Set<String>()
        return entries.compactMap { item in
            guard let local = item.local else { return nil }
            let parts = item.line.split(separator: " ").dropFirst()
            let count = ["GATT", "BLE", "DISCOVERY"].contains(String(parts.first ?? "")) ? 2 : 1
            let label = parts.prefix(count).joined(separator: " ") + " · " + local
            return seen.insert(label).inserted ? label : nil
        }
    }

    var report: String {
        (["anDrop · relative time · redacted · P = peripheral, C = central, T = transfer"] + entries.map(\.line)).joined(separator: "\n") + "\n"
    }

    private var transferIDs: [String: Int] = [:]
    private var transferStates: [Int: String] = [:]
    private var seenPeers = Set<String>()

    private func transferNumber(_ id: String) -> Int? {
        if let number = transferIDs[id] { return number }
        guard transferIDs.count < 500 else { return nil }
        let number = transferIDs.count + 1
        transferIDs[id] = number
        return number
    }

    enum VivoState: String {
        case radiosOff, destinationUnavailable, trustedOnly, serviceUnavailable
        case busy, picker, candidate, request, listenerIssue, listening, idle, officeKit
    }

    func vivo(_ state: VivoState) { append("vivo LAN  " + state.rawValue) }

    private func route(_ peer: Peer) -> String {
        if peer.isUnion { return "Union BLE / LAN" }
        if peer.isVivoSuite { return "vivo PC Suite" }
        if let lyra = peer.lyra { return "Lyra/" + lyra.medium.rawValue }
        return peer.id.hasPrefix("huawei:") ? "Huawei LAN" : "BLE"
    }

    func discovered(_ peers: [Peer]) {
        guard session != nil else { return }
        let current = Set(peers.prefix(128).map(\.id))
        for peer in peers.prefix(128) where !seenPeers.contains(peer.id) {
            append("DISCOVERY  " + route(peer) + "  " + peer.kind.rawValue,
                   local: identity(peer.name, UUID(uuidString: peer.id)))
        }
        let removed = seenPeers.subtracting(current).count
        if removed > 0 { append("DISCOVERY  removed " + String(removed)) }
        seenPeers = current
    }

    enum LocalFailure: String { case fileAccess, commandDelivery }

    func localFailure(_ reason: LocalFailure, id: String) {
        guard session != nil, let key = DiagnosticsStore.transferID(id), let number = transferNumber(key) else { return }
        append("T\(number)  send_failed  " + reason.rawValue)
    }

    func sending(to peer: Peer, id: String) {
        guard session != nil, let key = DiagnosticsStore.transferID(id), let number = transferNumber(key) else { return }
        append("T\(number)  send  " + route(peer), local: identity(peer.name, UUID(uuidString: peer.id)))
    }

    func engine(_ value: [String: Any]) {
        guard session != nil, let event = DiagnosticsStore.sanitized(value) else { return }
        if event.event == "diagnostic", let phase = event.phase, DiagnosticsStore.vivoPhases.contains(phase),
           let code = event.code, DiagnosticsStore.vivoCodes.contains(code), event.transfer != nil {
            lastVivoStage = event
        }
        let number = event.transfer.flatMap(transferNumber)
        let prefix = number.map { "T\($0)" } ?? "ENGINE"
        if event.event == "transfer", let number, let state = event.state {
            if transferStates[number] == state { return }
            transferStates[number] = state
        }
        var parts = [event.direction, event.state, event.code, event.phase, event.networkMode,
                     event.offerKind, event.protocolAction, event.messageType, event.errorType].compactMap { $0 }
        if let code = event.errno { parts.append("errno " + String(code)) }
        if parts.isEmpty && event.event == "diagnostic" { return }
        append(([prefix, event.event] + parts).joined(separator: "  "))
    }

    enum Radio: String {
        case advertising, inactive, starting, stopped, unavailable, advertisingError, serviceError, engineStopped
    }
    func radio(_ state: Radio, name: String = "") {
        guard session != nil else { return }
        var label = "MAC  " + state.rawValue
        if !name.isEmpty { label += "  ADV 8881 · GATT 9999 · marker B [42] · name " + String(name.utf8.count) + " B" }
        append(label, local: identity(name, nil))
        if detailed && !name.isEmpty {
            capture("MAC ADV 8881 nameHex=" + name.utf8.map { String(format: "%02X", $0) }.joined())
        }
    }

    enum Operation: String {
        case readResponse, writeReceived, subscribe, unsubscribe, notificationSent, denied, invalidOffset, invalidFragment
    }

    func gatt(_ operation: Operation, _ uuid: String, _ central: UUID, data: Data? = nil) {
        guard session != nil, Self.characteristics.contains(uuid) else { return }
        if centrals[central] == nil && centrals.count < 128 { centrals[central] = centrals.count + 1 }
        var line = "GATT  C" + (centrals[central].map(String.init) ?? "?") + "  " + operation.rawValue + "  " + uuid
        if let data {
            line += "  \(data.count) B"
            if data.first == 0x7b, data.count <= 65536,
               let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                line += Self.payload(keys: Array(object.keys), control: nil)
                if detailed && operation == .readResponse {
                    let values = object.filter { ["pv", "state", "isFast"].contains($0.key) && $0.value is NSNumber }
                    if let encoded = try? JSONSerialization.data(withJSONObject: values, options: .sortedKeys) {
                        capture("GATT " + uuid + " read " + String(decoding: encoded, as: UTF8.self))
                    }
                }
            } else if data.count <= 6 {
                line += Self.payload(keys: nil, control: String(data: data, encoding: .ascii))
            }
        }
        append(line, local: central.uuidString)
    }

    private static func payload(keys: [String]?, control: String?) -> String {
        if let control, ["ready", "cancel", "3"].contains(control) {
            let hex = control.utf8.map { String(format: "%02X", $0) }.joined(separator: " ")
            return "  \(control) [\(hex)]"
        }
        guard let keys else { return "" }
        let safe = Self.keys.filter(keys.contains)
        return "  JSON [7B … 7D]" + (safe.isEmpty ? "" : "  " + safe.joined(separator: ", "))
    }

    private func identity(_ name: String?, _ uuid: UUID?) -> String? {
        guard includeLocal else { return nil }
        let display = String((name ?? "").prefix(80).filter { !$0.isNewline && !$0.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains) })
        let parts = [display, uuid?.uuidString ?? ""].filter { !$0.isEmpty }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    func receivedName(_ name: String, from id: UUID?, transfer: String? = nil) {
        guard session != nil, includeLocal else { return }
        if let id, let number = centrals[id] {
            append("GATT  C" + String(number) + "  transfer", local: identity(name, id))
        } else if let transfer, let key = DiagnosticsStore.transferID(transfer), let number = transferNumber(key) {
            append("T" + String(number) + "  receive", local: identity(name, id))
        }
    }

    func consume(_ value: [String: Any]) {
        guard let session, value["session"] as? String == session,
              let action = value["action"] as? String, Self.actions.contains(action) else { return }
        var parts = ["BLE"]
        if let peer = value["peer"] as? Int, (1...128).contains(peer) { parts.append("P\(peer)") }
        parts.append(action)
        if let uuid = value["uuid"] as? String, Self.characteristics.contains(uuid) { parts.append(uuid) }
        if let size = value["size"] as? Int, (0...65536).contains(size) { parts.append("\(size) B") }
        if let rssi = value["rssi"] as? Int, (-127...20).contains(rssi) { parts.append("\(rssi) dBm") }
        if let flags = value["flags"] as? Int, (0...255).contains(flags) {
            parts.append(String(format: "flags 0x%02X", flags))
            if let brand = value["brand"] as? String, ["OPPO", "realme"].contains(brand) { parts.append(brand) }
            if let kind = value["kind"] as? String, ["tablet", "phone"].contains(kind) { parts.append(kind) }
        }
        let uuid = (value["local_uuid"] as? String).flatMap(UUID.init(uuidString:))
        let summary = Self.payload(keys: value["keys"] as? [String], control: value["control"] as? String)
        append(parts.joined(separator: "  ") + summary, local: identity(value["local_name"] as? String, uuid))
    }
}
