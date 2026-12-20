# SPDX-License-Identifier: GPL-3.0-only
"""Offline diagnostic checks. No SDK, emulator or network needed."""
import contextlib
import io
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, 'path', [str(Path(__file__).resolve().parents[1]/'scripts/research/honor-dfile'), *sys.path]):
    from guest_trial import (before_large_trial, burst_interval, delay_schedule, paired_trials,
                             progress_peer, timing_enabled, validate_progress)
    from trial import timing_counters


class HonorRelay(unittest.TestCase):
    def test_receiver_heartbeat_has_data_and_is_distinct_from_done(self):
        frame = bytes.fromhex('05 00 0000 0001 0006 003b 00000000')
        validate_progress(frame, {0})
        with self.assertRaises(RuntimeError):
            validate_progress(frame, set())
        for bad in (frame[:-1], frame + b'x', b'\x06' + frame[1:], frame[:1] + b'\x01' + frame[2:],
                    frame[:7] + b'\x05' + frame[8:], frame[:8] + bytes(6), frame[:-1] + b'\x01'):
            with self.subTest(frame=bad), self.assertRaises(RuntimeError):
                validate_progress(bad, {0})

    def test_progress_requires_its_own_peer_and_dtcp(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(progress_peer(), 'dfile-peer-udp')
            os.environ['DFILE_PAIRS'] = 'progress'
            with self.assertRaises(RuntimeError):
                paired_trials()
            os.environ['DFILE_DTCP'] = '1'
            with self.assertRaises(RuntimeError):
                paired_trials()
            os.environ['DFILE_PROGRESS'] = '1'
            self.assertEqual(progress_peer(), 'dfile-peer-progress')
            self.assertEqual(paired_trials(), ((16, 350, 32), (20, 350, 32), (100, 350, 32)))
            self.assertTrue(timing_enabled())
            for key, value in [('DFILE_DTCP', '0'), ('DFILE_COMPARE', 'dtcp'), ('DFILE_PROGRESS', 'yes')]:
                with patch.dict(os.environ, {key: value}), self.assertRaises(RuntimeError):
                    progress_peer()

    def test_dtcp_comparisons_require_an_isolated_schedule(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(paired_trials())
            self.assertFalse(timing_enabled())
            os.environ['DFILE_PAIRS'] = '1'
            with self.assertRaises(RuntimeError):
                paired_trials()
            os.environ['DFILE_DTCP'] = '1'
            self.assertTrue(timing_enabled())
            self.assertEqual(paired_trials(), ((20, 0, 32), (20, 350, 32)) * 3)
            self.assertEqual([delay_schedule(ms) for _, ms, _ in paired_trials()],
                             [{512: 0}, {512: 350}] * 3)
            for other in ('JITTER', 'LARGE', 'SIZES', 'FAULTS', 'COMPARE'):
                with self.subTest(other=other), patch.dict(os.environ, {'DFILE_'+other: '1'}):
                    with self.assertRaises(RuntimeError):
                        paired_trials()
            for value in (-1, False, 351, '350'):
                with self.assertRaises(RuntimeError):
                    delay_schedule(value)
            os.environ['DFILE_PAIRS'] = '2'
            with self.assertRaises(RuntimeError):
                paired_trials()

    def test_burst_order_and_nominal_pacing(self):
        with patch.dict(os.environ, {'DFILE_PAIRS': 'burst', 'DFILE_DTCP': '1'}, clear=True):
            self.assertTrue(timing_enabled())
            forward = paired_trials()
            self.assertEqual(forward, ((16, 350, 32), (16, 350, 8)) * 3)
            os.environ['DFILE_PAIRS'] = 'burst-reversed'
            self.assertTrue(timing_enabled())
            self.assertEqual(paired_trials(), forward[::-1])
            self.assertEqual([burst_interval('1400', n) for _, _, n in paired_trials()],
                             ['350', '1400'] * 3)
            with patch.dict(os.environ, DFILE_BURST_US='700'), self.assertRaises(RuntimeError):
                paired_trials()
            self.assertEqual(burst_interval('700', 32), '700')
            with self.assertRaises(RuntimeError):
                burst_interval('700', 8)
            with self.assertRaises(RuntimeError):
                burst_interval('1400', 0)

    def test_settled_wait_is_opt_in_once_and_precedes_two_identical_trials(self):
        with patch.dict(os.environ, {'DFILE_DTCP': '1'}, clear=True), patch('guest_trial.time.sleep') as wait:
            for mode in ('0', '1', 'burst', 'burst-reversed'):
                os.environ['DFILE_PAIRS'] = mode
                before_large_trial(0)
            wait.assert_not_called()
            os.environ['DFILE_PAIRS'] = 'settled'
            self.assertEqual(paired_trials(), ((16, 350, 32),) * 2)
            with contextlib.redirect_stdout(io.StringIO()):
                before_large_trial(0)
                wait.assert_called_once_with(30)
                before_large_trial(1)
                wait.assert_called_once_with(30)
            with patch.dict(os.environ, DFILE_BURST_US='700'), self.assertRaises(RuntimeError):
                paired_trials()

    def test_only_planned_delays(self):
        for mode, values in [('0', [350]), ('short', [350, 150, 150, 250]), ('1', [350, 150, 500, 250])]:
            with patch.dict(os.environ, DFILE_JITTER=mode):
                pauses = delay_schedule()
                self.assertEqual(list(pauses.values()), values)
                self.assertEqual(list(pauses), [512, 24576, 49152, 65536][:len(values)])
                pauses.clear()
                self.assertTrue(delay_schedule())
        with patch.dict(os.environ, DFILE_JITTER='unknown'):
            with self.assertRaises(RuntimeError):
                delay_schedule()

    def test_counters_discard_unrelated_fields(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            timing_counters(io.BytesIO(
                b'nStackX Sender lost ACK count 33 private-data\nSender lost ACK count 1\n'
                b'totalSend 200\nset sendrate is 12\nLost ack 33 sendrate is set to 5\n'
                b'Sender lost too many ACK count\n' + b'private' * 2000))
        report = output.getvalue()
        self.assertNotIn('private', report)
        self.assertIn('max missing ACK 33', report)
        self.assertIn('rate changes after missing ACK 1', report)
        self.assertIn('max totalSend 200', report)
        self.assertIn('first reported rate 12', report)
        self.assertIn('data_ack_timeout', report)
        self.assertNotIn('done_timeout', report)

    def test_missing_ack_is_not_a_terminal_timeout(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            timing_counters(io.BytesIO(b'Sender lost ACK count 8\nSender wait for TRANSFER DONE frame timeout\n'))
        self.assertIn('done_timeout', output.getvalue())
        self.assertNotIn('data_ack_timeout', output.getvalue())
