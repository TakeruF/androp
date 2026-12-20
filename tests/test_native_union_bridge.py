# SPDX-License-Identifier: GPL-3.0-only
"""All Wi-Fi operations are fake. Do not contact networksetup or an external host."""
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch

HERE = Path(__file__).resolve().parents[1]/'scripts/research/native-union'
spec = importlib.util.spec_from_file_location('native_lab_bridge', HERE/'bridge.py')
bridge = importlib.util.module_from_spec(spec)
with patch.object(sys, 'path', [str(HERE), *sys.path]):
    spec.loader.exec_module(bridge)
from native_receive import Group


class NativeBridgeTests(unittest.TestCase):
    def setUp(self):
        self.group = Group('DIRECT-ZZ-test', 'lab-example', 33112)
        self.approval = dict(allow=True, interface='en0', original='Previous')
        self.before = ('192.168.1.22', '192.168.1.1', '192.168.1.1')
        self.current = ('192.168.64.2', '', '192.168.64.1')
        self.route = ('192.168.64.1', self.group.port, '192.168.64.2')
        self.wifi = Mock()
        self.wifi.wifi.return_value = 'en0'
        self.wifi.saved.side_effect = lambda _, ssid: ssid == 'Previous'
        self.wifi.lease.side_effect = [self.before, self.current]
        self.wifi.route.return_value = self.route
        self.transfer = AsyncMock()
        self.notice = Mock()
        self.reply = Mock(return_value={'joined': True})
        self.enterContext(patch.multiple(bridge, wifi=self.wifi, command=self.reply, event=self.notice,
                                         receive=self.transfer))

    def test_refuse_ambiguous_networks_before_wlan_operation(self):
        for invalid in ({'allow': False}, {'allow': 1}, {'interface': 'en1'}, {'original': ''},
                        {'original': self.group.ssid}, {'original':'not-saved'}):
            self.wifi.lease.side_effect = [self.before]
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                bridge.trial(self.group, 'HONOR', self.approval | invalid)
        self.wifi.lease.side_effect = [self.before]
        self.wifi.saved.side_effect = None
        self.wifi.saved.return_value = True
        with self.assertRaises(ValueError):
            bridge.trial(self.group,'HONOR', self.approval)
        self.wifi.restore.assert_not_called()
        self.notice.assert_not_called()
        self.transfer.assert_not_awaited()

    def test_dhcp_server_requires_private_new_lease_and_single_wifi_route(self):
        for lease in (self.before, ('192.168.1.22', '', '192.168.64.1'),
                      ('192.168.64.2', '', '8.8.8.8'), ('192.168.64.2', '', '192.168.1.1'),
                      ('192.168.64.2', '192.168.64.5', '192.168.64.1')):
            self.wifi.lease.side_effect = [lease]
            self.assertIsNone(bridge.endpoint('en0', self.before, self.group.port))
        self.wifi.route.assert_not_called()
        self.wifi.lease.side_effect = [self.current]
        self.wifi.route.return_value = None
        self.assertIsNone(bridge.endpoint('en0', self.before, self.group.port))

    def test_handshake_happens_once_then_restore(self):
        self.assertEqual(bridge.trial(self.group, 'vivo', self.approval), 'complete')
        self.transfer.assert_awaited_once_with(*self.route,'vivo',self.notice)
        self.wifi.restore.assert_called_once_with('en0', self.before, 'Previous', self.group.ssid)
        self.assertEqual([c.args[0] for c in self.notice.call_args_list],
                         ['associate','route','connecting','restoring'])

    def test_association_failure_still_restores(self):
        self.reply.return_value = {'joined': False}
        self.assertEqual(bridge.trial(self.group, 'vivo', self.approval), 'join_failed')
        self.transfer.assert_not_awaited()
        self.wifi.restore.assert_called_once()

    def test_transfer_failure_still_restores(self):
        self.transfer.side_effect = TimeoutError
        self.assertEqual(bridge.trial(self.group, 'vivo', self.approval), 'transfer_failed')
        self.wifi.restore.assert_called_once()

    def test_restore_failure_wins_over_transfer_success(self):
        self.wifi.restore.side_effect = RuntimeError
        self.assertEqual(bridge.trial(self.group, 'HONOR', self.approval), 'restore_failed')
        self.transfer.assert_awaited_once()
