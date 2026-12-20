# SPDX-License-Identifier: GPL-3.0-only
"""Offline HwNearby 11.1 CCMP v4 control exchange. No device I/O or transfer.

The clear opening is followed exclusively by mode 1 frames. There is no
default cipher, manufacturer key or trust-on-first-use path here. The caller
must supply a legitimate mode 1 provider and independent peer pins.
See scripts/research/huawei-ccmp/README.md for verification boundaries.
"""
from hashlib import sha256
import hmac
import re
import secrets
from time import monotonic
from typing import Protocol

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from honor_ble import Frame, FrameStream, _checksum, decode_fields, decode_number, encode_field, encode_number


class CcmpError(ValueError):
    """A terminal failure. Messages contain only fixed diagnostic codes."""


class ControlCipher(Protocol):
    """A trusted provider for the length-preserving mode 1 transport."""

    def encrypt(self, salt: bytes, data: bytes) -> bytes: ...
    def decrypt(self, salt: bytes, data: bytes) -> bytes: ...


_VERSIONS = bytes((1, 2, 3, 4))
_OAEP = padding.OAEP(mgf=padding.MGF1(hashes.SHA1()), algorithm=hashes.SHA256(), label=None)
_STAGES = {
    0: 'new', 1: 'hello', 2: 'hello_reply', 11: 'versions', 12: 'versions_reply',
    9: 'peer_key', 10: 'peer_key_reply', 13: 'challenge', 14: 'confirmation',
}
_SALT_SIZE = 8
# 0x7f, module 0, mode 1 containing one tag 1 with an eight-byte parameter.
_PREFIX = b'\x7f' + encode_number(0) + encode_field(1, encode_field(1, bytes(_SALT_SIZE)))[:-_SALT_SIZE]


def device_hash(der: bytes) -> bytes:
    """HwNearby public device hash. This public value alone cannot establish trust."""
    if type(der) is not bytes or len(der) < 16:
        raise CcmpError('public_key')
    return hmac.digest(der[:16], der, 'sha256')[:20]


def _public_bytes(key):
    return key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


def _summary(value):
    if type(value) is not bytes or not re.fullmatch(rb'[0-9A-F]{12}', value):
        raise CcmpError('summary')
    return value


def _hello(first, summary):
    return (encode_field(first, b'\x04') + encode_field(first + 2, summary)
            + encode_field(first + 4, b'\x02'))


def opening_frame(local_id: bytes) -> bytes:
    """The single unencrypted greeting. Does not establish any trust."""
    return Frame(0, _hello(1, _summary(local_id))).encode()


class FirstReply:
    """Recognize one mode 1 envelope across ATT notifications, without opening it.

    Only the frame shape and CRC are checked. A match proves neither the
    origin nor the semantics of the ciphertext. Never return its contents.
    """
    def __init__(self):
        self._pending = bytearray()
        self._ended = False

    def finish(self):
        self._pending.clear()
        self._ended = True

    def feed(self, chunk):
        if self._ended:
            raise CcmpError('sequence')
        try:
            if (not isinstance(chunk, (bytes, bytearray)) or not chunk
                    or len(chunk) + len(self._pending) > 512):
                raise CcmpError('mode1_size')
            buf = self._pending
            buf.extend(chunk)
            n = min(len(_PREFIX), len(buf))
            if buf[:n] != _PREFIX[:n]:
                raise CcmpError('mode1_frame')
            pos = len(_PREFIX) + _SALT_SIZE
            if len(buf) <= pos or (len(buf) == pos + 1 and not buf[pos] & 128):
                return False
            # The entire first response is bounded, so at most two EA length bytes.
            if not buf[pos] & 128 and not buf[pos+1] & 128:
                raise CcmpError('mode1_size')
            size, offset = decode_number(buf, pos)
            end = offset + size + 2
            if not size or end > 512 or len(buf) > end:
                raise CcmpError('mode1_size')
            if len(buf) < end:
                return False
            if _checksum(buf[:-2]) != buf[-2:]:
                raise CcmpError('mode1_frame')
        except ValueError:
            self.finish()
            raise CcmpError('mode1_frame') from None
        self.finish()
        return True


def _opening(packet):
    stream = FrameStream()
    frames = stream.feed(packet)
    stream.finish()
    if len(frames) != 1 or frames[0].module != 0:
        raise CcmpError('opening_frame')
    return frames[0].data


class CcmpSession:
    """One serial, single-use exchange. Pass complete, reassembled frames.

    Use a pre-verified SHA-256 pin of the peer's SPKI and its expected 20-byte
    device hash. Never derive either expectation from this session's packets.
    `established` only confirms the initiator's nonce exchange. A responder
    sending an encrypted reply has no proof the initiator could decrypt it.
    Neither result authorizes a transfer. Session material is not exported.
    """

    def __init__(self, initiator: bool, local_id: bytes, private_key: rsa.RSAPrivateKey,
                 expected_peer_key_sha256: bytes, *, expected_peer_device_hash: bytes,
                 control_cipher: ControlCipher | None = None):
        if type(initiator) is not bool:
            raise CcmpError('role')
        if not isinstance(private_key, rsa.RSAPrivateKey) or private_key.key_size != 2048:
            raise CcmpError('local_key')
        if (type(expected_peer_key_sha256) is not bytes or len(expected_peer_key_sha256) != 32
                or type(expected_peer_device_hash) is not bytes or len(expected_peer_device_hash) != 20):
            raise CcmpError('peer_pins')
        self._public = _public_bytes(private_key.public_key())
        if hmac.compare_digest(sha256(self._public).digest(), expected_peer_key_sha256):
            raise CcmpError('reflected_key')
        self._summary = _summary(local_id)
        self._private = private_key
        self._pin = expected_peer_key_sha256
        self._hash = expected_peer_device_hash
        self._cipher = control_cipher
        self._peer = self._nonce = None
        self._salts = set()
        self._next = 0 if initiator else 1
        self._deadline = monotonic() + 5

    @property
    def stage(self):
        return _STAGES.get(self._next, self._next)

    @property
    def failed(self):
        return self._next == 'failed'

    @property
    def established(self):
        return self._next == 'confirmed'

    @property
    def response_sent(self):
        return self._next == 'response_sent'

    def _finish(self, state):
        self._next = state
        self._private = self._peer = self._nonce = self._cipher = None
        self._salts.clear()

    def _check_time(self):
        if monotonic() >= self._deadline:
            raise CcmpError('timeout')

    def start(self) -> bytes:
        try:
            self._check_time()
            if self._next != 0:
                raise CcmpError('sequence')
            self._next = 2
            return opening_frame(self._summary)
        except CcmpError:
            self._finish('failed')
            raise

    def _crypt(self, salt, data, *, encrypt):
        if self._cipher is None:
            raise CcmpError('mode1_unavailable')
        if salt in self._salts:
            raise CcmpError('repeated_salt')
        self._salts.add(salt)
        try:
            operation = self._cipher.encrypt if encrypt else self._cipher.decrypt
            result = operation(salt, data)
        except Exception:
            # A provider may include sensitive data in its exception text.
            raise CcmpError('mode1_provider') from None
        if type(result) is not bytes or len(result) != len(data) or result == data:
            raise CcmpError('mode1_provider')
        return result

    def _seal(self, data):
        salt = secrets.token_bytes(_SALT_SIZE)
        ciphertext = self._crypt(salt, data, encrypt=True)
        body = _PREFIX + salt + encode_number(len(ciphertext)) + ciphertext
        return body + _checksum(body)

    def _open(self, packet):
        if not packet.startswith(_PREFIX) or _checksum(packet[:-2]) != packet[-2:]:
            raise CcmpError('mode1_frame')
        end = len(_PREFIX) + _SALT_SIZE
        size, offset = decode_number(packet, end)
        if not size or offset + size != len(packet) - 2:
            raise CcmpError('mode1_size')
        return self._crypt(packet[len(_PREFIX):end], packet[offset:-2], encrypt=False)

    def _verify_key(self, der):
        if (not hmac.compare_digest(sha256(der).digest(), self._pin)
                or not hmac.compare_digest(device_hash(der), self._hash)):
            raise CcmpError('peer_key_mismatch')
        key = serialization.load_der_public_key(der)
        if not isinstance(key, rsa.RSAPublicKey) or key.key_size != 2048 or _public_bytes(key) != der:
            raise CcmpError('peer_key_format')
        self._peer = key

    def _exchange(self, data):
        tag = self._next
        fields = decode_fields(data, limit=3)
        if tag in (1, 2):
            if len(fields) != 3 or _hello(tag, _summary(fields[1][1])) != data:
                raise CcmpError('hello_profile')
            if tag == 1:
                self._next = 11
                return _hello(2, self._summary)
            self._next = 12
            return encode_field(11, _VERSIONS)
        if len(fields) != 1 or fields[0][0] != tag:
            raise CcmpError('sequence')
        value = fields[0][1]
        if tag in (11, 12):
            if value != _VERSIONS:
                raise CcmpError('version_profile')
            if tag == 11:
                self._next = 9
                return encode_field(12, _VERSIONS)
            self._next = 10
            return encode_field(9, self._public)
        if tag in (9, 10):
            self._verify_key(value)
            if tag == 9:
                self._next = 13
                return encode_field(10, self._public)
            self._next = 14
            self._nonce = secrets.token_bytes(16)
            return encode_field(13, self._peer.encrypt(self._nonce, _OAEP))
        if tag not in (13, 14) or len(value) != 256:
            raise CcmpError('challenge_frame')
        plaintext = self._private.decrypt(value, _OAEP)
        if tag == 13:
            if len(plaintext) != 16:
                raise CcmpError('challenge')
            reply = secrets.token_bytes(32) + plaintext
            return encode_field(14, self._peer.encrypt(reply, _OAEP))
        if len(plaintext) != 48 or not hmac.compare_digest(plaintext[32:], self._nonce):
            raise CcmpError('confirmation')
        return None

    def receive(self, packet: bytes) -> bytes | None:
        """Return the next frame or None on confirmed nonce. Errors are terminal."""
        try:
            self._check_time()
            if self._next not in _STAGES or self._next == 0:
                raise CcmpError('sequence')
            if type(packet) is not bytes or not 0 < len(packet) <= 512:
                raise CcmpError('packet_size')
            incoming = self._next
            data = _opening(packet) if incoming == 1 else self._open(packet)
            reply = self._exchange(data)
            result = self._seal(reply) if reply is not None else None
            self._check_time()
            if incoming == 13:
                self._finish('response_sent')
            elif incoming == 14:
                self._finish('confirmed')
            return result
        except CcmpError:
            self._finish('failed')
            raise
        except (ValueError, UnsupportedAlgorithm):
            self._finish('failed')
            raise CcmpError('invalid_packet') from None
