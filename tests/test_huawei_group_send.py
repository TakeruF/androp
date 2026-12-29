# SPDX-License-Identifier: GPL-3.0-only
"""Replay a Huawei receiver's authenticated preview and DFile controls offline."""
import io
import json
import os
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from test_huawei_probes import load, transfer as t


b = t.batch_files
framing = load('huawei-receive-channels')
DEVICE = b'0123456789ABCDEF'
SESSION, BYTE, FILE = b's' * 32, b'b' * 32, b'f' * 32


def response(field, value):
    body = t.auth.tlv(1, t.auth.tlv(field, value))
    inner = t.encrypted_frame(DEVICE, SESSION, body, 0)[24:]
    return framing.bytes_frame(BYTE, inner)


ACK = response(8, b'previewOK')
PROGRESS = response(9, b'dfileRecvPercent=60.000004')


def control(kind, tid, count):
    ids = struct.pack('!' + 'H' * count, *range(1, count + 1))
    wire = t.dfile_encrypt_control(FILE, t.dfile_packet(kind, 0, tid, ids))
    return struct.unpack_from('!BBHH', wire), wire[8:]


class GroupedSend(unittest.TestCase):
    def send(self, count, replies, controls):
        entries = [b.File(f'写真-{i}.jpg'.encode(), bytes([i % 256]) * (0, 1, 1422, 1423)[i % 4])
                   for i in range(count)]
        self.batch = b.Batch(entries)
        self.result = {'file_channel_acknowledged': True, 'dfile_settings_verified': True}
        self.snapshots = []
        self.files, self.previews = io.BytesIO(), io.BytesIO()
        read, write = os.pipe()
        with os.fdopen(read, 'rb', buffering=0) as stream:
            with os.fdopen(write, 'wb') as pipe:
                pipe.write(replies)
            with patch.object(t, 'read_dfile_frame', side_effect=controls):
                t.send_file_groups(t, SimpleNamespace(stdin=self.files), FILE,
                                   SimpleNamespace(stdin=self.previews, stdout=stream),
                                   BYTE, DEVICE, SESSION, self.batch, self.result,
                                   lambda: self.snapshots.append(self.result.copy()))

    def test_boundaries_and_remainder(self):
        for counts in ([1], [100], [100, 1], [100, 100, 3], [100] * 5):
            with self.subTest(groups=counts):
                controls = [control(kind, tid, count) for tid, count in enumerate(counts, 1)
                            for kind in (2, 6)]
                self.send(sum(counts), ACK + (PROGRESS + ACK) * (len(counts) - 1), controls)
                self.assertTrue(self.result['dfile_transfer_done_received'])
                self.assertTrue(self.result['dfile_done_ack_sent'])
                self.assertEqual(self.result['batch_files_completed'], sum(counts))
                self.assertFalse(any(s.get('dfile_transfer_done_received') or s.get('dfile_done_ack_sent')
                                     for s in self.snapshots[:-1]))
                progress = [s.get('data_bytes_queued', 0) for s in self.snapshots]
                self.assertEqual(progress, sorted(progress))
                self.assertEqual(progress[-1], self.batch.size)
                self.verify_packets(counts)

    def verify_packets(self, counts):
        self.files.seek(0)
        self.previews.seek(0)
        start = 0
        for part, count in enumerate(counts):
            group = b.Batch(self.batch.entries[start:start + count])
            start += count
            _, sequence, _, length = struct.unpack('<IIII', self.previews.read(16))
            self.assertEqual(sequence, part)
            packet = self.previews.read(length)
            inner = AESGCM(BYTE).decrypt(packet[:12], packet[12:], None)
            self.assertEqual(t.decrypt_frame(t.auth.frame(9, sequence, inner), SESSION),
                             t.file_preview([entry.name.decode() for entry in group.entries]))
            headers = {}
            chunks = {i: [] for i in range(1, count + 1)}
            while True:
                kind, flags, session, tid, size = struct.unpack('!BBHHH', self.files.read(8))
                self.assertEqual(tid, part + 1)
                header = (kind, flags, session, tid)
                payload = self.files.read(size)
                if kind == 4:
                    index = struct.unpack_from('!H', payload)[0]
                    data = framing.decrypt_data_chunk(FILE, header, payload, len(chunks[index]), index)
                    chunks[index].append(data)
                    continue
                decoded = t.dfile_decrypt_control(FILE, header, payload)
                if kind == 7:
                    self.assertEqual(decoded, b'')
                    break
                self.assertEqual(kind, 1)
                headers.update(b.parse_header(decoded, group))
            for index, entry in enumerate(group.entries, 1):
                self.assertEqual(headers[index].name, entry.name)
                self.assertEqual(b''.join(chunks[index]), entry.content)
        self.assertEqual(self.previews.read(), b'')
        self.assertEqual(self.files.read(), b'')

    def test_next_preview_must_be_acknowledged(self):
        for reply in (PROGRESS, response(4, b'receiverCancel') + ACK,
                      response(9, b'private-unknown-field') + ACK,
                      response(9, b'dfileRecvPercent=999') + ACK,
                      PROGRESS * 16 + ACK, PROGRESS[:-1] + bytes([PROGRESS[-1] ^ 1]) + ACK):
            with self.subTest(length=len(reply)), self.assertRaises(ValueError):
                self.send(101, ACK + reply, [control(2, 1, 100), control(6, 1, 100)])
            self.assertEqual(self.result['batch_files_completed'], 100)
            self.assertFalse(self.result['file_preview_ack_verified'])
            self.assertNotIn('private-unknown-field', json.dumps(self.result))
            self.assertFalse(any(s.get('dfile_transfer_done_received') for s in self.snapshots))

    def test_cancel_or_disconnect_during_second_transaction(self):
        for failure in (control(9, 2, 1), BrokenPipeError('disconnected')):
            with self.subTest(failure=type(failure)), self.assertRaises((ValueError, BrokenPipeError)):
                self.send(201, ACK + PROGRESS + ACK,
                          [control(2, 1, 100), control(6, 1, 100), control(2, 2, 100), failure])
            self.assertEqual(self.result['batch_files_completed'], 100)
            self.assertEqual(self.result['dfile_transaction'], 2)
            self.assertFalse(any(s.get('dfile_transfer_done_received') for s in self.snapshots))
            self.assertFalse(self.result.get('dfile_done_ack_sent'))

    def test_partial_previous_done_does_not_desynchronize_the_next_group(self):
        piece = b.Batch([b.File(b'a', b'x')])
        def wire(kind, tid):
            header, payload = control(kind, tid, 1)
            return struct.pack('!BBHHH', *header, len(payload)) + payload
        read, write = os.pipe()
        with os.fdopen(read, 'rb', buffering=0) as stream, os.fdopen(write, 'wb', buffering=0) as pipe:
            channel = SimpleNamespace(stdin=io.BytesIO(), stdout=stream)
            done = wire(6, 1)
            pipe.write(wire(2, 1) + done + done[:5])
            b.send(t, channel, FILE, piece, {}, lambda: None, tid=1)
            pipe.write(done[5:] + wire(2, 2) + wire(6, 2))
            state = {}
            b.send(t, channel, FILE, piece, state, lambda: None, tid=2)
            self.assertTrue(state['dfile_done_ack_sent'])
            self.assertEqual(state['data_bytes_queued'], 1)

    def test_previous_done_cannot_complete_next_transaction(self):
        # Both groups have exactly the same local file IDs. A repeated
        # authenticated DONE must be ignored without counting it twice.
        controls = [control(2, 1, 100), control(6, 1, 100), control(2, 2, 100),
                    control(6, 1, 100), BrokenPipeError('missing second DONE')]
        with self.assertRaises(BrokenPipeError):
            self.send(200, ACK + ACK, controls)
        self.assertEqual(self.result['batch_files_completed'], 100)
        self.assertFalse(self.result.get('dfile_transfer_done_received'))
        self.assertFalse(self.result.get('dfile_done_ack_sent'))
