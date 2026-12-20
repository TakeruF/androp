// SPDX-License-Identifier: GPL-3.0-only
import Foundation
import CoreBluetooth

struct NativeAdvertisement {
    static let uuid = "00003331-0000-1000-8000-008123456789"
    let seed: UInt64
    var name: String { String(format: "anDrop-%04X", UInt16(truncatingIfNeeded: seed)) }
    var fields: [String: Data] {
        let suffix = "-0000-1000-8000-00805f9b34fb"
        // One printable ID split across both records. Repeat the first two
        // characters at the end for readers that pair third-party records.
        let hex = String(format: "%014llx", seed & 0x00ff_ffff_ffff_ffff)
        let id = Data((hex + hex.prefix(2)).utf8)
        let paddedName = Data(name.utf8) + Data(repeating: 0, count: 16 - name.utf8.count)
        // 0xff = third party, flags 0x02 = encrypted credentials, 2.4 GHz.
        return ["000002ff" + suffix: Data(id.prefix(6)),
                "0000ffff" + suffix: Data(id.suffix(10)) + paddedName + Data([1])]
    }

    func payload(includeFields: Bool) -> [String: Any] {
        var ad: [String: Any] = [
            CBAdvertisementDataServiceUUIDsKey: [CBUUID(string: Self.uuid)],
            CBAdvertisementDataLocalNameKey: name
        ]
        // Apple only documents UUIDs and a name for advertising. The request
        // for service data is an experiment. didStartAdvertising cannot verify it.
        if includeFields { ad[CBAdvertisementDataServiceDataKey] = fields }
        return ad
    }
}

struct NativeATT {
    let status: Data
    private(set) var reader: UUID?
    private(set) var consumed = false

    init(status: Data) { self.status = status }

    mutating func read(from peer: UUID, offset: Int) -> Data? {
        guard !consumed, (0...status.count).contains(offset),
              reader.map({ $0 == peer }) ?? (offset == 0) else { return nil }
        reader = peer
        return status.subdata(in: offset..<status.count)
    }

    mutating func offer(_ pieces: [(UUID, Int, Data)]) -> Data? {
        guard let reader, !consumed, (1...512).contains(pieces.count) else { return nil }
        var data = Data()
        for (peer, offset, part) in pieces {
            guard peer == reader, offset == data.count, !part.isEmpty,
                  part.count <= 512 - offset else { return nil }
            data.append(part)
        }
        guard let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              ["ssid", "psk", "mac", "key", "id"].allSatisfy({object[$0] is String}),
              object["port"] is Int else { return nil }
        consumed = true
        return data
    }
}

@MainActor
final class NativeRadio: NSObject, @preconcurrency CBPeripheralManagerDelegate {
    private let serviceID = CBUUID(string: "9955")
    private let readID = CBUUID(string: "9954")
    private let writeID = CBUUID(string: "9953")
    private var manager: CBPeripheralManager?
    private var exchange: NativeATT
    private let ad: [String: Any]
    private let stage: (String, Data?) -> Void
    private var advertising = false
    private var deadline = ContinuousClock.now

    init(status: Data, ad: [String: Any], stage: @escaping (String, Data?) -> Void) {
        self.exchange = NativeATT(status: status)
        self.ad = ad
        self.stage = stage
    }

    func start() {
        manager = CBPeripheralManager(delegate: self, queue: .main,
            options: [CBPeripheralManagerOptionShowPowerAlertKey: false])
    }

    func stop() {
        advertising = false
        manager?.delegate = nil
        if manager?.state == .poweredOn {
            manager?.stopAdvertising()
            manager?.removeAllServices()
        }
        manager = nil
    }

    func peripheralManagerDidUpdateState(_ peripheral: CBPeripheralManager) {
        guard manager === peripheral, peripheral.state != .unknown else { return }
        guard peripheral.state == .poweredOn else { return stage("unavailable", nil) }
        let service = CBMutableService(type: serviceID, primary: true)
        service.characteristics = [
            CBMutableCharacteristic(type: readID, properties: [.read], value: nil, permissions: [.readable]),
            CBMutableCharacteristic(type: writeID, properties: [.write], value: nil, permissions: [.writeable])
        ]
        peripheral.add(service)
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, didAdd service: CBService, error: Error?) {
        guard manager === peripheral else { return }
        guard error == nil, service.uuid == serviceID else { return stage("service_failed", nil) }
        peripheral.startAdvertising(ad)
    }

    func peripheralManagerDidStartAdvertising(_ peripheral: CBPeripheralManager, error: Error?) {
        guard manager === peripheral else { return }
        guard error == nil else { return stage("ad_failed", nil) }
        advertising = true
        deadline = .now + .seconds(75)
        stage("advertising", nil)
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, didReceiveRead request: CBATTRequest) {
        let first = exchange.reader == nil
        guard manager === peripheral, advertising, ContinuousClock.now < deadline,
              request.characteristic.service?.uuid == serviceID, request.characteristic.uuid == readID,
              let status = exchange.read(from: request.central.identifier, offset: request.offset) else {
            return peripheral.respond(to: request, withResult: .readNotPermitted)
        }
        request.value = status
        peripheral.respond(to: request, withResult: .success)
        if first {
            deadline = .now + .seconds(20)
            stage("read", nil)
        }
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, didReceiveWrite requests: [CBATTRequest]) {
        guard let first = requests.first else { return }
        guard manager === peripheral, advertising, ContinuousClock.now < deadline,
              requests.count <= 512, requests.allSatisfy({
                  $0.characteristic.service?.uuid == serviceID && $0.characteristic.uuid == writeID
              }), let data = exchange.offer(requests.map({ ($0.central.identifier, $0.offset, $0.value ?? Data()) })) else {
            return peripheral.respond(to: first, withResult: .writeNotPermitted)
        }
        peripheral.respond(to: first, withResult: .success)
        advertising = false
        peripheral.stopAdvertising()
        stage("write", data)
    }
}
