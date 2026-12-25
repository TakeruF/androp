# SPDX-License-Identifier: GPL-3.0-only
"""OShare Mac v4 single-file sender. Loopback interoperability only.

PantaConnect discovery and user pairing are separate prerequisites for a
device-facing listener. Never attach this test listener to the 8881 route.
"""
import asyncio
import base64
import hashlib
import io
import secrets
import uuid
import zipfile

from aiohttp import hdrs, web, WSMsgType
from aiohttp.http_websocket import WS_KEY

from android_files import safe_name
from engine import parse_wire, wire


class MacSocket(web.WebSocketResponse):
    """O+Connect encodes the printable UUID rather than its 16 octets."""
    def _handshake(self, request):
        keys = request.headers.getall(hdrs.SEC_WEBSOCKET_KEY, [])
        if len(keys) != 1 or request.headers.get(hdrs.SEC_WEBSOCKET_VERSION) != '13':
            raise web.HTTPBadRequest()
        key = keys[0]
        try:
            raw = base64.b64decode(key, validate=True)
            if len(raw) == 16:
                return super()._handshake(request)
            identifier = uuid.UUID(raw.decode('ascii'))
            if str(identifier).upper().encode() != raw:
                raise ValueError
        except ValueError:
            raise web.HTTPBadRequest() from None
        # Retain aiohttp's upgrade/header checks. Compute the response over
        # the exact wire value, as required by the WebSocket handshake.
        headers = request.headers.copy()
        headers[hdrs.SEC_WEBSOCKET_KEY] = base64.b64encode(identifier.bytes).decode()
        result = super()._handshake(request.clone(headers=headers))
        result[0][hdrs.SEC_WEBSOCKET_ACCEPT] = base64.b64encode(
            hashlib.sha1(key.encode('ascii') + WS_KEY).digest()).decode()
        return result


class MacOffer:
    def __init__(self, name, content):
        if safe_name(name) != name or not 0 < len(content) <= 8 * 1024 * 1024:
            raise ValueError('Expected a single small file')
        self.task = secrets.token_hex(16)
        self.name = name
        self.size = len(content)
        buf = io.BytesIO()
        entry = zipfile.ZipInfo(name)
        # Android's Mac transfer format uses a raw JSON local extra field.
        entry.extra = b'{"fileId":"1"}'
        with zipfile.ZipFile(buf, 'w') as archive:
            archive.writestr(entry, content)
        self.body = buf.getvalue()
        self.claimed = self.offered = self.started = self.sent = False
        self.disconnect = asyncio.Event()
        self.result = asyncio.get_running_loop().create_future()

    def metadata(self):
        mime = 'application/octet-stream'
        return dict(taskId=self.task, senderName='anDrop', senderId=secrets.token_hex(8),
                    fileName=self.name, mimeType=mime, totalSize=self.size, fileCount=1,
                    file=[dict(name=self.name, size=self.size, mimeType=mime, fileId='1',
                               filePath=self.name, isFolder=False)])

    async def download(self, request):
        if (request.remote != '127.0.0.1' or not request.secure or not self.offered
                or self.started or self.result.done() or len(request.query) != 2
                or request.query.get('taskId') != self.task or request.query.get('fileId') != '1'):
            raise web.HTTPNotFound()
        self.started = True
        response = web.StreamResponse(headers={'Content-Type': 'application/zip',
            'Content-Disposition': 'attachment; filename="files.zip"'})
        response.enable_chunked_encoding()
        await response.prepare(request)
        await response.write_eof(self.body)
        self.sent = True
        return response

    async def exchange(self, ws):
        async def read():
            frame = await ws.receive()
            if frame.type != WSMsgType.TEXT:
                raise ValueError('Expected text control frame')
            return parse_wire(frame.data, unique=True)

        # The native client installs its frame handler asynchronously.
        await asyncio.sleep(.15)
        await ws.send_str(wire('action', 0, 'versionNegotiation', {'version': 2, 'protocolVersion': 4}))
        kind, index, name, data = await read()
        if (kind, index, name) != ('ack', 0, 'versionNegotiation') or data.get('protocolVersion') != 4:
            raise ValueError('Unexpected Mac protocol version')
        self.offered = True
        await ws.send_str(wire('action', 0, 'sendRequest', self.metadata()))
        accepted = file_ok = False
        for _ in range(3):
            kind, index, name, data = await read()
            if data.get('taskId') != self.task:
                raise ValueError('Wrong task')
            if (kind, name) == ('ack', 'sendRequest') and not accepted:
                accepted = True
                continue
            status = data.get('type')
            if (kind, name) != ('action', 'status') or not accepted or type(status) is not int:
                raise ValueError('Invalid status')
            if status == 101 and data.get('fileId') == '1' and self.sent and not file_ok:
                file_ok = True
                continue
            if status == 1 and file_ok and 'fileId' not in data:
                await ws.send_str(wire('ack', index, 'status', {'taskId': self.task}))
                return
            raise ValueError('Incomplete or rejected transfer')
        raise ValueError('Missing final receipt')

    async def websocket(self, request):
        if request.remote != '127.0.0.1' or not request.secure or self.claimed:
            raise web.HTTPForbidden()
        ws = MacSocket(compress=False, max_msg_size=16384, timeout=1)
        await ws.prepare(request)
        self.claimed = True
        try:
            async with asyncio.timeout(10):
                await self.exchange(ws)
        except Exception as exc:
            if not self.result.done():
                self.result.set_exception(exc)
        else:
            if not self.result.done():
                self.result.set_result(self.task)
                # The native agent owns a persistent socket. Task completion
                # must not itself disconnect the paired device.
                try:
                    await asyncio.wait_for(self.disconnect.wait(), 5)
                except TimeoutError:
                    pass
        finally:
            self.offered = False
            await ws.close()
        return ws

    def application(self):
        app = web.Application()
        app.router.add_get('/websocket', self.websocket, allow_head=False)
        app.router.add_get('/download', self.download, allow_head=False)
        return app
