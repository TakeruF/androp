# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic Android peer over loopback. No live account or cloud requests."""
import asyncio
from pathlib import Path
import socket
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
import unittest

from engine import Engine
import lyra_account_session as ch
from lyra_account_binding import XiaomiBinding
from lyra_account_codec import fields, pb
from lyra_control import Control
from lyra_discovery import Candidate
from lyra_incoming_batch import IncomingBatch
from lyra_receiver import Inbox
from test_lyra_account_receive import Phone, local, material


class SendTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        e = self.engine = Engine()
        e.update = Mock()
        e.read_state = e.prune_peers = Mock()
        e.discovering = e.scan_enabled = True
        e.xiaomi_name = 'Mac'
        self.binding = e.xiaomi_binding = XiaomiBinding(e, Mock())
        ca = material.key()
        issuer = material.issue(material.subject('test issuer'), ca, ca, ca=True)
        record = material.registration(material.MAC_A, material.key(), issuer, ca)
        self.mac = material.auth.load_account(record)
        await self.binding._change('ready', self.mac, time.time()+200)
        key = material.key()
        leaf = material.issue(material.subject(material.cn(material.PHONE, material.UID)), key, ca)
        self.phone = Phone(material.full(material.PHONE), self.mac.account_id, material.UID,
                           issuer, leaf, key)
        self.a, b = self.enterContext(local()), self.enterContext(local())
        b.connect(self.a.getsockname())
        self.remote = ch._Session(Control(b), True, lambda _: None)
        self.addCleanup(self.remote.release)
        self.peer = Candidate(128, '127.0.0.1', b.getsockname()[1], 'lo0', 60, 'lyra:fixture',
                              'Phone', _instance=self.phone.short_id.lower().encode())
        e.lyra_peers = {self.peer.peer_id: (self.peer,)}
        self.enterContext(patch('lyra_sender.interfaces', return_value=[]))
        self.enterContext(patch('lyra_sender.find_link', return_value=SimpleNamespace(address='127.0.0.1')))
        self.enterContext(patch('lyra_sender.lan_socket', side_effect=[self.a,self.enterContext(local())]))
        self.enterContext(patch('lyra_account_sender.lan_socket', side_effect=local))
        self.enterContext(patch('lyra_receiver.lan_socket', side_effect=lambda a,k=socket.SOCK_STREAM: local(a,k)))
        self.guest = self.enterContext(patch('lyra_sender.Session'))
        self.guest.return_value.negotiate = AsyncMock()
        self.guest.return_value.open_service = AsyncMock()
        self.guest_send = AsyncMock()
        self.enterContext(patch('lyra_sender.Express')).return_value.send = self.guest_send
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.dest = self.folder/'received'
        self.dest.mkdir()
        self.sample = self.folder/'sample.bin'
        self.sample.write_bytes(b'sample' * 50000)
        self.approve = AsyncMock(return_value=True)
        self.saved = bytearray()

    async def serve(self, invalid=False):
        phone, r = self.phone, self.remote
        await r.sync(phone, b'Phone', ch._APP)
        peer = await r.pair(phone, ch._NETWORK, self.mac.full_id)
        await r.service(ch._NETWORK, ch._APP)
        data = await r.read_data(4)
        ch._check_device(fields(fields(data[1:])[5])[2], phone, peer)
        feature = pb((1, ch._ANDROID_FEATURE), (2, ch._ANDROID), (4, 1))
        group = pb((1, 1), (3, pb((1, 3), (4, phone.device_credential()))))
        info = pb((2, 1), (3, phone.full_id.encode()), (4, phone.account_id.encode()),
                  (14, feature), (15, group), (21, 384), (23, phone.short_id.encode()))
        await r.write_data(4, b'\0' + pb((1, 2), (6, pb((2, 1), (3, info)))))
        r.local += 1
        r.remote = r.full = None
        request = await r.read(5)
        self.assertEqual(request[4], b'com.miui.mishare.connectivity:miLyraShareTransfer')
        self.assertEqual(request[3], 1)
        credential = fields(fields(r.session.decrypt(request[6]))[3])
        peer.verify_share_proof(credential[3])
        proof = (self.mac if invalid else phone).share_proof()
        group = pb((1, 1), (3, pb((1, 2), (3, proof))))
        await r.write(5, pb((2, 48), (6, r.session.encrypt(group))))
        if invalid:
            return
        offer = await r.read(1)
        self.assertEqual((offer[2], offer[7]), (request[4], 1))
        user = fields(offer[3])
        self.assertEqual((user[1], user[2]), (5, ch._APP))
        config = fields(user[10])
        await r.write(2, pb((3, 1)))
        await r.read(3)
        read = r.read_sdk
        async def port(op):
            info = await read(op)
            self.assertEqual(config, {k: info[k] for k in (1, 4, 5)})
            self.assertEqual(len(info.pop(5)), 32)
            return info
        r.read_sdk = port
        r.peer_application = ch._APP
        async def save(name, block, digest):
            if block:
                self.saved.extend(block)
        batch = IncomingBatch(self.dest, self.approve, Mock(), Mock(), [])
        self.addCleanup(batch.close)
        return await Inbox(r).receive(self.approve, save, lambda _:None, lambda *_:None, batch=batch)

    async def send(self, files=None):
        await self.engine.send(self.peer.peer_id, [str(f) for f in (files or [self.sample])])

    def states(self):
        return [c.args[1] for c in self.engine.update.call_args_list]

    async def test_single(self):
        async with asyncio.timeout(8):
            accepted, _ = await asyncio.gather(self.serve(), self.send())
        self.assertTrue(accepted)
        self.assertEqual(self.saved, self.sample.read_bytes())
        self.assertEqual(self.states()[-1], 'complete')
        self.guest.assert_not_called()

    async def test_batch(self):
        files = [self.sample]
        for i in range(28):
            path = self.folder/('many-files-%02d.txt' % i)
            path.write_bytes(b'test')
            files.append(path)
        async with asyncio.timeout(8):
            accepted, _ = await asyncio.gather(self.serve(), self.send(files))
        self.assertTrue(accepted)
        for path in files:
            self.assertEqual(path.read_bytes(), (self.dest/path.name).read_bytes())
        self.assertEqual(self.states()[-1], 'complete')
        self.guest.assert_not_called()

    async def test_decline_does_not_retry(self):
        self.approve.return_value = False
        async with asyncio.timeout(8):
            accepted, _ = await asyncio.gather(self.serve(), self.send())
        self.assertFalse(accepted)
        self.assertFalse(self.saved)
        self.assertEqual(self.states()[-1], 'failed')
        self.guest.assert_not_called()

    async def test_wrong_signature_falls_back_once(self):
        async with asyncio.timeout(8):
            await asyncio.gather(self.serve(invalid=True), self.send())
        self.assertTrue(self.a.fileno() < 0)
        self.guest_send.assert_awaited_once()
        self.assertTrue(any(c.kwargs.get('xiaomi_guest_fallback') for c in self.engine.update.call_args_list))
        self.approve.assert_not_called()

    async def test_timeout_after_invitation(self):
        with patch('lyra_account_sender.AccountExpress.accept_single', side_effect=TimeoutError):
            server = asyncio.create_task(self.serve())
            try:
                await self.send()
                self.assertIn('waiting', self.states())
                self.assertEqual(self.states()[-1], 'failed')
                self.guest.assert_not_called()
            finally:
                server.cancel()
                await asyncio.gather(server, return_exceptions=True)

    async def test_unlink_cancels_setup(self):
        ready = asyncio.Event()
        async def wait(*args):
            ready.set()
            await asyncio.Future()
        with patch('lyra_account_sender.AccountSender.connect', side_effect=wait):
            async with asyncio.timeout(3):
                task = asyncio.create_task(self.send())
                await ready.wait()
                await self.binding._change('empty')
                self.assertTrue(task.cancelled())
                self.assertFalse(self.engine.outgoing)
                self.guest.assert_not_called()

    async def test_timeout_before_invitation_uses_same_endpoint(self):
        async def verify_guest(medium, stage):
            sock = self.guest.call_args.args[0].sock
            self.assertEqual(sock.getpeername(), (self.peer.host, self.peer.port))
            self.assertEqual(medium, self.peer.medium)
        self.guest.return_value.negotiate.side_effect = verify_guest
        with patch('lyra_account_sender.AccountSender.connect', side_effect=TimeoutError):
            await self.send()
        channel = self.guest.call_args.args[0]
        self.assertTrue(self.a.fileno() < 0)
        self.guest.return_value.negotiate.assert_awaited_once()
        self.guest_send.assert_awaited_once()
        self.assertTrue(channel.sock.fileno() < 0)
        self.assertEqual(self.states()[-1], 'complete')

    async def test_expired_discovery_is_not_retried(self):
        async def vanish(*args):
            self.engine.lyra_peers.clear()
            raise TimeoutError
        with patch('lyra_account_sender.AccountSender.connect', side_effect=vanish):
            await self.send()
        self.assertEqual(self.states()[-1], 'failed')
        self.guest.assert_not_called()

    async def test_unlinked_goes_straight_to_guest(self):
        await self.binding._change('empty')
        with patch('lyra_account_sender.AccountSender.connect') as connect:
            await self.send()
            connect.assert_not_called()
        self.guest_send.assert_awaited_once()
        self.assertFalse(any(c.kwargs.get('xiaomi_guest_fallback') for c in self.engine.update.call_args_list))
