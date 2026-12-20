# SPDX-License-Identifier: GPL-3.0-only
"""The selected phone and the post-approval route lookup finish together."""
import asyncio
from contextlib import nullcontext
from ipaddress import IPv4Network
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from test_vivo_pc_archive import pc_zip
from test_vivo_pc_compatibility import screenshots
from test_vivo_pc_offer_limit import VERSION, read, text
from test_vivo_pc_transfer import Data
import engine
from network_routes import LANAddress
import vivo_receive


class VivoReceiveHandoff(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.offer, self.members = screenshots(2)
        self.task_id = self.offer['id']

    async def transfer(self, *, status=None, accept=True, route=True):
        # Use the production decision queue, without discovery or stored state.
        app = object.__new__(engine.Engine)
        app.session, app.outgoing, app.decisions = None, {}, {}
        app.scan_enabled = True
        app.trusted_only = app.auto_accept_trusted = app._observer_sleep = False
        app.read_state = Mock()
        app.reset = AsyncMock(side_effect=lambda _: setattr(app, 'session', None))
        app.destination = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        link = LANAddress('en0', '192.168.1.1', IPv4Network('192.168.1.0/24'))
        phone, port = '192.168.1.2', 8084
        data = Data()
        archive = pc_zip(self.members)
        await data.write(archive[:31])
        await data.write(archive[31:])
        await data.write_eof()
        inbox = asyncio.Queue()
        inbox.put_nowait(await read(VERSION))
        inbox.put_nowait(await read(text(self.offer)))
        sent, transfers, receipts = [], [], []
        prompt, status_read = asyncio.Event(), asyncio.Event()

        def emit(event, **fields):
            if event == 'transfer':
                transfers.append(fields)
                if fields['state'] == 'request':
                    prompt.set()
            elif fields.get('lan_step') == 'receipt':
                receipts.append(fields['lan_outcome'])

        async def send_str(raw):
            sent.append(engine.parse_wire(raw))
            if sent[-1][3].get('type') == '1':
                inbox.put_nowait(await read('ack:2:status'))

        async def receive():
            frame = await inbox.get()
            if frame.data.startswith('action:2:status'):
                status_read.set()
            return frame

        info = dict(peername=(phone, port), sockname=(link.address, 12345),
                    ssl_object=SimpleNamespace(getpeercert=Mock(return_value=b'synthetic')))
        ws = SimpleNamespace(receive=receive, send_str=send_str, get_extra_info=info.get)
        client = SimpleNamespace(ws_connect=AsyncMock(return_value=nullcontext(ws)),
                                 get=Mock(side_effect=lambda url, **kw: data.get(kw['params'])))
        lookup = Mock(side_effect=[[link], [link] if route else []])
        to_thread = asyncio.to_thread

        async def run_worker(function, *args, **kwargs):
            if function is not lookup:
                return await to_thread(function, *args, **kwargs)
            links = lookup()
            if lookup.call_count == 2 and status is not None:
                # Resume the status reader just before the route result, while
                # asyncio.wait's owner has not yet cancelled the download task.
                inbox.put_nowait(await read(engine.wire('action', 2, 'status', status)))
                await status_read.wait()
            return links

        with (patch.object(engine, 'emit', emit), patch.object(vivo_receive, 'interfaces', lookup),
              patch.object(asyncio, 'to_thread', run_worker),
              patch.object(vivo_receive, '_client', return_value=nullcontext(client))):
            async with asyncio.timeout(3), asyncio.TaskGroup() as jobs:
                jobs.create_task(vivo_receive.receive_share(
                    app, emit, link, phone, request=vivo_receive.ShareRequest(port)))
                await prompt.wait()
                self.assertEqual(sent[-1], ('ack', 1, 'sendRequest', {'versions': [1]}))
                self.assertEqual(transfers[-1]['offeredFiles'], [[f['name'], f['size']] for f in self.offer['file']])
                client.get.assert_not_called()
                await app.command(dict(command='decision', id=app.session['id'], accept=accept))

        self.assertFalse(app.busy or app.decisions)
        self.assertEqual(lookup.call_count, 2 if accept else 1)
        states = [item['state'] for item in transfers]
        if status is not None or not accept or not route:
            self.assertEqual(data.requests.qsize(), 0, states)
            client.get.assert_not_called()
            self.assertEqual(states[:-1], ['verifying', 'request'])
            self.assertFalse(list(app.destination.iterdir()))
            self.assertFalse(receipts)
        else:
            client.get.assert_called_once()
            self.assertEqual(client.get.call_args.args, (f'https://{phone}:{port}/download',))
            self.assertEqual(data.requests.get_nowait(), dict(taskId=self.task_id, name='pcsuit', vtime='true'))
            for name, body in self.members:
                self.assertEqual((app.destination / Path(name).name).read_bytes(), body)
            self.assertEqual(receipts, ['start', 'ok'])
        return states[-1], sent[2:]

    async def test_interrupt_read_during_route_check_stops_before_get(self):
        result = await self.transfer(status=dict(taskId=self.task_id, type=3))
        self.assertEqual(result, ('cancelled', [('ack', 2, 'status', {})]))

    async def test_unexpected_status_read_during_route_check_fails_before_get(self):
        for status in (dict(taskId='other', type=3), dict(taskId=self.task_id, type='3')):
            with self.subTest(status=status):
                result = await self.transfer(status=status)
                self.assertEqual(result, ('failed', [('action', 2, 'status', dict(taskId=self.task_id, type='2'))]))

    async def test_only_approved_offer_on_unchanged_route_is_downloaded(self):
        task = self.task_id
        self.assertEqual(await self.transfer(accept=False),
                         ('declined', [('action', 2, 'status', dict(taskId=task, type='3', reason='user refuse'))]))
        self.assertEqual(await self.transfer(route=False),
                         ('failed', [('action', 2, 'status', dict(taskId=task, type='2'))]))
        self.assertEqual(await self.transfer(),
                         ('complete', [('action', 2, 'status', dict(taskId=task, type='1'))]))
