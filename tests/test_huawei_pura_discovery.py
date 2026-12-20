# SPDX-License-Identifier: GPL-3.0-only
"""Pura 70 (ADY-AL10, 7.0.0.130 SP6) discovery shapes, offline.

Addresses, IDs, names, ports, sequence values, summary contents, remaining
capability bits and times are synthetic. Matching legacy and current ports
in the discovery tests are a test assumption.
"""
import asyncio
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from test_huawei_discovery_legacy import Engine, HOST, LOCAL, mobile, runtime
from test_huawei_hbn_discovery import with_mid
from test_huawei_native_compat import active_sender_reply, record
from test_huawei_onehop import EXT, ID, wire


# Addressed mode 1 without coapUri. Only legacy NON carried SHARE in h6d/e.
# Both legacy NON and current CON carried SHARE in h6public1/2.
def legacy(*, port=2468, **fields):
    raw = active_sender_reply(bType=0, devicename='Legacy', serviceData=f'port:{port},',
                              extendServiceData=EXT, **fields)
    return b'\x50' + raw[1:]


def current(capability):
    return with_mid(active_sender_reply(bType=5, devicename='Current', serviceData='port:2468,',
                                        extendServiceData=EXT, capabilityBitmap=[capability], seqNo=8), 42)


NON = legacy(seqNo=7)
CON = current(0)
CON_SHARE = current(256)


class PuraDiscovery(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.now = self.enterContext(patch.object(runtime, 'time')).monotonic
        engine = Mock(huawei_enabled=True, discovering=True, busy=False)
        self.share = runtime.HuaweiRuntime(engine, Mock())
        self.share.enabled, self.share.local = True, LOCAL
        self.share.send_datagram = Mock()

    def deliver(self, at, raw):
        self.now.return_value = at
        self.share.send_datagram.reset_mock()
        self.share.datagram(record(raw))
        if raw in (CON, CON_SHARE):
            self.share.send_datagram.assert_called_once_with(HOST, b'\x60\x00' + raw[2:4])
        else:
            self.share.send_datagram.assert_not_called()

    def check(self, at, name=None):
        self.now.return_value = at
        route = wire.route_id(HOST, ID)
        rows = [dict(id=route, name=name, brand='Huawei', kind='phone')] if name else []
        self.assertEqual(self.share.visible_peers(), rows)
        if name:
            peer, = self.share.peers.values()
            self.assertEqual((peer['host'], peer['port'], bool(peer.get('legacy'))),
                             (HOST, 2468, name == 'Legacy'))
        else:
            self.assertFalse(self.share._incoming_candidates(HOST))

    def test_only_explicit_zero_business_non_with_uint16_sequence_sets_the_bit(self):
        for data, expected in (
                (legacy(seqNo=0), True), (legacy(seqNo=65535), True), (CON_SHARE, False),
                (mobile(mode=0, seqNo=7), False), (mobile(), False),
                (mobile(omitted=('bType',), seqNo=7), False),
                (mobile(seqNo=True), False), (mobile(seqNo=1.0), False),
                (mobile(seqNo='7'), False), (mobile(seqNo=-1), False), (mobile(seqNo=65536), False),
                (b'\x50' + mobile(mode=0, bType=3, seqNo=7)[1:], False)):
            with self.subTest(expected=expected):
                peer, _, _ = runtime.decode_advertisement(data, HOST, LOCAL, include_queries=True, allow_nearby=True)
                self.assertIs(peer['legacy_seq'], expected)
                self.assertNotIn('seqNo', peer)

    def test_sequenced_query_is_selectable_unlike_port_bearing_hbn(self):
        peer, _, _ = runtime.decode_advertisement(NON, HOST, LOCAL, include_queries=True, allow_nearby=True)
        self.assertTrue(peer['legacy_query'])
        self.assertFalse(peer.get('legacy_direct'))
        self.deliver(10, NON)
        self.check(10, 'Legacy')
        self.check(19.999, 'Legacy')
        self.check(20)
        self.deliver(21, legacy())  # 4.2 HBN control, same fields except seqNo.
        self.check(21)

    def legacy_then_current(self, con):
        self.deliver(10, NON)
        self.check(10, 'Legacy')
        self.deliver(12, con)
        self.check(12, 'Current')
        self.deliver(13, con)
        self.check(13, 'Current')
        self.check(22.999, 'Current')
        self.check(23)

    def test_current_replaces_legacy_and_exact_con_repeat_renews_it(self):
        self.legacy_then_current(CON)

    def test_share_con_replaces_legacy_and_renews_one_candidate(self):
        self.legacy_then_current(CON_SHARE)

    def current_then_legacy(self, con=CON):
        self.deliver(10, con)
        self.check(10, 'Current')
        self.deliver(11, con)
        self.check(11, 'Current')
        self.deliver(13, NON)
        self.check(13, 'Current')

    def test_legacy_after_current_repeat_cannot_extend_or_replace_it(self):
        self.current_then_legacy()
        self.check(20.999, 'Current')
        self.check(21)

    def late_repeat_after_non(self, con):
        self.current_then_legacy(con)
        self.deliver(14, con)
        self.check(14, 'Current')
        self.check(23.999, 'Current')
        self.check(24)

    def test_late_copy_of_original_con_still_renews_current_after_non(self):
        self.late_repeat_after_non(CON)

    def test_share_con_repeat_after_legacy_renews_one_candidate(self):
        self.late_repeat_after_non(CON_SHARE)


class PuraSelection(unittest.IsolatedAsyncioTestCase):
    def picker(self, beta=True):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', beta, create=True))
        self.enterContext(patch('engine.Keys'))
        self.enterContext(patch('engine.BookmarkAccess'))
        events = self.enterContext(patch('engine.emit'))
        now = self.enterContext(patch.object(runtime, 'time')).monotonic
        launch = self.enterContext(patch.object(runtime.subprocess, 'Popen', side_effect=ConnectionRefusedError))
        engine = Engine()
        engine.read_state = Mock()
        engine.discovering = True
        engine.huawei.enabled, engine.huawei.local = True, LOCAL
        engine.huawei.send_datagram = Mock()
        engine.destination = self.enterContext(tempfile.TemporaryDirectory())
        selected = Path(engine.destination) / 'fixture.txt'
        selected.write_bytes(b'fixture')
        return engine, selected, now, launch, events

    async def test_legacy_only_send_tracks_the_latest_service_port(self):
        engine, selected, now, launch, events = self.picker()

        # The same picker row must follow a new service port while still visible.
        for seq, port in ((7, 51437), (8, 62981)):
            now.return_value = 10 + seq
            packet = with_mid(legacy(port=port, seqNo=seq), seq)
            await engine.command(dict(command='huawei_datagram', **record(packet)))
            engine.publish_peers()
            row, = events.call_args.kwargs['peers']
            self.assertEqual(row['id'], wire.route_id(HOST, ID))
            self.assertTrue(engine.huawei.peers[row['id']]['legacy'])

            launch.reset_mock()
            events.reset_mock()
            await engine.command(dict(command='send', peer=row['id'], peer_label=row['name'],
                                      paths=[str(selected)], bookmarks=['fixture']))
            self.assertEqual(launch.call_count, 1)
            self.assertEqual([c.kwargs['detail'] for c in events.call_args_list if c.args == ('diagnostic',)],
                             ['huawei_send_failed'])
            argv = launch.call_args.args[0]
            self.assertEqual(argv.count('--huawei-send'), 1)
            self.assertEqual(argv.count('--send-file'), 1)
            self.assertEqual(argv.count('--network-lan'), 1)
            for flag, expected in (('--peer-ip', HOST), ('--port', str(port))):
                self.assertEqual(argv.count(flag), 1)
                self.assertEqual(argv[argv.index(flag) + 1], expected)

    async def prepared_send(self, beta, update, port, v2):
        engine, selected, now, launch, events = self.picker(beta)
        share = engine.huawei
        now.return_value = 10
        share.datagram(record(legacy(seqNo=7, port=51437)))
        row, = share.visible_peers()

        # Run after selection, at the first await while snapshotting the file.
        async def refresh():
            now.return_value = 11
            update(share, now)

        def finished(command, **kwargs):
            Path(command[command.index('--output') + 1]).write_text(
                '{"stage":"offer_and_channels","dfile_transfer_done_received":true}')
            return Mock(poll=Mock(return_value=0), stdin=None, stdout=None)

        launch.side_effect = finished
        pending = asyncio.create_task(refresh())
        await engine.send(row['id'], [selected], row['name'], preserve_originals=True)
        await pending
        launch.assert_called_once()
        argv = launch.call_args.args[0]
        self.assertEqual(argv[argv.index('--peer-ip') + 1], HOST)
        self.assertEqual(argv[argv.index('--port') + 1], str(port))
        self.assertEqual('--protocol-v2-identity' in argv, v2)
        terminal = next(c for c in events.call_args_list
                        if c.args == ('transfer',) and c.kwargs['state'] == 'complete')
        routes = [c for c in events.call_args_list if c.args == ('diagnostic',)
                  and c.kwargs['detail'].startswith('huawei_send_')]
        if beta:
            route, = routes
            self.assertEqual(route.kwargs, dict(direction='send', transfer_id=terminal.kwargs['id'],
                                                detail='huawei_send_legacy_seq' if v2 else 'huawei_send_current'))
            self.assertLess(events.call_args_list.index(route), events.call_args_list.index(terminal))
        else:
            self.assertFalse(routes)

    async def test_refresh_during_preparation_uses_one_complete_route(self):
        for beta in (False, True):
            with self.subTest(beta=beta, mode='legacy'):
                await self.prepared_send(beta, lambda s, _: s.datagram(record(legacy(seqNo=8, port=62981))),
                                         62981, beta)
            with self.subTest(beta=beta, mode='current'):
                await self.prepared_send(beta, lambda s, _: s.datagram(record(CON_SHARE)), 2468, False)

    async def test_preparation_keeps_selection_without_an_unambiguous_live_update(self):
        def update(share, now):
            if case == 'other host':
                other = '192.168.30.4'
                share.datagram(record(legacy(seqNo=8, port=62981, wlanIp=other), other))
                return
            if case == 'other kind':
                share.datagram(record(legacy(seqNo=8, port=62981, type=17)))
                return
            if case != 'long copy':
                share.datagram(record(CON_SHARE))
            if case == 'ambiguous':
                share.datagram(record(legacy(seqNo=9, deviceId='other')))
            elif case in ('closed', 'reopened'):
                share.engine.reset_scan_session()
                share.engine.discovering = case == 'reopened'
            elif case == 'disabled':
                share.engine.huawei_enabled = False
            else:
                now.return_value = 21

        for case in ('long copy', 'expired', 'other host', 'other kind', 'ambiguous', 'closed', 'reopened', 'disabled'):
            with self.subTest(case=case):
                await self.prepared_send(True, update, 51437, True)
