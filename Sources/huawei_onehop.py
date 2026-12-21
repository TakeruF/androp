# SPDX-License-Identifier: GPL-3.0-only
"""Huawei 4.2 CoAP service messages and DMsg control on an established session.

A CoAP receipt acknowledges one message only. It must never grant a DMsg
session, authorize a file, or supply a destination to the regular TCP sender.
"""
from dataclasses import dataclass
import hashlib
import ipaddress
import json
import secrets
import struct
import time


SHARE = 'com.huawei.android.instantshare+hwshare'
SERVER = 'DMsgServer'
CLIENT = 'DMsgClient'
# nstackx: 2-byte total + three units, each with a 3-byte header.
MAX_FRAME = 2 + 3 * 3 + 64 + 96 + 512
_HEADER = struct.Struct('!BH')


def _text(value, limit):
    if not isinstance(value, str) or not value or not value.isprintable() or not value.strip():
        raise ValueError('invalid service label')
    raw = value.encode('utf-8')
    if len(raw) >= limit:
        raise ValueError('oversize service label')
    return raw + b'\0'


def encode_frame(module, device_id, message):
    """NSTACKX service transport. Only the two text fields include NUL."""
    if not isinstance(message, bytes) or not 1 <= len(message) <= 512:
        raise ValueError('invalid service message length')
    units = (_text(module, 64), _text(device_id, 96), message)
    body = b''.join(_HEADER.pack(tag, len(data)) + data for tag, data in enumerate(units, 1))
    return struct.pack('!H', len(body) + 2) + body


def decode_frame(frame):
    if (not isinstance(frame, bytes) or not 16 <= len(frame) <= MAX_FRAME
            or int.from_bytes(frame[:2], 'big') != len(frame)):
        raise ValueError('invalid service frame size')
    values = []
    offset = 2
    for expected, limit in enumerate((64, 96, 512), 1):
        if offset + _HEADER.size > len(frame):
            raise ValueError('missing service unit')
        tag, length = _HEADER.unpack_from(frame, offset)
        offset += _HEADER.size
        end = offset + length
        if tag != expected or not 1 <= length <= limit or end > len(frame):
            raise ValueError('invalid service unit')
        unit = frame[offset:end]
        if tag != 3:
            text = unit[:-1].decode('utf-8')
            if unit != _text(text, limit):
                raise ValueError('invalid service terminator')
            values.append(text)
        offset = end
    if offset != len(frame):
        raise ValueError('trailing service data')
    return values[0], values[1], unit


def _json(value):
    return json.dumps(value, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def _object(raw):
    def unique(pairs):
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ValueError('duplicate service field')
        return value

    if not isinstance(raw, bytes) or not 1 <= len(raw) <= 512:
        raise ValueError('invalid control size')
    try:
        obj = json.loads(raw.decode('utf-8'), object_pairs_hook=unique)
    except RecursionError:
        raise ValueError('invalid service nesting') from None
    if not isinstance(obj, dict):
        raise ValueError('invalid service object')
    return obj


def _address(value):
    if not isinstance(value, str) or str(ipaddress.IPv4Address(value)) != value:
        raise ValueError('invalid control address')
    return value


class _OtherReceiver(ValueError):
    """Well-formed control addressed to a different OneHop component."""


class _MainCtrlReceiver(_OtherReceiver):
    """The validated envelope is addressed to the wireless control component."""


@dataclass(frozen=True, repr=False)
class Control:
    """Transport envelope. Protected values are opaque to the CoAP layer."""
    receiver: str
    payload: str
    iv: str | None = None

    def __post_init__(self):
        _text(self.receiver, 64)
        fields = (self.payload,) if self.iv is None else (self.payload, self.iv)
        for value in fields:
            if not isinstance(value, str) or not value.strip() or '\0' in value or len(value.encode()) > 512:
                raise ValueError('invalid DMsg field')
        if self.receiver == 'MainCtrl':
            raise _MainCtrlReceiver('not a DMsg receiver')
        if self.receiver not in (CLIENT, SERVER):
            raise _OtherReceiver('not a DMsg receiver')

    def encode(self):
        obj = {'rev': self.receiver, 'payload': self.payload}
        if self.iv is not None:
            obj['iv'] = self.iv
        data = _json(obj).encode()
        if len(data) > 512:
            raise ValueError('oversize DMsg control')
        return data

    @classmethod
    def decode(cls, raw):
        obj = _object(raw)
        if set(obj) == {'rev', 'payload'}:
            return cls(obj['rev'], obj['payload'])
        if set(obj) == {'rev', 'payload', 'iv'} and obj['iv'] is not None:
            return cls(obj['rev'], obj['payload'], obj['iv'])
        raise ValueError('invalid DMsg envelope')

    def post(self, local_device_id, remote, token=b''):
        """One CON POST for the caller's existing control session."""
        if not isinstance(token, bytes) or len(token) > 8:
            raise ValueError('invalid CoAP token')
        host = _address(remote).encode()
        header = bytes([0x40 + len(token), 2]) + secrets.token_bytes(2) + token
        opt = bytes([0x30 + len(host)]) if len(host) < 13 else bytes([0x3d, len(host) - 13])
        return header + opt + host + b'\x8bservice_msg\xff' + encode_frame(SHARE, local_device_id, self.encode())


def _port(value):
    # HBN OnehopMainCtrlManager.GetServerPort allocates 128 DMsg server slots.
    if type(value) is not int or not 63300 <= value < 63428:
        raise ValueError('invalid negotiated DMsg port')
    return value


def start_server(destination):
    """Inner command, to be carried by the authenticated session provider only."""
    return _json({'cmd': 'StartServer', 'dmsgVersion': 1, 'dstIp': _address(destination)}).encode()


def server_ready(port):
    return _json({'cmd': 'StartServerOK', 'port': _port(port)}).encode()


def parse_command(receiver, payload, destination):
    obj = _object(payload)
    if receiver == SERVER and obj.get('cmd') == 'StartServer':
        if (set(obj) == {'cmd', 'dmsgVersion', 'dstIp'} and type(obj['dmsgVersion']) is int
                and obj['dmsgVersion'] == 1 and obj['dstIp'] == _address(destination)):
            return None
    if receiver == CLIENT and obj.get('cmd') == 'StartServerOK' and set(obj) == {'cmd', 'port'}:
        return _port(obj['port'])
    raise ValueError('unexpected DMsg command')


class Negotiation:
    """One exchange on a single, already authenticated OneHop session.

    Only the provider can supply verified command bytes and start DMsg.
    A discovery packet, transport receipt, or raw Control is never a session.
    The provider owns the listener and must close it on failure or timeout.
    """
    def __init__(self, session):
        if session.authenticated is not True:
            raise PermissionError('OneHop session required')
        self._session = session
        self._local = _address(session.local)
        self._remote = _address(session.remote)
        self._started = time.monotonic()
        self._state = 'new'

    def _take(self, state):
        previous, self._state = self._state, 'closed'
        if previous != state:
            raise ValueError('unexpected DMsg transition')
        return self._validate()

    def _validate(self):
        session = self._session
        if (session.authenticated is not True or session.local != self._local
                or session.remote != self._remote):
            raise PermissionError('OneHop session changed')
        if not 0 <= time.monotonic() - self._started < 15:
            raise TimeoutError('DMsg negotiation expired')
        return session

    def request(self):
        session = self._take('new')
        session.send_control(SERVER, start_server(self._remote))
        self._state = 'waiting'

    def connect(self):
        session = self._take('waiting')
        payload = session.receive_control(CLIENT)
        port = parse_command(CLIENT, payload, self._local)
        self._validate()
        return session.connect_dmsg(self._remote, port)

    def accept(self):
        session = self._take('new')
        payload = session.receive_control(SERVER)
        parse_command(SERVER, payload, self._local)
        self._validate()
        # A positive result must come from the listener, not the request.
        port = session.start_listening(self._local)
        self._validate()
        session.send_control(CLIENT, server_ready(port))


def route_id(host, identity):
    # Ephemeral lookup only. A discovery ID does not authenticate a peer.
    return 'huawei:' + hashlib.sha256((host + '\0' + identity).encode()).hexdigest()


@dataclass(repr=False)
class _Delivery:
    fingerprint: bytes
    retry: int = 0

    def repeat_receipt(self, fingerprint, first, now):
        if fingerprint != self.fingerprint:
            return False
        # t2stack coap_client.c sets a 1–1.2 s initial timeout and two
        # retries. CoAP doubles the interval. Allow one ACK per window,
        # always measured from the original delivery, even if retry 1 was lost.
        for attempt, (low, high) in enumerate(((1, 1.2), (3, 3.6)), 1):
            if self.retry < attempt and first + low <= now <= first + high:
                self.retry = attempt
                return True
        return False


class Receiver:
    """Only a short-lived matching Share announcement permits a transport receipt."""
    def __init__(self, lifetime):
        self.lifetime = lifetime
        self._received = {}
        self.clear()

    def clear(self):
        self._routes = {}
        self._retire_receipts()

    def _retire_receipts(self):
        # A refresh replaces the timestamp tuple, but keeps the route live.
        # Once it disappears, keep only MID suppression until the original
        # deadline, even if a picker reopens on the very same clock tick.
        for key, (delivery, first) in self._received.items():
            if delivery is not None and key[0] not in self._routes:
                self._received[key] = (None, first)

    def _expire(self, now):
        for cache in (self._routes, self._received):
            for key, (_, seen) in list(cache.items()):
                if not 0 <= now - seen < self.lifetime:
                    del cache[key]
        # Check before observe() can recreate a closed or expired route.
        self._retire_receipts()

    def observe(self, host, route, now):
        self._expire(now)
        old = self._routes.get(host)
        if old is not None and old[0] != route:
            # Two different identities on one address: quarantine until expiry.
            self._routes[host] = (None, old[1])
        elif old is not None or len(self._routes) < 64:
            self._routes[host] = (route, now)

    def receive(self, host, local, header, frame, now):
        """Return a fixed diagnostic and optional CoAP receipt, never a TCP endpoint."""
        if (not isinstance(header, bytes) or not 4 <= len(header) <= 12
                or header[:2] != bytes([0x40 + len(header) - 4, 2])):
            return 'huawei_onehop_invalid', None
        try:
            endpoint = _address(local).encode()
            module, identity, message = decode_frame(frame)
            if module != SHARE:
                return 'huawei_onehop_other', None
            control = Control.decode(message)
            if control.iv is None:
                parse_command(control.receiver, control.payload.encode(), local)
        except _MainCtrlReceiver:
            # This only identifies the outer component, not a connection.
            self._expire(now)
            observation = self._routes.get(host)
            if observation is None:
                return 'huawei_onehop_mainctrl_no_route', None
            if observation[0] is None:
                return 'huawei_onehop_mainctrl_conflict', None
            if observation[0] != route_id(host, identity):
                return 'huawei_onehop_mainctrl_id_mismatch', None
            return 'huawei_onehop_mainctrl', None
        except _OtherReceiver:
            return 'huawei_onehop_other', None
        except ValueError:
            return 'huawei_onehop_invalid', None
        self._expire(now)
        observation = self._routes.get(host)
        if observation is None or observation[0] != route_id(host, identity):
            return 'huawei_onehop_unmatched', None
        key = host, header[2:4]
        # nStackX reports 2.01 on delivery to the module. This response must
        # not be confused with the separately authenticated StartServerOK.
        receipt = bytes([0x60 + len(header) - 4, 0x41]) + header[2:]
        # Bind the MID to the local endpoint, token and exact service frame
        # without retaining the message body or delivering it a second time.
        fingerprint = hashlib.sha256(endpoint + b'\0' + header + frame).digest()
        if key in self._received:
            delivery, first = self._received[key]
            repeat = delivery is not None and delivery.repeat_receipt(fingerprint, first, now)
            return 'huawei_onehop_repeated', receipt if repeat else None
        if len(self._received) >= 64:
            return 'huawei_onehop_limited', None
        self._received[key] = (_Delivery(fingerprint), now)
        if control.iv is not None:
            return 'huawei_onehop_protected', receipt
        return ('huawei_onehop_start' if control.receiver == SERVER else 'huawei_onehop_reply'), receipt
