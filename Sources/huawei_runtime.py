# SPDX-License-Identifier: GPL-3.0-only
"""Huawei Share adapter for anDrop's approval, progress and history events.

The native host supplies UDP datagram boundaries and the kernel source address.
Advertisements select an endpoint, never establish permanent peer trust.
"""
import asyncio
import base64
from dataclasses import dataclass
import hashlib
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import subprocess
import struct
import sys
import tempfile
import threading
import time
import uuid
from network_routes import huawei_wifi_link, interfaces, private_ipv4
from motion_photos import prepare_send, materialize_received
from huawei_tcp import TCPListener
import huawei_onehop as onehop
from received_files import mark_download

# This Mac's own Huawei Share name (RSA-2048, owner-only). Phones remember it
# after a transfer, which "Visible to devices shared with" requires. It is not
# a credential for any phone and never makes a phone trusted.
IDENTITY = Path.home() / 'Library/Application Support/anDrop/Huawei/identity.pem'
SHARE_CAPABILITY = 256  # OpenHarmony DSoftBus capability bit 8 (share).
PEER_LIFETIME = 10
LEGACY_RETRY_GRACE = 2
# Native UDP passes through the Mac host's IPC pipe. A TCP opening can
# overtake its discovery query by a few scheduler ticks.
DISCOVERY_GRACE = .35
LEGACY_REFRESH_DELAY = .10
DISCOVERY_PORT = 5684
URI_PORT = DISCOVERY_PORT.to_bytes(2, 'big')
# Some newer nStackX builds isolate Nearby as business 3. HBN 4.2
# discards that type on /device_discover and uses business 0 for Share.
NEARBY_BUSINESS = 3
DEVICE_KINDS = {12: 'computer', 14: 'phone', 17: 'tablet'}  # DSoftBus TYPE_PC_ID / TYPE_PHONE_ID / TYPE_PAD_ID.
# Fixed diagnostic codes; the native diagnostics store drops free-form text.
REJECTION_CODES = (('discovery source', 'discovery_address'), ('invalid CoAP', 'discovery_coap'),
                   ('unsupported discovery message', 'discovery_coap'), ('truncated discovery option', 'discovery_coap'),
                   ('unsupported discovery resource', 'discovery_resource'), ('discovery address or business', 'discovery_address'),
                   ('not a Huawei Share discovery record', 'discovery_record'), ('invalid discovery service data', 'discovery_port'),
                   ('invalid or ambiguous discovery port', 'discovery_port'), ('invalid discovery identity', 'discovery_identity'))


@dataclass
class _DiscoveryWait:
    """A possible discovery response belongs only to this incoming stream."""
    host: str
    event: asyncio.Event
    check_started: float | None = None
    response: dict | None = None
    legacy_started: float | None = None
    legacy_response: dict | None = None
    legacy_blocked: bool = False


@dataclass
class _DiscoveryReplies:
    started: float
    onehop: bool
    peer_id: str | None
    other_at: float | None


def receive_error_phase(error):
    # Only fixed local messages become fixed tokens; never log remote metadata,
    # file paths, exception text or thumbnails in the public diagnostic report.
    message = str(error)
    groups = {
        'huawei_standard_auth': ('unsupported standard Huawei authentication',),
        'huawei_other_session': ('unsupported receive session',),
        'receive_preview': ('unsupported batch preview', 'unsupported fixture preview', 'repeated fixture preview'),
        'receive_preview_frame': ('unsupported byte data frame', 'byte data integrity failed', 'byte data deadline', 'byte data connection closed'),
        'receive_metadata': ('batch count mismatch', 'truncated batch metadata', 'truncated batch filename',
                             'batch file ID mismatch', 'duplicate batch filename', 'invalid single file basename',
                             'incoming file exceeds 8 MiB', 'batch file ID changed', 'duplicate batch basename',
                             'batch metadata total differs from accepted offer'),
        'receive_data': ('short batch DATA', 'unexpected batch DATA file ID', 'batch DATA size exceeded',
                         'batch DATA flag mismatch', 'unsupported fixture data framing', 'unexpected fixture sequence',
                         'fixture data integrity failed', 'fixture authenticated header differs'),
    }
    return next((phase for phase, messages in groups.items() if message in messages), 'receive')


def receive_failure_site(error):
    """Only a known local module and source line; no paths, locals or messages."""
    modules = {'huawei-receive-channels.py': 'channels', 'huawei-file-batch.py': 'batch',
               'huawei-transfer-probe.py': 'transfer', 'huawei-auth-probe.py': 'auth',
               'huawei-receive-probe.py': 'offer', 'huawei_runtime.py': 'runtime'}
    site = {}
    trace = error.__traceback__
    while trace is not None:
        module = modules.get(Path(trace.tb_frame.f_code.co_filename).name)
        if module is not None and 1 <= trace.tb_lineno <= 10000:
            site = {'receive_module': module, 'receive_line': trace.tb_lineno}
        trace = trace.tb_next
    return site


def preview_diagnostics(result):
    """Export only bounded numeric framing, never preview payloads or names."""
    output = {}
    if result.get('preview_issue') in ('field_layout', 'name_size', 'thumbnail_size', 'metadata_size', 'repeated_preview'):
        output['preview_issue'] = result['preview_issue']
    frames = result.get('byte_data', [])
    if not isinstance(frames, list) or not frames or not isinstance(frames[-1], dict):
        return output
    commands = frames[-1].get('tlvs', [])
    if not isinstance(commands, list) or len(commands) != 1 or not isinstance(commands[0], dict) or commands[0].get('tag') != 8:
        return output
    fields = commands[0].get('fields')
    if (isinstance(fields, list) and len(fields) <= 32
            and all(isinstance(f, dict) and type(f.get('tag')) is int and 0 <= f['tag'] <= 255
                    and type(f.get('bytes')) is int and 0 <= f['bytes'] <= 1024 * 1024 for f in fields)):
        output['preview_fields'] = [{'tag': f['tag'], 'bytes': f['bytes']} for f in fields]
    return output


def protocol(name):
    root = Path(sys._MEIPASS) / 'huawei' if getattr(sys, 'frozen', False) else Path(__file__).resolve().parents[1] / 'scripts'
    spec = importlib.util.spec_from_file_location('androp_' + name.replace('-', '_'), root / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def unique_json(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError('duplicate discovery field')
        value[key] = item
    return value


def nearby_fields(data, start):
    """Iterate a complete HwNearby tagged field list. Reject ambiguity."""
    if not isinstance(data, bytes) or not 0 <= start < len(data) <= 31:
        return {}
    fields = {}
    while start < len(data):
        tag, size = divmod(data[start], 32)
        end = start + 1 + size
        if tag in fields or not size or end > len(data):
            return {}
        if (tag == 0 and size != 6) or (tag == 1 and size != 7):
            return {}
        fields[tag] = data[start+1:end]
        start = end
    return fields


def nearby_primary(data):
    if (not isinstance(data, bytes) or not 16 <= len(data) <= 31
            or data[0] != 0x0e or not data[1] >> 4):
        return {}
    return nearby_fields(data, 11 if data[9:11] == b'\0\1' else 9)


def nearby_roles(data):
    """Recognize AdvA role hints only. Do not decode any device or account IDs."""
    if 0 not in nearby_primary(data):
        return ()
    # BusinessFilter ORs type masks and a big-endian 16-bit business
    # bitmap separately for each direction. Data and HwShare both use bit
    # zero. Never combine bits across directions (or across callbacks).
    return tuple(role for i, role in ((3, 'sender'), (6, 'receiver'))
                 if data[i] & 1 and data[i+2] & 1)


def nearby_hash_shape(data):
    """Check the tag and length of the second advertisement. Never return the hash."""
    return (isinstance(data, bytes)
            and ((len(data) == 22 and data[:2] == b'\x1e\xf4')
                 or (len(data) == 18 and data[:2] == b'\x1f\xf0')))


def nearby_response(packet):
    """Parse AdvB independently of service UUID order or the GAP local name."""
    if not isinstance(packet, bytes) or not 3 <= len(packet) <= 27 or packet[0] != 15:
        return {}
    fields = nearby_fields(packet, 1)
    return fields if set(fields).issubset({2, 3, 4, 5}) else {}


def nearby_name(fields):
    # Only the advertised BtName, never a nickname, address or account label.
    try:
        name = fields.get(3, b'').decode('utf-8')
    except UnicodeDecodeError:
        return None
    return name.strip() if name.isprintable() and name.strip() else None


def _lan_source(host, local):
    if not local or not isinstance(host, str) or not private_ipv4(host) or host == local.address:
        return False
    address = ipaddress.ip_address(host)
    network = local.network
    return address in network and (network.prefixlen >= 31 or address not in (
        network.network_address, network.broadcast_address))


class _DiscoveryObservation(ValueError):
    """Recognized LAN envelope with no supported route. Only fixed codes may be raised."""
    def __init__(self, code, *, service=None, route=None, query=False, hbn=False):
        super().__init__(code)
        self.service, self.route, self.query = service, route, query
        self.hbn = hbn


@dataclass
class _ShareDiscovery:
    first_seen: float
    query_host: str | None = None
    route: str | None = None
    observed: bool = False
    waiting_for_slot: bool = False


class _OneHopReceiver(onehop.Receiver):
    """Keep picker refreshes temporary, with one collision and receipt budget."""
    def clear(self):
        super().clear()
        self._public_routes = {}

    def _expire(self, now):
        super()._expire(now)
        self._public_routes = {host: entry for host, entry in self._public_routes.items()
                               if 0 <= now - entry[1] < self.lifetime}

    def observe_public(self, host, route, now, first_seen):
        # Expire other hosts and receipts against the current clock, even
        # when this query first arrived while publication was paused.
        self.observe(host, route, now)
        if host not in self._routes:
            return False  # The table is full. Leave a matching resend eligible.
        if self._routes.get(host) == (route, now):
            self._routes[host] = self._public_routes[host] = (route, first_seen)
        return True

    def can_repeat_public(self, host, route, now):
        self._expire(now)
        return (self._routes.get(host, (None,))[0] == route
                and self._public_routes.get(host, (None,))[0] == route)

    def quarantine_conflict(self, host, route, now):
        # An unsolicited response cannot create or refresh a route. A different
        # ID on an already observed host can only invalidate the old match.
        self._expire(now)
        current = self._routes.get(host)
        if current is not None and current[0] != route:
            self.observe(host, route, now)

    def close_picker(self):
        # Restore only the original public timestamps. Closing the picker
        # cannot end a two-ID quarantine or allow a repeated message ID.
        conflicts = {host: entry for host, entry in self._routes.items() if entry[0] is None}
        self._routes = self._public_routes | conflicts


def _share_summary_shape(extension):
    if not isinstance(extension, str) or len(extension) >= 128 or len(extension.encode('utf-8')) >= 128:
        return False
    values = [item[8:] for item in extension.split(',') if item.startswith('summary:')]
    return len(values) == 1 and len(values[0]) == 40 and all(c in '0123456789ABCDEF' for c in values[0])


def _check_hbn_service_data(service):
    # Hicom merges other advertisers' key/value pairs into one 64-byte
    # serviceData buffer. Even a well-formed port here is not a Share port.
    if not service:
        return
    if len(service.encode()) >= 64 or not service.isprintable():
        raise ValueError('invalid discovery service data')
    keys = set()
    for field in service.removesuffix(',').split(','):
        key, _, value = field.partition(':')
        if not key or not value or key in keys:
            raise ValueError('invalid discovery service data')
        keys.add(key)
        if key == 'port' and not (value.isascii() and value.isdigit() and 1 <= int(value) <= 65535):
            raise ValueError('invalid or ambiguous discovery port')


def decode_advertisement(data, host, local, *, include_queries=False, diagnostic_shape=None,
                         allow_nearby=False, destination=None):
    """Parse one complete CoAP datagram; never scan arbitrary bytes for JSON."""
    if not _lan_source(host, local):
        raise ValueError('discovery source is not on selected LAN')
    if not 4 <= len(data) <= 8192 or data[0] >> 6 != 1 or data[0] & 15 > 8:
        raise ValueError('invalid CoAP header')
    message_type, token_size = (data[0] >> 4) & 3, data[0] & 15
    confirmable = message_type == 0
    if message_type not in (0, 1) or data[1] != 2 or 4 + token_size > len(data):
        raise ValueError('unsupported discovery message')
    offset, number, options = 4 + token_size, 0, []
    def extended(nibble):
        nonlocal offset
        if nibble < 13:
            return nibble
        count = 1 if nibble == 13 else 2 if nibble == 14 else 0
        if not count or offset + count > len(data):
            raise ValueError('invalid CoAP option length')
        value = int.from_bytes(data[offset:offset + count], 'big') + (13 if count == 1 else 269)
        offset += count
        return value
    while offset < len(data) and data[offset] != 255:
        initial = data[offset]; offset += 1
        number += extended(initial >> 4)
        length = extended(initial & 15)
        if offset + length > len(data) or len(options) >= 16:
            raise ValueError('truncated discovery option')
        options.append((number, data[offset:offset + length])); offset += length
    # Only one exact Uri-Path identifies this resource. Capture boundaries
    # before validation so a new option is visible even on a rejected packet.
    # Do not accept extra path segments, guess at partial option lists, or
    # decode a rejected resource's body just to populate the diagnostics.
    if (diagnostic_shape is not None and number <= 65535
            and [v for n, v in options if n == 11] == [b'device_discover']):
        diagnostic_shape.update(options=[{'tag': n, 'bytes': len(v)} for n, v in options],
                                payloadBytes=max(0, len(data) - offset - 1), fields=[])
    # HarmonyOS sends Uri-Host + Uri-Path with no Content-Format. Its Uri-Host
    # must remain bound to this LAN pair; never use it as a connection target.
    query_hosts = (local.address.encode(), str(local.network.broadcast_address).encode(), b'224.0.0.1')
    uri_hosts = (*query_hosts, host.encode())
    # RFC 7252 §5.10.1. A sender can explicitly encode the port in the
    # discovery URI. Only our exact UDP service is valid, never a redirect.
    by_number = dict(options)
    envelope = (len(by_number) == len(options) and by_number.keys() <= {3, 7, 11, 12}
                and by_number.get(7, URI_PORT) == URI_PORT and offset < len(data) - 1)
    if (allow_nearby and envelope and by_number.get(11) == b'service_msg'
            and by_number.get(3, local.address.encode()) == local.address.encode()
            # Older bridges omit the destination. When supplied, it must be
            # the selected local unicast address, not a broadcast or peer.
            and (destination is None or destination == local.address)):
        # Only dispatch a unicast CON with the exact HBN service options.
        # Never feed its payload to the device-discovery or TCP parsers.
        service = None
        if (confirmable and 3 in by_number and 12 not in by_number
                and len(data) - offset - 1 <= onehop.MAX_FRAME):
            service = data[:4 + token_size], data[offset + 1:]
        raise _DiscoveryObservation('huawei_service_msg_seen', service=service)
    valid = (envelope and by_number.get(11) == b'device_discover'
             and by_number.get(3, local.address.encode()) in uri_hosts
             and by_number.get(12, b'2') == b'2')
    if not valid:
        shape = ','.join(f'{n}:{len(v)}' for n, v in options)
        shape += f';path={dict(options).get(11) == b"device_discover"};host={dict(options).get(3, local.address.encode()) in uri_hosts};format={dict(options).get(12, b"2") == b"2"}'
        raise ValueError('unsupported discovery resource:' + shape)
    payload = data[offset + 1:]
    # Native SoftBus serializes a terminating C NUL inside the CoAP payload.
    # Accept exactly that terminator, never a second record or trailing data.
    if payload.endswith(b'\0'):
        payload = payload[:-1]
    value = json.loads(payload.decode('utf-8'), object_pairs_hook=unique_json)
    if diagnostic_shape and isinstance(value, dict):
        # Only top-level field labels from the public discovery format.
        # Neither nested keys nor arbitrary peer-supplied text can escape.
        allowed = {'deviceId', 'devicename', 'type', 'hicomversion', 'mode', 'deviceHash',
                   'serviceData', 'extendServiceData', 'wlanIp', 'capabilityBitmap', 'bType',
                   'bData', 'seqNo', 'coapUri'}
        for key in value:
            if len(diagnostic_shape['fields']) >= 24:
                break
            diagnostic_shape['fields'].append(key if key in allowed else 'other')
    if not isinstance(value, dict) or value.get('wlanIp') != host:
        raise ValueError('discovery address or business mismatch')
    # Older nStackX adapters use NULL (0) or omit the business type. This
    # describes the wire format only, never the peer's OS or its trust level.
    business = value.get('bType', 0)
    nearby = allow_nearby and business == NEARBY_BUSINESS
    if type(business) is not int or (business not in (0, 5) and not nearby):
        raise ValueError('discovery address or business mismatch')
    legacy = business == 0 or nearby
    caps = value.get('capabilityBitmap')
    kind = DEVICE_KINDS.get(value['type'], 'unknown') if type(value.get('type')) is int else 'unknown'
    if legacy:
        if (kind not in ('phone', 'tablet') or value.get('mode') not in (0, 1, 10)
                or not isinstance(caps, list) or not caps or type(caps[0]) is not int
                or not caps[0] & SHARE_CAPABILITY):
            raise ValueError('not a Huawei Share discovery record:legacy')
        if 'coapUri' in value and value['coapUri'] not in (
                f'coap://{host}/device_discover', f'coap://{host}:5684/device_discover'):
            raise ValueError('discovery address or business mismatch')
    # An idle HarmonyOS 7 phone answers discovery without the SHARE bit, yet
    # accepts Huawei Share on its advertised port. Other types must advertise it.
    if (not isinstance(caps, list) or not 1 <= len(caps) <= 4 or any(type(v) is not int or not 0 <= v < 2**32 for v in caps)
            or not (caps[0] & SHARE_CAPABILITY or kind in ('phone', 'tablet'))
            or type(value.get('mode')) is not int or value['mode'] not in (0, 1, 2, 10)):
        mode = value.get('mode')
        shape = f'mode={mode}' if type(mode) is int and 0 <= mode <= 255 else 'mode=invalid'
        if isinstance(caps, list) and len(caps) <= 4 and all(type(v) is int and 0 <= v < 2**32 for v in caps):
            shape += ';caps=' + ','.join(str(v) for v in caps)
        raise ValueError('not a Huawei Share discovery record:' + shape)
    # A mobile looking for a receiver need not be listening for file offers.
    # HBN metadata and portless queries can be observed without a TCP
    # endpoint. A bad or ambiguous port is never a reason to guess one.
    service = value.get('serviceData', '')
    if not isinstance(service, str) or len(service) > 256:
        raise ValueError('invalid discovery service data')
    identity = value.get('deviceId')
    name = value.get('devicename', 'Huawei')
    if (not isinstance(identity, str) or not 1 <= len(identity) <= 512
            or not isinstance(name, str) or not 1 <= len(name) <= 100
            or any(ord(c) < 32 or 0xd800 <= ord(c) <= 0xdfff for c in name)):
        raise ValueError('invalid discovery identity metadata')
    ports = [item[5:] for item in service.split(',') if item.startswith('port:')]
    extension = value.get('extendServiceData')
    fields = extension.split(',') if business == 0 and isinstance(extension, str) else ()
    if 'nbVer:9' in fields and any(f.startswith('summary:') for f in fields):
        # Both builds must distinguish HBN 4.2 from OpenHarmony CON replies
        # and t2stack sequenced NON packets carrying the same metadata.
        query = 'coapUri' in value
        if not confirmable and 'seqNo' in value:
            sequence = value['seqNo']
            if type(sequence) is not int or not 0 <= sequence <= 65535:
                raise ValueError('discovery address or business mismatch')
        if allow_nearby and confirmable and query:
            raise ValueError('discovery address or business mismatch')
        # Regular builds also accept unrelated summary formats. In beta,
        # reject ambiguous HBN metadata before looking at a shared port.
        valid_summary = _share_summary_shape(extension)
        hbn_non = (not confirmable and not token_size and 12 not in by_number
                   and 'seqNo' not in value and (3 in by_number or (query and valid_summary)))
        # Preserve the older portless CON picker hint. A CON with a port
        # goes through ordinary port validation and ACK handling below.
        portless_con = allow_nearby and confirmable and not query and not ports
        if (hbn_non and (allow_nearby or valid_summary)) or portless_con:
            # HBN 4.2 uses the registered Share module and deviceId for
            # connectDevice. Keep both roles out of legacy TCP matching.
            if (len(caps) != 1 or not valid_summary
                    or sum(f.startswith('nbVer:') for f in fields) != 1
                    or len(identity.encode()) >= 96 or not identity.isprintable() or not identity.strip()
                    or len(name.encode()) >= 64 or 'devicename' not in value or value.get('bData', '') != ''):
                raise ValueError('not a Huawei Share discovery record:legacy')
            _check_hbn_service_data(service)
            # When Uri-Host is absent, only the native UDP destination can
            # establish the query target. Never infer it from peer metadata.
            target = by_number.get(3)
            if target is None and allow_nearby and isinstance(destination, str):
                target = next((allowed for allowed in query_hosts
                               if destination == allowed.decode('ascii')), None)
            if query and (not include_queries or value['mode'] != 1
                          or target not in query_hosts):
                raise ValueError('discovery address or business mismatch')
            addressed = query or by_number.get(3) == local.address.encode()
            raise _DiscoveryObservation('huawei_summary_no_port' if not query and not ports else None,
                                        route=onehop.route_id(host, identity) if addressed else None,
                                        query=query, hbn=hbn_non)
    # nStackX serializes the sender's current mode even in a unicast reply.
    # A phone searching for a PC can reply in mode 1 without a service port.
    # Carry this shape only to the one-shot TCP source check below.
    sender_reply = nearby and value['mode'] == 1 and 'coapUri' not in value
    if include_queries and sender_reply and value.get('serviceData') == '':
        port = None
    elif (include_queries and not service and value['mode'] == 1 and caps[0] & SHARE_CAPABILITY
            and kind in ('phone', 'tablet') and value.get('coapUri') in (
                f'coap://{host}/device_discover', f'coap://{host}:5684/device_discover')):
        port = None
    elif len(ports) == 1 and ports[0].isascii() and ports[0].isdigit() and 1 <= int(ports[0]) <= 65535:
        port = int(ports[0])
    elif (allow_nearby and business == 0 and not service and 'coapUri' not in value
          and len(caps) == 1 and _share_summary_shape(extension)):
        raise _DiscoveryObservation('huawei_summary_no_port')
    else:
        raise ValueError('invalid or ambiguous discovery port')
    if nearby:
        # Other Nearby services (casting, etc.) are not file-sharing peers.
        # In addition to the mobile type and explicit SHARE bit above,
        # require nStackX's nested identifier and strict request/reply roles.
        if (len(identity.encode()) >= 96 or len(name.encode()) >= 64
                or 'devicename' not in value or value.get('bData', '') != ''):
            raise ValueError('invalid discovery identity metadata')
        device = json.loads(identity, object_pairs_hook=unique_json)
        udid = device.get('UDID') if isinstance(device, dict) else None
        if (not isinstance(udid, str) or not 1 <= len(udid) <= 64 or not udid.isascii()
                or not udid.isprintable() or not udid.strip()):
            raise ValueError('invalid discovery identity metadata')
        if value['mode'] == 1 and not sender_reply:
            if not include_queries or confirmable or 3 not in dict(options):
                raise ValueError('discovery address or business mismatch')
            # Requests locate the Mac. A port in one must never become an
            # outbound endpoint without a separate direct response.
            port = None
        elif 'coapUri' in value or dict(options).get(3) != local.address.encode():
            raise ValueError('discovery address or business mismatch')
        else:
            # 4.x automatic replies are CON. Newer t2stack uses NON with
            # a uint16 sequence. This is a format check, never proof of identity.
            sequence = value.get('seqNo')
            if not confirmable and (token_size or type(sequence) is not int or not 0 <= sequence <= 65535):
                raise ValueError('discovery address or business mismatch')
            if sender_reply:
                if not include_queries:
                    raise ValueError('discovery address or business mismatch')
                port = None
    # Ephemeral routing ID only: never feed this into anDrop's trusted-device IDs.
    identifier = onehop.route_id(host, identity)
    # PC + osType:2 is the Apple compatibility advertisement already emitted
    # by anDrop and Petal. Transport is not manufacturer identity. Use this
    # optional, self-reported hint only for display, never for peer trust.
    os_types = []
    if isinstance(extension, str) and len(extension) <= 256:
        os_types = [item.partition(':')[2] for item in extension.split(',') if item.partition(':')[0] == 'osType']
    brand = 'Apple' if kind == 'computer' and os_types == ['2'] else 'Huawei'
    peer = {'id': identifier, 'host': host, 'port': port, 'name': name, 'brand': brand,
            'kind': kind, 'last': time.monotonic()}
    if port is not None and getattr(sys, '_androp_vendor_beta', False) is True:
        # Only decoded send candidates carry this bit. Never retain the sequence.
        peer['legacy_seq'] = (value.get('bType') == 0 and not confirmable
                              and type(value.get('seqNo')) is int and 0 <= value['seqNo'] <= 65535)
    if legacy:
        peer['legacy'] = True
        if nearby:
            peer['nearby_coap'] = True
        if sender_reply:
            peer['nearby_check_only'] = True
        elif include_queries and value['mode'] == 1 and not confirmable:
            peer['legacy_query'] = True
            if allow_nearby and business == 0 and port is not None and 'coapUri' in value:
                peer['legacy_port_query'] = True
            elif (value.get('bType') == 0 and port is not None and 'coapUri' not in value
                  and by_number.get(3) == local.address.encode() and not token_size and 12 not in by_number
                  and 'nbVer:9' in fields and _share_summary_shape(extension)
                  and type(value.get('seqNo')) is int and 0 <= value['seqNo'] <= 65535):
                peer['sequenced_reply'] = True
        elif (allow_nearby and business == 0 and value['mode'] in (0, 10)
              and 'coapUri' not in value and by_number.get(3) == local.address.encode()
              and not token_size and 12 not in by_number):
            # Only an addressed 4.0 CON or sequenced t2stack NON can outlive
            # an overlapping current-format route. HBN NONs are hints above.
            sequence = value.get('seqNo')
            if confirmable or (type(sequence) is int and 0 <= sequence <= 65535):
                peer['legacy_direct'] = True
    return peer, confirmable, data[2:4]


def _announcement(local, port, identity, name, discovering, legacy, *, nearby=False, broadcast=False,
                  query_sequence=None, nearby_summary=None):
    # nStackX's deviceName[64] includes its terminating NUL.
    display = name[:60].encode('utf-8')[:63].decode('utf-8', errors='ignore') or 'anDrop'
    value = {'deviceId': json.dumps({'UDID': identity}, separators=(',', ':')), 'devicename': display,
             'type': 12, 'hicomversion': '', 'mode': 1 if discovering else 10, 'deviceHash': '',
             'serviceData': f'port:{port},', 'extendServiceData': 'osType:2,nbVer:9,rssi:-58,abl:8',
             'wlanIp': local, 'capabilityBitmap': [SHARE_CAPABILITY], 'bType': 0 if legacy else 5}
    if legacy:
        value['bData'] = ''
        if nearby:
            value['bType'] = NEARBY_BUSINESS
        elif nearby_summary is not None:
            # HwNearby 4.2 indexes CoAP candidates by summary. Follow its
            # 20-byte random fallback for discovery only. No measured RSSI
            # is available here, so leave the optional field absent.
            if not isinstance(nearby_summary, bytes) or len(nearby_summary) != 20:
                raise ValueError('invalid Nearby discovery summary')
            value['extendServiceData'] = f'summary:{nearby_summary.hex().upper()},osType:2,nbVer:9,abl:8'
        if not nearby and discovering and query_sequence is not None:
            value['seqNo'] = query_sequence
    else:
        value['seqNo'] = secrets.randbelow(65536)
    # nStackX's PrepareServiceDiscover includes coapUri on broadcasts,
    # including mode 10. Keep the existing non-Nearby wire format intact.
    if discovering or (nearby and broadcast):
        authority = local if legacy else local + ':5684'
        value['coapUri'] = f'coap://{authority}/device_discover'
    return json.dumps(value, separators=(',', ':'), ensure_ascii=not legacy).encode()


def advertisement(local, port, identity, name, discovering=False):
    return (b'\x42\x02' + secrets.token_bytes(4) + b'\xbd\x02device_discover\x11\x32\xff'
            + _announcement(local, port, identity, name, discovering, False))


def legacy_advertisement(local, port, identity, name, destination, discovering=False, *, broadcast=False,
                         nearby=False, query_sequence=None, nearby_summary=None, onehop_reply=False):
    """nStackX POST with Uri-Host, Uri-Path and C terminator."""
    host = str(ipaddress.IPv4Address(destination)).encode('ascii')
    length = bytes([0x30 + len(host)]) if len(host) < 13 else bytes([0x3d, len(host) - 13])
    # HBN CoapResponseService sends NON even for a unicast reply.
    # The older OpenHarmony 4.0 path uses CON and a bounded retry.
    header = b'\x50\x02' if discovering or broadcast or onehop_reply else b'\x40\x02'
    return (header + secrets.token_bytes(2) + length + host + b'\x8d\x02device_discover\xff'
            + _announcement(local, port, identity, name, discovering, True,
                            nearby=nearby, broadcast=broadcast, query_sequence=query_sequence,
                            nearby_summary=nearby_summary) + b'\0')


def place_exclusive(source, destination):
    """Darwin atomic rename with RENAME_EXCL; an existing target always wins."""
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    rename = libc.renamex_np
    rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
    if rename(os.fsencode(source), os.fsencode(destination), 0x00000004) != 0:
        raise OSError(ctypes.get_errno(), 'could not place received file')


def publish_files(staging, destination, stopped=None):
    """Publish completed files in the granted folder, retaining existing names."""
    destination = Path(destination).resolve(strict=True)
    if not destination.is_dir():
        raise ValueError('save folder unavailable')
    saved = []
    try:
        for path in sorted(staging.iterdir()):
            if stopped is not None and stopped.is_set():
                raise ValueError('receive cancelled')
            if not path.is_file() or path.is_symlink():
                raise ValueError('invalid staged receive file')
            size, digest = 0, hashlib.sha256()
            with path.open('rb') as source:
                while chunk := source.read(1024 * 1024):
                    if stopped is not None and stopped.is_set():
                        raise ValueError('receive cancelled')
                    size += len(chunk)
                    digest.update(chunk)
            mark_download(path)
            for attempt in range(10000):
                if stopped is not None and stopped.is_set():
                    raise ValueError('receive cancelled')
                target = destination / (path.name if not attempt else f'{path.stem} ({attempt}){path.suffix}')
                try:
                    place_exclusive(path, target)
                    break
                except FileExistsError:
                    continue
            else:
                raise ValueError('too many filename collisions')
            saved.append({'path': str(target), 'bytes': size, 'sha256': digest.hexdigest()})
        return saved
    except BaseException:
        for item in saved:
            Path(item['path']).unlink(missing_ok=True)
        raise


STAGING_PREFIX = '.anDrop-Huawei-'
# Protocol modules report transport loss as ValueError with these markers.
CONNECTION_MARKERS = ('deadline', 'closed', 'incomplete frame')
SEND_PHASES = {'auth_opening': 'huawei_opening', 'capabilities': 'huawei_capabilities',
               'public_key': 'huawei_public_key', 'key_challenge': 'huawei_key_challenge',
               'offer_and_channels': 'huawei_offer'}


def read_send_state(output, previous, batch):
    try:
        state = json.loads(output.read_text())
    except (OSError, ValueError, RecursionError):
        state = None
    if not isinstance(state, dict) or not state:
        # Only a fully acknowledged batch can survive an unreadable final save.
        if (previous.get('status') in ('incomplete', 'receiver_declined_or_cancelled')
                or send_done(previous, batch, require_full=True)):
            return previous
        return {'stage': previous.get('stage')}
    stage = state.get('stage')
    if not isinstance(stage, str) or stage not in SEND_PHASES:
        if 'stage' in state:
            state.pop('dfile_transfer_done_received', None)
        state['stage'] = previous.get('stage')
    return state


def send_done(state, batch, *, require_full=False):
    if (state.get('dfile_transfer_done_received') is not True
            or state.get('stage') not in (None, 'offer_and_channels')
            or state.get('status') not in (None, 'dfile_response_observed', 'dfile_batch_completed')
            or state.get('preauth_busy_signal') or 'error_type' in state or 'error_reason' in state or 'errno' in state):
        return False
    # The batch worker saves DONE + ACK just before updating its status.
    # Legacy successful workers may emit only DONE. Reject conflicting fields
    # even then, and require all evidence for a cached DONE or an abnormal exit.
    if require_full and (state.get('stage') is None or state.get('status') is None):
        return False
    for key, expected in (('receiver_accepted', True), ('dfile_done_ack_sent', True),
                          ('file_data_sent', bool(batch.size)), ('file_count', batch.count),
                          ('total_bytes', batch.size), ('data_bytes_queued', batch.size)):
        if require_full or key in state:
            value = state.get(key)
            if type(value) is not type(expected) or value != expected:
                return False
    if 'files' in state:
        files = state['files']
        if not isinstance(files, list) or len(files) != batch.count:
            return False
        for i, entry in enumerate(files, 1):
            if not isinstance(entry, dict) or type(entry.get('file_id')) is not int or entry['file_id'] != i:
                return False
    if require_full or 'batch_file_ids_queued' in state or 'batch_file_ids_done' in state:
        for key in ('batch_file_ids_queued', 'batch_file_ids_done'):
            ids = state.get(key)
            if (not isinstance(ids, list) or len(ids) != batch.count
                    or any(type(value) is not int or value != i for i, value in enumerate(ids, 1))):
                return False
    return True


def connection_lost(error_type, reason=''):
    return (error_type in ('BrokenPipeError', 'ConnectionResetError', 'ConnectionAbortedError')
            or (error_type == 'ValueError' and type(reason) is str and any(marker in reason for marker in CONNECTION_MARKERS)))


def failure_fields(error, worker=None):
    """Report the worker's original failure, before localized UI translation."""
    from engine import failure_codes, transfer_failure_fields
    if isinstance(error, subprocess.TimeoutExpired):
        return failure_codes('TimeoutError')
    fields = transfer_failure_fields(error)
    if getattr(sys, '_androp_vendor_beta', False) is not True:
        return fields
    reason = error.args[0] if type(error) is ValueError and error.args and type(error.args[0]) is str else ''
    if worker is not None:
        if worker.get('status') == 'receiver_declined_or_cancelled':
            fields['failure_kind'] = 'peer_declined'
            return fields
        if worker.get('preauth_busy_signal') is True:
            fields['failure_kind'] = 'busy'
            return fields
        # Only consume explicit failure state. A stale progress snapshot does
        # not identify the cause of a local file or subprocess error.
        if worker.get('status') == 'incomplete':
            fields = failure_codes(worker.get('error_type'), worker.get('errno'))
            reason = worker.get('error_reason')
        else:
            return {'error_type': 'OtherError', 'failure_kind': 'other'}
    if connection_lost(fields['error_type'], reason) and fields['error_type'] == 'ValueError':
        fields['failure_kind'] = 'timeout' if 'deadline' in reason else 'disconnected'
    elif reason == 'phone cancelled transfer':
        fields['failure_kind'] = 'peer_declined'
    return fields


def error_detail(error, receiving):
    from engine import transfer_error_detail, t
    if connection_lost(type(error).__name__, str(error)):
        return t('The connection to the phone was interrupted. Keep both devices on the same Wi-Fi and try again.',
                 '与手机的连接已中断。请让两台设备保持连接同一 Wi-Fi 后重试。')
    if str(error) == 'phone cancelled transfer':
        return t('The phone cancelled the transfer.', '对方已取消传输。')
    if str(error) == 'batch metadata total differs from accepted offer':
        return t('The file sizes did not match the original request. Try sending fewer files at a time.',
                 '文件总大小与最初的请求不一致。请尝试分批发送。')
    return transfer_error_detail(error, receiving=receiving)


def remove_stale_staging(destination, age=600):
    """Delete staging left by a killed engine. Receives end within 90 s, so an
    old directory with our private prefix is never in use."""
    removed = 0
    for path in Path(destination).glob(STAGING_PREFIX + '*'):
        try:
            info = path.lstat()
            if (path.is_symlink() or not path.is_dir() or info.st_uid != os.getuid()
                    or time.time() - info.st_mtime < age):
                continue
            shutil.rmtree(path)
            removed += 1
        except OSError:
            continue
    return removed


class Processes(list):
    def __init__(self):
        super().__init__(); self.stopped = threading.Event(); self.groups = set()
    def append_group(self, child):
        self.groups.add(child.pid)
        self.append(child)
    def append(self, child):
        super().append(child)
        if self.stopped.is_set() and child.poll() is None:
            child.terminate()
    def stop(self):
        self.stopped.set()
        for child in list(self):
            if child.poll() is None:
                try:
                    if child.pid in self.groups: os.killpg(child.pid, signal.SIGTERM)
                    else: child.terminate()
                except (ProcessLookupError, PermissionError):
                    # Darwin reports EPERM for a group whose only member is an
                    # unreaped zombie: the worker has already finished.
                    pass
    def close(self):
        self.stop()
        for child in self:
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                child.kill(); child.wait()
            for stream in (child.stdin, child.stdout):
                if stream:
                    try: stream.close()
                    except OSError: pass


class HuaweiRuntime:
    def __init__(self, engine, emit):
        self.engine, self.emit = engine, emit
        self.peers = {}; self.local = None; self.listener = None; self.children = None
        self.private = None; self.identity = ''; self.node_id = None; self.active = None; self.enabled = False
        self.senders = {}
        self.identity_path = IDENTITY; self.persistent = False
        self.loop = None
        self.responses = {}
        self.incoming_queries = {}
        self.awaiting_enabled = False
        self.legacy_announcement = None
        self.nearby_announcements = {}
        self.last_rejection = 0
        self.can_review_size = False
        self.pending_size = None
        self._reader_fd = None
        self._incoming = None
        self._awaiting_discovery = None
        self._legacy_pending = {}
        self._legacy_replies = {}
        self._legacy_searches = {}
        self._sequenced_replies = {}
        self._consumed_nearby_replies = {}
        self._legacy_sequence = None
        self._nearby_summary = None
        self._nearby_query_at = None
        self._nearby_scan = None
        self._nearby_publish_at = self._nearby_check_at = float('-inf')
        self._legacy_refresh_at = float('-inf')
        self._nearby_facts = {}
        self._onehop = _OneHopReceiver(PEER_LIFETIME)
        self._share_discoveries = {}
        self._hbn_discoveries = {}
        self._onehop_query = None
        self._onehop_hint = None
        self._last_busy = float('-inf')
    def nearby(self, company, *, service=None, listed=False, before_filter=False):
        # A radio observation only affects the timing of existing same-LAN
        # announcements. Never bind it to an IP, open a link or infer trust.
        if company is not None and service is not None:
            self.engine.scan_diagnostic('ble_fe35_manufacturer')
            if before_filter:
                self.engine.scan_diagnostic('ble_fe35_service_data')
        # HwNearby's AdvertiseParser accepts AdvA under either AD type.
        # Parse independently: a name/hash packet is not an AdvA fragment.
        manufacturer_roles = nearby_roles(company)
        service_roles = nearby_roles(service)
        if manufacturer_roles and service is None and not listed:
            self.engine.scan_diagnostic('ble_nearby_company_only')
        if service_roles:
            self.engine.scan_diagnostic('ble_nearby_service_adva')
        roles = tuple(dict.fromkeys(manufacturer_roles + service_roles))
        self.nearby_hints(roles)
        return roles

    def nearby_hints(self, roles):
        for role in roles:
            self.engine.scan_diagnostic('ble_nearby_' + role)
        if not roles:
            return
        self.sync_nearby_visibility()
        if not self._may_show_nearby_hints():
            return
        # A sender alone can explain why a phone is not selectable in the
        # picker. Keep it separate from receiver hints and actual recipients.
        now = time.monotonic()
        if 'sender' in roles:
            self.engine.huawei_sender_at = now
        if 'receiver' in roles:
            self.engine.brand_hints['Huawei'] = now
        if not self.enabled or self.local is None or self.listener is None:
            return
        roles = [role for role in roles if role not in self.nearby_announcements
                 or now - self.nearby_announcements[role] >= 3]
        if not roles:
            return
        self.nearby_announcements.update(dict.fromkeys(roles, now))
        # In the picker the periodic current-format packet is a query. A
        # phone opening its share sheet needs a publication from the Mac.
        if 'sender' in roles:
            self.send_datagram('broadcast', self.packet(discovering=False))
            self.send_datagram('broadcast', self.legacy_packet(str(self.local.network.broadcast_address),
                                                               discovering=False, broadcast=True))
            self.legacy_announcement = now
        if 'receiver' in roles:
            self.send_datagram('broadcast', self.packet(discovering=True))
            self._send_legacy_query(now)
        self.engine.scan_diagnostic('huawei_nearby_announce')

    def datagram(self, obj):
        if not self.enabled or not self.engine.huawei_enabled or self.local is None or obj.get('local') != self.local.address:
            return
        if obj.get('port') != DISCOVERY_PORT:
            if self.engine.discovering:
                self.engine.scan_diagnostic('huawei_other_source_port')
            return
        shape = {} if getattr(sys, '_androp_vendor_beta', False) is True else None
        try:
            data = b''
            data = base64.b64decode(obj.get('data', ''), validate=True)
            # Only an empty ACK or Reset from the original endpoint with
            # the exact Message ID stops its pending confirmation.
            if len(data) == 4 and data[:2] in (b'\x60\x00', b'\x70\x00'):
                host = obj.get('host')
                pending = self._legacy_pending.get(host) if isinstance(host, str) else None
                if pending and pending[2][2:4] == data[2:4]:
                    self._legacy_pending.pop(host)
                return
            peer, confirmable, message_id = decode_advertisement(data, obj.get('host'), self.local,
                                                                 include_queries=True, diagnostic_shape=shape,
                                                                 allow_nearby=shape is not None,
                                                                 destination=obj.get('destination'))
        except _DiscoveryObservation as observation:
            host = obj['host']
            now = time.monotonic()
            hbn_repeat = False
            if shape is not None:
                self.sync_nearby_visibility()
                if observation.hbn and observation.route is not None:
                    hbn_repeat = self._observe_hbn_discovery(data, host, now)
            if observation.query:
                query, repeated = self._share_discovery(data, now)
                if repeated and query.query_host != host:
                    return
                if not repeated:
                    self._supersede_share_queries(host)
                    query.query_host, query.route = host, observation.route
                    # Only the first copy can retire another ID's query or
                    # CON. Never touch an independently advertised port.
                    pending = self._legacy_pending.get(host)
                    if pending and pending[1] != observation.route:
                        del self._legacy_pending[host]
                    prior = self.incoming_queries.get(host)
                    if prior and prior['id'] != observation.route:
                        del self.incoming_queries[host]
            if shape is None:
                return
            if observation.args[0]:
                self._nearby_fact(observation.args[0], now)
            if not self._may_publish_nearby():
                return
            if observation.query:
                if not query.observed:
                    query.waiting_for_slot = not self._onehop.observe_public(host, observation.route, now, query.first_seen)
                    if query.waiting_for_slot:
                        return
                    query.observed = True
                if repeated and not self._onehop.can_repeat_public(host, observation.route, now):
                    return
                if self._reply_due(host, 0, now, onehop=True, peer_id=observation.route):
                    reply = self.legacy_packet(host, discovering=False, onehop_reply=True)
                    # A business-0 CON may predate public visibility. Both
                    # posts are tokenless, so ignore type and MID by skipping
                    # the four-byte header. Never rewrite a queued CON.
                    pending = self._legacy_pending.get(host)
                    if pending:
                        _, _, con, nearby, _ = pending
                        if not nearby and con[4:] != reply[4:]:
                            del self._legacy_pending[host]
                    self.send_datagram(host, reply)
                return
            if observation.route and self._current_onehop_scan(self._onehop_query, now):
                _, repeated = self._share_discovery(data, now)
                if repeated:
                    return
                self._supersede_share_queries(host, observation.route)
                changed = not self.onehop_visible()
                self._onehop.observe(host, observation.route, now)
                self._onehop_hint = (self.engine.picker_token, now)
                if changed:
                    self.engine.publish_peers()
            elif observation.hbn and observation.route and not hbn_repeat:
                self._onehop.quarantine_conflict(host, observation.route, now)
            if observation.service:
                code, receipt = self._onehop.receive(host, self.local.address, *observation.service, now)
                self._nearby_fact(code, now)
                if receipt:
                    self.send_datagram(host, receipt)
                    self._nearby_fact('huawei_onehop_receipt', now)
            return
        except (ValueError, TypeError, KeyError, RecursionError) as error:
            if str(error) == 'not a Huawei Share discovery record:legacy':
                if self.engine.discovering:
                    self.engine.scan_diagnostic('huawei_legacy_filtered')
                return
            # Bare 4-byte CoAP ACKs answer our own confirmable datagrams.
            if len(data) > 4 and time.monotonic() - self.last_rejection >= 2:
                self.last_rejection = time.monotonic()
                code = next((c for prefix, c in REJECTION_CODES if str(error).startswith(prefix)), 'malformed')
                self.emit('diagnostic', detail='huawei_discovery_rejected', phase=code, error_type=type(error).__name__)
            return
        finally:
            if shape:
                # Cap traffic across all radios and hosts, including rejected
                # datagrams. Ignore changes in sequence-number digit count.
                now = time.monotonic()
                recent = getattr(self, '_discovery_shapes', {})
                recent = {k: t for k, t in recent.items() if now - t < 60}
                key = (tuple((opt['tag'], opt['bytes']) for opt in shape['options']),
                       bool(shape['payloadBytes']), tuple(shape['fields']))
                if key not in recent and len(recent) < 6:
                    recent[key] = now
                    self._discovery_shapes = recent
                    self.emit('diagnostic', detail='huawei_discovery_shape', phase='discovery', coap_shape=shape)
        self._expire_peers(peer['last'])
        previous = self.peers.get(peer['id'])
        legacy_direct = peer.pop('legacy_direct', False)
        if peer.pop('sequenced_reply', False):
            first = self._legacy_repeat_since(self._sequenced_replies, data, peer['last'])
            if first is not None:
                # Only finish a missed first answer. Never renew the route or wake TCP.
                if previous and previous.get('unanswered_non') == hashlib.sha256(data).digest():
                    self._answer_discovery(peer, previous, confirmable, legacy_query=True, search_started=first)
                return
            peer['unanswered_non'] = hashlib.sha256(data).digest()
        if peer.pop('legacy_port_query', False):
            first = self._legacy_repeat_since(self._legacy_searches, data, peer['last'])
            if first is not None:
                # A current-format route can cover the same endpoint. Answer
                # the NON without refreshing the route or waking TCP.
                if peer['last'] - first < PEER_LIFETIME and self._can_repeat_legacy_search(peer, previous):
                    self._answer_discovery(peer, previous, confirmable, legacy_query=previous.get('legacy', False),
                                           search_started=first)
                return
        if legacy_direct and self._legacy_repeat_since(self._legacy_replies, data, peer['last']) is not None:
            # A retransmission can require an ACK even after its route was
            # superseded. It cannot refresh a peer or cancel a newer query.
            if confirmable:
                self.send_datagram(peer['host'], b'\x60\x00' + message_id)
            return
        waiting = self._awaiting_discovery
        if (waiting and waiting.host == peer['host'] and waiting.legacy_started is not None
                and peer.get('legacy_seq') and not peer.get('legacy_query')):
            # Only an addressed NON can answer this stream's refresh.
            # Keep the idle replies out of the picker and reply scheduler.
            if legacy_direct and peer['port'] is not None and self._valid_legacy_refresh(waiting, peer):
                # Keep the existing discovery path responsive. Resolve
                # this fallback at the deadline, after competing replies.
                previous_response = waiting.legacy_response
                if previous_response is None:
                    waiting.legacy_response = peer
                elif any(peer[key] != previous_response[key] for key in ('id', 'kind', 'port')):
                    waiting.legacy_blocked = True
            return
        legacy = peer.get('legacy', False)
        nearby = peer.get('nearby_coap', False)
        if nearby:
            self._nearby_fact('huawei_nearby_coap_seen', peer['last'])
            if peer['port'] is None and not self._may_publish_nearby():
                # Never turn a public search into an inbound invitation while
                # asleep, restricted to trusted senders or otherwise paused.
                self.sync_nearby_visibility()
                return
            check_only = peer.pop('nearby_check_only', False)
            if peer['port'] is not None or check_only:
                # A direct response to the TCP source check is one-shot.
                # It can neither create nor refresh a send route. Even when
                # the phone is searching, only its direct response qualifies.
                if not confirmable:
                    self._nearby_fact('huawei_nearby_coap_non', peer['last'])
                # The validated datagram includes wlanIp, MID and payload.
                # A copy can outlive its listener but cannot answer a second
                # TCP check or become a picker route. Never renew its expiry.
                key = hashlib.sha256(data).digest()
                if key in self._consumed_nearby_replies:
                    if confirmable and self._may_publish_nearby():
                        self.send_datagram(peer['host'], b'\x60\x00' + message_id)
                    return
                waiting = self._awaiting_discovery
                if (waiting and waiting.host == peer['host'] and waiting.check_started is not None
                        and not waiting.event.is_set() and self._may_publish_nearby()
                        and 0 <= peer['last'] - waiting.check_started < DISCOVERY_GRACE):
                    self._consumed_nearby_replies[key] = peer['last']
                    if len(self._consumed_nearby_replies) > 64:
                        self._consumed_nearby_replies.pop(next(iter(self._consumed_nearby_replies)))
                    self._supersede_share_queries(peer['host'], peer['id'])
                    waiting.response = dict(peer, port=None)
                    waiting.event.set()
                    if confirmable:
                        self.send_datagram(peer['host'], b'\x60\x00' + message_id)
                    self._nearby_fact('huawei_nearby_coap_confirmed', peer['last'])
                    return
                if check_only:
                    return
                # Only a direct reply while actively searching can add
                # a Nearby target. Never replace a current route, or list a
                # second identity/port from one IP within its current lease.
                if (not self._nearby_picker_active() or self._nearby_query_at is None
                        or self._nearby_scan is not self.engine.picker_token
                        or not 0 <= peer['last'] - self._nearby_query_at < PEER_LIFETIME
                        or any(p['host'] == peer['host'] and peer['last'] - p['last'] < PEER_LIFETIME
                               and (not p.get('nearby_coap') or p['id'] != peer['id'] or p['port'] != peer['port'])
                               for p in self.peers.values())):
                    return
                peer['nearby_scan'] = self._nearby_scan
        removed_fallback = False
        if not nearby or peer['port'] is None:
            for key, item in list(self.peers.items()):
                if item['host'] != peer['host']:
                    continue
                if item.get('nearby_coap'):
                    if peer['port'] is not None:
                        self.peers.pop(key)
                elif key != peer['id']:
                    # A new sender retires the saved reply on either side of
                    # the switch. Leave independently advertised routes alone.
                    if item.get('legacy_fallback'):
                        del self.peers[key]
                        removed_fallback = True
                    else:
                        item.pop('legacy_reply', None)
                        legacy_direct = False
        self._supersede_share_queries(peer['host'], peer['id'])
        legacy_query = peer.pop('legacy_query', False)
        pending = self._legacy_pending.get(peer['host'])
        if pending and (not legacy_query or pending[1] != peer['id'] or pending[3] != nearby):
            self._legacy_pending.pop(peer['host'], None)
        query_only = peer['port'] is None
        if query_only:
            # Isolated from outgoing endpoints. Portless packets cannot extend
            # an existing send route or become a selectable/trusted device.
            prior = self.incoming_queries.get(peer['host'])
            self.incoming_queries[peer['host']] = peer
            if len(self.incoming_queries) > 64:
                self.incoming_queries.pop(min(self.incoming_queries, key=lambda k: self.incoming_queries[k]['last']))
            if self.engine.discovering:
                self.engine.scan_diagnostic('huawei_query_only')
                if removed_fallback:
                    self.engine.publish_peers()
            elif prior is None or peer['last'] - prior['last'] >= PEER_LIFETIME:
                self.emit('diagnostic', detail='huawei_query_only', phase='discovery')
        elif not legacy or previous is None or previous.get('legacy'):
            self.peers[peer['id']] = peer
            if (previous is None or previous['port'] != peer['port']
                    or previous.get('legacy', False) != legacy):
                self.emit('diagnostic', detail='huawei_peer_discovered', phase='discovery')
        elif ('unanswered_non' in peer and previous['port'] == peer['port']
              and previous['kind'] == peer['kind']):
            # The current route wins. Keep only the missed answer, never a fallback.
            previous['unanswered_non'] = peer['unanswered_non']
        elif legacy_direct:
            # The lookup ID binds host and deviceId. Keep one complete reply
            # for the same endpoint, without refreshing or moving the primary.
            if peer['port'] == previous['port'] and peer['kind'] == previous['kind']:
                previous['legacy_reply'] = peer
            else:
                previous.pop('legacy_reply', None)
        if len(self.peers) > 64:
            self.peers.pop(min(self.peers, key=lambda k: self.peers[k]['last']))
        wakes_tcp = waiting is not None and waiting.host == peer['host']
        if wakes_tcp:
            waiting.event.set()
        if confirmable:
            self.send_datagram(peer['host'], b'\x60\x00' + message_id)
        # The direct reply already supplies the waiting TCP stream's route.
        # Reserve the extra publication for independent discovery activity.
        allow_extra = not (wakes_tcp and legacy_direct and not self._nearby_picker_active())
        self._answer_discovery(peer, previous, confirmable, legacy_query, allow_extra=allow_extra)
        if self.engine.discovering and not query_only:
            if legacy:
                self.engine.scan_diagnostic('huawei_legacy_peer')
            self.engine.publish_peers()

    def _can_repeat_legacy_search(self, peer, previous):
        if (not previous or previous.get('nearby_coap') or not self._may_publish_nearby()
                or previous['port'] != peer['port'] or previous['kind'] != peer['kind']):
            return False
        host, route, now = peer['host'], peer['id'], peer['last']
        # A current-format announcement and a legacy search can coexist at
        # one IP. Do not answer across formats if another ID owns a route.
        if any(p['host'] == host and p['id'] != route and not (previous.get('legacy') and p.get('legacy'))
               for p in self.peers.values()):
            return False
        pending = self._legacy_pending.get(host)
        if pending and (pending[1] != route or pending[3]):
            return False
        query = self.incoming_queries.get(host)
        if query and query['id'] != route and now - query['last'] < PEER_LIFETIME:
            return False
        return not any(entry.query_host == host and entry.route != route and now - entry.first_seen < PEER_LIFETIME
                       for entry in self._share_discoveries.values())

    def _answer_discovery(self, peer, previous, confirmable, legacy_query, *, search_started=None, allow_extra=True):
        legacy = peer.get('legacy', False)
        nearby = peer.get('nearby_coap', False)
        query_only = peer['port'] is None
        # Allow the modern response even if the same phone just requested the older format.
        business = NEARBY_BUSINESS if nearby else (0 if legacy else 5)
        public_endpoint = business == 0 and not query_only and self._may_publish_nearby()
        if (self.listener is not None and self.active is None and not self.engine.busy
                and (not nearby or self._may_publish_nearby())
                and not (nearby and not confirmable and not query_only)
                and self._reply_due(peer['host'], business, peer['last'],
                                    peer_id=peer['id'] if public_endpoint else None, allow_extra=allow_extra)):
            # Always answer as a receiver (PUBLISH_MODE_PROACTIVE): phones do not
            # list a mode-1 discoverer, even while our own recipient picker is open.
            if legacy:
                reply = self.legacy_packet(peer['host'], discovering=False, nearby=nearby)
                self.send_datagram(peer['host'], reply)
                self.peers.get(peer['id'], {}).pop('unanswered_non', None)
                if nearby:
                    self._nearby_fact('huawei_nearby_coap_sent', peer['last'])
                if getattr(sys, '_androp_vendor_beta', False) is True and legacy_query:
                    # Some senders send only one NON query. Retry the CON
                    # publication once on loss, within the same peer lease.
                    due = peer['last'] + 2 + secrets.randbelow(1001) / 1000
                    # A later direct reply may outlive the original search.
                    # Include the scheduler's late allowance in the deadline.
                    if search_started is None or due + LEGACY_RETRY_GRACE < search_started + PEER_LIFETIME:
                        self._legacy_pending[peer['host']] = (due, peer['id'], reply, nearby,
                                                             self._may_publish_nearby())
                        if len(self._legacy_pending) > 64:
                            self._legacy_pending.pop(next(iter(self._legacy_pending)))
                if self.engine.discovering:
                    self.engine.scan_diagnostic('huawei_legacy_reply')
                elif previous is None and not query_only:
                    self.emit('diagnostic', detail='huawei_legacy_reply', phase='discovery')
            else:
                self.send_datagram(peer['host'], self.packet(discovering=False))

    def _supersede_share_queries(self, host, route=None):
        # Remember supersession even after a one-shot TCP query is consumed.
        # A matching picker response can coexist with an active public route.
        # New activity on this host also retires any deferred unicast answer.
        for peer in self.peers.values():
            if peer['host'] == host:
                peer.pop('unanswered_non', None)
        for entry in self._share_discoveries.values():
            if entry.query_host == host and (not entry.observed or entry.route != route):
                entry.query_host = None

    @staticmethod
    def _legacy_repeat_since(history, data, now):
        # The source, MID and payload identify a copy. Keep suppressing it
        # until a full quiet interval, but date replies from the first copy.
        key = hashlib.sha256(data).digest()
        prior = history.pop(key, None)
        repeated = prior is not None and 0 <= now - prior[1] < PEER_LIFETIME
        first = prior[0] if repeated else now
        history[key] = first, now
        if len(history) > 128:
            history.pop(next(iter(history)))
        return first if repeated else None

    def _share_discovery(self, data, now):
        # A delayed copy must not retire a newer sender or reopen a picker
        # route. The validated bytes include the source (wlanIp), MID and
        # payload. A new MID or a different device reusing it is independent.
        self._share_discoveries = {key: entry for key, entry in self._share_discoveries.items()
                                   if 0 <= now - entry.first_seen < PEER_LIFETIME}
        key = hashlib.sha256(data).digest()
        if key in self._share_discoveries:
            return self._share_discoveries[key], True
        # Bound the history independently of service receipts and TCP peers.
        if len(self._share_discoveries) >= 128:
            self._share_discoveries.pop(next(iter(self._share_discoveries)))
        entry = self._share_discoveries[key] = _ShareDiscovery(now)
        return entry, False

    def _reply_due(self, host, business, now, *, onehop=False, peer_id=None, allow_extra=True):
        key = host, business
        prior = self.responses.get(key)
        other_at = None
        if prior:
            same_format = onehop == prior.onehop
            last = prior.started if same_format else prior.other_at
            if last is not None and now - last < 2:
                return False
            if now - prior.started < 2:
                # A public endpoint with the same advertised identity can
                # receive both formats without extending the shared interval.
                if not allow_extra or peer_id is None or peer_id != prior.peer_id:
                    return False
                prior.other_at = now
                return True
            other_at = prior.other_at if same_format else prior.started
        self.responses[key] = _DiscoveryReplies(now, onehop, peer_id, other_at)
        if len(self.responses) > 64:
            self.responses.pop(min(self.responses, key=lambda entry: self.responses[entry].started))
        return True

    def send_datagram(self, host, data):
        self.emit('huawei_datagram', host=host, data=base64.b64encode(data).decode())
    def packet(self, discovering=None):
        discovering = self.engine.discovering if discovering is None else discovering
        return advertisement(self.local.address, self.port, self.identity, self.engine.name, discovering)
    def legacy_packet(self, destination, discovering, *, broadcast=False, nearby=False, onehop_reply=False):
        # Newer nStackX suppresses automatic replies to a bType 0 broadcast
        # without seqNo. Reuse the existing query, without another broadcast.
        sequence = None
        if discovering and not nearby and getattr(sys, '_androp_vendor_beta', False) is True:
            sequence = secrets.randbelow(65536) if self._legacy_sequence is None else (self._legacy_sequence + 1) % 65536
            self._legacy_sequence = sequence
        # Keep the discovery key consistent across broadcasts and replies
        # for this listener. It is never a credential or a trusted device ID.
        include_summary = not nearby and self._may_publish_nearby()
        if include_summary and self._nearby_summary is None:
            self._nearby_summary = secrets.token_bytes(20)
        return legacy_advertisement(self.local.address, self.port, self.identity, self.engine.name,
                                    destination, discovering, broadcast=broadcast, nearby=nearby,
                                    nearby_summary=self._nearby_summary if include_summary else None,
                                    query_sequence=sequence, onehop_reply=onehop_reply)
    def _nearby_fact(self, code, now):
        if self.engine.discovering:
            self.engine.scan_diagnostic(code)
        elif now - self._nearby_facts.get(code, float('-inf')) >= 60:
            self._nearby_facts[code] = now
            self.emit('diagnostic', detail=code, phase='discovery')
    def _may_publish_nearby(self):
        return (getattr(sys, '_androp_vendor_beta', False) is True and self.enabled
                and not self.awaiting_enabled
                and self.engine.huawei_enabled and self.engine.scan_enabled and self.listener is not None
                and not self.engine.trusted_only and not self.engine._observer_sleep
                and not self.engine.busy and self.active is None)

    def _nearby_picker_active(self):
        return (self.engine.discovering and self.engine.scan_enabled and self.engine.huawei_enabled
                and not self.engine._observer_sleep and self.engine.picker_token is not None)

    def _may_show_nearby_hints(self):
        return (self._nearby_picker_active() and not self.engine.trusted_only
                and not self.engine.busy and self.active is None)

    def _send_legacy_query(self, now):
        # HBN rejects business 3. Only an actual public business-0 search
        # in this picker can open the observation window for its reply.
        scan = self.engine.picker_token if self._may_publish_nearby() and self._nearby_picker_active() else None
        self.send_datagram('broadcast', self.legacy_packet(str(self.local.network.broadcast_address),
                                                           discovering=True))
        if (scan is not None and scan is self.engine.picker_token
                and self.engine.discovering and self._may_publish_nearby()):
            self._onehop_query = (scan, now)

    def _current_onehop_scan(self, observation, now):
        if not observation or not self._nearby_picker_active():
            return False
        scan, seen = observation
        return scan is self.engine.picker_token and 0 <= now - seen < PEER_LIFETIME

    def onehop_visible(self):
        return self._may_publish_nearby() and self._current_onehop_scan(self._onehop_hint, time.monotonic())

    def sync_nearby_visibility(self):
        # A picker can remain open while the Bluetooth scanner restarts.
        # LAN requests have their own generation and expire on sleep/close.
        if not self._may_show_nearby_hints():
            self.engine.brand_hints.pop('Huawei', None)
            self.engine.huawei_sender_at = None
            self.nearby_announcements.clear()
        if self._onehop_query and (not self._nearby_picker_active()
                                   or self._onehop_query[0] is not self.engine.picker_token):
            self._onehop.close_picker()
            self._onehop_query = self._onehop_hint = None
        if not self._nearby_picker_active() or self._nearby_scan is not self.engine.picker_token:
            self._nearby_query_at = self._nearby_scan = None
            for key, peer in list(self.peers.items()):
                if peer.get('nearby_coap'):
                    del self.peers[key]
        if self._may_publish_nearby():
            return
        self._onehop.clear()
        for query in self._share_discoveries.values():
            if query.waiting_for_slot:
                # A public attempt belongs to the visibility window that admitted it.
                query.query_host = None
                query.waiting_for_slot = False
        self._onehop_query = self._onehop_hint = None
        self._nearby_publish_at = float('-inf')
        self._hbn_discoveries = {key: (None, at) for key, (_, at) in self._hbn_discoveries.items()}
        if self._awaiting_discovery is not None:
            self._awaiting_discovery.legacy_blocked = True
        for host, (_, _, _, nearby, public) in list(self._legacy_pending.items()):
            if nearby or public:
                del self._legacy_pending[host]
        for host, query in list(self.incoming_queries.items()):
            if query.get('nearby_coap'):
                del self.incoming_queries[host]

    def _check_nearby_source(self, waiting):
        # A phone can select our proactive publication without having sent
        # a discovery request of its own. Query only that kernel TCP source,
        # only after our own recent publication and inside the original grace.
        now = time.monotonic()
        if (not self._may_publish_nearby() or not _lan_source(waiting.host, self.local)
                or not 0 <= now - self._nearby_publish_at < PEER_LIFETIME
                or now - self._nearby_check_at < 3):
            return
        self._nearby_check_at = waiting.check_started = now
        self.send_datagram(waiting.host, self.legacy_packet(waiting.host, discovering=True, nearby=True))
        self._nearby_fact('huawei_nearby_coap_check', now)

    def _may_refresh_legacy(self, now):
        return (self._may_publish_nearby() and self.legacy_announcement is not None
                and 0 <= now - self.legacy_announcement < PEER_LIFETIME
                and 0 <= now - self._nearby_publish_at < PEER_LIFETIME)

    def _valid_legacy_refresh(self, waiting, peer):
        now = time.monotonic()
        return (not waiting.legacy_blocked and self._may_refresh_legacy(now)
                and waiting.legacy_started <= peer['last'] < waiting.check_started + DISCOVERY_GRACE
                and peer['last'] <= now
                and not any(entry.query_host == waiting.host and entry.route != peer['id']
                            and 0 <= now - entry.first_seen < PEER_LIFETIME
                            for entry in self._share_discoveries.values()))

    def _retry_legacy(self, now):
        self.sync_nearby_visibility()
        for host, (due, identity, packet, nearby, public) in list(self._legacy_pending.items()):
            if now < due:
                continue
            del self._legacy_pending[host]
            if (now - due > LEGACY_RETRY_GRACE or not self.enabled or not self.engine.huawei_enabled
                    or self.engine.busy or self.active is not None or self.listener is None):
                continue
            if public and not nearby:
                # The public name can change even without another query.
                # A retry must preserve the original MID and payload together.
                current = _announcement(self.local.address, self.port, self.identity, self.engine.name,
                                        discovering=False, legacy=True, nearby_summary=self._nearby_summary)
                if not packet.endswith(b'\xff' + current + b'\0'):
                    continue
            for peer in (self.incoming_queries.get(host), self.peers.get(identity)):
                if (peer and peer.get('legacy') and peer.get('nearby_coap', False) == nearby
                        and peer['id'] == identity and peer['host'] == host
                        and now - peer['last'] < PEER_LIFETIME):
                    self.send_datagram(host, packet)
                    break
    def announce(self):
        self.send_datagram('broadcast', self.packet())
        self.send_datagram('multicast', self.packet())
        # Keep answering senders even while looking for receivers. Legacy
        # nStackX reports proactive publications but suppresses passive queries.
        now = time.monotonic()
        self._retry_legacy(now)
        if self.legacy_announcement is None or now - self.legacy_announcement >= 3:
            self.legacy_announcement = now
            self.send_datagram('broadcast', self.legacy_packet(str(self.local.network.broadcast_address),
                                                               discovering=False, broadcast=True))
        if self._may_publish_nearby() and now - self._nearby_publish_at >= 3:
            self._nearby_publish_at = now
            self.send_datagram('broadcast', self.legacy_packet(str(self.local.network.broadcast_address),
                                                               discovering=False, broadcast=True, nearby=True))
            self._nearby_fact('huawei_nearby_coap_publish', now)
        if self.engine.discovering:
            self._send_legacy_query(now)
            self.engine.scan_diagnostic('huawei_legacy_query')
            if getattr(sys, '_androp_vendor_beta', False) is True:
                self.engine.scan_diagnostic('huawei_legacy_query_seq')
            if (getattr(sys, '_androp_vendor_beta', False) is True and self.enabled
                    and self._nearby_picker_active() and self.listener is not None
                    and not self.engine.busy and self.active is None
                    and (self._nearby_query_at is None or self._nearby_scan is not self.engine.picker_token
                         or now - self._nearby_query_at >= 3)):
                self.send_datagram('broadcast', self.legacy_packet(str(self.local.network.broadcast_address),
                                                                   discovering=True, nearby=True))
                self._nearby_query_at = now
                self._nearby_scan = self.engine.picker_token
                self._nearby_fact('huawei_nearby_coap_sent', now)
        else:
            self._nearby_query_at = None
            self._nearby_scan = None

    def _expire_peers(self, now):
        if self._consumed_nearby_replies:
            self._consumed_nearby_replies = {k: at for k, at in self._consumed_nearby_replies.items()
                                             if 0 <= now - at < PEER_LIFETIME}
        for key, peer in list(self.peers.items()):
            if now - peer['last'] >= PEER_LIFETIME:
                reply = peer.get('legacy_reply')
                query = self.incoming_queries.get(peer['host'])
                if (reply and 0 <= now - reply['last'] < PEER_LIFETIME
                        and not (query and query['id'] != key and now - query['last'] < PEER_LIFETIME)):
                    reply['legacy_fallback'] = True
                    self.peers[key] = reply
                else:
                    del self.peers[key]

    def visible_peers(self):
        now = time.monotonic()
        self._expire_peers(now)
        self.incoming_queries = {k: p for k, p in self.incoming_queries.items() if now - p['last'] < PEER_LIFETIME}
        self.peers = {k: p for k, p in self.peers.items()
                      if not p.get('nearby_coap') or (
                          self._nearby_picker_active() and p['nearby_scan'] is self.engine.picker_token)}
        return [{k: p[k] for k in ('id', 'name', 'brand', 'kind')} for p in self.peers.values()]
    def cancel(self):
        self.cancel_receive()
        for children in self.senders.values():
            children.stop()
    def cancel_receive(self):
        if self.active:
            self.active.stop()
        if self.pending_size:
            _, _, decision = self.pending_size
            if not decision.done(): decision.set_result(None)
        session = self.engine.session
        if session and session.get('protocol') == 'huawei':
            future = self.engine.decisions.get(session['id'])
            if future is not None and not future.done(): future.set_result(False)

    def _close_listener(self, *, keep_queued=False):
        self._onehop.clear()
        self._share_discoveries.clear()
        self._hbn_discoveries.clear()
        for key, peer in list(self.peers.items()):
            peer.pop('legacy_reply', None)
            peer.pop('unanswered_non', None)
            if peer.get('legacy_fallback'):
                del self.peers[key]
        self._onehop_query = self._onehop_hint = None
        self._legacy_pending.clear()
        self._legacy_sequence = None
        self._nearby_summary = None
        self._nearby_query_at = None
        self._nearby_scan = None
        self._nearby_publish_at = self._nearby_check_at = float('-inf')
        # A failed accept can rebind immediately. Retire its queued opening
        # and always retire a discovery wait tied to this listener. An active
        # transfer already owns its stream.
        if (self._incoming and self.active is None and not self._incoming.cancelling()
                and (not keep_queued or self._awaiting_discovery is not None)):
            self._incoming.cancel()
        if self._awaiting_discovery:
            self._awaiting_discovery.check_started = None
            self._awaiting_discovery.response = None
            self._awaiting_discovery = None
        if self._reader_fd is not None:
            self.loop.remove_reader(self._reader_fd)
            self._reader_fd = None
        if self.children:
            self.children.close()
        self.children = self.listener = None

    def _accept_ready(self, listener):
        # The main socket is stable across rejected offers and disconnects.
        # Only the accepted stream belongs to a single handshake.
        if listener is not self.listener:
            return
        try:
            stream = listener.accept_stream()
        except (BlockingIOError, InterruptedError, ConnectionAbortedError):
            return
        except OSError as error:
            self.enabled = False
            self._close_listener()
            self.emit('diagnostic', detail='huawei_runtime_stopped', phase='connect', **failure_fields(error))
            return
        if (not self.enabled or not self.engine.huawei_enabled or self.engine.busy or self.active
                or (self._incoming and not self._incoming.done() and not self._incoming.cancelling())):
            stream.close()
            if (self.engine.busy or self.active or self._incoming) and time.monotonic() - self._last_busy >= 2:
                self._last_busy = time.monotonic()
                self.emit('diagnostic', detail='huawei_incoming_rejected', phase='busy')
            return
        children = Processes()
        children.append(stream)
        task = self.engine.launch(self.receive(stream, children, accepted_listener=listener))
        self._incoming = task

        def finished(completed):
            # Cancellation can precede the coroutine's first instruction.
            if not children.stopped.is_set():
                children.close()
            if self._incoming is completed:
                self._incoming = None
            if not completed.cancelled() and (error := completed.exception()) is not None:
                self.emit('diagnostic', detail='huawei_incoming_rejected', phase='connect', **failure_fields(error))
        task.add_done_callback(finished)

    async def _stop_incoming(self):
        task = self._incoming
        if task and not task.done():
            self.cancel_receive()
            if not task.cancelling():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _retire_discovery_link(self):
        self.enabled = False
        self.emit('huawei_discovery', enabled=False)
        self._close_listener()
        self.cancel()
        await self._stop_incoming()
        self.peers.clear()
        self.incoming_queries.clear()
        self._legacy_replies.clear()
        self._legacy_searches.clear()
        self._sequenced_replies.clear()
        self._consumed_nearby_replies.clear()
        self.responses.clear()
        self.legacy_announcement = None
        self.nearby_announcements.clear()
        self._legacy_refresh_at = float('-inf')
        self.engine.brand_hints.pop('Huawei', None)
        self.engine.huawei_sender_at = None
        self.local = None
        if self.engine.discovering:
            self.engine.publish_peers()

    async def run(self):
        self.loop = asyncio.get_running_loop()
        retry_delay = 1
        failure_reported = False
        try:
            while True:
                addresses = None
                try:
                    addresses = await asyncio.to_thread(interfaces)
                    current = next((a for a in addresses if a.interface == 'en0'), None)
                    if current is None and getattr(sys, '_androp_vendor_beta', False) is True:
                        current = await asyncio.to_thread(huawei_wifi_link, addresses)
                    changed = self.local is not None and self.local != current
                    opening = (self.engine.huawei_enabled and current is not None and not changed
                               and self.listener is None)
                    if opening:
                        self.local = current
                        await self.open_listener()
                    # Either await can run configure. Retire a revoked listener before registration.
                    allowed = self.engine.huawei_enabled
                    if not allowed or current is None or changed:
                        self.enabled = False
                        if (allowed and current is None and not failure_reported
                                and getattr(sys, '_androp_vendor_beta', False) is True):
                            self.emit('diagnostic', detail='huawei_runtime_stopped', phase='discovery',
                                      failure_kind='address_unavailable')
                            failure_reported = True
                        await self._retire_discovery_link()
                        await asyncio.sleep(1)
                        continue
                    self.local = current
                    if opening and self.listener.stdout:
                        fd = self.listener.fileno()
                        self.loop.add_reader(fd, self._accept_ready, self.listener)
                        self._reader_fd = fd
                    self.enabled = True
                    self.emit('huawei_discovery', enabled=True, interface=current.interface,
                              address=current.address, netmask=str(current.network.netmask))
                    if not self.engine.busy and self.active is None:
                        self.announce()
                    if self.engine.discovering:
                        self.engine.publish_peers()
                    retry_delay = 1
                    failure_reported = False
                except (OSError, subprocess.SubprocessError) as error:
                    # A transient interface/listener failure must not disable
                    # Huawei discovery until the application is restarted.
                    self.enabled = False
                    # A transient poll error can overtake a successful accept.
                    # With discovery disabled, receive() can only use an
                    # already validated, unexpired route for the TCP source.
                    transient_poll = addresses is None and isinstance(
                        error, (BlockingIOError, InterruptedError, TimeoutError, subprocess.TimeoutExpired))
                    fallback = self.local is not None and self.local.interface != 'en0'
                    if fallback:
                        await self._retire_discovery_link()
                    else:
                        self._close_listener(keep_queued=transient_poll)
                    # Discovery is independent of an active outgoing transfer.
                    # A failed interface query must not kill its worker or approval.
                    if not failure_reported:
                        self.emit('diagnostic', detail='huawei_runtime_stopped', phase='discovery', **failure_fields(error))
                        if not fallback:
                            self.emit('huawei_discovery', enabled=False)
                        failure_reported = True
                    await asyncio.sleep(retry_delay)
                    retry_delay = min(30, retry_delay * 2)
                    continue
                await asyncio.sleep(1)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.emit('diagnostic', detail='huawei_runtime_stopped', phase='discovery', **failure_fields(error))
        finally:
            # Stop listeners before reporting: the host pipe may already be gone
            # (BrokenPipeError), which must not leave an orphaned nc listener.
            self.enabled = False
            self.cancel()
            self._close_listener()
            await self._stop_incoming()
            try:
                self.emit('huawei_discovery', enabled=False)
            except (BrokenPipeError, ValueError, OSError):
                pass
    async def open_listener(self):
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        self.receiver = protocol('huawei-receive-probe')
        self.channels = protocol('huawei-receive-channels')
        if self.private is None:
            try:
                self.private = await asyncio.to_thread(self.receiver.auth.load_identity_key, self.identity_path)
                self.persistent = True
            except (OSError, ValueError, TypeError) as error:
                # Still usable with Everyone visibility; phones just forget this Mac.
                self.emit('diagnostic', detail='huawei_identity_unavailable', **failure_fields(error))
                self.private = await asyncio.to_thread(rsa.generate_private_key, public_exponent=65537, key_size=2048)
                self.persistent = False
        public = self.private.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
        self.identity = self.receiver.auth.protocol_v2_identity(public)
        self.node_id = self.receiver.auth.meta_node_id(public)
        self.children = Processes()
        self.listener = TCPListener(self.local.address)
        self.port = self.listener.port
        self.responses.clear()
        self.nearby_announcements.clear()
        self.legacy_announcement = None
        self.children.append(self.listener)
    async def approval(self, session, result):
        if self.engine.busy or not self.engine.huawei_enabled:
            return False
        session['count'] = result['accepted_file_count']
        self.engine.session = session; self.engine.read_state()
        return await self.engine.approve_receive(session, {'totalSize': result['accepted_total_bytes'], 'fileName': 'Files'})
    def decide_size(self, obj):
        if not self.pending_size:
            return
        session, token, decision = self.pending_size
        if (obj.get('id') == session['id'] and obj.get('prompt') == token
                and type(obj.get('accept')) is bool and not decision.done()):
            decision.set_result(obj['accept'])
    async def review_size(self, session, children, review, original, revised):
        # The initial notification, a trusted-device preference, or a stale
        # button from another request must never approve a different budget.
        def current():
            return (self.engine.session is session and self.active is children
                    and not children.stopped.is_set() and self.engine.huawei_enabled
                    and self.engine.may_receive(session['central'], session.get('device_identifier')))
        if not current():
            return 'cancelled'
        if not self.can_review_size or self.pending_size is not None:
            return 'unavailable'
        token = uuid.uuid4().hex
        decision = asyncio.get_running_loop().create_future()
        self.pending_size = session, token, decision
        def log(outcome):
            self.emit('diagnostic', detail='huawei_size_review', transfer_id=session['id'],
                      phase='receive_metadata', **dict(review, review_outcome=outcome))
        try:
            # Trusted senders may not have produced an initial request event.
            # Supply the matching count and original budget before opening UI.
            self.engine.update(session, 'transferring', count=session['count'], total=original)
            log('requested')
            self.emit('huawei_size_request', id=session['id'], prompt=token,
                      count=session['count'], original=original, revised=revised)
            try:
                accepted = await asyncio.wait_for(decision, 25)
            except TimeoutError:
                outcome = 'timeout'
            else:
                if accepted is None or not current():
                    outcome = 'cancelled'
                else:
                    outcome = 'accepted' if accepted else 'declined'
            log(outcome)
            if outcome == 'accepted':
                # The worker's first post-check save must publish the revised
                # denominator even when it occurs within the throttle window.
                session.pop('last_progress', None)
            return outcome
        finally:
            self.pending_size = None
            self.emit('huawei_size_closed', id=session['id'], prompt=token)
    def _incoming_candidates(self, host):
        self.visible_peers()
        candidates = [p for p in self.peers.values() if host == p['host']]
        if not candidates and host in self.incoming_queries:
            candidates.append(self.incoming_queries.pop(host))
        if candidates:
            self._legacy_pending.pop(host, None)
        return candidates

    def _observe_hbn_discovery(self, data, host, now):
        # Keep diagnostics independent of routing and OneHop receipts.
        history = self._hbn_discoveries
        key = hashlib.sha256(data).digest()
        self._hbn_discoveries = history = {
            k: entry for k, entry in history.items() if 0 <= now - entry[1] < PEER_LIFETIME}
        repeated = key in history
        if key not in history:
            if len(history) >= 64:
                history.pop(next(iter(history)))
            history[key] = (host if self._may_publish_nearby() else None, now)
        return repeated

    def _has_hbn_discovery(self, host):
        # Only correlate the two transport sources for diagnostics. The UDP
        # observation carries no TCP endpoint or authenticated device identity.
        now = time.monotonic()
        return self._may_publish_nearby() and any(source == host and 0 <= now - at < PEER_LIFETIME
                                                 for source, at in self._hbn_discoveries.values())

    async def receive(self, process, children, *, accepted_listener=None):
        # Capture the owner at accept time, including before the first task turn.
        if accepted_listener is None:
            accepted_listener = self.listener
        # Kernel TCP source must be a currently discovered LAN peer; payload fields
        # cannot redirect this session to a different host.
        try:
            host = process.peer_address()
        except OSError as error:
            if getattr(sys, '_androp_vendor_beta', False) is True:
                self.emit('diagnostic', detail='huawei_incoming_rejected', phase='connect', **failure_fields(error))
            children.close(); return
        candidates = self._incoming_candidates(host)
        if (not candidates and self.enabled and not self.engine.busy and self.engine.huawei_enabled
                and _lan_source(host, self.local)):
            # Do not read the opening, send an ACK, or trust a source based
            # on the TCP address alone. Wait once for a validated datagram.
            waiting = self._awaiting_discovery = _DiscoveryWait(host, asyncio.Event())
            listener, local = self.listener, self.local
            deadline = asyncio.timeout(DISCOVERY_GRACE)
            try:
                async with deadline:
                    self._check_nearby_source(waiting)
                    now = time.monotonic()
                    if waiting.check_started is not None and self._may_refresh_legacy(now):
                        # Let the existing unicast check and passive discovery
                        # finish first, within the same incoming deadline.
                        try:
                            await asyncio.wait_for(waiting.event.wait(), LEGACY_REFRESH_DELAY)
                        except TimeoutError:
                            # The broadcast cooldown may expire during the unicast wait.
                            now = time.monotonic()
                            if (not waiting.event.is_set() and self._awaiting_discovery is waiting
                                    and self.listener is listener and self.local == local
                                    and now - waiting.check_started < DISCOVERY_GRACE
                                    and now - self._legacy_refresh_at >= 3
                                    and not waiting.legacy_blocked and self._may_refresh_legacy(now)):
                                self._legacy_refresh_at = waiting.legacy_started = now
                                self.send_datagram('broadcast', self.legacy_packet(
                                    str(local.network.broadcast_address), discovering=True))
                                self.emit('diagnostic', detail='huawei_legacy_query_seq', phase='discovery')
                    await waiting.event.wait()
                if self._awaiting_discovery is waiting and self.enabled and self.engine.huawei_enabled:
                    candidates = self._incoming_candidates(host)
                    if not candidates and waiting.response and self._may_publish_nearby():
                        candidates = [waiting.response]
            except TimeoutError:
                if (deadline.expired() and not waiting.event.is_set() and self._awaiting_discovery is waiting
                        and waiting.legacy_response and self.listener is listener and self.local == local
                        and self._valid_legacy_refresh(waiting, waiting.legacy_response)):
                    candidates = [waiting.legacy_response]
                    self.emit('diagnostic', detail='huawei_peer_discovered', phase='receive')
            except asyncio.CancelledError:
                children.close()
                raise
            finally:
                if self._awaiting_discovery is waiting:
                    self._awaiting_discovery = None
        if not candidates or self.engine.busy or not self.engine.huawei_enabled:
            phase = 'busy' if self.engine.busy else 'undiscovered_peer'
            if (not candidates and not self.engine.busy and accepted_listener is not None
                    and accepted_listener is self.listener and self._has_hbn_discovery(host)):
                phase = 'huawei_hbn_no_tcp_route'
            self.emit('diagnostic', detail='huawei_incoming_rejected', phase=phase)
            children.close(); return
        peer = max(candidates, key=lambda p: p['last'])
        session = {'id': uuid.uuid4().hex, 'direction': 'receive', 'peer': peer['name'], 'brand': peer['brand'],
                   'kind': peer['kind'], 'central': '', 'protocol': 'huawei'}
        session['task'] = asyncio.current_task()
        self.active = children
        result = {}
        def save():
            # Sending an encrypted refusal also saves probe state. It must
            # not mark the transfer as having started in the UI or report.
            if result.get('inspection_offer_rejected'):
                return
            amount = result.get('received_progress_bytes', 0)
            total = result.get('accepted_total_bytes', 0)
            def progress():
                if self.engine.session is session and not children.stopped.is_set():
                    self.engine.progress(session, amount, total)
            self.loop.call_soon_threadsafe(progress)
        def approve():
            if children.stopped.is_set(): return False
            return asyncio.run_coroutine_threadsafe(self.approval(session, result), self.loop).result(timeout=30)
        def review_size(original, revised):
            if children.stopped.is_set(): return 'cancelled'
            pending = asyncio.run_coroutine_threadsafe(
                self.review_size(session, children, result['size_review'], original, revised), self.loop)
            try:
                outcome = pending.result(timeout=28)
            except TimeoutError:
                pending.cancel()
                return 'timeout'
            return 'cancelled' if children.stopped.is_set() else outcome
        def worker(folder):
            t = self.receiver.transfer
            raw = t.auth.read_frame(process, 4)
            def receive_files(device_hash, key):
                batch = t.batch_files.IncomingBatch(result['accepted_file_count'], result['accepted_total_bytes'],
                                                    review_size=review_size)
                self.channels.receive(t, process, device_hash, key, self.local.address, peer['host'], children,
                    Path(folder) / 'staging', result, save, batch, publish_files=lambda staging, _: publish_files(staging, destination, children.stopped),
                    display_name=self.engine.name, node_id=self.node_id, listener_factory=TCPListener)
            self.receiver.inspect_offer(process, raw, result, save, private=self.private, receive=receive_files,
                                        accept_bounded_files=True, approve=approve,
                                        identify=lambda public: session.update(device_identifier='huawei-key:' + hashlib.sha256(public).hexdigest()))
        try:
            def prepare():
                # Folder access can block (privacy prompt, slow volume); a blocked
                # event loop would also stop discovery and the native UI commands.
                target = Path(self.engine.destination).resolve(strict=True)
                if shutil.disk_usage(target).free < 32 * 1024 * 1024:
                    raise OSError(28, 'insufficient space')
                remove_stale_staging(target)
                return target, tempfile.mkdtemp(prefix=STAGING_PREFIX, dir=target)
            destination, folder = await asyncio.to_thread(prepare)
            try:
                work = asyncio.create_task(asyncio.to_thread(worker, folder))
                try:
                    await asyncio.shield(work)
                except asyncio.CancelledError:
                    self.cancel_receive()
                    await asyncio.gather(work, return_exceptions=True)
                    raise
            finally:
                await asyncio.to_thread(shutil.rmtree, folder, True)
            if self.engine.session is session:
                if result.get('dfile_done_ack_verified'):
                    files = await materialize_received(result['saved_files'],
                        lambda code: self.emit('diagnostic', detail=code, transfer_id=session['id']))
                    self.engine.complete_received_files(session, files, result['accepted_file_count'], result['accepted_total_bytes'])
                elif result.get('inspection_offer_rejected'):
                    self.engine.update(session, 'declined')
                else:
                    raise ValueError('Huawei transfer completion was not acknowledged')
        except asyncio.CancelledError:
            self.cancel_receive()
            if self.engine.session is session: self.engine.update(session, 'cancelled', files=result.get('saved_files', []))
            raise
        except Exception as error:
            review = result.get('size_review', {})
            outcome = review.get('review_outcome')
            if outcome in ('declined', 'cancelled') and self.engine.session is session:
                self.engine.update(session, outcome)
                return
            phase = 'receive_metadata' if review and outcome != 'accepted' else receive_error_phase(error)
            self.emit('diagnostic', detail='huawei_receive_failed', **failure_fields(error),
                      transfer_id=session['id'], phase=phase,
                      **receive_failure_site(error), **preview_diagnostics(result), **review)
            if self.engine.session is session:
                self.engine.update(session, 'failed', detail=error_detail(error, receiving=True), files=result.get('saved_files', []))
        finally:
            children.close(); self.active = None
            await self.engine.reset(session)

    async def send(self, peer_id, paths, label, request_id, *, preserve_originals=False):
        from engine import transfer_error_detail, t, TransferError
        session = {'id': uuid.UUID(request_id).hex if request_id else uuid.uuid4().hex, 'direction': 'send',
                   'peer': label or 'Huawei', 'brand': 'Huawei', 'protocol': 'huawei'}
        self.visible_peers(); peer = self.peers.get(peer_id)
        if peer:
            session.update(brand=peer['brand'], kind=peer['kind'])
        if not self.engine.huawei_enabled or not self.engine.discovering or not peer:
            if getattr(sys, '_androp_vendor_beta', False) is True:
                self.emit('diagnostic', detail='huawei_send_failed', transfer_id=session['id'],
                          phase='preparing', failure_kind='unreachable')
            self.engine.update(session, 'failed', detail=t('This device is no longer available. Open Huawei Share and choose it again.',
                                                         '此设备已不可用。请打开华为分享后重新选择。')); return
        if not self.engine.start_outgoing(session, peer_id):
            if getattr(sys, '_androp_vendor_beta', False) is True:
                self.emit('diagnostic', detail='huawei_send_failed', transfer_id=session['id'],
                          phase='preparing', failure_kind='busy')
            self.engine.update(session, 'failed', detail=t('This device or the receiver is busy. Please try again shortly.',
                                                         '此设备或接收服务正忙，请稍后重试。')); return
        picker = self.engine.picker_token
        children = Processes(); self.senders[session['id']] = children
        state = {}
        completed = False
        worker_failure = None
        try:
            self.engine.update(session, 'preparing', count=len(paths))
            with tempfile.TemporaryDirectory(prefix='anDrop-Huawei-send-') as folder:
                if not preserve_originals:
                    paths = await prepare_send(paths, Path(folder) / 'live-photos', target='huawei')
                output = Path(folder) / 'state.json'
                snapshots = Path(folder) / 'files'
                snapshots.mkdir(mode=0o700)
                preparation = asyncio.create_task(asyncio.to_thread(
                    protocol('huawei-transfer-probe').batch_files.Batch.from_paths,
                    [Path(p) for p in paths], snapshot_dir=snapshots, stopped=children.stopped))
                try:
                    # wait() leaves the thread task alive on cancellation.
                    # A cancelled shield also reports its exception through
                    # the loop's exception handler on Python 3.14.
                    await asyncio.wait((preparation,))
                    batch = preparation.result()
                except asyncio.CancelledError:
                    # Stop and join the copier before removing its private directory.
                    children.stop()
                    while not preparation.done():
                        try:
                            await asyncio.wait((preparation,))
                        except asyncio.CancelledError:
                            continue
                    if not preparation.cancelled():
                        preparation.exception()
                    raise
                except ValueError:
                    raise TransferError(t('Huawei Share could not prepare these files. Check file access, available disk space and DFile protocol limits. Folders, links and duplicate names are not supported yet.',
                                          '无法准备华为分享文件。请检查文件访问权限、可用磁盘空间及 DFile 协议限制。暂不支持文件夹、链接及同名文件。')) from None
                snapshot_paths = [entry.path for entry in batch.entries]
                self.engine.update(session, 'preparing', count=batch.count, total=batch.size, name=batch.name.decode('utf-8'))
                # Snapshotting can outlast a discovery lease. Keep the selection
                # unless the same picker has a fresh, unambiguous replacement.
                if self.enabled and self._nearby_picker_active() and self.engine.picker_token is picker:
                    self.visible_peers()
                    latest = self.peers.get(peer_id)
                    if (latest and latest is not peer and latest['id'] == peer_id
                            and latest['host'] == peer['host'] and latest['kind'] == peer['kind']
                            and peer['last'] <= latest['last'] <= time.monotonic()
                            and type(latest['port']) is int and 1 <= latest['port'] <= 65535
                            and not any(p['host'] == peer['host'] and p['id'] != peer_id
                                        for p in (*self.peers.values(), *self.incoming_queries.values()))):
                        peer = latest
                command = ([sys.executable, '--huawei-send'] if getattr(sys, 'frozen', False) else [sys.executable, str(Path(__file__).with_name('engine.py')), '--huawei-send'])
                command += ['--peer-ip', peer['host'], '--port', str(peer['port']), '--network-lan', '--seconds', '60',
                            '--display-name', self.engine.name, '--output', str(output)]
                if self.persistent: command += ['--identity-key', str(self.identity_path)]
                beta = getattr(sys, '_androp_vendor_beta', False) is True
                route = None
                if peer.get('legacy') and beta:
                    # Legacy announcements and the receiver's opening use
                    # ProtocolV2 byte order. Keep this enabled for all three
                    # outgoing channels to the selected legacy endpoint.
                    command.append('--protocol-v2-identity')
                    if type(peer.get('legacy_seq')) is bool:
                        route = 'huawei_send_legacy_seq' if peer['legacy_seq'] else 'huawei_send_legacy_other'
                elif beta and peer.get('legacy_seq') is False:
                    route = 'huawei_send_current'
                for path in snapshot_paths: command += ['--send-file', str(path)]

                def read_progress():
                    nonlocal state, route
                    state = read_send_state(output, state, batch)
                    # A known stage follows the worker's connection process launch.
                    # It says nothing about whether the connection succeeded.
                    if route and state.get('stage') in SEND_PHASES:
                        detail, route = route, None
                        self.emit('diagnostic', detail=detail, direction='send', transfer_id=session['id'])

                child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                         start_new_session=True)
                exit_code = None
                try:
                    children.append_group(child)
                    self.engine.update(session, 'waiting', count=batch.count, total=batch.size)
                    while (exit_code := child.poll()) is None:
                        read_progress()
                        if state.get('receiver_accepted'):
                            self.engine.progress(session, state.get('data_bytes_queued', 0), batch.size)
                        await asyncio.sleep(.2)
                finally:
                    # Stop and reap the writer before the last read and directory cleanup.
                    children.close()
                    read_progress()
                    completed = send_done(state, batch, require_full=exit_code not in (None, 0))
                if state.get('status') == 'receiver_declined_or_cancelled':
                    worker_failure = state
                    # Phones set to "devices shared with" reject unknown senders with no prompt.
                    raise TransferError(t('The phone cancelled the transfer.', '对方已取消传输。') if state.get('receiver_accepted') else
                                        t('The phone declined the files. Unlock it and enable Huawei Share. If the phone offers Everyone, select it for the first transfer.',
                                          '对方已拒绝接收文件。请解锁手机并开启华为分享。若有“所有人可见”选项，首次传输时请选择它。'))
                if not completed:
                    worker_failure = state
                    if connection_lost(state.get('error_type', ''), state.get('error_reason', '')):
                        raise BrokenPipeError(32, 'Huawei transfer connection closed')
                    raise ValueError('Huawei transfer did not complete')
                self.engine.update(session, 'complete', count=batch.count, total=batch.size, completed=batch.size)
        except asyncio.CancelledError:
            if completed:
                # The phone already acknowledged every file: cancelling came too late.
                self.engine.update(session, 'complete', count=batch.count, total=batch.size, completed=batch.size)
            else:
                self.engine.update(session, 'cancelled')
            raise
        except Exception as error:
            phase = SEND_PHASES.get(state.get('stage'))
            self.emit('diagnostic', detail='huawei_send_failed', **failure_fields(error, worker_failure),
                      transfer_id=session['id'], phase=phase or session.get('state'))
            self.engine.update(session, 'failed', detail=error_detail(error, receiving=False))
        finally:
            self.senders.pop(session['id'], None)
            await self.engine.reset(session)


def send_worker():
    sys.argv = [sys.argv[0], *sys.argv[2:]]
    protocol('huawei-transfer-probe').main()


def runtime_check():
    """Packaging check with no network or filesystem mutations."""
    import io
    from dtcp_preview import OfferedFile
    import huawei_dtcp
    from network_routes import LANAddress
    lan = LANAddress('en0', '192.168.23.1', ipaddress.ip_network('192.168.23.0/24'))
    mobile = '192.168.23.2'
    # Exercise the frozen decoder with a synthetic mobile, independent of the
    # Mac encoder. No host names, system interface queries or sockets.
    fields = {'deviceId': '{"UDID":"fixture"}', 'devicename': 'Phone', 'type': 14,
              'mode': 1, 'serviceData': 'port:12345,', 'wlanIp': mobile,
              'capabilityBitmap': [256], 'bType': 0, 'coapUri': f'coap://{mobile}/device_discover'}
    frame = b'\x50\x02\x01\x02\xbd\x02device_discover\xff' + json.dumps(fields).encode() + b'\0'
    peer, confirmable, _ = decode_advertisement(frame, mobile, lan)
    reply = legacy_advertisement(lan.address, 23456, 'fixture', 'Mac', peer['host'])
    if (confirmable or not peer.get('legacy') or peer['port'] != 12345 or reply[:2] != b'\x40\x02'
            or not reply.endswith(b'\0') or json.loads(reply[4:-1].split(b'\xff', 1)[1])['mode'] != 10):
        raise RuntimeError('Huawei discovery packaging check failed')
    del fields['serviceData']
    query = frame[:frame.index(b'\xff') + 1] + json.dumps(fields).encode() + b'\0'
    if (decode_advertisement(query, mobile, lan, include_queries=True)[0]['port'] is not None
            or nearby_roles(bytes.fromhex('0e50f801000100000006010203040506')) != ('sender',)
            or nearby_roles(bytes.fromhex('0e508000000003800306010203040506')) != ('receiver',)
            or not nearby_hash_shape(b'\x1e\xf4' + bytes(20))):
        raise RuntimeError('Huawei Nearby discovery check failed')
    files = (OfferedFile('資料📄.pdf', 13), OfferedFile('説明.txt', 7))
    preview = huawei_dtcp.encode_preview(files, peer_version=300, envelope=False)
    if (hashlib.sha256(preview).hexdigest() != '2febd17ae6a901d6b39ae3accca307dfa1035f0f8512d9a31a5159eef52bc5ef'
            or huawei_dtcp.read_preview(io.BytesIO(preview), peer_version=300, envelope=False).files != files
            or huawei_dtcp.decode_block(huawei_dtcp.encode_block(preview), remaining=len(preview)) != preview):
        raise RuntimeError('Huawei DTCP codec check failed')
    transfer = protocol('huawei-transfer-probe')
    protocol('huawei-receive-probe')
    protocol('huawei-receive-channels')
    if getattr(sys, '_androp_vendor_beta', False) is True:
        control = onehop.Control(onehop.SERVER, onehop.start_server(lan.address).decode())
        frame = onehop.encode_frame(onehop.SHARE, 'fixture', control.encode())
        module, device, message = onehop.decode_frame(frame)
        if ((module, device, onehop.Control.decode(message)) != (onehop.SHARE, 'fixture', control)
                or onehop.parse_command(onehop.CLIENT, onehop.server_ready(63300), lan.address) != 63300):
            raise RuntimeError('Huawei OneHop control codec check failed')
        versions = dict(peer_version=901, local_version=901)
        preview = huawei_dtcp.encode_preview(files, **versions)
        if (hashlib.sha256(preview).hexdigest() != '82449c2e2ba0a40cc46cf031ad2a927f3ed1ce490484e873fcdda0f0b09e0b0f'
                or huawei_dtcp.read_preview(io.BytesIO(preview), **versions).files != files):
            raise RuntimeError('Huawei 4.2 preview check failed')
        # Exercise the exact data file used by --huawei-send, including the
        # conversion that happens before the parent sees a localized error.
        sample = transfer.failure_state(ValueError('fixture deadline with hidden details'))
        if (sample != {'status': 'incomplete', 'error_type': 'ValueError', 'error_reason': 'deadline'}
                or failure_fields(BrokenPipeError(), sample) != {'error_type': 'ValueError', 'failure_kind': 'timeout'}):
            raise RuntimeError('Huawei worker diagnostics check failed')
    key, body = b'k' * 32, b'anDrop packaging check'
    packet = transfer.encrypted_frame(b'0' * 16, key, body, 0)
    if transfer.decrypt_frame(packet, key) != body:
        raise RuntimeError('Huawei crypto packaging check failed')
    framing = protocol('huawei-receive-channels')
    chunk = transfer.dfile_data_chunk(key, body, 16384, 3)
    if framing.decrypt_data_chunk(key, struct.unpack_from('!BBHHH', chunk)[:4], chunk[8:], 16384) != body:
        raise RuntimeError('Huawei large-file packaging check failed')
    # Persistent identity PEM round trip, in memory only.
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import (Encoding, NoEncryption, PrivateFormat, PublicFormat,
                                                              load_pem_private_key)
    identity = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = identity.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    public = load_pem_private_key(pem, password=None).public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    if len(transfer.auth.meta_node_id(public)) != 64 or len(transfer.auth.protocol_v2_identity(public)) != 12:
        raise RuntimeError('Huawei identity packaging check failed')
    # Independent synthetic stages. No transport or device authentication
    # is implied by a successful packaging check.
    from huawei_ccmp import CcmpError, CcmpSession
    from huawei_nearby_p2p import NearbyP2P
    session = CcmpSession(False, b'112233445566', identity, bytes(32),
                          expected_peer_device_hash=bytes(20))
    try:
        session.receive(bytes.fromhex('7f80808094 818104 838c303031313232333334343535 858102 ce3e'))
    except CcmpError as error:
        if str(error) != 'mode1_unavailable' or not session.failed:
            raise
    else:
        raise RuntimeError('Unexpected unprotected Nearby reply')
    p2p = NearbyP2P(authenticated=True)
    if (p2p.request() != bytes.fromhex('8195 838392 8180 8281 8381 8480 8680 8780 8980 8b80 8a80')
            or huawei_dtcp.STREAM_HEADER != bytes.fromhex('0c0d 00000001 00000008 00000006 00000000')):
        raise RuntimeError('Huawei Nearby control codec check failed')
    sender = huawei_dtcp.Sender(files, authenticated=True, user_approved=True)
    receiver = huawei_dtcp.Receiver(authenticated=True)
    sender.command(receiver.command(sender.command(receiver.start())))
    profile = receiver.bind_data(io.BytesIO(sender.bind_data()))
    sender.command(receiver.receive_preview(io.BytesIO(sender.send_preview(io.BytesIO(profile)))))
    receiver.command(sender.command(receiver.reject()))
    if sender.state != 'rejected' or receiver.state != 'rejected':
        raise RuntimeError('Huawei DTCP approval check failed')
    print(json.dumps({'huawei_runtime_check': 'passed', 'legacy_discovery': 'passed',
                      'nearby_control_codec': 'passed', 'nearby_authentication': 'not_tested',
                      **({'onehop_control_codec': 'passed', 'dtcp_901_preview': 'passed',
                          'onehop_authentication': 'not_tested'} if getattr(sys, '_androp_vendor_beta', False) is True else {}),
                      'nearby_discovery': 'passed', 'dtcp_codec': 'passed',
                      'send_max_file_bytes': transfer.batch_files.MAX_SEND_FILE,
                      'send_max_total_bytes': transfer.batch_files.MAX_SEND_TOTAL}), flush=True)
