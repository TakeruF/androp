# SPDX-License-Identifier: GPL-3.0-only
"""Offline frame reads and the vendor runtime's final failure classification."""
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import huawei_runtime

worker = huawei_runtime.protocol('huawei-transfer-probe')
auth = worker.auth
FRAME = auth.HEADER.pack(auth.MAGIC, 8, 0, 0, 3) + b'abc'


class FrameReadErrors(unittest.TestCase):
    def read(self, data, seconds=4):
        reader, writer = os.pipe()
        with os.fdopen(reader, 'rb', buffering=0) as stream:
            with os.fdopen(writer, 'wb') as source:
                source.write(data)
            return auth.read_frame(SimpleNamespace(stdout=stream), seconds)

    def check_failure(self, data, reason, kind, seconds=4):
        with self.assertRaises(ValueError) as caught:
            self.read(data, seconds)
        state = worker.failure_state(caught.exception)
        self.assertEqual(state, {'status': 'incomplete', 'error_type': 'ValueError',
                                 'error_reason': reason})
        with patch.object(sys, '_androp_vendor_beta', True, create=True):
            expected = {'error_type': 'ValueError', 'failure_kind': kind}
            self.assertEqual(huawei_runtime.failure_fields(BrokenPipeError(), state), expected)
            self.assertEqual(huawei_runtime.failure_fields(caught.exception), expected)

    def test_expired_deadline(self):
        self.check_failure(b'', 'deadline', 'timeout', seconds=0)

    def test_wait_timeout(self):
        with patch.object(auth.select, 'select', return_value=([], [], [])):
            self.check_failure(b'', 'deadline', 'timeout')

    def test_deadline_reached_during_read(self):
        with patch.object(auth, 'time') as clock:
            for data in (b'', FRAME[:1]):
                with self.subTest(size=len(data)):
                    clock.monotonic.side_effect = [0, 0, 0, 4]
                    self.check_failure(data, 'deadline', 'timeout')

    def test_early_eof(self):
        self.check_failure(b'', 'closed', 'disconnected')

    def test_eof_during_header_or_body(self):
        for size in (1, auth.HEADER.size, len(FRAME) - 1):
            with self.subTest(size=size):
                self.check_failure(FRAME[:size], 'incomplete frame', 'disconnected')

    def test_complete_frame(self):
        self.assertEqual(self.read(FRAME), FRAME)

    def test_offer_stop_fields(self):
        research = Path(__file__).resolve().parents[1] / 'scripts/research'
        with patch.object(sys, 'path', [str(research), *sys.path]):
            from huawei_offer_classification import stop_fields

        for data, seconds, reason in ((b'', 4, 'connection_closed'),
                                      (FRAME[:1], 4, 'incomplete_frame'),
                                      (b'', 0, 'incomplete_frame_or_deadline'),
                                      (bytes(len(FRAME)), 4, 'invalid_frame_header')):
            with self.subTest(reason=reason):
                with self.assertRaises(ValueError) as caught:
                    self.read(data, seconds)
                self.assertEqual(stop_fields(caught.exception),
                                 {'stop_type': 'ValueError', 'stop_reason': reason})
        for error in (ValueError('incomplete frame extra'), OSError('synthetic')):
            self.assertEqual(stop_fields(error), {'stop_type': type(error).__name__})


if __name__ == '__main__':
    unittest.main()
