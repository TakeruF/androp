// SPDX-License-Identifier: GPL-3.0-only
import Foundation
#if VENDOR_BETA
import CoreWLAN
#endif
import Darwin

/// Native UDP transport. Protocol and peer validation live in the engine.
@MainActor final class HuaweiLANDiscovery {
    private var descriptor: Int32 = -1
    private var source: DispatchSourceRead?
    struct Link: Equatable {
        let name: String
        let address: UInt32
        let mask: UInt32

        init(name: String, address: UInt32, mask: UInt32) {
            self.name = name
            self.address = address
            self.mask = mask
        }

        init?(name: String, address: String, netmask: String) {
            let suffix = name.utf8.dropFirst(2)
            guard name.hasPrefix("en"), !suffix.isEmpty, suffix.allSatisfy({ (48...57).contains($0) }),
                  let ip = Self.ipv4(address), let mask = Self.ipv4(netmask), ip != 0, mask != 0 else { return nil }
            self.init(name: name, address: ip, mask: mask)
        }

        private static func ipv4(_ text: String) -> UInt32? {
            var raw = in_addr()
            guard !text.utf8.contains(0), inet_pton(AF_INET, text, &raw) == 1 else { return nil }
            return raw.s_addr
        }

        var broadcast: UInt32 { address | ~mask }

        var isPrivateLAN: Bool {
            let network = UInt32(bigEndian: address & mask)
            let prefix = (~UInt32(bigEndian: mask)).leadingZeroBitCount
            return (8...30).contains(prefix) && mask.nonzeroBitCount == prefix
                && address != address & mask && address != broadcast
                && (network >> 24 == 10 || (prefix >= 12 && network >> 20 == 0xac1)
                    || (prefix >= 16 && network >> 16 == 0xc0a8))
        }

        func containsPeer(_ peer: UInt32) -> Bool {
            peer != address && peer != address & mask && peer != broadcast && peer & mask == address & mask
        }
    }

    struct InterfaceAddress {
        let link: Link
        let pointToPoint: Bool
    }

    // Both the engine selection and the current native snapshot must agree.
    // Reject aliases, bridges and IPv4 tunnels on the beta fallback path.
    static func matches(_ link: Link, interfaces: [InterfaceAddress], wifiNames: Set<String>) -> Bool {
        let selected = interfaces.filter { $0.link.name == link.name }
        guard selected.contains(where: { $0.link == link && !$0.pointToPoint }) else { return false }
        if link.name == "en0" { return true }
        return link.isPrivateLAN && wifiNames.contains(link.name) && selected.count == 1
            && !interfaces.contains { item in
                let other = item.link
                guard other.name != link.name else { return false }
                let sharedMask = link.mask & other.mask
                return item.pointToPoint || other.name.hasPrefix("bridge")
                    || other.isPrivateLAN && other.name.hasPrefix("en")
                    || other.address & sharedMask == link.address & sharedMask
            }
    }

    enum DiscoveryRequest: Equatable {
        case stop, legacy, link(Link)
    }

    static func discoveryRequest(_ value: [String: Any]) -> DiscoveryRequest {
        guard value["enabled"] as? Bool == true else { return .stop }
        if value["interface"] == nil && value["address"] == nil && value["netmask"] == nil {
            return .legacy
        }
        guard let name = value["interface"] as? String,
              let address = value["address"] as? String,
              let netmask = value["netmask"] as? String,
              let link = Link(name: name, address: address, netmask: netmask) else { return .stop }
        return .link(link)
    }

    func updateDiscovery(_ value: [String: Any]) {
        switch Self.discoveryRequest(value) {
        case .stop: stop()
        case .legacy:
            guard let interfaces = interfaceSnapshot(),
                  let selected = interfaces.first(where: { $0.link.name == "en0" && !$0.pointToPoint }) else {
                stop(); fail("transport_interface"); return
            }
            start(on: selected.link)
        case .link(let requested): start(on: requested)
        }
    }

    private var link: Link?
    private var interfaceIndex: UInt32 = 0
    private var generation: UInt64 = 0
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
        link = nil
        interfaceIndex = 0
        generation &+= 1
    }

    private func interfaceSnapshot() -> [InterfaceAddress]? {
        var list: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&list) == 0 else { fail("transport_enumerate", Darwin.errno); return nil }
        defer { freeifaddrs(list) }
        var interfaces: [InterfaceAddress] = []
        var item = list
        while let current = item {
            defer { item = current.pointee.ifa_next }
            let flags = Int32(bitPattern: current.pointee.ifa_flags)
            guard flags & IFF_UP != 0,
                  let raw = current.pointee.ifa_addr, raw.pointee.sa_family == UInt8(AF_INET),
                  let rawMask = current.pointee.ifa_netmask else { continue }
            let name = String(cString: current.pointee.ifa_name)
            let address = UnsafeRawPointer(raw).assumingMemoryBound(to: sockaddr_in.self).pointee.sin_addr.s_addr
            let mask = UnsafeRawPointer(rawMask).assumingMemoryBound(to: sockaddr_in.self).pointee.sin_addr.s_addr
            let link = Link(name: name, address: address, mask: mask)
            interfaces.append(InterfaceAddress(link: link, pointToPoint: flags & IFF_POINTOPOINT != 0))
        }
        return interfaces
    }

    private func matchingIndex(for requested: Link) -> UInt32? {
        guard let interfaces = interfaceSnapshot() else { return nil }
        var wifiNames: Set<String> = []
        #if VENDOR_BETA
        if requested.name != "en0" {
            wifiNames = Set(CWWiFiClient.shared().interfaceNames() ?? [])
        }
        #endif
        guard Self.matches(requested, interfaces: interfaces, wifiNames: wifiNames) else { return nil }
        let index = if_nametoindex(requested.name)
        return index == 0 ? nil : index
    }

    func start(on requested: Link) {
        guard let index = matchingIndex(for: requested) else { stop(); fail("transport_interface"); return }
        guard descriptor < 0 || link != requested || interfaceIndex != index else { return }
        stop()
        let fd = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP)
        guard fd >= 0 else { fail("transport_socket", Darwin.errno); return }
        // Close only after the errno of the failing call has been captured.
        func abandon(_ phase: String) { let code = Darwin.errno; Darwin.close(fd); fail(phase, code) }
        var one: Int32 = 1
        guard setsockopt(fd, SOL_SOCKET, SO_BROADCAST, &one, socklen_t(MemoryLayout.size(ofValue: one))) == 0 else { abandon("transport_broadcast"); return }
        var interface = index
        guard setsockopt(fd, IPPROTO_IP, IP_BOUND_IF, &interface, socklen_t(MemoryLayout.size(ofValue: interface))) == 0 else { abandon("transport_interface_bind"); return }
        var local = sockaddr_in()
        local.sin_len = UInt8(MemoryLayout<sockaddr_in>.size); local.sin_family = UInt8(AF_INET)
        local.sin_port = UInt16(5684).bigEndian; local.sin_addr = in_addr(s_addr: INADDR_ANY)
        let bound = withUnsafePointer(to: &local) { pointer in
            pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) }
        }
        // The port stays single-owner on purpose: no SO_REUSEADDR, no SO_REUSEPORT.
        guard bound == 0 else { abandon("transport_bind"); return }
        // Destination metadata is optional. Failure to enable it leaves UDP usable.
        _ = Self.enableDestination(on: fd)
        var membership = ip_mreq(imr_multiaddr: in_addr(s_addr: inet_addr("224.0.0.1")), imr_interface: in_addr(s_addr: requested.address))
        if setsockopt(fd, IPPROTO_IP, IP_ADD_MEMBERSHIP, &membership, socklen_t(MemoryLayout.size(ofValue: membership))) != 0 {
            // Unicast discovery still works, so keep the socket and only report.
            fail("transport_multicast_join", Darwin.errno)
        }
        var outgoing = in_addr(s_addr: requested.address)
        if setsockopt(fd, IPPROTO_IP, IP_MULTICAST_IF, &outgoing, socklen_t(MemoryLayout.size(ofValue: outgoing))) != 0 {
            fail("transport_multicast_interface", Darwin.errno)
        }
        guard fcntl(fd, F_SETFL, O_NONBLOCK) == 0 else { abandon("transport_nonblocking"); return }
        descriptor = fd
        link = requested
        interfaceIndex = index
        let binding = generation
        let reader = DispatchSource.makeReadSource(fileDescriptor: fd, queue: .main)
        reader.setEventHandler { [weak self] in
            MainActor.assumeIsolated {
                guard let self, self.generation == binding else { return }
                self.readAvailable()
            }
        }
        source = reader; reader.resume()
    }
    private func string(_ address: UInt32) -> String? {
        var value = in_addr(s_addr: address)
        var buffer = [CChar](repeating: 0, count: Int(INET_ADDRSTRLEN))
        guard inet_ntop(AF_INET, &value, &buffer, socklen_t(buffer.count)) != nil else { return nil }
        return String(decoding: buffer.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }, as: UTF8.self)
    }
    private func currentLink() -> Link? {
        guard descriptor >= 0, let link else { return nil }
        guard matchingIndex(for: link) == interfaceIndex else {
            stop()
            fail("transport_interface")
            return nil
        }
        return link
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
        guard let link = currentLink() else { return }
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
                guard link.containsPeer(remote.sin_addr.s_addr) else { continue }
                receive(string(remote.sin_addr.s_addr) ?? "", Int(UInt16(bigEndian: remote.sin_port)),
                        string(link.address) ?? "", destination.flatMap { string($0.s_addr) }, Data(bytes.prefix(count)))
            }
        }
    }
    func send(host: String, encoded: String) {
        guard let link = currentLink() else { fail("transport_unavailable"); return }
        guard let data = Data(base64Encoded: encoded), data.count <= 8192 else { fail("transport_payload"); return }
        var target = sockaddr_in(); target.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        target.sin_family = UInt8(AF_INET); target.sin_port = UInt16(5684).bigEndian
        if host == "broadcast" { target.sin_addr.s_addr = link.broadcast }
        else if host == "multicast" { target.sin_addr.s_addr = inet_addr("224.0.0.1") }
        else {
            guard inet_pton(AF_INET, host, &target.sin_addr) == 1,
                  link.containsPeer(target.sin_addr.s_addr) else {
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
