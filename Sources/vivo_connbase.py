# SPDX-License-Identifier: GPL-3.0-only
"""PC Suite LAN control frames. No listener or identity claims.

Device IDs, names, account information and untrusted endpoint hints are
discarded. A successful connection result never creates an upload channel.
"""
import asyncio
from dataclasses import dataclass
import json
import re
import struct
import time

_PREFIX = b'PAY_LOAD_1'
_MAX_JSON = 16384
_PC_SUITE = 'com.vivo.pcsuite.SERVICE'
_SERVICES = {'com.vivo.share.CONNECT_PC': 'share', _PC_SUITE: 'suite'}
_EVENTS = {0: 'request', 1: 'phone_accept', 2: 'phone_reject', 3: 'pc_accept', 4: 'pc_reject'}
# X300 PcSuite 60011 rejectBusyConnect / rejectCloudBusyConnect and
# ConnBase 3111 u2.u0 -> f1. These codes do not apply to CONNECT_PC.
_SUITE_EVENTS = {**_EVENTS, 11: 'phone_busy', 13: 'phone_cloud_busy', 28: 'phone_auth_failed'}
DEFAULT_SHARE_PORT = 8080
SHARE_PORTS = range(DEFAULT_SHARE_PORT, DEFAULT_SHARE_PORT + 5)


class SenderMismatch(ValueError):
    """The opening and the immediately preceding discovery have different IDs."""


class UnexpectedPort(ValueError):
    """Do not follow endpoint hints to arbitrary services on the sender."""


@dataclass(frozen=True)
class ConnectionEvent:
    service: str
    event: str
    has_port_hint: bool


@dataclass(frozen=True, slots=True, repr=False)
class ShareRequest:
    """A single offer on the already selected sender. No address from the JSON."""
    port: int | None

    def __post_init__(self):
        if self.port is not None and (type(self.port) is not int or self.port not in SHARE_PORTS):
            raise UnexpectedPort('Unsupported VivoShare port')


def _reject(*_):
    raise ValueError('Invalid ConnBase frame')


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        _reject()
    return obj


def _json(raw):
    try:
        obj = json.loads(raw, object_pairs_hook=_unique, parse_constant=_reject)
    except (ValueError, RecursionError):
        raise ValueError('Invalid ConnBase JSON') from None
    if not isinstance(obj, dict):
        _reject()
    return obj


def _body_size(header):
    if len(header) != 14 or not header.startswith(_PREFIX):
        _reject()
    size = struct.unpack_from('>I', header, 10)[0]
    if not 0 < size <= _MAX_JSON:
        _reject()
    return size


def parse_connection_frame(frame, *, expected_id, trace=None, expected_port=None):
    """Diagnostic view. Never expose the actual endpoint."""
    event, port = _decode(frame, expected_id, trace)
    if port is not None and expected_port is not None and port != expected_port:
        raise UnexpectedPort('Unsupported VivoShare port')
    return event


def _decode(frame, expected_id, trace=None):
    """Require the sender identity already associated with a pending attempt.

    For these ConnBase frames the field named target_id carries the sender's
    identifier on the wire. Matching it is a correlation check only.
    """
    if not isinstance(frame, bytes) or _body_size(frame[:14]) != len(frame) - 14:
        _reject()
    if not isinstance(expected_id, str) or not 1 <= len(expected_id) <= 128:
        _reject()
    try:
        body = frame[14:].decode('utf-8')
    except UnicodeError:
        raise ValueError('Invalid ConnBase encoding') from None
    try:
        obj = _json(body)
    except ValueError:
        if trace:
            trace('body_json')
        raise
    values = obj.get('bytes')
    service = obj.get('service_id')
    kind = obj.get('type')
    events = _SUITE_EVENTS if service == _PC_SUITE else _EVENTS
    if (not isinstance(service, str) or service not in _SERVICES
            or not isinstance(obj.get('target_id'), str)
            or type(obj.get('id')) is not int or obj['id'] != 87654321
            or not ((type(kind) is int and kind == 1) or kind == '1')
            or not isinstance(values, list) or len(values) != 1
            or type(values[0]) is not int or values[0] not in events):
        if trace:
            trace('body_fields')
        _reject()
    extra = obj.get('extra_info', '')
    if not isinstance(extra, str):
        _reject()
    port = None
    if extra:
        info = _json(extra)
        if 'port' in info:
            port = info['port']
            if isinstance(port, str) and port.isascii() and port.isdecimal() and len(port) <= 5:
                port = int(port)
            if type(port) is not int or not 1 <= port <= 65535:
                if trace:
                    trace('body_port')
                _reject()
    if obj['target_id'] != expected_id:
        raise SenderMismatch('Unmatched ConnBase sender')
    return ConnectionEvent(_SERVICES[service], events[values[0]], port is not None), port


def pc_connection_request(pc_id):
    """Manual PC Suite request only. Never carry file, account or pairing data."""
    return _pc_request(pc_id, '{}')


def pc_transfer_request(pc_id, token):
    """One foreground connection with a fresh pairing value. Never auto-connect."""
    if not isinstance(token, str) or not re.fullmatch('[0-9a-f]{64}', token):
        raise ValueError('Invalid temporary PC Suite token')
    return _pc_request(pc_id, json.dumps(dict(connectType=1, token=token), separators=(',', ':')))


def _pc_request(pc_id, extra):
    if not isinstance(pc_id, str) or not re.fullmatch(r'02[0-9a-f]{10}', pc_id):
        raise ValueError('Invalid temporary picker identifier')
    # PC Suite 7.2.1 wlanBuildSendData uses numeric channel/type. The
    # independent CONNECT_PC response below is in the opposite direction.
    body = json.dumps(dict(bytes=[0], deviceName='anDrop', channel=0, id=87654321,
                           open_Id='', service_id=_PC_SUITE,
                           target_id=pc_id, account='', type=1, extra_info=extra),
                      separators=(',', ':')).encode('ascii')
    return _PREFIX + struct.pack('>I', len(body)) + body


def pc_connection_reply(pc_id, name):
    """Agree to open the selected CONNECT_PC channel, not to save any file."""
    body = json.dumps(dict(bytes=[3], deviceName=name, channel=1, id=87654321,
                           open_Id='', service_id='com.vivo.share.CONNECT_PC',
                           target_id=pc_id, account='', type='1'),
                      ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return _PREFIX + struct.pack('>I', len(body)) + body


def read_opening(sock, *, expected_id, deadline, trace=None):
    """Read a single bounded frame without buffering a second message."""
    def exact(size):
        data = bytearray()
        while len(data) < size:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            sock.settimeout(remaining)
            chunk = sock.recv(size - len(data))
            if not chunk:
                raise EOFError
            data.extend(chunk)
        return bytes(data)

    if trace:
        trace('header')
    header = exact(14)
    try:
        size = _body_size(header)
    except ValueError:
        if trace:
            trace('header_size' if header.startswith(_PREFIX) else 'header_prefix')
        raise
    if trace:
        trace('body')
    body = exact(size)
    if trace:
        trace('parse')
    return parse_connection_frame(header + body, expected_id=expected_id, trace=trace)


async def _read_frame(reader, *, timeout=10):
    """Read exactly one length-prefixed message from a caller-provided stream."""
    async with asyncio.timeout(timeout):
        header = await reader.readexactly(14)
        body = await reader.readexactly(_body_size(header))
    return header + body


async def read_connection_frame(reader, *, expected_id, expected_port=None, timeout=10):
    return parse_connection_frame(await _read_frame(reader, timeout=timeout), expected_id=expected_id,
                                  expected_port=expected_port)


async def read_share_request(reader, *, expected_id):
    """Only follow an explicit VivoShare listener choice in a matching PC request."""
    event, port = _decode(await _read_frame(reader), expected_id)
    if event.service != 'share' or event.event != 'request':
        _reject()
    return ShareRequest(port)
