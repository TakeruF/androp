# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic packets only. No DNS traffic, interfaces or accounts are used."""

import base64
import io
import json
import struct
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

if __package__:
    from .test_lyra_apple import BITMAP, CONNECT, EXT, HEADER, MI, SERVICE, txt
    from .test_lyra_discovery import INSTANCE, name, packet, pointer, question, record
else:
    from test_lyra_apple import BITMAP, CONNECT, EXT, HEADER, MI, SERVICE, txt
    from test_lyra_discovery import INSTANCE, name, packet, pointer, question, record
from lyra_discovery import LYRA_PTR_QUERIES, LyraWLAN, classify_lyra_mdns, lyra_wlan_candidate


WLAN = b"MediumType=128"
MEDIUM_256 = b"MediumType=256"
PORT_256 = 'lan_lyra_share_256_port_valid'
MISSING_256 = 'lan_lyra_share_256_port_missing'
MISSING_128 = 'lan_lyra_share_128_port_missing'


def label(raw):
    return bytes([2, len(raw)]) + raw


def response(*fields, medium=(WLAN,), header=HEADER, **options):
    return txt(b"AppData=" + base64.b64encode(header + b"".join(fields)), *medium, **options)


def inspect(wire, *, detailed=True, picker=True):
    facts = []
    with patch('lyra_discovery._display_name', side_effect=AssertionError):
        classify_lyra_mdns(wire, detailed=detailed, picker=picker, on_detail=facts.append)
    return facts


class LyraWLANTests(unittest.TestCase):
    def test_multicast_questions_are_only_for_the_two_services(self):
        header = bytes.fromhex("0000 0000 0001 0000 0000 0000")
        tail = b"\x04_udp\x05local\0\x00\x0c\x00\x01"
        self.assertEqual(LYRA_PTR_QUERIES, (
            header + b"\x0a_lyra-mdns" + tail,
            header + b"\x0b_mi-connect" + tail,
        ))
        for query in LYRA_PTR_QUERIES:
            self.assertIsNone(lyra_wlan_candidate(query))

    def test_service_and_medium_and_connect_info_are_required_in_one_record(self):
        for owner in (INSTANCE, MI):
            for medium in (WLAN, WLAN.lower(), WLAN + b"\0", MEDIUM_256, MEDIUM_256.lower()):
                answer = response(EXT, SERVICE, BITMAP, CONNECT, medium=(medium,), owner=owner, ttl=3)
                candidate = lyra_wlan_candidate(packet(answers=[answer]))
                value = int(medium.partition(b'=')[2].rstrip(b'\0'))
                self.assertEqual(candidate, LyraWLAN(0x1234, None, 3, 3, medium=value))
        for answer in (
            response(BITMAP, CONNECT, medium=()),
            response(BITMAP, CONNECT, medium=(WLAN, WLAN.lower())),
            response(BITMAP, CONNECT, medium=(b"MediumType", WLAN)),
            response(BITMAP, CONNECT, medium=(b"AppData", WLAN)),
            response(BITMAP, CONNECT, medium=(b"MediumType=4",)),
            response(BITMAP, CONNECT, ttl=0),
            response(BITMAP, CONNECT, rrclass=3),
            response(BITMAP, CONNECT, owner=name(b"peer", b"_unknown", b"_udp", b"local")),
            response(SERVICE, CONNECT),
            response(SERVICE, BITMAP),
            response(BITMAP, BITMAP, CONNECT),
            response(BITMAP, CONNECT, CONNECT),
            response(BITMAP, CONNECT, b"\x25\x03x"),
            response(BITMAP, CONNECT, header=b"\x00\x80" + HEADER[2:]),
            response(BITMAP, CONNECT, label(b"first"), label(b"second")),
        ):
            self.assertIsNone(lyra_wlan_candidate(packet(answers=[answer])))
        srv = record(INSTANCE, 33, struct.pack("!3H", 0, 0, 9000) + name(b"host", b"local"))
        for partial in ([response(BITMAP, CONNECT, medium=()), txt(WLAN)],
                        [response(BITMAP), response(CONNECT)], [response(BITMAP), srv]):
            self.assertIsNone(lyra_wlan_candidate(packet(answers=partial)))

    def test_single_complete_live_answer_or_additional_record(self):
        answer = response(BITMAP, CONNECT)
        data = packet(questions=[question(INSTANCE)], additional=[response(
            BITMAP, CONNECT, owner=pointer(12), rrclass=0x8001)])
        self.assertEqual(lyra_wlan_candidate(data), LyraWLAN(0x1234, None, 120, 3))
        for stop in range(len(data)):
            self.assertIsNone(lyra_wlan_candidate(data[:stop]))
        for payload in (
            packet(answers=[answer], flags=0),
            packet(answers=[answer], flags=0x8600),
            packet(answers=[answer], flags=0x8401),
            packet(authority=[answer]),
            packet(answers=[answer], additional=[response(BITMAP, CONNECT, ttl=0)]),
            packet(answers=[answer], additional=[response(BITMAP, CONNECT, owner=MI)]),
            packet(answers=[answer], additional=[record(value=pointer(0))]),
            data + b"\0", None, bytes(9001),
        ):
            self.assertIsNone(lyra_wlan_candidate(payload))

    def test_identical_complete_copies_use_shortest_ttl_even_across_services(self):
        first = response(BITMAP, CONNECT, ttl=45)
        other = name(b'private', b'_mi-connect', b'_udp', b'local')
        for owner in (INSTANCE, pointer(12), other):
            duplicate = response(BITMAP, CONNECT, owner=owner, ttl=7, rrclass=0x8001)
            for wire in (packet(answers=[first, duplicate]),
                         packet(answers=[first], additional=[duplicate])):
                self.assertEqual(lyra_wlan_candidate(wire), LyraWLAN(0x1234, None, 7, 3))
        self.assertEqual(lyra_wlan_candidate(packet(answers=[first, first])),
                         LyraWLAN(0x1234, None, 45, 3))

    def test_compressed_a_owner_from_cname_does_not_hide_wlan_share(self):
        share = response(BITMAP, CONNECT)
        target = name(b'host', b'local')
        alias = record(name(b'alias', b'local'), 5, target)
        start = len(packet(answers=[share, alias])) - len(target)
        for owner in (target, pointer(start)):
            with self.subTest(owner=owner):
                address = record(owner, 1, bytes([192, 0, 2, 1]))
                wire = packet(answers=[share, alias], additional=[address])
                self.assertEqual(classify_lyra_mdns(wire, detailed=True, picker=True), 'share_wlan')
                self.assertEqual(lyra_wlan_candidate(wire), LyraWLAN(0x1234, None, 120, 3))
        bad = record(pointer(start + 1), 1, bytes(4))
        wire = packet(answers=[share, alias], additional=[bad])
        facts = []
        self.assertIsNone(classify_lyra_mdns(wire, detailed=True, picker=True, on_detail=facts.append))
        self.assertEqual(facts, [])
        self.assertIsNone(lyra_wlan_candidate(wire))

    def test_identical_txt_folds_only_ascii_case_in_the_instance(self):
        first = response(BITMAP, CONNECT, ttl=45)
        upper = INSTANCE.replace(b'private', b'PRIVATE')
        other = name(b'PrIvAtE', b'_mi-connect', b'_udp', b'local')
        for questions, owner in (([], upper), ([question(upper, 16)], pointer(12)), ([], other)):
            with self.subTest(owner=owner):
                copy = response(BITMAP, CONNECT, owner=owner, ttl=7)
                wire = packet(questions=questions, answers=[first], additional=[copy])
                self.assertEqual(classify_lyra_mdns(wire, detailed=True, picker=True), 'share_wlan')
                self.assertEqual(lyra_wlan_candidate(wire), LyraWLAN(0x1234, None, 7, 3))

    def test_duplicate_comparison_preserves_non_ascii_octets_and_raw_txt(self):
        for pair in (('É', 'é'), ('é', 'e\u0301'), ('private', 'private2')):
            owners = [name(s.encode(), b'_lyra-mdns', b'_udp', b'local') for s in pair]
            answers = [response(BITMAP, CONNECT, owner=owner) for owner in owners]
            for answer in answers:
                self.assertIsNotNone(lyra_wlan_candidate(packet(answers=[answer])))
            self.assertIsNone(lyra_wlan_candidate(packet(answers=answers)))
        first = response(BITMAP, CONNECT, medium=(WLAN, b'CH=A'))
        for fields in ((WLAN.lower(), b'CH=A'), (WLAN, b'CH=a')):
            other = response(BITMAP, CONNECT, owner=INSTANCE.upper(), medium=fields)
            self.assertIsNone(lyra_wlan_candidate(packet(answers=[first, other])))

    def test_matching_display_fields_cannot_hide_a_different_advertisement(self):
        first = response(BITMAP, CONNECT)
        for other in (
            response(BITMAP, CONNECT, header=HEADER[:-1] + b'\x01'),
            response(BITMAP, CONNECT, header=HEADER[:2] + b'\x01' + HEADER[3:]),
            response(BITMAP, CONNECT, label(b'\xff')),
            response(BITMAP, CONNECT, medium=(WLAN, b'TS=1')),
            response(BITMAP, CONNECT, owner=name(b'peer', b'_lyra-mdns', b'_udp', b'local')),
            response(BITMAP, CONNECT, owner=MI),
            response(BITMAP, CONNECT[:-1] + b'\x35'),
            response(BITMAP, CONNECT, rrclass=3),
            response(BITMAP, CONNECT, medium=()),
            response(CONNECT), response(BITMAP), txt(WLAN),
        ):
            for a, b in ((first, other), (other, first)):
                self.assertIsNone(lyra_wlan_candidate(packet(answers=[a], additional=[b])))

    def test_primary_wifi_duplicates_require_the_same_instance_and_raw_txt(self):
        first = response(BITMAP, CONNECT, medium=(MEDIUM_256,))
        alias = name(b'PRIVATE', b'_mi-connect', b'_udp', b'local')
        copy = response(BITMAP, CONNECT, medium=(MEDIUM_256,), owner=alias, ttl=2)
        wire = packet(answers=[first], additional=[copy])
        self.assertEqual(lyra_wlan_candidate(wire), LyraWLAN(0x1234, None, 2, 3, medium=256))
        for other in (
            response(BITMAP, CONNECT), response(BITMAP, CONNECT, medium=(b'MediumType=0256',)),
            response(BITMAP, CONNECT, medium=(MEDIUM_256,), owner=MI),
            response(BITMAP, CONNECT, medium=(MEDIUM_256, b'CH=36')),
            response(BITMAP, CONNECT, medium=(MEDIUM_256,), ttl=0),
            response(BITMAP, medium=(MEDIUM_256,)), response(CONNECT), txt(WLAN),
        ):
            for a, b in ((first, other), (other, first)):
                self.assertIsNone(lyra_wlan_candidate(packet(answers=[a], additional=[b])))
        self.assertIsNone(lyra_wlan_candidate(packet(answers=[first], authority=[copy])))

    def test_fixed_details_require_a_share_bitmap_in_that_live_txt(self):
        # A separate connect-only announcement cannot supply the missing port,
        # medium, or service family, even in the very same packet.
        share = response(BITMAP, SERVICE, label(b'private'), medium=(), owner=MI)
        self.assertCountEqual(inspect(packet(answers=[share, response(CONNECT), share])), [
            'lan_lyra_txt_mi', 'lan_lyra_medium_missing', 'lan_lyra_port_missing'])
        for medium, code in (
            ((b'MediumType=4',), 'lan_lyra_medium_other'),
            ((b'MediumType=',), 'lan_lyra_medium_missing'),
            ((b'MediumType', WLAN), 'lan_lyra_medium_duplicate'),
            ((WLAN, WLAN.lower()), 'lan_lyra_medium_duplicate'),
        ):
            item = response(BITMAP, CONNECT, medium=medium)
            self.assertCountEqual(inspect(packet(answers=[item])), ['lan_lyra_txt_lyra', code])
        for value, codes in ((b'\x00\x12\x34', ['lan_lyra_port_missing', MISSING_128]),
                             (b'\x01\x00\x00', ['lan_lyra_port_invalid']),
                             (b'\x01\x03\xff', ['lan_lyra_port_invalid'])):
            item = response(BITMAP, b'\x0a\x03' + value)
            self.assertCountEqual(inspect(packet(answers=[item])), ['lan_lyra_txt_lyra', *codes])
        for data in (
            packet(answers=[response(CONNECT, medium=())]), packet(authority=[share]),
            packet(answers=[share], flags=0), packet(answers=[share], flags=0x8600),
            packet(answers=[response(BITMAP, ttl=0), response(BITMAP, rrclass=3)]),
            packet(answers=[share]) + b'\0', packet(answers=[share, share])[:-1],
        ):
            self.assertEqual(inspect(data), [])

    def test_primary_wifi_port_facts_survive_candidate_classification(self):
        legacy = ['lan_lyra_txt_mi', 'lan_lyra_medium_other']
        for medium in (MEDIUM_256, b'mEdIuMtYpE=000256\0'):
            for port, extra in (
                (b'', ['lan_lyra_port_missing', MISSING_256]),
                (b'\x0a\x03\x00\xff\xff', ['lan_lyra_port_missing', MISSING_256]),
                (b'\x0a\x03\x01\0\0', ['lan_lyra_port_invalid']),
                (b'\x0a\x03\x01\x03\xff', ['lan_lyra_port_invalid']),
                (b'\x0a\x03\x01\x04\0', [PORT_256]),
                (b'\x0a\x03\x03\xff\xfe', [PORT_256]),
                (b'\x0a\x03\x03\xff\xff', ['lan_lyra_port_invalid']),
            ):
                with self.subTest(medium=medium, port=port):
                    item = response(BITMAP, SERVICE, port, medium=(medium,), owner=MI, rrclass=0x8001)
                    wire = packet(additional=[item, item])
                    self.assertCountEqual(inspect(wire), legacy + extra)
                    expected = 'share_wlan' if PORT_256 in extra else 'share_service'
                    self.assertEqual(classify_lyra_mdns(wire, detailed=True, picker=True), expected)
                    self.assertEqual(lyra_wlan_candidate(wire) is not None, PORT_256 in extra)
        # Service data is optional. 128 with a valid port already has share_wlan.
        wire = packet(answers=[response(BITMAP, CONNECT)])
        self.assertEqual(inspect(wire), ['lan_lyra_txt_lyra'])
        self.assertCountEqual(inspect(packet(answers=[response(BITMAP, medium=(b'mediumtype=0128\0',))])),
                              ['lan_lyra_txt_lyra', 'lan_lyra_port_missing', MISSING_128])
        wire = packet(answers=[response(BITMAP, CONNECT, medium=(MEDIUM_256,), owner=MI)])
        self.assertCountEqual(inspect(wire), legacy + [PORT_256])
        self.assertCountEqual(inspect(wire, picker=False), legacy)
        with patch('lyra_discovery.base64.b64decode', side_effect=AssertionError):
            self.assertEqual(inspect(wire, detailed=False), [])

    def test_shared_port_never_comes_from_another_advertisement(self):
        missing = response(BITMAP, SERVICE, medium=(MEDIUM_256,))
        srv = record(INSTANCE, 33, struct.pack('!3H', 0, 0, 65535) + name(b'private', b'local'))
        others = [srv, response(CONNECT, SERVICE, medium=(MEDIUM_256,)),
                  response(BITMAP, CONNECT, medium=(b'MediumType=4',), owner=MI),
                  response(BITMAP, CONNECT, medium=()), txt(WLAN)]
        for first, rest in (([missing], others), (others, [missing])):
            wire = packet(answers=first, additional=rest)
            self.assertCountEqual(inspect(wire), ['lan_lyra_txt_lyra', 'lan_lyra_txt_mi',
                                  'lan_lyra_medium_other', 'lan_lyra_medium_missing',
                                  'lan_lyra_port_missing', MISSING_256])
            self.assertIsNone(lyra_wlan_candidate(wire))
        # All three combinations can occur in one reply, once per kind.
        items = [missing, response(BITMAP), response(BITMAP, CONNECT, medium=(MEDIUM_256,))]
        self.assertCountEqual(inspect(packet(answers=items * 3)), ['lan_lyra_txt_lyra',
                              'lan_lyra_medium_other', 'lan_lyra_port_missing',
                              MISSING_256, MISSING_128, PORT_256])

    def test_joint_facts_require_unambiguous_medium_and_complete_appdata(self):
        for value in (b'4', b'32', b'64', b'384', b'512', b'2560', b'+256', b'-256', b' 256',
                      b'256 ', b'256\0x', b'256\0\0', b'0x100', b'256private'):
            item = response(BITMAP, medium=(b'MediumType=' + value,))
            self.assertCountEqual(inspect(packet(answers=[item])), [
                'lan_lyra_txt_lyra', 'lan_lyra_medium_other', 'lan_lyra_port_missing'])
        for fields in ((MEDIUM_256, WLAN), (MEDIUM_256, MEDIUM_256.lower()), (b'MediumType', MEDIUM_256)):
            wire = packet(answers=[response(BITMAP, CONNECT, medium=fields)])
            self.assertCountEqual(inspect(wire), ['lan_lyra_txt_lyra', 'lan_lyra_medium_duplicate'])
            self.assertIsNone(lyra_wlan_candidate(wire))
        raw = base64.b64encode(HEADER + BITMAP + CONNECT)
        for item in (txt(b'AppData=' + raw[:8], b'AppData=' + raw[8:], MEDIUM_256),
                     txt(b'AppData', b'AppData=' + raw, MEDIUM_256),
                     response(BITMAP, CONNECT, label(b'a'), label(b'b'), medium=(MEDIUM_256,))):
            wire = packet(answers=[item])
            self.assertCountEqual(inspect(wire), ['lan_lyra_txt_lyra', 'lan_lyra_medium_other'])
            self.assertIsNone(lyra_wlan_candidate(wire))
        for bad in (CONNECT * 2, b'\x0a\x02\x01\xff', CONNECT + b'\x25\x03x', BITMAP):
            wire = packet(answers=[response(BITMAP, bad, medium=(MEDIUM_256,))])
            self.assertEqual(inspect(wire), [])
            self.assertIsNone(lyra_wlan_candidate(wire))
        share = response(BITMAP, CONNECT, medium=(MEDIUM_256,))
        for wire in (packet(answers=[share], flags=0x8600), packet(answers=[share], flags=0),
                     packet(authority=[share]), packet(answers=[share, share])[:-1],
                     packet(answers=[share]) + b'\0'):
            self.assertEqual(inspect(wire), [])
            self.assertIsNone(lyra_wlan_candidate(wire))

    def test_joint_facts_obey_decoded_body_and_datagram_limits(self):
        prefix = HEADER + BITMAP + CONNECT + (b'\x37\xff' + bytes(255)) * 3
        for size, length in ((1024, 9000), (1025, 9000), (1024, 9001)):
            remaining = size - len(prefix) - 2
            raw = base64.b64encode(prefix + bytes([0x38, remaining]) + bytes(remaining))
            parts = [b'AppData=' + raw[i:i + 192] for i in range(0, len(raw), 192)]
            share = txt(*parts, MEDIUM_256)
            pad = length - len(packet(answers=[share], additional=[record(b'\0', 65280, b'')]))
            wire = packet(answers=[share], additional=[record(b'\0', 65280, bytes(pad))])
            self.assertEqual(len(wire), length)
            expected = ['lan_lyra_txt_lyra', 'lan_lyra_medium_other', PORT_256]
            valid = (size, length) == (1024, 9000)
            self.assertCountEqual(inspect(wire), expected if valid else [])
            self.assertEqual(lyra_wlan_candidate(wire) is not None, valid)

    def test_big_endian_port_requires_presence_flag_and_safe_range(self):
        for field, port in ((b"\x01\x04\x00", 1024), (b"\x03\xff\xfe", 65534),
                            (b"\x03\xff\xff", None), (b"\x01\x00\x01", None),
                            (b"\x01\x03\xff", None), (b"\x00\x12\x34", None),
                            (b"\x01\0\0", None), (b"\x01\x12", None)):
            for medium in (WLAN, MEDIUM_256):
                with self.subTest(medium=medium, field=field):
                    answer = response(BITMAP, bytes([10, len(field)]) + field, medium=(medium,))
                    wire = packet(answers=[answer])
                    value = int(medium.partition(b'=')[2])
                    expected = LyraWLAN(port, None, 120, 3, medium=value) if port else None
                    self.assertEqual(lyra_wlan_candidate(wire), expected)
                    facts = []
                    result = classify_lyra_mdns(wire, detailed=True, picker=True, on_detail=facts.append)
                    self.assertEqual(result == 'share_wlan', port is not None)
                    self.assertEqual('lan_lyra_port_invalid' in facts,
                                     len(field) == 3 and bool(field[0] & 1) and port is None)

    def test_sdk_decimal_medium_accepts_only_unambiguous_wlan_values(self):
        for value in (b'0128', b'000128\0', b'0256', b'000256\0'):
            item = response(BITMAP, CONNECT, medium=(b'mediumtype=' + value,))
            data = packet(answers=[item])
            self.assertEqual(lyra_wlan_candidate(data), LyraWLAN(0x1234, None, 120, 3,
                                                               medium=int(value.rstrip(b'\0'))))
            self.assertEqual(classify_lyra_mdns(data, detailed=True, picker=True), 'share_wlan')
        for value in (b'4', b'32', b'1280', b'+128', b'-128', b' 128', b'128 ',
                      b'0x80', b'128\0x', b'0128\0\0', b'0128other', b'384', b'512', b'2560',
                      b'+256', b'-256', b' 256', b'256 ', b'256\0x', b'256\0\0', b'0x100'):
            item = response(BITMAP, CONNECT, medium=(b'MediumType=' + value,))
            wire = packet(answers=[item])
            self.assertIsNone(lyra_wlan_candidate(wire))
            self.assertEqual(classify_lyra_mdns(wire, detailed=True, picker=True), 'share_bitmap')
        item = response(BITMAP, CONNECT, medium=(WLAN, b'mediumtype=0128'))
        self.assertIsNone(lyra_wlan_candidate(packet(answers=[item])))

    def test_raw_device_type_preserved_without_inference_from_name(self):
        self.assertIsNone(LyraWLAN(0x1234, None, 120).deviceType)
        for kind in (0, 3, 4, 13, 14, 15, 16, 17, 21, 255):
            header = HEADER[:2] + bytes([kind]) + HEADER[3:]
            answer = response(BITMAP, label(b'Phone'), CONNECT, header=header)
            candidate = lyra_wlan_candidate(packet(answers=[answer]))
            self.assertEqual(candidate, LyraWLAN(0x1234, 'Phone', 120, kind))

    def test_only_safe_names_for_ephemeral_display(self):
        for raw, expected in (
            ("  测试用手机  ".encode(), "测试用手机"),
            ("Cafe\u0301".encode(), "Café"),
            (b"127.0.0.1", None), (b"fe80::4", None), (b"01:23:45:67:89:ab", None),
            (b"3853a17f-310b-4191-84af-9cd2834902c8", None),
            (b" \tName", None), (b"A" * 65, None), (b"    ", None),
            (b"phone\0", None), (b"\xff", None), ("name\u202eexe".encode(), None),
        ):
            answer = response(BITMAP, label(raw), CONNECT)
            candidate = lyra_wlan_candidate(packet(answers=[answer]))
            self.assertEqual(candidate, LyraWLAN(0x1234, expected, 120, 3))
            if expected:
                self.assertNotIn(expected, repr(candidate))

    def test_encoded_names_are_never_displayed_even_if_printable(self):
        header = b"\x00\x08" + HEADER[2:]
        answer = response(BITMAP, label(b"Printable"), CONNECT, header=header)
        with patch("lyra_discovery._display_name", side_effect=AssertionError):
            candidate = lyra_wlan_candidate(packet(answers=[answer]))
        self.assertEqual(candidate, LyraWLAN(0x1234, None, 120, 3))

    def test_split_appdata_and_diagnostic_isolation(self):
        body = b"\x00\x47" + HEADER[2:] + bytes(7) + label(b"PRIVATE") + BITMAP
        raw = base64.b64encode(body + b"\x37\x8c" + bytes(140) + CONNECT)
        for encoded in (raw, raw + b"\0", raw.rstrip(b"=")):
            answer = txt(b"AppData=" + encoded[:192], b"appdata=" + encoded[192:], WLAN)
            data = packet(answers=[answer])
            self.assertEqual(lyra_wlan_candidate(data), LyraWLAN(0x1234, "PRIVATE", 120, 3))
            with patch("lyra_discovery._display_name", side_effect=AssertionError):
                self.assertEqual(classify_lyra_mdns(data, detailed=True, picker=True), "share_wlan")
                self.assertEqual(classify_lyra_mdns(data, detailed=True), "share_bitmap")
        short_split = txt(b"AppData=" + raw[:100], b"AppData=" + raw[100:], WLAN)
        self.assertIsNone(lyra_wlan_candidate(packet(answers=[short_split])))
        for cut in (191, 192, 193):
            split = txt(b"AppData=" + raw[:cut], MEDIUM_256, b"appdata=" + raw[cut:])
            wire = packet(answers=[split])
            if cut == 192:
                self.assertEqual(lyra_wlan_candidate(wire), LyraWLAN(0x1234, "PRIVATE", 120, 3, medium=256))
                self.assertCountEqual(inspect(wire), ['lan_lyra_txt_lyra', 'lan_lyra_medium_other', PORT_256])
            else:
                self.assertIsNone(lyra_wlan_candidate(wire))
                self.assertNotIn(PORT_256, inspect(wire))


class LyraDiagnosticLogTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_active_xiaomi_picker_logs_joint_facts_from_mdns_sources(self):
        # Reuse the offline listener fixture. No interface lookup, UDP I/O or
        # query is performed. Capture the engine's actual JSON lines.
        if __package__:
            from . import test_vendor_lan as lan
        else:
            import test_vendor_lan as lan
        from engine import Engine

        async def scan(packets, *, beta=True, active=True, hints=()):
            output, found = io.StringIO(), Mock()
            with patch.object(sys, '_androp_xiaomi_beta', beta, create=True), \
                    patch('vendor_lan._query_lyra'), redirect_stdout(output):
                engine = Engine()
                await lan.VendorLANTests().observe_packets(
                    [lan.LAN, lan.LINK], packets, active_lyra=active, families=('lyra',),
                    on_result=engine.scan_diagnostic, on_lyra=found)
            self.assertEqual([call.args for call in found.call_args_list], list(hints))
            return [json.loads(line) for line in output.getvalue().splitlines()]

        def expected(*codes):
            return [dict(event='diagnostic', phase='discovery', detail=code) for code in codes]

        def wire(medium, port=b''):
            return packet(answers=[response(BITMAP, SERVICE, label(b'private phone'), port,
                                           medium=(medium, b'CH=private', b'TS=private'))])

        valid = wire(MEDIUM_256, CONNECT)
        other = (lan.PEER4[0], 54321)
        wrong = {lan.MDNS4: [(valid, other), (valid, ('192.168.2.9', 5353)),
                             (wire(WLAN), other), (wire(MEDIUM_256), other)]}
        base = ['lan_lyra_listening', 'lan_lyra_search', 'lan_lyra_share_service',
                'lan_lyra_txt_lyra', 'lan_lyra_medium_other']
        self.assertCountEqual(await scan(wrong), expected(*base, 'lan_lyra_source_port_other',
                                                        'lan_lyra_port_missing'))
        separate = packet(answers=[response(CONNECT, medium=(MEDIUM_256,))])
        mixed = {lan.MDNS4: [(wire(MEDIUM_256), lan.PEER4), (valid, other),
                             (separate, ('192.168.1.4', 5353))] * 2,
                 lan.MDNS6: [(wire(WLAN), lan.PEER6)] * 2}
        events = [*base, 'lan_lyra_ipv6_share_service', 'lan_lyra_connect_info', 'lan_lyra_source_port_other',
                  'lan_lyra_port_missing', MISSING_128, MISSING_256]
        self.assertCountEqual(await scan(mixed), expected(*events))
        mixed[lan.MDNS6].extend([(valid, ('fe80::b%en1', 5353, 0, lan.LINK.index)),
                                 (valid, ('fe80::b%en0', 5353, 0, lan.LINK.index + 1)),
                                 (valid, (lan.PEER6[0], 5354, 0, lan.LINK.index)),
                                 (valid, lan.PEER6)] * 2)
        hints = [(LyraWLAN(0x1234, 'private phone', 120, 3, medium=256),
                  'fe80::b', 'en0', lan.LINK.index)] * 2
        self.assertCountEqual(await scan(mixed, hints=hints),
                              expected(*events, PORT_256, 'lan_lyra_ipv6_share_wlan'))
        passive = expected('lan_lyra_share_service', 'lan_lyra_ipv6_share_service', 'lan_lyra_connect_info',
                           'lan_lyra_ipv6_share_wlan')
        self.assertCountEqual(await scan(mixed, beta=False, hints=hints), passive)
        self.assertCountEqual(await scan(mixed, active=False, hints=hints), passive)
