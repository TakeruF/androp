# SPDX-License-Identifier: GPL-3.0-only
"""Replay the two guest writer profiles across selections on one beta engine.

The offline inputs reconstruct VivoPc.java and X300Archive.java from their
synthetic sources. No phone capture, APK, device identifier or ZIP is bundled.
"""
import asyncio
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import uuid
import zipfile

from aiohttp import web

from test_vivo_connbase import fixture
from test_vivo_pc_archive import LARGE_SHA, large_fixture, pc_zip
from test_vivo_pc_document_labels import member
from test_vivo_pc_offer_limit import VERSION, text
from test_vivo_share_roundtrip import ShareHarness
import vivo_pc_guest as guest

X300_FILES = (('送信.bin', 409613), ('anDrop媒体.txt', len(guest.MEDIA_BODY)))
X300_SHA = 'cbf56425d85744b1ecbc3131fc6ade0a82bffd17782c01b0131737364258f808'


def controls(files, mime):
    # Both guest harnesses populate TaskInfo.file directly. The ordinary
    # X300 two-list offer has separate coverage in test_vivo_pc_compatibility.
    entries = [dict(name=name, size=size, mimeType='text/plain' if name.endswith('.txt')
                    else 'application/octet-stream') for name, size in files]
    offer = dict(id=str(uuid.uuid4()), senderId='abcdef123456', senderName='Lab',
                 fileName=files[0][0], mimeType=mime, fileCount=len(files),
                 totalSize=sum(size for _, size in files), file=entries)
    return VERSION, text(offer)


def pd2224(path):
    # VivoPc.sendFiles: position-marked 100 MiB, empty file, opaque Downloads
    # row. Stream the large entry to disk and leave CRCs in the directory.
    prefix = '/storage/emulated/0/Android/data/local.androp.codec/files/'
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_STORED) as archive:
        with archive.open(prefix + '送信.bin', 'w') as stream:
            large_fixture(stream)
        archive.writestr(prefix + 'empty.txt', b'')
        archive.writestr('content://media/external_primary/downloads/123', guest.MEDIA_BODY)
        offsets = [item.header_offset for item in archive.infolist()]
    with path.open('r+b') as raw:
        for offset in offsets:
            raw.seek(offset + 14)
            raw.write(bytes(4))


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


class NativeArchiveHandoff(ShareHarness, unittest.IsolatedAsyncioTestCase):
    async def test_guest_profiles_corruption_then_fresh_selection(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        legacy, current = root / 'pc.zip', root / 'x300.zip'
        await asyncio.to_thread(pd2224, legacy)

        # X300Archive.check spans the 409600-byte writer buffer. Its second
        # ZIP label carries a display name, unlike the old opaque MediaStore row.
        data = bytes(range(256)) * 1600 + bytes(range(13))
        storage = 'storage/emulated/0/Android/data/local.androp.codec/files/x300-1/送信.bin'
        media = 'content://media/external_primary/downloads/124/anDrop媒体.txt'
        current.write_bytes(pc_zip([(storage, data), (member(media), guest.MEDIA_BODY)]))
        await self.replay(root, legacy, controls(guest.FILES, 'application/octet-stream'),
                          current, controls(X300_FILES, '*/*'))

    async def replay(self, root, legacy, legacy_frames, current, current_frames):
        """Accept the guest verifier's ZIP paths and raw frame pairs without rewriting them."""
        dest = root / 'received'
        dest.mkdir()
        legacy_task = guest.validate(legacy_frames, legacy)
        archive = current.read_bytes()
        self.assertEqual(archive.count(guest.MEDIA_BODY), 1)
        self.assertEqual(archive.count('anDrop媒体.txt'.encode()), 2)
        old = {'送信.bin': LARGE_SHA, 'empty.txt': hashlib.sha256(b'').hexdigest(),
               'media.txt': hashlib.sha256(guest.MEDIA_BODY).hexdigest()}
        new = {'送信 (1).bin': X300_SHA, 'anDrop媒体.txt': old['media.txt']}
        repeat = {'送信 (2).bin': X300_SHA, 'anDrop媒体 (1).txt': old['media.txt']}
        expected = {}
        queries = []

        async def download(request):
            queries.append(list(request.query.items()))
            response = web.StreamResponse(headers={'Content-Type': 'application/zip',
                                                   'Content-Disposition': 'attachment; filename=files.zip'})
            response.enable_chunked_encoding()
            await response.prepare(request)
            with path.open('rb') as source:
                while chunk := source.read(guest.CHUNK):
                    await response.write(chunk)
            await response.write_eof()
            return response

        async def websocket(request):
            ws = web.WebSocketResponse(protocols=('v1.vs.vivo.com.cn',))
            await ws.prepare(request)
            try:
                for frame, head, body in (
                        (frames[0], 'ack:0:versionNegotiation', {'version': 1, 'threadLimit': 5}),
                        (frames[1], 'ack:1:sendRequest', {'versions': [1]})):
                    await ws.send_str(frame)
                    reply, payload = (await ws.receive_str()).split('?', 1)
                    self.assertEqual((reply, json.loads(payload)), (head, body))
                reply, payload = (await ws.receive_str()).split('?', 1)
                self.assertEqual(reply, 'action:2:status')
                self.assertEqual(json.loads(payload), dict(taskId=task, type=status))
                # Check publication *before* sending any peer receipt, including
                # preservation of the first batch on both failure and retry.
                self.assertEqual({p.name for p in dest.iterdir()}, set(expected))
                for name, sha in expected.items():
                    self.assertEqual(await asyncio.to_thread(digest, dest / name), sha)
                if status == '1' and attempt != 'no_ack':
                    await ws.send_str('ack:2:status')
                result.set_result(None)
            except Exception as error:
                result.set_exception(error)
            return ws

        async with self.receiver(root, dest, websocket, download) as select:
            for attempt in ('legacy', 'mismatched_name', 'damaged', 'retry', 'no_ack'):
                with self.subTest(attempt=attempt):
                    result = asyncio.get_running_loop().create_future()
                    if attempt == 'legacy':
                        path, task, frames = legacy, legacy_task, legacy_frames
                        offered, opening, port = guest.FILES, fixture(l=0), 8080
                        batch = old
                    else:
                        offered, opening, port = X300_FILES, fixture(extra_info='{"port":"8084"}'), 8084
                        if attempt in ('retry', 'no_ack'):
                            path = current
                            frames = current_frames if attempt == 'retry' else controls(X300_FILES, '*/*')
                            batch = new if attempt == 'retry' else repeat
                        else:
                            batch = {}
                            path, frames = root / 'invalid.zip', controls(X300_FILES, '*/*')
                            if attempt == 'mismatched_name':
                                # Change both ZIP names, leaving the approved name and CRC intact.
                                raw = archive.replace('anDrop媒体.txt'.encode(), 'anDrop別名.txt'.encode())
                            else:
                                raw = bytearray(archive)
                                raw[raw.index(guest.MEDIA_BODY)] ^= 1
                            path.write_bytes(raw)
                        task = json.loads(frames[1].split('?', 1)[1])['id']
                    expected.update(batch)
                    status = '1' if batch else '2'
                    transfers, receipts = await select(offered, True, opening=opening, port=port)
                    await result
                    self.assertEqual(queries, [[('taskId', task), ('name', 'pcsuit'), ('vtime', 'true')]])
                    queries.clear()
                    final = transfers[-1]
                    if status == '2':
                        self.assertEqual(final['state'], 'failed')
                        self.assertFalse(final['files'] or receipts)
                    else:
                        self.assertEqual(receipts, ['start', 'closed' if attempt == 'no_ack' else 'ok'])
                        self.assertEqual(final['state'], 'complete')
                        self.assertEqual({Path(f['path']).name: f['sha256'] for f in final['files']}, batch)
