# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic HnNearby control messages, TLS loopback only. No phone or radios."""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp import web

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'Sources'), str(ROOT / 'scripts/research'), str(ROOT / 'tests')]
import engine
import test_send_integration as sender
from peer_metadata import UNION_UUID
from test_android_files import zipped
from transfer_trial import NAME, DATA
from union_fixture_server import tls
from union_probe import _candidate


class HonorMTA(unittest.IsolatedAsyncioTestCase):
    def test_split_advertisement_is_only_a_hint(self):
        # HnNearby's scan response can use 0000, rather than ffff.
        ad = SimpleNamespace(service_uuids=[UNION_UUID], service_data={
            engine.bu('0000'): b'6789ABCDEF' + b'Fixture'.ljust(16, b'\0') + b'\1',
            engine.bu('038c'): b'012345',
        })
        self.assertEqual(_candidate(ad), ('HONOR', 'Fixture', b'0123456789ABCDEF'))
        with patch('engine.emit'):
            receiver = engine.Engine()
            receiver.discovering = True
            receiver.discovered(SimpleNamespace(address='local'), ad)
        self.assertIn('HONOR', receiver.brand_hints)
        self.assertFalse(receiver.devices)
        self.assertFalse(receiver.peers)

    async def replay(self, *, accept=True, space=True, **ids):
        host = '127.0.0.1'
        replies, requests, approvals = [], [], []
        offer = dict(senderId='0123456789ABCDEF', senderName='Fixture', fileName=NAME,
                     mimeType='text/plain', totalSize=len(DATA), fileCount=1, **ids)

        async def control(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            await ws.send_str('action:0:versionNegotiation?{"versions":[1],"version":1}')
            replies.append(await ws.receive_str())
            await ws.send_str('action:1:sendRequest?' + json.dumps(offer))
            async for message in ws:
                replies.append(message.data)
                if message.data.startswith('action:100:status?'):
                    await ws.send_str('ack:100:status')
                    break
            return ws

        async def download(request):
            requests.append((request.query_string, approvals.copy()))
            return web.Response(body=zipped([(NAME, DATA)]), content_type='application/zip')

        def observe(event, **fields):
            if event == 'transfer' and fields['state'] == 'request':
                approvals.append(accept)
                receiver.decisions[fields['id']].set_result(accept)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            dest = root / 'received'
            dest.mkdir()
            context, pin = tls(root, host)
            app = web.Application()
            app.router.add_get('/websocket', control)
            app.router.add_get('/download', download)
            runner = web.AppRunner(app, access_log=None)
            await runner.setup()
            try:
                await web.TCPSite(runner, host, 0, ssl_context=context).start()
                receiver = engine.Engine()
                receiver.destination = str(dest)
                session = dict(id='local-task', central='fixture', count=1,
                               direction='receive', local_address=host)
                receiver.session = session
                free = SimpleNamespace(free=2**30 if space else 0)
                with patch('engine.emit', side_effect=observe), patch('engine.shutil.disk_usage', return_value=free):
                    await asyncio.wait_for(receiver.receive(session, host, runner.addresses[0][1], None,
                                                             union=True, honor_union=True, trial_certificate=pin), 5)
            finally:
                await runner.cleanup()
            files = {p.name: p.read_bytes() for p in dest.iterdir()}
            version = engine.parse_wire(replies.pop(0))
            self.assertEqual(version[:3], ('ack', 0, 'versionNegotiation'))
            self.assertEqual(version[3]['version'], 1)
            self.assertFalse(receiver.decisions)
            return session['state'], replies, approvals, requests, files

    async def test_id_only_offer_and_matching_alias_download_by_task_id(self):
        for ids in [dict(id='phone-task'), dict(id='phone-task', taskId='phone-task')]:
            with self.subTest(ids=ids):
                state, replies, approvals, requests, files = await self.replay(**ids)
                self.assertEqual(state, 'complete')
                self.assertEqual(approvals, [True])
                self.assertEqual(requests, [('taskId=phone-task', [True])])
                self.assertEqual(files, {NAME: DATA})
                self.assertEqual(replies[0], 'ack:1:sendRequest')
                self.assertEqual(engine.parse_wire(replies[1]), ('action', 100, 'status',
                    {'taskId': 'phone-task', 'id': 'phone-task', 'type': 1, 'reason': 'ok'}))

    async def test_no_conflicting_or_coerced_offer_id(self):
        for ids in [dict(id='one', taskId='two'), dict(id='one', taskId=None),
                    dict(id=None), dict(id=True), dict(id='one\n'), dict(id='')]:
            with self.subTest(ids=ids):
                self.assertEqual(await self.replay(**ids), ('failed', [], [], [], {}))

    async def test_denied_and_no_space_have_distinct_status_without_download(self):
        for decision, state, code, reason in [(False, 'declined', 3, 'user refuse'),
                                              (True, 'failed', 2, 'no enough space')]:
            with self.subTest(reason=reason):
                actual, replies, approvals, requests, files = await self.replay(
                    id='phone-task', accept=decision, space=False)
                self.assertEqual((actual, approvals, requests, files), (state, [decision], [], {}))
                status, = replies
                self.assertEqual(engine.parse_wire(status), ('action', 101, 'status',
                    {'taskId': 'phone-task', 'type': code, 'reason': reason}))

    async def test_sender_accepts_hnnearby_version_and_status_zero_index(self):
        # Keep the regular sender fixture's BLE mock and ZIP byte checks.
        def phone_frame(kind, index, name, payload=None):
            if name == 'versionNegotiation':
                payload = {'versions': [1], 'version': 1}
            if name == 'status':
                index = 0
                if payload['type'] == 3:
                    payload['reason'] = 'user refuse'
            return engine.wire(kind, index, name, payload)

        with patch.object(sender, 'wire', phone_frame):
            for status in (None, 3):
                with self.subTest(status=status):
                    await sender.SendIntegrationTests().transfer(
                        trial=True, fixtures=[(NAME, DATA)], expected_mime='text/plain', offer_status=status)
