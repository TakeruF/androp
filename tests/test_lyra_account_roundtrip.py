# SPDX-License-Identifier: GPL-3.0-only
"""Two synthetic account-beta Macs. Only the host fixture and network I/O are local doubles."""
import asyncio
import base64
from contextvars import ContextVar
import hashlib
import ipaddress
import json
from pathlib import Path
import plistlib
import socket
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / part) for part in
                ('Sources', 'scripts/research/lyra-lab', 'scripts/research/xiaomi-beta')]

import engine
import lyra_advertise
from lyra_account_auth import load_account
from lyra_account_channel import LyraAccountChannel
from lyra_channel import LyraChannel, LyraChannelError
from lyra_discovery import lyra_wlan_candidate
from lyra_kcp import LyraKCP
import lyra_receive as rx
import lyra_transfer as tx
from native_discovery import Destination, _Lease
from network_routes import LANAddress
import xiaomi_link

if __package__:
    from . import test_lyra_account_auth as material
    from .test_lyra_advertise import reply
    from .test_xiaomi_link import BetaService, LINK, png
else:
    import test_lyra_account_auth as material
    from test_lyra_advertise import reply
    from test_xiaomi_link import BetaService, LINK, png


APP = 'com.takeruf.anDrop.beta'
SUBNET = ipaddress.ip_network('192.168.0.0/24')
A = LANAddress('en42', '192.168.0.2', SUBNET)
B = LANAddress('en42', '192.168.0.3', SUBNET)
LOCAL = ContextVar('synthetic_interface')


class MemorySocket:
    """Datagrams go through the real listener, KCP queues, ordering and ACKs."""
    def __init__(self, lan, family, kind):
        if family != socket.AF_INET or kind not in (socket.SOCK_DGRAM, socket.SOCK_STREAM):
            raise AssertionError('Unexpected socket')
        self.lan, self.kind = lan, kind
        self.fd = 20000 + len(lan.sockets)
        lan.sockets[self.fd] = self
        self.queue = asyncio.Queue()
        self.callback = self.remote = None

    def fileno(self):
        return self.fd

    def setblocking(self, enabled):
        if enabled:
            raise AssertionError('Blocking socket')

    def setsockopt(self, level, option, index):
        if (level, option, index) != (socket.IPPROTO_IP, 25, 42):
            raise AssertionError('Unexpected interface')

    def bind(self, address):
        if address != (LOCAL.get().address, 0):
            raise AssertionError('Unexpected local endpoint')
        self.local = (address[0], self.fd)
        self.lan.bound[self.local] = self

    def getsockname(self):
        return self.local

    def get_extra_info(self, name):
        return {'sockname': self.local, 'peername': self.peer}[name]

    def getpeername(self):
        return self.peer

    def connect(self, address):
        if self.lan.bound[address].kind != self.kind:
            raise AssertionError('Wrong transport')
        self.peer = address

    def send(self, data):
        dst = self.lan.bound[self.peer]
        if self.lan.interrupt and self.local[0] == B.address:
            self.lan.interrupted = True
            dst.queue.put_nowait(None)
            asyncio.get_running_loop().call_soon(dst.callback)
            raise ConnectionError('Synthetic interruption')
        if dst.fd >= 0:
            dst.queue.put_nowait((data, self.local))
            if dst.callback:
                asyncio.get_running_loop().call_soon(dst.callback)
        return len(data)

    def recvfrom(self, size):
        if self.queue.empty():
            raise BlockingIOError
        datagram = self.queue.get_nowait()
        if datagram is None:
            raise ConnectionResetError
        return datagram

    def listen(self, backlog):
        self.accepted = asyncio.Queue()

    def write(self, data):
        if self.lan.disconnect_stream and self.lan.writes:
            raise ConnectionResetError
        self.lan.writes += 1
        self.remote.reader.feed_data(data)

    async def drain(self):
        await asyncio.sleep(0)

    def close(self):
        if self.fd >= 0 and self.remote:
            self.remote.reader.feed_eof()
        self.fd = -1


class MemoryLAN:
    def __init__(self, test):
        self.sockets, self.bound = {}, {}
        self.writes = 0
        self.interrupt = self.interrupted = self.disconnect_stream = False
        loop = asyncio.get_running_loop()

        def index(name):
            test.assertEqual(name, LOCAL.get().interface)
            return 42

        def interfaces():
            return [LOCAL.get()]

        def attach(fd, callback):
            sock = self.sockets[fd]
            sock.callback = callback
            for _ in range(sock.queue.qsize()):
                loop.call_soon(callback)

        def detach(fd):
            self.sockets[fd].callback = None

        async def connect(sock, address):
            sock.connect(address)
            remote = MemorySocket(self, socket.AF_INET, socket.SOCK_STREAM)
            remote.local, remote.peer = address, sock.local
            sock.remote, remote.remote = remote, sock
            sock.reader, remote.reader = asyncio.StreamReader(), asyncio.StreamReader()
            await self.bound[address].accepted.put((remote, sock.local))

        async def stream(*, sock):
            return sock.reader, sock

        test.enterContext(patch.object(socket, 'socket', lambda *args: MemorySocket(self, *args)))
        test.enterContext(patch.object(socket, 'if_nametoindex', index))
        test.enterContext(patch('network_routes.interface_snapshot', side_effect=AssertionError))
        test.enterContext(patch('vendor_lan.interfaces', interfaces))
        test.enterContext(patch.object(rx, 'interfaces', interfaces))
        test.enterContext(patch.object(loop, 'add_reader', attach))
        test.enterContext(patch.object(loop, 'remove_reader', detach))
        test.enterContext(patch.object(loop, 'sock_recvfrom', lambda sock, size: sock.queue.get()))
        test.enterContext(patch.object(loop, 'sock_accept', lambda sock: sock.accepted.get()))
        test.enterContext(patch.object(loop, 'sock_connect', connect))
        test.enterContext(patch.object(asyncio, 'open_connection', stream))


class AccountRoundTrip(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.dest = self.root / 'inbox'
        self.dest.mkdir()
        self.sample = self.root / 'sample.txt'
        self.sample.write_bytes(b'Hello from anDrop.\n' * 15000)
        # Same synthetic frozen host shape as test_lyra_channel. No signed
        # binary, host secrets, access groups, Keychain or platform overrides.
        contents = self.root / 'Contents'
        contents.mkdir()
        (contents / 'Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': APP}))
        self.enterContext(patch.object(sys, 'executable', str(contents / 'Resources/Engine/anDropEngine')))
        for flag in ('frozen', '_androp_xiaomi_beta', '_androp_xiaomi_account_beta'):
            self.enterContext(patch.object(sys, flag, True, create=True))
        self.enterContext(patch('socket.getaddrinfo', side_effect=AssertionError))
        self.enterContext(patch('socket.socket.connect', side_effect=AssertionError))
        self.service = BetaService(self)
        self.service.image = png()
        self.enterContext(patch.object(xiaomi_link.aiohttp, 'ClientSession', self.service.client))
        self.records = [self.register(), self.register()]

    def register(self):
        events = []
        xiaomi_link._command(json.dumps(LINK).encode() + b'\n', lambda **event: events.append(event))
        self.assertEqual([item['event'] for item in events], ['qr', 'approved', 'registered'])
        self.assertEqual(set(events[0]), {'event', 'png', 'seconds'})
        self.assertTrue(type(events[0]['seconds']) is int and 1 <= events[0]['seconds'] <= 180)
        self.assertEqual(set(events[1]), {'event'})
        self.assertEqual(set(events[2]), {'event', 'record'})
        return base64.b64decode(events[-1]['record'], validate=True)

    async def asyncSetUp(self):
        self.lan = MemoryLAN(self)
        self.invited = asyncio.Event()
        self.states = {'send': [], 'receive': []}
        self.steps, self.authorizations, self.tasks = [], [], []
        self.interrupt_receipt = False
        self.sensitive = False
        self.forbidden = ['BEGIN PRIVATE KEY', 'BEGIN CERTIFICATE', 'secret-fixture']
        for module in (engine, tx):
            self.enterContext(patch.object(module, 'emit', self.capture))
        self.enterContext(patch.object(rx, 'advertise', self.announce))
        # Tripwires only. The authenticated subclass runs unchanged.
        self.legacy = [self.enterContext(patch.object(LyraChannel, method, side_effect=AssertionError))
                       for method in ('open', 'accept')]
        self.sender, self.receiver = engine.Engine(), engine.Engine()
        self.receiver.destination = str(self.dest)

    async def stop(self):
        self.receiver._observe_enabled = False
        self.receiver._sync_receive_observer()
        tasks = set(self.tasks) | self.receiver.jobs
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.tasks.clear()
        self.assertTrue(all(s.fd < 0 for s in self.lan.sockets.values()), 'Open network endpoint')

    async def asyncTearDown(self):
        await self.stop()
        for method in self.legacy:
            self.assertFalse(method.called, 'Accountless fallback')
        self.assertFalse(self.sensitive, 'Registration data reached an engine event')

    async def announce(self, interface, host, port, device, name, stage, *, account):
        # Replace Bonjour I/O only. The receiver chooses its own live record,
        # listener and port. Parse the real TXT in a synthetic DNS-SD reply.
        if not self.advertisement.done():
            self.assertEqual((interface, host, account), (B.interface, B.address, True))
            txt = lyra_advertise._txt(port, device, name, account=account)
            self.assertTrue(b'anDropOS=Darwin' in txt and
                            b'anDropSvc=' + APP.encode() + b':miLyraShareTransfer' in txt)
            self.advertisement.set_result(lyra_wlan_candidate(reply(txt)))
        stage('lyra_advertising')
        await asyncio.Future()

    def capture(self, event, **data):
        if event == 'transfer':
            self.states[data['direction']].append(data['state'])
            if data['direction'] == 'receive' and data['state'] == 'verifying':
                self.incoming.set_result(self.receiver.session['task'])
            if data['state'] == 'request':
                self.request = data
                self.invited.set()
            if data['state'] == 'complete' and data['direction'] == 'receive':
                self.saved = data['files']
        if event == 'diagnostic':
            step = data.get('lan_step'), data.get('lan_outcome')
            self.steps.append((data.get('direction'), *step))
            if self.interrupt_receipt and step == ('lyra_save', 'ok'):
                self.lan.interrupt = True
        text = str(data)
        self.sensitive |= any(value in text for value in self.forbidden)

    @staticmethod
    async def bind(model, record):
        request = dict(command='bind', record=base64.b64encode(record).decode('ascii'))
        await model.xiaomi_binding._feed(bytearray(), json.dumps(request).encode() + b'\n')

    async def start(self, *, wrong_pin=False, consent=True):
        identities = []
        for model, raw in zip((self.sender, self.receiver), self.records):
            self.forbidden.append(base64.b64encode(raw).decode('ascii'))
            await self.bind(model, raw)
            self.assertTrue(model.xiaomi_binding.active)
            identity = load_account(model.xiaomi_binding.record())
            self.assertEqual(identity.device_type, 21)
            identities.append(identity.full_id)
            self.forbidden.extend((identity.full_id, identity.short_id, identity.account_id))
        local = tx.AccountRegistration.capture(self.sender)
        own, selected = identities
        self.assertTrue(own != selected)
        LOCAL.set(B)
        self.advertisement = asyncio.get_running_loop().create_future()
        self.incoming = asyncio.get_running_loop().create_future()
        self.receiver._observe_enabled = True
        self.receiver.lyra_receiver = rx.LyraReceiver(self.receiver, self.capture)
        self.receiver.lyra_receiver.sync()
        hint = await asyncio.wait_for(self.advertisement, 3)
        self.assertTrue(hint is not None and hint.deviceType == 21 and hint.account_tag is not None)
        now = time.monotonic()
        leases = tuple(_Lease(owner, now, now + hint.ttl, hint.bye_tags) for owner in hint.owners)
        # The ordinary picker intentionally excludes desktops. This explicit
        # own-app selection also pins the independently known full identity.
        target = Destination('lyra:mac', hint.name, B.address, hint.port, A.interface, 0,
                             hint.record_tag, leases, hint.account_tag)
        pin = selected
        if wrong_pin:
            pin = pin[:-1] + ('0' if pin[-1] != '0' else '1')

        async def send():
            session = dict(id='01' * 16, direction='send', protocol='lyra')
            stage = tx.Stages(session)
            batch = tx.sources([self.sample])
            offer = tx._file_offer('anDrop', batch, account=True)
            kcp = await LyraKCP.connect(target.host, target.port, target.interface, target.scope,
                                        expires=target.expires)
            channel = None

            async def authorize(connection, peer):
                authorized = (connection is kcp and local.current() and peer.device_type == 21
                              and peer.full_id == selected and target.matches_account_peer(peer)
                              and consent is True)
                self.authorizations.append(authorized)
                return authorized

            try:
                channel = await LyraAccountChannel.open(
                    kcp, record=local.binding.record(), interface=target.interface, on_stage=stage,
                    authorize=authorize, expected_full=pin, destination='androp')
                await tx.send_files(self.sender, session, target, channel, batch, stage,
                                    offer=offer, guard=local.check,
                                    local_address=kcp._sock.getsockname()[0])
            finally:
                if channel is not None:
                    channel.close()
                kcp.close()

        LOCAL.set(A)
        self.sending = asyncio.create_task(send())
        self.tasks.append(self.sending)
        self.receiving = await asyncio.wait_for(self.incoming, 3)
        self.tasks.append(self.receiving)

    async def decide(self, accepted):
        await self.start()
        invited = asyncio.create_task(self.invited.wait())
        self.tasks.append(invited)
        done, _ = await asyncio.wait(self.tasks, timeout=5, return_when=asyncio.FIRST_COMPLETED)
        if self.sending in done:
            await self.sending
        self.assertTrue(invited in done, 'No file approval request')
        self.assertEqual(self.authorizations, [True])
        self.assertEqual(self.states['send'][-1], 'waiting')
        self.assertEqual((self.request['name'], self.request['total'], self.request['count']),
                         (self.sample.name, self.sample.stat().st_size, 1))
        self.assert_no_data()
        if accepted is None:
            await self.receiver.xiaomi_binding._feed(bytearray(), b'{"command":"clear"}\n')
            accepted = True  # A late decision for the now-revoked session.
        await self.receiver.command(dict(command='decision', id=self.request['id'], accept=accepted))

    def assert_no_data(self):
        self.assertEqual(self.lan.writes, 0)
        self.assertFalse(any(self.dest.iterdir()))
        self.assertNotIn('complete', self.states['send'])

    async def approved_copy(self):
        await self.decide(True)
        await asyncio.gather(self.sending, self.receiving)
        self.assertEqual(self.states['send'][-2:], ['confirming', 'complete'])
        self.assertEqual(self.states['receive'][-1], 'complete')
        self.assertEqual(self.states['receive'].count('request'), 1)
        for side in ('send', 'receive'):
            for step in ('lyra_key_agree', 'lyra_service', 'lyra_channel', 'lyra_stream'):
                self.assertIn((side, step, 'start'), self.steps)
            self.assertIn((side, 'receipt', 'ok'), self.steps)
        self.assertIn(('receive', 'lyra_save', 'ok'), self.steps)
        self.assertGreaterEqual(self.lan.writes, 3)
        saved, = self.saved
        path = self.dest / self.sample.name
        self.assertEqual(list(self.dest.iterdir()), [path])
        self.assertEqual(path.read_bytes(), self.sample.read_bytes())
        self.assertEqual(saved['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
        return path

    async def test_approval_save_and_matching_final_receipt_both_directions(self):
        async with asyncio.timeout(10):
            self.sample = await self.approved_copy()
            await self.stop()
            self.records.reverse()
            self.sender, self.receiver = self.receiver, self.sender
            self.dest = self.root / 'return'
            self.dest.mkdir()
            self.receiver.destination = str(self.dest)
            self.invited.clear()
            self.states = {'send': [], 'receive': []}
            self.steps.clear()
            self.authorizations.clear()
            self.lan.writes = 0
            await self.approved_copy()

    async def test_user_decline_never_streams(self):
        async with asyncio.timeout(6):
            await self.decide(False)
            with self.assertRaises(tx.Declined) as failure:
                await self.sending
            self.assertTrue(failure.exception.file_rejected)
            await self.receiving
        self.assertEqual(self.states['receive'][-1], 'declined')
        self.assert_no_data()

    async def test_unlink_during_approval_invalidates_late_accept(self):
        async with asyncio.timeout(6):
            await self.decide(None)
            await self.receiving
        self.assertFalse(self.receiver.xiaomi_binding.active)
        self.assertEqual(self.states['receive'][-1], 'cancelled')
        self.assertFalse(self.receiver.decisions)
        self.assert_no_data()

    async def test_wrong_full_id_with_matching_prefix_stops_before_authorize(self):
        await self.start(wrong_pin=True)
        with self.assertRaises(LyraChannelError):
            await asyncio.wait_for(self.sending, 5)
        self.assertEqual(self.authorizations, [])
        self.assertFalse(self.invited.is_set())
        self.assert_no_data()

    async def test_rejected_selection_does_not_open_a_file_lane(self):
        await self.start(consent=False)
        with self.assertRaises(LyraChannelError):
            await asyncio.wait_for(self.sending, 5)
        self.assertEqual(self.authorizations, [False])
        self.assertFalse(self.invited.is_set())
        self.assert_no_data()

    async def test_different_account_fails_before_offer(self):
        ca = material.key()
        issuer = material.issue(material.subject('test issuer'), ca, ca, ca=True)
        self.records = [material.registration(device, material.key(), issuer, ca, uid=uid)
                        for device, uid in ((material.MAC_A, '123'), (material.MAC_B, '456'))]
        await self.start()
        await asyncio.wait_for(self.receiving, 5)
        self.assertEqual(self.states['receive'][-1], 'failed')
        self.assertEqual(self.authorizations, [])
        self.assertFalse(self.invited.is_set())
        self.assert_no_data()

    async def test_same_account_with_untrusted_issuer_fails_during_authentication(self):
        # Both registrations validate locally. The client checks the server's
        # certificate first, before either side may authorize a service.
        ca = material.key()
        issuer = material.issue(material.subject('test issuer'), ca, ca, ca=True)
        self.records[0] = material.registration(material.MAC_A, material.key(), issuer, ca, uid='123')
        await self.start()
        with self.assertRaises(LyraChannelError) as failure:
            await asyncio.wait_for(self.sending, 5)
        self.assertEqual(failure.exception.stage, 'lyra_key_agree')
        for side in ('send', 'receive'):
            self.assertIn((side, 'lyra_key_agree', 'start'), self.steps)
            self.assertNotIn((side, 'lyra_service', 'start'), self.steps)
        self.assertEqual(self.authorizations, [])
        self.assertFalse(self.invited.is_set())
        self.assert_no_data()

    async def test_lost_receipt_never_completes_sender(self):
        self.interrupt_receipt = True
        async with asyncio.timeout(6):
            await self.decide(True)
            await self.receiving
            with self.assertRaises(LyraChannelError):
                await self.sending
        self.assertTrue(self.lan.interrupted)
        self.assertEqual(self.states['receive'][-1], 'failed')
        self.assertEqual((self.dest / self.sample.name).read_bytes(), self.sample.read_bytes())
        self.assertEqual(self.states['send'][-1], 'confirming')

    async def test_interrupted_stream_discards_partial_file(self):
        self.lan.disconnect_stream = True
        async with asyncio.timeout(6):
            await self.decide(True)
            with self.assertRaises(ConnectionResetError):
                await self.sending
            await self.receiving
        self.assertEqual(self.lan.writes, 1)
        self.assertEqual(self.states['receive'][-1], 'failed')
        self.assertNotIn('complete', self.states['send'])
        self.assertFalse(any(self.dest.iterdir()))
