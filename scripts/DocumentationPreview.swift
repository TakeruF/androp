// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors
// Appended to a disposable copy of the production UI by render-docs.py.

@MainActor func renderDocumentation<V: View>(_ view: V, to url: URL) throws {
    let host = NSHostingView(rootView: view.environment(\.colorScheme, .dark).background(Color(nsColor: .windowBackgroundColor)))
    host.appearance = NSAppearance(named: .darkAqua)
    host.frame = NSRect(origin: .zero, size: host.fittingSize)
    let window = NSWindow(contentRect: host.bounds, styleMask: [.borderless], backing: .buffered, defer: false)
    window.appearance = NSAppearance(named: .darkAqua)
    window.contentView = host
    // Let SwiftUI preference-driven grid measurements settle before capturing.
    for _ in 0..<4 {
        RunLoop.current.run(until: Date().addingTimeInterval(0.025))
        window.setContentSize(host.fittingSize)
        host.layoutSubtreeIfNeeded()
    }
    try renderView(host, to: url)
    window.contentView = nil
}

@MainActor func renderView(_ host: NSView, to url: URL) throws {
    let size = host.bounds.size
    guard size.width > 0, size.height > 0,
          let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil,
              pixelsWide: Int(ceil(size.width * 2)), pixelsHigh: Int(ceil(size.height * 2)),
              bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
              isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)
    else { throw CocoaError(.fileWriteUnknown) }
    bitmap.size = size
    host.displayIfNeeded()
    host.cacheDisplay(in: host.bounds, to: bitmap)
    guard let png = bitmap.representation(using: .png, properties: [:]) else {
        throw CocoaError(.fileWriteUnknown)
    }
    try png.write(to: url)
}

let documentationApp = NSApplication.shared
// No application delegate is installed, and no UI window is shown.
documentationApp.appearance = NSAppearance(named: .darkAqua)
if let icon = Bundle.main.url(forResource: "AppIcon", withExtension: "icns").flatMap(NSImage.init(contentsOf:)) {
    documentationApp.applicationIconImage = icon
}
let imageDirectory = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
for language in ["zh", "en"] {
    UserDefaults.standard.setVolatileDomain([
        "language": language, "trustedOnly": false, "trustedDevices": try JSONEncoder().encode([
            RememberedDevice(id: "sender:" + String(repeating: "a", count: 64), name: language == "zh" ? "工作手机" : "Work phone", kind: "phone", brand: "OPPO"),
            RememberedDevice(id: "sender:" + String(repeating: "b", count: 64), name: language == "zh" ? "旅行平板" : "Travel tablet", kind: "tablet", brand: "OPPO"),
        ]), "rememberedDevices": Data(), "customSharingName": "", "peerAliases": [String: String](),
        "receivedDeviceNames": Data(), "hiddenRecipients": try JSONEncoder().encode(HiddenDevices()),
        "destination": "~/Downloads", "enabled": true,
    ], forName: UserDefaults.argumentDomain)
    let model = AppModel()
    model.engineReady = true
    model.updates.checkStatus = .current
    model.updates.lastCheckDate = Date().addingTimeInterval(-180)
    model.notificationsAllowed = true
    model.finderSharingStatus = .needsSetup
    model.destination = "~/Downloads"
    model.selectedFiles = [URL(fileURLWithPath: "/mock/Project.pdf")]
    let names = language == "zh" ? ["工作手机", "旅行平板", "华为手机", "小米电脑", "华为电脑", "荣耀电脑"]
        : ["Work phone", "Travel tablet", "Huawei phone", "Xiaomi computer", "Huawei computer", "HONOR computer"]
    model.peers = [
        Peer(id: "mock-phone", name: names[0], brand: "OPPO", kind: .phone),
        Peer(id: "mock-tablet", name: names[1], brand: "OPPO", kind: .tablet),
        Peer(id: "mock-huawei", name: names[2], brand: "Huawei", kind: .phone),
        Peer(id: "mock-xiaomi", name: names[3], brand: "Xiaomi", kind: .computer),
        Peer(id: "mock-huawei-pc", name: names[4], brand: "Huawei", kind: .computer),
        Peer(id: "mock-honor-pc", name: names[5], brand: "HONOR", kind: .computer),
    ]
    try renderDocumentation(RecipientView(model: model), to: imageDirectory.appendingPathComponent("recipients-\(language).png"))
    model.outgoing = [
        OutgoingPresentation(id: "mock-transfer", peer: model.peers[0], files: model.selectedFiles),
        OutgoingPresentation(id: "mock-huawei-transfer", peer: model.peers[2], files: model.selectedFiles),
    ]
    model.transfers = [
        Transfer(id: "mock-transfer", direction: "send", peer: names[0], state: "transferring", name: "Project.pdf", total: 100, completed: 42),
        Transfer(id: "mock-huawei-transfer", direction: "send", peer: names[2], state: "transferring", name: "Project.pdf", total: 100, completed: 68),
    ]
    try renderDocumentation(RecipientView(model: model), to: imageDirectory.appendingPathComponent("sending-\(language).png"))
    model.outgoing = []
    model.transfers = []
    for pane in SettingsPane.allCases {
        model.settingsPane = pane
        let name = pane == .general ? "settings" : "settings-\(pane.rawValue)"
        // The navigation controls live in the native window toolbar, outside the hosting view.
        let window = SettingsView.makeWindow(model: model)
        window.appearance = NSAppearance(named: .darkAqua)
        RunLoop.current.run(until: Date().addingTimeInterval(0.15))
        guard let frame = window.contentView?.superview else { throw CocoaError(.fileWriteUnknown) }
        try renderView(frame, to: imageDirectory.appendingPathComponent("\(name)-\(language).png"))
        window.close()
    }
    model.transfers = [
        Transfer(id: "mock-received", direction: "receive", peer: names[0], state: "complete", deviceIdentifier: "sender:" + String(repeating: "a", count: 64), deviceKind: "phone", deviceBrand: "OPPO"),
        Transfer(id: "mock-sent", direction: "send", peer: names[1], state: "complete", deviceIdentifier: "00000000-0000-0000-0000-000000000002", deviceKind: "tablet", deviceBrand: "OPPO"),
        Transfer(id: "mock-history", direction: "receive", peer: names[2], state: "complete", deviceIdentifier: "huawei-key:" + String(repeating: "c", count: 64), deviceKind: "phone", deviceBrand: "Huawei"),
    ]
    model.peers = []
    try renderDocumentation(TrustedDevicesView(model: model), to: imageDirectory.appendingPathComponent("trusted-\(language).png"))
}
print("Rendered fourteen mock documentation images.")
