# SPDX-License-Identifier: GPL-3.0-only
import asyncio, datetime, hashlib, secrets, ssl, sys, tempfile, unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock
from aiohttp import ClientSession, Fingerprint, ServerFingerprintMismatch, web
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'Sources'), str(ROOT/'scripts'/'research')]
from vivo_pc import manifest, receive_pc_offer, send_pc_offer
from vivo_pc_archive_replay import fixture, DATA, PATH
from engine import wire, parse_wire


def fixture_tls(root):
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, 'anDrop fixture')])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now-datetime.timedelta(minutes=1))
            .not_valid_after(now+datetime.timedelta(hours=1)).sign(key,hashes.SHA256()))
    (root/'cert').write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (root/'key').write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(root/'cert',root/'key')
    return tls, Fingerprint(cert.fingerprint(hashes.SHA256()))


@asynccontextmanager
async def loopback(tls, websocket, download, *, thumbnail=None, port=0):
    # Only the test client possesses this temporary session capability. It
    # never appears in the wire messages, request URLs, or access logs.
    session = secrets.token_hex(32)

    @web.middleware
    async def same_peer(request, handler):
        if request.headers.get('X-Lab-Session') != session:
            raise web.HTTPForbidden()
        return await handler(request)

    app = web.Application(middlewares=[same_peer])
    app.router.add_get('/websocket', websocket, allow_head=False)
    app.router.add_get('/download', download, allow_head=False)
    if thumbnail is not None:
        app.router.add_get('/thumbnail', thumbnail, allow_head=False)
    runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)
    await runner.setup()
    try:
        await web.TCPSite(runner, '127.0.0.1', port, ssl_context=tls).start()
        origin = f'https://127.0.0.1:{runner.addresses[0][1]}'
        async with ClientSession(trust_env=False, headers={'X-Lab-Session':session}) as client:
            yield client, origin
    finally:
        await runner.cleanup()


class VivoPC(unittest.IsolatedAsyncioTestCase):
    def test_manifest(self):
        request = dict(id='abc', fileCount=2, totalSize=3, file=[dict(name='a',size=1),dict(name='b',size=2)])
        self.assertEqual(manifest(request)[1], (('a',1),('b',2)))
        for bad in [dict(id=''),dict(fileCount=True),dict(totalSize=1),
                    dict(file=[dict(name='../a',size=1),dict(name='b',size=2)]),
                    dict(file=[dict(name='a',size=True),dict(name='b',size=2)])]:
            with self.assertRaises(ValueError):manifest(request | bad)

    async def test_tls_pinned_handoff(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tls, pin = fixture_tls(root)
            for outcome in ['accept','decline','corrupt','renamed','redirect']:
                with self.subTest(outcome=outcome):
                    dest = root/outcome
                    dest.mkdir()
                    history, downloads, saved = [], [], []
                    approve = AsyncMock(return_value=outcome!='decline')

                    async def websocket(request):
                        ws = web.WebSocketResponse()
                        await ws.prepare(request)
                        await ws.send_str(wire('action',0,'versionNegotiation',{'versions':[1]}))
                        history.append(parse_wire(await ws.receive_str()))
                        offer = dict(id='abc',fileCount=1,totalSize=len(DATA),file=[dict(name='demo.txt')])
                        await ws.send_bytes(wire('action',1,'sendRequest',offer).encode())
                        for _ in range(2):
                            history.append(parse_wire(await ws.receive_str()))
                        return ws

                    async def download(request):
                        downloads.append(dict(request.query))
                        if outcome=='redirect':raise web.HTTPFound('/unexpected')
                        raw = fixture('another.txt' if outcome=='renamed' else PATH,late_crc=True,damaged=outcome=='corrupt')
                        return web.Response(body=raw)

                    async with loopback(tls, websocket, download) as (client, origin):
                        async with client.ws_connect(origin+'/websocket',ssl=pin,max_msg_size=131072) as ws:
                            def get(params):
                                approve.assert_awaited_once()
                                return client.get(origin+'/download',params=params,ssl=pin,allow_redirects=False)
                            call = receive_pc_offer(ws,get,dest,approve,lambda *_:None,saved)
                            if outcome in ('accept','decline'):
                                self.assertEqual(await call,outcome=='accept')
                            else:
                                import zipfile
                                with self.assertRaises((ValueError,zipfile.BadZipFile)):await call
                    approve.assert_awaited_once_with((('demo.txt',len(DATA)),))
                    self.assertEqual(history[:2],[('ack',0,'versionNegotiation',{'version':1,'threadLimit':5}),
                                                 ('ack',1,'sendRequest',{'versions':[1]})])
                    expected={'accept':'1','decline':'3'}.get(outcome,'2')
                    status = {'taskId':'abc','type':expected}
                    if outcome=='decline':
                        status['reason']='user refuse'
                    self.assertEqual(history[2],('action',2,'status',status))
                    self.assertEqual(downloads,[] if outcome=='decline' else [dict(taskId='abc',name='pcsuit',vtime='true')])
                    if outcome=='accept':
                        self.assertEqual((dest/'demo.txt').read_bytes(),DATA)
                        self.assertEqual(saved[0]['sha256'],hashlib.sha256(DATA).hexdigest())
                    else:
                        self.assertEqual(list(dest.iterdir()),[])
                        self.assertFalse(saved)

    async def test_pinned_pair_transfers_files(self):
        await self.exercise_pair('accept')

    async def test_pinned_pair_declines_without_get(self):
        await self.exercise_pair('decline')

    async def test_pinned_pair_rejects_wrong_download_certificate(self):
        await self.exercise_pair('wrong_pin')

    async def test_pinned_pair_rejects_wrong_control_certificate(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        tls, _ = fixture_tls(root)
        websocket = AsyncMock(return_value=web.Response(status=403))
        download = AsyncMock(return_value=web.Response(status=403))
        async with asyncio.timeout(6), loopback(tls, websocket, download) as (client, origin):
            with self.assertRaises(ServerFingerprintMismatch):
                async with client.ws_connect(origin+'/websocket', ssl=Fingerprint(bytes(32))):
                    self.fail('Unexpected control connection')
        websocket.assert_not_awaited()
        download.assert_not_awaited()

    async def exercise_pair(self, outcome):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        tls, pin = fixture_tls(root)
        dest = root / 'received'
        dest.mkdir()
        files = [root/'送信.bin', root/'empty.txt']
        files[0].write_bytes(bytes(range(256)) * 4096)
        files[1].write_bytes(b'')
        approve = AsyncMock(return_value=outcome != 'decline')
        waiting = asyncio.get_running_loop().create_future()
        result = asyncio.get_running_loop().create_future()
        finished = asyncio.Event()
        saved, gets, sent = [], [], []

        @asynccontextmanager
        async def accept_download():
            try:
                request, response = await waiting
                await response.prepare(request)
                yield request.query, response
            finally:
                finished.set()

        async def download(request):
            if waiting.done() or finished.is_set():
                raise web.HTTPForbidden()
            gets.append(dict(request.query))
            response = web.StreamResponse(headers={'Content-Type':'application/zip'})
            waiting.set_result((request, response))
            await finished.wait()
            return response

        async def websocket(request):
            ws = web.WebSocketResponse(max_msg_size=131072)
            await ws.prepare(request)
            try:
                value = await send_pc_offer(ws, files, accept_download,
                                            lambda n, size: sent.append((n, size)))
            except Exception as exc:
                result.set_exception(exc)
            else:
                result.set_result(value)
            return ws

        async with asyncio.timeout(6), loopback(tls, websocket, download) as (client, origin):
            async with client.ws_connect(origin+'/websocket', ssl=pin, max_msg_size=131072) as ws:
                async with client.get(origin+'/download', ssl=pin, allow_redirects=False,
                                      headers={'X-Lab-Session':'other'}) as foreign:
                    self.assertEqual(foreign.status, 403)

                def get(params):
                    approve.assert_awaited_once()
                    data_pin = Fingerprint(bytes(32)) if outcome == 'wrong_pin' else pin
                    return client.get(origin+'/download', params=params, ssl=data_pin, allow_redirects=False)

                receive = receive_pc_offer(ws, get, dest, approve, lambda *_:None, saved)
                if outcome == 'wrong_pin':
                    with self.assertRaises(ServerFingerprintMismatch):
                        await receive
                    with self.assertRaises(ConnectionAbortedError):
                        await result
                else:
                    self.assertIs(await receive, outcome == 'accept')
                    self.assertIs(await result, outcome == 'accept')
            if outcome == 'accept':
                self.assertEqual(len(gets), 1)
                async with client.get(origin+'/download', params=gets[0], ssl=pin,
                                      allow_redirects=False) as replay:
                    self.assertEqual(replay.status, 403)

        approve.assert_awaited_once_with((('送信.bin', 1 << 20), ('empty.txt', 0)))
        self.assertTrue(finished.is_set())
        if outcome == 'accept':
            self.assertEqual(sent[-1][0], sent[-1][1])
            self.assertGreater(sent[-1][0], 1 << 20)
            for file, record in zip(files, saved, strict=True):
                self.assertEqual((dest/file.name).read_bytes(), file.read_bytes())
                self.assertEqual(record['sha256'], hashlib.sha256(file.read_bytes()).hexdigest())
        else:
            self.assertEqual(gets, [])
            self.assertEqual(sent, [])
            self.assertEqual(saved, [])
            self.assertEqual(list(dest.iterdir()), [])
