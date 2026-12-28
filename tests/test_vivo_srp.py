# SPDX-License-Identifier: GPL-3.0-only
"""Only freshly generated pairing material and synthetic local files."""
import asyncio
import base64
import hashlib
import hmac
import io
import json
from pathlib import Path
import secrets
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import AsyncMock

from aiohttp import ClientSession, web
from cryptography import x509
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.serialization import Encoding

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'Sources'), str(ROOT / 'scripts' / 'research')]
from test_vivo_receive import fixture_tls
from vivo_pc_upload import send_pc_upload
from vivo_srp import _N, exchange_paired_session
from vivo_srp_replay import check as check_transcript


def digest(*parts):
    return hashlib.sha256(b''.join(parts)).digest()


def raw(value):
    return value.to_bytes(256, 'big').lstrip(b'\0')


class SyntheticPhone:
    """Test reference for the phone role. Separate arithmetic from the client."""
    def __init__(self, certificate):
        self.certificate = certificate
        self.token = secrets.token_hex(32)
        self.issued = None
        self.pending = None
        self.calls = []

    def begin(self, hello):
        identity, encoded = hello.split(b':')
        if identity != hashlib.sha256(b'vivo-pcsuite').hexdigest().encode('ascii'):
            raise ValueError('Invalid test identity')
        client = int(encoded, 16)
        if not 0 < client < _N:
            raise ValueError('Invalid test public value')
        salt = secrets.token_bytes(256)
        private = secrets.randbits(2048)
        user = digest(b'vivo-pcsuite')
        x = int.from_bytes(digest(user, digest(self.token.encode()), salt), 'big')
        verifier = pow(2, x, _N)
        k = int.from_bytes(digest(raw(_N), (2).to_bytes(256, 'big')), 'big')
        server = (k*verifier + pow(2, private, _N)) % _N
        u = int.from_bytes(digest(client.to_bytes(256, 'big'), server.to_bytes(256, 'big')), 'big')
        key = digest(raw(pow(client*pow(verifier, u, _N), private, _N)))
        group = bytes(a ^ b for a,b in zip(digest(raw(_N)), digest(b'\x02')))
        expected = digest(group, digest(user), salt, raw(client), raw(server), key)
        self.pending = expected, key, digest(raw(client), expected, key)
        return (salt.hex() + ':' + format(server, '0512x')).encode('ascii')

    def finish(self, proof):
        expected, key, server_proof = self.pending
        self.pending = None
        if not hmac.compare_digest(proof, expected.hex().encode('ascii')):
            raise ValueError('Test peer refused proof')
        self.issued = secrets.token_hex(32)
        clear = b':'.join([hashlib.sha256(self.certificate).hexdigest().encode(),
                           self.issued.encode(), base64.b64encode(self.certificate)])
        nonce = secrets.token_bytes(12)
        encrypted = nonce + AESGCM(key).encrypt(nonce, clear, None)
        return (server_proof.hex() + ':' + encrypted.hex()).encode('ascii')

    async def exchange(self, path, body):
        self.calls.append(path)
        if path == '/test' and body is None:
            return b'{"srpSupported":true,"connBaseVersionCode":2501,"pcSuiteVersionCode":72000}'
        if path == '/srp/auth':
            return await asyncio.to_thread(self.begin, body)
        if path == '/srp/verify':
            return self.finish(body)
        raise ValueError('Unexpected request')


class VivoSrp(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.tls, self.pin = fixture_tls(self.root)
        cert = x509.load_pem_x509_certificate((self.root/'cert').read_bytes())
        self.phone = SyntheticPhone(cert.public_bytes(Encoding.DER))

    async def test_pinned_https_through_upload(self):
        accepted = []

        async def handle(request):
            body = None if request.method == 'GET' else await request.read()
            if request.path in ('/test','/srp/auth','/srp/verify'):
                self.assertNotIn('newToken', request.headers)
                if body:
                    self.assertNotIn(self.phone.token.encode(), body)
                return web.Response(body=await self.phone.exchange(request.path, body))
            if not self.phone.issued or request.headers.get('newToken') != self.phone.issued:
                raise web.HTTPUnauthorized()
            if request.path == '/pc_file_manager/drop_files_info':
                accepted.append(json.loads(body))
                return web.json_response('')
            if request.path == '/upload/drop_file_to_phone':
                self.assertEqual(request.query['id'], accepted[0]['id'])
                with tarfile.open(fileobj=io.BytesIO(body), mode='r:') as archive:
                    self.assertEqual(archive.extractfile('test.txt').read(), b'anDropFixture')
                return web.json_response({'status':0, 'data':accepted[0]})
            raise web.HTTPNotFound()

        app = web.Application()
        app.router.add_get('/test', handle)
        for route in ('/srp/auth','/srp/verify','/pc_file_manager/drop_files_info','/upload/drop_file_to_phone'):
            app.router.add_post(route, handle)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        await web.TCPSite(runner, '127.0.0.1', 0, ssl_context=self.tls).start()
        origin = f'https://127.0.0.1:{runner.addresses[0][1]}'
        async with asyncio.timeout(10), ClientSession(base_url=origin, trust_env=False) as client:
            async def exchange(path, body):
                method = 'GET' if body is None else 'POST'
                async with client.request(method, path, ssl=self.pin, data=body, allow_redirects=False) as response:
                    self.assertEqual(response.status, 200)
                    return await response.read()

            handoff = await exchange_paired_session(self.phone.token, exchange)
            self.assertEqual(self.phone.calls, ['/test','/srp/auth','/srp/verify'])
            self.assertEqual(handoff.certificate_sha256, self.pin.fingerprint)
            self.assertNotEqual(handoff.session_token, self.phone.token)
            source = self.root/'test.txt'
            source.write_bytes(b'anDropFixture')
            self.assertTrue(await send_pc_upload([source], client.post, lambda *_:None,
                                                 certificate_sha256=handoff.certificate_sha256,
                                                 session_token=handoff.session_token))
        self.assertEqual(len(accepted), 1)

    async def test_without_pairing_token_never_contacts_peer(self):
        for invalid in (None,'','bad\nvalue'):
            with self.assertRaises(ValueError):
                await exchange_paired_session(invalid, self.phone.exchange)
        self.assertEqual(self.phone.calls, [])

    def test_guest_transcript_detects_changed_proofs_or_ciphertext(self):
        label = b'anDrop offline SRP fixture v1'
        self.phone.token = label.decode('ascii')
        exponent = int.from_bytes(digest(label, b' exponent'), 'big')
        public = pow(2, exponent, _N)
        hello = digest(b'vivo-pcsuite').hex() + ':' + raw(public).hex()
        challenge = self.phone.begin(hello.encode('ascii'))
        proof, key, server = self.phone.pending
        nonce = secrets.token_bytes(12)
        sealed = nonce + AESGCM(key).encrypt(nonce, b'anDropFixture', None)
        fields = dict(hello=hello, challenge=challenge.decode('ascii'), proof=proof.hex(),
                      server=server.hex(), sealed=sealed.hex())
        check_transcript(json.dumps(fields))
        for name in fields:
            changed = fields.copy()
            changed[name] = ('1' if changed[name][0] == '0' else '0') + changed[name][1:]
            with self.subTest(name=name), self.assertRaises((ValueError, InvalidTag)):
                check_transcript(json.dumps(changed))

    async def test_unsupported_or_conflicting_capability_stops_before_srp(self):
        for raw_info in (b'{"connBaseVersionCode":1155,"srpSupported":false}',
                         b'{"connBaseVersionCode":2500,"srpSupported":true}',
                         b'{"connBaseVersionCode":2501,"srpSupported":false}',
                         b'{"connBaseVersionCode":2501,"srpSupported":1}',
                         b'{"connBaseVersionCode":2501,"srpSupported":true,"srpSupported":false}'):
            channel = AsyncMock(return_value=raw_info)
            with self.assertRaises(ValueError):
                await exchange_paired_session(self.phone.token, channel)
            channel.assert_awaited_once_with('/test', None)

    async def test_reject_invalid_public_value_or_truncation(self):
        for message in (b'bad', b'0'*512 + b':' + b'0'*512,
                        b'0'*512 + b':' + format(_N, 'x').encode()):
            channel = AsyncMock(side_effect=[await self.phone.exchange('/test', None), message])
            with self.assertRaises(ValueError):
                await exchange_paired_session(self.phone.token, channel)
            self.assertEqual(channel.await_count, 2)

    async def test_wrong_pairing_secret_has_no_handoff(self):
        with self.assertRaisesRegex(ValueError, 'refused proof'):
            await exchange_paired_session(secrets.token_hex(32), self.phone.exchange)
        self.assertIsNone(self.phone.issued)

    async def test_replayed_confirmation_rejected_on_fresh_exchange(self):
        hellos, replies = [], []

        async def exchange(path, body):
            if path == '/srp/auth':
                hellos.append(body)
            reply = await self.phone.exchange(path, body)
            if path == '/srp/verify':
                replies.append(reply)
                return replies[0]
            return reply

        # Run the two independent handshakes in distinct tasks. The only
        # state shared between the clients is the synthetic pairing token.
        await asyncio.create_task(exchange_paired_session(self.phone.token, exchange))
        with self.assertRaises(ValueError):
            await asyncio.create_task(exchange_paired_session(self.phone.token, exchange))
        self.assertNotEqual(hellos[0], hellos[1])
        self.assertNotEqual(replies[0], replies[1])
