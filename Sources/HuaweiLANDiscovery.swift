// SPDX-License-Identifier: GPL-3.0-only
import Foundation
import Darwin

/// Native UDP transport. Protocol and peer validation live in the engine.
@MainActor final class HuaweiLANDiscovery {
    private var descriptor: Int32 = -1
    private var source: DispatchSourceRead?
    private var address: UInt32 = 0
    private var mask: UInt32 = 0
    private let receive: (String, Int, String, String?, Data) -> Void
    /// Reports a fixed transport phase and a bounded errno. Addresses, device
    /// names, datagrams, keys and OS message strings are never passed on.
    private let report: @MainActor (String, Int?) -> Void
    private var reported: [String: Date] = [:]
    private static let throttle: TimeInterval = 60
    init(receive: @escaping (String, Int, String, String?, Data) -> Void,
         report: @escaping @MainActor (String, Int?) -> Void) {
        self.receive = receive; self.report = report
    }

    /// Collapses repeated identical failures so a per-second retry loop cannot
    /// flood the diagnostics log.
    private func fail(_ phase: String, _ code: Int32 = 0) {
        let number = (1..<4096).contains(Int(code)) ? Int(code) : nil
        let key = "\(phase)/\(number ?? -1)"
        let now = Date()
        if let previous = reported[key], now.timeIntervalSince(previous) < Self.throttle { return }
        if reported.count >= 64 { reported.removeAll() }
        reported[key] = now
        report(phase, number)
    }

    func stop() {
        source?.cancel(); source = nil
        if descriptor >= 0 { Darwin.close(descriptor); descriptor = -1 }
    }
    func start() {
        guard descriptor < 0 else { return }
        address = 0; mask = 0
        var list: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&list) == 0 else { fail("transport_enumerate", Darwin.errno); return }
        defer { freeifaddrs(list) }
        var item = list
        while let current = item {
            defer { item = current.pointee.ifa_next }
            guard String(cString: current.pointee.ifa_name) == "en0",
                  let raw = current.pointee.ifa_addr, raw.pointee.sa_family == UInt8(AF_INET),
                  let rawMask = current.pointee.ifa_netmask else { continue }
            address = UnsafeRawPointer(raw).assumingMemoryBound(to: sockaddr_in.self).pointee.sin_addr.s_addr
            mask = UnsafeRawPointer(rawMask).assumingMemoryBound(to: sockaddr_in.self).pointee.sin_addr.s_addr
            break
        }
        guard address != 0 else { fail("transport_interface"); return }
        let fd = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP)
        guard fd >= 0 else { fail("transport_socket", Darwin.errno); return }
        // Close only after the errno of the failing call has been captured.
        func abandon(_ phase: String) { let code = Darwin.errno; Darwin.close(fd); fail(phase, code) }
        var one: Int32 = 1
        guard setsockopt(fd, SOL_SOCKET, SO_BROADCAST, &one, socklen_t(MemoryLayout.size(ofValue: one))) == 0 else { abandon("transport_broadcast"); return }
        var interface = if_nametoindex("en0")
        guard setsockopt(fd, IPPROTO_IP, IP_BOUND_IF, &interface, socklen_t(MemoryLayout.size(ofValue: interface))) == 0 else { abandon("transport_interface_bind"); return }
        var local = sockaddr_in()
        local.sin_len = UInt8(MemoryLayout<sockaddr_in>.size); local.sin_family = UInt8(AF_INET)
        local.sin_port = UInt16(5684).bigEndian; local.sin_addr = in_addr(s_addr: INADDR_ANY)
        let bound = withUnsafePointer(to: &local) { pointer in
            pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) }
        }
        // The port stays single-owner on purpose: no SO_REUSEADDR, no SO_REUSEPORT.
        guard bound == 0 else { abandon("transport_bind"); return }
        var membership = ip_mreq(imr_multiaddr: in_addr(s_addr: inet_addr("224.0.0.1")), imr_interface: in_addr(s_addr: address))
        if setsockopt(fd, IPPROTO_IP, IP_ADD_MEMBERSHIP, &membership, socklen_t(MemoryLayout.size(ofValue: membership))) != 0 {
            // Unicast discovery still works, so keep the socket and only report.
            fail("transport_multicast_join", Darwin.errno)
        }
        var outgoing = in_addr(s_addr: address)
        if setsockopt(fd, IPPROTO_IP, IP_MULTICAST_IF, &outgoing, socklen_t(MemoryLayout.size(ofValue: outgoing))) != 0 {
            fail("transport_multicast_interface", Darwin.errno)
        }
        guard fcntl(fd, F_SETFL, O_NONBLOCK) == 0 else { abandon("transport_nonblocking"); return }
        // HBN may omit Uri-Host. The kernel destination, when available,
        // can validate those queries. Other discovery needs no ancillary data.
        _ = Self.enableDestination(on: fd)
        descriptor = fd
        let reader = DispatchSource.makeReadSource(fileDescriptor: fd, queue: .main)
        reader.setEventHandler { [weak self] in MainActor.assumeIsolated { self?.readAvailable() } }
        source = reader; reader.resume()
    }
    private func string(_ address: UInt32) -> String {
        var value = in_addr(s_addr: address)
        var buffer = [CChar](repeating: 0, count: Int(INET_ADDRSTRLEN))
        guard inet_ntop(AF_INET, &value, &buffer, socklen_t(buffer.count)) != nil else { return "" }
        return String(decoding: buffer.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }, as: UTF8.self)
    }
    static func enableDestination(on descriptor: Int32) -> Bool {
        var one: Int32 = 1
        return setsockopt(descriptor, IPPROTO_IP, IP_RECVDSTADDR, &one, socklen_t(MemoryLayout.size(ofValue: one))) == 0
    }

    static func destinationAddress(in control: UnsafeRawBufferPointer, length: Int, flags: Int32) -> in_addr? {
        guard flags & MSG_CTRUNC == 0, length > 0, length <= control.count else { return nil }
        let headerSize = MemoryLayout<cmsghdr>.size
        // Darwin's CMSG_DATA and CMSG_NXTHDR use 32-bit alignment, including on arm64.
        func aligned(_ length: Int) -> Int { (length + 3) & ~3 }
        let dataOffset = aligned(headerSize)
        var offset = 0
        var destination: in_addr?
        while offset < length {
            let remaining = length - offset
            guard remaining >= headerSize else { return nil }
            let header = control.loadUnaligned(fromByteOffset: offset, as: cmsghdr.self)
            let recordLength = Int(header.cmsg_len)
            guard recordLength >= dataOffset, recordLength <= remaining else { return nil }
            if header.cmsg_level == IPPROTO_IP, header.cmsg_type == IP_RECVDSTADDR {
                guard recordLength == dataOffset + MemoryLayout<in_addr>.size, destination == nil else { return nil }
                destination = control.loadUnaligned(fromByteOffset: offset + dataOffset, as: in_addr.self)
            }
            if recordLength == remaining { break }
            let step = aligned(recordLength)
            guard step <= remaining else { return nil }
            offset += step
        }
        return destination
    }

    enum DatagramRead {
        case packet(count: Int, remote: sockaddr_in, destination: in_addr?)
        case discarded
        case failure(Int32)
    }

    static func readDatagram(from descriptor: Int32, into bytes: inout [UInt8]) -> DatagramRead {
        var remote = sockaddr_in()
        let addressSize = socklen_t(MemoryLayout<sockaddr_in>.size)
        return bytes.withUnsafeMutableBytes { payload in
            // IP_RECVDSTADDR needs one cmsghdr and one in_addr.
            withUnsafeTemporaryAllocation(byteCount: 64, alignment: MemoryLayout<cmsghdr>.alignment) { control in
                control.initializeMemory(as: UInt8.self, repeating: 0)
                var vector = iovec(iov_base: payload.baseAddress, iov_len: payload.count)
                return withUnsafeMutablePointer(to: &remote) { address in
                    withUnsafeMutablePointer(to: &vector) { iov in
                        var message = msghdr(msg_name: UnsafeMutableRawPointer(address), msg_namelen: addressSize,
                                             msg_iov: iov, msg_iovlen: 1, msg_control: control.baseAddress,
                                             msg_controllen: socklen_t(control.count), msg_flags: 0)
                        let count = recvmsg(descriptor, &message, 0)
                        guard count >= 0 else { return .failure(Darwin.errno) }
                        guard message.msg_flags & MSG_TRUNC == 0, count <= min(8192, payload.count),
                              message.msg_namelen == addressSize, address.pointee.sin_family == UInt8(AF_INET) else {
                            return .discarded
                        }
                        let destination = destinationAddress(in: UnsafeRawBufferPointer(control),
                                                             length: Int(message.msg_controllen), flags: message.msg_flags)
                        return .packet(count: count, remote: address.pointee, destination: destination)
                    }
                }
            }
        }
    }

    private func readAvailable() {
        guard descriptor >= 0 else { return }
        var bytes = [UInt8](repeating: 0, count: 8193)
        // Bound work on the main queue even when the LAN is busy.
        for _ in 0..<32 {
            switch Self.readDatagram(from: descriptor, into: &bytes) {
            case .failure(let code):
                // EAGAIN/EWOULDBLOCK is the normal end of the ready datagrams.
                if code != EAGAIN, code != EWOULDBLOCK, code != EINTR { fail("transport_receive", code) }
                return
            case .discarded:
                continue
            case .packet(let count, let remote, let destination):
                guard remote.sin_addr.s_addr != address,
                      remote.sin_addr.s_addr & mask == address & mask else { continue }
                receive(string(remote.sin_addr.s_addr), Int(UInt16(bigEndian: remote.sin_port)),
                        string(address), destination.map { string($0.s_addr) }, Data(bytes.prefix(count)))
            }
        }
    }
    func send(host: String, encoded: String) {
        guard descriptor >= 0 else { fail("transport_unavailable"); return }
        guard let data = Data(base64Encoded: encoded), data.count <= 8192 else { fail("transport_payload"); return }
        var target = sockaddr_in(); target.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        target.sin_family = UInt8(AF_INET); target.sin_port = UInt16(5684).bigEndian
        if host == "broadcast" { target.sin_addr.s_addr = address | ~mask }
        else if host == "multicast" { target.sin_addr.s_addr = inet_addr("224.0.0.1") }
        else {
            guard inet_pton(AF_INET, host, &target.sin_addr) == 1,
                  target.sin_addr.s_addr != address, target.sin_addr.s_addr & mask == address & mask else {
                // The rejected host itself stays out of the diagnostics log.
                fail("transport_target"); return
            }
        }
        let sent = data.withUnsafeBytes { bytes in
            withUnsafePointer(to: &target) { pointer in
                pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                    sendto(descriptor, bytes.baseAddress, bytes.count, 0, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
                }
            }
        }
        if sent < 0 { fail("transport_send", Darwin.errno) }
        else if sent != data.count { fail("transport_send_partial") }
    }
}
