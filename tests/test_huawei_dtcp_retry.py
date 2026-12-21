# SPDX-License-Identifier: GPL-3.0-only
"""Offline checks of 901 cancellation, approval, and batch completion."""
import io
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import huawei_dtcp as dtcp


FILES = (dtcp.OfferedFile('notes.txt', 3), dtcp.OfferedFile('empty.txt', 0))
HELLO = b'Huawei.DTCP.Version:901\n'


class Stream:
    def __init__(self, incoming=b''):
        self.incoming = io.BytesIO(incoming)
        self.writes = []

    def read(self, count):
        return self.incoming.read(count)

    def readline(self, count):
        return self.incoming.readline(count)

    def write(self, value):
        self.writes.append(value)
        return len(value)

    def flush(self):
        pass


class Huawei901Retry(unittest.TestCase):
    def send(self, incoming, calls):
        cmd = Stream(HELLO + b'42\n' + incoming)
        data = Stream(bytes(4))
        def transfer(port, preview):
            calls.append((port, preview.files))
            return True
        result = dtcp.send_901(cmd, data, FILES, authenticated=True,
                               user_approved=True, transfer=transfer)
        return result, cmd, data

    def test_peer_cancellation_and_fresh_retry(self):
        # Cancellation is valid before preview acknowledgement, after it, and
        # after acceptance while the DFile server is still starting.
        for incoming in (b'cancel\n', b'previewOK\ncancel\n',
                         b'previewOK\nconfirm\ncancel\n'):
            with self.subTest(incoming=incoming):
                calls = []
                result, cmd, _ = self.send(incoming, calls)
                self.assertIs(result, False)
                self.assertEqual(cmd.writes[-1], b'cancelOK\n')
                self.assertNotIn(b'DfileFinishOk\n', cmd.writes)
                self.assertEqual(calls, [])
                result, retry, _ = self.send(
                    b'previewOK\nconfirm\nDfileStartServerOk\n', calls)
                self.assertIs(result, True)
                self.assertEqual(calls, [(dtcp.DEFAULT_HMTP_PORT, FILES)])
                self.assertEqual(retry.writes[-1], b'DfileFinishOk\n')

    def test_failed_local_transfer_can_retry_without_false_finish(self):
        cmd = Stream(HELLO + b'42\npreviewOK\nconfirm\nDfileStartServerOk\n')
        data = Stream(bytes(4))
        with self.assertRaises(dtcp.DTCPError):
            dtcp.send_901(cmd, data, FILES, authenticated=True, user_approved=True,
                          transfer=lambda *_: False)
        self.assertNotIn(b'DfileFinishOk\n', cmd.writes)
        calls = []
        result, retry, _ = self.send(b'previewOK\nconfirm\nDfileStartServerOk\n', calls)
        self.assertIs(result, True)
        self.assertEqual(calls, [(dtcp.DEFAULT_HMTP_PORT, FILES)])
        self.assertEqual(retry.writes[-1], b'DfileFinishOk\n')

    def test_empty_files_can_form_an_entire_901_offer(self):
        files = (dtcp.OfferedFile('one.txt', 0), dtcp.OfferedFile('two.txt', 0))
        raw = dtcp.encode_preview(files, local_version=901, peer_version=901)
        preview = dtcp.read_preview(io.BytesIO(raw), local_version=901, peer_version=901)
        self.assertEqual((preview.total_size, preview.files), (0, files))

    def test_receiver_approval_and_completion(self):
        preview = dtcp.encode_preview(FILES, local_version=901, peer_version=901)
        for mode in ('reject', 'no_finish', 'bad_files', 'success'):
            with self.subTest(mode=mode), patch.object(dtcp.secrets, 'randbits', return_value=2**31):
                commands = HELLO + (b'rejectOK\n' if mode == 'reject' else
                                    b'dfileCreateSocketServerReq\n' +
                                    (b'' if mode == 'no_finish' else b'DfileFinishOk\n'))
                cmd = Stream(commands)
                data = Stream(dtcp.encode_utf('0') + preview)
                calls = []
                def approve(offered):
                    calls.append(('approve', offered.files))
                    return mode != 'reject'
                @contextmanager
                def listen(port, offered):
                    calls.append(('listen', offered.files))
                    yield SimpleNamespace(port=port, verified_files=lambda: (
                        FILES[:-1] if mode == 'bad_files' else FILES))
                def receive():
                    return dtcp.receive_901(cmd, data, authenticated=True, approve=approve,
                                            available_bytes=3, listen=listen)
                if mode == 'reject':
                    self.assertIsNone(receive())
                    self.assertEqual(calls, [('approve', FILES)])
                    self.assertIn(b'reject\n', cmd.writes)
                    self.assertNotIn(b'confirm\n', cmd.writes)
                elif mode in ('no_finish', 'bad_files'):
                    with self.assertRaises(dtcp.DTCPError):
                        receive()
                else:
                    self.assertEqual(receive().files, FILES)
                    self.assertEqual(calls, [('approve', FILES), ('listen', FILES)])
                    self.assertIn(b'confirm\n', cmd.writes)

    def test_ambiguous_duplicate_names_are_refused(self):
        for files in ((dtcp.OfferedFile('a.txt', 1), dtcp.OfferedFile('a.txt', 0)),
                      (dtcp.OfferedFile('A.txt', 1), dtcp.OfferedFile('a.txt', 0))):
            with self.subTest(files=files), self.assertRaises(dtcp.DTCPError):
                dtcp.Sender(files, authenticated=True, user_approved=True, local_version=901)


if __name__ == '__main__':
    unittest.main()
