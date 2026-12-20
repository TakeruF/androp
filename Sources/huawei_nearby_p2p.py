# SPDX-License-Identifier: GPL-3.0-only
"""HwNearby 11.1.0.009 P2P commands on an already authenticated control channel.

One instance per authenticated peer/session. The caller verifies the outer
framing, authentication, module and session on every message. Inputs/outputs
here are complete command TLVs. Only fresh phone-owned 2.4 GHz groups are
supported. No network I/O, Wi-Fi changes, credential persistence or logging.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from io import BytesIO
import re

import huawei_dtcp


RESOURCE_MODULE = 4
CONTROL_MODULE = 0x21
_P2P = 3
_DEFAULT_MHZ = 2437
_CHANNELS = range(2412, 2473, 5)
_MAX_COMMAND = 512


class NearbyP2PError(ValueError):
    """A fixed reason, never the peer's message or connection data."""


@dataclass(frozen=True, repr=False)
class GroupInfo:
    """Sensitive, session-local connection parameters. Never serialize to diagnostics."""

    __slots__ = ('ssid', 'passphrase', 'owner_mac', 'client_ip', 'owner_ip', 'port', 'frequency_mhz')
    ssid: str
    passphrase: str
    owner_mac: str
    client_ip: str
    owner_ip: str
    port: int
    frequency_mhz: int


def _require(ok: bool, reason: str) -> None:
    if not ok:
        raise NearbyP2PError(reason)


# ChannelCreateManagerProtocol.addEA / packageTLV. Bit 7 marks the LAST byte.
def _ea(value: int) -> bytes:
    _require(0 <= value <= 0x200000, 'invalid_ea')
    out = bytearray()
    while value >= 128:
        out.append(value & 127)
        value >>= 7
    out.append(value | 128)
    return bytes(out)


def _tlv(tag: int, data: bytes) -> bytes:
    return _ea(tag) + _ea(len(data)) + data


class _Reader:
    def __init__(self, data: bytes):
        _require(type(data) is bytes and len(data) <= _MAX_COMMAND, 'invalid_command')
        self.rest = data

    def take(self, length: int) -> bytes:
        _require(len(self.rest) >= length, 'truncated')
        value, self.rest = self.rest[:length], self.rest[length:]
        return value

    def ea(self) -> int:
        value = 0
        for shift in range(0, 28, 7):
            part = self.take(1)[0]
            value |= (part & 127) << shift
            if part & 128:
                _require(value <= 0x200000 and (shift == 0 or part != 128), 'invalid_ea')
                return value
        raise NearbyP2PError('invalid_ea')

    def tlv(self, tag: int) -> bytes:
        _require(self.ea() == tag, 'unexpected_tag')
        return self.take(self.ea())

    def finish(self) -> None:
        _require(not self.rest, 'trailing_data')


def _command(data: bytes, tag: int) -> bytes:
    reader = _Reader(data)
    body = reader.tlv(tag)
    reader.finish()
    return body


# P2pAbility.pl: GO, GC, 2.4, 5 GHz, RSDB, AP frequency, current role,
# group frequency and SSID checksum. No existing group or preferred AP.
_GC_ABILITY = b''.join(_ea(tag) + _ea(value) for tag, value in (
    (1, 0), (2, 1), (3, 1), (4, 0), (6, 0), (7, 0), (9, 0), (11, 0), (10, 0),
))
_GC_REQUEST = _ea(_P2P) + _tlv(_P2P, _GC_ABILITY)
_NO_CONVERSION = _ea(101) + _ea(0x18aed)


def _check_ability(data: bytes) -> None:
    reader = _Reader(data)
    fields = {}
    while reader.rest:
        tag = reader.ea()
        _require(1 <= tag <= 11 and tag not in fields, 'invalid_ability')
        value = reader.ea()
        if tag in (1, 2, 3, 4, 6):
            _require(value in (0, 1), 'invalid_ability')
        elif tag in (5, 8):  # Non-DFS and DFS channel bitmaps, seven bits per octet.
            _require(0 < value < (512 if tag == 5 else 16), 'invalid_channel_mask')
        elif tag == 7:
            _require(value in (0, 2484) or value in _CHANNELS or 5180 <= value <= 5825,
                     'invalid_ap_frequency')
        else:
            _require(value == 0, 'existing_group')
        fields[tag] = value
    _require({1, 2, 3, 4, 6, 7, 9, 10, 11} <= fields.keys(), 'missing_ability')
    _require(fields[1] == fields[3] == 1, 'peer_cannot_own_group')


def _selection(frequency: int) -> bytes:
    # DataChannelNegotiation: channel, success, selected channel TLV.
    # Role is an ordinary byte. 2 directs the requester/result recipient to
    # create the group. The result omits the optional wide-band capability.
    return _ea(_P2P) + _ea(1) + _tlv(_P2P, b'\x02' + _ea(frequency))


def _mac(value: str) -> str:
    _require(type(value) is str
             and re.fullmatch(r'(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}', value) is not None
             and int(value[:2], 16) & 1 == 0
             and value not in ('00:00:00:00:00:00', '02:00:00:00:00:00'), 'invalid_mac')
    return value.lower()


def _owner_ip(client: str) -> str:
    # GcCfgInfo.pc / dG derive the GO address from the assigned client IP.
    _require(re.fullmatch(r'(?:[0-9]{1,3}\.){3}[0-9]{1,3}', client) is not None, 'invalid_client_ip')
    parts = client.split('.')
    _require(all(str(int(p)) == p and int(p) <= 255 for p in parts), 'invalid_client_ip')
    a, b, _, d = map(int, parts)
    private = a == 10 or (a == 172 and 16 <= b <= 31) or (a == 192 and b == 168)
    _require(private and 2 <= d <= 254, 'invalid_client_ip')
    return client.rsplit('.', 1)[0] + '.1'


def _group(data: bytes, frequency: int, station: str) -> GroupInfo:
    # GcCfgInfo.dF splits at the LAST version marker and FIRST address
    # delimiter. A literal "##" in an SSID or passphrase is ordinary data.
    text = data.decode('utf-8', errors='replace')
    _require('\ufffd' not in text, 'invalid_group_encoding')
    head, sep, port = text.rpartition('##version:3##')
    _require(bool(sep) and re.fullmatch(r'[1-9][0-9]{3,4}', port) is not None
             and 1024 <= int(port) <= 65535, 'invalid_group_endpoint')
    client, sep, config = head.partition('##')
    parts = config.split('\n')
    _require(bool(sep) and len(parts) == 4, 'invalid_group_shape')
    name, owner, password, mhz = parts
    _require(mhz == str(frequency), 'frequency_mismatch')
    owner = _mac(owner)
    _require(owner != station, 'invalid_owner')
    # P2pChannelStateMachine doubles each backslash in the SSID only.
    ssid = name.replace('\\\\', '\\')
    _require(ssid.replace('\\', '\\\\') == name and ssid.startswith('DIRECT-')
             and len(ssid) >= 9 and len(ssid.encode()) <= 32 and ssid.isprintable(),
             'invalid_ssid')
    _require(re.fullmatch(r'[ -~]{8,63}', password) is not None, 'invalid_passphrase')
    return GroupInfo(ssid, password, owner, client, _owner_ip(client), int(port), frequency)


class NearbyP2P:
    """One-shot group client negotiation. Discard after success or any error."""

    def __init__(self, *, authenticated: bool):
        _require(authenticated is True, 'authentication_required')
        self._state = 'idle'
        self._echo = b''
        self._frequency = 0
        self._station = ''

    def _consume(self, expected: str) -> None:
        current, self._state = self._state, 'closed'
        _require(current == expected, 'unexpected_state')

    def request(self, *, common_media: bool = False) -> bytes:
        """Start module 4. Enable common_media only for a negotiated version > 2."""
        self._consume('idle')
        _require(type(common_media) is bool, 'invalid_media_option')
        prefix = _NO_CONVERSION if common_media else b''
        self._echo = _GC_REQUEST + prefix
        self._state = 'response'
        return _tlv(1, prefix + _GC_REQUEST)

    def handle_response(self, payload: bytes) -> bytes:
        """Consume module 4 response, return module 4 negotiation result."""
        self._consume('response')
        response = _Reader(_command(payload, 2))
        _require(response.ea() == _P2P and response.ea() == 1, 'negotiation_rejected')
        selection = _Reader(response.tlv(_P2P))
        _require(selection.take(1) == b'\x01', 'unsupported_role')
        frequency = selection.ea()
        _require(frequency in _CHANNELS, 'unsupported_frequency')
        if selection.rest:
            _require(selection.ea() == 3 and selection.ea() in (0, 1), 'invalid_bandwidth')
        selection.finish()
        # ResourceManager may append the normalized request. A partial or
        # foreign echo is never considered a match.
        _require(response.rest in (b'', self._echo), 'unexpected_echo')
        self._frequency = frequency
        self._state = 'mac'
        return _tlv(7, _selection(frequency))

    def handle_request(self, payload: bytes) -> bytes:
        """Answer a phone-initiated module 4 request as a group client."""
        self._consume('idle')
        request = _Reader(_command(payload, 1))
        suffix = b''
        if request.rest.startswith(_ea(101)):
            request.ea()
            _require(request.ea() in (0x18aec, 0x18aed), 'invalid_media_option')
            suffix = _NO_CONVERSION
        echo = request.rest + suffix
        _require(request.ea() == _P2P, 'unsupported_channel')
        _check_ability(request.tlv(_P2P))
        request.finish()
        self._frequency = _DEFAULT_MHZ
        self._state = 'mac'
        # P2pAbility includes the optional bandwidth flag on the non-HiCar path.
        role = b'\x02' + _ea(_DEFAULT_MHZ) + _ea(3) + _ea(0)
        return _tlv(2, _ea(_P2P) + _ea(1) + _tlv(_P2P, role) + echo)

    def handle_control(self, payload: bytes, *, station_mac: str) -> bytes | GroupInfo:
        """Process module 0x21 GET_GC_MAC_REQ then SEND_GC_INFO, in order."""
        if self._state == 'mac':
            self._consume('mac')
            _require(_command(payload, 1) == b'', 'invalid_mac_request')
            self._station = _mac(station_mac)
            self._state = 'group'
            return _tlv(2, self._station.encode('ascii'))
        self._consume('group')
        station, self._station = self._station, ''
        _require(_mac(station_mac) == station, 'station_changed')
        return _group(_command(payload, 3), self._frequency, station)


@dataclass(frozen=True, repr=False, eq=False)
class TCPBinding:
    """One local snapshot per authenticated TCP control connection.

    Retain this exact object for the life of that channel. The caller supplies
    socket endpoints from the OS, never from a module 4 command or advertisement.
    """

    __slots__ = ('local_ip', 'local_port', 'peer_ip', 'peer_port')
    local_ip: str
    local_port: int
    peer_ip: str
    peer_port: int


@dataclass(frozen=True, repr=False)
class SocketTarget:
    """The permitted endpoints for the next DTCP socket, subject to verification."""

    __slots__ = ('tag', 'local_ip', 'peer_ip', 'peer_port')
    tag: str
    local_ip: str
    peer_ip: str
    peer_port: int


def _socket_offer(tag: str) -> bytes:
    # SocketChannelProtocol for Share: P2P, business ID 1, UTF-8 tag, TCP.
    label = tag.encode('ascii')
    return _ea(_P2P) + _ea(1) + _ea(len(label)) + label + _ea(1)


def _dynamic_port(port: int) -> bool:
    # Local policy for ephemeral TCP sockets. HMTP is negotiated separately.
    return (type(port) is int and 32768 <= port <= 65535
            and port != huawei_dtcp.DEFAULT_HMTP_PORT)


class NearbyDTCPSockets:
    """Module 4 socket requests after a *new* CCMP handshake on group.port.

    The group client can send or receive. Each transfer has its own existing
    huawei_dtcp Sender/Receiver. Exchange version and session ID on the verified
    Cmd socket via that session before opening Data. No new host is accepted.
    Callers enforce deadlines and route only authenticated module 4 payloads.
    """

    def __init__(self, group: GroupInfo, *, authenticated: bool, channel: TCPBinding,
                 session: huawei_dtcp.Sender | huawei_dtcp.Receiver):
        _require(authenticated is True, 'authentication_required')
        _require(type(group) is GroupInfo and type(channel) is TCPBinding
                 and type(group.client_ip) is str and type(group.owner_ip) is str
                 and _owner_ip(group.client_ip) == group.owner_ip
                 and (channel.local_ip, channel.peer_ip) == (group.client_ip, group.owner_ip)
                 and type(group.port) is int and 1024 <= group.port <= 65535
                 and type(channel.peer_port) is int and channel.peer_port == group.port
                 and _dynamic_port(channel.local_port), 'wrong_control_endpoint')
        _require(type(session) in (huawei_dtcp.Sender, huawei_dtcp.Receiver)
                 and session.state == 'new', 'invalid_dtcp_session')
        self._session = session
        self._sender = type(session) is huawei_dtcp.Sender
        self._channel = channel
        self._tag = 'DTCP:Cmd'
        self._phase = 'offer'
        self._port = 0
        self._local_ports = {channel.local_port}
        self._peer_ports = {channel.peer_port}

    @contextmanager
    def _step(self, channel, phase, *, sender=None):
        try:
            _require(channel is self._channel, 'wrong_channel')
            _require(self._phase == phase and (sender is None or sender is self._sender),
                     'unexpected_socket_state')
            required = 'new' if self._tag == 'DTCP:Cmd' else 'binding'
            _require(self._session.state == required, 'unexpected_dtcp_state')
            self._phase = 'closed'
            yield
        except (NearbyP2PError, huawei_dtcp.DTCPError):
            self._phase = 'closed'
            self._session.abort()
            raise

    def request(self, channel: TCPBinding) -> bytes:
        """File sender requests a new TCP socket on the receiver."""
        with self._step(channel, 'offer', sender=True):
            self._phase = 'response'
            return _tlv(3, _socket_offer(self._tag))

    def handle_response(self, channel: TCPBinding, payload: bytes) -> SocketTarget:
        """File sender checks acceptance and the exact request before connecting."""
        with self._step(channel, 'response', sender=True):
            reply = _Reader(_command(payload, 4))
            _require(reply.ea() == 0, 'socket_declined')
            port = reply.ea()
            _require(_dynamic_port(port) and port not in self._peer_ports, 'invalid_peer_port')
            _require(reply.rest == _socket_offer(self._tag), 'socket_offer_mismatch')
            self._port = port
            self._phase = 'connecting'
            return SocketTarget(self._tag, channel.local_ip, channel.peer_ip, port)

    def handle_request(self, channel: TCPBinding, payload: bytes, *,
                       listen_ip: str, listen_port: int) -> bytes:
        """File receiver announces an already bound listener on the P2P interface."""
        with self._step(channel, 'offer', sender=False):
            offer = _command(payload, 3)
            _require(offer == _socket_offer(self._tag), 'socket_offer_mismatch')
            _require(listen_ip == channel.local_ip and _dynamic_port(listen_port)
                     and listen_port not in self._local_ports, 'invalid_listener')
            self._port = listen_port
            self._phase = 'connecting'
            return _tlv(4, _ea(0) + _ea(listen_port) + offer)

    def confirm_connection(self, channel: TCPBinding, *, local_ip: str, local_port: int,
                           peer_ip: str, peer_port: int) -> str:
        """Verify the actual socket on either side before using its streams."""
        with self._step(channel, 'connecting'):
            _require(local_ip == channel.local_ip and peer_ip == channel.peer_ip
                     and _dynamic_port(local_port) and _dynamic_port(peer_port)
                     and local_port not in self._local_ports and peer_port not in self._peer_ports
                     and (peer_port if self._sender else local_port) == self._port,
                     'wrong_socket_endpoint')
            self._local_ports.add(local_port)
            self._peer_ports.add(peer_port)
            tag = self._tag
            self._tag = 'DTCP:Data'
            self._phase = 'offer' if tag == 'DTCP:Cmd' else 'binding'
            return tag

    def bind_data(self, channel: TCPBinding, payload: bytes = b'') -> bytes:
        """Sender supplies no input. Receiver supplies exactly the writeUTF ID.

        Return the existing DTCP session's first Data write. The caller continues
        that session with send_preview or receive_preview after this succeeds.
        """
        with self._step(channel, 'binding'):
            _require(type(payload) is bytes, 'invalid_data_binding')
            if self._sender:
                _require(not payload, 'invalid_data_binding')
                return self._session.bind_data()
            _require(3 <= len(payload) <= 13 and int.from_bytes(payload[:2], 'big') == len(payload) - 2
                     and re.fullmatch(rb'-?[0-9]{1,10}', payload[2:]) is not None,
                     'invalid_data_binding')
            return self._session.bind_data(BytesIO(payload))
