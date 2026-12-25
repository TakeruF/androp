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

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import xiaomi_identity as lab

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
