# SPDX-License-Identifier: GPL-3.0-only
"""LAN discovery diagnostics and a bounded, opt-in Lyra picker search.

The default observer never sends. Only the separate in-memory picker callback
gets untrusted route hints. Diagnostics and traces carry fixed labels only.
"""
import asyncio
import errno
import hashlib
import ipaddress
import re
import secrets
import socket
import struct
import subprocess
import sys
from dataclasses import dataclass, replace
from contextlib import ExitStack
from functools import partial

import lyra_discovery as mdns
from honor_discovery import HONOR_DISCOVERY_GROUP, HONOR_DISCOVERY_PORT, classify_honor_lan
from lyra_discovery import (LYRA_PTR_QUERIES, MDNS_IPV4, MDNS_IPV6, MDNS_PORT,
                            LyraWLAN, classify_lyra_mdns, lyra_wlan_candidate, lyra_wlan_update)
from network_routes import LANAddress, bind_interface, private_ipv4, interface_snapshot, parse_interfaces


@dataclass(frozen=True)
class LinkLocal:
    interface: str
    address: str
    index: int


def link_local_interfaces(text):
    """One scoped IPv6 mDNS listener per active Ethernet/Wi-Fi/bridge interface."""
    result = []
    for block in re.split(r'(?m)(?=^\S+: flags=)', text):
        header = block.partition('\n')[0]
        name = header.partition(':')[0]
        if not re.fullmatch(r'(?:en|bridge)\d+', name) or not re.search(r'<[^>]*\bUP\b', header):
            continue
        if re.search(r'(?m)^\s*status: inactive\s*$', block):
            continue
        for match in re.finditer(r'(?m)^\s*inet6 (\S+)(.*)$', block):
            value, _, zone = match[1].partition('%')
            if (zone and zone != name) or re.search(r'\b(?:tentative|duplicated|detached)\b', match[2]):
                continue
            try:
                address = ipaddress.IPv6Address(value)
                if address.is_link_local:
                    result.append(LinkLocal(name, str(address), socket.if_nametoindex(name)))
            except (OSError, ValueError):
                continue
    return result


def interfaces():
    snapshot = interface_snapshot()
    return [*parse_interfaces(snapshot), *link_local_interfaces(snapshot)]


_lyra = partial(classify_lyra_mdns, detailed=True)
GROUPS = {'lyra': (MDNS_IPV4, MDNS_PORT, _lyra)}
if getattr(sys, '_androp_xiaomi_beta', False) is not True:
    from vivo_discovery import VIVO_DISCOVERY_GROUP, VIVO_DISCOVERY_PORT, classify_vivo_ssdp, vivo_search
    GROUPS.update({
        'vivo': (VIVO_DISCOVERY_GROUP, VIVO_DISCOVERY_PORT, partial(classify_vivo_ssdp, detailed=True)),
        'honor': (HONOR_DISCOVERY_GROUP, HONOR_DISCOVERY_PORT, classify_honor_lan),
    })
_PRIVATE_LANS = tuple(map(ipaddress.IPv4Network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))
_LYRA_RETRY_SECONDS = 2
_LYRA_QUERY_DELAYS = (0, _LYRA_RETRY_SECONDS)
# PR #4 (f964409, lyra_discovery.py) repeats its multicast PTR every four
# seconds. The vendor picker uses that cadence on the existing scoped sockets.
_VENDOR_QUERY_DELAYS = (0, 4, 4, 4, 4)
# The Xiaomi picker repeats 20 s windows. Split the 18 s after the first
# retry into three equal gaps, including the gap to the next window.
_XIAOMI_QUERY_DELAYS = (*_LYRA_QUERY_DELAYS, 6, 6)
# K90 returns this ID-zero PTR to the requesting port only for QU.
_LYRA_QU = LYRA_PTR_QUERIES[0][:-2] + b'\x80\x01'
_DIRECT_SECONDS = 2
_DIRECT_PACKETS = 32
LYRA_DESKTOP_TYPES = frozenset((4, 13, 14, 15, 16, 17, 21))
# K90 _encode_response uses this field for both timer and solicited messages.
# Treat the three values as opaque. Never read an interface or route from them.
_MESSAGE = re.compile(rb'DebugInfo=\{msg:(hello|reply), ifname:[^,{}\0]+, v4:[^,{}\0]+, v6:[^,{}\0]+\}\0?')


def _udp(link, *, shared):
    ipv6 = isinstance(link, LinkLocal)
    sock = socket.socket(socket.AF_INET6 if ipv6 else socket.AF_INET, socket.SOCK_DGRAM)
    try:
        if not ipv6:
            bind_interface(sock, link.interface)
        if shared:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, 'SO_REUSEPORT'):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        if ipv6:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        sock.setblocking(False)
        return sock
    except BaseException:
        sock.close()
        raise


_shared_udp = partial(_udp, shared=True)


def listener(group, port, link):
    sock = _shared_udp(link)
    try:
        if isinstance(link, LinkLocal):
            sock.bind((group, port, 0, link.index))
            membership = socket.inet_pton(socket.AF_INET6, group) + struct.pack('=I', link.index)
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_JOIN_GROUP, membership)
        else:
            # Only HONOR's broadcast requests need a wildcard socket.
            sock.bind(('' if port == HONOR_DISCOVERY_PORT else group, port))
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                            socket.inet_aton(group) + socket.inet_aton(link.address))
        return sock
    except BaseException:
        sock.close()
        raise


def _bind_query(sock, link, port):
    if isinstance(link, LinkLocal):
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_IF, link.index)
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_HOPS, 255)
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_LOOP, 0)
        sock.bind((link.address, port, 0, link.index))
        return MDNS_IPV6, MDNS_PORT, 0, link.index
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(link.address))
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, b'\xff')
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, b'\x00')
    sock.bind((link.address, port))
    return MDNS_IPV4, MDNS_PORT


async def _query_lyra(link, *, can_send=None, only_lyra_ptr=False, direct=None):
    """Use the ordinary source for every question except one optional Lyra PTR."""
    loop = asyncio.get_running_loop()
    with _shared_udp(link) as sock:
        destination = _bind_query(sock, link, MDNS_PORT)
        questions = LYRA_PTR_QUERIES[:1] if only_lyra_ptr else LYRA_PTR_QUERIES
        if direct is not None and await direct():
            questions = questions[1:]
        for packet in questions:
            # The previous send may have yielded to cancellation or a lost reader.
            if can_send is not None and not can_send():
                return False
            await loop.sock_sendto(sock, packet, destination)
    return True


def _on_link(sender, link, local):
    source, _, zone = sender[0].partition('%')
    try:
        address = ipaddress.ip_address(source)
    except ValueError:
        return False
    if str(address) in local:
        return False
    if isinstance(link, LinkLocal):
        return (len(sender) == 4 and sender[3] == link.index
                and zone in ('', link.interface, str(link.index)) and address.version == 6
                and address.is_link_local)
    return not zone and private_ipv4(source) and address in link.network


def lyra_ipv4_host(ip, link):
    """Require a unicast host on a subnet wholly inside one RFC 1918 range."""
    return (isinstance(link, LANAddress) and ip in link.network
            and ip not in (link.network.network_address, link.network.broadcast_address)
            and any(link.network.subnet_of(private) for private in _PRIVATE_LANS))


def _lyra_route(sender, link, links):
    """Further restrict an already on-link source before handing it to the picker."""
    address = ipaddress.ip_address(sender[0].partition('%')[0])
    if isinstance(link, LinkLocal):
        if link.index > 0:
            return str(address), link.interface, link.index
        return None
    if not lyra_ipv4_host(address, link):
        return None
    for other in links:
        if isinstance(other, LinkLocal) or address not in other.network:
            continue
        if other.interface != link.interface or not lyra_ipv4_host(address, other):
            return None
    return str(address), link.interface, 0


def _publication_scope(packet, sender, key, *, update=None, reply=False):
    """Validate the shared K90 HELLO, reply and cache update record layout.

    Only a complete, disjoint publication can rule out cancellation.
    Solicited replies need the shortest TTL only, never cancellation tags.
    """
    suffixes = {}

    def name(offset):
        labels, end = mdns._name(packet, offset, suffixes)
        # _name retains only offsets for non-service labels. Compare expanded
        # names locally even when the writer did not compress the second copy.
        return tuple(packet[i + 1:i + 1 + packet[i]].lower() if isinstance(i, int) else i
                     for i in labels), end

    try:
        ident, flags, questions, answers, authority, additional = struct.unpack_from('!6H', packet)
        count = answers + additional
        if ident or flags != 0x8400 or questions or authority or not answers or not 3 <= count <= 5:
            return None
        offset = 12
        addresses = {1: 4, 28: 16}
        source = ipaddress.ip_address(sender[0].partition('%')[0]).packed
        values = []
        for index in range(count):
            owner, pos = name(offset)
            kind, rrclass, ttl, size = struct.unpack_from('!HHIH', packet, pos)
            start, end = pos + 10, pos + 10 + size
            if rrclass not in (1, 0x8001) or end > len(packet):
                return None
            if index == 0:
                instance, stop = name(start)
                if ((not ttl and update is None) or (reply and rrclass != 1)
                        or kind != 12 or owner != mdns._SERVICE or stop != end
                        or len(instance) != 4 or instance[1:] != owner):
                    return None
                lifetime = ttl
            elif bool(ttl) != bool(lifetime):
                return None  # Mixed live and expired records cannot disambiguate a withdrawal.
            elif index == 1:
                if kind != 33 or owner != instance or size < 7:
                    return None
                host, stop = name(start + 6)
                if not host or stop != end or struct.unpack_from('!H', packet, start + 4)[0] != MDNS_PORT:
                    return None
            elif index == 2:
                if kind != 16 or owner != instance:
                    return None
                if update is None:
                    # Cache updates already passed lyra_wlan_update on the mDNS port.
                    txt, _ = mdns._record(packet, offset, suffixes, detailed=True, picker=True,
                                          candidate=True, facts=None)
                    if txt.hint is None or txt.hint.deviceType in LYRA_DESKTOP_TYPES:
                        return None
                marker = None
                while start < end:
                    field = packet[start + 1:start + 1 + packet[start]]
                    start += 1 + len(field)
                    if field.partition(b'=')[0].lower() == b'debuginfo':
                        if marker is not None or not (marker := _MESSAGE.fullmatch(field)):
                            return None
            elif owner != host or addresses.pop(kind, None) != size:
                return None
            else:
                values.append(packet[start:end])
            lifetime = min(lifetime, ttl)
            offset = end
        if offset != len(packet):
            return None
        if reply:
            # The solicited K90 form has one answer and no echoed question.
            # The query and publication both use ID zero. No legacy fallback.
            if not lifetime or answers != 1 or marker is None or marker[1] != b'reply':
                return None
            return lifetime, frozenset()
        if answers == 1 and marker is not None:
            if update is None and marker[1] != b'hello':
                return None
        else:
            # anDrop Mac has no DebugInfo. Allow the same records split across
            # answers and additionals only for a positive desktop flush whose
            # SRV host has an A/AAAA matching the on-link sender.
            if not (isinstance(update, LyraWLAN) and update.ttl and update.flushed
                    and update.deviceType in LYRA_DESKTOP_TYPES and source in values):
                return None
        # Compare normalized DNS names and all source/A/AAAA overlaps, even
        # across roles. Overlap cannot prove independence. Never dial these.
        values.extend((source, b'.'.join(instance), b'.'.join(host)))
        return lifetime, frozenset(hashlib.blake2s(v, key=key).digest() for v in values)
    except (IndexError, KeyError, ValueError, struct.error):
        return None


def _direct_candidate(packet, sender):
    if packet[:2] != _LYRA_QU[:2]:
        return None
    candidate = lyra_wlan_candidate(packet)
    # A group bye can omit TS and change the reply marker. Require the
    # single SDK record that lets the picker match that withdrawal.
    if candidate is None or candidate.deviceType in LYRA_DESKTOP_TYPES or not candidate.bye_tags:
        return None
    publication = _publication_scope(packet, sender, None, update=candidate, reply=True)
    if publication is None:
        return None
    return replace(candidate, ttl=publication[0])


@dataclass(frozen=True, slots=True, repr=False)
class _PendingHello:
    sock: socket.socket
    link: LANAddress | LinkLocal
    expires: float


class _FinalQuestions:
    """Bounded cancellation state for one picker window. Never supplies a route."""
    # Match the picker's 16 destinations. Each of the three K90 timer messages
    # can contribute at most five tags (source, A, AAAA, instance and host).
    MAX_PEERS = 16
    MAX_TAGS = 3 * 5

    def __init__(self, at):
        self.at = at
        self.key = secrets.token_bytes(16)
        self.peers: dict[frozenset[bytes], _PendingHello] = {}

    def remember(self, sock, link, packet, sender, now):
        publication = _publication_scope(packet, sender, self.key)
        if publication is None:
            return
        ttl, tags = publication
        # Only disjoint publications justify independent questions. A copy on
        # another reader must never move or duplicate the original question.
        overlap = [old for old in self.peers if not old.isdisjoint(tags)]
        if any(self.peers[old].sock is not sock for old in overlap):
            return
        for old in overlap:
            del self.peers[old]
            tags |= old  # A withdrawal under either name must still cancel.
        if now + ttl > self.at and len(self.peers) < self.MAX_PEERS and len(tags) <= self.MAX_TAGS:
            self.peers[tags] = _PendingHello(sock, link, now + ttl)

    def withdraw(self, sock, packet, sender, update):
        change = _publication_scope(packet, sender, self.key, update=update)
        for tags, peer in tuple(self.peers.items()):
            if peer.sock is sock and (change is None or not tags.isdisjoint(change[1])):
                del self.peers[tags]

    def live(self, sock, now):
        return any(peer.sock is sock and now < peer.expires for peer in self.peers.values())


def _targets(links):
    names = list(dict.fromkeys(link.interface for link in links))[:4]
    joined = set()
    ipv4 = set()
    for link in links:
        if link.interface not in names:
            continue
        if isinstance(link, LinkLocal):
            if link.index not in joined:
                joined.add(link.index)
                yield 'lyra', MDNS_IPV6, MDNS_PORT, _lyra, link
        elif len(ipv4) < 4 and link not in ipv4:
            ipv4.add(link)
            for name, (group, port, classify) in GROUPS.items():
                yield name, group, port, classify, link


def failure_code(error):
    """Only fixed categories may leave the listener, never addresses or OS messages."""
    if isinstance(error, PermissionError):
        return 'denied'
    if error.errno == errno.EADDRINUSE:
        return 'port_busy'
    return 'unavailable'


async def observe(duration=20, *, families=None, trace=None, on_result=None,
                  active_lyra=False, on_lyra=None, final_lyra=None):
    """Report each fixed label once. Only active_lyra=True sends PTR questions.

    on_lyra(candidate, host, interface, scope) receives each eligible refresh
    synchronously. Active pickers also receive exact TTL-zero withdrawals
    and owner-scoped cache flushes that cannot supply a destination.
    Only the final ordinary Xiaomi window supplies the live final_lyra guard.
    Do not persist these fields or treat them as authenticated.
    """
    selected = set(GROUPS) if families is None else set(families)
    if not selected or not selected.issubset(GROUPS):
        raise ValueError('unknown discovery family')
    seen = set()
    xiaomi_picker = active_lyra is True and getattr(sys, '_androp_xiaomi_beta', False) is True
    vendor_picker = (active_lyra is True and not xiaomi_picker and selected == {'lyra'}
                     and trace is None and on_lyra is not None
                     and getattr(sys, '_androp_vendor_beta', False) is True)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + duration if xiaomi_picker or vendor_picker else None
    # One check across all readers, leaving the last second for a normal reply.
    pending = None
    ordinary = xiaomi_picker and selected == {'lyra'} and trace is None and on_lyra is not None
    if ordinary and callable(final_lyra):
        pending = _FinalQuestions(deadline - 1)
    last_round = {}

    def add(code):
        if code not in seen:
            seen.add(code)
            if on_result is not None:
                on_result(code)

    # The optional Connect Lab observer only gets fixed milestones. A datagram
    # on the same link need not be from the target phone or even match a service.
    if trace:
        trace('interfaces')
    try:
        # Interface enumeration consumes part of the picker window too.
        async with asyncio.timeout_at(deadline):
            links = tuple(await asyncio.to_thread(interfaces))
    except OSError as error:
        for name in sorted(selected):
            add('lan_' + name + '_' + failure_code(error))
        return sorted(seen)
    local = {link.address for link in links}
    owner = asyncio.current_task()
    active = set()
    failures = {name: set() for name in selected}

    async def listen(sock, name, classify, link):
        family_tag = 'v6_' if isinstance(link, LinkLocal) else 'v4_'
        try:
            while True:
                packet, sender = await loop.sock_recvfrom(sock, 65535)
                if deadline is not None and (loop.time() >= deadline or owner.cancelling()):
                    return
                if _on_link(sender, link, local):
                    if trace:
                        trace(family_tag + 'on_link')
                    if name == 'lyra' and (xiaomi_picker or on_result is not None or on_lyra is not None):
                        # The firmware advertises a local connection port inside
                        # AppData. Only mDNS-port sources may signal that shape.
                        mdns_source = sender[1] == MDNS_PORT
                        match = classify(packet, picker=mdns_source,
                                         on_detail=add if xiaomi_picker else None)
                        if xiaomi_picker and not mdns_source and match in ('share_service', 'share_bitmap'):
                            add('lan_lyra_source_port_other')
                            # A timer HELLO can prompt one public question, never
                            # a route. Keep only window-local cancellation tags.
                            now = loop.time()
                            if (pending is not None and sock in last_round and 0 < sender[1] <= 65535
                                    and last_round[sock] < now < pending.at and final_lyra()
                                    and _lyra_route(sender, link, links) is not None):
                                pending.remember(sock, link, packet, sender, now)
                    else:
                        match = classify(packet)
                    if match:
                        if trace:
                            trace(family_tag + match)
                        family = '_ipv6' if isinstance(link, LinkLocal) else ''
                        add('lan_' + name + family + '_' + match)
                    # A withdrawal or a replacement with no port need not
                    # classify as share_wlan. Require the same source and route.
                    if (name == 'lyra' and on_lyra is not None and sender[1] == MDNS_PORT
                            and (match == 'share_wlan' or active_lyra is True)):
                        candidate = (lyra_wlan_update(packet) if active_lyra is True
                                     else lyra_wlan_candidate(packet))
                        live = isinstance(candidate, LyraWLAN) and candidate.ttl > 0
                        if xiaomi_picker and match == 'share_wlan' and not live:
                            add('lan_lyra_ambiguous')
                        if candidate is not None:
                            route = _lyra_route(sender, link, links)
                            if route is not None:
                                if pending is not None and pending.peers:
                                    # The picker also retires phones replaced by a desktop.
                                    if not live or (candidate.flushed and candidate.deviceType in LYRA_DESKTOP_TYPES):
                                        pending.withdraw(sock, packet, sender, candidate)
                                on_lyra(candidate, *route)
                            elif xiaomi_picker and live:
                                add('lan_lyra_route_rejected')
                # Keep the deadline and other transfers responsive under load.
                await asyncio.sleep(0)
        except OSError as error:
            if trace:
                trace(family_tag + 'receive_' + failure_code(error))
            failures[name].add(failure_code(error))
            active.discard((name, sock))

    def reader_live(sock):
        # The picker may already be cancelled before TaskGroup stops this child.
        return (('lyra', sock) in active
                and (deadline is None or (not owner.cancelling() and loop.time() < deadline)))

    async def direct_question(sock, link, started):
        # Own the exclusive socket through both send and receive. Only wait
        # for setup in search(), so a slow QU cannot delay MiConnect or QM.
        expires = min(deadline, loop.time() + _DIRECT_SECONDS)
        sent = False

        def live():
            return not started.cancelled() and reader_live(sock) and loop.time() < expires

        def report(code):
            # Only the picker's live diagnostic stream opts into QU milestones.
            if on_result is not None and live():
                add(code)

        try:
            with _udp(link, shared=False) as udp:
                destination = _bind_query(udp, link, 0)
                if not live():
                    return
                started.set_result(True)
                async with asyncio.timeout_at(expires):
                    await loop.sock_sendto(udp, _LYRA_QU, destination)
                    sent = True
                    if not live():
                        return
                    report('lan_lyra_qu_sent')
                    for _ in range(_DIRECT_PACKETS):
                        # One byte past the parser limit to detect truncation.
                        packet, sender = await loop.sock_recvfrom(udp, 9001)
                        if not live():
                            return
                        if (sender[1] == MDNS_PORT and _on_link(sender, link, local)
                                and (route := _lyra_route(sender, link, links)) is not None
                                and isinstance(packet, bytes) and 12 <= len(packet) <= 9000
                                and packet[:2] == _LYRA_QU[:2]):
                            # Header only. Even a root name takes one byte, so
                            # each question needs at least 5 bytes and each RR 11.
                            flags, qd, an, ns, ar = struct.unpack_from('!5H', packet, 2)
                            if flags == 0x8400 and an and 12 + 5 * qd + 11 * (an + ns + ar) <= len(packet):
                                report('lan_lyra_qu_reply')
                            candidate = _direct_candidate(packet, sender)
                            if candidate and live():
                                on_lyra(candidate, *route)
                                report('lan_lyra_qu_candidate')
                        await asyncio.sleep(0)
        except OSError:
            if not sent:
                report('lan_lyra_qu_unavailable')
        finally:
            # Fall back to QM only before the first send attempt.
            if not started.done():
                started.set_result(False)

    async def request_direct(sock, link):
        started = loop.create_future()
        readers.append(tasks.create_task(direct_question(sock, link, started)))
        return await started

    async def search(sock, link):
        can_send = partial(reader_live, sock)
        # Relative waits prevent catch-up bursts after a stalled send or event loop.
        if xiaomi_picker:
            delays = _XIAOMI_QUERY_DELAYS
        elif vendor_picker:
            delays = _VENDOR_QUERY_DELAYS
        else:
            delays = _LYRA_QUERY_DELAYS
        for index, delay in enumerate(delays):
            if delay:
                await asyncio.sleep(delay)
            if not can_send():
                return
            try:
                if xiaomi_picker or vendor_picker:
                    direct = partial(request_direct, sock, link) if ordinary and index == 1 else None
                    if not await _query_lyra(link, can_send=can_send, direct=direct):
                        return
                    add('lan_lyra_search')
                else:
                    await _query_lyra(link)
            except OSError as error:
                # The listener can still receive spontaneous announcements.
                failures['lyra'].add(failure_code(error))
                return

        if pending is not None:
            last_round[sock] = loop.time()

    async def final_question():
        def can_repeat(sock):
            return (reader_live(sock) and pending.live(sock, loop.time()) and final_lyra())

        try:
            await asyncio.sleep(max(0, pending.at - loop.time()))
            # One ordinary PTR per original reader. Recheck surviving HELLOs
            # after interface enumeration and immediately before each send.
            readers = {peer.sock: peer.link for peer in pending.peers.values()}
            if not any(can_repeat(sock) for sock in readers):
                return
            if set(await asyncio.to_thread(interfaces)) != set(links):
                return
            for sock, link in readers.items():
                if can_repeat(sock):
                    try:
                        await _query_lyra(link, can_send=partial(can_repeat, sock), only_lyra_ptr=True)
                    except OSError:
                        pass  # No retry or fallback to a different reader.
        except (OSError, subprocess.SubprocessError):
            pass  # Cannot revalidate the original routes.
        finally:
            pending.peers.clear()

    with ExitStack() as stack:
        async with asyncio.TaskGroup() as tasks:
            readers = []
            for name, group, port, classify, link in _targets(links):
                if name not in selected:
                    continue
                family_tag = 'v6_' if isinstance(link, LinkLocal) else 'v4_'
                try:
                    sock = stack.enter_context(listener(group, port, link))
                except OSError as error:
                    if trace:
                        trace(family_tag + 'join_' + failure_code(error))
                    failures[name].add(failure_code(error))
                    continue
                active.add((name, sock))
                if name == 'lyra' and xiaomi_picker:
                    add('lan_lyra_listening')
                if trace:
                    trace(family_tag + 'listening')
                readers.append(tasks.create_task(listen(sock, name, classify, link)))
                if name == 'lyra' and active_lyra is True and duration > 0:
                    readers.append(tasks.create_task(search(sock, link)))
            if trace and not readers and not any(failures.values()):
                trace('no_link')
            if readers:
                if pending is not None:
                    readers.append(tasks.create_task(final_question()))
                await asyncio.sleep(duration if deadline is None else max(0, deadline - loop.time()))
                for task in readers:
                    task.cancel()
    for name in selected:
        live = any(key == name for key, _ in active)
        errors = failures[name]
        if live and not errors:
            continue
        # Prefer an actionable error when multiple interfaces failed. A missing
        # address family with no configured interface was never a listener.
        if 'denied' in errors:
            outcome = 'partial_denied' if live else 'denied'
        elif 'port_busy' in errors:
            outcome = 'partial_busy' if live else 'port_busy'
        else:
            outcome = 'partial' if live else 'unavailable'
        add('lan_' + name + '_' + outcome)
    return sorted(seen)
