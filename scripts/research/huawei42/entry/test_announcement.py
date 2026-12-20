# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic HBN entry replies. No ROM, guest process, filesystem output or socket."""
import base64
import hashlib
import ipaddress
import json
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import checks
from guest.run import FIXTURE
import huawei_runtime as runtime


HEADER = b'\x50\x02\x12\x34'
HOST = b'\x39' + b'192.0.2.2'
PATH = b'\x8d\x02device_discover'
FIELDS = {
    'deviceId': '{"UDID":"' + 'A' * 64 + '"}', 'devicename': '試験 Mac',
    'type': 12, 'hicomversion': '', 'mode': 10, 'deviceHash': '', 'serviceData': 'port:2468,',
    'extendServiceData': 'summary:000102030405060708090A0B0C0D0E0F10111213,osType:2,nbVer:9,abl:8',
    'wlanIp': '192.0.2.1', 'capabilityBitmap': [256], 'bType': 0, 'bData': '',
}
BODY = json.dumps(FIELDS, ensure_ascii=False, separators=(',', ':')).encode()
PREFIX = HEADER + HOST + PATH + b'\xff'
FRAME = PREFIX + BODY + b'\0'


class Announcement(unittest.TestCase):
    def test_every_mid_from_encoder(self):
        def token_bytes(size):
            self.assertEqual(size, 2)
            return mid.to_bytes(2, 'big')

        def capture(*args, **kwargs):
            raw = runtime.legacy_advertisement(*args, **kwargs)
            self.assertEqual(raw, FRAME[:2] + mid.to_bytes(2, 'big') + FRAME[4:])
            return raw

        failures = []
        with (patch.object(runtime, 'secrets', SimpleNamespace(token_bytes=token_bytes)),
              patch.object(checks, 'legacy_advertisement', capture)):
            for mid in range(65536):
                try:
                    fields = checks.announcement()
                except ValueError:
                    failures.append(mid)
                else:
                    self.assertEqual(fields, FIELDS, f'MID {mid:04x}')
        self.assertEqual(len(failures), 0, f'first rejected MIDs: {failures[:4]}')

    def test_guest_input_still_matches_the_pinned_java_source(self):
        for mid in (b'\0\0', b'\x00\xff', b'\xff\x00', b'\xff\xff'):
            out = MagicMock()
            with (self.subTest(mid=mid), patch.object(checks, 'OUT', out),
                  patch.object(runtime, 'secrets', SimpleNamespace(token_bytes=lambda size: mid))):
                checks.fixtures()
                out.__truediv__.assert_called_once_with('EntryData.java')
                write = out.__truediv__.return_value.write_text
                write.assert_called_once()
                data = write.call_args.args[0].encode('ascii')
                self.assertEqual(hashlib.sha256(data).hexdigest(), FIXTURE)

    def reject(self, raw):
        with patch.object(checks, 'legacy_advertisement', lambda *a, **kw: raw):
            with self.assertRaises(ValueError):
                checks.announcement()

    def test_only_non_post_without_token(self):
        for header in (b'\x10\x02', b'\x90\x02', b'\x40\x02', b'\x60\x02', b'\x70\x02',
                       b'\x50\x01', b'\x50\x45', b'\x60\x41', b'\x60\x00', b'\x70\x00'):
            with self.subTest(header=header):
                self.reject(header + FRAME[2:])
        # Even a well-formed token is outside the HBN entry fixture. No byte
        # in it may be interpreted as the payload marker. TKL 9..15 is invalid.
        for tkl in range(1, 16):
            with self.subTest(tkl=tkl):
                first = bytes([0x50 | tkl]) + HEADER[1:]
                self.reject(first + b'x' * tkl + FRAME[4:])
                self.reject(first + b'\xff' * tkl + FRAME[4:])
                self.reject(first + b'x' * (tkl - 1))

    def test_only_the_mac_to_phone_reply(self):
        for change in ({'wlanIp': '192.0.2.2'}, {'type': 14}, {'mode': 1}, {'bType': 3},
                       {'bType': False}, {'mode': 10.0}, {'type': '12'},
                       {'coapUri': 'coap://192.0.2.1/device_discover'}, {'seqNo': 0}):
            with self.subTest(change=change):
                body = json.dumps(FIELDS | change, ensure_ascii=False, separators=(',', ':')).encode()
                self.reject(PREFIX + body + b'\0')

    def test_option_lengths_and_marker_position(self):
        for options in (b'', PATH, HOST, b'\x39' + b'192.0.2.1' + PATH,
                        b'\x38' + HOST[1:] + PATH, HOST + b'\x8d\x01device_discover',
                        HOST + b'\x8bservice_msg', HOST + PATH + b'\x11\x32',
                        HOST + b'\x8f', b'\xf1x', b'\x3d\xff', b'\x3e\x00\xff',
                        HOST + PATH + b'\x01\xff'):
            with self.subTest(options=options):
                self.reject(HEADER + options + b'\xff' + BODY + b'\0')
        self.reject(PREFIX[:-1] + BODY + b'\0')

    def test_all_truncations_and_invalid_bodies(self):
        for end in range(len(FRAME)):
            with self.subTest(end=end):
                self.reject(FRAME[:end])
        for body in (b'\0', b'[]\0', b'null\0', b'{\0', b'\xff\0', BODY + b'!',
                     BODY + b'\0\0', BODY + b'\0{}\0', BODY + b'{}\0',
                     b'{"mode":1,' + BODY[1:] + b'\0'):
            with self.subTest(body=body[:12]):
                self.reject(PREFIX + body)


class PhoneInput(unittest.TestCase):
    """Control for the opposite direction using the actual Mac decoder in memory."""
    local = SimpleNamespace(address='192.168.30.2', network=ipaddress.ip_network('192.168.30.0/24'))
    phone = '192.168.30.3'

    def options_and_body(self, query, hbn=True):
        fields = dict(FIELDS, type=14, devicename='試験端末', wlanIp=self.phone,
                      deviceId='{"UDID":"fixture-phone"}', serviceData='', mode=1 if query else 0)
        if query:
            fields['coapUri'] = f'coap://{self.phone}/device_discover'
        if not hbn:
            fields.update(extendServiceData='', serviceData='port:33651,')
        host = b'\x3d\x01' + b'192.168.30.255' if query else b'\x3c' + self.local.address.encode()
        return host + PATH + b'\xff' + json.dumps(fields, ensure_ascii=False).encode() + b'\0'

    def test_ordinary_post_skips_ff_in_each_token_position(self):
        tail = self.options_and_body(False, hbn=False)
        for tkl in range(1, 9):
            for i in range(tkl):
                token = b'\0' * i + b'\xff' + b'x' * (tkl - i - 1)
                for kind in (0x40, 0x50):
                    raw = bytes([kind | tkl, 2, 255, 255]) + token + tail
                    peer, con, mid = runtime.decode_advertisement(raw, self.phone, self.local)
                    self.assertEqual((peer['host'], peer['port'], con, mid),
                                     (self.phone, 33651, kind == 0x40, b'\xff\xff'))

    def test_every_phone_mid_and_independent_mac_reply_mid(self):
        query, reply = self.options_and_body(True), self.options_and_body(False)
        expected = (b'\x3c' + self.phone.encode() + PATH + b'\xff'
                    + BODY.replace(b'192.0.2.1', self.local.address.encode()) + b'\0')
        sent = []

        def emit(event, **fields):
            if event == 'huawei_datagram':
                sent.append((fields['host'], base64.b64decode(fields['data'], validate=True)))

        def feed(raw):
            share.datagram(dict(host=self.phone, local=self.local.address, port=5684,
                                data=base64.b64encode(raw).decode()))

        def token_bytes(size):
            if size == 20:
                return bytes(range(size))
            self.assertEqual(size, 2)
            return outgoing

        engine = SimpleNamespace(name='試験 Mac', huawei_enabled=True, scan_enabled=True,
                                 busy=False, discovering=False, trusted_only=False,
                                 _observer_sleep=False, brand_hints={})
        share = runtime.HuaweiRuntime(engine, emit)
        share.enabled, share.local, share.listener = True, self.local, object()
        share.identity, share.port = 'A' * 64, 2468
        # Keep both directions outside the 2 s reply throttle. Patch only module
        # references, leaving the process clock, flags and randomness alone.
        with (patch.object(runtime, 'time', SimpleNamespace(monotonic=lambda: now)),
              patch.object(runtime, 'sys', SimpleNamespace(_androp_vendor_beta=True)),
              patch.object(runtime, 'secrets', SimpleNamespace(token_bytes=token_bytes))):
            for mid in range(65536):
                now = 10 + mid * 6
                header = b'\x50\x02' + mid.to_bytes(2, 'big')
                outgoing = (65535 - mid).to_bytes(2, 'big')
                feed(header + query)
                self.assertEqual(sent, [(self.phone, b'\x50\x02' + outgoing + expected)])
                sent.clear()
                now += 3
                # Silence alone could also mean that a valid reply was dropped.
                with self.assertRaises(runtime._DiscoveryObservation) as observed:
                    runtime.decode_advertisement(header + reply, self.phone, self.local,
                                                 include_queries=True, allow_nearby=True)
                self.assertTrue(observed.exception.route)
                self.assertFalse(observed.exception.query)
                feed(header + reply)
                self.assertFalse(sent or share.peers or share.incoming_queries or share._legacy_pending)


if __name__ == '__main__':
    unittest.main()
