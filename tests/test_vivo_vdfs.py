# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic VDFS datagrams and one TLS endpoint on IPv4 loopback only."""
import asyncio
import base64
import hashlib
import io
import ipaddress
import json
from pathlib import Path
import socket
import ssl
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from aiohttp import ClientSession, Fingerprint
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from network_routes import LANAddress
from test_vivo_pc_archive import LARGE_SHA, LARGE_SIZE, large_fixture
import vivo_vdfs as sender

LINK = LANAddress('lo0', '127.0.0.1', ipaddress.ip_network('127.0.0.0/8'))
LOCAL = 'temporary-mac'
PHONE = 'test-phone'
REPLY = dict(mType=1, pVer=2, id=PHONE, name='phone', rStatus=0, c_type=2, isHttps='true', port=10113)
LAN = dict(mType=6, id=PHONE, port=10113, ip=[dict(ip=LINK.address, m='255.0.0.0')], lan_tk='ab3f98')


def encoded(data):
    return json.dumps(data).encode()


def listener(address):
    if address != LINK.address:
        raise AssertionError('Loopback only')
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((address, 0))
        sock.setblocking(False)
        return sock
    except BaseException:
        sock.close()
        raise


class SyntheticChannel:
    authenticated = True
    peer_id, local_id = PHONE, LOCAL

    def __init__(self):
        self.outbox = asyncio.Queue()
        self.inbox = asyncio.Queue()

    async def send(self, data):
        self.outbox.put_nowait(json.loads(data))

    async def receive(self):
        return await self.inbox.get()


class VivoVDFS(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.channel = SyntheticChannel()
        self.progress = []
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.content = {'写真.jpg': b'synthetic-image' * 20000, '空.jpg': b''}
        self.files = [root / name for name in self.content]
        for path in self.files:
            path.write_bytes(self.content[path.name])

    async def transfer(self):
        return await sender.send_vdfs_offer(
            self.files, self.channel, lambda done, total: self.progress.append((done, total)),
            name='試験', link=LINK, phone=LINK.address)

    async def setup_phone(self, *, large=False):
        self.enterContext(patch.object(sender, '_route'))
        self.enterContext(patch.object(sender, 'lan_socket', side_effect=listener))
        # Obtain the test leaf from the local TLS context, verify its SPKI
        # against the VDFS offer, and pin the leaf on every HTTPS request.
        load = ssl.SSLContext.load_cert_chain
        def capture(context, path):
            self.cert = x509.load_pem_x509_certificate(Path(path).read_bytes())
            load(context, path)
        self.enterContext(patch.object(ssl.SSLContext, 'load_cert_chain', capture))
        task = asyncio.create_task(self.transfer())
        async def stop():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.addAsyncCleanup(stop)
        offer = asyncio.create_task(self.channel.outbox.get())
        try:
            await asyncio.wait([offer, task], timeout=30 if large else 4, return_when=asyncio.FIRST_COMPLETED)
            if task.done():
                task.result()
            self.offer = offer.result()
        finally:
            offer.cancel()
            await asyncio.gather(offer, return_exceptions=True)
        spki = self.cert.public_key().public_bytes(serialization.Encoding.DER,
                                                   serialization.PublicFormat.SubjectPublicKeyInfo)
        self.assertEqual(self.offer['sKey'], base64.b64encode(hashlib.sha256(spki).digest()).decode())
        self.assertEqual(self.offer['ip'], LAN['ip'])
        self.assertEqual(self.offer['id'], LOCAL)
        self.assertEqual(self.offer['mime'], 'image/*')
        self.assertEqual(self.offer['size'], sum(p.stat().st_size for p in self.files))
        self.assertEqual(self.offer['count'], 2)
        self.assertEqual(self.offer['mType'], 0)
        self.assertEqual(self.offer['pVer'], 2)
        self.assertNotIn(str(self.files[0].parent), repr(self.offer))
        self.headers = {'X-Share-DeviceId': PHONE, 'X-Share-Token': self.offer['lan_tk']}
        self.base = 'https://127.0.0.1:' + str(self.offer['port'])
        self.client = await self.enterAsyncContext(ClientSession(
            base_url=self.base, trust_env=False, headers=self.headers))
        self.pin = Fingerprint(self.cert.fingerprint(hashes.SHA256()))
        return task

    async def request(self, method, path, expected=200, **options):
        async with self.client.request(method, path, ssl=self.pin, allow_redirects=False, **options) as response:
            self.assertEqual(response.status, expected)
            return await response.read()

    async def check(self):
        self.channel.inbox.put_nowait(encoded(REPLY))
        body = await self.request('POST', '/checkLan', json={'deviceId': PHONE})
        self.assertEqual(json.loads(body), {'deviceID': LOCAL})

    async def withdraw(self, task):
        task.cancel(sender.USER_CANCEL)
        with self.assertRaises(asyncio.CancelledError) as caught:
            await asyncio.wait_for(task, 2)
        self.assertIs(caught.exception.args[0], sender.USER_CANCEL)

    async def test_user_withdraws_pending_offer_exactly_once(self):
        task = await self.setup_phone()
        await self.withdraw(task)
        self.assertEqual(self.channel.outbox.get_nowait(),
                         dict(id=LOCAL, name='試験', mType=2, status=1))
        self.assertTrue(self.channel.outbox.empty())
        self.assertEqual(self.progress, [])

    async def test_no_withdrawal_before_offer_send_returns(self):
        sending = asyncio.Event()

        async def pending(data):
            sending.set()
            await asyncio.Event().wait()

        with (patch.object(sender, '_route'), patch.object(sender, 'lan_socket', side_effect=listener),
              patch.object(self.channel, 'send', side_effect=pending) as send):
            task = asyncio.create_task(self.transfer())
            try:
                await asyncio.wait_for(sending.wait(), 4)
                await self.withdraw(task)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            self.assertEqual(send.await_count, 1)

    async def test_no_withdrawal_on_caller_timeout(self):
        task = await self.setup_phone()
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(task, .01)
        self.assertTrue(self.channel.outbox.empty())

    async def test_no_withdrawal_on_changed_session_or_lan(self):
        for change in ('authenticated', 'peer_id', 'local_id', 'route', 'during_route'):
            with self.subTest(change=change):
                self.channel = SyntheticChannel()
                task = await self.setup_phone()
                if change == 'route':
                    sender._route.side_effect = ConnectionError('offline')
                elif change == 'during_route':
                    sender._route.side_effect = lambda *_: setattr(self.channel, 'authenticated', False)
                else:
                    setattr(self.channel, change, False if change == 'authenticated' else 'different')
                await self.withdraw(task)
                self.assertTrue(self.channel.outbox.empty())

    async def test_withdrawal_is_bounded_when_transport_stalls(self):
        task = await self.setup_phone()
        await self.check()

        async def blocked(data):
            await asyncio.Event().wait()

        with patch.object(self.channel, 'send', side_effect=blocked) as send:
            await self.withdraw(task)
            self.assertEqual(send.await_count, 1)

    async def test_user_withdraws_during_download(self):
        task = await self.setup_phone()
        await self.check()
        self.channel.inbox.put_nowait(encoded(LAN))
        streaming = asyncio.Event()

        async def stalled(response, path, advance):
            await response.write(b'PK')
            streaming.set()
            await asyncio.Event().wait()

        with patch.object(sender, 'stream_archive', side_effect=stalled):
            async with self.client.get('/share', ssl=self.pin, allow_redirects=False) as response:
                self.assertEqual(response.status, 200)
                await asyncio.wait_for(streaming.wait(), 2)
                await self.withdraw(task)
        self.assertEqual(self.channel.outbox.get_nowait(), dict(id=LOCAL, name='試験', mType=2, status=1))
        self.assertTrue(self.channel.outbox.empty())

    async def test_no_withdrawal_after_all_bytes_sent(self):
        task = await self.setup_phone()
        await self.check()
        self.channel.inbox.put_nowait(encoded(LAN))
        await self.request('GET', '/share')
        await self.withdraw(task)
        self.assertTrue(self.channel.outbox.empty())

    async def test_one_pinned_download_then_status(self):
        task = await self.setup_phone()
        await self.request('GET', '/share', 403)
        await self.check()
        self.channel.inbox.put_nowait(encoded(LAN))
        for headers in ({'X-Share-Token': LAN['lan_tk']}, {'X-Share-DeviceId': 'wrong'}):
            await self.request('GET', '/share', 403, headers=headers)
        await self.request('POST', '/checkLan', 403, json={'deviceId': PHONE})
        self.files[0].write_bytes(b'changed')
        data = await self.request('GET', '/share')
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertEqual({k: z.read(k) for k in z.namelist()}, self.content)
            self.assertTrue(all(i.compress_type == zipfile.ZIP_STORED for i in z.infolist()))
        await self.request('GET', '/share', 403)
        self.assertEqual(self.progress[-1], (len(data), len(data)))
        self.assertFalse(task.done())
        status = '/share_task_status?identifier=fixture&status=8'
        await self.request('POST', status + '&status=9', 400)
        await self.request('POST', status, 403, headers={'X-Share-Token': 'wrong'})
        await self.request('POST', status)
        self.assertTrue(await asyncio.wait_for(task, 2))
        self.assertTrue(self.channel.outbox.empty())

    async def test_rejected_before_download(self):
        task = await self.setup_phone()
        self.channel.inbox.put_nowait(encoded(dict(REPLY, rStatus=2)))
        with self.assertRaises(PermissionError):
            await asyncio.wait_for(task, 2)
        self.assertEqual(self.progress, [])
        self.assertTrue(self.channel.outbox.empty())

    async def test_100_mib_verified_zip_and_receipt(self):
        with self.files[0].open('wb') as source:
            await asyncio.to_thread(large_fixture, source)
        task = await self.setup_phone(large=True)
        await self.check()
        self.channel.inbox.put_nowait(encoded(LAN))
        path = self.files[0].with_name('received.zip')
        async with self.client.get('/share', ssl=self.pin, allow_redirects=False) as response:
            self.assertEqual(response.status, 200)
            with path.open('wb') as stream:
                async for data in response.content.iter_chunked(256 << 10):
                    stream.write(data)
        with zipfile.ZipFile(path) as z:
            self.assertEqual(z.namelist(), list(self.content))
            self.assertEqual(z.read(self.files[1].name), b'')
            self.assertEqual(z.getinfo(self.files[0].name).file_size, LARGE_SIZE)
            with z.open(self.files[0].name) as downloaded:
                digest = await asyncio.to_thread(hashlib.file_digest, downloaded, 'sha256')
            self.assertEqual(digest.hexdigest(), LARGE_SHA)
        self.assertEqual(self.progress[-1], (path.stat().st_size, path.stat().st_size))
        self.assertFalse(task.done())
        await self.request('POST', '/share_task_status?identifier=fixture&status=8')
        self.assertTrue(await asyncio.wait_for(task, 2))

    async def test_changed_lan_cannot_be_followed(self):
        task = await self.setup_phone()
        await self.check()
        self.channel.inbox.put_nowait(encoded(dict(LAN, ip=[{'ip': '192.0.2.1', 'm': '255.255.255.0'}])))
        with self.assertRaises(ValueError):
            await asyncio.wait_for(task, 2)
        self.assertEqual(self.progress, [])

    async def test_no_unverified_channel_or_loopback_route_in_normal_operation(self):
        self.channel.authenticated = False
        with patch.object(sender, 'lan_socket') as sock:
            with self.assertRaises(PermissionError):
                await self.transfer()
            sock.assert_not_called()
        with patch.object(sender, 'interfaces', return_value=[LINK]), self.assertRaises(ConnectionError):
            sender._route(LINK, LINK.address)
        self.assertTrue(self.channel.outbox.empty())

    def test_decline_and_invalid_approvals(self):
        for change in (dict(mType=True), dict(pVer=1), dict(id=LOCAL), dict(sType=1),
                       dict(port=False), dict(isHttps='false'), dict(c_type=3)):
            with self.assertRaises(ValueError):
                sender._approved(encoded(dict(REPLY, **change)), PHONE)
        for change in (dict(rStatus=False), dict(rStatus='0'), dict(rStatus=1)):
            with self.assertRaises(PermissionError):
                sender._approved(encoded(dict(REPLY, **change)), PHONE)
        for body in (b'{"id":"one","id":"two"}', b'[{}]', b'\xff', b'x' * 16385):
            with self.assertRaises(ValueError):
                sender._decode(body)
        for change in (dict(mType=5), dict(ip=[]), dict(lan_tk=''), dict(id=LOCAL), dict(port=9999)):
            with self.assertRaises(ValueError):
                sender._lan(encoded(dict(LAN, **change)), PHONE, LINK.address, LINK, 10113)
