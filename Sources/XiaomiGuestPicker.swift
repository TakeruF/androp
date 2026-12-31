// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

/// One list. The authenticated SDK and the public Lyra protocol do not
/// share a verified identifier. Never join them by name or network address.
struct XiaomiGuestPicker {
    enum Route { case account, guest }
    let accountReady: Bool
    let guestReady: Bool

    static func route(for peer: Peer) -> Route? {
        if peer.id.hasPrefix("mi-account:") { return .account }
        if peer.id.hasPrefix("lyra:") { return .guest }
        return nil
    }

    func allows(_ peer: Peer) -> Bool {
        guard let route = Self.route(for: peer) else { return true }
        guard peer.brand == "Xiaomi", peer.kind == .phone || peer.kind == .tablet else { return false }
        switch route {
        case .account: return accountReady && peer.lyra == nil
        case .guest: return guestReady && peer.lyra != nil
        }
    }

    // The public engine never supplies SDK rows. A public advertisement
    // cannot turn into a signed-in destination, even during a retry.
    func recipients(publicPeers: [Peer], accountPeers: [Peer]) -> [Peer] {
        let linked = accountPeers.filter { Self.route(for: $0) == .account && allows($0) }
        return linked + publicPeers.filter { Self.route(for: $0) != .account && allows($0) }
    }
}
