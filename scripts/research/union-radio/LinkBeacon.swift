// SPDX-License-Identifier: GPL-3.0-only
// Mac-only lab link. Advertise FFF0 and one per-run UUID. Only FFF0 hosts GATT.
import CoreBluetooth
import Darwin
import Foundation

private struct Configuration: Decodable {
    let session: UUID
    let status: Data

    static func parse(_ line: Data) -> Self? {
        guard line.count <= 1024, let value = try? JSONDecoder().decode(Self.self, from: line),
              (1...512).contains(value.status.count) else { return nil }
        return value
    }

    var advertisement: [String: Any] {
        // The caller has already derived the UUID from the ephemeral public key.
        // Preserve all 128 bits, including the UUID version and variant positions.
        [CBAdvertisementDataServiceUUIDsKey: [CBUUID(string: "FFF0"),
                                             CBUUID(string: session.uuidString)]]
    }
}

// The controller checks authentication and content separately. Only a sealed
// envelope is forwarded. Offsets are relative to one logical ATT value.
private struct Exchange {
    let status: Data
    private(set) var reader: UUID?
    private var bytes = Data()
    private var total: Int?
    private var next = 0
    private(set) var complete = false

    mutating func read(_ central: UUID, offset: Int) -> Data? {
        guard !complete, reader == nil ? offset == 0 : reader == central,
              (0...status.count).contains(offset) else { return nil }
        reader = central
        return status.subdata(in: offset..<status.count)
    }

    enum Write {
        case rejected(CBATTError.Code), partial, offer(Data)
    }

    // Validate the whole callback before committing any fragment.
    mutating func write(_ parts: [(UUID, Int, Data)]) -> Write {
        guard !parts.isEmpty, !complete, let reader else { return .rejected(.writeNotPermitted) }
        var packet = Data()
        for (central, offset, data) in parts {
            guard central == reader else { return .rejected(.insufficientAuthorization) }
            guard offset == packet.count else { return .rejected(.invalidOffset) }
            guard !data.isEmpty, data.count <= 512 - packet.count else {
                return .rejected(.invalidAttributeValueLength)
            }
            packet.append(data)
        }
        // Every logical write starts at ATT offset zero. A long ATT write may
        // supply several contiguous pieces of the same packet in this callback.
        guard packet.count > 3, packet[0] == 0xa1, Int(packet[1]) == next else {
            return .rejected(.invalidPdu)
        }
        let count = Int(packet[2])
        guard (1...32).contains(count), next < count, total == nil || count == total else {
            return .rejected(.invalidPdu)
        }
        let payload = packet.dropFirst(3)
        guard payload.count <= 512 - bytes.count else { return .rejected(.invalidAttributeValueLength) }
        var candidate = bytes
        candidate.append(contentsOf: payload)
        if next + 1 < count {
            guard candidate.count + count - next - 1 <= 512 else { return .rejected(.invalidAttributeValueLength) }
            bytes = candidate
            total = count
            next += 1
            return .partial
        }
        guard let object = try? JSONSerialization.jsonObject(with: candidate) as? [String: Any],
              object.count == 1, let sealed = object["sealed"] as? String,
              let ciphertext = Data(base64Encoded: sealed), ciphertext.count >= 28 else {
            return .rejected(.invalidPdu)
        }
        complete = true
        bytes.removeAll()
        return .offer(candidate)
    }

    init(_ status: Data) { self.status = status }
}

#if !LINK_OFFLINE_TEST
@MainActor
private final class Beacon: NSObject, @preconcurrency CBPeripheralManagerDelegate {
    private enum Phase { case input, waiting, adding, starting, ready, acknowledged }
    private var phase = Phase.input
    private var input = Data()
    private let stdinSource = DispatchSource.makeReadSource(fileDescriptor: STDIN_FILENO, queue: .main)
    private var signalSources = [DispatchSourceSignal]()
    private var peripheral: CBPeripheralManager?
    private var advertisement: [String: Any]?
    private let lab = CBUUID(string: "FFF0")
    private let readID = CBUUID(string: "9954")
    private let writeID = CBUUID(string: "9953")
    private var exchange = Exchange(Data())
    private let limit = ContinuousClock.now + .seconds(80)
    private var readLimit: ContinuousClock.Instant?

    func run() -> Never {
        signal(SIGPIPE, SIG_IGN)
        for code in [SIGTERM, SIGINT, SIGHUP] {
            signal(code, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: code, queue: .main)
            source.setEventHandler { self.finish("interrupted") }
            signalSources.append(source)
            source.resume()
        }
        stdinSource.setEventHandler { self.inputAvailable() }
        stdinSource.resume()
        Task {
            try? await Task.sleep(until: limit, clock: .continuous)
            finish("timeout")
        }
        dispatchMain()
    }

    private func event(_ object: [String: String]) {
        do {
            var line = try JSONSerialization.data(withJSONObject: object, options: [.withoutEscapingSlashes])
            line.append(10)
            try FileHandle.standardOutput.write(contentsOf: line)
        } catch {
            shutdown()
            exit(1)
        }
    }

    private func shutdown() {
        stdinSource.cancel()
        for source in signalSources { source.cancel() }
        peripheral?.delegate = nil
        if peripheral?.state == .poweredOn {
            peripheral?.stopAdvertising()
            peripheral?.removeAllServices()
        }
        peripheral = nil
    }

    private func finish(_ reason: String) -> Never {
        shutdown()
        if phase == .acknowledged { exit(0) }
        event(["event": "failed", "reason": reason])
        exit(1)
    }

    private func inputAvailable() {
        var buf = [UInt8](repeating: 0, count: 1025)
        let count = buf.withUnsafeMutableBytes { Darwin.read(STDIN_FILENO, $0.baseAddress, $0.count) }
        if count < 0 && (errno == EINTR || errno == EAGAIN) { return }
        guard count > 0 else { finish(count == 0 ? "stdin_closed" : "stdin_error") }
        guard phase == .input, count + input.count <= 1025 else { finish("bad_input") }
        input.append(contentsOf: buf.prefix(count))
        guard let end = input.firstIndex(of: 10) else {
            if input.count > 1024 { finish("bad_input") }
            return
        }
        guard end == input.count - 1,
              let config = Configuration.parse(Data(input[..<end])) else { finish("bad_input") }
        input.removeAll()
        advertisement = config.advertisement
        exchange = Exchange(config.status)
        phase = .waiting
        peripheral = CBPeripheralManager(delegate: self, queue: .main,
            options: [CBPeripheralManagerOptionShowPowerAlertKey: false])
    }

    func peripheralManagerDidUpdateState(_ peripheral: CBPeripheralManager) {
        guard peripheral === self.peripheral else { return }
        if peripheral.state == .unknown && phase == .waiting { return }
        guard peripheral.state == .poweredOn else { finish("bluetooth_unavailable") }
        guard phase == .waiting else { return }
        let service = CBMutableService(type: lab, primary: true)
        service.characteristics = [
            CBMutableCharacteristic(type: readID, properties: [.read], value: nil, permissions: [.readable]),
            CBMutableCharacteristic(type: writeID, properties: [.write], value: nil, permissions: [.writeable])
        ]
        phase = .adding
        peripheral.add(service)
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, didAdd service: CBService, error: Error?) {
        guard peripheral === self.peripheral, phase == .adding else { return }
        guard error == nil, service.uuid == lab, let advertisement else { finish("service_failed") }
        phase = .starting
        peripheral.startAdvertising(advertisement)
    }

    func peripheralManagerDidStartAdvertising(_ peripheral: CBPeripheralManager, error: Error?) {
        guard peripheral === self.peripheral, phase == .starting else { return }
        guard error == nil else { finish("advertise_failed") }
        phase = .ready
        event(["event": "ready"])
    }

    private var open: Bool {
        let now = ContinuousClock.now
        return phase == .ready && now < limit && now < (readLimit ?? limit)
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, didReceiveRead request: CBATTRequest) {
        guard peripheral === self.peripheral, open, request.characteristic.uuid == readID,
              request.characteristic.service?.uuid == lab else {
            peripheral.respond(to: request, withResult: .readNotPermitted)
            return
        }
        let first = exchange.reader == nil
        let central = request.central.identifier
        guard let data = exchange.read(central, offset: request.offset) else {
            peripheral.respond(to: request, withResult: exchange.reader == central
                ? .invalidOffset : .insufficientAuthorization)
            return
        }
        request.value = data
        if first {
            let end = ContinuousClock.now + .seconds(5)
            readLimit = end
            Task {
                try? await Task.sleep(until: end, clock: .continuous)
                if phase == .ready { finish("read_timeout") }
            }
        }
        peripheral.respond(to: request, withResult: .success)
        if first { event(["event": "read"]) }
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, didReceiveWrite requests: [CBATTRequest]) {
        guard let first = requests.first else { return }
        guard peripheral === self.peripheral, open, requests.count <= 512,
              requests.allSatisfy({ $0.characteristic.uuid == writeID && $0.characteristic.service?.uuid == lab })
        else {
            peripheral.respond(to: first, withResult: .writeNotPermitted)
            return
        }
        switch exchange.write(requests.map({ ($0.central.identifier, $0.offset, $0.value ?? Data()) })) {
        case .rejected(let code):
            peripheral.respond(to: first, withResult: code)
        case .partial:
            peripheral.respond(to: first, withResult: .success)
        case .offer(let data):
            phase = .acknowledged
            peripheral.respond(to: first, withResult: .success)
            peripheral.stopAdvertising()
            event(["event": "offer", "data": data.base64EncodedString()])
            Task {
                try? await Task.sleep(for: .seconds(1))
                finish("done")
            }
        }
    }
}

@main
private enum LinkBeacon {
    @MainActor static func main() {
        Beacon().run()
    }
}
#endif

#if LINK_OFFLINE_TEST
// Excludes the peripheral manager entirely. Does not touch the Bluetooth radio.
@main
private enum OfflineCheck {
    static func config(_ session: String, _ size: Int) -> Configuration? {
        let data = Data(repeating: 7, count: size).base64EncodedString()
        return Configuration.parse(try! JSONEncoder().encode(["session": session, "status": data]))
    }

    static func reject(_ result: Exchange.Write) {
        guard case .rejected = result else { preconditionFailure() }
    }
    static func more(_ result: Exchange.Write) {
        guard case .partial = result else { preconditionFailure() }
    }

    static func main() {
        let session = "00112233-4455-6677-c899-aabbccddeeff"
        precondition(config(session, 0) == nil && config(session, 513) == nil)
        precondition(config("FFF0", 1) == nil && config(session + "\n", 1) == nil)
        precondition(Configuration.parse(Data(#"{"name":"AL12345678","status":"AQ=="}"#.utf8)) == nil)
        let configuration = config(session, 512)!
        let ad = configuration.advertisement
        guard ad.count == 1, let ids = ad[CBAdvertisementDataServiceUUIDsKey] as? [CBUUID],
              ids.count == 2, ids[0].data == Data([0xff, 0xf0]),
              ids[1].data == Data([0, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77,
                                  0xc8, 0x99, 0xaa, 0xbb, 0xcc, 0xdd, 0xee, 0xff]) else {
            preconditionFailure("Unexpected service list")
        }
        let status = configuration.status
        let owner = UUID(), other = UUID()
        var exchange = Exchange(status)
        reject(exchange.write([(owner, 0, Data([0xa1, 0, 1, 0]))]))
        precondition(exchange.read(owner, offset: 1) == nil)
        precondition(exchange.read(owner, offset: 0) == status)
        precondition(exchange.read(other, offset: 0) == nil)
        precondition(exchange.read(owner, offset: 511) == Data([7]))
        precondition(exchange.read(owner, offset: 512) == Data())
        precondition(exchange.read(owner, offset: 513) == nil)
        for invalid in [[0xa0, 0, 1, 7], [0xa1, 0, 0, 7], [0xa1, 0, 33, 7],
                        [0xa1, 1, 2, 7], [0xa1, 0, 1], [0xa1, 0, 1, 7]] {
            reject(exchange.write([(owner, 0, Data(invalid.map(UInt8.init)))]))
        }
        reject(exchange.write([(owner, 0, Data([0xa1, 0, 2])), (other, 3, Data([1]))]))
        reject(exchange.write([(owner, 0, Data([0xa1, 0, 2])), (owner, 4, Data([1]))]))
        reject(exchange.write([(owner, 0, Data([0xa1, 0, 2]) + Data(repeating: 7, count: 510))]))
        let sealed = Data(repeating: 7, count: 330).base64EncodedString()
        let body = try! JSONEncoder().encode(["sealed": sealed])
        for count in [1, 2, 27, 32] {
            var test = exchange
            for i in 0..<count {
                let chunk = body.subdata(in: (i * body.count / count)..<((i+1) * body.count / count))
                let header = Data([0xa1, UInt8(i), UInt8(count)])
                let packet = header + chunk
                if i == 1 {
                    reject(test.write([(owner, 0, Data([0xa1, 0, UInt8(count)]) + chunk)]))
                    reject(test.write([(owner, 0, Data([0xa1, 1, 3]) + chunk)]))
                }
                let result = i == 0
                    ? test.write([(owner, 0, header), (owner, 3, chunk)])
                    : test.write([(owner, 0, packet)])
                if i + 1 < count { more(result) }
                else {
                    guard case .offer(let value) = result, value == body else { preconditionFailure() }
                    reject(test.write([(owner, 0, packet)]))
                    precondition(test.read(owner, offset: 0) == nil)
                }
            }
        }
        more(exchange.write([(owner, 0, Data([0xa1, 0, 2]) + Data(repeating: 7, count: 500))]))
        reject(exchange.write([(owner, 0, Data([0xa1, 1, 2]) + Data(repeating: 7, count: 13))]))
        print("Offline configuration, ATT and envelope checks passed")
    }
}
#endif
