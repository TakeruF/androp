# SPDX-License-Identifier: GPL-3.0-only
"""Pura 70 (ADY-AL10, 7.0.0.130 SP6) discovery shapes, offline.

Addresses, IDs, names, ports, sequence values, summary contents, remaining
capability bits and times are synthetic. Equal ports are a test assumption.
"""
import sys
import unittest
from unittest.mock import Mock, patch

from test_huawei_discovery_legacy import HOST, LOCAL, runtime
from test_huawei_hbn_discovery import with_mid
from test_huawei_native_compat import active_sender_reply, record
from test_huawei_onehop import EXT, ID, wire


# Addressed mode 1 without coapUri. Only legacy NON carried SHARE in h6d/e.
# Both legacy NON and current CON carried SHARE in h6public1/2.
def legacy(**fields):
    raw = active_sender_reply(bType=0, devicename='Legacy', serviceData='port:2468,',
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
