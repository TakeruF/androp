# SPDX-License-Identifier: GPL-3.0-only
"""Account-beta Mac picker -> synthetic Android peer, no IP sockets or firmware.

Wire facts, independent of the sender: nekodrop-xiaomi/src/lyra/session.rs
(lines 3-4, 90-94), scripts/research/xiaomi-lyra-route/{mac-send-552,
wlan-variants}.md. The phone uses anDrop's account and Express codecs. Its
positive admission is a test scenario, not evidence that MiShare admits us.
"""
import asyncio
import base64
import hashlib
from pathlib import Path
import plistlib
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import test_lyra_account_roundtrip as rt
    from .test_xiaomi_picker_transfer import announcement, LABEL, wlan
else:
    import test_lyra_account_roundtrip as rt
    from test_xiaomi_picker_transfer import announcement, LABEL, wlan

import engine
import lyra_account_auth as auth
import lyra_account_channel as ch
from lyra_channel import fields, pb, LyraChannel, LyraChannelError
from lyra_discovery import lyra_wlan_candidate
from lyra_kcp import LyraListener
import lyra_receive as rx
import lyra_transfer as tx
from native_discovery import NativeDiscovery

JOB = Path(__file__).resolve().parents[1] / 'build/overnight-1219/job288'
APP = b'com.takeruf.anDrop.beta'
ANDROID = b'com.miui.mishare.connectivity'
NETWORK = b'00150323'
TRANSFER = b'com.miui.mishare.connectivity:miLyraShareTransfer'
FEATURE = b'miLyraShare'
A, B, material = rt.A, rt.B, rt.material


class Phone(auth._Account):
    device_type = 1  # Matches the synthetic leaf, distinct from OTHER_PC.


class AccountPhone(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        JOB.mkdir(parents=True, exist_ok=True)
        self.enterContext(patch.object(tempfile, 'tempdir', str(JOB)))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.dest = self.root / 'inbox'
        self.dest.mkdir()
        self.sample = self.root / 'greeting.txt'
        self.sample.write_bytes(b'Hello from a synthetic Mac.\n' * 11000)
        contents = self.root / 'Contents'
        contents.mkdir()
        (contents / 'Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': APP.decode()}))
        self.enterContext(patch.object(sys, 'executable', str(contents / 'Resources/Engine/anDropEngine')))
        for flag in ('frozen', '_androp_xiaomi_beta', '_androp_xiaomi_account_beta'):
            self.enterContext(patch.object(sys, flag, True, create=True))
        self.enterContext(patch.object(socket, 'getaddrinfo', side_effect=AssertionError))
        self.enterContext(patch('socket.socket.connect', side_effect=AssertionError))
        self.service = rt.BetaService(self)
        self.service.image = rt.png()
        self.enterContext(patch.object(rt.xiaomi_link.aiohttp, 'ClientSession', self.service.client))
        self.record = rt.AccountRoundTrip.register(self)
        self.mac = auth.load_account(self.record)
        self.mac_id = base64.urlsafe_b64decode(self.service.did + '=').hex().upper()
        self.assertTrue(self.mac.full_id == self.mac_id and self.mac.device_type == 21)
        self.phone = self.make_phone()
        self.feature = FEATURE

    def make_phone(self, leaf_uid='123'):
        private = material.key()
        leaf = material.issue(material.subject(material.cn(material.PHONE, leaf_uid)), private,
                              self.service.issuer, issuer=self.service.name)
        return Phone(material.full(material.PHONE), material.full('123'), '123',
                     self.mac._issuer, leaf, private)

    async def asyncSetUp(self):
        self.lan = rt.MemoryLAN(self)
        self.states = {'send': [], 'receive': []}
        self.steps, self.saved, self.rows = [], [], []
        self.invited = asyncio.Event()
        self.drop_receipt = False
        self.legacy = [self.enterContext(patch.object(LyraChannel, method, side_effect=AssertionError))
                       for method in ('open', 'accept')]
        for module in (engine, tx):
            self.enterContext(patch.object(module, 'emit', self.capture))
        self.sender, self.receiver = engine.Engine(), engine.Engine()
        self.receiver.destination = str(self.dest)
        await rt.AccountRoundTrip.bind(self.sender, self.record)
        self.assertTrue(self.sender.xiaomi_binding.active)
        self.sender.discovering = True
        self.picker = self.sender.native_discovery = NativeDiscovery(
            self.sender, self.capture, lyra_only=True)
        rt.LOCAL.set(B)
        self.listener = await LyraListener.open(B.interface, B.address)
        self.tasks = []

    async def asyncTearDown(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.listener.close()
        self.assertFalse(any(method.called for method in self.legacy), 'Accountless fallback')
        self.assertTrue(all(sock.fd < 0 for sock in self.lan.sockets.values()))

    def capture(self, event, **data):
        if event == 'peers':
            self.rows = data['peers']
        elif event == 'diagnostic':
            step = data.get('direction'), data.get('lan_step'), data.get('lan_outcome')
            self.steps.append(step)
            if self.drop_receipt and step == ('receive', 'lyra_save', 'ok'):
                self.lan.interrupt = True
        elif event == 'transfer':
            self.states[data['direction']].append(data['state'])
            if data['state'] == 'request':
                self.request = data
                self.invited.set()

    def choose(self, short):
        # Same label on a different route. Select the second published handle.
        for host, device in (('192.168.0.4', '12345678'), (B.address, short)):
            raw = announcement(self.listener.port, device=device, medium=wlan.MEDIUM_256)
            hint = lyra_wlan_candidate(raw)
            self.assertTrue(self.picker._found(hint, host, A.interface, 0))
        other, chosen = self.rows
        self.assertEqual((chosen['brand'], chosen['name']), ('Xiaomi', LABEL))
        self.assertNotEqual(other['id'], chosen['id'])
        return chosen['id']

    async def phone_channel(self, remote, reject):
        # Like test_lyra_account_channel._android_response, keep the phone's
        # service declarations separate from the Mac's outgoing service list.
        phone = self.phone
        await remote.sync(phone, b'Phone', APP)
        self.assertTrue(remote.kind == 21 and remote.short == self.mac_id[:8])
        peer = await remote.pair(phone, NETWORK, self.mac_id)
        await remote.service(NETWORK, APP)
        data = await remote.read_data(4)
        self.assertTrue(data.startswith(b'\0'))
        sync = fields(data[1:])
        self.assertEqual(sync[1], 1)
        device = fields(sync[5])[2]
        ch._check_device(device, phone, peer)
        service, = fields(device, repeated=(14,))[14]
        self.assertEqual(fields(service), {1: b'miLyraShareTransfer', 2: APP, 4: 1})
        feature = pb((1, self.feature), (2, ANDROID), (4, 1))
        group = pb((1, 1), (3, pb((1, 3), (4, phone.device_credential()))))
        info = pb((2, 1), (3, phone.full_id.encode()), (4, phone.account_id.encode()),
                  (14, feature), (15, group), (21, 384), (23, phone.short_id.encode()))
        await remote.write_data(4, b'\0' + pb((1, 2), (6, pb((2, 1), (3, info)))))
        remote.release()
        confirmed = await remote.pair(phone, TRANSFER, self.mac_id, peer)
        self.assertTrue(confirmed == peer)
        request = await remote.read(1)
        user = fields(request[3])
        self.assertEqual((request[2], request[4]), (TRANSFER, 48))
        self.assertEqual((user[1], user[2], user[6]), (5, APP, 1))
        self.assertEqual(user[4], b'AQH//wAAABsAAQEAAAEAAAARAAUAAAAAAAAAAQABAAAAAQA=\0')
        if reject:
            await remote.write(2, pb((1, 888), (3, 1)))
            return None
        await remote.write(2, pb((2, pb((1, 1), (2, ANDROID), (6, 1))), (3, 1)))
        self.assertEqual(await remote.read(3), {})
        media, cipher = await ch._media(remote, B.interface)
        channel = ch.LyraAccountChannel(media, True, None)
        channel._control, channel._media, channel._cipher = remote, media, cipher
        channel._mark('lyra_channel')
        channel._monitor = asyncio.create_task(channel._watch_physical())
        return channel

    async def receive(self, reject):
        kcp, host = await self.listener.accept()
        self.assertEqual(host, A.address)
        remote = ch._Session(kcp, True, None)
        channel = None
        try:
            channel = await self.phone_channel(remote, reject)
            if channel is None:
                return
            session = dict(id='02' * 16, direction='receive', protocol='lyra', central='')
            self.receiver.session = session
            stage = tx.Stages(session)

            def guard():
                self.assertIs(self.receiver.session, session)
                self.assertTrue(remote.session.complete and remote.session.peer._valid())
                self.assertTrue(remote.session.peer.full_id == self.mac_id)

            async def verify():
                guard()
                self.assertEqual(kcp._sock.getpeername()[0], host)

            async with tx.control(channel, guard=guard) as exchange:
                async with rx.tcp_lane(B, host, exchange) as (reader, cipher):
                    try:
                        await rx.receive_files(self.receiver, session, exchange, reader, cipher,
                                               stage, self.saved, verify)
                    except tx.Declined:
                        self.assertFalse(self.saved)
                        stage.trace(stage.step, 'declined')
                        await channel.drain()
                        return
                    await channel.drain()
                    stage.ok()
        finally:
            if channel is not None:
                channel.close()
            remote.release()
            self.listener.close()

    async def start(self, *, reject=False, wrong_device=False):
        handle = self.choose('ABCDEF01' if wrong_device else self.phone.short_id)
        self.receiving = asyncio.create_task(self.receive(reject))
        rt.LOCAL.set(A)
        self.sending = asyncio.create_task(self.sender.send(handle, [str(self.sample)]))
        self.tasks.extend((self.receiving, self.sending))

    async def decide(self, accept):
        await self.start()
        invited = asyncio.create_task(self.invited.wait())
        self.tasks.append(invited)
        done, _ = await asyncio.wait(self.tasks, return_when=asyncio.FIRST_COMPLETED)
        if self.receiving in done:
            await self.receiving
        self.assertIn(invited, done, str(self.steps))
        self.assertEqual(self.states['send'][-1], 'waiting')
        self.assertEqual((self.request['name'], self.request['total'], self.request['count']),
                         (self.sample.name, self.sample.stat().st_size, 1))
        self.assert_no_data()
        await self.receiver.command(dict(command='decision', id=self.request['id'], accept=accept))
        await asyncio.gather(self.sending, self.receiving)

    def assert_no_data(self):
        self.assertEqual(self.lan.writes, 0)
        self.assertFalse(any(self.dest.iterdir()))
        self.assertNotIn('complete', self.states['send'])

    async def test_selected_phone_approval_content_and_receipt(self):
        async with asyncio.timeout(6):
            await self.decide(True)
        self.assertEqual(self.states['receive'].count('request'), 1)
        self.assertEqual(self.states['send'][-2:], ['confirming', 'complete'])
        self.assertGreater(self.lan.writes, 2)
        saved, = self.saved
        path = self.dest / self.sample.name
        self.assertEqual(list(self.dest.iterdir()), [path])
        self.assertTrue(path.read_bytes() == self.sample.read_bytes())
        self.assertEqual(saved['sha256'], hashlib.sha256(self.sample.read_bytes()).hexdigest())
        for side in ('send', 'receive'):
            self.assertIn((side, 'receipt', 'ok'), self.steps)

    async def test_saved_without_receipt_does_not_complete_sender(self):
        self.drop_receipt = True
        async with asyncio.timeout(6):
            with self.assertRaises(LyraChannelError):
                await self.decide(True)
            await self.sending
        self.assertTrue(self.lan.interrupted)
        self.assertTrue((self.dest / self.sample.name).read_bytes() == self.sample.read_bytes())
        self.assertEqual(self.states['send'][-2:], ['confirming', 'failed'])
        self.assertNotIn('complete', self.states['send'])

    async def test_declined_file_never_streams(self):
        async with asyncio.timeout(6):
            await self.decide(False)
        self.assertEqual(self.states['send'][-1], 'declined')
        self.assert_no_data()

    async def test_service_denial_precedes_offer(self):
        async with asyncio.timeout(6):
            await self.start(reject=True)
            await asyncio.gather(self.sending, self.receiving)
        self.assertEqual(self.states['send'][-1], 'failed')
        self.assertIn(('send', 'lyra_service', 'peer_error'), self.steps)
        self.assertEqual(len(self.lan.sockets), 2)
        self.assertFalse(self.invited.is_set())
        self.assert_no_data()

    async def assert_stops_at(self, stage, *, wrong_device=False):
        async with asyncio.timeout(6):
            await self.start(wrong_device=wrong_device)
            await self.sending
        if self.receiving.done():
            await self.receiving
        self.assertEqual(self.states['send'][-1], 'failed')
        self.assertIn(('send', stage, 'failed'), self.steps)
        self.assertNotIn(('send', 'lyra_proxy', 'start'), self.steps)
        self.assertEqual(len(self.lan.sockets), 2)
        self.assertFalse(self.invited.is_set())
        self.assert_no_data()

    async def test_different_selected_id_stops_after_first_pair(self):
        await self.assert_stops_at('lyra_key_agree', wrong_device=True)
        self.assertNotIn(('send', 'lyra_service', 'start'), self.steps)

    async def test_foreign_account_leaf_despite_matching_hints(self):
        self.phone = self.make_phone(leaf_uid='456')
        await self.assert_stops_at('lyra_key_agree')
        self.assertNotIn(('send', 'lyra_service', 'start'), self.steps)

    async def test_transfer_destination_is_not_the_published_feature(self):
        self.feature = b'miLyraShareTransfer'
        await self.assert_stops_at('lyra_service')
