# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic account-channel boundaries. No sockets, credentials or discovery."""
import asyncio
from contextlib import asynccontextmanager
import ipaddress
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

if __package__:
    from .test_lyra_channel import pair
else:
    from test_lyra_channel import pair

import engine
import lyra_receive as rx
import lyra_transfer as tx
from lyra_discovery import account_device_tag
from native_discovery import Destination, _Lease
from network_routes import LANAddress


LINK = LANAddress('en7', '192.168.7.1', ipaddress.ip_network('192.168.7.0/24'))
HOST = '192.168.7.2'
LOCAL = 'DECAFBAD'
RECORD = b'synthetic-registration'
KEY = b'synthetic-secret'


def peer(kind):
    return SimpleNamespace(full_id='ABCD0123' * 8, short_id='ABCD0123', device_type=kind)


class AccountTransfer(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = root / 'sample.txt'
        self.source.write_bytes(b'hello' * 60000)
        self.dest = root / 'saved'
        self.dest.mkdir()
        self.model = engine.Engine()
        self.model.name = 'Private name'
        self.model.destination = str(self.dest)
        self.binding = self.model.xiaomi_binding = SimpleNamespace(
            active=True, generation=1, record=Mock(return_value=RECORD))
        self.events = []
        self.prompt = asyncio.Event()
        self.decide = True
        self.enterContext(patch.object(engine, 'emit', self.capture))
        self.enterContext(patch.object(tx, 'emit', self.capture))
        self.enterContext(patch.object(rx, 'interfaces', return_value=[LINK]))
        self.enterContext(patch.object(rx, 'mark_download'))
        self.enterContext(patch.object(sys, '_androp_xiaomi_beta', True, create=True))
        self.enterContext(patch.object(sys, '_androp_xiaomi_account_beta', True, create=True))
        self.legacy_open = self.enterContext(patch.object(tx.LyraChannel, 'open'))
        self.legacy_accept = self.enterContext(patch.object(rx.LyraChannel, 'accept'))
        self.kcp = Mock(drain=AsyncMock())
        self.kcp._sock.getsockname.return_value = (LINK.address, 12345)
        self.dial = self.enterContext(patch.object(tx.LyraKCP, 'connect', return_value=self.kcp))
        self.channel, self.remote = pair()
        self.channel.close, self.channel.drain = Mock(), AsyncMock()
        self.api = SimpleNamespace(open=AsyncMock(side_effect=self.connect),
                                   accept=AsyncMock(side_effect=self.connect))
        self.load = Mock(return_value=SimpleNamespace(short_id=LOCAL, device_type=21))
        self.enterContext(patch.dict(sys.modules, {
            'lyra_account_channel': SimpleNamespace(LyraAccountChannel=self.api),
            'lyra_account_auth': SimpleNamespace(load_account=self.load),
        }))
        self.reader = asyncio.StreamReader()
        self.writer = Mock(write=Mock(side_effect=self.reader.feed_data), drain=AsyncMock())
        self.writer.get_extra_info.return_value = (LINK.address, 54321)
        self.stream = self.enterContext(patch.object(tx, 'open_stream', return_value=self.writer))
        self.enterContext(patch.object(rx, 'tcp_lane', self.lane))
        lease = _Lease(None, time.monotonic(), time.monotonic() + 30, frozenset())
        self.target = Destination('lyra:choice', 'Fixture', HOST, 13210, LINK.interface, 0,
                                  None, (lease,), account_device_tag(1, bytes.fromhex(peer(1).short_id)))
        self.selection = self.target
        self.connection = self.kcp
        self.peer = peer(1)

    def tearDown(self):
        self.legacy_open.assert_not_called()
        self.legacy_accept.assert_not_called()
        self.assertFalse(self.model.busy)
        self.assertFalse(self.model.decisions)
        for value in (RECORD.decode(), LOCAL, peer(1).short_id, KEY.decode(), 'Private name'):
            self.assertNotIn(value, repr(self.events))

    def capture(self, event, **data):
        if event not in ('diagnostic', 'transfer'):
            return
        self.events.append(data)
        if data.get('state') == 'request':
            self.prompt.set()
            if self.decide is not None:
                self.model.decisions[data['id']].set_result(self.decide)

    def states(self, direction):
        return [e['state'] for e in self.events if e.get('direction') == direction and 'state' in e]

    async def connect(self, kcp, *, record, name, interface, on_stage, authorize, **options):
        self.assertIs(kcp, self.kcp)
        self.assertEqual((record, name, interface), (RECORD, 'anDrop', LINK.interface))
        self.assertNotIn('destination', options)
        on_stage('lyra_key_agree')
        if not await authorize(self.connection, self.peer):
            raise ValueError(RECORD.decode())
        on_stage('lyra_service')
        self.channel.peer_application = (b'com.takeruf.anDrop.beta' if self.peer.device_type == 21
                                         else b'com.miui.mishare.connectivity')
        return self.channel

    @asynccontextmanager
    async def lane(self, link, host, exchange):
        self.assertEqual((link, host), (LINK, HOST))
        await exchange.send(tx.frame(1, tx.integer(3, 13000), tx.node(5, 4, KEY), tx.node(1, 5, b'\1')))
        yield self.reader, AESGCM(KEY)

    async def send(self):
        self.model.discovering = True
        self.model.native_discovery = Mock()
        self.model.native_discovery.select.return_value = self.selection
        await self.model.send(self.target.handle, [self.source], preserve_originals=True)
        self.model.native_discovery.select.assert_called_once_with(self.target.handle)

    async def receive(self, **options):
        session = self.model.session = dict(id='local', protocol='lyra', direction='receive', central='')
        await rx.receive(self.model, self.capture, LINK, HOST, LOCAL, self.kcp, session, **options)

    async def test_selected_phone_approval_stream_and_receipt(self):
        async def phone():
            async with tx.control(self.remote) as exchange:
                async with self.lane(LINK, HOST, exchange):
                    offer = await exchange.message(1)
                    self.assertEqual((offer[2], offer[10]), (b'anDrop', b'com.takeruf.anDrop.beta'))
                    self.writer.write.assert_not_called()
                    await exchange.send(tx.business(1, 2, (1, offer[1]), (2, offer[3]), (3, 0)))
                    header = await exchange.receive(3)
                    self.assertEqual(tx.number(header, 1), 1)
                    await exchange.send(tx.frame(4, tx.integer(1, 1), tx.integer(2, 1)))
                    body = bytearray()
                    while chunk := await tx.read_chunk(self.reader, AESGCM(KEY), 1, len(body)):
                        body.extend(chunk)
                    self.assertEqual(body, self.source.read_bytes())
                    await exchange.send(tx.frame(5, tx.integer(1, 1), tx.integer(2, 1)))
                    self.assertEqual(await exchange.message(7), {1: offer[1], 2: offer[3]})
                    await exchange.send(tx.business(3, 8, (1, offer[1])))

        async with asyncio.timeout(3):
            await asyncio.gather(self.send(), phone())
        self.assertEqual(self.states('send')[-1], 'complete')
        self.channel.close.assert_called_once()
        self.kcp.close.assert_called_once()
        self.writer.close.assert_called_once()

    async def test_inactive_or_unselected_never_dials(self):
        self.selection = None
        await self.send()
        self.binding.active = False
        session = dict(id='inactive', direction='send')
        await tx.send_selected(self.model, session, self.target, [self.source], True)
        self.dial.assert_not_called()
        self.binding.record.assert_not_called()

    async def test_mismatched_connection_type_id_or_expired_selection_never_offers(self):
        for reason in ('connection', 'type', 'short', 'full', 'expired'):
            with self.subTest(reason=reason):
                self.connection = object() if reason == 'connection' else self.kcp
                self.peer = peer(2 if reason == 'type' else 1)
                if reason == 'short':
                    self.peer.full_id, self.peer.short_id = 'F'*64, 'F'*8
                if reason == 'full':
                    self.peer.full_id = self.peer.short_id
                with patch('native_discovery.time', monotonic=Mock(
                        return_value=self.target.expires if reason == 'expired' else 0)):
                    await self.send()
                self.assertEqual(self.states('send')[-1], 'failed')
        self.assertTrue(any(e.get('lan_step') == 'lyra_key_agree' and
                            e.get('lan_outcome') == 'failed' for e in self.events))
        self.assertFalse(self.channel.sent)
        self.stream.assert_not_called()
        self.assertEqual(self.kcp.close.call_count, 5)

    async def test_missing_authorization_or_rebinding_closes_without_offer(self):
        async def changed(*args, **kwargs):
            channel = await self.connect(*args, **kwargs)
            self.binding.generation += 1
            return channel

        for fn in (None, changed):
            self.api.open.side_effect = fn
            self.api.open.return_value = self.channel
            await self.send()
            self.assertIn(self.states('send')[-1], ('failed', 'cancelled'))
        self.assertEqual(self.channel.close.call_count, 2)
        self.assertEqual(self.kcp.close.call_count, 2)
        self.stream.assert_not_called()

    async def test_wrong_job_or_revocation_at_approval_never_streams(self):
        for revoked in (False, True):
            async with asyncio.timeout(2), tx.control(self.remote) as exchange:
                async with self.lane(LINK, HOST, exchange):
                    sender = asyncio.create_task(self.send())
                    offer = await exchange.message(1)
                    if revoked:
                        self.binding.active = False
                    job = offer[3] if revoked else b'wrong-job'
                    await exchange.send(tx.business(1, 2, (1, offer[1]), (2, job), (3, 0)))
                    await sender
                    self.assertEqual(self.states('send')[-1], 'cancelled' if revoked else 'failed')
                    self.writer.write.assert_not_called()

    async def test_changed_tcp_route_closes_before_offer(self):
        self.writer.get_extra_info.return_value = ('192.168.7.99', 54321)
        async with self.lane(LINK, HOST, self.remote):
            await self.send()
        self.assertEqual(self.states('send')[-1], 'failed')
        self.assertFalse(self.channel.sent)
        self.writer.close.assert_called_once()
        self.channel.close.assert_called_once()
        self.kcp.close.assert_called_once()

    async def test_receive_requires_supported_peer_and_same_advertisement(self):
        self.peer = peer(4)
        await self.receive()
        self.peer = peer(21)
        self.load.return_value.short_id = 'BAD00123'
        await self.receive()
        prior = tx.AccountRegistration.capture(self.model)
        self.binding.generation += 1
        await self.receive(account=prior)
        self.assertEqual(self.api.accept.await_count, 1)
        self.assertFalse(self.prompt.is_set())
        self.assertFalse(self.channel.sent)
        self.assertFalse(list(self.dest.iterdir()))

    async def test_receive_accepts_only_after_decision_and_never_overwrites(self):
        self.peer = peer(21)
        await self._receive_after_decision()

    async def test_android_waits_for_the_existing_receive_decision(self):
        self.peer = peer(1)
        await self._receive_after_decision()

    async def _receive_after_decision(self):
        existing = self.dest / self.source.name
        existing.write_bytes(b'keep')
        self.decide = None
        batch = tx.sources([self.source])
        if self.peer.device_type == 21:
            offer = tx._file_offer('anDrop', batch, account=True)
        else:
            offer = (1, b'job', tx.business(1, 1, (1, 1), (2, b'untrusted name'), (3, b'job'),
                                           (5, batch[0].metadata()), (10, b'com.miui.mishare.connectivity')))
        session = dict(id='synthetic-sender', direction='send')
        async with asyncio.timeout(3), asyncio.TaskGroup() as tasks:
            tasks.create_task(self.receive())
            tasks.create_task(tx.send_files(self.model, session, self.target, self.remote, batch,
                                             tx.Stages(session), offer=offer))
            await self.prompt.wait()
            expected = 'anDrop' if self.peer.device_type == 21 else 'Android'
            self.assertTrue(self.model.session['peer'].startswith(expected + ' · '))
            self.assertNotIn('untrusted name', repr(self.events))
            self.assertEqual(list(self.dest.iterdir()), [existing])
            self.writer.write.assert_not_called()
            await self.model.command(dict(command='decision', id='local', accept=True))
        self.assertEqual(self.states('receive')[-1], 'complete')
        self.assertEqual(existing.read_bytes(), b'keep')
        self.assertEqual((self.dest / 'sample (1).txt').read_bytes(), self.source.read_bytes())
        self.assertEqual(session['state'], 'complete')
        self.channel.drain.assert_awaited_once()
        self.kcp.drain.assert_not_called()
        self.channel.close.assert_called_once()
        self.kcp.close.assert_called_once()

    async def test_foreign_app_offer_gets_no_prompt_or_decision(self):
        self.peer = peer(21)
        await self._reject_offer(tx._file_offer('anDrop', tx.sources([self.source]))[2])

    async def test_android_cannot_present_an_androp_offer(self):
        self.peer = peer(2)
        await self._reject_offer(tx._file_offer('anDrop', tx.sources([self.source]), account=True)[2])

    async def test_android_cannot_omit_offer_sender(self):
        self.peer = peer(1)
        await self._reject_offer(tx.business(1, 1, (1, 1), (3, b'job'),
                                             (5, tx.sources([self.source])[0].metadata())))

    async def test_mac_cannot_present_android_offer(self):
        self.peer = peer(21)
        await self._reject_offer(tx.business(1, 1, (1, 1), (3, b'job'),
                                             (5, tx.sources([self.source])[0].metadata()),
                                             (10, b'com.miui.mishare.connectivity')))

    async def _reject_offer(self, raw):
        async with asyncio.timeout(2), tx.control(self.remote) as exchange:
            task = asyncio.create_task(self.receive())
            await exchange.receive(1)
            await exchange.send(raw)
            await task
        self.assertEqual(self.states('receive')[-1], 'failed')
        self.assertFalse(self.prompt.is_set())
        self.assertTrue(self.remote.inbox.empty())
        self.assertFalse(list(self.dest.iterdir()))

    async def test_generation_change_during_read_discards_private_partial(self):
        self.peer = peer(21)
        batch = tx.sources([self.source])
        first_write = asyncio.Event()
        self.model.progress = Mock(side_effect=lambda *_: first_write.set())
        async with asyncio.timeout(2), tx.control(self.remote) as exchange:
            task = asyncio.create_task(self.receive())
            await exchange.receive(1)
            await exchange.send(tx._file_offer('anDrop', batch, account=True)[2])
            self.assertEqual((await exchange.message(2))[3], 0)
            await exchange.send(tx.frame(3, tx.integer(1, 1), tx.length(2, batch[0].size),
                                         tx.node(5, 5, batch[0].tag)))
            await exchange.receive(4)
            self.reader.feed_data(tx.encode_chunk(AESGCM(KEY), 1, 0, b'hello'))
            await first_write.wait()
            self.binding.generation += 1
            self.reader.feed_data(tx.encode_chunk(AESGCM(KEY), 1, 5, b'hello'))
            await task
        self.assertEqual(self.states('receive')[-1], 'cancelled')
        self.assertEqual(self.model.progress.call_count, 1)
        self.assertTrue(self.remote.inbox.empty())
        self.assertFalse(list(self.dest.iterdir()))
        self.channel.close.assert_called_once()
        self.kcp.close.assert_called_once()

    async def test_refuse_disable_or_rebind_while_pending(self):
        self.peer = peer(21)
        self.decide = None
        for reason in ('decline', 'disable', 'change'):
            self.model.scan_enabled = True
            self.prompt.clear()
            async with asyncio.timeout(2), tx.control(self.remote) as exchange:
                receiving = asyncio.create_task(self.receive())
                await exchange.receive(1)
                await exchange.send(tx._file_offer('anDrop', tx.sources([self.source]), account=True)[2])
                await self.prompt.wait()
                if reason == 'disable':
                    self.model.scan_enabled = False
                elif reason == 'change':
                    self.binding.generation += 1
                await self.model.command(dict(command='decision', id='local', accept=reason != 'decline'))
                await receiving
                if reason == 'decline':
                    self.assertEqual((await exchange.message(2))[3], 1)
                self.assertTrue(self.remote.inbox.empty())
                self.assertFalse(list(self.dest.iterdir()))
        self.channel.drain.assert_awaited_once()
        self.assertEqual(self.channel.close.call_count, 3)
        self.assertEqual(self.kcp.close.call_count, 3)

    async def test_advertisement_only_for_current_registration_in_everyone_mode(self):
        receiver = rx.LyraReceiver(self.model, self.capture)
        self.model._observe_enabled = True
        started = asyncio.Event()

        async def advertise(*args, **kwargs):
            started.set()
            await asyncio.Future()

        listener = Mock(port=12345, accept=AsyncMock(side_effect=asyncio.Event().wait))
        with (patch.object(rx.LyraListener, 'open', return_value=listener) as opened,
              patch.object(rx, 'advertise', side_effect=advertise) as ad):
            self.binding.active = False
            receiver.sync()
            self.assertIsNone(receiver._task)
            self.binding.active = self.model.trusted_only = True
            receiver.sync()
            self.assertIsNone(receiver._task)
            self.model.trusted_only = False
            receiver.sync()
            task = receiver._task
            try:
                await asyncio.wait_for(started.wait(), 2)
                opened.assert_awaited_once_with(LINK.interface, LINK.address)
                self.assertEqual(ad.await_args.args[3:5], (LOCAL, 'anDrop'))
                self.assertEqual(ad.await_args.kwargs, {'account': True})
                self.load.assert_called_once_with(RECORD)
            finally:
                self.binding.active = False
                receiver.sync()
                await asyncio.gather(task, return_exceptions=True)
            listener.close.assert_called_once()
            self.assertIsNone(receiver._task)

    async def test_cancellation_before_receive_starts_releases_accepted_socket(self):
        self.model._observe_enabled = True
        receiver = rx.LyraReceiver(self.model, self.capture)
        receiver._task = asyncio.current_task()
        listener = Mock(port=12345, accept=AsyncMock(return_value=(self.kcp, HOST)))

        def cancel_on_launch(coro):
            task = asyncio.create_task(coro)
            task.cancel()
            return task

        async def advertising(*args, **kwargs):
            await asyncio.Future()

        with (patch.object(self.model, 'launch', cancel_on_launch),
              patch.object(rx.LyraListener, 'open', return_value=listener),
              patch.object(rx, 'advertise', advertising)):
            await receiver._offer(LINK, receiver._task, 'anDrop')
            await self.model._stop_bound_lyra()
        self.api.accept.assert_not_called()
        self.kcp.close.assert_called_once()
