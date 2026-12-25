# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors
"""Offline tests for the explicit vivo PC STORED ZIP receiver."""
import asyncio
import hashlib
import io
from pathlib import Path
import stat
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import vivo_archive as files
import android_files
from stream_unzip import CRC32IntegrityError


LARGE_SIZE = 100 << 20
LARGE_SHA = '5fb2b1b6ac834da3bdfd7b954fb5970d98d6be12cbdba2d03906a418dec7282b'


def large_fixture(output):
    """Same offset-marked 64 KiB blocks as scripts/research/vivo_stream.py."""
    block = bytes(range(256)) * 256
    for offset in range(0, LARGE_SIZE, len(block)):
        output.write(offset.to_bytes(8, 'big') + block[8:])


def pc_zip(members, *, late=True, method=zipfile.ZIP_STORED):
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', method) as archive:
        for name, data in members:
            archive.writestr(name, data)
        offsets = [entry.header_offset for entry in archive.infolist()]
    raw = bytearray(output.getvalue())
    if late:
        for offset in offsets:
            struct.pack_into('<I', raw, offset + 14, 0)
    return raw


class VivoPcArchiveTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.dest = self.root / 'Downloads'
        self.dest.mkdir()
        self.saved = []
        self.progress = []

    async def receive(self, raw, count=1, total=4, *, receiver=files.receive_vivo_pc_archive, **options):
        async def chunks():
            step = 17 if len(raw) < 1024 else 65536
            for pos in range(0, len(raw), step):
                yield bytes(raw[pos:pos + step])
        with tempfile.TemporaryDirectory(dir=self.root) as temporary:
            return await receiver(chunks(), Path(temporary) / 'incoming.zip', self.dest, count, total,
                                  lambda n, t: self.progress.append((n, t)), self.saved, **options)

    async def rejects(self, raw, count=1, total=4, **options):
        with self.assertRaises((ValueError, zipfile.BadZipFile)):
            await self.receive(raw, count, total, **options)
        self.assertFalse(self.saved)
        self.assertEqual(list(self.dest.iterdir()), [])

    async def test_late_crc_is_only_accepted_when_explicitly_selected(self):
        raw = pc_zip([('storage/emulated/0/Download/demo.txt', b'data')])
        with self.assertRaises(CRC32IntegrityError):
            await self.receive(raw, receiver=android_files.receive_archive)
        self.assertEqual(list(self.dest.iterdir()), [])
        result = await self.receive(raw)
        path = self.dest / 'demo.txt'
        self.assertEqual(path.read_bytes(), b'data')
        self.assertEqual(result, [{'path': str(path), 'bytes': 4,
                                   'sha256': hashlib.sha256(b'data').hexdigest()}])
        self.assertEqual(self.progress[-1], (4, 4))

    async def test_expected_files_match_unordered_basename_size_pairs_with_multiplicity(self):
        raw = pc_zip([('a/clip', b'a'), ('b/clip', b'b'), ('c/photo', b'cd')])
        for expected in ([], [('clip', 1), ('photo', 2)],
                         [('clip', 1), ('clip', 1), ('photo', 3)],
                         [('clip', 1), ('photo', 1), ('photo', 2)],
                         [('clip', 2), ('clip', 1), ('photo', 1)],
                         [('clip', True), ('clip', 1), ('photo', 2)]):
            with self.subTest(expected=expected):
                await self.rejects(raw, 3, 4, expected_files=expected)
        expected = [('photo', 2), ('clip', 1), ('other/clip', 1)]
        await self.receive(raw, 3, 4, expected_files=expected)
        self.assertEqual((self.dest / 'clip').read_bytes(), b'a')
        self.assertEqual((self.dest / 'clip (1)').read_bytes(), b'b')
        self.assertEqual((self.dest / 'photo').read_bytes(), b'cd')

    async def test_pd2224_sender_path_requires_approved_basename_and_pc_mode(self):
        path = '/storage/emulated/0/Download/送信.bin'
        raw = pc_zip([(path, b'data')])
        approved = [('送信.bin', 4)]
        await self.rejects(raw)
        await self.rejects(raw, receiver=android_files.receive_archive)
        await self.rejects(raw, expected_files=[('Download/送信.bin', 4)])
        await self.rejects(raw, expected_files=[('alias', 4)])
        with zipfile.ZipFile(io.BytesIO(raw)) as archive, self.assertRaises(ValueError):
            android_files.validate_archive(archive, 1, 4)
        await self.receive(raw, expected_files=approved)
        self.assertEqual(list(self.dest.iterdir()), [self.dest / '送信.bin'])
        self.assertEqual((self.dest / '送信.bin').read_bytes(), b'data')

    async def test_pc_media_rows_follow_the_approved_order_and_only_produce_approved_names(self):
        raw = pc_zip([('content://media/external_primary/images/media/123', b'ab'),
                      ('/storage/emulated/0/DCIM/empty', b''),
                      ('content://media/external/downloads/45', b'cd')])
        expected = [('写真.jpg', 2), ('empty', 0), ('文書.pdf', 2)]
        await self.rejects(raw, 3)
        await self.rejects(raw, 3, receiver=android_files.receive_archive)
        await self.rejects(raw, 3, expected_files=[expected[1], expected[0], expected[2]])
        await self.rejects(raw, 3, expected_files=[expected[0], ('renamed', 0), expected[2]])
        await self.rejects(raw, 3, expected_files=[expected[0], expected[1], ('写真.JPG', 2)])
        await self.receive(raw, 3, expected_files=expected)
        self.assertEqual({p.name: p.read_bytes() for p in self.dest.iterdir()},
                         {'写真.jpg': b'ab', 'empty': b'', '文書.pdf': b'cd'})
        self.assertNotIn('content:', str(self.saved))

    async def test_x300_named_media_rows_and_relative_storage_in_the_same_archive(self):
        row = 'content://media/external_primary/images/media/123'
        path = 'storage/emulated/0/Download/note.txt'
        expected = [('写真.jpg', 2), ('note.txt', 2)]
        good = pc_zip([(row + '/写真.jpg', b'ab'), (path, b'cd')])
        await self.rejects(good, 2)
        await self.rejects(good, 2, receiver=android_files.receive_archive)
        await self.rejects(good, 2, expected_files=expected[::-1])
        for wrong in ('/other.jpg', '/写真.JPG', '/../写真.jpg', '//写真.jpg', '/folder/写真.jpg',
                      '?v=2/写真.jpg', '/写真.jpg#1', '/%E5%86%99%E7%9C%9F.jpg'):
            await self.rejects(pc_zip([(row + wrong, b'ab'), (path, b'cd')]), 2, expected_files=expected)
        nul = pc_zip([(row + '/写真.jpg!', b'ab'), (path, b'cd')]).replace(b'.jpg!', b'.jpg\0')
        await self.rejects(nul, 2, expected_files=expected)
        for other in (row, row + '/note.txt', 'storage/emulated/1/note.txt',
                      'storage/emulated/0/../note.txt', 'elsewhere/note.txt', 'note.txt'):
            raw = pc_zip([(row + '/写真.jpg', b'ab'), (other, b'cd')])
            await self.rejects(raw, 2, expected_files=expected)
        await self.receive(good, 2, expected_files=expected)
        self.assertEqual({p.name: p.read_bytes() for p in self.dest.iterdir()},
                         {'写真.jpg': b'ab', 'note.txt': b'cd'})
        self.assertNotIn('content:', str(self.saved))

    async def test_pc_opaque_labels_require_exact_media_rows_and_safe_names(self):
        row = 'content://media/external/file/1'
        raw = pc_zip([(row, b'data')])
        for name in ('a/one', '../one', 'unsafe\u202efile', 'one:', 'one\n'):
            await self.rejects(raw, expected_files=[(name, 4)])
        for label in ('content://external/file/123', row + '?key=1', row + '#abc', row + '/../file',
                      row + '%00', row + '\\', row + '٢', 'relative', '/storage/file'):
            with self.subTest(label=label):
                await self.rejects(pc_zip([(row, b'a'), (label, b'bcd')]), 2,
                                   expected_files=[('a', 1), ('b', 3)])
        await self.rejects(raw.replace(row.encode(), row[:-1].encode() + b'\0'), expected_files=[('a', 4)])
        with self.assertWarns(UserWarning):
            repeated = pc_zip([(row, b'ab'), (row, b'cd')])
        await self.rejects(repeated, 2, expected_files=[('X.pdf', 2), ('Y.pdf', 2)])
        await self.rejects(pc_zip([(row, b'')]), total=0, expected_files=[('record', 0)])

    async def test_pc_storage_root_is_narrow_and_unambiguous(self):
        root = '/storage/emulated/0/'
        for prefix in ('/', '/data/', '/storage/emulated/1/', '/storage/emulated/00/',
                       '/sdcard/', '/' + root, root + '/', root + '../', root + './',
                       root + 'abc/../', root + 'abc//', root + 'foo\\', root + 'foo:/',
                       root + 'a\n/', root + 'abc\u202e/'):
            with self.subTest(prefix=prefix):
                await self.rejects(pc_zip([(prefix + 'file', b'data')]), expected_files=[('file', 4)])
        for other, name in [('other', 'other'), (root + 'b/file', 'file'),
                            (root + 'b/FILE', 'FILE')]:
            with self.subTest(other=other):
                raw = pc_zip([(root + 'a/file', b'ab'), (other, b'cd')])
                await self.rejects(raw, 2, expected_files=[('file', 2), (name, 2)])
        pair = pc_zip([(root + 'a/file', b'ab'), (root + 'b/other', b'cd')])
        await self.rejects(pair, 2, expected_files=[('file', 1), ('other', 3)])
        link = zipfile.ZipInfo(root + 'file')
        link.external_attr = (stat.S_IFLNK | 0o600) << 16
        await self.rejects(pc_zip([(link, b'data')]), expected_files=[('file', 4)])

    async def test_all_files_wait_for_eof_and_validation_then_collisions_are_preserved(self):
        raw = pc_zip([('a/映像.txt', b'data'), ('b/映像.txt', b'')], late=False)
        (self.dest / '映像.txt').write_bytes(b'original')
        async def chunks():
            yield raw
            self.assertEqual([p.name for p in self.dest.iterdir()], ['映像.txt'])
            self.assertFalse(self.saved)
        with patch.object(files, 'mark_download', wraps=files.mark_download) as mark:
            await files.receive_vivo_pc_archive(chunks(), self.root / 'pc.zip', self.dest, 2, 4,
                                                lambda *_: None, self.saved)
            self.assertEqual(mark.call_count, 2)
        self.assertEqual((self.dest / '映像.txt').read_bytes(), b'original')
        self.assertEqual((self.dest / '映像 (1).txt').read_bytes(), b'data')
        self.assertEqual((self.dest / '映像 (2).txt').read_bytes(), b'')
        self.assertEqual(len(self.saved), 2)

    async def test_damage_to_last_file_or_directory_publishes_nothing(self):
        raw = pc_zip([('a.txt', b'good'), ('b.txt', b'last-data')])
        crc = raw.rindex(b'PK\x01\x02') + 16
        for index in (raw.index(b'last-data'), crc):
            with self.subTest(index=index):
                damaged = raw.copy()
                damaged[index] ^= 1
                await self.rejects(damaged, 2, 13)
        await self.rejects(raw[:-1], 2, 13)
        await self.rejects(raw + b'trailing', 2, 13)
        await self.rejects(b'prefix' + raw, 2, 13)
        await self.rejects(raw, 2, 12)
        await self.rejects(raw, 1, 13)

    async def test_invalid_local_or_central_metadata(self):
        raw = pc_zip([('demo.txt', b'data')])
        central = raw.index(b'PK\x01\x02')
        for index in (6, 8, 14, 18, 22, 30, central + 8, central + 10, central + 20,
                      central + 24, central + 34, central + 42, central + 46, -14, -12, -10, -6):
            with self.subTest(index=index):
                damaged = raw.copy()
                damaged[index] ^= 1
                await self.rejects(damaged)
        await self.rejects(raw.replace(b'demo.txt', b'demo\x00txt'))
        await self.rejects(pc_zip([('demo.txt', b'data')], method=zipfile.ZIP_DEFLATED))

    async def test_paths_and_link_types_are_rejected_before_publication(self):
        for name in ('/storage/file', 'content://media/file', 'content:media/file',
                     '../escape', 'a/../escape', 'broken//file', 'C:/folder/file',
                     'folder\\file', 'a\nb/file', 'dir/\u202efile', 'a/./file'):
            with self.subTest(name=name):
                await self.rejects(pc_zip([('good', b'ab'), (name, b'cd')]), 2)
        for mode in (stat.S_IFLNK, stat.S_IFDIR, stat.S_IFIFO):
            entry = zipfile.ZipInfo('file')
            entry.external_attr = (mode | 0o600) << 16
            await self.rejects(pc_zip([(entry, b'data')]))
        self.assertFalse((self.root / 'escape').exists())

    async def test_zip64_sizes_and_directory_are_checked(self):
        with patch.object(zipfile, 'ZIP64_LIMIT', 2):
            raw = pc_zip([('demo.txt', b'data')])
        damaged = raw.copy()
        damaged[30 + len('demo.txt') + 4] ^= 1
        await self.rejects(damaged)
        damaged = raw.copy()
        damaged[raw.rindex(b'PK\x06\x06') + 40] ^= 1
        await self.rejects(damaged)
        await self.receive(raw)
        self.assertEqual((self.dest / 'demo.txt').read_bytes(), b'data')

    async def test_spool_and_directory_limits_apply_before_opening_zip(self):
        raw = pc_zip([('demo.txt', b'data')])
        with patch.object(files.zipfile, 'ZipFile', side_effect=AssertionError('must preflight')):
            with patch.object(files, 'MAX_PC_CENTRAL', 32):
                await self.rejects(raw)
            await self.rejects(raw, 10001)
            await self.rejects(raw, 0)
            await self.rejects(raw, 1, -1)
            await self.rejects(raw, True)
            await self.rejects(raw, 1, float('nan'))
            with patch.object(files, 'COPY_CHUNK', 16):
                await self.rejects(raw + b'x' * 65536)

    async def test_cancel_before_eof_never_extracts(self):
        raw = pc_zip([('first', b'ab'), ('second', b'cd')])
        ready = asyncio.Event()
        async def chunks():
            yield raw
            ready.set()
            await asyncio.Event().wait()
        task = asyncio.create_task(files.receive_vivo_pc_archive(
            chunks(), self.root / 'pc.zip', self.dest, 2, 4, lambda *_: None, self.saved))
        await asyncio.wait_for(ready.wait(), timeout=3)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(self.saved)
        self.assertEqual(list(self.dest.iterdir()), [])
