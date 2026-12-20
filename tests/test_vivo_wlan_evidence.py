# SPDX-License-Identifier: GPL-3.0-only
"""Offline checks for the manual WLAN approval evidence in the pinned X300 Pro image."""
from pathlib import Path
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/research"))
import vivo_wlan_evidence as wlan

SAMPLES = ROOT / "build/rom-compare-14020/vivo"


class VivoWlanEvidenceTests(unittest.TestCase):
    def test_single_overload_required(self):
        checks = {"sample.accept": {4: "if-eqz v1, 0009", 6: "route"}}
        start = b"ab: |[ab] sample.accept:(I)V\n"
        branch = b"cd: 1234 |0004: if-eqz v1, 0009\n"
        target = b"ef: 1234 |0006: invoke-direct {v1}, Lsample;.route:()V\n"
        self.assertEqual(wlan.check_methods([start, branch, target], checks), 2)
        with self.assertRaises(ValueError):
            wlan.check_methods([start, branch, b"dd: |[dd] sample.accept:(II)V\n", target], checks)
        with self.assertRaises(ValueError):
            wlan.check_methods([start, branch.replace(b"0009", b"0007"), target], checks)

    def test_unrecognized_apk_rejected_before_disassembly(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "PcSuite.apk"
            path.write_bytes(b"incomplete")
            with self.assertRaisesRegex(ValueError, "Unrecognized APK"):
                wlan.check_apk(path, "not-a-real-tool", wlan.PHONE)

    def test_x300_pc_approval_and_incoming_socket(self):
        tool = wlan.dexdump_path()
        if not tool or not SAMPLES.is_dir():
            self.skipTest("requires Android SDK dexdump and local X300 ROM samples")
        for apk, checks in (("PcSuite.apk", wlan.PHONE), ("ConnBase.apk", wlan.TRANSPORT)):
            with self.subTest(apk=apk):
                count = wlan.check_apk(SAMPLES / apk, tool, checks)
                self.assertEqual(count, sum(map(len, checks.values())))
