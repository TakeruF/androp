# SPDX-License-Identifier: GPL-3.0-only
"""Huawei Share adapter for anDrop's approval, progress and history events.

The native host supplies UDP datagram boundaries and the kernel source address.
Advertisements select an endpoint, never establish permanent peer trust.
"""
import asyncio
import base64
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
from network_routes import LANAddress, interfaces, private_ipv4
from motion_photos import prepare_send, materialize_received
from huawei_tcp import TCPListener
from received_files import mark_download

# This Mac's own Huawei Share name (RSA-2048, owner-only). Phones remember it
# after a transfer, which "Visible to devices shared with" requires. It is not
# a credential for any phone and never makes a phone trusted.
IDENTITY = Path.home() / 'Library/Application Support/anDrop/Huawei/identity.pem'
SHARE_CAPABILITY = 256  # OpenHarmony DSoftBus capability bit 8 (share).
DEVICE_KINDS = {12: 'computer', 14: 'phone', 17: 'tablet'}  # DSoftBus TYPE_PC_ID / TYPE_PHONE_ID / TYPE_PAD_ID.
# Fixed diagnostic codes; the native diagnostics store drops free-form text.
REJECTION_CODES = (('discovery source', 'discovery_address'), ('invalid CoAP', 'discovery_coap'),
                   ('unsupported discovery message', 'discovery_coap'), ('truncated discovery option', 'discovery_coap'),
                   ('unsupported discovery resource', 'discovery_resource'), ('discovery address or business', 'discovery_address'),
                   ('not a Huawei Share discovery record', 'discovery_record'), ('invalid discovery service data', 'discovery_port'),
                   ('invalid or ambiguous discovery port', 'discovery_port'), ('invalid discovery identity', 'discovery_identity'))


def receive_error_phase(error):
    # Only fixed local messages become fixed tokens; never log remote metadata,
    # file paths, exception text or thumbnails in the public diagnostic report.
    message = str(error)
    groups = {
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


def _mobile_endpoint_key(host, identity):
    """Match alternate serializations of a single UDID on one LAN host."""
    if not identity.lstrip().startswith('{'):
        return None
    try:
        fields = json.loads(identity, object_pairs_hook=unique_json)
    except (ValueError, RecursionError):
        return None
    if not isinstance(fields, dict) or fields.keys() != {'UDID'}:
        return None
    udid = fields['UDID']
    if not isinstance(udid, str) or not udid.strip() or not udid.isprintable():
        return None
    # This is a transient comparison key only. Keep the original picker ID
    # and never use a discovery claim to establish trust.
    return hashlib.sha256((host + '\0' + udid).encode()).digest()


class _RejectedDiscovery(ValueError):
    """An existing rejection category plus a fixed, non-identifying reason."""
    def __init__(self, category, reason):
        super().__init__(category)
        self.reason = reason


class _HBNObservation(ValueError):
    """An HBN discovery packet never supplies a Huawei Share TCP route."""
    def __init__(self, query):
        super().__init__('HBN discovery')
        self.query = query


def _share_port(ports):
    if not ports:
        raise _RejectedDiscovery('invalid or ambiguous discovery port', 'discovery_port_missing')
    if len(ports) != 1:
        raise _RejectedDiscovery('invalid or ambiguous discovery port', 'discovery_port_multiple')
    if not ports[0].isascii() or not ports[0].isdigit():
        raise _RejectedDiscovery('invalid or ambiguous discovery port', 'discovery_port_format')
    number = int(ports[0])
    if not number:
        raise _RejectedDiscovery('invalid or ambiguous discovery port', 'discovery_port_zero')
    if number > 65535:
        raise _RejectedDiscovery('invalid or ambiguous discovery port', 'discovery_port_range')
    return number


def _check_hbn_service(service):
    # Hicom combines different advertisers in one short field. Even a valid
    # port here may belong to a completely different service.
    if not service:
        return
    keys = set()
    if len(service.encode()) >= 64 or not service.isprintable():
        raise _RejectedDiscovery('invalid discovery service data', 'discovery_summary_invalid')
    for field in service.removesuffix(',').split(','):
        key, _, value = field.partition(':')
        if not key or not value or key in keys:
            raise _RejectedDiscovery('invalid discovery service data', 'discovery_summary_invalid')
        keys.add(key)
        if key == 'port':
            _share_port([value])


def _classify_hbn(value, fields, service, options, token_size, confirmable, targets, destination):
    # The sequenced t2stack NON and the older CON response can carry the
    # same summary as HBN, but use ordinary file transfer ports.
    if 'nbVer:9' not in fields or not any(f.startswith('summary:') for f in fields):
        return
    if 'seqNo' in value:
        if type(value['seqNo']) is not int or not 0 <= value['seqNo'] <= 65535:
            raise _RejectedDiscovery('discovery address or business mismatch', 'discovery_summary_invalid')
        return
    query = 'coapUri' in value
    if confirmable and not query and any(item.startswith('port:') for item in service.split(',')):
        return
    summaries = [item[8:] for item in fields if item.startswith('summary:')]
    if (len(summaries) != 1 or len(summaries[0]) != 40
            or not all(c in '0123456789ABCDEF' for c in summaries[0])
            or len(value['extendServiceData'].encode()) >= 128
            or sum(f.startswith('nbVer:') for f in fields) != 1
            or len(value['capabilityBitmap']) != 1 or len(value['deviceId'].encode()) >= 96
            or not value['deviceId'].strip() or not value['deviceId'].isprintable()
            or 'devicename' not in value or len(value['devicename'].encode()) >= 64
            or value.get('bData', '') != '' or token_size or 12 in options):
        raise _RejectedDiscovery('not a Huawei Share discovery record', 'discovery_summary_invalid')
    _check_hbn_service(service)
    # If Uri-Host is absent, only native IP_RECVDSTADDR can identify the
    # query destination. Never use the JSON or a guessed IP in its place.
    target = options.get(3)
    if target is None and isinstance(destination, str):
        target = destination.encode()
    if query and (confirmable or value['mode'] != 1 or target not in targets):
        raise _RejectedDiscovery('discovery address or business mismatch', 'discovery_query_invalid')
    observation = _HBNObservation(query)
    observation.addressed = not query and options.get(3) == targets[0]
    raise observation


def decode_advertisement(data, host, local, *, include_queries=False, destination=None):
    """Parse one complete CoAP datagram; never scan arbitrary bytes for JSON."""
    if (not isinstance(host, str) or not private_ipv4(host) or host == local.address
            or ipaddress.ip_address(host) not in local.network
            or (local.network.prefixlen < 31 and ipaddress.ip_address(host) in
                (local.network.network_address, local.network.broadcast_address))):
        raise _RejectedDiscovery('discovery source is not on selected LAN', 'discovery_source')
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
    # HarmonyOS sends Uri-Host + Uri-Path with no Content-Format. Its Uri-Host
    # must remain bound to this LAN pair; never use it as a connection target.
    query_hosts = (local.address.encode(), str(local.network.broadcast_address).encode(), b'224.0.0.1')
    uri_hosts = (*query_hosts, host.encode())
    by_number = dict(options)
    valid = (len(by_number) == len(options) and by_number.get(11) == b'device_discover'
             and by_number.keys() <= {3, 7, 11, 12}
             and by_number.get(7, b'\x16\x34') == b'\x16\x34'  # Uri-Port 5684 only
             and by_number.get(3, query_hosts[0]) in uri_hosts
             and by_number.get(12, b'2') == b'2')
    if not valid or offset >= len(data) - 1:
        shape = ','.join(f'{n}:{len(v)}' for n, v in options)
        shape += f';path={dict(options).get(11) == b"device_discover"};host={dict(options).get(3, local.address.encode()) in uri_hosts};format={dict(options).get(12, b"2") == b"2"}'
        raise ValueError('unsupported discovery resource:' + shape)
    payload = data[offset + 1:]
    # Native SoftBus serializes a terminating C NUL inside the CoAP payload.
    # Accept exactly that terminator, never a second record or trailing data.
    if payload.endswith(b'\0'):
        payload = payload[:-1]
    value = json.loads(payload.decode('utf-8'), object_pairs_hook=unique_json)
    if not isinstance(value, dict) or value.get('wlanIp') != host:
        raise _RejectedDiscovery('discovery address or business mismatch', 'discovery_ip')
    business = value.get('bType', 0)
    if type(business) is not int or business not in (0, 5):
        raise _RejectedDiscovery('discovery address or business mismatch', 'discovery_business')
    caps = value.get('capabilityBitmap')
    mode = value.get('mode')
    kind = DEVICE_KINDS.get(value['type'], 'unknown') if type(value.get('type')) is int else 'unknown'
    if (type(value.get('type')) is int and value['type'] == 0
            and type(value.get('typeEx')) is int and value['typeEx'] == 2607):
        kind = 'computer'
    mobile = kind in ('phone', 'tablet')
    if (not isinstance(caps, list) or not 1 <= len(caps) <= 4
            or any(type(v) is not int or not 0 <= v < 2**32 for v in caps)
            or type(mode) is not int or mode not in (0, 1, 2, 10)):
        raise ValueError('not a Huawei Share discovery record')
    share = bool(caps[0] & SHARE_CAPABILITY)
    # HarmonyOS 7's idle reply can omit SHARE. This exception is limited
    # to current-format mobile endpoints with an actual advertised port.
    if (business == 0 and (not mobile or mode == 2 or not share)) or (not share and not mobile):
        raise ValueError('not a Huawei Share discovery record')
    bound_uri = value.get('coapUri') in (f'coap://{host}/device_discover', f'coap://{host}:5684/device_discover')
    if business == 0 and 'coapUri' in value and not bound_uri:
        raise _RejectedDiscovery('discovery address or business mismatch', 'discovery_query_invalid')
    identity = value.get('deviceId')
    name = value.get('devicename', 'Huawei')
    if (not isinstance(identity, str) or not 1 <= len(identity) <= 512
            or not isinstance(name, str) or not 1 <= len(name) <= 100
            or any(ord(c) < 32 or 0xd800 <= ord(c) <= 0xdfff for c in name)):
        raise ValueError('invalid discovery identity metadata')
    service = value.get('serviceData', '')
    if not isinstance(service, str):
        raise _RejectedDiscovery('invalid discovery service data', 'discovery_service_type')
    if len(service) > 256:
        raise _RejectedDiscovery('invalid discovery service data', 'discovery_service_length')
    extension = value.get('extendServiceData')
    if business == 0 and isinstance(extension, str):
        _classify_hbn(value, extension.split(','), service, by_number, token_size, confirmable,
                      query_hosts, destination)
    if service:
        port = _share_port([item[5:] for item in service.split(',') if item.startswith('port:')])
    elif include_queries and mode == 1 and mobile and share and bound_uri and by_number.get(3, query_hosts[0]) in query_hosts:
        port = None
    else:
        if mode == 1 and 'coapUri' in value and not bound_uri:
            raise _RejectedDiscovery('discovery address or business mismatch', 'discovery_query_invalid')
        reason = 'discovery_service_empty' if 'serviceData' in value else 'discovery_service_missing'
        raise _RejectedDiscovery('invalid discovery service data', reason)
    # These identifiers are ephemeral routing keys, not trusted identities.
    identifier = 'huawei:' + hashlib.sha256((host + '\0' + identity).encode()).hexdigest()
    os_types = []
    if isinstance(extension, str) and len(extension) <= 256:
        os_types = [item.partition(':')[2] for item in extension.split(',') if item.partition(':')[0] == 'osType']
    brand = 'Apple' if kind == 'computer' and os_types == ['2'] else 'Huawei'
    peer = {'id': identifier, 'host': host, 'port': port, 'name': name, 'brand': brand,
            'kind': kind, 'last': time.monotonic()}
    if mobile and port is not None:
        key = _mobile_endpoint_key(host, identity)
        if key is not None:
            peer['_endpoint_key'] = key
    if business == 0:
        peer['legacy'] = True
    return peer, confirmable, data[2:4]


def advertisement(local, port, identity, name, discovering=False):
    value = {'deviceId': json.dumps({'UDID': identity}, separators=(',', ':')), 'devicename': name[:60],
             'type': 12, 'hicomversion': '', 'mode': 1 if discovering else 10, 'deviceHash': '',
             'serviceData': f'port:{port},', 'extendServiceData': 'osType:2,nbVer:9,rssi:-58,abl:8',
             'wlanIp': local, 'capabilityBitmap': [256], 'bType': 5, 'seqNo': secrets.randbelow(65536)}
    if discovering:
        value['coapUri'] = f'coap://{local}:5684/device_discover'
    return b'\x42\x02' + secrets.token_bytes(4) + b'\xbd\x02device_discover\x11\x32\xff' + json.dumps(value, separators=(',', ':')).encode()


def legacy_advertisement(local, port, identity, name, destination, discovering=False, *,
                         broadcast=False, query_sequence=None, nearby_summary=None, hbn_reply=False):
    """nStackX POST with Uri-Host, Uri-Path and a single C terminator."""
    host = str(ipaddress.IPv4Address(destination)).encode('ascii')
    length = bytes([0x30 + len(host)]) if len(host) < 13 else bytes([0x3d, len(host) - 13])
    # HBN expects NON even for direct replies, older OpenHarmony expects CON.
    header = b'\x50\x02' if discovering or broadcast or hbn_reply else b'\x40\x02'
    display = name[:60].encode('utf-8')[:63].decode('utf-8', errors='ignore') or 'anDrop'
    extension = 'osType:2,nbVer:9,rssi:-58,abl:8'
    if nearby_summary is not None:
        extension = f'summary:{nearby_summary.hex().upper()},osType:2,nbVer:9,abl:8'
    value = {'deviceId': json.dumps({'UDID': identity}, separators=(',', ':')), 'devicename': display,
             'type': 12, 'hicomversion': '', 'mode': 1 if discovering else 10, 'deviceHash': '',
             'serviceData': f'port:{port},', 'extendServiceData': extension, 'wlanIp': local,
             'capabilityBitmap': [SHARE_CAPABILITY], 'bType': 0, 'bData': ''}
    if discovering:
        value['coapUri'] = f'coap://{local}/device_discover'
        if query_sequence is not None:
            value['seqNo'] = query_sequence
    return (header + secrets.token_bytes(2) + length + host + b'\x8d\x02device_discover\xff'
            + json.dumps(value, separators=(',', ':'), ensure_ascii=False).encode() + b'\0')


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


def connection_lost(error_type, reason=''):
    return (error_type in ('BrokenPipeError', 'ConnectionResetError', 'ConnectionAbortedError')
            or (error_type == 'ValueError' and any(marker in reason for marker in CONNECTION_MARKERS)))


def error_detail(error, receiving):
    from engine import transfer_error_detail, t
    if connection_lost(type(error).__name__, str(error)):
        return t('The connection to the phone was interrupted. Keep both devices on the same Wi-Fi and try again.',
                 '与手机的连接已中断。请让两台设备保持连接同一 Wi-Fi 后重试。')
    if str(error) == 'phone cancelled transfer':
        return t('The phone cancelled the transfer.', '对方已取消传输。')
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
        self._seen_queries = {}
        self._facts = {}
        self.last_rejection = float('-inf')
        self._legacy_publish = float('-inf')
        self._legacy_sequence = secrets.randbelow(65536)
        self._nearby_summary = None

    def _reset_discovery(self):
        self.onehop_until = 0
        self.onehop_query = None
        self.responses.clear()
        self.incoming_queries.clear()
        self._seen_queries.clear()
        self.peers.clear()
        self._facts.clear()
        self._nearby_summary = None
        self._legacy_publish = float('-inf')

    def _fact(self, detail, now, phase='discovery'):
        # Per-reason cooldown: unrelated traffic must not mask a valid query
        # or a different rejection. Keys are fixed, never supplied by peers.
        if now - self._facts.get((detail, phase), float('-inf')) >= 2:
            self._facts[detail, phase] = now
            self.emit('diagnostic', detail=detail, phase=phase)

    def _accepting_queries(self):
        # The listener is detached from the run loop before receive() runs.
        return (self.enabled and self.active is None
                and self.engine.huawei_enabled and self.engine.scan_enabled
                and not getattr(self.engine, '_observer_sleep', False) and not self.engine.busy)

    def _can_reply(self):
        return self.listener is not None and self._accepting_queries()

    def _reply_due(self, host, family, now):
        key = host, family
        if now - self.responses.get(key, float('-inf')) < 2:
            return False
        self.responses[key] = now
        if len(self.responses) > 128:
            self.responses.pop(min(self.responses, key=self.responses.get))
        return True

    def _new_query(self, host, raw, now):
        # An exact retransmission may get another discovery reply, but
        # cannot renew or reopen a one-shot inbound source match.
        key = host, hashlib.sha256(raw).digest()
        self._seen_queries = {k: at for k, at in self._seen_queries.items() if now - at < 10}
        if key in self._seen_queries or len(self._seen_queries) >= 128:
            return False
        self._seen_queries[key] = now
        return True

    def _record_endpoint(self, peer, now):
        previous = self.peers.get(peer['id'])
        key = peer.get('_endpoint_key')
        if previous is None and key is not None:
            previous = next((p for p in self.peers.values() if p.get('_endpoint_key') == key), None)

        if previous is not None:
            legacy = peer.get('legacy', False)
            was_legacy = previous.get('legacy', False)
            if 0 <= now - previous['last'] < 10:
                if legacy and not was_legacy:
                    # A legacy broadcast cannot overwrite or extend a current route.
                    return
                if legacy == was_legacy:
                    # Keep a selection stable across formatting changes.
                    peer['id'] = previous['id']
            if previous['id'] != peer['id']:
                del self.peers[previous['id']]

        self.peers[peer['id']] = peer
        if previous is None or previous['port'] != peer['port'] or previous['id'] != peer['id']:
            self.emit('diagnostic', detail='huawei_peer_discovered', phase='discovery')
        if len(self.peers) > 64:
            self.peers.pop(min(self.peers, key=lambda k: self.peers[k]['last']))

    def datagram(self, obj):
        if (not self.enabled or self.local is None or obj.get('local') != self.local.address
                or obj.get('port') != 5684 or not self.engine.huawei_enabled):
            return
        host, now = obj.get('host'), time.monotonic()
        data = b''
        try:
            data = base64.b64decode(obj.get('data', ''), validate=True)
            peer, confirmable, message_id = decode_advertisement(
                data, host, self.local, include_queries=True, destination=obj.get('destination'))
        except _HBNObservation as observation:
            self._fact('huawei_hbn_observed', now)
            # Only show a hint for a unicast reply during our own current search.
            epoch, deadline = getattr(self, 'onehop_query', None) or (None, 0)
            if (observation.addressed and self.engine.discovering and now < deadline
                    and epoch == getattr(self.engine, '_vivo_epoch', 0) and not self.engine.trusted_only):
                self.onehop_until = now + 10.0
                self._fact('huawei_onehop_observed', now)
            if observation.query and self._can_reply() and not self.engine.trusted_only:
                if self._new_query(host, data, now):
                    self.incoming_queries.pop(host, None)
                if self._reply_due(host, 'hbn', now):
                    self.send_datagram(host, self.legacy_packet(host, False, hbn_reply=True))
                    self._fact('huawei_hbn_reply', now)
            return
        except (ValueError, TypeError, KeyError, RecursionError) as error:
            # Keep coarse rejection events for old report readers.
            if len(data) > 4 and now - self.last_rejection >= 2:
                self.last_rejection = now
                code = next((c for prefix, c in REJECTION_CODES if str(error).startswith(prefix)), 'malformed')
                kind = 'ValueError' if isinstance(error, _RejectedDiscovery) else type(error).__name__
                self.emit('diagnostic', detail='huawei_discovery_rejected', phase=code, error_type=kind)
            if isinstance(error, _RejectedDiscovery):
                self._fact('huawei_discovery_reason', now, error.reason)
            return

        if confirmable:
            self.send_datagram(host, b'\x60\x00' + message_id)
        legacy = peer.get('legacy', False)
        query = peer['port'] is None
        if query:
            self._fact('huawei_query_only', now)
            if not self._can_reply():
                return
            if self._new_query(host, data, now):
                self.incoming_queries[host] = peer
                if len(self.incoming_queries) > 64:
                    self.incoming_queries.pop(min(self.incoming_queries, key=lambda k: self.incoming_queries[k]['last']))
        else:
            self._record_endpoint(peer, now)
            self.incoming_queries.pop(host, None)
        # Send mode 10 replies even when the recipient picker is searching.
        if (not legacy or self._can_reply()) and self._reply_due(host, 'legacy' if legacy else 'current', now):
            self.send_datagram(host, self.legacy_packet(host, False) if legacy else self.packet(False))
            if query:
                self._fact('huawei_query_reply', now)
            if legacy:
                self._fact('huawei_legacy_reply', now)
        if not query and self.engine.discovering:
            self.engine.publish_peers()

    def send_datagram(self, host, data):
        self.emit('huawei_datagram', host=host, data=base64.b64encode(data).decode())

    def packet(self, discovering=None):
        discovering = self.engine.discovering if discovering is None else discovering
        return advertisement(self.local.address, self.port, self.identity, self.engine.name, discovering)

    def legacy_packet(self, destination, discovering, *, broadcast=False, hbn_reply=False):
        summary = None
        if self._can_reply() and not self.engine.trusted_only:
            # A random discovery summary is local to this listener. It is
            # neither the user's account ID nor a persistent trust decision.
            if self._nearby_summary is None:
                self._nearby_summary = secrets.token_bytes(20)
            summary = self._nearby_summary
        if discovering:
            self._legacy_sequence = (self._legacy_sequence + 1) % 65536
        return legacy_advertisement(self.local.address, self.port, self.identity, self.engine.name,
                                    destination, discovering, broadcast=broadcast, nearby_summary=summary,
                                    query_sequence=self._legacy_sequence, hbn_reply=hbn_reply)

    def announce(self):
        self.send_datagram('broadcast', self.packet())
        self.send_datagram('multicast', self.packet())
        if not self._can_reply():
            return
        now = time.monotonic()
        group = str(self.local.network.broadcast_address)
        if now - self._legacy_publish >= 3:
            self.send_datagram('broadcast', self.legacy_packet(group, False, broadcast=True))
            self._legacy_publish = now
        if self.engine.discovering:
            self.send_datagram('broadcast', self.legacy_packet(group, True, broadcast=True))
            self.onehop_query = (getattr(self.engine, '_vivo_epoch', 0), time.monotonic() + 10.0)

    def visible_peers(self):
        now = time.monotonic()
        self.peers = {k: p for k, p in self.peers.items() if 0 <= now - p['last'] < 10}
        self.incoming_queries = {k: p for k, p in self.incoming_queries.items() if 0 <= now - p['last'] < 10}
        return [{k: p[k] for k in ('id', 'name', 'brand', 'kind')} for p in self.peers.values()]

    def _incoming_candidates(self, host):
        # The connected socket's source may match a portless search once.
        # Authentication and receive approval remain entirely downstream.
        self.visible_peers()
        candidates = [p for p in self.peers.values() if host == p['host']]
        query = self.incoming_queries.pop(host, None)
        if not candidates and query is not None and self._accepting_queries():
            candidates.append(query)
            self._fact('huawei_query_match', time.monotonic())
        return candidates

    def cancel(self):
        self.cancel_receive()
        for children in self.senders.values():
            children.stop()
    def cancel_receive(self):
        if self.active:
            self.active.stop()
        session = self.engine.session
        if session and session.get('protocol') == 'huawei':
            future = self.engine.decisions.get(session['id'])
            if future is not None and not future.done(): future.set_result(False)
    async def run(self):
        self.loop = asyncio.get_running_loop()
        retry_delay = 1
        failure_reported = False
        try:
            while True:
                try:
                    allowed = self.engine.huawei_enabled
                    addresses = await asyncio.to_thread(interfaces)
                    current = next((a for a in addresses if a.interface == 'en0'), None)
                    if not allowed or current is None or (self.local and self.local != current):
                        self.enabled = False
                        self._reset_discovery()
                        self.emit('huawei_discovery', enabled=False)
                        if self.children: self.children.close()
                        self.children = self.listener = None
                        if self.active or self.senders: self.cancel()
                        self.local = current
                        await asyncio.sleep(1)
                        continue
                    self.local = current
                    if self.listener is None:
                        await self.open_listener()
                    self.enabled = True
                    self.emit('huawei_discovery', enabled=True)
                    if not self.engine.busy:
                        self.announce()
                    if self.listener and self.listener.stdout and await asyncio.to_thread(self.readable):
                        selected = self.listener
                        self.listener = None
                        children = self.children
                        self.children = None
                        task = self.engine.launch(self.receive(selected, children))
                        await asyncio.gather(task, return_exceptions=True)
                    if self.engine.discovering:
                        self.engine.publish_peers()
                    retry_delay = 1
                    failure_reported = False
                except (OSError, subprocess.SubprocessError) as error:
                    # A transient interface/listener failure must not disable
                    # Huawei discovery until the application is restarted.
                    self.enabled = False
                    self._reset_discovery()
                    if self.children: self.children.close()
                    self.children = self.listener = None
                    # Discovery is independent of an active outgoing transfer.
                    # A failed interface query must not kill its worker or approval.
                    if not failure_reported:
                        self.emit('diagnostic', detail='huawei_runtime_stopped',
                                  error_type='TimeoutError' if isinstance(error, subprocess.TimeoutExpired) else 'OSError')
                        self.emit('huawei_discovery', enabled=False)
                        failure_reported = True
                    await asyncio.sleep(retry_delay)
                    retry_delay = min(30, retry_delay * 2)
                    continue
                await asyncio.sleep(1)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.emit('diagnostic', detail='huawei_runtime_stopped', error_type=type(error).__name__)
        finally:
            # Stop listeners before reporting: the host pipe may already be gone
            # (BrokenPipeError), which must not leave an orphaned nc listener.
            self.enabled = False
            self.cancel()
            if self.children: self.children.close()
            self.children = self.listener = None
            try:
                self.emit('huawei_discovery', enabled=False)
            except (BrokenPipeError, ValueError, OSError):
                pass
    def readable(self):
        import select
        return bool(select.select([self.listener.stdout], [], [], .1)[0])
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
                self.emit('diagnostic', detail='huawei_identity_unavailable', error_type=type(error).__name__)
                self.private = await asyncio.to_thread(rsa.generate_private_key, public_exponent=65537, key_size=2048)
                self.persistent = False
        public = self.private.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
        self.identity = self.receiver.auth.protocol_v2_identity(public)
        self.node_id = self.receiver.auth.meta_node_id(public)
        self.children = Processes()
        self.incoming_queries.clear()
        self.responses.clear()
        self._nearby_summary = None
        self.listener = TCPListener(self.local.address)
        self.port = self.listener.port
        self.children.append(self.listener)
    async def approval(self, session, result):
        if self.engine.busy or not self.engine.huawei_enabled:
            return False
        session['count'] = result['accepted_file_count']
        self.engine.session = session; self.engine.read_state()
        return await self.engine.approve_receive(session, {'totalSize': result['accepted_total_bytes'], 'fileName': 'Files'})
    async def receive(self, process, children):
        # Kernel TCP source must be a currently discovered LAN peer; payload fields
        # cannot redirect this session to a different host.
        try:
            host = process.peer_address()
        except OSError:
            children.close(); return
        candidates = self._incoming_candidates(host)
        if not candidates or self.engine.busy:
            self.emit('diagnostic', detail='huawei_incoming_rejected', phase='busy' if self.engine.busy else 'undiscovered_peer')
            children.close(); return
        peer = max(candidates, key=lambda p: p['last'])
        session = {'id': uuid.uuid4().hex, 'direction': 'receive', 'peer': peer['name'], 'brand': peer['brand'],
                   'kind': peer['kind'], 'central': '', 'protocol': 'huawei'}
        session['task'] = asyncio.current_task()
        self.active = children
        result = {}
        def save():
            amount = result.get('received_progress_bytes', 0)
            def progress():
                if self.engine.session is session and not children.stopped.is_set():
                    self.engine.progress(session, amount, result.get('accepted_total_bytes', 0))
            self.loop.call_soon_threadsafe(progress)
        def approve():
            if children.stopped.is_set(): return False
            return asyncio.run_coroutine_threadsafe(self.approval(session, result), self.loop).result(timeout=30)
        def worker(folder):
            t = self.receiver.transfer
            raw = t.auth.read_frame(process, 4)
            def receive_files(device_hash, key):
                batch = t.batch_files.IncomingBatch(result['accepted_file_count'], result['accepted_total_bytes'])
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
            self.emit('diagnostic', detail='huawei_receive_failed', error_type=type(error).__name__,
                      transfer_id=session['id'], phase=receive_error_phase(error),
                      **receive_failure_site(error), **preview_diagnostics(result))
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
            self.engine.update(session, 'failed', detail=t('This device is no longer available. Open Huawei Share and choose it again.',
                                                         '此设备已不可用。请打开华为分享后重新选择。')); return
        if not self.engine.start_outgoing(session, peer_id):
            self.engine.update(session, 'failed', detail=t('This device or the receiver is busy. Please try again shortly.',
                                                         '此设备或接收服务正忙，请稍后重试。')); return
        children = Processes(); self.senders[session['id']] = children
        state = {}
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
                    batch = await asyncio.shield(preparation)
                except asyncio.CancelledError:
                    # Stop and join the copier before removing its private directory.
                    children.stop()
                    try: await preparation
                    except Exception: pass
                    raise
                except ValueError:
                    raise TransferError(t('Huawei Share could not prepare these files. Check file access, available disk space and DFile protocol limits. Folders, links and duplicate names are not supported yet.',
                                          '无法准备华为分享文件。请检查文件访问权限、可用磁盘空间及 DFile 协议限制。暂不支持文件夹、链接及同名文件。')) from None
                snapshot_paths = [entry.path for entry in batch.entries]
                self.engine.update(session, 'preparing', count=batch.count, total=batch.size, name=batch.name.decode('utf-8'))
                command = ([sys.executable, '--huawei-send'] if getattr(sys, 'frozen', False) else [sys.executable, str(Path(__file__).with_name('engine.py')), '--huawei-send'])
                command += ['--peer-ip', peer['host'], '--port', str(peer['port']), '--network-lan', '--seconds', '60',
                            '--display-name', self.engine.name, '--output', str(output)]
                if self.persistent: command += ['--identity-key', str(self.identity_path)]
                for path in snapshot_paths: command += ['--send-file', str(path)]
                child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                         start_new_session=True)
                children.append_group(child)
                self.engine.update(session, 'waiting', count=batch.count, total=batch.size)
                while child.poll() is None:
                    if output.exists():
                        try: state = json.loads(output.read_text())
                        except ValueError: pass
                        if state.get('receiver_accepted'):
                            self.engine.progress(session, state.get('data_bytes_queued', 0), batch.size)
                    try:
                        await asyncio.sleep(.2)
                    except asyncio.CancelledError:
                        # A cancel can race the phone's final DONE; read the last state first.
                        try: state = json.loads(output.read_text())
                        except (OSError, ValueError): pass
                        raise
                if output.exists(): state = json.loads(output.read_text())
                if state.get('status') == 'receiver_declined_or_cancelled':
                    # Phones set to "devices shared with" reject unknown senders with no prompt.
                    raise TransferError(t('The phone cancelled the transfer.', '对方已取消传输。') if state.get('receiver_accepted') else
                                        t('The phone declined the files. For the first transfer, set Huawei Share on the phone to Everyone; later transfers work with “Devices shared with”.',
                                          '对方已拒绝接收文件。首次传输时，请在手机的华为分享中选择“所有人可见”；之后选择“仅分享过的设备可见”也可接收。'))
                if not state.get('dfile_transfer_done_received'):
                    if connection_lost(state.get('error_type', ''), state.get('error_reason', '')):
                        raise BrokenPipeError(32, 'Huawei transfer connection closed')
                    raise ValueError('Huawei transfer did not complete')
                self.engine.update(session, 'complete', count=batch.count, total=batch.size, completed=batch.size)
        except asyncio.CancelledError:
            children.stop()
            if state.get('dfile_transfer_done_received'):
                # The phone already acknowledged every file: cancelling came too late.
                self.engine.update(session, 'complete', count=state.get('file_count'), total=state.get('total_bytes'),
                                   completed=state.get('total_bytes'))
            else:
                self.engine.update(session, 'cancelled')
            raise
        except Exception as error:
            self.emit('diagnostic', detail='huawei_send_failed', error_type=type(error).__name__)
            self.engine.update(session, 'failed', detail=error_detail(error, receiving=False))
        finally:
            try:
                children.close()
            finally:
                self.senders.pop(session['id'], None)
                await self.engine.reset(session)


def send_worker():
    sys.argv = [sys.argv[0], *sys.argv[2:]]
    protocol('huawei-transfer-probe').main()


def runtime_check():
    """Packaging check with no network or filesystem mutations."""
    local = LANAddress('en0', '192.168.30.2', ipaddress.ip_network('192.168.30.0/24'))
    host = '192.168.30.3'
    query = (b'\x50\x02\x00\x01\xbd\x02device_discover\xff'
             b'{"deviceId":"check","type":14,"wlanIp":"192.168.30.3","mode":1,'
             b'"capabilityBitmap":[256],"coapUri":"coap://192.168.30.3/device_discover"}\0')
    peer, _, _ = decode_advertisement(query, host, local, include_queries=True)
    if not peer.get('legacy') or peer['port'] is not None:
        raise RuntimeError('Huawei legacy discovery packaging check failed')
    try:
        decode_advertisement(query, host, local)
    except _RejectedDiscovery:
        pass
    else:
        raise RuntimeError('Portless search became a send endpoint')
    transfer = protocol('huawei-transfer-probe')
    protocol('huawei-receive-probe')
    protocol('huawei-receive-channels')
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
    print(json.dumps({'huawei_runtime_check': 'passed',
                      'send_max_file_bytes': transfer.batch_files.MAX_SEND_FILE,
                      'send_max_total_bytes': transfer.batch_files.MAX_SEND_TOTAL}), flush=True)
