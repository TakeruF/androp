# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic credentials and files, in-memory datagrams and the real Lyra codecs."""
import asyncio
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import socket
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

if __package__:
    from .test_lyra_account_auth import (MAC_A, MAC_B, PHONE, UID, cn, flip, full, issue, key,
                                         registration, subject)
else:
    from test_lyra_account_auth import (MAC_A, MAC_B, PHONE, UID, cn, flip, full, issue, key,
                                        registration, subject)

import lyra_account_channel as ch
import lyra_account_auth as auth
import lyra_kcp as kcp
import lyra_receive as rx
import lyra_transfer as tx
from lyra_channel import LyraChannel, LyraChannelError, fields, pb

JOB = Path(__file__).resolve().parents[1] / 'build/overnight-1219/job275'
APP = 'com.takeruf.anDrop.beta'
OWN_SERVICE = APP.encode() + b':miLyraShareTransfer'
ANDROID = b'com.miui.mishare.connectivity'
K90_NETWORKS = pb((6, pb((1, 256), (2, 1), (5, b''))),
                  (6, pb((1, 512), (2, 2), (3, 1), (5, pb((1, 1))))))
LEFT, RIGHT = '192.0.2.1', '192.0.2.2'


def transfer_entry(status, application=ANDROID):
    return (14, pb((1, b'miLyraShareTransfer'), (2, application), (4, status)))


class Datagram:
    """One in-memory endpoint. The unmodified LyraKCP processes every datagram."""
    def __init__(self, lan, host):
        self.lan = lan
        self.address = (host, 40000 + len(lan))
        lan[self.address] = self
        self.queue = asyncio.Queue()
        self.reader = self.peer = None
        self.closed = False
        self.sent = []

    def connect(self, address):
        self.peer = address

    def getpeername(self):
        return self.peer

    def getsockname(self):
        return self.address

    def fileno(self):
        return -1 if self.closed else self.address[1]

    def close(self):
        self.closed = True

    def send(self, data):
        assert not self.closed
        self.sent.append(data)
        other = self.lan[self.peer]
        other.queue.put_nowait((data, self.address))
        if other.reader:
            asyncio.get_running_loop().call_soon(other.reader)
        return len(data)

    def recvfrom(self, size):
        return self.queue.get_nowait()


class AccountChannelTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.ca = key()
        self.issuer = issue(subject('test issuer'), self.ca, self.ca, ca=True)
        self.a = registration(MAC_A, key(), self.issuer, self.ca)
        self.b = registration(MAC_B, key(), self.issuer, self.ca)
        for attr in ('frozen', '_androp_xiaomi_beta', '_androp_xiaomi_account_beta'):
            self.enterContext(patch.object(sys, attr, True, create=True))
        self.enterContext(patch.object(sys, 'platform', 'darwin'))
        for module in (auth, ch, tx):
            self.enterContext(patch.object(module, 'bundle_id', return_value=APP))
        self.enterContext(patch.object(socket, 'socket', side_effect=AssertionError('real socket')))
        self.enterContext(patch.object(socket, 'getaddrinfo', side_effect=AssertionError('DNS')))
        self.enterContext(patch.object(LyraChannel, '_agree', side_effect=AssertionError('fallback')))
        self.lan = {}
        loop = asyncio.get_running_loop()

        def reader(fd, callback):
            endpoint, = [s for s in self.lan.values() if s.fileno() == fd]
            endpoint.reader = callback

        async def route(host, port, interface, scope):
            self.assertEqual((interface, scope), ('en-test', 0))
            self.assertIn((host, port), self.lan)
            link = SimpleNamespace(address=LEFT if host == RIGHT else RIGHT, interface=interface)
            return link, (host, port)

        self.enterContext(patch.object(loop, 'add_reader', reader))
        self.enterContext(patch.object(loop, 'remove_reader', lambda fd: reader(fd, None)))
        self.enterContext(patch.object(loop, 'sock_recvfrom', lambda sock, n: sock.queue.get()))
        self.enterContext(patch.object(kcp, '_route', route))
        self.enterContext(patch.object(kcp, '_bound', lambda link, _: Datagram(self.lan, link.address)))
        a, b = Datagram(self.lan, LEFT), Datagram(self.lan, RIGHT)
        a.connect(b.address)
        b.connect(a.address)
        self.left, self.right = kcp.LyraKCP(a), kcp.LyraKCP(b)
        for side in (self.left, self.right):
            self.addCleanup(side.close)
        self.approve_a = AsyncMock(return_value=True)
        self.approve_b = AsyncMock(return_value=True)
        self.client = dict(interface='en-test', record=self.a, authorize=self.approve_a,
                           expected_full=full(MAC_B), destination='androp')
        self.server = dict(interface='en-test', record=self.b, authorize=self.approve_b,
                           expected_full=full(MAC_A))
        self.stages = []
        self.client['on_stage'] = self.stages.append

    async def connect(self, *, failure=False):
        jobs = [asyncio.create_task(ch.LyraAccountChannel.open(self.left, **self.client)),
                asyncio.create_task(ch.LyraAccountChannel.accept(self.right, **self.server))]
        try:
            done, pending = await asyncio.wait(jobs, timeout=3, return_when=asyncio.FIRST_EXCEPTION)
            self.assertTrue(done, 'channel stalled')
        finally:
            for task in jobs:
                if not task.done():
                    task.cancel()
            results = await asyncio.gather(*jobs, return_exceptions=True)
            for result in results:
                if isinstance(result, ch.LyraAccountChannel):
                    self.addCleanup(result.close)
        if failure:
            self.assertTrue(all(isinstance(r, (LyraChannelError, asyncio.CancelledError))
                                for r in results))
            error = next(r for r in results if isinstance(r, LyraChannelError))
            self.assertIsNone(error.__context__)
            self.assertNotIn('lyra_channel', self.stages)
            return error
        for result in results:
            if isinstance(result, BaseException):
                raise result
        return results

    async def test_authenticated_duplex_with_real_kcp_fragmentation(self):
        left, right = await self.connect()
        self.assertEqual(self.stages, ['lyra_sync', 'lyra_negotiate', 'lyra_key_agree',
                                       'lyra_service', 'lyra_negotiate', 'lyra_key_agree',
                                       'lyra_service', 'lyra_proxy', 'lyra_channel'])
        for gate, physical, did in ((self.approve_a, self.left, MAC_B),
                                    (self.approve_b, self.right, MAC_A)):
            gate.assert_awaited_once()
            connection, peer = gate.await_args.args
            self.assertIs(connection, physical)
            self.assertEqual((peer.full_id, peer.device_type), (full(did), 21))
        self.assertEqual(len(self.lan), 4)
        for sender, receiver in ((left, right), (right, left)):
            payload = b'synthetic-file.dat' + bytes(range(256)) * 240
            await sender.send(payload)
            self.assertEqual(await asyncio.wait_for(receiver.receive(), 1), payload)
            self.assertGreater(receiver.received_at, 0)
            await sender.drain()
        for endpoint in self.lan.values():
            captured = b''.join(endpoint.sent)
            for private in (UID.encode(), MAC_A.encode(), MAC_B.encode(), b'synthetic-file.dat',
                            b'BEGIN PRIVATE KEY', b'BEGIN CERTIFICATE', full(MAC_A).encode()):
                self.assertNotIn(private, captured)
        left.close()
        left.close()
        with self.assertRaises(LyraChannelError):
            await left.send(b'closed')

    async def test_host_gate_and_invalid_record_precede_io(self):
        for attr in ('frozen', '_androp_xiaomi_beta', '_androp_xiaomi_account_beta'):
            with patch.object(sys, attr, False), self.assertRaises(LyraChannelError):
                await ch.LyraAccountChannel.open(self.left, **self.client)
        with patch.object(ch, 'bundle_id', return_value='com.takeruf.anDrop'), self.assertRaises(LyraChannelError):
            await ch.LyraAccountChannel.open(self.left, **self.client)
        for invalid in (dict(record=b'invalid'), dict(destination='pcmanager'), dict(authorize=None)):
            with self.assertRaises(LyraChannelError):
                await ch.LyraAccountChannel.open(self.left, **(self.client | invalid))
        self.assertFalse(self.left._sock.sent)
        self.approve_a.assert_not_called()

    async def test_cross_account_uid_rejected_before_approval(self):
        self.server['record'] = registration(MAC_B, key(), self.issuer, self.ca, uid='556677')
        await self.connect(failure=True)
        self.approve_a.assert_not_called()
        self.approve_b.assert_not_called()

    async def test_untrusted_issuer_rejected(self):
        signer = key()
        other = issue(subject('test issuer'), signer, signer, ca=True)
        self.server['record'] = registration(MAC_B, key(), other, signer)
        await self.connect(failure=True)
        self.approve_a.assert_not_called()
        self.approve_b.assert_not_called()

    async def test_same_short_different_full_id_fails(self):
        self.client['expected_full'] = full(MAC_B)[:8] + '0' * 56
        await self.connect(failure=True)
        self.approve_a.assert_not_called()
        self.assertNotIn('lyra_service', self.stages)

    async def test_local_identity_is_never_a_peer(self):
        self.server['record'] = self.a
        self.client['expected_full'] = full(MAC_A)
        await self.connect(failure=True)
        self.approve_a.assert_not_called()
        self.approve_b.assert_not_called()

    async def test_android_destination_cannot_be_a_registered_mac(self):
        self.client.pop('destination')
        await self.connect(failure=True)
        self.approve_a.assert_not_called()
        self.assertEqual(len(self.lan), 2)

    async def test_k90_checks_each_network_and_keeps_other_fields_singular(self):
        account = auth.load_account(self.a)
        phone = pb((2, full(PHONE)[:8].encode()), (3, 1),
                   (4, account.account_id[:4].encode()), (5, 1))
        for server in (True, False):
            op = 1 if server else 2
            base = pb((1, 321), (2, phone), (3, 128))
            valid = base + pb((5, 128 if server else 0))
            invalid = (valid + pb((6, pb((1, 256))), (6, pb((3, 2)))),
                       valid + pb((6, pb((5, pb((1, 2)))))) + K90_NETWORKS,
                       valid + K90_NETWORKS + pb((3, 128)),
                       base + pb((5, 0 if server else 1)) + K90_NETWORKS)
            for index, body in enumerate(invalid):
                with self.subTest(server=server, case=index), patch.object(ch, 'time') as clock:
                    clock.time_ns.return_value = 321_000_000
                    session = ch._Session(self.left, server, None)
                    packet = {1: 1, 2: op, op + 2: body}
                    session.wire._read = AsyncMock(return_value=(1, packet))
                    session.wire._physical = AsyncMock()
                    with self.assertRaises(ValueError):
                        await session.sync(account, b'anDrop', ch._APP if server else ANDROID)
                    self.assertEqual(session.wire._physical.await_count, 0 if server else 1)

    async def test_explicit_authorization_required_even_without_pin(self):
        self.client.pop('expected_full')
        self.approve_a.return_value = 1
        await self.connect(failure=True)
        self.approve_a.assert_awaited_once()
        self.assertNotIn('lyra_service', self.stages)
        self.assertEqual(len(self.lan), 2)

    async def test_receiver_denial_and_exception_are_private(self):
        self.approve_b.side_effect = RuntimeError('private-marker')
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            error = await self.connect(failure=True)
        self.assertNotIn('private-marker', str(error))
        self.assertFalse(out.getvalue())
        self.assertEqual(len(self.lan), 2)

    async def test_missing_service_right_stops_before_second_pair(self):
        original = ch._network_device

        def unavailable(account, name):
            raw = original(account, name)
            if account.full_id == full(MAC_B):
                return raw.replace(ch._APP, b'x' * len(ch._APP))
            return raw

        with patch.object(ch, '_network_device', unavailable):
            await self.connect(failure=True)
        self.assertEqual(self.stages.count('lyra_key_agree'), 1)
        self.assertEqual(len(self.lan), 2)

    async def test_credential_must_match_authenticated_peer(self):
        other = auth.load_account(self.a)
        original = ch._network_device

        def substitute(account, name):
            if account.full_id != full(MAC_B):
                return original(account, name)
            msg = fields(original(account, name))
            msg[15] = fields(original(other, name))[15]
            return pb(*msg.items())

        with patch.object(ch, '_network_device', substitute):
            await self.connect(failure=True)
        self.assertEqual(len(self.lan), 2)

    async def test_authenticated_rejection_is_terminal(self):
        original = ch._Session.write

        async def decline(session, kind, body):
            if session.server and kind == 2 and session.local == 129:
                body = pb((1, 888), (3, 1))
            await original(session, kind, body)

        with patch.object(ch._Session, 'write', decline):
            error = await self.connect(failure=True)
        self.assertTrue(error.service_negative)
        self.assertEqual(error.stage, 'lyra_service')
        self.assertEqual(len(self.lan), 2)

    async def test_inbound_foreign_service_never_accepted(self):
        original = ch._Session.write

        async def retarget(session, kind, body):
            if not session.server and kind == 1 and session.local == 2:
                request = fields(body)
                request[2] = ch._ANDROID + b':' + ch._TRANSFER
                body = pb(*request.items())
            await original(session, kind, body)

        with patch.object(ch._Session, 'write', retarget):
            await self.connect(failure=True)
        self.assertEqual(len(self.lan), 2)

    async def test_incorrect_application_or_platform_rejected(self):
        original = ch._user_info

        def wrong_user(request):
            raw = fields(original(request))
            if request:
                raw[1] = 2
            return pb(*raw.items())

        with patch.object(ch, '_user_info', wrong_user):
            await self.connect(failure=True)
        self.assertEqual(len(self.lan), 2)

    async def test_encryption_flag_and_service_ack_are_mandatory(self):
        original = LyraChannel._write

        async def remove_flag(wire, kind, body):
            if kind == 2:
                msg = fields(fields(fields(body)[2])[1])
                if msg.get(4) == 1 and msg[1] == 129:
                    del msg[4]
                    body = pb((2, pb((1, pb(*msg.items())))))
            return await original(wire, kind, body)

        with patch.object(LyraChannel, '_write', remove_flag):
            await self.connect(failure=True)
        self.assertEqual(len(self.lan), 2)

    async def test_sdk_request_cannot_change_connection(self):
        original = ch._Session.write_sdk

        async def retarget(session, op, body):
            if op == 2:
                msg = fields(body)
                msg[3] ^= 1
                body = pb(*msg.items())
            await original(session, op, body)

        with patch.object(ch._Session, 'write_sdk', retarget):
            await self.connect(failure=True)
        self.assertEqual(len(self.lan), 2)

    async def test_rejected_route_does_not_open_media(self):
        async def wrong_route(host, port, interface, scope):
            return SimpleNamespace(address='192.0.2.99', interface=interface), (host, port)

        with patch.object(kcp, '_route', wrong_route):
            await self.connect(failure=True)
        self.assertEqual(len(self.lan), 2)

    async def test_encrypted_message_replay_closes_media(self):
        left, right = await self.connect()
        with patch.object(left._media, 'send', wraps=left._media.send) as writes:
            await left.send(b'private')
            sealed, = writes.await_args.args
        self.assertEqual(await right.receive(), b'private')
        await left._media.send(sealed)
        with self.assertRaises(LyraChannelError):
            await right.receive()
        self.assertTrue(right._media._sock.closed)

    async def test_tampered_tag_never_delivered(self):
        left, right = await self.connect()
        original = left._media.send
        with patch.object(left._media, 'send', lambda data: original(flip(data))):
            await left.send(b'private')
        with self.assertRaises(LyraChannelError):
            await right.receive()
        self.assertTrue(right._media._sock.closed)

    async def test_no_plaintext_media_after_association(self):
        left, right = await self.connect()
        await left._media.send(tx.frame(1, tx.node(5, 0, b'plaintext')))
        with self.assertRaises(LyraChannelError):
            await right.receive()

    async def test_cancel_pending_authorization(self):
        self.approve_a.side_effect = asyncio.CancelledError
        self.approve_b.side_effect = asyncio.CancelledError
        results = await asyncio.gather(ch.LyraAccountChannel.open(self.left, **self.client),
                                       ch.LyraAccountChannel.accept(self.right, **self.server),
                                       return_exceptions=True)
        self.assertTrue(all(isinstance(r, asyncio.CancelledError) for r in results))
        self.assertEqual(len(self.lan), 2)

    async def _files(self, accept, *, mobile=None):
        left, right = await (self.connect() if mobile is None else self._from_mobile(mobile))
        JOB.mkdir(parents=True, exist_ok=True)
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=JOB)))
        received = folder / 'received'
        received.mkdir()
        source = folder / 'synthetic.txt'
        source.write_bytes(b'only after consent\n' * 18000)
        batch = tx.sources([source])
        if mobile is None:
            offer = tx._file_offer('anDrop', batch, account=True)
        else:
            offer = (1, b'test-job', tx.business(1, 1, (1, 1), (2, b'Test mobile'),
                                                 (3, b'test-job'), (5, batch[0].metadata()),
                                                 (10, b'com.miui.mishare.connectivity')))
        peer = SimpleNamespace(host=RIGHT, interface='en-test', scope=0)
        engine = Mock(destination=received)
        engine.approve_receive = AsyncMock(return_value=accept)
        reader = asyncio.StreamReader()
        writer = Mock(drain=AsyncMock())
        writer.write.side_effect = reader.feed_data
        lane = AsyncMock(return_value=writer)
        saved, guard = [], Mock()

        async def receive():
            async with tx.control(right, guard=guard) as exchange:
                key = bytes(range(16))
                await exchange.send(tx.frame(1, tx.integer(0, 0), tx.integer(1, 1),
                                             tx.integer(2, 0), tx.integer(3, 24001),
                                             tx.node(5, 4, key), tx.node(1, 5, b'\1'),
                                             tx.node(1, 6, b'\0')))
                await rx.receive_files(engine, {}, exchange, reader, AESGCM(key),
                                       Mock(), saved, AsyncMock())
                await right.drain()

        with patch.object(tx, 'open_stream', lane), patch.object(rx, 'mark_download'):
            async with asyncio.timeout(3):
                results = await asyncio.gather(
                    tx.send_files(engine, {}, peer, left, batch, Mock(), offer=offer, guard=guard),
                    receive(), return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException) and not isinstance(result, tx.Declined):
                raise result
        lane.assert_awaited_once_with(RIGHT, 24001, 'en-test', 0)
        engine.approve_receive.assert_awaited_once()
        self.assertTrue(guard.called)
        if accept:
            self.assertEqual(results, [None, None])
            self.assertEqual(len(saved), 1)
            self.assertEqual((received / source.name).read_bytes(), source.read_bytes())
        else:
            self.assertTrue(all(isinstance(result, tx.Declined) for result in results))
            self.assertFalse(saved)
            self.assertFalse(list(received.iterdir()))
            writer.write.assert_not_called()

    async def test_existing_send_and_receive_with_explicit_file_consent(self):
        await self._files(True)

    async def test_existing_file_decline_prevents_data_and_save(self):
        await self._files(False)

    def _mobile(self, kind, *, cert_kind=None, uid=UID):
        # Only this synthetic peer can have a non-Mac registration. Negative
        # tests vary the leaf while retaining the same advertised hints.
        class Mobile(auth._Account):
            device_type = kind

        private = key()
        leaf = issue(subject(cn(PHONE, uid, kind if cert_kind is None else cert_kind)), private, self.ca)
        return Mobile(full(PHONE), full(UID), UID, self.issuer, leaf, private)

    async def _from_mobile(self, kind=1, *, reject=None, cert_kind=None, uid=UID,
                           advertise=ANDROID, platform=1, sender=ANDROID,
                           feature=b'miLyraShare', status=1, duplicate=False, transfers=(),
                           sync_service=OWN_SERVICE, request_service=OWN_SERVICE, renew=False):
        async def initiate():
            phone = self._mobile(kind, cert_kind=cert_kind, uid=uid)
            remote = ch._Session(self.left, False, None)
            self.addCleanup(remote.release)
            await remote.sync(phone, b'Test mobile', ch._APP)
            peer = await remote.pair(phone, ch._NETWORK, full(MAC_B))
            await remote.service(ch._NETWORK, ch._APP)
            service = pb((1, feature), (2, advertise), (4, status))
            group = pb((1, 1), (3, pb((1, 3), (4, phone.device_credential()))))
            device = pb((2, kind), (3, phone.full_id.encode()), (4, phone.account_id.encode()),
                        (14, service), (14, service if duplicate else None), *transfers,
                        (15, group), (21, 128), (23, phone.short_id.encode()))
            await remote.write_data(4, b'\0' + pb((1, 1), (5, pb((1, 1), (2, device)))))
            response = fields(fields(fields((await remote.read_data(4))[1:])[6])[3], repeated=(14,))
            self.assertEqual(response[2], 21)
            self.assertEqual(response[14], [pb((1, b'miLyraShareTransfer'), (2, APP.encode()), (4, 1))])
            remote.release()
            if renew:
                phone = self._mobile(kind)  # Same UID and full ID, different leaf.
                peer = auth.Peer(peer.full_id, peer.device_type, peer._leaf, phone._leaf, self.issuer)
            await remote.pair(phone, sync_service, peer.full_id, peer)
            user = pb((1, platform), (2, sender), (4, ch._LINK), (6, 1))
            await remote.write(1, pb((1, 1), (2, request_service), (3, user), (4, 48),
                                     (5, 10000), (6, 128), (7, 1)))
            reply = await remote.read(2)
            self.assertEqual(fields(reply[2]), {1: 5, 2: APP.encode(), 6: 1})
            await remote.write(3, b'')
            media, cipher = await ch._media(remote, 'en-test')
            left = ch.LyraAccountChannel(media, False, None)
            left._control, left._media, left._cipher = remote, media, cipher
            left._mark('lyra_channel')
            left._monitor = asyncio.create_task(left._watch_physical())
            self.addCleanup(left.close)
            return left

        binding = SimpleNamespace(active=True, generation=1, record=lambda: self.b)
        account = tx.AccountRegistration.capture(SimpleNamespace(xiaomi_binding=binding))
        verify = AsyncMock()
        receiver = asyncio.create_task(account.channel(self.right, 'en-test', self.stages.append,
                                                       account.check, verify=verify))
        sender_task = asyncio.create_task(initiate())
        try:
            done, _ = await asyncio.wait((receiver, sender_task), timeout=3,
                                         return_when=asyncio.FIRST_EXCEPTION)
            if sender_task in done:
                sender_task.result()
            self.assertIn(receiver, done)
            if reject:
                with self.assertRaises(LyraChannelError) as error:
                    await receiver
                self.assertEqual(error.exception.stage, reject)
                self.assertNotIn('lyra_proxy', self.stages)
                self.assertEqual(len(self.lan), 2)
                return
            right = await receiver
            self.addCleanup(right.close)
            verify.assert_awaited_once()
            self.assertEqual(right.peer_application, b'com.miui.mishare.connectivity')
            return sender_task.result(), right
        finally:
            for task in (receiver, sender_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(receiver, sender_task, return_exceptions=True)

    async def test_mobile_offer_accepted_after_consent(self):
        physical = LyraChannel._physical

        async def with_networks(wire, kind, content, net=None):
            if kind == 1:
                content += K90_NETWORKS
            await physical(wire, kind, content, net)

        with patch.object(LyraChannel, '_physical', with_networks):
            await self._files(True, mobile=1)

    async def test_mobile_type_two_decline_never_writes(self):
        await self._files(False, mobile=2)

    async def test_mobile_type_must_match_certificate(self):
        await self._from_mobile(cert_kind=21, reject='lyra_key_agree')

    async def test_mobile_hints_cannot_replace_same_account_certificate(self):
        await self._from_mobile(uid='111222', reject='lyra_key_agree')

    async def test_mobile_certificate_continuity(self):
        await self._from_mobile(renew=True, reject='lyra_key_agree')
        self.assertEqual(self.stages.count('lyra_key_agree'), 2)

    async def test_mobile_must_advertise_its_own_service(self):
        await self._from_mobile(advertise=ch._APP, reject='lyra_service')
        self.assertEqual(self.stages.count('lyra_key_agree'), 1)

    async def test_mobile_transfer_endpoint_is_not_the_sharing_feature(self):
        await self._from_mobile(feature=b'miLyraShareTransfer', reject='lyra_service')

    async def test_mobile_active_transfer_and_feature_still_require_service_admission(self):
        await self._from_mobile(transfers=(transfer_entry(1),))
        self.assertEqual(self.stages.count('lyra_service'), 2)

    async def test_mobile_disabled_transfer_cannot_be_overridden_by_another_package(self):
        await self._from_mobile(transfers=(transfer_entry(0), transfer_entry(1, APP.encode())),
                                reject='lyra_service')
        self.assertEqual(self.stages.count('lyra_key_agree'), 1)

    async def test_mobile_unknown_transfer_status_is_not_active(self):
        await self._from_mobile(kind=2, transfers=(transfer_entry(2),), reject='lyra_service')
        self.assertEqual(self.stages.count('lyra_key_agree'), 1)

    async def test_mobile_conflicting_transfer_stops_before_second_pair(self):
        await self._from_mobile(transfers=(transfer_entry(1), transfer_entry(0)), reject='lyra_service')
        self.assertEqual(self.stages.count('lyra_key_agree'), 1)

    async def test_mobile_duplicate_active_transfer_is_ambiguous(self):
        await self._from_mobile(transfers=(transfer_entry(1),) * 2, reject='lyra_service')
        self.assertEqual(self.stages.count('lyra_key_agree'), 1)

    async def test_mobile_sharing_feature_must_be_active(self):
        await self._from_mobile(status=0, reject='lyra_service')

    async def test_mobile_sharing_feature_must_be_unique(self):
        await self._from_mobile(duplicate=True, reject='lyra_service')

    async def test_mobile_cannot_negotiate_another_destination(self):
        await self._from_mobile(sync_service=b'pcmanager:miLyraShareTransfer', reject='lyra_negotiate')

    async def test_mobile_cannot_request_the_public_feature_as_a_destination(self):
        await self._from_mobile(request_service=APP.encode() + b':miLyraShare', reject='lyra_service')

    async def test_mobile_cannot_retarget_request(self):
        await self._from_mobile(request_service=ch._ANDROID + b':' + ch._TRANSFER, reject='lyra_service')

    async def test_mobile_cannot_claim_mac_user_info(self):
        await self._from_mobile(platform=5, sender=ch._APP, reject='lyra_service')

    async def test_mobile_platform_and_package_are_both_required(self):
        await self._from_mobile(platform=5, reject='lyra_service')

    async def test_mobile_package_must_match_exactly(self):
        await self._from_mobile(sender=ch._ANDROID + b'.other', reject='lyra_service')

    async def test_physical_disconnect_ends_media(self):
        left, _ = await self.connect()
        self.left.close()
        await asyncio.wait_for(asyncio.gather(left._monitor, return_exceptions=True), 1)
        self.assertTrue(left._media._sock.closed)
        with self.assertRaises(LyraChannelError):
            await left.send(b'never offered')

    async def test_no_early_service_after_accountless_logical_sync(self):
        original = ch._Session.write

        async def without_uid(session, kind, body):
            if kind == 5 and not session.server:
                sync = fields(body)
                sync[5] = b''
                body = pb(*sync.items())
            await original(session, kind, body)

        with patch.object(ch._Session, 'write', without_uid):
            await self.connect(failure=True)
        self.approve_a.assert_not_called()
        self.approve_b.assert_not_called()

    async def test_authenticated_full_identity_rechecked_on_second_logical(self):
        # Same UID and device ID, fresh leaf and key. The first connection's
        # proof cannot be used to authorize this newly registered certificate.
        replacement = auth.load_account(registration(MAC_B, key(), self.issuer, self.ca))
        original = ch._Session.pair

        async def substitute(session, account, service, expected_full, previous=None):
            if previous is not None and session.server:
                account = replacement
                # A newly registered endpoint does not know the previous key.
                # Only the initiating side can detect this change here.
                previous = auth.Peer(previous.full_id, previous.device_type,
                                     previous._leaf, account._leaf, account._issuer)
            return await original(session, account, service, expected_full, previous)

        with patch.object(ch._Session, 'pair', substitute):
            await self.connect(failure=True)
        self.assertEqual(self.stages.count('lyra_key_agree'), 2)
        self.assertEqual(self.stages.count('lyra_service'), 1)
        self.assertEqual(len(self.lan), 2)

    async def _android_response(self, status, *, kind=1, wrong_feature=False, transfers=(),
                                reject_advertisement=False):
        phone = self._mobile(kind)
        self.client.pop('destination')
        self.client['expected_full'] = phone.full_id
        sender = asyncio.create_task(ch.LyraAccountChannel.open(self.left, **self.client))
        remote = ch._Session(self.right, True, None)
        self.addCleanup(remote.release)
        try:
            _, message = await remote.wire._read(1)
            sync = fields(message[3])
            mac = fields(sync[2])
            self.assertEqual((mac[2], mac[5], mac[6]), (full(MAC_A)[:8].encode(), 21, b'anDrop'))
            remote.short, remote.kind = mac[2].decode(), mac[5]
            fixture = pb((2, phone.short_id.encode()), (3, 1),
                         (4, phone.account_id[:4].encode()), (5, kind), (9, 128))
            await remote.wire._physical(2, pb((1, sync[1]), (2, fixture), (3, 128)) + K90_NETWORKS, 1)
            peer = await remote.pair(phone, b'00150323', full(MAC_A))
            await remote.service(b'00150323', ch._APP)
            data = await remote.read_data(4)
            announced = fields(fields(fields(data[1:])[5])[2], repeated=(14,))
            service, = announced[14]
            self.assertEqual(fields(service), {1: b'miLyraShareTransfer', 2: APP.encode(), 4: 1})
            self.assertEqual(announced[2], 21)
            name = b'miLyraShareTransfer' if wrong_feature else b'miLyraShare'
            feature = pb((1, name), (2, ANDROID), (4, 1))
            group = pb((1, 1), (3, pb((1, 3), (4, phone.device_credential()))))
            device = pb((2, kind), (3, phone.full_id.encode()), (4, phone.account_id.encode()),
                        (14, feature), *transfers, (15, group), (21, 128))
            await remote.write_data(4, b'\0' + pb((1, 2), (6, pb((2, 1), (3, device)))))
            remote.release()
            if wrong_feature or reject_advertisement:
                with self.assertRaises(LyraChannelError) as error:
                    await sender
                self.assertEqual(error.exception.stage, 'lyra_service')
                self.assertFalse(error.exception.service_negative)
                self.assertEqual(self.stages.count('lyra_key_agree'), 1)
                self.assertEqual(len(self.lan), 2)
                return
            destination = b'com.miui.mishare.connectivity:miLyraShareTransfer'
            await remote.pair(phone, destination, peer.full_id, peer)
            request = await remote.read(1)
            user = fields(request[3])
            self.assertEqual((request[2], request[4]), (destination, 48))
            self.assertEqual((user[1], user[2], user[6]), (5, APP.encode(), 1))
            self.assertEqual(user[4], b'AQH//wAAABsAAQEAAAEAAAARAAUAAAAAAAAAAQABAAAAAQA=\x00')
            self.assertFalse(sender.done())
            self.assertEqual(len(self.lan), 2)
            self.approve_a.assert_awaited_once()
            if status:
                await remote.write(2, pb((1, status), (3, 1)))
                with self.assertRaises(LyraChannelError) as error:
                    await sender
                self.assertTrue(error.exception.service_negative)
                self.assertEqual(len(self.lan), 2)
                self.assertNotIn('lyra_proxy', self.stages)
                return
            # Status zero may be omitted in HyperClix ServiceResponse. A real
            # protected response identifying the requested app is still required.
            info = pb((1, 1), (2, ANDROID), (6, 1))
            await remote.write(2, pb((2, info), (3, 1)))
            self.assertEqual(await remote.read(3), {})
            media, _ = await ch._media(remote, 'en-test')
            self.addCleanup(media.close)
            channel = await sender
            self.addCleanup(channel.close)
            self.assertEqual(self.stages[-1], 'lyra_channel')
            self.assertEqual(media.input_count, 1)  # Association only, no offer.
        finally:
            if not sender.done():
                sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)

    async def test_android_app_admission_precedes_media(self):
        async with asyncio.timeout(3):
            await self._android_response(0)

    async def test_android_unrelated_package_cannot_disable_transfer(self):
        async with asyncio.timeout(3):
            await self._android_response(0, transfers=(transfer_entry(0, APP.encode()),))

    async def test_android_active_transfer_cannot_override_service_rejection(self):
        async with asyncio.timeout(3):
            await self._android_response(888, transfers=(transfer_entry(1),))

    async def test_android_disabled_transfer_stops_before_second_pair(self):
        async with asyncio.timeout(3):
            await self._android_response(0, transfers=(transfer_entry(0),), reject_advertisement=True)

    async def test_android_transfer_without_status_is_not_an_omitted_entry(self):
        async with asyncio.timeout(3):
            await self._android_response(0, transfers=(transfer_entry(None),), reject_advertisement=True)

    async def test_android_duplicate_active_transfer_is_ambiguous(self):
        async with asyncio.timeout(3):
            await self._android_response(0, transfers=(transfer_entry(1),) * 2, reject_advertisement=True)

    async def test_android_later_active_transfer_cannot_cancel_denial(self):
        async with asyncio.timeout(3):
            await self._android_response(0, kind=2, transfers=(transfer_entry(0), transfer_entry(1)),
                                         reject_advertisement=True)

    async def test_android_type_two_uses_the_same_feature_and_transfer_destination(self):
        async with asyncio.timeout(3):
            await self._android_response(0, kind=2)

    async def test_android_destination_alone_does_not_advertise_sharing(self):
        async with asyncio.timeout(3):
            await self._android_response(0, wrong_feature=True)

    async def test_android_rejection_before_any_offer(self):
        async with asyncio.timeout(3):
            await self._android_response(888)

    async def test_empty_success_does_not_authorize_an_application(self):
        original = ch._Session.write

        async def incomplete(session, kind, body):
            if session.server and kind == 2 and session.local == 129:
                body = pb((1, 0), (3, 1))
            await original(session, kind, body)

        with patch.object(ch._Session, 'write', incomplete):
            await self.connect(failure=True)
        self.assertEqual(len(self.lan), 2)

    async def test_wrong_full_id_in_networking_is_not_a_route_update(self):
        original = ch._network_device

        def change(account, name):
            device = original(account, name)
            if account.full_id == full(MAC_B):
                device = device.replace(full(MAC_B).encode(), full(MAC_A).encode())
            return device

        with patch.object(ch, '_network_device', change):
            await self.connect(failure=True)
        self.assertEqual(self.stages.count('lyra_key_agree'), 1)
        self.assertEqual(len(self.lan), 2)

    async def test_inbound_unowned_logical_destination_precedes_new_auth(self):
        original = ch._Session.write

        async def change(session, kind, body):
            if not session.server and kind == 5 and session.local == 2:
                sync = fields(body)
                sync[4] = b'pcmanager:miLyraShareTransfer'
                body = pb(*sync.items())
            await original(session, kind, body)

        with patch.object(ch._Session, 'write', change):
            await self.connect(failure=True)
        self.assertEqual(self.stages.count('lyra_key_agree'), 1)
        self.assertEqual(len(self.lan), 2)

    async def test_association_cannot_move_to_a_different_host(self):
        sender = Datagram(self.lan, LEFT)
        server = Datagram(self.lan, RIGHT)
        sender.connect(server.address)
        link = kcp.LyraKCP(sender)
        self.addCleanup(link.close)
        self.addCleanup(server.close)
        await link.send(ch._association(99))
        packet, _ = server.queue.get_nowait()
        for _ in range(16):
            server.queue.put_nowait((packet, ('192.0.2.9', 12345)))
        with self.assertRaises(ValueError):
            await ch._accept_media(server, sender.address, 99)
        self.assertIsNone(server.peer)

    async def test_expired_auth_stops_media_before_write(self):
        left, _ = await self.connect()
        media = left._media._sock
        count = len(media.sent)
        with patch.object(auth, '_current', return_value=False), self.assertRaises(LyraChannelError):
            await left.send(b'never offered')
        self.assertEqual(len(media.sent), count)
        self.assertTrue(media.closed)
