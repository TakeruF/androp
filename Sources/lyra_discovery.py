# SPDX-License-Identifier: GPL-3.0-only
"""Read-only Lyra discovery. An advertisement never authorizes a transfer."""
import asyncio
import dns.flags
import dns.message
import dns.rdatatype
import dns.exception
import dns.wire
import base64
from dataclasses import dataclass, field
import ipaddress
import os
import socket
import subprocess
import unicodedata
import hashlib

LAN_RANGES = tuple(map(ipaddress.IPv4Network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))
DEVICE_KINDS = {1: 'phone', 2: 'tablet'}
_SERVICE_SUFFIX = (b'_lyra-mdns', b'_udp', b'local', b'')
_GROUP_SALT = os.urandom(16)


@dataclass(frozen=True, repr=False)
class Candidate:
    medium: int
    host: str
    port: int
    interface: str
    ttl: int
    peer_id: str
    name: str
    kind: str = 'phone'
    lyra_group: str = ''
    _instance: bytes = field(default=b'', compare=False)
    local_address: str | None = None
    network: ipaddress.IPv4Network | None = None


@dataclass(frozen=True, repr=False)
class Withdrawal:
    """A complete TXT advertisement withdrawing one LAN route."""

    _instance: bytes
    host: str
    interface: str
    kind: str
    medium: int
    port: int
    local_address: str | None = None
    network: ipaddress.IPv4Network | None = None

    def matches(self, candidate: Candidate) -> bool:
        if _route_key(self) != _route_key(candidate):
            return False
        # Legacy callers can omit the binding. Discovery always supplies it.
        binding = (self.local_address, self.network)
        return binding == (None, None) or binding == (candidate.local_address, candidate.network)


def _route_key(advertisement):
    return (advertisement._instance, advertisement.host, advertisement.interface,
            advertisement.kind, advertisement.medium, advertisement.port)


def parse_txt(instance, strings, ttl, sender, link, local_addresses):
    """Parse one positive TXT answer from a directly connected Lyra device."""
    return _parse_txt(instance, strings, ttl, sender, link, local_addresses)


def _parse_txt(instance, strings, ttl, sender, link, local_addresses, *, withdrawals=False):
    if not 0 <= ttl <= 0x7fffffff or (ttl == 0 and not withdrawals) or sender[1] != 5353:
        return None
    try:
        ip = ipaddress.IPv4Address(sender[0])
    except ValueError:
        return None
    if (not any(ip in network for network in LAN_RANGES) or ip not in link.network
            or ip in (link.network.network_address, link.network.broadcast_address)
            or str(ip) == link.address or str(ip) in local_addresses):
        return None
    fields = {}
    for item in strings:
        key, _, value = item.partition(b'=')
        key = key.lower()
        if key in (b'appdata', b'mediumtype'):
            if key in fields:
                return None
            fields[key] = value.removesuffix(b'\0')
    medium = fields.get(b'mediumtype')
    encoded = fields.get(b'appdata', b'')
    if medium not in (b'128', b'256') or not 0 < len(encoded) <= 1024:
        return None
    try:
        body = base64.b64decode(encoded + b'=' * (-len(encoded) % 4), validate=True)
    except ValueError:
        return None
    instance = instance.lower()
    canonical = base64.b64encode(body)
    if (len(body) < 7 or body[2] not in DEVICE_KINDS or instance != body[3:7].hex().encode()
            or canonical.rstrip(b'=') != encoded.rstrip(b'=')):
        return None
    flags = int.from_bytes(body[:2], 'big')
    pos = 7 + sum(size for bit, size in ((1, 2), (2, 2), (4, 3)) if flags & bit)
    share = port = label = None
    while pos < len(body):
        if pos + 2 > len(body):
            return None
        tag, size = body[pos:pos+2]
        pos += 2
        if pos + size > len(body):
            return None
        data = body[pos:pos+size]
        pos += size
        if tag == 1:
            if share is not None or not 1 <= size <= 4:
                return None
            share = bool(data[-1] & 0x80)
        elif tag == 2:
            if label is not None or not size:
                return None
            label = data
        elif tag == 10:
            if port is not None or size < 3 or not data[0] & 1:
                return None
            port = int.from_bytes(data[1:3], 'big')
    if share is None or port is None or port < 1024:
        return None
    kind = DEVICE_KINDS[body[2]]
    if ttl == 0 or not share:
        if withdrawals and encoded in (canonical, canonical.rstrip(b'=')):
            return Withdrawal(instance, str(ip), link.interface, kind, int(medium), port,
                              local_address=link.address, network=link.network)
        return None

    name = ''
    if label and not flags & 8:
        name = ''.join(c for c in label.decode('utf-8', 'replace')
                       if unicodedata.category(c)[0] not in 'CZ' or c == ' ').strip()[:64]
    # Never redirect an already displayed row to another IP, port or name.
    interface = link.interface.encode()
    material = b'|'.join((instance, ip.packed, port.to_bytes(2, 'big'),
                          interface, medium, name.encode()))
    if kind == 'tablet':
        material = b'tablet|' + material
    peer_id = 'lyra:' + hashlib.sha256(material).hexdigest()
    # The display key is process-local. Distinct advertised labels can render identically.
    group_material = b''.join((_GROUP_SALT, instance, ip.packed, body[2:3],
                               interface, b'\0', link.address.encode(), b'\0',
                               str(link.network).encode(), b'\0', label or b''))
    group = hashlib.sha256(group_material).hexdigest()
    return Candidate(int(medium), str(ip), port, link.interface, ttl, peer_id, name, kind, group,
                     _instance=instance, local_address=link.address, network=link.network)


def _is_lyra_txt(name, rdtype, rdclass):
    return (rdtype == dns.rdatatype.TXT and rdclass in (1, 0x8001)
            and tuple(label.lower() for label in name.labels[1:]) == _SERVICE_SUFFIX)


def _txt_rrsets(raw, sender, *, one_rr_per_rrset=False):
    if len(raw) > 9000 or sender[1] != 5353 or b'_lyra-mdns' not in raw.lower():
        return
    try:
        msg = dns.message.from_wire(raw, one_rr_per_rrset=one_rr_per_rrset)
    except (dns.exception.DNSException, ValueError):
        return
    if not msg.flags & dns.flags.QR or msg.flags & dns.flags.TC or msg.rcode() or msg.opcode():
        return
    for rr in msg.answer + msg.additional:
        if _is_lyra_txt(rr.name, rr.rdtype, rr.rdclass):
            yield rr


def candidates(raw, sender, link, local_addresses):
    for rr in _txt_rrsets(raw, sender):
        for record in rr:
            candidate = parse_txt(rr.name.labels[0], record.strings, rr.ttl, sender,
                                  link, local_addresses)
            if candidate:
                yield candidate


def _wire_txt_ttls(raw):
    # dnspython maps out-of-range TTLs to zero. Read the original TTLs for goodbyes.
    parser = dns.wire.Parser(raw)
    _, _, questions, answers, authority, additional = parser.get_struct('!6H')
    for _ in range(questions):
        parser.get_name(decompress=True)
        parser.get_bytes(4)
    for count, relevant in ((answers, True), (authority, False), (additional, True)):
        for _ in range(count):
            name = parser.get_name(decompress=True)
            rdtype, rdclass, ttl, length = parser.get_struct('!HHIH')
            parser.get_bytes(length)
            if relevant and _is_lyra_txt(name, rdtype, rdclass):
                yield ttl


def _advertisements(raw, sender, link, local_addresses):
    # Keep each record's TTL even when multiple ports or media share a DNS name.
    rrsets = list(_txt_rrsets(raw, sender, one_rr_per_rrset=True))
    if not rrsets:
        return
    try:
        rrsets_with_ttls = list(zip(rrsets, _wire_txt_ttls(raw), strict=True))
    except (dns.exception.DNSException, ValueError):
        return
    events = []
    for rr, ttl in rrsets_with_ttls:
        for record in rr:
            event = _parse_txt(rr.name.labels[0], record.strings, ttl, sender, link,
                               local_addresses, withdrawals=True)
            if event is not None:
                events.append(event)
    # Keep the route live if the same response both advertises and withdraws it.
    live_routes = {_route_key(event) for event in events if isinstance(event, Candidate)}
    for event in events:
        if isinstance(event, Candidate) or _route_key(event) not in live_routes:
            yield event


async def discover(link, local_addresses, seconds):
    loop = asyncio.get_running_loop()
    from network_routes import bind_interface

    dest = ('224.0.0.251', 5353)
    packet = dns.message.make_query('_lyra-mdns._udp.local.', dns.rdatatype.PTR,
                                    id=0, flags=0).to_wire()
    addr = socket.inet_aton(link.address)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        bind_interface(sock, link.interface)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        sock.bind(('', 5353))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                        socket.inet_aton(dest[0]) + addr)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, addr)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        sock.setblocking(False)
        end = loop.time() + seconds
        next_query = 0
        while (now := loop.time()) < end:
            if now >= next_query:
                await loop.sock_sendto(sock, packet, dest)
                next_query = now + 4
            try:
                raw, sender = await asyncio.wait_for(
                    loop.sock_recvfrom(sock, 9001), min(next_query, end) - now)
            except TimeoutError:
                continue
            for event in _advertisements(raw, sender, link, local_addresses):
                yield event


async def observe(callback):
    """Deliver candidates and withdrawals while refreshing interface bindings."""
    from network_routes import interfaces

    async def listen(link, local):
        try:
            async for event in discover(link, local, 12):
                callback(event)
        except OSError:
            pass

    while True:
        try:
            links = await asyncio.to_thread(interfaces)
        except (OSError, subprocess.SubprocessError):
            links = []
        local = {x.address for x in links}
        active = [x for x in links if x.interface.startswith('en')
                  and any(ipaddress.IPv4Address(x.address) in net for net in LAN_RANGES)]
        start = asyncio.get_running_loop().time()
        await asyncio.gather(*(listen(link, local) for link in active[:4]))
        await asyncio.sleep(max(0, 4 - (asyncio.get_running_loop().time() - start)))
