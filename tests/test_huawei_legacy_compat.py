# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic LAN discovery at the UDP adapter boundary, without sockets or a phone."""
import asyncio
import base64
import hashlib
import ipaddress
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import huawei_runtime as runtime

LOCAL = SimpleNamespace(address='192.168.30.2', interface='en0', network=ipaddress.ip_network('192.168.30.0/24'))
HOST = '192.168.30.3'
GROUP = str(LOCAL.network.broadcast_address)
URI = f'coap://{HOST}/device_discover'
SUMMARY = 'summary:' + 'AB' * 20 + ',nbVer:9'
OMIT = object()


def mobile(*, confirmable=False, uri_host=OMIT, **changes):
    # Independent of the production encoder. A legacy search uses NON POST
    # with Uri-Host + Uri-Path, a portless return URI and a trailing C NUL.
    fields = dict(deviceId=json.dumps({'UDID': 'A' * 64}), devicename='試験端末', type=14,
                  hicomversion='', deviceHash='', mode=1, serviceData='port:33651,',
                  extendServiceData='', wlanIp=HOST, capabilityBitmap=[256], bType=0, bData='')
    fields.update(changes)
    if fields['mode'] == 1:
        fields.setdefault('coapUri', URI)
    fields = {key: value for key, value in fields.items() if value is not OMIT}
    if uri_host is OMIT:
        uri_host = GROUP if fields.get('mode') == 1 else LOCAL.address
    if uri_host is None:
        options = b'\xbd'
    else:
        target = uri_host.encode('ascii')
        prefix = bytes([0x30 + len(target)]) if len(target) < 13 else bytes([0x3d, len(target) - 13])
        options = prefix + target + b'\x8d'
    header = b'\x40\x02\xff\x12' if confirmable else b'\x50\x02\xff\x12'
    return header + options + b'\x02device_discover\xff' + json.dumps(fields).encode() + b'\0'


class LegacyDiscovery(unittest.TestCase):
    def setUp(self):
        self.clock = self.enterContext(patch.object(runtime, 'time'))
        self.clock.monotonic.return_value = 100
        self.engine = SimpleNamespace(name='Mac', trusted_ids=set(), discovering=True,
                                      trusted_only=False, huawei_enabled=True, busy=False,
                                      scan_enabled=True, publish_peers=Mock())
        self.share = runtime.HuaweiRuntime(self.engine, Mock())
        self.engine.scan_diagnostic = lambda code: self.share.emit('diagnostic', detail=code, phase='discovery')
        self.share.local, self.share.enabled = LOCAL, True
        self.share.identity, self.share.port, self.share.listener = 'B' * 64, 12345, object()

    def inject(self, raw, host=HOST, port=5684, local=LOCAL.address, destination=OMIT):
        self.share.emit.reset_mock()
        datagram = dict(host=host, port=port, local=local, data=base64.b64encode(raw).decode())
        if destination is not OMIT:
            datagram['destination'] = destination
        self.share.datagram(datagram)
        self.assertFalse(self.engine.trusted_ids)
        self.diagnostics = [c.kwargs for c in self.share.emit.call_args_list if c.args == ('diagnostic',)]
        return self.datagrams()

    def datagrams(self):
        return [(c.kwargs['host'], base64.b64decode(c.kwargs['data']))
                for c in self.share.emit.call_args_list if c.args == ('huawei_datagram',)]

    def legacy_body(self, raw, target):
        host = target.encode()
        options = (b'\x3d\x01' if target == GROUP else b'\x3c') + host + b'\x8d\x02device_discover\xff'
        self.assertTrue(raw[4:].startswith(options))
        self.assertEqual(raw[-1:], b'\0')
        return json.loads(raw[4 + len(options):-1])

    def assert_receiver(self, reply, business):
        host, raw = reply
        self.assertEqual(host, HOST)
        if business == 5:
            self.assertEqual(raw[:2], b'\x42\x02')
            body = json.loads(raw[raw.index(b'\xff', 6) + 1:])
        else:
            body = self.legacy_body(raw, HOST)
        self.assertEqual((body['bType'], body['mode'], body['wlanIp'], body['serviceData']),
                         (5 if business == 5 else 0, 10, LOCAL.address, f'port:{self.share.port},'))
        self.assertNotIn('coapUri', body)

    def test_mobile_share_service_with_a_real_port(self):
        for business in (0, OMIT, 5):
            for mode in (0, 1, 10):
                for kind, label in ((14, 'phone'), (17, 'tablet')):
                    with self.subTest(business=business, mode=mode, kind=kind):
                        raw = mobile(bType=business, mode=mode, type=kind, confirmable=mode != 1)
                        peer, confirmable, mid = runtime.decode_advertisement(raw, HOST, LOCAL)
                        self.assertEqual((peer['host'], peer['port'], peer['kind']), (HOST, 33651, label))
                        self.assertEqual((confirmable, mid), (mode != 1, b'\xff\x12'))
        idle = mobile(bType=5, capabilityBitmap=[192])
        self.assertEqual(runtime.decode_advertisement(idle, HOST, LOCAL)[0]['port'], 33651)

    def test_legacy_requires_mobile_type_and_share_capability(self):
        for business in (0, OMIT):
            for changes in (dict(type=12), dict(type=156), dict(type='14'), dict(type=True),
                            dict(capabilityBitmap=[192]), dict(capabilityBitmap=[0, 256]),
                            dict(capabilityBitmap=[256.0]), dict(mode=2), dict(mode=True),
                            dict(coapUri=f'coap://{LOCAL.address}/device_discover')):
                with self.subTest(business=business, changes=changes), self.assertRaises(ValueError):
                    runtime.decode_advertisement(mobile(bType=business, **changes), HOST, LOCAL)
        for business in (1, 2, 3, 4, 6, None, True, False, 0.0, 5.0, '5', '0'):
            with self.subTest(business=business), self.assertRaises(ValueError):
                runtime.decode_advertisement(mobile(bType=business), HOST, LOCAL)

    def test_portless_search_replies_once_but_never_becomes_a_destination(self):
        for business in (0, OMIT, 5):
            for service in ('', OMIT):
                with self.subTest(business=business, service=service):
                    self.clock.monotonic.return_value += 30
                    raw = mobile(bType=business, serviceData=service)
                    with self.assertRaises(ValueError):
                        runtime.decode_advertisement(raw, HOST, LOCAL)
                    peer, _, _ = runtime.decode_advertisement(raw, HOST, LOCAL, include_queries=True)
                    self.assertIsNone(peer['port'])
                    reply, = self.inject(raw)
                    self.assert_receiver(reply, business)
                    self.assertIn('huawei_query_only', [e.get('detail') for e in self.diagnostics])
                    self.assertEqual(self.inject(raw), [])
                    self.assertIsNone(self.share.incoming_queries[HOST]['port'])
                    self.assertEqual(self.share.visible_peers(), [])
                    self.engine.publish_peers.assert_not_called()
        self.clock.monotonic.return_value += 30
        self.share.visible_peers()
        self.assertFalse(self.share.incoming_queries)

    def test_query_does_not_refresh_an_old_tcp_port(self):
        raw = mobile(mode=10, confirmable=True)
        self.inject(raw)
        self.assertEqual(len(self.share.visible_peers()), 1)
        self.assertEqual(self.inject(raw), [(HOST, b'\x60\x00\xff\x12')])
        self.clock.monotonic.return_value += 9
        self.inject(mobile(serviceData=''))
        self.clock.monotonic.return_value += 2
        self.assertEqual(self.share.visible_peers(), [])
        self.assertIsNone(self.share.incoming_queries[HOST]['port'])

    def test_source_match_is_one_shot_and_a_retransmission_cannot_reopen_or_extend_it(self):
        for business in (0, OMIT, 5):
            with self.subTest(business=business):
                self.clock.monotonic.return_value += 30
                raw = mobile(bType=business, serviceData='', coapUri=f'coap://{HOST}:5684/device_discover',
                             trusted=True, device_identifier='huawei-key:' + 'a' * 64)
                self.inject(raw)
                self.assertEqual(self.share._incoming_candidates('192.168.30.4'), [])
                candidate, = self.share._incoming_candidates(HOST)
                self.assertEqual((candidate['host'], candidate['port']), (HOST, None))
                self.assertTrue({'trusted', 'device_identifier'}.isdisjoint(candidate))
                self.assertEqual(self.share._incoming_candidates(HOST), [])
                self.clock.monotonic.return_value += 3
                self.inject(raw)
                self.assertEqual(self.share._incoming_candidates(HOST), [])
                # A distinct CoAP message can start another 10-second window.
                fresh = raw[:2] + b'\x10\x20' + raw[4:]
                self.inject(fresh)
                self.assertIn(HOST, self.share.incoming_queries)
                self.clock.monotonic.return_value += 9
                self.inject(fresh)
                self.clock.monotonic.return_value += 1
                self.assertEqual(self.share._incoming_candidates(HOST), [])
                self.assertEqual(self.share.visible_peers(), [])
                self.assertFalse(self.engine.trusted_ids)

    def test_pending_search_is_discarded_if_visibility_changes_after_accept(self):
        for index, change in enumerate((dict(scan_enabled=False), dict(_observer_sleep=True),
                                        dict(huawei_enabled=False), dict(busy=True))):
            with self.subTest(change=change):
                self.inject(mobile(serviceData='', seqNo=index))
                self.assertIn(HOST, self.share.incoming_queries)
                with patch.dict(vars(self.engine), change), patch.object(self.share, 'listener', None):
                    self.assertEqual(self.share._incoming_candidates(HOST), [])
                self.assertEqual(self.share._incoming_candidates(HOST), [])
        self.inject(mobile(serviceData='', seqNo=5))
        with patch.object(self.share, 'listener', None):
            self.assertEqual(len(self.share._incoming_candidates(HOST)), 1)

    def test_reopening_the_listener_clears_queries_and_rotates_the_summary(self):
        raw = mobile(serviceData='')
        (_, first), = self.inject(raw)
        self.assertIn(HOST, self.share.incoming_queries)
        self.share.private = Mock()  # never touch a local identity or a socket
        with patch.object(runtime, 'protocol') as protocol, patch.object(runtime, 'TCPListener') as listener:
            protocol.return_value.auth.protocol_v2_identity.return_value = self.share.identity
            listener.return_value.port = 23456
            asyncio.run(self.share.open_listener())
            listener.assert_called_once_with(LOCAL.address)
        self.assertEqual(self.share._incoming_candidates(HOST), [])
        self.inject(raw)
        self.assertEqual(self.share._incoming_candidates(HOST), [])
        self.clock.monotonic.return_value += 3
        reply, = self.inject(raw[:2] + b'\x10\x20' + raw[4:])
        self.assert_receiver(reply, 0)
        self.assertEqual(self.share.port, 23456)
        self.assertNotEqual(self.legacy_body(first, HOST)['extendServiceData'],
                            self.legacy_body(reply[1], HOST)['extendServiceData'])
        self.assertEqual(len(self.share._incoming_candidates(HOST)), 1)

    def test_announcement_preserves_current_format_and_limits_legacy_broadcasts(self):
        def announce():
            self.share.emit.reset_mock()
            self.share.announce()
            packets = self.datagrams()
            self.assertEqual([(host, raw[:2]) for host, raw in packets[:2]],
                             [('broadcast', b'\x42\x02'), ('multicast', b'\x42\x02')])
            for host, raw in packets[2:]:
                self.assertEqual((host, raw[:2]), ('broadcast', b'\x50\x02'))
            return [self.legacy_body(raw, GROUP) for _, raw in packets[2:]]

        self.share._legacy_sequence = 65535
        publication, query = announce()
        for body in (publication, query):
            self.assertEqual((body['bType'], body['type'], body['wlanIp'], body['serviceData']),
                             (0, 12, LOCAL.address, 'port:12345,'))
            self.assertRegex(body['extendServiceData'], r'^summary:[A-F0-9]{40},.*nbVer:9')
        self.assertEqual(publication['extendServiceData'], query['extendServiceData'])
        self.assertEqual(publication['mode'], 10)
        self.assertTrue({'coapUri', 'seqNo'}.isdisjoint(publication))
        self.assertEqual((query['mode'], query['coapUri'], query['seqNo']),
                         (1, f'coap://{LOCAL.address}/device_discover', 0))
        self.clock.monotonic.return_value += 1
        next_query, = announce()
        self.assertEqual((next_query['mode'], next_query['seqNo']), (1, 1))
        self.engine.discovering = False
        self.assertEqual(announce(), [])
        self.clock.monotonic.return_value += 2
        self.assertEqual(announce(), [publication])

    def test_legacy_record_cannot_replace_or_refresh_a_current_endpoint(self):
        self.inject(mobile(bType=5))
        self.clock.monotonic.return_value += 9
        self.inject(mobile(serviceData='port:33444,'))
        candidate, = self.share._incoming_candidates(HOST)
        self.assertEqual(candidate['port'], 33651)
        self.clock.monotonic.return_value += 1
        self.assertEqual(self.share.visible_peers(), [])
        self.inject(mobile(serviceData='port:33444,'))
        candidate, = self.share._incoming_candidates(HOST)
        self.assertEqual(candidate['port'], 33444)

    def test_mixed_formats_preserve_the_current_picker_id_port_and_expiry(self):
        def current(identity, port):
            return mobile(mode=10, bType=5, deviceId=identity, devicename='Current',
                          capabilityBitmap=[192], serviceData=f'port:{port},', confirmable=True)

        def check_current(expected_id, port):
            rows = self.share.visible_peers()
            self.assertEqual(len(rows), 1, rows)
            row = rows[0]
            self.assertEqual((row['id'], row['name'], row['brand'], row['kind']),
                             (expected_id, 'Current', 'Huawei', 'phone'))
            candidate, = self.share._incoming_candidates(HOST)
            self.assertEqual((candidate['id'], candidate['port'], candidate['name']),
                             (expected_id, port, 'Current'))

        udid = {'UDID': 'A' * 64}
        spaced = json.dumps(udid)
        compact = json.dumps(udid, separators=(',', ':'))
        for current_id, legacy_id in ((spaced, compact), (compact, spaced)):
            # Aliases and hidden rows in 14153 are keyed by the original bytes.
            expected_id = 'huawei:' + hashlib.sha256((HOST + '\0' + current_id).encode()).hexdigest()
            legacy = mobile(mode=10, deviceId=legacy_id, devicename='Legacy', serviceData='port:33444,')

            for legacy_first in (True, False):
                with self.subTest(compact_current=current_id == compact, legacy_first=legacy_first):
                    self.clock.monotonic.return_value += 30
                    if legacy_first:
                        self.inject(legacy)
                    self.inject(current(current_id, 33651))
                    self.inject(legacy)
                    check_current(expected_id, 33651)
                    self.clock.monotonic.return_value += 3
                    self.inject(current(current_id, 33652))
                    check_current(expected_id, 33652)
                    for seconds in (1, 8):
                        self.clock.monotonic.return_value += seconds
                        self.inject(legacy)
                        check_current(expected_id, 33652)
                    self.clock.monotonic.return_value += 1
                    self.assertEqual(self.share.visible_peers(), [])
                    self.inject(legacy)
                    row, = self.share.visible_peers()
                    candidate, = self.share._incoming_candidates(HOST)
                    self.assertEqual((row['name'], candidate['port']), ('Legacy', 33444))

    def test_reformatted_current_id_keeps_selection_on_port_change_and_ages_out(self):
        fields = dict(mode=10, bType=5, serviceData='port:33651,')
        self.inject(mobile(**fields))
        row, = self.share.visible_peers()
        compact = json.dumps({'UDID': 'A' * 64}, separators=(',', ':'))
        self.clock.monotonic.return_value += 1
        self.inject(mobile(mode=10, bType=5, deviceId=compact, serviceData='port:33652,'))
        self.assertEqual(self.share.visible_peers(), [row])
        self.assertEqual(self.share.peers[row['id']]['port'], 33652)
        # No intervening picker refresh to remove the obsolete current entry.
        self.clock.monotonic.return_value += 10
        self.inject(mobile(mode=10, deviceId=compact, serviceData='port:33444,'))
        fallback, = self.share.peers.values()
        self.assertEqual(fallback['port'], 33444)
        self.assertTrue(fallback['legacy'])
        self.assertNotIn(row['id'], self.share.peers)

    def test_mixed_formats_keep_other_hosts_distinct_identities_and_opaque_ids_separate(self):
        spaced = json.dumps({'UDID': 'A' * 64})
        compact = json.dumps({'UDID': 'A' * 64}, separators=(',', ':'))
        # Ambiguous nested objects and partial JSON are opaque. Never infer
        # equivalence from a duplicate key, a substring, or the display name.
        for host, current_id, legacy_id in (
                ('192.168.30.4', spaced, compact),
                (HOST, spaced, json.dumps({'UDID': 'B' * 64})),
                (HOST, spaced, '{"UDID":"other",' + compact[1:]),
                (HOST, spaced, compact[:-1] + ',"scope":1}'),
                (HOST, spaced, compact[:-1]),
                (HOST, '{"UDID": 1}', '{"UDID":1}'),
                (HOST, '{"UDID": ""}', '{"UDID":""}')):
            with self.subTest(host=host, current=current_id, legacy=legacy_id):
                self.clock.monotonic.return_value += 30
                self.inject(mobile(mode=10, bType=5, deviceId=current_id))
                self.inject(mobile(mode=10, wlanIp=host, deviceId=legacy_id, serviceData='port:33444,'), host=host)
                self.assertEqual(len(self.share.visible_peers()), 2)
                self.assertCountEqual([(candidate['host'], candidate['port']) for address in {HOST, host}
                                       for candidate in self.share._incoming_candidates(address)],
                                      [(HOST, 33651), (host, 33444)])

    def test_invalid_records_do_not_publish_or_receive_a_reply(self):
        for business in (0, OMIT, 5):
            for changes in (dict(type=12), dict(mode=10), dict(mode=0), dict(capabilityBitmap=[192]),
                            dict(coapUri=OMIT), dict(coapUri=f'coap://{HOST}:5683/device_discover'),
                            dict(coapUri=f'coap://{LOCAL.address}/device_discover'),
                            dict(coapUri=URI + '?redirect=1'), dict(wlanIp=LOCAL.address)):
                with self.subTest(business=business, changes=changes):
                    self.assertEqual(self.inject(mobile(bType=business, serviceData='', **changes)), [])
            for service in ('port:0,', 'port:65536,', 'port:1,port:1,', 'port:１２,', 'xport:7,', None):
                with self.subTest(business=business, service=service):
                    self.assertEqual(self.inject(mobile(bType=business, serviceData=service)), [])
        self.assertFalse(self.share.incoming_queries)
        self.assertEqual(self.share.visible_peers(), [])

    def test_sender_binding_and_malformed_packets(self):
        raw = mobile()
        for sender in ('10.0.0.1', GROUP, str(LOCAL.network.network_address), LOCAL.address):
            spoof = mobile(wlanIp=sender, coapUri=f'coap://{sender}/device_discover')
            self.clock.monotonic.return_value += 3
            self.assertEqual(self.inject(spoof, host=sender), [])
            self.assertIn('discovery_source', [e.get('phase') for e in self.diagnostics
                                               if e.get('detail') == 'huawei_discovery_reason'])
        self.assertEqual(self.inject(raw, host='192.168.30.4'), [])
        self.assertEqual(self.inject(raw, port=5685), [])
        self.assertEqual(self.inject(raw, local='192.168.30.4'), [])
        for bad in (raw.replace(GROUP.encode(), b'192.168.40.255'),
                    raw.replace(b'device_discover', b'other_discovery', 1),
                    raw[:-2] + b',"bType":0}\0', raw + b'\0', raw + b'{}'):
            self.assertEqual(self.inject(bad), [])
        self.assertEqual(self.share.visible_peers(), [])
        self.assertFalse(self.share.incoming_queries)

    def test_hbn_summary_is_observation_only_even_when_it_carries_a_shared_port(self):
        for mode in (0, 1):
            for service in ('', 'port:33651,'):
                with self.subTest(mode=mode, service=service):
                    self.clock.monotonic.return_value += 30
                    raw = mobile(mode=mode, serviceData=service, extendServiceData=SUMMARY)
                    replies = self.inject(raw)
                    self.assertIn('huawei_hbn_observed', [e.get('detail') for e in self.diagnostics])
                    for reply in replies:
                        self.assert_receiver(reply, 0)
                    self.assertEqual(self.inject(raw), [])
                    self.assertEqual(self.share.visible_peers(), [])
                    self.assertFalse(self.share.incoming_queries)
                    self.engine.publish_peers.assert_not_called()

    def test_hbn_without_uri_host_requires_the_actual_udp_destination(self):
        for service in ('', 'role:other,port:33651,'):
            raw = mobile(uri_host=None, extendServiceData=SUMMARY, serviceData=service)
            for destination in (OMIT, None, HOST, '192.168.30.4', '192.168.31.255', '224.0.0.2',
                                '::1', '192.168.030.2', 123, [LOCAL.address]):
                with self.subTest(destination=destination, service=service):
                    self.clock.monotonic.return_value += 30
                    self.assertEqual(self.inject(raw, destination=destination), [])
                    self.assertNotIn('huawei_hbn_observed', [e.get('detail') for e in self.diagnostics])
            for destination in (LOCAL.address, GROUP, '224.0.0.1'):
                with self.subTest(destination=destination, service=service):
                    self.clock.monotonic.return_value += 30
                    reply, = self.inject(raw, destination=destination)
                    self.assertIn('huawei_hbn_observed', [e.get('detail') for e in self.diagnostics])
                    self.assert_receiver(reply, 0)
                    self.assertEqual(reply[1][:2], b'\x50\x02')
                    self.assertEqual(self.inject(raw, destination=destination), [])
        self.assertEqual(self.share.visible_peers(), [])
        self.assertFalse(self.share.incoming_queries)
        self.engine.publish_peers.assert_not_called()

    def test_hbn_query_never_replies_while_visibility_or_receive_is_restricted(self):
        raw = mobile(extendServiceData=SUMMARY)
        for settings in (dict(trusted_only=True), dict(scan_enabled=False), dict(_observer_sleep=True),
                         dict(busy=True), dict(huawei_enabled=False)):
            with self.subTest(settings=settings), patch.dict(vars(self.engine), settings):
                self.clock.monotonic.return_value += 30
                self.assertEqual(self.inject(raw), [])
                self.assertEqual(self.share._incoming_candidates(HOST), [])
        with patch.object(self.share, 'listener', None):
            self.assertEqual(self.inject(raw), [])
        self.assertEqual(self.share.visible_peers(), [])

    def test_hbn_native_destination_never_repairs_an_invalid_explicit_query(self):
        for changes in (dict(uri_host=HOST), dict(uri_host='192.168.30.4'),
                        dict(coapUri=f'coap://{LOCAL.address}/device_discover'),
                        dict(wlanIp=LOCAL.address), dict(mode=10, coapUri=URI), dict(confirmable=True),
                        dict(serviceData='port:1,port:2,'), dict(seqNo=True),
                        dict(extendServiceData=SUMMARY + ',nbVer:9'),
                        dict(extendServiceData='summary:AB,nbVer:9')):
            with self.subTest(changes=changes):
                self.clock.monotonic.return_value += 30
                raw = mobile(**{'uri_host': None, 'extendServiceData': SUMMARY, **changes})
                self.assertEqual(self.inject(raw, destination=LOCAL.address), [])
                self.assertNotIn('huawei_hbn_observed', [e.get('detail') for e in self.diagnostics])
        self.assertEqual(self.share.visible_peers(), [])
        self.assertFalse(self.share.incoming_queries)
        self.engine.publish_peers.assert_not_called()

    def test_summary_with_sequence_or_confirmable_response_can_still_advertise_share(self):
        for fields in (dict(seqNo=0), dict(mode=10, confirmable=True), dict(bType=5)):
            with self.subTest(fields=fields):
                raw = mobile(extendServiceData=SUMMARY, **fields)
                peer, _, _ = runtime.decode_advertisement(raw, HOST, LOCAL)
                self.assertEqual(peer['port'], 33651)

    def test_rejection_diagnostics_do_not_include_untrusted_values(self):
        for fields, reason in ((dict(mode=10, serviceData=OMIT), 'discovery_service_missing'),
                               (dict(mode=10, serviceData=''), 'discovery_service_empty'),
                               (dict(serviceData=None), 'discovery_service_type'),
                               (dict(serviceData='a' * 257), 'discovery_service_length'),
                               (dict(serviceData='port:0,'), 'discovery_port_zero'),
                               (dict(serviceData='port:99999,'), 'discovery_port_range'),
                               (dict(serviceData='port:1,port:2,'), 'discovery_port_multiple'),
                               (dict(serviceData='port:not-a-number,'), 'discovery_port_format'),
                               (dict(serviceData='private:field,'), 'discovery_port_missing'),
                               (dict(wlanIp='192.168.30.4'), 'discovery_ip'),
                               (dict(bType=1), 'discovery_business'),
                               (dict(extendServiceData='summary:AB,nbVer:9'), 'discovery_summary_invalid'),
                               (dict(extendServiceData=SUMMARY, uri_host=None), 'discovery_query_invalid')):
            with self.subTest(reason=reason):
                self.clock.monotonic.return_value += 3
                self.assertEqual(self.inject(mobile(**fields)), [])
                self.assertIn(reason, [e.get('phase') for e in self.diagnostics
                                       if e.get('detail') == 'huawei_discovery_reason'])
                for secret in ('試験端末', HOST, 'private:field', 'A' * 64):
                    self.assertNotIn(secret, repr(self.diagnostics))


class LegacyIncomingApproval(unittest.IsolatedAsyncioTestCase):
    async def test_portless_search_preserves_approval_and_trusted_only_rules(self):
        from engine import Engine
        for restricted in (False, True):
            with self.subTest(trusted_only=restricted), tempfile.TemporaryDirectory() as folder:
                allowed = 'huawei-key:' + 'a' * 64
                events, approvals = [], []
                def record(event, **values):
                    events.append(values)
                    if values.get('state') == 'request':
                        app.decisions[values['id']].set_result(False)

                def offer(process, raw, result, save, **kwargs):
                    # Simulate a completed identity handshake with a different
                    # public key from the one claimed in the UDP search.
                    kwargs['identify'](b'other-test-key')
                    result.update(accepted_file_count=1, accepted_total_bytes=20)
                    approvals.append(kwargs['approve']())
                    result['inspection_offer_rejected'] = True

                with patch('engine.emit', side_effect=record):
                    app = Engine()
                    app.trusted_only, app.trusted_ids, app.destination = restricted, {allowed}, folder
                    share = app.huawei
                    share.local, share.enabled, share.listener = LOCAL, True, object()
                    share.identity, share.port, share.loop = 'B' * 64, 12345, asyncio.get_running_loop()
                    auth = SimpleNamespace(read_frame=lambda *a: b'')
                    share.receiver = SimpleNamespace(transfer=SimpleNamespace(auth=auth), inspect_offer=offer)
                    wire = mobile(serviceData='', trusted=True, device_identifier=allowed)
                    await app.command(dict(command='huawei_datagram', host=HOST, local=LOCAL.address,
                                           port=5684, data=base64.b64encode(wire).decode()))
                    self.assertEqual(share.visible_peers(), [])
                    self.assertIn(HOST, share.incoming_queries)
                    share.listener = None
                    await share.receive(SimpleNamespace(peer_address=lambda: HOST), runtime.Processes())
                    self.assertEqual(approvals, [False])
                    self.assertEqual(sum(e.get('state') == 'request' for e in events), int(not restricted))
                    self.assertEqual(any(e.get('detail') == 'receive_untrusted_sender' for e in events), restricted)
                    self.assertNotIn(HOST, share.incoming_queries)
                    self.assertFalse(any(e.get('state') in ('complete', 'failed') for e in events))
                    self.assertEqual(list(Path(folder).iterdir()), [])


if __name__ == '__main__':
    unittest.main()
