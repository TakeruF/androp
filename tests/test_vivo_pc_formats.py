# SPDX-License-Identifier: GPL-3.0-only
"""VivoShare offers, PC Suite display hints and opt-in, same-peer previews."""
import asyncio
from contextlib import asynccontextmanager
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from aiohttp import web

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'Sources'), str(ROOT/'scripts/research')]
from engine import parse_wire, wire
from motion_photos import helper_path
from photo_preview import jpeg_size
from test_vivo_pc import fixture_tls, loopback
from trial_samples import samples
from vivo_pc import _offer, send_pc_offer
from vivo_pc_formats import offer_fields, thumbnail_fields


def archive(items):
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as zipped:
        for name, data in items:
            zipped.writestr(name, data)
    return output


class VivoOffers(unittest.TestCase):
    def test_categories_include_every_item(self):
        cases = [
            ([('abc.PDF', 11)], 'document/*', ['application/pdf']),
            ([('1.jpg', 9), ('2.png', 4)], 'image/*', ['image/jpeg', 'image/png']),
            ([('a.Heic', 8), ('b.webp', 4)], 'image/*', ['image/heic', 'image/webp']),
            ([('local?#.jpeg', 0), ('abc.PDF', 7)], 'application/octet-stream',
             ['image/jpeg', 'application/pdf']),
            ([('file.zip', 1)], 'application/octet-stream', ['application/zip']),
            ([('movie.mov', 4), ('movie.mp4', 3)], 'video/*', ['video/quicktime', 'video/mp4']),
            ([('sound.mp3', 4), ('track.wav', 3)], 'audio/*', ['audio/mpeg', 'audio/x-wav']),
            ([('README', 0)], 'application/octet-stream', ['application/octet-stream']),
        ]
        for files, category, types in cases:
            with self.subTest(files=files):
                offer = offer_fields(files)
                self.assertEqual(offer['mimeType'], category)
                self.assertEqual([i['mimeType'] for i in offer['file']], types)
                stats = offer['vivoOptionalParams']
                self.assertEqual(sum(v for k, v in stats.items() if k.endswith('Count')), len(files))
                self.assertEqual(sum(v for k, v in stats.items() if k.endswith('Size')), sum(s for _, s in files))

    def test_summary_exact_keys_and_order_independence(self):
        files = [('f.jpg', 7), ('f.png', 0), ('f.pdf', 3), ('f.txt', 1),
                 ('f.zip', 6), ('f.mp4', 5), ('f.m4a', 4)]
        for batch in (files, list(reversed(files))):
            fields = offer_fields(batch)
            self.assertEqual(fields['mimeType'], 'application/octet-stream')
            self.assertEqual(fields['vivoOptionalParams'], {
                'imageCount': 2, 'imageSize': 7, 'documentsCount': 2, 'documentSize': 4,
                'audioCount': 1, 'audioSize': 4, 'videoCount': 1, 'videoSize': 5,
                'othersCount': 1, 'othersSize': 6})
        for bad in ([], [('dir/a.pdf', 2)], [('a.pdf', -1)], [('a.pdf', True)]):
            with self.assertRaises(ValueError):
                offer_fields(bad)

    def test_no_preview_unless_first_file_is_photo_and_sender_opted_in(self):
        mixed = samples('mixed')
        with patch('vivo_pc.jpeg_thumbnail', side_effect=AssertionError):
            for items, enabled in ((mixed, False), (mixed[::-1], True)):
                _, message, preview = _offer(archive(items), thumbnail=enabled)
                self.assertIsNone(preview)
                self.assertNotIn('thumbnail', message)
        with patch('vivo_pc.jpeg_thumbnail', return_value=None):
            _, message, preview = _offer(archive(mixed), thumbnail=True)
            self.assertIsNone(preview)
            self.assertNotIn('thumbnail', message)
        self.assertEqual(thumbnail_fields('name', samples('photo')[0][1]), {})  # exceeds 200
        self.assertEqual(thumbnail_fields('name', b'not a JPEG'), {})

    @unittest.skipUnless(os.environ.get('VIVO_MAC_CODEC') == '1', 'Optional signed Mac PC Suite')
    def test_mac_classifier(self):
        import vivo_mac_formats
        vivo_mac_formats.check()


@unittest.skipUnless(sys.platform == 'darwin' and helper_path().is_file(), 'macOS preview helper')
class VivoPreview(unittest.IsolatedAsyncioTestCase):
    async def test_before_approval_preview_pinned_to_peer_and_revoked_after_decline(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        files = []
        for name, body in samples('mixed'):
            path = root/name
            path.write_bytes(body)
            files.append(path)
        tls, pin = fixture_tls(root)
        ready = {}
        answer = asyncio.get_running_loop().create_future()

        @asynccontextmanager
        async def publish(task, jpeg):
            self.assertEqual(thumbnail_fields(task + '&other', jpeg), {})
            ready[task] = jpeg
            try:
                yield
            finally:
                ready.clear()

        async def thumbnail(request):
            key = request.query.get('taskId')
            if len(request.query) != 1 or key not in ready:
                raise web.HTTPNotFound()
            return web.Response(body=ready[key], content_type='image/jpeg')

        @asynccontextmanager
        async def wait_for_download():
            await asyncio.Future()
            yield

        async def control(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            try:
                answer.set_result(await send_pc_offer(ws, files, wait_for_download, lambda *_: None,
                                                      publish_thumbnail=publish))
            except Exception as exc:
                answer.set_exception(exc)
            return ws

        async def download(_):
            raise web.HTTPForbidden()

        async with asyncio.timeout(10), loopback(tls, control, download, thumbnail=thumbnail) as (client, origin):
            async with client.ws_connect(origin+'/websocket', ssl=pin) as ws:
                self.assertEqual(parse_wire(await ws.receive_str())[2], 'versionNegotiation')
                self.assertFalse(ready)
                await ws.send_str(wire('ack', 0, 'versionNegotiation', {'version': 1}))
                offer = parse_wire(await ws.receive_str())[3]
                self.assertEqual(offer['mimeType'], 'application/octet-stream')
                self.assertEqual(offer['thumbnail'], '/thumbnail?taskId=' + offer['id'])
                await ws.send_str(wire('ack', 1, 'sendRequest', {'versions': [1]}))
                url = origin + offer['thumbnail']
                async with client.get(url, ssl=pin, headers={'X-Lab-Session': 'other'}) as response:
                    self.assertEqual(response.status, 403)
                for target in (url + '&taskId=duplicate', url + 'wrong'):
                    async with client.get(target, ssl=pin) as response:
                        self.assertEqual(response.status, 404)
                async with client.get(url, ssl=pin) as response:
                    self.assertEqual(response.status, 200)
                    image = await response.read()
                    self.assertEqual(jpeg_size(image), (offer['thumbnail_width'], offer['thumbnail_height']))
                    self.assertLessEqual(max(jpeg_size(image)), 200)
                    self.assertNotEqual(image, samples('photo')[0][1])
                await ws.send_str(wire('action', 2, 'status', {'taskId': offer['id'], 'type': '3'}))
                self.assertFalse(await answer)
            self.assertFalse(ready)
            async with client.get(url, ssl=pin) as response:
                self.assertEqual(response.status, 404)
