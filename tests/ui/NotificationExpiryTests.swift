// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors
// Appended to a disposable production-host copy by test_outgoing_selection.py.

extension AppModel {
    func exerciseNotificationExpiry() {
        let before = selectionTestNotificationRequests.count
        let previousPanel = recipientPanel
        let previousOpens = selectionTestTransferMenuOpens
        for path in ["share-failed/unknown", "share-failed/read?text=unexpected"] {
            application(NSApplication.shared, open: [URL(string: "androp://\(path)")!])
        }
        precondition(selectionTestNotificationRequests.count == before)
        for (path, reason) in [("share-failed/read", ShareFailure.read), ("share-failed/livePhoto", .livePhoto),
                               ("share-failed/handoff", .handoff), ("share-failed/empty", .empty),
                               ("share?bookmark=invalid", .access), ("share?text=unexpected", .empty)] {
            application(NSApplication.shared, open: [URL(string: "androp://\(path)")!])
            let request = selectionTestNotificationRequests.last!
            precondition(request.content.body == reason.message && request.content.categoryIdentifier == "share-failed")
            precondition(request.trigger == nil && request.content.userInfo.isEmpty)
        }
        precondition(selectionTestNotificationRequests.count == before + 6)
        precondition(recipientPanel === previousPanel && selectionTestTransferMenuOpens == previousOpens)
        let deliveredAt = Date(timeIntervalSince1970: 1_000)
        for category in ["share-failed", "complete", "failed", "reveal-failed", "photos-import-failed", "photos-imported", "photos-imported-with-files"] {
            let deadline = Self.transferNotificationExpiration(category: category, deliveredAt: deliveredAt)!
            precondition(deadline.timeIntervalSince(deliveredAt) == 180)
            precondition(deadline > deliveredAt.addingTimeInterval(179.999), "Keep notifications for the full three minutes")
            precondition(deadline <= deliveredAt.addingTimeInterval(180), "Expire at three minutes")
            precondition(deadline < deliveredAt.addingTimeInterval(3 * 24 * 60 * 60), "Clean up old delivered notifications")
        }
        for category in ["receive", "manage", "", "update"] {
            precondition(Self.transferNotificationExpiration(category: category, deliveredAt: deliveredAt) == nil,
                         "Only completed and failed transfer notifications expire")
        }

        // The old 78% banner may outlive both completion and retained history.
        let id = "stale-progress"
        precondition(transferNotificationIsObsolete(id: id, category: "manage"))
        transfers = [Transfer(id: id, state: "transferring")]
        precondition(!transferNotificationIsObsolete(id: id, category: "manage"), "Keep live transfer progress, regardless of age")
        for state in ["complete", "failed", "cancelled", "declined"] {
            transfers[0].state = state
            precondition(transferNotificationIsObsolete(id: id, category: "manage"), "Remove terminal progress, including late delivery")
        }
        precondition(!transferNotificationIsObsolete(id: id, category: "complete"), "Result notifications keep their three-minute lifetime")
        transfers[0].state = "request"
        precondition(!transferNotificationIsObsolete(id: id, category: "receive"))
        let initial = selectionTestNotificationRequests.count
        presentReceiveRequest(id: id, authorized: true, alerts: true)
        precondition(selectionTestNotificationRequests.count == initial + 1)
        precondition(selectionTestNotificationRequests.last?.content.categoryIdentifier == "receive")
        precondition(selectionTestNotificationRequests.last?.identifier == id)
        precondition(selectionTestReceiveAlerts.isEmpty)
        presentReceiveRequest(id: id, authorized: false, alerts: false)
        presentReceiveRequest(id: id, authorized: true, alerts: false)
        precondition(selectionTestReceiveAlerts == [id, id])
        precondition(selectionTestNotificationRequests.count == initial + 1)
        transfers[0].state = "transferring"
        presentReceiveRequest(id: id, authorized: true, alerts: true)
        precondition(selectionTestNotificationRequests.count == initial + 1)
        showReceiveAlert(id: id) // A late failure must not reopen a resolved request.
        precondition(selectionTestReceiveAlerts == [id, id])
        precondition(transferNotificationIsObsolete(id: id, category: "receive"))
        transfers[0].state = "complete"
        transfers[0].photosImport = .init(phase: .importing, totalCount: 1)
        precondition(!transferNotificationIsObsolete(id: id, category: "photos-importing"), "File completion must keep active Photos import progress")
        transfers[0].photosImport = .init(phase: .finished, importedCount: 1, totalCount: 1)
        precondition(transferNotificationIsObsolete(id: id, category: "photos-importing"))

        let menuOpens = selectionTestTransferMenuOpens
        transfers = []
        handleNotificationAction(id: id, action: "manage", category: "manage")
        handleNotificationAction(id: id, action: UNNotificationDefaultActionIdentifier, category: "manage")
        transfers = [Transfer(id: id, state: "failed")]
        handleNotificationAction(id: id, action: "manage", category: "manage")
        precondition(selectionTestTransferMenuOpens == menuOpens + 3, "Show Transfers always opens the menu, including missing and failed transfers")
        let manageAction = notificationCategories().first { $0.identifier == "manage" }!.actions.first { $0.identifier == "manage" }!
        precondition(!manageAction.options.contains(.foreground), "Do not let a foreground reopen show Settings over the transfer menu")

        // New notifications cannot push an older notification's deadline back.
        let firstDeadline = Date().addingTimeInterval(180)
        scheduleNotificationCleanup(at: firstDeadline)
        let firstTimer = notificationCleanupTimer!
        precondition(firstTimer.isValid && firstTimer.fireDate == firstDeadline)
        scheduleNotificationCleanup(at: firstDeadline.addingTimeInterval(60))
        precondition(notificationCleanupTimer === firstTimer)
        let earlierDeadline = firstDeadline.addingTimeInterval(-30)
        scheduleNotificationCleanup(at: earlierDeadline)
        precondition(!firstTimer.isValid)
        precondition(notificationCleanupTimer?.fireDate == earlierDeadline)
        notificationCleanupTimer?.invalidate()
        notificationCleanupTimer = nil
    }
}

let notificationExpiryModel = AppModel()
notificationExpiryModel.exerciseNotificationExpiry()
print("Notification expiry regression scenarios passed")
