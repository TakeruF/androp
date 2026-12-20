# SPDX-License-Identifier: GPL-3.0-only
"""Offline cross-checks for MiVersions in the isolated Android fixture."""
import hashlib
from pathlib import Path
import struct
import sys
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
RESEARCH = ROOT / "scripts/research"
CODEC = RESEARCH / "virtual-union/codec"
sys.path[:0] = [str(RESEARCH), str(RESEARCH / "xiaomi-lyra-route")]
try:
    from batch_fixture import batch
    from mishare_route import BASIC, BLE_APPLE, MAC, MDNS, P2P, WLAN, DEX_SHA256
    import xiaomi_fixture as wire
    from xiaomi_discovery import DiscoveryReplay
finally:
    del sys.path[:2]


class MiVersionsTests(unittest.TestCase):
    def test_folder_and_repeated_file_info_match_all_three_android_codecs(self):
        # Derive the same metadata from actual in-memory archive and text
        # contents. The Java probe also builds both requests via OEM setters.
        files = batch()
        self.assertEqual([name for name, _ in files], ["日本語.txt", "中文.txt", "資料 文件夹.zip"])
        entries = []
        for (name, content), index in zip(files, (9, 10, 8)):
            entries.append((5, wire._fields(
                (1, name), (2, len(content)), (3, f"00000000-0000-4000-8000-{index:012d}"),
                (4, hashlib.sha256(content).hexdigest()),
                (5, "application/octet-stream" if index == 8 else "text/plain"),
            )))
        java = (CODEC / "MiFileSend.java").read_text()
        for items, size in ((entries[-1:], 208), (entries, 477)):
            packet = wire.FOLDER.message(1, (2, "Lab"), (3, wire.FOLDER.job), *items)
            if len(items) == 1:
                self.assertEqual(packet, wire.FOLDER.offer)
            self.assertEqual(len(packet), size)
            self.assertIn(hashlib.sha256(packet).hexdigest(), java)
            self.assertNotIn(hashlib.sha256(packet[:-1]).hexdigest(), java)

    def test_selection_before_and_after_update_uses_different_snapshot(self):
        # Identical CHANGED sequence to MiVersions. Normalize removed media
        # before applying a new value to the discovery map.
        for model in MAC:
            key = bytes((0, 0, model, 1, 2, 3, 4))
            peers = DiscoveryReplay(key)
            self.assertIsNone(peers.select())
            peers.update(key, BLE_APPLE)
            first = peers.select()
            peers.update(key[:-1] + b"!", MDNS)
            self.assertIs(peers.select(), first)
            peers.update(key, MDNS)
            both = peers.select()
            self.assertEqual(first.channels(), (BASIC,))
            self.assertEqual(first.channels(reject_reason=0), (BASIC, P2P))
            self.assertEqual(first.channels(reject_reason=1), (BASIC,))
            self.assertEqual(both.channels(), (WLAN,))
            peers.update(key, MDNS, removed=True)
            back = peers.select()
            self.assertEqual((first.mask, both.mask, back.mask), (0x20000, 0x20004, 0x20000))
            self.assertEqual(back.channels(reject_reason=0), (BASIC, P2P))
            self.assertEqual(both.channels(), (WLAN,))
            peers.update(key, BLE_APPLE, removed=True)
            self.assertIsNone(peers.select())

    def test_legacy_selection_keeps_10_second_channel_creation_timeout(self):
        for version in ("4.0.7.global", "4.1.1"):
            peers = DiscoveryReplay(wire.HEADER, version)
            peers.update(wire.HEADER, BLE_APPLE)
            selected = peers.select()
            peers.update(wire.HEADER, MDNS)
            self.assertEqual([(c.medium, c.timeout_ms) for c in selected.channels(reject_reason=0)],
                             [(0, 10000), (32, 10000)])
            self.assertEqual([(c.medium, c.timeout_ms) for c in peers.select().channels()], [(128, 10000)])

    def test_unrecognized_headers_and_versions_are_not_replayed(self):
        with self.assertRaises(ValueError):
            DiscoveryReplay(bytes(7))
        with self.assertRaises(ValueError):
            DiscoveryReplay(wire.HEADER, "unknown")

    def check_dex(self, path, digest, size, gate, cache_put, selection, channel):
        apk = ROOT / "build" / path
        if not apk.is_file():
            self.skipTest("local signed MiShare sample unavailable")
        with zipfile.ZipFile(apk) as archive:
            self.assertEqual(archive.getinfo("classes.dex").file_size, size)
            dex = archive.read("classes.dex")
        self.assertEqual(hashlib.sha256(dex).hexdigest(), digest)
        if digest != DEX_SHA256:
            self.assertIn(digest, (CODEC / "MiVersions.java").read_text())

        # The gate's DEX code_item input count includes its receiver. 4.0.7
        # only takes type, whereas 4.1.1/5.5.0 take type and discovery medium.
        self.assertEqual(struct.unpack_from("<H", dex, gate + 2)[0], 2 if "407g" in path else 3)
        self.assertEqual(dex[cache_put:cache_put + 2], bytes.fromhex("7230"))  # Map.put
        # Each selection getter reads the field written by its setter. In
        # 5.5.0 this is the task wrapper. The channel itself retains a device.
        for setter, getter in (selection, channel):
            self.assertEqual((dex[setter], dex[getter]), (0x5B, 0x54))  # iput/iget-object
            self.assertEqual(dex[setter + 2:setter + 4], dex[getter + 2:getter + 4])

    def test_ui_row_to_task_and_lyra_dispatch(self):
        # Pinned classes.dex offsets, independently of the live MiVersions row
        # replay. Check exact field identity on both sides of the task copy.
        # The Lyra and Union interfaces have distinct dispatch instructions.
        samples = [
            ('xiaomi-versions/MiShare407g.apk', 0x43138C, 0x452A38, 0x2B8BF4,
             0x306722, 0x306E4E, 0x305D80, 0x289F1C, 0x3151BA, 0x48FA3A),
            ('xiaomi-versions/MiShare40101.apk', 0x45CE58, 0x4778A8, 0x2C2D54,
             0x3330C2, 0x3337EE, 0x332700, 0x2940C0, 0x340F1A, 0x14858E),
            ('lightweight-13907/MiShare.apk', 0x2071B0, 0x4693D8, 0x3E7CDC,
             0x50E2CC, 0x50EFB2, 0x50CC68, 0x3A2CFA, 0x5201CC, 0x1CFC0C),
        ]
        for apk, merge, update, read, manage, write, lookup, dispatch, bind, fetch in samples:
            with self.subTest(apk=apk):
                path = ROOT / 'build' / apk
                if not path.is_file():
                    self.skipTest('local signed MiShare sample unavailable')
                with zipfile.ZipFile(path) as archive:
                    dex = archive.read('classes.dex')
                self.assertEqual((dex[merge], dex[dispatch], dex[bind], dex[fetch]),
                                 (0x6E, 0x72, 0x6E, 0x6E))  # virtual, interface, virtual, virtual
                self.assertEqual((dex[update], dex[read]), (0x5B, 0x54))
                self.assertEqual(dex[update+2:update+4], dex[read+2:read+4])
                # Both ops use the same value register for the b -> device copy.
                self.assertEqual(dex[read+1] & 15, dex[read+5] & 15)
                fields = (read + 4, manage, write, lookup)
                self.assertEqual([dex[i] for i in fields], [0x5B, 0x54, 0x5B, 0x54])
                self.assertEqual(len({dex[i+2:i+4] for i in fields}), 1)

    def test_407_global_retains_device(self):
        self.check_dex("xiaomi-versions/MiShare407g.apk",
                       "f0faa34d9e29763fbd9bd1d3cdc40c5f961a161a2ad0ec14b0725947c4b9921f",
                       6610764, 0x312CB0, 0x310694, (0x48F56C, 0x48F42C), (0x45537C, 0x45540A))

    def test_411_retains_device(self):
        self.check_dex("xiaomi-versions/MiShare40101.apk",
                       "f374463522fa569c43b57f2a1a7a13b0ec02cdc826a54d105aaa4dc25214bd79",
                       6793512, 0x33D4CC, 0x33BE86, (0x147F60, 0x148028), (0x47A1C0, 0x47A24E))

    def test_550_retains_task_then_device(self):
        self.check_dex("lightweight-13907/MiShare.apk", DEX_SHA256, 8021628, 0x51BC34,
                       0x51A422, (0x1CEBCC, 0x1CEC2C), (0x1A7BD0, 0x1A7C72))


if __name__ == "__main__":
    unittest.main()
