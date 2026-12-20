# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic X300 PC messages through aiohttp's client reader, without sockets or consent."""
import asyncio
import json
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import Mock

from aiohttp import WebSocketError
from aiohttp._websocket.reader import WebSocketDataQueue, WebSocketReader
from aiohttp.base_protocol import BaseProtocol

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from engine import parse_wire
from vivo_pc import PC_OFFER_BYTES, _payload, manifest, receive_pc_offer
from vivo_receive import _receipt

OLD_LIMIT = 131072
VERSION = 'action:0:versionNegotiation?{"versions":[1]}'


def offer(count, *, ascii_names=False):
    # X300 i7.h.f / TaskInfoV1.VivoFileItem, storage-backed documents.
    stem = '上海出張の議事録与会議資料'
    if ascii_names:
        stem = 'A' * len(stem)
    files = [dict(name=f'{stem}-{i:04}.pdf', mimeType='application/pdf', size=4)
             for i in range(count)]
    details = [dict(item, date_taken=0, last_modified=0,
                    path='/storage/emulated/0/Download/' + item['name']) for item in files]
    return dict(id='00000000-0000-4000-8000-000000000086', senderId='abcdef000086', senderName='合成',
                fileName=files[0]['name'], fileCount=count, totalSize=4 * count, file=files,
                mimeType='document/*', vivoOptionalParams={'fileList': details})


def text(obj):
    return 'action:1:sendRequest?' + json.dumps(obj, ensure_ascii=False, separators=(',', ':'))


def padded(message, size):
    separator = '' if message.endswith('{}') else ','
    base = message[:-1] + separator + '"padding":""}'
    count, tail = divmod(size - len(base.encode()), 3)
    assert count >= 0
    return base[:-2] + '中' * count + 'a' * tail + '"}'


def packet(data, opcode, final=True):
    n = len(data)
    length = (bytes([n]) if n < 126 else b'\x7e' + struct.pack('>H', n)
              if n <= 65535 else b'\x7f' + struct.pack('>Q', n))
    return bytes([opcode | (0x80 if final else 0)]) + length + data


async def read(message, limit=PC_OFFER_BYTES, *, split=False, binary=False):
    loop = asyncio.get_running_loop()
    queue = WebSocketDataQueue(BaseProtocol(loop), 1 << 20, loop=loop)
    reader = WebSocketReader(queue, limit, False, True)
    raw, opcode = message.encode(), 2 if binary else 1
    if split:
        # Start the continuation in the middle of a UTF-8 code point.
        cut = next(i for i, b in enumerate(raw) if b >= 0x80) + 1
        data = packet(raw[:cut], opcode, False) + packet(raw[cut:], 0)
    else:
        data = packet(raw, opcode)
    for offset in range(0, len(data), 8191):
        if reader.feed_data(data[offset:offset + 8191])[0]:
            break
    async with asyncio.timeout(1):
        return await queue.read()


class OfferLimit(unittest.IsolatedAsyncioTestCase):
    async def negotiate(self, message, *, valid=False, binary=False):
        # Stop at the decision boundary. Never supply an approval or a GET.
        incoming = asyncio.Queue()
        incoming.put_nowait(await read(VERSION))
        incoming.put_nowait(await read(message, split=True, binary=binary))
        sent = []
        decision = asyncio.get_running_loop().create_future()

        async def send_str(data):
            sent.append(parse_wire(data)[:3])

        async def pending(files):
            decision.set_result(files)
            await asyncio.Future()

        ws = Mock(receive=incoming.get, send_str=send_str)
        download = Mock(side_effect=AssertionError('Unexpected download'))
        task = asyncio.create_task(receive_pc_offer(ws, download, None, pending, None, []))
        try:
            async with asyncio.timeout(1):
                await asyncio.wait((task, decision), return_when=asyncio.FIRST_COMPLETED)
                if valid:
                    if task.done():
                        task.result()
                    self.assertEqual(sent, [('ack', 0, 'versionNegotiation'), ('ack', 1, 'sendRequest')])
                    return decision.result()
                self.assertFalse(decision.done())
                with self.assertRaises(ValueError):
                    await task
                self.assertEqual(sent, [('ack', 0, 'versionNegotiation')])
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            download.assert_not_called()

    async def test_x300_two_lists_reach_decision(self):
        for count, chars, size in ((413, 98542, 130786), (414, 98780, 131102),
                                   (450, 107348, 142478), (500, 119248, 158278)):
            with self.subTest(count=count):
                obj = offer(count)
                message = text(obj)
                self.assertEqual((len(message), len(message.encode())), (chars, size))
                self.assertEqual(parse_wire(message, unique=True)[3], obj)
                if count == 413:
                    self.assertEqual((await read(message, OLD_LIMIT)).data, message)
                else:
                    with self.assertRaises(WebSocketError) as error:
                        await read(message, OLD_LIMIT)
                    self.assertEqual(error.exception.code, 1009)
                self.assertEqual(await self.negotiate(message, valid=True),
                                 tuple((item['name'], 4) for item in obj['file']))

    async def test_legacy_offers_and_binary(self):
        obj = offer(450)
        del obj['vivoOptionalParams']
        for sample in (offer(450, ascii_names=True), obj, obj | {'vivoOptionalParams': {'documentsCount': 450}}):
            self.assertLess(len(text(sample).encode()), OLD_LIMIT)
            self.assertEqual(await self.negotiate(text(sample), valid=True, binary=True), manifest(sample)[1])
        await self.negotiate(padded(text(obj), OLD_LIMIT))
        await self.negotiate(text(offer(414)), binary=True)

    async def test_reader_byte_limits_and_continuations(self):
        self.assertEqual(PC_OFFER_BYTES, 192 * 1024)
        for limit in (OLD_LIMIT, PC_OFFER_BYTES):
            for split in (False, True):
                for size in (limit - 1, limit, limit + 1):
                    with self.subTest(limit=limit, split=split, size=size):
                        message = padded(text(offer(1)), size)
                        self.assertEqual(len(message.encode()), size)
                        self.assertLess(len(message), OLD_LIMIT)
                        if size < limit:
                            self.assertEqual((await read(message, limit, split=split)).data, message)
                        else:
                            with self.assertRaises(WebSocketError) as error:
                                await read(message, limit, split=split)
                            self.assertEqual(error.exception.code, 1009)
        for size in (OLD_LIMIT, PC_OFFER_BYTES - 1):
            self.assertEqual(await self.negotiate(padded(text(offer(1)), size), valid=True), manifest(offer(1))[1])
        # The PC parser also enforces its own cap if handed an already decoded frame.
        frame = await read(padded(text(offer(1)), PC_OFFER_BYTES), PC_OFFER_BYTES + 1)
        with self.assertRaises(ValueError):
            _payload(frame, 'action', 1, 'sendRequest')

    async def test_no_extension_for_other_steps_or_binary(self):
        for kind, index, action in (('action', 0, 'versionNegotiation'), ('action', 2, 'status'),
                                    ('ack', 0, 'versionNegotiation'), ('ack', 1, 'sendRequest')):
            for binary in (False, True):
                head = f'{kind}:{index}:{action}?{{}}'
                frame = await read(padded(head, OLD_LIMIT - 1), binary=binary)
                self.assertIn('padding', _payload(frame, kind, index, action))
                for size in (OLD_LIMIT, OLD_LIMIT + 1):
                    frame = await read(padded(head, size), binary=binary)
                    with self.assertRaises(ValueError):
                        _payload(frame, kind, index, action)
        for size, result in ((OLD_LIMIT - 1, 'other'), (OLD_LIMIT, 'invalid')):
            trace = Mock()
            replies = asyncio.Queue()
            replies.put_nowait(await read(padded('ack:2:status?{}', size)))
            await _receipt(Mock(receive=replies.get), trace)
            trace.assert_called_once_with('receipt', result)

    async def test_large_offer_scope_and_shared_character_limit(self):
        large = text(offer(450))
        # The 500-file restriction only applies to the new byte range.
        legacy = text(offer(501, ascii_names=True))
        self.assertLess(len(legacy.encode()), OLD_LIMIT)
        self.assertEqual(len(await self.negotiate(legacy, valid=True)), 501)
        for bad in (large.replace('action:1:', 'action:01:'), large.replace('sendRequest', 'status'),
                    large.replace('vivoOptionalParams', 'ignored'), text(offer(501))):
            await self.negotiate(bad)
        exact = large[:-1] + ' ' * (OLD_LIMIT - len(large)) + '}'
        self.assertEqual(len(exact), OLD_LIMIT)
        self.assertEqual(len(await self.negotiate(exact, valid=True)), 450)
        await self.negotiate(exact + ' ')

    async def test_conflicting_lists_fail_before_ack_at_both_sizes(self):
        for count in (2, 450):
            obj = offer(count)
            details = obj['vivoOptionalParams']['fileList']
            for bad in (None, {}, details[:-1], details[::-1], details + details[:1],
                        [None, *details[1:]], [dict(details[0], name='別.pdf'), *details[1:]],
                        [dict(details[0], size=3), *details[1:]], [dict(details[0], size=4.0), *details[1:]]):
                await self.negotiate(text(obj | {'vivoOptionalParams': {'fileList': bad}}))
        obj = offer(1)
        obj['totalSize'] = obj['file'][0]['size'] = 1
        obj['vivoOptionalParams']['fileList'][0]['size'] = True
        await self.negotiate(text(obj))

    async def test_existing_declaration_checks_on_large_messages(self):
        obj = offer(450)
        message = text(obj)
        for bad in (message.replace('"fileCount":450', '"fileCount":450,"fileCount":450'),
                    message.replace('"date_taken":0', '"date_taken":0,"date_taken":0', 1),
                    text(obj | {'fileCount': 449}), text(obj | {'totalSize': 1801}),
                    text(obj | {'mimeType': 'bad\n'}), message.replace('上海', '../上海'),
                    message.replace('上海', '\u202e上海')):
            await self.negotiate(bad)


if __name__ == '__main__':
    unittest.main()
