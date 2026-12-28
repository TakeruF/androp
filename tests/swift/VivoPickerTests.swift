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
    for (key, value) in [("address","8.8.8.8"), ("id","vivo:x"), ("name","bad\nname"), ("kind","computer"), ("brand","HONOR")] {
        var changed = row
        changed[key] = value
        #expect(Peer.vivoSuitePeers([changed]).isEmpty)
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
