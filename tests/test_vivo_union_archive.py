# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors
"""Offline checks for native vivo and HONOR peer streams, independent of vivo PC ZIPs."""
import asyncio
import hashlib
import io
from pathlib import Path
import struct
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import android_files as files


def record(name, data, extra=b''):
    encoded = name.encode()
    time = (12 << 11) | (34 << 5) | 28
    date = ((2024 - 1980) << 9) | (2 << 5) | 29
    return struct.pack('<4s5H3I2H', b'PK\x03\x04', 10, 0x800, 0, time, date, zlib.crc32(data),
                       len(data), len(data), len(encoded), len(extra)) + encoded + extra + data


async def fragments(data, step):
    for start in range(0, len(data), step):
        yield data[start:start + step]


class VivoUnionArchiveTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.dest = self.root / 'Downloads'
        self.dest.mkdir()
        self.spool = self.root / 'unused.zip'
        self.name = '文書 café.txt'
        self.data = b'sample contents'
        self.raw = record(self.name, self.data)
        self.saved = []
        self.progress = []

    async def receive(self, chunks, **options):
        metadata = dict(count=1, total=len(self.data), expected_name=self.name,
                        progress=lambda n, size: self.progress.append((n, size)))
        metadata.update(options)
        return await files.receive_vivo_union_archive(
            chunks, self.spool, self.dest, saved=self.saved, **metadata)

    def assert_clean(self):
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertEqual(self.saved, [])
        self.assertFalse(self.spool.exists())

    async def reject(self, raw, **options):
        with self.assertRaises(ValueError):
            await self.receive(fragments(raw, 7), **options)
        self.assert_clean()

    async def test_fragmented_utf8_quarantine_and_no_overwrite(self):
        original = self.dest / self.name
        original.write_bytes(b'existing')
        self.spool.write_bytes(b'untouched')
        with patch.object(files, 'mark_download') as mark:
            result = await self.receive(fragments(self.raw, 1))
        mark.assert_called_once()
        path = self.dest / '文書 café (1).txt'
        self.assertEqual(original.read_bytes(), b'existing')
        self.assertEqual(self.spool.read_bytes(), b'untouched')
        self.assertEqual(path.read_bytes(), self.data)
        self.assertEqual(set(self.dest.iterdir()), {path, original})
        self.assertIs(result, self.saved)
        self.assertEqual(result, [{'path': str(path), 'bytes': len(self.data),
                                   'sha256': hashlib.sha256(self.data).hexdigest()}])
        self.assertEqual(self.progress[-1], (len(self.data), len(self.data)))

    async def test_large_input_is_processed_in_bounded_blocks(self):
        data = bytes(range(256)) * 64
        raw = record(self.name, data)
        crc = zlib.crc32
        sizes = []

        def observe(block, previous):
            sizes.append(len(block))
            return crc(block, previous)

        with patch.object(files, 'COPY_CHUNK', 1024), patch.object(files.zlib, 'crc32', observe):
            await self.receive(fragments(raw, len(raw)), total=len(data))
        self.assertEqual(sizes, [1024] * 16)
        self.assertEqual((self.dest / self.name).read_bytes(), data)
        self.assertEqual(self.progress, [(n, len(data)) for n in range(1024, len(data) + 1, 1024)])

    async def test_only_one_approved_nonempty_basename(self):
        for count in (True, 1.0, 0, 2):
            await self.reject(self.raw, count=count)
        for total in (True, float('nan'), 0, -1, 0xffffffff, 0x100000000, len(self.data) - 1):
            await self.reject(self.raw, total=total)
        await self.reject(record(self.name, b''), total=0)
        await self.reject(self.raw, expected_name=None)
        for name in ('', '.', '..', ' ', '/file', '1/file', '../file', 'a\\file', 'C:file',
                     'content://docs/a', 'a\x00b', 'a\nb', 'a\u202eb', 'a\x7fb', '文' * 81):
            with self.subTest(name=name):
                await self.reject(record(name, self.data), expected_name=name)
        for name in ('1/' + self.name, self.name.upper(), '文書 cafe\u0301.txt'):
            await self.reject(record(name, self.data))

    async def test_android_origin_is_only_a_label(self):
        for index, (label, extra) in enumerate([
            ('/storage/emulated/0/Download/' + self.name, b'1700000000000'),
            ('/storage/emulated/10/' + self.name, b''),
            ('content://media/external/file/42', b''),
            ('content://media/external_primary/images/media/24', b''),
        ]):
            with self.subTest(index=index):
                self.saved.clear()
                await self.receive(fragments(record(label, self.data, extra), 1))
                path = self.dest / self.name
                self.assertEqual(list(self.dest.iterdir()), [path])
                self.assertEqual(Path(self.saved[0]['path']), path)
                self.assertEqual(path.read_bytes(), self.data)
                path.unlink()

    async def test_rejects_unknown_origins_and_unused_fields(self):
        prefix = '/storage/emulated/0/'
        for label in ('/tmp/' + self.name, prefix + 'other.txt', prefix + '../' + self.name,
                      prefix + 'sub//' + self.name, prefix + 'a\\b/' + self.name,
                      prefix + 'a\x00/' + self.name, prefix + 'a' * 4096 + '/' + self.name,
                      'content://docs/external/file/42', 'content://media/external/file/../42',
                      'content://media/external/file/42?query', 'content://media/external/file/42/' + self.name,
                      'file://' + prefix + self.name):
            with self.subTest(label=label[:48]):
                await self.reject(record(label, self.data))
        for label, extra in ((prefix + self.name, b'0' * 12),
                             (prefix + self.name, b'000000000000!'),
                             (self.name, b'1700000000000'),
                             ('content://media/external/file/42', b'1700000000000')):
            await self.reject(record(label, self.data, extra))

    async def test_file_timestamp_is_a_canonical_nonzero_java_long(self):
        label = '/storage/emulated/0/Download/' + self.name
        # Jan 1, 2000 UTC, then both end points of the wire integer type.
        for stamp in (946684800000, 1, -(1 << 63), (1 << 63) - 1):
            with self.subTest(stamp=stamp):
                self.saved.clear()
                raw = record(label, self.data, str(stamp).encode())
                await self.receive(fragments(raw, 1))
                path = self.dest / self.name
                self.assertEqual(path.read_bytes(), self.data)
                path.unlink()
        self.saved.clear()
        for extra in (b'0', b'-0', b'0000000000001', b'0000000000000', b'+123', b'12_3',
                      b'123\n', b'123\0', b'9223372036854775808', b'-9223372036854775809',
                      b'1' * 21):
            with self.subTest(extra=extra):
                await self.reject(record(label, self.data, extra))
        await self.reject(record('content://media/external/file/42', self.data, b'946684800000'))

    async def test_android_labels_require_an_explicit_peer_trial(self):
        for label in ('/storage/emulated/0/Download/' + self.name, 'content://media/external/file/42'):
            with self.assertRaisesRegex(ValueError, 'Unsafe archive path'):
                await files.receive_archive(fragments(record(label, self.data), 11),
                                            self.spool, self.dest, 1, len(self.data),
                                            lambda *_: None, self.saved)
            self.assertEqual(self.saved, [])
            self.assertEqual(list(self.dest.iterdir()), [])

    async def test_requires_exact_local_header_and_crc(self):
        for offset, fmt, value in (
            (0, 'I', 0), (4, 'H', 20), (6, 'H', 0), (6, 'H', 0x808), (6, 'H', 0x801),
            (8, 'H', 8), (10, 'H', 0xffff), (12, 'H', 0), (14, 'I', 0),
            (18, 'I', 0xffffffff), (22, 'I', 0xffffffff), (26, 'H', 0xffff), (28, 'H', 1),
        ):
            with self.subTest(offset=offset, value=value):
                damaged = bytearray(self.raw)
                struct.pack_into('<' + fmt, damaged, offset, value)
                await self.reject(damaged)
        await self.reject(self.raw[:30] + b'\xff' + self.raw[31:])
        await self.reject(self.raw[:-1] + b'!')

    async def test_all_truncations_and_trailing_bytes_are_rejected(self):
        for end in range(len(self.raw)):
            with self.subTest(end=end):
                await self.reject(self.raw[:end])
        for tail in (b'\0', b'PK\x01\x02', b'PK\x05\x06', record('other.txt', b'abc')):
            await self.reject(self.raw + tail)
        await self.reject(b'prefix' + self.raw)

    async def test_eof_is_required_even_if_payload_is_complete(self):
        async def interrupted():
            yield self.raw
            self.assertFalse((self.dest / self.name).exists())
            self.assertFalse(self.saved)
            raise ConnectionError('stream interrupted')

        with self.assertRaises(ConnectionError):
            await self.receive(interrupted())
        self.assert_clean()

    async def test_cancellation_before_eof(self):
        waiting = asyncio.Event()

        async def stalled():
            yield self.raw
            waiting.set()
            await asyncio.Event().wait()

        task = asyncio.create_task(self.receive(stalled()))
        await asyncio.wait_for(waiting.wait(), 3)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assert_clean()

    async def test_cancel_in_flight_publication_removes_only_our_link(self):
        linked = threading.Event()
        release = threading.Event()
        publish = files._publish

        def paused(*args):
            publish(*args)
            linked.set()
            release.wait(5)

        with patch.object(files, '_publish', paused):
            task = asyncio.create_task(self.receive(fragments(self.raw, 7)))
            try:
                self.assertTrue(await asyncio.to_thread(linked.wait, 3))
                task.cancel()
                await asyncio.sleep(0)
                task.cancel()
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assert_clean()

    async def test_quarantine_or_progress_failure_leaves_no_file(self):
        with patch.object(files, 'mark_download', side_effect=OSError('quarantine failed')):
            with self.assertRaises(OSError):
                await self.receive(fragments(self.raw, 7))
        self.assert_clean()

        def fail(*_):
            raise RuntimeError('progress failed')

        with self.assertRaises(RuntimeError):
            await self.receive(fragments(self.raw, 7), progress=fail)
        self.assert_clean()

    async def test_rollback_preserves_an_independent_replacement(self):
        target = self.dest / self.name

        def replace(*_):
            self.assertEqual(target.read_bytes(), self.data)
            target.unlink()
            target.write_bytes(b'unrelated')
            raise RuntimeError('progress failed')

        with self.assertRaises(RuntimeError):
            await self.receive(fragments(self.raw, 7), progress=replace)
        self.assertEqual(target.read_bytes(), b'unrelated')
        self.assertEqual(list(self.dest.iterdir()), [target])
        self.assertFalse(self.saved)


class HonorUnionArchiveTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def honorshare(entries):
        # HnNearby 16.0.0.21 l51$a.d adds ZipEntry(name) to a level-0
        # ZipOutputStream without a known size/CRC. Model data descriptors.
        class StreamingBuffer(io.BytesIO):
            def seek(self, *args):
                raise io.UnsupportedOperation()

        out = StreamingBuffer()
        with zipfile.ZipFile(out, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=0) as archive:
            for label, data in entries:
                archive.writestr(label, data)
        return out.getvalue()

    async def test_duplicate_names_from_honor_are_flattened_without_overwrite(self):
        # l51$a.j prefixes a duplicate with <stem>_<counter>/.
        members = [('旅行.v1.txt', b'one'), ('旅行.v1_1/旅行.v1.txt', b'two'),
                   ('旅行.v1_2/旅行.v1.txt', b'three')]
        raw = self.honorshare(members)
        self.assertEqual(raw.count(b'PK\x07\x08'), 3)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            dest = root / 'received'
            dest.mkdir()
            existing = dest / '旅行.v1.txt'
            existing.write_bytes(b'original')
            total = sum(len(data) for _, data in members)
            saved = []
            with patch.object(files, 'mark_download') as mark:
                await files.receive_archive(fragments(raw, 7), root / 'stream.zip', dest,
                                            3, total, lambda *_: None, saved)
            self.assertEqual(mark.call_count, 3)
            self.assertEqual(existing.read_bytes(), b'original')
            names = [dest / f'旅行.v1 ({i}).txt' for i in (1, 2, 3)]
            self.assertEqual(set(dest.iterdir()), {existing, *names})
            self.assertEqual([Path(entry['path']) for entry in saved], names)
            self.assertEqual([path.read_bytes() for path in names], [data for _, data in members])
            self.assertEqual([entry['sha256'] for entry in saved],
                             [hashlib.sha256(data).hexdigest() for _, data in members])

    async def test_honor_stream_is_never_accepted_as_a_vivo_local_record(self):
        raw = self.honorshare([('photo.jpg', b'example')])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with self.assertRaises(ValueError):
                await files.receive_vivo_union_archive(fragments(raw, 7), root / 'stream.zip',
                                                       root, 1, 7, lambda *_: None, [],
                                                       expected_name='photo.jpg')
            self.assertEqual(list(root.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
