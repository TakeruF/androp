# SPDX-License-Identifier: GPL-3.0-only
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts/research'))
import oshare_ptc as ptc

MAC = ptc.profile('MacBook Air')
LINE = ('I/MacTransferManager: find mac device DisplayDevice(tempId=private, dvd=private, '
        'deviceType=MACBOOK, modelId=private, displayName=private, deviceState=CONNECTED, '
        'accountState=private, deviceIp=192.168.1.1)')


class DiscoveryTests(unittest.TestCase):
    def test_distinct_namespaces(self):
        self.assertEqual(MAC, ptc.MacProfile('MACBOOK', 3, '93CA67', 11))
        self.assertEqual(ptc.profile('iMac'), ptc.MacProfile('IMAC', 4, '4D6B3B', 12))
        self.assertIsNone(ptc.profile('Mac17,3'))
        self.assertIsNone(ptc.profile('Mac mini'))

    def test_family_is_not_identity_or_icon(self):
        result = ptc.summarize([LINE], MAC)
        self.assertTrue(result['observed_matching_family'])
        self.assertEqual(result['identity'], 'unverified')
        self.assertEqual(result['icon'], 'unverified')
        self.assertNotIn('private', json.dumps(result))
        self.assertNotIn('192.168', json.dumps(result))

    def test_stale_or_unrelated_events(self):
        lines = ['MacTransferManager IAgent Connected, deviceId=private',
                 LINE.replace('find mac device', 'find device'),
                 LINE.replace('MACBOOK', 'IMAC'),
                 LINE.replace('CONNECTED', 'DISCONNECTED'),
                 LINE.replace('MacTransferManager', 'Other'),
                 'MacProviderAgent onAgentAvailable, not MacProviderAgent']
        result = ptc.summarize(lines, MAC)
        self.assertFalse(result['observed_matching_family'])
        self.assertEqual(result['first_events'], ['agent_connected_unspecified', 'pc_branch',
                         'connected_IMAC', 'mac_branch_unconfirmed', 'unexpected_provider'])

    @patch('oshare_ptc.adb', return_value='List of devices attached\nprivate unauthorized\n')
    def test_no_shell_before_authorization(self, adb):
        self.assertEqual(ptc.observe(MAC), {'adb':'unauthorized'})
        adb.assert_called_once_with('devices')

    @patch('oshare_ptc.time.sleep')
    @patch('oshare_ptc.adb')
    def test_restart_discards_sample(self, adb, sleep):
        adb.side_effect = ['List of devices attached\nprivate device\n','52','1797920200.012',LINE,'53']
        self.assertEqual(ptc.observe(MAC, 5), {'adb':'oshare_restarted'})
        sleep.assert_called_once_with(5)
        self.assertIn('--pid=52 -T 1797920200.012', adb.call_args_list[3].args[1])

    def test_socket_connection_does_not_identify_peer(self):
        result = ptc.summarize(['MacAgentManager onSocketAvailable, agent=private',
                                'MacAgentManager onSocketUnavailable, agent=private'], MAC)
        self.assertEqual(result['first_events'], ['mac_socket_available', 'mac_socket_unavailable'])
        self.assertFalse(result['observed_matching_family'])

    @patch('oshare_ptc.adb')
    def test_logcat_failure_is_not_an_empty_capture(self, adb):
        adb.side_effect = ['List of devices attached\nprivate device\n','52',RuntimeError()]
        self.assertEqual(ptc.observe(MAC), {'adb':'logcat_unavailable'})
