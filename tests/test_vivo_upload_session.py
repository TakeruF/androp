# SPDX-License-Identifier: GPL-3.0-only
"""PC Suite upload after explicit authorization, with an in-memory HTTP peer."""
from contextlib import asynccontextmanager
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unicodedata
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from vivo_pc_upload import send_pc_upload


REPORT = '設計レビュー資料_デザインガイドライン_プロジェクト概要_最終版改訂.pdf'
DECOMPOSED = unicodedata.normalize('NFD', REPORT)
INFO = '/pc_file_manager/drop_files_info'
UPLOAD = '/upload/drop_file_to_phone'


def response(value):
    async def chunks(size):
        raw = json.dumps(value, ensure_ascii=False).encode()
        for offset in range(0, len(raw), size):
            yield raw[offset:offset + size]

    return SimpleNamespace(status=200, history=(), content=SimpleNamespace(iter_chunked=chunks))


class UploadSession(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.calls = []
        self.progress = []

    def file(self, folder, name, data):
        path = self.root / folder / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)
        return path

    async def send(self, paths, post):
        return await send_pc_upload(paths, post, lambda n, size: self.progress.append((n, size)),
                                    certificate_sha256=bytes(32), session_token='fixture')

    async def test_mixed_batch_uses_one_spelling_for_offer_tar_and_receipt(self):
        self.assertEqual((len(DECOMPOSED.encode()), len(REPORT.encode())), (121, 100))
        short = unicodedata.normalize('NFD', 'プレビュー.jpg')
        contents = [b'photo', bytes(range(256)) * 513, b'']
        files = [self.file('a', short, contents[0]), self.file('b', DECOMPOSED, contents[1]),
                 self.file('c', '说明.txt', contents[2])]
        names = [short, REPORT, '说明.txt']

        @asynccontextmanager
        async def post(path, *, params, **options):
            self.calls.append(path)
            if path == INFO:
                offer = options['json']
                self.task = offer['id']
                self.assertEqual(params, {'id': self.task})
                self.assertEqual([item['fileName'] for item in offer['dropFileItems']], names)
                self.assertEqual(offer['dropFileItems'][1]['mimeType'], 'application/pdf')
                yield response('')
                return
            self.assertEqual(params, {'id': self.task, 'type': 'tar'})
            raw = b''.join([chunk async for chunk in options['data']])
            self.assertEqual(self.progress[-1], (len(raw), len(raw)))
            with tarfile.open(fileobj=io.BytesIO(raw), mode='r:') as archive:
                entries = archive.getmembers()
                self.assertEqual([item.name for item in entries], names)
                self.assertEqual([archive.extractfile(item).read() for item in entries], contents)
                self.assertEqual(entries[1].offset_data, entries[1].offset + tarfile.BLOCKSIZE)
                self.assertEqual(raw[entries[1].offset:entries[1].offset + 100], REPORT.encode())
            received = [dict(fileName=e.name, fileSize=e.size, isDirectory=e.isdir()) for e in entries]
            if wrong_receipt:
                received[1]['fileName'] = DECOMPOSED
            yield response(dict(status=0, data=dict(id=self.task, dropFileItems=received,
                                                    totalCount=len(entries), totalSize=sum(e.size for e in entries))))

        wrong_receipt = False
        self.assertTrue(await self.send(files, post))
        self.assertEqual(self.calls, [INFO, UPLOAD])
        wrong_receipt = True
        with self.assertRaisesRegex(ValueError, 'file receipt'):
            await self.send(files, post)
        self.assertEqual(self.calls, [INFO, UPLOAD] * 2)

    async def test_overflow_or_canonical_collision_stops_before_offer(self):
        long = self.file('a', DECOMPOSED, b'first')
        for other in (DECOMPOSED.replace('.pdf', '2.pdf'), REPORT, REPORT.upper()):
            with self.subTest(name=other):
                post = Mock()
                with self.assertRaisesRegex(ValueError, 'file name'):
                    await self.send([long, self.file('b', other, b'second')], post)
                post.assert_not_called()
                self.assertFalse(self.progress)

    async def test_preflight_refusal_stops_before_tar(self):
        @asynccontextmanager
        async def refuse(path, **options):
            self.calls.append(path)
            yield response({'status': 1})

        with self.assertRaisesRegex(ValueError, 'preflight'):
            await self.send([self.file('a', DECOMPOSED, b'data')], refuse)
        self.assertEqual(self.calls, [INFO])
        self.assertFalse(self.progress)
