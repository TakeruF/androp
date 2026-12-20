# SPDX-License-Identifier: GPL-3.0-only
"""Supervised Lyra protocol adapter. No Xiaomi service or LAN access."""
import asyncio
from contextlib import asynccontextmanager
from ipaddress import IPv4Network
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'Sources'))
sys.path.insert(0, str(ROOT/'scripts/research/lyra-lab'))
import bridge
from network_routes import LANAddress
if __package__:
    from .test_lyra_identity import MockService
else:
    from test_lyra_identity import MockService

LAN = LANAddress('en0', '192.168.1.5', IPv4Network('192.168.1.0/24'))
PEER = dict(event='peer', id='mlx:192.168.1.7:45450', name='Redmi', address='192.168.1.7', protocol='xiaomi-lyra')
OFFER = dict(event='asked', id='xlyra:00000000-0000-4000-8000-000000000002',
             files=[dict(name=bridge.NAME, size=13)], total=13, waits=True, address=PEER['address'])
SELECT = (PEER['id'], PEER['name'])


class Worker:
    def __init__(self):
        self.stdout = asyncio.StreamReader()
        self.stdin = self
        self.out = asyncio.Queue()

    def feed(self, event):
        self.stdout.feed_data(json.dumps(event).encode() + b'\n')

    def write(self, data):
        self.out.put_nowait(json.loads(data))

    async def drain(self):
        pass


class LyraLabTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.inbox = self.root/'incoming'
        self.inbox.mkdir()
        self.events = asyncio.Queue()
        self.lab = bridge.Lab(None, lambda code, **kw: self.events.put_nowait(dict(code=code, **kw)))
        self.proc = Worker()

    async def stage(self, code):
        value = await asyncio.wait_for(self.events.get(), 2)
        self.assertEqual(value['code'], code)
        self.assertNotIn(PEER['address'], json.dumps(value))
        return value

    async def start(self):
        task = asyncio.create_task(self.lab.exchange(self.proc, LAN, SELECT, self.root))
        await self.stage('rediscovering')
        self.proc.feed(PEER)
        ready = await self.stage('ready')
        return task, ready['token']

    def test_network_and_endpoint_selection(self):
        self.assertEqual(bridge.candidate(PEER, LAN), SELECT)
        for field, value in [('address', '192.168.1.10'), ('id', 'mlx:192.168.1.7:0'),
                             ('id', 'mlx:192.168.1.7:99999'), ('id', 'localhost:4000'),
                             ('name', '\0\u202E'), ('name', PEER['address']), ('protocol', 'other')]:
            self.assertIsNone(bridge.candidate(dict(PEER, **{field: value}), LAN))
        for address in [LAN.address, '192.168.1.0', '192.168.1.255', '192.168.2.2', '8.8.8.8', '127.0.0.1']:
            peer = dict(PEER, address=address, id='mlx:'+address+':8090')
            self.assertIsNone(bridge.candidate(peer, LAN))
        for interface, network in [('utun1', LAN.network), ('en0', IPv4Network('169.254.0.0/16')),
                                   ('en0', IPv4Network('0.0.0.0/0'))]:
            with patch.object(bridge, 'interfaces', return_value=[LANAddress(interface, 'x', network)]):
                self.assertIsNone(bridge.network())

    async def test_stale_selection_and_duplicate_names_cannot_authorize(self):
        t = asyncio.create_task(self.lab.choose(self.proc, LAN))
        self.proc.feed(dict(event='discovery_ready'))
        await self.stage('scanning')
        self.proc.feed(PEER)
        token = (await self.stage('choose'))['choices'][0]['id']
        other = dict(PEER, id='mlx:192.168.1.8:4000', address='192.168.1.8')
        self.proc.feed(other)
        await self.stage('choose')
        await self.lab.commands.put(dict(action='authorize', token=token))
        await asyncio.sleep(.01)
        self.proc.feed(dict(event='peer_gone', id=PEER['id']))
        choices = (await self.stage('choose'))['choices']
        await self.lab.commands.put(dict(action='authorize', token=token))
        await self.lab.commands.put(dict(action='authorize', token=choices[0]['id']))
        self.assertEqual(await asyncio.wait_for(t, 2), (other['id'], 'Redmi'))
        self.assertTrue(self.proc.out.empty())

    async def test_only_fixture_and_explicit_decision_then_verified_return(self):
        task, token = await self.start()
        for value in ('stale', token):
            await self.lab.commands.put(dict(action='send', token=value, files=['ignored']))
        await self.stage('sending')
        sent = self.proc.out.get_nowait()
        self.assertEqual(sent['files'], [str(self.root/bridge.NAME)])
        self.assertEqual(Path(sent['files'][0]).read_bytes(), b'anDropFixture')
        self.assertEqual(sent['peer'], PEER['id'])
        self.proc.feed(dict(event='send', id='wrong', state='failed'))
        self.proc.feed(dict(event='send', id=sent['id'], state='sent'))
        await self.stage('waiting')
        self.proc.feed(dict(event='peer_gone', id=PEER['id']))
        self.proc.feed(OFFER)
        receipt = await self.stage('offer')
        self.assertTrue(self.proc.out.empty())
        for stale in [token, receipt['token']]:
            await self.lab.commands.put(dict(action='accept', token=stale))
        await self.stage('receiving')
        self.assertEqual(self.proc.out.get_nowait(), dict(do='answer', id=OFFER['id'], accept=True))
        (self.inbox/bridge.NAME).write_bytes(bridge.DATA)
        self.proc.feed(dict(event='stored', id=OFFER['id'], names=[bridge.NAME], folder=str(self.inbox)))
        self.assertEqual(await asyncio.wait_for(task, 2), 'verified')

    async def test_wrong_peer_and_wrong_offer_declined(self):
        for extra in [dict(files=[dict(name='../a', size=13)]), dict(total=13.0), dict(waits=False),
                      dict(address='192.168.1.8'), dict(files=OFFER['files']*2)]:
            task, _ = await self.start()
            self.proc.feed(dict(OFFER, **extra))
            self.assertFalse((await asyncio.wait_for(self.proc.out.get(), 2))['accept'])
            self.assertFalse(task.done())
            self.proc.feed(dict(event='lost', id=OFFER['id']))
            self.assertEqual(await asyncio.wait_for(task, 2), 'invalid')

    async def test_expired_advertisement_disables_stale_send_until_refreshed(self):
        task, old = await self.start()
        self.proc.feed(dict(event='peer_gone', id=PEER['id']))
        await self.stage('refreshing')
        await self.lab.commands.put(dict(action='send', token=old))
        self.proc.feed(PEER)
        self.assertNotEqual((await self.stage('ready'))['token'], old)
        self.proc.feed(dict(PEER, name='Changed'))
        self.assertEqual(await asyncio.wait_for(task, 2), 'changed')
        self.assertTrue(self.proc.out.empty())

    async def test_wrong_contents_and_symlinks_not_verified(self):
        name = self.inbox/bridge.NAME
        stored = dict(names=[name.name], folder=str(self.inbox))
        name.write_bytes(b'x'*13)
        self.assertFalse(bridge.verify(self.inbox, stored))
        name.unlink()
        (self.root/bridge.NAME).write_bytes(bridge.DATA)
        name.symlink_to(self.root/bridge.NAME)
        self.assertFalse(bridge.verify(self.inbox, stored))

    async def test_user_can_decline_or_cancel(self):
        task, _ = await self.start()
        self.proc.feed(OFFER)
        receipt = await self.stage('offer')
        await self.lab.commands.put(dict(action='decline', token=receipt['token']))
        self.assertFalse((await asyncio.wait_for(self.proc.out.get(), 2))['accept'])
        self.assertFalse(task.done())
        self.proc.feed(dict(event='busy', id=OFFER['id'], on=False))
        self.assertEqual(await asyncio.wait_for(task, 2), 'declined')
        task, _ = await self.start()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(self.proc.out.empty())

    async def test_cancellation_removes_mock_credentials_and_stops_worker(self):
        started = []
        @asynccontextmanager
        async def worker(binary, link, folder, home, peer='discover'):
            started.append((home, peer))
            peer_process = Worker()
            peer_process.feed(dict(event='discovery_ready'))
            peer_process.feed(PEER)
            yield peer_process
        service = MockService(self)
        with patch.object(bridge, 'network', return_value=LAN), patch.object(bridge, 'worker', worker), \
                patch('identity.aiohttp.ClientSession', side_effect=service.client):
            t = asyncio.create_task(self.lab.run())
            await self.stage('scanning')
            prompt = (await self.stage('choose'))['choices'][0]['id']
            self.assertFalse(service.requests)
            await self.lab.commands.put(dict(action='authorize', token=prompt))
            for code in ['signing_in', 'qr', 'rediscovering', 'ready']:
                await self.stage(code)
            self.assertEqual([peer for _, peer in started], ['discover', PEER['id']])
            self.assertTrue((started[1][0]/'nekodrop/xiaomi-account/device-key.pem').exists())
            t.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await t
        self.assertTrue(all(not home.exists() for home, _ in started))
