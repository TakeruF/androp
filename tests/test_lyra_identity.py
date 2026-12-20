# SPDX-License-Identifier: GPL-3.0-only
"""Generated keys, synthetic answers, no network or existing user credentials."""
import asyncio
import base64
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import hashlib
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs
import warnings

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts/research/lyra-lab'))
import identity as lab

IMAGE = b'\x89PNG\r\n\x1a\nsynthetic'
MARKER = 'secret-fixture'
CALLBACK = lab.IDM + '/sts'
QR = lab.ACCOUNT + '/qr'
POLL = lab.ACCOUNT + '/longPolling/poll'
SECRET = b'synthetic-session-data'


def b64(data):
    return base64.b64encode(data).decode()


class Response:
    def __init__(self, payload=b'', status=200):
        self.raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.status = status
        self.content = self
        self.cookies = SimpleCookie()
        self.headers = {}

    async def iter_chunked(self, n):
        for i in range(0, len(self.raw), n):
            yield self.raw[i:i+n]


class MockService:
    """Independent in-memory signer checks the form and the PKCS#10 request."""

    def __init__(self, test):
        self.test = test
        self.requests = []
        self.initial = dict(sid='miconnect', callback=CALLBACK, qs='opaque', serviceParam='data', _sign='test')
        self.challenge = dict(code=0, timeout=120, qr=QR, lp=POLL)
        self.approved = dict(code=0, userId=123, cUserId='synthetic', ssecurity=b64(SECRET),
                             location=CALLBACK + '?opaque=' + MARKER)
        self.invalid = None
        self.image = IMAGE
        self.redirect = None
        self.issuer = ec.generate_private_key(ec.SECP256R1())
        self.name = x509.Name([x509.NameAttribute(x509.oid.NameOID.COMMON_NAME, 'synthetic')])

    @asynccontextmanager
    async def client(self, **options):
        self.test.assertFalse(options['trust_env'])
        self.test.assertTrue(options['headers']['User-Agent'].startswith('anDrop'))
        yield self

    @asynccontextmanager
    async def get(self, url, **options):
        self.check_request(url, options)
        result = Response(status=302)
        if self.redirect and str(url) == self.approved['location']:
            result.headers['Location'] = self.redirect
            result.cookies['serviceToken'] = 'generic'
            yield result
            return
        self.test.assertEqual(str(url), lab.IDM + '/finish' if self.redirect else self.approved['location'])
        if self.invalid != 'no_cookie':
            result.cookies['serviceToken'] = 'generic'
            result.cookies['miconnect_serviceToken'] = MARKER
        yield result

    def check_request(self, url, options):
        self.test.assertIs(options['ssl'], True)
        self.test.assertIs(options['allow_redirects'], False)
        self.requests.append(str(url))

    @asynccontextmanager
    async def request(self, method, url, **options):
        self.check_request(url, options)
        url = str(url)
        if method == 'POST':
            yield self.issue(url, options)
        elif url == lab.ACCOUNT + '/pass/serviceLogin':
            yield Response(b'&&&START&&&' + json.dumps(self.initial).encode())
        elif url == lab.ACCOUNT + '/longPolling/loginUrl':
            yield Response(self.challenge)
        elif url == QR:
            yield Response(self.image)
        elif url == POLL:
            if self.invalid == 'http':
                raise OSError('private ' + MARKER)
            yield Response(self.approved)
        else:
            self.test.fail('Unrecognized destination')

    def issue(self, url, options):
        self.test.assertEqual(options['headers']['Cookie'],
                              'serviceToken=' + MARKER + '; cUserId=' + (self.approved.get('cUserId') or ''))
        form = {k: v[0] for k, v in parse_qs(options['data'], strict_parsing=True).items()}
        key = hashlib.sha256(SECRET + base64.b64decode(form['_nonce'])).digest()
        path = url.removeprefix(lab.IDM + '/app')
        signature = f"POST&{path}&data={form['data']}&rc4_hash__={form['rc4_hash__']}&{b64(key)}"
        self.test.assertEqual(b64(hashlib.sha256(signature.encode()).digest()), form['signature'])
        encrypted = base64.b64decode(form['data'])
        body = AESGCM(key).decrypt(encrypted[:12], encrypted[12:], None)
        subject, public, signer = self.name, self.issuer.public_key(), self.issuer
        if path == lab.SERVICE + '/lv2Cert':
            self.test.assertEqual(body, b'{}')
        else:
            self.test.assertEqual(path, lab.SERVICE + '/lyra/getCert')
            details = json.loads(body)
            csr = x509.load_pem_x509_csr(details['csr'].encode())
            self.test.assertTrue(csr.is_signature_valid)
            with warnings.catch_warnings():
                warnings.simplefilter('ignore', UserWarning)
                subject = csr.subject
            public = csr.public_key()
            cn = subject.get_attributes_for_oid(x509.oid.NameOID.COMMON_NAME)[0].value
            user = base64.urlsafe_b64encode(hashlib.sha256((details['did'] + '123').encode()).digest())
            self.test.assertEqual(cn, f"lyra.{user.decode().rstrip('=')}.{details['did']}.{details['deviceType']}")
            self.test.assertEqual(len(cn), 94 if details['deviceType'] == 4 else 95)
            self.did = details['did']
            if self.invalid == 'signature':
                signer = ec.generate_private_key(ec.SECP256R1())
            if self.invalid == 'key':
                public = self.issuer.public_key()
            if self.invalid == 'subject':
                subject = self.name
        now = datetime.now(timezone.utc)
        expiry = now - timedelta(minutes=1) if self.invalid == 'expired' else now + timedelta(hours=1)
        cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(self.name)
                .public_key(public).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(hours=1)).not_valid_after(expiry)
                .sign(signer, hashes.SHA256()))
        response = Response(dict(code=0, result=dict(cert=cert.public_bytes(serialization.Encoding.PEM).decode())))
        if path.endswith('lv2Cert'):
            return response
        iv = os.urandom(12)
        data = iv + AESGCM(key).encrypt(iv, response.raw, None)
        if self.invalid == 'corrupt':
            data = data[:-1] + bytes([data[-1] ^ 1])
        return Response(base64.b64encode(data))


class LyraIdentityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.server = MockService(self)
        self.client = self.enterContext(patch.object(lab.aiohttp, 'ClientSession', side_effect=self.server.client))
        self.show = AsyncMock(return_value=True)

    def session(self, **options):
        return lab.temporary_identity(self.directory, self.show, authorized=True, **options)

    def assert_clean(self):
        self.assertEqual(list(self.directory.iterdir()), [])

    async def rejected(self):
        with self.assertRaises(lab.IdentityError) as err:
            async with self.session():
                self.fail('Should not expose an identity')
        self.assertNotIn(MARKER, str(err.exception))
        self.assertIsNone(err.exception.__context__)
        self.assert_clean()

    async def test_explicit_consent_only_and_private_storage(self):
        with self.assertRaises(lab.IdentityError):
            async with lab.temporary_identity(self.directory, self.show):
                self.fail()
        self.directory.chmod(0o755)
        await self.rejected()
        self.directory.chmod(0o700)
        with tempfile.TemporaryDirectory() as folder:
            link = Path(folder) / 'link'
            link.symlink_to(self.directory)
            with self.assertRaises(lab.IdentityError):
                async with lab.temporary_identity(link, self.show, authorized=True):
                    self.fail()
        self.client.assert_not_called()

    async def test_temporary_private_compatible_identity(self):
        for kind in (21, 4):
            async with self.session(device_type=kind) as root:
                path = root / 'nekodrop' / 'xiaomi-account'
                self.assertEqual(root.parent, self.directory)
                self.assertEqual({f.name for f in path.iterdir()}, {'credentials.json', 'device.json',
                                 'cert2.pem', 'cert3.pem', 'device-key.pem'})
                for folder in (root, path.parent, path):
                    self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
                for file in path.iterdir():
                    self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
                auth = json.loads((path / 'credentials.json').read_bytes())
                self.assertEqual(auth, {'Sid': 'miconnect', 'UserId': '123'})
                for file in path.iterdir():
                    self.assertNotIn(MARKER.encode(), file.read_bytes())
                    self.assertNotIn(b64(SECRET).encode(), file.read_bytes())
                device = json.loads((path / 'device.json').read_bytes())
                self.assertEqual(device['DeviceType'], kind)
                self.assertTrue(device['DeviceId'].startswith('androp-lab-'))
                digest = hashlib.sha256(device['DeviceId'].encode()).digest()
                self.assertEqual(self.server.did, base64.urlsafe_b64encode(digest).decode().rstrip('='))
            self.assert_clean()
        self.show.assert_awaited_with(IMAGE, 120)

    async def test_reject_foreign_redirects_at_each_stage(self):
        for obj, field in ((self.server.initial, 'callback'), (self.server.challenge, 'qr'),
                           (self.server.challenge, 'lp'), (self.server.approved, 'location')):
            for bad in ('http://account.xiaomi.com/qr', 'https://account.xiaomi.com.example.invalid/qr',
                        'https://idm.api.io.mi.com@invalid.invalid/sts', 'https://idm.api.io.mi.com/other'):
                with self.subTest(field=field), patch.dict(obj, {field: bad}):
                    await self.rejected()
                    self.assertNotIn(bad, self.server.requests)

    async def test_empty_optional_fields_and_local_image_formats(self):
        self.server.initial.update(qs='', serviceParam='')
        self.server.approved.pop('cUserId')
        for prefix in (b'\xff\xd8\xff', b'GIF89a'):
            self.server.image = prefix + b'synthetic'
            async with self.session():
                self.show.assert_awaited_with(self.server.image, 120)
            self.assert_clean()
        self.server.image = b'<html>not an image</html>'
        self.show.reset_mock()
        await self.rejected()
        self.show.assert_not_awaited()

    async def test_only_idm_redirects_and_service_specific_cookie_preferred(self):
        for redirect in ('/finish', lab.IDM + '/finish'):
            self.server.redirect = redirect
            async with self.session():
                self.assertIn(lab.IDM + '/finish', self.server.requests)
        for bad in ('//example.invalid/finish', 'http://idm.api.io.mi.com/finish',
                    'https://example.invalid/finish', lab.ACCOUNT + '/finish'):
            self.server.redirect = bad
            await self.rejected()
            self.assertNotIn(bad, self.server.requests)
        self.server.redirect = self.server.approved['location']
        self.server.requests.clear()
        await self.rejected()
        self.assertEqual(self.server.requests.count(self.server.redirect), 3)

    async def test_decline_and_failure_never_register(self):
        self.server.approved['code'] = 1
        await self.rejected()
        self.server.approved['code'] = 0
        for cause in ('no_cookie', 'http'):
            self.server.invalid = cause
            await self.rejected()
        self.assertFalse(any(lab.SERVICE in url for url in self.server.requests))

    async def test_no_poll_after_display_cancel_or_error(self):
        self.show.return_value = False
        await self.rejected()
        self.show.side_effect = lab.IdentityError(MARKER)
        await self.rejected()
        self.assertNotIn(POLL, self.server.requests)

    async def test_reject_wrong_certificates_and_corrupt_response(self):
        for cause in ('signature', 'key', 'subject', 'expired', 'corrupt'):
            with self.subTest(cause=cause):
                self.server.invalid = cause
                await self.rejected()

    async def test_cleanup_after_user_cancellation_and_consumer_error(self):
        self.show.side_effect = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            async with self.session():
                self.fail()
        self.assert_clean()
        self.show.side_effect = None
        with self.assertRaises(RuntimeError):
            async with self.session():
                raise RuntimeError('downstream stopped')
        self.assert_clean()
