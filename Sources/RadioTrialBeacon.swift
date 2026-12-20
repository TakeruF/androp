// SPDX-License-Identifier: GPL-3.0-only
import CoreBluetooth
import Foundation

/// An isolated, short-lived advertiser. The regular manager keeps its GATT
/// service and connected centrals, but must stop advertising before this starts.
/// A fresh manager per sample keeps a late callback from completing another slot.
@MainActor
final class RadioTrialBeacon: NSObject, @preconcurrency CBPeripheralManagerDelegate {
    private var manager: CBPeripheralManager?
    private let sample: RadioSample
    private var requested = false
    private var started: ((Bool) -> Void)?
    var isAdvertising: Bool { manager?.isAdvertising == true }

    init(sample: RadioSample) { self.sample = sample }

    func start(_ completion: @escaping (Bool) -> Void) {
        guard manager == nil else { return }
        started = completion
        manager = CBPeripheralManager(delegate: self, queue: .main,
                                      options: [CBPeripheralManagerOptionShowPowerAlertKey: false])
    }

    static func fields(_ sample: RadioSample) -> [String: Any] {
        var ids = [CBUUID(string: "FFF0")]
        if let service = sample.service { ids.append(CBUUID(nsuuid: service)) }
        return [CBAdvertisementDataServiceUUIDsKey: ids, CBAdvertisementDataLocalNameKey: sample.name]
    }

    func peripheralManagerDidUpdateState(_ peripheral: CBPeripheralManager) {
        guard peripheral === manager else { return }
        switch peripheral.state {
        case .poweredOn:
            guard !requested else { return }
            requested = true
            peripheral.startAdvertising(Self.fields(sample))
        case .unknown, .resetting:
            if requested { complete(false) }
        default:
            complete(false)
        }
    }

    func peripheralManagerDidStartAdvertising(_ peripheral: CBPeripheralManager, error: (any Error)?) {
        guard peripheral === manager, requested else { return }
        complete(error == nil)
    }

    private func complete(_ success: Bool) {
        let callback = started
        started = nil
        callback?(success)
    }

    func stop() {
        started = nil
        manager?.delegate = nil
        if manager?.state == .poweredOn { manager?.stopAdvertising() }
        // Keep the manager until the owner observes isAdvertising == false.
    }
}
