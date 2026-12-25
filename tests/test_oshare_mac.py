# SPDX-License-Identifier: GPL-3.0-only
import base64
import hashlib
import struct
import sys
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiohttp import WSMsgType, web
from aiohttp.test_utils import make_mocked_request

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'Sources'), str(ROOT / 'scripts/research')]
from oshare_mac import MacOffer, MacSocket
from engine import wire


class MacChannelTests(unittest.IsolatedAsyncioTestCase):
    def test_native_upgrade(self):
        key = base64.b64encode(str(uuid.uuid4()).upper().encode()).decode()
        headers = {'Upgrade':'websocket', 'Connection':'Upgrade', 'Sec-WebSocket-Version':'13',
                   'Sec-WebSocket-Key':key}
        req = make_mocked_request('GET', '/websocket', headers=headers)
        req._message = req._message._replace(upgrade=True)
        expected = hashlib.sha1((key+'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()
        self.assertEqual(MacSocket()._handshake(req)[0]['Sec-WebSocket-Accept'],
                         base64.b64encode(expected).decode())
        for invalid in ('!', base64.b64encode(b'x'*36).decode()):
            headers['Sec-WebSocket-Key'] = invalid
            with self.assertRaises(web.HTTPBadRequest):
                MacSocket()._handshake(make_mocked_request('GET','/',headers=headers))

    async def test_stored_file_and_metadata(self):
        offer = MacOffer('検証.txt', b'example')
        data = offer.body
        name, extra = struct.unpack_from('<HH', data, 26)
        self.assertEqual(data[30:30+name].decode(), offer.name)
        self.assertEqual(data[30+name:30+name+extra], b'{"fileId":"1"}')
        self.assertEqual(data[30+name+extra:37+name+extra], b'example')
        for bad in ('../bad', 'a/b', 'a\\b', '/file'):
            with self.assertRaises(ValueError):
                MacOffer(bad, b'x')

    async def test_download_is_scoped(self):
        offer = MacOffer('sample', b'data')
        for remote, secure, offered, started, task in (
                ('10.0.0.1',True,True,False,offer.task), ('127.0.0.1',False,True,False,offer.task),
                ('127.0.0.1',True,False,False,offer.task), ('127.0.0.1',True,True,True,offer.task),
                ('127.0.0.1',True,True,False,'another')):
            offer.offered, offer.started = offered, started
            with self.assertRaises(web.HTTPNotFound):
                await offer.download(SimpleNamespace(remote=remote, secure=secure,
                                     query={'fileId':'1','taskId':task}))

    async def test_receipts(self):
        for case in ('ok','wrong-task','wrong-file','no-download','rejected','early','duplicate'):
            offer = MacOffer('a', b'1')
            offer.sent = case != 'no-download'
            task = {'taskId':offer.task}
            frames = [wire('ack',0,'versionNegotiation',{'protocolVersion':4}),
                      wire('ack',1,'sendRequest',task),
                      wire('action',0,'status',dict(task,type=101,fileId='2' if case=='wrong-file' else '1')),
                      wire('action',0,'status',dict(task,type=3 if case=='rejected' else 1))]
            if case=='wrong-task':frames[-1]=wire('action',0,'status',dict(taskId='other',type=1))
            if case=='early':frames[2]=frames[3]
            if case=='duplicate':frames[-1]=frames[2]
            ws = AsyncMock()
            ws.receive.side_effect=[SimpleNamespace(type=WSMsgType.TEXT,data=f) for f in frames]
            if case=='ok':
                await offer.exchange(ws)
                ws.send_str.assert_awaited_with(wire('ack',0,'status',task))
            else:
                with self.assertRaises(ValueError):
                    await offer.exchange(ws)
                self.assertEqual(ws.send_str.await_count,2)
