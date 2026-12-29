# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic datagrams only. No network traffic or accounts."""
import base64
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from vivo_discovery import (SuiteIdentity, classify_picker_reply, classify_vivo_ssdp, pc_probe_packet,
                            picker_observation, picker_reply, picker_update, share_query_sender, vivo_search)

SEARCH = (b'M-SEARCH * HTTP/1.1\nHost:239.255.255.250:2200\nMan:"ssdp:discover"\n'
          b'MX:5\nST:vivo_connect\ndeviceId:sample\nopenId:\nService:test\r\n')
CLASSIC = (b'M-SEARCH * HTTP/1.1\r\nHOST:239.255.255.250:2200\r\nMAN:"ssdp:discover"\r\n'
           b'ST:vivo_connect\r\nMX:5\r\n\r\n')
PREFIX = b'RESPONSE * HTTP/1.1\r\nDATE:2026-01-01\r\ncompatGsonStr:'
SHARE = 'com.vivo.share.CONNECT_PC'
SUITE = 'com.vivo.pcsuite.SERVICE'
PC = dict(deviceType='pc', deviceId='sample', deviceName='試験', port=10191,
          serviceRecord='com.vivo.pcsuite.SERVICE--' + SHARE,
          openId='', account='', extra='null')


def response(obj):
    data = obj if isinstance(obj, bytes) else json.dumps(obj, ensure_ascii=False).encode()
    return PREFIX + base64.b64encode(data) + b'\r\n'


class VivoDiscoveryTests(unittest.TestCase):
    def test_selectable_reply_contains_only_an_id_name_and_kind(self):
        for kind, label in (('mobile', 'phone'), ('pad', 'tablet')):
            for service in (SUITE, SUITE + '--' + SHARE, SHARE + '--' + SUITE):
                item = dict(PC, deviceType=kind, deviceId='AbC123', deviceName=' 携帯 ',
                            version=4, port=10179, serviceRecord=service, account='private',
                            ip='192.168.88.100', pcCustomizedData='private')
                wire = response(item)
                observation = picker_observation(wire)
                self.assertEqual(picker_reply(wire), (*observation, SuiteIdentity('AbC123', '携帯', label)))
                self.assertNotIn('AbC123', repr(picker_reply(wire)))

    def test_picker_accepts_each_profile_variation_and_tracks_only_fixed_reasons(self):
        item = dict(PC, deviceType='mobile', deviceId='abc123', version=4, port=10179)
        for key, reason, values in (
                ('deviceId', 'id', ('abcdef0', 'abz123', 'abc12', 'aB1234cD5678', 'id-test_v2', 'x' * 128)),
                ('version', 'version', ('4', 4.0, 5, None, False)),
                ('port', 'port', ('10179', 10179.0, 10191, None, True)),
                ('serviceRecord', 'services', (SUITE + '--ONLY_SCAN_EXPOSEDMSG', SUITE + '--other',
                                               'other-service--' + SUITE + '--' + SHARE))):
            for value in values:
                with self.subTest(key=key, value=value):
                    fields = dict(item, **{key: value})
                    codes = []
                    result = picker_update(response(fields), trace=codes.append)
                    self.assertEqual(result[2], SuiteIdentity(fields['deviceId'], '試験', 'phone'))
                    self.assertEqual(codes, ['compat_' + reason])
        for key in ('version', 'port'):
            wire = response({k: v for k, v in item.items() if k != key})
            self.assertEqual(picker_reply(wire)[2].sender, 'abc123')

    def test_picker_formats_display_names_without_losing_the_identity(self):
        item = dict(PC, deviceType='pad', deviceId='abc123', version=4, port=10179)
        for raw, expected in (('', 'vivo'), (None, 'vivo'), ('  ', 'vivo'), ('\ud800', 'vivo'),
                              ('x\u202ey', 'xy'), ('x\u2028y', 'x y'), ('x\u2029y', 'x y'),
                              ('x\ny', 'x y'), ('x\0y', 'xy'), ('あ' * 43, 'あ' * 42),
                              ('👩\u200d💻', '👩\u200d💻'), ('\ufe0f\u200d', 'vivo')):
            with self.subTest(raw=raw):
                notes = []
                wire = response(json.dumps(dict(item, deviceName=raw)).encode())
                self.assertEqual(picker_update(wire, trace=notes.append)[2], SuiteIdentity('abc123', expected, 'tablet'))
                self.assertEqual(notes, ['compat_name'])
        del item['deviceName']
        self.assertEqual(picker_reply(response(item))[2].name, 'vivo')

    def test_only_top_level_mobile_suite_with_correlatable_sender_can_create_a_target(self):
        item = dict(PC, deviceType='mobile', deviceId='abc123', version=4, port=10179)
        for sender in ('', ' ', None, 12, 'abc123\n', ' abc123', 'abc\x00d', 'x' * 129, 'a\u202eb'):
            notes = []
            result = picker_update(response(dict(item, deviceId=sender)), trace=notes.append)
            self.assertFalse(result and result[2])
            self.assertEqual(notes, ['drop_id'])
        for service in (SHARE, 'x' + SUITE, SUITE + '_V2', SUITE.lower(), SHARE + '--other'):
            result = picker_reply(response(dict(item, serviceRecord=service, nested=item)))
            self.assertFalse(result and result[2])
        duplicate = json.dumps(item).encode()[:-1] + b',"deviceId":"abd123"}'
        self.assertIsNone(picker_reply(response(duplicate)))
        self.assertIsNone(picker_reply(response(dict(item, deviceType='pc'))))
        self.assertIsNone(picker_reply(response(dict(item, nested=item, serviceRecord=SHARE)))[2])

    def test_picker_diagnostics_do_not_derive_codes_from_nested_fields_or_malformed_data(self):
        notes = []
        item = dict(PC, deviceType='mobile', deviceId='abc123', version=4, port=10179)
        wire = response(dict(item, nested=dict(item, deviceId='private', port=1234)))
        self.assertIsNotNone(picker_update(wire, trace=notes.append)[2])
        self.assertFalse(notes)
        picker_update(response(dict(item, serviceRecord='com.private.service')), trace=notes.append)
        picker_update(response(b'bad private json'), trace=notes.append)
        self.assertEqual(notes, ['drop_services', 'drop_packet'])

    def test_scan_only_packet_is_a_pc_without_a_service_or_endpoint(self):
        packet = pc_probe_packet('02aabbccddee')
        self.assertRegex(packet, rb'^RESPONSE \* HTTP/1\.1\r\nDATE:\d{4}-\d\d-\d\d \d\d:\d\d:\d\d'
                                 rb'\r\ncompatGsonStr:[A-Za-z0-9+/=]+\r\n\Z')
        data = base64.b64decode(packet.partition(b'compatGsonStr:')[2][:-2], validate=True)
        self.assertEqual(json.loads(data), dict(deviceType='pc', deviceId='02aabbccddee',
                                                deviceName='anDrop', openId='', account='',
                                                serviceRecord='ONLY_SCAN_EXPOSEDMSG',
                                                port=0, exposed='exposed', version=4))
        self.assertEqual(classify_vivo_ssdp(packet, detailed=True), 'advertisement')
        self.assertIsNone(share_query_sender(packet))
        self.assertIsNone(picker_observation(packet))
        for invalid in ('', 'abc123', '02AABBCCDDEE', '01aabbccddee', '02aabbccddee\n', None):
            with self.assertRaises(ValueError):
                pc_probe_packet(invalid)

    def test_only_explicit_probe_marker_on_a_known_mobile_service_is_reported(self):
        for kind in ('mobile', 'pad'):
            item = dict(PC, deviceType=kind, exposed='probe')
            wire = response(item)
            self.assertEqual(picker_observation(wire), (kind + '_pc_share', True))
            self.assertEqual(classify_picker_reply(wire), kind + '_pc_share')
            for marker in ('', 'exposed', 'probe ', 'PROBE', ['probe'], {'exposed': 'probe'}, None):
                frame = response(dict(item, exposed=marker, other={'exposed': 'probe'}))
                self.assertEqual(picker_observation(frame), (kind + '_pc_share', False))
            for record in ('ONLY_SCAN_EXPOSEDMSG', 'X' + SHARE, SHARE + '--', SHARE + '--' + SHARE, None):
                self.assertIsNone(picker_observation(response(dict(item, serviceRecord=record))))
            duplicate = json.dumps(item).encode()[:-1] + b',"exposed":"probe"}'
            for frame in (wire + wire, wire[:-1], response(duplicate), response(dict(PC, exposed='probe')),
                          response(dict(item, deviceId='')), response(dict(item, deviceType='other'))):
                self.assertIsNone(picker_observation(frame))

    def test_connbase_queries_are_distinct_from_pc_announcements(self):
        prefix = b'M-SEARCH * HTTP/1.1\r\nopenId:\r\ndeviceId:abc123\r\nService:'
        service = SHARE.encode()
        for suffix in (service, b'com.vivo.pcsuite.SERVICE--' + service, service + b'--com.example.Other'):
            packet = prefix + suffix + b'\r\n\r\n'
            for sample in (packet, packet.replace(b'openId:', b'openId:sample')):
                self.assertTrue(vivo_search(sample))
                self.assertEqual('query', classify_vivo_ssdp(sample))
                self.assertEqual('pc_share_query', classify_vivo_ssdp(sample, detailed=True))
        self.assertEqual('query', classify_vivo_ssdp(SEARCH.replace(b'test', service), detailed=True))
        packet = prefix + service + b'\r\n\r\n'
        for invalid in (b'', b'--' + service, service + b'--', service + b'--' + service,
                        b'x' + service, service + b'_v2', service.lower(), service + b'\0'):
            self.assertIsNone(classify_vivo_ssdp(packet.replace(service, invalid), detailed=True))
        for invalid in (packet[:-2], packet + b'body', packet.replace(b'\r\n', b'\n'),
                        packet.replace(b'abc123', b'abc12G'), packet.replace(b'abc123', b''),
                        packet.replace(b'openId:', b'openId:a\nx'), packet.replace(b'openId:', b'openId:\r\nopenId:'),
                        packet.replace(b'deviceId:', b'other:'), packet.replace(b'Service:', b'service:')):
            self.assertIsNone(classify_vivo_ssdp(invalid, detailed=True))

    def test_two_query_line_formats(self):
        for packet in (SEARCH, CLASSIC):
            self.assertEqual('query', classify_vivo_ssdp(packet))
            self.assertTrue(vivo_search(packet))
            for old, new in ((b'2200', b'1900'), (b'MX:5', b'MX:-1'),
                             (b'Man:', b'Other:'), (b'ST:vivo_connect', b'ST:ssdp:all')):
                changed = packet.replace(old, new).replace(old.upper(), new)
                self.assertIsNone(classify_vivo_ssdp(changed))
            self.assertIsNone(classify_vivo_ssdp(packet[:-1]))
            self.assertIsNone(classify_vivo_ssdp(packet + b'body'))

    def test_query_rejects_mixed_or_duplicate_headers(self):
        for packet in (SEARCH.replace(b'\nMX', b'\r\nMX'), SEARCH.replace(b'Service:', b'ST:'),
                       SEARCH.replace(b'\nopenId:', b''), SEARCH.replace(b'\nST', b'\nST:other\nST'),
                       SEARCH.replace(b'sample', b'null\x00byte'), CLASSIC.replace(b'ST:', b'sT:a\r\nST:'),
                       CLASSIC[:-2], CLASSIC.replace(b'\r\nMX', b'\nMX')):
            self.assertIsNone(classify_vivo_ssdp(packet))

    def test_response_shapes(self):
        for kind in ('pc', 'mobile', 'pad'):
            obj = dict(PC, deviceType=kind, serviceRecord='com.vivo.pcsuite.SERVICE')
            if kind != 'pc':
                del obj['serviceRecord']
            packet = response(obj)
            folded = packet[:len(PREFIX)+76] + b'\r\n' + packet[len(PREFIX)+76:]
            for value in (packet, packet + b'\r\n', folded):
                self.assertEqual('advertisement', classify_vivo_ssdp(value))
                self.assertFalse(vivo_search(value))

    def test_only_full_service_record_token_indicates_pc_share(self):
        self.assertEqual('pc_share', classify_vivo_ssdp(response(PC)))
        for record in (SHARE, SHARE + '--other', 'example--' + SHARE + '--other'):
            packet = response(dict(PC, deviceType='mobile', serviceRecord=record))
            self.assertEqual('pc_share', classify_vivo_ssdp(packet))
            self.assertFalse(vivo_search(packet))
        for record in (SHARE + '_V2', 'x' + SHARE, 'a,' + SHARE, SHARE.lower(), ' ' + SHARE):
            packet = response(dict(PC, serviceRecord=record, deviceName=SHARE, extra={'serviceRecord': SHARE}))
            self.assertEqual('advertisement', classify_vivo_ssdp(packet))
        self.assertEqual('query', classify_vivo_ssdp(SEARCH.replace(b'Service:test', b'Service:' + SHARE.encode())))

    def test_rejects_ambiguous_json(self):
        for bad in (None, 3, [], {}, dict(PC, deviceId=''), dict(PC, deviceId=False),
                    dict(PC, deviceName=[]), dict(PC, deviceType=['pc']), dict(PC, deviceType='other'),
                    dict(PC, serviceRecord=None), dict(PC, extra=float('nan')),
                    {k: v for k, v in PC.items() if k != 'serviceRecord'},
                    b'{"deviceType":"mobile","deviceType":"pc","deviceName":"A","deviceId":"B","serviceRecord":"x"}',
                    b'[' * 1100 + b']' * 1100, b'\xff', b'not JSON', b'{"nested":' + json.dumps(PC).encode() + b'}'):
            self.assertIsNone(classify_vivo_ssdp(response(bad)))

    def test_rejects_malformed_envelope(self):
        valid = response(PC)
        for bad in (valid.replace(b'RESPONSE * HTTP/1.1', b'HTTP/1.1 200 OK'),
                    valid.replace(b'compatGsonStr:', b'compatGsonStr:!'),
                    valid.replace(b'2026-01-01', b''), valid.replace(b'DATE:', b'DATE:a\r\nX:'),
                    valid[:-2], valid[:-2] + b'=\r\n', valid + valid,
                    PREFIX + b'\r\n', PREFIX + b'\xff\r\n', b'', None, 'text', b'x' * 4097,
                    response(dict(PC, extra='x'*4100))):
            self.assertIsNone(classify_vivo_ssdp(bad))
