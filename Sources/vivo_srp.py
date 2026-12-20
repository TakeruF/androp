# SPDX-License-Identifier: GPL-3.0-only
"""Offline PC Suite SRP client for post-pairing interoperability tests.

No discovery, token acquisition, account access, socket or IPC. The caller
supplies a fresh synthetic pairing token and the two-message test channel.
"""
import asyncio
import hashlib
import json
import re
import secrets

from vivo_pc_upload import _unique, open_upload_handoff


# RFC 5054 2048-bit group, also used by PC Suite 7.2.0.0.
_N = int(
    'AC6BDB41324A9A9BF166DE5E1389582FAF72B6651987EE07FC3192943DB56050'
    'A37329CBB4A099ED8193E0757767A13DD52312AB4B03310DCD7F48A9DA04FD50'
    'E8083969EDB767B0CF6095179A163AB3661A05FBD5FAAAE82918A9962F0B93B8'
    '55F97993EC975EEAA80D740ADBF4FF747359D041D5C33EA71D281E446B14773B'
    'CA97B43A23FB801676BD207A436C6481F1D2B9078717461A5B9D32E688F87748'
    '544523B524B0D57D5EA77A2775D2ECFA032CFBDBF52FB3786160279004E57AE6'
    'AF874E7303CE53299CCC041C7BC308D82A5698F3A8D0C38271AE35F8E9DBFBB6'
    '94B5C803D89F7AE435DE236D525F54759B65E372FCD68EF20FA7111F9E4AFF73', 16)
_G = 2


def _hash(*parts):
    return hashlib.sha256(b''.join(parts)).digest()


def _minimal(value):
    return value.to_bytes((value.bit_length() + 7) // 8, 'big')


def _pad(value):
    return value.to_bytes(256, 'big')


_IDENTITY = _hash(b'vivo-pcsuite')
_MULTIPLIER = int.from_bytes(_hash(_minimal(_N), _pad(_G)), 'big')
_GROUP_HASH = bytes(a ^ b for a, b in zip(_hash(_minimal(_N)), _hash(_minimal(_G))))


def _hello(public):
    return (_IDENTITY.hex() + ':' + _minimal(public).hex()).encode('ascii')


def _answer(secret, public, password_hash, challenge):
    if not isinstance(challenge, bytes) or not re.fullmatch(rb'[0-9a-f]{512}:[0-9a-f]{512}', challenge):
        raise ValueError('Invalid PC Suite SRP challenge')
    salt = bytes.fromhex(challenge[:512].decode('ascii'))
    remote = int(challenge[513:], 16)
    if not 0 < remote < _N:
        raise ValueError('Invalid PC Suite public value')
    # PC Suite pads both public values for the scrambler only. Its verifier
    # hashes identity and password separately before including the salt.
    scramble = int.from_bytes(_hash(_pad(public), _pad(remote)), 'big')
    exponent = int.from_bytes(_hash(_IDENTITY, password_hash, salt), 'big')
    base = (remote - _MULTIPLIER * pow(_G, exponent, _N)) % _N
    if not scramble or not base:
        raise ValueError('Invalid PC Suite SRP parameters')
    shared = pow(base, secret + scramble * exponent, _N)
    key = _hash(_minimal(shared))
    proof = _hash(_GROUP_HASH, _hash(_IDENTITY), salt, _minimal(public), _minimal(remote), key)
    return proof.hex().encode('ascii'), _hash(_minimal(public), proof, key), key


async def exchange_paired_session(pairing_token, exchange):
    """Perform one exchange after the PC Suite capability check.

    exchange(path, body) returns bounded bytes for GET (body=None) or POST,
    raising on HTTP errors or redirects. Discovery cannot supply the token.
    """
    if (not isinstance(pairing_token, str) or not 1 <= len(pairing_token) <= 1024
            or any(not 33 <= ord(c) <= 126 for c in pairing_token)):
        raise ValueError('Missing PC Suite pairing token')
    async with asyncio.timeout(5):
        raw = await exchange('/test', None)
    if not isinstance(raw, bytes) or len(raw) > 4096:
        raise ValueError('Invalid PC Suite capabilities')
    try:
        info = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise ValueError('Invalid PC Suite capabilities') from None
    if (not isinstance(info, dict) or info.get('srpSupported') is not True
            or type(info.get('connBaseVersionCode')) is not int or info['connBaseVersionCode'] < 2501):
        raise ValueError('PC Suite SRP unavailable')
    secret = secrets.randbelow(_N - 2) + 1
    public = await asyncio.to_thread(pow, _G, secret, _N)
    async with asyncio.timeout(5):
        challenge = await exchange('/srp/auth', _hello(public))
    proof, expected, key = await asyncio.to_thread(
        _answer, secret, public, _hash(pairing_token.encode('ascii')), challenge)
    async with asyncio.timeout(5):
        reply = await exchange('/srp/verify', proof)
    return open_upload_handoff(reply, expected_server_proof=expected, session_key=key)
