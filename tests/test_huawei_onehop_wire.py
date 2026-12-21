# SPDX-License-Identifier: GPL-3.0-only
"""Offline C NSTACKX service wire vs. the Mac datagram entry point."""
import base64
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

from test_huawei_discovery_legacy import Engine, HOST, LOCAL, runtime
from test_huawei_hbn_discovery import direct
from test_huawei_onehop import ID, START, announce

REFERENCE = Path(__file__).resolve().parents[1] / 'scripts/research/huawei42/reference'
T2STACK = os.environ.get('HUAWEI_T2STACK') or os.environ.get('HBN_T2STACK')
SHARE = 'com.huawei.android.instantshare+hwshare'
MAIN = b'{"rev":"MainCtrl","payload":"fixture"}'


@unittest.skipUnless(T2STACK, 'set HUAWEI_T2STACK or HBN_T2STACK to the pinned local public source')
class OneHopWire(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(sys, 'path', [str(REFERENCE), *sys.path]):
            from service_wire import reference, exchange
        cls.executable = cls.enterClassContext(reference(Path(T2STACK).resolve()))
        cls.exchange = staticmethod(exchange)

    def setUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.enterContext(patch.object(runtime.time, 'monotonic', return_value=10))
        self.engine = Engine()
        self.share = self.engine.huawei
        self.share.local = LOCAL
        self.share.identity = 'fixture-local'
        self.share.listener = Mock()
        self.share.port = 12345
        self.share.enabled = True
        self.share.emit = Mock()

    def deliver(self, packet, port=5684, *, destination=LOCAL.address):
        self.share.emit.reset_mock()
        self.share.datagram(dict(host=HOST, local=LOCAL.address, destination=destination,
                                 port=port, data=base64.b64encode(packet).decode()))
        diagnostics = {c.kwargs['detail'] for c in self.share.emit.call_args_list
                       if c.args == ('diagnostic',)}
        replies = [(c.kwargs['host'], base64.b64decode(c.kwargs['data']))
                   for c in self.share.emit.call_args_list if c.args == ('huawei_datagram',)]
        self.assertFalse(self.share.peers)
        self.assertFalse(self.share.incoming_queries)
        self.assertIsNone(self.share.active)
        self.assertFalse(self.engine.busy)
        diagnostic_output = str([c for c in self.share.emit.call_args_list if c.args == ('diagnostic',)])
        for value in ('fixture', ID, HOST):
            self.assertNotIn(value, diagnostic_output)
        return diagnostics, replies

    def exchange_wire(self, body, module=SHARE, identity=ID):
        result = self.exchange(self.executable, module, identity, body)
        self.assertEqual(result['uri'], f'coap://{LOCAL.address}/service_msg')
        self.assertEqual(result['source_port'], '5684')
        self.assertEqual(result['destination_port'], '5684')
        self.assertEqual(result['callback'], '1')
        raw = bytes.fromhex(result['request'])
        response = bytes.fromhex(result['response'])
        options = b'\x3c' + LOCAL.address.encode() + b'\x8bservice_msg\xff'
        self.assertEqual(raw[:2], b'\x40\x02')
        self.assertEqual(raw[4:4 + len(options)], options)
        frame_size = len(raw) - (4 + len(options))
        self.assertEqual(frame_size, 11 + len(module) + 1 + len(identity) + 1 + len(body))
        self.assertEqual(response, b'\x60\x41' + raw[2:4])
        return raw, int(result['source_port']), response

    def test_transport_delivers_dmsg_receipt_after_share_query(self):
        self.assertTrue(self.deliver(announce(), destination=str(LOCAL.network.broadcast_address))[1])
        packet, port, response = self.exchange_wire(START.encode())
        diagnostics, replies = self.deliver(packet, port)
        self.assertIn('huawei_onehop_start', diagnostics)
        self.assertEqual(replies, [(HOST, response)])

    def test_mainctrl_is_observed_without_claiming_module_delivery(self):
        self.deliver(announce(), destination=str(LOCAL.network.broadcast_address))
        packet, port, _ = self.exchange_wire(MAIN)
        diagnostics, replies = self.deliver(packet, port)
        self.assertIn('huawei_service_msg_seen', diagnostics)
        self.assertIn('huawei_onehop_mainctrl', diagnostics)
        self.assertFalse(replies)

    def test_portless_candidate_alone_does_not_match_passive_service_post(self):
        diagnostics, _ = self.deliver(direct())
        self.assertIn('huawei_summary_no_port', diagnostics)
        packet, port, _ = self.exchange_wire(MAIN)
        diagnostics, replies = self.deliver(packet, port)
        self.assertIn('huawei_service_msg_seen', diagnostics)
        self.assertEqual(diagnostics, {'huawei_service_msg_seen', 'huawei_onehop_mainctrl_no_route'})
        self.assertFalse(replies)

    def test_mainctrl_identity_mismatch_has_no_receipt(self):
        self.deliver(announce(), destination=str(LOCAL.network.broadcast_address))
        packet, port, _ = self.exchange_wire(MAIN, identity='different')
        diagnostics, replies = self.deliver(packet, port)
        self.assertEqual(diagnostics, {'huawei_service_msg_seen', 'huawei_onehop_mainctrl_id_mismatch'})
        self.assertEqual(replies, [])

    def test_mainctrl_conflict_has_no_receipt(self):
        self.deliver(announce(), destination=str(LOCAL.network.broadcast_address))
        self.deliver(direct(deviceId='different'))
        packet, port, _ = self.exchange_wire(MAIN)
        diagnostics, replies = self.deliver(packet, port)
        self.assertEqual(diagnostics, {'huawei_service_msg_seen', 'huawei_onehop_mainctrl_conflict'})
        self.assertEqual(replies, [])

    def test_unrelated_module_keeps_other_classification(self):
        self.deliver(announce(), destination=str(LOCAL.network.broadcast_address))
        packet, port, _ = self.exchange_wire(MAIN, module='other.module')
        diagnostics, replies = self.deliver(packet, port)
        self.assertEqual(diagnostics, {'huawei_service_msg_seen', 'huawei_onehop_other'})
        self.assertEqual(replies, [])

    def test_maximum_public_binary_frame_is_recognized_before_dispatch(self):
        body = bytes(range(256)) * 2
        packet, port, _ = self.exchange_wire(body, 'm' * 63, 'd' * 95)
        self.assertEqual(len(packet), 713)
        diagnostics, replies = self.deliver(packet, port)
        self.assertIn('huawei_service_msg_seen', diagnostics)
        self.assertIn('huawei_onehop_other', diagnostics)
        self.assertFalse(replies)

    def test_wrong_source_port_is_filtered_before_the_service_callback(self):
        self.deliver(announce(), destination=str(LOCAL.network.broadcast_address))
        packet, port, _ = self.exchange_wire(START.encode())
        self.assertEqual(self.deliver(packet, port + 1), (set(), []))
