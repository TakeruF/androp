// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors
import AppKit
import CoreBluetooth
import Observation
import Foundation

@Observable @MainActor
final class Probe: NSObject, @preconcurrency CBCentralManagerDelegate, @preconcurrency CBPeripheralDelegate {
    private(set) var scan: Scan = .idle
    private(set) var elapsed = 0
    private(set) var candidates: [Candidate] = []
    private(set) var check = Check()
    private(set) var truncated = false
    private(set) var sawFE35: Bool?
    private(set) var comparison: LabComparison?
    private(set) var needsFocus = false
    var duration: Int { comparison == nil ? Union.seconds : Union.seconds * 2 }
    var selection: Int?

    private var manager: CBCentralManager?
    private var devices: [CBPeripheral] = []
    private var active: CBPeripheral?
    private var service: CBService?
    private var status: CBCharacteristic?
    private var timer: Task<Void, Never>?
    private let serviceID = CBUUID(string: "9955")
    private let statusID = CBUUID(string: "9954")
    private let p2pID = CBUUID(string: "9953")

    var scanning: Bool { scan == .waiting || scan == .scanning }
    var busy: Bool { scanning || check.step.busy }
    var canCheck: Bool {
        guard scan == .completed, check.step == .idle, let selection,
              candidates.indices.contains(selection) else { return false }
        return candidates[selection].evidence.has3331
    }
    var report: Report {
        Report(scan: scan, scanSeconds: elapsed, truncated: truncated,
               candidates: candidates.map(\.evidence), check: check, sawFE35ServiceData: sawFE35, comparison: comparison)
    }

    enum Mode { case regular, fe35, compare }

    func start(_ mode: Mode = .regular) {
        guard !busy else { return }
        clear()
        if mode == .fe35 { sawFE35 = false }
        if mode == .compare { comparison = LabComparison() }
        preparePass()
    }

    private func preparePass() {
        scan = .waiting
        manager = CBCentralManager(delegate: self, queue: .main, options: [
            CBCentralManagerOptionShowPowerAlertKey: false
        ])
    }

    func clear() {
        cancel()
        manager?.delegate = nil
        manager = nil
        selection = nil
        sawFE35 = nil
        comparison = nil
        devices.removeAll()
        candidates.removeAll()
        check = Check()
        truncated = false
        elapsed = 0
        scan = .idle
    }

    func cancel() {
        if scanning { stopScanning(.cancelled) }
        if check.step.busy { finish(.cancelled) }
    }

    private func stopScanning(_ reason: Scan) {
        timer?.cancel()
        timer = nil
        needsFocus = false
        if manager?.isScanning == true { manager?.stopScan() }
        scan = reason
    }

    func centralManagerDidUpdateState(_ central: CBCentralManager) {
        guard central === manager, scanning || check.step.busy || canSelect else { return }
        if central.state != .poweredOn {
            if check.step.busy { finish(.disconnected) }
            switch central.state {
            case .unauthorized: stopScanning(.unauthorized)
            case .poweredOff: stopScanning(.poweredOff)
            case .unsupported: stopScanning(.unsupported)
            default: stopScanning(.unavailable)
            }
            return
        }
        guard scan == .waiting, timer == nil else { return }
        // Let the foreground transition settle after the button press. Each
        // comparison pass owns a new manager so late discoveries are ignored.
        timer = Task { [weak self] in
            guard let self else { return }
            if comparison != nil {
                var gate = ForegroundGate()
                while true {
                    guard !Task.isCancelled, central === manager, scan == .waiting else { return }
                    let active = NSApp.isActive
                    needsFocus = !active
                    if gate.sample(active: active) { break }
                    do { try await Task.sleep(for: .milliseconds(150)) } catch { return }
                }
            }
            guard central.state == .poweredOn else { return stopScanning(.unavailable) }
            let filters = comparison == nil ? Union.scanServices : Union.baselineServices
            let unfiltered = sawFE35 != nil || comparison?.unfiltered != nil
            comparison?.beginPass(active: NSApp.isActive)
            scan = .scanning
            central.scanForPeripherals(withServices: unfiltered ? nil : filters.map { CBUUID(string: $0) },
                                       options: [CBCentralManagerScanOptionAllowDuplicatesKey: true])
            for _ in 1...Union.seconds {
                do { try await Task.sleep(for: .seconds(1)) } catch { return }
                guard !Task.isCancelled, central === manager, scan == .scanning else { return }
                comparison?.sample(active: NSApp.isActive, scanning: central.isScanning)
                elapsed += 1
            }
            if comparison != nil && comparison?.unfiltered == nil {
                central.stopScan()
                central.delegate = nil
                comparison?.unfiltered = LabPass()
                timer = nil
                preparePass()
            } else {
                stopScanning(.completed)
            }
        }
    }

    var canSelect: Bool { scan == .completed && check.step == .idle }

    func centralManager(_ central: CBCentralManager, didDiscover device: CBPeripheral,
                        advertisementData ad: [String: Any], rssi: NSNumber) {
        guard central === manager, scan == .scanning else { return }
        let services = ad[CBAdvertisementDataServiceUUIDsKey] as? [CBUUID] ?? []
        let data = ad[CBAdvertisementDataServiceDataKey] as? [CBUUID: Data] ?? [:]
        if sawFE35 != nil {
            if Union.hasFE35(services: services.map(\.uuidString), dataKeys: data.keys.map(\.uuidString)) {
                sawFE35 = true
            }
            return
        }
        if comparison != nil {
            let keys = services.map(\.uuidString)
            let fields = Dictionary(data.map { ($0.key.uuidString, $0.value) }, uniquingKeysWith: { first, _ in first })
            if comparison?.unfiltered != nil {
                comparison?.unfiltered?.observe(services: keys, data: fields)
            } else {
                comparison?.filtered.observe(services: keys, data: fields)
            }
            return
        }
        let existing = devices.firstIndex { $0.identifier == device.identifier }
        var peer = existing.map { candidates[$0] } ?? Candidate()
        peer.merge(services: services.map(\.uuidString),
                   payloads: Dictionary(data.map { ($0.key.uuidString, $0.value) }, uniquingKeysWith: { first, _ in first }),
                   localName: ad[CBAdvertisementDataLocalNameKey] as? String)
        guard peer.evidence.has3331 || peer.evidence.hasScanOnlyService else { return }
        if let existing {
            candidates[existing] = peer
            devices[existing] = device
        } else if devices.count < Union.maximumCandidates {
            devices.append(device)
            candidates.append(peer)
        } else {
            truncated = true
        }
    }

    func readSelected() {
        guard canCheck, let selection, let manager, manager.state == .poweredOn,
              check.begin(candidates[selection].evidence) else { return }
        let device = devices[selection]
        active = device
        device.delegate = self
        manager.connect(device)
        timer = Task { [weak self] in
            do { try await Task.sleep(for: .seconds(12)) } catch { return }
            if !Task.isCancelled { self?.finish(.timeout) }
        }
    }

    private func finish(_ error: Step? = nil) {
        if let error { check.stop(error) }
        timer?.cancel()
        timer = nil
        if let active {
            active.delegate = nil
            if active.state != .disconnected { manager?.cancelPeripheralConnection(active) }
        }
        active = nil
        service = nil
        status = nil
    }

    func centralManager(_ central: CBCentralManager, didConnect peripheral: CBPeripheral) {
        guard central === manager, peripheral === active, check.connected() else { return }
        peripheral.discoverServices([serviceID])
    }

    func centralManager(_ central: CBCentralManager, didFailToConnect peripheral: CBPeripheral, error: (any Error)?) {
        if central === manager && peripheral === active { finish(.failed) }
    }

    func centralManager(_ central: CBCentralManager, didDisconnectPeripheral peripheral: CBPeripheral, error: (any Error)?) {
        if central === manager && peripheral === active { finish(.disconnected) }
    }

    func peripheral(_ peripheral: CBPeripheral, didDiscoverServices error: (any Error)?) {
        guard peripheral === active, check.step == .services else { return }
        guard error == nil else { return finish(.failed) }
        let matches = peripheral.services?.filter { $0.uuid == serviceID } ?? []
        service = matches.first
        guard check.foundServices(count: matches.count), let service else { return finish() }
        peripheral.discoverCharacteristics([statusID, p2pID], for: service)
    }

    func peripheral(_ peripheral: CBPeripheral, didDiscoverCharacteristicsFor service: CBService, error: (any Error)?) {
        guard peripheral === active, service === self.service, check.step == .characteristics else { return }
        guard error == nil else { return finish(.failed) }
        let chars = service.characteristics ?? []
        status = chars.first { $0.uuid == statusID }
        guard check.shouldRead(hasStatus: status != nil, readable: status?.properties.contains(.read) == true,
                               hasP2P: chars.contains { $0.uuid == p2pID }), let status else { return finish() }
        peripheral.readValue(for: status)
    }

    func peripheral(_ peripheral: CBPeripheral, didUpdateValueFor characteristic: CBCharacteristic, error: (any Error)?) {
        guard peripheral === active, characteristic === status, check.step == .reading else { return }
        guard error == nil else { return finish(.failed) }
        check.received(characteristic.value)
        finish()
    }
}
