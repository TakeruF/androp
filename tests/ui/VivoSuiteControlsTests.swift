// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

// Exercise the production menu and SwiftUI controls without touching launchd,
// the user's preferences, an actual phone, or any other anDrop instance.
// A transparent background locates the real button for an in-process click.
struct SuiteButtonMarker: NSViewRepresentable {
    final class Marker: NSView {
        override func hitTest(_ point: NSPoint) -> NSView? { nil }
    }
    func makeNSView(context: Context) -> Marker { Marker() }
    func updateNSView(_ view: Marker, context: Context) {}
    static func find(in view: NSView?) -> Marker? {
        if let marker = view as? Marker { return marker }
        for child in view?.subviews ?? [] {
            if let marker = find(in: child) { return marker }
        }
        return nil
    }
}

var suiteTestPrepare: (NSAlert) -> Void = { _ in
    preconditionFailure("Unexpected vivo Office Kit confirmation")
}

extension AppModel {
    func exerciseVivoPauseControls() throws {
        let pipe = Pipe()
        input = pipe.fileHandleForWriting
        let oldLanguage = selectionTestDefaults.string(forKey: "language")
        defer { selectionTestDefaults.set(oldLanguage, forKey: "language") }
        selectionTestDefaults.set("zh", forKey: "language")
        trustedOnly = false
        destinationReady = true
        engineReady = true
        let menu = NSMenu()
        menu.autoenablesItems = false
        for _ in 0..<3 { menu.addItem(NSMenuItem()) }
        populateDiscoveryMenu(menu)
        precondition(menu.items.count == 3 && !showSuiteInPicker)
        // The helpers may still report the previous status before the next poll.
        vivoSuite = VivoSuite(installed: { false }, defaults: selectionTestDefaults)
        vivoSuiteState = .running
        populateDiscoveryMenu(menu)
        precondition(menu.items.count == 3 && !showSuiteControls && !canChangeSuite)
        vivoSuiteState = .paused
        populateDiscoveryMenu(menu)
        precondition(menu.items.count == 3 && !showSuiteControls && !showSuiteInPicker)
        updateHonorRequests([["id": String(repeating: "a", count: 32), "address": "192.168.1.20"]])
        populateDiscoveryMenu(menu)
        precondition(menu.items.count == 4 && menu.items.last?.action == #selector(answerHonor(_:)))
        updateHonorRequests([])
        populateDiscoveryMenu(menu)
        precondition(menu.items.count == 3)
        var serviceRunning = true
        vivoSuite = VivoSuite(installed: { true }, defaults: selectionTestDefaults) { request in
            switch request {
            case .pause: serviceRunning = false; return .stopped
            case .status: return serviceRunning ? .running : .stopped
            case .resume: serviceRunning = true; return .running
            }
        }
        connectVivoSuite()
        func waitFor(_ state: VivoSuite.State) {
            let until = Date(timeIntervalSinceNow: 2)
            repeat {
                RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.025))
            } while vivoSuiteState != state && Date() < until
            precondition(vivoSuiteState == state)
        }
        func menuAction(_ label: String, confirm: Bool) {
            populateDiscoveryMenu(menu)
            precondition(menu.items.count == 4)
            let row = menu.items[3]
            precondition(row.title == "\(label) vivo 办公套件…" && row.isEnabled && row.target === self)
            let original = suiteTestPrepare
            defer { suiteTestPrepare = original }
            var prompted = false
            suiteTestPrepare = { dialog in
                precondition(!prompted && dialog.messageText == "\(label) vivo 办公套件？")
                precondition(dialog.buttons.map(\.title) == ["确认", "取消"])
                precondition(dialog.buttons[1].keyEquivalent == "\u{1b}")
                prompted = true
                // Drive the actual modal buttons without activating the test app.
                dialog.window.alphaValue = 0
                RunLoop.main.perform(inModes: [.modalPanel]) {
                    MainActor.assumeIsolated {
                        precondition(NSApp.modalWindow === dialog.window)
                        dialog.buttons[confirm ? 0 : 1].performClick(nil)
                    }
                }
            }
            menu.performActionForItem(at: 3)
            precondition(prompted)
        }
        precondition(vivoDiagnosticState == .officeKit && showSuiteInPicker)
        menuAction("暂停", confirm: false)
        waitFor(.running)
        precondition(serviceRunning && !vivoSuite.needsRestoreAtExit)
        menuAction("暂停", confirm: true)
        waitFor(.paused)
        precondition(canUseVivo)
        menuAction("恢复", confirm: false)
        waitFor(.paused)
        precondition(!serviceRunning && vivoSuite.needsRestoreAtExit)
        // While an engine is alive the restore action must wait for the
        // matching release, even if an older acknowledgement arrives first.
        let stub = Process()
        let lifetime = Pipe()
        stub.executableURL = URL(fileURLWithPath: "/bin/cat")
        stub.standardInput = lifetime
        try stub.run()
        process = stub
        menuAction("恢复", confirm: true)
        waitFor(.resuming)
        guard let token = pendingVivoRelease else { preconditionFailure("Missing port release") }
        func acknowledge(_ value: String) throws {
            consume(try JSONSerialization.data(withJSONObject: ["event":"vivo_released", "token":value]) + Data([10]))
        }
        try acknowledge("old-release")
        precondition(!canChangeSuite && pendingVivoRelease == token)
        try acknowledge(token)
        waitFor(.running)
        try lifetime.fileHandleForWriting.close()
        stub.waitUntilExit()
        process = nil
        trustedOnly = true
        precondition(!canChangeSuite && !showSuiteInPicker)
        trustedOnly = false

        func press(_ window: NSWindow, _ action: String) {
            window.setFrameOrigin(NSPoint(x: -9000, y: -8000))
            window.orderBack(nil)
            RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.15))
            window.contentView?.layoutSubtreeIfNeeded()
            let label = "vivo 办公套件 · " + action
            guard let marker = SuiteButtonMarker.find(in: window.contentView), suiteAction == action else {
                preconditionFailure("Missing \(label) in \(window.title)")
            }
            let center = marker.convert(NSPoint(x: marker.bounds.midX, y: marker.bounds.midY), to: nil)
            func mouse(_ type: NSEvent.EventType) -> NSEvent {
                NSEvent.mouseEvent(with: type, location: center, modifierFlags: [],
                                  timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                                  context: nil, eventNumber: 1, clickCount: 1, pressure: 1)!
            }
            let up = mouse(.leftMouseUp)
            NSApp.postEvent(up, atStart: true)
            window.sendEvent(mouse(.leftMouseDown))
            if let remaining = NSApp.nextEvent(matching: .leftMouseUp, until: .distantPast, inMode: .default, dequeue: true) {
                window.sendEvent(remaining)
            }
        }
        settingsPane = .transfers
        let settings = SettingsView.makeWindow(model: self)
        defer { settings.close() }
        press(settings, "暂停")
        waitFor(.paused)
        precondition(suiteDetail.contains("手动恢复") && suiteDetail.contains("退出 anDrop") && !suiteDetail.contains("分钟"))
        trustedOnly = true
        engineReady = false
        tickVivoSuite()
        RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.1))
        precondition(!serviceRunning && vivoSuiteState == .paused && canChangeSuite)
        press(settings, "立即恢复")
        waitFor(.running)
        trustedOnly = false
        engineReady = true
        precondition(serviceRunning)
        selectedFiles = [URL(fileURLWithPath: "/tmp/anDrop-test.pdf")]
        prepareRecipientPanel()
        guard let panel = recipientPanel else { preconditionFailure("Missing picker") }
        defer { panel.close() }
        press(panel, "暂停")
        waitFor(.paused)
        press(settings, "立即恢复")
        waitFor(.running)
        input = nil
        try pipe.fileHandleForWriting.close()
        let holds = try pipe.fileHandleForReading.readDataToEndOfFile().split(separator: 10).compactMap { line -> Bool? in
            let row = try JSONSerialization.jsonObject(with: Data(line)) as! [String:Any]
            return row["command"] as? String == "vivo_hold" ? row["value"] as? Bool : nil
        }
        precondition(holds == [true, false, true, true] + [true, false, true] + [true, false, true])
    }
}
try AppModel().exerciseVivoPauseControls()
print("vivo Office Kit controls passed")
