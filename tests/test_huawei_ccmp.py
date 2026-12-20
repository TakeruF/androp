# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic control-only HwNearby 11.1 sessions. No platform code or I/O."""
from hashlib import sha256
import hmac
from pathlib import Path
import secrets
import sys
import unittest
from unittest.mock import patch

from cryptography.hazmat.decrepit.ciphers.modes import CFB
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from honor_ble import Frame, _checksum, decode_fields, decode_number, encode_field, encode_number
from huawei_ccmp import CcmpError, CcmpSession, device_hash


class FixtureCipher:
    """Independent test-only transport. The random key never leaves the test."""

    def __init__(self):
        self.key = secrets.token_bytes(32)

    def cipher(self, salt):
        iv = hmac.digest(self.key, salt, 'sha256')[:16]
        return Cipher(algorithms.AES(self.key), CFB(iv))

    def encrypt(self, salt, data):
        enc = self.cipher(salt).encryptor()
        return enc.update(data) + enc.finalize()

    def decrypt(self, salt, data):
        dec = self.cipher(salt).decryptor()
        return dec.update(data) + dec.finalize()


def public(key):
    return key.public_key().public_bytes(serialization.Encoding.DER,
                                         serialization.PublicFormat.SubjectPublicKeyInfo)


def checksum(body):
    return body + _checksum(body)


HELLO = bytes.fromhex('7f80808094 818104 838c303031313232333334343535 858102 ce3e')
PREFIX = bytes.fromhex('7f8081 8a8188')
OAEP = padding.OAEP(mgf=padding.MGF1(hashes.SHA1()), algorithm=hashes.SHA256(), label=None)


class CcmpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a, cls.b = (rsa.generate_private_key(65537, 2048) for _ in range(2))

    def setUp(self):
        self.cipher = FixtureCipher()

    def session(self, initiator, **overrides):
        der = public(self.b if initiator else self.a)
        args = dict(initiator=initiator, local_id=b'001122334455' if initiator else b'AABBCCDDEEFF',
                    private_key=self.a if initiator else self.b,
                    expected_peer_key_sha256=sha256(der).digest(),
                    expected_peer_device_hash=hmac.new(der[:16], der, sha256).digest()[:20],
                    control_cipher=self.cipher)
        return CcmpSession(**(args | overrides))

    def frame(self, data, *, salt=None):
        salt = salt or secrets.token_bytes(8)
        return checksum(PREFIX + salt + encode_number(len(data)) + self.cipher.encrypt(salt, data))

    def fields(self, packet):
        self.assertEqual(packet[:6], PREFIX)
        self.assertEqual(packet[-2:], _checksum(packet[:-2]))
        size, pos = decode_number(packet, 14)
        self.assertEqual(len(packet) - pos - 2, size)
        return decode_fields(self.cipher.decrypt(packet[6:14], packet[pos:-2]))

    def reject(self, side, packet, code):
        with self.assertRaisesRegex(CcmpError, '^' + code + '$'):
            side.receive(packet)
        self.assertTrue(side.failed)
        self.assertFalse(side.established)
        self.assertFalse(side.response_sent)
        with self.assertRaises(CcmpError):
            side.receive(HELLO)

    def through_versions(self, **overrides):
        a, b = self.session(True, **overrides), self.session(False)
        hello = a.start()
        self.assertEqual(hello, HELLO)
        reply = b.receive(hello)
        self.assertEqual(self.fields(reply), ((2, b'\x04'), (4, b'AABBCCDDEEFF'), (6, b'\x02')))
        versions = a.receive(reply)
        self.assertEqual(self.fields(versions), ((11, bytes((1, 2, 3, 4))),))
        selected = b.receive(versions)
        self.assertEqual(self.fields(selected), ((12, bytes((1, 2, 3, 4))),))
        key = a.receive(selected)
        self.assertEqual(self.fields(key), ((9, public(self.a)),))
        return a, b, key

    def through_challenge(self):
        a, b, key = self.through_versions()
        peer = b.receive(key)
        self.assertEqual(self.fields(peer), ((10, public(self.b)),))
        challenge = a.receive(peer)
        ((tag, body),) = self.fields(challenge)
        self.assertEqual(tag, 13)
        nonce = self.b.decrypt(body, OAEP)
        self.assertEqual(len(nonce), 16)
        self.assertFalse(a.established or b.established or b.response_sent)
        return a, b, challenge, nonce

    def test_control_only(self):
        a, b, challenge, nonce = self.through_challenge()
        reply = b.receive(challenge)
        ((tag, body),) = self.fields(reply)
        self.assertEqual(tag, 14)
        plain = self.a.decrypt(body, OAEP)
        self.assertEqual(len(plain), 48)
        self.assertEqual(plain[32:], nonce)
        self.assertTrue(b.response_sent)
        self.assertFalse(b.established)
        self.assertIsNone(a.receive(reply))
        self.assertTrue(a.established)
        self.assertFalse(a.response_sent)
        self.reject(a, reply, 'sequence')
        self.reject(b, challenge, 'sequence')

    def test_no_default_provider_or_plaintext_fallback(self):
        a = self.session(True, control_cipher=None)
        self.assertEqual(a.start(), HELLO)
        self.reject(a, self.session(False).receive(HELLO), 'mode1_unavailable')
        self.reject(self.session(False, control_cipher=None), HELLO, 'mode1_unavailable')
        for msg in (HELLO, Frame(0, encode_field(2, b'\x04')).encode()):
            a = self.session(True)
            a.start()
            self.reject(a, msg, 'mode1_frame')
        with patch.object(self.cipher, 'encrypt', side_effect=RuntimeError('private-data')):
            self.reject(self.session(False), HELLO, 'mode1_provider')
        with patch.object(self.cipher, 'encrypt', side_effect=lambda salt, data: data):
            self.reject(self.session(False), HELLO, 'mode1_provider')

    def test_opening_boundaries(self):
        for packet in (b'', HELLO[:-1], HELLO + HELLO, HELLO + bytes(1), HELLO[:-1] + b'X',
                       bytes(513), checksum(b'\x7f\x81' + HELLO[2:-2]),
                       checksum(HELLO[:-3] + b'\0'),
                       checksum(HELLO[:-3].replace(b'001122', b'xxxxxx') + b'\x02')):
            side = self.session(False)
            with self.assertRaises(CcmpError):
                side.receive(packet)
            self.assertTrue(side.failed)
        a = self.session(True)
        self.reject(a, HELLO, 'sequence')
        b = self.session(False)
        with self.assertRaisesRegex(CcmpError, 'sequence'):
            b.start()
        self.assertTrue(b.failed)

    def test_invalid_required_inputs(self):
        der = public(self.a)
        self.assertEqual(device_hash(der), hmac.new(der[:16], der, sha256).digest()[:20])
        for bad in (dict(private_key=None), dict(expected_peer_key_sha256=None),
                    dict(expected_peer_device_hash=b''), dict(local_id=b'1234567890ab'),
                    dict(expected_peer_key_sha256=sha256(der).digest())):
            with self.assertRaises(CcmpError):
                self.session(True, **bad)

    def test_no_key_or_hash_substitution(self):
        for bad in (dict(expected_peer_key_sha256=bytes(32)), dict(expected_peer_device_hash=bytes(20))):
            a, b, key = self.through_versions(**bad)
            self.reject(a, b.receive(key), 'peer_key_mismatch')
            a = self.session(True)
            b = self.session(False, **bad)
            key = a.receive(b.receive(a.receive(b.receive(a.start()))))
            self.reject(b, key, 'peer_key_mismatch')
        a, b, key = self.through_versions()
        self.reject(b, self.frame(encode_field(9, public(self.b))), 'peer_key_mismatch')
        self.reject(a, self.frame(encode_field(10, public(self.a))), 'peer_key_mismatch')

    def test_reject_downgrade_reordering_duplicate_and_replay(self):
        for data, code in ((encode_field(11, bytes((1, 2, 3))), 'version_profile'),
                           (encode_field(11, bytes((1, 2, 3, 4, 6))), 'version_profile'),
                           (encode_field(9, public(self.a)), 'sequence'),
                           (encode_field(11, bytes((1, 2, 3, 4))) * 2, 'sequence')):
            b = self.session(False)
            b.receive(HELLO)
            self.reject(b, self.frame(data), code)
        a = self.session(True)
        b = self.session(False)
        packet = a.receive(b.receive(a.start()))
        b.receive(packet)
        self.reject(b, packet, 'repeated_salt')

    def test_reject_mode1_frame_corruption_before_provider(self):
        reply = self.session(False).receive(HELLO)
        for packet in (reply[:-1] + bytes((reply[-1] ^ 1,)), checksum(reply[:-3]),
                       checksum(reply[:-2] + b'x'), checksum(reply[:2] + b'\x82' + reply[3:-2]),
                       checksum(reply[:4] + b'\x82' + reply[5:-2])):
            a = self.session(True)
            a.start()
            with patch.object(self.cipher, 'decrypt') as decrypt:
                with self.assertRaises(CcmpError):
                    a.receive(packet)
                decrypt.assert_not_called()
                self.assertTrue(a.failed)

    def test_nonce_confirmation_is_mandatory(self):
        for size in (47, 48, 49):
            a, b, _, nonce = self.through_challenge()
            changed = nonce[:-1] + bytes((nonce[-1] ^ 1,))
            body = bytes(size - 16) + (changed if size == 48 else nonce)
            packet = self.frame(encode_field(14, self.a.public_key().encrypt(body, OAEP)))
            self.reject(a, packet, 'confirmation')
            wrong = self.b.public_key().encrypt(nonce[:-1], OAEP)
            self.reject(b, self.frame(encode_field(13, wrong)), 'challenge')
        a, b, _, _ = self.through_challenge()
        self.reject(a, self.frame(encode_field(14, bytes(255))), 'challenge_frame')
        self.reject(b, self.frame(encode_field(13, bytes(256))), 'invalid_packet')

    def test_deadline_never_extended(self):
        with patch('huawei_ccmp.monotonic', return_value=0) as clock:
            a, b = self.session(True), self.session(False)
            clock.return_value = 4.9
            reply = b.receive(a.start())
            clock.return_value = 5
            self.reject(a, reply, 'timeout')
