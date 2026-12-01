// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors
// Appended to the isolated production host by test_outgoing_selection.py.

extension AppModel {
    func exerciseProgressNotifications() {
        let oldLanguage = selectionTestDefaults.object(forKey: "language")
        let oldProgressSetting = selectionTestDefaults.object(forKey: "showProgressNotifications")
        selectionTestDefaults.set("en", forKey: "language")
        defer {
            selectionTestDefaults.set(oldLanguage, forKey: "language")
            selectionTestDefaults.set(oldProgressSetting, forKey: "showProgressNotifications")
        }
        precondition(showProgressNotifications, "Progress notifications remain ON for existing installs without a saved preference")
        var transfer = Transfer(id: "notification-progress", direction: "send", peer: "Test phone", state: "transferring", total: 100, completed: 42)
        let start = selectionTestNotificationRequests.count
        updateTransferProgressNotification(transfer, now: 100)
        let first = selectionTestNotificationRequests.last!
        precondition(first.identifier == transfer.id && first.content.title == "Sending 42%")
        precondition(first.content.body == "Test phone · 1 file" && first.content.sound == nil)
        precondition(first.content.userInfo["progressUpdate"] as? Bool == false)

        transfer.completed = 43
        updateTransferProgressNotification(transfer, now: 101)
        precondition(selectionTestNotificationRequests.count == start + 1, "Throttle rapid byte/count updates")
        updateTransferProgressNotification(transfer, now: 102)
        let replacement = selectionTestNotificationRequests.last!
        precondition(replacement.identifier == first.identifier && replacement.content.title == "Sending 43%")
        precondition(replacement.content.userInfo["progressUpdate"] as? Bool == true)
        precondition(replacement.content.interruptionLevel == .active && replacement.content.sound == nil,
                     "Silent progress updates must stay eligible for desktop display")
        transfer.state = "confirming"
        updateTransferProgressNotification(transfer, now: 102.1)
        precondition(selectionTestNotificationRequests.last!.content.title == "Finishing", "Report a new protocol phase immediately")

        dismissedProgressNotifications.insert(transfer.id)
        let dismissedCount = selectionTestNotificationRequests.count
        transfer.state = "transferring"; transfer.completed = 90
        updateTransferProgressNotification(transfer, now: 110)
        precondition(selectionTestNotificationRequests.count == dismissedCount, "Progress must not resurface a dismissed notification")
        updateTransfer(["id": transfer.id, "direction": "send", "state": "complete"])
        precondition(selectionTestNotificationRequests.last!.content.categoryIdentifier == "complete")
        let result = selectionTestNotificationRequests.last!
        precondition(result.identifier != first.identifier,
                     "Terminal results must not replace an in-flight progress request")
        precondition(Self.notificationTransferID(result) == transfer.id,
                     "Result actions must still resolve the original transfer")
        precondition(!dismissedProgressNotifications.contains(transfer.id))

        transfer.id = "notification-receive"; transfer.direction = "receive"; transfer.completed = 37
        updateTransferProgressNotification(transfer, now: 120)
        precondition(selectionTestNotificationRequests.last!.content.title == "Receiving 37%")
        transfer.id = "notification-unknown-size"; transfer.total = 0
        updateTransferProgressNotification(transfer, now: 120)
        precondition(selectionTestNotificationRequests.last!.content.title == "Receiving", "Do not invent percentages for unknown totals")
        precondition(!selectionTestNotificationRequests.last!.content.body.contains("menu bar"))

        // Reproduce rapid transfer → queued/importing → complete transitions.
        // macOS may still be processing any of the progress requests.
        let mixed = Transfer(id: "rapid-mixed-result", direction: "receive", state: "complete")
        sendNotification(mixed, category: "photos-importing", title: "Importing", body: "", quiet: true)
        let inFlight = selectionTestNotificationRequests.last!
        sendNotification(mixed, category: "photos-imported-with-files", title: "Received", body: "")
        let mixedResult = selectionTestNotificationRequests.last!
        precondition(mixedResult.identifier != inFlight.identifier)
        precondition(Self.notificationTransferID(mixedResult) == mixed.id)
        let legacy = UNNotificationRequest(identifier: "legacy-transfer", content: UNMutableNotificationContent(), trigger: nil)
        precondition(Self.notificationTransferID(legacy) == "legacy-transfer", "Older delivered notifications must keep working")

        changeProgressNotifications(false)
        precondition(!showProgressNotifications && !AppModel().showProgressNotifications,
                     "OFF must persist across app model recreation")
        let offCount = selectionTestNotificationRequests.count
        for direction in ["send", "receive"] {
            let active = Transfer(id: "preference-" + direction, direction: direction, state: "transferring", total: 100, completed: 50)
            transfers.append(active)
            updateTransferProgressNotification(active, now: 200)
            sendNotification(active, category: "manage", title: "Progress", body: "")
        }
        let importing = Transfer(id: "preference-photos", direction: "receive", state: "complete")
        transfers.append(importing)
        updatePhotosImport(importing.id, progress: .init(phase: .importing, totalCount: 2))
        precondition(selectionTestNotificationRequests.count == offCount,
                     "OFF suppresses send, receive and Photos import progress")
        precondition(transfers.first { $0.id == importing.id }?.photosImport?.active == true,
                     "OFF must leave in-app import progress intact")
        for category in ["receive", "complete", "failed"] {
            sendNotification(importing, category: category, title: "Request or result", body: "")
            precondition(selectionTestNotificationRequests.last!.content.categoryIdentifier == category,
                         "OFF must preserve requests, completion and failure notifications")
        }
        updatePhotosImport(importing.id, progress: .init(phase: .finished, importedCount: 2, totalCount: 2))
        precondition(selectionTestNotificationRequests.last!.content.categoryIdentifier == "photos-imported",
                     "OFF must preserve Photos import results")
        let onStart = selectionTestNotificationRequests.count
        changeProgressNotifications(true)
        precondition(showProgressNotifications && AppModel().showProgressNotifications)
        precondition(Set(selectionTestNotificationRequests.dropFirst(onStart).map(\.identifier)) == ["preference-send", "preference-receive"],
                     "ON resumes active transfers immediately")
        print("Notification progress integration scenarios passed")
    }
}

let progressNotificationModel = AppModel()
progressNotificationModel.exerciseProgressNotifications()
