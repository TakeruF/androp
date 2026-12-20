# SPDX-License-Identifier: GPL-3.0-only
"""In-process controls for the AVD MiShare batch harness. No guest required."""
import base64
import hashlib
from itertools import permutations
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts/research/virtual-union'))
try:
    import mi_exchange as mi
finally:
    sys.path.pop(0)


class MiBatchTests(unittest.TestCase):
    def setUp(self):
        location = TemporaryDirectory()
        self.addCleanup(location.cleanup)
        self.folder = Path(location.name)
        self.files = [[tag, base64.b64encode(data).decode()] for tag, (_, data) in mi.ITEMS.items()]
        self.tx = mi.transaction(52)

    def store(self, payload, frame=None):
        return mi.store_files(self.folder, json.dumps(payload).encode(),
                              self.tx.complete if frame is None else frame, self.tx)

    def test_full_offer_control_vector_and_correlation(self):
        first = mi.transaction(45)
        self.assertEqual(hashlib.sha256(mi.offer(first)).hexdigest(),
                         '1100ac1d30142fd0fc92af8d3a8fc387fb4c25835d43aa0fb07176993a47b1cf')
        for number in range(46, 53):
            later = mi.transaction(number)
            self.assertNotEqual(later.job, first.job)
            self.assertNotEqual(mi.offer(later), mi.offer(first))
            self.assertNotEqual(later.done, first.done)
            self.assertNotEqual(later.complete, first.complete)
        with self.assertRaises(ValueError):
            mi.transaction(999)

    def test_file_id_controls_destination_independently_of_order(self):
        original = self.folder
        for index, ordered in enumerate(permutations(self.files)):
            self.folder = original / str(index)
            self.folder.mkdir()
            self.assertEqual(self.store(ordered), self.tx.done)
            self.assertEqual({f.name: f.read_bytes() for f in self.folder.iterdir()},
                             dict(mi.ITEMS.values()))

    def test_missing_duplicate_corrupt_and_unrecognized_tags_leave_no_files(self):
        a, b, c = self.files
        for entries in ([a, b], [a, b, a], [a, b, c, c],
                        [a, b, ['../unexpected', c[1]]],
                        [a, b, [c[0], 'AA==']], [a, b, [c[0], '@@@@']],
                        [a, b, [c[0], 'X' * 2048]], [a, b, None], {}):
            with self.assertRaises(ValueError):
                self.store(entries)
            self.assertEqual(list(self.folder.iterdir()), [])

    def test_late_completion_and_partial_replies_fail_before_writing(self):
        for frame in (mi.transaction(51).complete, self.tx.done, self.tx.complete[:-1], b''):
            with self.assertRaises(ValueError):
                self.store(self.files, frame)
            self.assertEqual(list(self.folder.iterdir()), [])
