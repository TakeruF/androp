# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic checks for the public picasso sample report. No APKs required."""

from hashlib import sha256
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import Mock


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/research/xiaomi-lyra-route"))
try:
    import k30_package
finally:
    sys.path.pop(0)


def dex_tables(strings, types=(), extra=b""):
    """Only string_ids, type_ids and their ASCII string data."""
    table = 112
    descriptors = table + 4 * len(strings)
    data = bytearray(descriptors + 4 * len(types))
    struct.pack_into("<4I", data, 56, len(strings), table, len(types), descriptors)
    for i, index in enumerate(types):
        struct.pack_into("<I", data, descriptors + 4 * i, index)
    for i, value in enumerate(strings):
        struct.pack_into("<I", data, table + 4 * i, len(data))
        n = len(value)
        while n >= 128:
            data.append(128 | (n & 127))
            n >>= 7
        data.append(n)
        data.extend(value + b"\0")
    return bytes(data) + extra


class K30PackageTests(unittest.TestCase):
    def test_raw_bytes_outside_the_string_table(self):
        hits = k30_package.word_counts(dex_tables([], extra=b"LYRa"))["Lyra"]
        self.assertEqual(hits, dict(raw=1, in_strings=0, exact_strings=0,
                                    in_classes=0, exact_classes=0))

    def test_substring_in_class_or_ordinary_string(self):
        hits = k30_package.word_counts(dex_tables([b"Lx/DatagramDnsQuery;", b"unionAB"], [0]))
        self.assertEqual(hits["mDNS"], dict(raw=1, in_strings=1, exact_strings=0,
                                           in_classes=1, exact_classes=0))
        self.assertEqual(hits["Union"], dict(raw=1, in_strings=1, exact_strings=0,
                                            in_classes=0, exact_classes=0))

    def test_exact_match_requires_the_whole_string_or_indexed_class_name(self):
        dex = dex_tables([b"lYrA", b"Lx/Lyra;", b"Llyra/Other;", b"Ly/Lyra;"], [1, 2])
        self.assertEqual(k30_package.word_counts(dex)["Lyra"],
                         dict(raw=4, in_strings=4, exact_strings=1, in_classes=1, exact_classes=1))

    def test_length_prefix_boundary_and_two_hits_in_one_string(self):
        for n in (127, 128):
            with self.subTest(length=n):
                dex = dex_tables([b"a" * (n - 8) + b"LyraLyra", b"Union"])
                hits = k30_package.word_counts(dex)
                self.assertEqual((hits["Lyra"]["raw"], hits["Lyra"]["in_strings"]), (2, 1))
                self.assertEqual(hits["Union"]["exact_strings"], 1)

    def test_wrong_length_and_same_length_substitution_rejected_before_zip(self):
        expected = (4, sha256(b"abcd").hexdigest())
        path = Mock()
        path.stat.return_value.st_size = 3
        with self.assertRaisesRegex(ValueError, "size"):
            k30_package.inspect(path, expected)
        path.read_bytes.assert_not_called()
        path.stat.return_value.st_size = 4
        path.read_bytes.return_value = b"abce"
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            k30_package.inspect(path, expected)


if __name__ == "__main__":
    unittest.main()
