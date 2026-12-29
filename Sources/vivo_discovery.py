# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors

"""Build and classify vivo PC discovery datagrams without retaining peer data or doing I/O."""

import base64
from dataclasses import dataclass
from datetime import datetime
import json
import re
import unicodedata

VIVO_DISCOVERY_GROUP = '239.255.255.250'
VIVO_DISCOVERY_PORT = 2200

_QUERY = b'M-SEARCH * HTTP/1.1'
_RESPONSE = b'RESPONSE * HTTP/1.1\r\nDATE:'
_COMPAT = b'\r\ncompatGsonStr:'
_PC_SUITE = 'com.vivo.pcsuite.SERVICE'
_PC_SHARE = 'com.vivo.share.CONNECT_PC'
_MAX_PACKET = 4096


@dataclass(frozen=True, slots=True, repr=False)
class SuiteIdentity:
    """For the current local picker only. No address, account or usable port."""
    sender: str
    name: str
    kind: str


def _validate_pc_id(pc_id):
    if not isinstance(pc_id, str) or not re.fullmatch(r'02[0-9a-f]{10}', pc_id):
        raise ValueError('Invalid temporary PC identifier')


def pc_search_packet(pc_id):
    """ConnBase SSDPSearchMsg. Use one fresh, locally generated PC ID per picker."""
    _validate_pc_id(pc_id)
    return (_QUERY + b'\r\nopenId:\r\ndeviceId:' + pc_id.encode('ascii') +
            b'\r\nService:' + (_PC_SUITE + '--' + _PC_SHARE).encode('ascii') + b'\r\n\r\n')


def encode_pc_response(identity):
    payload = json.dumps(identity, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    stamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S').encode('ascii')
    return _RESPONSE + stamp + _COMPAT + base64.b64encode(payload) + b'\r\n'


def pc_probe_packet(pc_id):
    """Scan-only RESPONSE. No listener, user name, account or offered service."""
    _validate_pc_id(pc_id)
    return encode_pc_response(dict(deviceType='pc', deviceId=pc_id, deviceName='anDrop',
                                   openId='', account='', serviceRecord='ONLY_SCAN_EXPOSEDMSG',
                                   port=0, exposed='exposed', version=4))


def share_query_sender(packet, *, trace=None):
    """Transient correlation ID for a valid Android PC query. Never log or export it."""
    if not isinstance(packet, bytes) or len(packet) > _MAX_PACKET or not packet.isascii():
        if trace:
            trace('query_encoding')
        return None
    if not packet.startswith(_QUERY + b'\r\nopenId:') or not packet.endswith(b'\r\n\r\n'):
        if trace:
            trace('query_framing')
        return None
    lines = packet[len(_QUERY) + 2:-4].split(b'\r\n')
    if len(lines) != 3 or not re.fullmatch(rb'openId:[!-~]*', lines[0]):
        if trace:
            trace('query_fields')
        return None
    if not re.fullmatch(rb'deviceId:[0-9a-fA-F]{6}', lines[1]) or not lines[2].startswith(b'Service:'):
        if trace:
            trace('query_fields')
        return None
    services = lines[2][len(b'Service:'):].split(b'--')
    if (_PC_SHARE.encode('ascii') not in services or len(set(services)) != len(services)
            or not all(re.fullmatch(rb'[A-Za-z0-9_.]+', service) for service in services)):
        if trace:
            trace('query_service')
        return None
    return lines[1][len(b'deviceId:'):].decode('ascii')


def _query(packet):
    # VivoConnService 7.2.1 uses LF internally and a single final CRLF.
    # Also preserve the conventional CRLF-terminated form in earlier trials.
    mac_format = packet.startswith(_QUERY + b'\n')
    if mac_format and packet.endswith(b'\r\n'):
        lines = packet[len(_QUERY) + 1:-2].split(b'\n')
        if len(lines) != 7:
            return False
    elif packet.startswith(_QUERY + b'\r\n') and packet.endswith(b'\r\n\r\n'):
        lines = packet[len(_QUERY) + 2:-4].split(b'\r\n')
    else:
        return False

    seen = set()
    for line in lines:
        key, colon, value = line.partition(b':')
        key = key.lower()
        if (not colon or key in seen or not key.replace(b'-', b'').isalnum()
                or any((c < 32 and c != 9) or c == 127 for c in value)):
            return False
        seen.add(key)
        if key == b'host' and value.strip() != b'239.255.255.250:2200':
            return False
        if key == b'man' and value.strip().lower() != b'"ssdp:discover"':
            return False
        if key == b'st' and value.strip().lower() != b'vivo_connect':
            return False
        if key == b'mx' and not value.strip().isdigit():
            return False
    if mac_format and not {b'deviceid', b'openid', b'service'} <= seen:
        return False
    return {b'host', b'man', b'st', b'mx'} <= seen


def _shape(pairs):
    # Retain only a type marker and presence checks, even for nested objects.
    keys = set()
    shape = {}
    for key, value in pairs:
        if key in keys:
            raise ValueError
        keys.add(key)
        if key == 'deviceType':
            shape[key] = value if value in ('mobile', 'pad', 'pc') else None
        elif key == 'exposed':
            shape[key] = value == 'probe'
        elif key == 'serviceRecord':
            if not isinstance(value, str):
                raise ValueError
            services = value.split('--')
            shape[key] = (_PC_SUITE in services, _PC_SHARE in services)
            shape['validServices'] = (len(services) == len(set(services))
                                      and all(re.fullmatch(r'[A-Za-z0-9_.]+', s) for s in services))
        elif key in ('deviceName', 'deviceId'):
            shape[key] = isinstance(value, str) and (key != 'deviceId' or bool(value.strip()))
    return shape


def _invalid_number(_):
    raise ValueError


def _picker_name(value):
    """Only the display label may be rewritten. Never derive an ID from it."""
    if not isinstance(value, str):
        return 'vivo'
    text = ''.join(' ' if c.isspace() else c for c in value
                   if c.isspace() or c == '\u200d' or unicodedata.category(c) not in ('Cc', 'Cf', 'Cs'))
    name = ' '.join(text.split()).strip(' \u200d')
    name = name.encode('utf-8')[:128].decode('utf-8', 'ignore').rstrip(' \u200d')
    return name if any(unicodedata.category(c)[0] in 'LNPS' for c in name) else 'vivo'


def _picker_shape(pairs):
    shape = _shape(pairs)
    if shape.get('deviceType') not in ('mobile', 'pad'):
        return shape
    fields = dict(pairs)
    # ConnBase also announces the services active when a scan starts.
    # A Share-only notice may withdraw a row, never create a Suite target.
    suite, share = shape.get('serviceRecord', (False, False))
    notice = not suite and share and fields.get('exposed') == 'exposed'
    if not suite and not notice:
        return shape
    # The original identifier must fit ConnBase's exact reply check. Do not
    # trim, truncate, change case or substitute a name for an unusable ID.
    sender = fields.get('deviceId')
    if (not isinstance(sender, str) or not 1 <= len(sender) <= 128 or sender != sender.strip()
            or any(unicodedata.category(c) in ('Cc', 'Cf', 'Cs', 'Zl', 'Zp') for c in sender)):
        return shape
    name = _picker_name(fields.get('deviceName'))
    shape['shareNotice' if notice else 'suiteIdentity'] = SuiteIdentity(
        sender, name, 'tablet' if shape['deviceType'] == 'pad' else 'phone')
    if suite:
        # These describe differences from the X300 profile, not requirements.
        # In particular the advertised P2P port is never a WLAN destination.
        notes = []
        if type(fields.get('port')) is not int or fields['port'] != 10179:
            notes.append('compat_port')
        if type(fields.get('version')) is not int or fields['version'] != 4:
            notes.append('compat_version')
        if not shape['validServices'] or not set(fields['serviceRecord'].split('--')) <= {_PC_SUITE, _PC_SHARE}:
            notes.append('compat_services')
        if not re.fullmatch(r'[0-9a-fA-F]{6}', sender):
            notes.append('compat_id')
        if name != fields.get('deviceName') or '\u200d' in name:
            notes.append('compat_name')
        shape['notes'] = notes
    return shape


def _picker_date(date):
    # ConnBase 3080/3111 SSDPResponseMsg.getTime uses local time to the
    # second. Other accepted DATE headers carry no ordering information.
    if re.fullmatch(rb'\d{4}-\d\d-\d\d \d\d:\d\d:\d\d', date):
        try:
            return datetime.fromisoformat(date.decode('ascii'))
        except ValueError:
            pass
    return None


def _response(packet, detailed, *, picker=False, trace=None):
    if not packet.startswith(_RESPONSE) or not packet.endswith(b'\r\n'):
        return None
    body = packet[len(_RESPONSE):-2]
    if body.endswith(b'\r\n'):
        body = body[:-2]
    date, separator, encoded = body.partition(_COMPAT)
    if not separator or not date.strip() or any(c < 32 or c == 127 for c in date):
        return None
    # The Mac receiver also removes CRLF in a folded Base64 value.
    parts = encoded.split(b'\r\n')
    if not all(parts):
        return None
    raw = b''.join(parts)
    data = base64.b64decode(raw, validate=True)
    if base64.b64encode(data) != raw:
        return None
    shape = json.loads(data.decode('utf-8'), object_pairs_hook=_picker_shape if picker else _shape,
                       parse_constant=_invalid_number)
    if not isinstance(shape, dict) or not shape.get('deviceType'):
        if trace:
            trace('drop_packet')
        return None
    suite, share = shape.get('serviceRecord', (False, False))
    kind = shape['deviceType']
    if picker:
        # A PC may announce both of these services too. Never report it as a
        # mobile device. A Share-only ad cannot authorize a PC Suite upload.
        if kind == 'pc':
            return None
        if not suite and not (share and shape.get('validServices')):
            if trace:
                trace('drop_services')
            return None
        if trace:
            if not shape.get('deviceId') or (suite and 'suiteIdentity' not in shape):
                trace('drop_id')
            for note in shape.get('notes', ()):
                trace(note)
        if not shape.get('deviceId'):
            return None
        profile = ('_pc_share' if share else '_pcsuite') if suite else '_share_only'
        return (kind + profile, shape.get('exposed', False), shape.get('suiteIdentity'),
                shape.get('shareNotice'), _picker_date(date))
    if (not shape.get('deviceId') or not shape.get('deviceName')
            or (kind == 'pc' and 'serviceRecord' not in shape)):
        return None
    # VivoConnService 7.2.1 checks the actual decoded text before parsing
    # the JSON. Also require the matching top-level fields, never a name or
    # nested service record. No port in the response authorizes a connection.
    if (detailed and suite and kind in ('mobile', 'pad') and b'\r\n\r\n' not in packet
            and f'"deviceType":"{kind}"'.encode('ascii') in data and _PC_SUITE.encode('ascii') in data):
        return kind + ('_pc_share' if share else '_pcsuite')
    return 'pc_share' if share else 'advertisement'


def picker_update(packet, *, trace=None):
    """Keep a matching Share scan notice separate from selectable Suite identities."""
    if not isinstance(packet, bytes) or not packet.startswith(_RESPONSE):
        return None
    try:
        if len(packet) <= _MAX_PACKET and packet.isascii():
            return _response(packet, True, picker=True, trace=trace)
    except (ValueError, RecursionError):
        pass
    if trace:
        trace('drop_packet')
    return None


def picker_reply(packet):
    """Return the observation and optional local-only PC Suite identity."""
    update = picker_update(packet)
    return update[:3] if update else None


def picker_observation(packet):
    """Return (service label, explicit probe marker) for known mobile responses.

    There is no request identifier tying a marker to any particular search.
    """
    reply = picker_reply(packet)
    return reply[:2] if reply else None


def classify_picker_reply(packet):
    """Only fixed mobile service combinations, no port, account or identity."""
    observation = picker_observation(packet)
    return observation[0] if observation else None


def classify_vivo_ssdp(packet, *, detailed=False):
    """Classify a query or response. Detailed mode distinguishes mobile/pad
    PC Suite advertisements with and without a separate PC sharing token.
    """
    if not isinstance(packet, bytes) or not 0 < len(packet) <= _MAX_PACKET or not packet.isascii():
        return None
    try:
        if share_query_sender(packet) is not None:
            return 'pc_share_query' if detailed else 'query'
        if _query(packet):
            return 'query'
        return _response(packet, detailed)
    except (ValueError, RecursionError):
        return None


def vivo_search(packet):
    """Compatibility with the original query-only diagnostic."""
    return classify_vivo_ssdp(packet) == 'query'
