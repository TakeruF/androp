# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic picker to PC Suite decision, including the actual stream protocol."""
import asyncio
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import engine
from native_discovery import NativeDiscovery
from test_vivo_connbase import PC, SUITE, fixture
from test_vivo_native import LINK, SOURCE, mobile_reply
from vivo_connbase import pc_connection_request
import vivo_native
import vivo_request


class OutgoingHandoff(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.events = []
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.enterContext(patch.object(engine, 'Keys', object))
        self.enterContext(patch.object(Path, 'home', return_value=Path(__file__).parent))
        self.enterContext(patch.object(engine, 'emit', lambda name, **data: self.events.append((name, data))))
        self.app = engine.Engine()
        self.app.native_discovery = NativeDiscovery(self.app, engine.emit)
        self.enterContext(patch.object(self.app.native_discovery, '_set'))
        self.app._observe_enabled = True
        self.addCleanup(self.app.vivo._reset_targets)
        self.loop = asyncio.get_running_loop()
        self.enterContext(patch.object(asyncio, 'to_thread', self.route))
        self.enterContext(patch.object(vivo_request, 'socket'))
        self.enterContext(patch.object(vivo_request, 'bind_interface'))
        sock = vivo_request.socket.socket.return_value
        sock.getsockname.return_value = (LINK.address, 43210)
        sock.getpeername.return_value = (SOURCE[0], 10191)
        self.connect = self.enterContext(patch.object(self.loop, 'sock_connect', new_callable=AsyncMock))
        self.enterContext(patch.object(self.loop, 'create_connection', self.attach))
        self.protocol = None
        self.early = b''
        self.after = b''
        self.reply = fixture(service_id=SUITE, bytes=[1])

    async def attach(self, factory, *args, **kwargs):
        self.protocol = factory()
        self.transport = Mock()
        self.transport.is_closing.side_effect = lambda: self.transport.close.called
        self.transport.get_extra_info.return_value = None
        self.transport.close.side_effect = lambda: self.protocol.connection_lost(None)
        self.transport.write.side_effect = self.respond
        self.protocol.connection_made(self.transport)
        return self.transport, self.protocol

    def respond(self, data):
        if self.after:
            self.protocol.data_received(self.after[:1])
            self.loop.call_soon(self.protocol.data_received, self.after[1:])

    async def route(self, fn):
        self.assertIs(fn, vivo_native.interfaces)
        if self.protocol and not self.transport.write.called and self.early:
            # TCP is open but the selected route is still being checked.
            self.protocol.data_received(self.early)
        await asyncio.sleep(0)
        return [LINK]

    async def select(self):
        self.protocol = None
        await self.app.command(dict(command='scan', value=False))
        await self.app.command(dict(command='scan', value=True))
        packet = mobile_reply(services=SUITE)
        with patch.object(self.loop, 'sock_recvfrom', side_effect=[(packet, SOURCE), TimeoutError]):
            with self.assertRaises(TimeoutError):
                await self.app.vivo._collect(object(), self.app._picker_search(), LINK, [LINK], PC)
        peers = [data for name, data in self.events if name == 'peers'][-1]
        self.assertFalse(peers['peers'])
        row, = peers['vivo_requests']
        self.events.clear()
        return dict(command='vivo_request', id=row['id'], confirmed=True, attempt='a' * 32)

    def codes(self):
        return [data['code'] for name, data in self.events if name == 'vivo_request_status']

    async def test_decision_already_received_during_route_check_cannot_answer_new_request(self):
        cmd = await self.select()
        self.connect.assert_not_called()
        self.early = self.reply
        await self.app.command(cmd)
        self.assertEqual(self.codes(), ['connecting', 'unexpected'])
        self.transport.write.assert_not_called()
        self.transport.close.assert_called_once()
        self.assertIsNone(self.app.vivo_requester.job)
        self.assertFalse(self.app.vivo.rows())
        await self.app.command(cmd)
        self.assertEqual(self.codes()[-1], 'expired')
        self.connect.assert_awaited_once()

    async def test_first_byte_before_write_invalidates_the_whole_frame_then_fresh_selection_works(self):
        cmd = await self.select()
        self.early, self.after = self.reply[:1], self.reply[1:]
        await self.app.command(cmd)
        self.assertEqual(self.codes(), ['connecting', 'unexpected'])
        self.transport.write.assert_not_called()
        self.transport.close.assert_called_once()

        fresh = await self.select()
        self.assertNotEqual(cmd['id'], fresh['id'])
        self.early, self.after = b'', fixture(service_id=SUITE, bytes=[2])
        await self.app.command(fresh | dict(attempt='b' * 32))
        self.assertEqual(self.codes(), ['connecting', 'sent', 'declined'])
        self.transport.write.assert_called_once_with(pc_connection_request(PC))
        self.transport.close.assert_called_once()
        self.assertEqual(self.connect.await_count, 2)

    async def test_immediate_split_decision_after_write_is_still_valid(self):
        cmd = await self.select()
        self.after = self.reply
        await self.app.command(cmd)
        self.assertEqual(self.codes(), ['connecting', 'sent', 'accepted'])
        self.transport.write.assert_called_once_with(pc_connection_request(PC))
        self.transport.close.assert_called_once()
        self.assertFalse(self.app.busy or self.app.trusted_ids or self.app.decisions)
        self.assertFalse(any(name in ('transfer', 'error') for name, _ in self.events))
