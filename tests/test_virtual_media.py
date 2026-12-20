# SPDX-License-Identifier: GPL-3.0-only
"""Negative host-side checks for the private Android MediaStore test peer."""
import hashlib
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/research/virtual-union'))
import wire_trial
from trial_samples import samples


class MediaTrialTests(unittest.TestCase):
    def setUp(self):
        self.task = 'a' * 32
        self.steps = ['union_lan_' + stage for stage in
                      ('offered', 'thumbnail', 'transferring', 'confirming', 'complete')]
        self.rows = [
            dict(name=name, size=len(data), sha256=hashlib.sha256(data).hexdigest(), mimeType=mime)
            for (name, data), mime in zip(samples('mixed'), ('image/jpeg', 'application/pdf'))
        ]
        self.report = dict(task=self.task, profile='vivo', sample='mixed', files=self.rows,
                           preview='image/jpeg', rollbacks=0)

    def verify(self, steps=None, **fields):
        return wire_trial.verify_media(dict(self.report, **fields), 'vivo', 'mixed', self.task,
                                       self.steps if steps is None else steps)

    def test_order_and_fresh_task(self):
        self.assertEqual(self.verify(), (2, True))
        for changes in (dict(task='b'*32), dict(profile='honor'), dict(sample='pdf_first'),
                        dict(files=self.rows[::-1]), dict(files=self.rows[:1]),
                        dict(files=[self.rows[0]] * 2), dict(rollbacks=2)):
            with self.subTest(fields=list(changes)), self.assertRaises(RuntimeError):
                self.verify(**changes)

    def test_corrupt_or_mislabeled_item_and_missing_preview(self):
        for changes in (dict(sha256='0'*64), dict(mimeType='image/*'), dict(size=1), dict(name='x')):
            with self.subTest(fields=list(changes)), self.assertRaises(RuntimeError):
                self.verify(files=[dict(self.rows[0], **changes), self.rows[1]])
        for mime in ('image/png', ''):
            with self.assertRaises(RuntimeError):
                self.verify(preview=mime)

    def test_stage_order(self):
        for codes in (self.steps[:1] + self.steps[2:], self.steps[:2] + self.steps[1:],
                      self.steps[:1] + self.steps[2:] + self.steps[1:2], self.steps[:-1],
                      self.steps[:3] + self.steps[:2:-1]):
            with self.subTest(codes=codes), self.assertRaises(RuntimeError):
                self.verify(steps=codes)

    def test_pdf_first_must_have_two_rollbacks_and_no_preview(self):
        report = dict(self.report, sample='pdf_first', files=self.rows[::-1], preview='')
        codes = self.steps[:1] + self.steps[2:]
        for n in (0, 1):
            with self.assertRaises(RuntimeError):
                wire_trial.verify_media(dict(report, rollbacks=n), 'vivo', 'pdf_first', self.task, codes)
        self.assertEqual(wire_trial.verify_media(dict(report, rollbacks=2), 'vivo', 'pdf_first',
                                                self.task, codes), (2, False))
