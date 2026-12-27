# SPDX-License-Identifier: GPL-3.0-only
"""Single-use Xiaomi account registration helper. Only the Swift host persists a record."""
import asyncio
import base64
from datetime import datetime, timezone
import json
import math
import os
import re
import secrets
import select
import stat
import struct
import sys
import time
import zlib

import aiohttp
from cryptography import x509
from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

import xiaomi_identity as identity

_HEADERS = {'User-Agent': 'anDrop (com.takeruf.anDrop; Mac; Darwin)',
            'Accept-Encoding': 'identity'}
# MACBOOK, as Mi Clip registers a Mac (account.rs device_certificate). It is part
# of the certificate, so earlier registrations (OTHER_PC, 21) must link again.
# No caller-selectable device type or application identity.
DEVICE_TYPE = 14
_REGISTRATION_SECONDS = 90  # Also enforced independently by XiaomiAccountReply.
_MAX_RECORD = 16384
_MAX_COMMAND = 4 * ((_MAX_RECORD + 2) // 3) + 128
_FIELDS = {'version', 'userID', 'deviceID', 'deviceType', 'privateKey', 'issuer',
           'certificate', 'expiresAt'}
_PEM = serialization.Encoding.PEM


class LinkError(ValueError):
    """Only fixed, non-sensitive failure reasons may cross the pipe."""


def _require(condition):
    if not condition:
        raise LinkError('invalid')


def _object(data):
    _require(b'\r' not in data and b'\n' not in data)
    value = json.loads(data.decode('utf-8'), object_pairs_hook=identity._object)
    _require(type(value) is dict)
    return value


def _encode(obj):
    return json.dumps(obj, separators=(',', ':')).encode('ascii')


def _private_pem(key):
    return key.private_bytes(_PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode('ascii')


def _expiry(issuer, leaf):
    return int(min(issuer.not_valid_after_utc, leaf.not_valid_after_utc).timestamp())


def _certificate(text, *, ca):
    raw = text.encode('ascii')
    cert = x509.load_pem_x509_certificate(raw)
    _require(cert.public_bytes(_PEM) == raw)
    for ext in cert.extensions:
        if isinstance(ext.value, x509.BasicConstraints):
            _require(ext.value.ca == ca)
        elif isinstance(ext.value, x509.KeyUsage):
            _require(ext.value.key_cert_sign if ca else ext.value.digital_signature)
        elif ext.critical and isinstance(ext.value, x509.UnrecognizedExtension):
            raise LinkError('invalid')
    return cert


def _validate(data):
    _require(type(data) is bytes and 0 < len(data) <= _MAX_RECORD)
    record = _object(data)
    _require(record.keys() == _FIELDS)
    _require(type(record['version']) is int and record['version'] == 1)
    _require(type(record['deviceType']) is int and record['deviceType'] == DEVICE_TYPE)
    _require(type(record['expiresAt']) is int and record['expiresAt'] > 0)
    _require(re.fullmatch(r'[1-9][0-9]{0,31}', record['userID']))
    _require(re.fullmatch(r'androp-mac-[0-9a-f]{32}', record['deviceID']))

    raw_key = record['privateKey'].encode('ascii')
    _require(len(raw_key) <= 512 and raw_key.startswith(b'-----BEGIN PRIVATE KEY-----\n'))
    key = serialization.load_pem_private_key(raw_key, password=None)
    _require(isinstance(key, ec.EllipticCurvePrivateKey) and isinstance(key.curve, ec.SECP256R1))
    _require(_private_pem(key) == record['privateKey'])
    issuer = _certificate(record['issuer'], ca=True)
    leaf = _certificate(record['certificate'], ca=False)
    # The issuer comes from the authenticated IDM exchange and then the host's
    # Keychain. An offline consistency check cannot establish an external root.
    if issuer.subject == issuer.issuer:
        issuer.verify_directly_issued_by(issuer)
    _require(issuer.public_key() != key.public_key())
    name = identity._device_name(record['deviceID'], record['userID'], DEVICE_TYPE)
    identity._verify_device(issuer, leaf, name, key)
    _require(record['expiresAt'] == _expiry(issuer, leaf))
    now = datetime.now(timezone.utc)
    _require(max(issuer.not_valid_before_utc, leaf.not_valid_before_utc) <= now)
    if now.timestamp() >= record['expiresAt']:
        raise LinkError('expired')
    return record


def validate_record(data: bytes) -> dict:
    """Check an in-memory host record without networking or exposing parser errors."""
    try:
        return _validate(data)
    except LinkError as exc:
        reason = str(exc)
    except Exception:
        reason = 'invalid'
    raise LinkError(reason)


def _check_png(image):
    # Bound both the encoded response and the raster presented to the host.
    _require(len(image) <= 256 * 1024 and image.startswith(b'\x89PNG\r\n\x1a\n'))
    offset = 8
    pixels = False
    while offset + 12 <= len(image):
        size, tag = struct.unpack_from('>I4s', image, offset)
        end = offset + 12 + size
        _require(end <= len(image))
        _require(zlib.crc32(image[offset + 4:end - 4]) == int.from_bytes(image[end - 4:end], 'big'))
        if offset == 8:
            _require(tag == b'IHDR' and size == 13)
            width, height = struct.unpack_from('>II', image, offset + 8)
            _require(64 <= width <= 1024 and width == height)
        elif tag == b'IEND':
            _require(size == 0 and pixels and end == len(image))
            return
        else:
            _require(tag not in (b'IHDR', b'acTL', b'fcTL', b'fdAT', b'iCCP', b'zTXt', b'iTXt'))
            pixels |= tag == b'IDAT' and size > 0
        offset = end
    raise LinkError('invalid')


async def _send_once(request, handler):
    # aiohttp retries a GET on these errors, even when the server may have
    # consumed the poll or STS ticket. Stop inside its retry loop.
    try:
        return await handler(request)
    except (aiohttp.ServerDisconnectedError, aiohttp.ClientOSError):
        raise identity.IdentityError('https_failed') from None


async def _link(emit):
    sign_in = identity._BetaDeadline(identity._BETA_SIGN_IN_SECONDS)
    registration = None
    pending = None
    displayed = False

    async def stage_qr(image, seconds, *, poll_url):
        nonlocal pending
        _require(pending is None and not displayed)
        _check_png(image)
        pending = (poll_url, identity._b64(image), seconds)
        sign_in.remaining()

    class SignInRequest(aiohttp.ClientRequest):
        async def send(self, conn):
            # aiohttp's headers trace runs *before* the GET is written.
            # send() returns after dispatch, before waiting for the long reply.
            response = await super().send(conn)
            try:
                self.sent(self.method, self.url)
            except BaseException:
                response.close()
                raise
            return response

        @staticmethod
        def sent(method, url):
            nonlocal pending, displayed
            if pending is None:
                return
            expected, png, seconds = pending
            _require(method == 'GET' and url == expected and not displayed)
            pending = None
            emit(event='qr', png=png, seconds=min(seconds, math.ceil(sign_in.remaining())))
            displayed = True
            sign_in.remaining()

    def approved():
        nonlocal registration
        _require(displayed and registration is None)
        sign_in.remaining()
        registration = identity._BetaDeadline(_REGISTRATION_SECONDS)
        deadline.reschedule(registration.end)
        emit(event='approved')
        registration.remaining()

    try:
        async with asyncio.timeout_at(sign_in.end) as deadline:
            async with aiohttp.ClientSession(headers=_HEADERS, trust_env=False, auto_decompress=False,
                                             request_class=SignInRequest, middlewares=(_send_once,)) as client:
                credentials = await identity._sign_in(client, stage_qr, beta=True, on_approved=approved,
                                                      deadline=sign_in)
            try:
                _require(registration is not None)
                registration.remaining()
                user_id = credentials['UserId']
                device_id = 'androp-mac-' + secrets.token_hex(16)
                key, issuer, leaf = await identity._issue(credentials, device_id, DEVICE_TYPE, headers=_HEADERS,
                                                          beta=True, deadline=registration)
            finally:
                credentials.clear()
            data = _encode(dict(version=1, userID=user_id, deviceID=device_id, deviceType=DEVICE_TYPE,
                                privateKey=_private_pem(key), issuer=issuer.public_bytes(_PEM).decode('ascii'),
                                certificate=leaf.public_bytes(_PEM).decode('ascii'), expiresAt=_expiry(issuer, leaf)))
            validate_record(data)
            registration.remaining()
            return data
    except Exception:
        # A late refusal or malformed reply can arrive before the event loop
        # runs its timer. Check the active phase before classifying the error.
        (registration or sign_in).remaining()
        raise


def _command(line, emit):
    _require(len(line) <= _MAX_COMMAND and line.endswith(b'\n'))
    request = _object(line[:-1])
    if request.get('command') == 'link':
        _require(request.keys() == {'command', 'consent'})
        if request['consent'] is not True:
            raise LinkError('denied')
        data = asyncio.run(_link(emit), debug=False)
        emit(event='registered', record=identity._b64(data))
    elif request.get('command') == 'check':
        _require(request.keys() == {'command', 'record'} and type(request['record']) is str)
        data = base64.b64decode(request['record'], validate=True)
        _require(identity._b64(data) == request['record'])
        validate_record(data)
        emit(event='valid')
    else:
        raise LinkError('invalid')


def _pipe(stream):
    fd = stream.fileno()
    info = os.fstat(fd)
    _require(stat.S_ISFIFO(info.st_mode) and info.st_nlink == 0)
    return fd


def _read(fd):
    # Swift closes its write end after one frame. Reject a second command
    # before contacting any service, even if it arrives in a separate write.
    # Allow for the host's live signature check before it sends the command.
    deadline = time.monotonic() + 15
    data = bytearray()
    while len(data) <= _MAX_COMMAND:
        if not select.select([fd], [], [], max(0, deadline - time.monotonic()))[0]:
            raise TimeoutError
        chunk = os.read(fd, _MAX_COMMAND + 1 - len(data))
        if not chunk:
            return bytes(data)
        data.extend(chunk)
    raise LinkError('invalid')


def _emit(**event):
    fd = _pipe(sys.stdout)
    remaining = memoryview(_encode(event) + b'\n')
    deadline = time.monotonic() + 5
    while remaining:
        if not select.select([], [fd], [], max(0, deadline - time.monotonic()))[1]:
            raise TimeoutError
        remaining = remaining[os.write(fd, remaining[:select.PIPE_BUF]):]


def main() -> int:
    """One anonymous pipe pair, one command and no engine IPC or diagnostics."""
    try:
        _pipe(sys.stdout)
        _command(_read(_pipe(sys.stdin)), _emit)
        return 0
    except LinkError as exc:
        reason = str(exc)
    except identity.IdentityError as exc:
        reason = {'not_approved': 'denied', 'qr_login_failed': 'qrLoginFailed', 'https_failed': 'network',
                  'expired': 'expired', 'timed_out': 'timeout'}.get(str(exc), 'invalid')
    except TimeoutError:
        reason = 'timeout'
    except (aiohttp.ClientError, OSError):
        reason = 'network'
    except (ValueError, RecursionError, InvalidSignature, InvalidTag):
        reason = 'invalid'
    except Exception:
        reason = 'unavailable'
    try:
        if reason not in ('invalid', 'expired', 'denied', 'qrLoginFailed', 'network', 'timeout', 'unavailable'):
            reason = 'unavailable'
        _emit(event='failed', reason=reason)
    except Exception:
        pass  # No fallback channel if the host closed its pipe.
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
