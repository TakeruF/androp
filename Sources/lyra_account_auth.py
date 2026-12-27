# SPDX-License-Identifier: GPL-3.0-only
"""In-memory Lyra account authentication for the signed anDrop engine.

Protocol reference: HyperClix, copyright (c) 2026 linglitel (MIT), see
../ThirdPartyNotices/HyperClix-LICENSE.txt (transport/auth.rs, identity/account.rs,
session/device.rs, common/mod.rs, auth.proto and messages/auth.rs).

The host supplies an approved registration and owns revocation and consent.
Only a completed exchange identifies the peer. Service and file authorization
remain separate. No login, transport, persistence, logging or alternate mode.
"""
import base64
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import wraps
import hashlib
import re
import secrets
import sys
import warnings

from cryptography import x509
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

import xiaomi_identity as identity
from lyra_account_codec import bundle_id, fields, pb
import xiaomi_link

_DER = serialization.Encoding.DER
_SIGNATURE = ec.ECDSA(hashes.SHA256())
_PAIR_SALT = bytes.fromhex('329bfc53393655d75ab08398ca9191effaa337f2e0beb573b1f9a3d015576480')
_CERT_SALT = bytes.fromhex('5ed5a3f836f6b54f7b1efad02714d5177b8a1f0f19e369cc0be8d98ba6297317')
_FLAG = pb((1, 1))
_MAX_CERT = 16384
_MAX_RECORDS = 65536


class AuthError(ValueError):
    """Fixed failure only. Discard the connection on any error."""

    def __init__(self):
        super().__init__('account_auth_failed')


def _require(condition):
    if not condition:
        raise AuthError()


def _guard(function):
    """Do not propagate parser/library exceptions or chain their input."""
    @wraps(function)
    def guarded(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except Exception:
            if args and isinstance(args[0], _Session):
                args[0].close()
        raise AuthError()
    return guarded


def _current(*certificates):
    now = datetime.now(timezone.utc)
    return all(c.not_valid_before_utc <= now < c.not_valid_after_utc for c in certificates)


def _check_profile(cert, *, ca):
    _require(isinstance(cert.signature_hash_algorithm, (hashes.SHA256, hashes.SHA384, hashes.SHA512)))
    public = cert.public_key()
    if ca:
        _require((isinstance(public, rsa.RSAPublicKey) and public.key_size >= 2048)
                 or (isinstance(public, ec.EllipticCurvePublicKey)
                     and isinstance(public.curve, (ec.SECP256R1, ec.SECP384R1, ec.SECP521R1))))
    else:
        _require(isinstance(public, ec.EllipticCurvePublicKey)
                 and isinstance(public.curve, ec.SECP256R1))
    # The registered lv2 certificate is the pinned issuer, never a peer-supplied
    # trust store. Respect role restrictions, including on legacy v3 records
    # which may omit BasicConstraints or KeyUsage altogether.
    for ext in cert.extensions:
        value = ext.value
        if isinstance(value, x509.BasicConstraints):
            _require(value.ca == ca)
        elif isinstance(value, x509.KeyUsage):
            _require(value.key_cert_sign if ca else value.digital_signature and not value.key_cert_sign)
        elif isinstance(value, x509.ExtendedKeyUsage):
            # No narrower application purpose is defined for this profile.
            _require(x509.oid.ExtendedKeyUsageOID.ANY_EXTENDED_KEY_USAGE in value)
        elif ext.critical:
            raise AuthError()


def _check_authority(issuer, leaf):
    # Direct signature and DN verification alone do not compare an explicit
    # authority certificate serial or an issuer-provided key identifier.
    try:
        authority = leaf.extensions.get_extension_for_class(x509.AuthorityKeyIdentifier).value
    except x509.ExtensionNotFound:
        return
    if authority.authority_cert_serial_number is not None:
        _require(authority.authority_cert_serial_number == issuer.serial_number
                 and x509.DirectoryName(issuer.issuer) in authority.authority_cert_issuer)
    if authority.key_identifier is not None:
        try:
            identifier = issuer.extensions.get_extension_for_class(x509.SubjectKeyIdentifier).value
        except x509.ExtensionNotFound:
            return  # No SKI to compare. The pinned issuer signature is still mandatory.
        _require(authority.key_identifier == identifier.digest)


def _hex_digest(text):
    return hashlib.sha256(text.encode('ascii')).hexdigest().upper()


@_guard
def load_account(record: bytes):
    """Revalidate bytes obtained directly from the native host's registration pipe."""
    if getattr(sys, 'frozen', False):
        _require(bundle_id() == 'com.takeruf.anDrop')
    data = xiaomi_link.validate_record(record)
    issuer = x509.load_pem_x509_certificate(data['issuer'].encode('ascii'))
    leaf = x509.load_pem_x509_certificate(data['certificate'].encode('ascii'))
    _check_profile(issuer, ca=True)
    _check_profile(leaf, ca=False)
    _check_authority(issuer, leaf)
    key = serialization.load_pem_private_key(data['privateKey'].encode('ascii'), password=None)
    return _Account(_hex_digest(data['deviceID']), _hex_digest(data['userID']),
                    data['userID'], issuer, leaf, key)


@dataclass(frozen=True, slots=True, repr=False)
class Peer:
    """Use equality for continuity, including both leaf certificates and issuer."""
    full_id: str
    device_type: int
    _leaf: x509.Certificate
    _local: x509.Certificate
    _issuer: x509.Certificate

    @property
    def short_id(self):
        return self.full_id[:8]

    def _valid(self):
        return _current(self._issuer, self._local, self._leaf)

    @_guard
    def verify_share_proof(self, raw: bytes) -> None:
        """Proof inside this peer's already authenticated connection."""
        proof = fields(raw)
        _require(self._valid() and proof.keys() == {1, 2}
                 and type(proof[1]) is bytes and len(proof[1]) == 32)
        self._leaf.public_key().verify(proof[2], proof[1], _SIGNATURE)

    @_guard
    def verify_device_credential(self, raw: bytes) -> None:
        """Additional binding inside the authenticated Networking channel only."""
        _require(self._valid())
        message = fields(raw)
        _require(message.keys() == {1, 2, 3} and type(message[1]) is bytes
                 and len(message[1]) == 32 and message[2] == self._leaf.public_bytes(_DER))
        self._leaf.public_key().verify(message[3], message[1], _SIGNATURE)


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _Account:
    full_id: str
    account_id: str
    _uid: str
    _issuer: x509.Certificate
    _leaf: x509.Certificate
    _key: ec.EllipticCurvePrivateKey
    device_type = xiaomi_link.DEVICE_TYPE  # Checked by validate_record.

    @property
    def short_id(self):
        return self.full_id[:8]

    @_guard
    def share_proof(self) -> bytes:
        _require(_current(self._issuer, self._leaf))
        challenge = secrets.token_bytes(32)
        return pb((1, challenge), (2, self._key.sign(challenge, _SIGNATURE)))

    @_guard
    def device_credential(self) -> bytes:
        _require(_current(self._issuer, self._leaf))
        nonce = secrets.token_bytes(32)
        return pb((1, nonce), (2, self._leaf.public_bytes(_DER)),
                  (3, self._key.sign(nonce, _SIGNATURE)))

    @_guard
    def client(self, peer_type, expected_short, *, expected_full=None, peer=None, cached=False):
        return _Session(self, False, peer_type, expected_short, expected_full, peer, cached)

    @_guard
    def server(self, peer_type, expected_short, *, expected_full=None, peer=None, cached=False):
        return _Session(self, True, peer_type, expected_short, expected_full, peer, cached)

    def _verify_leaf(self, der, peer_type, short, full):
        _require(type(der) is bytes and 0 < len(der) <= _MAX_CERT)
        leaf = x509.load_der_x509_certificate(der)
        _require(leaf.public_bytes(_DER) == der and _current(self._issuer, self._leaf, leaf))
        _check_profile(leaf, ca=False)
        leaf.verify_directly_issued_by(self._issuer)
        _check_authority(self._issuer, leaf)
        _require(leaf.public_key() not in (self._key.public_key(), self._issuer.public_key()))
        # Lyra embeds two full base64url SHA-256 values in the CN, exceeding
        # the X.520 display limit. Match the exact grammar before accepting it.
        with warnings.catch_warnings():
            warnings.filterwarnings('ignore', message="Attribute's length must be >= 1 and <= 64.*",
                                    category=UserWarning)
            cn, = leaf.subject.get_attributes_for_oid(x509.oid.NameOID.COMMON_NAME)
        match = re.fullmatch(r'lyra\.([A-Za-z0-9_-]{43})\.([A-Za-z0-9_-]{43})\.'
                             r'([1-9][0-9]?)(?:\.(0|[1-9][0-9]{0,9}))?', cn.value)
        _require(match and int(match[3]) == peer_type)
        flags = int(match[4] or '0')
        _require(flags < 1 << 32 and not flags & 1)  # No IoT branch.
        did = base64.urlsafe_b64decode(match[2] + '=')
        _require(len(did) == 32 and base64.urlsafe_b64encode(did).decode('ascii')[:-1] == match[2])
        _require(secrets.compare_digest(match[1], identity._digest(match[2] + self._uid)))
        peer_id = did.hex().upper()
        _require(peer_id != self.full_id and peer_id[:8] == short
                 and (full is None or peer_id == full))
        return Peer(peer_id, peer_type, leaf, self._leaf, self._issuer)


class _Records:
    """HyperClix common AES-256-GCM records. One nonce space for both directions."""

    def __init__(self, key):
        self._cipher = AESGCM(key)
        self._used = set()

    def _remember(self, nonce):
        _require(len(self._used) < _MAX_RECORDS and nonce not in self._used)
        self._used.add(nonce)

    def seal(self, data):
        _require(type(data) is bytes and 0 < len(data) <= 65535)
        nonce = secrets.token_bytes(12)
        self._remember(nonce)
        return nonce + self._cipher.encrypt(nonce, data, None)

    def open(self, data):
        _require(type(data) is bytes and 28 < len(data) <= 65535 + 28)
        nonce = data[:12]
        self._remember(nonce)
        return self._cipher.decrypt(nonce, data[12:], None)


class _Session:
    """One ordered AuthEnvelope exchange. Neither a bare key nor a short ID suffices."""

    def __init__(self, account, server, peer_type, short, full, peer, cached):
        _require(_current(account._issuer, account._leaf))
        _require(type(peer_type) is int and peer_type in (1, 2, xiaomi_link.DEVICE_TYPE))
        _require(type(short) is str and re.fullmatch('[0-9A-F]{8}', short)
                 and short != account.short_id)
        _require(full is None or (type(full) is str and re.fullmatch('[0-9A-F]{64}', full)
                                  and full.startswith(short)))
        _require(type(cached) is bool and (not cached or peer is not None))
        if peer is not None:
            _require(type(peer) is Peer and peer == account._verify_leaf(
                peer._leaf.public_bytes(_DER), peer_type, short, full))
        self._account = account
        self._peer_type, self._short, self._full = peer_type, short, full
        self._peer = peer
        self._cached = cached
        self._family, self._subkind, self._tag = (4, 5, 7) if cached else (2, 4, 6)
        self._capability, self._cipher = (64, 2) if cached else (16, 8)
        self._next = 1 if server else 0
        self._ephemeral = ec.generate_private_key(ec.SECP256R1())
        self._point = self._ephemeral.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        self._nonce = secrets.token_bytes(32)
        self._private_data = self._records = self._shared = self._exchange_records = None

    def _valid(self):
        if self._peer is not None:
            return self._peer._valid()
        return _current(self._account._issuer, self._account._leaf)

    def _release_exchange(self):
        self._ephemeral = self._shared = self._exchange_records = self._account = None

    def close(self):
        self._next = -1
        self._release_exchange()
        self._private_data = self._records = self._peer = None

    @property
    def complete(self):
        if self._next == 5 and not self._valid():
            self.close()
        return self._next == 5

    @property
    @_guard
    def peer(self):
        _require(self.complete)
        return self._peer

    @_guard
    def encrypt(self, data: bytes) -> bytes:
        _require(self.complete)
        return self._records.seal(data)

    @_guard
    def decrypt(self, data: bytes) -> bytes:
        _require(self.complete)
        return self._records.open(data)

    def try_decrypt(self, data):
        """decrypt() for a session that other channels share. A record made with
        another key is refused without ending the session."""
        _require(self.complete)
        try:
            return self._records.open(data)
        except (InvalidTag, AuthError):
            return None

    @_guard
    def take_private_data(self) -> bytes | None:
        _require(self.complete)
        data, self._private_data = self._private_data, None
        return data

    def _suite(self):
        point = pb((1, 1), (2, self._point))
        return pb((1, 1), (2, self._nonce), (3, self._capability), (4, self._cipher), (5, point))

    def _exchange(self, raw, *, server):
        suite = fields(raw)
        _require(suite.keys() == {1, 2, 3, 4, 5} and suite[1] == 1
                 and suite[3] == self._capability and suite[4] == self._cipher)
        nonce = suite[2]
        _require(type(nonce) is bytes and len(nonce) == 32 and nonce != self._nonce)
        point = fields(suite[5])
        _require(point.keys() == {1, 2} and point[1] == 1)
        other = point[2]
        _require(type(other) is bytes and len(other) == 65 and other[0] == 4 and other != self._point)
        public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), other)
        self._peer_point = other
        self._shared = self._ephemeral.exchange(ec.ECDH(), public)
        self._ephemeral = None
        self._exchange_records = _Records(self._shared)
        info = nonce + self._nonce if server else self._nonce + nonce
        salt = _CERT_SALT if self._cached else _PAIR_SALT
        self._records = _Records(HKDF(hashes.SHA256(), 32, salt, info).derive(self._shared))

    def _credential(self):
        signature = self._account._key.sign(self._point + self._peer_point, _SIGNATURE)
        data = signature if self._cached else pb(
            (1, self._account._leaf.public_bytes(_DER)), (2, signature))
        return self._exchange_records.seal(data)

    def _verify_credential(self, raw):
        data = self._exchange_records.open(raw)
        if self._cached:
            signature = data
            peer = self._peer
        else:
            credential = fields(data)
            _require(credential.keys() == {1, 2})
            peer = self._account._verify_leaf(credential[1], self._peer_type, self._short, self._full)
            _require(self._peer is None or self._peer == peer)
            signature = credential[2]
        peer._leaf.public_key().verify(signature, self._peer_point + self._point, _SIGNATURE)
        self._peer = peer

    def _encode(self, kind, body):
        message = pb((1, kind), (kind + 1, body))
        return pb((1, self._family), (2, self._subkind), (self._tag, message))

    @_guard
    def client_notify(self) -> bytes:
        _require(self._next == 0 and self._valid())
        self._next = 2
        if self._cached:
            return self._encode(1, pb((1, self._suite()), (2, 4)))
        return self._encode(1, pb((1, self._suite()), (2, _FLAG), (3, _FLAG)))

    @_guard
    def handle(self, frame: bytes) -> bytes | None:
        kind = self._next
        _require(1 <= kind <= 4 and self._valid())
        outer = fields(frame)
        _require(outer.keys() == {1, 2, self._tag} and outer[1] == self._family
                 and outer[2] == self._subkind)
        message = fields(outer[self._tag])
        _require(message.keys() == {1, kind + 1} and message[1] == kind)
        body = fields(message[kind + 1])
        if kind == 1:
            if self._cached:
                _require(body.keys() == {1, 2} and body[2] == 4)
            else:
                _require(body.keys() == {1, 2, 3} and body[2] == body[3] == _FLAG)
            self._exchange(body[1], server=True)
            flag = 4 if self._cached else 3
            self._next = 3
            return self._encode(2, pb((1, self._suite()), (2, self._credential()),
                                      (flag, _FLAG), (flag + 1, _FLAG)))
        if kind == 2:
            flag = 4 if self._cached else 3
            _require(body.keys() == {1, 2, flag, flag + 1} and body[flag] == body[flag + 1] == _FLAG)
            self._exchange(body[1], server=False)
            self._verify_credential(body[2])
            self._next = 4
            return self._encode(3, pb((1, self._credential())))
        if kind == 3:
            _require(body.keys() in ({1}, {1, 2}))
            self._verify_credential(body[1])
            if 2 in body:
                self._private_data = self._records.open(body[2])
            proof = self._records.seal(self._shared + self._point)
            reply = self._encode(4, pb((1, proof)))
        else:
            _require(body.keys() == {1})
            proof = self._records.open(body[1])
            _require(secrets.compare_digest(proof, self._shared + self._peer_point))
            reply = None
        _require(self._valid())
        self._release_exchange()
        self._next = 5
        return reply
