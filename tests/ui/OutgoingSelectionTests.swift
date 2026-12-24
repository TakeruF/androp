// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors
// Appended to a disposable production-host copy by test_outgoing_selection.py.

extension AppModel {
    func exerciseCombinedReport() throws {
        let defaults = selectionTestDefaults
        defaults.set(true, forKey: "developerMode")
        defer { defaults.removeObject(forKey: "developerMode") }
        let transport = UUID(), id = UUID().uuidString
        enableCombinedDiagnostics(true)
        precondition(combinedDiagnostics && developerTrace.includeLocal)
        developerTrace.gatt(.subscribe, "9895", transport)
        updateTransfer(["id": id, "direction": "receive", "state": "verifying", "peer": "Tablet Test", "transport_identifier": transport.uuidString])
        updateTransfer(["id": id, "state": "failed", "detail": "unstructured private error"])
        developerTrace.gatt(.unsubscribe, "9895", transport)
        for _ in 0..<510 { developerTrace.radio(.advertising, name: "Test Mac") }
        stopDeveloperTrace()
        prepareDiagnostics(for: nil)
        let items = diagnosticMailItems()!
        precondition(items.count == 2 && items[0] is String)
        let file = items[1] as! URL
        let data = try Data(contentsOf: file)
        precondition(file == diagnosticFile && data == Data(diagnosticText.utf8))
        let report = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: data)
        let details = report.developer!
        precondition(details.trace.count > 500)
        precondition(details.trace.contains { $0.contains("Tablet Test") && $0.contains(transport.uuidString) })
        precondition(details.failure!.after.contains { $0.contains("unsubscribe") })
        precondition(details.stages.compactMap(\.state) == ["verifying", "failed"])
        precondition(!diagnosticText.contains("unstructured private error"))
        precondition(!developerTrace.report.contains(transport.uuidString))
        try Data("changed".utf8).write(to: file)
        precondition(diagnosticMailItems() == nil)
        enableCombinedDiagnostics(false)
        prepareDiagnostics(for: id)
        precondition(reportPreview?.developer == nil && diagnosticMailItems() != nil)
        precondition(!diagnosticText.contains("Tablet Test") && !diagnosticText.contains(transport.uuidString))
    }

    func exerciseFailureTrace() {
        let send = UUID().uuidString, receive = UUID().uuidString
        transfers = [Transfer(id: send, direction: "send"), Transfer(id: receive, direction: "receive")]
        developerTrace.start()
        failInterruptedTransfers(code: 15)
        precondition(developerTrace.session == nil)
        let lines = developerTrace.entries.map(\.line)
        precondition(lines.filter { $0.contains("engine_stopped") }.count == 2)
        precondition(lines.filter { $0.contains("transfer  send  failed") }.count == 1)
        precondition(lines.filter { $0.contains("transfer  receive  failed") }.count == 1)
        precondition(lines.last?.hasSuffix("STOP") == true)
        developerTrace.start()
        for direction in ["send", "receive"] {
            for state in ["failed", "declined", "cancelled"] {
                let id = UUID().uuidString
                updateTransfer(["id": id, "direction": direction, "state": state, "detail": "private detail"])
                precondition(developerTrace.entries.last?.line.hasSuffix(direction + "  " + state) == true)
            }
        }
        precondition(!developerTrace.report.contains("private detail"))
        developerTrace.stop()
    }

    func exerciseOutgoingSelection() throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        let first = folder.appendingPathComponent("前回.txt")
        let second = folder.appendingPathComponent("今回.pdf")
        let third = folder.appendingPathComponent("追加.png")
        for file in [first, second, third] { try Data("selection fixture".utf8).write(to: file) }
        let peer = Peer(id: "mock-phone", name: "Test phone", brand: "OPPO", kind: .phone)

        func selectPeer() {
            peers = [peer]
            engineReady = true
        }
        func readCommands(_ pipe: Pipe) throws -> [[String: Any]] {
            input = nil
            try pipe.fileHandleForWriting.close()
            return try pipe.fileHandleForReading.readDataToEndOfFile()
                .split(separator: 10).map {
                    try JSONSerialization.jsonObject(with: Data($0)) as! [String: Any]
                }
        }

        let other = Peer(id: "mock-huawei", name: "Other phone", brand: "Huawei", kind: .phone)
        // A real Services pasteboard carries every selected original URL. The
        // policy belongs to the batch, including later recipients and retries.
        let originals = NSPasteboard.withUniqueName()
        defer { originals.releaseGlobally() }
        precondition(originals.writeObjects([first, second].map { $0 as NSURL }))
        var serviceError: NSString?
        input = FileHandle.nullDevice
        sendOriginalFiles(originals, userData: nil, error: &serviceError)
        precondition(serviceError == nil && Set(selectedFiles) == Set([first, second]))
        let mac = Peer(id: "huawei:mac", name: "Office", brand: "Apple", kind: .computer)
        let pc = Peer(id: "huawei:pc", name: "MacBook", brand: "Huawei", kind: .computer)
        peers = [mac]; engineReady = true; lastPeerUpdate = .now()
        precondition(peers == [mac] && supportedRecipients.isEmpty && visiblePeers.isEmpty && !canSend(to: mac))
        peers = [peer, pc, mac]
        precondition(Set(visiblePeers.map(\.id)) == Set([peer.id, pc.id]))
        precondition(canSend(to: pc) && canSend(to: peer) && !canSend(to: mac))
        peers = [peer, other]; engineReady = true; lastPeerUpdate = .now()
        let originalsPipe = Pipe(); input = originalsPipe.fileHandleForWriting
        send(to: peer)
        let originalID = outgoing[0].id
        addFiles([third])
        send(to: other)
        updateTransfer(["id": originalID, "state": "failed"])
        retryOutgoing(originalID)
        peers = [peer, other]; lastPeerUpdate = .now()
        attemptOutgoingRetry()
        let originalCommands = try readCommands(originalsPipe).filter { $0["command"] as? String == "send" }
        precondition(originalCommands.count == 3)
        for command in originalCommands {
            precondition(command["preserve_originals"] as? Bool == true)
            precondition(Set(command["paths"] as? [String] ?? []) == Set([first.path, second.path]))
        }
        outgoing = []; transfers = []; selectedFiles = []
        addFiles([third])
        let normalPipe = Pipe(); input = normalPipe.fileHandleForWriting
        send(to: peer)
        let normalCommands = try readCommands(normalPipe).filter { $0["command"] as? String == "send" }
        precondition(normalCommands[0]["preserve_originals"] as? Bool == false)
        closeRecipients()
        outgoing = []; transfers = []; selectedFiles = []

        peers = [peer, other]; engineReady = true; input = FileHandle.nullDevice
        addFiles([first])
        let batchPipe = Pipe(); input = batchPipe.fileHandleForWriting
        send(to: peer)
        precondition(outgoing.count == 1 && outgoingActive, "One click starts the first send")
        precondition(canSend(to: other), "Another device stays clickable while sending")
        precondition(!canSend(to: peer), "Started recipients must not be duplicated")
        precondition(visiblePeers.contains { $0.id == other.id }, "Unsent devices stay visible")
        // A queued Finder selection must never replace the batch sent to others.
        addFiles([second])
        send(to: peer) // A rapid duplicate click must be ignored.
        send(to: other)
        precondition(selectedFiles == [second], "The next selection stays queued")
        send(to: other) // A duplicate click on the second recipient is ignored too.
        precondition(outgoing.count == 2 && outgoingActive)
        precondition(Set(visiblePeers.map(\.id)) == [peer.id, other.id])
        let allBatchCommands = try readCommands(batchPipe)
        precondition(!allBatchCommands.contains { $0["command"] as? String == "scan" && $0["value"] as? Bool == false }, "Sending must not stop discovery")
        let batchCommands = allBatchCommands.filter { $0["command"] as? String == "send" }
        precondition(batchCommands.count == 2)
        precondition(Set(batchCommands.compactMap { $0["peer"] as? String }) == [peer.id, other.id])
        precondition(Set(batchCommands.compactMap { $0["request_id"] as? String }).count == 2)
        precondition(batchCommands.allSatisfy { $0["paths"] as? [String] == [first.path] })
        let firstID = outgoing.first { $0.peer.id == peer.id }!.id
        let otherID = outgoing.first { $0.peer.id == other.id }!.id
        updateTransfer(["id": firstID, "state": "failed", "detail": "Test failure"])
        precondition(outgoingActive && !outgoingComplete)
        precondition(outgoingTransfer(for: other)?.state == "preparing")
        // Retry only the failed recipient while its sibling continues sending.
        peers = [peer]; lastPeerUpdate = .now()
        let retryBatchPipe = Pipe(); input = retryBatchPipe.fileHandleForWriting
        retryOutgoing(firstID)
        peers = [peer]; lastPeerUpdate = .now()
        attemptOutgoingRetry()
        let retryCommands = try readCommands(retryBatchPipe).filter { $0["command"] as? String == "send" }
        precondition(retryCommands.count == 1 && retryCommands[0]["peer"] as? String == peer.id)
        precondition(outgoing.count == 2 && outgoingTransfer(for: other)?.id == otherID)
        let retriedID = outgoing.first { $0.peer.id == peer.id }!.id
        updateTransfer(["id": retriedID, "state": "complete"])
        precondition(!outgoingComplete && outgoingActive, "One completion must not dismiss another active send")
        let cancelPipe = Pipe(); input = cancelPipe.fileHandleForWriting
        cancelOrCloseRecipients()
        let cancelCommands = try readCommands(cancelPipe).filter { $0["command"] as? String == "cancel" }
        precondition(cancelCommands.count == 1 && cancelCommands[0]["id"] as? String == otherID)
        updateTransfer(["id": otherID, "state": "complete"])
        precondition(outgoingComplete)
        // Completed sends stay visible, and a newly discovered device is clickable.
        let later = Peer(id: "later-phone", name: "Later phone", brand: "OPPO", kind: .phone)
        peers = [later]; lastPeerUpdate = .now()
        precondition(Set(visiblePeers.map(\.id)) == [peer.id, other.id, later.id])
        precondition(canSend(to: later))
        let laterPipe = Pipe(); input = laterPipe.fileHandleForWriting
        send(to: later)
        let laterCommands = try readCommands(laterPipe)
        precondition(laterCommands.first?["paths"] as? [String] == [first.path])
        precondition(selectedFiles == [second])
        updateTransfer(["id": outgoing.last!.id, "state": "complete"])

        // A hidden or disappeared recipient cannot receive the batch.
        outgoing = []; transfers = []; selectedFiles = []
        addFiles([second]); peers = [mac, other]; lastPeerUpdate = .now()
        hidePeer(other)
        // The hidden phone can be restored. The Mac must never become a send target.
        precondition(supportedRecipients == [other] && visiblePeers.isEmpty)
        let missingPipe = Pipe(); input = missingPipe.fileHandleForWriting
        send(to: mac)
        send(to: other)
        peers = [peer, other]
        precondition(visiblePeers == [peer])
        peers = []
        send(to: peer)
        precondition(selectedFiles == [second])
        let missingCommands = try readCommands(missingPipe)
        precondition(missingCommands.isEmpty)
        hiddenDevices = HiddenDevices()

        peers = [peer]; lastPeerUpdate = .now()
        transfers = [Transfer(id: "incoming", direction: "receive", state: "transferring")]
        precondition(!canSend(to: peer))
        transfers = []
        lastPeerUpdate = .now() - .seconds(7)
        let stalePipe = Pipe(); input = stalePipe.fileHandleForWriting
        send(to: peer)
        let staleCommands = try readCommands(stalePipe)
        precondition(staleCommands.isEmpty && selectedFiles == [second])

        for selectsDuringTransfer in [false, true] {
            for state in ["declined", "failed", "cancelled", "complete"] {
                outgoing = []; transfers = []; selectedFiles = []
                addFiles([first]); selectPeer()
                let pipe = Pipe()
                input = pipe.fileHandleForWriting
                send(to: peer)
                let id = outgoing.first!.id
                precondition(selectedFiles.isEmpty, "Started files must leave the selection")
                precondition(recipientFiles == [first], "Progress must retain the original batch")
                let commands = try readCommands(pipe)
                precondition(commands.first?["paths"] as? [String] == [first.path])

                // New files may arrive from Finder while the first transfer is active.
                if selectsDuringTransfer { addFiles([second]) }
                precondition(recipientFiles == [first])
                updateTransfer(["id": id, "state": state])
                if selectsDuringTransfer {
                    precondition(selectedFiles == [second], "A terminal event must preserve later selections")
                } else {
                    addFiles([second])
                    precondition(recipientFiles == [second])
                }
                if selectsDuringTransfer {
                    precondition(recipientFiles == [first], "Keep the finished transfer visible")
                }
                addFiles([third])
                precondition(outgoing.isEmpty)
                precondition(Set(selectedFiles) == Set([second, third]))
                precondition(!recipientFiles.contains(first), "Finished files must not reappear")

                selectPeer()
                let nextPipe = Pipe()
                input = nextPipe.fileHandleForWriting
                send(to: peer)
                let nextCommands = try readCommands(nextPipe)
                let paths = nextCommands.first?["paths"] as! [String]
                precondition(Set(paths) == Set([second.path, third.path]), "Only new files may be sent")
            }
        }

        // A failure to submit the command must also consume the attempted batch.
        outgoing = []; transfers = []; selectedFiles = []
        addFiles([first]); selectPeer(); input = nil
        developerTrace.start()
        send(to: peer)
        precondition(outgoingTransfers.first?.state == "failed")
        precondition(developerTrace.report.contains("T1  send_failed  commandDelivery"))
        precondition(developerTrace.report.contains("T1  transfer  send  failed"))
        developerTrace.stop()
        precondition(selectedFiles.isEmpty)
        precondition(recipientFiles == [first])
        addFiles([second])
        precondition(recipientFiles == [second])

        // Before sending, adding and deduplicating a multi-file batch still works.
        addFiles([second, third, URL(string: "https://example.com/file")!])
        precondition(Set(selectedFiles) == Set([second, third]))
        selectPeer(); engineReady = false
        send(to: peer)
        precondition(Set(selectedFiles) == Set([second, third]), "An unavailable service must preserve unsubmitted files")

        for state in ["declined", "failed"] {
            cancelOutgoingRetry(); outgoing = []; transfers = []; selectedFiles = []
            addFiles([first]); selectPeer()
            let initialPipe = Pipe()
            input = initialPipe.fileHandleForWriting
            send(to: peer)
            let previousID = outgoing.first!.id
            _ = try readCommands(initialPipe)
            addFiles([second])
            updateTransfer(["id": previousID, "state": state])

            // A same-named device must never receive the retry by mistake.
            peers = [Peer(id: "different-phone", name: peer.name, brand: peer.brand, kind: peer.kind)]
            let retryPipe = Pipe()
            input = retryPipe.fileHandleForWriting
            retryOutgoing(outgoing.first!.id)
            precondition(pendingRetryIDs == [previousID])
            retryOutgoing(outgoing.first!.id) // Double clicks must not create another request.
            attemptOutgoingRetry()
            precondition(outgoing.first?.id == previousID)

            // A newly discovered route for the original identity can proceed.
            peers = [Peer(id: peer.id, name: "Refreshed phone", brand: peer.brand, kind: peer.kind)]
            lastPeerUpdate = .now()
            attemptOutgoingRetry()
            precondition(pendingRetryIDs.isEmpty)
            precondition(outgoing.first?.id != previousID)
            precondition(outgoing.first?.peer.name == "Refreshed phone")
            precondition(outgoing.first?.files == [first])
            precondition(selectedFiles == [second], "Retry must preserve the next selection")
            precondition(outgoingTransfers.first?.state == "preparing")
            retryOutgoing(outgoing.first!.id) // An active retry must not be duplicated either.
            let commands = try readCommands(retryPipe)
            let sends = commands.filter { $0["command"] as? String == "send" }
            precondition(sends.count == 1)
            precondition(sends[0]["paths"] as? [String] == [first.path])
            precondition(sends[0]["peer"] as? String == peer.id)
            precondition(sends[0]["request_id"] as? String == outgoing.first?.id)

            // A second failure may be retried; cancelling discovery stops it.
            updateTransfer(["id": outgoing.first!.id, "state": state])
            peers = [] // Exercise cancellation while rediscovery is still pending.
            let cancelledPipe = Pipe()
            input = cancelledPipe.fileHandleForWriting
            retryOutgoing(outgoing.first!.id)
            precondition(!pendingRetryIDs.isEmpty)
            cancelOrCloseRecipients()
            precondition(pendingRetryIDs.isEmpty)
            peers = [peer]; lastPeerUpdate = .now()
            attemptOutgoingRetry()
            let cancelledCommands = try readCommands(cancelledPipe)
            precondition(!cancelledCommands.contains { $0["command"] as? String == "send" })

            // Selecting new files abandons the retry of the previous batch.
            input = FileHandle.nullDevice
            peers = []
            retryOutgoing(outgoing.first!.id)
            precondition(!pendingRetryIDs.isEmpty)
            addFiles([third])
            precondition(pendingRetryIDs.isEmpty && outgoing.isEmpty)
            precondition(Set(selectedFiles) == Set([second, third]))
            input = nil
        }

        func lyraRoute(_ id: String, medium: String, rank: String, group: String = "tablet") -> Peer {
            Peer(advertisement: ["id": id, "name": "Xiaomi", "brand": "Xiaomi", "kind": "tablet",
                                 "lyra_group": group, "lyra_medium": medium, "lyra_rank": rank])!
        }
        let medium128 = lyraRoute("lyra:128", medium: "128", rank: "1")
        let medium256 = lyraRoute("lyra:256", medium: "256", rank: "0")
        let promoted128 = lyraRoute(medium128.id, medium: "128", rank: "0")
        let demoted256 = lyraRoute(medium256.id, medium: "256", rank: "1")
        let unrelated = lyraRoute("lyra:other", medium: "256", rank: "0", group: "other-tablet")
        outgoing = []; transfers = []; selectedFiles = []
        addFiles([first]); peers = [medium128, mac, medium256]; lastPeerUpdate = .now()
        let lyraPipe = Pipe(); input = lyraPipe.fileHandleForWriting
        precondition(visiblePeers == [medium256] && !peerIsAmbiguous(medium256) && !canSend(to: mac))
        precondition(savePeerName("Work tablet", for: medium256))
        peers = [medium128]
        precondition(peerTitle(medium128) == "Work tablet")
        peers = [medium128, medium256]
        precondition(savePeerName("", for: medium256))
        peers = [promoted128, demoted256]
        precondition(visiblePeers == [promoted128])
        send(to: medium256) // A stale click must not send to the new representative.
        precondition(outgoing.isEmpty)
        send(to: promoted128)
        let firstLyraID = outgoing[0].id

        peers = [medium128, medium256, unrelated]
        precondition(Set(visiblePeers.map(\.id)) == [medium128.id, unrelated.id])
        precondition(visiblePeers.contains(promoted128) && peerIsAmbiguous(promoted128) && !canSend(to: medium256))
        peers = [medium256, unrelated]
        precondition(Set(visiblePeers.map(\.id)) == [medium128.id, unrelated.id])
        reselectOutgoing(firstLyraID, to: medium256)
        precondition(outgoing[0].id == firstLyraID)
        lastPeerUpdate = .now() - .seconds(7)
        expirePeerUpdates()
        precondition(visiblePeers == [promoted128])
        updateTransfer(["id": firstLyraID, "state": "failed"])
        peers = [medium256, unrelated]; lastPeerUpdate = .now()
        attemptOutgoingRetry()
        precondition(outgoing[0].id == firstLyraID && pendingRetryIDs.isEmpty)
        retryOutgoing(firstLyraID)
        peers = [medium256, unrelated]; lastPeerUpdate = .now()
        attemptOutgoingRetry()
        precondition(outgoing[0].id == firstLyraID && pendingRetryIDs == [firstLyraID])
        peers = [medium128, medium256]; lastPeerUpdate = .now()
        attemptOutgoingRetry()
        let retryLyraID = outgoing[0].id
        precondition(retryLyraID != firstLyraID && outgoing[0].peer.id == medium128.id)

        updateTransfer(["id": retryLyraID, "state": "failed"])
        peers = [medium256, unrelated]; lastPeerUpdate = .now()
        precondition(reselectionPeer(for: retryLyraID) == medium256)
        reselectOutgoing(retryLyraID, to: unrelated)
        precondition(outgoing[0].id == retryLyraID)
        reselectOutgoing(retryLyraID, to: medium256)
        precondition(outgoing.count == 1 && outgoing[0].peer.id == medium256.id)
        updateTransfer(["id": outgoing[0].id, "state": "complete"])
        peers = [medium128]; lastPeerUpdate = .now()
        precondition(visiblePeers == [medium256] && !canSend(to: medium128) && outgoingComplete)
        let lyraSends = try readCommands(lyraPipe).filter { $0["command"] as? String == "send" }
        precondition(lyraSends.compactMap { $0["peer"] as? String } == [medium128.id, medium128.id, medium256.id])
        precondition(lyraSends.allSatisfy { $0["paths"] as? [String] == [first.path] })
    }
}

let testApp = NSApplication.shared
// The application delegate is never installed: no engine, Bluetooth or updater.
defer { selectionTestDefaults.removePersistentDomain(forName: CommandLine.arguments[2]) }
try AppModel().exerciseOutgoingSelection()
AppModel().exerciseFailureTrace()
try AppModel().exerciseCombinedReport()
print("Outgoing selection regression scenarios passed")
