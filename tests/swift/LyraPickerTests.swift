// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import Foundation
import Testing
@testable import anDropIdentity

private func advertisement(_ id: String, group: String? = "group", medium: String = "128",
                           rank: String? = nil, kind: String = "phone", name: String = "Device") throws -> Peer {
    var fields = ["id": id, "name": name, "brand": "Xiaomi", "kind": kind, "lyra_medium": medium]
    fields["lyra_group"] = group
    fields["lyra_rank"] = rank
    return try #require(Peer(advertisement: fields))
}

@Test func lyraPickerPrefersLowerRankThenEndpointID() throws {
    let lowerPriority = try advertisement("lyra:a", medium: "128", rank: "10")
    let first = try advertisement("lyra:b", medium: "128", rank: "2")
    let second = try advertisement("lyra:c", medium: "256", rank: "2")
    #expect(Peer.pickerCandidates([second, first, lowerPriority]) == [first])
    #expect(Peer.pickerCandidates([lowerPriority, first, second]) == [first])
    #expect(Peer.pickerCandidates([second, lowerPriority]) == [second])
    #expect(Peer.pickerCandidates([lowerPriority]) == [lowerPriority])
}

@Test func lyraPickerUsesReadvertisedRanks() throws {
    let medium128 = try advertisement("lyra:a", medium: "128", rank: "1")
    let medium256 = try advertisement("lyra:b", medium: "256", rank: "0")
    #expect(Peer.pickerCandidates([medium128, medium256]) == [medium256])

    let refreshed128 = try advertisement(medium128.id, medium: "128", rank: "0")
    let refreshed256 = try advertisement(medium256.id, medium: "256", rank: "1")
    #expect(Peer.pickerCandidates([refreshed128, refreshed256]) == [refreshed128])
}

@Test(arguments: [nil, "", "-1", "invalid", "1.5", String(Int.max) + "0"] as [String?])
func lyraPickerPlacesUnrankedRoutesLast(_ value: String?) throws {
    let unranked = try advertisement("lyra:a", medium: "256", rank: value)
    let ranked = try advertisement("lyra:b", medium: "128", rank: String(Int.max))
    let legacy = try advertisement("lyra:c")
    #expect(unranked.lyra?.rank == nil)
    #expect(Peer.pickerCandidates([unranked, ranked]) == [ranked])
    #expect(Peer.pickerCandidates([ranked, unranked]) == [ranked])
    #expect(Peer.pickerCandidates([legacy, unranked]) == [unranked])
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
    let selected = try advertisement("lyra:selected", rank: "1")
    let alternate = try advertisement("lyra:alternate", medium: "256", rank: "0")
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
