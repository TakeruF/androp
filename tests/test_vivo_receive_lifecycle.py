# SPDX-License-Identifier: GPL-3.0-only
"""Crossed VivoShare status frames on one in-memory, user-selected channel."""
import asyncio
from contextlib import nullcontext
import hashlib
from ipaddress import IPv4Network
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import engine
from network_routes import LANAddress
import vivo_receive
from test_vivo_pc_archive import pc_zip
from test_vivo_pc_offer_limit import VERSION, offer, read, text


def interrupt(task, code=3):
    return engine.wire('action', 2, 'status', dict(taskId=task, type=code, reason='user interrupt'))


class VivoReceiveLifecycle(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Keep the real decision queue and receive path without starting discovery.
        self.app = app = object.__new__(engine.Engine)
        app.session, app.outgoing, app.decisions = None, {}, {}
        app.scan_enabled = True
        app.trusted_only = app.auto_accept_trusted = app._observer_sleep = False
        app.read_state = Mock()
        app.reset = AsyncMock(side_effect=lambda _: setattr(app, 'session', None))
        app.destination = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.offer = offer(2, ascii_names=True)
        self.task_id = self.offer['id']

    async def transfer(self, reply, *, ack_fault=None):
        app = self.app
        link = LANAddress('en0', '192.168.1.1', IPv4Network('192.168.1.0/24'))
        phone, port = '192.168.1.2', 8084
        members = [(row['path'][1:], body) for row, body in
                   zip(self.offer['vivoOptionalParams']['fileList'], (b'left', b'next'), strict=True)]
        archive = pc_zip(members)
        incoming = asyncio.Queue()
        incoming.put_nowait(await read(VERSION))
        incoming.put_nowait(await read(text(self.offer)))
        # The phone has sent its interrupt independently. Deliver it only when
        # the Mac writes its own status, after the archive watcher has stopped.
        delayed = await read(reply)
        sent, transfers, receipts, at_ack = [], [], [], []
        prompt = asyncio.Event()

        def emit(event, **fields):
            if event == 'transfer':
                transfers.append(fields)
                if fields['state'] == 'request':
                    prompt.set()
            elif fields.get('lan_step') == 'receipt':
                receipts.append(fields['lan_outcome'])

        async def send_str(raw):
            sent.append(engine.parse_wire(raw))
            if sent[-1][:3] == ('action', 2, 'status'):
                incoming.put_nowait(delayed)
            elif sent[-1][:3] == ('ack', 2, 'status'):
                at_ack.append((app.session['state'], app.busy))
                if ack_fault == 'closed':
                    raise ConnectionResetError()
                if ack_fault == 'stalled':
                    await asyncio.Future()

        async def chunks(size):
            yield archive[:31]
            yield archive[31:]

        info = dict(peername=(phone, port), sockname=(link.address, 12345),
                    ssl_object=SimpleNamespace(getpeercert=Mock(return_value=b'synthetic')))
        ws = SimpleNamespace(receive=incoming.get, send_str=send_str, get_extra_info=info.get)
        response = SimpleNamespace(status=200, history=(), content=SimpleNamespace(iter_chunked=chunks))
        client = SimpleNamespace(ws_connect=AsyncMock(return_value=nullcontext(ws)),
                                 get=Mock(return_value=nullcontext(response)))
        with (patch.object(engine, 'emit', emit), patch.object(vivo_receive, 'interfaces', return_value=[link]),
              patch.object(vivo_receive, '_client', return_value=nullcontext(client))):
            async with asyncio.timeout(4), asyncio.TaskGroup() as jobs:
                jobs.create_task(vivo_receive.receive_share(
                    app, emit, link, phone, request=vivo_receive.ShareRequest(port)))
                await prompt.wait()
                client.get.assert_not_called()
                await app.command(dict(command='decision', id=app.session['id'], accept=True))
        self.assertFalse(app.busy or app.decisions)
        client.get.assert_called_once()
        self.assertEqual(client.get.call_args.kwargs['params']['taskId'], self.task_id)
        terminal = {'complete', 'cancelled', 'declined', 'failed'}
        self.assertEqual([t['state'] for t in transfers if t['state'] in terminal],
                         [transfers[-1]['state']])
        for record, (_, body) in zip(transfers[-1]['files'], members, strict=True):
            self.assertEqual(Path(record['path']).read_bytes(), body)
            self.assertEqual(record['sha256'], hashlib.sha256(body).hexdigest())
        self.assertEqual(sent[2], ('action', 2, 'status', dict(taskId=self.task_id, type='1')))
        return transfers[-1]['state'], receipts, sent[3:], at_ack

    async def test_crossed_interrupt_is_acknowledged_without_losing_verified_files(self):
        result = await self.transfer(interrupt(self.task_id))
        self.assertEqual(result, ('cancelled', ['start', 'cancelled'], [('ack', 2, 'status', {})],
                                  [('cancelled', True)]))

    async def test_ack_disconnect_does_not_restore_completion(self):
        result = await self.transfer(interrupt(self.task_id), ack_fault='closed')
        self.assertEqual(result, ('cancelled', ['start', 'cancelled', 'closed'],
                                  [('ack', 2, 'status', {})], [('cancelled', True)]))

    async def test_stalled_ack_releases_session_for_fresh_selection(self):
        result = await self.transfer(interrupt(self.task_id), ack_fault='stalled')
        self.assertEqual(result, ('cancelled', ['start', 'cancelled', 'timeout'],
                                  [('ack', 2, 'status', {})], [('cancelled', True)]))
        self.offer['id'] = self.task_id = 'second-selection'
        result = await self.transfer('ack:2:status')
        self.assertEqual(result, ('complete', ['start', 'ok'], [], []))
        self.assertEqual(len(list(self.app.destination.iterdir())), 4)

    async def test_only_current_numeric_interrupt_gets_an_ack(self):
        valid = interrupt(self.task_id)
        for reply in (interrupt('old'), interrupt(self.task_id, '3'), interrupt(self.task_id, 3.0),
                      valid.replace('action:2:', 'action:1:'), valid.replace('action:', 'ack:'),
                      valid.replace('"type":3', '"type":2,"type":3')):
            with self.subTest(reply=reply):
                state, receipts, sent, at_ack = await self.transfer(reply)
                self.assertEqual(state, 'complete')  # Local save only.
                self.assertNotIn('ok', receipts)
                self.assertFalse(sent or at_ack)

    async def test_normal_phone_receipt_needs_no_reply(self):
        result = await self.transfer('ack:2:status')
        self.assertEqual(result, ('complete', ['start', 'ok'], [], []))
