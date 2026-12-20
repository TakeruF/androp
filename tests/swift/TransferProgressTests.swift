// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

import Foundation
import Testing
@testable import anDropIdentity

@Test func byteProgressDrivesTheRingAndPercent() {
    let p = TransferProgress(state: "transferring", completed: 37, total: 100)
    #expect(p.fraction == 0.37)
    #expect(p.percent == 37)
    #expect(p.label(chinese: false) == "Sending 37%")
    #expect(p.label(chinese: true) == "已发送 37%")
    #expect(!p.isIndeterminate)
}
@Test func waitingStatesDoNotInventPercentages() {
    for state in ["preparing", "waiting", "connecting"] {
        let p = TransferProgress(state: state, completed: 0, total: 1024)
        #expect(p.percent == nil)
        #expect(p.isIndeterminate)
    }
    #expect(TransferProgress(state: "transferring", completed: 0, total: 0).fraction == nil)
}
@Test func fullBytesAndConfirmedReceiptHaveDifferentLabels() {
    let sent = TransferProgress(state: "transferring", completed: 100, total: 100)
    let confirming = TransferProgress(state: "confirming", completed: 100, total: 100)
    let complete = TransferProgress(state: "complete", completed: 0, total: 0)
    #expect(sent.label(chinese: false) == "Sending 100%")
    #expect(confirming.label(chinese: false) == "Finishing")
    #expect(complete.label(chinese: false) == "Sent")
    #expect(confirming.fraction == 1 && complete.fraction == 1)
}
@Test func badProgressCannotDrawOutsideTheCircle() {
    #expect(TransferProgress(state: "transferring", completed: -10, total: 100).fraction == 0)
    #expect(TransferProgress(state: "transferring", completed: 200, total: 100).fraction == 1)
    #expect(TransferProgress(state: "transferring", completed: Int64.max, total: Int64.max).percent == 100)
    for state in ["failed", "declined", "cancelled"] {
        let p = TransferProgress(state: state, completed: 50, total: 100)
        #expect(!p.showsRing)
        #expect(p.percent == nil)
    }
}

@Test func progressNotificationsCoalesceAndKeepTransfersIndependent() {
    var gate = ProgressNotificationGate()
    #expect(gate.update(id: "one", phase: "transferring", value: "42%", now: 100) == false)
    #expect(gate.update(id: "one", phase: "transferring", value: "43%", now: 101) == nil)
    #expect(gate.update(id: "one", phase: "transferring", value: "43%", now: 102) == true)
    #expect(gate.update(id: "one", phase: "transferring", value: "43%", now: 110) == nil)
    #expect(gate.update(id: "two", phase: "transferring", value: "10%", now: 102) == false)
    #expect(gate.update(id: "one", phase: "confirming", value: "Finishing", now: 102.1) == true)
    gate.remove("one")
    #expect(gate.update(id: "one", phase: "transferring", value: "0%", now: 103) == false)
}

@MainActor @Test func vivoStopsUseOnlyPublishedFilesFromTheSameDownload() throws {
    let start: [String: Any] = ["id": UUID().uuidString, "state": "transferring", "direction": "receive",
                                "device_brand": "vivo", "device_identifier": "", "transport_identifier": "", "count": 2]
    let download = try #require(VivoDownload(start: start))
    let empty: [String: Any] = ["path": "/synthetic/空.txt", "bytes": 0, "sha256": String(repeating: "a", count: 64)]
    let second = empty.merging(["path": "/synthetic/空 (1).txt"]) { _, new in new }
    var end = start
    end.removeValue(forKey: "count")
    end["state"] = "cancelled"
    end["files"] = [empty]
    #expect(download.savedCount(at: end) == 1)
    for count in [1, 10_000] {
        let bounded = start.merging(["count": count]) { _, new in new }
        #expect(VivoDownload(start: bounded)?.savedCount(at: end) == 1)
    }
    var missingCount = start
    missingCount.removeValue(forKey: "count")
    #expect(VivoDownload(start: missingCount) == nil)
    end["state"] = "failed"
    end["files"] = [empty, second]
    #expect(download.savedCount(at: end) == 2)
    end["completed"] = 100
    end["total"] = 100
    for (key, value) in [
        ("direction", "send"), ("device_brand", "Xiaomi"), ("device_brand", "HONOR"),
        ("device_identifier", "other"), ("transport_identifier", UUID().uuidString),
        ("state", "complete"), ("state", "declined"), ("state", "transferring"), ("id", UUID().uuidString)
    ] {
        var other = end
        other[key] = value
        #expect(download.savedCount(at: other) == nil)
    }
    for key in ["files", "id", "direction", "device_brand", "device_identifier", "transport_identifier"] {
        var incomplete = end
        incomplete.removeValue(forKey: key)
        #expect(download.savedCount(at: incomplete) == nil)
    }
    for bad in [0, -1, 10_001, true, 2.0, "2", NSNull()] as [Any] {
        let badStart = start.merging(["count": bad]) { _, new in new }
        let badEnd = end.merging(["count": bad]) { _, new in new }
        #expect(VivoDownload(start: badStart) == nil)
        #expect(download.savedCount(at: badEnd) == nil)
    }
    #expect(VivoDownload(start: end) == nil)
    end["count"] = 1
    #expect(download.savedCount(at: end) == nil)
    end.removeValue(forKey: "count")
    let invalid: [[[String: Any]]] = [[], [empty, empty], [empty, second, empty], [empty, ["path": ""]],
                                      [empty.merging(["bytes": true]) { _, new in new }],
                                      [empty.merging(["sha256": "bad"]) { _, new in new }]]
    for files in invalid {
        end["files"] = files
        #expect(download.savedCount(at: end) == nil)
    }
}

@Test func savedFilesGuidanceDescribesOnlyTheLocalSave() {
    #expect(savedFilesMessage(saved: 1, total: 2, language: "ja").contains("2件中1件"))
    #expect(savedFilesMessage(saved: 1, total: 2, language: "ja-JP", compact: true) == "2件中1件を保存")
    #expect(savedFilesMessage(saved: 1, total: 2, language: "zh").contains("1/2"))
    #expect(savedFilesMessage(saved: 1, total: 2, language: "zh-Hans", compact: true) == "已保存 1/2")
    #expect(savedFilesMessage(saved: 1, total: 2, language: "en", compact: true) == "1/2 saved")
    #expect(savedFilesMessage(saved: 1, total: 1, language: "en").contains("1 of 1 file on this Mac"))
    #expect(savedFilesMessage(saved: 2, total: 2, language: "en") ==
            "Saved 2 of 2 files on this Mac. Check Finder to avoid duplicates.")
}
