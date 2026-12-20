# SPDX-License-Identifier: GPL-3.0-only
"""Host-side checks of evidence from MiReceive. Pure Python, no vendor execution."""
import base64
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts/research/virtual-union'))
try:
    import mi_receive as mi
finally:
    sys.path.pop(0)


def encoded(frame):
    return base64.b64encode(frame).decode('ascii')


class ReceiveTests(unittest.TestCase):
    def setUp(self):
        self.tx = mi.transaction(45)
        self.events = '0s1s2ccsc'
        self.report = {
            'events': self.events,
            'callbacks': ['offer', 'save0', 'save1', 'save2', 'done8', 'end0'],
            'frames': [[0, encoded(self.tx.accept)], [8, encoded(self.tx.done)]],
        }

    def test_last_save_triggers_receipt_and_no_earlier(self):
        self.assertEqual(mi.check(self.events, self.report), [8])
        for step in (6, 7, 9):
            report = copy.deepcopy(self.report)
            report['frames'][1][0] = step
            with self.assertRaises(RuntimeError):
                mi.check(self.events, report)

    def test_wrong_transaction_repeated_receipt_or_missing_data_are_rejected(self):
        accept, done = self.report['frames']
        for frames in ([accept, [8, encoded(mi.transaction(46).done)]], [accept, done, done], [accept], []):
            with self.assertRaises(RuntimeError):
                mi.check(self.events, dict(self.report, frames=frames))
        with self.assertRaises(RuntimeError):
            mi.check(self.events, dict(self.report, callbacks=['offer', 'save0', 'save1', 'done8', 'end0']))

    def test_stale_result_cannot_satisfy_another_trial(self):
        with self.assertRaises(RuntimeError):
            mi.check('0s1s2scc', self.report)

    def test_onehop_closes_on_receipt_and_ignores_replayed_completion(self):
        report = dict(events='0s1sc2sc', closed=[7, 8],
                      callbacks=['offer', 'save0', 'save1', 'save2', 'done7'],
                      frames=[[0, encoded(self.tx.accept)], [7, encoded(self.tx.done)]])
        self.assertEqual(mi.check(report['events'], report, managed=True), [7])
        for wrong in (dict(closed=[8]), dict(closed=[]),
                      dict(frames=report['frames'] + [[8, encoded(self.tx.done)]]),
                      dict(frames=[[0, encoded(self.tx.accept)], [7, encoded(mi.transaction(46).done)]])):
            with self.assertRaises(RuntimeError):
                mi.check(report['events'], {**report, **wrong}, managed=True)
        with self.assertRaises(RuntimeError):
            mi.check(report['events'], report)

    def test_onehop_wrong_request_cannot_end_the_active_session(self):
        report = dict(events='0s1s2swc', closed=[8],
                      callbacks=['offer', 'save0', 'save1', 'save2', 'done8'],
                      frames=[[0, encoded(self.tx.accept)], [8, encoded(self.tx.done)]])
        self.assertEqual(mi.check(report['events'], report, managed=True), [8])
        with self.assertRaises(RuntimeError):
            mi.check(report['events'], dict(report, closed=[7, 8]), managed=True)

    def test_onehop_inflight_repetition_is_counted_only_once(self):
        report = dict(events='0s1sc2scrc', closed=[9, 10],
                      callbacks=['offer', 'save0', 'save1', 'save2', 'done7', 'done8'],
                      frames=[[0, encoded(self.tx.accept)], [7, encoded(self.tx.done)],
                              [8, encoded(self.tx.done)]])
        self.assertEqual(mi.check(report['events'], report, managed=True), [7])
        with self.assertRaises(RuntimeError):
            mi.check(report['events'], dict(report, closed=[7, 8, 9, 10]), managed=True)
        with self.assertRaises(RuntimeError):
            mi.check(report['events'], dict(report, frames=report['frames'][:-1]), managed=True)

    def test_observed_repeated_reply_yields_one_completion(self):
        for events, callbacks, first in (
                ('0s1sc2sc', ['offer', 'save0', 'save1', 'save2'], 7),
                ('0s0s1sc2sc', ['offer', 'save0', 'save0', 'save1', 'save2'], 9)):
            frames = self.report['frames'][:1]
            for i in [first, first + 1]:
                callbacks.extend([f'done{i}', 'end0'])
                frames.append([i, encoded(self.tx.done)])
            report = dict(events=events, callbacks=callbacks, frames=frames)
            self.assertEqual(mi.check(events, report), [first])
            self.assertEqual(len(report['frames']), 3)

    def test_wrong_peer_or_request_cannot_complete_or_mask_a_repeated_reply(self):
        receipt = mi.BatchReceipt(self.tx, mi.Peer.PHONE)
        for first in (True, False):
            for peer, wire in ((mi.Peer.MAC, self.tx.done), (mi.Peer.PHONE, mi.transaction(46).done),
                               (mi.Peer.PHONE, self.tx.accept), (mi.Peer.PHONE, self.tx.done[:-1])):
                with self.assertRaises(ValueError):
                    receipt.consume(peer, wire)
            self.assertIs(receipt.consume(mi.Peer.PHONE, self.tx.done), first)
        fresh = mi.BatchReceipt(mi.transaction(46), mi.Peer.PHONE)
        self.assertTrue(fresh.consume(mi.Peer.PHONE, mi.transaction(46).done))

    def test_duplicate_file_does_not_replace_missing_id(self):
        events = '0s0s1sc'
        report = {'events': events, 'callbacks': ['offer', 'save0', 'save0', 'save1'],
                  'frames': self.report['frames'][:1]}
        self.assertEqual(mi.check(events, report), [])
        with self.assertRaises(RuntimeError):
            mi.check(events, dict(report, frames=self.report['frames']))

    def test_reported_storage_error_excludes_success(self):
        events = '0s1s2ce'
        report = {'events': events, 'callbacks': ['offer', 'save0', 'save1', 'progress2', 'end-2009'],
                  'frames': self.report['frames'][:1]}
        self.assertEqual(mi.check(events, report), [])
        with self.assertRaises(RuntimeError):
            mi.check(events, dict(report, frames=self.report['frames']))
