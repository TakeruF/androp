# SPDX-License-Identifier: GPL-3.0-only
"""CONNECT_PC selections through the beta engine and a synthetic VivoShare phone.

Connected Unix socket pairs carry ConnBase, WSS and HTTPS without opening any
network listener. The discovery datagram and interface snapshot are synthetic.
"""
import asyncio
import base64
from contextlib import asynccontextmanager
import hashlib
import json
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from aiohttp import web

from test_vivo_connbase import fixture
from test_vivo_native import IP, LINK, QUERY, SOURCE
from test_vivo_pc import fixture_tls
from test_vivo_pc_compatibility import png
import engine
from vivo_connbase import read_connection_frame
import vivo_native as native
from vivo_pc import send_pc_offer
import vivo_receive


class LocalStream(socket.socket):
    """Supply LAN addresses to the socket API without ever dialing those addresses."""

    def bind(self, address):
        self.local = address

    def connect(self, address):
        if self.local != (LINK.address, 0) or address != (IP, self.expected_port):
            raise AssertionError('Connection left the selected interface or announced port')
        self.remote = address

    def getsockname(self):
        return self.local

    def getpeername(self):
        return self.remote


class ShareHarness:
    def pair(self):
        left, right = socket.socketpair()
        stream = LocalStream(socket.AF_UNIX, socket.SOCK_STREAM, fileno=left.detach())
        for sock in (stream, right):
            self.addCleanup(sock.close)
            sock.setblocking(False)
        return stream, right

    @asynccontextmanager
    async def receiver(self, root, dest, websocket, download):
        """Run a single observer across fresh, independently authorized selections."""
        loop = asyncio.get_running_loop()
        discovered, listening, prompt = asyncio.Event(), asyncio.Event(), asyncio.Event()
        gets, transfers, receipts, progress, candidates = [], [], [], [], []

        async def checked_download(request):
            gets.append(routes.call_count)
            return await download(request)

        phone = web.Application()
        phone.router.add_get('/websocket', websocket, allow_head=False)
        phone.router.add_get('/download', checked_download, allow_head=False)
        runner = web.AppRunner(phone, access_log=None, shutdown_timeout=1)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        tls, _ = fixture_tls(root)

        def emit(event, **fields):
            if event == 'vivo_candidates':
                candidates.append(fields['candidates'])
                if fields['candidates']:
                    discovered.set()
            elif event == 'vivo_listener' and fields['code'] == 'ready':
                listening.set()
            elif event == 'vivo_progress':
                progress.append(fields['code'])
            elif event == 'transfer':
                transfers.append(fields)
                if fields['state'] == 'request':
                    prompt.set()
            elif fields.get('lan_step') == 'receipt':
                receipts.append(fields['lan_outcome'])

        self.enterContext(patch.object(engine, 'emit', emit))
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        with patch.object(Path, 'home', return_value=root), patch.dict(sys.modules, huawei_runtime=Mock()):
            app = engine.Engine()
        app.destination = str(dest)
        app._observe_enabled = True
        app._sync_receive_observer()
        self.enterContext(patch.object(native, 'interfaces', return_value=[LINK]))
        routes = self.enterContext(patch.object(vivo_receive, 'interfaces', return_value=[LINK]))
        self.enterContext(patch.object(native, 'bind_interface'))
        self.enterContext(patch.object(vivo_receive, 'bind_interface'))

        # Inject a datagram at the watcher boundary. Only a user selection
        # may answer it and open the matching ConnBase stream.
        packets = asyncio.Queue()
        replies = asyncio.Queue()

        async def datagram(sock, size):
            return await packets.get()

        def respond(packet, target):
            self.assertEqual(target, SOURCE)
            replies.put_nowait(json.loads(base64.b64decode(packet.split(b'compatGsonStr:')[1])))
            return len(packet)

        def listener(link):
            udp = Mock()
            udp.sendto.side_effect = respond
            return udp

        self.enterContext(patch.object(native, '_listener', listener))
        self.enterContext(patch.object(loop, 'sock_recvfrom', datagram))
        server = self.enterContext(patch.object(native, 'socket')).socket.return_value
        incoming_peer = self.enterContext(patch.object(loop, 'sock_accept'))
        api = self.enterContext(patch.object(vivo_receive, 'socket'))
        api.AF_INET = socket.AF_INET
        previous = None

        async def select(files, accept, *, opening, port):
            nonlocal previous

            def channel(*_):
                client, peer = self.pair()
                client.expected_port = port
                jobs.create_task(loop.connect_accepted_socket(runner.server, peer, ssl=tls))
                return client

            api.socket.side_effect = channel
            api.socket.reset_mock()
            server.reset_mock()
            incoming, handset = self.pair()
            incoming.local, incoming.remote = (LINK.address, 10191), (IP, 45000)
            incoming_peer.return_value = incoming, incoming.remote
            gets.clear()
            transfers.clear()
            receipts.clear()
            progress.clear()
            prompt.clear()
            discovered.clear()
            before = set(dest.iterdir())
            packets.put_nowait((QUERY, SOURCE))
            await discovered.wait()
            listening.clear()
            udp = app.vivo._udp
            row, = candidates[-1]
            self.assertEqual(row['address'], IP)
            udp.sendto.assert_not_called()
            server.bind.assert_not_called()
            allow = dict(command='vivo_accept', id=row['id'], allow_offer=True)
            operation = jobs.create_task(app.command(allow))
            identity = await replies.get()
            self.assertEqual(identity['serviceRecord'], 'com.vivo.share.CONNECT_PC')
            self.assertEqual(identity['port'], 10191)
            server.bind.assert_called_once_with((LINK.address, identity['port']))
            self.assertEqual(candidates[-1], [])
            self.assertFalse(transfers)
            await loop.sock_sendall(handset, opening)
            reader, writer = await asyncio.open_connection(sock=handset)
            try:
                opened = await read_connection_frame(reader, expected_id=identity['deviceId'])
                self.assertEqual((opened.service, opened.event), ('share', 'pc_accept'))
                self.assertEqual(await reader.read(), b'')
            finally:
                writer.close()
                await writer.wait_closed()
            await prompt.wait()
            udp.close.assert_called_once()
            self.assertEqual(progress, ['waiting', 'connecting'])
            self.assertEqual([t['state'] for t in transfers], ['verifying', 'request'])
            offer = transfers[-1]
            self.assertEqual(offer['offeredFiles'], [[name, size] for name, size in files])
            self.assertEqual((offer['name'], offer['count'], offer['total']),
                             (files[0][0], len(files), sum(size for _, size in files)))
            self.assertFalse(offer.get('device_identifier'))
            self.assertEqual(list(app.decisions), [offer['id']])
            if previous is not None:
                await app.command(dict(command='decision', id=previous, accept=True))
                self.assertFalse(app.decisions[offer['id']].done())
            previous = offer['id']
            self.assertFalse(gets)
            self.assertEqual(set(dest.iterdir()), before)
            checks_at_prompt = routes.call_count
            self.assertGreater(checks_at_prompt, 0)
            await app.command(dict(command='decision', id=offer['id'], accept=accept))
            await operation
            await listening.wait()
            self.assertTrue(app.vivo.enabled)
            await app.command(allow)
            self.assertEqual(progress[-1], 'expired')
            app.vivo._udp.sendto.assert_not_called()
            self.assertFalse(app.busy or app.decisions)
            udp.sendto.assert_called_once()
            self.assertEqual(api.socket.call_count, 2 if accept else 1)
            if accept:
                self.assertEqual(len(gets), 1)
                self.assertGreater(gets[0], checks_at_prompt)
            else:
                self.assertFalse(gets)
            return transfers.copy(), receipts.copy()

        async with asyncio.timeout(30), asyncio.TaskGroup() as jobs:
            watcher = jobs.create_task(app.vivo.run())
            try:
                yield select
            finally:
                watcher.cancel()


class VivoShareRoundtrip(ShareHarness, unittest.IsolatedAsyncioTestCase):
    async def exercise(self, accept):
        loop = asyncio.get_running_loop()
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(tempfile, 'tempdir', str(root)))
        dest = root / 'received'
        dest.mkdir()
        files = [root / '写真.png', root / 'メモ.txt']
        bodies = [png(17), '合成データ\n'.encode()]
        for path, body in zip(files, bodies, strict=True):
            path.write_bytes(body)

        # The reference phone validates the offer ACK, GET query, task ID and
        # completion status. Its caller supplies the final receipt on success.
        request_ready, phone_result = loop.create_future(), loop.create_future()
        finished = asyncio.Event()

        @asynccontextmanager
        async def accept_download():
            try:
                request, response = await request_ready
                await response.prepare(request)
                yield request.query, response
            finally:
                finished.set()

        async def download(request):
            if request_ready.done() or finished.is_set():
                raise web.HTTPForbidden()
            response = web.StreamResponse(headers={'Content-Type': 'application/zip'})
            request_ready.set_result((request, response))
            await finished.wait()
            return response

        async def websocket(request):
            ws = web.WebSocketResponse(protocols=('v1.vs.vivo.com.cn',))
            await ws.prepare(request)
            try:
                ok = await send_pc_offer(ws, files, accept_download, lambda *_: None)
                if ok:
                    self.assertEqual([(dest / path.name).read_bytes() for path in files], bodies)
                    await ws.send_str('ack:2:status')
                phone_result.set_result(ok)
            except Exception as error:
                phone_result.set_exception(error)
            return ws

        async with self.receiver(root, dest, websocket, download) as select:
            offered = [(p.name, len(b)) for p, b in zip(files, bodies, strict=True)]
            transfers, receipts = await select(offered, accept, opening=fixture(extra_info='{"port":"8084"}'),
                                               port=8084)
            self.assertIs(await phone_result, accept)
        if accept:
            self.assertEqual(receipts, ['start', 'ok'])
            self.assertEqual(transfers[-1]['state'], 'complete')
            self.assertCountEqual(dest.iterdir(), [dest / p.name for p in files])
            for record, path, body in zip(transfers[-1]['files'], files, bodies, strict=True):
                self.assertEqual(Path(record['path']), dest / path.name)
                self.assertEqual(Path(record['path']).read_bytes(), body)
                self.assertEqual(record['sha256'], hashlib.sha256(body).hexdigest())
        else:
            self.assertEqual([t['state'] for t in transfers], ['verifying', 'request', 'declined'])
            self.assertFalse(receipts or list(dest.iterdir()))

    async def test_selection_to_saved_files_and_phone_receipt(self):
        await self.exercise(True)

    async def test_selection_then_decline_without_download(self):
        await self.exercise(False)
