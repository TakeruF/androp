# SPDX-License-Identifier: GPL-3.0-only
"""DFile batch invariants under coalesced writes and split metadata."""
import io
import os
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_huawei_probes import load, transfer


batch = transfer.batch_files
framing = load('huawei-receive-channels')
KEY = b'k' * 32


def frame(packet):
    return struct.unpack_from('!BBHHH', packet)[:4], packet[8:]


def control(kind, payload):
    return frame(transfer.dfile_encrypt_control(KEY, transfer.dfile_packet(kind, 0, 1, payload)))


def header(count, *entries):
    payload = struct.pack('!H', count)
    for file_id, name, size in entries:
        name = name.encode()
        payload += struct.pack('!HQH', file_id, size, len(name)) + name
    return control(1, payload)


class IndexedHeaders(unittest.TestCase):
    def start(self, count, size, frames):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.destination = root / 'out'
        self.result = {'preview_ack_sent': True}
        self.enterContext(patch.object(transfer, 'read_dfile_frame',
                                       side_effect=[frame(transfer.dfile_settings()), *frames]))
        reader = batch.receive(transfer, framing, SimpleNamespace(stdin=io.BytesIO()), KEY,
                               batch.IncomingBatch(count, size), self.destination, self.result, lambda: None)
        self.addCleanup(reader.close)
        next(reader)
        return reader

    def test_normalized_name_collisions_and_changed_ids_across_headers(self):
        for name, replacement, error in [
            ('IMG.jpg', (2, 'img.JPG', 0), 'duplicate batch basename'),
            ('ガ.txt', (2, 'カ\u3099.txt', 0), 'duplicate batch basename'),
            ('a', (1, 'b', 0), 'file ID changed'),
            ('a', (1, 'a', 1), 'file ID changed'),
        ]:
            with self.subTest(name=name, replacement=replacement):
                reader = self.start(2, 0, [header(2, (1, name, 0)), header(2, replacement)])
                next(reader)
                with self.assertRaisesRegex(ValueError, error):
                    next(reader)
                self.assertFalse(self.destination.exists())
                self.assertNotIn('dfile_done_sent', self.result)

    def test_completed_data_before_final_header_and_replayed_empty_file_publish_once(self):
        first = header(3, (1, 'a', 1), (2, 'b', 0))
        last = header(3, (3, 'c', 1))
        def data(i):
            return frame(transfer.dfile_data_chunk(KEY, b'x', 0, 3, file_id=i))
        reader = self.start(3, 2, [first, data(1), first, last, first, data(3), control(7, b'')])
        for _ in range(3):
            next(reader)
            self.assertFalse(self.destination.exists())
        next(reader)
        self.assertEqual([r['file_id'] for r in self.result['received_files']], [1, 2])
        self.assertNotIn('dfile_done_sent', self.result)
        list(reader)
        self.assertEqual([r['file_id'] for r in self.result['received_files']], [1, 2, 3])
        self.assertEqual(self.result['received_progress_bytes'], 2)
        self.assertTrue(self.result['dfile_done_ack_verified'])
        self.assertEqual({p.name: p.read_bytes() for p in self.destination.iterdir()},
                         {'a': b'x', 'b': b'', 'c': b'x'})

    def test_name_checks_grow_linearly_for_fragmented_offers(self):
        count = 128
        frames = [header(count, (i, f'{i}.bin', 1)) for i in range(1, count + 1)]
        reader = self.start(count, count, frames)
        with patch.object(batch, 'safe_name', wraps=batch.safe_name) as normalize:
            for _ in frames:
                next(reader)
            self.assertLessEqual(normalize.call_count, 2 * count)
        self.assertFalse(self.destination.exists())


class BatchWriteTests(unittest.TestCase):
    def test_small_files_checkpoint_on_control_boundaries_and_include_all_ids(self):
        count = 100
        source = batch.Batch([batch.File(str(i).encode(), b'x' if i % 2 else b'') for i in range(count)])
        ids = list(range(1, count + 1))
        request = struct.pack('!100H', *reversed(ids))
        state, snapshots = {}, []
        def save():
            snapshots.append((state['data_bytes_queued'], state['batch_file_ids_queued'],
                              state.get('dfile_done_ack_sent', False)))
        with patch.object(batch, 'time', SimpleNamespace(monotonic=lambda: 1.0)), \
                patch.object(transfer, 'read_dfile_frame', side_effect=[control(2, request), control(6, request)]):
            batch.send(transfer, SimpleNamespace(stdin=io.BytesIO()), KEY, source, state, save)
        self.assertEqual(snapshots, [(source.size, ids, False), (source.size, ids, True)])
        self.assertEqual(state['batch_file_ids_done'], ids)

    def test_progress_during_slow_file_never_marks_interrupted_file_as_queued(self):
        slow = batch.File(b'b', b'y' * 5000)
        source = batch.Batch([batch.File(b'a', b'x'), slow])
        request = struct.pack('!HH', 1, 2)
        state, snapshots = {}, []
        now = 1.0
        def interrupted():
            nonlocal now
            for now in (1.1, 1.25, 1.3):
                yield b'y' * 1422
            raise OSError('source interrupted')
        def save():
            snapshots.append((state['data_bytes_queued'], list(state['batch_file_ids_queued'])))
        with patch.object(slow, 'chunks', interrupted), \
                patch.object(batch, 'time', SimpleNamespace(monotonic=lambda: now)), \
                patch.object(transfer, 'read_dfile_frame', side_effect=[control(2, request)]):
            with self.assertRaisesRegex(OSError, 'source interrupted'):
                batch.send(transfer, SimpleNamespace(stdin=io.BytesIO()), KEY, source, state, save)
        self.assertEqual(snapshots, [(1 + 2 * 1422, [1])])
        self.assertNotIn('dfile_done_ack_sent', state)

    def test_coalesced_data_flushes_at_each_file_end_and_handles_partial_writes(self):
        source = batch.Batch([batch.File(b'a', b'x' * (1422 * 50 + 1)), batch.File(b'b', b'y')])
        ids = struct.pack('!HH', 1, 2)
        writes, result = [], {}
        write = os.write
        def partial(fd, view):
            if not writes or writes[-1][1] == writes[-1][0]:
                writes.append([len(view), 0])
            n = write(fd, view[:8192])
            writes[-1][1] += n
            return n
        with tempfile.TemporaryFile() as out, patch.object(batch.os, 'write', partial), \
                patch.object(transfer, 'read_dfile_frame', side_effect=[control(2, ids), control(6, ids)]):
            batch.send(transfer, SimpleNamespace(stdin=out), KEY, source, result, lambda: None)
            out.seek(0)
            wire = out.read()
        # HEADER, one full DATA buffer, two file tails, DONE ACK.
        self.assertEqual(len(writes), 5)
        self.assertTrue(60 * 1024 <= writes[1][0] < 60 * 1024 + 1472)
        self.assertTrue(all(total == written for total, written in writes))
        contents = {1: bytearray(), 2: bytearray()}
        sequence = {1: 0, 2: 0}
        while wire:
            kind, flags, session, transaction, size = struct.unpack_from('!BBHHH', wire)
            payload, wire = wire[8:8 + size], wire[8 + size:]
            if kind == 4:
                file_id = struct.unpack_from('!H', payload)[0]
                contents[file_id].extend(framing.decrypt_data_chunk(
                    KEY, (kind, flags, session, transaction), payload, sequence[file_id], file_id=file_id))
                sequence[file_id] += 1
        self.assertEqual(list(contents.values()), [entry.content for entry in source.entries])
        self.assertTrue(result['dfile_done_ack_sent'])
