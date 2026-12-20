# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic MiConnect declarations and the ordinary picker on a virtual clock."""
import sys
import unittest
from unittest.mock import patch

if __package__:
    from .test_lyra_apple import MI, txt
    from .test_lyra_discovery import INSTANCE, name, packet, pointer, question, record
    from .test_lyra_final_query import Replay, V4, V6, publication, sender
    from .test_lyra_wlan import BITMAP, CONNECT, response
else:
    from test_lyra_apple import MI, txt
    from test_lyra_discovery import INSTANCE, name, packet, pointer, question, record
    from test_lyra_final_query import Replay, V4, V6, publication, sender
    from test_lyra_wlan import BITMAP, CONNECT, response
import lyra_discovery as mdns


HINT = 'lan_lyra_legacy_share_hint'
APPS = b'apps=[1]'
DATA = b'appsData=AA=='


def legacy(*fields, owner=MI, **options):
    return txt(*(fields or (APPS, DATA)), owner=owner, **options)


def inspect(wire, *, detailed=True, picker=True):
    facts = []
    result = mdns.classify_lyra_mdns(wire, detailed=detailed, picker=picker, on_detail=facts.append)
    return result, facts


class LegacyHintTests(unittest.TestCase):
    def test_public_apps_list_is_only_a_detail_even_without_a_modern_match(self):
        for apps in (b'[1]', b'[1, 16381]', b'[16381,1]', b'[0, 1, 2147483647]'):
            item = legacy(b'version=1', b'name=fixture', b'dev=1', b'commonData=0',
                          b'apps=' + apps, DATA, ttl=1)
            wire = packet(answers=[item])
            with patch.object(mdns.base64, 'b64decode', side_effect=AssertionError):
                self.assertEqual(inspect(wire), (None, [HINT]))

    def test_candidate_and_passive_paths_never_parse_apps(self):
        wire = packet(answers=[legacy()])
        with patch.object(mdns, '_has_share_app', side_effect=AssertionError):
            self.assertIsNone(mdns.lyra_wlan_update(wire))
            self.assertIsNone(mdns.lyra_wlan_candidate(wire))
            self.assertIsNone(mdns.lyra_wlan_withdrawal(packet(answers=[legacy(ttl=0)])))
            self.assertIsNone(mdns.classify_lyra_mdns(wire, detailed=True, picker=True))
            self.assertEqual(inspect(wire, detailed=False), (None, []))
            self.assertEqual(inspect(wire, picker=False), (None, []))

    def test_remote_only_or_invalid_array_is_silent_even_after_a_valid_first_item(self):
        for apps in (b'[16381]', b'[11, 21, 101]', b'[]', b'1', b'[1', b'[1]x', b'[1]\0',
                     b'[01]', b'[+1]', b'[-1]', b'[1.0]', b'[1e0]', b'["1"]', b'[true]',
                     b'[1,]', b'[,1]', b'[1,,2]', b'[1, 2x]', b'[1, null]', b'[[1]]',
                     b'[1, 2147483648]', b'[1, ' + b'9' * 220 + b']', b'[1, \xff]'):
            with self.subTest(apps=apps):
                self.assertEqual(inspect(packet(answers=[legacy(b'apps=' + apps, DATA)])), (None, []))

    def test_incomplete_duplicate_and_mixed_layouts(self):
        for fields in ((APPS,), (DATA,), (APPS, b'appsData='), (b'apps', DATA),
                       (b'appsData=[1]', b'as=[1]'), (APPS, b'AppData=AA=='),
                       *((APPS, DATA, extra) for extra in (
                           APPS, b'APPS', b'Apps=[16381]', DATA, b'APPSDATA', b'AppData',
                           b'appdata=', b'MediumType', b'mediumtype=128'))):
            for order in (fields, fields[::-1]):
                self.assertEqual(inspect(packet(answers=[legacy(*order)])), (None, []))
        # Neither a service instance label nor an SRV port can fill in a missing field.
        owner = name(b'{"as":"[1]"}', b'_mi-connect', b'_udp', b'local')
        srv = record(owner, 33, bytes(4) + (56666).to_bytes(2, 'big') + name(b'host', b'local'))
        wire = packet(answers=[srv, legacy(DATA, owner=owner)])
        self.assertEqual(inspect(wire), (None, []))
        self.assertIsNone(mdns.lyra_wlan_update(wire))

    def test_only_one_live_mi_connect_udp_instance_txt_can_supply_both_fields(self):
        for owner in (INSTANCE, name(b'lab', b'_other', b'_udp', b'local'),
                      name(b'lab', b'_airplay', b'_tcp', b'local'), name(b'_mi-connect', b'_udp', b'local'),
                      name(b'lab', b'_mi-connect', b'_tcp', b'local'),
                      b'\x01x' + MI, name(b'lab', b'_mi-connect', b'_udp', b'else')):
            self.assertEqual(inspect(packet(answers=[legacy(owner=owner)]))[1], [])
        for other in (MI, MI.replace(b'lab', b'new'), INSTANCE):
            a, b = legacy(APPS), legacy(DATA, owner=other)
            for wire in (packet(answers=[a]), packet(answers=[b]), packet(answers=[a, b]),
                         packet(answers=[b], additional=[a])):
                self.assertEqual(inspect(wire)[1], [])
                self.assertIsNone(mdns.lyra_wlan_update(wire))
        for wire in (packet(answers=[legacy(ttl=0)]), packet(answers=[legacy(rrclass=3)]),
                     packet(authority=[legacy()]), packet(answers=[legacy()], flags=0),
                     packet(answers=[legacy()], flags=0x8600), packet(answers=[legacy()], flags=0x8401)):
            self.assertEqual(inspect(wire), (None, []))
            self.assertIsNone(mdns.lyra_wlan_update(wire))

    def test_complete_datagram_compression_and_wire_limits(self):
        item = legacy(b'APPSDATA=opaque', b'Apps=[1]', owner=pointer(12), rrclass=0x8001)
        wire = packet(questions=[question(MI.upper(), 16)], additional=[item, item])
        self.assertEqual(inspect(wire), (None, [HINT]))
        for end in range(len(wire)):
            self.assertEqual(inspect(wire[:end]), (None, []), end)
        self.assertEqual(inspect(wire + b'\0'), (None, []))
        for bad in (record(MI, 16, b'\x05bad'), legacy(owner=pointer(13)), record(kind=5, value=b'')):
            self.assertEqual(inspect(packet(answers=[legacy(), bad])), (None, []))
        for size in (9000, 9001):
            padding = size - len(packet(answers=[legacy(), record(b'\0', 65280, b'')]))
            wire = packet(answers=[legacy(), record(b'\0', 65280, bytes(padding))])
            self.assertEqual(inspect(wire), (None, [HINT] if size == 9000 else []))

    def test_largest_txt_string_is_checked_to_the_end_without_joining_fragments(self):
        field = b'apps=[22, ' + b'2, ' * 81 + b'1]'
        self.assertEqual(len(field), 255)
        self.assertEqual(inspect(packet(answers=[legacy(field, DATA)])), (None, [HINT]))
        for fields in ((field[:-1], b']', DATA), (field[:-2], b'apps=1]', DATA)):
            self.assertEqual(inspect(packet(answers=[legacy(*fields)])), (None, []))

    def test_modern_ranking_and_strict_candidate_checks_remain_independent(self):
        modern = response(BITMAP, CONNECT, owner=MI)
        hybrid = response(BITMAP, CONNECT, owner=MI, medium=(APPS, DATA, b'MediumType=128'))
        for item in (modern, hybrid):
            wire = packet(answers=[item])
            self.assertEqual(inspect(wire), ('share_wlan', ['lan_lyra_txt_mi']))
            self.assertEqual(mdns.lyra_wlan_candidate(wire).port, 0x1234)
        for a, b in ((modern, legacy()), (legacy(), modern)):
            wire = packet(answers=[a], additional=[b])
            self.assertEqual(inspect(wire), ('share_wlan', [HINT, 'lan_lyra_txt_mi']))
            self.assertIsNone(mdns.lyra_wlan_update(wire))
            self.assertEqual(inspect(packet(answers=[a, b]) + b'\0'), (None, []))

    def test_ordinary_picker_same_queries_deadline_and_empty_rows(self):
        wire = packet(answers=[legacy()])
        for link in (V4, V6):
            baseline, run = Replay((link,)), Replay((link,))
            baseline.run()
            for t in (115, 116):
                run.inject(t, wire, link, sender(link, 5353))
            self.assertEqual(run.run(), [])
            self.assertEqual((run.sent, run.now, run.changes), (baseline.sent, 120, []))
            self.assertCountEqual(run.codes, [*baseline.codes, HINT])

    def test_wrong_source_or_regular_build_is_silent(self):
        for link, source, beta in ((V4, sender(V4, 56666), True), (V4, ('10.3.0.8', 5353), True),
                                   (V6, ('fe80::8', 5353, 0, 13), True), (V4, sender(V4, 5353), False)):
            run = Replay((link,), beta=beta, lyra_only=beta)
            run.inject(15, packet(answers=[legacy()]), link, source)
            self.assertEqual(run.run(), [])
            self.assertNotIn(HINT, run.codes)

    def test_hint_does_not_cancel_or_trigger_the_final_modern_query(self):
        baseline, run = Replay(), Replay()
        for replay in (baseline, run):
            replay.inject(115, publication())
        run.inject(118, packet(answers=[legacy()]), source=sender(V4, 5353))
        self.assertEqual([row.port for row in run.run()], [row.port for row in baseline.run()])
        self.assertEqual((run.sent, run.now, run.changes), (baseline.sent, 120, [119.05]))
        self.assertCountEqual(run.codes, [*baseline.codes, HINT])


if __name__ == '__main__':
    def offline(event, args):
        if event.startswith(('socket.', 'subprocess.', 'os.exec', 'os.spawn', 'os.posix_spawn', 'os.system')):
            raise AssertionError(event)

    sys.addaudithook(offline)
    unittest.main()
