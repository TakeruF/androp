# SPDX-License-Identifier: GPL-3.0-only
"""Local tests for the table reader. No test classes or executable fixtures."""
from pathlib import Path
import runpy
import struct
import unittest

check = runpy.run_path(str(Path(__file__).with_name('honor-guest-deps.py')))
sample, record = next(check['pinned_samples']())


class LinkageTest(unittest.TestCase):
    def test_reference_is_not_definition(self):
        digest, results = check['inspect_archive'](sample, record['sha256'])
        self.assertEqual(digest, record['sha256'])
        self.assertEqual(len(results), 5)
        for name in ('classes2.dex', 'classes3.dex'):
            fact = results[name]
            self.assertEqual(fact.references, check['TARGETS'])
            self.assertEqual(fact.signatures, {b'(Ljava/lang/Object;[B)Ljava/lang/String;'})
            self.assertFalse(fact.public_static or fact.definitions)
        self.assertFalse(results['classes.dex'].references)

    def test_wrong_inventory(self):
        with self.assertRaisesRegex(ValueError, 'inventory'):
            check['inspect_archive'](sample, '0' * 64)

    def test_direct_method_metadata(self):
        # Generic class_data counts and method indices only. No classes or method bodies.
        read = check['direct_method']
        data = bytes([0, 0, 0, 2, 0, 3, 1, 0, 4, 0x89, 2, 0])
        self.assertTrue(read(data, 1, {7}))
        self.assertFalse(read(data, 1, {3}))  # public instance method
        self.assertFalse(read(data, 1, {4}))  # delta, not absolute index
        self.assertFalse(read(data, 0, {7}))
        with self.assertRaises(ValueError):
            read(data[:-1], 1, {7})

    def test_uleb_boundaries(self):
        read = check['uleb']
        self.assertEqual(read(b'\x7f', 0), (127, 1))
        self.assertEqual(read(b'\x80\x01', 0), (128, 2))
        self.assertEqual(read(b'\xff\xff\xff\xff\x0f', 0), (2**32 - 1, 5))
        for invalid in (b'', b'\x80', b'\xff\xff\xff\xff\x10'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                read(invalid, 0)

    def test_incomplete_metadata_is_not_absence(self):
        read = check['dex_evidence']
        for size in (0, 111, 112):
            with self.subTest(size=size), self.assertRaises(ValueError):
                read(b'dex\n039\0'.ljust(112, b'\0')[:size])
        # A complete-looking synthetic header with a table past EOF.
        header = bytearray(b'dex\n039\0'.ljust(112, b'\0'))
        struct.pack_into('<3I', header, 32, 112, 112, 0x12345678)
        struct.pack_into('<II', header, 96, 1, 112)
        with self.assertRaises(ValueError):
            read(header)

    def test_sdk_stubs_are_not_runtime_dex(self):
        jar = Path.home() / 'Library/Android/sdk/platforms/android-36/android.jar'
        with self.assertRaisesRegex(ValueError, 'missing DEX'):
            check['inspect_archive'](jar)

    def test_unverified_bytes_cannot_establish_absence(self):
        header = bytearray(b'dex\n039\0'.ljust(112, b'\0'))
        struct.pack_into('<3I', header, 32, 112, 112, 0x12345678)
        with self.assertRaises(ValueError):
            check['dex_evidence'](header)


if __name__ == '__main__':
    unittest.main()
