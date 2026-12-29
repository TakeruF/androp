# SPDX-License-Identifier: GPL-3.0-only
"""Huawei DFile transactions sharing one accepted offer and two live local streams."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
from pathlib import Path
import socket
import tempfile
from types import SimpleNamespace
import unittest

from test_huawei_probes import load, transfer
from test_huawei_runtime import publish_files


@contextmanager
def channel(sock):
    with sock, sock.makefile('wb', 0) as stdin, sock.makefile('rb', 0) as stdout:
        yield SimpleNamespace(stdin=stdin, stdout=stdout, buffer_dfile_reads=True)


class HuaweiGroupLoopbackTests(unittest.TestCase):
    def test_137_files_with_mixed_partial_group(self):
        self.round_trip(137)

    def test_201_files_with_empty_final_transaction(self):
        self.round_trip(201)

    def test_500_files_with_five_full_transactions(self):
        self.round_trip(500)

    def round_trip(self, count):
        batch = transfer.batch_files
        framing = load('huawei-receive-channels')
        device = b'0123456789ABCDEF'
        key, session_key, byte_key = b'k' * 32, b's' * 32, b'b' * 32
        # Each full group needs several metadata frames. Reused file IDs
        # refer to different contents, including empty and multi-frame files.
        sizes = (0, 1, 1421, 1422, 1423, 8192, 23, 4096)
        entries = [
            batch.File(f'{i:04d}-分组传输.bin'.encode(),
                       bytes([i % 251]) * sizes[i % len(sizes)])
            for i in range(count)
        ]
        groups = [batch.Batch(entries[i:i + 100]) for i in range(0, count, 100)]
        outgoing = batch.Batch(entries)
        offer = batch.IncomingBatch(count, outgoing.size)
        received = {'preview_ack_sent': False}
        boundaries = []

        def acknowledge_preview(stream):
            seq, flags, plain = framing.read_bytes(stream, byte_key)
            self.assertEqual((seq, flags), (len(boundaries), 0))
            body = transfer.decrypt_frame(transfer.auth.frame(9, 0, plain), session_key)
            framing.fixture_preview(transfer, body, offer, diagnostics=received)
            fields = dict(transfer.tlvs(transfer.auth.unwrap_tlv(body, 8)))
            self.assertEqual(fields[11], b'|'.join(e.name for e in groups[seq].entries))
            reply = transfer.auth.tlv(1, transfer.auth.tlv(8, b'previewOK'))
            inner = transfer.encrypted_frame(device, session_key, reply, 0)[24:]
            stream.stdin.write(framing.bytes_frame(byte_key, inner))
            stream.stdin.flush()
            received['preview_ack_sent'] = True

        def receive_groups():
            with channel(receiver) as process, channel(preview_receiver) as previews:
                for _ in batch.receive(transfer, framing, process, key, offer, stage, received,
                                       lambda: None, lambda folder, records: publish_files(folder, destination)):
                    if received['preview_ack_sent'] is False:
                        # The first preview follows SETTINGS. Subsequent ones
                        # require the previous transaction's verified DONE ACK.
                        self.assertFalse(received.get('file_received'))
                        self.assertFalse(received.get('dfile_done_ack_verified'))
                        self.assertFalse(any(destination.iterdir()))
                        self.assertEqual(received.get('received_progress_bytes', 0),
                                         sum(group.size for group in groups[:len(boundaries)]))
                        acknowledge_preview(previews)
                        boundaries.append(received['dfile_frame_counts'].get('7', 0))
                # No extra preview may remain queued after the final group.
                with self.assertRaises(framing.ByteChannelClosed):
                    framing.read_bytes(previews, byte_key)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            stage = root / 'staging'
            destination = root / 'Downloads'
            destination.mkdir()
            with ThreadPoolExecutor(max_workers=1) as pool:
                sender, receiver = socket.socketpair()
                preview_sender, preview_receiver = socket.socketpair()
                worker = pool.submit(receive_groups)
                try:
                    with channel(sender) as process, channel(preview_sender) as previews:
                        process.stdin.write(transfer.dfile_settings())
                        header, _ = transfer.read_dfile_frame(process, 5)
                        self.assertEqual(header[0], 8)
                        sent = {'file_channel_acknowledged': True, 'dfile_settings_verified': True}
                        transfer.send_file_groups(transfer, process, key, previews, byte_key,
                                                  device, session_key, outgoing, sent, lambda: None)
                finally:
                    worker.result(timeout=30)

            self.assertTrue(sent['file_preview_ack_verified'])
            self.assertTrue(sent['dfile_done_ack_sent'])
            self.assertEqual(sent['batch_files_completed'], count)
            self.assertEqual(sent['data_bytes_queued'], offer.size)
            self.assertEqual(boundaries, list(range(len(groups))))
            counts = received['dfile_frame_counts']
            self.assertEqual(counts['8'], 1)
            self.assertGreater(counts['1'], len(groups))
            self.assertEqual(counts['7'], len(groups))
            self.assertTrue(received['dfile_done_ack_verified'])
            self.assertTrue(received['file_received'])
            self.assertTrue(received['saved_content_verified'])
            self.assertEqual(received['received_progress_bytes'], offer.size)
            self.assertEqual(len(received['saved_files']), count)
            self.assertEqual([r['file_id'] for r in received['received_files']], list(range(1, count + 1)))
            self.assertEqual({p.name for p in destination.iterdir()}, {e.name.decode() for e in entries})
            for entry in entries:
                with (destination / entry.name.decode()).open('rb') as source:
                    self.assertEqual(hashlib.file_digest(source, 'sha256').hexdigest(), entry.sha256)
            self.assertFalse(list(root.glob('.androp-huawei-*')))
            self.assertFalse(stage.exists() and any(stage.iterdir()))
