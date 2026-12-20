# SPDX-License-Identifier: GPL-3.0-only
"""Incoming discovery with a synthetic phone and no network transport."""
import asyncio
import base64
import json
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from test_huawei_discovery_legacy import HOST, LOCAL, mobile
from test_huawei_native_compat import record
from test_huawei_onehop import announce
from test_huawei_runtime import packet
import huawei_runtime as runtime


class IncomingRefresh(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.engine = Mock(huawei_enabled=True, scan_enabled=True, discovering=False,
                           trusted_only=False, _observer_sleep=False, busy=False,
                           picker_token=None, session=None, brand_hints={},
                           destination=self.enterContext(tempfile.TemporaryDirectory()))
        self.engine.name = 'Fixture'
        self.engine.reset = AsyncMock()
        self.loop = asyncio.get_running_loop()
        self.share = runtime.HuaweiRuntime(self.engine, self.emit)
        self.share.enabled, self.share.local = True, LOCAL
        self.share.listener, self.share.port, self.share.identity = object(), 23456, 'fixture'
        self.share.receiver = Mock()
        self.read = self.share.receiver.transfer.auth.read_frame
        self.read.side_effect = EOFError
        self.replies = []
        self.queries = []
        self.facts = []
        self.share.announce()

    def emit(self, event, **fields):
        if event == 'diagnostic':
            self.facts.append((fields['detail'], fields.get('phase')))
        if event != 'huawei_datagram':
            return
        raw = base64.b64decode(fields['data'])
        if b'device_discover\xff' not in raw:
            return
        body = json.loads(raw.split(b'device_discover\xff', 1)[1].rstrip(b'\0'))
        if body['mode'] != 1:
            return
        self.queries.append((fields['host'], body))
        if body['bType'] == 0:
            for reply in self.replies:
                self.loop.call_soon(self.share.datagram, reply)

    def open_stream(self, host=HOST):
        stream = Mock()
        stream.peer_address.return_value = host
        children = Mock()
        task = asyncio.create_task(self.share.receive(stream, children))
        self.addAsyncCleanup(self.cleanup_stream, task)
        return task, stream, children

    async def cleanup_stream(self, task):
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def legacy_reply(self, **changes):
        return record(b'\x50' + mobile(**({'mode': 10, 'seqNo': 7} | changes))[1:])

    async def test_tcp_first_recovers_only_after_sequenced_legacy_broadcast(self):
        self.replies = [self.legacy_reply()]
        task, stream, children = self.open_stream()
        await asyncio.sleep(0)
        self.read.assert_not_called()
        await task
        self.assertEqual([body['bType'] for _, body in self.queries], [3, 0], self.facts)
        destination, query = self.queries[-1]
        self.assertEqual(destination, 'broadcast')
        self.assertIn(query['seqNo'], range(65536))
        self.read.assert_called_once_with(stream, 4)
        children.close.assert_called_once()
        self.assertIn(('huawei_legacy_query_seq', 'discovery'), self.facts)
        self.assertIn(('huawei_peer_discovered', 'receive'), self.facts)
        self.assertFalse(self.share.peers or self.share.incoming_queries)
        self.share.receiver.inspect_offer.assert_not_called()
        self.engine.publish_peers.assert_not_called()

    async def test_existing_current_candidate_and_passive_query_need_no_legacy_refresh(self):
        self.share.datagram(record(packet()))
        task, stream, _ = self.open_stream()
        await task
        self.read.assert_called_once_with(stream, 4)
        self.assertEqual(self.queries, [])

        self.share.peers.clear()
        self.read.reset_mock()
        task, stream, _ = self.open_stream()
        await asyncio.sleep(0)
        self.share.datagram(record(mobile(serviceData='')))
        await task
        self.read.assert_called_once_with(stream, 4)
        self.assertEqual([body['bType'] for _, body in self.queries], [3])
        self.assertNotIn(('huawei_peer_discovered', 'receive'), self.facts)

    async def test_rate_limit_is_shared_between_hosts_and_copies_cannot_match_twice(self):
        offset = 0
        self.enterContext(patch.object(runtime, 'time', Mock(monotonic=lambda: self.loop.time() + offset)))
        self.replies = [self.legacy_reply()]
        task, _, _ = self.open_stream()
        await task
        self.read.assert_called_once()
        self.read.reset_mock()

        other = str(LOCAL.network.network_address + 4)
        task, _, _ = self.open_stream(other)
        await task
        self.assertEqual([body['bType'] for _, body in self.queries], [3, 0])
        self.read.assert_not_called()

        offset += 3
        task, _, _ = self.open_stream()
        await task
        self.assertEqual([body['bType'] for _, body in self.queries], [3, 0, 3, 0])
        self.read.assert_not_called()
        self.assertFalse(self.share.peers or self.share.incoming_queries)

    async def test_hbn_only_portless_invalid_and_other_host_replies_do_not_match(self):
        other = str(LOCAL.network.network_address + 4)
        wrong_host = self.legacy_reply(wlanIp=other)
        wrong_host['host'] = other
        hbn = record(b'\x50' + announce(mode=0, serviceData='port:23457,')[1:])
        wrong_destination = b'\x50' + mobile(mode=10, seqNo=8)[1:]
        wrong_destination = record(wrong_destination.replace(LOCAL.address.encode(), HOST.encode(), 1))
        self.replies = [hbn, wrong_host, self.legacy_reply(serviceData=''),
                        self.legacy_reply(serviceData='port:0,'), wrong_destination]
        task, _, _ = self.open_stream()
        await task
        self.read.assert_not_called()
        self.assertFalse(self.share._incoming_candidates(HOST))
        self.assertIn(('huawei_incoming_rejected', 'huawei_hbn_no_tcp_route'), self.facts)

    async def test_recent_hbn_notice_constrains_identity_without_creating_candidate(self):
        self.share.datagram(record(announce(deviceId='different synthetic route')))
        self.assertFalse(self.share._incoming_candidates(HOST))
        self.replies = [self.legacy_reply()]
        task, _, _ = self.open_stream()
        await task
        self.read.assert_not_called()
        self.assertFalse(self.share._incoming_candidates(HOST))

    async def test_conflicting_legacy_replies_cannot_select_a_port(self):
        self.replies = [self.legacy_reply(), self.legacy_reply(seqNo=8, serviceData='port:23457,')]
        task, _, _ = self.open_stream()
        await task
        self.read.assert_not_called()
        self.assertFalse(self.share._incoming_candidates(HOST))

    async def test_later_conflicting_route_within_grace_cancels_refresh(self):
        self.replies = [self.legacy_reply()]
        other = self.legacy_reply(seqNo=8, deviceId=json.dumps({'UDID': 'other-fixture'}))

        def emit(event, **fields):
            self.emit(event, **fields)
            if fields.get('detail') == 'huawei_legacy_query_seq':
                handle = self.loop.call_later(.02, self.share.datagram, other)
                self.addCleanup(handle.cancel)

        with patch.object(self.share, 'emit', emit):
            task, _, _ = self.open_stream()
            await task
        self.read.assert_not_called()

    async def test_republishing_does_not_restore_a_revoked_refresh(self):
        self.replies = [self.legacy_reply()]

        def pause_and_republish():
            with patch.object(self.engine, 'trusted_only', True):
                self.share.sync_nearby_visibility()
            self.share.announce()

        def emit(event, **fields):
            self.emit(event, **fields)
            if fields.get('detail') == 'huawei_legacy_query_seq':
                self.loop.call_soon(pause_and_republish)

        with patch.object(self.share, 'emit', emit):
            task, _, _ = self.open_stream()
            await task
        self.read.assert_not_called()

    async def test_passive_discovery_still_wins_during_a_refresh(self):
        self.replies = [self.legacy_reply()]

        def emit(event, **fields):
            self.emit(event, **fields)
            if fields.get('detail') == 'huawei_legacy_query_seq':
                query = record(mobile(serviceData=''))
                self.loop.call_soon(self.share.datagram, query)

        with patch.object(self.share, 'emit', emit):
            task, stream, _ = self.open_stream()
            await task
        self.read.assert_called_once_with(stream, 4)
        self.assertNotIn(('huawei_peer_discovered', 'receive'), self.facts)

    async def test_publication_and_feature_guards(self):
        for obj, attr, value in (
                (sys, '_androp_vendor_beta', False),
                (self.share, 'awaiting_enabled', True),
                (self.share, 'listener', None),
                (self.share, '_nearby_publish_at', float('-inf')),
                (self.share, 'legacy_announcement', runtime.time.monotonic() - runtime.PEER_LIFETIME),
                (self.engine, 'huawei_enabled', False),
                (self.engine, 'scan_enabled', False),
                (self.engine, 'trusted_only', True),
                (self.engine, '_observer_sleep', True),
                (self.engine, 'busy', True)):
            with self.subTest(attr=attr), patch.object(obj, attr, value):
                self.queries.clear()
                self.share._nearby_check_at = float('-inf')
                task, _, _ = self.open_stream()
                await task
                self.assertFalse(any(body['bType'] == 0 for _, body in self.queries))
                self.read.assert_not_called()

    async def test_visibility_revocation_and_late_reply_do_not_complete_refresh(self):
        offset = 0
        self.enterContext(patch.object(runtime, 'time', Mock(monotonic=lambda: self.loop.time() + offset)))
        for revoke in ('trusted_only', 'deadline'):
            with self.subTest(revoke=revoke):
                self.share.announce()
                self.queries.clear()
                self.replies = [self.legacy_reply(seqNo=len(self.facts))]
                def emit(event, **fields):
                    nonlocal offset
                    self.emit(event, **fields)
                    if fields.get('detail') == 'huawei_legacy_query_seq':
                        if revoke == 'deadline':
                            offset += runtime.DISCOVERY_GRACE
                        else:
                            self.engine.trusted_only = True

                with patch.object(self.share, 'emit', emit):
                    task, _, _ = self.open_stream()
                    await task
                self.assertEqual([body['bType'] for _, body in self.queries], [3, 0])
                self.read.assert_not_called()
                self.assertFalse(self.share._incoming_candidates(HOST))
                self.engine.trusted_only = False
                offset += 4
