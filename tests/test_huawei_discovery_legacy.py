# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic OpenHarmony 4.0 discovery frames. No phone or network needed."""
import base64
import json
import unittest
from unittest.mock import Mock, patch

from test_huawei_runtime import Engine, HOST, LOCAL, huawei_runtime as runtime, packet


IDENTITY = 'A' * 64
GROUP = str(LOCAL.network.broadcast_address)


def mobile(*, omitted=(), **changes):
    # Independent of both anDrop encoders. OpenHarmony-4.0-Release nstackx:
    # json_payload.c, coap_discover.c and disc_nstackx_adapter.c.
    fields = {
        'deviceId': json.dumps({'UDID': IDENTITY}, separators=(',', ':')),
        'devicename': '試験端末', 'type': 14, 'hicomversion': '', 'mode': 1,
        'deviceHash': '', 'serviceData': 'port:33651,', 'extendServiceData': '',
        'wlanIp': HOST, 'capabilityBitmap': [256], 'bType': 0, 'bData': '',
    }
    fields.update(changes)
    if fields['mode'] == 1:
        fields.setdefault('coapUri', f'coap://{HOST}/device_discover')
        # NON POST, Uri-Host (14 octets, extended length), Uri-Path.
        prefix = b'\x50\x02\xff\x12\x3d\x01' + GROUP.encode()
    else:
        # CON POST, Uri-Host (12 octets), Uri-Path.
        prefix = b'\x40\x02\xff\x12\x3c' + LOCAL.address.encode()
    for name in omitted:
        del fields[name]
    payload = json.dumps(fields, ensure_ascii=False, separators=(',', ':')).encode()
    return prefix + b'\x8d\x02device_discover\xff' + payload + b'\0'


class HuaweiLegacyDiscoveryTests(unittest.TestCase):
    def test_only_mobile_share_records_can_use_zero_or_omitted_business_type(self):
        for omitted in ((), ('bType',)):
            for mode in (0, 1, 10):
                for kind, label in ((14, 'phone'), (17, 'tablet')):
                    with self.subTest(omitted=omitted, mode=mode, kind=kind):
                        data = mobile(omitted=omitted, mode=mode, type=kind, capabilityBitmap=[448])
                        peer, confirmable, mid = runtime.decode_advertisement(data, HOST, LOCAL)
                        self.assertIs(peer['legacy'], True)
                        self.assertEqual((peer['kind'], peer['brand'], peer['name']), (label, 'Huawei', '試験端末'))
                        self.assertEqual((peer['host'], peer['port']), (HOST, 33651))
                        self.assertEqual((confirmable, mid), (mode != 1, b'\xff\x12'))

    def test_legacy_has_no_idle_phone_or_other_business_exception(self):
        for business in (1, 2, 3, 4, 6, None, False, True, 0.0, 5.0, '0', '5'):
            with self.subTest(business=business), self.assertRaises(ValueError):
                runtime.decode_advertisement(mobile(bType=business), HOST, LOCAL)
        for omitted in ((), ('bType',)):
            for field, values in (
                ('type', (12, 156, 14.0, True, '14')),
                ('mode', (2, 3, 11, False, 1.0, '1')),
                ('capabilityBitmap', ([], [192], [0, 256], [True], [256.0], [256, -1], [2**32], 256)),
                ('serviceData', ('', 'port:0,', 'port:65536,', 'port:12,port:34,', 'port:１２３,', 'xport:123,')),
                ('wlanIp', ('192.168.30.99', LOCAL.address)),
                ('coapUri', (f'coap://{LOCAL.address}/device_discover', f'coap://{HOST}:9999/device_discover',
                             f'coap://{HOST}/other_discovery', None)),
                ('devicename', ('', 'x\ny')),
                ('deviceId', ('', 'x' * 513, None)),
            ):
                for value in values:
                    with self.subTest(omitted=omitted, field=field, value=value), self.assertRaises(ValueError):
                        runtime.decode_advertisement(mobile(omitted=omitted, **{field: value}), HOST, LOCAL)

    def test_rejects_foreign_host_wrong_resource_duplicates_and_trailing_data(self):
        raw = mobile()
        for data, source in (
            (mobile(wlanIp='10.0.0.1'), '10.0.0.1'), (mobile(wlanIp=LOCAL.address), LOCAL.address),
            (raw.replace(GROUP.encode(), b'192.168.40.255'), HOST),
            (raw.replace(b'device_discover', b'other_discovery', 1), HOST),
            (raw[:-2] + b',"bType":0}\0', HOST), (raw + b'\0', HOST), (raw + b'{}', HOST),
        ):
            with self.subTest(data=data[:25], source=source), self.assertRaises(ValueError):
                runtime.decode_advertisement(data, source, LOCAL)

    def assert_mac_packet(self, raw, destination, discovering, *, broadcast=False):
        # The PC advertisement is deliberately ineligible as a legacy mobile.
        # Check its actual CoAP bytes without using the production decoder.
        self.assertEqual(raw[:2], b'\x50\x02' if discovering or broadcast else b'\x40\x02')
        start = 4
        host_option = b'\x3d\x01' if destination == GROUP else b'\x3c'
        options = host_option + destination.encode() + b'\x8d\x02device_discover\xff'
        self.assertEqual(raw[start:start + len(options)], options)
        self.assertEqual(raw[-1:], b'\0')
        value = json.loads(raw[start + len(options):-1])
        self.assertEqual(value['type'], 12)
        self.assertIs(type(value['bType']), int)
        self.assertEqual(value['bType'], 0)
        self.assertEqual(value['bData'], '')
        self.assertNotIn('seqNo', value)
        self.assertEqual(value['capabilityBitmap'], [256])
        self.assertEqual(value['wlanIp'], LOCAL.address)
        self.assertEqual(value['serviceData'], 'port:12345,')
        self.assertEqual(json.loads(value['deviceId']), {'UDID': IDENTITY})
        self.assertEqual(value['mode'], 1 if discovering else 10)
        if discovering:
            self.assertEqual(value['coapUri'], f'coap://{LOCAL.address}/device_discover')
        else:
            self.assertNotIn('coapUri', value)
        return value

    @patch('huawei_runtime.secrets.token_bytes', new=lambda n: b'\xff' * n)
    def test_mac_broadcast_and_unicast_fit_native_utf8_buffers(self):
        name = 'A' + '実験用の端末' * 12
        for destination, discovering in ((GROUP, True), (HOST, False)):
            with self.subTest(destination=destination):
                raw = runtime.legacy_advertisement(LOCAL.address, 12345, IDENTITY, name, destination, discovering)
                fields = self.assert_mac_packet(raw, destination, discovering)
                self.assertTrue(fields['devicename'] and name.startswith(fields['devicename']))
                self.assertLess(len(fields['devicename'].encode()), 64)
                self.assertLess(len(fields['deviceId'].encode()), 96)

    def test_current_mac_discovery_keeps_its_original_wire_format(self):
        raw = runtime.advertisement(LOCAL.address, 12345, IDENTITY, 'Mac', True)
        self.assertEqual(raw[:2], b'\x42\x02')
        options = b'\xbd\x02device_discover\x11\x32\xff'
        self.assertTrue(raw[6:].startswith(options))
        fields = json.loads(raw[6 + len(options):])
        self.assertEqual(fields['bType'], 5)
        self.assertEqual(fields['coapUri'], f'coap://{LOCAL.address}:5684/device_discover')
        self.assertIn('seqNo', fields)
        self.assertNotIn('bData', fields)

    def test_announce_keeps_mac_visible_while_searching_without_repeating_idle_every_second(self):
        self.prepare_runtime()
        def tick(now, searching):
            self.engine.discovering = searching
            with patch('huawei_runtime.time.monotonic', return_value=now):
                self.runtime.announce()
            frames = [(call.kwargs['host'], base64.b64decode(call.kwargs['data']))
                      for call in self.runtime.emit.call_args_list if call.args[0] == 'huawei_datagram']
            self.runtime.emit.reset_mock()
            self.assertEqual([(host, raw[:2]) for host, raw in frames[:2]],
                             [('broadcast', b'\x42\x02'), ('multicast', b'\x42\x02')])
            for host, _ in frames[2:]:
                self.assertEqual(host, 'broadcast')
            return [raw for _, raw in frames[2:]]

        publication, = tick(0, False)
        self.assert_mac_packet(publication, GROUP, False, broadcast=True)
        self.assertEqual(tick(1, False), [])
        self.engine.scan_diagnostic.assert_not_called()
        query, = tick(2, True)
        self.assert_mac_packet(query, GROUP, True)
        self.engine.scan_diagnostic.assert_called_once_with('huawei_legacy_query')
        publication, query = tick(3, True)
        self.assert_mac_packet(publication, GROUP, False, broadcast=True)
        self.assert_mac_packet(query, GROUP, True)
        self.assertEqual(tick(4, False), [])

    def test_phone_searching_for_idle_mac_gets_one_legacy_reply_without_opening_picker(self):
        self.prepare_runtime()
        self.engine.discovering = False
        host, response = self.inject(mobile())[0]
        self.assertEqual(host, HOST)
        self.assert_mac_packet(response, HOST, False)
        self.engine.publish_peers.assert_not_called()
        self.assertEqual(len(self.runtime.visible_peers()), 1)

    def test_query_only_reply_without_creating_or_extending_an_outbound_endpoint(self):
        for business in (0, 5):
            self.prepare_runtime()
            query = mobile(omitted=('serviceData',), bType=business)
            with patch('huawei_runtime.time.monotonic', return_value=11) as clock:
                host, reply = self.inject(query)[0]
                self.assertEqual(host, HOST)
                if business == 0:
                    self.assert_mac_packet(reply, HOST, False)
                else:
                    self.assertEqual(json.loads(reply[reply.index(b'\xff', 6) + 1:])['mode'], 10)
                self.assertFalse(self.runtime.visible_peers())
                self.assertEqual(self.inject(query), [])
                self.assertIsNone(self.runtime.incoming_queries[HOST]['port'])
                self.engine.publish_peers.assert_not_called()
                self.engine.scan_diagnostic.assert_any_call('huawei_query_only')
                self.inject(mobile(bType=business))
                self.assertEqual(len(self.runtime.visible_peers()), 1)
                clock.return_value = 20
                self.inject(mobile(bType=business, serviceData=''))
                clock.return_value = 21
                self.assertEqual(self.runtime.visible_peers(), [])
                self.assertIn(HOST, self.runtime.incoming_queries)
                clock.return_value = 30
                self.runtime.visible_peers()
                self.assertFalse(self.runtime.incoming_queries)

    def test_portless_does_not_relax_validation_or_reply_on_a_consumed_socket(self):
        self.prepare_runtime()
        for fields in ({'type':12}, {'mode':10}, {'mode':0}, {'capabilityBitmap':[192]},
                       {'bType':5, 'capabilityBitmap':[192]}, {'devicename':'\ud800'},
                       {'coapUri':f'coap://{LOCAL.address}/device_discover'},
                       {'omitted':('coapUri',)}, {'serviceData':'port:0,'}, {'serviceData':'port:x,'}):
            packet = mobile(**{'serviceData':'', **fields}) if 'devicename' not in fields else (
                mobile(serviceData='').replace('試験端末'.encode(), b'\\ud800'))
            self.assertEqual(self.inject(packet), [])
            self.assertFalse(self.runtime.incoming_queries)
        self.runtime.active = object()
        self.assertEqual(self.inject(mobile(serviceData='')), [])
        self.assertEqual(self.inject(mobile(mode=10)), [(HOST, b'\x60\x00\xff\x12')])
        self.runtime.active = None
        self.runtime.listener = None
        self.assertEqual(self.inject(mobile(serviceData='')), [])
        self.assertEqual(self.inject(mobile(mode=10)), [(HOST, b'\x60\x00\xff\x12')])
        self.runtime.listener = object()
        self.assertEqual(len(self.inject(mobile(serviceData=''))), 1)

    def test_shared_and_broadcast_addresses_cannot_become_response_targets(self):
        for source in (GROUP, str(LOCAL.network.network_address)):
            with self.assertRaises(ValueError):
                runtime.decode_advertisement(mobile(wlanIp=source), source, LOCAL)

    def prepare_runtime(self):
        self.engine = Engine()
        self.engine.discovering = True
        self.engine.publish_peers = Mock()
        self.engine.scan_diagnostic = Mock()
        self.runtime = self.engine.huawei
        self.runtime.local = LOCAL
        self.runtime.enabled = True
        self.runtime.port = 12345
        self.runtime.listener = object()
        self.runtime.identity = IDENTITY
        self.runtime.emit = Mock()

    def inject(self, raw, port=5684):
        self.runtime.datagram({'local': LOCAL.address, 'host': HOST, 'port': port,
                               'data': base64.b64encode(raw).decode()})
        calls = self.runtime.emit.call_args_list
        self.runtime.emit.reset_mock()
        return [(c.kwargs['host'], base64.b64decode(c.kwargs['data']))
                for c in calls if c.args[0] == 'huawei_datagram']

    def test_legacy_discovery_publishes_and_replies_only_to_kernel_source(self):
        self.prepare_runtime()
        self.assertEqual(self.inject(mobile(), port=5685), [])
        self.assertEqual(self.inject(mobile(capabilityBitmap=[192])), [])
        self.assertEqual(self.inject(mobile(coapUri='coap://192.168.30.5/device_discover')), [])
        self.assertEqual(self.runtime.visible_peers(), [])
        self.engine.publish_peers.assert_not_called()
        replies = self.inject(mobile())
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0][0], HOST)
        self.assert_mac_packet(replies[0][1], HOST, False)
        self.engine.publish_peers.assert_called()
        visible, = self.runtime.visible_peers()
        self.assertEqual(visible['name'], '試験端末')
        self.assertTrue(self.runtime.peers[visible['id']]['legacy'])
        # A second confirmable frame still gets an ACK during reply throttling.
        self.assertEqual(self.inject(mobile(mode=0)), [(HOST, b'\x60\x00\xff\x12')])
        self.assertEqual(self.engine.trusted_ids, set())

    def test_current_endpoint_wins_over_old_packets_for_same_identity(self):
        self.prepare_runtime()
        self.inject(mobile())
        first, = self.runtime.peers
        current = packet(deviceId=json.dumps({'UDID': IDENTITY}, separators=(',', ':')),
                         devicename='Current', serviceData='port:4455,', capabilityBitmap=[192])
        replies = self.inject(current)
        # A legacy response immediately before this one must not suppress the
        # current-format response to a peer that supports both routes.
        reply, = [data for host, data in replies if host == HOST and len(data) > 4]
        self.assertEqual(json.loads(reply[reply.index(b'\xff', 6) + 1:])['bType'], 5)
        last = self.runtime.peers[first]['last']
        with patch('huawei_runtime.time.monotonic', return_value=last + 1):
            self.inject(mobile())
        self.assertEqual(list(self.runtime.peers), [first])
        peer = self.runtime.peers[first]
        self.assertNotIn('legacy', peer)
        self.assertEqual((peer['name'], peer['port'], peer['last']), ('Current', 4455, last))
        self.assertEqual(self.engine.trusted_ids, set())
