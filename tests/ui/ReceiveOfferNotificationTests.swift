// SPDX-License-Identifier: GPL-3.0-only

private final class ReceiveNotificationTestPreferences {
    func stringArray(forKey key: String) -> [String]? { nil }
    func bool(forKey key: String) -> Bool { false }
    func object(forKey key: String) -> Any? { nil }
    func data(forKey key: String) -> Data? { nil }
    func string(forKey key: String) -> String? { nil }
    func dictionary(forKey key: String) -> [String: Any]? { nil }
    func set(_ value: Any?, forKey key: String) {}
}

private let testPreferences = ReceiveNotificationTestPreferences()

private struct TestNotificationSettings: Sendable {
    var authorizationStatus: UNAuthorizationStatus = .authorized
    var alertSetting: UNNotificationSetting = .enabled
    var alertStyle: UNAlertStyle = .banner
}

private var testSettings: [@Sendable (TestNotificationSettings) -> Void] = []
private var testFinishedSettings = 0
private var testNotifications: [UNNotificationRequest] = []
private var testPosts: [@Sendable ((any Error)?) -> Void] = []
private var testFinishedPosts = 0
private var testOpenedWindows = 0
private var testDecisions: [(id: String, accept: Bool)] = []
private var testPendingRemovals: [String] = []
private var testDeliveredRemovals: [String] = []

private func testReadNotificationSettings(_ completion: @escaping @Sendable (TestNotificationSettings) -> Void) {
    testSettings.append(completion)
}

private func testAddNotification(_ request: UNNotificationRequest, completionHandler: @escaping @Sendable ((any Error)?) -> Void) {
    testNotifications.append(request)
    testPosts.append(completionHandler)
}

private func testRemovePendingNotificationRequests(_ ids: [String]) { testPendingRemovals += ids }
private func testRemoveDeliveredNotifications(_ ids: [String]) { testDeliveredRemovals += ids }

private func waitForNotificationTest(_ condition: () -> Bool) async {
    let deadline = ContinuousClock.now + .seconds(2)
    while !condition() {
        precondition(ContinuousClock.now < deadline, "Notification callback did not complete")
        try? await Task.sleep(for: .milliseconds(1))
    }
}

private func resolveSettings(_ settings: TestNotificationSettings = .init()) async {
    let expected = testFinishedSettings + 1
    testSettings.removeFirst()(settings)
    await waitForNotificationTest { testFinishedSettings == expected }
}

private func resolvePost(failed: Bool = false) async {
    let expected = testFinishedPosts + 1
    testPosts.removeFirst()(failed ? CocoaError(.fileWriteUnknown) : nil)
    await waitForNotificationTest { testFinishedPosts == expected }
}

extension AppModel {
    fileprivate func testReceiveOfferNotifications() async {
        func request(_ id: String, brand: String = "Xiaomi") {
            updateTransfer(["id": id, "direction": "receive", "state": "request", "device_brand": brand,
                            "device_identifier": "", "transport_identifier": "",
                            "name": "first.txt", "count": 2, "total": NSNumber(value: 10),
                            "offeredFiles": [["first.txt", 10], ["last.txt", 0]]])
        }
        func transfer(_ id: String) -> Transfer { transfers.first { $0.id == id }! }
        func close(_ id: String, state: String = "cancelled") {
            updateTransfer(["id": id, "state": state])
        }

        // Fresh permission can differ from the value recorded at launch.
        notificationsAllowed = false
        request("banner")
        let bannerID = receiveOffers["banner"]?.notificationID
        request("banner")
        precondition(testSettings.count == 1 && testNotifications.isEmpty && testOpenedWindows == 0)
        precondition(bannerID != nil && receiveOffers["banner"]?.notificationID == bannerID)
        precondition(receiveOffers["banner"]?.files.last?.name == "last.txt" && canDecide(transfer("banner")))
        await resolveSettings()
        let banner = testNotifications.last!
        precondition(banner.identifier == bannerID && banner.content.categoryIdentifier == "receive")
        precondition(Self.notificationTransferID(banner) == "banner" && !banner.content.body.contains("last.txt"))
        request("banner")
        precondition(testSettings.isEmpty && testNotifications.count == 1)
        await resolvePost()
        precondition(testOpenedWindows == 0 && testDecisions.isEmpty)
        decide(transfer("banner"), accept: true)
        request("banner")
        decide(transfer("banner"), accept: true)
        precondition(testDecisions.count == 1 && testDecisions[0].id == "banner" && testDecisions[0].accept)
        precondition(testSettings.isEmpty && receiveOffers["banner"] == nil)
        precondition(testPendingRemovals.contains(banner.identifier) && testDeliveredRemovals.contains(banner.identifier))
        close("banner")

        notificationsAllowed = true
        let blockedSettings: [TestNotificationSettings] = [
            .init(authorizationStatus: .denied),
            .init(authorizationStatus: .notDetermined),
            .init(authorizationStatus: .provisional),
            .init(alertSetting: .disabled),
            .init(alertSetting: .notSupported),
            .init(alertStyle: .none),
        ]
        for (i, settings) in blockedSettings.enumerated() {
            let id = "fallback-\(i)"
            request(id)
            await resolveSettings(settings)
            request(id)
            precondition(testOpenedWindows == i + 1 && testNotifications.count == 1 && testSettings.isEmpty)
            precondition(receiveOffers[id]?.files.count == 2 && receiveOffers[id]?.notificationID == nil)
            precondition(canDecide(transfer(id)) && testDecisions.count == 1)
            close(id, state: "declined")
            precondition(receiveOffers[id] == nil && !canDecide(transfer(id)))
        }
        let windows = testOpenedWindows

        request("withdrawn")
        close("withdrawn")
        await resolveSettings(.init(alertStyle: .none))
        request("expired")
        close("expired", state: "declined")
        await resolveSettings()
        precondition(testOpenedWindows == windows && testNotifications.count == 1)

        request("manual")
        decide(transfer("manual"), accept: false)
        await resolveSettings()
        precondition(testDecisions.count == 2 && testDecisions[1].id == "manual" && !testDecisions[1].accept)
        precondition(testOpenedWindows == windows && testNotifications.count == 1 && receiveOffers["manual"] == nil)
        close("manual")

        request("policy-change")
        changeTrustedOnly(true)
        request("trusted-only")
        precondition(receiveOffers.isEmpty && testSettings.count == 1)
        precondition(!canDecide(transfer("trusted-only")))
        changeTrustedOnly(false)
        await resolveSettings()
        precondition(testOpenedWindows == windows && testNotifications.count == 1)
        close("policy-change")
        close("trusted-only")

        request("replacement")
        let oldID = receiveOffers["replacement"]?.notificationID
        close("replacement")
        request("replacement")
        let replacementID = receiveOffers["replacement"]?.notificationID
        precondition(oldID != nil && replacementID != nil && oldID != replacementID)
        await resolveSettings(.init(alertStyle: .none))
        precondition(testOpenedWindows == windows && testNotifications.count == 1)
        await resolveSettings(.init(alertStyle: .alert))
        precondition(testNotifications.count == 2 && testNotifications.last?.identifier == replacementID)
        close("replacement")
        await resolvePost(failed: true)
        precondition(testOpenedWindows == windows && testPendingRemovals.filter { $0 == replacementID }.count == 2)
        precondition(testDeliveredRemovals.filter { $0 == replacementID }.count == 2)

        request("post-failed")
        await resolveSettings()
        await resolvePost(failed: true)
        precondition(testOpenedWindows == windows + 1 && canDecide(transfer("post-failed")))
        close("post-failed")

        #if VENDOR_BETA
        notificationsAllowed = false
        request("vivo", brand: "vivo")
        precondition(testSettings.isEmpty && testOpenedWindows == windows + 2 && canDecide(transfer("vivo")))
        close("vivo")
        #endif
        precondition(receiveOffers.isEmpty && testDecisions.count == 2)
    }
}

await AppModel().testReceiveOfferNotifications()
print("Receive offer notification tests passed")
