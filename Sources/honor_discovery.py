# SPDX-License-Identifier: GPL-3.0-only
"""HONOR discovery framing on the selected LAN.

The caller selects UDP/5700 and excludes this Mac's own packets. A match says
only that the datagram has the expected framing. No network I/O or trust here.
See scripts/research/honor-lan.md and scripts/research/honor-apple-lan.md.
"""

import binascii
import secrets


HONOR_DISCOVERY_PORT = 5700
HONOR_DISCOVERY_GROUP = '238.238.238.240'

# The SDK emits one Uri-Path (delta 11, length 13 + 1) and a payload marker.
# Match at the option boundary, never inside the token, another option or data.
_OPTIONS = b'\xbd\x01share_discover\xff'
_MAX_ADV_BYTES = 1024


def mac_advertisement(*, wlan=1):
    """Anonymous per-search Mac identity, without an account or hardware ID.

    The PC record is tag first. Its size covers a four-byte header and TLVs
    but excludes the UTF-8 name. See virtual-union/codec/HonorLan.java.
    """
    if type(wlan) is not int or wlan not in (0, 1):
        raise ValueError('Expected station mode')
    ephemeral_id = b'\x02' + secrets.token_bytes(5)
    fields = (b'\x57\x00\x00\x01\x70\x01\x02\x71\x01' + bytes([wlan]) + b'\x72\x05Apple'
              b'\x73\x06' + ephemeral_id)
    return bytes((0x7f, len(fields))) + fields + b'anDrop'


def discovery_request(advertisement):
    """Return a NON GET and its fresh eight-byte correlation token."""
    token = secrets.token_bytes(8)
    header = b'\x58\x01' + secrets.token_bytes(2) + token
    return header + _OPTIONS + advertisement.hex().upper().encode('ascii'), token


def discovery_response(token, *, wlan=1):
    """One NON 2.05 with the GET's token and a separate message ID.

    HonorConnect's response body includes the trailing NUL, unlike its GET.
    Keep the payload independent of the requester and all local settings.
    """
    if not isinstance(token, bytes) or len(token) > 8:
        raise ValueError('Invalid discovery token')
    header = bytes([0x50 + len(token), 0x45]) + secrets.token_bytes(2) + token
    return header + b'\xff' + mac_advertisement(wlan=wlan).hex().upper().encode('ascii') + b'\0'


def _valid_lan_fields(data, offset):
    """Walk only the tag and length of each field. Values stay opaque."""
    while offset < len(data):
        if offset + 2 > len(data) or data[offset] >> 4 != 7:
            return False
        length = data[offset + 1]
        if not length:
            return False
        offset += 2 + length
    return offset == len(data)


def _valid_phone_adv(data):
    # Phone -> PC uses length-prefixed records. The length includes the tag
    # but excludes the length byte itself. The first record contains flags and
    # business data. PC -> phone uses a different, tag-first encoding.
    if len(data) < 6 or data[1] != 0x0e or data[0] < 5:
        return False
    offset, previous = 1 + data[0], data[1]
    while offset + 2 <= len(data):
        size, tag = data[offset], data[offset + 1]
        end = offset + 1 + size
        # BKQ f0 / FAP e0 can emit a tag-only name record when the BT
        # name is unavailable. Both then append the 0x1e record, which
        # must still pass the ordinary length and order checks below.
        empty_name = size == 1 and tag == 0x0f and data[end + 1:end + 2] == b'\x1e'
        if end > len(data) or (size < 3 and not empty_name):
            return False
        if tag == 0x7f:
            return end == len(data) and _valid_lan_fields(data, offset + 2)
        if tag not in (0x0f, 0x1e) or tag <= previous:
            return False
        offset, previous = end, tag
    return False


def _valid_apple_adv(data):
    """HonorConnect for Mac, tag first. Its length excludes the trailing name."""
    if (len(data) < 6 or data[0] != 0x7f or data[2] != 0x57 or data[3] > 1
            or data[4] > 0x7f or data[5] > 0x7f):
        return False
    end = 2 + data[1]
    if not 1 <= len(data) - end <= 20:
        return False
    # OS, WLAN type and brand are in a fixed order. Match the literal used by
    # AssembleBrandData, not a device name or a substring of a different TLV.
    if (end < 19 or data[6:11] != b'\x70\x01\x02\x71\x01' or data[11] > 5
            or data[12:19] != b'\x72\x05Apple'):
        return False
    offset = 19
    # The optional 0x75 and mandatory 0x73 contents remain opaque.
    for tag in (0x75, 0x73):
        if tag == 0x75 and data[offset] != tag:
            continue
        if offset + 2 > end or data[offset] != tag or not data[offset + 1]:
            return False
        offset += 2 + data[offset + 1]
    if offset != end or b'\0' in data[end:]:
        return False
    try:
        return bool(data[end:].decode('utf-8').strip())
    except UnicodeDecodeError:
        return False


def classify_honor_lan(packet: bytes):
    """Classify a NON GET or NON 2.05 shape. Never correlate tokens or peers."""
    if not isinstance(packet, bytes) or len(packet) < 4:
        return None
    if not 0x50 <= packet[0] <= 0x58 or packet[1] not in (1, 0x45):
        return None
    reply = packet[1] == 0x45
    options_at = 4 + (packet[0] & 0x0f)
    options = b'\xff' if reply else _OPTIONS
    if not packet.startswith(options, options_at):
        return None
    start = options_at + len(options)
    # HonorConnect's EndpointAdapter passes string.size() + 1 for replies.
    end = len(packet) - int(reply and packet.endswith(b'\0'))
    if not 0 < end - start <= 2 * _MAX_ADV_BYTES:
        return None
    try:
        data = binascii.unhexlify(memoryview(packet)[start:end])
    except binascii.Error:
        return None
    if _valid_phone_adv(data):
        return 'response' if reply else 'query'
    if _valid_apple_adv(data):
        return 'apple_response' if reply else 'apple_query'
    return None


def is_honor_discovery_request(packet: bytes) -> bool:
    """Recognize one complete CoAP v1 NON GET with a phone advertisement."""
    return classify_honor_lan(packet) == 'query'


HONOR_UUID = '0000fcf8-0000-1000-8000-00805f9b34fb'


def classify_honor_ble(services, name):
    """Observe only the two FCF8 name layouts exercised by the offline iOS fixtures."""
    if not any(isinstance(u, str) and u.lower() == HONOR_UUID for u in services):
        return None
    if isinstance(name, str) and 7 <= len(name) <= 248:
        try:
            raw = name.encode('utf-8')
            if (raw.startswith((b'\x7f\x04\x17\x01', b'\x7f\x04\x12\x01')) and 6 < len(raw) <= 248
                    and b'\0' not in raw and raw[6:].decode('utf-8').strip()):
                return 'ble_honor_fcf8_name'
        except UnicodeError:
            pass
    return 'ble_honor_fcf8'
