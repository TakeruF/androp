# SPDX-License-Identifier: GPL-3.0-only
"""Read-only SDK checks and synthetic derivation. No native execution."""

from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
APK = ROOT / "build/lightweight-13907/MiConnect.apk"
SDK_PATH = Path("小米互联服务.app/Contents/Resources/hyperconnect-addon/frameworks/"
                "micontinuity_sdk.framework/Versions/A/micontinuity_sdk")
SDK_PATHS = (
    Path("/Applications") / SDK_PATH,
    APK.with_name("micontinuity_sdk"),
    ROOT / "build/overnight-1219/mac-official-1209/volume" / SDK_PATH,
)
# Distribution identity only. The profile checker remains pinned to MAC (4.0.0).
MAC_405 = "2e16bcbb86313366ebe5a7a89a977f62832d16736fcf3bff5e5c3fd256d6c324"
CASES = (14, 22, 8, 16, 46, 54, 8, 16)
sys.path.insert(0, str(ROOT / "scripts/research/xiaomi-lyra-route"))
try:
    from xiaomi_key_agree import ANDROID, MAC, _comparison, _derive, _profile, check, exercise
finally:
    sys.path.pop(0)


def _mac_samples(paths):
    """Index optional local SDKs by content, preserving the first matching path."""
    samples = {}
    for path in paths:
        try:
            image = path.read_bytes()
        except FileNotFoundError:
            continue
        samples.setdefault(sha256(image).hexdigest(), path)
    return samples


class KeyAgreement(unittest.TestCase):
    def test_unknown_images_are_rejected_before_offset_reads(self):
        for digest in ANDROID, MAC, "":
            with self.subTest(digest=digest), self.assertRaises(ValueError):
                _profile(b"", digest)

    @unittest.skipUnless(APK.is_file(), "Optional pinned MiConnect APK")
    def test_android_profile(self):
        with ZipFile(APK) as apk:
            entry = apk.getinfo("lib/arm64-v8a/libmicontinuity.so")
            self.assertEqual(entry.file_size, 8584056)
            cases, session, verification = _profile(apk.read(entry), ANDROID)
        self.assertEqual(cases, CASES)
        exercise(session, verification)

    @unittest.skipUnless(APK.is_file(), "Optional pinned MiConnect APK")
    def test_static_profile_match(self):
        sdk = _mac_samples(SDK_PATHS).get(MAC)
        if sdk is None:
            self.skipTest("Optional pinned Mac SDK 4.0.0 (524) absent")
        self.assertEqual(check(APK, sdk), CASES)

    def test_local_mac_sdk_hashes(self):
        samples = _mac_samples(SDK_PATHS)
        if not samples:
            self.skipTest("No optional Mac SDK installed or archived")
        for digest, path in samples.items():
            with self.subTest(path=path):
                self.assertIn(digest, (MAC, MAC_405), "Unknown or damaged Mac SDK")

    def test_mac_405_distribution_rejects_legacy_profile(self):
        sdk = _mac_samples(SDK_PATHS).get(MAC_405)
        if sdk is None:
            self.skipTest("Optional pinned Mac SDK 4.0.5 (800) absent")
        image = sdk.read_bytes()
        self.assertEqual(sha256(image).hexdigest(), MAC_405)
        self.assertEqual(len(image), 11_857_952)
        with self.assertRaisesRegex(ValueError, "^Unknown SDK sample$"):
            _profile(image, MAC)
        if APK.is_file():
            with self.assertRaisesRegex(ValueError, "^Unexpected SDK size$"):
                check(APK, sdk)

    def test_mac_sample_selection_by_content(self):
        missing, installed, archived = Mock(), Mock(), Mock()
        missing.read_bytes.side_effect = FileNotFoundError
        installed.read_bytes.return_value = b"new"
        archived.read_bytes.return_value = b"old"
        old = sha256(b"old").hexdigest()
        self.assertNotIn(old, _mac_samples([missing, installed]))
        for paths in ([installed, archived], [archived, installed]):
            self.assertIs(_mac_samples(paths)[old], archived)

    def test_damaged_and_unknown_mac_samples_are_not_selected(self):
        sample = Mock()
        for image in (b"", b"ol", b"Old", b"unknown version"):
            with self.subTest(image=image):
                sample.read_bytes.return_value = image
                samples = _mac_samples([sample])
                # Keep unrecognized files visible to test_local_mac_sdk_hashes.
                self.assertIs(samples[sha256(image).hexdigest()], sample)
                self.assertNotIn(sha256(b"old").hexdigest(), samples)
                self.assertTrue(samples.keys().isdisjoint((MAC, MAC_405)))
                with self.assertRaisesRegex(ValueError, "^Unknown SDK sample$"):
                    _profile(image, MAC)
        sample.read_bytes.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            _mac_samples([sample])

    def test_ephemeral_exchange_does_not_emit_material(self):
        output = StringIO()
        with redirect_stdout(output):
            self.assertIsNone(exercise(b"A" * 32, b"B" * 32))
        self.assertEqual(output.getvalue(), "")

    def test_distinct_domains_required(self):
        with self.assertRaises(ValueError):
            exercise(b"A" * 32, b"A" * 32)

    def test_comparison_is_uppercase_urlsafe_prefix(self):
        self.assertEqual(_comparison(b"\xfb\xff\xffabc"), b"-___YW")

    def test_every_input_is_bound_and_exactly_32_bytes(self):
        inputs = [bytes([i]) * 32 for i in range(4)]
        key = _derive(*inputs)
        self.assertEqual(len(key), 32)
        for index, value in enumerate(inputs):
            changed = inputs.copy()
            changed[index] = b"x" + value[1:]
            self.assertFalse(_derive(*changed) == key)
            for invalid in (value[:-1], value + b"x"):
                changed[index] = invalid
                with self.assertRaises(ValueError):
                    _derive(*changed)
        self.assertFalse(_derive(*inputs[:2], inputs[3], inputs[2]) == key)
