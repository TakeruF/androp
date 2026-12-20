# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic UDP payloads for the Mac PC Suite receive filters. No network I/O."""
import base64
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from vivo_discovery import classify_vivo_ssdp


SUITE = 'com.vivo.pcsuite.SERVICE'
SHARE = 'com.vivo.share.CONNECT_PC'
BOTH = SUITE + '--' + SHARE


def payload(kind='mobile', services=BOTH, **extra):
    data = dict(deviceType=kind, deviceId='fixture', deviceName='Lab', serviceRecord=services)
    data.update(extra)
    return json.dumps(data, separators=(',', ':')).encode('utf-8')


def response(data, *, fold=False):
    encoded = base64.b64encode(data)
    if fold:
        encoded = b'\r\n'.join(encoded[i:i+76] for i in range(0, len(encoded), 76))
    return b'RESPONSE * HTTP/1.1\r\nDATE:2026-12-15\r\ncompatGsonStr:' + encoded + b'\r\n'


class VivoAppleTests(unittest.TestCase):
    def check_codes(self, packet, generic, detailed):
        self.assertEqual(classify_vivo_ssdp(packet), generic)
        self.assertEqual(classify_vivo_ssdp(packet, detailed=True), detailed)

    def test_mobile_and_tablet_are_distinct_from_pc(self):
        for kind in ('mobile', 'pad'):
            for services in (BOTH, SHARE + '--' + SUITE, 'extra--' + BOTH):
                with self.subTest(kind=kind, services=services):
                    packet = response(payload(kind, services, port=10191), fold=True)
                    self.check_codes(packet, 'pc_share', kind + '_pc_share')
            self.check_codes(response(payload(kind, SUITE)), 'advertisement', kind + '_pcsuite')
            self.check_codes(response(payload(kind, SHARE)), 'pc_share', 'pc_share')
        self.check_codes(response(payload('pc')), 'pc_share', 'pc_share')

    def test_only_top_level_complete_tokens_count(self):
        for service in (SHARE, SHARE + '--' + SUITE + '_V2', 'x' + SUITE + '--' + SHARE):
            data = payload(services=service, deviceName=SUITE, extra=dict(serviceRecord=BOTH))
            self.check_codes(response(data), 'pc_share', 'pc_share')
        self.check_codes(response(payload(services=BOTH + '_V2', account=SHARE)),
                         'advertisement', 'mobile_pcsuite')
        data = payload('pc', extra=dict(deviceType='mobile', serviceRecord=BOTH))
        self.check_codes(response(data), 'pc_share', 'pc_share')

    def test_mac_text_filters_preserve_generic_codes(self):
        compact = payload()
        self.check_codes(response(compact), 'pc_share', 'mobile_pc_share')
        for packet in (response(compact) + b'\r\n',
                       response(compact.replace(b':"mobile"', b': "mobile"')),
                       response(compact.replace(b'pcsu', br'pc\u0073u'))):
            self.check_codes(packet, 'pc_share', 'pc_share')

    def test_invalid_or_query_never_promoted(self):
        valid = payload()
        for malformed in (valid[:-1] + b',"deviceType":"pad"}',
                          valid[:-1] + b',"serviceRecord":"invalid"}',
                          payload(services=[SUITE, SHARE]), payload(deviceId='')):
            self.check_codes(response(malformed), None, None)
        query = (b'M-SEARCH * HTTP/1.1\nHost:239.255.255.250:2200\nMan:"ssdp:discover"\n'
                 b'MX:5\nST:vivo_connect\ndeviceId:fixture\nopenId:\nService:' + BOTH.encode() + b'\r\n')
        self.check_codes(query, 'query', 'query')


if __name__ == '__main__':
    unittest.main()
