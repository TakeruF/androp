# SPDX-License-Identifier: GPL-3.0-only
"""Vivo PC Suite outbound tests with a synthetic pinned HTTPS phone."""
import asyncio
import base64
import hashlib
import io
import secrets
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from aiohttp import ClientSession, ServerFingerprintMismatch, web
from cryptography import x509
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.serialization import Encoding

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from test_vivo_receive import fixture_tls
from trial_samples import samples
from vivo_pc_upload import send_pc_upload, open_upload_handoff


class PCUpload(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.files = [self.root/'資料.txt', self.root/'empty.bin']
        self.files[0].write_bytes(bytes(range(256))*1024)
        self.files[1].write_bytes(b'')
        self.token = secrets.token_hex(32)
        self.requests = []
        self.progress = []
        self.tag = 'accept'
        tls, pin = fixture_tls(self.root)
        self.digest = pin.fingerprint

        @web.middleware
        async def paired(request, handler):
            if request.headers.get('newToken') != self.token:
                raise web.HTTPUnauthorized()
            if request.headers.get('X-ES-HTTP-VERSION') != '1':
                raise web.HTTPBadRequest()
            self.requests.append(request.path)
            return await handler(request)

        app = web.Application(middlewares=[paired])
        app.router.add_post('/pc_file_manager/drop_files_info', self.info)
        app.router.add_post('/upload/drop_file_to_phone', self.upload)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        await web.TCPSite(runner, '127.0.0.1', 0, ssl_context=tls).start()
        origin = f'https://127.0.0.1:{runner.addresses[0][1]}'
        self.client = await self.enterAsyncContext(ClientSession(base_url=origin, trust_env=False))

    async def info(self, request):
        self.offer = await request.json()
        self.query = dict(request.query)
        if self.tag == 'full':
            return web.Response(status=507)
        if self.tag == 'redirect':
            raise web.HTTPTemporaryRedirect(location='/upload/drop_file_to_phone')
        if self.tag == 'bad_ack':
            return web.json_response({'status':1})
        if self.tag == 'modified_source':
            self.files[0].write_bytes(b'changed after offer')
        return web.json_response('')

    async def upload(self, request):
        self.transfer_query = dict(request.query)
        self.archive = await request.read()
        receipt = {'status':0, 'data':self.offer}
        if self.tag == 'wrong_task':
            receipt['data']['id'] = 'other'
        elif self.tag == 'changed_file':
            receipt['data']['dropFileItems'][1]['fileName'] = 'changed'
        elif self.tag == 'failed':
            receipt['status'] = 1
        elif self.tag == 'duplicate':
            return web.Response(text='{"status":1,"status":0}')
        return web.json_response(receipt)

    async def send(self, **changes):
        options = {'certificate_sha256':self.digest, 'session_token':self.token} | changes
        async with asyncio.timeout(5):
            return await send_pc_upload(self.files, self.client.post,
                                        lambda n, size:self.progress.append((n, size)), **options)

    async def test_offer_then_tar(self):
        self.tag = 'modified_source'
        expected = {file.name: file.read_bytes() for file in self.files}
        handoff = self.synthetic_handoff()
        self.assertNotIn(self.token, repr(handoff))
        self.assertTrue(await self.send(certificate_sha256=handoff.certificate_sha256,
                                        session_token=handoff.session_token))
        self.assertEqual(self.requests, ['/pc_file_manager/drop_files_info','/upload/drop_file_to_phone'])
        self.assertEqual(self.query, {'id':self.offer['id']})
        self.assertEqual(self.transfer_query, self.query | {'type':'tar'})
        self.assertEqual(self.offer['type'], 'TO_PC_FILE_MANAGER')
        self.assertEqual((self.offer['totalCount'], self.offer['totalSize']), (2, 1 << 18))
        self.assertEqual(self.offer['savePath'], '')
        self.assertNotIn(str(self.root), str(self.offer))
        self.assertNotIn(self.token, str(self.offer))
        self.assertGreater(len(self.progress), 3)
        self.assertEqual(self.progress[-1], (len(self.archive), len(self.archive)))
        with tarfile.open(fileobj=io.BytesIO(self.archive), mode='r:') as tar:
            self.assertEqual(tar.getnames(), list(expected))
            for entry, item in zip(tar, self.offer['dropFileItems'], strict=True):
                self.assertTrue(entry.isfile())
                self.assertEqual(entry.name, item['fileName'])
                self.assertEqual(entry.size, item['fileSize'])
                self.assertEqual(item['ifDuplicated'], 'rename')
                self.assertEqual((entry.uname,entry.gname), ('',''))
                self.assertEqual(hashlib.sha256(tar.extractfile(entry).read()).digest(),
                                 hashlib.sha256(expected[entry.name]).digest())

    def synthetic_handoff(self, fault=None):
        # Synthetic inputs at the boundary immediately after SRP proof generation.
        proof, key, nonce = secrets.token_bytes(32), secrets.token_bytes(32), secrets.token_bytes(12)
        cert = x509.load_pem_x509_certificate((self.root/'cert').read_bytes()).public_bytes(Encoding.DER)
        if fault == 'invalid_der':
            cert = b'fixture'
        digest = bytes(32) if fault == 'digest' else hashlib.sha256(cert).digest()
        text = b':'.join((digest.hex().encode(), self.token.encode(), base64.b64encode(cert)))
        encrypted = nonce + AESGCM(key).encrypt(nonce, text, None)
        if fault == 'tag':
            encrypted = encrypted[:-1] + bytes([encrypted[-1] ^ 1])
        reply = (proof.hex() + ':' + encrypted.hex()).encode()
        return open_upload_handoff(reply, expected_server_proof=bytes(32) if fault == 'proof' else proof,
                                   session_key=key)

    async def test_photo_and_document_types_on_pinned_file_manager_upload(self):
        for kind, expected in (('pdf', ['application/pdf']), ('photo', ['image/jpeg']),
                               ('images', ['image/jpeg', 'image/png']),
                               ('mixed', ['image/jpeg', 'application/pdf'])):
            with self.subTest(kind=kind):
                self.files = []
                for name, content in samples(kind):
                    path = self.root/name
                    path.write_bytes(content)
                    self.files.append(path)
                self.assertTrue(await self.send())
                entries = self.offer['dropFileItems']
                self.assertEqual([item['fileType'] for item in entries], ['UNKNOWN'] * len(entries))
                self.assertEqual([item['mimeType'] for item in entries], expected)
                self.assertTrue(all('thumbnail' not in item for item in entries))
                with tarfile.open(fileobj=io.BytesIO(self.archive), mode='r:') as archive:
                    self.assertEqual([(e.name, archive.extractfile(e).read()) for e in archive],
                                     list(samples(kind)))

    async def test_handoff_rejects_wrong_proof_tag_and_certificate(self):
        for fault in ('proof','tag','digest','invalid_der'):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                self.synthetic_handoff(fault)
        self.assertFalse(self.requests)

    async def test_preflight_failures_release_no_tar(self):
        for tag in ('full','bad_ack','redirect'):
            with self.subTest(tag=tag):
                self.requests.clear()
                self.tag = tag
                with self.assertRaises(ValueError):
                    await self.send()
                self.assertEqual(self.requests, ['/pc_file_manager/drop_files_info'])
                self.assertFalse(self.progress)

    async def test_requires_correlated_success_receipt(self):
        for tag in ('failed','wrong_task','changed_file','duplicate'):
            with self.subTest(tag=tag):
                self.tag = tag
                with self.assertRaises(ValueError):
                    await self.send()
                self.assertEqual(self.requests[-1], '/upload/drop_file_to_phone')

    async def test_requires_both_certificate_and_paired_session(self):
        with self.assertRaises(ServerFingerprintMismatch):
            await self.send(certificate_sha256=bytes(32))
        with self.assertRaises(ValueError):
            await self.send(session_token='other')
        for token in ('', 'bad\nheader'):
            with self.assertRaises(ValueError):
                await self.send(session_token=token)
        self.assertFalse(self.requests)
        self.assertFalse(self.progress)

    async def test_unsupported_input_never_contacts_phone(self):
        link = self.root/'link'
        link.symlink_to(self.files[0])
        for paths in ([], [link], self.files * 2, [self.root]):
            post = Mock()
            with self.assertRaises(ValueError):
                await send_pc_upload(paths, post, Mock(), certificate_sha256=self.digest,
                                     session_token=self.token)
            post.assert_not_called()
