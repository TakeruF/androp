# SPDX-License-Identifier: GPL-3.0-only
"""Crossed VivoShare status frames on one in-memory, user-selected channel."""
import asyncio
from contextlib import nullcontext
import errno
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

    async def transfer(self, reply, *following, ack_fault=None):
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
        delayed = [await read(raw) for raw in (reply, *following)]
        sent, transfers, receipts, at_ack = [], [], [], []
        prompt = asyncio.Event()

        def emit(event, **fields):
            if event == 'transfer':
                transfers.append(fields)
                if fields['state'] == 'request':
                    prompt.set()
            elif fields.get('lan_step') == 'receipt':
                receipts.append(fields['lan_outcome'])
                if fields['lan_outcome'] == 'failed':
                    self.receipt_failure = fields

        async def send_str(raw):
            sent.append(engine.parse_wire(raw))
            if sent[-1][:3] == ('action', 2, 'status'):
                for frame in delayed:
                    incoming.put_nowait(frame)
            elif sent[-1][:3] == ('ack', 2, 'status'):
                at_ack.append((app.session['state'], app.busy))
                if ack_fault == 'closed':
                    raise ConnectionResetError()
                if ack_fault == 'unreachable':
                    raise OSError(errno.ENETUNREACH, 'synthetic')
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
        self.unread = incoming.qsize()
        return transfers[-1]['state'], receipts, sent[3:], at_ack

    async def test_crossed_interrupt_is_acknowledged_without_losing_verified_files(self):
        result = await self.transfer(interrupt(self.task_id))
        self.assertEqual(result, ('cancelled', ['start', 'cancelled'], [('ack', 2, 'status', {})],
                                  [('cancelled', True)]))

    async def test_first_relevant_status_wins(self):
        current, old, ack = interrupt(self.task_id), interrupt('old'), 'ack:2:status'
        cancelled = ('cancelled', ['start', 'cancelled'], [('ack', 2, 'status', {})],
                     [('cancelled', True)])
        received = ('complete', ['start', 'ok'], [], [])
        for replies, expected, unread in (
                ((current, ack), cancelled, 1), ((ack, current), received, 1),
                ((old, current), cancelled, 0), ((old, ack), received, 0)):
            with self.subTest(replies=replies):
                self.assertEqual(await self.transfer(*replies), expected)
                self.assertEqual(self.unread, unread)

    async def test_ack_write_error_is_not_an_invalid_receipt(self):
        with patch.object(sys, '_androp_vendor_beta', True, create=True):
            result = await self.transfer(interrupt(self.task_id), ack_fault='unreachable')
        self.assertEqual(result, ('cancelled', ['start', 'cancelled', 'failed'],
                                  [('ack', 2, 'status', {})], [('cancelled', True)]))
        self.assertEqual(self.receipt_failure['errno'], errno.ENETUNREACH)
        self.assertEqual(self.receipt_failure['failure_kind'], 'unreachable')

    async def test_unrelated_interrupts_have_a_frame_limit(self):
        old = interrupt('old')
        result = await self.transfer(old, old, old, 'ack:2:status')
        self.assertEqual(result, ('complete', ['start', 'ok'], [], []))
        result = await self.transfer(old, old, old, old, interrupt(self.task_id))
        self.assertEqual(result, ('complete', ['start', 'other'], [], []))
        self.assertEqual(self.unread, 1)

    async def test_unrelated_interrupt_alone_cannot_confirm_receipt(self):
        result = await self.transfer(interrupt('old'))
        self.assertEqual(result, ('complete', ['start', 'timeout'], [], []))

    async def test_ack_disconnect_does_not_restore_completion(self):
        result = await self.transfer(interrupt(self.task_id), ack_fault='closed')
        self.assertEqual(result, ('cancelled', ['start', 'cancelled', 'closed'],
                                  [('ack', 2, 'status', {})], [('cancelled', True)]))

    async def test_stalled_ack_releases_session_for_fresh_selection(self):
        result = await self.transfer(interrupt('old'), interrupt(self.task_id), ack_fault='stalled')
        self.assertEqual(result, ('cancelled', ['start', 'cancelled', 'timeout'],
                                  [('ack', 2, 'status', {})], [('cancelled', True)]))
        self.offer['id'] = self.task_id = 'second-selection'
        result = await self.transfer('ack:2:status')
        self.assertEqual(result, ('complete', ['start', 'ok'], [], []))
        self.assertEqual(len(list(self.app.destination.iterdir())), 4)

    async def test_only_current_numeric_interrupt_gets_an_ack(self):
        valid = interrupt(self.task_id)
        for reply in (interrupt(''), interrupt(None), interrupt('bad id'), interrupt('a' * 257),
                      interrupt('old', '3'), interrupt(self.task_id, '3'), interrupt(self.task_id, 3.0),
                      valid.replace(':2:', ':02:'), valid.replace(':2:', ':２:'),
                      'ack:02:status', 'ack:2:status?', 'ack:2:status?{"taskId":"old"}',
                      valid.replace('action:2:', 'action:1:'), valid.replace('action:', 'ack:')):
            with self.subTest(reply=reply):
                result = await self.transfer(reply, valid)
                self.assertEqual(result, ('complete', ['start', 'other'], [], []))
                self.assertEqual(self.unread, 1)

    async def test_duplicate_status_key_stops_before_later_receipt(self):
        duplicate = interrupt(self.task_id).replace('"type":3', '"type":2,"type":3')
        result = await self.transfer(duplicate, 'ack:2:status')
        self.assertEqual(result, ('complete', ['start', 'invalid'], [], []))
        self.assertEqual(self.unread, 1)

    async def test_normal_phone_receipt_needs_no_reply(self):
        result = await self.transfer('ack:2:status')
        self.assertEqual(result, ('complete', ['start', 'ok'], [], []))
