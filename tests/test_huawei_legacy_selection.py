# SPDX-License-Identifier: GPL-3.0-only
"""Overlapping Huawei Share discovery leases, with synthetic LAN and UI events."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from test_huawei_discovery_legacy import Engine, HOST, LOCAL, mobile, runtime
from test_huawei_hbn_discovery import direct, with_mid
from test_huawei_native_compat import record
from test_huawei_onehop import EXT, announce


class LegacySelection(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.now = self.enterContext(patch.object(runtime, 'time')).monotonic
        self.events = self.enterContext(patch('engine.emit'))

    def start_picker(self):
        self.now.return_value = 10
        self.engine = Engine()
        self.engine.discovering = True
        self.engine.read_state = Mock()
        self.engine.destination = self.enterContext(tempfile.TemporaryDirectory())
        self.share = self.engine.huawei
        self.share.enabled, self.share.local = True, LOCAL
        self.share.listener, self.share.port, self.share.identity = Mock(), 12345, 'fixture'
        self.share.announce()

    def deliver(self, at, packet, host=HOST):
        self.now.return_value = at
        self.share.datagram(record(packet, host))

    def picker(self, at):
        self.now.return_value = at
        self.engine.publish_peers()
        return self.events.call_args.kwargs

    def start_overlap(self, response):
        self.start_picker()
        self.deliver(10, mobile(mode=0, bType=5, serviceData='port:2468,'))
        target, = self.picker(10)['peers']
        self.deliver(15, with_mid(response, 2))
        return target

    def overlap(self, response):
        target = self.start_overlap(response)
        self.deliver(16, with_mid(announce(serviceData='port:4444,'), 3))
        self.deliver(17, with_mid(direct(serviceData='port:4444,'), 4))
        fields = self.picker(19.999)
        self.assertEqual(fields['peers'], [target])
        self.assertIn('huawei_onehop', fields['lan_signals'])
        current, = self.share.peers.values()
        self.assertFalse(current.get('legacy'))
        self.assertEqual((current['port'], current['last']), (2468, 10))
        return target

    def test_independent_direct_reply_survives_until_its_own_deadline(self):
        for response in (mobile(mode=10, serviceData='port:2468,'),
                         direct(seqNo=0, serviceData='port:2468,')):
            with self.subTest(header=response[:2]):
                target = self.overlap(response)
                self.assertEqual(self.picker(20)['peers'], [target])
                peer, = self.share._incoming_candidates(HOST)
                self.assertEqual((peer['id'], peer['last'], peer['port']), (target['id'], 15, 2468))
                self.assertTrue(peer['legacy'])
                self.assertEqual(self.picker(24.999)['peers'], [target])
                fields = self.picker(25)
                self.assertEqual(fields['peers'], [])
                self.assertIn('huawei_onehop', fields['lan_signals'])
                self.assertFalse(self.share._incoming_candidates(HOST))
                self.assertFalse(self.engine.session or self.engine.decisions or self.engine.trusted_ids)

    async def test_selection_after_expiry_uses_only_the_advertised_endpoint(self):
        target = self.overlap(mobile(mode=0, extendServiceData=EXT, serviceData='port:2468,'))
        selected = Path(self.engine.destination) / 'fixture.txt'
        selected.write_bytes(b'fixture')
        # A click can precede the next periodic picker refresh. Stop before any connection.
        with patch.object(runtime.subprocess, 'Popen', side_effect=ConnectionRefusedError) as launch:
            for at in (20, 25):
                self.now.return_value = at
                await self.engine.send(target['id'], [selected], target['name'], preserve_originals=True)
                launch.assert_called_once()
        command = launch.call_args.args[0]
        self.assertEqual(command[command.index('--peer-ip') + 1], HOST)
        self.assertEqual(command[command.index('--port') + 1], '2468')
        self.assertIn('--protocol-v2-identity', command)
        states = [c.kwargs['state'] for c in self.events.call_args_list if c.args == ('transfer',)]
        self.assertEqual(states, ['preparing', 'preparing', 'failed', 'failed'])
        self.assertFalse(self.engine.outgoing or self.engine.trusted_ids)

    async def test_tcp_opening_reaches_only_the_first_read(self):
        self.overlap(direct(seqNo=65535, serviceData='port:2468,'))
        self.now.return_value = 20
        stream = Mock()
        stream.peer_address.return_value = HOST
        self.share.listener.accept_stream.return_value = stream
        self.share.receiver = Mock()
        read = self.share.receiver.transfer.auth.read_frame
        read.side_effect = EOFError
        with patch.object(runtime, 'DISCOVERY_GRACE', .01):
            self.share._accept_ready(self.share.listener)
            await self.share._incoming
        read.assert_called_once_with(stream, 4)
        self.share.receiver.inspect_offer.assert_not_called()
        self.assertFalse(self.engine.session or self.engine.decisions or self.engine.trusted_ids)
        self.assertFalse(any(c.args == ('transfer',) for c in self.events.call_args_list))
        self.assertEqual(list(Path(self.engine.destination).iterdir()), [])

    def test_shared_port_search_or_different_endpoint_cannot_extend_selection(self):
        for response in (direct(serviceData='port:2468,'), mobile(serviceData='port:2468,'),
                         mobile(mode=10, bType=3, serviceData='port:2468,'),
                         mobile(mode=10, serviceData='port:4444,'),
                         mobile(mode=10, type=17, serviceData='port:2468,'),
                         direct(seqNo=True, serviceData='port:2468,'),
                         direct(seqNo=1, serviceData='port:2468,').replace(LOCAL.address.encode(), HOST.encode(), 1)):
            with self.subTest(response=response[:4]):
                self.overlap(response)
                self.assertEqual(self.picker(20)['peers'], [])
                self.assertFalse(self.share._incoming_candidates(HOST))

    def before_change(self, at):
        original = self.overlap(mobile(mode=0, serviceData='port:2468,'))
        if at > 20:
            self.assertEqual(self.picker(20)['peers'], [original])
        self.now.return_value = at
        return original

    def test_same_address_new_sender_does_not_restore_a_second_target(self):
        for at in (19.999, 20, 20.001):
            for business in (0, 5):
                with self.subTest(at=at, business=business):
                    original = self.before_change(at)
                    self.deliver(at, mobile(mode=0, bType=business, deviceId='other', serviceData='port:2468,'))
                    rows = self.picker(max(at, 20))['peers']
                    self.assertEqual(len(rows), 1)
                    self.assertNotEqual(rows[0]['id'], original['id'])
                    peer, = self.share._incoming_candidates(HOST)
                    self.assertEqual((peer['id'], peer['last']), (rows[0]['id'], at))

    def test_same_id_on_another_address_has_an_independent_lease(self):
        original = self.overlap(mobile(mode=0, serviceData='port:2468,'))
        other = '192.168.30.4'
        self.deliver(19.999, mobile(mode=0, wlanIp=other, serviceData='port:7777,'), other)
        self.assertEqual(len(self.picker(20)['peers']), 2)
        first, = self.share._incoming_candidates(HOST)
        second, = self.share._incoming_candidates(other)
        self.assertEqual((first['id'], first['host'], first['port']), (original['id'], HOST, 2468))
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual((second['host'], second['port']), (other, 7777))
        remaining, = self.picker(25)['peers']
        self.assertEqual(remaining['id'], second['id'])

    def test_new_portless_sender_keeps_its_own_one_shot_opening(self):
        for at in (19.999, 20, 20.001):
            with self.subTest(at=at):
                original = self.before_change(at)
                self.events.reset_mock()
                self.deliver(at, mobile(deviceId='other', serviceData=''))
                if at >= 20:
                    updates = [c.kwargs['peers'] for c in self.events.call_args_list if c.args == ('peers',)]
                    self.assertEqual(updates, [[]])
                self.assertEqual(self.picker(max(at, 20))['peers'], [])
                peer, = self.share._incoming_candidates(HOST)
                self.assertNotEqual(peer['id'], original['id'])
                self.assertIsNone(peer['port'])
                self.assertFalse(self.share._incoming_candidates(HOST))

    def test_listener_replacement_retires_the_saved_reply(self):
        for at in (19.999, 20, 20.001):
            with self.subTest(at=at):
                self.before_change(at)
                self.share._close_listener()
                self.share.listener = Mock()
                self.assertEqual(self.picker(max(at, 20))['peers'], [])
                self.deliver(21, with_mid(mobile(mode=0, serviceData='port:2468,'), 2))
                self.assertFalse(self.share._incoming_candidates(HOST))

    def test_new_independent_route_replaces_fallback_even_with_reused_mid(self):
        for business in (0, 5):
            with self.subTest(business=business):
                original = self.before_change(20.001)
                self.deliver(21, with_mid(mobile(mode=0, bType=business, serviceData='port:7777,'), 2))
                self.deliver(22, with_mid(mobile(mode=0, serviceData='port:2468,'), 2))
                self.share._close_listener()
                self.share.listener = Mock()
                self.assertEqual(self.picker(30.999)['peers'], [original])
                peer, = self.share._incoming_candidates(HOST)
                self.assertEqual((peer['port'], peer['last'], bool(peer.get('legacy'))), (7777, 21, business == 0))
                self.assertEqual(self.picker(31)['peers'], [])

    async def test_delayed_copy_cannot_reselect_a_retired_target(self):
        for service in ('', 'port:2468,'):
            with self.subTest(service=service):
                original = self.before_change(20.001)
                self.deliver(20.001, mobile(deviceId='other', serviceData=service))
                pending = self.share._legacy_pending[HOST]
                self.deliver(21, with_mid(mobile(mode=0, serviceData='port:2468,'), 2))
                with patch.object(self.engine, 'start_outgoing', return_value=False) as start:
                    await self.share.send(original['id'], [], 'fixture', None, preserve_originals=True)
                    start.assert_not_called()
                self.assertEqual(self.share._legacy_pending[HOST], pending)
                peer, = self.share._incoming_candidates(HOST)
                self.assertNotEqual(peer['id'], original['id'])
                self.assertEqual(peer['port'], 2468 if service else None)
                self.assertFalse(self.engine.session or self.engine.decisions or self.engine.trusted_ids)

    def test_repeats_before_and_after_switch_do_not_renew_the_reply(self):
        for response in (mobile(mode=10, serviceData='port:2468,'), direct(seqNo=1, serviceData='port:2468,')):
            with self.subTest(header=response[:2]):
                target = self.start_overlap(response)
                packet = with_mid(response, 2)
                for at in (18, 20.001, 24.999):
                    with patch.object(self.share, 'send_datagram') as send:
                        self.deliver(at, packet)
                        if packet[0] == 0x40:
                            send.assert_called_once_with(HOST, b'\x60\x00' + packet[2:4])
                        else:
                            send.assert_not_called()
                    self.assertEqual(self.picker(at)['peers'], [target])
                    peer, = self.share._incoming_candidates(HOST)
                    self.assertEqual(peer['last'], 10 if at < 20 else 15)
                self.assertEqual(self.picker(25)['peers'], [])
                self.deliver(25.001, packet)
                self.assertFalse(self.share._incoming_candidates(HOST))
                self.deliver(36, packet)  # Reuse after a full quiet interval.
                self.assertEqual(self.picker(36)['peers'], [target])

    def test_repeat_cannot_restore_a_superseded_reply(self):
        reply = mobile(mode=10, serviceData='port:2468,')
        for business, port, expiry in ((0, 4444, 20), (5, 2468, 27)):
            with self.subTest(business=business):
                target = self.start_overlap(reply)
                self.deliver(17, with_mid(mobile(mode=0, bType=business, serviceData=f'port:{port},'), 3))
                self.deliver(18, with_mid(reply, 2))
                self.assertEqual(self.picker(expiry - .001)['peers'], [target])
                self.assertEqual(self.picker(expiry)['peers'], [])
                self.assertFalse(self.share._incoming_candidates(HOST))

    def test_fresh_mid_keeps_its_own_deadline_despite_an_older_copy(self):
        reply = mobile(mode=10, serviceData='port:2468,')
        target = self.start_overlap(reply)
        self.deliver(18, with_mid(reply, 3))
        self.deliver(19, with_mid(reply, 2))
        self.assertEqual(self.picker(27.999)['peers'], [target])
        peer, = self.share._incoming_candidates(HOST)
        self.assertEqual((peer['last'], peer['port']), (18, 2468))
        self.assertEqual(self.picker(28)['peers'], [])

    def test_conflicting_direct_port_retires_only_the_saved_reply(self):
        target = self.overlap(mobile(mode=0, serviceData='port:2468,'))
        self.deliver(19.999, mobile(mode=10, serviceData='port:7777,'))
        self.assertEqual(self.picker(19.999)['peers'], [target])
        self.assertEqual(self.share.peers[target['id']]['port'], 2468)
        self.assertEqual(self.picker(20)['peers'], [])

    def test_new_current_route_does_not_inherit_an_old_reply(self):
        target = self.overlap(mobile(mode=0, serviceData='port:2468,'))
        self.deliver(19.999, mobile(mode=0, bType=5, serviceData='port:7777,'))
        self.assertEqual(self.picker(20)['peers'], [target])
        route, = self.share._incoming_candidates(HOST)
        self.assertEqual((route['port'], route['last']), (7777, 19.999))
        self.assertFalse(route.get('legacy'))
        self.assertEqual(self.picker(30)['peers'], [])
