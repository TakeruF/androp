// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors
// Appended to a disposable production-host copy by test_outgoing_selection.py.

extension AppModel {
    func exerciseCombinedReport() throws {
        var failure = Transfer(id: "decline", direction: "send", state: "failed")
        failure.detail = "对方已拒绝接收文件。首次传输时，请在手机的华为分享中选择“所有人可见”。"
        precondition(failure.progress.recipientLabel(detail: failure.detail, chinese: true) == "对方已拒绝" && canRetry(failure))
        failure.detail = "The phone declined the files. For the first transfer, set Huawei Share on the phone to Everyone."
        precondition(failure.progress.recipientLabel(detail: failure.detail, chinese: false) == "Declined")
        failure.detail = "对方已取消传输。"
        precondition(failure.progress.recipientLabel(detail: failure.detail, chinese: true) == "对方已取消")
        precondition(failure.progress.recipientLabel(detail: "No response. Keep sharing open.", chinese: true) == "对方未响应")
        precondition(failure.progress.recipientLabel(detail: "传输连接超时。请检查网络。", chinese: false) == "Timed out")
        precondition(failure.progress.recipientLabel(detail: "Unknown error", chinese: true) == "发送失败")
        let defaults = selectionTestDefaults
        defaults.set(true, forKey: "developerMode")
        defer { defaults.removeObject(forKey: "developerMode") }
        let transport = UUID(), id = UUID().uuidString
        enableCombinedDiagnostics(true)
        precondition(combinedDiagnostics && developerTrace.includeLocal)
        precondition(developerTrace.detailed && developerTrace.session != nil)
        let first = developerTrace.session
        setDetailedRecording(false)
        precondition(combinedDiagnostics && !developerTrace.detailed && developerTrace.session != nil && developerTrace.session != first)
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
        setDetailedRecording(true)
        let traceSession = developerTrace.session!
        func inject(_ session: String, _ text: String) throws {
            let obj = ["event": "wire_trace", "session": session, "text": text]
            consume(try JSONSerialization.data(withJSONObject: obj) + Data([10]))
        }
        try inject("stale", "OLD")
        try inject(traceSession, "TCP10191 192.168.1.22 example.txt")
        developerTrace.mark(.prompt)
        stopDeveloperTrace()
        try inject(traceSession, "LATE")
        prepareDiagnostics(for: nil)
        let attachment = diagnosticMailItems()![1] as! URL
        precondition(attachment.pathExtension == "zip")
        precondition(developerTrace.packets.filter { $0.contains("TCP10191") }.count == 1)
        precondition(!developerTrace.packets.contains { $0.contains("OLD") || $0.contains("LATE") })
        precondition(!developerTrace.report.contains("example.txt"))
        precondition(diagnosticText.contains("TCP10191") && diagnosticText.contains("MARK  prompt"))
        let unzip = Process(), pipe = Pipe()
        unzip.executableURL = URL(fileURLWithPath: "/usr/bin/unzip")
        unzip.arguments = ["-p", attachment.path, "anDrop-report.json"]
        unzip.standardOutput = pipe
        try unzip.run()
        let contents = pipe.fileHandleForReading.readDataToEndOfFile()
        unzip.waitUntilExit()
        precondition(unzip.terminationStatus == 0 && contents == Data(diagnosticText.utf8))
        try Data("changed".utf8).write(to: attachment)
        precondition(diagnosticMailItems() == nil)
        enableCombinedDiagnostics(false)
        prepareDiagnostics(for: id)
        precondition(!diagnosticText.contains("TCP10191"))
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
        for pixels in [34, 38, 42, 44, 68, 76, 84, 88] {
            let artwork = AppArtwork.artwork(pixels: pixels)!
            precondition(artwork.width == pixels && artwork.height == pixels)
        }
        prepareRecipientPanel()
        let panel = recipientPanel!
        precondition(!panel.isVisible && panel.animationBehavior == .none)
        precondition(panel.frame.width == 460 && panel.frame.height > 200, "initial size: \(panel.frame)")
        let initialSize = panel.frame.size
        panel.setContentSize(NSSize(width: 460, height: 490))
        prepareRecipientPanel()
        precondition(panel.frame.size == initialSize && panel.frame.height < 490, "reopened: \(panel.frame), expected \(initialSize)")
        recipientPanel = nil
        let first = folder.appendingPathComponent("前回.txt")
        let second = folder.appendingPathComponent("今回.pdf")
        let third = folder.appendingPathComponent("追加.png")
        for file in [first, second, third] { try Data("selection fixture".utf8).write(to: file) }
        for brand in ["REDMI", "POCO", "OnePlus", "realme", "iQOO"] {
            precondition(BrandLogos.background(for: brand) != nil)
            precondition(BrandLogos.image(for: brand.lowercased())?.isValid == true)
        }
        for brand in ["Xiaomi", "vivo"] {
            let item = Transfer(id: "batch", direction: "receive", state: "request",
                                name: "one.txt", count: 2, total: 5, deviceBrand: brand)
            var event: [String: Any] = ["id": item.id, "state": "request", "direction": "receive",
                                        "device_brand": brand, "count": 2, "total": 5,
                                        "offeredFiles": [["one.txt", 3], ["two.pdf", 2]]]
            let json = try JSONSerialization.data(withJSONObject: event)
            let decoded = try JSONSerialization.jsonObject(with: json) as! [String: Any]
            let offer = ReceiveOffer(event: decoded, transfer: item)
            precondition(offer.files.map(\.name) == ["one.txt","two.pdf"])
            for row: [Any] in [["../escape", 2], ["fake", 1], ["bool", true], ["double", 2.0], ["a\u{202e}b", 2]] {
                event["offeredFiles"] = [["one.txt", 3], row]
                precondition(ReceiveOffer(event: event, transfer: item).files.isEmpty)
            }
            event["offerThumbnail"] = "invalid"
            precondition(ReceiveOffer(event: event, transfer: item).thumbnail == nil)
        }
        // ZIP uses the white page with a dark zipper. Other archives keep the gray page.
        let iconTypes: [(String, FileIcons.Kind)] = [
            ("docx", .document), ("pptx", .presentation), ("xlsx", .spreadsheet),
            ("pdf", .pdf), ("mp4", .video), ("mp3", .audio), ("unknown", .generic),
            ("jpg", .image), ("zip", .zip), ("7z", .archive), ("apk", .apk),
            ("dmg", .installer), ("exe", .windows), ("ipa", .ios), ("hap", .harmony),
            ("epub", .ebook), ("java", .code), ("ttf", .font), ("vcf", .contact), ("ics", .calendar)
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
        let aliases: [(String, [String])] = [
            ("apk", ["aab", "apks", "xapk", "apkm"]), ("dmg", ["pkg"]), ("exe", ["msi"]),
            ("epub", ["mobi", "azw3"]), ("java", ["swift", "js", "py", "json"]), ("ttf", ["otf"])
        ]
        for (ext, alternatives) in aliases {
            let icon = FileIcons.image(for: folder.appendingPathComponent("Example." + ext))
            for alias in alternatives {
                precondition(FileIcons.image(for: folder.appendingPathComponent("Example." + alias)) === icon)
            }
        }
        for (ext, expected) in [("apk", FileIcons.Kind.apk), ("ipa", .ios), ("hap", .harmony), ("epub", .ebook)] {
            precondition(FileIcons.kind(extension: ext, type: .archive) == expected)
        }
        precondition(FileIcons.kind(extension: "", type: .sourceCode) == .code)
        precondition(FileIcons.kind(extension: "", type: .script) == .code)
        precondition(FileIcons.kind(extension: "", type: .font) == .font)
        precondition(FileIcons.kind(extension: "", type: .image) == .image)
        precondition(FileIcons.kind(extension: "unknown", type: nil) == .generic)
        precondition(FileIcons.image(for: first) === FileIcons.image(for: folder.appendingPathComponent("a.docx")))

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
        updateTransfer(["id": firstLyraID, "state": "connecting", "xiaomi_guest_fallback": true])
        updateTransfer(["id": firstLyraID, "state": "waiting"])
        precondition(transfers.first { $0.id == firstLyraID }?.xiaomiGuestFallback == true)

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
        precondition(transfers.first { $0.id == retryLyraID }?.xiaomiGuestFallback == nil)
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

// The same model and command pipe as an ordinary Finder send. No devices,
// diagnostics session, command-line beta flags or networking are involved.
extension AppModel {
    func exerciseVivoSuitePicker() throws {
        let pipe = Pipe()
        input = pipe.fileHandleForWriting
        engineReady = true
        destinationReady = true
        let url = URL(fileURLWithPath: CommandLine.arguments[1]).deletingLastPathComponent().appendingPathComponent("test.txt")
        try Data("anDrop fixture".utf8).write(to: url)
        addFiles([url])
        showRecipients()
        developerTrace.start()
        precondition(vivoDiagnosticState == .picker)
        let id = "vivo:" + String(repeating: "c", count:32)
        let row = ["id":id, "name":"iQOO 13", "address":"192.168.2.3", "kind":"phone", "brand":"vivo"]
        let huawei = ["id":"huawei:test", "name":"Pura", "brand":"Huawei", "kind":"phone"]
        func inject(_ event: [String:Any]) throws {
            consume(try JSONSerialization.data(withJSONObject: event) + Data([10]))
        }
        try inject(["event":"peers", "peers":[huawei,row]])
        precondition(visiblePeers.count == 1 && !visiblePeers[0].isVivoSuite)
        var badRow = row
        badRow["id"] = "vivo:invalid"
        try inject(["event":"peers", "peers":[huawei], "vivo_requests":[badRow]])
        precondition(visiblePeers.count == 1 && developerTrace.report.contains("lan_vivo_ui_invalid"))
        var unnamed = row
        unnamed["id"] = "vivo:" + String(repeating: "d", count:32)
        unnamed["address"] = "192.168.2.4"
        unnamed["name"] = "\u{202E}\n"
        try inject(["event":"peers", "peers":[huawei], "vivo_requests":[row, unnamed]])
        precondition(visiblePeers.count == 3 && visiblePeers.contains { $0.name == "vivo" })
        precondition(developerTrace.report.contains("lan_vivo_ui_2"))
        try inject(["event":"peers", "peers":[huawei], "vivo_requests":[row]])
        try inject(["event":"peers", "peers":[huawei], "vivo_requests":[row]])
        precondition(developerTrace.report.components(separatedBy:"lan_vivo_ui_1").count == 2)
        precondition(visiblePeers.count == 2)
        precondition(vivoDiagnosticState == .candidate)
        precondition(developerTrace.report.contains("DISCOVERY  vivo PC Suite  phone"))
        precondition(!developerTrace.report.contains("192.168.2.3"))
        precondition(!developerTrace.report.contains("iQOO 13"))
        let peer = visiblePeers.first(where: \.isVivoSuite)!
        precondition(canSend(to:peer) && peerTitle(peer) == "iQOO 13")
        try inject(["event":"peers", "peers":[huawei]])
        precondition(developerTrace.report.contains("lan_vivo_ui_0"))
        precondition(!canSend(to:peer))
        send(to:peer)
        precondition(outgoing.isEmpty)
        try inject(["event":"peers", "peers":[], "vivo_requests":[row]])
        send(to:peer)
        precondition(outgoing.count == 1 && outgoing[0].peer == peer)
        let first = outgoing[0].id
        try inject(["event":"diagnostic", "transfer_id":first, "direction":"send", "detail":"vivo_timeout", "phase":"vivo_receipt"])
        let sendReceipt = developerTrace.lastVivoStage!
        precondition(sendReceipt.vivoStageTitle != nil && !sendReceipt.vivoAdvisoryReceipt)
        var receiveReceipt = sendReceipt
        receiveReceipt.direction = "receive"
        precondition(receiveReceipt.vivoAdvisoryReceipt && receiveReceipt.vivoStageTitle != sendReceipt.vivoStageTitle)
        updateTransfer(["id":first, "state":"failed"])
        retryOutgoing(first)
        precondition(outgoing.isEmpty && selectedFiles == [url] && !canSend(to:peer))
        closeRecipients()
        input = nil
        try pipe.fileHandleForWriting.close()
        let commands = try pipe.fileHandleForReading.readDataToEndOfFile().split(separator:10).map {
            try JSONSerialization.jsonObject(with: Data($0)) as! [String:Any]
        }
        let sends = commands.filter { $0["command"] as? String == "send" }
        precondition(sends.count == 1 && sends[0]["vivo_confirmed"] as? Bool == true)
        precondition(sends[0]["peer"] as? String == id && sends[0]["paths"] as? [String] == [url.path])
        precondition(!(sends[0]["peer_label"] as! String).contains("192.168.2.3"))
        precondition(!commands.contains(where: { $0["command"] as? String == "vivo_request" }))
    }
}
try AppModel().exerciseVivoSuitePicker()
