// SPDX-License-Identifier: GPL-3.0-only
// Appended to a temporary beta host with simulated radio and IPC boundaries.

// Pure request checks also run without the application or a notification center.
private func testReceiveOfferFiles() throws {
    let id = UUID().uuidString
    var transfer = Transfer(id: id, state: "request", name: "a.txt", count: 2, total: 10, deviceBrand: "Xiaomi")
    let json = #"{"state":"request","direction":"receive","device_identifier":"","transport_identifier":"","device_brand":"Xiaomi","name":"a.txt","count":2,"total":10,"offeredFiles":[["a.txt",10],["末尾.jpg",0]]}"#
    var event = try JSONSerialization.jsonObject(with: Data(json.utf8)) as! [String: Any]
    event["id"] = id
    func files(_ overrides: [String: Any] = [:]) -> [ReceiveOffer.File] {
        ReceiveOffer.checkedFiles(event.merging(overrides) { _, v in v }, for: transfer)
    }
    precondition(files() == [.init(name: "a.txt", bytes: 10), .init(name: "末尾.jpg", bytes: 0)])
    precondition(files(["offeredFiles": [["a.txt", 10], ["other.pdf", 0]]]).last?.name == "other.pdf")
    precondition(files(["offeredFiles": [["a.txt", 9], ["末尾.jpg", 1]]]).map(\.bytes) == [9, 1])
    let size = ByteCountFormatter.string(fromByteCount: 10, countStyle: .file)
    precondition(transfer.offerQuestion.contains(fileCountLabel(2)) && transfer.offerQuestion.contains(size))
    precondition(!transfer.offerQuestion.contains("a.txt") && !transfer.offerQuestion.contains("末尾"))
    let history = try JSONEncoder().encode(transfer)
    precondition(!String(decoding: history, as: UTF8.self).contains("末尾") && transfer.paths.isEmpty)
    for value in ["false", "0.0", "0e0", "9223372036854775808", "null"] {
        let raw = json.replacingOccurrences(of: ",0]]", with: ",\(value)]]")
        var invalid = try JSONSerialization.jsonObject(with: Data(raw.utf8)) as! [String: Any]
        invalid["id"] = id
        precondition(ReceiveOffer.checkedFiles(invalid, for: transfer).isEmpty)
    }
    for change: [String: Any] in [
        ["id": "other"], ["state": "failed"], ["direction": "send"], ["device_brand": "Huawei"],
        ["transport_identifier": "ble"], ["device_identifier": "other"], ["name": "other"],
        ["count": 2.0], ["count": true], ["total": 10.0], ["total": "10"], ["total": -1],
        ["offeredFiles": NSNull()], ["offeredFiles": [["a.txt", 10]]],
        ["offeredFiles": [["other", 10], ["a.txt", 0]]], ["offeredFiles": [["a.txt", 9], ["b", 0]]],
        ["offeredFiles": [["a.txt", 10], ["b", 1]]], ["offeredFiles": [["a.txt", 10], ["b", 0, 0]]],
        ["offeredFiles": [["a.txt", 10], ["b", false]]], ["offeredFiles": [["a.txt", 10], ["b", 0.0]]],
        ["offeredFiles": [["a.txt", 10], ["b", "0"]]], ["offeredFiles": [["a.txt", 11], ["b", -1]]]
    ] { precondition(files(change).isEmpty) }
    for name in ["", " ", ".", "..", "a/b", "a\\b", "a:b", "x\n2.", "a\u{0}", "a\u{2028}b", "a\u{2029}", "\u{034f}",
                 "photo\u{202e}gpj.exe", "a\u{2066}b", "a\u{200b}", String(repeating: "字", count: 81)] {
        precondition(files(["offeredFiles": [["a.txt", 10], [name, 0]]]).isEmpty)
    }
    func confirmation(_ rows: [[Any]], first: String = "a.txt", brand: String = "Xiaomi", total: Int = 10) -> [ReceiveOffer.File] {
        let t = Transfer(id: id, state: "request", name: first, count: rows.count, total: Int64(total), deviceBrand: brand)
        let fields: [String: Any] = ["device_brand": brand, "name": first, "count": rows.count, "total": total, "offeredFiles": rows]
        return ReceiveOffer.checkedFiles(event.merging(fields) { _, v in v }, for: t, forConfirmation: true)
    }
    let line = "文\u{2028}件.txt", quoted = "文[Unicode: U+2028]件.txt"
    let rows: [[Any]] = [[line, 5], ["文[U+2028]件.txt", 1], ["\u{FE0F}", 0], ["\u{3164}", 2], ["a\u{2029}b", 2], ["後.pdf", 0]]
    let labels = confirmation(rows, first: line)
    precondition(labels.map(\.name) == [quoted, "文[U+2028]件.txt", "[Unicode: U+FE0F]", "[Unicode: U+3164]", "a[Unicode: U+2029]b", "後.pdf"])
    precondition(labels.map(\.bytes) == [5, 1, 0, 2, 2, 0])
    precondition(confirmation(rows, first: quoted).isEmpty && confirmation(rows, first: line, total: 11).isEmpty)
    precondition(confirmation(rows, first: line, brand: "Huawei").isEmpty)
    precondition(confirmation([], total: 0).isEmpty && confirmation([[line, 10]], first: line).isEmpty)
    for name in ["", " ", "\u{3000}", "\u{2028}", "\u{034F}", quoted, "a/\(line)", "a\\\(line)", "a:\(line)",
                 "\n\(line)", "\u{85}\(line)", "\u{200B}\(line)", "\(line)\u{202E}", "\(line)\u{2066}"] {
        precondition(confirmation([["a.txt", 10], [name, 0]]).isEmpty)
    }
    let boundary = String(repeating: "字", count: 79) + "\u{2028}"
    precondition(confirmation([["a.txt", 10], [boundary, 0]]).last?.name.hasSuffix("[Unicode: U+2028]") == true)
    precondition(confirmation([["a.txt", 10], [boundary + "x", 0]]).isEmpty)
    let blank: [[Any]] = [["a.txt", 10], ["\u{3000}", 0], ["   ", 0]]
    #if VENDOR_BETA
    precondition(confirmation(rows, first: line, brand: "vivo") == labels)
    precondition(confirmation(blank, brand: "vivo").map(\.name) == ["a.txt", "[Unicode: U+3000]", String(repeating: "[Unicode: U+0020]", count: 3)])
    precondition(confirmation([["a.txt", 10], ["\t", 0]], brand: "vivo").isEmpty)
    #else
    precondition(confirmation(blank, brand: "vivo").isEmpty)
    #endif
    let long = String(repeating: "字", count: 80)
    precondition(files(["offeredFiles": [["a.txt", 10], [long, 0]]]).last?.name == long)
    event["offeredFiles"] = nil
    precondition(files().isEmpty && transfer.firstFileSummary.contains("a.txt"))
    transfer.count = 1
    precondition(files(["count": 1, "offeredFiles": [["a.txt", 10]]]).isEmpty)
    precondition(transfer.firstFileSummary.contains("a.txt"))
    transfer.name = "../unsafe"
    precondition(!transfer.firstFileSummary.contains("unsafe"))
    transfer.name = "a.txt"
    transfer.total = 0
    func batch(_ count: Int) -> [ReceiveOffer.File] {
        transfer.count = count
        return files(["count": count, "total": 0, "offeredFiles": Array(repeating: ["a.txt", 0] as [Any], count: count)])
    }
    precondition(batch(256).count == 256 && batch(257).isEmpty)
    transfer.count = 2
    func sizes(_ n: Int, _ tail: Int) -> [ReceiveOffer.File] {
        transfer.total = Int64(n)
        return files(["count": 2, "total": n, "offeredFiles": [["a.txt", n], ["b", tail]]])
    }
    let limit = 16 * 1_024 * 1_024 * 1_024
    precondition(sizes(limit, 0).count == 2 && sizes(limit + 1, 0).isEmpty)
    transfer.deviceBrand = "vivo"
    event["device_brand"] = "vivo"
    #if VENDOR_BETA
    precondition(transfer.offerQuestion.contains("30") && !transfer.offerQuestion.contains("a.txt"))
    precondition(sizes(Int.max, 0).count == 2 && sizes(Int.max, 1).isEmpty)
    transfer.total = 0
    precondition(batch(10_000).count == 10_000 && batch(10_001).isEmpty)
    transfer.count = 1_000
    let large = [["a.txt", 0] as [Any]] + Array(repeating: [long, 0] as [Any], count: 999)
    precondition(files(["count": 1_000, "total": 0, "offeredFiles": large]).isEmpty)
    transfer.count = 3
    transfer.total = 2
    let same: [String: Any] = ["count": 3, "total": 2, "offeredFiles": [["a.txt", 0], ["a.txt", 1], ["a.txt", 1]]]
    precondition(files(same).map(\.bytes) == [0, 1, 1])
    for state in ["transferring", "cancelled", "declined", "failed", "complete"] {
        transfer.state = state
        precondition(files(same).isEmpty)
    }
    let start = event.merging(["state": "transferring"]) { _, v in v }
    for (reason, expected) in [("Not enough free disk space.", "Not enough free disk space."),
                               ("磁盘空间不足。", "磁盘空间不足。"),
                               ("The connection timed out. Keep sharing open on the other device and try again.", "The connection timed out."),
                               ("Could not receive the files. Keep sharing open on the other device and try again.", "")] {
        var t = Transfer(id: id, state: "transferring", count: 2, deviceBrand: "vivo")
        t.updateVivoSave(start, language: "en")
        t.state = "failed"
        let record: [String: Any] = ["path": "/synthetic", "bytes": 0, "sha256": String(repeating: "0", count: 64)]
        var end = event
        end["count"] = nil
        end["state"] = "failed"
        end["files"] = [record]
        end["detail"] = reason
        t.updateVivoSave(end, language: "en")
        let saved = savedFilesMessage(saved: 1, total: 2, language: "en")
        precondition(t.savedCount == 1 && t.detail == saved + (expected.isEmpty ? "" : "\n" + expected))
    }
    #else
    precondition(sizes(10, 0).isEmpty)
    #endif
}

extension AppModel {
    func testBetaReceiver() {
        try! testReceiveOfferFiles()
        customSharingName = "Lab"
        destination = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask)[0].path
        destinationReady = true
        serviceReady = true
        engineReady = true
        otherReceiverRunning = true
        reconcileBetaReceiver()
        precondition(!receiving && !advertising && starts == 0)
        vendorSession.select(.vivo)
        precondition(beginVendorCheck(phone: "192.0.2.1", opening: true) != nil)
        precondition(!vendorSession.running && !vendorSession.report.contains("192.0.2.1"))
        vendorSession.select(.honor)
        precondition(beginVendorCheck(phone: nil) != nil)
        otherReceiverRunning = false
        reconcileBetaReceiver()
        precondition(receiving && advertising && starts == 1)
        testVivoMenu()
        testVivoPortHelp()
        testHonorMenu()
        testLANSignals()
        try! testVivoOutboundPicker()
        testLyraReselection()
        precondition(beginVendorCheck(phone: nil) == nil)
        precondition(vendorSession.radio.running && !advertising)

        // A synchronous onStop and a late callback must both keep the radio off.
        let lateStop = vendorSession.radio.onStop
        otherReceiverRunning = true
        reconcileBetaReceiver()
        lateStop?()
        precondition(!vendorSession.radio.running && !advertising && !receiving && starts == 1)
        precondition(enabledCommands == [true, false])
        beginTrial("scan")
        precondition(!trial.running && trial.code == "trial_conflict" && actions.isEmpty)
        otherReceiverRunning = false
        reconcileBetaReceiver()
        reconcileBetaReceiver()
        precondition(receiving && advertising && starts == 2)

        // A new app can launch before the next environment poll.
        precondition(beginVendorCheck(phone: nil) == nil)
        otherReceiverRunning = true
        vendorSession.stop()
        beginTrial("pair")
        precondition(!advertising && starts == 2 && !trial.running && actions.isEmpty)
        reconcileBetaReceiver()
        otherReceiverRunning = false
        reconcileBetaReceiver()
        beginTrial("scan")
        precondition(trial.running && actions == ["scan"])
        trial.consume(["session": trial.session!, "code": "union_choose",
                       "choices": [["id": "id", "name": "Sample", "brand": "vivo"]]])
        otherReceiverRunning = true
        chooseTrial("id", send: true)
        precondition(!trial.running && trial.code == "trial_conflict" && actions == ["scan", "stop"])

        // Do not turn off the engine mid-transfer. Do stop advertising.
        transfers = [Transfer(id: "active", state: "transferring")]
        let previous = enabledCommands
        reconcileBetaReceiver()
        precondition(!advertising && receiving && enabledCommands == previous)
        transfers = []
        reconcileBetaReceiver()
        precondition(!receiving && enabledCommands == previous + [false])
        otherReceiverRunning = false
        reconcileBetaReceiver()
        precondition(advertising && starts == 4)
        beginTrial("scan")
        stopTrial(keepResult: true)
        precondition(!trial.running && trial.report.split(separator: "\n")[0].hasSuffix("union_scanning > trial_stopped"))
        stopTrial()
        precondition(trial.report.isEmpty)
        for sample in TrialSample.allCases {
            beginTrial("scan")
            trial.consume(["session": trial.session!, "code": "union_choose",
                           "choices": [["id": "chosen", "name": "private", "brand": "vivo"]]])
            chooseTrial("chosen", send: true, sample: sample)
            precondition(trial.sample == sample && !sample.filenames.isEmpty)
            precondition(sentSamples.last == sample.rawValue)
            let id = trial.session!
            trial.consume(["session": id, "code": "union_lan_thumbnail"])
            precondition(trial.phase.key == "offer")
            trial.consume(["session": id, "code": "union_lan_declined", "finished": true])
            precondition(trial.report.contains("sample=" + sample.rawValue))
            precondition(!trial.report.contains("private") && !trial.report.contains(id))
        }
        stopTrial()

        for opening in [false, true] {
            beginTrial("nearby")
            let id = trial.session!
            precondition(trial.code == "nearby_scanning" && actions.last == "nearby")
            trial.consume(["session": id, "code": "nearby_choose",
                           "choices": [["id": "device", "name": "private", "brand": "Huawei",
                                        "opening": opening ? "yes" : "no"]]])
            chooseTrial("device", send: true)
            checkHuawei("not-selected", opening: false)
            if !opening { checkHuawei("device", opening: true) }
            precondition(actions.last == "nearby" && trial.choices.count == 1)
            checkHuawei("device", opening: opening)
            precondition(actions.last == "nearby_select" && trial.choices.isEmpty)
            trial.consume(["session": id, "code": "nearby_profile_ready", "finished": true])
            stopTrial()
        }

        // Cancel normally, then cancel on sleep. Only the former may resume.
        precondition(beginVendorCheck(phone: nil) == nil)
        vendorSession.stop()
        vendorSession.stop()
        precondition(advertising && starts == 5)
        precondition(beginVendorCheck(phone: nil) == nil)
        sleeping()
        precondition(observerSleep == [true])
        precondition(diagnostics.events.contains { $0.hostState?.asleep == true })
        precondition(!advertising && starts == 5 && !vendorSession.running)
        precondition(vendorSession.result?.mode == "honor_ble")
        precondition(vendorSession.result?.host.contains { $0.code == "stop_sleep" } == true)
        beginTrial("scan")
        precondition(!trial.running && trial.code == "trial_busy")
        asleep = false
        advertise()
        precondition(advertising && starts == 6)
        precondition(beginVendorCheck(phone: nil) == nil)
        terminating = true
        vendorSession.stop()
        precondition(!advertising && starts == 6)
        try! testDiagnosticCapture()
        print("Beta receiver lifecycle passed")
    }
}

extension AppModel {
    func testVivoOutboundPicker() throws {
        // Only window visibility is simulated. Real beta discovery events pass
        // through consume(), selection, and the ordinary Send Files action.
        let path = URL(fileURLWithPath: CommandLine.arguments[1]).appendingPathComponent("vivo-picker.json")
        let traces = try JSONSerialization.jsonObject(with: Data(contentsOf: path)) as! [[[String: Any]]]
        precondition(traces.count == 7)
        pickerVisible = true
        let originalTrust = trustedOnly
        trustedOnly = false
        let file = URL(fileURLWithPath: "/tmp/not-opened.pdf")
        selectedFiles = [file]
        defer {
            resetVivoRequest()
            pickerVisible = false
            selectedFiles = []
            trustedOnly = originalTrust
            clearPeers()
        }
        let before = commandCount
        let unknown = Peer(id: "abc123", name: "Unverified", brand: "vivo")
        var targets: [VivoTarget] = []
        for (index, trace) in traces.dropLast().enumerated() {
            clearPeers()
            for message in trace {
                consume(try JSONSerialization.data(withJSONObject: message) + Data([10]))
            }
            precondition(discoveryBrands == ["vivo"] && lanDiscoveryHint != nil)
            precondition(candidatePeers.isEmpty && visiblePeers.isEmpty && !canSend(to: unknown))
            send(to: unknown)
            precondition(commandCount == before && selectedFiles == [file] && outgoing.isEmpty && transfers.isEmpty)
            precondition(vivoTargets.count == (index % 3 == 1 ? 0 : 1))
            targets.append(contentsOf: vivoTargets)
        }
        precondition(targets.count == 4 && targets.map(\.tablet) == [false, false, true, true])
        let panel = NSHostingView(rootView: RecipientView(model: self))
        precondition(panel.fittingSize.width == 460 && panel.fittingSize.height > 170)
        let picked = targets.last!
        let invalid = ["id": picked.id, "kind": "tablet", "name": "Spoof\nName",
                       "brand": "vivo", "address": picked.address]
        updateVivoTargets([invalid])
        precondition(vivoTargets.isEmpty)
        for message in traces[5] {
            consume(try JSONSerialization.data(withJSONObject: message) + Data([10]))
        }
        precondition(vivoTargets == [picked])
        requestVivo(targets[0]) // A delayed click after its original candidate expired.
        precondition(commandCount == before && vivoCommands.isEmpty)
        let target = picked
        trustedOnly = true
        requestVivo(target)
        trustedOnly = false
        precondition(commandCount == before)
        requestVivo(target)
        requestVivo(target)
        precondition(commandCount == before + 1 && vivoCommands.count == 1)
        let request = vivoCommands[0]
        let attempt = vivoAttempt!
        precondition(Set(request.keys) == ["command", "id", "attempt", "confirmed"])
        precondition(request["command"] as? String == "vivo_request" && request["id"] as? String == target.id)
        precondition(request["confirmed"] as? Bool == true && request["attempt"] as? String == attempt && attempt.count == 32)
        func status(_ id: String, _ code: String) throws {
            let result = ["event": "vivo_request_status", "attempt": id, "code": code]
            consume(try JSONSerialization.data(withJSONObject: result) + Data([10]))
        }
        try status("stale", "accepted")
        precondition(vivoAttempt == attempt)
        try status(attempt, "sent")
        precondition(vivoAttempt == attempt && vivoRequestMessage != nil)
        precondition(panel.fittingSize.width == 460 && panel.fittingSize.height > 140)
        let waiting = vivoRequestMessage
        try status(attempt, "accepted")
        precondition(vivoAttempt == nil && vivoRequestMessage != waiting)
        precondition(vivoCommands.count == 1 && selectedFiles == [file] && outgoing.isEmpty && transfers.isEmpty)

        // Replay the engine's actual status, row withdrawal and diagnostic events.
        // Each selection has a fresh handle at the same synthetic address.
        let replyPath = path.deletingLastPathComponent().appendingPathComponent("vivo-replies.json")
        let replies = try JSONSerialization.jsonObject(with: Data(contentsOf: replyPath)) as! [[[String: Any]]]
        let expected: [(VivoRequestStatus, String)] = [
            (.phoneBusy, L("device is busy", "设备正忙")),
            (.phoneCloudBusy, L("cloud transfer", "云传输")),
            (.phoneAuthFailed, L("Authentication failed", "认证失败")),
            (.declined, L("recipient declined", "对方拒绝"))
        ]
        func show(_ row: VivoTarget) {
            updateVivoTargets([["brand": "vivo", "id": row.id, "address": row.address,
                                "name": row.name, "kind": row.tablet ? "tablet" : "phone"]])
        }
        precondition(replies.count == expected.count && Set(targets.map(\.id)).count == replies.count)
        for (index, selection) in targets.enumerated() {
            let (outcome, phrase) = expected[index]
            let before = vivoCommands.count
            show(selection)
            precondition(vivoRequestMessage == nil && vivoCommands.count == before)
            requestVivo(selection)
            guard let current = vivoAttempt else { preconditionFailure("Missing Suite attempt") }
            for var event in replies[index] {
                if event["event"] as? String == "vivo_request_status" { event["attempt"] = current }
                consume(try JSONSerialization.data(withJSONObject: event) + Data([10]))
                if event["code"] as? String == "sent" {
                    precondition(vivoTargets.isEmpty && vivoAttempt == current)
                    precondition(vivoRequestMessage == "\(selection.address) · \(VivoRequestStatus.sent.message)")
                }
            }
            precondition(vivoAttempt == nil && vivoCommands.count == before + 1)
            precondition(vivoRequestMessage == "\(selection.address) · \(outcome.message)" && outcome.message.contains(phrase))
            precondition(vivoReceiveHint == nil && vivoStatus == nil && vivoListenerIssue == nil)
            let entries = diagnostics.events.suffix(3)
            precondition(entries.compactMap(\.code) == ["vivo_request_connecting", "vivo_request_sent", "vivo_request_" + outcome.rawValue])
            precondition(entries.allSatisfy { $0.phase == "discovery" && $0.transfer == nil })
            let log = String(decoding: try JSONEncoder().encode(Array(entries)), as: UTF8.self)
            for secret in [selection.id, selection.name, selection.address, current] { precondition(!log.contains(secret)) }
            try status(current, "sent")
            precondition(vivoAttempt == nil && vivoRequestMessage?.contains(phrase) == true)
        }

        // A replacement while waiting cancels only the old request. A delayed
        // result cannot populate the new row or the inbound listener hint.
        show(targets[0])
        requestVivo(targets[0])
        guard let old = vivoAttempt else { preconditionFailure("Missing old attempt") }
        try status(old, "sent")
        show(targets[1])
        precondition(vivoAttempt == nil && vivoRequestMessage == nil && vivoTargets == [targets[1]])
        precondition(vivoCommands.last?["command"] as? String == "vivo_request_cancel")
        precondition(vivoCommands.last?["attempt"] as? String == old)
        let otherResults: [(String, VivoRequestStatus)] = [("busy", .busy), ("mismatch", .mismatch), ("private-unknown", .unexpected)]
        for (code, result) in otherResults {
            requestVivo(targets[1])
            guard let current = vivoAttempt else { preconditionFailure("Missing replacement attempt") }
            try status(old, "phone_auth_failed")
            precondition(vivoAttempt == current)
            try status(current, code)
            precondition(vivoAttempt == nil && vivoRequestMessage == "\(targets[1].address) · \(result.message)")
        }
        show(VivoTarget(id: targets[1].id, name: targets[1].name, address: "192.168.88.33", tablet: false))
        precondition(vivoRequestMessage == nil && vivoTargets.isEmpty)
        show(targets[1])
        requestVivo(targets[1])
        guard let closing = vivoAttempt else { preconditionFailure("Missing closing attempt") }
        pickerVisible = false
        consume(Data("{\"event\":\"peers\",\"peers\":[]}\n".utf8))
        precondition(vivoRequestMessage == nil && vivoAttempt == nil)
        updateVivoStatus("waiting")
        let hint = vivoReceiveHint
        try status(closing, "phone_cloud_busy")
        precondition(hint != nil && vivoReceiveHint == hint && vivoRequestMessage == nil && vivoAttempt == nil)
        precondition(vivoTargets.isEmpty && selectedFiles == [file] && outgoing.isEmpty && transfers.isEmpty)
        clearDiscoveryRequests()
        pickerVisible = true
        // The same picker can still select a separate BLE peer. Its opaque
        // handle must not confer selectability on the LAN advertisement.
        for message in traces.last! {
            consume(try JSONSerialization.data(withJSONObject: message) + Data([10]))
        }
        precondition(candidatePeers.count == 1)
        let control = candidatePeers[0]
        precondition(control.id.hasPrefix("union:") && control.brand == "vivo")
        precondition(canSend(to: control) && !canSend(to: unknown))
        print("vivo LAN: 6 replies, 4 PC candidates, separate Suite outcomes, no file sent")
    }

    func testLANSignals() {
        lanSignals = ["vivo_port_busy"]
        let occupied = lanDiscoveryHint
        precondition(occupied != nil && discoveryBrands.isEmpty && candidatePeers.isEmpty)
        lanSignals = ["vivo_denied"]
        precondition(lanDiscoveryHint != nil && lanDiscoveryHint != occupied && discoveryBrands.isEmpty)
        lanSignals = ["honor_searching"]
        let searchingHint = lanDiscoveryHint
        precondition(discoveryBrands == ["HONOR"] && searchingHint != nil && candidatePeers.isEmpty)
        lanSignals = ["honor_limited"]
        precondition(discoveryBrands == ["HONOR"] && lanDiscoveryHint != nil && candidatePeers.isEmpty)
        let limited = lanDiscoveryHint
        lanSignals.insert("honor_searching")
        precondition(lanDiscoveryHint == limited && limited != searchingHint)
        lanSignals.remove("honor_searching")
        lanSignals.insert("honor")
        precondition(lanDiscoveryHint != limited && !canSend(to: Peer(id: "honor", name: "Unknown")))
        let mixed = lanDiscoveryHint
        lanSignals = ["honor"]
        let firstReply = lanDiscoveryHint
        lanSignals.insert("honor_rechecked")
        precondition(lanDiscoveryHint != firstReply && lanDiscoveryHint != nil)
        precondition(discoveryBrands == ["HONOR"] && candidatePeers.isEmpty)
        lanSignals.insert("honor_limited")
        precondition(lanDiscoveryHint == mixed)
        lanSignals = ["honor_limited"]
        precondition(lanDiscoveryHint == limited)
        xiaomiUnionVisible = true
        precondition(!showXiaomiDetection)
        let selectable = Peer(id: "peer", name: "Selected", brand: "OPPO")
        peers = [selectable]
        precondition(lanDiscoveryHint == mixed && candidatePeers.map(\.id) == [selectable.id])
        lanSignals = ["honor", "honor_rechecked"]
        precondition(lanDiscoveryHint == nil)
        clearPeers()
        lanSignals = ["vivo_suite"]
        let suite = lanDiscoveryHint
        precondition(discoveryBrands == ["vivo"] && suite != nil)
        lanSignals = ["vivo", "vivo_suite", "honor"]
        precondition(lanDiscoveryHint != suite && discoveryBrands == ["vivo", "HONOR"])
        clearPeers()
        precondition(lanDiscoveryHint == nil && discoveryBrands.isEmpty)
    }

    func testLyraReselection() {
        let peer = Peer(id: "lyra:" + UUID().uuidString, name: "Nearby", brand: "Xiaomi")
        let url = URL(fileURLWithPath: "/tmp/not-opened.pdf")
        let id = UUID().uuidString
        outgoing = [OutgoingPresentation(id: id, peer: peer, files: [url], preserveOriginals: true)]
        transfers = [Transfer(id: id, direction: "send", state: "failed")]
        retryOutgoing(id)
        precondition(pendingRetryIDs.isEmpty && outgoing.isEmpty)
        precondition(selectedFiles == [url] && selectedPreserveOriginals)
        let expired = Peer(id: "union:" + UUID().uuidString, name: "Nearby", brand: "HONOR")
        let replacement = Peer(id: "union:" + UUID().uuidString, name: "Nearby", brand: "HONOR")
        peers = [replacement]
        selectedFiles = []
        outgoing = [OutgoingPresentation(id: id, peer: expired, files: [url], preserveOriginals: false)]
        retryOutgoing(id)
        precondition(pendingRetryIDs.isEmpty && outgoing.isEmpty)
        precondition(selectedFiles == [url] && !selectedPreserveOriginals)
        precondition(canSend(to: replacement) && !canSend(to: expired))
        clearPeers()
        selectedFiles = []
        selectedPreserveOriginals = false
        transfers = []
    }

    func testHonorMenu() {
        let initialFileDecisions = fileDecisions.count
        let originalTrust = trustedOnly
        let first = banners.count
        let opened = openedTransfers
        defer { trustedOnly = originalTrust; notificationsAllowed = false; clearDiscoveryRequests() }
        trustedOnly = false
        notificationsAllowed = true
        lastDiscoveryBanner = -.infinity
        let token = String(repeating: "b", count: 32)
        let ip = "192.168.0.5"
        func incoming(_ address: String) {
            let value: [String: Any] = ["event": "honor_candidates", "candidates": [["id": token, "address": address]]]
            consume(try! JSONSerialization.data(withJSONObject: value) + Data([10]))
        }
        incoming("127.0.0.1")
        precondition(honorRequests.isEmpty && banners.count == first)
        incoming(ip)
        precondition(honorRequests == [token: ip] && vivoRequests.isEmpty && honorDecisions.isEmpty)
        precondition(banners.count == first + 1)
        let banner = banners.last!
        let category = banner.content.categoryIdentifier
        precondition(category == "honor-discovery" && banner.content.sound == nil && banner.content.userInfo.isEmpty)
        for field in [banner.content.title, banner.content.body, banner.identifier] {
            precondition(!field.contains(ip) && !field.contains(token))
        }
        handleNotificationAction(id: banner.identifier, action: "accept", category: category)
        precondition(openedTransfers == opened)
        handleNotificationAction(id: banner.identifier, action: UNNotificationDefaultActionIdentifier, category: category)
        precondition(openedTransfers == opened + 1 && honorDecisions.isEmpty)
        let panel = NSHostingView(rootView: DiscoveryRequestsView(model: self).frame(width: 340))
        precondition(panel.fittingSize.height > 60)
        let menu = NSMenu()
        menu.addItem(withTitle: "Logs", action: #selector(recentLogs), keyEquivalent: "")
        updateDiscoveryRows(in: menu)
        let row = menu.items[1]
        precondition(row.action == #selector(answerHonor(_:)) && row.title.contains(ip))
        updateDiscoveryRequests([["id": token, "address": "192.168.0.9"]], family: .vivo)
        updateDiscoveryRows(in: menu)
        precondition(menu.items.count == 3 && row.menu === menu && menu.items[2].action == #selector(answerVivo(_:)))
        allowHonorDiscovery(id: token, address: "192.168.0.9")
        trustedOnly = true
        allowHonorDiscovery(id: token, address: ip)
        trustedOnly = false
        precondition(honorDecisions.isEmpty)
        allowHonorDiscovery(id: token, address: ip)
        allowHonorDiscovery(id: token, address: ip)
        precondition(honorDecisions.count == 1 && honorRequests.isEmpty && !vivoRequests.isEmpty)
        precondition(Set(honorDecisions[0].keys) == ["command", "id", "confirmed"])
        precondition(honorDecisions[0]["id"] as? String == token && honorDecisions[0]["confirmed"] as? Bool == true)
        updateDiscoveryRows(in: menu)
        precondition(row.menu == nil)
        for code in ["sent", "contact", "hello", "no_contact", "hello_extended", "permission", "hello_extra",
                     "origin_changed", "unavailable", "unrecognized", "silent", "busy", "stopped", "port_busy"] {
            let old = honorReceiveHint
            consume(Data((#"{"event":"honor_progress","code":"\#(code)"}"# + "\n").utf8))
            precondition(honorReceiveHint != nil && honorReceiveHint != old)
            precondition(!(honorReceiveHint ?? "").contains(ip))
        }
        precondition(!busy && fileDecisions.count == initialFileDecisions && honorDecisions.count == 1)
        print("HONOR discovery: explicit consent, no transfer")
    }

    func testVivoPortHelp() {
        receiving = true
        destinationReady = true
        engineReady = true
        let previous = vivoPortHelp
        let previousTrustedOnly = trustedOnly
        trustedOnly = false
        defer {
            vivoPortHelp = previous
            trustedOnly = previousTrustedOnly
            pickerVisible = false
            selectedFiles = []
            clearPeers()
            clearDiscoveryRequests()
        }

        var responses = [NSApplication.ModalResponse]()
        var onPresent: (() -> Void)?
        var copied = [String]()
        var copyWorks = true
        var opened = [URL]()
        var finishOpen: (@MainActor (Bool) -> Void)?
        var failures = [String]()
        vivoPortHelp = VivoPortHelp(
            present: { alert in
                if alert.buttons.count == 1 {
                    precondition(alert.informativeText.contains("VivoConnService"))
                    failures.append(alert.messageText)
                    return .alertFirstButtonReturn
                }
                precondition(alert.messageText == VivoPortWarning.message)
                precondition(alert.buttons.map(\.title) == [
                    L("Copy Name and Open Activity Monitor", "复制名称并打开活动监视器"), L("Cancel", "取消")
                ])
                precondition(alert.informativeText.contains("⌘F") && alert.informativeText.contains("⌘V"))
                let action = onPresent
                onPresent = nil
                action?()
                return responses.removeFirst()
            },
            copy: { name in copied.append(name); return copyWorks },
            open: { url, completion in opened.append(url); finishOpen = completion }
        )

        let menu = NSMenu()
        menu.addItem(withTitle: "Logs", action: #selector(recentLogs), keyEquivalent: "")
        func listener(_ code: String) {
            consume(Data((#"{"event":"vivo_listener","code":"\#(code)"}"# + "\n").utf8))
            updateDiscoveryRows(in: menu)
        }
        let initialCommandCount = commandCount
        listener("permission")
        precondition(vivoPortWarning(for: .listener) == nil && menu.items.last?.action == nil)
        listener("port_busy")
        guard let warning = vivoPortWarning(for: .listener),
              let row = menu.items.last, let action = row.action else {
            preconditionFailure("Missing port warning or menu action")
        }
        precondition(menu.items[1].title == VivoPortWarning.message)
        precondition(row.title == VivoPortWarning.buttonTitle && row.target === self)
        let receiveView = NSHostingView(rootView: DiscoveryRequestsView(model: self).frame(width: 340))
        precondition(receiveView.fittingSize.height > 0)

        responses = [.alertSecondButtonReturn]
        precondition(NSApp.sendAction(action, to: row.target, from: row))
        precondition(responses.isEmpty && copied.isEmpty && opened.isEmpty)

        responses = [.alertFirstButtonReturn]
        onPresent = { listener("ready") }
        warning.openHelp()
        precondition(responses.isEmpty && copied.isEmpty && opened.isEmpty)
        precondition(vivoPortWarning(for: .listener) == nil && menu.items.count == 1)
        warning.openHelp()
        precondition(NSApp.sendAction(action, to: self, from: row))
        precondition(copied.isEmpty && opened.isEmpty)

        listener("port_busy")
        responses = [.alertFirstButtonReturn]
        onPresent = { listener("ready"); listener("port_busy") }
        warning.openHelp()
        precondition(responses.isEmpty && copied.isEmpty && opened.isEmpty)

        responses = [.alertFirstButtonReturn]
        onPresent = { warning.openHelp() }
        warning.openHelp()
        warning.openHelp()
        precondition(responses.isEmpty && copied == ["VivoConnService"])
        precondition(opened.map(\.path) == ["/System/Applications/Utilities/Activity Monitor.app"])
        finishOpen?(true)
        precondition(failures.isEmpty && vivoPortWarning(for: .listener) != nil)
        listener("ready")
        precondition(vivoPortWarning(for: .listener) == nil)

        updateVivoStatus("port_busy")
        listener("ready")
        precondition(vivoPortWarning(for: .listener) != nil)
        updateVivoStatus("waiting")
        precondition(vivoPortWarning(for: .listener) == nil)
        clearDiscoveryRequests()

        pickerVisible = true
        selectedFiles = [URL(fileURLWithPath: "/synthetic.txt")]
        func picker(_ signals: [String]) {
            let event: [String: Any] = ["event": "peers", "peers": [], "lan_signals": signals]
            consume(try! JSONSerialization.data(withJSONObject: event) + Data([10]))
            updateDiscoveryRows(in: menu)
        }
        picker(["vivo_port_busy"])
        guard let senderWarning = vivoPortWarning(for: .picker) else { preconditionFailure("Missing send warning") }
        precondition(menu.items.last?.title == VivoPortWarning.buttonTitle && lanDiscoveryHint == VivoPortWarning.message)
        let sendView = NSHostingView(rootView: RecipientView(model: self))
        let conflictSize = sendView.fittingSize
        precondition(conflictSize.width == 460 && conflictSize.height > 170)

        responses = [.alertFirstButtonReturn]
        copyWorks = false
        senderWarning.openHelp()
        precondition(responses.isEmpty && copied.count == 2 && opened.count == 1 && failures.count == 1)
        responses = [.alertFirstButtonReturn]
        copyWorks = true
        senderWarning.openHelp()
        finishOpen?(false)
        precondition(responses.isEmpty && copied.count == 3 && opened.count == 2 && failures.count == 2)
        precondition(failures[0] != failures[1] && vivoPortWarning(for: .picker) != nil)

        responses = [.alertFirstButtonReturn]
        onPresent = { picker([]) }
        senderWarning.openHelp()
        precondition(responses.isEmpty && copied.count == 3 && opened.count == 2)
        precondition(vivoPortWarning(for: .picker) == nil && menu.items.count == 1 && commandCount == initialCommandCount)
        print("vivo port help: production warning actions, cancellation, recovery and errors")
    }

    func testVivoMenu() {
        let old = trustedOnly
        defer { trustedOnly = old; notificationsAllowed = false; clearDiscoveryRequests() }
        trustedOnly = false
        notificationsAllowed = true
        for failure in ["unavailable", "port_busy", "permission"] {
            let message = #"{"event":"vivo_listener","code":"\#(failure)"}"# + "\n"
            consume(Data(message.utf8))
            precondition(vivoReceiveHint?.contains("vivo") == true)
            consume(Data("{\"event\":\"vivo_listener\",\"code\":\"ready\"}\n".utf8))
            precondition(vivoReceiveHint == nil)
        }
        let token = String(repeating: "a", count: 32)
        let peer = Peer(id: "union:" + token, name: "Nearby", brand: "vivo")
        renamePeer(peer)
        precondition(renamingPeer == nil && !savePeerName("Other", for: peer))
        func incoming(_ address: String, id: String) {
            let value: [String: Any] = ["event": "vivo_candidates", "candidates": [["id": id, "address": address]]]
            var bytes = try! JSONSerialization.data(withJSONObject: value)
            bytes.append(10)
            consume(bytes)
        }
        for bad in ["", "127.0.0.1", "10.1.01.1", "172.32.0.1", "10.9.8.7\nMac", "192.0.2.1"] {
            incoming(bad, id: token)
            precondition(vivoRequests.isEmpty)
        }
        incoming("192.168.0.2", id: "short")
        precondition(vivoRequests.isEmpty && banners.isEmpty)
        incoming("192.168.0.2", id: token)
        precondition(vivoRequests == [token: "192.168.0.2"])
        let panel = NSHostingView(rootView: DiscoveryRequestsView(model: self).frame(width: 340))
        precondition(panel.fittingSize.height > 60)
        precondition(banners.count == 1 && vivoDecisions.isEmpty)
        let banner = banners[0]
        let content = banner.content
        precondition(content.categoryIdentifier == "vivo-discovery")
        precondition(content.userInfo.isEmpty && content.sound == nil)
        for value in [banner.identifier, content.title, content.body] {
            precondition(!value.contains("192.168.0.2") && !value.contains(token))
        }
        handleNotificationAction(id: banner.identifier, action: "accept", category: content.categoryIdentifier)
        precondition(openedTransfers == 0 && vivoDecisions.isEmpty)
        handleNotificationAction(id: banner.identifier, action: UNNotificationDefaultActionIdentifier, category: content.categoryIdentifier)
        precondition(openedTransfers == 1 && vivoDecisions.isEmpty)
        precondition(Self.clearedBanners == [banner.identifier])
        let menu = NSMenu()
        menu.addItem(withTitle: "Logs", action: #selector(recentLogs), keyEquivalent: "")
        menu.addItem(withTitle: "Quit", action: #selector(quit), keyEquivalent: "")
        updateDiscoveryRows(in: menu)
        let row = menu.items[1]
        precondition(menu.items.count == 3 && row.title.contains("192.168.0.2"))
        precondition(row.action == #selector(answerVivo(_:)) && row.representedObject as? String == token)
        updateDiscoveryRows(in: menu)
        precondition(menu.items.count == 3 && menu.items[1] === row)
        incoming("10.0.0.3", id: String(repeating: "b", count: 32))
        updateDiscoveryRows(in: menu)
        precondition(menu.items.count == 3 && menu.items[1] !== row && row.menu == nil)
        updateDiscoveryRequests([], family: .vivo)
        updateDiscoveryRows(in: menu)
        precondition(menu.items.count == 3 && menu.items[1].action == nil && vivoReceiveHint != nil)
        precondition(!menu.items[1].title.contains("10.0.0.3"))
        updateVivoListener("port_busy")
        precondition(vivoReceiveHint == vivoListenerIssue && vivoListenerIssue != nil)
        updateVivoListener("ready")
        allowVivoDiscovery(id: token, address: "192.168.0.2")
        precondition(vivoDecisions.isEmpty)
        updateVivoStatus("connecting")
        updateDiscoveryRows(in: menu)
        precondition(menu.items.map(\.title) == ["Logs", "Quit"])
        incoming("192.168.0.2", id: token)
        precondition(banners.count == 1 && vivoReceiveHint == nil)
        announceDiscoveryRequest(now: lastDiscoveryBanner + 60)
        precondition(banners.count == 2)
        allowVivoDiscovery(id: token, address: "192.168.0.3")
        precondition(vivoDecisions.isEmpty)
        allowVivoDiscovery(id: token, address: "192.168.0.2")
        precondition(vivoRequests.isEmpty && vivoDecisions.count == 1)
        precondition(vivoDecisions[0]["id"] as? String == token && vivoDecisions[0]["allow_offer"] as? Bool == true)
        precondition(Self.clearedBanners.last == banners[1].identifier)
        handleNotificationAction(id: banners[1].identifier, action: UNNotificationDefaultActionIdentifier, category: content.categoryIdentifier)
        precondition(openedTransfers == 1 && vivoDecisions.count == 1)
        updateVivoStatus("waiting")
        precondition(vivoReceiveHint?.contains("Lab") == true)
        updateVivoStatus("request_port")
        precondition(vivoStatus != nil && transfers.isEmpty)
        updateVivoStatus("connecting")
        precondition(vivoStatus == nil)
        notificationsAllowed = false
        var offer = Transfer(id: UUID().uuidString, state: "request", name: "sample.txt", count: 2,
                             total: 400, deviceBrand: "vivo")
        precondition(offer.vivoOfferSummary?.contains("sample.txt") == true)
        precondition(offer.vivoOfferSummary?.contains("400") == true)
        transfers = [offer]
        presentStandardOffer(offer)
        precondition(openedTransfers == 2 && fileDecisions.isEmpty)
        transfers[0].state = "failed"
        decide(offer, accept: true)
        precondition(fileDecisions.isEmpty && transfers[0].vivoOfferSummary == nil)
        withdrawReceiveOffer(offer.id)
        transfers = []
        offer.deviceBrand = "Xiaomi"
        precondition(offer.vivoOfferSummary == nil)
        transfers = [offer]
        let request: [String: Any] = ["id": offer.id, "state": "request", "direction": "receive",
            "device_brand": "Xiaomi", "device_identifier": "", "transport_identifier": "",
            "name": offer.name, "count": 2, "total": 400, "offeredFiles": [[offer.name, 400], ["last.txt", 0]]]
        presentStandardOffer(offer, event: request)
        precondition(openedTransfers == 3 && canDecide(offer) && fileDecisions.isEmpty)
        precondition(receiveOffers[offer.id]?.files.last?.name == "last.txt")
        withdrawReceiveOffer("unrelated")
        precondition(canDecide(offer))
        withdrawReceiveOffer(offer.id)
        decide(offer, accept: false)
        precondition(receiveOffers.isEmpty && !canDecide(offer) && fileDecisions.isEmpty)
        transfers = []
        trustedOnly = true
        incoming("192.168.0.2", id: token)
        precondition(vivoRequests.isEmpty)
        updateVivoStatus("waiting")
        precondition(vivoStatus == nil)
    }
    func testHuaweiSizeReview() {
        let id = UUID().uuidString
        transfers = [Transfer(id: id, state: "transferring", count: 24, total: 120)]
        func feed(_ event: String, prompt: String, count: Int = 24) {
            let input: [String: Any] = ["event": event, "id": id, "prompt": prompt, "count": count,
                                        "original": 120, "revised": 121]
            consume(try! JSONSerialization.data(withJSONObject: input) + Data([10]))
        }
        feed("huawei_size_request", prompt: "invalid", count: 23)
        precondition(huaweiSizeReview == nil)
        feed("huawei_size_request", prompt: "first")
        let first = huaweiSizeReview!.alert
        precondition(first.informativeText.contains("120") && first.informativeText.contains("121"))
        feed("huawei_size_closed", prompt: "first")
        precondition(huaweiSizeReview == nil && sizeDecisions.isEmpty)
        feed("huawei_size_request", prompt: "second")
        feed("huawei_size_closed", prompt: "first")
        decideHuaweiSize(first.buttons[1])
        precondition(huaweiSizeReview?.prompt == "second" && sizeDecisions.isEmpty)
        huaweiSizeReview!.alert.buttons[1].performClick(nil)
        precondition(huaweiSizeReview == nil && sizeDecisions.count == 1)
        precondition(sizeDecisions[0]["accept"] as? Bool == true && sizeDecisions[0]["id"] as? String == id)
        precondition(sizeDecisions[0]["prompt"] as? String == "second")
        feed("huawei_size_request", prompt: "third")
        huaweiSizeReview!.alert.buttons[0].performClick(nil)
        precondition(huaweiSizeReview == nil && sizeDecisions.count == 2)
        precondition(sizeDecisions[1]["accept"] as? Bool == false)
    }
}

_ = NSApplication.shared
if CommandLine.arguments.dropFirst(2).first == "--vivo-port-help" {
    AppModel().testVivoPortHelp()
    exit(0)
}
AppModel().testHuaweiSizeReview()
AppModel().testBetaReceiver()
Session().testIndependentScans()

extension AppModel {
    // No real window, radio, Downloads, email client or system clipboard.
    func testFeedback() throws {
        let session = String(repeating: "b", count: 32)
        trial = TransferTrialState(session: session, code: "nearby_scanning")
        trial.consume(["session": session, "code": "nearby_none", "finished": true])
        logActivity("picker_started")
        logActivity("ble_nearby_listening")
        logActivity("ble_nearby_sender")
        logActivity("ble_nearby_companion")
        let path = URL(fileURLWithPath: CommandLine.arguments[1]).appendingPathComponent("discovery.json")
        let messages = try JSONSerialization.jsonObject(with: Data(contentsOf: path)) as! [[String: Any]]
        for message in messages {
            consume(try JSONSerialization.data(withJSONObject: message) + Data([10]))
        }
        let observation: [String: Any] = [
            "event": "diagnostic", "detail": "ble_nearby_shape", "id": UUID().uuidString,
            "ble_shape": ["source": "027d", "kind": "adva", "length": 16, "layout": "complete",
                          "headerBytes": 9, "fields": [["tag": 0, "bytes": 6, "value": "privatePayload"]]]
        ]
        consume(try JSONSerialization.data(withJSONObject: observation) + Data([10]))
        logActivity("ble_nearby_listen_end")
        logPickerStatus()
        saveDiagnosticReport(for: nil)
        let report = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(diagnosticText.utf8))
        precondition(report.transferTest == nil && report.connectionTest == nil && report.selectedTransfer == nil)
        precondition(report.events.last?.code == "picker_empty")
        precondition(report.events.contains { $0.code == "ble_nearby_companion" })
        precondition(report.formatVersion == 3 && report.events.contains {
            $0.bleShape?.fields == [.init(tag: 0, bytes: 6)] && $0.run != nil && $0.transfer == nil
        })
        precondition(!diagnosticText.contains("privatePayload"))
        precondition(report.events.contains { $0.bleShape?.fields.map(\.tag) == [1, 0] })
        precondition(report.events.contains { $0.bleShape?.fields.map(\.tag) == [2, 3] })
        precondition(report.events.contains { $0.coapShape?.options.map(\.tag) == [11, 12, 13] })
        precondition(report.events.contains { $0.coapShape?.fields.last == "other" })
        precondition(report.events.contains { $0.failureKind == .refused && $0.phase == "connect" })
        for secret in ["private-device", "private-name", "privateKey", "hidden-value", "192.168.30."] {
            precondition(!diagnosticText.contains(secret))
        }
        precondition(!report.events.contains { $0.code == "nearby_none" })
        precondition(logAttachment() != nil && downloadedLog == nil && !radioTrialAvailable)
        let phone = ReportedPhone(model: "Mate 60", os: "HarmonyOS 4.2")
        addPhoneToReport(phone)
        let updated = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(diagnosticText.utf8))
        precondition(updated.reportedPhone == phone)
        let url = logAttachment()!
        let copy = try DiagnosticsStore.exportLog(url, text: diagnosticText, to: diagnostics.folder.appendingPathComponent("copies"))
        precondition(DiagnosticsStore.matchesPreview(copy, text: diagnosticText))
        if let output = ProcessInfo.processInfo.environment["ANDROP_FEEDBACK_PREVIEW"] {
            let defaults = UserDefaults.standard
            let prior = defaults.volatileDomain(forName: UserDefaults.argumentDomain)
            defer { defaults.setVolatileDomain(prior, forName: UserDefaults.argumentDomain) }
            for code in ["zh", "en"] {
                defaults.setVolatileDomain(prior.merging(["language": code]) { _, new in new }, forName: UserDefaults.argumentDomain)
                let view = NSHostingView(rootView: DiagnosticsView(model: self))
                let frame = NSRect(x: 0, y: 0, width: 532, height: 446)
                let panel = NSWindow(contentRect: frame, styleMask: [.titled], backing: .buffered, defer: false)
                panel.contentView = view
                view.frame = frame
                view.layoutSubtreeIfNeeded()
                let image = view.bitmapImageRepForCachingDisplay(in: frame)!
                view.cacheDisplay(in: frame, to: image)
                try image.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: output + "-" + code + ".png"))
            }
        }
        try Data("replacement".utf8).write(to: url)
        precondition(logAttachment() == nil && !diagnosticMessage.isEmpty)
    }
}
try AppModel().testFeedback()

// Check replay of consent, transfer, refusal and verification without writing
// session values to files or presenting the main application.
let fixtureTraces = try JSONSerialization.jsonObject(
    with: FileHandle.standardInput.readDataToEndOfFile()
) as! [[[String: Any]]]
precondition(fixtureTraces.count == 6)
for (index, trace) in fixtureTraces.prefix(4).enumerated() {
    let accepted = !index.isMultiple(of: 2)
    let stages = accepted
        ? ["trial_local_offer", "trial_local_transferring", "trial_local_verified"]
        : ["trial_local_offer", "trial_local_declined"]
    precondition(trace.count == stages.count)
    var state = TransferTrialState(session: trace[0]["session"] as? String)
    for (event, stage) in zip(trace, stages) {
        state.consume(event)
        precondition(state.code == stage && !state.explanation.isEmpty)
        precondition((state.prompt != nil) == (stage == "trial_local_offer"))
        precondition(state.endpoint.isEmpty && state.pin.isEmpty && state.choices.isEmpty)
    }
    precondition(!state.running)
    precondition(state.phase.key == "local" && state.report.split(separator: "\n")[0].hasSuffix(stages.joined(separator: " > ")))
    state.consume(trace[0])
    precondition(state.code == stages.last && state.prompt == nil)
}

// Replay both outcomes through the real IPC decoder, then read back the
// diagnostic store so a recognized envelope cannot become a file receipt.
extension AppModel {
    func replayNearby(_ trace: [[String: Any]], expected: String) throws {
        let prompt = trace.first { $0["code"] as? String == "nearby_choose" }!
        let choice = (prompt["choices"] as! [[String: String]])[0]
        let session = prompt["session"] as! String
        trial = TransferTrialState(session: session, code: "nearby_scanning")
        for event in trace {
            consume(try JSONSerialization.data(withJSONObject: event) + Data([10]))
            if event["code"] as? String == "nearby_choose" {
                precondition(trial.choices.first?.supportsOpening == true)
            }
        }
        precondition(!trial.running && trial.code == expected && trial.choices.isEmpty)
        let stored = DiagnosticsStore(folder: diagnostics.folder)
        let report = try stored.makeReport(transfer: nil, appVersion: "test")
        let snapshot = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(report.text.utf8))
        let result = snapshot.transferTest!
        precondition(result.steps.last?.code == expected && result.stage == "nearby_opening")
        precondition(result.probe?.observations["pair"] == "together" && result.probe?.counts["paired"] == 1)
        precondition(result.probe?.observations["companion"] == "seen" && result.sample == nil && result.transport.isEmpty)
        for secret in [choice["id"]!, "\"Phone\"", "private-device", session] {
            precondition(!report.text.contains(secret) && !trial.report.contains(secret))
        }
    }
}
for (trace, expected) in zip(fixtureTraces.suffix(2), ["nearby_unexpected", "nearby_mode_one"]) {
    try AppModel().replayNearby(trace, expected: expected)
}
var nearby = TransferTrialState(session: "nearby-private", code: "nearby_scanning")
nearby.consume(["session": "nearby-private", "code": "nearby_choose",
                "choices": [["id": "private-token", "name": "private-phone", "brand": "Huawei", "opening": "yes"]]])
precondition(nearby.choices.count == 1 && nearby.choices[0].supportsOpening)
precondition(nearby.report.isEmpty && nearby.phase.key == "discovery")
for code in ["nearby_connecting", "nearby_profile", "nearby_subscribing", "nearby_opening", "nearby_waiting"] {
    nearby.consume(["session": "nearby-private", "code": code])
    precondition(nearby.choices.isEmpty && !nearby.explanation.isEmpty)
}
nearby.consume(["session": "nearby-private", "code": "nearby_mode_one", "finished": true,
                "probe": ["brand": "Huawei", "mode": "opening", "advVersion": "5", "role": "sender",
                          "gatt": "fe35", "sender": 10, "capacity": 20, "adva": -1,
                          "companion": "private-hash", "key": "secret", "name": "private-phone"]])
precondition(nearby.phase.key == "nearby_opening" && nearby.code == "nearby_mode_one")
precondition(!nearby.report.contains("private") && !nearby.report.contains("secret"))
precondition(nearby.finishedResult?.probe?.counts == ["capacity": 20, "sender": 10])
precondition(nearby.finishedResult?.probe?.observations == ["brand": "Huawei", "mode": "opening",
                                                           "advVersion": "5", "role": "sender", "gatt": "fe35"])
var trial = TransferTrialState(session: "private", code: "trial_starting")
trial.consume(["session": "private", "code": "trial_listening", "endpoint": "192.0.2.1", "pin": "123456"])
trial.consume(["session": "stale", "code": "trial_verified", "finished": true])
trial.consume(["session": "private", "code": "trial_compare", "prompt": "secret", "check": "654321"])
precondition(trial.report.isEmpty && trial.phase.key == "lab_pairing")
trial.consume(["session": "private", "code": "peer name", "finished": true])
precondition(trial.running && trial.code == "trial_compare")
trial.consume(["session": "private", "code": "trial_disconnected", "finished": true])
precondition(String(trial.report.split(separator: "\n")[0]) == Session.version + " | stage=lab_pairing | trial_starting > trial_listening > trial_compare > trial_disconnected")
precondition(trial.endpoint.isEmpty && trial.pin.isEmpty && trial.check.isEmpty && trial.prompt == nil)
trial = TransferTrialState(session: "scan", code: "union_scanning")
for code in ["union_choose", "union_reading", "union_lan_negotiating", "union_lan_offered",
             "union_lan_transferring", "union_lan_transferring", "union_lan_confirming"] {
    trial.consume(["session": "scan", "code": code])
}
trial.consume(["session": "scan", "code": "union_lan_failed", "finished": true])
precondition(trial.phase.key == "receipt" && !trial.report.contains("union_lan_complete"))
precondition(trial.report.split(separator: "\n")[0].hasSuffix("union_lan_offered > union_lan_transferring > union_lan_confirming > union_lan_failed"))
trial = TransferTrialState(session: "retry", code: "union_scanning")
for _ in 0..<25 {
    trial.consume(["session": "retry", "code": "union_reading"])
    trial.consume(["session": "retry", "code": "union_connecting"])
}
trial.consume(["session": "retry", "code": "union_timeout", "finished": true])
precondition(trial.phase.key == "bluetooth" && trial.history.count == 15)

extension AppModel {
    func testDiagnosticCapture() throws {
        func ipc(_ message: [String: Any]) throws {
            var data = try JSONSerialization.data(withJSONObject: message)
            data.append(10)
            consume(data)
        }
        let store = diagnostics
        for end in ["union_lan_complete", "union_lan_failed"] {
            let session = UUID().uuidString
            let link = UUID().uuidString
            let foreign = UUID().uuidString
            trial = TransferTrialState(session: session, code: "union_scanning")
            trial.sample = .mixed
            try ipc(["event": "trial", "session": session, "code": "union_choose",
                     "choices": [["id": "private", "brand": "vivo", "name": "private phone"]]])
            try ipc(["event": "trial", "session": session, "code": "union_lan_preparing",
                     "transfer_id": link, "pin": "654321", "probe": [
                        "brand": "vivo", "mode": "send", "service9999": "one", "callbacks": 109,
                        "valid": true, "primary6": 65536, "uuid3331": 2.5, "paired": -1,
                        "char9953": "private", "status": "extra", "fields": ["key", "mac", "private"],
                        "key": "private", "name": "private"]])
            try ipc(["event": "trial", "session": "stale", "code": "union_busy", "finished": true])
            try ipc(["event": "diagnostic", "transfer_id": foreign, "detail": "send_status_wrong_task"])
            try ipc(["event": "diagnostic", "transfer_id": link, "detail": "lan_trace", "lan_step": "http_download",
                     "lan_outcome": "ok", "http_status": 200, "key": "private"])
            try ipc(["event": "diagnostic", "transfer_id": link, "detail": "peer_platform",
                     "android_major": 16, "peer_model": "PLG110"])
            try ipc(["event": "trial", "session": session, "code": "union_lan_confirming"])
            try ipc(["event": "diagnostic", "transfer_id": link, "detail": "lan_trace", "lan_step": "receipt",
                     "lan_outcome": end == "union_lan_failed" ? "timeout" : "ok", "private": "192.0.2.1"])
            try ipc(["event": "trial", "session": session, "code": end, "finished": true])
            let text = trial.report
            for secret in ["private", "192.0.2.1", "654321", "union_busy", "send_status_wrong_task", link.lowercased(),
                           session.lowercased(), foreign.lowercased()] { precondition(!text.lowercased().contains(secret)) }
            let copied = try JSONDecoder().decode(TransferTestResult.self, from: Data(text.split(separator: "\n")[1].utf8))
            precondition(copied.steps.last?.code == end && copied.sample == "mixed")
            precondition(copied.probe?.observations == ["brand":"vivo","mode":"send","service9999":"one","status":"extra"])
            precondition(copied.probe?.counts == ["callbacks": 109] && copied.probe?.fields == ["key", "mac"])
            precondition(copied.transport.count == 3 && copied.transport[1].reportedAndroidMajor == 16)
            precondition(copied.transport.last?.lanStep == "receipt" && copied.transport.allSatisfy { $0.transfer == nil })
            stopTrial()
            let restored = DiagnosticsStore(folder: store.folder)
            let target = restored.reportTarget(selected: nil, lastFailure: foreign)
            precondition(target == nil)
            let report = try restored.makeReport(transfer: target, appVersion: "test")
            let body = try JSONDecoder().decode(DiagnosticsStore.Report.self, from: Data(report.text.utf8))
            precondition(body.transferTest?.steps.last?.code == end && body.connectionTest?.result.mode == "honor_ble")
            precondition(body.transferTest?.transport == copied.transport)
            precondition(!report.text.contains("private") && !report.text.contains(link.lowercased()))
            let selected = try restored.makeReport(transfer: foreign, appVersion: "test")
            precondition(!selected.text.contains("transferTest") && !selected.text.contains("connectionTest"))
        }
        let files = try FileManager.default.contentsOfDirectory(at: store.folder, includingPropertiesForKeys: nil)
        let results = try files.filter { $0.lastPathComponent.hasPrefix("transfer-test-") }.map {
            try JSONDecoder().decode(TransferTestResult.self, from: Data(contentsOf: $0)).steps.last?.code
        }
        precondition(results.contains("union_lan_complete") && results.contains("union_lan_failed"))
    }
}
