# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors

"""Xiaomi mDNS service questions and passive LAN/Bluetooth classification."""

import base64
import hashlib
import re
import secrets
import struct
import sys
import unicodedata
from dataclasses import dataclass, field, replace
from ipaddress import ip_address
from uuid import UUID

MDNS_IPV4 = "224.0.0.251"
MDNS_IPV6 = "ff02::fb"
MDNS_PORT = 5353

_SERVICE = (b"_lyra-mdns", b"_udp", b"local")
_MI_CONNECT = (b"_mi-connect", b"_udp", b"local")
_SERVICE_LABELS = frozenset(_SERVICE + _MI_CONNECT)
_CNAME, _PTR, _TXT, _SRV, _ANY = 5, 12, 16, 33, 255
_TXT_HEADERS = tuple(struct.pack("!HH", _TXT, rrclass) for rrclass in (1, 0x8001))
_GOODBYE_HEADERS = tuple(header + bytes(4) for header in _TXT_HEADERS)
# One DNS-SD question per service. Ask for multicast replies (IN, QU clear),
# with no known answers, host records or identifying data.
LYRA_PTR_QUERIES = tuple(
    struct.pack("!6H", 0, 0, 1, 0, 0, 0)
    + b"".join(bytes([len(label)]) + label for label in owner)
    + struct.pack("!BHH", 0, _PTR, 1)
    for owner in (_SERVICE, _MI_CONNECT)
)
_LYRA_KEYS = (b"AppData=", b"MediumType=", b"CH=", b"TS=")
# Mac SDK 4.0.0 (524), MdnsUtils::ToDeviceInfo at 0x4c8740 calls atoi.
# Accept decimal zero padding only. Never accept a sign, whitespace, a
# numeric prefix of another value, or data after a terminating NUL.
# K90 can advertise 256 on primary Wi-Fi. Keep the actual medium with the
# endpoint. See scripts/research/xiaomi-lyra-route/wlan-variants.md.
_WLAN_MEDIUM = re.compile(rb'0*(128|256)\x00?')
_LYRA_MESSAGE = re.compile(
    rb'DebugInfo=\{msg:(hello|reply|bye)(, ifname:[^,{}\0]+, v4:[^,{}\0]+, v6:[^,{}\0]+\}\0?)')
_APP_ID = re.compile(rb'0|[1-9][0-9]{0,9}')
_MDNS_RANK = {None: 0, "advertisement": 1, "txt": 2, "connect_info": 3,
              "share_bitmap": 4, "share_service": 5, "share_wlan": 6}
# Compare replies across picker windows without retaining DNS names, raw TXT
# or a stable device identifier. This process-local tag is not authentication.
_TAG_KEY = secrets.token_bytes(32)


def account_beta():
    return (getattr(sys, '_androp_xiaomi_beta', False) is True
            and getattr(sys, '_androp_xiaomi_account_beta', False) is True)


def account_device_tag(device_type: int, short_id: bytes) -> bytes | None:
    """Bind one untrusted AppData header to a later, independently verified peer."""
    if (type(device_type) is not int or not 1 <= device_type <= 255
            or type(short_id) is not bytes or len(short_id) != 4 or short_id == bytes(4)):
        return None
    return hashlib.blake2s(bytes([device_type]) + short_id, key=_TAG_KEY,
                           person=b'lyra-dev').digest()


@dataclass(frozen=True, slots=True, repr=False)
class LyraWLAN:
    """Ephemeral UI hint only. Never serialize this value to history or diagnostics."""
    port: int
    name: str | None
    ttl: int
    deviceType: int | None = None  # Claimed NetBus type, not a verified model or brand.
    record_tag: bytes | None = field(default=None, compare=False)
    owners: frozenset[bytes] = field(default=frozenset(), compare=False)
    flushed: frozenset[bytes] = field(default=frozenset(), compare=False)
    bye_tags: frozenset[bytes] = field(default=frozenset(), compare=False)
    account_tag: bytes | None = field(default=None, compare=False)
    medium: int = 128


@dataclass(frozen=True, slots=True, repr=False)
class LyraFlush:
    """A well-formed replacement without a usable endpoint. Never a new peer."""
    flushed: frozenset[bytes]


@dataclass(frozen=True, slots=True, repr=False)
class _PickerTXT:
    """Packet-local only. Never return DNS names or TXT data to the listener."""
    instance: bytes
    txt: bytes
    service: int
    ttl: int
    flush: bool
    hint: LyraWLAN | None


_NOT_OFFERED = object()
_UNRELATED_LIVE = object()


def _display_name(raw):
    """Use only the optional UTF-8 device label, never DNS names or identifiers."""
    if not raw:
        return None
    try:
        label = unicodedata.normalize("NFC", raw.decode("utf-8")).strip(" ")
    except UnicodeDecodeError:
        return None
    if not 1 <= len(label) <= 64 or not label.isprintable():
        return None
    compact = label.replace(":", "").replace("-", "")
    if len(compact) in (12, 32) and re.fullmatch("[a-fA-F0-9]+", compact):
        return None
    try:
        ip_address(label)
    except ValueError:
        return label
    return None


def _name(data, offset, suffixes):
    """Retain only service vocabulary and packet-local offsets for other labels."""
    labels = []
    while True:
        length = data[offset]
        if length == 0:
            name, size = (), 1
            end = offset + 1
            break
        if (length & 0xC0) == 0xC0:
            # Only previously decoded label starts are valid destinations.
            # A lookup instead of following pointers also rules out cycles.
            target = ((length & 0x3F) << 8) | data[offset + 1]
            name, size = suffixes[target]
            end = offset + 2
            break
        if length > 63 or len(labels) >= 127:
            raise ValueError
        label = data[offset + 1:offset + 1 + length].lower()
        labels.append((offset, length, label if label in _SERVICE_LABELS else offset))
        offset += 1 + length
    suffixes[offset] = (name, size)
    for start, length, label in reversed(labels):
        size += 1 + length
        if size > 255:
            raise ValueError
        name = (label,) + name
        suffixes[start] = (name, size)
    return name, end


def _instance(name):
    return len(name) == 4 and name[1:] == _SERVICE


def _share_detail(parts, *, wlan_medium=None, candidate_ttl=None, facts=None, report_medium=None):
    """Inspect only public NetBus service markers. See xiaomi-apple-mdns.md."""
    # The SDK splits after encoding. Its C encoder can include a final NUL.
    if any(not 1 <= len(part) <= 192 for part in parts):
        return None
    encoded = b"".join(parts).removesuffix(b"\0")
    if b"=" not in encoded:
        encoded += b"=" * (-len(encoded) % 4)
    try:
        body = base64.b64decode(encoded, validate=True)
    except ValueError:
        return None
    if not 7 <= len(body) <= 1024 or base64.b64encode(body) != encoded:
        return None
    flags = body[1]
    if flags & 0x80:  # Command advertisements have a different layout.
        return None
    # Skip optional fields opaquely, including any account hints.
    offset = 7 + sum(size for bit, size in ((1, 2), (2, 2), (4, 3)) if flags & bit)
    if offset > len(body):
        return None
    bitmap = None
    service = False
    connect = None
    seen_connect = False
    label = None
    seen_label = False
    while offset < len(body):
        if offset + 2 > len(body):
            return None
        kind, size = body[offset], body[offset + 1]
        offset += 2
        end = offset + size
        if end > len(body):
            return None
        if kind == 0:
            if not size:
                return None
            required = 1 + sum(n for bit, n in ((1, 1), (8, 2), (16, 1)) if body[offset] & bit)
            if size < required:
                return None
        # NetBus 00270525 has bitmap index 05 (reserved low two bits)
        # and service type 25 hex. Empty service data can be omitted.
        elif kind == 1:
            if bitmap is not None or not 1 <= size <= 4:
                return None
            bitmap = bool(body[end - 1] & 0x80)  # big-endian system bitmap
        elif kind == 2:
            if not size:
                return None
            if seen_label:
                if candidate_ttl is not None:
                    return None
                report_medium = None  # Ambiguous AppData, keep only legacy observations.
            seen_label = True
            if candidate_ttl:
                label = body[offset:end]
        elif kind == 3 and size > 8:
            return None
        elif kind == 10:
            if seen_connect or not size:
                return None
            seen_connect = True
            present = body[offset] & 1
            if present and size < 3:
                return None
            # A nonzero advertised port is a hint only. Never substitute SRV.
            if present:
                connect = int.from_bytes(body[offset + 1:offset + 3], 'big')
        elif kind == 0x25 and size:
            service = True
        offset = end
    # Keep the non-privileged lower bound. Both SDKs reject WLAN port 65535.
    valid_port = connect is not None and 1024 <= connect <= 65534
    if candidate_ttl is not None:
        if not (bitmap and wlan_medium and valid_port):
            # A complete AppData may stop offering WLAN. Parsing errors
            # above must never be interpreted as a replacement.
            return _NOT_OFFERED
        # Bit 3 means the label is encoded. Never display or decode it.
        name = None if not candidate_ttl or flags & 8 else _display_name(label)
        tag = None
        if candidate_ttl and account_beta():
            # The common header carries exactly four ID bytes. Never retain
            # them, infer a longer ID from DNS labels, or display echoed IDs.
            tag = account_device_tag(body[2], body[3:7])
            if name and re.search(r'[0-9a-fA-F]{8}', name.replace(':', '').replace('-', '')):
                name = None
        return LyraWLAN(connect, name, candidate_ttl, body[2], account_tag=tag, medium=wlan_medium)
    if bitmap:
        if facts is not None:
            # Only the connection field in this fully parsed TXT can qualify.
            if connect is None:
                facts.add('lan_lyra_port_missing')
                if report_medium == '128':
                    facts.add('lan_lyra_share_128_port_missing')
                elif report_medium == '256':
                    facts.add('lan_lyra_share_256_port_missing')
            elif not valid_port:
                facts.add('lan_lyra_port_invalid')
            elif report_medium == '256':
                facts.add('lan_lyra_share_256_port_valid')
        if wlan_medium and valid_port:
            return "share_wlan"
        return "share_service" if service else "share_bitmap"
    return "connect_info" if connect else None


def _has_share_app(value):
    """MiConnect 2.10.171 publishes Arrays.toString(int[]) in one TXT string."""
    if not value.startswith(b'[') or not value.endswith(b']'):
        return False
    share = False
    for item in value[1:-1].split(b','):
        item = item.strip(b' ')
        if not _APP_ID.fullmatch(item) or int(item) > 0x7fffffff:
            return False
        if item == b'1':  # AppIdEnum.MI_SHARE. Validate the remaining IDs too.
            share = True
    return share


def _record(data, offset, suffixes, detailed, picker, candidate, facts):
    name, offset = _name(data, offset, suffixes)
    kind, rrclass, ttl, length = struct.unpack_from("!HHIH", data, offset)
    offset += 10
    end = offset + length
    if end > len(data):
        raise ValueError
    matches = False
    txt_shape = False
    if kind in (_CNAME, _PTR):
        # Both targets can supply label starts for later compressed names.
        target, pos = _name(data, offset, suffixes)
        if pos != end:
            raise ValueError
        matches = kind == _PTR and name == _SERVICE and _instance(target)
    elif kind == _SRV:
        if length < 7:
            raise ValueError
        target, pos = _name(data, offset + 6, suffixes)
        if pos != end:
            raise ValueError
        matches = _instance(name) and bool(target)
    elif kind == _TXT:
        matches = _instance(name)
        mi_connect = detailed and len(name) == 4 and name[1:] == _MI_CONNECT
        if candidate and (not detailed or (rrclass & 0x7FFF) != 1):
            # Authority records and other classes cannot update this cache.
            raise ValueError
        if not (matches or mi_connect):
            if not candidate:
                return None, end
            # Ignore only well-framed live TXT outside both SDK services.
            # Keep mixed goodbyes and malformed SDK owners fail-closed.
            if not ttl or not length or name[-3:] in (_SERVICE, _MI_CONNECT):
                raise ValueError
            while offset < end:
                offset += 1 + data[offset]
            if offset != end:
                raise ValueError
            return _UNRELATED_LIVE, end
        # Only the strict picker parser can examine a goodbye. Passive
        # diagnostics still require a live record and never emit withdrawals.
        # The default path checks key presence without decoding values.
        parts = [] if detailed and (ttl or candidate) and (rrclass & 0x7FFF) == 1 else None
        # The active beta observer supplies facts. Only mDNS sources set
        # picker. Never interpret apps in the separate candidate pass.
        legacy = mi_connect and picker and not candidate and facts is not None and parts is not None
        min_key = 4 if legacy else 7  # Include bare "apps" in duplicate checks.
        share_app = has_apps_data = None
        start_txt = offset
        medium = None
        canonical_parts = True
        found = set()
        while offset < end:
            limit = offset + 1 + data[offset]
            if limit > end:
                raise ValueError
            if parts is not None and data[offset] >= min_key:
                key, separator, value = data[offset + 1:limit].partition(b'=')
                key = key.lower()
                if candidate and matches and ttl and key == b'debuginfo' and value.startswith(b'{msg:bye,'):
                    raise ValueError  # A bye cannot publish or refresh an endpoint.
                if key == b'appdata':
                    legacy = False
                    # Only the last SDK fragment can be shorter than 192 bytes.
                    if not separator or (parts and len(parts[-1]) != 192):
                        canonical_parts = False
                    if separator:
                        parts.append(value)
                elif (picker or facts is not None) and key == b'mediumtype':
                    legacy = False
                    # Bare keys also count. A second key is always ambiguous.
                    if medium is not None:
                        medium = 'duplicate'
                    elif match := _WLAN_MEDIUM.fullmatch(value):
                        medium = match[1].decode('ascii')
                    else:
                        medium = 'other' if value else 'missing'
                elif legacy and key == b'apps':
                    # Bare or repeated keys invalidate this TXT's hint.
                    share_app = share_app is None and _has_share_app(value)
                elif legacy and key == b'appsdata':
                    # Distinct from AppData. Check presence only, never decode it.
                    has_apps_data = has_apps_data is None and bool(value)
            for key in _LYRA_KEYS:
                if data.startswith(key, offset + 1, limit):
                    start = offset + 1 + len(key)
                    if limit > start:
                        found.add(key)
                    break
            offset = limit
        if not length:
            raise ValueError
        txt_shape = len(found) == len(_LYRA_KEYS)
        wlan_medium = int(medium) if medium in ('128', '256') else None
        if candidate:
            # Validate a goodbye as strictly as a live announcement.
            if not parts or wlan_medium is None or not canonical_parts:
                raise ValueError
            detail = _share_detail(parts, wlan_medium=wlan_medium, candidate_ttl=ttl)
            flush = bool(ttl and rrclass & 0x8000)
            if detail is _NOT_OFFERED and flush:
                detail = None
            elif not isinstance(detail, LyraWLAN):
                raise ValueError
            # Fold ASCII case only in the DNS label. Compare the entire TXT
            # byte for byte, including opaque fields. Both stay packet-local.
            instance = name[0]
            if isinstance(instance, int):
                instance = data[instance + 1:instance + 1 + data[instance]].lower()
            service = 1 if matches else 2
            return _PickerTXT(instance, data[start_txt:end], service, ttl, flush, detail), end
        if legacy and share_app and has_apps_data:
            facts.add('lan_lyra_legacy_share_hint')
        if parts:
            # The observer enables picker only for mDNS source port 5353.
            # Keep passive classification independent of the stricter facts.
            detail = _share_detail(parts, wlan_medium=wlan_medium if picker else None, facts=facts,
                                   report_medium=medium if picker and canonical_parts else None)
            if facts is not None and detail in ('share_bitmap', 'share_service', 'share_wlan'):
                facts.add('lan_lyra_txt_lyra' if matches else 'lan_lyra_txt_mi')
                if medium == 'duplicate':
                    facts.add('lan_lyra_medium_duplicate')
                elif medium in ('other', '256'):
                    # Keep the existing non-128 counter alongside the 256 facts.
                    facts.add('lan_lyra_medium_other')
                elif wlan_medium is None:
                    facts.add('lan_lyra_medium_missing')
            if detail:
                return detail, end
    if not matches or not ttl or (rrclass & 0x7FFF) != 1:
        return None, end
    return "txt" if txt_shape else "advertisement", end


def classify_lyra_mdns(payload: bytes, *, detailed=False, picker=False, on_detail=None) -> str | None:
    """Report a query, generic advertisement or known TXT layout, never an identity.

    Queries can carry known answers and proposed records. Only positive-TTL
    answers or additional records in a response count as advertisements.
    Detailed mode checks AppData on both Lyra and Mi Connect instances for
    "connect_info", "share_bitmap" or "share_service". None proves acceptance.
    In the beta picker, "share_wlan" requires the bitmap, advertised medium
    128 or 256 and a port of 1024–65534 in the same TXT. It is not an endpoint.
    Picker details pair that bitmap with a missing port for 128 or 256, or
    an in-range port for 256. Missing means no field or a clear presence bit.
    A Mi Connect apps/appsData declaration can add a detail even when the
    classification is None. It implies neither a device generation nor a route.
    Each detail stands alone. Different codes need not describe the same peer.
    """
    return _inspect_mdns(payload, detailed=detailed, picker=picker, candidate=False, on_detail=on_detail)


def lyra_wlan_candidate(payload: bytes) -> LyraWLAN | None:
    """Read one untrusted WLAN share record from a complete mDNS reply.

    The caller must validate the on-link source and UDP port, cap the lifetime
    and keep this out of logs. The sender may be a proxy. Nothing here proves
    a particular model, reachability, authentication or consent to transfer.
    """
    update = lyra_wlan_update(payload)
    return update if isinstance(update, LyraWLAN) and update.ttl else None


def lyra_wlan_withdrawal(payload: bytes) -> LyraWLAN | None:
    """Read exact goodbyes for one or both service owners."""
    if (not isinstance(payload, bytes) or len(payload) > 9000
            or not any(header in payload for header in _GOODBYE_HEADERS)):
        return None
    update = lyra_wlan_update(payload)
    return update if isinstance(update, LyraWLAN) and not update.ttl else None


def lyra_wlan_update(payload: bytes) -> LyraWLAN | LyraFlush | None:
    """Read one complete picker update, including non-dialable cache flushes."""
    # Skip a second DNS parse for multicast traffic without any IN TXT.
    if (not isinstance(payload, bytes) or len(payload) > 9000
            or not any(header in payload for header in _TXT_HEADERS)):
        return None
    return _inspect_mdns(payload, detailed=True, picker=True, candidate=True)


def _bye_tags(record):
    """Match SDK withdrawals and qualify direct replies. Keep live identity byte-exact."""
    if record.service != 1 or b'DebugInfo={msg:' not in record.txt:
        return frozenset()
    # Restrict the exception to one known SDK layout. TXT lengths, AppData
    # and MediumType have already passed the ordinary picker parser.
    fields = []
    pos = 0
    while pos < len(record.txt):
        if len(fields) == 5:
            return frozenset()
        end = pos + 1 + record.txt[pos]
        fields.append(record.txt[pos + 1:end])
        pos = end
    # Mac 4.0.5 (800) writes TS after hello/reply. Only bye can omit it.
    timestamp = fields.pop() if fields and re.fullmatch(rb'TS=[0-9]{1,20}\0?', fields[-1]) else None
    if ((record.ttl and timestamp is None) or len(fields) not in (3, 4)
            or not fields[0].startswith(b'AppData=') or not fields[1].startswith(b'MediumType=')
            or (len(fields) == 4 and not re.fullmatch(rb'CH=[0-9]+\0?', fields[2]))):
        return frozenset()
    message = _LYRA_MESSAGE.fullmatch(fields[-1])
    if not message or (message[1] == b'bye') != (record.ttl == 0):
        return frozenset()
    # Mac and K90 can both omit CH. Hash every supplied field so an
    # omitted channel stays distinct from CH=0 and all other values.
    prefix = bytes([len(record.instance)]) + record.instance
    fields[-1] = message[2]
    digest = hashlib.blake2s(prefix, key=_TAG_KEY)
    for value in fields:
        digest.update(bytes([len(value)]) + value)
    tags = set()
    if record.ttl or timestamp is None:
        tags.add(digest.digest())
    if timestamp is not None:
        digest.update(timestamp)
        tags.add(digest.digest())
    return frozenset(tags)


def _picker_update(records, unrelated_live, *, allow_bye):
    if not records:
        return None
    live = [r for r in records if r.ttl]
    goodbyes = [r for r in records if not r.ttl]
    # Each group must describe a single instance and byte-identical TXT.
    # Never pick a winner among conflicting records or assemble their fields.
    for group in (live, goodbyes):
        if any(r.instance != group[0].instance or r.txt != group[0].txt for r in group):
            return None
    if goodbyes:
        services = {r.service for r in goodbyes}
        if unrelated_live or len(services) != len(goodbyes):
            return None
        if live:
            # A different cache-flush replacement can accompany the old
            # RDATA's goodbye. Only retire that exact old record. Never
            # create or rescue a selection from a mixed response.
            if (live[0].instance != goodbyes[0].instance or live[0].txt == goodbyes[0].txt
                    or {r.service for r in live} != services or not all(r.flush for r in live)):
                return None
    group = goodbyes or live
    first = group[0]
    # Scope cache flushes to a DNS owner. Exact goodbyes additionally require
    # the raw TXT tag. Retain neither a stable identifier nor the DNS label.
    owners = {s: hashlib.blake2s(bytes([s]) + first.instance, key=_TAG_KEY).digest()
              for s in {r.service for r in group}}
    flushed = frozenset(owners[r.service] for r in group if r.flush)
    if first.hint is None:
        return LyraFlush(flushed)
    tag = hashlib.blake2s(bytes((0, len(first.instance))) + first.instance + first.txt,
                          key=_TAG_KEY).digest()
    single = allow_bye and len(records) == 1 and not unrelated_live
    return replace(first.hint, ttl=min(r.ttl for r in group), record_tag=tag,
                   bye_tags=_bye_tags(first) if single else frozenset(),
                   owners=frozenset(owners.values()), flushed=flushed)


def _inspect_mdns(payload, *, detailed, picker, candidate, on_detail=None):
    if not isinstance(payload, bytes) or not 12 <= len(payload) <= 9000:
        return None
    _, flags, questions, answers, authority, additional = struct.unpack_from("!6H", payload)
    if flags & 0x780F:  # Nonstandard opcode or error response
        return None
    response = bool(flags & 0x8000)
    if candidate and not response:
        return None
    facts = set() if detailed and on_detail is not None else None
    if (candidate or facts is not None) and flags & 0x0200:
        return None  # A truncated packet cannot rule out conflicting records.
    offset = 12
    suffixes = {}
    result = None
    records = []
    unrelated_live = False
    try:
        for _ in range(questions):
            name, offset = _name(payload, offset, suffixes)
            kind, qclass = struct.unpack_from("!HH", payload, offset)
            offset += 4
            if not response and (qclass & 0x7FFF) in (1, _ANY):
                if (name == _SERVICE and kind in (_PTR, _ANY)) or (
                    _instance(name) and kind in (_SRV, _TXT, _ANY)
                ):
                    result = "query"
        for count, eligible in ((answers, response), (authority, False), (additional, response)):
            for _ in range(count):
                match, offset = _record(payload, offset, suffixes, detailed and eligible, picker,
                                        candidate, facts)
                if candidate:
                    if match is _UNRELATED_LIVE:
                        unrelated_live = True
                    elif eligible and isinstance(match, _PickerTXT):
                        records.append(match)
                elif eligible and _MDNS_RANK[match] > _MDNS_RANK[result]:
                    result = match
    except (IndexError, KeyError, ValueError, struct.error):
        return None
    if offset != len(payload):
        return None
    if candidate:
        return _picker_update(records, unrelated_live, allow_bye=flags == 0x8400 and not authority)
    # A complete reply can carry an anonymous detail without a ranked match.
    # Never emit observations from a partially parsed or truncated datagram.
    if facts:
        for code in sorted(facts):
            on_detail(code)
    return result


# Xiaomi also uses this assigned UUID for other services. A marker on its own
# doesn't identify a product or indicate that the device accepts a transfer.
XIAOMI_UUID = '0000fc66-0000-1000-8000-00805f9b34fb'
_OTHER_SERVICE = '0000fcc0-0000-1000-8000-00805f9b34fb'


def _mac_fields(uuid, name):
    """Check the Mac-sized subset of the Apple layout. See xiaomi-apple-path.md."""
    if not isinstance(name, str) or not 1 <= len(name) <= 4 or '\x00' in name:
        return False
    try:
        name_bytes = name.encode('utf-8')
        if len(name_bytes) > 4 or not isinstance(uuid, str) or len(uuid) != 36:
            return False
        raw = UUID(uuid)
        if str(raw) != uuid or uuid.endswith('-0000-1000-8000-00805f9b34fb'):
            return False
        # CBUUID.data is in display order. Scan libraries already convert wire order.
        data = raw.bytes
        count, flags = divmod(data[-1], 8)
        # With bit 2 set the penultimate byte covers the complete local name.
        limit = 15
        if flags & 4:
            limit = 14
            if data[14] != (~sum(name_bytes) & 0xff):
                return False
        if flags & 2:  # Encoded display names are outside the tested subset.
            return False
        if not flags & 1:
            return 0 < count <= limit and not any(data[count:limit])
        if count != 4 or len(name_bytes) != count:
            return False
        return base64.b64encode(base64.b64decode(name_bytes, validate=True)) == name_bytes
    except ValueError:
        return False


def classify_xiaomi_ble(services, data, name, manufacturer=None):
    """Classify a single Bleak callback. Do not merge scan records or select peers."""
    uuids = [u.lower() for u in services if isinstance(u, str)]
    listed = XIAOMI_UUID in uuids
    # Other Mi Connect scanner branches take precedence over this Apple layout.
    standalone = _OTHER_SERVICE not in data and 0x038f not in (manufacturer or {})
    if (listed and standalone and len(uuids) == 2
            and _mac_fields(uuids[1] if uuids[0] == XIAOMI_UUID else uuids[0], name)):
        return 'ble_lyra_uuid_name'
    # A Service Data field can carry the UUID without an advertised UUID list.
    if isinstance(data.get(XIAOMI_UUID), bytes) and data[XIAOMI_UUID]:
        return 'ble_xiaomi_fc66_data'
    return 'ble_xiaomi_fc66' if listed else None
