# SPDX-License-Identifier: GPL-3.0-only
"""Only conservative HBN observation changes, without network or sessions."""
import sys
import unittest
from unittest.mock import Mock, patch

from test_huawei_hbn_discovery import HOST, LOCAL, announce, direct, runtime, with_mid
from test_huawei_native_compat import record
from test_huawei_onehop import ID, START
from test_huawei_onehop_entry import service_post

MAIN = service_post(b'{"rev":"MainCtrl","payload":"fixture"}', 77)


class HbnSelection(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.clock = self.enterContext(patch.object(runtime.time, 'monotonic'))
        self.engine = Mock(huawei_enabled=True, scan_enabled=True, discovering=False,
                           brand_hints={}, huawei_sender_at=None, trusted_only=False,
                           busy=False, _observer_sleep=False, picker_token=object())
        self.engine.name = 'fixture Mac'
        self.share = runtime.HuaweiRuntime(self.engine, Mock())
        self.share.local, self.share.enabled = LOCAL, True
        self.share.listener, self.share.identity, self.share.port = Mock(), 'B' * 64, 12345
        self.fact = self.enterContext(patch.object(self.share, '_nearby_fact', wraps=self.share._nearby_fact))

    def send(self, raw, at):
        self.clock.return_value = at
        self.share.emit.reset_mock()
        self.fact.reset_mock()
        self.share.datagram(record(raw, HOST))

    def main(self, at, expected, packet=MAIN):
        self.send(packet, at)
        # Assert the actual reason, not just membership in a set of old labels.
        self.assertEqual([call.args[0] for call in self.fact.call_args_list],
                         ['huawei_service_msg_seen', expected])
        self.assertFalse(any(c.args == ('huawei_datagram',) for c in self.share.emit.call_args_list))
        self.assertFalse(self.share.peers or self.share.incoming_queries or self.share.active)
        self.engine.approve_receive.assert_not_called()
        output = str(self.share.emit.call_args_list)
        for value in ('fixture', ID, ID.replace('A', 'B', 1), HOST):
            self.assertNotIn(value, output)

    def test_changed_id_on_unrequested_direct_response_quarantines_old_route(self):
        self.send(with_mid(announce(), 1), 0)
        self.main(.1, 'huawei_onehop_mainctrl')
        self.send(with_mid(direct(deviceId='other'), 2), 1)
        self.main(2, 'huawei_onehop_mainctrl_conflict')
        self.send(START.post(ID, LOCAL.address), 2)
        self.assertFalse(any(c.args == ('huawei_datagram',) for c in self.share.emit.call_args_list))
        self.assertFalse(self.share.peers or self.share.incoming_queries or self.share.active)
        self.engine.approve_receive.assert_not_called()

    def test_direct_alone_does_not_create_or_refresh_a_route(self):
        self.send(with_mid(direct(), 1), 0)
        self.main(.1, 'huawei_onehop_mainctrl_no_route')
        self.send(with_mid(announce(), 2), 1)
        self.send(with_mid(direct(), 3), 10)
        self.main(10.999, 'huawei_onehop_mainctrl')
        self.main(11, 'huawei_onehop_mainctrl_no_route')

    def test_mainctrl_id_mismatch_and_unrelated_module_are_distinct(self):
        self.send(with_mid(announce(), 1), 0)
        different_id = ID.replace('A', 'B', 1)
        self.assertNotEqual(ID, different_id)
        mismatch = MAIN.replace(ID.encode(), different_id.encode())
        self.assertNotEqual(mismatch, MAIN)
        self.main(1, 'huawei_onehop_mainctrl_id_mismatch', mismatch)
        module = b'com.huawei.android.instantshare+hwshare'
        unrelated = MAIN.replace(module, b'x' + module[1:])
        self.assertNotEqual(unrelated, MAIN)
        self.main(2, 'huawei_onehop_other', unrelated)
        self.main(3, 'huawei_onehop_mainctrl')

    def test_unrelated_module_stays_other_in_every_route_state(self):
        module = b'com.huawei.android.instantshare+hwshare'
        unrelated = MAIN.replace(module, b'x' + module[1:])
        self.assertNotEqual(unrelated, MAIN)
        self.main(0, 'huawei_onehop_other', unrelated)
        self.send(with_mid(announce(), 1), 1)
        self.main(2, 'huawei_onehop_other', unrelated)
        self.send(with_mid(direct(deviceId='other'), 2), 3)
        self.main(4, 'huawei_onehop_other', unrelated)
        self.main(5, 'huawei_onehop_mainctrl_conflict')

    def test_conflict_blocks_old_transport_receipt(self):
        self.send(with_mid(announce(), 1), 0)
        self.send(with_mid(direct(deviceId='other'), 2), 1)
        self.send(START.post(ID, LOCAL.address), 2)
        self.assertFalse(any(c.args == ('huawei_datagram',) for c in self.share.emit.call_args_list))
        self.assertFalse(self.share.peers or self.share.incoming_queries or self.share.active)

    def test_old_duplicate_response_cannot_quarantine_a_new_query(self):
        other = with_mid(direct(deviceId='other'), 1)
        self.send(other, 0)
        self.send(with_mid(announce(), 2), 1)
        self.send(other, 2)
        self.main(2, 'huawei_onehop_mainctrl')
        self.send(with_mid(direct(deviceId='other'), 3), 3)
        self.main(3, 'huawei_onehop_mainctrl_conflict')
        self.send(with_mid(announce(), 4), 4)
        self.main(4, 'huawei_onehop_mainctrl_conflict')
        self.send(with_mid(announce(), 5), 11)
        self.main(11, 'huawei_onehop_mainctrl')


if __name__ == '__main__':
    unittest.main()
