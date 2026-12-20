# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic UDP and accepted TCP boundaries for unsequenced HBN discovery."""
import asyncio
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch

from test_huawei_discovery_legacy import HOST, LOCAL, mobile, runtime
from test_huawei_hbn_discovery import direct
from test_huawei_native_compat import record
from test_huawei_onehop import announce


class HbnIncoming(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.enterContext(patch.object(runtime, 'DISCOVERY_GRACE', .025))
        self.clock = self.enterContext(patch.object(runtime, 'time', Mock(monotonic=Mock(return_value=100.0))))
        self.engine = Mock(huawei_enabled=True, scan_enabled=True, discovering=False,
                           trusted_only=False, _observer_sleep=False, busy=False,
                           picker_token=None, session=None, brand_hints={}, reset=AsyncMock())
        self.engine.name = 'Fixture'
        self.emit = Mock()
        self.share = runtime.HuaweiRuntime(self.engine, self.emit)
        self.share.enabled, self.share.local = True, LOCAL
        self.share.listener, self.share.identity, self.share.port = object(), 'fixture', 23456
        self.share.receiver = Mock()
        self.share.loop = asyncio.get_running_loop()
        self.prepare = self.enterContext(patch.object(runtime.asyncio, 'to_thread', new_callable=AsyncMock))

    def opening(self, host=HOST):
        stream = Mock()
        stream.peer_address.return_value = host
        children = Mock()
        return self.share.receive(stream, children), stream, children

    def deliver(self, packet):
        self.share.datagram(record(packet))

    def rejections(self):
        return [call.kwargs for call in self.emit.call_args_list
                if call.kwargs.get('detail') == 'huawei_incoming_rejected']

    def assert_closed_without_offer(self, stream, children):
        stream.peer_address.assert_called_once_with()
        children.close.assert_called_once_with()
        self.prepare.assert_not_called()
        self.share.receiver.transfer.auth.read_frame.assert_not_called()
        self.share.receiver.inspect_offer.assert_not_called()
        self.engine.approve_receive.assert_not_called()
        self.assertIsNone(self.engine.session)
        self.assertFalse(self.share.visible_peers() or self.share.incoming_queries)

    async def test_query_then_tcp_only_correlates_source(self):
        self.deliver(announce(serviceData='port:33651,'))
        self.emit.reset_mock()
        transfer, stream, children = self.opening()
        await transfer
        self.assertEqual(self.rejections(), [
            {'detail': 'huawei_incoming_rejected', 'phase': 'huawei_hbn_no_tcp_route'}])
        self.assert_closed_without_offer(stream, children)

    async def test_tcp_then_addressed_non_correlates_without_picker(self):
        transfer, stream, children = self.opening()
        task = asyncio.create_task(transfer)
        await asyncio.sleep(0)
        self.deliver(direct(serviceData='port:33651,'))
        await task
        self.assertEqual(self.rejections(), [
            {'detail': 'huawei_incoming_rejected', 'phase': 'huawei_hbn_no_tcp_route'}])
        self.assert_closed_without_offer(stream, children)

    async def test_tcp_alone_wrong_source_and_wrong_destination_stay_unmatched(self):
        other_host = str(LOCAL.network.network_address + 4)
        self.deliver(announce())
        self.deliver(direct().replace(LOCAL.address.encode(), HOST.encode(), 1))
        for host in (other_host, HOST):
            if host == HOST:
                self.share._close_listener()
                self.share.listener = object()
                self.deliver(direct().replace(LOCAL.address.encode(), HOST.encode(), 1))
                self.deliver(mobile(mode=10, serviceData='', extendServiceData='summary:' + 'AB' * 20 + ',nbVer:9'))
            self.emit.reset_mock()
            transfer, stream, children = self.opening(host)
            await transfer
            self.assertEqual(self.rejections(), [
                {'detail': 'huawei_incoming_rejected', 'phase': 'undiscovered_peer'}])
            self.assert_closed_without_offer(stream, children)

    async def test_duplicate_and_listener_replacement_do_not_extend_correlation(self):
        raw = announce()
        self.deliver(raw)
        self.clock.monotonic.return_value += runtime.PEER_LIFETIME - 1
        self.deliver(raw)
        self.clock.monotonic.return_value += 1
        transfer, stream, children = self.opening()
        await transfer
        self.assertEqual(self.rejections()[-1]['phase'], 'undiscovered_peer')
        self.assert_closed_without_offer(stream, children)

        self.deliver(raw)
        self.share._close_listener()
        self.share.listener = object()
        transfer, stream, children = self.opening()
        await transfer
        self.assertEqual(self.rejections()[-1]['phase'], 'undiscovered_peer')
        self.assert_closed_without_offer(stream, children)

    async def test_public_visibility_revocation_retires_hbn_correlation(self):
        self.deliver(announce())
        self.engine.trusted_only = True
        self.share.sync_nearby_visibility()
        self.engine.trusted_only = False
        self.deliver(announce())
        transfer, stream, children = self.opening()
        await transfer
        self.assertEqual(self.rejections()[-1]['phase'], 'undiscovered_peer')
        self.assert_closed_without_offer(stream, children)

    async def test_independent_classic_route_can_still_enter_the_receiver(self):
        self.deliver(announce(serviceData='port:33651,'))
        self.deliver(mobile(mode=10, serviceData='port:2468,'))
        peer, = self.share._incoming_candidates(HOST)
        self.assertEqual(peer['port'], 2468)
        self.prepare.side_effect = OSError('fixture stops before staging')
        transfer, stream, children = self.opening()
        await transfer
        self.assertEqual(self.rejections(), [])
        stream.peer_address.assert_called_once_with()
        self.prepare.assert_awaited_once()
        children.close.assert_called_once_with()
        self.engine.approve_receive.assert_not_called()

    async def test_late_unsequenced_notice_does_not_displace_an_incoming_refresh(self):
        self.enterContext(patch.object(runtime, 'LEGACY_REFRESH_DELAY', .005))
        self.share.announce()
        service = 'port:2468,'
        self.deliver(announce(serviceData=service))
        plain = direct(serviceData=service)
        sequenced = direct(mode=10, seqNo=7, serviceData=service)
        self.assertFalse(self.share._incoming_candidates(HOST))
        self.prepare.side_effect = OSError('fixture stops before staging')

        def after_search(event, **fields):
            self.emit(event, **fields)
            if fields.get('detail') == 'huawei_legacy_query_seq':
                self.deliver(sequenced)
                self.deliver(plain)

        with patch.object(self.share, 'emit', after_search):
            transfer, _, children = self.opening()
            await transfer
            self.prepare.assert_awaited_once()
            self.emit.assert_any_call('diagnostic', detail='huawei_peer_discovered', phase='receive')
            self.assertEqual(self.rejections(), [])
            children.close.assert_called_once_with()
            self.assertFalse(self.share.visible_peers() or self.share.incoming_queries)

            self.prepare.reset_mock()
            self.clock.monotonic.return_value += 4
            transfer, stream, children = self.opening()
            await transfer
            self.assertEqual(self.rejections()[-1]['phase'], 'huawei_hbn_no_tcp_route')
            self.assert_closed_without_offer(stream, children)
