# SPDX-License-Identifier: GPL-3.0-only
"""One-shot Union group exchange for the isolated interoperability trial.

This codec has no radio, network or filesystem access. The wire format doesn't
authenticate a peer. Verify the independent commitment before using a result.
"""
import base64
from dataclasses import dataclass
import hashlib
import hmac
import json
import re
import time

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat, load_der_public_key

from union_probe import _status, _unique_object


def _require(condition):
    if not condition:
        raise ValueError('Invalid Union trial message')


def _b64(value):
    return base64.b64encode(value).decode('ascii')


def _read(value):
    _require(type(value) is str and 0 < len(value) < 256 and value.isascii())
    raw = base64.b64decode(value, validate=True)
    _require(_b64(raw) == value)
    return raw


def _public(private):
    return private.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)


def _exchange(private, value):
    raw = _read(value)
    _require(len(raw) == 91)
    peer = load_der_public_key(raw)
    _require(isinstance(peer, ec.EllipticCurvePublicKey) and isinstance(peer.curve, ec.SECP256R1)
             and peer.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo) == raw)
    return private.exchange(ec.ECDH(), peer)


def _transform(shared, data):
    # Legacy OEM field codec only. It has no integrity tag. Never treat a
    # decryptable value as permission to switch networks or receive files.
    cipher = Cipher(algorithms.AES(shared), modes.CTR(b'0102030405060708')).encryptor()
    return cipher.update(data) + cipher.finalize()


@dataclass(frozen=True, repr=False)
class TrialGroup:
    id: str
    mac: str
    port: int
    freq: int
    ssid: str
    psk: str

    def __post_init__(self):
        _require(all(type(v) is str for v in (self.id, self.mac, self.ssid, self.psk)))
        _require(re.fullmatch('[0-9a-f]{16}', self.id) and self.mac == '02:00:00:00:00:43')
        _require(type(self.port) is int and 1024 <= self.port <= 65535)
        _require(type(self.freq) is int and 0 <= self.freq <= 7100)
        _require(re.fullmatch('DIRECT-AB-[0-9a-f]{10}', self.ssid) and re.fullmatch('[0-9a-f]{24}', self.psk))

    def digest(self):
        fields = (self.id, self.mac, self.port, self.freq, self.ssid, self.psk)
        return hashlib.sha256(''.join(str(v)+'\n' for v in fields).encode('ascii')).hexdigest()

    def encode(self, brand, status, expected_key_hash):
        _require(brand in ('HONOR', 'Xiaomi', 'vivo') and _status(status, brand) == 'union_ready')
        _require(isinstance(expected_key_hash, str) and re.fullmatch('[0-9a-f]{64}', expected_key_hash))
        info = json.loads(status)
        _require(info['mac'] == '02:00:00:00:00:42' and
                 hmac.compare_digest(hashlib.sha256(_read(info['key'])).hexdigest(), expected_key_hash))
        private = ec.generate_private_key(ec.SECP256R1())
        shared = _exchange(private, info['key'])
        data = dict(id=self.id, port=self.port, freq=self.freq, key=_b64(_public(private)))
        for field_name in ('mac', 'ssid', 'psk'):
            data[field_name] = _b64(_transform(shared, getattr(self, field_name).encode('ascii')))
        packet = json.dumps(data, separators=(',', ':')).encode('ascii')
        _require(len(packet) <= 512)
        return packet


class IncomingTrial:
    """One 9954 read, one 9953 write by the same central, then consume or discard."""

    def __init__(self, brand='HONOR', *, clock=time.monotonic):
        _require(brand in ('HONOR', 'Xiaomi', 'vivo'))
        self._brand = brand
        self._private = ec.generate_private_key(ec.SECP256R1())
        self._clock = clock
        self._peer = None
        self._deadline = None
        self.key_hash = hashlib.sha256(_public(self._private)).hexdigest()

    def prepared_status(self):
        """Stage public bytes in a GATT helper without starting the peer deadline."""
        _require(self._private is not None and self._peer is None)
        return json.dumps(dict(state=0, mac='02:00:00:00:00:42', key=_b64(_public(self._private))),
                          separators=(',', ':')).encode('ascii')

    def status(self, peer):
        _require(peer is not None)
        value = self.prepared_status()
        self._peer = peer
        self._deadline = self._clock() + 5
        return value

    def close(self):
        self._private = self._peer = self._deadline = None

    def accept(self, peer, data, *, expected_digest):
        private, central, deadline = self._private, self._peer, self._deadline
        self.close()
        _require(private is not None and central is not None and peer is central and self._clock() < deadline)
        _require(isinstance(data, bytes) and 0 < len(data) <= 512 and data.isascii())
        raw = json.loads(data, object_pairs_hook=_unique_object)
        _require(type(raw) is dict)
        if self._brand == 'Xiaomi':
            # The pinned Mi Share encoder emits its default transport options.
            for key, default in (('G', 1), ('M', 1), ('P', 2), ('transfer_mode', 0)):
                _require(type(raw.get(key)) is int and raw.pop(key) == default)
            raw.setdefault('freq', 0)
        _require(set(raw) == {'ssid', 'psk', 'mac', 'id', 'freq', 'port', 'key'})
        shared = _exchange(private, raw.pop('key'))
        for key in ('mac', 'ssid', 'psk'):
            raw[key] = _transform(shared, _read(raw[key])).decode('ascii')
        group = TrialGroup(**raw)
        _require(isinstance(expected_digest, str) and expected_digest.isascii()
                 and hmac.compare_digest(group.digest(), expected_digest))
        return group
