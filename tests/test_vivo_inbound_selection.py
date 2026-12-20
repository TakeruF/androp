# SPDX-License-Identifier: GPL-3.0-only
"""Reopening VivoShare during the Mac's previous selection window, entirely in memory."""
import asyncio
import base64
from contextlib import nullcontext
import json
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import engine
import vivo_native as native
import vivo_receive
from test_vivo_connbase import fixture
from test_vivo_native import IP, LINK, QUERY, SOURCE
from test_vivo_pc_offer_limit import VERSION, offer, read, text


class InboundSelection(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Use the beta command dispatcher and decision queue without starting workers.
        app = self.app = object.__new__(engine.Engine)
        app.name, app.session, app.outgoing, app.decisions = 'anDrop', None, {}, {}
        app.scan_enabled = app.auto_accept_trusted = True
        app.trusted_only = app._observer_sleep = False
        app.destination = None  # This test must stop before any filesystem access.
        app.read_state = Mock()
        app.reset = AsyncMock(side_effect=lambda _: setattr(app, 'session', None))
        self.events = []
        self.prompt = asyncio.Event()

        def emit(event, **fields):
            self.events.append((event, fields))
            if event == 'transfer' and fields['state'] == 'request':
                self.prompt.set()

        self.enterContext(patch.object(engine, 'emit', emit))
        app.vivo = native.VivoReceiver(app, emit)
        app.vivo.sync(enabled=True)
        app.vivo._udp = self.udp = Mock()
        self.udp.sendto.side_effect = lambda data, target: len(data)
        self.clock = self.enterContext(patch.object(native, 'time')).monotonic
        self.clock.return_value = 0
        self.routes = self.enterContext(patch.object(native, 'interfaces', return_value=[LINK]))
        self.enterContext(patch.object(native, 'bind_interface'))
        self.enterContext(patch.object(native, 'socket', wraps=socket)).socket.return_value = Mock()
        self.accept = self.enterContext(patch.object(asyncio.get_running_loop(), 'sock_accept'))
        self.client = self.enterContext(patch.object(vivo_receive, '_client'))
        self.enterContext(patch.object(vivo_receive, 'interfaces', return_value=[LINK]))

    def observe(self, at, packet=QUERY, source=SOURCE):
        self.clock.return_value = at
        self.app.vivo._observe(packet, source, LINK, [LINK])

    def rows(self):
        return [fields['candidates'] for event, fields in self.events if event == 'vivo_candidates']

    def progress(self):
        return [fields['code'] for event, fields in self.events if event == 'vivo_progress']

    async def allow(self, token):
        await self.app.command(dict(command='vivo_accept', id=token, allow_offer=True))

    def select_pc(self, frame):
        peer = Mock()
        peer.getsockname.return_value = (LINK.address, 10191)

        async def connect(server):
            # Another query during a successful or rejected opening must be discarded.
            self.observe(31, source=('192.168.88.41', 2200))
            return peer, (IP, 45000)

        self.accept.side_effect = connect
        reader = asyncio.StreamReader()
        reader.feed_data(frame)
        writer = Mock(drain=AsyncMock(), wait_closed=AsyncMock())
        self.enterContext(patch.object(asyncio, 'open_connection', return_value=(reader, writer)))
        return writer

    async def missed_selection(self, during_wait):
        self.observe(0)
        first, = self.rows()[-1]

        async def wait(server):
            during_wait()
            self.assertEqual(self.rows(), [[first], []])
            self.assertEqual(self.progress(), ['waiting'])
            self.clock.return_value = 30
            raise TimeoutError

        self.accept.side_effect = wait
        await self.allow(first['id'])
        self.assertEqual(self.progress(), ['waiting', 'timeout'])
        self.udp.sendto.assert_called_once()
        self.client.assert_not_called()
        return first['id']

    async def test_reopened_share_needs_new_allow_then_reaches_separate_file_decision(self):
        def reopen():
            # The entire second discovery burst finishes before the 30 s wait ends.
            for n in range(10):
                self.observe(20 + 0.3 * n)

        old = await self.missed_selection(reopen)
        self.assertEqual([len(rows) for rows in self.rows()], [1, 0, 1])
        fresh, = self.rows()[-1]
        self.assertNotEqual(fresh['id'], old)
        await self.allow(old)
        self.assertEqual(self.progress()[-1], 'expired')
        self.udp.sendto.assert_called_once()

        writer = self.select_pc(fixture(extra_info='{"port":"8084"}'))
        messages = asyncio.Queue()
        for message in (VERSION, text(offer(2))):
            messages.put_nowait(await read(message))
        info = dict(peername=(IP, 8084), sockname=(LINK.address, 45001),
                    ssl_object=Mock(getpeercert=Mock(return_value=b'synthetic')))
        ws = SimpleNamespace(receive=messages.get, send_str=AsyncMock(), get_extra_info=info.get)
        client = Mock(ws_connect=AsyncMock(return_value=nullcontext(ws)))
        self.client.return_value = nullcontext(client)
        async with asyncio.timeout(3), asyncio.TaskGroup() as jobs:
            jobs.create_task(self.allow(fresh['id']))
            await self.prompt.wait()
            self.assertEqual(self.progress()[-2:], ['waiting', 'connecting'])
            self.client.assert_called_once_with(LINK, IP, 8084)
            client.get.assert_not_called()
            await self.app.command(dict(command='decision', id=self.app.session['id'], accept=False))
        self.assertEqual([f['state'] for e, f in self.events if e == 'transfer'],
                         ['verifying', 'request', 'declined'])
        self.assertFalse(self.app.vivo._queries)
        self.assertEqual([len(rows) for rows in self.rows()], [1, 0, 1, 0])
        client.get.assert_not_called()
        self.assertEqual(self.udp.sendto.call_count, 2)
        ids = []
        for call in self.udp.sendto.call_args_list:
            data, dest = call.args
            self.assertEqual(dest, SOURCE)
            ids.append(json.loads(base64.b64decode(data.partition(b'compatGsonStr:')[2]))['deviceId'])
        self.assertNotEqual(*ids)
        writer.write.assert_called_once()
        reply = json.loads(writer.write.call_args.args[0][14:])
        self.assertEqual((reply['bytes'], reply['target_id']), ([3], ids[1]))

    async def test_same_address_with_new_id_cannot_use_previous_sender_frame(self):
        def changed():
            self.observe(20)
            self.observe(22, QUERY.replace(b'abc123', b'fed456'))

        await self.missed_selection(changed)
        fresh, = self.rows()[-1]
        writer = self.select_pc(fixture())
        await self.allow(fresh['id'])
        self.assertEqual(self.progress()[-2:], ['waiting', 'mismatch'])
        writer.write.assert_not_called()
        self.client.assert_not_called()
        self.assertFalse(self.app.vivo._queries)
        self.assertEqual([len(rows) for rows in self.rows()], [1, 0, 1, 0])

    async def test_timeout_does_not_restart_lease(self):
        await self.missed_selection(lambda: self.observe(16))
        fresh, = self.rows()[-1]
        self.clock.return_value = 31
        await self.allow(fresh['id'])
        self.assertEqual(self.progress()[-1], 'expired')
        self.udp.sendto.assert_called_once()

    async def test_short_frame_timeout_does_not_reoffer_first_burst(self):
        self.observe(0)
        first, = self.rows()[-1]
        peer = Mock()
        peer.getsockname.return_value = (LINK.address, 10191)
        self.accept.return_value = peer, (IP, 45000)

        async def stalled(size):
            self.observe(0.3)
            self.clock.return_value = 10
            raise TimeoutError

        writer = Mock(wait_closed=AsyncMock())
        stream = SimpleNamespace(readexactly=stalled)
        self.enterContext(patch.object(asyncio, 'open_connection', return_value=(stream, writer)))
        await self.allow(first['id'])
        self.assertEqual(self.progress(), ['waiting', 'timeout'])
        self.assertEqual(self.rows(), [[first], []])
        self.assertFalse(self.app.vivo._queries)
        writer.write.assert_not_called()
        self.client.assert_not_called()

    async def stalled_selection(self, arrival, extra=()):
        # A searches just once (0..2.7 s). Allow at 1 s, so the last
        # observation at selection is 0.9 s and its lease ends at 15.9 s.
        for n in range(4):
            self.observe(n * 0.3)
        first, = self.rows()[-1]
        self.clock.return_value = 1
        pending = [(n * 0.3, QUERY, SOURCE) for n in range(4, 10)]
        pending.extend(extra)

        def advance(at):
            while pending and pending[0][0] <= at:
                self.observe(*pending.pop(0))
            self.clock.return_value = at
            self.assertEqual(self.rows(), [[first], []])
            self.assertEqual(self.progress(), ['waiting'])

        async def connect(server):
            advance(arrival)
            peer = Mock()
            peer.getsockname.return_value = (LINK.address, 10191)
            return peer, (IP, 45000)

        async def stalled(size):
            advance(arrival + 10)
            raise TimeoutError

        self.accept.side_effect = connect
        writer = Mock(wait_closed=AsyncMock())
        stream = SimpleNamespace(readexactly=stalled)
        self.enterContext(patch.object(asyncio, 'open_connection', return_value=(stream, writer)))
        await self.allow(first['id'])
        self.assertEqual(self.progress(), ['waiting', 'timeout'])
        self.udp.sendto.assert_called_once()
        self.assertEqual(self.udp.sendto.call_args.args[1], SOURCE)
        writer.write.assert_not_called()
        self.client.assert_not_called()
        return first

    async def test_single_burst_stays_consumed_at_11_5_seconds(self):
        first = await self.stalled_selection(1.5)
        self.assertEqual(self.rows(), [[first], []])

    async def test_single_burst_stays_consumed_at_16_seconds(self):
        first = await self.stalled_selection(6)
        self.assertEqual(self.rows(), [[first], []])

    async def check_second_phone(self, arrival):
        source = ('192.168.88.41', 2200)
        packet = QUERY.replace(b'abc123', b'abc456')
        burst = [(5 + n * 0.3, packet, source) for n in range(10)]
        first = await self.stalled_selection(arrival, burst)
        self.assertEqual([row['address'] for row in self.rows()[-1]], [source[0]])
        second, = self.rows()[-1]
        self.assertNotEqual(first['id'], second['id'])
        await self.allow(first['id'])
        self.assertEqual(self.progress()[-1], 'expired')
        # B's last query at 7.7 s controls its deadline, even when the
        # timeout falls on the other side of A's original expiry.
        self.clock.return_value = 22.699
        self.app.vivo._expire()
        self.assertEqual(self.rows(), [[first], [], [second]])
        self.clock.return_value = 22.7
        await self.allow(second['id'])
        self.assertEqual(self.progress()[-2:], ['expired', 'expired'])
        self.assertEqual(self.rows()[-1], [])
        self.udp.sendto.assert_called_once()
        self.client.assert_not_called()

    async def test_second_phone_survives_frame_timeout_at_11_5_seconds(self):
        await self.check_second_phone(1.5)

    async def test_only_second_phone_survives_frame_timeout_at_16_seconds(self):
        await self.check_second_phone(6)

    async def test_new_search_at_selected_deadline_needs_a_new_allow(self):
        first = await self.stalled_selection(6, [(15.9, QUERY, SOURCE)])
        fresh, = self.rows()[-1]
        self.assertNotEqual(first['id'], fresh['id'])
        await self.allow(first['id'])
        self.assertEqual(self.progress()[-1], 'expired')
        self.udp.sendto.assert_called_once()
        self.accept.side_effect = TimeoutError
        await self.allow(fresh['id'])
        self.assertEqual(self.progress()[-2:], ['waiting', 'timeout'])
        self.assertEqual(self.udp.sendto.call_count, 2)
        self.client.assert_not_called()

    async def test_changing_either_sender_or_address_starts_a_separate_search(self):
        other = ('192.168.88.41', 2200)
        changed = QUERY.replace(b'abc123', b'abc456')
        first = await self.stalled_selection(1.5, [(5, QUERY, other), (6, changed, SOURCE)])
        rows = self.rows()[-1]
        self.assertCountEqual([row['address'] for row in rows], [other[0], IP])
        self.assertNotIn(first['id'], [row['id'] for row in rows])

    async def test_new_allow_rechecks_the_route_before_responding(self):
        await self.missed_selection(lambda: self.observe(29))
        fresh, = self.rows()[-1]
        self.routes.return_value = []
        await self.allow(fresh['id'])
        self.assertEqual(self.progress()[-1], 'expired')
        self.udp.sendto.assert_called_once()
        self.client.assert_not_called()

    async def test_no_reprompt_for_expired_repeats_or_unrelated_traffic(self):
        def repeats():
            self.observe(15)
            self.observe(26, QUERY.replace(b'CONNECT_PC', b'OTHER'))
            self.observe(27, source=(IP, 2201))
            self.observe(28, source=('192.168.89.1', 2200))

        await self.missed_selection(repeats)
        self.assertEqual([len(rows) for rows in self.rows()], [1, 0])
        self.assertFalse(self.app.vivo._queries)
