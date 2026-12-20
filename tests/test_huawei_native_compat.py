# SPDX-License-Identifier: GPL-3.0-only
"""Replay older LAN discovery and a real ecology handshake, with no LAN traffic."""
import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from test_huawei_discovery_legacy import Engine, HOST, LOCAL, mobile, runtime
from huawei_tcp import TCPListener, TCPStream


def record(data, host=HOST, port=5684):
    return dict(data=base64.b64encode(data).decode(), local=LOCAL.address, host=host, port=port)


def active_sender_reply(**fields):
    # nStackX PrepareServiceDiscover(false) retains local mode, but unlike
    # a search broadcast has no coapUri and is addressed to the querying Mac.
    raw = mobile(**(dict(mode=0, bType=3, serviceData='') | fields))
    return raw.replace(b'"mode":0', b'"mode":1', 1)


def port_option(port):
    # Uri-Host (3), explicit Uri-Port (7), Uri-Path (11).
    return mobile().replace(b'\x8d\x02device_discover', b'\x42' + port + b'\x4d\x02device_discover', 1)


class LegacyLAN(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.engine = Engine()
        self.share = self.engine.huawei
        self.share.local = LOCAL
        self.share.enabled = True
        self.share.port = 12345
        self.share.listener = Mock()
        self.share.emit = Mock()

    def replies(self):
        sent = [base64.b64decode(c.kwargs['data']) for c in self.share.emit.call_args_list
                if c.args == ('huawei_datagram',) and c.kwargs['host'] == HOST]
        self.share.emit.reset_mock()
        return sent

    def test_explicit_discovery_uri_port_never_becomes_a_transfer_endpoint(self):
        for raw in (port_option((5683).to_bytes(2)), port_option((65535).to_bytes(2)),
                    port_option(b'\x16\x34\x02\x16\x34')):
            self.share.datagram(record(raw))
        self.assertFalse(self.replies())
        self.assertFalse(self.share.peers)
        self.share.datagram(record(port_option((5684).to_bytes(2))))
        self.assertEqual(len(self.replies()), 1)
        self.assertEqual(next(iter(self.share.peers.values()))['port'], 33651)

    def test_lost_legacy_confirmation_retries_exactly_once_for_same_endpoint(self):
        self.share.datagram(record(mobile(serviceData='')))
        reply, = self.replies()
        self.assertEqual(reply[:2], b'\x40\x02')
        due = self.share._legacy_pending[HOST][0]
        ack = b'\x60\x00' + reply[2:4]
        self.share.datagram(record(ack, port=5685))
        self.share.datagram(record(ack, host='192.168.30.4'))
        self.share.datagram(record(ack[:3] + bytes([ack[3] ^ 1])))
        self.share._retry_legacy(due - .01)
        self.assertFalse(self.replies())
        self.share._retry_legacy(due)
        self.share._retry_legacy(due + .5)
        self.assertEqual(self.replies(), [reply])
        self.assertFalse(self.share.visible_peers())

    def test_ack_reset_expiry_busy_or_listener_stop_suppress_retry(self):
        for stop in ('ack', 'reset', 'late', 'busy', 'new_identity', 'publish', 'close'):
            with self.subTest(stop=stop):
                self.share.responses.clear()
                self.share.datagram(record(mobile()))
                reply, = self.replies()
                due = self.share._legacy_pending[HOST][0]
                if stop == 'ack':
                    self.share.datagram(record(b'\x60\x00' + reply[2:4]))
                elif stop == 'reset':
                    self.share.datagram(record(b'\x70\x00' + reply[2:4]))
                elif stop == 'close':
                    self.share._close_listener()
                elif stop == 'busy':
                    self.engine.session = {'id': 'busy'}
                elif stop == 'new_identity':
                    self.share.datagram(record(mobile(deviceId='new')))
                elif stop == 'publish':
                    publish = mobile(mode=10)
                    self.share.datagram(record(b'\x50' + publish[1:]))
                self.share._retry_legacy(due + (3 if stop == 'late' else 0))
                self.assertFalse(self.replies())
                self.assertFalse(self.share._legacy_pending)
                self.engine.session = None

    def test_detached_auth_stream_does_not_consume_advertised_port(self):
        with patch('huawei_tcp.socket.socket') as factory:
            listener = TCPListener(LOCAL.address)
            connection = Mock()
            connection.getpeername.return_value = (HOST, 44322)
            factory.return_value.accept.return_value = (connection, (HOST, 44322))
            for _ in range(2):
                stream = listener.accept_stream()
                self.assertEqual(stream.peer_address(), HOST)
                stream.close()
                factory.return_value.close.assert_not_called()
            listener.close()
            factory.return_value.close.assert_called_once()
            self.assertEqual(connection.close.call_count, 2)


class SenderMetadata(unittest.TestCase):
    def setUp(self):
        self.sender = runtime.protocol('huawei-transfer-probe')
        self.process = Mock()
        self.state = {'key_challenge': {'aes_gcm_tag_verified': True},
                      'receiver_accepted': True, 'logical_lan_sent': True,
                      'logical_peer_matches_test_phone': True}
        self.clock = self.enterContext(patch.object(self.sender, 'time'))
        self.clock.monotonic.return_value = 10
        self.poll = self.enterContext(patch.object(self.sender, 'select')).select
        self.poll.return_value = ([], [], [])

    def test_no_initiation_without_complete_authorization_or_after_metadata(self):
        for key in self.state:
            state = self.state.copy()
            del state[key]
            self.assertFalse(self.sender.initiate_meta(self.process, state, 30))
        for changes in ({'key_challenge': {'aes_gcm_tag_verified': False}},
                        {'receiver_accepted': False}, {'logical_peer_matches_test_phone': False},
                        {'pc_metadata_sent': True}, {'metadata_ack_sent': True}):
            self.assertFalse(self.sender.initiate_meta(self.process, self.state | changes, 30))
        self.assertFalse(self.sender.initiate_meta(self.process, self.state, 10.25))
        self.poll.assert_not_called()

    def test_peer_first_including_partial_frame_and_late_wake_take_priority(self):
        self.poll.return_value = ([self.process.stdout], [], [])
        self.assertFalse(self.sender.initiate_meta(self.process, self.state, 30))
        self.poll.assert_called_once_with([self.process.stdout], [], [], 1.0)
        self.process.stdout.read.assert_not_called()
        self.poll.return_value = ([], [], [])
        self.clock.monotonic.side_effect = (10, 30)
        self.assertFalse(self.sender.initiate_meta(self.process, self.state, 30))


class NearbyLAN(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.clock = self.enterContext(patch('huawei_runtime.time'))
        self.clock.monotonic.return_value = 10
        self.engine = Engine()
        self.engine.scan_token = object()
        self.engine.scan_diagnostic = Mock()
        self.engine.publish_peers = Mock()
        self.share = self.engine.huawei
        self.share.local = LOCAL
        self.share.listener = Mock()
        self.share.identity = '010203040506'
        self.share.enabled = True
        self.share.port = 12345
        self.share.emit = Mock()

    def packets(self):
        sent = []
        for call in self.share.emit.call_args_list:
            if call.args == ('huawei_datagram',):
                raw = base64.b64decode(call.kwargs['data'])
                if len(raw) > 4:
                    offset = raw.index(b'\xff', 4 + (raw[0] & 15))
                    value = json.loads(raw[offset + 1:].rstrip(b'\x00'))
                    sent.append((call.kwargs['host'], value))
        self.share.emit.reset_mock()
        return sent

    def searches(self):
        self.share.announce()
        return [v for host, v in self.packets() if host == 'broadcast' and v['bType'] == 3 and v['mode'] == 1]

    def test_harmony_42_summary_is_scoped_to_nearby_listener(self):
        def published():
            self.share.announce()
            packets = [v for host, v in self.packets() if host == 'broadcast']
            for v in packets:
                if v['bType'] != 0:
                    self.assertEqual(v['extendServiceData'], 'osType:2,nbVer:9,rssi:-58,abl:8')
            return next(v['extendServiceData'] for v in packets if v['bType'] == 0)

        extension = published()
        self.assertLess(len(extension.encode()), 128)
        fields = dict(item.split(':') for item in extension.split(','))
        self.assertRegex(fields['summary'], r'^[0-9A-F]{40}$')
        self.assertEqual(fields['nbVer'], '9')
        self.assertNotIn('rssi', fields)
        self.share.datagram(record(mobile(bType=0, serviceData='')))
        reply, = [v for host, v in self.packets() if host == HOST]
        self.assertEqual((reply['bType'], reply['extendServiceData']), (0, extension))
        self.engine.discovering = True
        self.share.announce()
        query, = [v for host, v in self.packets() if v['bType'] == 0 and v['mode'] == 1]
        self.assertEqual(query['extendServiceData'], extension)
        self.assertNotIn(fields['summary'], str(self.engine.scan_diagnostic.call_args_list))
        self.share._close_listener()
        self.assertIsNone(self.share._nearby_summary)
        self.share.listener, self.share.port = Mock(), 22222
        self.engine.discovering = False
        self.clock.monotonic.return_value += 3
        self.assertNotEqual(published(), extension)

    def test_harmony_42_summary_respects_visibility_and_cancels_public_retry(self):
        self.share.datagram(record(mobile(bType=0, serviceData='')))
        reply, = self.packets()
        self.assertIn('summary:', reply[1]['extendServiceData'])
        due = self.share._legacy_pending[HOST][0]
        self.engine.trusted_only = True
        self.share._retry_legacy(due)
        self.assertFalse(self.packets())
        self.assertFalse(self.share._legacy_pending)
        self.engine.trusted_only = False
        for owner, field, value in [(self.engine, 'trusted_only', True), (sys, '_androp_vendor_beta', False)]:
            with patch.object(owner, field, value):
                self.assertNotIn(b'summary:', self.share.legacy_packet(HOST, False))
                self.assertNotIn(b'summary:', self.share.legacy_packet(HOST, True))

    def test_idle_nearby_publication_is_beta_only_and_distinct_from_picker(self):
        def publications():
            self.share.announce()
            return [v for host, v in self.packets() if host == 'broadcast' and v['bType'] == 3]

        for owner, field, value in ((sys, '_androp_vendor_beta', False), (self.engine, 'trusted_only', True),
                                    (self.engine, 'scan_enabled', False),
                                    (self.engine, 'huawei_enabled', False), (self.engine, '_observer_sleep', True),
                                    (self.engine, 'session', {'id': 'busy'}), (self.share, 'active', object()),
                                    (self.share, 'listener', None), (self.share, 'enabled', False)):
            with self.subTest(field=field), patch.object(owner, field, value):
                self.assertFalse(publications())
        publication, = publications()
        self.assertEqual((publication['mode'], publication['serviceData']), (10, 'port:12345,'))
        self.assertEqual(publication['capabilityBitmap'], [256])
        self.assertEqual(publication['coapUri'], f'coap://{LOCAL.address}/device_discover')
        self.assertIsNone(self.share._nearby_query_at)
        self.assertFalse(self.share.visible_peers())
        self.clock.monotonic.return_value = 12.99
        self.assertFalse(publications())
        self.clock.monotonic.return_value = 13
        self.assertEqual(publications(), [publication])
        self.share._close_listener()
        self.assertFalse(publications())
        self.share.listener, self.share.port = Mock(), 22222
        current, = publications()
        self.assertEqual(current['serviceData'], 'port:22222,')

    def test_visibility_change_cancels_nearby_reply_and_queued_retry(self):
        for field, value in (('trusted_only', True), ('scan_enabled', False), ('_observer_sleep', True)):
            with self.subTest(field=field):
                self.share.responses.clear()
                self.share.datagram(record(mobile(bType=3)))
                self.assertTrue(self.packets())
                self.assertIn(HOST, self.share._legacy_pending)
                with patch.object(self.engine, field, value):
                    self.engine._sync_receive_observer()
                    self.assertFalse(self.share._legacy_pending)
                    self.assertNotIn(HOST, self.share.incoming_queries)
                    self.clock.monotonic.return_value += 3
                    self.share.datagram(record(mobile(bType=3)))
                    self.assertFalse(self.packets())
                    self.assertFalse(self.share.incoming_queries)
                self.share._retry_legacy(self.clock.monotonic())
                self.assertFalse(self.packets())

    def test_extra_discovery_query_is_limited_to_beta_picker(self):
        self.assertFalse(self.searches())
        self.engine.discovering = True
        with patch.object(sys, '_androp_vendor_beta', False):
            self.assertFalse(self.searches())
            self.share.datagram(record(mobile(bType=3)))
            self.assertFalse(self.packets())
            self.assertFalse(self.share.incoming_queries)
        query, = self.searches()
        self.assertEqual(query['capabilityBitmap'], [256])
        self.assertEqual((query['mode'], query['serviceData']), (1, 'port:12345,'))
        self.assertEqual(query['coapUri'], f'coap://{LOCAL.address}/device_discover')
        self.clock.monotonic.return_value = 12.5
        self.assertFalse(self.searches())
        self.clock.monotonic.return_value = 13
        self.assertEqual(self.searches(), [query])
        self.engine.scan_diagnostic.assert_any_call('huawei_nearby_coap_sent')
        self.assertFalse(self.share.visible_peers())

    def test_null_business_query_sequence_is_beta_only_and_does_not_change_publications(self):
        self.engine.discovering = True
        self.share._legacy_sequence = 65534
        for expected in (65535, 0, 1):
            self.share.announce()
            sent = self.packets()
            legacy = [v for host, v in sent if host == 'broadcast' and v['bType'] == 0]
            query, = [v for v in legacy if v['mode'] == 1]
            self.assertEqual(query['seqNo'], expected)
            self.assertEqual(query['coapUri'], f'coap://{LOCAL.address}/device_discover')
            self.assertTrue(all('seqNo' not in v for v in legacy if v['mode'] == 10))
            self.clock.monotonic.return_value += 3
        self.engine.scan_diagnostic.assert_any_call('huawei_legacy_query_seq')
        with patch.object(sys, '_androp_vendor_beta', False):
            self.share.announce()
            self.assertTrue(all('seqNo' not in v for _, v in self.packets() if v['bType'] == 0))

    def test_non_reply_requires_addressed_sequenced_current_search_and_sends_no_ack(self):
        def non(**fields):
            return b'\x50' + mobile(**(dict(mode=10, bType=3) | fields))[1:]

        self.engine.discovering = True
        reply = non(seqNo=0)
        self.share.datagram(record(reply))
        self.assertFalse(self.share.visible_peers())
        self.searches()
        for seq in (True, False, 1.0, None, '1', 65536, -1):
            self.share.datagram(record(non(seqNo=seq)))
        for raw in (non(), non(seqNo=1, coapUri=f'coap://{HOST}/device_discover'),
                    non(seqNo=1, bData='other'), non(seqNo=1, capabilityBitmap=[128]),
                    non(seqNo=1, serviceData='port:0,'), non(seqNo=1, type=12),
                    reply.replace(LOCAL.address.encode(), HOST.encode(), 1),
                    b'\x51' + reply[1:4] + b'x' + reply[4:]):
            self.share.datagram(record(raw))
        self.assertFalse(self.share.visible_peers() or self.share.incoming_queries)
        self.share.datagram(record(reply))
        target, = self.share.visible_peers()
        self.assertEqual(self.share.peers[target['id']]['port'], 33651)
        self.engine.scan_diagnostic.assert_any_call('huawei_nearby_coap_non')
        self.assertFalse(any(c.args == ('huawei_datagram',) for c in self.share.emit.call_args_list))
        self.engine.reset_scan_session()
        self.share.datagram(record(non(seqNo=65535)))
        self.assertFalse(self.share.visible_peers())

    def test_active_sender_reply_is_bound_to_current_inbound_check_never_picker_or_future_tcp(self):
        self.engine.discovering = True
        self.searches()
        con = active_sender_reply()
        non = b'\x50' + active_sender_reply(seqNo=65535, serviceData='port:54321,')[1:]
        for raw in (con, non):
            self.share.datagram(record(raw))
            self.assertFalse(self.share.visible_peers() or self.share.incoming_queries)
            waiting = self.share._awaiting_discovery = runtime._DiscoveryWait(HOST, asyncio.Event())
            self.share.datagram(record(raw))
            self.assertFalse(waiting.event.is_set())
            waiting.check_started = self.clock.monotonic.return_value - .1
            for wrong in (raw.replace(LOCAL.address.encode(), HOST.encode(), 1),
                          b'\x50' + con[1:], active_sender_reply(serviceData='port:0,'),
                          active_sender_reply(capabilityBitmap=[192]), active_sender_reply(type=12)):
                self.share.datagram(record(wrong))
                self.assertFalse(waiting.event.is_set())
            self.share.datagram(record(raw, host='192.168.30.4'))
            self.assertFalse(waiting.event.is_set())
            self.share.emit.reset_mock()
            self.share.datagram(record(raw))
            self.assertTrue(waiting.event.is_set())
            self.assertIsNone(waiting.response['port'])
            self.assertFalse(self.share.visible_peers() or self.share._incoming_candidates(HOST))
            self.assertFalse(self.engine.trusted_ids)
            sent = [base64.b64decode(c.kwargs['data']) for c in self.share.emit.call_args_list
                    if c.args == ('huawei_datagram',)]
            self.assertEqual(sent, [b'\x60\x00' + con[2:4]] if raw == con else [])
            self.share._awaiting_discovery = None

    def test_normal_receive_wait_answers_share_search_but_never_promotes_searcher(self):
        self.share.datagram(record(mobile(bType=3)))
        (host, publication), = self.packets()
        self.assertEqual(host, HOST)
        self.assertEqual((publication['bType'], publication['mode']), (3, 10))
        self.assertNotIn('coapUri', publication)
        self.assertIsNone(self.share.incoming_queries[HOST]['port'])
        self.assertFalse(self.share.visible_peers())
        self.assertFalse(self.engine.trusted_ids)
        self.engine.publish_peers.assert_not_called()
        self.share.datagram(record(mobile(bType=3)))
        self.assertFalse(self.packets())
        self.assertEqual(len(self.share._incoming_candidates(HOST)), 1)
        self.assertFalse(self.share._legacy_pending)
        self.assertFalse(self.share._incoming_candidates(HOST))

    def test_only_fresh_direct_response_can_create_an_outbound_route(self):
        self.engine.discovering = True
        response = record(mobile(bType=3, mode=10))
        self.share.datagram(response)
        self.assertFalse(self.share.visible_peers())
        self.searches()
        self.clock.monotonic.return_value = 20
        self.share.datagram(response)
        self.assertFalse(self.share.visible_peers())
        self.searches()
        self.engine.reset_scan_session()
        self.share.datagram(response)
        self.assertFalse(self.share.visible_peers())
        self.searches()
        self.share.datagram(response)
        self.engine.scan_diagnostic.assert_any_call('huawei_nearby_coap_seen')
        target, = self.share.visible_peers()
        self.assertEqual(set(target), {'id', 'name', 'kind', 'brand'})
        peer = self.share.peers[target['id']]
        self.assertEqual((peer['host'], peer['port']), (HOST, 33651))
        self.assertTrue(peer['nearby_coap'])
        self.share.datagram(record(mobile(bType=3, mode=10, serviceData='port:443,')))
        self.share.datagram(record(mobile(bType=3, mode=10, deviceId='{"UDID":"other"}')))
        self.assertEqual(self.share.visible_peers(), [target])
        self.assertEqual(self.share.peers[target['id']]['port'], 33651)
        self.engine.scan_token = object()
        self.assertEqual(self.share.visible_peers(), [target])
        self.engine.reset_scan_session()
        self.assertFalse(self.share.visible_peers())
        self.assertFalse(self.engine.trusted_ids)

    def test_no_ble_token_cannot_extend_a_nearby_session_across_reset_or_sleep(self):
        self.engine.discovering = True
        self.engine.scan_token = None
        response = record(mobile(bType=3, mode=10))
        self.assertTrue(self.searches())
        self.engine.reset_scan_session()
        self.share.datagram(response)
        self.assertFalse(self.share.visible_peers())
        self.assertTrue(self.searches())
        self.share.datagram(response)
        self.assertTrue(self.share.visible_peers())
        self.engine._observer_sleep = True
        self.engine._sync_receive_observer()
        self.assertFalse(self.share.visible_peers())
        self.assertFalse(self.searches())
        self.engine._observer_sleep = False
        self.share.datagram(response)
        self.assertFalse(self.share.visible_peers())

    def test_ordinary_routes_win_even_if_nearby_claims_a_different_id_or_port(self):
        self.engine.discovering = True
        self.searches()
        for business in (0, 5):
            self.share.peers.clear()
            self.share.datagram(record(mobile(bType=3, mode=10)))
            self.share.datagram(record(mobile(bType=business, mode=10, deviceId='real', serviceData='port:5454,')))
            other, = self.share.peers.values()
            self.clock.monotonic.return_value += 1
            self.share.datagram(record(mobile(bType=3, mode=0, serviceData='port:8181,')))
            self.assertEqual(list(self.share.peers.values()), [other])
            self.assertEqual(other['port'], 5454)
            self.assertFalse(other.get('nearby_coap'))

    def test_nearby_isolated_from_other_services_and_misaddressed_messages(self):
        self.engine.discovering = True
        self.searches()
        for fields in ({'capabilityBitmap': [192]}, {'type': 12}, {'bData': 'other-service'},
                       {'deviceId': 'opaque'}, {'deviceId': '{"UDID": "x", "UDID":"y"}'},
                       {'deviceId': '{"UDID":""}'}, {'devicename': 'a' * 64},
                       {'serviceData': 'port:0,'}, {'omitted': ('coapUri',)},
                       {'coapUri': 'coap://192.168.30.5/device_discover'}, {'wlanIp': LOCAL.address},
                       {'mode': 0, 'coapUri': f'coap://{HOST}/device_discover'}):
            with self.subTest(fields=fields):
                self.share.datagram(record(mobile(bType=3, **fields)))
        raw = mobile(bType=3, mode=0)
        self.share.datagram(record(raw.replace(LOCAL.address.encode(), HOST.encode(), 1)))
        self.share.datagram(record(b'\x50' + raw[1:]))
        self.share.datagram(record(raw, port=5683))
        self.assertFalse(self.packets())
        self.assertFalse(self.share.peers or self.share.incoming_queries)


class AuthHandoff(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.engine = Engine()
        self.engine.destination = self.enterContext(tempfile.TemporaryDirectory())
        self.share = self.engine.huawei
        self.share.loop = asyncio.get_running_loop()
        self.share.local = LOCAL
        self.share.port = 12345
        self.share.enabled = True
        self.share.listener = Mock()
        self.share.emit = Mock()
        self.share.receiver = runtime.protocol('huawei-receive-probe')
        self.share.private = None
        self.share.channels = Mock()
        self.events = self.enterContext(patch('engine.emit'))
        self.addAsyncCleanup(self.share._stop_incoming)

    def connection(self, host=HOST):
        # Only the kernel-reported address is substituted. The stream uses
        # an AF_UNIX socket pair and the real frame, RSA and AES-GCM code.
        a, b = socket.socketpair()
        stream, phone = TCPStream(a), TCPStream(b)
        self.addCleanup(stream.close)
        self.addCleanup(phone.close)
        stream.peer_address = lambda: host
        self.share.listener.accept_stream.return_value = stream
        self.share._accept_ready(self.share.listener)
        return self.share._incoming, stream, phone

    def offer(self, phone):
        transfer = self.share.receiver.transfer
        auth = transfer.auth
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = private.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
        device = auth.key_hash(public)[:8].hex().upper().encode()
        phone.write(auth.opening(auth.protocol_v2_identity(public)))
        self.assertEqual(auth.summarize(auth.read_frame(phone))['code'], 4)
        phone.write(auth.capabilities(device))
        capabilities = auth.read_frame(phone)
        phone.write(auth.envelope_frame(device, auth.tlv(6, auth.tlv(1, public)), 3))
        peer = auth.read_frame(phone)
        keys = []
        proof = auth.challenge(phone, device, peer, capabilities, private, keys.append)
        self.assertTrue(proof['aes_gcm_tag_verified'])
        phone.write(transfer.encrypted_frame(device, keys[0], transfer.offer('a.pdf', 13), 5))
        outcome = transfer.decrypt_frame(auth.read_frame(phone), keys[0])
        self.assertEqual(outcome, auth.tlv(1, auth.tlv(1, b'user_reject')))

    async def test_tcp_then_validated_legacy_query_reaches_real_approval(self):
        task, stream, phone = self.connection()
        await asyncio.sleep(0)
        self.assertIsNotNone(self.share._awaiting_discovery)
        self.share.datagram(record(mobile(capabilityBitmap=[192])))
        self.assertFalse(self.share._awaiting_discovery.event.is_set())
        self.share.datagram(record(mobile(wlanIp='192.168.30.4', serviceData=''), host='192.168.30.4'))
        self.assertFalse(self.share._awaiting_discovery.event.is_set())
        self.share.datagram(record(mobile(omitted=('serviceData',))))
        self.assertTrue(self.share._awaiting_discovery.event.is_set())
        self.assertFalse(self.share.visible_peers())
        client = asyncio.create_task(asyncio.to_thread(self.offer, phone))
        async with asyncio.timeout(5):
            while not self.engine.decisions:
                if client.done():
                    client.result()
                await asyncio.sleep(.005)
            self.assertEqual(self.engine.session['protocol'], 'huawei')
            self.assertTrue(self.engine.session['device_identifier'].startswith('huawei-key:'))
            await self.engine.command(dict(command='decision', id=self.engine.session['id'], accept=False))
            await asyncio.gather(task, client)
        states = [c.kwargs['state'] for c in self.events.call_args_list if c.args == ('transfer',)]
        self.assertEqual(states, ['request', 'declined'])
        self.assertFalse(self.engine.trusted_ids)
        self.assertEqual(stream.poll(), 0)
        self.share.channels.receive.assert_not_called()
        self.assertEqual(list(Path(self.engine.destination).iterdir()), [])

    async def test_only_direct_response_for_live_incoming_connection_is_consumed(self):
        self.share.announce()
        self.share.emit.reset_mock()
        task, stream, phone = self.connection()
        await asyncio.sleep(0)
        check, = [c.kwargs for c in self.share.emit.call_args_list if c.args == ('huawei_datagram',)]
        self.assertEqual(check['host'], HOST)
        raw = base64.b64decode(check['data'])
        self.assertEqual(raw[:2], b'\x50\x02')
        self.assertTrue(raw[4:].startswith(b'\x3c' + HOST.encode() + b'\x8d\x02device_discover\xff'))
        query = json.loads(raw.split(b'device_discover\xff', 1)[1][:-1])
        self.assertEqual((query['bType'], query['mode']), (3, 1))
        self.assertEqual(query['coapUri'], f'coap://{LOCAL.address}/device_discover')
        wrong = '192.168.30.4'
        response = mobile(bType=3, mode=10)
        for item in (record(mobile(mode=10, bType=3, wlanIp=wrong), host=wrong),
                     record(response, port=5683), record(b'\x50' + response[1:]),
                     record(mobile(mode=10, bType=3, capabilityBitmap=[192])),
                     record(response.replace(LOCAL.address.encode(), HOST.encode(), 1))):
            self.share.datagram(item)
            self.assertFalse(self.share._awaiting_discovery.event.is_set())
        waiting = self.share._awaiting_discovery
        with patch('huawei_runtime.time') as clock:
            clock.monotonic.return_value = waiting.check_started + runtime.DISCOVERY_GRACE + .01
            self.share.datagram(record(response))
            self.assertFalse(waiting.event.is_set())
        self.share.datagram(record(response))
        self.assertTrue(waiting.event.is_set())
        self.assertIsNone(waiting.response['port'])
        self.assertFalse(self.share.visible_peers() or self.share.incoming_queries)
        client = asyncio.create_task(asyncio.to_thread(self.offer, phone))
        async with asyncio.timeout(5):
            while not self.engine.decisions:
                if client.done():
                    client.result()
                    self.fail('ended before approval')
                await asyncio.sleep(.005)
            await self.engine.command(dict(command='decision', id=self.engine.session['id'], accept=False))
            await asyncio.gather(task, client)
        self.assertFalse(self.engine.trusted_ids)
        self.assertFalse(self.share._incoming_candidates(HOST))
        self.assertFalse(list(Path(self.engine.destination).iterdir()))
        self.assertEqual(stream.poll(), 0)
        details = [c.kwargs.get('detail') for c in self.share.emit.call_args_list]
        self.assertIn('huawei_nearby_coap_check', details)
        self.assertIn('huawei_nearby_coap_confirmed', details)

    async def test_nearby_checks_expire_and_stop_on_listener_or_visibility_change(self):
        with patch('huawei_runtime.time') as clock:
            clock.monotonic.return_value = 100
            self.share.announce()
            def check(host=HOST):
                pending = runtime._DiscoveryWait(host, asyncio.Event())
                self.share._check_nearby_source(pending)
                return pending.check_started
            self.assertIsNone(check(str(LOCAL.network.broadcast_address)))
            self.assertIsNone(check(str(LOCAL.network.network_address)))
            for host in (LOCAL.address, '192.168.31.2', '224.0.0.1', '10.0.0.2', '127.0.0.1', 'not-an-ip'):
                self.assertIsNone(check(host))
            self.assertEqual(check(), 100)
            self.assertIsNone(check())
            clock.monotonic.return_value += 3
            with patch.object(self.engine, 'trusted_only', True):
                self.assertIsNone(check())
            with patch.object(self.engine, 'huawei_enabled', False):
                self.assertIsNone(check())
            clock.monotonic.return_value += runtime.PEER_LIFETIME
            self.assertIsNone(check())
            self.share.announce()
            self.share._close_listener()
            self.share.listener = Mock()
            self.assertIsNone(check())

    async def test_legacy_query_and_consent_complete_three_channel_file_transfer(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        selected = root / '共有テスト.txt'
        selected.write_bytes(bytes(range(256)) * 31)
        await self.exchange(root, selected)

    async def test_nearby_lan_round_trip(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        selected = root / '往復テスト.pdf'
        large = os.environ.get('ANDROP_HUAWEI_100_MIB') == '1'
        with selected.open('wb') as stream:
            chunk = bytes(range(256)) * 4096
            for _ in range(100 if large else 1):
                stream.write(chunk)
        first = await self.exchange(root, selected, nearby=True)
        self.engine.destination = self.enterContext(tempfile.TemporaryDirectory())
        self.events.reset_mock()
        self.share._close_listener()
        self.share.listener = Mock()
        second = await self.exchange(root, first, nearby=True, reverse=True)
        self.assertEqual(second.stat().st_size, selected.stat().st_size)
        with selected.open('rb') as original, second.open('rb') as returned:
            self.assertEqual(hashlib.file_digest(original, 'sha256').digest(),
                             hashlib.file_digest(returned, 'sha256').digest())

    async def test_active_sender_source_check_reaches_native_approval_and_file_save(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        selected = root / '別件.txt'
        selected.write_bytes(bytes(range(256)) * 32)
        saved = await self.exchange(root, selected, nearby=True, reverse=True, active_sender=True)
        self.assertEqual(saved.read_bytes(), selected.read_bytes())

    async def exchange(self, root, selected, *, nearby=False, reverse=False, active_sender=False):
        # Both directions use the shipped implementation. Replace only the
        # host route and nc/TCP connectors with local Unix socket pairs.
        sender = runtime.protocol('huawei-transfer-probe')
        self.share.channels = runtime.protocol('huawei-receive-channels')
        host, target = (LOCAL.address, HOST) if reverse else (HOST, LOCAL.address)
        source = SimpleNamespace(interface='en0', network=LOCAL.network, address=host)
        self.share.local = SimpleNamespace(interface='en0', network=LOCAL.network, address=target)
        output = root / ('return.json' if reverse else 'status.json')
        identity_path = root / (host + '.pem')
        key = sender.auth.load_identity_key(identity_path)
        public = key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
        identity = sender.auth.protocol_v2_identity(public)
        self.share.private = sender.auth.load_identity_key(root / (target + '.pem'))
        receiving = self.share.private.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
        self.share.identity = sender.auth.protocol_v2_identity(receiving)
        self.share.node_id = sender.auth.meta_node_id(receiving)
        open_request = self.enterContext(patch.object(sender.auth, 'opening', wraps=sender.auth.opening))
        byte_request = self.enterContext(patch.object(sender, 'bytes_handshake', wraps=sender.bytes_handshake))
        file_request = self.enterContext(patch.object(sender, 'file_handshake', wraps=sender.file_handshake))
        argv = ['transfer', '--peer-ip', target, '--port', str(self.share.port),
                '--identity-key', str(identity_path), '--protocol-v2-identity',
                '--network-lan', '--send-file', str(selected), '--output', str(output)]
        if nearby:
            self.share.announce()
        mobile_id = json.dumps({'UDID': identity})
        if not reverse:
            self.share.datagram(record(mobile(deviceId=mobile_id, bType=3 if nearby else 0, serviceData='')))
        task, _, phone = self.connection(host)
        if reverse:
            # Open the return connection from the recipient of the first
            # transfer before sending any discovery. Answer its source check.
            await asyncio.sleep(0)
            self.assertIsNotNone(self.share._awaiting_discovery.check_started)
            response = (active_sender_reply(deviceId=mobile_id, wlanIp=host) if active_sender else
                        mobile(mode=10, deviceId=mobile_id, bType=3, wlanIp=host))
            response = response.replace(LOCAL.address.encode(), target.encode(), 1)
            self.share.datagram(dict(record(response, host=host), local=target))
            self.assertTrue(self.share._awaiting_discovery.event.is_set())
        self.assertFalse(self.share.visible_peers())
        clients = {self.share.port: phone}
        connected = []

        def listener(address):
            self.assertEqual(address, target)
            a, b = socket.socketpair()
            stream, client = TCPStream(a), TCPStream(b)
            self.addCleanup(stream.close)
            self.addCleanup(client.close)
            stream.peer_address = lambda: host
            stream.port = 40000 + len(connected)
            clients[stream.port] = client
            return stream

        def connect(command, **kwargs):
            self.assertEqual(command[0], '/usr/bin/nc')
            self.assertEqual(command[-2], target)
            port = int(command[-1])
            connected.append(port)
            return clients.pop(port)

        fake_socket = MagicMock()
        fake_socket.socket.return_value.__enter__.return_value.getsockname.return_value = (host, 56789)
        route = SimpleNamespace(stdout='interface: en0')
        process = SimpleNamespace(run=lambda *a, **kw: route, Popen=connect, PIPE=-1, DEVNULL=-3)
        with (patch.object(sys, 'argv', argv), patch.object(sender, 'socket', fake_socket),
              patch.object(sender, 'subprocess', process), patch.object(sender.auth, 'interfaces', return_value=[source]),
              patch.object(sender, 'print', create=True), patch.object(runtime, 'TCPListener', side_effect=listener)):
            client = asyncio.create_task(asyncio.to_thread(sender.main))
            async with asyncio.timeout(120 if selected.stat().st_size > 1024**2 else 10):
                while not self.engine.decisions:
                    if client.done():
                        client.result()
                        self.fail('sender stopped before approval')
                    await asyncio.sleep(.005)
                self.assertEqual(connected, [self.share.port])
                self.assertFalse(any(p.is_file() for p in Path(self.engine.destination).rglob('*')))
                await self.engine.command(dict(command='decision', id=self.engine.session['id'], accept=True))
                await asyncio.gather(task, client)
        result = json.loads(output.read_text())
        self.assertEqual(result.get('status'), 'dfile_batch_completed', result.get('error_reason'))
        self.assertTrue(result['receiver_accepted'])
        self.assertTrue(result['pc_metadata_initiated'])
        self.assertTrue(result['peer_metadata_verified'])
        self.assertTrue(result['metadata_ack_sent'])
        self.assertTrue(result['dfile_transfer_done_received'])
        open_request.assert_called_once_with(identity)
        self.assertEqual(byte_request.call_args.args[1], identity)
        self.assertEqual(file_request.call_args.args[1], identity)
        self.assertNotIn(identity, output.read_text())
        self.assertEqual(connected, [self.share.port, 40001, 40002])
        events = [c.kwargs for c in self.events.call_args_list if c.args == ('transfer',)]
        self.assertEqual((events[0]['state'], events[-1]['state']), ('request', 'complete'))
        received, = Path(self.engine.destination).iterdir()
        self.assertEqual(received.name, selected.name)
        with selected.open('rb') as original, received.open('rb') as copy:
            digest = hashlib.file_digest(original, 'sha256').hexdigest()
            self.assertEqual(events[-1]['files'][0]['sha256'], digest)
            self.assertEqual(hashlib.file_digest(copy, 'sha256').hexdigest(), digest)
        return received

    async def test_only_legacy_beta_routes_use_byte_order_identity(self):
        self.engine.discovering = True
        self.engine.scan_diagnostic = Mock()
        self.engine.publish_peers = Mock()
        selected = Path(self.engine.destination) / 'share.txt'
        selected.write_bytes(b'local test')

        def launch(command, **kwargs):
            Path(command[command.index('--output') + 1]).write_text(json.dumps({'dfile_transfer_done_received': True}))
            return SimpleNamespace(pid=99999999, poll=lambda: 0, wait=lambda timeout: 0, stdin=None, stdout=None)

        for beta, business in ((True, 0), (True, 3), (True, 5), (False, 0), (False, 5)):
            with self.subTest(beta=beta, business=business), patch.object(sys, '_androp_vendor_beta', beta):
                self.share.peers.clear()
                if business == 3:
                    self.engine.scan_token = object()
                    self.share.announce()
                self.share.datagram(record(mobile(bType=business, mode=10 if business == 3 else 1)))
                recipient, = self.share.visible_peers()
                with patch('huawei_runtime.subprocess.Popen', side_effect=launch) as worker:
                    await self.share.send(recipient['id'], [selected], 'Test', None, preserve_originals=True)
                worker.assert_called_once()
                arguments = worker.call_args.args[0]
                self.assertEqual('--protocol-v2-identity' in arguments, beta and business in (0, 3))
                self.assertIn('--network-lan', arguments)
                self.assertEqual(arguments[arguments.index('--peer-ip') + 1], HOST)
                self.assertEqual(arguments[arguments.index('--port') + 1], '33651')
                self.assertFalse(self.engine.trusted_ids)

    async def test_source_never_discovered_and_concurrent_attempt_are_rejected(self):
        with patch('huawei_runtime.DISCOVERY_GRACE', .01):
            task, first, _ = self.connection()
            await asyncio.sleep(0)
            _, second, _ = self.connection()
            self.assertEqual(second.poll(), 0)
            await task
        self.assertEqual(first.poll(), 0)
        self.assertEqual([c.kwargs['phase'] for c in self.share.emit.call_args_list],
                         ['busy', 'undiscovered_peer'])
        self.assertFalse(self.events.called)
        self.share.channels.receive.assert_not_called()

    async def test_standard_session_does_not_trigger_an_ecology_ack(self):
        self.share.datagram(record(mobile()))
        self.share.emit.reset_mock()
        task, _, phone = self.connection()
        auth = self.share.receiver.transfer.auth
        packet = json.dumps(dict(CODE=4, DST_BUS_NAME='IShareAuthSession')).encode() + b'\0'
        phone.write(auth.frame(8, 1, packet))
        await task
        self.assertEqual(self.share.emit.call_args.kwargs['phase'], 'huawei_standard_auth')
        self.assertFalse(self.events.called)
        self.share.channels.receive.assert_not_called()

    async def test_cancellation_closes_only_the_incoming_stream(self):
        task, stream, _ = self.connection()
        await asyncio.sleep(0)
        await self.share._stop_incoming()
        self.assertTrue(task.cancelled())
        self.assertEqual(stream.poll(), 0)
        self.share.listener.close.assert_not_called()
        self.assertIsNone(self.share._awaiting_discovery)

    async def test_run_dispatches_repeated_offers_and_unregisters_listener(self):
        # Use a local readiness descriptor to exercise the actual event loop
        # while two independent streams arrive at one advertised endpoint.
        signal, trigger = socket.socketpair()
        self.addCleanup(trigger.close)
        listener = TCPStream(signal)
        self.addCleanup(listener.close)
        self.share.listener = None
        ready = asyncio.Event()
        pending = []

        async def open_listener():
            self.share.listener = listener
            self.share.children = runtime.Processes()
            self.share.children.append(listener)
            ready.set()

        def accept_stream():
            signal.recv(1)
            return pending.pop(0)

        listener.accept_stream = accept_stream
        fd = listener.fileno()
        with (patch('huawei_runtime.interfaces', return_value=[LOCAL]),
              patch.object(self.share, 'open_listener', side_effect=open_listener) as opened,
              patch('huawei_runtime.DISCOVERY_GRACE', .01)):
            main = asyncio.create_task(self.share.run())
            try:
                async with asyncio.timeout(3):
                    await ready.wait()
                    for _ in range(2):
                        a, b = socket.socketpair()
                        self.addCleanup(b.close)
                        stream = TCPStream(a)
                        self.addCleanup(stream.close)
                        stream.peer_address = lambda: HOST
                        pending.append(stream)
                        trigger.sendall(b'x')
                        while stream.poll() is None:
                            await asyncio.sleep(.005)
                        self.assertEqual(self.share._reader_fd, fd)
                        self.assertIsNone(listener.poll())
                    opened.assert_awaited_once()
            finally:
                main.cancel()
                await asyncio.gather(main, return_exceptions=True)
        self.assertTrue(main.cancelled())
        self.assertEqual(listener.poll(), 0)
        self.assertIsNone(self.share._reader_fd)
        self.assertFalse(self.share.loop.remove_reader(fd))
        self.assertEqual([c.kwargs.get('phase') for c in self.share.emit.call_args_list
                          if c.kwargs.get('detail') == 'huawei_incoming_rejected'],
                         ['undiscovered_peer', 'undiscovered_peer'])
