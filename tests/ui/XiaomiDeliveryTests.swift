// SPDX-License-Identifier: GPL-3.0-only
// Appended to the isolated production model by test_outgoing_selection.py.
extension AppModel {
    func exerciseXiaomiDelivery() async throws {
        let fm = FileManager.default
        let folder = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        defer { try? fm.removeItem(at: folder) }
        destination = folder.path
        destinationReady = true
        let id = UUID()
        let ready = xiaomiDelivery.root.appendingPathComponent("Ready/" + id.uuidString)
        try fm.createDirectory(at: ready, withIntermediateDirectories: true)
        let staged = ready.appendingPathComponent("test.jpg")
        try Data("receipt".utf8).write(to: staged)
        collectXiaomiFiles()
        await xiaomiDeliveryTask?.value
        precondition(xiaomiDeliveryFailed && fm.fileExists(atPath: staged.path))
        precondition(!transfers.contains { $0.id.hasPrefix("mi-incoming:") })
        try fm.createDirectory(at: folder, withIntermediateDirectories: true)
        let existing = folder.appendingPathComponent("test.jpg")
        try Data("old".utf8).write(to: existing)
        var imported: [URL] = []
        photosImportDependencies = PhotosImporter.Dependencies(authorize: { .authorized },
            create: { plan in imported.append(plan.source) }, status: { .authorized })
        autoImportToPhotos = true
        collectXiaomiFiles()
        precondition(busy)
        collectXiaomiFiles()
        await xiaomiDeliveryTask?.value
        await photosImportTask?.value
        collectXiaomiFiles()
        precondition(!busy && !xiaomiDeliveryFailed && !fm.fileExists(atPath: staged.path))
        let unchanged = try Data(contentsOf: existing)
        precondition(unchanged == Data("old".utf8))
        let importedURL = folder.appendingPathComponent("test (1).jpg")
        precondition(imported == [importedURL.resolvingSymlinksInPath()])
        let history = try JSONDecoder().decode([Transfer].self, from: selectionTestDefaults.data(forKey: "history")!)
        let received = history.filter { $0.id == "mi-incoming:" + id.uuidString }
        precondition(received.count == 1 && received[0].state == "complete" && received[0].direction == "receive")
        precondition(received[0].deviceBrand == "Xiaomi" && received[0].paths == [importedURL.path])
        precondition(received[0].photosImport?.importedCount == 1 && received[0].total == 7)
        precondition(selectionTestNotificationRequests.contains {
            $0.identifier == "result-" + received[0].id && $0.content.categoryIdentifier == "photos-imported"
        })
        print("Xiaomi saved file, retry, history, notification and Photos scenarios passed")
    }
}
