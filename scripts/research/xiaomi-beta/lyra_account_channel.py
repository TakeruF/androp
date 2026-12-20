# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors
"""One account-bound Lyra transfer on an explicitly selected WLAN connection.

Wire reference: HyperClix, Copyright (c) 2026 linglitel (MIT, notice in
scripts/research/lyra-lab/LICENSE.hyperclix.txt), session/{actor,device},
hyperclix-proto/{lyra.proto,messages/{lyra,device,sdk,media,express}}.

The signed account-beta host owns registration, selection and revocation.
Networking and the selected service each require a new AccountPair proof.
Nothing here grants file consent, discovers a peer or switches to another
transport if authentication or service admission fails.
"""
import asyncio
import base64
import hashlib
import re
import secrets
import socket
import struct
import sys
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import lyra_account_auth as auth
import lyra_kcp
from lyra_channel import (LyraChannel, LyraChannelError, MAX_PAYLOAD, _SDK,
                          _check, _check_network_info, bundle_id, fields, pb)
from lyra_transfer import frame, integer, node, parse_frame, value


_APP = b'com.takeruf.anDrop.beta'
_ANDROID = b'com.miui.mishare.connectivity'  # Remote peer only.
_ANDROID_FEATURE = b'miLyraShare'
_TRANSFER = b'miLyraShareTransfer'
_OWN = _APP + b':' + _TRANSFER
_NETWORK = b'00150323'
_LAN, _PAIR, _SHARE = 128, 16, 48
_PC, _DARWIN = 21, 5
_FRAGMENT = struct.Struct('!HHHH')
_LINK = base64.b64encode(frame(1, node(5, 0, b''), node(1, 1, b'\0'))) + b'\0'


def _host():
    # Runtime hooks and bundle identity supplement the signed host gate.
    # The host alone verifies Developer ID, entitlement and Keychain access.
    _check(sys.platform == 'darwin' and getattr(sys, 'frozen', False) is True
           and getattr(sys, '_androp_xiaomi_beta', False) is True
           and getattr(sys, '_androp_xiaomi_account_beta', False) is True
           and bundle_id() == _APP.decode())


def _sdk_id():
    # HyperClix session/actor.rs reserves the high bit of SDK identifiers.
    return secrets.randbelow(0x7fffffff) + 1


def _feature(account, nonce):
    # HyperClix messages/lyra/mod.rs. This hint is never proof of ownership.
    digest = hashlib.sha256(nonce + bytes.fromhex(account.account_id)).digest()
    return pb((1, nonce), (2, digest))


def _check_feature(raw, account, own_nonce):
    hint = fields(raw)
    nonce = hint[1]
    _check(type(nonce) is bytes and len(nonce) == 8 and nonce != own_nonce
           and secrets.compare_digest(_feature(account, nonce), raw))


def _network_device(account, name):
    credential = account.device_credential()
    group = pb((1, 1), (3, pb((1, 3), (4, credential))))
    service = pb((1, _TRANSFER), (2, _APP), (4, 1))
    return pb((1, name), (2, account.device_type), (3, account.full_id.encode()),
              (4, account.account_id.encode()), (14, service), (15, group),
              (20, name), (21, _LAN), (23, account.short_id.encode()))


def _peer_application(kind):
    _check(type(kind) is int and kind in (1, 2, _PC))
    return _APP if kind == _PC else _ANDROID


def _check_device(raw, account, peer):
    device = fields(raw, repeated=(14,))
    _check(device[2] == peer.device_type and device[3] == peer.full_id.encode()
           and device[4] == account.account_id.encode()
           and device.get(23, peer.short_id.encode()) == peer.short_id.encode()
           and device[21] & _LAN)
    outer = fields(device[15])
    group = fields(outer[3])
    _check(outer[1] == 1 and group[1] == 3)
    peer.verify_device_credential(group[4])
    # Android must advertise sharing. Its transfer entry is optional, but
    # an explicit denial or duplicate from the same package is final.
    application = _peer_application(peer.device_type)
    required = _ANDROID_FEATURE if application == _ANDROID else _TRANSFER
    seen = set()
    for item in device[14]:
        service = fields(item)
        name = service.get(1)
        if service.get(2) == application and name in (required, _TRANSFER):
            _check(service.get(4) == 1 and name not in seen)
            seen.add(name)
    _check(required in seen)


def _user_info(request):
    return pb((1, _DARWIN), (2, _APP), (4, _LINK if request else None), (6, 1))


def _check_user(raw, application, request):
    user = fields(raw)
    _check(user.keys() <= {1, 2, 4, 6} and user[2] == application and user[6] == 1
           and user[1] == (_DARWIN if application == _APP else 1)
           and user.get(4, b'') == (_LINK if request else b''))


class _Session:
    """A single physical connection, with sequential, distinct logical slots."""

    def __init__(self, kcp, server, stage):
        # Share only the bounded mesh parser, heartbeat handling and encoder.
        self.wire = LyraChannel(kcp, server, stage)
        self.server = server
        self.local = 128 if server else 1
        self.remote = self.full = self.session = None
        self.negative = False

    async def sync(self, account, name, application):
        device = pb((2, account.short_id.encode()), (3, 1),
                    (4, account.account_id[:4].encode()), (5, account.device_type),
                    (6, name), (9, _LAN))
        if not self.server:
            stamp = time.time_ns() // 1_000_000
            body = pb((1, stamp), (2, device), (3, _LAN), (5, _LAN))
            await self.wire._physical(1, body, 1)
        _, packet = await self.wire._read(1)
        op = 1 if self.server else 2
        _check(packet[2] == op and packet.keys() <= {1, 2, op + 2})
        sync = fields(packet[op + 2], repeated=(6,))
        _check(type(sync[1]) is int and sync[3] in (_LAN, 256) and 4 not in sync)
        if self.server:
            _check(sync.get(5, sync[3]) == _LAN and type(packet.get(1, 0)) is int)
        else:
            _check(sync[1] == stamp and packet.get(1, 1) == 1 and sync.get(5, 0) == 0)
        # K90 NetworkInfo is metadata only. Never retarget the selected link.
        for info in sync.get(6, ()):
            _check_network_info(info)
        remote = fields(sync[2])
        remote_app = _peer_application(remote[5])
        _check(remote[3] == 1 and remote[4] == account.account_id[:4].encode()
               and (self.server or remote_app == application)
               and re.fullmatch(rb'[A-F0-9]{8}', remote[2]))
        if self.server:
            reply = pb((1, sync[1]), (2, device), (3, _LAN))
            await self.wire._physical(2, reply, packet.get(1))
        self.short, self.kind = remote[2].decode(), remote[5]

    async def write(self, kind, data):
        inner = pb((1, kind), (kind + 1, data))
        protected = kind not in (5, 6)
        if protected:
            inner = self.session.encrypt(inner)
        msg = pb((1, self.local), (2, self.remote), (3, self.full),
                 (4, 1 if protected else None), (5, inner))
        await self.wire._write(2, pb((2, pb((1, msg)))))

    async def read(self, kind):
        _, raw = await self.wire._read(2)
        outer = fields(raw)
        envelope = fields(outer[2])
        msg = fields(envelope[1])
        protected = kind not in (5, 6)
        _check(outer.keys() == {2} and envelope.keys() == {1}
               and msg.keys() <= {1, 2, 3, 4, 5} and msg.get(4, 0) == int(protected))
        remote, full = msg[1], msg[3]
        _check(type(full) is int and 0 < full < 2**32 and type(remote) is int
               and (1 <= remote <= 127 if self.server else 128 <= remote <= 255))
        if self.full is None:
            _check(self.server and kind == 5 and msg.get(2, 0) == 0)
            self.full = full
        else:
            _check(full == self.full and msg[2] == self.local)
        if self.remote is None:
            _check(kind == 5)
            self.remote = remote
        _check(remote == self.remote)
        inner = fields(self.session.decrypt(msg[5]) if protected else msg[5])
        _check(inner.keys() == {1, kind + 1} and inner[1] == kind)
        return fields(inner[kind + 1])

    async def pair(self, account, service, expected_full, previous=None):
        self.wire._mark('lyra_negotiate')
        last_full, last_remote = self.full, self.remote
        if previous is not None:
            self.local += 1
        self.full = None if self.server else secrets.randbelow(0xffffffff) + 1
        self.remote = None
        trust = _PAIR if service == _NETWORK else _SHARE
        nonce = secrets.token_bytes(8)
        sync = pb((1, 10000), (2, _PAIR if self.server else trust),
                  (4, service), (5, _feature(account, nonce)))
        if not self.server:
            await self.write(5, sync)
        other = await self.read(5)
        _check(self.full != last_full and self.remote != last_remote
               and other.keys() == {1, 2, 4, 5} and 0 < other[1] <= 120000
               and other[2] == (trust if self.server else _PAIR) and other[4] == service)
        _check_feature(other[5], account, nonce)
        if self.server:
            await self.write(5, sync)

        self.wire._mark('lyra_key_agree')
        factory = account.server if self.server else account.client
        session = self.session = factory(self.kind, self.short,
                                         expected_full=expected_full, peer=previous)
        if not self.server:
            await self.write(6, pb((1, 1), (2, session.client_notify())))
        # Two peer messages per role in the full AccountPair exchange.
        for _ in range(2):
            exchange = await self.read(6)
            _check(exchange.keys() == {1, 2} and exchange[1] == 1)
            reply = session.handle(exchange[2])
            if reply is not None:
                await self.write(6, pb((1, 1), (2, reply)))
        _check(session.complete and session.take_private_data() is None)
        peer = session.peer
        _check(peer.device_type == self.kind and peer.short_id == self.short
               and peer.full_id != account.full_id
               and (expected_full is None or expected_full == peer.full_id)
               and (previous is None or previous == peer))
        return peer

    async def service(self, service, application):
        self.wire._mark('lyra_service')
        network = service == _NETWORK
        trust = _PAIR if network else _SHARE
        if self.server:
            request = await self.read(1)
            _check(request.keys() <= {1, 2, 3, 4, 5, 6, 7}
                   and request[1] == 1 and request[2] == service and request[4] == trust
                   and 0 < request[5] <= 120000 and request.get(6, _LAN) == _LAN
                   and request.get(7, 1) == 1)
            if network:
                _check(3 not in request)
            else:
                _check(service == _OWN and application == _APP)
                _check_user(request[3], _peer_application(self.session.peer.device_type), True)
            response = pb((1, 0), (2, None if network else _user_info(False)), (3, 1))
            await self.write(2, response)
            ack = await self.read(3)
            _check(ack.keys() <= {1} and ack.get(1, 0) == 0)
        else:
            request = pb((1, 1), (2, service), (3, None if network else _user_info(True)),
                         (4, trust), (5, 10000), (7, 1))
            await self.write(1, request)
            response = await self.read(2)
            _check(response.keys() <= {1, 2, 3} and type(response.get(1, 0)) is int)
            self.negative = response.get(1, 0) != 0
            _check(not self.negative and response[3] == 1)
            if network:
                _check(2 not in response)
            else:
                _check_user(response[2], application, False)
            await self.write(3, b'')

    async def networking(self, account, name, peer, application):
        await self.service(_NETWORK, application)
        device = _network_device(account, name)
        if not self.server:
            sync = pb((1, 1), (5, pb((1, 1), (2, device))))
            await self.write_data(4, b'\0' + sync)
        raw = await self.read_data(4)
        _check(raw[:1] == b'\0')
        message = fields(raw[1:])
        op = 1 if self.server else 2
        _check(message.keys() == {1, op + 4} and message[1] == op)
        body = fields(message[op + 4])
        if self.server:
            _check(body.keys() == {1, 2} and body[1] == 1)
        else:
            _check(body.keys() <= {1, 2, 3} and body.get(1, 0) == 0 and body[2] == 1)
        _check_device(body[op + 1], account, peer)
        if self.server:
            reply = pb((1, 2), (6, pb((2, 1), (3, device))))
            await self.write_data(4, b'\0' + reply)

    async def write_data(self, kind, raw):
        head = bytes([self.remote]) if kind == 4 else bytes([self.remote, 1])
        await self.wire._write(kind, head + self.session.encrypt(raw))

    async def read_data(self, kind):
        _, packet = await self.wire._read(kind)
        head = bytes([self.local]) if kind == 4 else bytes([self.local, 1])
        _check(packet.startswith(head))
        return self.session.decrypt(packet[len(head):])

    async def write_sdk(self, op, payload):
        header = _SDK.pack(16, 0, op, 16, _SDK.size + len(payload))
        await self.write_data(5, header + payload)

    async def read_sdk(self, op):
        packet = await self.read_data(5)
        _check(packet[:_SDK.size] == _SDK.pack(16, 0, op, 16, len(packet)))
        return fields(packet[_SDK.size:])

    def release(self):
        if self.session is not None:
            self.session.close()
            self.session = None


def _association(identifier):
    return frame(0, integer(0, identifier), integer(1, 1), integer(2, 0xff00))


def _server_info(identifier):
    return frame(4, integer(0, identifier), integer(1, 0xff00))


async def _bound_media(control, interface):
    """Recheck the selected local route. Never accept a host from Networking."""
    control._check()
    peer = control._sock.getpeername()
    _check(peer == control._peer and len(peer) in (2, 4))
    scope = peer[3] if len(peer) == 4 else 0
    link, address = await lyra_kcp._route(peer[0], peer[1], interface, scope)
    control._check()
    _check(address == peer == control._sock.getpeername()
           and link.interface == interface and link.address == control._sock.getsockname()[0])
    return lyra_kcp._bound(link, socket.SOCK_DGRAM), peer


async def _accept_media(sock, peer, identifier):
    # The association is a routing check only. All application data must
    # subsequently authenticate with the key from the protected SDK exchange.
    expected = _association(identifier)
    loop = asyncio.get_running_loop()
    for _ in range(16):
        packet, sender = await loop.sock_recvfrom(sock, 65535)
        if sender[0] != peer[0] or sender[2:] != peer[2:] or sender[1] < 1024:
            continue
        try:
            (command, frag, _, _, seq, una, payload), = lyra_kcp._segments(packet)
        except ValueError:
            continue
        if (command, frag, seq, una, payload) == (lyra_kcp._PUSH, 0, 0, 0, expected):
            sock.connect(sender)
            return packet
    raise ValueError('invalid media association')


async def _media(control, interface):
    """HyperClix PeerPortRequest / PeerPortResponse and a second WLAN KCP."""
    control.wire._mark('lyra_proxy')
    if control.server:
        request = await control.read_sdk(2)
        _check(request.keys() == {1, 2, 3, 4} and 0 < request[1] < 2**32
               and request[2] == 1 and request[3] == control.full
               and type(request[4]) is bytes and len(request[4]) == 32)
        key, identifier = request[4], _sdk_id()
    else:
        key, request_id = secrets.token_bytes(32), _sdk_id()
        await control.write_sdk(2, pb((1, request_id), (2, 1), (3, control.full), (4, key)))
        response = await control.read_sdk(3)
        _check(response.keys() == {1, 2, 3, 5} and response[1] == request_id
               and 0 < response[2] < 2**32 and 1024 <= response[3] <= 65535
               and response[5] == 1)
        identifier = response[2]
    sock, peer = await _bound_media(control.wire._kcp, interface)
    media = None
    try:
        if control.server:
            port = sock.getsockname()[1]
            _check(1024 <= port <= 65535)
            await control.write_sdk(3, pb((1, request[1]), (2, identifier), (3, port), (5, 1)))
            packet = await _accept_media(sock, peer, identifier)
        else:
            _check(response[3] != peer[1])
            sock.connect((peer[0], response[3], *peer[2:]))
        media = lyra_kcp.LyraKCP(sock)
        if control.server:
            media._input(packet)
            _check(await media.receive() == _association(identifier))
            await media.send(_server_info(identifier))
            await media.drain()
        else:
            await media.send(_association(identifier))
            _check(await media.receive() == _server_info(identifier))
        _check(control.session.complete)
        return media, AESGCM(key)
    except BaseException:
        (media if media is not None else sock).close()
        raise


class LyraAccountChannel(LyraChannel):
    """Express I/O with the original Control ordering and cancellation guards.

    The caller closes this channel (media) and the original KCP (physical).
    authorize must bind the verified peer to this exact selection and current
    registration. Only an explicit True is accepted, in either direction.
    """

    @classmethod
    async def open(cls, kcp, *, record, authorize, interface, name='anDrop', on_stage=None,
                   expected_full=None, destination='android'):
        return await cls._connect(kcp, False, record, authorize, interface, name,
                                  on_stage, expected_full, destination)

    @classmethod
    async def accept(cls, kcp, *, record, authorize, interface, name='anDrop', on_stage=None,
                     expected_full=None):
        return await cls._connect(kcp, True, record, authorize, interface, name,
                                  on_stage, expected_full, 'androp')

    @classmethod
    async def _connect(cls, kcp, server, record, authorize, interface, name,
                       on_stage, expected_full, destination):
        control = _Session(kcp, server, on_stage)
        media = None
        try:
            _host()
            _check(type(interface) is str and interface and callable(authorize)
                   and type(name) is str and name.isprintable() and 0 < len(name.encode()) <= 64
                   and destination in ('android', 'androp') and (not server or destination == 'androp'))
            application = _APP if destination == 'androp' else _ANDROID
            service = application + b':' + _TRANSFER
            account = auth.load_account(record)
            _check(account.device_type == _PC)
            async with asyncio.timeout(15):
                control.wire._mark('lyra_sync')
                await control.sync(account, name.encode(), application)
                peer = await control.pair(account, _NETWORK, expected_full)
            async with asyncio.timeout(60):
                _check(await authorize(kcp, peer) is True)
            async with asyncio.timeout(15):
                await control.networking(account, name.encode(), peer, application)
                control.release()
                await control.pair(account, service, peer.full_id, peer)
                await control.service(service, application)
                media, cipher = await _media(control, interface)
                channel = cls(media, server, on_stage)
                channel._control = control
                channel._media = media
                channel._cipher = cipher
                channel._mark('lyra_channel')
                channel._monitor = asyncio.create_task(channel._watch_physical())
                return channel
        except BaseException as error:
            control.release()
            if media is not None:
                media.close()
            if not isinstance(error, Exception):
                raise
        # Do not attach parser/auth/host exceptions to diagnostics.
        raise LyraChannelError(control.wire._stage, service_negative=control.negative)

    @property
    def peer_application(self):
        # Only the second, fully authenticated session identifies the sender.
        return _peer_application(self._control.session.peer.device_type)

    async def _watch_physical(self):
        # Only heartbeats are expected once the one transfer is established.
        # A close, new service or broken physical transport ends media too.
        try:
            await self._control.wire._read()
        except Exception:
            self.close()

    def close(self):
        if self._stage != 'lyra_closed':
            self._stage = 'lyra_closed'
            self._monitor.cancel()
            self._control.release()
            self._cipher = None
            self._media.close()

    def _ready(self):
        _check(self._stage == 'lyra_channel' and self._control.session.complete)
        self._control.wire._kcp._check()

    async def drain(self):
        await self._media.drain()

    async def send(self, data):
        try:
            self._ready()
            _check(type(data) is bytes and 0 < len(data) <= MAX_PAYLOAD)
            # HyperClix messages/media.rs application_data and encrypt.
            sealed = self._seal(frame(1, node(5, 0, data)))
            header = _FRAGMENT.pack(0x8258, len(sealed) + _FRAGMENT.size, 0, 1)
            self.sent_at = await self._kcp.send(header + sealed)
            return
        except (ValueError, TypeError, struct.error, OSError):
            self.close()
        raise LyraChannelError('lyra_channel')

    async def receive(self):
        try:
            self._ready()
            packet = await self._kcp.receive()
            self._ready()
            _check(_FRAGMENT.unpack_from(packet) == (0x8258, len(packet), 0, 1))
            branch, items = parse_frame(self._unseal(packet[_FRAGMENT.size:]))
            _check(branch == 1 and items.keys() == {0})
            data = value(items, 0)
            _check(0 < len(data) <= MAX_PAYLOAD)
            self.received_at = self._kcp.received_at
            return data
        except Exception:
            self.close()
        raise LyraChannelError('lyra_channel')
