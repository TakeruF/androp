# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic Android peer over loopback. No live account or cloud requests."""
import asyncio
import base64
from pathlib import Path
import socket
import struct
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
import unittest

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from engine import Engine
import lyra_account_session as ch
from lyra_account_binding import XiaomiBinding
from lyra_account_codec import fields, pb
from lyra_control import ACK, CONVERSATION, HEADER, Control, ProtocolError
from lyra_discovery import Candidate
from lyra_express import choice, node, number, parse, value
from lyra_incoming_batch import IncomingBatch
from lyra_lane import Lane
from lyra_receiver import Inbox
from test_lyra_account_receive import Phone, local, material


def mishare_accepts(user):
    """Sender check in MiShare 5.5.2 (E0.b), run before any prompt. False is 888."""
    platform, package = user[1], user[2]
    return (platform == 1 and package == b'com.miui.mishare.connectivity'
            or platform == 2
            or platform == 5 and package.startswith(b'com.xiaomi.hyperConnect'))


class AccountFramingTests(unittest.IsolatedAsyncioTestCase):
    async def test_encrypted_headers_are_scoped(self):
        cipher = AESGCM(bytes(32))
        iv = bytes(12)
        data = choice(1, node(5, 0, choice(1, number(3, 12345))))
        sealed = iv + cipher.encrypt(iv, data, None)

        async def event(header, *, account=True, fragment=b''):
            lane = Lane(None, account=account)
            lane.cipher = cipher
            body = fragment + sealed
            lane.buffer.extend(struct.pack('!HH', header, len(body)+4) + body)
            return value(await lane.event(1), 3, 3)

        self.assertEqual(await event(0x8104), 12345)
        for header in (0x8218, 0x8258):
            self.assertEqual(await event(header, fragment=b'\0\0\0\1'), 12345)
            with self.assertRaisesRegex(ProtocolError, 'lane_fragment'):
                await event(header, fragment=b'\0\1\0\1')
        for header in (0x8108, 0x8114, 0x8204, 0x8304):
            with self.assertRaisesRegex(ProtocolError, 'lane_header'):
                await event(header)
        with self.assertRaisesRegex(ProtocolError, 'lane_header'):
            await event(0x8104, account=False)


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

    async def serve(self, invalid=False, *, channel_reply=None):
        phone, r = self.phone, self.remote
        await r.sync(phone, b'Phone', ch._APP)
        peer = await r.pair(phone, self.mac.full_id)
        await r.service()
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
        if channel_reply is None and not mishare_accepts(user):
            channel_reply = pb((1, 888), (3, 1))
        if channel_reply is not None:
            await r.write(2, channel_reply)
            return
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
        r.peer_application = None  # No tap-share source, as in Mi Clip.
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

    def clip_peer(self, *, server_info=False, corrupt=False, wrong_token=False):
        """Frame the fake phone's events independently of the sender codec."""
        test = self
        received = []
        sent = []

        class PeerLane(Lane):
            prefix = b''

            async def write(self, frame):
                if frame.startswith(b'\x01\x01'):
                    # Delay server-info to the first offer or omit it entirely.
                    if wrong_token:
                        token = value(parse(frame, 4), 0, 3)
                        self.prefix = choice(4, number(0, token ^ 1), number(1, 0xff00))
                    elif server_info:
                        self.prefix = frame
                    return
                test.assertEqual(frame[:2], b'\x82\x58')
                test.assertEqual(frame[4:8], b'\0\0\0\1')
                sealed = frame[8:]
                if corrupt:
                    sealed = sealed[:-1] + bytes([sealed[-1] ^ 1])
                packet = struct.pack('!HH', 0x8104, len(sealed)+4) + sealed
                sent.append(packet)
                await super().write(self.prefix + packet)
                self.prefix = b''

            async def read(self, timeout=5):
                frame = await super().read(timeout)
                test.assertEqual(frame[:4], struct.pack('!HH', 0x8104, len(frame)))
                received.append(frame)
                return frame

        self.enterContext(patch('lyra_receiver.Lane', PeerLane))
        return sent, received

    async def test_clip_encrypted_offer_first(self):
        sent, received = self.clip_peer()
        payload = bytes(range(33))
        self.sample.write_bytes(payload)
        async with asyncio.timeout(8):
            accepted, _ = await asyncio.gather(self.serve(), self.send())
        self.assertTrue(accepted and sent and received)
        self.approve.assert_awaited_once()
        self.assertEqual(self.saved, payload)
        self.assertEqual(self.states()[-1], 'complete')
        self.guest.assert_not_called()

    async def test_clip_coalesced_offer_declined(self):
        sent, received = self.clip_peer(server_info=True)
        self.approve.return_value = False
        async with asyncio.timeout(8):
            accepted, _ = await asyncio.gather(self.serve(), self.send())
        self.assertFalse(accepted)
        self.assertEqual((len(sent), len(received)), (2, 1))
        self.approve.assert_awaited_once()
        self.assertFalse(self.saved)
        self.assertEqual(self.states()[-1], 'failed')
        self.guest.assert_not_called()

    async def check_invalid_offer(self, **options):
        sent, received = self.clip_peer(**options)
        with patch('lyra_express.asyncio.open_connection') as tcp:
            server = asyncio.create_task(self.serve())
            try:
                async with asyncio.timeout(8):
                    await self.send()
                self.assertEqual((len(sent), len(received)), (1, 0))
                tcp.assert_not_awaited()
                self.assert_stopped_before_offer()
            finally:
                server.cancel()
                await asyncio.gather(server, return_exceptions=True)

    async def test_clip_bad_tag_cannot_open_tcp(self):
        await self.check_invalid_offer(corrupt=True)

    async def test_clip_mismatched_server_info_cannot_open_tcp(self):
        await self.check_invalid_offer(wrong_token=True)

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

    def assert_stopped_before_offer(self):
        self.assertEqual(self.states()[-1], 'failed')
        self.assertTrue(set(self.states()) <= {'preparing', 'connecting', 'failed'})
        self.assertFalse(any(c.kwargs.get('xiaomi_guest_fallback') for c in self.engine.update.call_args_list))
        self.guest.assert_not_called()
        self.guest_send.assert_not_awaited()
        self.approve.assert_not_awaited()
        self.assertFalse(self.saved)
        self.assertFalse(self.engine.outgoing)

    async def test_wrong_signature_stops_before_offer(self):
        async with asyncio.timeout(8):
            await asyncio.gather(self.serve(invalid=True), self.send())
        self.assertTrue(self.a.fileno() < 0)
        self.assert_stopped_before_offer()

    async def test_file_channel_status_stops_before_offer(self):
        # The status stops the send and reaches the user as a number only.
        self.sample.write_bytes(b'x' * 33)
        sdk = self.enterContext(patch('lyra_account_sender.AccountSender.write_sdk'))
        async with asyncio.timeout(8):
            await asyncio.gather(self.serve(channel_reply=pb((1, 888), (3, 1))), self.send())
        sdk.assert_not_awaited()
        self.assert_stopped_before_offer()
        failure = self.engine.update.call_args.kwargs
        self.assertEqual(failure['phase'], 'lyra_file_channel')
        self.assertIn('888', failure['detail'])

    async def test_channel_identity_matches_mi_clip(self):
        # MiShare returns 888 for our bundle ID, so keep it out of this request.
        self.assertFalse(mishare_accepts({1: 5, 2: ch._APP}))
        requests = []
        read = self.remote.read
        async def record(kind):
            result = await read(kind)
            if kind == 1 and 3 in result:
                requests.append(result)
            return result
        with patch.object(self.remote, 'read', record):
            async with asyncio.timeout(8):
                await asyncio.gather(self.serve(), self.send())
        request, = requests
        user = fields(request.pop(3))
        self.assertEqual(request, {1: 1, 2: b'com.miui.mishare.connectivity:miLyraShareTransfer',
                                   4: 48, 5: 10000, 6: 128, 7: 1})
        config = fields(user.pop(10))
        link = bytes.fromhex('0101ffff00000012000101000001000000080005000000000000')
        self.assertEqual(user, {1: 5, 2: b'com.xiaomi.hyperConnect', 4: base64.b64encode(link)})
        self.assertEqual((config.keys(), config[1], len(config[4]), len(config[5])), ({1, 4, 5}, 1, 32, 32))
        self.assertEqual(self.states()[-1], 'complete')

    async def test_negative_channel_status(self):
        async with asyncio.timeout(8):
            await asyncio.gather(self.serve(channel_reply=pb((1, 2**64-1005), (3, 1))), self.send())
        self.assert_stopped_before_offer()
        self.assertIn('-1005', self.engine.update.call_args.kwargs['detail'])

    async def test_other_file_channel_status_stops_batch(self):
        second = self.folder/'other.txt'
        second.write_bytes(b'other')
        async with asyncio.timeout(8):
            await asyncio.gather(self.serve(channel_reply=pb((1, 13))), self.send([self.sample, second]))
        self.assert_stopped_before_offer()
        self.assertEqual(self.engine.update.call_args.kwargs['phase'], 'lyra_file_channel')

    async def test_malformed_reply_is_not_a_peer_status(self):
        async with asyncio.timeout(8):
            await asyncio.gather(self.serve(channel_reply=pb((1, b'bad'), (3, 1))), self.send())
        self.assert_stopped_before_offer()
        self.assertNotIn('phase', self.engine.update.call_args.kwargs)

    async def test_timeout_after_account_proof_never_uses_guest(self):
        with patch('lyra_account_sender.AccountSender.media', side_effect=TimeoutError):
            server = asyncio.create_task(self.serve())
            try:
                async with asyncio.timeout(8):
                    await self.send()
                self.assert_stopped_before_offer()
            finally:
                server.cancel()
                await asyncio.gather(server, return_exceptions=True)

    async def test_connection_refused_is_terminal(self):
        with patch('lyra_account_sender.AccountSender.connect', side_effect=ConnectionRefusedError):
            await self.send()
        self.assert_stopped_before_offer()

    async def test_timeout_after_initial_ack_does_not_retry(self):
        async def ack_only(control, timeout=5):
            await control.input(HEADER.pack(CONVERSATION, ACK, 0, 128, 0, 0, 1, 0))
            raise TimeoutError

        with patch.object(Control, 'read', ack_only):
            await self.send()
        self.assert_stopped_before_offer()

    async def test_missing_account_label_does_not_start_guest(self):
        self.engine.xiaomi_name = None
        await self.send()
        self.assert_stopped_before_offer()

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

    async def test_timeout_before_any_reply_uses_same_endpoint(self):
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
        self.assertEqual([c.kwargs.get('phase') for c in self.engine.update.call_args_list
                          if c.kwargs.get('xiaomi_guest_fallback')], ['xiaomi_guest_fallback'])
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
