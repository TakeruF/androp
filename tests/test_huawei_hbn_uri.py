# SPDX-License-Identifier: GPL-3.0-only
"""Check HBN discovery classification at the in-memory UDP adapter boundary."""
import base64
import ipaddress
import json
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import huawei_runtime as runtime


MAC = '192.168.53.2'
PHONE = '192.168.53.3'
LOCAL = SimpleNamespace(address=MAC, network=ipaddress.ip_network('192.168.53.0/24'))
GROUP = str(LOCAL.network.broadcast_address)
RETURN_URI = f'coap://{PHONE}/device_discover'


def discovery(recipient=None, *, confirmable=False, uri_port=None, **changes):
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
    if uri_port is not None:
        if recipient is None:
            options = b'\x72' + uri_port.to_bytes(2, 'big') + b'\x4d'
        else:
            options = options[:-1] + b'\x42' + uri_port.to_bytes(2, 'big') + b'\x4d'
    return (header + options + b'\x02device_discover\xff'
            + json.dumps(fields, separators=(',', ':')).encode('ascii') + b'\0')


class HbnUriHostTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(runtime.time, 'monotonic', return_value=10))

    def deliver(self, data, *, beta, source=PHONE, destination=None, port=5684, local=MAC, **settings):
        engine = Mock(huawei_enabled=True, scan_enabled=True, trusted_only=False,
                      _observer_sleep=False, busy=False, discovering=False, brand_hints={})
        engine.configure_mock(name='Test Mac', **settings)
        share = runtime.HuaweiRuntime(engine, Mock())
        share.local, share.enabled, share.port = LOCAL, True, 12345
        share.identity, share.listener, share._nearby_summary = 'test-mac', Mock(), bytes(20)
        wait = share._awaiting_discovery = runtime._DiscoveryWait(source, Mock())
        with patch.object(sys, '_androp_vendor_beta', beta, create=True):
            share.datagram(dict(host=source, local=local, port=port, destination=destination,
                                data=base64.b64encode(data).decode()))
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

    def test_implicit_query_uses_only_allowed_actual_destination_in_beta(self):
        for destination in (MAC, GROUP, '224.0.0.1'):
            for service in ('', 'port:33651,'):
                with self.subTest(destination=destination, service=service):
                    data = discovery(serviceData=service)
                    replies, visible, candidates, wakes = self.deliver(data, beta=True, destination=destination)
                    (host, reply), = replies
                    self.assertEqual((host, reply[:2]), (PHONE, b'\x50\x02'))
                    body = json.loads(reply.split(b'device_discover\xff', 1)[1][:-1])
                    self.assertEqual((body['bType'], body['mode'], body['type'], body['wlanIp']), (0, 10, 12, MAC))
                    self.assertTrue({'seqNo', 'coapUri'}.isdisjoint(body))
                    self.assertEqual((visible, candidates, wakes), ([], [], 0))
                    self.assertEqual(self.deliver(data, beta=False, destination=destination), ([], [], [], 0))
                    for settings in ({'trusted_only': True}, {'scan_enabled': False},
                                     {'_observer_sleep': True}, {'busy': True}, {'huawei_enabled': False}):
                        self.assertEqual(self.deliver(data, beta=True, destination=destination, **settings),
                                         ([], [], [], 0))

    def test_implicit_query_rejects_untrusted_destination_and_other_checks(self):
        data = discovery(serviceData='port:33651,')
        for target in (None, '', PHONE, '192.168.53.4', '192.168.54.255',
                       '224.0.0.2', '::1', '192.168.053.2', 123, b'192.168.53.2', [], {}):
            with self.subTest(target=target):
                self.assertEqual(self.deliver(data, beta=True, destination=target), ([], [], [], 0))
        for invalid in (discovery(coapUri=f'coap://{MAC}/device_discover'),
                        discovery(wlanIp='192.168.53.4'), discovery(mode=10),
                        discovery(serviceData='port:5684,port:33651,'),
                        discovery(uri_port=5683)):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.deliver(invalid, beta=True, destination=MAC), ([], [], [], 0))
        self.assertEqual(self.deliver(data, beta=True, destination=MAC, source='192.168.54.3'), ([], [], [], 0))
        self.assertEqual(self.deliver(data, beta=True, destination=MAC, port=5683), ([], [], [], 0))
        self.assertEqual(self.deliver(data, beta=True, destination=MAC, local='192.168.53.4'), ([], [], [], 0))
        replies, _, _, _ = self.deliver(discovery(uri_port=5684), beta=True, destination=MAC)
        self.assertEqual([(host, raw[:2]) for host, raw in replies], [(PHONE, b'\x50\x02')])

    def test_explicit_uri_host_has_precedence_over_datagram_destination(self):
        for uri, destination, accepted in ((MAC, PHONE, True), (GROUP, 'bad', True),
                                            (PHONE, MAC, False), ('192.168.53.4', MAC, False)):
            with self.subTest(uri=uri, destination=destination):
                replies, visible, candidates, wakes = self.deliver(discovery(uri), beta=True, destination=destination)
                self.assertEqual(bool(replies), accepted)
                self.assertEqual((visible, candidates, wakes), ([], [], 0))

    def test_destination_does_not_change_other_decoded_formats(self):
        for beta in (False, True):
            for fields in ({'seqNo': 9}, {'coapUri': None}, {'mode': 10, 'coapUri': None},
                           {'mode': 10, 'coapUri': None, 'confirmable': True},
                           {'extendServiceData': ''}, {'bType': 5}):
                data = discovery(serviceData='port:33651,', **fields)
                with self.subTest(beta=beta, fields=fields), patch.object(sys, '_androp_vendor_beta', beta, create=True):
                    with patch.object(runtime.time, 'monotonic', return_value=10):
                        expected = runtime.decode_advertisement(data, PHONE, LOCAL, include_queries=True, allow_nearby=beta)
                        for destination in (MAC, PHONE, 'bad'):
                            actual = runtime.decode_advertisement(data, PHONE, LOCAL, include_queries=True,
                                                                  allow_nearby=beta, destination=destination)
                            self.assertEqual(actual, expected)

    def test_query_correlation_is_only_a_public_diagnostic_and_is_revoked(self):
        engine = Mock(huawei_enabled=True, scan_enabled=True, trusted_only=False, _observer_sleep=False,
                      busy=False, discovering=False, brand_hints={})
        engine.name = 'Test Mac'
        share = runtime.HuaweiRuntime(engine, Mock())
        share.local, share.enabled, share.port = LOCAL, True, 12345
        share.identity, share.listener, share._nearby_summary = 'test-mac', Mock(), bytes(20)
        with patch.object(sys, '_androp_vendor_beta', True, create=True):
            record = dict(host=PHONE, local=MAC, port=5684, destination=GROUP,
                          data=base64.b64encode(discovery(serviceData='port:33651,')).decode())
            share.datagram(dict(record, destination=PHONE))
            self.assertFalse(share._has_hbn_discovery(PHONE))
            share.datagram(record)
            self.assertTrue(share._has_hbn_discovery(PHONE))
            self.assertFalse(share._has_hbn_discovery('192.168.53.4'))
            self.assertFalse(share.visible_peers() or share._incoming_candidates(PHONE))
            self.assertNotIn(PHONE, share.incoming_queries)
            # No received address, identity, or datagram may enter diagnostics.
            diagnostic = repr([c for c in share.emit.call_args_list if c.args == ('diagnostic',)])
            for private in (PHONE, GROUP, 'test-phone', record['data']):
                self.assertNotIn(private, diagnostic)
            engine.trusted_only = True
            share.sync_nearby_visibility()
            self.assertFalse(share._has_hbn_discovery(PHONE))
            engine.trusted_only = False
            share.datagram(record)
            self.assertFalse(share._has_hbn_discovery(PHONE))
            self.assertFalse(share.visible_peers() or share._incoming_candidates(PHONE))

    def test_udp_notice_only_correlates_a_rejected_incoming_source(self):
        engine = Mock(huawei_enabled=True, scan_enabled=True, trusted_only=False, _observer_sleep=False,
                      busy=False, discovering=False, brand_hints={})
        engine.name = 'Test Mac'
        share = runtime.HuaweiRuntime(engine, Mock())
        share.local, share.enabled, share.port = LOCAL, True, 12345
        share.identity, share.listener, share._nearby_summary = 'test-mac', Mock(), bytes(20)
        share.receiver = Mock()
        with patch.object(sys, '_androp_vendor_beta', True, create=True):
            share.datagram(dict(host=PHONE, local=MAC, port=5684, destination=MAC,
                                data=base64.b64encode(discovery(serviceData='port:33651,')).decode()))
            for source, phase in ((PHONE, 'huawei_hbn_no_tcp_route'), ('192.168.53.4', 'undiscovered_peer')):
                with self.subTest(source=source):
                    stream, children = Mock(), Mock()
                    stream.peer_address.return_value = source
                    event = Mock()
                    event.wait = AsyncMock(side_effect=TimeoutError)
                    event.is_set.return_value = False
                    deadline = Mock()
                    deadline.__aenter__ = AsyncMock(return_value=deadline)
                    deadline.__aexit__ = AsyncMock(return_value=False)
                    deadline.expired.return_value = True
                    with patch.object(runtime.asyncio, 'Event', return_value=event), \
                         patch.object(runtime.asyncio, 'timeout', return_value=deadline), \
                         patch.object(share, '_check_nearby_source'), \
                         patch.object(share, '_may_refresh_legacy', return_value=False):
                        coroutine = share.receive(stream, children)
                        with self.assertRaises(StopIteration):
                            coroutine.send(None)
                    share.emit.assert_any_call('diagnostic', detail='huawei_incoming_rejected', phase=phase)
                    children.close.assert_called_once_with()
                    share.receiver.inspect_offer.assert_not_called()
                    share.receiver.transfer.auth.read_frame.assert_not_called()
                    engine.approve_receive.assert_not_called()
                    self.assertFalse(share.visible_peers() or share.incoming_queries)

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
