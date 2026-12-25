# SPDX-License-Identifier: GPL-3.0-only
"""Lyra AccountPair on the normal app's bounded control transport."""
import asyncio
import base64
import hashlib
import re
import secrets
import struct
import time

from lyra_account_codec import _check, _check_network_info, fields, pb
from lyra_express import choice as frame, node

_SDK = struct.Struct("!BBBBH10x")
_APP = b'com.takeruf.anDrop'
_ANDROID = b'com.miui.mishare.connectivity'  # Remote peer only.
_ANDROID_FEATURE = b'miLyraShare'
_TRANSFER = b'miLyraShareTransfer'
_OWN = _APP + b':' + _TRANSFER
_NETWORK = b'00150323'
_LAN, _PAIR, _SHARE = 128, 16, 48
_PC, _DARWIN = 21, 5
_LINK = base64.b64encode(frame(1, node(5, 0, b''), node(1, 1, b'\0'))) + b'\0'


class _Wire:
    def __init__(self, control, stage):
        self.control = control
        self._mark = stage

    async def _write(self, kind, body):
        data = struct.pack('!BBH', kind << 3 | 1, 4, len(body) + 4) + body
        for start in range(0, len(data), 1100):
            await self.control.write(data[start:start+1100])

    async def _physical(self, kind, content, net=None):
        packet = pb((1, net), (2, kind), (kind + 2, content))
        await self._write(1, pb((2, pb((2, packet)))))

    async def _read(self, kind):
        packet = await self.control.read()
        _check(packet[:2] == bytes([kind << 3 | 1, 4]))
        body = packet[4:]
        return kind, fields(fields(fields(body)[2])[2]) if kind == 1 else body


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
        self.control = kcp
        self.wire = _Wire(kcp, stage)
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


class AccountReceiver(_Session):
    peer_application = _ANDROID

    def __init__(self, control, stage, binding):
        super().__init__(control, True, stage)
        self.binding = binding
        self.generation = binding.generation
        self.verified = None

    def valid(self, engine):
        return (self.verified is not None and self.binding is engine.xiaomi_binding
                and self.binding.active and self.generation == self.binding.generation
                and self.session is not None and self.session.complete
                and self.session.peer == self.verified and self.verified._valid())

    async def accept(self, label):
        account = self.binding.account()
        async with asyncio.timeout(20):
            await self.sync(account, label, _APP)
            _check(self.kind in (1, 2))
            peer = await self.pair(account, _NETWORK, None)
            await self.networking(account, label, peer, _APP)
            self.release()
            await self.pair(account, _OWN, peer.full_id, peer)
            await self.service(_OWN, _APP)
            self.verified = peer
