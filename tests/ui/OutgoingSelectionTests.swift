// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors
// Appended to a disposable production-host copy by test_outgoing_selection.py.

extension AppModel {
    func exerciseOutgoingSelection() throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        let first = folder.appendingPathComponent("前回.txt")
        let second = folder.appendingPathComponent("今回.pdf")
        let third = folder.appendingPathComponent("追加.png")
        for file in [first, second, third] { try Data("selection fixture".utf8).write(to: file) }
        let peer = Peer(id: "mock-phone", name: "Test phone", brand: "OPPO", kind: .phone)

        // ZIP uses the white page with a dark zipper. Other archives keep the gray page.
        let iconTypes: [(String, FileIcons.Kind)] = [
            ("docx", .document), ("pptx", .presentation), ("xlsx", .spreadsheet),
            ("pdf", .pdf), ("mp4", .video), ("mp3", .audio), ("java", .generic),
            ("jpg", .image), ("zip", .zip), ("7z", .archive)
        ]
        var icons = Set<ObjectIdentifier>()
        for (ext, expected) in iconTypes {
            precondition(FileIcons.kind(extension: ext, type: nil) == expected)
            let icon = FileIcons.image(for: folder.appendingPathComponent("Example." + ext.uppercased()))
            precondition(icon.isValid && icon.size == NSSize(width: 24, height: 24))
            icons.insert(ObjectIdentifier(icon))
        }
        let folderIcon = FileIcons.image(for: folder)
        precondition(folderIcon.isValid && folderIcon.size == NSSize(width: 24, height: 24))
        icons.insert(ObjectIdentifier(folderIcon))
        precondition(icons.count == iconTypes.count + 1)
        precondition(FileIcons.kind(extension: "", type: .zip) == .zip)
        precondition(FileIcons.kind(extension: "rar", type: .zip) == .archive)
        precondition(FileIcons.kind(extension: "apk", type: .archive) == .generic)
        precondition(FileIcons.kind(extension: "", type: .image) == .image)
        precondition(FileIcons.kind(extension: "unknown", type: nil) == .generic)
        precondition(FileIcons.image(for: first) === FileIcons.image(for: folder.appendingPathComponent("a.docx")))

        // A Union-only observation offers no route and cannot silently send
        // a file. A normal recipient takes priority and a closed chooser resets it.
        xiaomiUnionVisible = true
        nearbyBrands = ["iQOO", "REDMI", "POCO", "unknown", "iQOO"]
        precondition(discoveryBrands == ["REDMI", "POCO", "iQOO"])
        precondition(showXiaomiDetection && visiblePeers.isEmpty)
        precondition(candidatePeers.isEmpty && transfers.isEmpty && outgoing.isEmpty)
        peers = [peer]
        precondition(!showXiaomiDetection && visiblePeers.count == 1 && discoveryBrands.isEmpty)
        clearPeers()
        precondition(!showXiaomiDetection && !xiaomiUnionVisible && peers.isEmpty && nearbyBrands.isEmpty)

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

        // The production host ignores beta-only preview data, even for a matching brand.
        let request = Transfer(id: UUID().uuidString, state: "request", name: "first.txt",
                               count: 2, total: 10, deviceBrand: "Xiaomi")
        let allowed = notificationsAllowed
        notificationsAllowed = true
        presentStandardOffer(request, event: ["offeredFiles": [["first.txt", 10], ["last.txt", 0]]])
        notificationsAllowed = allowed
        let banner = selectionTestNotificationRequests.last!
        precondition(banner.identifier == request.id && banner.content.categoryIdentifier == "receive")
        precondition(banner.content.body == L("Accept 2 files?", "接收 2 个文件？"))
        precondition(!banner.content.title.contains(".txt") && banner.content.userInfo["offeredFiles"] == nil)

        // The optional LAN check has no route or implicit transfer action.
        let checkPipe = Pipe()
        input = checkPipe.fileHandleForWriting
        let wasReady = engineReady
        engineReady = true
        checkVendorLAN()
        checkVendorLAN()
        precondition(checkingLAN)
        let checkCommands = try readCommands(checkPipe)
        precondition(checkCommands.count == 1 && checkCommands.first?["command"] as? String == "lan_check")
        consume(Data(#"{"event":"lan_result","codes":["lan_lyra_advertisement","lan_vivo_query","lan_honor_unavailable","private"]}"#.utf8) + Data([10]))
        precondition(!checkingLAN && !lanSummary.contains("private"))
        precondition(["Xiaomi Lyra", "vivo", "HONOR"].allSatisfy { lanSummary.contains($0) })
        precondition(candidatePeers.isEmpty && transfers.isEmpty && outgoing.isEmpty)
        let trialPipe = Pipe()
        input = trialPipe.fileHandleForWriting
        beginTrial("pair")
        guard let session = trial.session else { preconditionFailure("Trial did not begin") }
        func deliverTrial(_ fields: [String: Any]) throws {
            var packet = fields
            packet["event"] = "trial"
            if packet["session"] == nil { packet["session"] = session }
            consume(try JSONSerialization.data(withJSONObject: packet) + Data([10]))
        }
        try deliverTrial(["code":"trial_listening", "endpoint":"192.168.1.12:4056", "pin":"012345678901"])
        precondition(trial.pin == "012345678901")
        try deliverTrial(["code":"trial_timeout", "session":"stale", "finished":true])
        precondition(trial.running && !trial.endpoint.isEmpty)
        try deliverTrial(["code":"trial_compare", "prompt":"first", "check":"123456"])
        precondition(trial.pin.isEmpty && trial.endpoint.isEmpty && trial.check == "123456")
        decideTrial("first", accept: true)
        decideTrial("first", accept: true)
        precondition(trial.check.isEmpty && trial.prompt == nil)
        try deliverTrial(["code":"trial_return_offer", "prompt":"second"])
        decideTrial("first", accept: true)
        decideTrial("second", accept: false)
        try deliverTrial(["code":"trial_mac_declined", "finished":true])
        precondition(!trial.running && trial.previous == "trial_return_offer")
        beginTrial("scan")
        let scan = trial.session!
        try deliverTrial(["session":scan, "code":"union_choose", "choices":[["id":"chosen","brand":"Xiaomi","name":"Lab"]]])
        chooseTrial("not observed", send: true)
        chooseTrial("chosen", send: false)
        chooseTrial("chosen", send: true)
        stopTrial()
        precondition(!trial.running && trial.choices.isEmpty)
        let issued = try readCommands(trialPipe)
        precondition(issued.compactMap { $0["action"] as? String } == ["pair","decision","decision","scan","select","stop"])
        precondition(issued[4]["send"] as? Bool == false)
        precondition(candidatePeers.isEmpty && transfers.isEmpty && outgoing.isEmpty)
        engineReady = wasReady

        let other = Peer(id: "mock-huawei", name: "Other phone", brand: "Huawei", kind: .phone)
        // One PDF shared again gets a new staged URL. The earlier unsubmitted
        // copy must not turn this one-file handoff into a duplicate-name batch.
        let oldFolder = folder.appendingPathComponent("earlier-share")
        let newFolder = folder.appendingPathComponent("latest-share")
        for directory in [oldFolder, newFolder] { try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true) }
        let oldPath = oldFolder.appendingPathComponent("HSK5_composition_workbook.pdf")
        let newPath = newFolder.appendingPathComponent(oldPath.lastPathComponent)
        for file in [oldPath, newPath] { try Data("same shared PDF".utf8).write(to: file) }
        let oldCopy = oldPath
        // Bookmark resolution uses /private/var for the temporary-directory
        // alias on macOS. Compare URLs after the same OS normalization.
        let newCopy = try FileBookmarks.resolve(FileBookmarks.encode(newPath))
        defer { newCopy.stopAccessingSecurityScopedResource() }
        func shareURL(_ files: [URL]) throws -> URL {
            var components = URLComponents()
            components.scheme = "androp"; components.host = "share"
            components.queryItems = try files.map { URLQueryItem(name: "bookmark", value: try FileBookmarks.encode($0)) }
            return components.url!
        }
        input = FileHandle.nullDevice
        application(NSApplication.shared, open: [try shareURL([oldCopy])])
        application(NSApplication.shared, open: [try shareURL([newCopy])])
        precondition(selectedFiles == [newCopy], "A new one-file share replaces the earlier staged copy: \(selectedFiles.map(\.path)); expected \(newCopy.path); error \(error)")
        selectPeer()
        let sharedPipe = Pipe(); input = sharedPipe.fileHandleForWriting
        send(to: peer)
        let sharedCommands = try readCommands(sharedPipe).filter { $0["command"] as? String == "send" }
        precondition(sharedCommands.count == 1 && sharedCommands[0]["paths"] as? [String] == [newCopy.path])
        precondition(outgoingTransfers.first?.count == 1)
        // New handoffs replace the pending selection while preserving an
        // already-started send and all files in a single multi-file event.
        input = FileHandle.nullDevice
        application(NSApplication.shared, open: [first, second])
        precondition(Set(selectedFiles) == Set([first, second]) && outgoing.first?.files == [newCopy])
        application(NSApplication.shared, open: [third])
        precondition(selectedFiles == [third] && outgoing.first?.files == [newCopy])
        closeRecipients()
        outgoing = []; transfers = []; selectedFiles = []

        // A real Services pasteboard carries every selected original URL. The
        // policy belongs to the batch, including later recipients and retries.
        let originals = NSPasteboard.withUniqueName()
        defer { originals.releaseGlobally() }
        precondition(originals.writeObjects([first, second].map { $0 as NSURL }))
        var serviceError: NSString?
        input = FileHandle.nullDevice
        addFiles([third]) // A previous unsubmitted selection is replaced too.
        sendOriginalFiles(originals, userData: nil, error: &serviceError)
        precondition(serviceError == nil && Set(selectedFiles) == Set([first, second]))
        peers = [peer, other]; engineReady = true; lastPeerUpdate = .now
        let originalsPipe = Pipe(); input = originalsPipe.fileHandleForWriting
        send(to: peer)
        let originalID = outgoing[0].id
        addFiles([third])
        send(to: other)
        updateTransfer(["id": originalID, "state": "failed"])
        retryOutgoing(originalID)
        peers = [peer, other]; lastPeerUpdate = .now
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
        peers = [peer]; lastPeerUpdate = .now
        let retryBatchPipe = Pipe(); input = retryBatchPipe.fileHandleForWriting
        retryOutgoing(firstID)
        peers = [peer]; lastPeerUpdate = .now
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
        peers = [later]; lastPeerUpdate = .now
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
        addFiles([second]); peers = [peer, other]
        hidePeer(other)
        let missingPipe = Pipe(); input = missingPipe.fileHandleForWriting
        send(to: other)
        peers = []
        send(to: peer)
        precondition(selectedFiles == [second])
        let missingCommands = try readCommands(missingPipe)
        precondition(missingCommands.isEmpty)
        hiddenDevices = HiddenDevices()

        peers = [peer]; lastPeerUpdate = .now
        transfers = [Transfer(id: "incoming", direction: "receive", state: "transferring")]
        precondition(!canSend(to: peer))
        transfers = []
        lastPeerUpdate = .now.advanced(by: .seconds(-7))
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
        send(to: peer)
        precondition(outgoingTransfers.first?.state == "failed")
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
            lastPeerUpdate = .now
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
            peers = [peer]; lastPeerUpdate = .now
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
    }
}

let testApp = NSApplication.shared
// The application delegate is never installed: no engine, Bluetooth or updater.
defer { selectionTestDefaults.removePersistentDomain(forName: CommandLine.arguments[2]) }
try AppModel().exerciseOutgoingSelection()
print("Outgoing selection regression scenarios passed")
