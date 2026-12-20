# SPDX-License-Identifier: GPL-3.0-only
"""4.2 LAN control. No network, credentials or phone required."""
import base64
import json
import sys
import unittest
from unittest.mock import Mock, patch

from test_huawei_discovery_legacy import Engine, HOST, LOCAL, mobile, runtime
from test_huawei_native_compat import record
import huawei_onehop as wire


ID = json.dumps({'UDID': 'A' * 64}, separators=(',', ':'))
EXT = 'summary:' + 'AB' * 20 + ',nbVer:9'
START = wire.Control(wire.SERVER, wire.start_server(LOCAL.address).decode())
OK = wire.Control(wire.CLIENT, wire.server_ready(63300).decode())


def announce(**updates):
    return mobile(**(dict(serviceData='', extendServiceData=EXT) | updates))


class Frames(unittest.TestCase):
    def test_t2stack_vectors(self):
        for raw, values in (
            (bytes.fromhex('0011 01 0002 6d00 02 0002 6400 03 0002 00ff'), ('m', 'd', b'\0\xff')),
            (bytes.fromhex('0010 01 0002 6d00 02 0002 6400 03 0001 00'), ('m', 'd', b'\0')),
        ):
            self.assertEqual(wire.encode_frame(*values), raw)
            self.assertEqual(wire.decode_frame(raw), values)
        largest = ('m' * 63, 'd' * 95, bytes(range(256)) * 2)
        self.assertEqual(len(wire.encode_frame(*largest)), wire.MAX_FRAME)
        self.assertEqual(wire.decode_frame(wire.encode_frame(*largest)), largest)
        for args in (('x' * 64, ID, b'a'), ('m', '文' * 32, b'a'), ('m', ID, b''),
                     ('m', ID, bytes(513)), ('m\0', ID, b'a'), ('m', '\n', b'a')):
            with self.assertRaises(ValueError):
                wire.encode_frame(*args)

    def test_no_truncation_duplicate_trailing_or_internal_nul(self):
        raw = wire.encode_frame('abc', ID, START.encode())
        for n in range(2, len(raw)):
            with self.assertRaises(ValueError):
                wire.decode_frame(n.to_bytes(2, 'big') + raw[2:n])
        for n, value in ((2, 2), (3, 255), (4, 3), (6, 0), (8, 1), (9, 1), (5, 0xff)):
            with self.assertRaises(ValueError):
                wire.decode_frame(raw[:n] + bytes([value]) + raw[n+1:])
        with self.assertRaises(ValueError):
            wire.decode_frame((len(raw) + 1).to_bytes(2, 'big') + raw[2:] + b'!')

    def test_control_and_coap_wire(self):
        for item in (START, OK, wire.Control(wire.SERVER, 'opaque', 'opaque')):
            self.assertEqual(wire.Control.decode(item.encode()), item)
            self.assertNotIn(item.payload, repr(item))
        for host in ('10.0.0.1', '192.168.30.22', '192.168.130.222'):
            raw = START.post(ID, host, b'abcdefgh')
            self.assertEqual(raw[:2], b'\x48\x02')
            self.assertEqual(raw[4:12], b'abcdefgh')
            option = {8:b'\x38', 13:b'\x3d\0', 15:b'\x3d\x02'}[len(host)]
            self.assertEqual(raw[12:], option + host.encode() + b'\x8bservice_msg\xff'
                             + wire.encode_frame(wire.SHARE, ID, START.encode()))
        with self.assertRaises(ValueError):
            START.post(ID, HOST, bytes(9))

    def test_limit_is_separate_from_retransmission_and_resets_after_expiry(self):
        gate = wire.Receiver(15)
        gate.observe(HOST, wire.route_id(HOST, ID), 0)
        frame = wire.encode_frame(wire.SHARE, ID, START.encode())
        def receive(i, at=0):
            return gate.receive(HOST, LOCAL.address, b'\x40\x02\x00' + bytes([i]), frame, at)
        for i in range(64):
            self.assertEqual(receive(i)[0], 'huawei_onehop_start')
        self.assertEqual(receive(0), ('huawei_onehop_repeated', None))
        self.assertEqual(receive(64), ('huawei_onehop_limited', None))
        gate.observe(HOST, wire.route_id(HOST, ID), 15)
        self.assertEqual(receive(64, 15)[0], 'huawei_onehop_start')

    def test_strict_control_values(self):
        for raw in (b'{}', b'[]', b'{"rev":"DMsgClient","payload":"x","iv":null}',
                    b'{"rev":"DMsgClient","payload":"x","iv":""}',
                    b'{"rev":"DMsgClient","payload":"x","payload":"y"}',
                    b'{"rev":"DMsgServer","payload":false}', b'{"rev":"DMsgClient","payload":"x","port":1}',
                    b'{"rev":"DMsgServer","payload":"\\ud800"}', START.encode() + b'\0', bytes(513)):
            with self.assertRaises(ValueError):
                wire.Control.decode(raw)
        for port in (63300, 63427):
            self.assertEqual(wire.parse_command(wire.CLIENT, wire.server_ready(port), HOST), port)
        for port in (True, 63299, 63428, 0, '63300', 63300.0, None):
            with self.assertRaises(ValueError):
                wire.parse_command(wire.CLIENT, json.dumps(dict(cmd='StartServerOK', port=port)).encode(), HOST)
        for raw in (wire.start_server(HOST), START.payload.replace(':1,', ':true,').encode(),
                    START.payload.replace(':1,', ':2,').encode(), OK.payload.encode()):
            with self.assertRaises(ValueError):
                wire.parse_command(wire.SERVER, raw, LOCAL.address)


class Exchange(unittest.TestCase):
    def setUp(self):
        self.session = Mock(authenticated=True, remote=HOST, local=LOCAL.address)
        self.session.start_listening.return_value = 63300
        self.session.receive_control.return_value = START.payload.encode()

    def test_listener_before_reply(self):
        state = wire.Negotiation(self.session)
        state.accept()
        self.assertEqual([c[0] for c in self.session.method_calls],
                         ['receive_control', 'start_listening', 'send_control'])
        self.session.send_control.assert_called_once_with(wire.CLIENT, OK.payload.encode())
        with self.assertRaises(ValueError):
            state.accept()

    def test_start_requires_verification_and_live_listener(self):
        for flag in (False, None, 1, 'true'):
            self.session.authenticated = flag
            with self.assertRaises(PermissionError):
                wire.Negotiation(self.session)
        self.session.authenticated = True
        self.session.start_listening.return_value = None
        with self.assertRaises(ValueError):
            wire.Negotiation(self.session).accept()
        self.session.start_listening.side_effect = OSError
        with self.assertRaises(OSError):
            wire.Negotiation(self.session).accept()
        self.session.send_control.assert_not_called()

    def test_only_one_response_from_unchanged_session(self):
        self.session.receive_control.return_value = OK.payload.encode()
        state = wire.Negotiation(self.session)
        state.request()
        self.session.send_control.assert_called_once_with(wire.SERVER, wire.start_server(HOST))
        state.connect()
        with self.assertRaises(ValueError):
            state.connect()
        self.session.connect_dmsg.assert_called_once_with(HOST, 63300)

    def test_receipt_cannot_complete_exchange_or_change_destination(self):
        for payload in (b'\x60\x41\0\0', OK.encode(), OK.payload[:-1].encode() + b',"dstIp":"127.0.0.1"}'):
            state = wire.Negotiation(self.session)
            state.request()
            self.session.receive_control.return_value = payload
            with self.assertRaises(ValueError):
                state.connect()
        with patch('huawei_onehop.time.monotonic', side_effect=[0, 0, 14, 15]):
            self.session.receive_control.return_value = OK.payload.encode()
            state = wire.Negotiation(self.session)
            state.request()
            with self.assertRaises(TimeoutError):
                state.connect()
        state = wire.Negotiation(self.session)
        state.request()
        self.session.remote = '192.168.30.18'
        with self.assertRaises(PermissionError):
            state.connect()
        self.session.connect_dmsg.assert_not_called()


class Runtime(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.clock = self.enterContext(patch('huawei_runtime.time'))
        self.clock.monotonic.return_value = 10
        self.engine = Engine()
        self.engine.scan_token = object()
        self.engine.scan_diagnostic = Mock()
        self.share = self.engine.huawei
        self.share.local = LOCAL
        self.share.listener = Mock()
        self.share.identity = '010203040506'
        self.share.enabled = True
        self.share.port = 12345
        self.share.emit = Mock()

    def send(self, data, host=HOST, port=5684):
        self.share.emit.reset_mock()
        self.share.datagram(record(data, host, port))
        return [(c.kwargs['host'], base64.b64decode(c.kwargs['data']))
                for c in self.share.emit.call_args_list if c.args == ('huawei_datagram',)]

    def test_receipt_is_not_a_connection(self):
        req = START.post(ID, LOCAL.address, b'ab')
        self.assertEqual(self.send(req), [])
        self.send(announce())
        self.assertEqual(self.send(req), [(HOST, b'\x62\x41' + req[2:6])])
        self.assertEqual(self.send(req), [])
        # Ensure distinct MIDs even if the random generator collides.
        reply = b'\x40\x02' + bytes([req[2] ^ 1, req[3]]) + OK.post(ID, LOCAL.address)[4:]
        self.assertEqual(self.send(reply), [(HOST, b'\x60\x41' + reply[2:4])])
        self.assertFalse(self.share.peers)
        self.assertIsNone(self.share.active)
        self.assertFalse(self.engine.busy)

    def test_unrelated_control_is_not_corruption_or_a_dmsg_request(self):
        self.send(announce())
        frame = wire.encode_frame(wire.SHARE, ID, b'{"rev":"MainCtrl","payload":"unrelated"}')
        header = START.post(ID, LOCAL.address).split(b'service_msg\xff', 1)[0]
        self.assertEqual(self.send(header + b'service_msg\xff' + frame), [])
        self.share.emit.assert_any_call('diagnostic', detail='huawei_onehop_mainctrl', phase='discovery')
        self.assertNotIn('unrelated', str(self.share.emit.call_args_list))

    def test_opaque_is_never_accepted_as_plaintext_or_logged(self):
        self.send(announce())
        req = wire.Control(wire.SERVER, 'sensitive-data', 'other-secret').post(ID, LOCAL.address)
        self.assertEqual(self.send(req), [(HOST, b'\x60\x41' + req[2:4])])
        calls = str(self.share.emit.call_args_list)
        self.assertIn('huawei_onehop_protected', calls)
        for secret in ('sensitive-data', 'other-secret', ID):
            self.assertNotIn(secret, calls)
        self.assertNotIn('huawei_onehop_start', calls)
        self.assertFalse(self.share.peers)

    def test_address_scope_identity_expiry_and_module(self):
        self.send(announce())
        raw = START.post(ID, LOCAL.address)
        for data in (START.post('different', LOCAL.address), START.post(ID, HOST), raw[:-1],
                     raw.replace(b'hwshare', b'xxshare'), b'\x50' + raw[1:],
                     raw.replace(b'\x8bservice_msg', b'\x8bservice_msg\x11\x32'),
                     raw.replace(b'\x8bservice_msg', b'\x8bservice_msg\x0bservice_msg')):
            self.assertEqual(self.send(data), [])
        self.assertEqual(self.send(raw, '192.168.30.4'), [])
        self.assertEqual(self.send(raw, port=7777), [])
        self.clock.monotonic.return_value += runtime.PEER_LIFETIME
        self.assertEqual(self.send(raw), [])

    def test_receiver_scope(self):
        req = START.post(ID, LOCAL.address)
        for field in ('trusted_only', '_observer_sleep', 'session'):
            self.send(announce())
            with patch.object(self.engine, field, True):
                self.assertEqual(self.send(req), [])
            self.assertEqual(self.send(req), [])
        self.send(announce())
        with patch.object(sys, '_androp_vendor_beta', False):
            self.assertEqual(self.send(req), [])
        self.share._close_listener()
        self.assertEqual(self.send(req), [])

    def test_ambiguous_identity_and_nbver(self):
        req = START.post(ID, LOCAL.address)
        self.send(announce(extendServiceData=EXT + ',nbVer:8'))
        self.assertEqual(self.send(req), [])
        self.send(announce())
        self.send(announce(deviceId='second'))
        self.assertEqual(self.send(req), [])

    def test_portless_picker_hint_does_not_add_a_sender_or_leak(self):
        self.engine.discovering = True
        direct = announce(mode=0)
        self.send(direct)
        self.assertFalse(self.share.onehop_visible())
        self.share.announce()
        with patch('engine.emit') as emit:
            self.send(direct)
            self.assertTrue(self.share.onehop_visible())
            fields = emit.call_args.kwargs
            self.assertIn('huawei_onehop', fields['lan_signals'])
            self.assertFalse(fields['peers'])
            self.assertNotIn(HOST, repr(fields))
        self.assertFalse(self.share.incoming_queries)
        self.engine.picker_token = object()
        self.assertFalse(self.share.onehop_visible())
