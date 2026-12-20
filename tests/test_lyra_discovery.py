# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors

import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Sources"))
from lyra_discovery import MDNS_IPV4, MDNS_IPV6, MDNS_PORT, classify_lyra_mdns


def name(*labels):
    return b"".join(bytes([len(label)]) + label for label in labels) + b"\0"


SERVICE = name(b"_lyra-mdns", b"_udp", b"local")
INSTANCE = b"\x07private" + SERVICE
OTHER = name(b"_other", b"_udp", b"local")


def pointer(offset):
    return struct.pack("!H", 0xC000 | offset)


def question(owner=SERVICE, kind=12, qclass=1):
    return owner + struct.pack("!HH", kind, qclass)


def record(owner=SERVICE, kind=12, value=INSTANCE, ttl=120, rrclass=1):
    return owner + struct.pack("!HHIH", kind, rrclass, ttl, len(value)) + value


def packet(questions=(), answers=(), authority=(), additional=(), flags=0x8400):
    sections = questions, answers, authority, additional
    return struct.pack("!6H", 0, flags, *map(len, sections)) + b"".join(
        item for section in sections for item in section
    )


class LyraDiscoveryTests(unittest.TestCase):
    def test_multicast_groups(self):
        self.assertEqual((MDNS_IPV4, MDNS_IPV6, MDNS_PORT), ("224.0.0.251", "ff02::fb", 5353))

    def test_browse_and_resolve_queries_including_unicast_bit(self):
        for item in (question(), question(SERVICE.upper(), 255, 0x8001),
                     question(INSTANCE, 16), question(INSTANCE, 33)):
            data = packet(questions=[question(OTHER), item], flags=0)
            self.assertEqual(classify_lyra_mdns(data), "query")
        for item in (question(OTHER), question(SERVICE, 1), question(SERVICE, 12, 3),
                     question(name(b"prefix_lyra-mdns", b"_udp", b"local")),
                     question(name(b"_lyra-mdns", b"_udp", b"local", b"other"))):
            self.assertIsNone(classify_lyra_mdns(packet(questions=[item], flags=0)))

    def test_response_with_compressed_ptr_srv_txt_and_cache_flush(self):
        ptr = record(value=b"\x07private" + pointer(12))
        owner = pointer(12 + len(SERVICE) + 10)
        srv = record(owner, 33, struct.pack("!3H", 0, 0, 1234) + name(b"host", b"local"))
        txt = record(owner, 16, b"\x08id=fake1\x03a=b", rrclass=0x8001)
        data = packet(answers=[ptr], additional=[srv, txt])
        self.assertEqual(classify_lyra_mdns(data), "advertisement")
        for end in range(len(data)):
            self.assertIsNone(classify_lyra_mdns(data[:end]), end)

    def test_cname_registers_suffixes_without_advertising_a_service(self):
        self.assertIsNone(classify_lyra_mdns(packet(answers=[record(kind=5)])))
        ptr = record()
        local = 12 + len(SERVICE) - len(name(b'local'))
        prefix = b'\x04host'
        target = prefix + b'\x03lab' + pointer(local)
        alias = record(name(b'alias', b'local'), 5, target)
        start = len(packet(answers=[ptr], authority=[alias])) - len(target)
        address = record(prefix + pointer(start + len(prefix)), 28, bytes(16))
        wire = packet(answers=[ptr], authority=[alias], additional=[address])
        self.assertEqual(classify_lyra_mdns(wire), 'advertisement')

    def test_cname_pointer_counts_expanded_name_toward_255_byte_limit(self):
        target = name(*[b'x' * 63] * 3, b'y' * 59)  # 253 bytes including root
        answers = [record(), record(name(b'alias', b'local'), 5, target)]
        suffix = pointer(len(packet(answers=answers)) - len(target))
        for prefix, expected in ((b'\x01a', 'advertisement'), (b'\x02ab', None)):
            address = record(prefix + suffix, 1, bytes(4))
            self.assertEqual(classify_lyra_mdns(packet(answers=answers, additional=[address])), expected)

    def test_cname_requires_one_complete_name_and_known_label_starts(self):
        ptr = record()
        owner = name(b'alias', b'local')
        start = len(packet(answers=[ptr, record(owner, 5, b'')]))
        for target in (b'', b'\x01x', name(b'host') + b'\0', pointer(0),
                       pointer(start), pointer(start + 2), name(*[b'x' * 63] * 4)):
            with self.subTest(target=target):
                wire = packet(answers=[ptr, record(owner, 5, target)], additional=[record()])
                self.assertIsNone(classify_lyra_mdns(wire))
        # Both offsets would look like valid names if decoded in isolation.
        for kind, value, offset in ((5, name(b'x\0y'), start + 2), (1, b'\x02ab\0', start)):
            address = record(pointer(offset), 1, bytes(4))
            wire = packet(answers=[ptr, record(owner, kind, value)], additional=[address])
            self.assertIsNone(classify_lyra_mdns(wire))

    def test_only_live_answers_and_additional_records_count(self):
        for item in (record(), record(INSTANCE, 16, b"\0"),
                     record(INSTANCE, 33, bytes(6) + name(b"private", b"local"))):
            self.assertEqual(classify_lyra_mdns(packet(answers=[item])), "advertisement")
            self.assertEqual(classify_lyra_mdns(packet(additional=[item])), "advertisement")
            self.assertIsNone(classify_lyra_mdns(packet(authority=[item])))
        for item in (record(ttl=0), record(rrclass=3), record(value=OTHER),
                     record(OTHER), record(OTHER, 16, SERVICE), record(INSTANCE, 1, bytes(4))):
            self.assertIsNone(classify_lyra_mdns(packet(answers=[item])))

    def test_known_answers_probes_and_echoed_question_are_not_advertisements(self):
        self.assertEqual(classify_lyra_mdns(packet([question()], [record()], flags=0)), "query")
        self.assertIsNone(classify_lyra_mdns(packet([question(OTHER)], [record()], flags=0)))
        self.assertIsNone(classify_lyra_mdns(packet(authority=[record()], flags=0)))
        self.assertIsNone(classify_lyra_mdns(packet(questions=[question()])))

    def test_bad_lengths_offsets_and_cycles_fail_closed(self):
        for bad_name in (pointer(12), pointer(13), pointer(0), pointer(0x3fff),
                         b"\x40" + bytes(64) + SERVICE, name(*[b"x" * 63] * 4)):
            self.assertIsNone(classify_lyra_mdns(packet([question(bad_name)], flags=0)))
        for item in (record(value=INSTANCE + b"\0"), record(INSTANCE, 16, b"\x06bad"),
                     record(INSTANCE, 33, bytes(5)), record(pointer(13))):
            self.assertIsNone(classify_lyra_mdns(packet(answers=[record(), item])))
        for data in (None, "private", bytes(9001), packet(answers=[record()], flags=0x8403),
                     packet(answers=[record()]) + b"\0", bytes.fromhex("00000000ffffffffffffffff")):
            self.assertIsNone(classify_lyra_mdns(data))


class AppleLayoutTests(unittest.TestCase):
    def test_check_byte_covers_full_utf8_name_and_limits_uuid_to_14_bytes(self):
        from lyra_discovery import XIAOMI_UUID, classify_xiaomi_ble
        short = '01020304-0506-0708-0900-00000000f04c'
        split = '01020304-0506-0708-090a-0b0c0d0ee025'
        for uuid, name in [(short, 'Lab'), (short.replace('f04c', 'b44c'), '米'), (split, 'EBES')]:
            self.assertEqual('ble_lyra_uuid_name', classify_xiaomi_ble([XIAOMI_UUID, uuid], {}, name))
        for uuid, name in [(short, 'LAB'), (short.replace('f04c','f07c'), 'Lab'),
                           (short.replace('f04c','f04e'), 'Lab'), (split, 'EBeS')]:
            self.assertEqual('ble_xiaomi_fc66', classify_xiaomi_ble([XIAOMI_UUID, uuid], {}, name))

    def test_other_service_and_manufacturer_branches_take_priority(self):
        from lyra_discovery import XIAOMI_UUID, classify_xiaomi_ble
        ids = [XIAOMI_UUID, '01020304-0506-0708-0900-000000000048']
        fcc0 = '0000fcc0-0000-1000-8000-00805f9b34fb'
        for data, maker in [({fcc0: b''}, {}), ({}, {0x038f: b'other'})]:
            self.assertEqual('ble_xiaomi_fc66', classify_xiaomi_ble(ids, data, 'Lab', maker))
        self.assertEqual('ble_lyra_uuid_name', classify_xiaomi_ble(ids, {}, 'Lab', {0x004c: b'other'}))

    def test_xiaomi_mac_shapes(self):
        from lyra_discovery import XIAOMI_UUID, classify_xiaomi_ble
        marker = XIAOMI_UUID
        short = '01020304-0506-0708-0900-000000000048'
        split = '01020304-0506-0708-090a-0b0c0d0e0f21'
        for uuids, name in (([marker, short], 'Lab'), ([short.upper(), marker.upper()], '米'),
                            ([marker, split], 'EBES'), ([split, marker], 'AQ==')):
            self.assertEqual('ble_lyra_uuid_name', classify_xiaomi_ble(uuids, {}, name))
        for uuids, name in (([marker, short], '😀a'), ([marker, short], 'abc\x00'),
                            ([marker, short], '\ud800'), ([marker, split], 'E'), ([marker, split], 'AB=='),
                            ([marker, split], '!!!?'), ([marker, split], 'EBESx'),
                            ([marker, short.replace('48', '08')], 'Lab'),
                            ([marker, short.replace('48', '80')], 'Lab'),
                            ([marker, short.replace('48', '22')], 'Lab'),
                            ([marker, marker], 'Lab'), ([marker, short, split], 'Lab'),
                            ([marker, None], None), ([marker, 'z'*36], 'Lab')):
            self.assertEqual('ble_xiaomi_fc66', classify_xiaomi_ble(uuids, {}, name))
        self.assertEqual('ble_xiaomi_fc66_data', classify_xiaomi_ble([marker], {marker:b'opaque'}, None))
        self.assertEqual('ble_xiaomi_fc66_data', classify_xiaomi_ble([], {marker:b'opaque'}, None))
        self.assertIsNone(classify_xiaomi_ble([], {marker:b''}, None))
        self.assertIsNone(classify_xiaomi_ble([short], {}, 'Lab'))


class LyraTXTTests(unittest.TestCase):
    fields = [b'AppData='+b'X'*192, b'AppData=YQ==', b'MediumType=4', b'CH=2', b'TS=3']

    def txt(self, items, **options):
        value = b''.join(bytes([len(item)])+item for item in items)
        return record(INSTANCE, 16, value, **options)

    def test_single_record_with_repeated_appdata(self):
        txt = self.txt(self.fields)
        for values in ((txt,record()), (record(),txt)):
            self.assertEqual(classify_lyra_mdns(packet(answers=values)), 'txt')
        self.assertEqual(classify_lyra_mdns(packet(additional=[txt])), 'txt')
        self.assertIsNone(classify_lyra_mdns(packet(answers=[txt],flags=0)))
        self.assertIsNone(classify_lyra_mdns(packet(authority=[txt])))
        self.assertIsNone(classify_lyra_mdns(packet(answers=[self.txt(self.fields,ttl=0)])))

    def test_keys_must_be_distinct_complete_and_in_one_record(self):
        a,b = self.fields[:2], self.fields[2:]
        for entries in ([self.txt(a), self.txt(b)], [self.txt([b'XAppData=x', *b])],
                        [self.txt([b'AppData=', *b])], [self.txt([b'AppData=CH=1', *b[::2]])]):
            self.assertEqual(classify_lyra_mdns(packet(answers=entries)), 'advertisement')
        self.assertIsNone(classify_lyra_mdns(packet(answers=[self.txt(self.fields)])[:-1]))
