# SPDX-License-Identifier: GPL-3.0-only
"""CoAP diagnostic boundary checks with in-memory datagrams only."""
import base64
import ipaddress
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import huawei_runtime as runtime

LOCAL = SimpleNamespace(address='192.168.30.2', network=ipaddress.ip_network('192.168.30.0/24'))
HOST = '192.168.30.3'
# NON POST with 0xff in both the message ID and the token.
HEADER = b'\x52\x02\xff\x34\xff\x21'
RESOURCE = b'\xbd\x02device_discover'
OPTIONS = RESOURCE + b'\x11\x32'
RECORD = dict(deviceId='private-device', type=14, devicename='private-name', bType=5,
              mode=10, wlanIp=HOST, capabilityBitmap=[256], serviceData='port:5454,')


def wire(payload, options=OPTIONS):
    return HEADER + options + b'\xff' + payload


class HuaweiLANShapes(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.clock = self.enterContext(patch('huawei_runtime.time'))
        self.clock.monotonic.return_value = 100
        self.emit = Mock()
        self.engine = Mock(huawei_enabled=True, discovering=False, busy=False)
        self.runtime = runtime.HuaweiRuntime(self.engine, self.emit)
        self.runtime.enabled, self.runtime.local = True, LOCAL

    def deliver(self, packet, host=HOST, **changes):
        obj = dict(local=LOCAL.address, host=host, port=5684, data=base64.b64encode(packet).decode())
        self.runtime.datagram({**obj, **changes})

    def shapes(self):
        return [c.kwargs['coap_shape'] for c in self.emit.call_args_list
                if c.args == ('diagnostic',) and c.kwargs.get('detail') == 'huawei_discovery_shape'
                and c.kwargs.get('phase') == 'discovery']

    def test_control_envelope_has_only_a_bounded_beta_observation(self):
        address = LOCAL.address.encode()
        path = bytes([0x30 + len(address)]) + address + b'\x8bservice_msg'
        packet = wire(b'private-control', path)
        with patch('huawei_runtime.json.loads') as loads:
            for invalid in (path + b'\x01x', path.replace(address, HOST.encode()), path[:-1]):
                self.deliver(wire(b'private-control', invalid))
            self.deliver(packet, port=5683)
            self.deliver(packet, host='10.0.0.1')
            self.deliver(wire(b'', path))
            with patch.object(sys, '_androp_vendor_beta', False):
                self.deliver(packet)
            self.assertNotIn('huawei_service_msg_seen', str(self.emit.call_args_list))
            self.emit.reset_mock()
            self.deliver(packet)
            self.deliver(packet)
            loads.assert_not_called()
        self.emit.assert_called_once_with('diagnostic', detail='huawei_service_msg_seen', phase='discovery')
        self.assertFalse(self.runtime.peers or self.runtime.responses or self.runtime.incoming_queries)

    def test_portless_summary_is_not_a_send_or_receive_route(self):
        summary = 'summary:' + 'ABC0' * 10
        record = dict(RECORD, bType=0, serviceData='')
        for value in (summary[:-1], summary + ',' + summary, summary + ',nick:' + '名' * 25,
                      'summary:' + 'X' * 40, summary + '0'):
            self.deliver(wire(json.dumps(dict(record, extendServiceData=value)).encode()))
        self.assertNotIn('huawei_summary_no_port', str(self.emit.call_args_list))
        self.deliver(wire(json.dumps(dict(record, extendServiceData=summary + ',nbVer:9')).encode()))
        self.emit.assert_any_call('diagnostic', detail='huawei_summary_no_port', phase='discovery')
        self.assertNotIn(summary, str(self.emit.call_args_list))
        self.assertFalse(self.runtime.peers or self.runtime.responses or self.runtime.incoming_queries)

    def test_known_names_in_order_no_nested_keys_and_single_decode(self):
        data = json.dumps({**RECORD, 'private-key': {'deviceHash': 'secret'},
                           'deviceHash': 'private-hash', 'private-key-2': 5, 'seqNo': 123456}).encode()
        with patch('huawei_runtime.json.loads', wraps=json.loads) as loads:
            self.deliver(wire(data))
            loads.assert_called_once()
        self.assertEqual(self.shapes(), [dict(options=[dict(tag=11, bytes=15), dict(tag=12, bytes=1)],
                                             payloadBytes=len(data),
                                             fields=[*RECORD, 'other', 'deviceHash', 'other', 'seqNo'])])
        self.assertEqual(len(self.runtime.peers), 1)
        for secret in ('private', 'secret', HOST, LOCAL.address, '5454', '123456'):
            self.assertNotIn(secret, str(self.emit.call_args_list))
            self.assertNotIn(secret, str(self.runtime._discovery_shapes))

    def test_legacy_uri_host_and_c_terminator(self):
        address = LOCAL.address.encode()
        options = bytes([0x30 + len(address)]) + address + b'\x8d\x02device_discover'
        data = json.dumps(dict(RECORD, bType=0, bData='', hicomversion='', extendServiceData='secret')).encode()
        self.deliver(wire(data + b'\0', options))
        self.assertEqual(self.shapes(), [dict(options=[dict(tag=3, bytes=len(address)), dict(tag=11, bytes=15)],
                                             payloadBytes=len(data) + 1,
                                             fields=[*RECORD, 'bData', 'hicomversion', 'extendServiceData'])])
        self.assertTrue(next(iter(self.runtime.peers.values()))['legacy'])

    def test_unrecognized_option_rejection_is_unchanged_and_does_not_parse_payload(self):
        payload = json.dumps(RECORD).encode()
        with patch('huawei_runtime.json.loads') as loads:
            self.deliver(wire(payload, OPTIONS + b'\x10\x00\xd3\x00abc'))
            loads.assert_not_called()
        self.assertEqual(self.shapes(), [dict(options=[dict(tag=11, bytes=15), dict(tag=12, bytes=1),
                                                       dict(tag=13, bytes=0), dict(tag=13, bytes=0),
                                                       dict(tag=26, bytes=3)],
                                             payloadBytes=len(payload), fields=[])])
        self.emit.assert_any_call('diagnostic', detail='huawei_discovery_rejected',
                                  phase='discovery_resource', error_type='ValueError')
        self.assertFalse(self.runtime.peers or self.runtime.responses or self.runtime.incoming_queries)

    def test_maximum_packet_and_option_count_use_extended_lengths(self):
        # Extended delta and length. Include a marker byte within the final
        # option, which must not be interpreted as the start of the payload.
        delta = (65535 - 12 - 269).to_bytes(2, 'big')
        options = RESOURCE + b'\x10' + b'\x00' * 13 + b'\xee' + delta + b'\x00\x00' + b'\xff' * 269
        length = 8192 - len(HEADER) - len(options) - 1
        self.deliver(wire(b'X' * length, options))
        shape, = self.shapes()
        self.assertEqual(shape['options'], [dict(tag=11, bytes=15)] + [dict(tag=12, bytes=0)] * 14
                         + [dict(tag=65535, bytes=269)])
        self.assertEqual(shape['payloadBytes'], length)
        self.assertFalse(self.runtime.peers)

    def test_empty_malformed_or_rejected_records_do_not_change_routing(self):
        self.deliver(HEADER + OPTIONS)
        self.deliver(wire(b'{"secret":5,"secret":2}'))
        self.deliver(wire(b'\x80secret', RESOURCE))
        value = dict(RECORD, bType=1, **{f'secret-{index}': 'secret' for index in range(30)})
        self.deliver(wire(json.dumps(value).encode()))
        self.assertEqual([s['fields'] for s in self.shapes()], [[], [], [], [*RECORD] + ['other'] * 16])
        self.assertEqual(self.shapes()[0]['payloadBytes'], 0)
        self.assertNotIn('secret', str(self.emit.call_args_list))
        self.assertFalse(self.runtime.peers or self.runtime.responses or self.runtime.incoming_queries)

    def test_ambiguous_resources_invalid_options_and_unselected_hosts_have_no_shape(self):
        for packet in (b'\x60\x00\xff\x34', HEADER + RESOURCE[:-1],
                       wire(b'body', RESOURCE + b'\x0d\x02device_discover'),
                       wire(b'body', RESOURCE + b'\x01x'), wire(b'body', RESOURCE + b'\x13xy'),
                       wire(b'body', RESOURCE + b'\x10' + b'\x00' * 15),
                       wire(b'body', RESOURCE + b'\xe0\xff\xff'),
                       wire(b'device_discover', b'\xbd\x02other_discovery'),
                       wire(b'X' * 8192), wire(b'body', OPTIONS + b'\xf0')):
            self.deliver(packet)
        for changes in (dict(host=LOCAL.address), dict(host='192.168.31.4'), dict(host='8.8.8.8'),
                        dict(local='192.168.30.4'), dict(port=5683)):
            self.deliver(wire(b'body'), **changes)
        self.engine.huawei_enabled = False
        self.deliver(wire(b'body'))
        self.assertFalse(self.shapes())
        self.assertFalse(hasattr(self.runtime, '_discovery_shapes'))

    def test_shape_budget_across_hosts_excludes_payload_length_churn(self):
        for index in range(1, 50):
            self.deliver(wire(json.dumps(dict(RECORD, seqNo=index)).encode()), host=f'192.168.30.{index+3}')
        self.assertEqual(len(self.shapes()), 1)
        for length in range(8):
            self.deliver(wire(b'body', OPTIONS + bytes([0x10 + length]) + b'X' * length))
        self.assertEqual(len(self.shapes()), 6)
        self.assertEqual(len(self.runtime._discovery_shapes), 6)
        self.clock.monotonic.return_value = 159.99
        self.deliver(wire(b'other'))
        self.assertEqual(len(self.shapes()), 6)
        self.clock.monotonic.return_value = 160
        self.deliver(wire(json.dumps(dict(RECORD, seqNo=1)).encode()))
        self.assertEqual(self.shapes()[6:], self.shapes()[:1])

    def test_standard_build_keeps_endpoint_without_collecting_shape(self):
        for flag in (False, None, 1, 'yes'):
            with patch.object(sys, '_androp_vendor_beta', flag):
                self.deliver(wire(json.dumps(RECORD).encode()))
                self.deliver(wire(b'malformed'))
        self.assertEqual(len(self.runtime.peers), 1)
        self.assertFalse(self.shapes())
        self.assertFalse(hasattr(self.runtime, '_discovery_shapes'))
