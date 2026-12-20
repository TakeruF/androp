# SPDX-License-Identifier: GPL-3.0-only
"""X300 Pro PC shares through the engine decision queue with an in-memory phone."""
import asyncio
from contextlib import nullcontext
import hashlib
from ipaddress import IPv4Network
import json
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import engine
from network_routes import LANAddress
import vivo_receive
from test_vivo_pc_archive import pc_zip
from test_vivo_pc_offer_limit import OLD_LIMIT, VERSION, read, text
from vivo_pc import PC_OFFER_BYTES


def png(index):
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))

    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(b'\0' + index.to_bytes(3, 'big'))) + chunk(b'IEND', b''))


def screenshots(count=500):
    # X300 i7.h.f adds both lists. TaskInfoV1.VivoFileItem also carries
    # the storage path and two long timestamps through the Parcel round trip.
    files, details, members = [], [], []
    for i in range(count):
        name = f'Screenshot_20261220_123456_{i:03}.png'
        path = '/storage/emulated/0/Pictures/Screenshots/' + name
        body = png(i)
        item = dict(name=name, mimeType='image/png', size=len(body))
        files.append(item)
        details.append(dict(item, date_taken=0, last_modified=1797764000000 + i, path=path))
        members.append((path[1:], body))
    total = sum(item['size'] for item in files)
    task = '00000000-0000-4000-8000-000000000416'
    return dict(id=task, fileName=files[0]['name'], fileCount=count, totalSize=total,
                file=files, mimeType='image/*', thumbnail='/thumbnail?taskId=' + task,
                thumbnail_height=1, thumbnail_width=1, thumbnailUri=details[0]['path'],
                vivoOptionalParams=dict(fileList=details, imageCount=count, imageSize=total)), members


class VivoPCCompatibility(unittest.IsolatedAsyncioTestCase):
    async def receive(self, message, archive=None, *, accept=None):
        # No device keys, saved state, network interfaces or sockets.
        app = object.__new__(engine.Engine)
        app.session, app.outgoing, app.decisions = None, {}, {}
        app.scan_enabled = True
        app.trusted_only = app.auto_accept_trusted = app._observer_sleep = False
        app.read_state = Mock()
        app.destination = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        app.reset = AsyncMock(side_effect=lambda _: setattr(app, 'session', None))
        link = LANAddress('en0', '192.168.1.1', IPv4Network('192.168.1.0/24'))
        phone, port = '192.168.1.2', 8084
        incoming = asyncio.Queue()
        incoming.put_nowait(await read(VERSION))
        incoming.put_nowait(await read(message))
        sent, events, receipts = [], [], []
        prompt = asyncio.get_running_loop().create_future()

        def emit(event, **fields):
            if event == 'transfer':
                events.append(fields)
                if fields['state'] == 'request':
                    prompt.set_result(fields)
            elif fields.get('lan_step') == 'receipt':
                receipts.append(fields['lan_outcome'])

        async def send_str(raw):
            sent.append(engine.parse_wire(raw))
            if sent[-1][:3] == ('action', 2, 'status'):
                incoming.put_nowait(await read('ack:2:status'))

        async def chunks(size):
            block = min(size, 16384)
            for offset in range(0, len(archive), block):
                yield archive[offset:offset + block]

        info = dict(peername=(phone, port), sockname=(link.address, 12345),
                    ssl_object=SimpleNamespace(getpeercert=Mock(return_value=b'synthetic')))
        ws = SimpleNamespace(receive=incoming.get, send_str=send_str, get_extra_info=info.get)
        response = SimpleNamespace(status=200, history=(), content=SimpleNamespace(iter_chunked=chunks))
        client = SimpleNamespace(ws_connect=AsyncMock(return_value=nullcontext(ws)),
                                 get=Mock(return_value=nullcontext(response)))
        with (patch.object(engine, 'emit', emit), patch.object(vivo_receive, 'interfaces', return_value=[link]),
              patch.object(vivo_receive, '_client', return_value=nullcontext(client))):
            async with asyncio.timeout(10):
                task = asyncio.create_task(vivo_receive.receive_share(
                    app, emit, link, phone, request=vivo_receive.ShareRequest(port)))
                try:
                    await asyncio.wait((prompt, task), return_when=asyncio.FIRST_COMPLETED)
                    client.get.assert_not_called()
                    if prompt.done():
                        self.assertIsNotNone(accept)
                        self.assertEqual(sent[-1], ('ack', 1, 'sendRequest', {'versions': [1]}))
                        await app.command(dict(command='decision', id=prompt.result()['id'], accept=accept))
                    await task
                finally:
                    if not task.done():
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
        self.assertFalse(app.busy or app.decisions)
        if not accept:
            client.get.assert_not_called()
            self.assertFalse(list(app.destination.iterdir()))
        return events, sent, receipts, client.get

    async def test_screenshots_through_decision_save_and_receipt(self):
        offer, members = screenshots()
        message = text(offer)
        self.assertLess(OLD_LIMIT, len(message))
        self.assertLess(len(message.encode()), PC_OFFER_BYTES)
        with self.assertRaises(ValueError):
            engine.parse_wire(message, unique=True)  # shared parser stays bounded
        events, sent, receipts, get = await self.receive(message, pc_zip(members), accept=True)
        self.assertEqual(events[-1]['state'], 'complete')
        self.assertEqual(events[1]['offeredFiles'], [[item['name'], item['size']] for item in offer['file']])
        get.assert_called_once()
        self.assertEqual(get.call_args.args, ('https://192.168.1.2:8084/download',))
        self.assertEqual(get.call_args.kwargs['params'], dict(taskId=offer['id'], name='pcsuit', vtime='true'))
        for record, (name, body) in zip(events[-1]['files'], members, strict=True):
            path = Path(record['path'])
            self.assertEqual(path.name, Path(name).name)
            self.assertEqual(path.read_bytes(), body)
            self.assertEqual(record['sha256'], hashlib.sha256(body).hexdigest())
        self.assertEqual(sent[-1], ('action', 2, 'status', dict(taskId=offer['id'], type='1')))
        self.assertEqual(receipts, ['start', 'ok'])

    async def test_decline_stops_before_get(self):
        for count in (453, 454, 500):
            with self.subTest(count=count):
                offer, _ = screenshots(count)
                message = text(offer)
                self.assertEqual(len(message) > OLD_LIMIT, count >= 454)
                events, sent, receipts, _ = await self.receive(message, accept=False)
                self.assertEqual(len(events[1]['offeredFiles']), count)
                self.assertEqual(events[-1]['state'], 'declined')
                self.assertEqual(sent[-1], ('action', 2, 'status', {
                    'taskId': offer['id'], 'type': '3', 'reason': 'user refuse'}))
                self.assertFalse(receipts)

    async def test_escaped_long_offers_present_the_same_files(self):
        for count, encoding in ((455, 'slash'), (500, 'slash'), (500, 'unicode')):
            with self.subTest(count=count, encoding=encoding):
                offer, _ = screenshots(count)
                if encoding == 'unicode':
                    rows = offer['vivoOptionalParams']['fileList']
                    for row in rows:
                        row['path'] = row['path'].replace('Screenshots', '截图')
                    offer['thumbnailUri'] = rows[0]['path']
                    escaped = engine.wire('action', 1, 'sendRequest', offer)
                else:
                    escaped = text(offer).replace('/', r'\/')
                self.assertNotEqual(escaped, text(offer))
                self.assertEqual(json.loads(escaped.partition('?')[2]), offer)
                for message in (text(offer), escaped):
                    self.assertGreater(len(message), OLD_LIMIT)
                    self.assertLess(len(message.encode()), PC_OFFER_BYTES)
                    events, _, receipts, _ = await self.receive(message, accept=False)
                    self.assertEqual([event['state'] for event in events], ['verifying', 'request', 'declined'])
                    self.assertEqual(events[1]['offeredFiles'], [[f['name'], f['size']] for f in offer['file']])
                    self.assertFalse(receipts)

    async def test_damaged_last_image_never_reports_completion(self):
        offer, members = screenshots()
        archive = pc_zip(members)
        archive[archive.rindex(members[-1][1])] ^= 1
        events, sent, receipts, get = await self.receive(text(offer), archive, accept=True)
        get.assert_called_once()
        self.assertEqual(events[-1]['state'], 'failed')
        self.assertFalse(events[-1]['files'])
        self.assertEqual(sent[-1], ('action', 2, 'status', dict(taskId=offer['id'], type='2')))
        self.assertFalse(receipts)

    async def test_invalid_long_offers_stop_before_offer_ack(self):
        offer, _ = screenshots()
        rows = offer['vivoOptionalParams']['fileList']
        message = text(offer)
        for bad in (message.replace('"date_taken":0', '"date_taken":0,"date_taken":0', 1),
                    message.replace('"path":"', '"path":"' + 'a' * 4096, 1),
                    message.replace('"last_modified":', '"other":', 1),
                    message.replace('"date_taken":0', '"date_taken":false', 1),
                    message.replace('"date_taken":0', '"date_taken":9223372036854775808', 1),
                    message.replace('"date_taken":0', '"date_taken":0,"padding":1', 1),
                    message.replace('"image/png"', '"image/jpeg"', 1),
                    text(offer | {'padding': 'a' * 4096}),
                    text(offer | {'padding': '中' * 700}).replace('中', r'\u4e2d'),
                    message.replace('/', r'\/').replace('"path":', '"path":' + ' ' * 8),
                    text(offer | {'vivoOptionalParams': {'fileList': rows[::-1]}}),
                    text(offer | {'totalSize': offer['totalSize'] + 1}),
                    text(screenshots(501)[0]), text(offer | {'fileCount': True})):
            self.assertGreater(len(bad), OLD_LIMIT)
            events, sent, receipts, _ = await self.receive(bad)
            self.assertEqual([event['state'] for event in events], ['verifying', 'failed'])
            self.assertEqual([reply[:3] for reply in sent], [('ack', 0, 'versionNegotiation')])
            self.assertFalse(receipts)
