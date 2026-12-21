# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic Huawei 4.2 service transport entry checks without network I/O."""
import base64
import struct
import sys
import unittest
from unittest.mock import Mock, patch

from test_huawei_discovery_legacy import Engine, HOST, LOCAL, runtime
from test_huawei_native_compat import record
from test_huawei_onehop import ID, START, announce
import huawei_onehop as wire


def service_post(message, mid):
    # Public nStackX layout. Build independently from anDrop's frame and POST encoders.
    units = (wire.SHARE.encode() + b'\0', ID.encode() + b'\0', message)
    body = b''.join(struct.pack('!BH', tag, len(value)) + value
                    for tag, value in enumerate(units, 1))
    frame = struct.pack('!H', len(body) + 2) + body
    host = LOCAL.address.encode()
    token = b'ab'
    header = b'\x42\x02' + mid.to_bytes(2, 'big') + token
    return header + bytes([0x30 | len(host)]) + host + b'\x8bservice_msg\xff' + frame


class HuaweiOneHopEntryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.enterContext(patch('huawei_runtime.time.monotonic', return_value=10))
        self.engine = Engine()
        self.share = self.engine.huawei
        self.share.local = LOCAL
        self.share.listener = Mock()
        self.share.identity = 'fixture-local'
        self.share.port = 12345
        self.share.enabled = True
        self.share.emit = Mock()

    def dispatch(self, raw):
        self.share.emit.reset_mock()
        self.share.datagram(record(raw))
        return [(c.kwargs['host'], base64.b64decode(c.kwargs['data']))
                for c in self.share.emit.call_args_list if c.args == ('huawei_datagram',)]

    def assert_diagnostic(self, code):
        self.share.emit.assert_any_call('diagnostic', detail=code, phase='discovery')

    def assert_no_transfer(self):
        self.assertFalse(self.share.peers)
        self.assertFalse(self.share.incoming_queries)
        self.assertIsNone(self.share.active)
        self.assertFalse(self.engine.busy)

    def test_mainctrl_dispatch_and_later_dmsg_receipt_while_listening(self):
        # MainCtrl is a separate native dispatch label. The body is synthetic
        # and carries no assertion about the first request from a real phone.
        self.assertFalse(self.engine.discovering)
        self.dispatch(announce())
        main = service_post(b'{"rev":"MainCtrl","payload":"fixture"}', 1)
        self.assertEqual(self.dispatch(main), [])
        self.assert_diagnostic('huawei_service_msg_seen')
        self.assert_diagnostic('huawei_onehop_mainctrl')
        self.assert_no_transfer()

        dmsg = service_post(START.encode(), 2)
        self.assertEqual(self.dispatch(dmsg), [(HOST, b'\x62\x41' + dmsg[2:6])])
        self.assert_diagnostic('huawei_onehop_start')
        self.assert_diagnostic('huawei_onehop_receipt')
        self.assert_no_transfer()

    def test_mainctrl_scope_and_existing_classifications(self):
        gate = wire.Receiver(10)
        header = b'\x40\x02\x00\x01'
        def receive(message, host=HOST, identity=ID, module=wire.SHARE, now=1):
            frame = wire.encode_frame(module, identity, message)
            return gate.receive(host, LOCAL.address, header, frame, now)

        main = b'{"rev":"MainCtrl","payload":"opaque","iv":"opaque"}'
        self.assertEqual(receive(main), ('huawei_onehop_mainctrl_no_route', None))
        gate.observe(HOST, wire.route_id(HOST, ID), 0)
        self.assertEqual(receive(main), ('huawei_onehop_mainctrl', None))
        self.assertEqual(receive(main, identity='different'), ('huawei_onehop_mainctrl_id_mismatch', None))
        self.assertEqual(receive(main, host='192.0.2.12'), ('huawei_onehop_mainctrl_no_route', None))
        self.assertEqual(receive(main, module='another'), ('huawei_onehop_other', None))
        for invalid in (b'{"rev":"MainCtrl","payload":""}',
                        b'{"rev":"MainCtrl","payload":false}',
                        b'{"rev":"MainCtrl","payload":"a","payload":"b"}',
                        b'{"rev":"MainCtrl","payload":"a","extra":1}', b'not-json'):
            self.assertEqual(receive(invalid), ('huawei_onehop_invalid', None))
        self.assertEqual(receive(b'{"rev":"Other","payload":"a"}'),
                         ('huawei_onehop_other', None))
        self.assertEqual(receive(main, now=10), ('huawei_onehop_mainctrl_no_route', None))
        self.assertFalse(gate._received)
        gate.observe(HOST, wire.route_id(HOST, ID), 11)
        gate.observe(HOST, wire.route_id(HOST, 'different'), 11)
        self.assertEqual(receive(main, now=11), ('huawei_onehop_mainctrl_conflict', None))

    def test_mainctrl_no_route_and_mismatch_while_picker_closed(self):
        self.assertFalse(self.engine.discovering)
        main = service_post(b'{"rev":"MainCtrl","payload":"fixture-private"}', 10)
        self.assertEqual(self.dispatch(main), [])
        self.assert_diagnostic('huawei_onehop_mainctrl_no_route')
        self.assert_no_transfer()
        self.share._onehop.observe(HOST, wire.route_id(HOST, 'different'), 10)
        self.assertEqual(self.dispatch(main), [])
        self.assert_diagnostic('huawei_onehop_mainctrl_id_mismatch')
        self.share._onehop.observe(HOST, wire.route_id(HOST, ID), 10)
        self.assertEqual(self.dispatch(main), [])
        self.assert_diagnostic('huawei_onehop_mainctrl_conflict')
        self.assertNotIn('fixture-private', str(self.share.emit.call_args_list))
        self.assertNotIn(ID, str(self.share.emit.call_args_list))
        self.assertNotIn(HOST, str(self.share.emit.call_args_list))
        self.assert_no_transfer()

    def test_mainctrl_does_not_refresh_or_expand_route_table(self):
        gate = wire.Receiver(10)
        main = wire.encode_frame(wire.SHARE, ID, b'{"rev":"MainCtrl","payload":"fixture"}')
        header = b'\x40\x02\x00\x01'
        gate.observe(HOST, wire.route_id(HOST, ID), 0)
        before = dict(gate._routes)
        for now in (1, 9.999):
            self.assertEqual(gate.receive(HOST, LOCAL.address, header, main, now),
                             ('huawei_onehop_mainctrl', None))
            self.assertEqual(gate._routes, before)
            self.assertFalse(gate._received)
        self.assertEqual(gate.receive(HOST, LOCAL.address, header, main, 10),
                         ('huawei_onehop_mainctrl_no_route', None))
        self.assertFalse(gate._routes)
        for n in range(64):
            host = f'192.0.2.{n + 1}'
            gate.observe(host, wire.route_id(host, ID), 11)
        before = dict(gate._routes)
        self.assertEqual(gate.receive(HOST, LOCAL.address, header, main, 12),
                         ('huawei_onehop_mainctrl_no_route', None))
        self.assertEqual(gate._routes, before)
        self.assertFalse(gate._received)

    def test_mainctrl_duplicate_diagnostic_is_limited_and_opaque(self):
        self.dispatch(announce())
        main = service_post(b'{"rev":"MainCtrl","payload":"fixture-private","iv":"fixture-secret"}', 5)
        self.assertEqual(self.dispatch(main), [])
        self.assert_diagnostic('huawei_onehop_mainctrl')
        self.assertNotIn('fixture-private', str(self.share.emit.call_args_list))
        self.assertNotIn('fixture-secret', str(self.share.emit.call_args_list))
        self.assertEqual(self.dispatch(main), [])
        self.assertFalse(any(call.kwargs.get('detail') == 'huawei_onehop_mainctrl'
                             for call in self.share.emit.call_args_list))
        self.assert_no_transfer()

    def test_binary_service_body_passes_outer_codec_without_a_dmsg_receipt(self):
        # Unit 3 is binary in the public transport. This fixture has no
        # control meaning and is deliberately outside the DMsg JSON grammar.
        message = b'\0\xff'
        packet = service_post(message, 3)
        self.dispatch(announce())
        with self.assertRaises(runtime._DiscoveryObservation) as observation:
            runtime.decode_advertisement(packet, HOST, LOCAL, allow_nearby=True)
        self.assertEqual(str(observation.exception), 'huawei_service_msg_seen')
        header, frame = observation.exception.service
        self.assertEqual(header, packet[:6])
        self.assertEqual(wire.decode_frame(frame), (wire.SHARE, ID, message))
        self.assertEqual(self.dispatch(packet), [])
        self.assert_diagnostic('huawei_onehop_invalid')
        self.assert_no_transfer()
