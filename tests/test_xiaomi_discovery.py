# SPDX-License-Identifier: GPL-3.0-only
"""Xiaomi discovery checks. No account data, advertising or network."""

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "build/lightweight-13907/MiConnect.apk"
sys.path.insert(0, str(ROOT / "scripts/research/xiaomi-lyra-route"))
try:
    from mishare_route import BASIC, WLAN, BLE, BLE_APPLE, MDNS, P2P, MAC, first_update, mac_channels
    from xiaomi_discovery import Match, SCAN, MDNS_INTERFACES, check_android, contributes, update_media, verify
    from xiaomi_fixture import HEADER, MACBOOK, advertisements
finally:
    sys.path.pop(0)


class MiConnectDiscovery(unittest.TestCase):
    def test_ordinary_request_does_not_require_matched_accounts(self):
        for medium in (BLE, MDNS, BLE_APPLE):
            self.assertTrue(contributes(medium, observed=SCAN))
            self.assertFalse(contributes(medium, observed=SCAN ^ medium))
        self.assertFalse(contributes(128, observed=128))
        self.assertFalse(contributes(0, observed=SCAN))

    def test_only_an_enabled_condition_can_contribute_to_a_restricted_request(self):
        self.assertFalse(contributes(MDNS, observed=MDNS, required=Match.ACCOUNT))
        for required in Match:
            for matched in Match:
                self.assertEqual(contributes(MDNS, observed=MDNS, required=required, matched=matched),
                                 required == matched)
        self.assertTrue(contributes(BLE, observed=BLE, required=Match.ACCOUNT | Match.GROUP,
                                    matched=Match.GROUP))
        self.assertFalse(contributes(BLE, observed=MDNS, required=Match.ACCOUNT, matched=Match.ACCOUNT))

    def test_linking_depends_on_the_normalized_header_before_account_filtering(self):
        # Assume both services were accepted and the BLE candidate is the selected peer.
        for different, expected in ((False, WLAN), (True, BASIC)):
            pair = advertisements(different_id=different).compare()
            usable = sum(medium for medium in (BLE_APPLE, MDNS)
                         if contributes(medium, observed=pair.ble_candidate_medium))
            self.assertEqual(first_update(MACBOOK, usable), "forward")
            self.assertEqual(first_update(MACBOOK, usable, xiaomi_only=True), "xiaomi_only")
            self.assertEqual(mac_channels(MACBOOK, usable), (expected,))

    def test_unknown_sample_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Unknown SDK sample"):
            verify(bytes(64))

    @unittest.skipUnless(SAMPLE.is_file(), "MiConnect sample unavailable")
    def test_pinned_android_discovery_branches(self):
        self.assertEqual(check_android(SAMPLE), 512)


class MiConnectUpdates(unittest.TestCase):
    def test_model_and_media_sequence_matches_android_callback_fixture(self):
        for model in MAC:
            header = HEADER[:2] + bytes([model]) + HEADER[3:]
            current = 0
            sequence = ((BLE_APPLE, False), (MDNS, False), (BLE, False), (BLE, True),
                        (BLE_APPLE, False), (MDNS, True), (BLE_APPLE, True))
            masks = []
            for medium, removed in sequence:
                current = update_media(header, current, header, medium, removed=removed)
                masks.append(current)
            self.assertEqual(masks, [0x20000, 0x20004, 0x20006, 4, 0x20004, 0x20000, 0])
            self.assertEqual([mac_channels(model, m) for m in masks],
                             [(BASIC,), (WLAN,), (WLAN,), (WLAN,), (WLAN,), (BASIC,), ()])

    def test_each_removal_including_both_ble_kinds(self):
        for current in (0, BLE, MDNS, 6, BLE_APPLE, 0x20002, 0x20004, SCAN):
            for removed in (BLE, BLE_APPLE, MDNS):
                expected = current & (0x20002 if removed == MDNS else MDNS)
                after = update_media(HEADER, current, HEADER, removed, removed=True)
                self.assertEqual(after, expected)
                self.assertEqual(update_media(HEADER, after, HEADER, removed, removed=True), expected)

    def test_other_peer_wrong_model_and_self_do_not_change_selected_peer(self):
        for other in (HEADER[:-1], HEADER[:-1] + b"!", HEADER[:2] + b"\x10" + HEADER[3:]):
            self.assertEqual(update_media(HEADER, BLE, other, MDNS), BLE)
            self.assertEqual(update_media(HEADER, SCAN, other, MDNS, removed=True), SCAN)
        self.assertEqual(update_media(HEADER, 0, HEADER, BLE_APPLE, local_id=HEADER[3:]), 0)
        for invalid in (0, 6, -1, 128):
            with self.assertRaises(ValueError):
                update_media(HEADER, 0, HEADER, invalid)

    def test_mdns_interface_and_disabled_mask_are_independent_of_discovery_type(self):
        self.assertIn(b"MediumType=128", advertisements().txt_record())
        for local in MDNS_INTERFACES:
            self.assertEqual(update_media(HEADER, BLE, HEADER, MDNS, interface=local), 6)
            self.assertEqual(update_media(HEADER, BLE, HEADER, MDNS,
                                          interface=local, disabled=local | MDNS), BLE)
        for local in (0, MDNS, BLE_APPLE, 128 | 32):
            self.assertEqual(update_media(HEADER, BLE, HEADER, MDNS, interface=local), BLE)

    def test_channel_choice_depends_on_the_device_object_at_each_stage(self):
        self.assertEqual(mac_channels(14, BLE_APPLE, advanced_medium=SCAN), (BASIC,))
        self.assertEqual(mac_channels(14, BLE_APPLE, advanced_medium=SCAN, reject_reason=1), (BASIC,))
        self.assertEqual(mac_channels(14, BLE_APPLE, advanced_medium=SCAN, reject_reason=0), (BASIC, WLAN))
        self.assertEqual(mac_channels(14, BLE_APPLE, advanced_medium=0, reject_reason=0), (BASIC,))
        self.assertEqual(mac_channels(14, SCAN, advanced_medium=BLE_APPLE), (P2P,))
        self.assertEqual(mac_channels(14, SCAN, advanced_medium=0), ())
        self.assertEqual(mac_channels(14, -1), ())
        self.assertEqual(mac_channels(14, BLE, reject_reason=0, advanced_medium=-1), (BASIC,))
