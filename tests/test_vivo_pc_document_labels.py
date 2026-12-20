# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors
"""Synthetic X300 Pro PC ZIPs. No URI resolution, transport or consent flow."""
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

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / 'Sources'), str(HERE)]
import android_files as files
from vivo_pc import manifest
from test_vivo_pc_archive import pc_zip


MEDIA = 'content://com.android.providers.media.documents/document/'
DOWNLOAD = 'content://com.android.providers.downloads.documents/document/'
STORE = 'content://media/external_primary/downloads/'
EXTERNAL = 'content://media/external/downloads/'
PHOTO = MEDIA + 'image:73/京都の写真 ①.jpg'
NOTE = DOWNLOAD + '84/上海会议纪要.pdf'
APPROVED = (('京都の写真 ①.jpg', 4), ('上海会议纪要.pdf', 4))
MEMBERS = [(PHOTO, b'jpeg'), (NOTE, b'note')]
MIXED = [MEMBERS[0], (STORE + '22/上海会议纪要.pdf', b'note')]
# ChunkedFile.getLastModified() returns zero for a URI. The PC writer
# calls setLastModifiedTime when vtime is enabled and fills in the CRC late.
MTIME = struct.pack('<HHBI', 0x5455, 5, 1, 0)


def member(label, extra=MTIME):
    entry = zipfile.ZipInfo(label)
    entry.create_version = entry.extract_version = 10
    entry.extra = extra
    return entry


class VivoPcDocumentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.dest = self.root / 'Downloads'
        self.dest.mkdir()
        self.saved = []

    async def receive(self, raw, expected=APPROVED, count=2, total=8):
        async def chunks():
            step = 97 if len(raw) < 4096 else 65521
            for pos in range(0, len(raw), step):
                yield bytes(raw[pos:pos + step])
            self.assertFalse(self.saved)

        # The caller owns the spool, the PC decoder owns staging under dest.
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            return await files.receive_vivo_pc_archive(
                chunks(), Path(folder) / 'in.zip', self.dest, count, total,
                lambda *_: None, self.saved, expected_files=expected)

    async def rejects(self, *args, **kwargs):
        with self.assertRaises((ValueError, zipfile.BadZipFile)):
            await self.receive(*args, **kwargs)
        self.assertEqual(self.saved, [])
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertEqual(list(self.root.iterdir()), [self.dest])

    async def test_declared_order_collision_and_readback(self):
        _, approved, total = manifest({
            'id': 'synthetic', 'fileCount': 2, 'totalSize': 8,
            'file': [{'name': name, 'size': size} for name, size in APPROVED]})
        original = self.dest / approved[0][0]
        original.write_bytes(b'keep')
        raw = pc_zip([(member(label), data) for label, data in MEMBERS])
        result = await self.receive(raw, approved, len(approved), total)
        paths = [self.dest / '京都の写真 ① (1).jpg', self.dest / '上海会议纪要.pdf']
        self.assertEqual(result, [{'path': str(path), 'bytes': len(data),
                                   'sha256': hashlib.sha256(data).hexdigest()}
                                  for path, (_, data) in zip(paths, MEMBERS, strict=True)])
        self.assertEqual([p.read_bytes() for p in paths], [b'jpeg', b'note'])
        self.assertEqual(original.read_bytes(), b'keep')
        self.assertCountEqual(self.dest.iterdir(), [original, *paths])
        self.assertEqual(list(self.root.iterdir()), [self.dest])
        with zipfile.ZipFile(io.BytesIO(raw)) as archive, self.assertRaises(ValueError):
            files.validate_archive(archive, 2, total)

    async def test_positive_id_and_utf8_byte_limits(self):
        name = '日' * 78 + 'ab.mp4'
        self.assertEqual(len(name.encode()), 240)
        data = bytes(range(256)) * 4096 + b'!'
        raw = pc_zip([(MEDIA + 'video:1/' + name, data), (MEDIA + 'audio:1/a', b'a'),
                      (DOWNLOAD + str(2**63 - 1) + '/b', b'b')], late=False)
        approved = [(name, len(data)), ('a', 1), ('b', 1)]
        result = await self.receive(raw, approved, 3, len(data) + 2)
        self.assertEqual([Path(x['path']).name for x in result], [name, 'a', 'b'])
        self.assertEqual([Path(x['path']).read_bytes() for x in result], [data, b'a', b'b'])

    async def test_single_document_requires_an_exact_utf8_name(self):
        raw = pc_zip([(member(DOWNLOAD + '1/é'), b'x')])
        legacy = raw.copy()
        struct.pack_into('<H', legacy, 6, 0)
        struct.pack_into('<H', legacy, legacy.index(b'PK\x01\x02') + 8, 0)
        await self.rejects(legacy, [('é'.encode().decode('cp437'), 1)], 1, 1)
        await self.rejects(raw, [('e\u0301', 1)], 1, 1)
        result = await self.receive(raw, [('é', 1)], 1, 1)
        self.assertEqual(result[0]['path'], str(self.dest / 'é'))
        self.assertEqual((self.dest / 'é').read_bytes(), b'x')

    async def test_exact_document_grammar_and_literal_display_name(self):
        row = MEDIA + 'image:73'
        for bad in (row, row + '/', row + '//a', row + '/../a', row + '/folder/a',
                    row + '/A', row + '?key=1/a', row + '#x/a', row + '/%61',
                    MEDIA + 'image%3A73/a', MEDIA + 'images:73/a', MEDIA + 'image:７３/a',
                    MEDIA + 'image:073/a', MEDIA + 'image:0/a', MEDIA + 'video:-1/a',
                    DOWNLOAD + '0/a', DOWNLOAD + '+1/a', DOWNLOAD + '01/a',
                    DOWNLOAD + str(2**63) + '/a', DOWNLOAD + '1' * 20 + '/a',
                    DOWNLOAD + 'raw:1/a', DOWNLOAD + 'msf:1/a',
                    DOWNLOAD.replace('/document/', '/tree/1/document/') + '1/a',
                    MEDIA.replace('.documents/', '.documents.invalid/') + 'image:73/a',
                    'content://example.invalid/document/1/a'):
            with self.subTest(label=bad):
                await self.rejects(pc_zip([(bad, b'x')]), [('a', 1)], 1, 1)
        for name in ('..', '.', '/a', 'dir/a', 'dir\\a', 'a:b', 'a\n', 'a\x7f', 'a\u202e',
                     'a#x', 'a?b', 'a%2Fb', '日' * 79 + '.pdf'):
            with self.subTest(name=name):
                await self.rejects(pc_zip([(row + '/' + name, b'x')]), [(name, 1)], 1, 1)

    async def test_unapproved_missing_extra_and_wrong_sizes(self):
        raw = pc_zip(MEMBERS)
        for expected in (None, (), APPROVED[:1], APPROVED[::-1],
                         [(APPROVED[0][0], 3), (APPROVED[1][0], 5)],
                         [(APPROVED[0][0], True), (APPROVED[1][0], 7)]):
            with self.subTest(expected=expected):
                await self.rejects(raw, expected)
        await self.rejects(raw, total=9)
        await self.rejects(pc_zip(MEMBERS[:1]))
        await self.rejects(pc_zip(MEMBERS + [(DOWNLOAD + '1/c', b'')]))
        await self.rejects(pc_zip([(PHOTO, b'abc'), (NOTE, b'12345')]))
        await self.rejects(pc_zip([(NOTE, b'')]), [(APPROVED[1][0], 0)], 1, 0)

    async def test_duplicate_rows_ambiguous_names_and_mixed_labels(self):
        for row, a, b in ((DOWNLOAD + '1', 'a', 'b'), (DOWNLOAD + '2', 'a', 'a'),
                          (DOWNLOAD + '2', 'a', 'A'), (DOWNLOAD + '2', 'カ\u3099', 'ガ')):
            raw = pc_zip([(DOWNLOAD + '1/' + a, b'1'), (row + '/' + b, b'2')])
            await self.rejects(raw, [(a, 1), (b, 1)], 2, 2)
        for other in ('b', 'folder/b', '/storage/emulated/0/b', 'storage/emulated/0/b',
                      'content://media/external/file/2', 'content://media/external/file/2/b'):
            pair = [(DOWNLOAD + '1/a', b'1'), (other, b'2')]
            with self.subTest(other=other):
                await self.rejects(pc_zip(pair), [('a', 1), ('b', 1)], 2, 2)
                await self.rejects(pc_zip(pair[::-1]), [('b', 1), ('a', 1)], 2, 2)

    async def test_named_mediastore_downloads_and_documents_in_queue_order(self):
        # X300 ChunkedFile appends the display name to each readable URI.
        # Changing one source label leaves both sendRequest lists identical.
        details = [dict(name=name, size=size) for name, size in APPROVED]
        _, approved, total = manifest(dict(id='synthetic', fileCount=2, totalSize=8,
                                           file=details, vivoOptionalParams=dict(fileList=details)))
        raw = pc_zip([(member(label), data) for label, data in MIXED])
        result = await self.receive(raw, approved, 2, total)
        for record, (name, size), (_, data) in zip(result, approved, MEMBERS, strict=True):
            path = self.dest / name
            self.assertEqual(record, dict(path=str(path), bytes=size, sha256=hashlib.sha256(data).hexdigest()))
            self.assertEqual(path.read_bytes(), data)
        self.assertCountEqual(self.dest.iterdir(), [self.dest / name for name, _ in approved])

    async def test_mediastore_first_and_positive_id_boundaries(self):
        raw = pc_zip([(EXTERNAL + '1/a', b'a'), (NOTE, b'note'),
                      (STORE + str(2**63 - 1) + '/b', b'bb')])
        expected = [('a', 1), APPROVED[1], ('b', 2)]
        result = await self.receive(raw, expected, 3, 7)
        self.assertEqual([Path(x['path']) for x in result], [self.dest / name for name, _ in expected])
        self.assertEqual([Path(x['path']).read_bytes() for x in result], [b'a', b'note', b'bb'])

    async def test_mixed_requires_a_named_download_row_and_nonempty_files(self):
        doc = (DOWNLOAD + '1/a', b'1')
        for suffix in ('', '2', '2/', '2//b', '2/dir/b', '2/../b', '2/B', '2/%62',
                       '2?x/b', '2#x/b', '0/b', '-1/b', '+2/b', '02/b', '２/b',
                       f'{2**63}/b', '9' * 20 + '/b'):
            with self.subTest(suffix=suffix):
                await self.rejects(pc_zip([doc, (STORE + suffix, b'2')]), [('a', 1), ('b', 1)], 2, 2)
        for name in ('b?x', 'b#x', 'b%2F', 'b\u202e', 'b\\c', '   '):
            with self.subTest(name=name):
                await self.rejects(pc_zip([doc, (STORE + '2/' + name, b'2')]), [('a', 1), (name, 1)], 2, 2)
        # Even a declared name matching the final digits cannot supply the missing suffix.
        await self.rejects(pc_zip([doc, (STORE + '2', b'2')]), [('a', 1), ('2', 1)], 2, 2)
        await self.rejects(pc_zip([(STORE + '2/b', b'2'), (DOWNLOAD + '1', b'1')]), [('b', 1), ('1', 1)], 2, 2)
        await self.rejects(pc_zip([doc, (STORE + '2/b', b'')]), [('a', 1), ('b', 0)], 2, 1)
        await self.rejects(pc_zip([(doc[0], b''), (STORE + '2/b', b'2')]), [('a', 0), ('b', 1)], 2, 1)
        for other in ('content://media/internal/downloads/2/b', 'content://media/external/file/2/b',
                      'content://media/external_primary/images/media/2/b', 'storage/emulated/0/b'):
            await self.rejects(pc_zip([(member(doc[0]), b'1'), (member(other), b'2')]),
                               [('a', 1), ('b', 1)], 2, 2)

    async def test_mixed_ambiguous_rows_names_order_and_declaration(self):
        for prefix in (STORE, EXTERNAL):
            raw = pc_zip([*MIXED, (prefix + '22/other', b'x')])
            await self.rejects(raw, [*APPROVED, ('other', 1)], 3, 9)
        for a, b in (('a', 'a'), ('a', 'A'), ('ガ', 'カ\u3099')):
            raw = pc_zip([(DOWNLOAD + '1/' + a, b'1'), (STORE + '2/' + b, b'2')])
            await self.rejects(raw, [(a, 1), (b, 1)], 2, 2)
        raw = pc_zip(MIXED)
        for expected in (None, APPROVED[:1], APPROVED[::-1], [APPROVED[0], ('alias', 4)],
                         [(APPROVED[0][0], 3), (APPROVED[1][0], 5)]):
            await self.rejects(raw, expected)
        await self.rejects(pc_zip([*MIXED, ('storage/emulated/0/extra', b'x')]),
                           [*APPROVED, ('extra', 1)], 3, 9)
        await self.rejects(pc_zip([*MIXED, (STORE + '23/extra', b'x')]))
        first, second, end = (raw.index(b'PK\x01\x02'), raw.rindex(b'PK\x01\x02'), raw.rindex(b'PK\x05\x06'))
        await self.rejects(raw[:first] + raw[second:end] + raw[first:second] + raw[end:], APPROVED[::-1])

    async def test_mixed_mediastore_header_and_final_data_must_agree(self):
        raw = pc_zip([(member(label), data) for label, data in MIXED])
        local, central = raw.rindex(b'PK\x03\x04'), raw.rindex(b'PK\x01\x02')
        for index in (local + 4, local + 6, local + 8, local + 10, local + 12, local + 14,
                      local + 18, local + 22, local + 30, central + 16, central + 42,
                      raw.rindex(MTIME), raw.index(b'note')):
            with self.subTest(offset=index):
                broken = raw.copy()
                broken[index] ^= 1
                await self.rejects(broken)
        label, data = MIXED[1]
        for extra in (MTIME * 2, struct.pack('<HH', 0xbeef, 0)):
            await self.rejects(pc_zip([MIXED[0], (member(label, extra), data)]))
        for mode in (stat.S_IFDIR, stat.S_IFLNK):
            entry = member(label)
            entry.external_attr = (mode | 0o600) << 16
            await self.rejects(pc_zip([MIXED[0], (entry, data)]))
        commented = member(label)
        commented.comment = b'alias'
        await self.rejects(pc_zip([MIXED[0], (commented, data)]))
        nul = pc_zip([MIXED[0], (label + '!', data)]).replace(b'.pdf!', b'.pdf\0')
        await self.rejects(nul)
        # Do not reinterpret a non-ASCII MediaStore display name as CP437.
        legacy = pc_zip([(STORE + '22/é', b'1'), (DOWNLOAD + '1/a', b'2')])
        struct.pack_into('<H', legacy, 6, 0)
        struct.pack_into('<H', legacy, legacy.index(b'PK\x01\x02') + 8, 0)
        await self.rejects(legacy, [('é'.encode().decode('cp437'), 1), ('a', 1)], 2, 2)

    async def test_local_and_central_headers_and_last_file_integrity(self):
        raw = pc_zip(MEMBERS)
        first = raw.index(b'PK\x01\x02')
        second = raw.rindex(b'PK\x01\x02')
        end = raw.rindex(b'PK\x05\x06')
        local = raw.rindex(b'PK\x03\x04')
        # The reordered directory matches the declaration, the local records do not.
        reordered = raw[:first] + raw[second:end] + raw[first:second] + raw[end:]
        await self.rejects(reordered, APPROVED[::-1])
        for index in (local + 4, local + 6, local + 8, local + 10, local + 12,
                      local + 14, local + 18, local + 22,
                      local + 30, second + 16, second + 20, second + 24, second + 42,
                      second + 46, raw.index(b'note')):
            broken = raw.copy()
            broken[index] ^= 1
            with self.subTest(offset=index):
                await self.rejects(broken)
        # An unlisted local record in the gap before an otherwise valid directory.
        hidden = raw[:local]
        broken = raw[:first] + hidden + raw[first:]
        struct.pack_into('<I', broken, len(broken) - 6, first + len(hidden))
        await self.rejects(broken)
        await self.rejects(raw[:-1])
        await self.rejects(raw + b'x')
        nul = pc_zip([MEMBERS[0], (NOTE + '!', b'note')]).replace(b'.pdf!', b'.pdf\0')
        await self.rejects(nul)
        await self.rejects(pc_zip(MEMBERS, method=zipfile.ZIP_DEFLATED))

    async def test_unknown_duplicate_and_disagreeing_extra_headers(self):
        for extra in (MTIME * 2, struct.pack('<HH', 0xbeef, 0), MTIME + b'!'):
            await self.rejects(pc_zip([MEMBERS[0], (member(NOTE, extra), b'note')]))
        raw = pc_zip([MEMBERS[0], (member(NOTE), b'note')])
        for index in (raw.index(MTIME), raw.rindex(MTIME)):
            broken = raw.copy()
            broken[index] ^= 1
            await self.rejects(broken)
        commented = member(NOTE)
        commented.comment = b'other'
        await self.rejects(pc_zip([MEMBERS[0], (commented, b'note')]))
        link = member(NOTE)
        link.external_attr = (stat.S_IFLNK | 0o600) << 16
        await self.rejects(pc_zip([MEMBERS[0], (link, b'note')]))

    def test_document_zip64_header_boundaries_without_large_payloads(self):
        for size in (0xfffffffe, 0xffffffff, 0x100000000):
            entry = member(NOTE)
            entry.header_offset = 0
            entry.file_size = entry.compress_size = size
            entry.CRC = 0
            entry.flag_bits = 0x800
            if size >= 0xffffffff:
                entry.extra = struct.pack('<HHQQ', 1, 16, size, size) + MTIME
                entry.extract_version = 45
            # Construct only the two headers' metadata, without a sparse file.
            label = NOTE.encode()
            limit = min(size, 0xffffffff)
            header = struct.pack('<4s5H3I2H', b'PK\x03\x04', entry.extract_version, 0x800,
                                 0, 0, 33, 0, limit, limit, len(label), len(entry.extra))
            raw = header + label + entry.extra
            self.assertEqual(files._pc_local_header(io.BytesIO(raw), entry), len(raw) + size)
            entry.extra = MTIME if size >= 0xffffffff else MTIME * 2
            with self.assertRaises(ValueError):
                files._pc_local_header(io.BytesIO(raw), entry)

    async def test_staged_file_readback_failure_cleans_up(self):
        publish = files._publish

        def corrupt_then_publish(temporary, *args):
            Path(temporary).write_bytes(b'bad!')
            return publish(temporary, *args)

        with patch.object(files, '_publish', side_effect=corrupt_then_publish) as checked:
            with self.assertRaisesRegex(ValueError, 'readback mismatch'):
                await self.receive(pc_zip(MEMBERS))
            checked.assert_called_once()
        self.assertEqual(self.saved, [])
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertEqual(list(self.root.iterdir()), [self.dest])
