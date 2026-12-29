// SPDX-License-Identifier: GPL-3.0-only
import Foundation
import Testing
@testable import anDropIdentity

private let row = ["brand":"vivo", "name":"iQOO 13", "kind":"phone", "address":"192.168.1.3", "id":"vivo:" + String(repeating:"b", count:32)]

@Test func vivoSuiteOnlyAcceptsDedicatedRows() throws {
    #expect(Peer(advertisement: row) == nil)
    let peers = Peer.vivoSuitePeers([row])
    #expect(peers.count == 1)
    let peer = try #require(peers.first)
    #expect(peer.isVivoSuite)
    #expect(peer.title(aliases: [:], chinese: true) == "iQOO 13")
    #expect(!String(describing:peer).contains("192.168.1.3"))
    #expect(Peer.pickerCandidates(peers, excluding: peers).isEmpty)
    #expect(Peer.vivoSuitePeers([row,row]).isEmpty)
    for (key, value) in [("address","8.8.8.8"), ("id","vivo:x"), ("kind","computer"), ("brand","HONOR")] {
        var changed = row
        changed[key] = value
        #expect(Peer.vivoSuitePeers([changed]).isEmpty)
    }
}

@Test(arguments: [
    (nil, "vivo"),
    (" \t\n\u{200D}\u{FE0F}", "vivo"),
    (" \u{202E}iQOO\u{0}\r\n13\u{2069} ", "iQOO 13"),
    ("\u{200D}小明\u{2028}👩‍💻\u{200D}", "小明 👩‍💻"),
    (String(repeating: "手", count: 43), String(repeating: "手", count: 42)),
    (String(repeating: "a", count: 123) + "👩‍💻", String(repeating: "a", count: 123)),
    (String(repeating: "a", count: 128), String(repeating: "a", count: 128))
] as [(String?, String)])
func vivoSuiteCleansEachLabelIndependently(input: String?, expected: String) {
    var other = row
    other["id"] = "vivo:" + String(repeating: "a", count: 32)
    other["address"] = "192.168.1.4"
    other["name"] = input
    let peers = Peer.vivoSuitePeers([other, row])
    #expect(peers.map(\.name) == [expected, "iQOO 13"])
    #expect(peers.map(\.id) == [other, row].compactMap { $0["id"] })
}

@Test func vivoSuiteRejectsConflictingIdentitiesAndExcessPeersEvenWithFallbackNames() {
    let rows = (1...9).map { index in
        var device = row
        device["name"] = ""
        device["address"] = "192.168.1.\(index)"
        device["id"] = "vivo:" + String(repeating: String(index), count: 32)
        return device
    }
    #expect(Peer.vivoSuitePeers(Array(rows.prefix(8))).count == 8)
    #expect(Peer.vivoSuitePeers(rows).isEmpty)
    for field in ["address", "id"] {
        var other = rows[1]
        other[field] = rows[0][field]
        #expect(Peer.vivoSuitePeers([rows[0], other]).isEmpty)
    }
}

@Test func vivoSuiteUsesSameGridAndNeverMergesByName() {
    var other = row
    other["address"] = "192.168.1.4"
    other["id"] = "vivo:" + String(repeating:"a",count:32)
    let peers = Peer.vivoSuitePeers([row,other])
    let regular = Peer(id:"mac", name:"OPPO", brand:"OPPO", kind:.phone)
    #expect(Peer.pickerCandidates([regular] + peers).count == 3)
    #expect(Set(Peer.pickerCandidates([regular] + peers, excluding:[regular]).map { $0.id }) == Set(peers.map { $0.id }))
    let progress = TransferProgress(state:"verifying",completed:0,total:0)
    #expect(progress.showsRing)
    #expect(progress.recipientLabel(detail:"", chinese:true) == "正在验证")
}
