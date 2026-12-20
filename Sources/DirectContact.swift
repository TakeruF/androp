// SPDX-License-Identifier: GPL-3.0-only
#if VENDOR_BETA || SWIFT_PACKAGE
import Foundation

/// A single 9954 read / 9953 write. A central identifier correlates the two
/// requests only. It never identifies the sender or grants file access.
struct DirectContact {
    static let service = "00003331-0000-1000-8000-008123456789"
    private var token: String?
    private var status = Data()
    private var reader: UUID?
    private var expires: TimeInterval = 0
    var ready: Bool { token != nil }

    static func valid(_ id: String) -> Bool {
        id.utf8.count == 32 && id.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
    }

    // A different slot from 8881. For the two 62-byte Android layouts tested
    // with MiShare, the low ID starts at local-name index 8 or 18. Neither
    // layout is guaranteed by CoreBluetooth. Never split a UTF-8 character.
    static func advertisedName(id: String, name: String) -> String {
        let nonce = String(id.suffix(4))
        var label = ""
        for c in name {
            if c.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains)
                || label.utf8.count + c.utf8.count > 6 { break }
            label.append(c)
        }
        return "anDrop--\(nonce)anDrop\(nonce)" + (label.isEmpty ? "Mac" : label)
    }

    mutating func install(token: String?, status: Data?) {
        self = Self()
        guard let token, Self.valid(token), let status, (1...512).contains(status.count) else { return }
        self.token = token
        self.status = status
    }

    mutating func read(peer: UUID, offset: Int, now: TimeInterval) -> Data? {
        guard ready, (0...status.count).contains(offset) else { return nil }
        if reader == nil || now >= expires {
            guard offset == 0 else { return nil }
            reader = peer
            expires = now + 20
        }
        guard reader == peer else { return nil }
        return status.subdata(in: offset..<status.count)
    }

    mutating func write(_ parts: [(UUID, Int, Data)], now: TimeInterval) -> (token: String, data: Data)? {
        guard let token, let reader, now < expires, !parts.isEmpty else { return nil }
        var packet = Data()
        for (peer, offset, bytes) in parts {
            guard peer == reader, offset == packet.count, !bytes.isEmpty,
                  bytes.count <= 512 - packet.count else { return nil }
            packet.append(bytes)
        }
        guard let object = try? JSONSerialization.jsonObject(with: packet) as? [String: Any],
              ["ssid", "psk", "mac", "key", "id"].allSatisfy({ object[$0] is String }),
              object["port"] is Int else { return nil }
        self = Self()
        return (token, packet)
    }
}
#endif
