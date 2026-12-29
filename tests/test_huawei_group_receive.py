# SPDX-License-Identifier: GPL-3.0-only
"""Offer-wide validation across authenticated Huawei DFile transactions."""
import io
from pathlib import Path
import socket
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_huawei_probes import load, transfer
from test_huawei_runtime import publish_files


batch = transfer.batch_files
framing = load('huawei-receive-channels')
KEY = b'k' * 32


def unpack(packet):
    return struct.unpack_from('!BBHH', packet), packet[8:]


def control(kind, tid, payload=b''):
    packet = transfer.dfile_packet(kind, 0, tid, payload)
    return unpack(transfer.dfile_encrypt_control(KEY, packet))


def header(tid, name, size, count=1):
    raw = name.encode()
    return control(1, tid, struct.pack('!HHQH', count, 1, size, len(raw)) + raw)


def data(tid, content):
    return unpack(transfer.dfile_data_chunk(KEY, content, 0, 3, tid=tid))


class GroupReceiveTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.destination = self.root / 'Downloads'
        self.destination.mkdir()
        (self.destination / 'first.txt').write_bytes(b'original')

    def start(self, followup, *, preview=True, publish=None):
        self.result = {'preview_ack_sent': True}
        frames = [unpack(transfer.dfile_settings()), header(5, 'first.txt', 3),
                  data(5, b'one'), control(7, 5), *followup]
        self.enterContext(patch.object(transfer, 'read_dfile_frame', side_effect=frames))
        stream = SimpleNamespace(stdin=io.BytesIO())
        reader = batch.receive(transfer, framing, stream, KEY, batch.IncomingBatch(2, 6),
                               self.root / 'staging', self.result, lambda: None,
                               publish or (lambda folder, _: publish_files(folder, self.destination)))
        self.addCleanup(reader.close)
        for _ in range(4):
            next(reader)
        self.assertFalse(self.result['preview_ack_sent'])
        self.assertFalse(self.result.get('dfile_done_sent'))
        self.assertEqual(self.result['received_progress_bytes'], 3)
        self.assertFalse((self.root / 'staging').exists())
        self.result['preview_ack_sent'] = preview
        return reader

    def assert_unpublished(self):
        self.assertFalse(self.result.get('file_received'))
        self.assertFalse(self.result.get('dfile_done_ack_verified'))
        self.assertFalse(self.result.get('saved_files'))
        self.assertFalse(list(self.root.glob('.androp-huawei-*')))
        self.assertEqual({p.name: p.read_bytes() for p in self.destination.iterdir()},
                         {'first.txt': b'original'})

    def test_retransmitted_ack_and_nonconsecutive_ids(self):
        reader = self.start([control(7, 5), header(17, 'last.txt', 3), data(17, b'two'),
                             control(7, 5), control(7, 17)])
        for _ in range(4):
            next(reader)
        self.assertTrue(self.result['dfile_done_sent'])
        self.assertFalse(self.result.get('file_received'))
        self.assertFalse((self.root / 'staging').exists())
        list(reader)
        self.assertTrue(self.result['dfile_done_ack_verified'])
        self.assertEqual((self.destination / 'first.txt').read_bytes(), b'original')
        self.assertEqual((self.destination / 'first (1).txt').read_bytes(), b'one')
        self.assertEqual((self.destination / 'last.txt').read_bytes(), b'two')

    def test_duplicate_names_count_size_and_id_reuse(self):
        for frame, reason in (
            (header(6, 'FIRST.txt', 3), 'duplicate batch basename'),
            (header(6, 'last.txt', 3, count=2), 'batch count mismatch'),
            (header(6, 'last.txt', 3, count=0), 'batch count mismatch'),
            (header(6, 'last.txt', 2), 'metadata total'),
            (header(6, 'last.txt', 4), 'metadata total'),
            (header(5, 'last.txt', 3), 'transaction mismatch'),
            (control(7, 6), 'unexpected batch DONE ACK'),
        ):
            with self.subTest(reason=reason):
                reader = self.start([frame])
                with self.assertRaisesRegex(ValueError, reason):
                    next(reader)
                self.assert_unpublished()

    def test_requires_new_preview(self):
        reader = self.start([header(6, 'last.txt', 3)], preview=False)
        with self.assertRaisesRegex(ValueError, 'unsupported batch receive stage'):
            next(reader)
        self.assert_unpublished()

    def test_early_next_preview_waits_for_authenticated_group_ack(self):
        def stream():
            local, remote = socket.socketpair()
            return SimpleNamespace(stdout=self.enterContext(local)), self.enterContext(remote)

        main, cancel = stream()
        previews, next_preview = stream()
        files, ack = stream()
        result = {'preview_ack_sent': True}
        reader = batch.receive(transfer, framing, SimpleNamespace(stdin=io.BytesIO()), KEY,
                               batch.IncomingBatch(2, 3), self.root / 'stage', result, lambda: None)
        self.addCleanup(reader.close)
        def ready():
            return framing.ready_channels(main, previews, files, result, 0)
        with patch.object(transfer, 'read_dfile_frame', side_effect=[
                unpack(transfer.dfile_settings()), header(5, 'empty', 0), control(7, 5)]):
            next(reader)
            next(reader)
            next_preview.sendall(b'preview')
            self.assertEqual(ready(), [])
            cancel.sendall(b'control')
            self.assertEqual(ready(), [main.stdout])
            main.stdout.recv(7)
            ack.sendall(b'ack')
            self.assertEqual(ready(), [files.stdout])
            files.stdout.recv(3)
            next(reader)
            self.assertFalse(result['preview_ack_sent'])
            self.assertEqual(ready(), [previews.stdout])
            self.assertEqual(previews.stdout.recv(7), b'preview')

    def test_missing_wrong_or_corrupt_final_ack(self):
        for ack in (BrokenPipeError(), control(7, 19), control(7, 6, b'bad')):
            with self.subTest(ack=type(ack)):
                reader = self.start([header(6, 'last.txt', 3), data(6, b'two'), ack])
                with self.assertRaises((ValueError, BrokenPipeError)):
                    list(reader)
                self.assert_unpublished()

    def test_cancel_between_groups_or_during_second(self):
        for frames in ([], [header(6, 'last.txt', 3)]):
            reader = self.start(frames)
            for _ in frames:
                next(reader)
            reader.close()
            self.assert_unpublished()

    def test_unauthenticated_or_excessive_retransmissions_fail(self):
        ack, payload = control(7, 5)
        corrupt = (ack, payload[:-1] + bytes([payload[-1] ^ 1]))
        for frames in ([corrupt], [(ack, payload)] * 65):
            reader = self.start(frames)
            with self.assertRaisesRegex(ValueError, 'integrity|too many repeated'):
                list(reader)
            self.assert_unpublished()

    def test_final_publication_failure_is_not_success(self):
        def fail(folder, records):
            self.assertEqual(len(records), 2)
            raise OSError('destination unavailable')
        reader = self.start([header(6, 'last.txt', 3), data(6, b'two'), control(7, 6)], publish=fail)
        with self.assertRaisesRegex(OSError, 'destination unavailable'):
            list(reader)
        self.assert_unpublished()
