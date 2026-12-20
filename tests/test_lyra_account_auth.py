# SPDX-License-Identifier: GPL-3.0-only
"""Offline account auth with ephemeral synthetic certificates and in-memory frames."""
import base64
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import secrets
import sys
import unittest
from unittest.mock import patch
import warnings

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / folder) for folder in
                ('Sources', 'scripts/research/lyra-lab', 'scripts/research/xiaomi-beta')]
import lyra_account_auth as auth
from lyra_channel import fields, pb

UID = '7304825026'
MAC_A = 'androp-beta-' + 'a' * 32
MAC_B = 'androp-beta-' + 'b' * 32
PHONE = 'synthetic-peer'
DER, PEM = serialization.Encoding.DER, serialization.Encoding.PEM
FLAG = pb((1, 1))
SIGN = ec.ECDSA(hashes.SHA256())


def key():
    return ec.generate_private_key(ec.SECP256R1())


def digest(text):
    return hashlib.sha256(text.encode('ascii')).digest()


def full(text):
    return digest(text).hex().upper()


def b64(raw):
    return base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')


def cn(device, uid=UID, kind=1, *, encoded=None):
    did = encoded if encoded is not None else b64(digest(device))
    return f'lyra.{b64(digest(did + uid))}.{did}.{kind}'


def subject(*names):
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', UserWarning)
        return x509.Name([x509.NameAttribute(x509.oid.NameOID.COMMON_NAME, name, _validate=False)
                          for name in names])


def issue(name, certified_key, signer, *, ca=False, issuer=None, start=-5, end=30, extensions=()):
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().issuer_name(issuer or subject('test issuer'))
            .subject_name(name).serial_number(x509.random_serial_number())
            .not_valid_before(now + timedelta(minutes=start)).not_valid_after(now + timedelta(minutes=end))
            .public_key(certified_key.public_key()))
    if ca is not None:
        cert = cert.add_extension(x509.BasicConstraints(ca, None), critical=True)
    for extension in extensions:
        critical = not isinstance(extension, (x509.AuthorityKeyIdentifier, x509.SubjectKeyIdentifier))
        cert = cert.add_extension(extension, critical=critical)
    return cert.sign(signer, hashes.SHA256())


def registration(device, private, issuer, signer, uid=UID, **options):
    leaf = issue(subject(cn(device, uid, 21)), private, signer, **options)
    return json.dumps(dict(
        version=1, userID=uid, deviceID=device, deviceType=21,
        privateKey=private.private_bytes(PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption()).decode('ascii'),
        issuer=issuer.public_bytes(PEM).decode('ascii'), certificate=leaf.public_bytes(PEM).decode('ascii'),
        expiresAt=int(min(issuer.not_valid_after_utc, leaf.not_valid_after_utc).timestamp())
    ), separators=(',', ':')).encode('ascii')


def envelope(kind, body):
    return pb((1, 2), (2, 4), (6, pb((1, kind), (kind + 1, body))))


def seal(cipher, data):
    nonce = secrets.token_bytes(12)
    return nonce + cipher.encrypt(nonce, data, None)


def flip(raw):
    return raw[:-1] + bytes([raw[-1] ^ 1])


class AccountAuthTests(unittest.TestCase):
    def setUp(self):
        self.ca = key()
        self.issuer = issue(subject('test issuer'), self.ca, self.ca, ca=True)
        self.a_key, self.b_key = key(), key()
        self.raw = registration(MAC_A, self.a_key, self.issuer, self.ca)
        self.a = auth.load_account(self.raw)
        self.b = auth.load_account(registration(MAC_B, self.b_key, self.issuer, self.ca))

    def reject(self, operation, *args, **kwargs):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output), self.assertRaises(auth.AuthError) as exc:
            operation(*args, **kwargs)
        self.assertEqual(len(output.getvalue()), 0)
        self.assertEqual(str(exc.exception), 'account_auth_failed')
        self.assertIsNone(exc.exception.__context__)
        self.assertIsNone(exc.exception.__cause__)

    def connect(self, a=None, b=None, *, pins=(None, None), cached=False):
        a, b = a or self.a, b or self.b
        left = a.client(21, b.short_id, expected_full=b.full_id, peer=pins[0], cached=cached)
        right = b.server(21, a.short_id, expected_full=a.full_id, peer=pins[1], cached=cached)
        first = left.client_notify()
        self.assertEqual(set(fields(first)), {1, 2, 7 if cached else 6})
        second = right.handle(first)
        third = left.handle(second)
        self.assertFalse(left.complete or right.complete)
        last = right.handle(third)
        self.assertTrue(right.complete)
        self.assertFalse(left.complete)
        self.assertIsNone(left.handle(last))
        self.assertTrue(left.complete)
        self.assertTrue(left.peer.full_id == b.full_id and right.peer.full_id == a.full_id)
        return left, right

    def test_host_record_revalidation_and_redaction(self):
        self.assertTrue(self.a.full_id == full(MAC_A) and self.a.short_id == full(MAC_A)[:8])
        self.assertTrue(self.a.account_id == full(UID) and self.a.device_type == 21)
        for bad in (b'', bytearray(self.raw), self.raw + b'\n', b'{"privateKey":"synthetic-secret"}',
                    self.raw.replace(b'"version":1', b'"version":1,"version":1'),
                    registration(MAC_A, self.a_key, self.issuer, key()),
                    registration(MAC_A, self.a_key, self.issuer, self.ca, end=-1),
                    registration(MAC_A, self.a_key, self.issuer, self.ca, start=1)):
            self.reject(auth.load_account, bad)
        for name, value in (('userID', '932'), ('deviceID', MAC_B), ('deviceType', 4), ('version', True),
                            ('privateKey', 'synthetic-secret'), ('expiresAt', 1)):
            self.reject(auth.load_account, json.dumps(dict(json.loads(self.raw), **{name: value})).encode())
        with patch.object(auth.xiaomi_link, '_validate', side_effect=ValueError('synthetic-secret')) as check:
            self.reject(auth.load_account, self.raw)
            check.assert_called_once()
        for value in (self.a, *self.connect()):
            self.assertFalse(any(x in repr(value) for x in (UID, MAC_A, 'PRIVATE KEY', self.a.full_id)))

    def test_frozen_account_gate_before_registration(self):
        with patch.object(sys, 'frozen', True, create=True), \
                patch.object(sys, '_androp_xiaomi_beta', True, create=True), \
                patch.object(sys, '_androp_xiaomi_account_beta', False, create=True), \
                patch.object(auth, 'bundle_id', return_value='com.takeruf.anDrop'):
            self.reject(auth.load_account, self.raw)
            with patch.object(sys, '_androp_xiaomi_account_beta', True):
                self.reject(auth.load_account, self.raw)
                with patch.object(auth, 'bundle_id', return_value='com.takeruf.anDrop.beta'):
                    self.assertTrue(auth.load_account(self.raw).full_id == self.a.full_id)

    def test_both_roles_pair_and_pinned_certificate(self):
        first, second = self.connect()
        for left, right in ((first, second),
                            self.connect(self.b, self.a, pins=(second.peer, first.peer)),
                            self.connect(pins=(first.peer, second.peer), cached=True)):
            self.assertIsNone(left.take_private_data())
            self.assertIsNone(right.take_private_data())
            self.assertEqual(right.decrypt(left.encrypt(b'file request')), b'file request')
            self.assertEqual(left.decrypt(right.encrypt(b'explicit response')), b'explicit response')
            self.assertFalse(hasattr(left, 'key'))
        self.assertTrue(first.peer == self.connect()[0].peer)
        self.assertFalse(self.a.full_id in repr(second.peer))

    def test_device_credential_exact_binding_and_signature(self):
        first, second = self.connect()
        raw = self.a.device_credential()
        self.assertIsNone(second.peer.verify_device_credential(raw))
        self.assertIsNone(first.peer.verify_device_credential(self.b.device_credential()))
        self.assertTrue(fields(raw)[1] != fields(self.a.device_credential())[1])
        self.reject(first.peer.verify_device_credential, raw)
        parts = fields(raw)
        for bad in (flip(raw), raw + raw, raw + pb((4, 1)), b'',
                    pb((1, bytes(31)), (2, parts[2]), (3, self.a_key.sign(bytes(31), SIGN))),
                    pb((1, parts[1]), (2, parts[2]), (3, self.b_key.sign(parts[1], SIGN)))):
            self.reject(second.peer.verify_device_credential, bad)

    def test_pinned_issuer_identifiers_must_match_when_present(self):
        ski = x509.SubjectKeyIdentifier(secrets.token_bytes(20))
        issuer = issue(subject('test issuer'), self.ca, self.ca, ca=True, extensions=(ski,))
        names = [x509.DirectoryName(issuer.issuer)]
        valid = x509.AuthorityKeyIdentifier(ski.digest, names, issuer.serial_number)
        local = registration(MAC_A, self.a_key, issuer, self.ca, extensions=(valid,))
        account = auth.load_account(local)
        for incorrect in (x509.AuthorityKeyIdentifier(flip(ski.digest), None, None),
                          x509.AuthorityKeyIdentifier(ski.digest, names, issuer.serial_number + 1),
                          x509.AuthorityKeyIdentifier(ski.digest, [x509.DirectoryName(subject('other'))],
                                                      issuer.serial_number)):
            raw = registration(MAC_B, self.b_key, issuer, self.ca, extensions=(incorrect,))
            self.reject(auth.load_account, raw)
        # Both have valid registrations, but one leaf names another CA serial.
        other = issue(subject('test issuer'), self.ca, self.ca, ca=True, extensions=(ski,))
        aki = x509.AuthorityKeyIdentifier(ski.digest, names, other.serial_number)
        b = auth.load_account(registration(MAC_B, self.b_key, other, self.ca, extensions=(aki,)))
        client, server = account.client(21, b.short_id), b.server(21, account.short_id)
        self.reject(client.handle, server.handle(client.client_notify()))

    def test_expired_peer_alone_invalidates_known_peer_and_active_session(self):
        b = auth.load_account(registration(MAC_B, self.b_key, self.issuer, self.ca, end=2))
        client, server = self.connect(b=b)
        known = client.peer
        later = datetime.now(timezone.utc) + timedelta(minutes=3)
        with patch.object(auth, 'datetime') as clock:
            clock.now.return_value = later
            self.assertFalse(client.complete or server.complete)
            self.reject(self.a.client, 21, b.short_id, peer=known, cached=True)
            self.assertTrue(self.a.device_credential())

    def test_require_known_identity_for_cached_mode_and_check_pin(self):
        left, right = self.connect()
        for params in ({'cached': True}, {'peer': right.peer}, {'peer': object()},
                       {'peer': left.peer, 'cached': 1}, {'expected_full': self.a.full_id},
                       {'expected_full': self.b.short_id}):
            self.reject(self.a.client, 21, self.b.short_id, **params)
        for kind, short in ((True, self.b.short_id), (0, self.b.short_id), (4, self.b.short_id),
                            (21, self.a.short_id), (21, ''), (21, '0000000z'), (21, b'12345678')):
            self.reject(self.a.server, kind, short)
        for private in (self.b_key, key()):
            changed = auth.load_account(registration(MAC_B, private, self.issuer, self.ca))
            client = self.a.client(21, changed.short_id, peer=left.peer)
            server = changed.server(21, self.a.short_id)
            self.reject(client.handle, server.handle(client.client_notify()))
        changed_local = auth.load_account(registration(MAC_A, self.a_key, self.issuer, self.ca))
        self.reject(changed_local.server, 21, self.b.short_id, peer=left.peer, cached=True)
        self.reject(self.a.server, 1, self.b.short_id, peer=left.peer, cached=True)
        self.reject(self.a.server(21, self.b.short_id, peer=left.peer, cached=True).handle,
                    self.b.client(21, self.a.short_id).client_notify())

    def test_account_issuer_key_and_physical_binding_in_both_roles(self):
        other = key()
        ca2 = issue(subject('test issuer'), other, other, ca=True)
        for record in (registration(MAC_B, self.b_key, self.issuer, self.ca, uid='932'),
                       registration(MAC_B, self.b_key, ca2, other),
                       registration(MAC_B, self.a_key, self.issuer, self.ca)):
            b = auth.load_account(record)
            client, server = self.a.client(21, b.short_id), b.server(21, self.a.short_id)
            self.reject(client.handle, server.handle(client.client_notify()))
        for kind, short, expected in ((1, self.b.short_id, None), (21, 'DEADBEEF', None),
                                      (21, self.b.short_id, self.b.short_id + '0' * 56)):
            client = self.a.client(kind, short, expected_full=expected)
            server = self.b.server(21, self.a.short_id)
            self.reject(client.handle, server.handle(client.client_notify()))
            server = self.a.server(kind, short, expected_full=expected)
            client = self.b.client(21, self.a.short_id)
            self.reject(server.handle, client.handle(server.handle(client.client_notify())))
            self.assertFalse(server.complete)

    def test_early_access_unexpected_frames_and_terminal_failure(self):
        for operation in (lambda s: s.peer, lambda s: s.encrypt(b'x'), lambda s: s.decrypt(b'x'),
                          lambda s: s.take_private_data(), lambda s: s.handle(b'')):
            session = self.a.client(21, self.b.short_id)
            self.reject(operation, session)
            self.reject(session.client_notify)
        client = self.a.client(21, self.b.short_id)
        first = client.client_notify()
        self.reject(client.client_notify)
        body = fields(fields(fields(first)[6])[2])
        for bad in (first + first, first + pb((7, b'')), pb((1, 5), (2, 6), (8, b'')),
                    pb((1, 2), (2, 1), (6, b'')), envelope(1, pb((1, body[1]))),
                    envelope(1, pb((1, body[1]), (2, FLAG), (3, pb((1, 0))))),
                    envelope(3, pb((1, b'bad'))), bytes(65536), b'\x08\x82\x00', b''):
            server = self.b.server(21, self.a.short_id)
            self.reject(server.handle, bad)
            self.reject(server.handle, first)
            self.assertFalse(server.complete)
        server = self.b.server(21, self.a.short_id)
        server.handle(first)
        self.reject(server.handle, first)

    def test_invalid_suite_and_reflection(self):
        def notify(suite):
            return envelope(1, pb((1, pb(*suite.items())), (2, FLAG), (3, FLAG)))
        client = self.a.client(21, self.b.short_id)
        suite = fields(fields(fields(fields(client.client_notify())[6])[2])[1])
        for tag, value in ((1, 2), (2, bytes(31)), (3, 32), (4, 2), (5, b''),
                           (5, pb((1, 1), (2, b'\x04' + bytes(64)))), (6, b'extra')):
            self.reject(self.b.server(21, self.a.short_id).handle, notify({**suite, tag: value}))
        for tag in (2, 5):
            server = self.b.server(21, self.a.short_id)
            other = fields(server._suite())
            self.reject(server.handle, notify({**suite, tag: other[tag]}))

    def test_proof_integrity_and_record_replay(self):
        client = self.a.client(21, self.b.short_id)
        server = self.b.server(21, self.a.short_id)
        last = server.handle(client.handle(server.handle(client.client_notify())))
        self.reject(client.handle, flip(last))
        self.reject(client.handle, last)
        self.reject(client.encrypt, b'denied')
        for change in (lambda raw: raw, flip):
            left, right = self.connect()
            record = left.encrypt(b'protected')
            if change is not flip:
                self.assertEqual(right.decrypt(record), b'protected')
            self.reject(right.decrypt, change(record))
            self.assertFalse(right.complete)
            self.reject(right.encrypt, b'denied')
        left, right = self.connect()
        self.reject(left.decrypt, left.encrypt(b'own'))
        right.close()
        self.assertFalse(right.complete)
        self.reject(right.decrypt, b'x')

    def test_recheck_expiry_during_exchange_and_after_completion(self):
        left, right = self.connect()
        peer = left.peer
        credential = self.b.device_credential()
        pending = self.a.client(21, self.b.short_id)
        reply = self.b.server(21, self.a.short_id).handle(pending.client_notify())
        later = datetime.now(timezone.utc) + timedelta(hours=1)
        with patch.object(auth, 'datetime') as clock:
            clock.now.return_value = later
            self.reject(pending.handle, reply)
            self.assertFalse(left.complete or right.complete)
            self.reject(left.encrypt, b'late')
            self.reject(self.a.server, 21, self.b.short_id, peer=peer, cached=True)
            self.reject(self.b.device_credential)
            self.reject(peer.verify_device_credential, credential)
        self.assertFalse(left.complete or right.complete)

    def test_independent_account_pair_frames_and_private_data(self):
        """Construct auth.proto client messages directly against the server API."""
        signer, ephemeral = key(), key()
        leaf = issue(subject(cn(PHONE)), signer, self.ca)
        point = ephemeral.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        nonce = secrets.token_bytes(32)
        client_suite = pb((1, 1), (2, nonce), (3, 16), (4, 8), (5, pb((1, 1), (2, point))))
        server = self.a.server(1, full(PHONE)[:8], expected_full=full(PHONE))
        response = fields(server.handle(envelope(1, pb((1, client_suite), (2, FLAG), (3, FLAG)))))
        self.assertEqual((response[1], response[2]), (2, 4))
        message = fields(response[6])
        self.assertEqual(message[1], 2)
        reply = fields(message[3])
        self.assertEqual((reply[3], reply[4]), (FLAG, FLAG))
        suite = fields(reply[1])
        self.assertEqual((suite[1], suite[3], suite[4]), (1, 16, 8))
        server_point = fields(suite[5])[2]
        shared = ephemeral.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(
            ec.SECP256R1(), server_point))
        exchange = AESGCM(shared)
        cred = fields(exchange.decrypt(reply[2][:12], reply[2][12:], None))
        self.assertTrue(cred[1] == x509.load_pem_x509_certificate(
            json.loads(self.raw)['certificate'].encode()).public_bytes(DER))
        self.a_key.public_key().verify(cred[2], server_point + point, SIGN)
        salt = bytes.fromhex('329bfc53393655d75ab08398ca9191effaa337f2e0beb573b1f9a3d015576480')
        records = AESGCM(HKDF(hashes.SHA256(), 32, salt, nonce + suite[2]).derive(shared))
        local = pb((1, leaf.public_bytes(DER)), (2, signer.sign(point + server_point, SIGN)))
        finish = envelope(3, pb((1, seal(exchange, local)), (2, seal(records, b'private data'))))
        final = fields(fields(server.handle(finish))[6])
        self.assertEqual(final[1], 4)
        proof = fields(final[5])[1]
        self.assertTrue(records.decrypt(proof[:12], proof[12:], None) == shared + server_point)
        self.assertTrue(server.complete and server.peer.full_id == full(PHONE))
        self.assertEqual(server.peer.device_type, 1)
        self.assertTrue(server.take_private_data() == b'private data')
        self.assertIsNone(server.take_private_data())
        self.assertEqual(server.decrypt(seal(records, b'client')), b'client')
        out = server.encrypt(b'server')
        self.assertEqual(records.decrypt(out[:12], out[12:], None), b'server')

    def test_reject_invalid_peer_certificates_and_signatures(self):
        """Independently issue synthetic signed credentials, including invalid profiles."""
        signer = key()
        did = b64(digest(PHONE))
        alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'
        noncanonical = did[:-1] + alphabet[alphabet.index(did[-1]) + 1]
        normal = subject(cn(PHONE))
        usage = x509.KeyUsage(False, False, False, False, False, False, False, False, False)
        bad = [
            issue(subject(cn(PHONE, encoded=noncanonical)), signer, self.ca),
            issue(subject(cn(PHONE, encoded=b64(digest(PHONE)[:4]))), signer, self.ca),
            issue(subject(cn(PHONE) + '.1'), signer, self.ca),
            issue(subject(cn(PHONE) + '.00'), signer, self.ca),
            issue(subject(cn(PHONE) + '.4294967296'), signer, self.ca),
            issue(subject(cn(PHONE) + '.0.extra'), signer, self.ca),
            issue(subject(cn(PHONE, kind='01')), signer, self.ca),
            issue(subject(cn(PHONE), cn(PHONE)), signer, self.ca),
            issue(subject(cn(PHONE, '197')), signer, self.ca),
            issue(normal, signer, self.ca, ca=True),
            issue(normal, signer, self.ca, extensions=(usage,)),
            issue(normal, signer, self.ca, extensions=(x509.UnrecognizedExtension(
                x509.ObjectIdentifier('1.2.3.4'), b'unsupported'),)),
            issue(normal, signer, self.ca, extensions=(x509.ExtendedKeyUsage(
                [x509.oid.ExtendedKeyUsageOID.CODE_SIGNING]),)),
            issue(normal, signer, self.ca, issuer=subject('different issuer')),
            issue(normal, signer, key()),
            issue(normal, signer, self.ca, end=-1),
            issue(normal, signer, self.ca, start=1),
            issue(normal, self.ca, self.ca),
            issue(normal, self.a_key, self.ca),
            issue(normal, ec.generate_private_key(ec.SECP384R1()), self.ca),
        ]
        der = issue(normal, signer, self.ca).public_bytes(DER)
        cases = [('certificate', leaf.public_bytes(DER)) for leaf in bad]
        cases.extend(('encoding', data) for data in (der + b'\0', der + der, b'x', b'', bytes(16385)))
        cases.extend((problem, der) for problem in ('signer', 'order', 'proof'))

        # A correctly encrypted response still requires the expected device's
        # signature over the ordered fresh points, and a separate final proof.
        for invalid, certificate in cases:
            client = self.a.client(1, full(PHONE)[:8])
            hello = fields(fields(fields(client.client_notify())[6])[2])
            suite = fields(hello[1])
            client_point = fields(suite[5])[2]
            ephemeral = key()
            point = ephemeral.public_key().public_bytes(
                serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
            shared = ephemeral.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(
                ec.SECP256R1(), client_point))
            nonce = secrets.token_bytes(32)
            reply = pb((1, 1), (2, nonce), (3, 16), (4, 8), (5, pb((1, 1), (2, point))))
            signed = client_point + point if invalid == 'order' else point + client_point
            signature = (key() if invalid == 'signer' else signer).sign(signed, SIGN)
            raw = seal(AESGCM(shared), pb((1, certificate), (2, signature)))
            frame = envelope(2, pb((1, reply), (2, raw), (3, FLAG), (4, FLAG)))
            if invalid == 'proof':
                client.handle(frame)
                salt = bytes.fromhex('329bfc53393655d75ab08398ca9191effaa337f2e0beb573b1f9a3d015576480')
                records = AESGCM(HKDF(hashes.SHA256(), 32, salt, suite[2] + nonce).derive(shared))
                frame = envelope(4, pb((1, seal(records, shared + client_point))))
            self.reject(client.handle, frame)
            self.assertFalse(client.complete)
            self.reject(lambda: client.peer)


if __name__ == '__main__':
    unittest.main()
