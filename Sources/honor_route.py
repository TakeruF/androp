# SPDX-License-Identifier: GPL-3.0-only
"""Offline HnNearby CCMP and channel 5 codecs. No radio or socket operations.

Version lists are module 0 fields. Channel 5 requests are module 4 payloads
inside an already authenticated channel. Never wrap them in a clear BLE frame.
See scripts/research/honor-route.md for the evidence and the unsupported cases.
"""

from dataclasses import dataclass
from enum import IntEnum
from ipaddress import IPv4Address, IPv4Network

from honor_ble import decode_fields, decode_number, encode_field, encode_number


SUPPORTED = bytes((1, 2, 3, 4, 6))
_CHANNEL = encode_number(5)
_MEDIA = encode_number(101)


def _single(data, expected):
    fields = decode_fields(data, limit=1)
    if len(fields) != 1 or fields[0][0] != expected:
        raise ValueError('unexpected HONOR field')
    return fields[0][1]


def version_request():
    """Tag 11 after the version-4 opening reply. No key agreement here."""
    return encode_field(11, SUPPORTED)


def select_version(data, *, reply):
    """Return the common CCMP version and any tag 12 response, for comparison.

    The receiver advertises its full list even when the intersection is legacy
    only. The initiator in this path stops before authentication below 4.
    """
    values = _single(data, 12 if reply else 11)
    if not values or len(values) > 256:
        raise ValueError('invalid CCMP version list')
    selected = max(set(values).intersection(SUPPORTED), default=None)
    if reply and (selected is None or selected < 4):
        raise ValueError('no supported modern CCMP version')
    return selected, b'' if reply or selected is None else encode_field(12, SUPPORTED)


def _network(address, mask):
    if not isinstance(address, str) or not isinstance(mask, str):
        raise ValueError('IPv4 strings required')
    try:
        ip = IPv4Address(address)
        network = IPv4Network((ip, mask), strict=False)
        if not ip.is_unspecified and network.prefixlen and str(network.netmask) == mask:
            return network.network_address
    except ValueError:
        pass
    raise ValueError('invalid IPv4 address or netmask')


def same_subnet(a, mask_a, b, mask_b):
    """gb3.D2 compares the two masked addresses, even for unequal masks."""
    try:
        return _network(a, mask_a) == _network(b, mask_b)
    except ValueError:
        return False


@dataclass(frozen=True, repr=False)
class Endpoint:
    address: str
    mask: str
    port: int

    def __post_init__(self):
        _network(self.address, self.mask)
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError('invalid channel 5 port')

    def field(self, tag):
        return encode_field(tag, f'{self.address}#{self.mask}#{self.port}'.encode('ascii'))

    @classmethod
    def parse(cls, payload):
        try:
            ip, mask, port = payload.decode('ascii').split('#')
            if port.isdigit() and len(port) <= 5 and not port.startswith('0'):
                return cls(ip, mask, int(port))
        except ValueError:
            pass
        raise ValueError('invalid channel 5 endpoint')


@dataclass(frozen=True, repr=False)
class Offer:
    """Resource negotiation request after CCMP 4/6. No network credentials."""
    wifi: Endpoint | None = None
    ap: Endpoint | None = None
    heif: bool = False

    def __post_init__(self):
        if type(self.heif) is not bool or any(
                x is not None and not isinstance(x, Endpoint) for x in (self.wifi, self.ap)):
            raise ValueError('invalid channel 5 offer')
        if self.wifi and self.ap and self.wifi.port != self.ap.port:
            raise ValueError('different channel 5 listener ports')

    def encode(self):
        info = b''.join(ep.field(tag) for tag, ep in ((8, self.wifi), (9, self.ap)) if ep)
        common = _MEDIA + encode_number(101100 if self.heif else 101101)
        return encode_field(1, common + _CHANNEL + encode_field(5, info))

    @classmethod
    def decode(cls, payload):
        if len(payload) > 128:
            raise ValueError('oversized channel 5 request')
        body = _single(payload, 1)
        common, pos = decode_number(body)
        media, pos = decode_number(body, pos)
        channel, pos = decode_number(body, pos)
        if common != 101 or media not in (101100, 101101) or channel != 5:
            raise ValueError('unsupported resource negotiation')
        entries = decode_fields(_single(body[pos:], 5), limit=2)
        if tuple(tag for tag, _ in entries) not in ((), (8,), (9,), (8, 9)):
            raise ValueError('unexpected channel 5 candidates')
        endpoints = {tag: Endpoint.parse(raw) for tag, raw in entries}
        return cls(endpoints.get(8), endpoints.get(9), media == 101100)

    def candidates(self, *, wifi=None, ap=None):
        """Yield (peer endpoint, local interface) in OEM order, never connect.

        Local arguments are (IPv4 address, netmask) pairs. A subnet match is
        neither an authenticated address nor a successful socket connection.
        """
        for peer in (self.wifi, self.ap):
            if peer:
                for local in (wifi, ap):
                    if local and same_subnet(peer.address, peer.mask, *local):
                        yield peer, local[0]
                        break


class Route(IntEnum):
    BUSY = 2
    WLAN = 12
    AP_STA = 13
    REFUSED = 15
    TIMEOUT = 16
    REJECTED = 255


def route_after_attempts(offer, *, wifi=None, ap=None, connected):
    """Replay gb3.k2 with synthetic socket outcomes in the attempted order."""
    results = iter(connected)
    for _ in offer.candidates(wifi=wifi, ap=ap):
        outcome = next(results, None)
        if type(outcome) is not bool:
            raise ValueError('missing TCP outcome')
        if outcome:
            status = Route.WLAN
            break
    else:
        status = Route.AP_STA
    if any(True for _ in results):
        raise ValueError('unexpected extra TCP outcome')
    return status


def inspect_response(payload, offer):
    """Read a route observation, never authorize a link or change Wi-Fi.

    Channel 5 failures carry a direct code. Successful negotiation wraps the
    route in tag 5. Check any echoed endpoints against our original request.
    AP credentials are unsupported. No opaque data is returned or logged.
    """
    if len(payload) > 1024:
        raise ValueError('oversized route response')
    body = _single(payload, 2)
    channel, pos = decode_number(body)
    tag, pos = decode_number(body, pos)
    if channel != 5:
        raise ValueError('wrong data channel')
    if tag != 5:
        if pos == len(body) and tag in (2, 15, 16, 255):
            return Route(tag)
        raise ValueError('unknown negotiation status')
    size, pos = decode_number(body, pos)
    value, echo = body[pos:pos + size], body[pos + size:]
    if size != len(value):
        raise ValueError('truncated route')
    if echo:
        # vt.a moves the negotiated media option from the front to the end.
        request = _single(offer.encode(), 1)
        _, offset = decode_number(request, len(_MEDIA))
        if echo not in (request[offset:] + _MEDIA + encode_number(101100 if support else 101101)
                        for support in (False, offer.heif)):
            raise ValueError('unrelated route response')
    code, pos = decode_number(value)
    if code == 13:
        # Separate AP setup would require explicit permission. Do not inspect
        # or forward optional hotspot details here.
        return Route.AP_STA
    if code == 12 and (offer.wifi or offer.ap):
        _, end = decode_number(value, pos)  # confirmation time
        if end == len(value):
            return Route.WLAN
    raise ValueError('unsupported route')
