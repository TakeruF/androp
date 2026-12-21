# SPDX-License-Identifier: GPL-3.0-only
"""Destination handling for synthetic service notifications, without network I/O."""
import base64
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

from test_huawei_hbn_discovery import HOST, LOCAL, announce, runtime
from test_huawei_native_compat import record
from test_huawei_onehop import ID, START
from test_huawei_onehop_entry import service_post
from test_huawei_hbn_uri import discovery, MAC, PHONE, GROUP


class ServiceDestination(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(runtime.time, 'monotonic', return_value=10))
        self.engine = Mock(huawei_enabled=True, scan_enabled=True, discovering=False,
                           brand_hints={}, huawei_sender_at=None, trusted_only=False,
                           busy=False, _observer_sleep=False, picker_token=object())
        self.engine.name = 'fixture Mac'
        self.share = runtime.HuaweiRuntime(self.engine, Mock())
        self.share.local, self.share.enabled = LOCAL, True
        self.share.listener, self.share.identity, self.share.port = Mock(), 'B' * 64, 12345
        self.facts = self.enterContext(patch.object(self.share, '_nearby_fact', wraps=self.share._nearby_fact))
        self.beta = self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))

    def send(self, packet, **metadata):
        self.share.emit.reset_mock()
        self.facts.reset_mock()
        self.share.datagram(dict(record(packet, HOST), **metadata))
        return [c.args[0] for c in self.facts.call_args_list], [
            base64.b64decode(c.kwargs['data']) for c in self.share.emit.call_args_list
            if c.args == ('huawei_datagram',)]

    def prepare(self):
        # Use the existing, live synthetic announcement and its existing ID.
        self.send(announce())

    def test_explicit_mac_uri_requires_matching_available_udp_destination(self):
        self.prepare()
        packet = service_post(b'{"rev":"MainCtrl","payload":"fixture"}', 77)
        for destination in (str(LOCAL.network.broadcast_address), '255.255.255.255',
                            '224.0.0.1', HOST, '192.168.30.4', '', 'bad', 0, [], {}):
            with self.subTest(destination=destination):
                before = dict(self.share._onehop._routes)
                facts, replies = self.send(packet, destination=destination)
                self.assertNotIn('huawei_service_msg_seen', facts)
                self.assertNotIn('huawei_onehop_mainctrl', facts)
                self.assertEqual(replies, [])
                self.assertEqual(self.share._onehop._routes, before)
                self.assertFalse(self.share._onehop._received)
        facts, replies = self.send(packet, destination=LOCAL.address)
        self.assertEqual(facts, ['huawei_service_msg_seen', 'huawei_onehop_mainctrl'])
        self.assertEqual(replies, [])

    def test_wrong_destination_neither_consumes_nor_replies_to_control(self):
        self.prepare()
        packet = START.post(ID, LOCAL.address)
        for destination in (str(LOCAL.network.broadcast_address), HOST, 'bad'):
            with self.subTest(destination=destination):
                facts, replies = self.send(packet, destination=destination)
                self.assertNotIn('huawei_service_msg_seen', facts)
                self.assertEqual(replies, [])
                self.assertFalse(self.share._onehop._received)
        facts, replies = self.send(packet, destination=LOCAL.address)
        self.assertIn('huawei_onehop_start', facts)
        self.assertEqual(len(replies), 1)  # Existing transport receipt, not authentication.
        self.assertFalse(self.share.peers or self.share.incoming_queries or self.share.active)
        self.engine.approve_receive.assert_not_called()

    def test_older_bridge_without_udp_metadata_keeps_explicit_uri_behavior(self):
        self.prepare()
        for metadata, mid in (({}, 81), ({'destination': None}, 82)):
            packet = service_post(b'{"rev":"MainCtrl","payload":"fixture"}', mid)
            facts, replies = self.send(packet, **metadata)
            self.assertEqual(facts, ['huawei_service_msg_seen', 'huawei_onehop_mainctrl'])
            self.assertEqual(replies, [])

    def test_omitted_uri_host_remains_observation_only(self):
        self.prepare()
        packet = service_post(b'{"rev":"MainCtrl","payload":"fixture"}', 83)
        prefix = b'\x3c' + LOCAL.address.encode() + b'\x8bservice_msg'
        packet = packet.replace(prefix, b'\xbbservice_msg', 1)
        for destination in (None, LOCAL.address):
            with self.subTest(destination=destination):
                facts, replies = self.send(packet, destination=destination)
                self.assertEqual(facts, ['huawei_service_msg_seen'])
                self.assertEqual(replies, [])

    def test_standard_build_and_visibility_settings_do_not_dispatch(self):
        self.prepare()
        packet = service_post(b'{"rev":"MainCtrl","payload":"fixture"}', 84)
        with patch.object(sys, '_androp_vendor_beta', False):
            facts, replies = self.send(packet, destination=LOCAL.address)
            self.assertEqual((facts, replies), ([], []))
        for setting in ('trusted_only', 'busy', '_observer_sleep'):
            setattr(self.engine, setting, True)
            facts, replies = self.send(packet, destination=LOCAL.address)
            self.assertNotIn('huawei_onehop_mainctrl', facts)
            self.assertEqual(replies, [])
            setattr(self.engine, setting, False)
        for setting in ('scan_enabled', 'huawei_enabled'):
            setattr(self.engine, setting, False)
            facts, replies = self.send(packet, destination=LOCAL.address)
            self.assertNotIn('huawei_onehop_mainctrl', facts)
            self.assertEqual(replies, [])
            setattr(self.engine, setting, True)

    @unittest.skipUnless(os.environ.get('HUAWEI_T2STACK') or os.environ.get('HBN_T2STACK'),
                         'set the local pinned public T2Stack source')
    def test_public_sender_frame_follows_udp_destination(self):
        from test_huawei_onehop_wire import REFERENCE, SHARE
        with patch.object(sys, 'path', [str(REFERENCE), *sys.path]):
            from service_wire import reference, exchange
        source = Path(os.environ.get('HUAWEI_T2STACK') or os.environ['HBN_T2STACK'])
        with reference(source.resolve()) as executable:
            result = exchange(executable, SHARE, ID, b'{"rev":"MainCtrl","payload":"fixture"}')
        self.assertEqual(result['uri'], f'coap://{LOCAL.address}/service_msg')
        self.assertEqual((result['source_port'], result['destination_port']), ('5684', '5684'))
        self.assertEqual(result['callback'], '1')
        packet = bytes.fromhex(result['request'])
        self.prepare()
        facts, replies = self.send(packet, destination=str(LOCAL.network.broadcast_address))
        self.assertNotIn('huawei_service_msg_seen', facts)
        self.assertEqual(replies, [])
        facts, replies = self.send(packet, destination=LOCAL.address)
        self.assertEqual(facts, ['huawei_service_msg_seen', 'huawei_onehop_mainctrl'])
        self.assertEqual(replies, [])

    def test_broadcast_device_discovery_still_gets_its_existing_reply(self):
        # Separate protocol resource and subnet, exercising the existing query test fixture.
        from test_huawei_hbn_uri import HbnUriHostTests
        for target in (MAC, GROUP, '224.0.0.1'):
            with self.subTest(target=target):
                result = HbnUriHostTests().deliver(discovery(), beta=True, destination=target)
                self.assertEqual(len(result[0]), 1)
                self.assertEqual(result[0][0][0], PHONE)
                self.assertEqual(result[1:], ([], [], 0))


if __name__ == '__main__':
    unittest.main()
