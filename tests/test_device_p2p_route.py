# SPDX-License-Identifier: GPL-3.0-only
"""Offline only. All Wi-Fi, subprocess and socket calls are substituted."""
import ipaddress
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts/research/virtual-p2p/device'))
import mac_test as lab
from network_routes import LANAddress


GROUP = dict(ssid='DIRECT-AB-0123456789', psk='a'*24, host='172.20.4.9', port=43123)
ORIGINAL = ('192.168.1.14', '192.168.1.1', '192.168.1.1')
LOCAL = '172.20.4.15'
LEASE = (LOCAL, '', GROUP['host'])
ROW = LANAddress('en1', LOCAL, ipaddress.IPv4Network('172.20.4.0/24'))


class DeviceRouteTests(unittest.TestCase):
    def setUp(self):
        self.run = self.enterContext(patch.object(lab.subprocess, 'run'))
        self.run.return_value.returncode = 0
        self.capture = self.enterContext(patch.object(lab, 'capture'))
        self.wifi = self.enterContext(patch.object(lab, 'wifi', return_value='en1'))
        self.rows = self.enterContext(patch.object(lab, 'interfaces', return_value=[ROW]))
        self.lease = self.enterContext(patch.object(lab, 'lease', return_value=LEASE))
        self.socket = self.enterContext(patch.object(lab.socket, 'socket'))
        self.bind = self.enterContext(patch.object(lab, 'bind_interface'))
        self.enterContext(patch.object(lab.time, 'sleep'))
        self.enterContext(patch('builtins.print'))
        self.operation = Mock(return_value='complete')

    def test_manual_dhcp_owner_without_default_gateway(self):
        self.assertEqual(lab.with_group(GROUP, self.operation, dhcp_owner=True), 'complete')
        self.operation.assert_called_once_with(GROUP['host'], GROUP['port'], LOCAL)
        self.capture.assert_not_called()
        self.run.assert_not_called()

    def test_dhcp_mismatch_missing_or_ambiguous_never_connects(self):
        other = LANAddress('bridge0', '172.20.4.16', ROW.network)
        for lease, rows in ((('', '', GROUP['host']), [ROW]), ((LOCAL, '', ''), [ROW]),
                            ((LOCAL, '', '172.20.4.1'), [ROW]),
                            ((LOCAL, '172.20.4.1', GROUP['host']), [ROW]),
                            (('172.20.4.16', '', GROUP['host']), [ROW]),
                            (LEASE, [other]), (LEASE, [ROW, other])):
            self.lease.return_value, self.rows.return_value = lease, rows
            with self.subTest(lease=lease, rows=len(rows)), self.assertRaisesRegex(RuntimeError, 'route'):
                lab.with_group(GROUP, self.operation, dhcp_owner=True)
        self.operation.assert_not_called()
        self.run.assert_not_called()

    def test_no_switch_for_missing_original_or_overlapping_route(self):
        for output in ('', 'unexpected', 'Preferred networks on en1:\n\toriginal'):
            self.capture.return_value = output
            self.lease.return_value = ORIGINAL
            with self.subTest(output=output), self.assertRaises(RuntimeError):
                lab.with_group(GROUP, self.operation, return_ssid='original')
        self.operation.assert_not_called()
        self.run.assert_not_called()
        self.assertTrue(all(c.args[1] == '-listpreferredwirelessnetworks' for c in self.capture.call_args_list))

    def test_restore_after_success_operation_failure_or_interruption(self):
        for failure in (None, ValueError, KeyboardInterrupt):
            self.rows.side_effect = [[], [ROW]]
            self.lease.side_effect = [ORIGINAL, LEASE, ORIGINAL]
            self.capture.return_value = 'Preferred networks on en1:\n\toriginal'
            self.operation.side_effect = failure
            with self.subTest(failure=failure):
                if failure:
                    with self.assertRaises(failure):
                        lab.with_group(GROUP, self.operation, return_ssid='original', dhcp_owner=True)
                else:
                    value = lab.with_group(GROUP, self.operation, return_ssid='original', dhcp_owner=True)
                    self.assertEqual(value, 'complete')
                self.operation.assert_called_once_with(GROUP['host'], GROUP['port'], LOCAL)
                self.capture.assert_any_call(lab.SETUP, '-setairportnetwork', 'en1', 'original', timeout=12)
                self.capture.reset_mock()
                self.operation.reset_mock()

    def test_unconfirmed_restoration_cannot_report_completion(self):
        self.rows.side_effect = [[], [ROW]]
        self.lease.side_effect = [ORIGINAL] + [LEASE] * 32
        self.capture.return_value = 'Preferred networks on en1:\n\toriginal'
        with self.assertRaisesRegex(RuntimeError, 'previous Wi-Fi lease'):
            lab.with_group(GROUP, self.operation, return_ssid='original')
        self.operation.assert_called_once()
        self.assertFalse(any('remove' in c.args[1] for c in self.capture.call_args_list))

    def test_unreadable_saved_list_after_return_is_inconclusive(self):
        self.rows.side_effect = [[], [ROW]]
        self.lease.side_effect = [ORIGINAL, ORIGINAL]
        self.capture.side_effect = ['Preferred networks on en1:\n\toriginal'] * 2 + ['', '']
        with self.assertRaisesRegex(RuntimeError, 'saved Wi-Fi list'):
            lab.with_group(GROUP, self.operation, return_ssid='original')

    def test_wrong_socket_endpoints_prevent_echo(self):
        sock = self.socket.return_value.__enter__.return_value
        for local, peer in ((ORIGINAL[0], GROUP['host']), (LOCAL, '172.20.4.1')):
            sock.getsockname.return_value = (local, 46000)
            sock.getpeername.return_value = (peer, GROUP['port'])
            with self.subTest(local=local, peer=peer), self.assertRaisesRegex(RuntimeError, 'socket endpoints'):
                lab.with_group(GROUP, lab.transfer)
        sock.sendall.assert_not_called()
        self.bind.assert_called_with(sock, 'en1')
        sock.bind.assert_called_with((LOCAL, 0))


if __name__ == '__main__':
    unittest.main()
