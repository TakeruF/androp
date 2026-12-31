// SPDX-License-Identifier: GPL-3.0-only
// Run in the isolated production AppModel with a local test-only helper.
extension AppModel {
    func exerciseXiaomiUnified() async throws {
        let root = URL(fileURLWithPath: CommandLine.arguments[1]).appendingPathComponent("normal")
        let snapshot = root.appendingPathComponent("snapshot")
        func state(_ value: String) throws {
            try value.write(to: snapshot, atomically: true, encoding: .utf8)
        }
        func waitFor(_ condition: () -> Bool) async throws {
            for _ in 0..<300 {
                if condition() { return }
                xiaomi.refresh()
                try await Task.sleep(for: .milliseconds(15))
            }
            fatalError("Xiaomi did not reach the expected state")
        }
        func checkConfiguration(guest: Bool) {
            let pipe = Pipe()
            input = pipe.fileHandleForWriting
            configureEngine()
            input = FileHandle.nullDevice
            let commands = String(decoding: pipe.fileHandleForReading.availableData, as: UTF8.self)
                .split(separator: "\n")
                .map { try! JSONSerialization.jsonObject(with: Data($0.utf8)) as! [String: Any] }
            let command = commands.first { $0["command"] as? String == "configure" }!
            precondition(command["xiaomi_name"] == nil)
            precondition((command["lyra_name"] != nil) == guest)
        }

        precondition(XiaomiSharing.unifiedAvailable)
        engineReady = true
        input = FileHandle.nullDevice
        destination = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask)[0].path
        destinationReady = true
        let savedScope = trustedOnly
        changeTrustedOnly(false)
        defer {
            changeTrustedOnly(savedScope)
            selectionTestDefaults.removeObject(forKey: "xiaomiUnifiedLinked")
            selectionTestDefaults.removeObject(forKey: "xiaomiCompatibilityEnabled")
            xiaomiDelivery.revoke()
        }
        checkConfiguration(guest: true)
        selectionTestDefaults.set(true, forKey: "xiaomiCompatibilityEnabled")
        observeXiaomi()
        precondition(!xiaomi.enabled && !xiaomi.unifiedSignedIn)
        checkConfiguration(guest: false)
        let guest = Peer(advertisement: ["id": "lyra:unified", "name": "Phone", "brand": "Xiaomi",
            "kind": "phone", "lyra_group": "public", "lyra_medium": "128", "lyra_rank": "0"])!
        peers = [guest]
        lastPeerUpdate = .now()
        precondition(visiblePeers == [guest])
        try state("scan")
        xiaomi.startUnifiedLogin()
        try await waitFor { xiaomi.qr != nil }
        checkConfiguration(guest: false)
        try state("online")
        try await waitFor { xiaomi.unifiedSignedIn && xiaomi.peers.count == 2 }
        precondition(selectionTestDefaults.bool(forKey: "xiaomiUnifiedLinked"))
        checkConfiguration(guest: false)
        let linked = xiaomi.peers.first { $0.name == guest.name }!
        precondition(visiblePeers.count == 3 && visiblePeers.first == linked && visiblePeers.last == guest)
        precondition(xiaomiRouteLabel(linked) != xiaomiRouteLabel(guest))
        precondition(!peerIsAmbiguous(linked) && !peerIsAmbiguous(guest))
        // A failed account send cannot turn into a public retry to a namesake.
        let id = "mi-retry"
        outgoing = [OutgoingPresentation(id: id, peer: linked, files: [snapshot])]
        transfers = [Transfer(id: id, direction: "send", peer: linked.name, state: "failed")]
        precondition(canRetry(transfers[0]))
        try state("offline")
        try await waitFor { xiaomi.peers.isEmpty }
        precondition(candidatePeers == [guest] && reselectionPeer(for: id) == nil)
        xiaomi.unlinkUnifiedAccount()
        try await waitFor { !xiaomi.switching && !xiaomi.unifiedSignedIn && xiaomi.allowsPublicDiscovery }
        precondition(!canRetry(transfers[0]))
        checkConfiguration(guest: true)
        changeTrustedOnly(true)
        checkConfiguration(guest: false)
        print("Unified Xiaomi account and guest routes passed")
    }
}
