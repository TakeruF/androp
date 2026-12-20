# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors

"""Offline service-marker checks. The datagrams and all field values are synthetic."""

import base64
import unittest
from unittest.mock import patch

if __package__:
    from .test_lyra_discovery import INSTANCE, name, packet, pointer, question, record
else:
    from test_lyra_discovery import INSTANCE, name, packet, pointer, question, record
from lyra_discovery import classify_lyra_mdns


MI = name(b"lab", b"_mi-connect", b"_udp", b"local")
HEADER = bytes.fromhex("00 00 03 00 00 00 00")
EXT = bytes.fromhex("00 04 18 00 00 03")
BITMAP = bytes.fromhex("01 01 80")
SERVICE = bytes.fromhex("25 01 01")
CONNECT = bytes.fromhex("0a 03 01 12 34")
OTHER_KEYS = (b"MediumType=4", b"CH=2", b"TS=3")


def txt(*values, owner=INSTANCE, **options):
    data = b"".join(bytes([len(item)]) + item for item in values)
    return record(owner, 16, data, **options)


def app(body, **options):
    return txt(b"AppData=" + base64.b64encode(body), **options)


def classify(*answers):
    return classify_lyra_mdns(packet(answers=answers), detailed=True)


class LyraAppleTests(unittest.TestCase):
    def test_wlan_hint_is_scoped_to_one_live_txt_and_the_picker(self):
        def picker(*items):
            return classify_lyra_mdns(packet(answers=items), detailed=True, picker=True)
        def encode(*data):
            return b"AppData=" + base64.b64encode(HEADER + b"".join(data))
        medium, primary = b'MediumType=128', b'MediumType=256'
        for owner in (INSTANCE, MI):
            for field in (medium, medium.lower(), medium + b'\0', primary, b'mEdIuMtYpE=00256\0'):
                response = txt(encode(BITMAP, CONNECT), field, owner=owner)
                self.assertEqual(picker(response), 'share_wlan')
                self.assertEqual(classify(response), 'share_bitmap')
            for field in (medium, primary):
                item = txt(encode(SERVICE, BITMAP, CONNECT), field, owner=owner)
                self.assertEqual(picker(item), 'share_wlan')
                self.assertEqual(classify(item), 'share_service')
        for fields in ((), (b'MediumType=4',), (b'MediumType=128 ',), (medium, medium),
                       (primary, medium), (primary, primary.lower()), (b'MediumType=512',),
                       (medium, b'mediumtype=4'), (b'MediumType=', medium), (medium+b'\0\0',)):
            self.assertEqual(picker(txt(encode(BITMAP, CONNECT), *fields)), 'share_bitmap')
        self.assertEqual(picker(txt(encode(BITMAP), medium), txt(encode(CONNECT), medium)), 'share_bitmap')
        self.assertEqual(picker(txt(encode(BITMAP), primary), txt(encode(CONNECT), medium)), 'share_bitmap')
        self.assertEqual(picker(txt(encode(BITMAP, CONNECT)), txt(medium)), 'share_bitmap')
        self.assertEqual(picker(txt(encode(BITMAP, b'\x0a\x03\x01\x03\xff'), medium)), 'share_bitmap')
        self.assertEqual(picker(txt(encode(BITMAP, b'\x0a\x03\x01\x04\x00'), medium)), 'share_wlan')
        self.assertIsNone(picker(txt(encode(BITMAP, CONNECT), medium, ttl=0)))

    def test_default_never_decodes(self):
        item = b"AppData=" + base64.b64encode(HEADER + EXT + BITMAP + CONNECT + SERVICE)
        with patch("lyra_discovery.base64.b64decode", side_effect=AssertionError):
            self.assertEqual(classify_lyra_mdns(packet(answers=[txt(item)])), "advertisement")
            self.assertEqual(classify_lyra_mdns(packet(answers=[txt(item, *OTHER_KEYS)])), "txt")
            self.assertIsNone(classify_lyra_mdns(packet(answers=[txt(item, owner=MI)])))

    def test_system_bitmap_is_big_endian_and_independent_of_service_data(self):
        for bitmap in ("01 01 80", "01 02 80 81", "01 03 01 00 80", "01 04 01 00 00 ff"):
            body = HEADER + EXT + bytes.fromhex(bitmap)
            self.assertEqual(classify(app(body)), "share_bitmap")
            self.assertEqual(classify(app(body + SERVICE)), "share_service")
        for bitmap in ("", "01 02 80 00", "01 01 40", "03 01 80"):
            self.assertIsNone(classify(app(HEADER + bytes.fromhex(bitmap) + SERVICE, owner=MI)))

    def test_all_optional_header_combinations_skip_opaque_bytes(self):
        for bits in range(8):
            optional = b"".join(bytes([0xaa]) * count for flag, count in
                                ((1, 2), (2, 2), (4, 3)) if bits & flag)
            body = bytes([0, 0x40 | bits]) + HEADER[2:] + optional
            self.assertEqual(classify(app(body + EXT + CONNECT)), "connect_info")
        self.assertEqual(classify(app(bytes([0, 0x80]) + HEADER[2:] + BITMAP)), "advertisement")

    def test_port_hint_requires_nonzero_port_in_connect_info_not_srv(self):
        srv = record(INSTANCE, 33, bytes.fromhex("00 00 00 00 12 34") + name(b"lab", b"local"))
        for owner in (INSTANCE, MI):
            self.assertEqual(classify(app(HEADER + CONNECT, owner=owner)), "connect_info")
            self.assertEqual(classify(app(HEADER + EXT + BITMAP, owner=owner)), "share_bitmap")
        for field in ("", "0a 03 01 00 00", "0a 03 00 12 34", "0a 02 01 00", "0a 00"):
            self.assertEqual(classify(srv, app(HEADER + bytes.fromhex(field))), "advertisement")
        self.assertIsNone(classify(txt(*OTHER_KEYS, b"AppData=unknown", owner=MI)))
        self.assertIsNone(classify(record(MI, 33, bytes(6) + name(b"lab", b"local"))))

    def test_split_values_nul_and_unpadded_base64(self):
        # Start a new item in the middle of a TLV, after 192 Base64 characters.
        body = HEADER + bytes([0x37, 136]) + bytes(136) + CONNECT
        raw = base64.b64encode(body)
        self.assertEqual(classify(txt(b"AppData=" + raw[:192], *OTHER_KEYS,
                                      b"AppData=" + raw[192:] + b"\0")), "connect_info")
        self.assertEqual(classify(txt(b"aPPdata=" + base64.b64encode(HEADER + BITMAP).rstrip(b"="))),
                         "share_bitmap")
        self.assertEqual(classify(txt(b"AppData=" + raw, *OTHER_KEYS)), "txt")
        self.assertEqual(classify(txt(b"AppData=" + raw[:192]), txt(b"AppData=" + raw[192:])),
                         "advertisement")

    def test_invalid_data_preserves_legacy_classification(self):
        valid = HEADER + BITMAP
        for body in (b"", HEADER[:6], valid + b"\x01", valid + BITMAP, valid + CONNECT * 2,
                     valid + b"\x00\x01\x18", valid + b"\x02\x00", valid + b"\x0a\x01\x01",
                     valid + b"\x25\x02x", HEADER + b"\x01\x05" + bytes(4) + b"\x80"):
            self.assertEqual(classify(app(body)), "advertisement")
        encoded = base64.b64encode(valid)
        for invalid in (encoded + b"=", encoded + b"\0\0", encoded + b"!", b"x", encoded[:-1]):
            self.assertEqual(classify(txt(b"AppData=" + invalid, *OTHER_KEYS)), "txt")

    def test_bound_on_reassembled_binary_payload(self):
        prefix = HEADER + BITMAP + (b"\x37\xff" + bytes(255)) * 3
        for size, expected in ((1024, "share_bitmap"), (1025, "advertisement")):
            remaining = size - len(prefix) - 2
            raw = base64.b64encode(prefix + bytes([0x38, remaining]) + bytes(remaining))
            values = [b"AppData=" + raw[i:i + 192] for i in range(0, len(raw), 192)]
            self.assertEqual(classify(txt(*values)), expected)

    def test_priority_never_combines_markers_across_records(self):
        bitmap, service = app(HEADER + BITMAP), app(HEADER + SERVICE)
        connect = app(HEADER + CONNECT)
        known = txt(b"AppData=x", *OTHER_KEYS)
        self.assertEqual(classify(bitmap, service, connect, known), "share_bitmap")
        self.assertEqual(classify(known, connect, service, bitmap), "share_bitmap")
        full = app(HEADER + SERVICE + BITMAP + CONNECT)
        self.assertEqual(classify(bitmap, full, known), "share_service")
        self.assertEqual(classify(full, connect, bitmap), "share_service")

    def test_only_live_records_for_expected_services(self):
        item = app(HEADER + CONNECT)
        compressed = app(HEADER + BITMAP, owner=pointer(12), rrclass=0x8001)
        data = packet(answers=[item], additional=[compressed])
        self.assertEqual(classify_lyra_mdns(data, detailed=True), "share_bitmap")
        self.assertIsNone(classify_lyra_mdns(data[:-1], detailed=True))
        with patch("lyra_discovery.base64.b64decode", side_effect=AssertionError):
            self.assertIsNone(classify_lyra_mdns(packet(authority=[item]), detailed=True))
            probe = packet(questions=[question()], answers=[item], flags=0)
            self.assertEqual(classify_lyra_mdns(probe, detailed=True), "query")
            for options in ({"rrclass": 3}, {"ttl": 0}, {"owner": name(b"lab", b"_other", b"_udp", b"local")}):
                self.assertIsNone(classify(app(HEADER + BITMAP, **options)))
