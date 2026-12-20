# SPDX-License-Identifier: GPL-3.0-only
"""HBN 4.2-shaped discovery to synthetic control, entirely in memory.

The C reference encodes the outer service frame only. No native UI, network,
actual phone request, session provider, or approval is simulated by this test.
"""
import base64
import importlib.util
import ipaddress
import json
import os
import socket
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import huawei_runtime as runtime

LOCAL = SimpleNamespace(address='192.168.30.2', interface='en0',
                        network=ipaddress.ip_network('192.168.30.0/24'))
PHONE = '192.168.30.3'
ID = json.dumps({'UDID': 'A' * 64}, separators=(',', ':'))
EXT = 'summary:' + 'AB' * 20 + ',nbVer:9'
MODULE = 'com.huawei.android.instantshare+hwshare'


def discovery(query, service=''):
    # HBN native-shaped CoAP: independent of the anDrop packet encoder.
    fields = dict(deviceId=ID, devicename='fixture phone', type=14, hicomversion='',
                  mode=1 if query else 0, deviceHash='', serviceData=service,
                  extendServiceData=EXT, wlanIp=PHONE, capabilityBitmap=[256], bType=0, bData='')
    if query:
        fields['coapUri'] = f'coap://{PHONE}/device_discover'
    host = b'\x3d\x01' + b'192.168.30.255' if query else b'\x3c' + LOCAL.address.encode()
    return (b'\x50\x02\x12\x34' + host + b'\x8d\x02device_discover\xff'
            + json.dumps(fields, separators=(',', ':')).encode() + b'\0')


def record(raw):
    return dict(data=base64.b64encode(raw).decode(), local=LOCAL.address, host=PHONE, port=5684)


class HbnJourney(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(socket, 'socket', side_effect=AssertionError('socket forbidden')))
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.clock = self.enterContext(patch.object(runtime, 'time')).monotonic
        self.clock.return_value = 10
        self.engine = Mock(huawei_enabled=True, scan_enabled=True, discovering=False, busy=False,
                           trusted_only=False, _observer_sleep=False, brand_hints={},
                           picker_token=object(), huawei_sender_at=None, session=None)
        self.engine.name = 'fixture Mac'
        self.share = runtime.HuaweiRuntime(self.engine, Mock())
        self.share.local, self.share.enabled = LOCAL, True
        self.share.identity, self.share.port, self.share.listener = 'B' * 64, 12345, Mock()
        self.share.emit = Mock()

    def deliver(self, data):
        self.share.emit.reset_mock()
        self.share.datagram(record(data))
        return [(c.kwargs['host'], base64.b64decode(c.kwargs['data']))
                for c in self.share.emit.call_args_list if c.args == ('huawei_datagram',)]

    def assert_query_reply(self):
        # A query is injected; there is no native UI or candidate tap here.
        host, reply = self.deliver(discovery(True))[0]
        self.assertEqual((host, reply[:2]), (PHONE, b'\x50\x02'))
        body = json.loads(reply.split(b'device_discover\xff', 1)[1][:-1])
        self.assertEqual((body['type'], body['bType'], body['mode']), (12, 0, 10))
        self.assertIn('summary:', body['extendServiceData'])
        self.assertNotIn('seqNo', body)

    @unittest.skipUnless(os.environ.get('HBN_T2STACK'), 'set HBN_T2STACK to the pinned local reference source')
    async def test_reference_control_receipt_and_incoming_boundary(self):
        self.assert_query_reply()
        # The public OpenHarmony C codec, pinned and hash-checked by the
        # existing reference, constructs only the outer frame independently.
        path = Path(__file__).resolve().parents[1] / 'scripts/research/huawei42/reference/service_msg.py'
        spec = importlib.util.spec_from_file_location('reference_service_msg', path)
        ref = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ref)
        inner = json.dumps({'cmd': 'StartServer', 'dmsgVersion': 1, 'dstIp': LOCAL.address}, separators=(',', ':'))
        message = json.dumps({'rev': 'DMsgServer', 'payload': inner}, separators=(',', ':')).encode()
        fields = dict(module=MODULE, deviceId=ID, messageHex=message.hex())
        with ref.reference(Path(os.environ['HBN_T2STACK'])) as codec:
            frame = codec.encode(fields)
            self.assertEqual(codec.decode(frame), fields)
        request = b'\x40\x02\x56\x78\x3c' + LOCAL.address.encode() + b'\x8bservice_msg\xff' + frame
        self.assertEqual(self.deliver(request), [(PHONE, b'\x60\x41\x56\x78')])
        self.assertFalse(self.share._incoming_candidates(PHONE))
        self.assertFalse(self.share.peers or self.share.active or self.share.senders)

        # An incoming stream is an artificial input, not a connection made by HBN.
        stream, children = Mock(), runtime.Processes()
        stream.peer_address.return_value = PHONE
        self.share.receiver = Mock()
        with patch.object(runtime, 'DISCOVERY_GRACE', .001):
            await self.share.receive(stream, children)
        self.share.emit.assert_any_call('diagnostic', detail='huawei_incoming_rejected', phase='huawei_hbn_no_tcp_route')
        self.share.receiver.transfer.auth.read_frame.assert_not_called()
        self.share.receiver.inspect_offer.assert_not_called()
        self.engine.approve_receive.assert_not_called()

    async def test_query_and_both_blocked_directions(self):
        self.assert_query_reply()
        stream, children = Mock(), runtime.Processes()
        stream.peer_address.return_value = PHONE
        self.share.receiver = Mock()
        with patch.object(runtime, 'DISCOVERY_GRACE', .001):
            await self.share.receive(stream, children)
        self.share.emit.assert_any_call('diagnostic', detail='huawei_incoming_rejected',
                                        phase='huawei_hbn_no_tcp_route')
        self.share.receiver.transfer.auth.read_frame.assert_not_called()
        self.share.receiver.inspect_offer.assert_not_called()
        self.engine.approve_receive.assert_not_called()
        self.assertFalse(self.share.active)

        # Mac picker receives the HBN response, with and without generic service
        # metadata. Neither form establishes a file destination.
        self.engine.discovering = True
        self.share.announce()
        for service in ('', 'port:33651,'):
            self.clock.return_value += 1
            self.deliver(discovery(False, service))
            self.assertTrue(self.share.onehop_visible())
            self.assertEqual(self.share.visible_peers(), [])
        self.engine.start_outgoing.reset_mock()
        await self.share.send('fixture-unavailable', [], 'fixture', None)
        self.engine.start_outgoing.assert_not_called()
        self.assertEqual(self.engine.update.call_args.args[1], 'failed')
        self.assertFalse(self.share.senders or self.share.active)

    async def test_non_beta_observation_does_not_create_correlation(self):
        with patch.object(sys, '_androp_vendor_beta', False):
            self.deliver(discovery(True))
        self.assertFalse(self.share._hbn_discoveries)
        stream, children = Mock(), runtime.Processes()
        stream.peer_address.return_value = PHONE
        with patch.object(runtime, 'DISCOVERY_GRACE', .001):
            await self.share.receive(stream, children)
        self.share.emit.assert_any_call('diagnostic', detail='huawei_incoming_rejected',
                                        phase='undiscovered_peer')

    async def test_busy_source_and_beta_gating(self):
        self.assert_query_reply()
        self.share.receiver = Mock()
        for busy, host, beta, phase in (
                (True, PHONE, True, 'busy'),
                (False, '192.168.30.4', True, 'undiscovered_peer'),
                (False, PHONE, False, 'undiscovered_peer')):
            with self.subTest(busy=busy, host=host, beta=beta):
                self.engine.busy = busy
                self.share.emit.reset_mock()
                stream, children = Mock(), runtime.Processes()
                stream.peer_address.return_value = host
                with patch.object(sys, '_androp_vendor_beta', beta), patch.object(runtime, 'DISCOVERY_GRACE', .001):
                    await self.share.receive(stream, children)
                self.share.emit.assert_any_call('diagnostic', detail='huawei_incoming_rejected', phase=phase)
                self.share.receiver.transfer.auth.read_frame.assert_not_called()
                self.engine.approve_receive.assert_not_called()


if __name__ == '__main__':
    unittest.main()
