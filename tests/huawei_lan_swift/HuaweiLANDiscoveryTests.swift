// SPDX-License-Identifier: GPL-3.0-only
import Testing
@testable import LAN

@MainActor
struct HuaweiLANDiscoveryTests {
    typealias Discovery = HuaweiLANDiscovery
    typealias Link = Discovery.Link

    private func link(_ name: String, _ address: String = "192.168.30.2", _ mask: String = "255.255.255.0") throws -> Link {
        try #require(Link(name: name, address: address, netmask: mask))
    }

    private func active(_ link: Link, pointToPoint: Bool = false) -> Discovery.InterfaceAddress {
        .init(link: link, pointToPoint: pointToPoint)
    }

    @Test func acceptsOldEngineEventsWithoutAcceptingPartialLinkMetadata() throws {
        #expect(Discovery.discoveryRequest(["enabled": true]) == .legacy)
        #expect(Discovery.discoveryRequest(["enabled": false]) == .stop)
        #expect(Discovery.discoveryRequest(["enabled": true, "interface": "en1"]) == .stop)
        #expect(Discovery.discoveryRequest(["enabled": true, "interface": "en1", "address": "invalid", "netmask": "255.255.255.0"]) == .stop)
        #expect(Discovery.discoveryRequest(["enabled": true, "interface": "en1", "address": "192.168.30.2", "netmask": "255.255.255.0"]) == .link(try link("en1")))
    }

    @Test func matchesOnlyTheSelectedWiFiAddressAndMask() throws {
        let selected = try link("en1")
        #expect(Discovery.matches(selected, interfaces: [active(selected)], wifiNames: ["en1"]))
        #expect(!Discovery.matches(selected, interfaces: [active(selected)], wifiNames: []))
        #expect(!Discovery.matches(selected, interfaces: [], wifiNames: ["en1"]))
        for other in [try link("en2"), try link("en1", "192.168.30.3"),
                      try link("en1", "192.168.30.2", "255.255.255.128")] {
            #expect(!Discovery.matches(selected, interfaces: [active(other)], wifiNames: ["en1", "en2"]))
        }
    }

    @Test func rejectsAliasesBridgesTunnelsAndCompetingLinks() throws {
        let selected = try link("en1")
        let bridge = Link(name: "bridge0", address: selected.address, mask: selected.mask)
        let tunnel = Link(name: "utun1", address: selected.address, mask: selected.mask)
        let overlap = Link(name: "ipsec1", address: selected.address, mask: selected.mask)
        for other in [active(selected), active(try link("en2", "10.0.0.2")), active(bridge),
                      active(tunnel, pointToPoint: true), active(overlap)] {
            #expect(!Discovery.matches(selected, interfaces: [active(selected), other], wifiNames: ["en1"]))
        }
    }

    @Test func preservesEn0WithNoCoreWLANMetadata() throws {
        let selected = try link("en0")
        #expect(Discovery.matches(selected, interfaces: [active(selected), active(try link("en1"))], wifiNames: []))
        #expect(!Discovery.matches(selected, interfaces: [active(try link("en1"))], wifiNames: ["en1"]))
    }

    @Test func validatesFallbackSubnetAndDestination() throws {
        for address in ["169.254.30.2", "8.8.8.8", "192.168.30.0", "192.168.30.255"] {
            let invalid = try link("en1", address)
            #expect(!Discovery.matches(invalid, interfaces: [active(invalid)], wifiNames: ["en1"]))
        }
        let selected = try link("en1", "192.168.30.130", "255.255.255.128")
        #expect(selected.broadcast == (try link("en1", "192.168.30.255")).address)
        #expect(selected.containsPeer((try link("en1", "192.168.30.254")).address))
        #expect(!selected.containsPeer((try link("en1", "192.168.30.5")).address))
        #expect(!selected.containsPeer(selected.address))
        #expect(Link(name: "bridge0", address: "192.168.30.2", netmask: "255.255.255.0") == nil)
    }
}
