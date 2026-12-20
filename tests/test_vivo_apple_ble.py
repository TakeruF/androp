# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic ConnBase observations. No discovery, GATT or network traffic."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from vivo_apple import classify_vivo_apple_ble


def frame():
    return bytearray(b'\x85\x60' b'12abCF' b'\x10\x04' b'\x06Device' b'\x04' + bytes(5) + b'\x01')


class VivoAppleBLE(unittest.TestCase):
    def test_switch_can_be_off_with_the_same_service_bitmap(self):
        data = frame()
        self.assertEqual(classify_vivo_apple_ble({2103: data}), 'ble_vivo_apple_on')
        data[23] = 0
        self.assertEqual(classify_vivo_apple_ble({2103: bytes(data)}), 'ble_vivo_apple_off')

    def test_combined_response_does_not_change_result_or_return_values(self):
        data = frame()
        data[1] |= 1
        data[10] = 16
        data[17] = 7
        data[18:22] = b'test'
        data[23] = 3
        response = b'\x7f\x00\x00\x01' b'other-name'
        self.assertEqual(classify_vivo_apple_ble({2103: data + response}), 'ble_vivo_apple_on')
        data[23] = 6
        self.assertEqual(classify_vivo_apple_ble({2103: data + response}), 'ble_vivo_apple_off')

    def test_connbase_3111_shake_and_transfer_scene_keep_the_original_switch(self):
        for length in (24, 38):
            packet = frame() + bytes(length - 24)
            for flags in range(256):
                with self.subTest(length=length, flags=flags):
                    packet[23] = flags
                    valid = flags < 16 or 24 <= flags < 32
                    label = 'ble_vivo_apple_on' if flags & 1 else 'ble_vivo_apple_off'
                    self.assertEqual(classify_vivo_apple_ble({2103: packet}), label if valid else None)
            packet[23] = 25
            packet[9] = 0
            self.assertIsNone(classify_vivo_apple_ble({2103: packet}))

    def test_other_services_or_malformed_frames_are_not_apple_share(self):
        for offset, byte in [(0, 0x84), (0, 0x05), (1, 0x62), (5, 0), (9, 0xfb),
                             (10, 17), (17, 8), (23, 17), (23, 33)]:
            with self.subTest(offset=offset, value=byte):
                data = frame()
                data[offset] = byte
                self.assertIsNone(classify_vivo_apple_ble({2103: data}))

    def test_wrong_company_response_alone_and_ambiguous_lengths_are_ignored(self):
        data = frame()
        for packet in [None, {}, [], {2104: data}, {'2103': data}, {2103: 'x' * 24},
                       {2103: None}, {2103: data[:14]}, {2103: data[:-1]},
                       {2103: data + b'x'}, {2103: data + data}]:
            self.assertIsNone(classify_vivo_apple_ble(packet))
