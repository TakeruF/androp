// SPDX-License-Identifier: GPL-3.0-only
import Darwin
import Testing
@testable import anDropIdentity

@MainActor
struct HuaweiLANDestinationTests {
    private typealias Discovery = HuaweiLANDiscovery

    private func control(_ payload: [UInt8], level: Int32 = IPPROTO_IP, type: Int32 = IP_RECVDSTADDR,
                         declaredLength: socklen_t? = nil) -> [UInt8] {
        let size = MemoryLayout<cmsghdr>.size + payload.count
        var header = cmsghdr(cmsg_len: declaredLength ?? socklen_t(size), cmsg_level: level, cmsg_type: type)
        return withUnsafeBytes(of: &header) { Array($0) } + payload
    }

    private func destination(_ bytes: [UInt8], length: Int? = nil, flags: Int32 = 0) -> UInt32? {
        bytes.withUnsafeBytes {
            Discovery.destinationAddress(in: $0, length: length ?? $0.count, flags: flags)?.s_addr
        }
    }

    @Test func parsesUnalignedDestinationAfterPaddedControlRecord() {
        let unknown = control([1, 2, 3, 4, 5], level: SOL_SOCKET, type: 0)
        let record = control([192, 0, 2, 10])
        // Darwin pads a 17-byte record to 20 bytes. Also exercise an unaligned buffer base.
        let storage = [0xff] + unknown + [0, 0, 0] + record
        let result = storage.withUnsafeBytes { bytes in
            let unaligned = UnsafeRawBufferPointer(rebasing: bytes.dropFirst())
            return Discovery.destinationAddress(in: unaligned, length: unaligned.count, flags: 0)?.s_addr
        }
        #expect(result == UInt32(0xc000020a).bigEndian)
        #expect(destination(unknown) == nil)
        #expect(destination(record) == UInt32(0xc000020a).bigEndian)
    }

    @Test func omitsUnavailableOrMalformedDestination() {
        let payload: [UInt8] = [192, 0, 2, 10]
        let record = control(payload)
        #expect(destination([]) == nil)
        #expect(destination(record, flags: MSG_CTRUNC) == nil)
        #expect(destination(record, length: record.count + 1) == nil)
        for length in 0..<record.count {
            #expect(destination(record, length: length) == nil)
        }
        #expect(destination(control(payload, declaredLength: 0)) == nil)
        #expect(destination(control(payload, declaredLength: .max)) == nil)
        #expect(destination(control(payload + [0])) == nil)
        #expect(destination(control(payload, level: SOL_SOCKET)) == nil)
        #expect(destination(control(payload, type: 0)) == nil)
        #expect(destination(record + [0]) == nil)
        #expect(destination(record + record) == nil)
    }

    @Test func receivesDestinationOnLoopback() throws {
        func boundSocket() throws -> Int32 {
            let fd = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP)
            try #require(fd >= 0, "Could not open the UDP test socket")
            var address = loopbackAddress()
            let result = withUnsafePointer(to: &address) { pointer in
                pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                    Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
                }
            }
            if result != 0 { Darwin.close(fd) }
            try #require(result == 0, "Could not bind the loopback test socket")
            return fd
        }

        let receiver = try boundSocket()
        defer { Darwin.close(receiver) }
        let sender = try boundSocket()
        defer { Darwin.close(sender) }
        var timeout = timeval(tv_sec: 2, tv_usec: 0)
        let timed = setsockopt(receiver, SOL_SOCKET, SO_RCVTIMEO, &timeout, socklen_t(MemoryLayout<timeval>.size))
        try #require(timed == 0, "Could not set the receive timeout")

        var target = sockaddr_in()
        var length = socklen_t(MemoryLayout<sockaddr_in>.size)
        let named = withUnsafeMutablePointer(to: &target) { pointer in
            pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { getsockname(receiver, $0, &length) }
        }
        try #require(named == 0)
        try #require(target.sin_addr.s_addr == loopbackAddress().sin_addr.s_addr && target.sin_port != 0)

        func send(_ payload: [UInt8]) throws {
            let sent = payload.withUnsafeBytes { bytes in
                withUnsafePointer(to: &target) { pointer in
                    pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                        sendto(sender, bytes.baseAddress, bytes.count, 0, $0, length)
                    }
                }
            }
            try #require(sent == payload.count, "Could not send the loopback test datagram")
        }

        var buffer = [UInt8](repeating: 0, count: 8193)
        let payload: [UInt8] = [1, 2, 3]
        for capture in [false, true] {
            if capture {
                let enabled = Discovery.enableDestination(on: receiver)
                try #require(enabled, "Could not enable IP_RECVDSTADDR")
            }
            try send(payload)
            guard case let .packet(count, remote, destination) = Discovery.readDatagram(from: receiver, into: &buffer) else {
                Issue.record("Expected an intact UDP datagram")
                return
            }
            #expect(Array(buffer.prefix(count)) == payload)
            #expect(remote.sin_addr.s_addr == target.sin_addr.s_addr)
            #expect(destination?.s_addr == (capture ? target.sin_addr.s_addr : nil))
        }
        // 8193 fits the receive buffer but exceeds the protocol limit. 8194 is cut by recvmsg.
        for size in [8193, 8194] {
            try send([UInt8](repeating: 0, count: size))
            guard case .discarded = Discovery.readDatagram(from: receiver, into: &buffer) else {
                Issue.record("Expected the oversized UDP datagram to be discarded")
                return
            }
        }
    }

    private func loopbackAddress() -> sockaddr_in {
        var address = sockaddr_in()
        address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        address.sin_family = UInt8(AF_INET)
        address.sin_addr = in_addr(s_addr: INADDR_LOOPBACK.bigEndian)
        return address
    }
}
