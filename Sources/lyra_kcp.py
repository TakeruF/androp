# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors
"""Bounded, message-mode KCP for the Lyra control channel on an existing LAN.

The conversation number and segment layout are wire constants shared by
HyperConnectivity's LyraChannel and HyperClix's transport/kcp. A KCP ACK
only confirms transport delivery. Peer validation belongs to the channel.
"""
import asyncio
import ipaddress
import socket
import struct
import sys
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass

import network_routes
import vendor_lan


_on_subnet = vendor_lan.lyra_ipv4_host
_HEADER = struct.Struct('<IBBHIIII')
_CONV = 0x12345678
_PUSH, _ACK, _ASK, _TELL = 81, 82, 83, 84
_MSS, _WINDOW, _MAX_MESSAGE = 1100, 128, 65535
_RTO, _ATTEMPTS = 0.35, 12


async def _route(host, port, interface, scope):
    if (not isinstance(host, str) or type(port) is not int or not 1024 <= port <= 65535
            or type(scope) is not int or not interface):
        raise ValueError('lyra_endpoint')
    value, delimiter, zone = host.partition('%')
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        raise ValueError('lyra_endpoint') from None
    links = await asyncio.to_thread(vendor_lan.interfaces)
    if not any(link.address == str(ip) for link in links):
        # Darwin pins both sockets to the selected interface. Its aliases
        # must still agree that the peer is a unicast host, as at discovery.
        selected = [link for link in links if link.interface == interface]
        for link in selected:
            if (ip.version == 4 and scope == 0 and not delimiter
                    and isinstance(link, network_routes.LANAddress)
                    and vendor_lan._lyra_route((host, port), link, selected) is not None):
                return link, (str(ip), port)
            if (ip.version == 6 and ip.is_link_local and isinstance(link, vendor_lan.LinkLocal)
                    and link.index == scope > 0 and (not delimiter or zone in (interface, str(scope)))):
                return link, (str(ip), port, 0, scope)
    raise ValueError('lyra_off_link')


def _bound(link, kind):
    ipv6 = isinstance(link, vendor_lan.LinkLocal)
    sock = socket.socket(socket.AF_INET6 if ipv6 else socket.AF_INET, kind)
    try:
        sock.setblocking(False)
        if ipv6:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            if sys.platform == 'darwin':
                sock.setsockopt(socket.IPPROTO_IPV6, 125, link.index)  # IPV6_BOUND_IF
            sock.bind((link.address, 0, 0, link.index))
        else:
            network_routes.bind_interface(sock, link.interface)
            sock.bind((link.address, 0))
        return sock
    except BaseException:
        sock.close()
        raise


async def open_stream(host, port, interface, scope=0):
    """Return a TCP writer connected to the same selected numeric peer."""
    link, address = await _route(host, port, interface, scope)
    sock = _bound(link, socket.SOCK_STREAM)
    try:
        await asyncio.get_running_loop().sock_connect(sock, address)
        _, writer = await asyncio.open_connection(sock=sock)
        return writer
    except BaseException:
        sock.close()
        raise


def _segments(packet):
    offset = 0
    while offset < len(packet):
        if len(packet) - offset < _HEADER.size:
            raise ValueError('lyra_kcp_header')
        conv, cmd, frag, wnd, stamp, seq, una, size = _HEADER.unpack_from(packet, offset)
        offset += _HEADER.size
        if (conv != _CONV or cmd not in (_PUSH, _ACK, _ASK, _TELL)
                or size > len(packet) - offset or frag >= _WINDOW
                or (cmd != _PUSH and (size or frag))
                or (cmd == _PUSH and not 0 < size <= 4096)):
            raise ValueError('lyra_kcp_packet')
        yield cmd, frag, wnd, stamp, seq, una, packet[offset:offset+size]
        offset += size


@dataclass
class _Pending:
    data: bytes
    fragment: int
    sent: float = 0.0
    attempts: int = 0
    submitted: int | None = None


class DestinationExpired(Exception):
    """The selected advertisement expired before the initial UDP connection."""


class LyraKCP:
    """One connected UDP socket. All I/O is confined to the owning event loop."""

    @classmethod
    async def connect(cls, host: str, port: int, interface: str, scope: int = 0, *,
                      expires: float | None = None):
        def check_expiry():
            if expires is not None and time.monotonic() >= expires:
                raise DestinationExpired

        link, address = await _route(host, port, interface, scope)
        check_expiry()
        sock = _bound(link, socket.SOCK_DGRAM)
        try:
            check_expiry()
            sock.connect(address)
            return cls(sock)
        except BaseException:
            sock.close()
            raise

    def __init__(self, sock):
        self._loop = asyncio.get_running_loop()
        self._sock = sock
        self._peer = sock.getpeername()
        self._error = None
        self._timer = None
        self._check_unsent = None
        self._send_lock = asyncio.Lock()
        self._writable = asyncio.Event()
        self._readable = asyncio.Event()
        self._pending = {}
        self._send_next = self._recv_next = 0
        self._remote_window = _WINDOW
        # Count each accepted PUSH once, before any reordering. A transport
        # ACK or window update says nothing about an application response.
        self.input_count = self.received_at = 0
        self._first_input = None
        self.read_progress = asyncio.Event()
        self._waiting = False
        self._incoming = {}
        self._messages = deque()
        self._partial = bytearray()
        self._fragments = self._held = 0
        self._expected = None
        self._loop.add_reader(sock.fileno(), self._read)

    def _check(self):
        if self._error:
            raise self._error

    def close(self):
        if self._sock.fileno() < 0:
            return
        if not self._error:
            self._error = ConnectionError('lyra_kcp_closed')
        if self._timer:
            self._timer.cancel()
        self._loop.remove_reader(self._sock.fileno())
        self._sock.close()
        self._pending.clear()
        self._incoming.clear()
        self._messages.clear()
        self._partial.clear()
        self._readable.set()
        self._writable.set()

    def _write(self, command, seq=0, stamp=0, fragment=0, data=b''):
        header = _HEADER.pack(_CONV, command, fragment, _WINDOW - self._held,
                              stamp, seq, self._recv_next, len(data))
        try:
            self._sock.send(header + data)
            return True
        except BlockingIOError:
            return False  # A missing PUSH or ACK is recovered by retransmission.
        except OSError:
            self.close()
            raise

    def _push(self, seq, part):
        part.sent = self._loop.time()
        part.attempts += 1
        before = self.input_count
        sent = self._write(_PUSH, seq, int(part.sent * 1000) & 0xffffffff, part.fragment, part.data)
        if sent and part.submitted is None:
            part.submitted = before
            if part.attempts > 1:
                self._writable.set()
        if self._timer is None:
            self._timer = self._loop.call_later(_RTO, self._retry)

    @contextmanager
    def guard_unsent(self, reply, check):
        """Interrupt a local write stall without interrupting ACK retries."""
        def inspect(_=None):
            # send() serializes fragments. Only the last can be unsubmitted.
            if self._check_unsent is not inspect or not reply.done():
                return
            part = self._pending.get(self._send_next - 1)
            if part is not None and part.submitted is None:
                try:
                    check(reply.result())
                except (Exception, asyncio.CancelledError) as error:
                    # A partial message cannot be skipped on this connection.
                    self._error = error
                    self.close()

        self._check_unsent = inspect
        reply.add_done_callback(inspect)
        try:
            yield
        finally:
            self._check_unsent = None
            reply.remove_done_callback(inspect)

    def _retry(self):
        self._timer = None
        # A completed reader's done callback may still be queued behind us.
        if self._check_unsent is not None:
            self._check_unsent()
        now = self._loop.time()
        try:
            for seq, part in self._pending.items():
                if now >= part.sent + _RTO:
                    if part.attempts >= _ATTEMPTS:
                        self._error = TimeoutError('lyra_kcp_ack')
                        self.close()
                        return
                    self._push(seq, part)
            if self._pending and self._timer is None:
                due = min(part.sent for part in self._pending.values()) + _RTO
                self._timer = self._loop.call_at(due, self._retry)
        except OSError:
            self.close()

    async def _space(self):
        probes = 0
        while True:
            self._check()
            oldest = next(iter(self._pending), self._send_next)
            if self._send_next - oldest < min(_WINDOW, self._remote_window):
                return
            self._writable.clear()
            if self._remote_window:
                await self._writable.wait()
                continue
            try:
                await asyncio.wait_for(self._writable.wait(), _RTO)
            except TimeoutError:
                self._check()
                if probes >= _ATTEMPTS:
                    self.close()
                    raise TimeoutError('lyra_kcp_window')
                self._write(_ASK)
                probes += 1

    async def send(self, data: bytes):
        """Return the input count at first submission of the last fragment."""
        if not isinstance(data, bytes) or not 0 < len(data) <= _MAX_MESSAGE:
            raise ValueError('lyra_kcp_message')
        async with self._send_lock:
            if self._send_next + (len(data) + _MSS - 1) // _MSS > 0xffffffff:
                raise OverflowError('lyra_kcp_sequence')
            try:
                for offset in range(0, len(data), _MSS):
                    await self._space()
                    seq = self._send_next
                    part = _Pending(data[offset:offset+_MSS], (len(data) - offset - 1) // _MSS)
                    self._pending[seq] = part
                    self._send_next += 1
                    self._push(seq, part)
                    # A locally blocked socket has not handed off the request.
                    # Let the existing retry timer do so, without waiting for ACK.
                    while part.submitted is None:
                        self._check()
                        if seq not in self._pending:
                            self.close()
                            raise ConnectionError('lyra_kcp_unsent')
                        self._writable.clear()
                        await self._writable.wait()
                return part.submitted
            except asyncio.CancelledError:
                # Do not interleave the next message with a partial fragment set.
                self.close()
                raise

    async def drain(self):
        self._check()
        while self._pending:
            self._writable.clear()
            await self._writable.wait()
            self._check()

    def read_blocked(self):
        return (self._waiting and not self._readable.is_set()
                and not self._partial and not self._incoming)

    async def receive(self) -> bytes:
        while not self._messages:
            self._check()
            self._readable.clear()
            self._waiting = True
            self.read_progress.set()
            try:
                await self._readable.wait()
            finally:
                self._waiting = False
        count, message, self.received_at = self._messages.popleft()
        full = self._held == _WINDOW
        self._held -= count
        if full:
            self._write(_TELL)
        return message

    def _read(self):
        try:
            packet, sender = self._sock.recvfrom(65535)
            # A newly connected listener might have other peers already queued.
            if sender == self._peer:
                self._input(packet)
        except BlockingIOError:
            return
        except (ValueError, OSError):
            self._error = ConnectionError('lyra_kcp_input')
            self.close()

    def _input(self, packet):
        for cmd, frag, wnd, stamp, seq, una, data in _segments(packet):
            if una > self._send_next or (cmd == _ACK and seq >= self._send_next):
                raise ValueError('lyra_kcp_una')
            previous = len(self._pending), self._remote_window
            while self._pending and next(iter(self._pending)) < una:
                del self._pending[next(iter(self._pending))]
            if cmd == _ACK:
                self._pending.pop(seq, None)
            self._remote_window = wnd
            if previous != (len(self._pending), wnd):
                self._writable.set()
            if cmd == _ASK:
                self._write(_TELL)
            elif cmd == _PUSH:
                if seq >= self._recv_next + _WINDOW - self._held:
                    self._write(_TELL)
                    continue
                if seq >= self._recv_next and seq not in self._incoming:
                    self.input_count += 1
                    self._incoming[seq] = frag, data, self.input_count
                    self._assemble()
                self._write(_ACK, seq, stamp)

    def _assemble(self):
        while self._recv_next in self._incoming:
            frag, data, arrival = self._incoming.pop(self._recv_next)
            if ((self._expected is not None and frag != self._expected)
                    or len(self._partial) + len(data) > _MAX_MESSAGE
                    or self._recv_next == 0xffffffff):
                raise ValueError('lyra_kcp_fragment')
            if self._first_input is None or arrival < self._first_input:
                self._first_input = arrival
            self._partial.extend(data)
            self._recv_next += 1
            self._held += 1
            self._fragments += 1
            self._expected = frag - 1 if frag else None
            if not frag:
                self._messages.append((self._fragments, bytes(self._partial), self._first_input))
                self._first_input = None
                self._fragments = 0
                self._partial.clear()
                self._readable.set()


class LyraListener:
    """One-shot IPv4 listener. The accepted session owns its advertised port."""

    @classmethod
    async def open(cls, interface: str, local_ip: str):
        links = await asyncio.to_thread(vendor_lan.interfaces)
        for link in links:
            if (link.interface == interface and link.address == local_ip
                    and _on_subnet(ipaddress.ip_address(local_ip), link)):
                return cls(_bound(link, socket.SOCK_DGRAM), link, {item.address for item in links})
        raise ValueError('lyra_off_link')

    def __init__(self, sock, link, local):
        self._sock = sock
        self._link = link
        self._local = local
        self.port = sock.getsockname()[1]
        self._waiting = self._accepted = None
        self._started = False

    def close(self):
        if self._waiting:
            self._waiting.cancel()
        if self._accepted:
            self._accepted.close()
        else:
            self._sock.close()

    def _opening(self, packet, sender):
        from lyra_channel import valid_opening

        if sender[0] in self._local or sender[1] < 1024:
            return False
        try:
            if not _on_subnet(ipaddress.ip_address(sender[0]), self._link):
                return False
            segments = list(_segments(packet))
            if not segments or len(segments) > _WINDOW:
                return False
            for index, (cmd, _, _, _, seq, una, _) in enumerate(segments):
                if cmd != _PUSH or seq != index or una != 0:
                    return False
            return valid_opening(segments[0][-1])
        except ValueError:
            return False

    async def accept(self):
        if self._started or self._sock.fileno() < 0:
            raise ConnectionError('lyra_listener_closed')
        self._started = True
        loop = asyncio.get_running_loop()
        try:
            while True:
                self._waiting = asyncio.create_task(loop.sock_recvfrom(self._sock, 65535))
                packet, sender = await self._waiting
                self._waiting = None
                if self._opening(packet, sender):
                    break
            link, address = await _route(*sender, self._link.interface, 0)
            if link != self._link:
                raise ConnectionError('lyra_link_changed')
            self._sock.connect(address)
            self._accepted = LyraKCP(self._sock)
            self._accepted._input(packet)
            return self._accepted, sender[0]
        except BaseException:
            self.close()
            raise
