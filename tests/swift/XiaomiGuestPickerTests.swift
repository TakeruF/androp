// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import Testing
@testable import anDropIdentity

private let linked = Peer(id: "mi-account:a", name: "Phone", brand: "Xiaomi", kind: .phone)
private let publicPhone = Peer(id: "lyra:b", name: "Phone", brand: "Xiaomi", kind: .phone,
                               lyra: .init(group: "phone", medium: .medium128, rank: 0))
private let tablet = Peer(id: "lyra:c", name: "Phone", brand: "Xiaomi", kind: .tablet,
                          lyra: .init(group: "tablet", medium: .medium256, rank: 0))
private let other = Peer(id: "mta11:x", name: "Phone", brand: "OPPO", kind: .phone)

@Test func xiaomiBothRoutesAppearInOneList() {
    let picker = XiaomiGuestPicker(accountReady: true, guestReady: true)
    let peers = picker.recipients(publicPeers: [publicPhone, tablet, other], accountPeers: [linked])
    #expect(peers == [linked, publicPhone, tablet, other])
    #expect(XiaomiGuestPicker.route(for: linked) == .account)
    #expect(XiaomiGuestPicker.route(for: publicPhone) == .guest)
    #expect(XiaomiGuestPicker.route(for: other) == nil)
    // Even if names are identical, an unverified public device is not an account route.
    #expect(linked.pickerIdentity != publicPhone.pickerIdentity)
    #expect(Peer.pickerCandidates(peers, excluding: [linked]).contains(publicPhone))
    #expect(Peer.pickerCandidates(peers, excluding: [publicPhone]).contains(linked))
}

@Test(arguments: [false, true], [false, true])
func xiaomiIndependentRouteReadiness(account: Bool, guest: Bool) {
    let picker = XiaomiGuestPicker(accountReady: account, guestReady: guest)
    #expect(picker.allows(linked) == account)
    #expect(picker.allows(publicPhone) == guest)
    #expect(picker.allows(tablet) == guest)
    #expect(picker.allows(other))
    let rows = picker.recipients(publicPeers: [publicPhone, other], accountPeers: [linked])
    #expect(rows.contains(linked) == account)
    #expect(rows.contains(publicPhone) == guest)
    #expect(rows.contains(other))
}

@Test func xiaomiOnlyAcceptsLiveRowsFromTheCorrectSource() {
    let picker = XiaomiGuestPicker(accountReady: true, guestReady: true)
    let malformed = Peer(id: "lyra:incomplete", name: "Phone", brand: "Xiaomi", kind: .phone)
    let notMobile = Peer(id: "lyra:laptop", name: "PC", brand: "Xiaomi", kind: .computer, lyra: publicPhone.lyra)
    let invalid = Peer(id: "mi-account:unknown", name: "Phone", brand: "Xiaomi", kind: .phone, lyra: publicPhone.lyra)
    #expect(picker.recipients(publicPeers: [linked, malformed, notMobile], accountPeers: [publicPhone, other, invalid]).isEmpty)
    let retry = picker.recipients(publicPeers: [publicPhone], accountPeers: [])
    #expect(!retry.contains { $0.id == linked.id })
    #expect(!retry.contains { $0.pickerIdentity == linked.pickerIdentity })
}

@Test func xiaomiPublicAdvertisementsStillGroupAcrossMedia() {
    let picker = XiaomiGuestPicker(accountReady: true, guestReady: true)
    let backup = Peer(id: "lyra:backup", name: "Phone", brand: "Xiaomi", kind: .phone,
                      lyra: .init(group: "phone", medium: .medium256, rank: 1))
    let peers = picker.recipients(publicPeers: [backup, publicPhone], accountPeers: [linked])
    let shown = Peer.pickerCandidates(peers)
    #expect(shown.count == 2)
    #expect(shown.contains(publicPhone))
    #expect(shown.contains(linked))
}
