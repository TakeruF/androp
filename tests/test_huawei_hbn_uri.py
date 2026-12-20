# SPDX-License-Identifier: GPL-3.0-only
"""Check HBN discovery classification at the in-memory UDP adapter boundary."""
import base64
import ipaddress
import json
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import huawei_runtime as runtime


MAC = '192.168.53.2'
PHONE = '192.168.53.3'
LOCAL = SimpleNamespace(address=MAC, network=ipaddress.ip_network('192.168.53.0/24'))
GROUP = str(LOCAL.network.broadcast_address)
RETURN_URI = f'coap://{PHONE}/device_discover'


def discovery(recipient=None, *, confirmable=False, **changes):
    # Match the public task610 query fixture with seqNo removed. Encode the
    # option deltas independently of the production discovery encoder.
    fields = {
        'deviceId': '{"UDID":"test-phone"}', 'devicename': 'Test Phone', 'type': 14,
        'mode': 1, 'wlanIp': PHONE, 'capabilityBitmap': [256], 'bType': 0,
        'extendServiceData': 'summary:000102030405060708090A0B0C0D0E0F10111213,nbVer:9',
        'serviceData': '', 'coapUri': RETURN_URI,
    }
    fields.update(changes)
    if fields['coapUri'] is None:
        del fields['coapUri']
    header = (b'\x40' if confirmable else b'\x50') + b'\x02\x12\x34'
    if recipient is None:
        options = b'\xbd'
    else:
        host = recipient.encode('ascii')
        options = (bytes([0x30 + len(host)]) if len(host) < 13
                   else bytes([0x3d, len(host) - 13])) + host + b'\x8d'
    return (header + options + b'\x02device_discover\xff'
            + json.dumps(fields, separators=(',', ':')).encode('ascii') + b'\0')


class HbnUriHostTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(runtime.time, 'monotonic', return_value=10))

    def deliver(self, data, *, beta, source=PHONE, **settings):
        engine = Mock(huawei_enabled=True, scan_enabled=True, trusted_only=False,
                      _observer_sleep=False, busy=False, discovering=False, brand_hints={})
        engine.configure_mock(name='Test Mac', **settings)
        share = runtime.HuaweiRuntime(engine, Mock())
        share.local, share.enabled, share.port = LOCAL, True, 12345
        share.identity, share.listener, share._nearby_summary = 'test-mac', Mock(), bytes(20)
        wait = share._awaiting_discovery = runtime._DiscoveryWait(source, Mock())
        with patch.object(sys, '_androp_vendor_beta', beta, create=True):
            share.datagram(dict(host=source, local=MAC, port=5684, data=base64.b64encode(data).decode()))
            replies = [(call.kwargs['host'], base64.b64decode(call.kwargs['data']))
                       for call in share.emit.call_args_list if call.args == ('huawei_datagram',)]
            visible = share.visible_peers()
            candidates = [peer['port'] for peer in share._incoming_candidates(source)]
        return replies, visible, candidates, wait.event.set.call_count

    def test_implicit_hbn_query_has_no_tcp_candidate_or_response_without_destination(self):
        for beta in (False, True):
            for service in ('', 'role:other,port:33651,'):
                with self.subTest(beta=beta, service=service):
                    replies, visible, candidates, wakes = self.deliver(discovery(serviceData=service), beta=beta)
                    headers = [(host, packet[:2]) for host, packet in replies]
                    self.assertEqual((headers, len(visible), candidates, wakes), ([], 0, [], 0))

    def test_explicit_hbn_discovery_retains_non_reply_and_visibility_gate(self):
        for destination in (MAC, GROUP, '224.0.0.1'):
            for uri in (RETURN_URI, f'coap://{PHONE}:5684/device_discover'):
                with self.subTest(destination=destination, uri=uri):
                    data = discovery(destination, serviceData='port:33651,', coapUri=uri)
                    replies, visible, candidates, wakes = self.deliver(data, beta=True)
                    (reply_host, reply), = replies
                    self.assertEqual((reply_host, reply[:2]), (PHONE, b'\x50\x02'))
                    body = json.loads(reply.split(b'device_discover\xff', 1)[1][:-1])
                    self.assertEqual((body['bType'], body['mode'], body['type'], body['wlanIp']), (0, 10, 12, MAC))
                    self.assertTrue({'seqNo', 'coapUri'}.isdisjoint(body))
                    self.assertEqual((visible, candidates, wakes), ([], [], 0))
                    self.assertEqual(self.deliver(data, beta=False), ([], [], [], 0))
                    self.assertEqual(self.deliver(data, beta=True, trusted_only=True), ([], [], [], 0))

    def test_query_requires_a_lan_source_matching_return_uri_and_an_allowed_recipient(self):
        cases = (
            (discovery(PHONE), PHONE),
            (discovery('192.168.53.4'), PHONE),
            (discovery(MAC, coapUri=f'coap://{MAC}/device_discover'), PHONE),
            (discovery(MAC, coapUri=f'coap://{PHONE}:5683/device_discover'), PHONE),
            (discovery(MAC, wlanIp='192.168.54.3', coapUri='coap://192.168.54.3/device_discover'), '192.168.54.3'),
            (discovery(MAC, mode=10), PHONE),
        )
        for data, source in cases:
            with self.subTest(data=data, source=source):
                self.assertEqual(self.deliver(data, beta=True, source=source), ([], [], [], 0))

    def test_omitted_uri_host_keeps_other_discovery_formats(self):
        cases = (
            ({'seqNo': 9}, True),
            ({'coapUri': None}, True),
            ({'mode': 10, 'coapUri': None}, False),
            ({'mode': 10, 'coapUri': None, 'confirmable': True}, False),
            ({'extendServiceData': ''}, True),
            ({'bType': 5}, False),
        )
        for beta in (False, True):
            for fields, query in cases:
                with self.subTest(beta=beta, fields=fields), patch.object(sys, '_androp_vendor_beta', beta, create=True):
                    data = discovery(serviceData='port:33651,', **fields)
                    peer, confirmable, mid = runtime.decode_advertisement(
                        data, PHONE, LOCAL, include_queries=True, allow_nearby=beta)
                    self.assertEqual((peer['port'], confirmable, mid), (33651, fields.get('confirmable', False), b'\x12\x34'))
                    self.assertEqual(bool(peer.get('legacy_query')), query)
