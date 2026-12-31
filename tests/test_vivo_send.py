# SPDX-License-Identifier: GPL-3.0-only
"""Picker -> ConnBase -> PC Suite SRP -> TAR -> receipt, entirely on loopback."""
import asyncio
import io
import ipaddress
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import time
import unittest
from unittest.mock import patch

from aiohttp import web
from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import engine
from network_routes import LANAddress
from test_vivo_connbase import fixture, PC, PHONE, SUITE
from test_vivo_srp import SyntheticPhone, fixture_tls
from vivo_discovery import encode_pc_response, picker_reply
from vivo_native import SuiteTarget
import vivo_request
import vivo_send


class VivoSend(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.events, self.requests, self.frames = [], [], []
        self.decision = fixture(service_id=SUITE, bytes=[1])
        self.case = 'ok'
        self.connected = asyncio.Event()
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        tls, _ = fixture_tls(root)
        cert = x509.load_pem_x509_certificate((root / 'cert').read_bytes()).public_bytes(Encoding.DER)
        self.phone = SyntheticPhone(cert)
        self.file = root / '中文.txt'
        self.file.write_bytes(b'selected file')
        host = '127.0.0.1'
        link = LANAddress('lo0', host, ipaddress.ip_network('127.0.0.0/8'))
        self.enterContext(patch.object(engine, 'emit', lambda e, **data: self.events.append((e, data))))
        self.enterContext(patch.object(vivo_send, 'interfaces', return_value=[link]))
        self.enterContext(patch.object(vivo_send, 'single_private_link', return_value=link))
        self.route = self.enterContext(patch.object(vivo_send, 'unique_link_source', return_value=True))
        self.app = engine.Engine()
        await self.app.command(dict(command='configure', destination=str(root)))
        await self.app.command(dict(command='scan', value=True))
        picker = self.app.vivo
        handle = 'vivo:' + 'b'*32
        picker._targets[host] = SuiteTarget(handle, 'iQOO', 'phone', host, PHONE, PC, link, 1, time.monotonic()+30)
        self.command = dict(command='send', peer=handle, paths=[str(self.file)], request_id='a'*32,
                            vivo_confirmed=True, preserve_originals=True)
        control = await asyncio.start_server(self.connbase, host, 0)
        self.addCleanup(control.close)
        self.enterContext(patch.object(vivo_request, 'WLAN_PORT', control.sockets[0].getsockname()[1]))
        webapp = web.Application()
        webapp.router.add_route('*', '/{path:.*}', self.handle)
        runner = web.AppRunner(webapp)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        await web.TCPSite(runner, host, 0, ssl_context=tls).start()
        self.enterContext(patch.object(vivo_send, 'SUITE_PORT', runner.addresses[0][1]))

    async def connbase(self, reader, writer):
        try:
            header = await reader.readexactly(14)
            body = json.loads(await reader.readexactly(int.from_bytes(header[10:], 'big')))
            self.frames.append(body)
            self.phone.token = json.loads(body['extra_info'])['token']
            self.connected.set()
            if self.case != 'wait':
                writer.write(self.decision)
                await writer.drain()
            await reader.read()
        finally:
            writer.close()

    async def handle(self, request):
        self.requests.append(request.path)
        body = await request.read() if request.method == 'POST' else None
        if request.path == '/test':
            if self.case == 'redirect':
                raise web.HTTPFound('/wrong')
            if self.case == 'old':
                return web.json_response(dict(srpSupported=False, connBaseVersionCode=1155))
            if self.case in ('positive_fields', 'contradictory_fields'):
                return web.json_response(dict(srpSupported=True, connBaseVersionCode=2501,
                                              status='ok', code='200', success=1,
                                              errorCode='0' if self.case == 'positive_fields' else '1'))
            if self.case == 'text':
                return web.Response(body=b'\xef\xbb\xbf{"srpSupported":true,"connBaseVersionCode":"2501"}')
            if self.case == 'malformed':
                return web.json_response(dict(srpSupported=True, connBaseVersionCode='private-marker'))
            if self.case == 'oversized':
                return web.Response(body=b' ' * 4097)
        if request.path.startswith('/srp/') or request.path == '/test':
            if self.case == 'moved' and request.path == '/srp/verify':
                self.route.return_value = False
            return web.Response(body=await self.phone.exchange(request.path, body))
        if not self.phone.issued or request.headers.get('newToken') != self.phone.issued:
            raise web.HTTPUnauthorized()
        if request.path == '/pc_file_manager/drop_files_info':
            self.offer = json.loads(body)
            return web.json_response('')
        if request.path == '/upload/drop_file_to_phone':
            self.task = request.query['id']
            with tarfile.open(fileobj=io.BytesIO(body), mode='r:') as archive:
                self.contents = {n: archive.extractfile(n).read() for n in archive.getnames()}
            if self.case == 'wrong_receipt':
                self.offer['id'] = 'other'
            return web.json_response(dict(status=0, data=self.offer))
        raise web.HTTPNotFound()

    async def send(self, case='ok', state='failed'):
        self.case = case
        async with asyncio.timeout(6):
            await self.app.command(self.command)
        self.assertFalse(self.app.busy)
        transfers = [data for event, data in self.events if event == 'transfer']
        self.assertEqual(transfers[-1]['state'], state, transfers)
        self.detail = transfers[-1].get('detail')
        diagnostics = [data for event, data in self.events if event == 'diagnostic'
                       and data.get('phase', '').startswith('vivo_')]
        self.stages = [(data['phase'], data['detail']) for data in diagnostics]
        self.assertTrue(self.stages)
        for data in diagnostics:
            self.assertEqual(set(data), {'transfer_id', 'direction', 'phase', 'detail'})
            self.assertEqual(data['transfer_id'], self.command['request_id'])
            self.assertEqual(data['direction'], 'send')
        for private in [self.file.name, '127.0.0.1', self.command['peer'], 'iQOO', str(self.file.parent)]:
            self.assertNotIn(private, repr(diagnostics))
        for secret in [self.phone.token, self.phone.issued]:
            if secret:
                self.assertNotIn(secret, repr(self.events))

    async def test_explicit_send_and_replay(self):
        await self.send(state='complete')
        expected = [('vivo_' + step, 'vivo_' + outcome)
                    for step in ('selection', 'connect', 'approval', 'auth', 'prepare',
                                 'file_offer', 'upload', 'receipt')
                    for outcome in ('start', 'ok')]
        expected.insert(expected.index(('vivo_auth', 'vivo_ok')), ('vivo_capability', 'vivo_cap_version_int'))
        self.assertEqual(self.stages, expected)
        body, = self.frames
        self.assertEqual((body['target_id'], body['bytes'], body['service_id']), (PC, [0], SUITE))
        self.assertEqual(json.loads(body['extra_info']), dict(connectType=1, token=self.phone.token))
        self.assertEqual(self.task, self.offer['id'])
        self.assertEqual(self.contents, {self.file.name: self.file.read_bytes()})
        self.assertEqual(self.requests, ['/test', '/srp/auth', '/srp/verify',
                                         '/pc_file_manager/drop_files_info', '/upload/drop_file_to_phone'])
        await self.send()
        self.assertEqual(len(self.frames), 1)

    async def test_missing_confirmation_does_not_contact_phone(self):
        self.command.pop('vivo_confirmed')
        await self.send()
        self.assertEqual(self.stages, [('vivo_selection', 'vivo_unconfirmed')])
        self.assertFalse(self.frames)

    async def test_refusal(self):
        self.decision = fixture(service_id=SUITE, bytes=[2])
        await self.send(state='declined')
        self.assertEqual(self.stages[-1], ('vivo_approval', 'vivo_declined'))
        self.assertFalse(self.requests)

    async def test_busy_phone_reports_approval_outcome_without_attempting_auth(self):
        self.decision = fixture(service_id=SUITE, bytes=[11])
        await self.send()
        self.assertEqual(self.stages[-1], ('vivo_approval', 'vivo_phone_busy'))
        self.assertFalse(self.requests)

    async def test_wrong_sender(self):
        self.decision = fixture(service_id=SUITE, bytes=[1], target_id='other')
        await self.send()
        self.assertFalse(self.requests)

    def select_extended_profile(self):
        picker = self.app.vivo
        original = picker._targets.pop('127.0.0.1')
        packet = encode_pc_response(dict(deviceId='aB1234cD5678', deviceType='mobile', deviceName=' ',
                                         serviceRecord=SUITE + '--com.example.extra', port=45221, version=5))
        identity = picker_reply(packet)[2]
        picker._record_target(identity, original.phone, original.link, original.epoch, original.pc_id)
        row, = picker.rows()
        self.assertEqual(row['name'], 'vivo')
        self.command['peer'] = row['id']
        return identity.sender

    async def test_extended_profile_can_approve_and_receive_the_file(self):
        sender = self.select_extended_profile()
        self.decision = fixture(service_id=SUITE, bytes=[1], target_id=sender)
        await self.send(state='complete')
        self.assertEqual(self.contents, {self.file.name: self.file.read_bytes()})
        self.assertEqual(self.stages[-1], ('vivo_receipt', 'vivo_ok'))
        self.assertNotIn(sender, repr(self.events))

    async def test_extended_profile_still_requires_the_exact_original_id(self):
        sender = self.select_extended_profile()
        self.decision = fixture(service_id=SUITE, bytes=[1], target_id=sender.lower())
        await self.send()
        self.assertFalse(self.requests)
        self.assertNotIn(sender, repr(self.events))

    async def test_legacy_phone(self):
        with patch.object(engine, 'LANG', 'zh'):
            await self.send('old')
        self.assertEqual(self.stages[-3:], [('vivo_auth', 'vivo_failed'),
                                           ('vivo_capability', 'vivo_cap_version_old'),
                                           ('vivo_capability', 'vivo_cap_srp_disabled')])
        self.assertEqual(self.requests, ['/test'])
        self.assertIn('手机系统更新', self.detail)
        self.assertIn('未发送文件', self.detail)

    async def test_decimal_version_still_requires_auth_and_a_receipt(self):
        await self.send('text', 'complete')
        self.assertIn(('vivo_capability', 'vivo_cap_version_text'), self.stages)
        self.assertEqual(self.requests, ['/test', '/srp/auth', '/srp/verify',
                                         '/pc_file_manager/drop_files_info', '/upload/drop_file_to_phone'])
        self.assertEqual(self.contents, {self.file.name: self.file.read_bytes()})
        self.assertEqual(self.stages[-1], ('vivo_receipt', 'vivo_ok'))

    async def test_legacy_success_fields_complete_the_normal_upload(self):
        await self.send('positive_fields', 'complete')
        self.assertIn(('vivo_capability', 'vivo_cap_version_int'), self.stages)
        self.assertEqual(self.requests, ['/test', '/srp/auth', '/srp/verify',
                                         '/pc_file_manager/drop_files_info', '/upload/drop_file_to_phone'])
        self.assertEqual(self.contents, {self.file.name: self.file.read_bytes()})
        self.assertEqual(self.stages[-1], ('vivo_receipt', 'vivo_ok'))

    async def test_success_and_error_stop_before_auth(self):
        await self.send('contradictory_fields')
        self.assertEqual(self.requests, ['/test'])
        self.assertEqual(self.stages[-1], ('vivo_capability', 'vivo_cap_invalid'))

    async def test_bad_version_is_distinct_from_an_auth_failure(self):
        with patch.object(engine, 'LANG', 'en'):
            await self.send('malformed')
        self.assertEqual(self.stages[-1], ('vivo_capability', 'vivo_cap_version_invalid'))
        self.assertEqual(self.requests, ['/test'])
        self.assertIn('Reopen PC sharing', self.detail)
        self.assertIn('No files were sent', self.detail)
        self.assertNotIn('private-marker', repr(self.events))
        rejected = next(i for i, (_, data) in enumerate(self.events)
                        if data.get('detail') == 'vivo_cap_version_invalid')
        failed = next(i for i, (name, data) in enumerate(self.events)
                      if name == 'transfer' and data['state'] == 'failed')
        self.assertLess(rejected, failed)

    async def test_oversized_reply(self):
        await self.send('oversized')
        self.assertEqual(self.stages[-1], ('vivo_capability', 'vivo_cap_invalid'))
        self.assertEqual(self.requests, ['/test'])

    async def test_no_redirect(self):
        await self.send('redirect')
        self.assertEqual(self.requests, ['/test'])
        self.assertEqual(self.stages[-1], ('vivo_capability', 'vivo_cap_invalid'))

    async def test_wrong_certificate(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fixture_tls(folder)
        self.phone.certificate = x509.load_pem_x509_certificate((folder / 'cert').read_bytes()).public_bytes(Encoding.DER)
        with patch.object(engine, 'LANG', 'en'):
            await self.send()
        self.assertEqual(self.requests, ['/test', '/srp/auth', '/srp/verify'])
        self.assertEqual(self.stages[-1], ('vivo_auth', 'vivo_failed'))
        self.assertIn('authentication failed', self.detail)

    async def test_route_change_stops_before_filenames(self):
        await self.send('moved')
        self.assertEqual(self.requests, ['/test', '/srp/auth', '/srp/verify'])

    async def test_mismatched_receipt(self):
        await self.send('wrong_receipt')
        self.assertEqual(self.stages[-1], ('vivo_receipt', 'vivo_failed'))
        self.assertEqual(self.contents, {self.file.name: self.file.read_bytes()})

    async def test_cancel_during_approval(self):
        async with asyncio.timeout(4):
            pending = asyncio.create_task(self.send('wait', 'cancelled'))
            await self.connected.wait()
            await self.app.command(dict(command='cancel', id=self.command['request_id']))
            await pending
        self.assertFalse(self.requests)
