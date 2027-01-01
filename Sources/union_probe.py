# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors

"""Opt-in, single-selection Union check. No Union credentials or writes.

Advertisement fields are UI hints, not proof of identity. Only bounded counts
and fixed categories reach diagnostics, never identifiers or exception text.
"""
import base64
import json
import re
import unicodedata

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import (
    Encoding, PublicFormat, load_der_public_key,
)

from peer_metadata import UNION_UUID, XIAOMI_BRANDS, union_metadata


def _uuid(short):
    return f'0000{short}-0000-1000-8000-00805f9b34fb'


_SUPPORTED = XIAOMI_BRANDS | {'vivo', 'iQOO', 'JOVI', 'HONOR'}
_MAC = re.compile(r'[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}')
_STATUS_FIELDS = {'state', 'mac', 'key', 'reason', 'frequency', 'band', 'dName',
                  'catShare', 'version', 'pv', 'transferLab'}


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
    field = response[10:26].rstrip(b'\0')
    marked = field.endswith(b'\t')
    raw_name = field[:-1] if marked else field
    truncated = marked
    try:
        name = raw_name.decode('utf-8')
    except UnicodeDecodeError as error:
        # A Chinese character can straddle the fixed byte boundary. Only
        # accept an incomplete final sequence in an otherwise full field.
        if (not sender or brand not in ('HONOR', 'vivo', 'iQOO', 'JOVI')
                or len(field) != 16 or error.reason != 'unexpected end of data'):
            return None, 'union_no_name'
        name = raw_name[:error.start].decode('utf-8')
        truncated = True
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
