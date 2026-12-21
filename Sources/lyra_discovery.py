# SPDX-License-Identifier: GPL-3.0-only
"""Read-only Lyra discovery. An advertisement never authorizes a transfer."""
import asyncio
import dns.flags
import dns.message
import dns.rdatatype
import dns.exception
import base64
from dataclasses import dataclass
import ipaddress
import os
import socket
import subprocess
import unicodedata
import hashlib

LAN_RANGES = tuple(map(ipaddress.IPv4Network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))
DEVICE_KINDS = {1: 'phone', 2: 'tablet'}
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


def parse_txt(instance, strings, ttl, sender, link, local_addresses):
    """Parse one positive TXT answer from a directly connected Lyra device."""
    if not 0 < ttl <= 0x7fffffff or sender[1] != 5353:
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
    if (len(body) < 7 or body[2] not in DEVICE_KINDS or instance != body[3:7].hex().encode()
            or base64.b64encode(body).rstrip(b'=') != encoded.rstrip(b'=')):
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
    if share and port and port >= 1024:
        name = ''
        if label and not flags & 8:
            name = ''.join(c for c in label.decode('utf-8', 'replace')
                           if unicodedata.category(c)[0] not in 'CZ' or c == ' ').strip()[:64]
        # Never redirect an already displayed row to another IP, port or name.
        interface = link.interface.encode()
        material = b'|'.join((instance, ip.packed, port.to_bytes(2, 'big'),
                              interface, medium, name.encode()))
        kind = DEVICE_KINDS[body[2]]
        if kind == 'tablet':
            material = b'tablet|' + material
        peer_id = 'lyra:' + hashlib.sha256(material).hexdigest()
        # The display key is process-local. Distinct advertised labels can render identically.
        group_material = b''.join((_GROUP_SALT, instance, ip.packed, body[2:3],
                                   interface, b'\0', label or b''))
        group = hashlib.sha256(group_material).hexdigest()
        return Candidate(int(medium), str(ip), port, link.interface, ttl, peer_id, name, kind, group)
    return None



def candidates(raw, sender, link, local_addresses):
    suffix = (b'_lyra-mdns', b'_udp', b'local', b'')
    if len(raw) > 9000 or sender[1] != 5353 or b'_lyra-mdns' not in raw.lower():
        return
    try:
        msg = dns.message.from_wire(raw)
    except (dns.exception.DNSException, ValueError):
        return
    if not msg.flags & dns.flags.QR or msg.flags & dns.flags.TC or msg.rcode() or msg.opcode():
        return
    for rr in msg.answer + msg.additional:
        labels = rr.name.labels
        if (rr.rdtype != dns.rdatatype.TXT or rr.rdclass not in (1, 0x8001)
                or tuple(x.lower() for x in labels[1:]) != suffix):
            continue
        for record in rr:
            candidate = parse_txt(labels[0], record.strings, rr.ttl, sender,
                                  link, local_addresses)
            if candidate:
                yield candidate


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
            for candidate in candidates(raw, sender, link, local_addresses):
                yield candidate


async def observe(callback):
    """Refresh interface bindings periodically. A failed link cannot stop BLE."""
    from network_routes import interfaces

    async def listen(link, local):
        try:
            async for candidate in discover(link, local, 12):
                callback(candidate)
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
