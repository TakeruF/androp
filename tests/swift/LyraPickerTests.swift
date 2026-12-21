// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import Foundation
import Testing
@testable import anDropIdentity

private func advertisement(_ id: String, group: String? = "group", medium: String = "128",
                           kind: String = "phone", name: String = "Device") throws -> Peer {
    var fields = ["id": id, "name": name, "brand": "Xiaomi", "kind": kind, "lyra_medium": medium]
    fields["lyra_group"] = group
    return try #require(Peer(advertisement: fields))
}

@Test func lyraPickerPrefers256ThenEndpointID() throws {
    let wifi = try advertisement("lyra:a", medium: "128")
    let first = try advertisement("lyra:b", medium: "256")
    let second = try advertisement("lyra:c", medium: "256")
    #expect(Peer.pickerCandidates([second, first, wifi]) == [first])
    #expect(Peer.pickerCandidates([wifi, first, second]) == [first])
    #expect(Peer.pickerCandidates([second, wifi]) == [second])
    #expect(Peer.pickerCandidates([wifi]) == [wifi])
}

@Test func pickerRequiresMatchingLyraMetadata() throws {
    let phone = try advertisement("lyra:phone")
    let tablet = try advertisement("lyra:tablet", kind: "tablet")
    let otherGroup = try advertisement("lyra:other", group: "other-group")
    let noGroup = try advertisement("lyra:unconfirmed", group: nil)
    let emptyGroup = try advertisement("lyra:empty", group: "")
    let unknownMedium = try advertisement("lyra:unknown", medium: "512")
    let otherName = try advertisement("lyra:renamed", name: "Another device")
    let otherProtocol = try advertisement("bluetooth")
    let candidates = [phone, tablet, otherGroup, noGroup, emptyGroup, unknownMedium, otherName, otherProtocol]
    #expect(Set(Peer.pickerCandidates(candidates).map(\.id)) == Set(candidates.map(\.id)))
    #expect(tablet.symbol != phone.symbol)
    #expect(tablet.deviceLabel(chinese: false) == "Xiaomi Tablet")
    #expect(otherProtocol.lyra == nil)
}

@Test func pickerKeepsAnAttemptedRouteWithItsOriginalID() throws {
    let selected = try advertisement("lyra:selected")
    let alternate = try advertisement("lyra:alternate", medium: "256")
    let other = try advertisement("lyra:other", group: "other-group")
    #expect(Peer.pickerCandidates([selected, alternate, other], excluding: [selected]) == [other])
    #expect(Peer.pickerCandidates([alternate, other], excluding: [selected]) == [other])
    #expect(Peer.pickerCandidates([alternate]) == [alternate])
}

@Test func hidingALyraRowCoversItsKnownRoutesWithOneRecord() throws {
    let selected = try advertisement("lyra:selected", medium: "256")
    let alternate = try advertisement("lyra:alternate")
    let otherGroup = try advertisement("lyra:other", group: "other-group")
    var hidden = HiddenDevices()
    hidden.hide(selected, matching: [selected, alternate, otherGroup])
    let record = try #require(hidden.devices.first)
    #expect(hidden.devices.count == 1)
    let data = try JSONEncoder().encode(hidden)
    #expect(!String(decoding: data, as: UTF8.self).contains("\"group\""))
    hidden = try JSONDecoder().decode(HiddenDevices.self, from: data)
    #expect(hidden.visible([alternate, otherGroup]) == [otherGroup])
    let laterRoute = try advertisement("lyra:later")
    #expect(hidden.visible([laterRoute, alternate]).isEmpty)
    hidden.show(record)
    #expect(hidden.visible([selected, alternate, otherGroup]) == [selected, alternate, otherGroup])
}
