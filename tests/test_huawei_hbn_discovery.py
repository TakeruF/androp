# SPDX-License-Identifier: GPL-3.0-only
"""HBN 4.2 discovery at the Mac adapter boundary, with no network traffic."""
import asyncio
import base64
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from test_huawei_discovery_legacy import Engine, HOST, LOCAL, mobile, runtime
from test_huawei_native_compat import record
from test_huawei_onehop import EXT, ID, START, announce
from test_huawei_onehop_entry import service_post


def direct(**changes):
    # HBN CoapResponseService uses NON, no coapUri or seqNo. The mobile()
    # fixture normally constructs the OpenHarmony 4.0 CON response instead.
    packet = announce(**({'mode': 0} | changes))
    return b'\x50' + packet[1:]


def with_mid(packet, mid):
    return packet[:2] + mid.to_bytes(2, 'big') + packet[4:]


class HbnDiscovery(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.clock = self.enterContext(patch.object(runtime, 'time'))
        self.clock.monotonic.return_value = 10
        self.engine = Mock(huawei_enabled=True, scan_enabled=True, discovering=False, brand_hints={},
                           huawei_sender_at=None, trusted_only=False, busy=False, _observer_sleep=False,
                           picker_token=object())
        self.engine.name = 'anDrop'
        self.share = runtime.HuaweiRuntime(self.engine, Mock())
        self.share.enabled, self.share.local = True, LOCAL
        self.share.identity, self.share.listener, self.share.port = 'A' * 64, Mock(), 12345

    def deliver(self, packet, host=HOST):
        self.share.emit.reset_mock()
        self.share.datagram(record(packet, host))
        return [(c.kwargs['host'], base64.b64decode(c.kwargs['data']))
                for c in self.share.emit.call_args_list if c.args == ('huawei_datagram',)]

    def search(self):
        self.engine.discovering = True
        self.share.announce()

    def assert_no_tcp(self):
        self.assertEqual(self.share.visible_peers(), [])
        self.assertNotIn(HOST, self.share.incoming_queries)
        self.assertEqual(self.share._incoming_candidates(HOST), [])
        self.assertFalse(self.share.active)
        self.assertFalse(self.share.senders)

    def test_mobile_search_is_only_a_share_query_even_with_other_service_metadata(self):
        self.share._awaiting_discovery = runtime._DiscoveryWait(HOST, Mock())
        for service in ('', 'role:other', 'port:33651,', 'role:other,port:33651'):
            with self.subTest(service=service):
                self.clock.monotonic.return_value += 3
                replies = self.deliver(announce(serviceData=service))
                self.assert_no_tcp()
                self.share._awaiting_discovery.event.set.assert_not_called()
                (destination, reply), = replies
                self.assertEqual((destination, reply[:2]), (HOST, b'\x50\x02'))
                self.assertTrue(reply[4:].startswith(b'\x3c' + HOST.encode() + b'\x8d\x02device_discover\xff'))
                body = json.loads(reply.split(b'device_discover\xff', 1)[1][:-1])
                self.assertEqual((body['bType'], body['mode'], body['type']), (0, 10, 12))
                self.assertNotIn('coapUri', body)
                self.assertIn('summary:', body['extendServiceData'])
                self.assertFalse(self.share._legacy_pending)
                self.assertEqual(self.deliver(announce(serviceData=service)), [])
        request = START.post(ID, LOCAL.address)
        self.assertEqual(self.deliver(request), [(HOST, b'\x60\x41' + request[2:4])])
        self.assert_no_tcp()

    def test_shared_service_port_is_not_a_dmsg_or_tcp_endpoint(self):
        self.search()
        for service in ('port:33651,', 'tag:other,port:33651', 'tag:other', ''):
            with self.subTest(service=service):
                self.engine.picker_token = object()
                self.search()
                self.engine.scan_diagnostic.reset_mock()
                outbound = self.deliver(direct(serviceData=service))
                self.assert_no_tcp()
                self.assertEqual(outbound, [])
                self.assertTrue(self.share.onehop_visible())
                if 'port:' in service:
                    self.assertNotIn('huawei_summary_no_port', repr(self.engine.scan_diagnostic.call_args_list))
        self.assertNotIn(EXT, repr(self.share.emit.call_args_list))

    def test_mode_one_direct_non_is_not_a_broadcast_query(self):
        self.search()
        packet = direct().replace(b'"mode":0', b'"mode":1', 1)
        self.assertEqual(self.deliver(packet.replace(LOCAL.address.encode(), HOST.encode(), 1)), [])
        self.assertFalse(self.share.onehop_visible())
        self.assertEqual(self.deliver(packet), [])
        self.assertTrue(self.share.onehop_visible())
        self.assert_no_tcp()
        self.engine._observer_sleep = True
        self.share.sync_nearby_visibility()
        self.engine._observer_sleep = False
        self.deliver(packet)
        self.assertFalse(self.share.onehop_visible())
        self.assertEqual(self.deliver(START.post(ID, LOCAL.address)), [])

    def test_ambiguous_hbn_fields_do_not_fall_through_to_legacy_port(self):
        self.search()
        for changes in ({'extendServiceData': EXT + ',nbVer:8'}, {'extendServiceData': EXT + ',' + EXT},
                        {'extendServiceData': EXT[:-9] + ',nbVer:9'}, {'capabilityBitmap': [256, 1]},
                        {'deviceId': 'X' * 96}, {'devicename': 'a' * 64}, {'bData': 'other'}):
            with self.subTest(changes=changes):
                self.assertEqual(self.deliver(direct(serviceData='port:12345', **changes)), [])
                self.assertFalse(self.share.onehop_visible())
                self.assert_no_tcp()

    def test_conventional_port_records_keep_their_transport(self):
        for beta, business, extension in ((True, 0, 'nbVer:9'), (True, 0, EXT.replace('nbVer:9', 'nbVer:8')),
                                          (True, 5, EXT), (False, 0, EXT)):
            with self.subTest(beta=beta, business=business), patch.object(sys, '_androp_vendor_beta', beta):
                self.share.peers.clear()
                self.deliver(mobile(mode=0, bType=business, extendServiceData=extension))
                peer, = self.share.peers.values()
                self.assertEqual(peer['port'], 33651)
                self.assertEqual(bool(peer.get('legacy')), business == 0)

    def test_summary_does_not_hide_con_or_sequenced_non_responses(self):
        self.search()
        cases = ((10, None, 33651), (0, None, 1), (10, 42, 33651), (0, 0, 65535), (10, 65535, 2468))
        for mid, (mode, seq, port) in enumerate(cases, 0xff00):
            with self.subTest(mode=mode, seq=seq):
                service = f'port:{port},'
                if seq is None:
                    raw = mobile(mode=mode, serviceData=service, extendServiceData=EXT)
                else:
                    raw = direct(mode=mode, serviceData=service, seqNo=seq)
                raw = raw[:2] + mid.to_bytes(2, 'big') + raw[4:]
                self.share._awaiting_discovery = runtime._DiscoveryWait(HOST, Mock())
                self.engine.publish_peers.reset_mock()
                replies = self.deliver(raw)
                ack = [(HOST, b'\x60\x00' + raw[2:4])] if seq is None else []
                self.assertEqual([r for r in replies if len(r[1]) == 4], ack)
                self.assertEqual(self.deliver(raw), ack)  # Publication throttling never suppresses ACK.
                peer, = self.share._incoming_candidates(HOST)
                self.assertEqual((peer['port'], peer['legacy']), (port, True))
                self.assertEqual(self.share.visible_peers()[0]['id'], peer['id'])
                self.share._awaiting_discovery.event.set.assert_called()
                self.engine.publish_peers.assert_called()
                self.assertFalse(self.share.onehop_visible())
                self.assertEqual(self.deliver(START.post(ID, LOCAL.address)), [])

    def test_summary_preserves_ordinary_port_validation_and_coap_options(self):
        self.search()
        for service in ('port:0', 'port:65536', 'port:1,port:1', 'port:１２'):
            with self.subTest(service=service):
                self.assertEqual(self.deliver(announce(mode=10, serviceData=service)), [])
                self.assertEqual(self.deliver(direct(seqNo=0, serviceData=service)), [])
                self.assertFalse(self.share.onehop_visible())
                self.assert_no_tcp()
        non = direct(serviceData='port:2468,')
        for raw in (b'\x51' + non[1:4] + b'x' + non[4:],
                    non.replace(b'device_discover\xff', b'device_discover\x11\x32\xff', 1),
                    announce(seqNo=65535, serviceData='port:2468,')):
            with self.subTest(header=raw[:2]):
                self.share.peers.clear()
                self.deliver(raw)
                peer, = self.share._incoming_candidates(HOST)
                self.assertEqual(peer['port'], 2468)
                self.assertFalse(self.share.onehop_visible())

    def test_invalid_sequence_cannot_turn_a_summary_into_a_route(self):
        self.search()
        for seq in (True, False, 1.0, '1', None, -1, 65536):
            with self.subTest(seq=seq):
                self.assertEqual(self.deliver(direct(serviceData='port:33651,', seqNo=seq)), [])
                self.assertFalse(self.share.onehop_visible())
                self.assert_no_tcp()

    def test_other_hbn_query_retires_old_query_even_when_reply_is_throttled(self):
        mid = 0x70
        for beta in (True, False):
            for elapsed, service in ((.1, ''), (2, 'port:33651,'), (2.1, '')):
                with (self.subTest(beta=beta, elapsed=elapsed), patch.object(sys, '_androp_vendor_beta', beta),
                      patch.object(runtime.secrets, 'randbelow', return_value=750)):
                    self.clock.monotonic.return_value += 4
                    start = self.clock.monotonic.return_value
                    (host, reply), = self.deliver(mobile(deviceId='A', serviceData=''))
                    self.assertEqual((host, reply[:2]), (HOST, b'\x40\x02'))
                    self.assertIn(HOST, self.share.incoming_queries)
                    self.assertEqual(HOST in self.share._legacy_pending, beta)
                    self.share._awaiting_discovery = runtime._DiscoveryWait(HOST, Mock())
                    self.clock.monotonic.return_value += elapsed
                    other = announce(deviceId='B', serviceData=service)
                    mid += 1  # Each case represents a new search.
                    sent = self.deliver(with_mid(other, mid))
                    self.assertEqual([(h, p[:2]) for h, p in sent],
                                     [(HOST, b'\x50\x02')] if beta and elapsed >= 2 else [])
                    self.share.emit.reset_mock()
                    self.clock.monotonic.return_value = start + 3
                    self.share.announce()  # Checking candidates first would consume the retry.
                    self.assertFalse(any(c.args == ('huawei_datagram',) and c.kwargs['host'] == HOST
                                         for c in self.share.emit.call_args_list))
                    self.assertFalse(self.share._legacy_pending)
                    self.share._awaiting_discovery.event.set.assert_not_called()
                    self.assert_no_tcp()

    def test_duplicate_hbn_query_cannot_retire_a_newer_sender_on_the_same_address(self):
        for beta in (True, False):
            with self.subTest(beta=beta), patch.object(sys, '_androp_vendor_beta', beta):
                self.clock.monotonic.return_value += 12
                old = with_mid(announce(deviceId='A'), 0xffff)
                self.deliver(old)
                self.clock.monotonic.return_value += 2
                (_, reply), = self.deliver(mobile(deviceId='B', serviceData=''))
                current = self.share.incoming_queries[HOST].copy()
                self.clock.monotonic.return_value += .1
                self.assertEqual(self.deliver(old), [])
                self.assertEqual(self.share.incoming_queries.get(HOST), current)
                if beta:
                    self.clock.monotonic.return_value = self.share._legacy_pending[HOST][0]
                    self.share.emit.reset_mock()
                    self.share._retry_legacy(self.clock.monotonic.return_value)
                    self.share.emit.assert_called_once_with(
                        'huawei_datagram', host=HOST, data=base64.b64encode(reply).decode())
                self.assertEqual(self.share._incoming_candidates(HOST), [current])
                self.assert_no_tcp()

    def test_duplicate_share_response_does_not_reopen_the_picker_route(self):
        self.search()
        old = with_mid(direct(serviceData='port:33651,'), 0xffff)
        self.assertEqual(self.deliver(old), [])
        self.assertTrue(self.share.onehop_visible())
        self.engine.discovering = False
        self.share.sync_nearby_visibility()
        self.clock.monotonic.return_value += 2.5
        self.engine.picker_token = object()
        self.search()
        self.engine.publish_peers.reset_mock()
        self.assertEqual(self.deliver(old), [])
        self.assertFalse(self.share.onehop_visible())
        self.engine.publish_peers.assert_not_called()
        request = START.post(ID, LOCAL.address)
        self.assertEqual(self.deliver(request), [])
        self.assertEqual(self.deliver(with_mid(old, 0)), [])
        self.assertTrue(self.share.onehop_visible())
        self.assertEqual(self.deliver(request), [(HOST, b'\x60\x41' + request[2:4])])
        self.assert_no_tcp()

    def test_duplicates_cannot_extend_public_or_picker_lifetime(self):
        self.search()
        query, response = announce(), direct()
        self.deliver(query)
        self.deliver(response)
        self.assertTrue(self.share.onehop_visible())
        self.clock.monotonic.return_value += 5.5
        self.search()
        self.deliver(query)
        self.deliver(response)
        self.clock.monotonic.return_value = 10 + runtime.PEER_LIFETIME
        self.assertFalse(self.share.onehop_visible())
        request = START.post(ID, LOCAL.address)
        self.assertEqual(self.deliver(request), [])
        self.engine.discovering = False
        self.share.sync_nearby_visibility()
        self.assertEqual(self.deliver(request), [])
        # The duplicate at 5.5 s did not move the first-seen deadline.
        self.assertEqual(len(self.deliver(query)), 1)
        self.assertEqual(self.deliver(request), [(HOST, b'\x60\x41' + request[2:4])])
        self.assert_no_tcp()

    def test_repeated_query_can_reply_after_throttle_without_renewing_receipts(self):
        query = with_mid(announce(), 201)
        request = with_mid(START.post(ID, LOCAL.address), 0)
        self.assertEqual(len(self.deliver(with_mid(query, 200))), 1)
        self.clock.monotonic.return_value = 10.1
        self.assertEqual(self.deliver(query), [])
        self.assertEqual(self.deliver(request), [(HOST, b'\x60\x41' + request[2:4])])
        for at, due in ((11.999, False), (12, True), (12.2, False), (14.3, True), (19.99, True)):
            self.clock.monotonic.return_value = at
            sent = self.deliver(query)
            self.assertEqual([(host, raw[:2]) for host, raw in sent], [(HOST, b'\x50\x02')] if due else [])
            self.assertEqual(self.deliver(request), [])
        self.clock.monotonic.return_value = 10 + runtime.PEER_LIFETIME
        self.assertEqual(len(self.deliver(with_mid(request, 1))), 1)
        self.clock.monotonic.return_value = 10.1 + runtime.PEER_LIFETIME
        self.assertEqual(self.deliver(with_mid(request, 2)), [])
        self.assertFalse(self.share._legacy_pending)
        self.assert_no_tcp()

    def test_first_public_retry_after_pause_uses_original_deadline(self):
        for mid, (owner, field, value) in enumerate((
                (self.engine, 'busy', True), (self.engine, 'trusted_only', True),
                (self.engine, '_observer_sleep', True), (self.engine, 'scan_enabled', False),
                (self.share, 'active', object()), (self.share, 'listener', None),
                (self.share, 'awaiting_enabled', True))):
            with self.subTest(field=field):
                start = self.clock.monotonic.return_value
                query = with_mid(announce(), mid)
                request = with_mid(START.post(ID, LOCAL.address), mid)
                with patch.object(owner, field, value):
                    self.assertEqual(self.deliver(query), [])
                    self.clock.monotonic.return_value = start + 2
                    self.assertEqual(self.deliver(query), [])
                self.assertEqual(self.deliver(request), [])  # No automatic activation on resume.
                self.clock.monotonic.return_value = start + 2.2
                self.assertEqual(len(self.deliver(query)), 1)
                self.assertEqual(self.deliver(request), [(HOST, b'\x60\x41' + request[2:4])])
                self.clock.monotonic.return_value = start + runtime.PEER_LIFETIME
                self.assertEqual(self.deliver(with_mid(request, mid + 100)), [])
                self.assert_no_tcp()

    def test_public_retry_cannot_reopen_a_cleared_route_or_picker(self):
        query = announce()
        self.assertEqual(len(self.deliver(query)), 1)
        with patch.object(self.engine, 'trusted_only', True):
            self.clock.monotonic.return_value += 2
            self.assertEqual(self.deliver(query), [])
        self.search()
        self.assertEqual(self.deliver(query), [])
        self.assertEqual(self.deliver(START.post(ID, LOCAL.address)), [])
        self.assertFalse(self.share.onehop_visible())
        self.assertEqual(len(self.deliver(with_mid(query, 0))), 1)
        self.assert_no_tcp()

    def test_delayed_retry_cannot_displace_a_newer_query_even_after_consumption(self):
        for busy in (False, True):
            with self.subTest(busy=busy):
                self.clock.monotonic.return_value += 12
                old = announce(deviceId='A')
                with patch.object(self.engine, 'busy', busy):
                    self.deliver(old)
                self.clock.monotonic.return_value += 2
                self.deliver(mobile(deviceId='B', serviceData=''))
                pending = self.share._legacy_pending[HOST]
                self.clock.monotonic.return_value += 2
                self.assertEqual(self.deliver(old), [])
                self.assertEqual(self.share._legacy_pending.get(HOST), pending)
                self.assertEqual(len(self.share._incoming_candidates(HOST)), 1)
                self.assertEqual(self.deliver(old), [])
                if busy:
                    self.assertEqual(self.deliver(START.post('A', LOCAL.address)), [])
                self.assert_no_tcp()

    def test_retry_after_pause_preserves_newer_routes_and_receipts(self):
        other = '192.168.30.4'
        query = announce()
        with patch.object(self.engine, 'busy', True):
            self.deliver(query)
        self.clock.monotonic.return_value += 1
        self.deliver(announce(wlanIp=other, coapUri=f'coap://{other}/device_discover'), other)
        request = with_mid(START.post(ID, LOCAL.address), 1)
        self.assertEqual(len(self.deliver(request, other)), 1)
        self.clock.monotonic.return_value += 2
        self.assertEqual(len(self.deliver(query)), 1)
        self.assertEqual(self.deliver(request, other), [])
        self.assertEqual(len(self.deliver(with_mid(request, 2), other)), 1)
        self.assert_no_tcp()

    def test_newer_hbn_identity_blocks_deferred_and_public_retries(self):
        for busy in (False, True):
            with self.subTest(busy=busy):
                self.clock.monotonic.return_value += 12
                old = announce(deviceId='A')
                with patch.object(self.engine, 'busy', busy):
                    self.deliver(old)
                self.deliver(announce(deviceId='B'))  # Same clock tick and MID.
                self.clock.monotonic.return_value += 3
                self.assertEqual(self.deliver(old), [])
                self.assertEqual(self.deliver(START.post('A', LOCAL.address)), [])
                self.assertEqual(len(self.deliver(START.post('B', LOCAL.address))), int(busy))
                self.assert_no_tcp()

    def test_deferred_query_cannot_displace_a_full_public_route_table(self):
        query = announce()
        with patch.object(self.engine, 'busy', True):
            self.deliver(query)
        for suffix in range(4, 68):
            host = f'192.168.30.{suffix}'
            self.deliver(announce(wlanIp=host, coapUri=f'coap://{host}/device_discover'), host)
        self.clock.monotonic.return_value += 2
        self.assertEqual(self.deliver(query), [])
        request = START.post(ID, LOCAL.address)
        self.assertEqual(self.deliver(request), [])
        self.assertEqual(len(self.deliver(request, '192.168.30.4')), 1)
        self.assertEqual(len(self.share.responses), 64)
        self.assert_no_tcp()

    def fill_public_routes(self):
        for suffix in range(4, 68):
            host = f'192.168.30.{suffix}'
            self.assertEqual(len(self.deliver(announce(wlanIp=host, coapUri=f'coap://{host}/device_discover'), host)), 1)

    def test_full_table_retry_matches_selection_until_original_deadline(self):
        self.assertFalse(self.engine.discovering)
        self.fill_public_routes()
        query = announce()
        start = START.post(ID, LOCAL.address)
        self.clock.monotonic.return_value = 11
        initial = self.deliver(query)
        self.assertEqual(self.deliver(start), [])
        self.assertEqual(self.deliver(start, '192.168.30.4'), [('192.168.30.4', b'\x60\x41' + start[2:4])])
        self.clock.monotonic.return_value = 19.9
        full = self.deliver(query)

        self.clock.monotonic.return_value = 20
        recovered = self.deliver(query)
        self.assertEqual(len(recovered), 1)
        (host, reply), = recovered
        self.assertEqual((host, reply[:2]), (HOST, b'\x50\x02'))
        body = json.loads(reply.split(b'device_discover\xff', 1)[1][:-1])
        self.assertEqual((body['bType'], body['mode']), (0, 10))
        self.assertIn('summary:', body['extendServiceData'])
        self.assertNotIn('seqNo', body)
        self.assertEqual((initial, full), ([], []))

        self.clock.monotonic.return_value = 20.9
        self.assertEqual(self.deliver(query), [])
        main = service_post(b'{"rev":"MainCtrl","payload":"fixture"}', 71)
        self.assertEqual(self.deliver(main, '192.168.30.4'), [])
        self.share.emit.assert_any_call('diagnostic', detail='huawei_onehop_mainctrl_no_route', phase='discovery')
        self.assertEqual(self.deliver(main), [])
        self.share.emit.assert_any_call('diagnostic', detail='huawei_onehop_mainctrl', phase='discovery')
        self.assertEqual(self.deliver(start), [(HOST, b'\x60\x41' + start[2:4])])
        self.clock.monotonic.return_value = 11 + runtime.PEER_LIFETIME
        self.assertEqual(self.deliver(with_mid(start, 72)), [])
        self.assert_no_tcp()

    def test_full_table_query_cannot_resume_after_public_visibility_is_revoked(self):
        self.fill_public_routes()
        query = announce()
        self.clock.monotonic.return_value = 11
        self.assertEqual(self.deliver(query), [])
        self.engine.trusted_only = True
        self.share.sync_nearby_visibility()
        self.engine.trusted_only = False
        self.clock.monotonic.return_value = 12
        self.assertEqual(self.deliver(query), [])
        self.assertEqual(self.deliver(START.post(ID, LOCAL.address)), [])
        self.assert_no_tcp()

    def test_source_check_for_another_id_supersedes_a_deferred_query(self):
        query = announce(deviceId='A')
        with patch.object(self.engine, 'busy', True):
            self.deliver(query)
        waiting = runtime._DiscoveryWait(HOST, asyncio.Event(), check_started=10)
        self.share._awaiting_discovery = waiting
        self.deliver(mobile(mode=0, bType=3))
        self.assertTrue(waiting.event.is_set())
        response = waiting.response.copy()
        self.clock.monotonic.return_value += 2
        self.assertEqual(self.deliver(query), [])
        self.assertEqual(waiting.response, response)
        self.assertEqual(self.deliver(START.post('A', LOCAL.address)), [])
        self.assert_no_tcp()

    def test_failed_reply_can_retry_only_after_throttle_and_within_original_lease(self):
        query = announce()
        with patch.object(self.share, 'send_datagram', side_effect=OSError), self.assertRaises(OSError):
            self.deliver(query)
        self.clock.monotonic.return_value += 1.99
        self.assertEqual(self.deliver(query), [])
        self.clock.monotonic.return_value = 12
        self.assertEqual(len(self.deliver(query)), 1)
        self.clock.monotonic.return_value = 10 + runtime.PEER_LIFETIME
        self.assertEqual(self.deliver(START.post(ID, LOCAL.address)), [])
        self.assert_no_tcp()

    def test_reused_mid_is_scoped_to_the_actual_datagram_and_listener(self):
        self.search()
        other = '192.168.30.4'
        for host in (HOST, other):
            self.deliver(direct(wlanIp=host), host)
            request = with_mid(START.post(ID, LOCAL.address), 0xff00)
            self.assertEqual(self.deliver(request, host), [(host, b'\x60\x41\xff\x00')])
        for mid in range(150):
            self.deliver(with_mid(direct(), mid))
        self.assertLessEqual(len(self.share._share_discoveries), 128)
        self.share._close_listener()
        self.assertFalse(self.share._share_discoveries)
        self.share.listener = Mock()
        self.search()
        self.deliver(with_mid(direct(), 149))
        self.assertTrue(self.share.onehop_visible())
        self.assert_no_tcp()

    def test_same_mid_new_content_and_newer_harmony_routes_remain_independent(self):
        self.search()
        self.deliver(announce(deviceId='A'))
        self.deliver(direct(deviceId='B'))
        self.assertTrue(self.share.onehop_visible())
        for identity in ('A', 'B'):
            self.assertEqual(self.deliver(START.post(identity, LOCAL.address)), [])
        for business, port in ((0, 2468), (5, 3579)):
            raw = mobile(mode=0, bType=business, extendServiceData=EXT,
                         serviceData=f'port:{port},', capabilityBitmap=[256] if not business else [192])
            for _ in range(2):
                replies = self.deliver(raw)
                self.assertIn((HOST, b'\x60\x00' + raw[2:4]), replies)
            peer, = self.share._incoming_candidates(HOST)
            self.assertEqual(peer['port'], port)
            self.assertEqual(bool(peer.get('legacy')), business == 0)
        self.clock.monotonic.return_value += 3
        self.deliver(direct(deviceId='B'))
        self.assertEqual(self.share._incoming_candidates(HOST), [peer])
        self.assertEqual(peer['last'], 10)

    def test_unrelated_or_invalid_hbn_does_not_cancel_a_valid_retry(self):
        (host, reply), = self.deliver(mobile(serviceData=''))
        original = self.share.incoming_queries[HOST].copy()
        due = self.share._legacy_pending[HOST][0]
        self.clock.monotonic.return_value += .1
        other = '192.168.30.4'
        self.deliver(announce(deviceId='B', wlanIp=other, coapUri=f'coap://{other}/device_discover'), other)
        for raw in (announce(), direct(deviceId='B'), announce(deviceId='B', serviceData='port:0'),
                    announce(deviceId='B', seqNo=False),
                    announce(deviceId='B', extendServiceData=EXT + ',nbVer:8'),
                    announce(deviceId='B', coapUri=f'coap://{other}/device_discover')):
            self.assertEqual(self.deliver(raw), [])
        self.clock.monotonic.return_value = due
        self.share.emit.reset_mock()
        self.share._retry_legacy(due)
        self.share._retry_legacy(due + 1)
        self.share.emit.assert_called_once_with('huawei_datagram', host=host, data=base64.b64encode(reply).decode())
        self.assertEqual(self.share._incoming_candidates(HOST), [original])

    def test_restricted_visibility_still_retires_another_id_without_replying(self):
        self.engine.trusted_only = True
        self.deliver(mobile(deviceId='A', serviceData=''))
        due = self.share._legacy_pending[HOST][0]
        self.clock.monotonic.return_value = due
        self.assertEqual(self.deliver(announce(deviceId='B')), [])
        self.share._retry_legacy(due)
        self.assertFalse(any(c.args == ('huawei_datagram',) for c in self.share.emit.call_args_list))
        self.assert_no_tcp()
        self.engine.trusted_only = False
        self.assertEqual(self.deliver(START.post('B', LOCAL.address)), [])

    def test_hbn_id_change_cancels_retry_without_erasing_a_port_advertisement(self):
        self.deliver(mobile(deviceId='A', serviceData='port:2468,'))
        prior, = self.share.peers.values()
        due = self.share._legacy_pending[HOST][0]
        self.clock.monotonic.return_value += .1
        self.assertEqual(self.deliver(announce(deviceId='B', serviceData='port:33651,')), [])
        self.assertFalse(self.share._legacy_pending)
        self.share.emit.reset_mock()
        self.share._retry_legacy(due)
        self.share.emit.assert_not_called()
        self.assertEqual(list(self.share.peers.values()), [prior])
        self.assertEqual((prior['port'], prior['last']), (2468, 10))
        self.assertFalse(self.share.incoming_queries)

    def test_regular_build_filters_only_hbn_not_classic_or_sequenced_tcp(self):
        self.engine.discovering = True
        self.share._awaiting_discovery = runtime._DiscoveryWait(HOST, Mock())
        with patch.object(sys, '_androp_vendor_beta', False):
            for make in (direct, announce):
                for service in ('', 'port:33651,', 'tag:other,port:33651'):
                    with self.subTest(packet=make.__name__, service=service):
                        self.assertEqual(self.deliver(make(serviceData=service)), [])
                        self.assert_no_tcp()
                        self.share._awaiting_discovery.event.set.assert_not_called()
                        self.assertFalse(self.share.onehop_visible())
            self.assertFalse(self.share._legacy_pending)
            self.assertEqual(self.deliver(START.post(ID, LOCAL.address)), [])
            non = direct(serviceData='port:33651,')
            for label, packet in (
                ('CON', mobile(mode=0, extendServiceData=EXT)), ('classic', mobile()),
                ('implicit business', mobile(omitted=('bType',))),
                ('token', b'\x51' + non[1:4] + b'x' + non[4:]),
                ('content format', non.replace(b'device_discover\xff', b'device_discover\x11\x32\xff', 1)),
                ('sequenced response', direct(serviceData='port:33651,', seqNo=0)),
                ('sequenced query', announce(serviceData='port:33651,', seqNo=65535)),
                ('version only', direct(serviceData='port:33651,', extendServiceData='nbVer:9')),
                ('other summary', direct(serviceData='port:33651,', extendServiceData='summary:other,nbVer:9')),
                ('older', direct(serviceData='port:33651,', extendServiceData=EXT.replace('nbVer:9', 'nbVer:8'))),
                ('current', direct(serviceData='port:33651,', bType=5)),
            ):
                with self.subTest(transport=label):
                    self.share.peers.clear()
                    self.deliver(packet)
                    peer, = self.share._incoming_candidates(HOST)
                    self.assertEqual(peer['port'], 33651)
                    self.assertEqual(self.share.visible_peers()[0]['id'], peer['id'])

    def test_nearby_roles_open_a_window_only_for_an_actual_receiver_search(self):
        self.engine.discovering = True
        cases = ((['sender'], [(5, 10), (0, 10)]),
                 (['receiver'], [(5, 1), (0, 1)]),
                 (['sender', 'receiver'], [(5, 10), (0, 10), (5, 1), (0, 1)]))
        for mid, (roles, expected) in enumerate(cases):
            with self.subTest(roles=roles):
                self.engine.picker_token = object()
                self.clock.monotonic.return_value += 3
                self.share.emit.reset_mock()
                self.share.nearby_hints(roles)
                self.share.nearby_hints(roles)
                sent = []
                for call in self.share.emit.call_args_list:
                    if call.args == ('huawei_datagram',):
                        self.assertEqual(call.kwargs['host'], 'broadcast')
                        raw = base64.b64decode(call.kwargs['data'])
                        start = raw.index(b'\xff', 4 + (raw[0] & 15)) + 1
                        body = json.loads(raw[start:].rstrip(b'\0'))
                        sent.append((body['bType'], body['mode']))
                self.assertEqual(sent, expected)
                self.assertEqual(self.deliver(with_mid(direct(), mid)), [])
                self.assertEqual(self.share.onehop_visible(), 'receiver' in roles)
                self.assert_no_tcp()

    def test_throttled_receiver_and_sender_publication_do_not_extend_search(self):
        self.engine.discovering = True
        self.share.nearby_hints(['receiver'])
        self.clock.monotonic.return_value += 2.99
        self.share.emit.reset_mock()
        self.share.nearby_hints(['receiver'])
        self.share.emit.assert_not_called()
        self.share.nearby_hints(['sender'])
        self.clock.monotonic.return_value = 10 + runtime.PEER_LIFETIME
        self.deliver(direct())
        self.assertFalse(self.share.onehop_visible())
        self.assertEqual(self.deliver(START.post(ID, LOCAL.address)), [])
        self.assert_no_tcp()

    def test_query_cannot_be_attributed_to_a_new_picker_during_emission(self):
        self.engine.discovering = True
        def replace_picker(host, packet):
            if packet[:2] == b'\x50\x02' and b'"mode":1' in packet and b'"bType":0' in packet:
                self.engine.picker_token = object()
        for trigger in (self.search, lambda: self.share.nearby_hints(['receiver'])):
            before = self.engine.picker_token
            with patch.object(self.share, 'send_datagram', side_effect=replace_picker):
                trigger()
            self.assertIsNot(before, self.engine.picker_token)
            self.deliver(direct())
            self.assertFalse(self.share.onehop_visible())
            self.assertEqual(self.deliver(START.post(ID, LOCAL.address)), [])

    def test_nearby_query_needs_public_picker_and_a_fresh_generation(self):
        self.engine.discovering = True
        for owner, field, value in ((self.engine, 'trusted_only', True), (self.engine, 'scan_enabled', False),
                                    (self.engine, 'huawei_enabled', False), (self.engine, 'discovering', False),
                                    (self.engine, '_observer_sleep', True), (self.engine, 'busy', True),
                                    (self.engine, 'picker_token', None),
                                    (self.share, 'active', object()), (self.share, 'listener', None),
                                    (self.share, 'enabled', False), (sys, '_androp_vendor_beta', False)):
            with self.subTest(field=field), patch.object(owner, field, value):
                self.clock.monotonic.return_value += 3
                self.share.emit.reset_mock()
                self.share.nearby_hints(['sender', 'receiver'])
                self.assertIsNone(self.share._onehop_query)
                if owner is not sys:
                    self.share.emit.assert_not_called()
                if field in ('trusted_only', 'scan_enabled', 'huawei_enabled', 'discovering',
                             '_observer_sleep', 'busy', 'active'):
                    self.assertNotIn('Huawei', self.engine.brand_hints)
                    self.assertIsNone(self.engine.huawei_sender_at)
            self.deliver(direct())
            self.assertFalse(self.share.onehop_visible())
        self.clock.monotonic.return_value += 3
        self.share.nearby_hints(['receiver'])
        self.engine.picker_token = object()
        self.deliver(direct())
        self.assertFalse(self.share.onehop_visible())
        self.clock.monotonic.return_value += 3
        self.share.nearby_hints(['receiver'])
        self.clock.monotonic.return_value += runtime.PEER_LIFETIME
        self.deliver(direct())
        self.assertFalse(self.share.onehop_visible())
        self.assert_no_tcp()

    def test_picker_receipt_expires_on_close_or_replacement_without_a_timer_tick(self):
        for mid, boundary in enumerate(('close', 'replace', 'listener')):
            with self.subTest(boundary=boundary):
                self.search()
                self.deliver(with_mid(direct(), mid))
                self.assertTrue(self.share.onehop_visible())
                if boundary == 'close':
                    self.engine.discovering = False
                    self.share.sync_nearby_visibility()
                elif boundary == 'replace':
                    self.engine.picker_token = object()
                else:
                    self.share._close_listener()
                    self.share.listener = Mock()
                self.assertFalse(self.share.onehop_visible())
                self.assertEqual(self.deliver(START.post(ID, LOCAL.address)), [])
                self.assert_no_tcp()

    def test_close_preserves_public_route_but_not_a_picker_refresh_or_second_host(self):
        other = '192.168.30.4'
        self.deliver(announce())
        self.clock.monotonic.return_value += 6
        self.search()
        self.deliver(direct())
        self.deliver(direct(wlanIp=other), other)
        self.engine.discovering = False
        self.share.sync_nearby_visibility()
        request = START.post(ID, LOCAL.address)
        self.assertEqual(self.deliver(request, other), [])
        self.assertEqual(self.deliver(request), [(HOST, b'\x60\x41' + request[2:4])])
        self.assertEqual(self.deliver(request), [])
        self.clock.monotonic.return_value = 10 + runtime.PEER_LIFETIME
        fresh = request[:2] + bytes([request[2] ^ 1, request[3]]) + request[4:]
        self.assertEqual(self.deliver(fresh), [])
        self.assert_no_tcp()

    def test_public_query_during_scan_keeps_its_own_lifetime_and_receipt_history(self):
        self.search()
        self.deliver(direct())
        request = START.post(ID, LOCAL.address)
        self.assertEqual(self.deliver(request), [(HOST, b'\x60\x41' + request[2:4])])
        self.clock.monotonic.return_value += 4
        self.deliver(announce())
        self.engine.picker_token = object()
        self.share.nearby_hints(['receiver'])
        self.assertEqual(self.deliver(request), [])
        self.clock.monotonic.return_value += runtime.PEER_LIFETIME - .01
        fresh = request[:2] + bytes([request[2] ^ 1, request[3]]) + request[4:]
        self.assertEqual(self.deliver(fresh), [(HOST, b'\x60\x41' + fresh[2:4])])
        self.clock.monotonic.return_value = 14 + runtime.PEER_LIFETIME
        self.assertEqual(self.deliver(request), [])
        self.assert_no_tcp()

    def test_cross_role_identity_conflict_stays_blocked_on_close_until_expiry(self):
        self.deliver(announce())
        self.search()
        self.deliver(direct(deviceId='other'))
        for discovering in (True, False):
            self.engine.discovering = discovering
            self.share.sync_nearby_visibility()
            for identity in (ID, 'other'):
                self.assertEqual(self.deliver(START.post(identity, LOCAL.address)), [])
        self.clock.monotonic.return_value += runtime.PEER_LIFETIME
        self.deliver(announce())
        request = START.post(ID, LOCAL.address)
        self.assertEqual(self.deliver(request), [(HOST, b'\x60\x41' + request[2:4])])
        self.assert_no_tcp()

    def test_unrelated_metadata_bounds_and_unusable_service_ports(self):
        self.search()
        for service in ('tag:' + '界' * 20, 'port:0', 'port:65536', 'port:12,port:13',
                        'port:１２', 'tag:\x00', 'tag:x,tag:y', 'no-pair'):
            with self.subTest(service=service):
                self.assertEqual(self.deliver(direct(serviceData=service)), [])
                self.assertEqual(self.deliver(announce(serviceData=service)), [])
                self.assertFalse(self.share.onehop_visible())
                self.assert_no_tcp()
        self.assertEqual(self.deliver(direct(serviceData='test:' + '界' * 19 + 'x')), [])
        self.assertTrue(self.share.onehop_visible())  # 63 UTF-8 bytes
        self.assert_no_tcp()

    def test_direct_response_belongs_to_public_business_zero_query_only(self):
        self.engine.trusted_only = True
        self.search()  # The independent business-3 query can run here.
        self.engine.trusted_only = False
        self.deliver(direct())
        self.assertFalse(self.share.onehop_visible())
        self.search()
        self.clock.monotonic.return_value += runtime.PEER_LIFETIME
        self.deliver(direct())
        self.assertFalse(self.share.onehop_visible())
        self.search()
        self.clock.monotonic.return_value += runtime.PEER_LIFETIME - 0.01
        self.deliver(direct())
        self.assertTrue(self.share.onehop_visible())
        self.engine.picker_token = object()
        self.deliver(direct())
        self.assertFalse(self.share.onehop_visible())
        self.assert_no_tcp()

    def test_no_response_or_route_when_not_public_or_not_a_request(self):
        for field in ('trusted_only', '_observer_sleep', 'busy'):
            with self.subTest(field=field), patch.object(self.engine, field, True):
                self.assertEqual(self.deliver(announce(serviceData='port:33651,')), [])
                self.assert_no_tcp()
        for invalid in (b'\x40' + announce()[1:], announce(mode=10, coapUri=f'coap://{HOST}/device_discover'),
                        announce().replace(b'192.168.30.255', b'192.168.40.255')):
            self.assertEqual(self.deliver(invalid), [])
            self.assert_no_tcp()
        self.assertEqual(self.deliver(START.post(ID, LOCAL.address)), [])

    def test_same_device_gets_non_and_con_replies_in_either_order(self):
        self.search()
        shared_service = 'port:2468,'
        hbn = announce(serviceData=shared_service)
        for hbn_first, sequence in ((True, {}), (False, {}), (True, {'seqNo': 7})):
            with self.subTest(hbn_first=hbn_first, sequenced=bool(sequence)):
                start = self.clock.monotonic.return_value + 12
                self.clock.monotonic.return_value = start
                classic = mobile(mode=10, serviceData=shared_service, **sequence)
                if sequence:
                    classic = b'\x50' + classic[1:]
                order = (hbn, classic) if hbn_first else (classic, hbn)
                expected = {
                    hbn: [b'\x50\x02'],
                    classic: ([b'\x40\x02'] if sequence else [b'\x60\x00', b'\x40\x02']),
                }
                for index, packet in enumerate(order):
                    self.clock.monotonic.return_value = start + .1 * index
                    self.assertEqual([(host, raw[:2]) for host, raw in self.deliver(packet)],
                                     [(HOST, header) for header in expected[packet]])
                    if packet == hbn and index == 0:
                        self.assert_no_tcp()
                peer, = self.share.visible_peers()
                route = self.share.peers[peer['id']]
                self.assertEqual((route['host'], route['port'], route['last']),
                                 (HOST, 2468, start + (.1 if hbn_first else 0)))
                self.clock.monotonic.return_value = start + .2
                self.assertEqual(self.deliver(hbn), [])
                self.assertEqual(self.deliver(classic),
                                 [] if sequence else [(HOST, b'\x60\x00' + classic[2:4])])
                self.assertEqual(self.share._incoming_candidates(HOST), [route])
                self.clock.monotonic.return_value = route['last'] + runtime.PEER_LIFETIME
                self.assert_no_tcp()

    def test_short_interval_different_device_does_not_get_both_reply_formats(self):
        self.search()
        for hbn_first in (True, False):
            with self.subTest(hbn_first=hbn_first):
                self.clock.monotonic.return_value += 12
                hbn = announce(deviceId='other fixture', serviceData='port:2468,')
                classic = mobile(mode=10, serviceData='port:2468,')
                first, second = (hbn, classic) if hbn_first else (classic, hbn)
                self.assertIn(b'\x50\x02' if hbn_first else b'\x40\x02',
                              [raw[:2] for _, raw in self.deliver(first)])
                self.clock.monotonic.return_value += .1
                self.assertEqual(self.deliver(second),
                                 [(HOST, b'\x60\x00' + classic[2:4])] if hbn_first else [])

    def test_extra_reply_does_not_extend_the_shared_interval(self):
        for hbn_first in (False, True):
            with self.subTest(hbn_first=hbn_first):
                start = self.clock.monotonic.return_value + 12

                def packet(hbn, device, mid):
                    fields = {'deviceId': device, 'serviceData': 'port:2468,'}
                    raw = announce(**fields) if hbn else mobile(mode=10, **fields)
                    return with_mid(raw, mid)

                def headers(raw, at):
                    self.clock.monotonic.return_value = at
                    return [data[:2] for _, data in self.deliver(raw)]

                hbn_reply, classic_reply = [b'\x50\x02'], [b'\x60\x00', b'\x40\x02']
                primary, extra = (hbn_reply, classic_reply) if hbn_first else (classic_reply, hbn_reply)
                self.assertEqual(headers(packet(hbn_first, 'device A', 1), start), primary)
                self.assertEqual(headers(packet(not hbn_first, 'device A', 2), start + 1.9), extra)
                self.assertEqual(headers(packet(hbn_first, 'device B', 3), start + 1.95),
                                 [] if hbn_first else [b'\x60\x00'])
                self.assertEqual(headers(packet(hbn_first, 'device B', 4), start + 2.1), primary)
                self.assertEqual(headers(packet(not hbn_first, 'device B', 5), start + 2.2),
                                 [b'\x60\x00'] if hbn_first else [])

    def test_both_reply_formats_share_one_history_slot_per_host(self):
        first_hbn = announce(deviceId='device-0')
        for index in range(33):
            host = f'192.168.30.{index + 3}'
            fields = {'deviceId': f'device-{index}', 'wlanIp': host}
            classic = mobile(mode=10, **fields)
            hbn = announce(coapUri=f'coap://{host}/device_discover', **fields)
            self.assertEqual([raw[:2] for _, raw in self.deliver(classic, host)], [b'\x60\x00', b'\x40\x02'])
            self.assertEqual([raw[:2] for _, raw in self.deliver(hbn, host)], [b'\x50\x02'])

        self.clock.monotonic.return_value += .1
        self.assertEqual(self.deliver(first_hbn), [])
        self.assertEqual(len(self.share.responses), 33)

    def test_existing_publication_still_answers_during_tcp_grace(self):
        waiting = self.share._awaiting_discovery = runtime._DiscoveryWait(HOST, asyncio.Event())
        classic = mobile(mode=0, serviceData='port:2468,')
        self.assertEqual([raw[:2] for _, raw in self.deliver(classic)], [b'\x60\x00', b'\x40\x02'])
        self.assertTrue(waiting.event.is_set())
        self.clock.monotonic.return_value += .1
        self.assertEqual([raw[:2] for _, raw in self.deliver(announce())], [b'\x50\x02'])

    def test_searches_keep_the_extra_reply_during_tcp_grace(self):
        for picker in (False, True):
            with self.subTest(picker=picker):
                self.clock.monotonic.return_value += 12
                if picker:
                    self.search()
                self.assertEqual([raw[:2] for _, raw in self.deliver(announce())], [b'\x50\x02'])
                waiting = self.share._awaiting_discovery = runtime._DiscoveryWait(HOST, asyncio.Event())
                self.clock.monotonic.return_value += .1
                classic = mobile(mode=0 if picker else 1, serviceData='port:2468,')
                self.assertEqual([raw[:2] for _, raw in self.deliver(classic)],
                                 [b'\x60\x00', b'\x40\x02'] if picker else [b'\x40\x02'])
                self.assertTrue(waiting.event.is_set())

    def test_classic_endpoint_survives_both_directions_without_refresh(self):
        for beta in (True, False):
            with self.subTest(beta=beta), patch.object(sys, '_androp_vendor_beta', beta):
                self.search()
                self.deliver(mobile(mode=0, serviceData='port:2468,'))
                original, = self.share.peers.values()
                started = self.clock.monotonic.return_value
                self.clock.monotonic.return_value += 3
                self.deliver(announce(serviceData='port:33651,'))
                self.deliver(direct(serviceData='port:33651,'))
                self.assertEqual(self.share._incoming_candidates(HOST), [original])
                self.assertEqual((original['port'], original['last']), (2468, started))
                self.clock.monotonic.return_value = started + runtime.PEER_LIFETIME
                self.assert_no_tcp()


class PickerCommands(unittest.IsolatedAsyncioTestCase):
    async def test_send_uses_the_independent_advertisement_after_a_picker_reopens(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.enterContext(patch('engine.Keys'))
        self.enterContext(patch('engine.BookmarkAccess'))
        self.enterContext(patch('engine.emit'))
        now = self.enterContext(patch.object(runtime, 'time')).monotonic
        launch = self.enterContext(patch.object(runtime.subprocess, 'Popen', side_effect=ConnectionRefusedError))
        engine = Engine()
        engine.read_state = Mock()
        engine.destination = self.enterContext(tempfile.TemporaryDirectory())
        selected = Path(engine.destination) / 'fixture.txt'
        selected.write_bytes(b'fixture')
        share = engine.huawei
        share.enabled, share.local = True, LOCAL
        share.listener, share.identity, share.port = object(), 'fixture', 12345
        service = 'port:2468,'
        for start in (10, 22):
            with self.subTest(start=start):
                engine.discovering, engine.picker_token = True, object()
                now.return_value = start
                share.announce()
                share.datagram(record(direct(serviceData=service)))
                self.assertEqual(share.visible_peers(), [])
                now.return_value += .1
                share.datagram(record(with_mid(mobile(mode=10, serviceData=service), start)))
                share.datagram(record(direct(serviceData='port:33651,')))
                row, = share.visible_peers()
                launch.reset_mock()
                await engine.send(row['id'], [selected], row['name'], preserve_originals=True)
                launch.assert_called_once()
                args = launch.call_args.args[0]
                self.assertEqual(args[args.index('--peer-ip') + 1], HOST)
                self.assertEqual(args[args.index('--port') + 1], '2468')
                self.assertIn('--protocol-v2-identity', args)
                engine.discovering, engine.picker_token = False, None
                share.sync_nearby_visibility()
                self.assertFalse(share.onehop_visible())

    async def test_late_hbn_copy_during_tcp_grace_preserves_only_the_new_opening(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        events = self.enterContext(patch('engine.emit'))
        engine = Engine()
        engine.destination = self.enterContext(tempfile.TemporaryDirectory())
        share = engine.huawei
        share.local, share.enabled, share.port = LOCAL, True, 12345
        share.listener, share.identity, share.emit = Mock(), 'fixture', Mock()
        share.receiver = Mock()
        # A closed synthetic stream stops at the first read, before authentication.
        read = share.receiver.transfer.auth.read_frame
        read.side_effect = EOFError
        stream = Mock()
        stream.peer_address.return_value = HOST
        old = announce(deviceId='A')
        share.datagram(record(old))
        task = asyncio.create_task(share.receive(stream, runtime.Processes()))
        await asyncio.sleep(0)
        self.assertFalse(share._awaiting_discovery.event.is_set())
        share.datagram(record(mobile(deviceId='B', serviceData='')))
        self.assertTrue(share._awaiting_discovery.event.is_set())
        share.datagram(record(old))
        await task
        read.assert_called_once_with(stream, 4)
        share.receiver.inspect_offer.assert_not_called()
        self.assertFalse(share._incoming_candidates(HOST) or share.active or share.senders)
        self.assertFalse(engine.session or engine.decisions or engine.trusted_ids)
        self.assertFalse(any(c.args == ('transfer',) for c in events.call_args_list))
        self.assertEqual(list(Path(engine.destination).iterdir()), [])

    async def test_sleep_and_close_clear_signals_and_do_not_restore_old_routes(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        events = self.enterContext(patch('engine.emit'))
        engine = Engine()
        share = engine.huawei
        share.local, share.enabled, share.port = LOCAL, True, 12345
        share.listener, share.identity, share.emit = Mock(), 'A' * 64, Mock()
        await engine.command({'command': 'scan', 'value': True})
        for mid, (command, stop) in enumerate((('observer_sleep', True), ('scan', False))):
            with self.subTest(command=command):
                share.nearby_hints(['sender', 'receiver'])
                share.datagram(record(with_mid(direct(), mid)))
                self.assertIn('huawei_onehop', events.call_args.kwargs['lan_signals'])
                self.assertTrue(events.call_args.kwargs['huawei_sender_visible'])
                self.assertIn('Huawei', events.call_args.kwargs['brand_hints'])
                self.assertEqual(events.call_args.kwargs['peers'], [])
                if command == 'observer_sleep':
                    share.datagram(record(announce()))
                await engine.command({'command': command, 'value': stop})
                share.emit.reset_mock()
                share.nearby_hints(['sender', 'receiver'])
                await engine.command({'command': command, 'value': not stop})
                share.datagram(record(with_mid(direct(), mid)))
                share.datagram(record(START.post(ID, LOCAL.address)))
                engine.publish_peers()
                fields = events.call_args.kwargs
                self.assertFalse(fields.get('lan_signals') or fields.get('huawei_sender_visible'))
                self.assertFalse(fields['brand_hints'] or fields['peers'])
                self.assertFalse(any(c.args == ('huawei_datagram',) for c in share.emit.call_args_list))
