# SPDX-License-Identifier: GPL-3.0-only
"""Withdrawals on an already selected, in-memory PC channel. No approval or GET."""
import asyncio
from contextlib import nullcontext
from ipaddress import IPv4Network
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import WSMsgType

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import engine
from engine import parse_wire, wire
from network_routes import LANAddress
from vivo_pc import receive_pc_offer
import vivo_receive


def action(index, name, **fields):
    return SimpleNamespace(type=WSMsgType.TEXT, data=wire('action', index, name, fields))


CANCEL = action(2, 'status', taskId='one', type=3)
CLOSE = SimpleNamespace(type=WSMsgType.CLOSE, data=1000)
ACK = ('ack', 2, 'status', {})
FAILURE = ('action', 2, 'status', {'taskId': 'one', 'type': '2'})


def queue_offer(inbox):
    inbox.put_nowait(action(0, 'versionNegotiation', versions=[1]))
    inbox.put_nowait(action(1, 'sendRequest', id='one', fileCount=1, totalSize=4,
                            file=[dict(name='one.txt', size=4)]))


class Withdraw(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.inbox = asyncio.Queue()
        self.requested = asyncio.Event()
        self.decision = asyncio.get_running_loop().create_future()
        self.writing = asyncio.Event()
        self.release = asyncio.Event()
        self.events = []
        self.saved = []
        self.download = Mock(side_effect=AssertionError('unexpected GET'))
        self.ws = SimpleNamespace(receive=self.inbox.get, send_str=self.send_str)

    async def asyncTearDown(self):
        self.download.assert_not_called()
        self.assertFalse(self.saved)
        self.assertFalse(asyncio.all_tasks() - {asyncio.current_task()})

    async def approve(self, files):
        self.requested.set()
        try:
            return await self.decision
        finally:
            self.events.append('decision cleared')

    async def send_str(self, text):
        message = parse_wire(text)
        if message[1] == 2:
            self.events.append(message)
            self.writing.set()
            await self.release.wait()

    def receive(self, queued=None):
        queue_offer(self.inbox)
        if queued is not None:
            self.inbox.put_nowait(queued)
        return receive_pc_offer(self.ws, self.download, None, self.approve, None, self.saved,
                                on_withdraw=self.events.append)

    async def test_cancel_already_read_never_opens_request(self):
        self.release.set()
        self.assertFalse(await self.receive(CANCEL))
        self.assertFalse(self.requested.is_set())
        self.assertEqual(self.events, [ACK])

    async def test_close_or_invalid_status_before_prompt_is_an_error(self):
        self.release.set()
        for frame, error in ((CLOSE, ConnectionResetError),
                             (action(2, 'status', taskId='other', type=3), ValueError),
                             (action(2, 'status', taskId='one', type='3'), ValueError)):
            with self.subTest(frame=frame):
                with self.assertRaises(error):
                    await self.receive(frame)
                self.assertFalse(self.requested.is_set())
                self.assertEqual(self.events, [FAILURE])
                self.events.clear()

    async def during_request(self, frame):
        async with asyncio.timeout(2):
            task = asyncio.create_task(self.receive())
            try:
                await self.requested.wait()
                self.inbox.put_nowait(frame)
                await self.writing.wait()
                self.assertTrue(self.decision.cancelled())
                self.assertFalse(task.done())
                self.assertEqual(len(self.events), 3)
                self.assertEqual(self.events[0], 'decision cleared')
                self.release.set()
                return await task
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_cancel_withdraws_before_blocked_ack(self):
        self.assertFalse(await self.during_request(CANCEL))
        self.assertEqual(self.events, ['decision cleared', None, ACK])

    async def test_disconnect_withdraws_before_blocked_failure_reply(self):
        with self.assertRaises(ConnectionResetError) as failure:
            await self.during_request(CLOSE)
        self.assertEqual(self.events, ['decision cleared', failure.exception, FAILURE])

    async def test_local_decline_does_not_withdraw(self):
        self.decision.set_result(False)
        self.release.set()
        self.assertFalse(await self.receive())
        self.assertEqual(self.events, ['decision cleared', (
            'action', 2, 'status', {'taskId': 'one', 'type': '3', 'reason': 'user refuse'})])

    async def test_failed_refusal_write_still_reaches_the_caller(self):
        self.decision.set_result(False)
        self.ws.send_str = AsyncMock(side_effect=[None, None, ConnectionResetError()])
        with self.assertRaises(ConnectionResetError):
            await self.receive()
        self.assertEqual(self.events, ['decision cleared'])


class LocalDecision(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Exercise the ordinary decision queue without starting discovery or
        # creating device keys. The selected channel exists only in memory.
        self.app = app = object.__new__(engine.Engine)
        app.session = app.destination = None
        app.outgoing, app.decisions = {}, {}
        app.scan_enabled = True
        app.trusted_only = app.auto_accept_trusted = app._observer_sleep = False
        app.read_state = Mock()

        async def reset(session):
            self.assertIs(app.session, session)
            app.session = None

        app.reset = reset
        self.link = LANAddress('en0', '192.168.1.1', IPv4Network('192.168.1.0/24'))
        self.phone = '192.168.1.2'
        self.enterContext(patch.object(vivo_receive, 'interfaces', return_value=[self.link]))

    async def check_reply(self, outcome, reason, *, fault=None, peer=None):
        inbox = asyncio.Queue()
        queue_offer(inbox)
        prompt, writing, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
        states, diagnostics, replies = [], [], []
        app = self.app

        def emit(event, **fields):
            if event == 'transfer':
                states.append((fields['state'], bool(app.decisions)))
                if fields['state'] == 'request':
                    prompt.set()
            elif event == 'diagnostic':
                diagnostics.append(fields)

        async def send_str(text):
            message = parse_wire(text)
            if message[1] == 2:
                replies.append(message)
                writing.set()
                await release.wait()
                if fault:
                    raise fault

        info = dict(peername=(self.phone, vivo_receive.DEFAULT_SHARE_PORT),
                    sockname=(self.link.address, 12345),
                    ssl_object=SimpleNamespace(getpeercert=Mock(return_value=b'synthetic')))
        ws = SimpleNamespace(receive=inbox.get, send_str=send_str, get_extra_info=info.get)
        client = SimpleNamespace(ws_connect=AsyncMock(return_value=nullcontext(ws)), get=Mock())

        def run():
            return vivo_receive.receive_share(app, emit, self.link, self.phone,
                                              request=vivo_receive.ShareRequest(None))

        expected = [('verifying', False), ('request', True), (outcome, False)]
        with (patch.object(engine, 'emit', emit),
              patch.object(vivo_receive, '_client', return_value=nullcontext(client))):
            async with asyncio.timeout(2):
                task = asyncio.create_task(run())
                cancel = None
                try:
                    await prompt.wait()
                    identity = app.session['id']
                    if peer is not None:
                        inbox.put_nowait(peer)
                    elif outcome == 'declined':
                        await app.command(dict(command='decision', id=identity, accept=False))
                    elif outcome == 'cancelled':
                        cancel = asyncio.create_task(app.command(dict(command='cancel', id=identity)))
                    await writing.wait()
                    self.assertEqual(states, expected)
                    self.assertFalse(app.decisions)
                    self.assertTrue(app.busy)
                    await run()  # A second offer cannot replace the pending write.
                    await app.command(dict(command='decision', id=identity, accept=False))
                    self.assertEqual(app.session['id'], identity)
                finally:
                    release.set()
                    if not writing.is_set():
                        task.cancel()
                    await task
                    if cancel is not None:
                        await cancel
        self.assertEqual(states, expected)
        self.assertEqual(replies, [FAILURE if peer else (
            'action', 2, 'status', {'taskId': 'one', 'type': '3', 'reason': reason})])
        self.assertFalse(app.busy or app.decisions)
        client.get.assert_not_called()
        self.assertFalse(asyncio.all_tasks() - {asyncio.current_task()})
        self.assertNotIn('private text', repr(diagnostics))
        return ([f['lan_outcome'] for f in diagnostics if f.get('lan_step') == 'approval'],
                [(f['phase'], f['error_type']) for f in diagnostics if f.get('detail') == 'receive_failed'])

    async def test_decline_survives_failed_delivery_and_allows_a_new_offer(self):
        for fault in (ConnectionResetError('private text'), TimeoutError(), None):
            with self.subTest(fault=fault):
                result = await self.check_reply('declined', 'user refuse', fault=fault)
                failures = [('negotiate', type(fault).__name__)] if fault else []
                self.assertEqual(result, (['start', 'declined'], failures))

    async def test_local_cancel_before_blocked_interrupt(self):
        result = await self.check_reply('cancelled', 'user interrupt', fault=ConnectionResetError())
        self.assertEqual(result, (['start', 'cancelled'], []))

    async def test_expiry_before_blocked_reply_reports_one_request_timeout(self):
        with patch('vivo_pc.PC_APPROVAL_TIMEOUT', 0):
            result = await self.check_reply('failed', 'timeout', fault=ConnectionResetError())
        self.assertEqual(result, (['start', 'timeout'], [('request', 'TimeoutError')]))

    async def test_channel_timeout_is_not_a_local_deadline_or_refusal(self):
        peer = SimpleNamespace(type=WSMsgType.ERROR, data=TimeoutError('private text'))
        result = await self.check_reply('failed', None, peer=peer, fault=ConnectionResetError())
        self.assertEqual(result, (['start', 'failed'], [('negotiate', 'TimeoutError')]))


if __name__ == '__main__':
    unittest.main()
