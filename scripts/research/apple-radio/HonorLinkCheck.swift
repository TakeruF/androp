// SPDX-License-Identifier: GPL-3.0-only
import Foundation
import CoreBluetooth

/// Runs without a peripheral manager, Bluetooth permission or a network.
@main
enum HonorLinkCheck {
    @MainActor static func main() {
        if CommandLine.arguments.dropFirst().elementsEqual(["--guest"]) {
            for expected in [HonorFrameProbe.Result.opening, .extendedOpening] {
                guard let line = readLine(), let frame = Data(base64Encoded: line),
                      (1...4096).contains(frame.count) else { fatalError("Invalid guest fixture") }
                for capacity in [1, 20, 182, 503] {
                    var probe = HonorFrameProbe()
                    for offset in stride(from: 0, to: frame.count, by: capacity) {
                        probe.append(frame[offset..<min(offset + capacity, frame.count)])
                    }
                    precondition(probe.result == expected)
                }
            }
            precondition(readLine() == nil)
            print("Swift verified HnNearby opening and synthetic AirLink extension")
            return
        }
        let link = HonorLink()
        precondition(link.service.uuid.uuidString == "FCF8" && link.service.isPrimary)
        precondition(link.input.uuid.uuidString == "2A00" && link.input.properties == [.read, .write])
        precondition(link.output.uuid.uuidString == "2A01" && link.output.properties == [.notify, .indicate])
        let a = UUID(), b = UUID()
        let wire = Data([0x7f, 0x80, 0x80, 0x80, 0x83, 0x85, 0x81, 0x02, 0x01, 0x4e])
        precondition(link.accept(a, offset: 0, value: wire) == .insufficientAuthorization)
        precondition(link.subscribe(a) && link.subscribe(a) && !link.subscribe(b))
        precondition(link.accept(b, offset: 0, value: wire) == .insufficientAuthorization)
        precondition(link.accept(a, offset: 1, value: wire) == .invalidOffset)
        precondition(link.accept(a, offset: 0, value: nil) == .invalidAttributeValueLength)
        precondition(!link.probe.started)
        for byte in wire {
            precondition(link.accept(a, offset: 0, value: Data([byte])) == .success)
        }
        precondition(link.probe.result == .control)

        for split in 1..<wire.count {
            var probe = HonorFrameProbe()
            probe.append(wire.prefix(split))
            precondition(probe.started && probe.result == .partial)
            probe.append(wire.dropFirst(split))
            precondition(probe.result == .control)
        }
        var corruptHigh = wire, corruptLow = wire
        corruptHigh[9] ^= 1
        corruptLow[8] ^= 1
        let invalid: [Data] = [
            Data(), Data(repeating: 0, count: 513), Data([0x7f, 0, 0x80]),
            Data([0x7f, 0, 0, 0, 0]), Data([0x7f, 1, 0, 0, 0x81]),
            Data([0x7f, 0x80, 0x80, 0x80, 0x80]), wire + wire, corruptHigh, corruptLow
        ]
        for bad in invalid {
            var probe = HonorFrameProbe()
            probe.append(bad)
            precondition(probe.result == .invalid)
        }
        var encrypted = HonorFrameProbe()
        encrypted.append(Data([0x7f, 0x80, 0x82]))
        precondition(encrypted.result == .unsupported)
        var count = 0
        while let encoded = readLine() {
            guard let frame = Data(base64Encoded: encoded) else { fatalError("Invalid fixture") }
            let expected: HonorFrameProbe.Result = switch count {
            case 1...4: .other
            case 5: .opening
            case 6: .extendedOpening
            default: .control
            }
            if expected == .opening || expected == .extendedOpening {
                for split in 1..<frame.count {
                    var first = HonorFrameProbe()
                    first.append(frame.prefix(split))
                    precondition(first.result == .partial)
                    first.append(frame.dropFirst(split))
                    precondition(first.result == expected)
                }
                var broken = frame
                broken[broken.count - 1] ^= 1
                var invalid = HonorFrameProbe()
                invalid.append(broken)
                precondition(invalid.result == .invalid)
            }
            for capacity in [1, 20, 182, 500, 503] {
                var probe = HonorFrameProbe()
                for pos in stride(from: 0, to: frame.count, by: capacity) {
                    probe.append(frame[pos..<min(pos + capacity, frame.count)])
                }
                precondition(probe.result == expected)
            }
            count += 1
        }
        precondition(count == 18)
        print("HONOR Link Lab offline checks passed")
    }
}
