# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic HBN discovery and lost CoAP receipts at the production adapter."""
import asyncio
import base64
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from test_huawei_hbn_discovery import HOST, LOCAL, direct, with_mid, runtime
from test_huawei_native_compat import record
from test_huawei_onehop import ID, OK, START, announce
import huawei_onehop as wire


class ReceiptHandoff(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.clock = self.enterContext(patch.object(runtime, 'time')).monotonic
        self.engine = Mock(huawei_enabled=True, scan_enabled=True, discovering=False, brand_hints={},
                           trusted_only=False, busy=False, _observer_sleep=False, picker_token=object())
        self.engine.name = 'anDrop'
        self.share = runtime.HuaweiRuntime(self.engine, Mock())
        self.share.local, self.share.enabled = LOCAL, True
        self.share.listener, self.share.identity, self.share.port = Mock(), 'A' * 64, 12345

    def deliver(self, raw, at, host=HOST):
        self.clock.return_value = at
        self.share.emit.reset_mock()
        self.share.datagram(record(raw, host))
        return [(c.kwargs['host'], base64.b64decode(c.kwargs['data']))
                for c in self.share.emit.call_args_list if c.args == ('huawei_datagram',)]

    def test_lost_receipts_retry_only_the_ack_and_never_wake_tcp(self):
        self.share._awaiting_discovery = runtime._DiscoveryWait(HOST, Mock())
        protected = wire.Control(wire.SERVER, 'opaque-fixture', 'fixture')
        for mid, (control, token) in enumerate(((protected, b''), (START, b'ab'), (OK, b'12345678'))):
            with self.subTest(mid=mid):
                start = mid * 5
                self.assertEqual(self.deliver(with_mid(announce(), mid), start)[0][1][:2], b'\x50\x02')
                request = with_mid(control.post(ID, LOCAL.address, token), mid)
                ack = bytes((0x60 + len(token), 0x41, 0, mid)) + token
                # Discard each emitted ACK. Only the peer sends another CON.
                for offset, due in ((0, True), (.1, False), (1.1, True), (1.11, False),
                                    (3.3, True), (3.31, False), (4, False)):
                    sent = self.deliver(request, start + offset)
                    self.assertEqual(sent, [(HOST, ack)] if due else [])
                self.assertEqual(self.deliver(ack, start + 4), [])
        self.share._awaiting_discovery.event.set.assert_not_called()
        self.assertIsNone(self.share._awaiting_discovery.response)
        self.assertEqual(self.share._incoming_candidates(HOST), [])
        self.assertFalse(self.share.peers or self.share.active or self.share.senders)
        self.engine.launch.assert_not_called()

    def test_fresh_discovery_mid_on_live_route_preserves_only_remaining_retries(self):
        for picker in (False, True):
            with self.subTest(picker=picker):
                start = 20 if picker else 0
                if picker:
                    self.engine.discovering = True
                    self.clock.return_value = start
                    self.share.announce()
                discovery = direct() if picker else announce()
                self.deliver(with_mid(discovery, 10), start)
                request = with_mid(START.post(ID, LOCAL.address, b'ab'), 5)
                ack = [(HOST, b'\x62\x41\x00\x05ab')]
                self.assertEqual(self.deliver(request, start), ack)
                # Fresh searches have distinct MIDs even on the same clock tick.
                self.deliver(with_mid(discovery, 11), start)
                first = self.deliver(request, start + 1.1)
                self.deliver(with_mid(discovery, 12), start + 1.11)
                duplicate = self.deliver(request, start + 1.15)
                second = self.deliver(request, start + 3.3)
                self.assertEqual((first, duplicate, second), (ack, [], ack))
                self.assertEqual(self.deliver(request, start + 3.4), [])
                self.assertFalse(self.share._incoming_candidates(HOST))

    def test_republication_cannot_revive_old_mid_even_on_the_same_tick(self):
        self.deliver(with_mid(announce(), 10), 0)
        request = with_mid(START.post(ID, LOCAL.address), 5)
        self.assertTrue(self.deliver(request, 0))
        with patch.object(self.engine, 'trusted_only', True):
            self.share.sync_nearby_visibility()
        self.deliver(with_mid(announce(), 11), 0)
        self.assertEqual(self.deliver(request, 1.1), [])
        self.assertTrue(self.deliver(with_mid(request, 6), 1.1))
        self.assertEqual(self.deliver(request, 3.3), [])
        self.deliver(with_mid(announce(), 12), 9)
        self.assertTrue(self.deliver(request, runtime.PEER_LIFETIME))

    def test_expired_route_reobserved_during_retry_window_is_a_new_generation(self):
        self.deliver(with_mid(announce(), 10), 0)
        request = with_mid(START.post(ID, LOCAL.address), 5)
        self.assertTrue(self.deliver(request, runtime.PEER_LIFETIME - 1))
        self.deliver(with_mid(announce(), 11), runtime.PEER_LIFETIME)
        self.assertEqual(self.deliver(request, runtime.PEER_LIFETIME), [])
        self.assertTrue(self.deliver(with_mid(request, 6), runtime.PEER_LIFETIME))

    def test_closing_picker_keeps_only_the_original_public_lifetime(self):
        self.deliver(announce(), 0)
        request = with_mid(START.post(ID, LOCAL.address), 5)
        ack = [(HOST, b'\x60\x41\x00\x05')]
        self.assertEqual(self.deliver(request, 7), ack)
        self.engine.discovering = True
        self.share.announce()
        self.deliver(direct(), 7.5)
        self.engine.discovering = False
        self.share.sync_nearby_visibility()
        self.assertEqual(self.deliver(request, 8.1), ack)
        self.assertEqual(self.deliver(request, 10.3), [])

    async def test_only_later_pc_discovery_wakes_tcp_after_a_retry(self):
        self.deliver(with_mid(announce(), 10), 0)
        request = with_mid(OK.post(ID, LOCAL.address), 42)
        ack = [(HOST, b'\x60\x41\x00\x2a')]
        self.assertEqual(self.deliver(request, 0), ack)
        self.engine.destination = self.enterContext(tempfile.TemporaryDirectory())
        self.engine.reset = AsyncMock()
        self.share.receiver = Mock()
        read = self.share.receiver.transfer.auth.read_frame
        read.side_effect = EOFError
        stream = Mock()
        stream.peer_address.return_value = HOST
        self.deliver(with_mid(announce(), 11), .5)
        self.clock.return_value = 1  # Both datagrams arrive within the TCP grace period.
        task = asyncio.create_task(self.share.receive(stream, runtime.Processes()))
        await asyncio.sleep(0)
        waiting = self.share._awaiting_discovery
        retry = self.deliver(request, 1.1)
        self.assertFalse(waiting.event.is_set())
        self.assertIsNone(waiting.response)
        read.assert_not_called()
        pc = with_mid(announce(mode=0, serviceData='port:2468,'), 12)
        self.assertEqual(self.deliver(pc, 1.2), [(HOST, b'\x60\x00\x00\x0c')])
        self.assertTrue(waiting.event.is_set())
        await task
        self.assertEqual(retry, ack)
        read.assert_called_once_with(stream, 4)
        self.share.receiver.inspect_offer.assert_not_called()
        self.engine.complete_received_files.assert_not_called()
        self.assertIsNone(self.share._awaiting_discovery)
        self.assertIsNone(self.share.active)

    async def test_receipt_during_tcp_grace_ends_as_undiscovered_without_reading(self):
        for correlated in (False, True):
            with self.subTest(hbn_record=correlated):
                self.share = runtime.HuaweiRuntime(self.engine, Mock())
                self.share.local, self.share.enabled = LOCAL, True
                self.share.listener, self.share.identity, self.share.port = Mock(), 'A' * 64, 12345
                self.deliver(announce(serviceData='port:33651,'), 0)
                if not correlated:
                    # Preserve the original undiscovered-peer control while
                    # leaving the OneHop route and receipt unchanged.
                    self.share._hbn_discoveries.clear()
                request = with_mid(OK.post(ID, LOCAL.address), 42)
                ack = [(HOST, b'\x60\x41\x00\x2a')]
                self.assertEqual(self.deliver(request, 0), ack)
                stream = Mock()
                stream.peer_address.return_value = HOST
                children = runtime.Processes()
                children.append(stream)
                self.share.receiver = Mock()
                with patch.object(runtime, 'DISCOVERY_GRACE', .01):
                    task = asyncio.create_task(self.share.receive(stream, children))
                    await asyncio.sleep(0)
                    waiting = self.share._awaiting_discovery
                    self.assertEqual(self.deliver(request, 1.1), ack)
                    self.assertFalse(waiting.event.is_set())
                    await task
                phase = 'huawei_hbn_no_tcp_route' if correlated else 'undiscovered_peer'
                self.share.emit.assert_any_call('diagnostic', detail='huawei_incoming_rejected', phase=phase)
                self.share.receiver.transfer.auth.read_frame.assert_not_called()
                self.share.receiver.inspect_offer.assert_not_called()
                self.assertTrue(children.stopped.is_set())
                self.assertIsNone(self.share._awaiting_discovery)
                self.assertIsNone(self.share.active)

    def test_retry_cannot_spend_another_slot_or_renew_the_original_budget(self):
        gate = wire.Receiver(10)
        route = wire.route_id(HOST, ID)
        gate.observe(HOST, route, 0)
        frame = wire.encode_frame(wire.SHARE, ID, OK.encode())
        def receive(mid, at, local=LOCAL.address):
            return gate.receive(HOST, local, b'\x40\x02\0' + bytes([mid]), frame, at)
        for mid in range(64):
            self.assertEqual(receive(mid, 0)[0], 'huawei_onehop_reply')
        repeated = 'huawei_onehop_repeated'
        self.assertEqual(receive(0, 1, '192.168.30.9'), (repeated, None))
        self.assertEqual(receive(0, 1.2), (repeated, b'\x60\x41\0\0'))
        self.assertEqual(receive(1, 1.21), (repeated, None))
        self.assertEqual(receive(1, 2.99), (repeated, None))
        self.assertEqual(receive(0, 3.6), (repeated, b'\x60\x41\0\0'))
        self.assertEqual(receive(1, 3.61), (repeated, None))
        self.assertEqual(receive(64, 9.99), ('huawei_onehop_limited', None))
        gate.observe(HOST, route, 10)
        self.assertEqual(receive(0, 10)[0], 'huawei_onehop_reply')

    def test_same_mid_cannot_rebind_token_control_or_sender_or_consume_retry(self):
        self.deliver(announce(), 0)
        request = with_mid(START.post(ID, LOCAL.address, b'ab'), 65535)
        ack = [(HOST, b'\x62\x41\xff\xffab')]
        self.assertEqual(self.deliver(request, 0), ack)
        for changed in (START.post(ID, LOCAL.address, b'cd'), OK.post(ID, LOCAL.address, b'ab'),
                        START.post('other', LOCAL.address, b'ab'), request[:-1]):
            self.assertEqual(self.deliver(with_mid(changed, 65535), 1), [])
        self.assertEqual(self.deliver(request, 1, '192.168.30.4'), [])
        self.assertEqual(self.deliver(request, 1), ack)
        self.assertEqual(self.deliver(request, 3), ack)
        self.assertEqual(len(self.share._onehop._received), 1)

    def test_second_retry_can_arrive_alone_but_cannot_extend_discovery(self):
        self.deliver(announce(), 0)
        request = with_mid(START.post(ID, LOCAL.address), 7)
        ack = [(HOST, b'\x60\x41\x00\x07')]
        self.assertEqual(self.deliver(request, 6), ack)
        self.assertEqual(self.deliver(request, 9.6), ack)
        self.assertEqual(self.deliver(with_mid(request, 8), runtime.PEER_LIFETIME), [])
        self.assertEqual(self.deliver(request, runtime.PEER_LIFETIME), [])

    def test_retry_requires_the_original_live_route(self):
        request = with_mid(START.post(ID, LOCAL.address), 7)
        self.deliver(announce(), 0)
        self.assertTrue(self.deliver(request, 0))
        self.deliver(announce(deviceId='other'), .5)
        self.assertEqual(self.deliver(request, 1), [])
        self.assertEqual(self.deliver(request, 3), [])
        self.share._close_listener()
        self.share.listener = Mock()
        self.assertEqual(self.deliver(request, 3.1), [])

    def test_new_picker_even_at_same_timestamp_cannot_replay_prior_receipt(self):
        self.engine.discovering = True
        self.clock.return_value = 0
        self.share.announce()
        self.deliver(direct(), 0)
        request = with_mid(START.post(ID, LOCAL.address), 5)
        self.assertTrue(self.deliver(request, 0))
        self.engine.picker_token = object()
        self.share.announce()
        self.deliver(with_mid(direct(), 1), 0)
        self.assertTrue(self.share.onehop_visible())
        self.assertEqual(self.deliver(request, 1), [])
        self.assertTrue(self.deliver(with_mid(request, 6), 1))
        self.engine.trusted_only = True
        self.assertEqual(self.deliver(with_mid(request, 6), 2), [])
        self.engine.trusted_only = False
        self.assertEqual(self.deliver(with_mid(request, 6), 4), [])
