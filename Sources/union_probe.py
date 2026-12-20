# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors

"""Opt-in, single-selection Union check. No Union credentials or writes.

Advertisement fields are UI hints, not proof of identity. Only bounded counts
and fixed categories reach diagnostics, never identifiers or exception text.
"""
import asyncio
import base64
from collections import Counter
import json
import re
import secrets
import sys
import time
import unicodedata

from bleak import BleakClient, BleakScanner
from bleak.exc import BleakBluetoothNotAvailableError, BleakBluetoothNotAvailableReason, BleakError
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import (
    Encoding, PublicFormat, load_der_public_key,
)

from peer_metadata import UNION_UUID, XIAOMI_BRANDS, union_metadata


def _uuid(short):
    return f'0000{short}-0000-1000-8000-00805f9b34fb'


_SUPPORTED = XIAOMI_BRANDS | {'vivo', 'iQOO', 'JOVI', 'HONOR'}
_MAC = re.compile(r'[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}')
_SELECTION_SECONDS = 30
_STATUS_FIELDS = {'state', 'mac', 'key', 'reason', 'frequency', 'band', 'dName',
                  'catShare', 'version', 'pv', 'transferLab'}


def _fault(exc):
    if isinstance(exc, BleakBluetoothNotAvailableError):
        reason = BleakBluetoothNotAvailableReason
        if exc.reason == reason.POWERED_OFF:
            return 'off'
        if exc.reason in (reason.DENIED_BY_USER, reason.DENIED_BY_SYSTEM, reason.DENIED_BY_UNKNOWN):
            return 'denied'
    if isinstance(exc, BleakError):
        return 'bluetooth'
    if isinstance(exc, TimeoutError):
        return 'timeout'
    if isinstance(exc, PermissionError):
        return 'permission'
    if isinstance(exc, ConnectionError):
        return 'disconnected'
    if isinstance(exc, OSError):
        return 'io'
    if isinstance(exc, (ValueError, TypeError)):
        return 'invalid'
    return 'other'


def _label(name):
    return unicodedata.normalize('NFKC', name).casefold()


def _candidate(ad):
    return _observation(ad)[0]


def _observation(ad, *, sender=False):
    # Require both records from this one observation, never join callbacks
    # using a name, Bluetooth address or an advertised token.
    if not any(isinstance(u, str) and u.lower() == UNION_UUID for u in ad.service_uuids):
        return None, 'union_none'
    if len(ad.service_data) < 2:
        return None, 'union_incomplete'
    if len(ad.service_uuids) != 1 or len(ad.service_data) != 2:
        return None, 'union_format'
    _, brand = union_metadata(ad.service_uuids, ad.service_data)
    if brand not in _SUPPORTED or len({u.lower() for u in ad.service_data}) != 2:
        return None, 'union_format'
    (first, primary), (second, response) = sorted(ad.service_data.items(), key=lambda kv: len(kv[1]))
    flags, model = int(first[4:6], 16), int(second[4:8], 16)
    if brand in XIAOMI_BRANDS:
        # Mi Share pads its repeated two-byte session token with zeroes.
        if flags > 0x1f or primary[2:] != bytes(4) or response[:8] != bytes(8):
            return None, 'union_format'
        token = primary[:2]
    else:
        # Stock MTAShareAdvertiser and BluetoothLeService use split IDs.
        if brand == 'HONOR':
            if flags not in (2, 3) or model not in (0, 0x0400, 0x0500):
                return None, 'union_format'
        else:
            # VivoShare 3.6 (V2219) predates the encrypted Direct flag.
            # Only the ordinary sender may list it to check for an independent
            # LAN service. The Direct write and legacy trial stay disabled.
            legacy = sender and brand == 'vivo' and flags in (0, 1)
            if model != 0 or (not legacy and flags not in (2, 3, 6, 7)):
                return None, 'union_format'
        token = primary + response[:10]
        # VivoShare 4.0 (PD2224), DeviceManager.b/j, uses all 94 printable
        # non-space ASCII characters. Its 16-byte ID can include an account
        # fragment. Never parse it as a name, retain it as trust or log it.
        if sender and brand in ('vivo', 'iQOO', 'JOVI'):
            valid = re.fullmatch(rb'[!-~]{16}', token)
        else:
            valid = re.fullmatch(rb'[A-Za-z0-9+/=_-]{6,16}', token.rstrip(b'\0'))
        if not valid:
            return None, 'union_format'
        if token.startswith(b'AB') and token[6:] == b'01234567CD':
            return None, 'union_lab_seen'
    if token in (bytes(len(token)), b'\xff' * len(token)):
        return None, 'union_format'
    # The 16-byte UTF-8 display field may end in a truncation tab. Do not
    # substitute the BLE local name or the OS's cached peripheral name.
    try:
        name = response[10:26].rstrip(b'\0').decode('utf-8')
    except UnicodeError:
        return None, 'union_no_name'
    truncated = name.endswith('\t')
    if truncated:
        name = name[:-1]
    if not name.isprintable() or not name.strip() or '\ufffd' in name:
        return None, 'union_no_name'
    name = name.strip() + ('…' if truncated else '')
    if re.search(r'(androp|transfer)[\W_]*lab', _label(name)):
        return None, 'union_lab_seen'
    return (brand, name, token), None


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _status(raw, brand, details=None, *, sender=False):
    # 9954 contains a receiver status, not the sender id from 9953.
    def outcome(category, code='union_status_invalid'):
        if details is not None:
            details['status'] = category
        return code

    if not isinstance(raw, (bytes, bytearray)) or not 1 <= len(raw) <= 512:
        return outcome('length')
    try:
        obj = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_object)
    except (ValueError, RecursionError):
        return outcome('json')
    if not isinstance(obj, dict):
        return outcome('object')
    if details is not None:
        # This set is broader than the accepted protocol. Unknown field names
        # may themselves contain private data, so collapse them to one flag.
        details['fields'] = sorted({k if k in _STATUS_FIELDS else 'other' for k in obj})
    if type(obj.get('state')) is not int:
        return outcome('state')
    # VivoShare 3.6 (V2219) reports a keyless Direct endpoint. Only
    # recognize this exact shape for the ordinary sender's explanation.
    # It cannot authorize a write or count as a ready receiver.
    legacy = (sender and brand == 'vivo'
              and obj.keys() == {'state', 'band', 'mac', 'v_apf', 'v_str'}
              and all(type(obj[k]) is int for k in ('band', 'v_apf', 'v_str')))
    allowed = {'state', 'mac', 'key'}
    if legacy:
        allowed.update(('band', 'v_apf', 'v_str'))
    elif brand in XIAOMI_BRANDS:
        allowed.update(('reason', 'frequency'))
    elif brand != 'HONOR':
        allowed.update(('band', 'dName'))
    if obj.keys() - allowed:
        return outcome('extra', 'union_unsupported')
    if obj['state'] == 1:
        return outcome('busy', 'union_busy')
    if obj['state'] != 0:
        return outcome('state')
    if 'reason' in obj:
        return outcome('reason')
    if any(type(obj[k]) is not int for k in ('frequency', 'band') if k in obj):
        return outcome('optional')
    if 'dName' in obj and not isinstance(obj['dName'], str):
        return outcome('optional')
    if not legacy and 'key' not in obj:
        return outcome('missing_key', 'union_unsupported')
    mac = obj.get('mac')
    if not isinstance(mac, str) or not _MAC.fullmatch(mac) or int(mac[:2], 16) & 1:
        return outcome('mac')
    if mac in ('00:00:00:00:00:00', '02:00:00:00:00:00'):
        return outcome('mac')
    if legacy:
        return outcome('missing_key', 'union_legacy')
    try:
        # Accept only the uncompressed X.509 SubjectPublicKeyInfo encoding
        # produced by the three stock receivers. No key agreement here.
        if not isinstance(obj['key'], str):
            return outcome('key')
        der = base64.b64decode(obj['key'], validate=True)
        if len(der) != 91:
            return outcome('key')
        key = load_der_public_key(der)
        if (not isinstance(key, ec.EllipticCurvePublicKey)
                or not isinstance(key.curve, ec.SECP256R1)
                or key.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo) != der
                or base64.b64encode(der).decode('ascii') != obj['key']):
            return outcome('key')
    except Exception:
        return outcome('key')
    return outcome('ready', 'union_ready')


def _resolve(services, allow_lan, details=None):
    union = [s for s in services if s.uuid.lower() == _uuid('9955')]
    lan = [s for s in services if s.uuid.lower() == _uuid('9999')]
    if details is not None:
        counts = ('none', 'one', 'multiple')
        details['service9955'] = counts[min(2, len(union))]
        details['service9999'] = counts[min(2, len(lan))]
    if len(union) > 1 or (allow_lan and len(lan) > 1):
        return 'union_ambiguous', None
    if allow_lan and lan:
        return 'lan', None
    if not union:
        return 'union_service_missing', None
    chars = union[0].characteristics
    reads = [c for c in chars if c.uuid.lower() == _uuid('9954')]
    writes = [c for c in chars if c.uuid.lower() == _uuid('9953')]
    def support(rows, prop):
        if len(rows) != 1:
            return 'multiple' if rows else 'none'
        return 'supported' if prop in rows[0].properties else 'unsupported'

    read, write = support(reads, 'read'), support(writes, 'write')
    if details is not None:
        details.update(char9954=read, char9953=write)
    if 'multiple' in (read, write):
        return 'union_ambiguous', None
    if read != 'supported':
        return 'union_status_missing', None
    if write != 'supported':
        return 'union_handoff_missing', None
    return 'union_reading', reads[0]


class UnionProbe:
    def __init__(self):
        self.clear()

    def clear(self):
        self._session = object()
        self._choices = {}
        self._expires = 0
        self.empty_reason = 'union_none'
        self.details = {}

    async def scan(self, seconds=20):
        self.clear()
        session = self._session
        details = self.details
        details.update(callbacks=0, uuid3331=0, primary6=0, response27=0,
                       paired=0, valid=0, candidates=0)
        seen = {}
        excluded = set()

        def count(field):
            details[field] = min(65535, details[field] + 1)

        def observe(device, ad):
            if session is not self._session or len(seen) > 128:
                return
            count('callbacks')
            address = device.address
            if not isinstance(address, str) or not address:
                return
            address = address.casefold()
            candidate, reason = _observation(ad)
            # Counts refer to individual callbacks, not distinct devices. A
            # pair must be present together, even if a later check rejects it.
            if reason != 'union_none':
                count('uuid3331')
                lengths = {len(v) for v in ad.service_data.values() if isinstance(v, bytes)}
                if 6 in lengths:
                    count('primary6')
                if 27 in lengths:
                    count('response27')
                if {6, 27} <= lengths:
                    count('paired')
            if candidate is None:
                excluded.add(reason)
                # Primary-only reports are normal. A second complete but
                # unsupported profile on this address is ambiguous.
                if len(ad.service_data) >= 2 and reason != 'union_none':
                    if seen.get(address):
                        excluded.add('union_changed')
                    seen[address] = None
                return
            count('valid')
            if address in seen:
                if not seen[address] or seen[address][0] != candidate:
                    excluded.add('union_changed')
                    seen[address] = None
            else:
                seen[address] = (candidate, device)

        try:
            options = {}
            if sys.platform == 'darwin':
                from discovery import LiveScannerCoreBluetooth
                options['backend'] = LiveScannerCoreBluetooth
            async with BleakScanner(detection_callback=observe, service_uuids=[UNION_UUID],
                                    **options):
                await asyncio.sleep(seconds)
        except BleakBluetoothNotAvailableError as exc:
            if session is self._session:
                details['fault'] = _fault(exc)
                self.empty_reason = {'off': 'union_bluetooth_off', 'denied': 'union_bluetooth_denied'}.get(
                    details['fault'], 'union_scan_failed')
            return []
        except Exception as exc:
            details['fault'] = _fault(exc)
            raise RuntimeError('union_scan_failed') from None
        if session is not self._session:
            return []
        if len(seen) > 128:
            self.empty_reason = 'union_overflow'
            return []
        # No user-visible way to disambiguate two identical display rows.
        candidates = [row for row in seen.values() if row]
        labels = Counter((brand, _label(name)) for (brand, name, _), _device in candidates)
        choices = []
        for (brand, name, _), device in candidates:
            if labels[brand, _label(name)] != 1:
                excluded.add('union_duplicate')
                continue
            choice = secrets.token_hex(16)
            self._choices[choice] = (brand, device)
            choices.append({'id': choice, 'brand': brand, 'name': name})
            if len(choices) == 20:
                break
        if not choices:
            # The scan is not bound to a particular phone. Prefer the most
            # actionable observation, independently of callback ordering.
            for code in ('union_duplicate', 'union_changed', 'union_no_name',
                         'union_lab_seen', 'union_format', 'union_incomplete'):
                if code in excluded:
                    self.empty_reason = code
                    break
        self._expires = time.monotonic() + _SELECTION_SECONDS
        details['candidates'] = len(choices)
        return choices

    async def check(self, choice_id, stage, try_lan=None):
        selected = self._choices.get(choice_id) if isinstance(choice_id, str) else None
        expired = time.monotonic() >= self._expires
        self._choices.clear()  # Consume the entire scan before the first await.
        if not selected or expired:
            stage('union_expired')
            return
        brand, device = selected
        session = self._session
        details = self.details
        details.update(brand=brand, mode='send' if try_lan is not None else 'check')
        failure = 'union_connect_failed'
        try:
            stage('union_connecting')
            async with asyncio.timeout(20):
                async with BleakClient(device, timeout=10) as client:
                    result, char = _resolve(list(client.services), try_lan is not None, details)
                    if session is not self._session:
                        result = 'union_expired'
                    elif char is not None:
                        failure = 'union_read_failed'
                        stage('union_reading')
                        result = _status(await client.read_gatt_char(char), brand, details)
        except Exception as exc:
            details['fault'] = _fault(exc)
            result = 'union_timeout' if isinstance(exc, TimeoutError) else failure
        if session is not self._session:
            result = 'union_expired'
        if result == 'lan':
            # Existing LAN code validates its own service and characteristics.
            # Do not prime the receiver's Wi-Fi Direct timeout by reading 9954.
            try:
                await try_lan(device)
            except Exception as exc:
                details['fault'] = _fault(exc)
                stage('union_connect_failed')
            return
        stage(result)
