# SPDX-License-Identifier: GPL-3.0-only
"""Lyra AccountPair on the normal app's bounded control transport."""
import hashlib
import re
import secrets
import struct
import time

from lyra_account_codec import _check, _check_network_info, fields, pb
from lyra_control import ProtocolError

_SDK = struct.Struct("!BBBBH10x")
_APP = b'com.takeruf.anDrop'
_ANDROID = b'com.miui.mishare.connectivity'  # Remote peer only.
_ANDROID_FEATURE = b'miLyraShare'
_TRANSFER = b'miLyraShareTransfer'
_OWN = _APP + b':' + _TRANSFER
# Android lists a Mac (types 13 to 17) that registered miLyraShare, then always
# dials this address for it. It names a service, not our app or its publisher.
# Same value and services as Mi Clip networking.rs.
_MAC_APP = b'com.xiaomi.hyperConnect'
_MAC = 14
_DIALED = _MAC_APP + b':' + _TRANSFER
_NETWORK = b'00150323'
# The device registry calls Wi-Fi 128, and a physical connection to a Mac 256.
_LAN, _WLAN, _PAIR, _SHARE = 128, 256, 16, 48
_DARWIN = 5


class _Wire:
    def __init__(self, control, stage):
        self.control = control
        self._mark = stage

    def claim(self, session):
        """Announce the connection number that this session just chose."""

    async def _write(self, kind, body):
        data = struct.pack('!BBH', kind << 3 | 1, 4, len(body) + 4) + body
        async with self.control.writing:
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
    _check(type(nonce) is bytes and len(nonce) == 8 and nonce != own_nonce)
    if not secrets.compare_digest(_feature(account, nonce), raw):
        raise ProtocolError('other_account')


def _network_device(account, name):
    credential = account.device_credential()
    group = pb((1, 1), (3, pb((1, 3), (4, credential))))
    services = [(14, pb((1, service), (2, app), (3, data), (4, 1))) for app, service, data in (
        (_MAC_APP, _ANDROID_FEATURE, bytes(7) + b'\1'), (_MAC_APP, _TRANSFER, None),
        (_APP, _TRANSFER, None))]
    # Fields 10, 16, 18 and 37 as in Mi Clip handshake.rs networking_probe.
    return pb((1, name), (2, account.device_type), (3, account.full_id.encode()),
              (4, account.account_id.encode()), (10, _DARWIN), *services, (15, group),
              (16, 2), (18, 0x20000), (20, name), (21, _LAN),
              (23, account.short_id.encode()), (37, name))


def _peer_application(kind):
    _check(type(kind) is int and kind in (1, 2, _MAC))
    return _APP if kind == _MAC else _ANDROID


def _plain_network_info(raw):
    try:
        _check_network_info(raw)
    except (ValueError, TypeError):
        return False
    return True


def _hint_stage(device, account):
    """How the peer's hint differs from the start of our account ID, or None.

    HyperClix sends the first four hex digits, as we do. Mi Clip sends its raw
    device ID there. Neither compares what the phone returns.
    """
    hint, short = device.get(4), device.get(2)
    if hint is None:
        return 'link_open_account_hint_absent'
    if hint == account.account_id[:4].encode():
        return None
    if type(hint) is bytes and re.fullmatch(rb'[0-9A-F]{4}', hint):
        return 'link_open_account_hint'  # It names another account.
    if type(hint) is bytes and type(short) is bytes and hint.hex().upper().encode() == short:
        return 'link_open_account_hint_device'
    return 'link_open_account_hint_form'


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
    return device


def _sdk_message(packet):
    """Bytes 6 to 8 may number the message (Mi Clip file_channel.rs control)."""
    _check(len(packet) >= _SDK.size
           and packet[:6] == _SDK.pack(16, 0, packet[2], 16, len(packet))[:6])
    return packet[2], fields(packet[_SDK.size:])


def _port_key(info, full):
    """Key and request number for the media lane, bound to this connection."""
    key, request, connection = info[4], info[1], info[3]
    # Android writes its random connection number as a signed 32-bit value.
    _check(type(connection) is int and connection & 0xffffffff == full
           and connection in (full, full | 0xffffffff << 32)
           and info.get(2, 1) == 1 and type(key) is bytes and len(key) == 32
           and type(request) is int and 0 < request < 2**32)
    return key, request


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
        self.short = self.kind = None
        self.mismatches = []
        self.device_name = b''
        # Diagnostics only. The sender's stage callback also controls whether
        # a fallback is permitted, so keep these labels out of that callback.
        self.diagnostic_phase = None

    async def sync(self, account, name, application, *, mark_open=lambda _: None, expected=None):
        mark_open('link_open_write')
        device = pb((2, account.short_id.encode()), (3, 1),
                    (4, account.account_id[:4].encode()), (5, account.device_type),
                    (6, name), (9, _LAN | _WLAN))
        if not self.server:
            stamp = time.time_ns() // 1_000_000
            await self.wire._physical(1, pb((1, stamp), (2, device), (3, _WLAN)), 1)
        mark_open('link_open_frame')
        _, packet = await self.wire._read(1)
        mark_open('link_open_sync_fields')
        op = 1 if self.server else 2
        _check(packet[2] == op and packet.keys() <= {1, 2, op + 2})
        sync = fields(packet[op + 2], repeated=(6,))
        mark_open('link_open_device_fields')
        remote = fields(sync[2])
        medium, kind, short = sync.get(3), remote.get(5), remote.get(2)
        known = type(kind) is int and kind in (1, 2, _MAC)
        hint = _hint_stage(remote, account)
        # These choose the certificate that the peer has to prove next. Leave a
        # phone that names another account alone, before it learns more of ours.
        needed = [
            ('link_open_device_type', known and (self.server or _peer_application(kind) == application)),
            ('link_open_device_id', type(short) is bytes and bool(re.fullmatch(rb'[A-F0-9]{8}', short))),
            ('link_open_account_hint', hint != 'link_open_account_hint')]
        if expected:
            needed += [
                ('link_open_candidate_type', known and kind in expected[0]),
                ('link_open_candidate_id', short == expected[1].encode())]
        # Nothing else in this unauthenticated packet decides anything. Mi Clip
        # and HyperClix do not compare it, so a difference is only reported, by
        # name and never with its value. The certificates are the proof.
        described = [
            ('link_open_sync_auth', 4 not in sync),
            ('link_open_sync_time', type(sync.get(1)) is int and (self.server or sync[1] == stamp)),
            ('link_open_sync_medium', medium in (_LAN, _WLAN)),
            ('link_open_sync_medium_dup', sync.get(5, 0) in ((0, _LAN, _WLAN) if self.server else (0,))),
            ('link_open_sync_id', type(packet.get(1, 0)) is int if self.server else packet.get(1, 1) == 1),
            # K90 NetworkInfo is metadata only. Never retarget the selected link.
            ('link_open_network_info', all(map(_plain_network_info, sync.get(6, ())))),
            ('link_open_device_version', remote.get(3) == 1),
            (hint, hint in (None, 'link_open_account_hint'))]
        self.mismatches = [stage for stage, ok in needed + described if not ok]
        for stage, ok in needed:
            if not ok:
                mark_open(stage)
                _check(False)
        self.short, self.kind = short.decode(), kind
        if self.server:
            mark_open('link_open_write')
            reply = pb((1, sync.get(1)), (2, device), (3, medium if medium in (_LAN, _WLAN) else _WLAN))
            await self.wire._physical(2, reply, packet.get(1))

    async def write(self, kind, data):
        inner = pb((1, kind), (kind + 1, data))
        protected = kind not in (5, 6)
        if protected:
            inner = self.session.encrypt(inner)
        msg = pb((1, self.local), (2, self.remote), (3, self.full),
                 (4, 1 if protected else None), (5, inner))
        await self.wire._write(2, pb((2, pb((1, msg)))))

    async def read(self, kind):
        opening = kind == 5 and self.diagnostic_phase == 'proof_frame'
        _, raw = await self.wire._read(2)
        if opening:
            self.diagnostic_phase = 'proof_envelope'
        outer = fields(raw)
        envelope = fields(outer[2])
        msg = fields(envelope[1])
        protected = kind not in (5, 6)
        _check(outer.keys() == {2} and envelope.keys() == {1}
               and msg.keys() <= {1, 2, 3, 4, 5} and msg.get(4, 0) == int(protected))
        if opening:
            self.diagnostic_phase = 'proof_channel'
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
        if opening:
            self.diagnostic_phase = 'proof_sync'
        inner = fields(self.session.decrypt(msg[5]) if protected else msg[5])
        _check(inner.keys() == {1, kind + 1} and inner[1] == kind)
        return fields(inner[kind + 1])

    async def pair(self, account, expected_full):
        self.wire._mark('lyra_negotiate')
        self.full = None if self.server else secrets.randbelow(0xffffffff) + 1
        self.remote = None
        if not self.server:
            self.wire.claim(self)
        nonce = secrets.token_bytes(8)
        sync = pb((1, 10000), (2, _PAIR), (4, _NETWORK), (5, _feature(account, nonce)))
        if not self.server:
            await self.write(5, sync)
        self.diagnostic_phase = 'proof_frame'
        other = await self.read(5)
        _check(other.keys() == {1, 2, 4, 5} and 0 < other[1] <= 120000
               and other[2] == _PAIR and other[4] == _NETWORK)
        self.diagnostic_phase = 'proof_account'
        _check_feature(other[5], account, nonce)
        if self.server:
            await self.write(5, sync)

        self.wire._mark('lyra_key_agree')
        self.diagnostic_phase = 'proof_exchange'
        factory = account.server if self.server else account.client
        session = self.session = factory(self.kind, self.short, expected_full=expected_full)
        if not self.server:
            await self.write(6, pb((1, 1), (2, session.client_notify())))
        # Two peer messages per role in the full AccountPair exchange.
        for step in range(2):
            self.diagnostic_phase = 'proof_finished' if step else 'proof_certificate'
            exchange = await self.read(6)
            _check(exchange.keys() == {1, 2} and exchange[1] == 1)
            reply = session.handle(exchange[2])
            if reply is not None:
                await self.write(6, pb((1, 1), (2, reply)))
        self.diagnostic_phase = 'proof_identity'
        _check(session.complete and session.take_private_data() is None)
        peer = session.peer
        _check(peer.device_type == self.kind and peer.short_id == self.short
               and peer.full_id != account.full_id
               and (expected_full is None or expected_full == peer.full_id))
        self.diagnostic_phase = None
        return peer

    async def service(self):
        """Open the device registry. Shares have their own requests."""
        self.wire._mark('lyra_service')
        if self.server:
            request = await self.read(1)
            _check(request.keys() <= {1, 2, 4, 5, 6, 7}
                   and request[1] == 1 and request[2] == _NETWORK and request[4] == _PAIR
                   and 0 < request[5] <= 120000 and request.get(6, _LAN) == _LAN
                   and request.get(7, 1) == 1)
            await self.write(2, pb((1, 0), (3, 1)))
            ack = await self.read(3)
            _check(ack.keys() <= {1} and ack.get(1, 0) == 0)
        else:
            await self.write(1, pb((1, 1), (2, _NETWORK), (4, _PAIR), (5, 10000), (7, 1)))
            response = await self.read(2)
            _check(response.keys() <= {1, 3} and type(response.get(1, 0)) is int)
            self.negative = response.get(1, 0) != 0
            _check(not self.negative and response[3] == 1)
            await self.write(3, b'')

    async def networking(self, account, name, peer):
        self.diagnostic_phase = 'registry_open'
        await self.service()
        self.diagnostic_phase = 'registry_record'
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
        self.diagnostic_phase = 'registry_device'
        label = _check_device(body[op + 1], account, peer).get(1)
        self.device_name = label if type(label) is bytes else b''
        if self.server:
            reply = pb((1, 2), (6, pb((2, 1), (3, device))))
            await self.write_data(4, b'\0' + reply)
        self.diagnostic_phase = None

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
        kind, info = _sdk_message(await self.read_data(5))
        _check(kind == op)
        return info

    async def port_request(self):
        info = await self.read_sdk(2)
        return _port_key(info, self.full)

    def release(self):
        if self.session is not None:
            self.session.close()
            self.session = None
