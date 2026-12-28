# SPDX-License-Identifier: GPL-3.0-only
"""Verify the offline guest's fixed PC Suite SRP experiment on the host."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sys

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'Sources'))
from vivo_srp import _G, _N, _answer, _hello

_FIXTURE = b'anDrop offline SRP fixture v1'


def check(raw):
    if not isinstance(raw, str) or len(raw) > 4096:
        raise ValueError('Invalid vivo SRP fixture')
    fields = json.loads(raw)
    if (not isinstance(fields, dict) or set(fields) != {'hello','challenge','proof','server','sealed'}
            or not all(isinstance(v, str) for v in fields.values())
            or not re.fullmatch('[0-9a-f]{82}', fields['sealed'])):
        raise ValueError('Invalid vivo SRP transcript')
    secret = int.from_bytes(hashlib.sha256(_FIXTURE + b' exponent').digest(), 'big')
    public = pow(_G, secret, _N)
    if fields['hello'].encode('ascii') != _hello(public):
        raise ValueError('Unexpected vivo fixture client')
    proof, expected, key = _answer(secret, public, hashlib.sha256(_FIXTURE).digest(),
                                   fields['challenge'].encode('ascii'))
    if (not hmac.compare_digest(proof, fields['proof'].encode('ascii'))
            or not hmac.compare_digest(expected.hex(), fields['server'])):
        raise ValueError('PC Suite proof mismatch')
    sealed = bytes.fromhex(fields['sealed'])
    if AESGCM(key).decrypt(sealed[:12], sealed[12:], None) != b'anDropFixture':
        raise ValueError('PC Suite encrypted fixture mismatch')
    if os.environ.get('VIVO_MAC_CODEC') == '1':
        import vivo_mac_codec
        vivo_mac_codec.check(fields)
