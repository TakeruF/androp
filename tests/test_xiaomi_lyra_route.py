# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors

"""Synthetic post-NetBus events. The optional APK never runs."""

from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "build/lightweight-13907/MiShare.apk"
sys.path.insert(0, str(ROOT / "scripts/research/xiaomi-lyra-route"))
try:
    import mishare_route as route
finally:
    sys.path.pop(0)


class MiShareRouteTests(unittest.TestCase):
    def test_first_event_has_no_cached_turbo_flag(self):
        for device_type in (1, 2):
            self.assertEqual(route.first_update(device_type, 4), "await_discovery_data")
        for device_type in range(11, 18):
            self.assertEqual(route.first_update(device_type, 4), "forward")
        self.assertEqual(route.first_update(4, 0), "forward")
        self.assertEqual(route.first_update(21, 2), "unsupported_medium")
        self.assertEqual(route.first_update(21, 4), "forward")
        self.assertEqual(route.first_update(3, 4), "unsupported_type")

    def test_feature_and_caller_filters(self):
        self.assertEqual(route.first_update(14, 4, lyra_scan=False), "scan_disabled")
        self.assertEqual(route.first_update(14, 4, xiaomi_only=True), "xiaomi_only")
        self.assertEqual(route.first_update(21, 4, xiaomi_only=True), "xiaomi_only")
        self.assertEqual(route.first_update(4, 4, xiaomi_only=True), "forward")

    def test_ble_only_requires_approval_for_advanced_channel(self):
        for device_type in range(13, 18):
            for medium in (2, 0x20000, 0x20002):
                with self.subTest(device_type=device_type, medium=medium):
                    for reason in (None, 1, 2):
                        self.assertEqual(route.mac_channels(device_type, medium, reject_reason=reason),
                                         (route.BASIC,))
                    self.assertEqual(route.mac_channels(device_type, medium, reject_reason=0),
                                     (route.BASIC, route.P2P))

    def test_mdns_opens_wlan_before_approval(self):
        for device_type in range(13, 18):
            for medium in (4, 6, 0x20004, 0x20006):
                for reason in (None, 0, 1):
                    self.assertEqual(route.mac_channels(device_type, medium, reject_reason=reason),
                                     (route.WLAN,))

    def test_extra_medium_is_not_ble_only(self):
        self.assertEqual(route.mac_channels(14, 0x20008), (route.WLAN,))
        for medium in (0, 1, 8, 32, 128):
            self.assertEqual(route.mac_channels(14, medium), ())

    def test_no_mac_predictions_for_other_device_types(self):
        for device_type in (0, 1, 2, 4, 11, 12, 18, 21):
            self.assertEqual(route.mac_channels(device_type, 0x20006, reject_reason=0), ())

    def test_reject_unknown_sample(self):
        with tempfile.TemporaryDirectory() as folder:
            apk = Path(folder) / "other.apk"
            with zipfile.ZipFile(apk, "w") as archive:
                archive.writestr("classes.dex", b"unknown")
            with self.assertRaisesRegex(ValueError, "size"):
                route.check_apk(apk)

    @unittest.skipUnless(SAMPLE.is_file(), "local MiShare 5.5.0 sample unavailable")
    def test_local_sample_matches_model_constants(self):
        route.check_apk(SAMPLE)


class MacCandidateTests(unittest.TestCase):
    BLE = bytes.fromhex("00 00 0e 01 02 03 04")

    def assert_inconclusive(self, header):
        for pair in ((self.BLE, header), (header, self.BLE)):
            result = route.compare_mac_headers(*pair)
            self.assertEqual(result.relation, "inconclusive")
            self.assertIsNone(result.ble_candidate_medium)

    def test_same_key_combines_media_across_different_flags(self):
        for model in range(13, 18):
            ble = bytes([0, 0, model]) + self.BLE[3:]
            mdns = bytes([4, 7, model]) + self.BLE[3:]
            comparison = route.compare_mac_headers(ble, mdns)
            self.assertEqual(comparison.relation, "same_id")
            self.assertEqual(comparison.ble_candidate_medium, 0x20004)
            self.assertEqual(route.mac_channels(model, comparison.ble_candidate_medium), (route.WLAN,))

    def test_different_ids_never_move_the_ble_peer_to_wlan(self):
        for position in range(3, 7):
            other = bytearray(self.BLE)
            other[position] ^= 0x80
            comparison = route.compare_mac_headers(self.BLE, bytes(other))
            self.assertEqual(comparison.relation, "different_ids")
            self.assertEqual(comparison.ble_candidate_medium, 0x20000)
            self.assertEqual(route.mac_channels(14, comparison.ble_candidate_medium), (route.BASIC,))

    def test_reversed_id_bytes_and_type_conflicts(self):
        other = self.BLE[:3] + self.BLE[3:][::-1]
        self.assertEqual(route.compare_mac_headers(self.BLE, other).relation, "different_ids")
        self.assert_inconclusive(bytes.fromhex("00 00 10 01 02 03 04"))

    def test_malformed_missing_and_raw_uuid_are_inconclusive(self):
        for length in range(7):
            self.assert_inconclusive(self.BLE[:length])
        self.assert_inconclusive(None)
        self.assert_inconclusive(self.BLE + b"\x00" * 9)

    def test_no_decision_on_command_zero_id_or_non_mac(self):
        self.assert_inconclusive(bytes.fromhex("00 80 0e 01 02 03 04"))
        self.assert_inconclusive(bytes.fromhex("00 00 0e 00 00 00 00"))
        self.assert_inconclusive(bytes.fromhex("00 00 0c 01 02 03 04"))
