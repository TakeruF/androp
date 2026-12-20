# SPDX-License-Identifier: GPL-3.0-only
"""Lyra normal (everyone) mode, LAN control.

Protocol reference: TabletConnect contributors, 2026, ee07bd5
(LyraAuth and LyraProtocol). An ephemeral shared key does not establish
device identity, authorize a file transfer or imply account membership.
"""
import secrets
import time

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from lyra_control import ProtocolError, envelope, fields, message

PHONE = b'com.miui.mishare.connectivity:miLyraShareTransfer'
EVERYONE = 48
LOCAL = 0x170002
SALT = bytes.fromhex('5ed5a3f836f6b54f7b1efad02714d5177b8a1f0f19e369cc0be8d98ba6297317')


def require(ok, code):
    if not ok:
        raise ProtocolError(code)


def sync(medium):
    require(medium in (128, 256), 'medium')
    device = message((2, secrets.token_hex(4).upper().encode()), (5, 21), (6, b'anDrop Mac'))
    info = message((1, time.time_ns() // 1000000), (2, device), (3, medium), (5, 128))
    return envelope(9, message((1, LOCAL - 1), (2, 1), (3, info)))


class Agreement:
    def __init__(self):
        self.private = ec.generate_private_key(ec.SECP256R1())
        self.nonce = secrets.token_bytes(32)

    def offer(self, *, responder=False):
        public = self.private.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        suite = message((1, 1), (2, self.nonce), (3, 32), (4, 2),
                        (5, message((1, 1), (2, public))))
        proposal = message((1, 2 if responder else 1), (3 if responder else 2, message((1, suite))))
        return message((1, 5), (2, 6), (8, proposal))

    def finish(self, data, *, responder=False):
        response = fields(data)
        require(response.get(1) == 5 and response.get(2) == 6, 'agreement_response')
        phase = fields(response.get(8))
        require(phase.get(1) == (1 if responder else 2), 'agreement_phase')
        suite = fields(fields(phase.get(2 if responder else 3)).get(1))
        require((suite.get(1), suite.get(3), suite.get(4)) == (1, 32, 2), 'unsupported_suite')
        nonce = suite.get(2)
        require(isinstance(nonce, bytes) and len(nonce) == 32, 'invalid_nonce')
        key = fields(suite.get(5))
        raw = key.get(2)
        require(key.get(1) == 1 and isinstance(raw, bytes) and len(raw) == 65 and raw[0] == 4,
                'invalid_public_key')
        peer = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
        secret = self.private.exchange(ec.ECDH(), peer)
        context = nonce + self.nonce if responder else self.nonce + nonce
        return AESGCM(HKDF(hashes.SHA256(), 32, SALT, context).derive(secret))


class Session:
    def __init__(self, control):
        self.control = control
        self.remote = None
        self.cipher = None

    def logical(self, kind, tag, payload):
        body = message((1, kind), (tag, payload))
        header = [(1, 1)]
        if self.remote is not None:
            header.append((2, self.remote))
        header.append((3, LOCAL))
        if self.cipher:
            iv = secrets.token_bytes(12)
            body = iv + self.cipher.encrypt(iv, body, None)
            header.append((4, 1))
        return envelope(17, message(*header, (5, body)))

    async def request(self, kind, tag, payload, expected):
        packet = self.logical(kind, tag, payload)
        family, outer = await self.control.exchange(packet)
        require(family == 17, 'expected_logical')
        peer = outer.get(1)
        require(isinstance(peer, int) and 0 < peer <= 0xffffffff, 'remote_id')
        require(self.remote is None or self.remote == peer, 'remote_changed')
        self.remote = peer
        data = outer.get(5)
        require(isinstance(data, bytes), 'missing_payload')
        require(outer.get(4, 0) == int(self.cipher is not None), 'protection_mismatch')
        if self.cipher:
            require(len(data) >= 28, 'short_ciphertext')
            data = self.cipher.decrypt(data[:12], data[12:], None)
        result = fields(data)
        require(result.get(1) != 4, 'remote_closed')
        require(result.get(1) == expected, 'unexpected_reply')
        return result

    async def negotiate(self, medium, stage):
        require(self.remote is None and self.cipher is None, 'already_started')
        stage('sync')
        family, physical = await self.control.exchange(sync(medium))
        require(family == 9 and physical.get(2) == 2, 'sync_reply')
        stage('negotiate')
        query = message((1, 10000), (2, EVERYONE), (4, PHONE), (5, b''))
        result = await self.request(5, 6, query, 5)
        negotiation = fields(result.get(6))
        require(negotiation.get(2) == EVERYONE, 'trust_mode')
        stage('key_agreement')
        agreement = Agreement()
        auth = message((1, 1), (2, agreement.offer()))
        result = await self.request(6, 7, auth, 6)
        self.cipher = agreement.finish(fields(result.get(7)).get(2))
        stage('key_derived')

    async def open_service(self, app_id, build_digest, stage):
        """Request the phone service with this build's own identity, no account."""
        require(self.cipher is not None, 'missing_key')
        require(app_id and len(build_digest) == 32, 'build_identity')
        stage('encrypted_service')
        profile = bytes.fromhex('0100ffff0000001500030000000000040000ff00000600010000000101')
        identity = message((1, 2), (2, app_id.encode('ascii')),
                           (3, build_digest.hex(':').upper().encode()), (5, profile))
        request = message((1, 1), (2, PHONE), (3, identity), (4, EVERYONE),
                          (5, 10000), (6, 128))
        reply = await self.request(1, 2, request, 2)
        require(fields(reply.get(3)).get(1, 0) == 0, 'service_rejected')
        stage('service_accepted')
