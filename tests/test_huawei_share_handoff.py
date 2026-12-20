# SPDX-License-Identifier: GPL-3.0-only
"""Delayed ordinary Share searches at the discovery / TCP handoff. No LAN traffic."""
import asyncio
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from test_huawei_discovery_legacy import HOST, LOCAL, mobile, runtime
from test_huawei_hbn_discovery import direct, with_mid
from test_huawei_native_compat import record
from test_huawei_onehop import START, announce


class ShareHandoff(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.now = self.enterContext(patch.object(runtime, 'time')).monotonic
        self.engine = Mock(huawei_enabled=True, scan_enabled=True, discovering=True, busy=False,
                           trusted_only=False, _observer_sleep=False, brand_hints={}, picker_token=object(),
                           session=None, reset=AsyncMock())
        self.engine.name = 'Mac'
        self.share = runtime.HuaweiRuntime(self.engine, Mock())
        self.share.enabled, self.share.local = True, LOCAL
        self.share.listener, self.share.identity, self.share.port = Mock(), 'fixture', 12345
        self.send = self.enterContext(patch.object(self.share, 'send_datagram'))
        self.search = with_mid(mobile(serviceData='port:4444,'), 1)

    def deliver(self, at, packet):
        self.now.return_value = at
        self.send.reset_mock()
        self.share.datagram(record(packet))

    def test_delayed_search_does_not_reverse_a_direct_port_change(self):
        for i, reply in enumerate((mobile(mode=10, serviceData='port:2468,'),
                                   direct(seqNo=0, serviceData='port:2468,'))):
            with self.subTest(header=reply[:2]):
                start = i * 20
                self.deliver(start, self.search)
                self.deliver(start + 1, with_mid(reply, 2))
                target, = self.share.visible_peers()
                self.deliver(start + 3, self.search)
                route, = self.share._incoming_candidates(HOST)
                self.assertEqual((route['id'], route['port'], route['last']), (target['id'], 2468, start + 1))
                self.send.assert_not_called()
                self.now.return_value = start + 11
                self.assertFalse(self.share.visible_peers())

    def test_search_seen_under_current_route_cannot_overwrite_promoted_reply(self):
        self.deliver(10, mobile(mode=0, bType=5, serviceData='port:2468,'))
        self.deliver(14, self.search)
        self.deliver(15, with_mid(mobile(mode=0, serviceData='port:2468,'), 2))
        self.deliver(20, self.search)
        route, = self.share._incoming_candidates(HOST)
        self.assertEqual((route['port'], route['last']), (2468, 15))
        self.deliver(21, with_mid(self.search, 3))  # A genuinely new standalone search.
        route, = self.share._incoming_candidates(HOST)
        self.assertEqual((route['port'], route['last']), (4444, 21))

    async def test_old_search_during_tcp_grace_cannot_displace_onehop_or_wake_the_stream(self):
        self.deliver(10, mobile(mode=0, bType=5, serviceData='port:2468,'))
        self.deliver(15, self.search)  # The current route wins. No independent direct reply.
        self.deliver(19, announce(deviceId='B', serviceData='port:33651,'))
        self.now.return_value = 20
        self.engine.destination = self.enterContext(tempfile.TemporaryDirectory())
        stream = Mock()
        stream.peer_address.return_value = HOST
        self.share.receiver = Mock()
        read = self.share.receiver.transfer.auth.read_frame
        read.side_effect = EOFError
        task = asyncio.create_task(self.share.receive(stream, runtime.Processes()))
        await asyncio.sleep(0)
        waiting = self.share._awaiting_discovery
        self.deliver(20.01, self.search)
        woke_on_copy = waiting.event.is_set()
        self.deliver(20.02, with_mid(START.post('B', LOCAL.address), 7))
        receipt = self.send.call_args
        self.deliver(20.03, with_mid(mobile(mode=0, deviceId='B', serviceData='port:7777,'), 8))
        await task
        self.assertFalse(woke_on_copy)
        self.assertEqual(receipt.args, (HOST, b'\x60\x41\x00\x07'))
        route, = self.share._incoming_candidates(HOST)
        self.assertEqual((route['port'], route['last']), (7777, 20.03))
        read.assert_called_once_with(stream, 4)
        self.share.receiver.inspect_offer.assert_not_called()
        self.engine.complete_received_files.assert_not_called()
        self.assertIsNone(self.share.active)

    async def test_copy_alone_cannot_open_tcp_after_original_lease(self):
        self.deliver(10, self.search)
        self.deliver(19, self.search)
        self.now.return_value = 20
        self.engine.destination = self.enterContext(tempfile.TemporaryDirectory())
        stream = Mock()
        stream.peer_address.return_value = HOST
        self.share.receiver = Mock()
        read = self.share.receiver.transfer.auth.read_frame
        read.side_effect = EOFError
        with patch.object(runtime, 'DISCOVERY_GRACE', .01):
            task = asyncio.create_task(self.share.receive(stream, runtime.Processes()))
            await asyncio.sleep(0)
            self.deliver(20.001, self.search)
            await task
        read.assert_not_called()
        self.share.emit.assert_any_call('diagnostic', detail='huawei_incoming_rejected', phase='undiscovered_peer')
        self.share.receiver.inspect_offer.assert_not_called()
        self.engine.complete_received_files.assert_not_called()
        self.assertFalse(self.share._incoming_candidates(HOST))

    def test_copy_cannot_restart_a_retry_retired_by_hbn(self):
        self.deliver(10, self.search)
        self.deliver(11, announce(deviceId='B', serviceData='port:33651,'))
        self.deliver(13, self.search)
        self.send.assert_not_called()
        self.assertFalse(self.share._legacy_pending)
        route, = self.share._incoming_candidates(HOST)
        self.assertEqual((route['port'], route['last']), (4444, 10))

    def test_same_mid_new_body_and_later_reuse_are_independent(self):
        self.deliver(10, self.search)
        self.deliver(11, with_mid(mobile(serviceData='port:5555,'), 1))
        self.deliver(12, self.search)
        route, = self.share._incoming_candidates(HOST)
        self.assertEqual((route['port'], route['last']), (5555, 11))
        self.deliver(22, self.search)
        route, = self.share._incoming_candidates(HOST)
        self.assertEqual((route['port'], route['last']), (4444, 22))

    def test_active_search_can_be_answered_again_without_renewing_its_port(self):
        self.deliver(10, self.search)
        self.deliver(12.1, self.search)
        self.send.assert_called_once()
        self.assertEqual(self.send.call_args.args[1][:2], b'\x40\x02')
        self.now.return_value = 20
        self.assertFalse(self.share._incoming_candidates(HOST))
