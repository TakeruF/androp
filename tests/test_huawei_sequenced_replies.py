# SPDX-License-Identifier: GPL-3.0-only
'''Synthetic sequenced mode-1 replies, without a phone or LAN traffic.'''
import sys
import unittest
from unittest.mock import patch

import test_huawei_hbn_discovery as hbn
from test_huawei_discovery_legacy import mobile
from test_huawei_onehop import ID, announce
from test_huawei_pura_discovery import CON_SHARE, HOST, NON, legacy, runtime, with_mid


class SequencedReplies(unittest.TestCase):
    setUp = hbn.HbnDiscovery.setUp

    def deliver(self, at, data):
        self.clock.monotonic.return_value = at
        return [raw[:2] for _, raw in hbn.HbnDiscovery.deliver(self, data)]

    def check_route(self):
        self.deliver(10, NON)
        self.deliver(11, legacy(seqNo=8, port=7777))
        self.deliver(19, NON)
        peer, = self.share._incoming_candidates(HOST)
        self.assertEqual((peer['port'], peer['last']), (7777, 11))
        self.clock.monotonic.return_value = 21
        self.assertFalse(self.share._incoming_candidates(HOST))

    def test_old_copy_does_not_restore_a_port(self):
        self.check_route()

    def test_regular_build_also_keeps_the_new_port(self):
        with patch.object(sys, '_androp_vendor_beta', False):
            self.check_route()

    def test_copy_does_not_spend_the_hbn_reply_interval(self):
        hbn.HbnDiscovery.search(self)
        self.deliver(10, NON)
        self.deliver(16, hbn.direct())
        self.assertFalse(self.deliver(19, NON))
        self.assertEqual(self.deliver(19.1, announce()), [b'\x50\x02'])
        self.clock.monotonic.return_value = 20
        self.assertTrue(self.share.onehop_visible())
        self.assertFalse(self.share._incoming_candidates(HOST))

    def test_copy_does_not_retire_a_different_public_sender(self):
        search = announce(deviceId=ID.replace('A', 'B'))
        self.deliver(10, NON)
        self.assertEqual(self.deliver(17, search), [b'\x50\x02'])
        self.deliver(18, NON)
        self.assertEqual(self.deliver(20.2, search), [b'\x50\x02'])

    def test_busy_first_copy_can_still_be_answered_once_without_renewal(self):
        self.engine.busy = True
        self.assertFalse(self.deliver(10, NON))
        self.engine.busy = False
        self.assertEqual(self.deliver(13, NON), [b'\x40\x02'])
        self.assertFalse(self.deliver(16, NON))
        peer, = self.share.peers.values()
        self.assertEqual(peer['last'], 10)

    def test_busy_non_on_matching_current_route_can_be_answered_once(self):
        self.deliver(9, CON_SHARE)
        self.engine.busy = True
        self.assertFalse(self.deliver(10, NON))
        self.engine.busy = False
        self.assertEqual(len(self.deliver(14, NON)), 1)
        self.assertFalse(self.deliver(17, NON))
        peer, = self.share.peers.values()
        self.assertFalse(peer.get('legacy'))
        self.assertEqual(peer['last'], 9)
        self.clock.monotonic.return_value = 19
        self.assertFalse(self.share._incoming_candidates(HOST))

    def test_busy_non_on_different_port_does_not_attach_to_current_route(self):
        self.deliver(9, CON_SHARE)
        other = legacy(seqNo=8, port=7777)
        self.engine.busy = True
        self.assertFalse(self.deliver(10, other))
        self.engine.busy = False
        self.assertFalse(self.deliver(14, other))

    def test_new_hbn_search_also_retires_an_unsent_answer(self):
        self.engine.busy = True
        self.deliver(10, NON)
        self.engine.busy = False
        self.assertEqual(self.deliver(13, announce()), [b'\x50\x02'])
        self.assertFalse(self.deliver(16, NON))

    def test_new_mid_sequence_wrap_body_and_quiet_interval_are_fresh(self):
        old = legacy(seqNo=65535)
        for at, packet in ((10, old), (11, with_mid(old, 1)), (12, legacy(seqNo=0)),
                           (13, legacy(seqNo=0, port=7777)), (20, old)):
            self.deliver(at, packet)
            peer, = self.share.peers.values()
            self.assertEqual(peer['last'], at)

    def test_unicast_traffic_cannot_evict_an_unrelated_search(self):
        search = mobile(serviceData='port:7777,')
        self.deliver(10, search)
        for sequence in range(128):
            self.deliver(11, legacy(seqNo=sequence))
        self.deliver(12, search)
        peer, = self.share.peers.values()
        self.assertEqual(peer['last'], 11)

    def test_current_con_still_renews_and_acks_after_delayed_non(self):
        self.deliver(10, NON)
        for at in (11, 15):
            self.assertIn(b'\x60\x00', self.deliver(at, CON_SHARE))
            self.deliver(at + 1, NON)
            peer, = self.share.peers.values()
            self.assertFalse(peer.get('legacy'))
            self.assertEqual(peer['last'], at)
