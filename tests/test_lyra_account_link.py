# SPDX-License-Identifier: GPL-3.0-only
"""A synthetic Android peer on real sockets, in the order MiShare 5.5.2 uses.

The phone lists the Mac from its device record, then opens a share itself. No
live account, phone or cloud request is involved.
"""
import asyncio
import base64
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
import re
import secrets
import socket
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import unittest

import lyra_account_link as link_module
import lyra_account_session as ch
import lyra_listen
import xiaomi_link
from lyra_account_codec import fields, pb
from lyra_control import Control
from lyra_discovery import Candidate, Withdrawal
from lyra_lane import Lane
from lyra_receiver import Inbox, MACBOOK_TYPE
from lyra_sender import batch_sources
from test_lyra_account_receive import PhoneTransfer, bound_engine, local, phone_account
from test_lyra_account_send import mishare_accepts

DIALED = b'com.xiaomi.hyperConnect:miLyraShareTransfer'
SERVED = b'com.miui.mishare.connectivity:miLyraShareTransfer'


def quiet(*args, **kwargs):
    pass


class Wire(ch._Wire):
    def __init__(self, control):
        super().__init__(control, quiet)
        self.frames = asyncio.Queue()

    async def _read(self, kind):
        packet = await self.frames.get()
        assert packet[0] >> 3 == kind, (packet[0] >> 3, kind)
        body = packet[4:]
        return kind, fields(fields(fields(body)[2])[2]) if kind == 1 else body


class PhoneEnd:
    """One physical connection as seen from the phone."""

    def __init__(self, account, mac, sock, *, opened_by_phone=False):
        self.account, self.mac = account, mac
        self.control = Control(sock)
        self.main = self.session(server=not opened_by_phone)
        self.channels = {}
        self.records = asyncio.Queue()
        self.peer = None
        self.closed = asyncio.Event()
        self.uptimes = 0
        self.reader = asyncio.create_task(self.read())

    def session(self, server):
        session = ch._Session(self.control, server, quiet)
        session.wire = Wire(self.control)
        return session

    async def read(self):
        while True:
            packet = await self.control.read(None)
            kind = packet[0] >> 3
            target = self.main
            if kind == 1:
                op = fields(fields(fields(packet[4:])[2])[2])[2]
                if op == 6:
                    self.closed.set()
                if op not in (1, 2):
                    continue
            elif kind == 2:
                message = fields(fields(fields(packet[4:])[2])[1])
                target = self.channels.get(message[3], self.main)
                if message.get(2, 0) == 0 and self.main.full is not None:
                    target = self.incoming = self.session(server=True)
                    target.session = self.main.session
                    target.local = 129 + len(self.channels)
                    self.channels[message[3]] = target
                    self.offered.set_result(target)
            else:
                target = next(c for c in (self.main, *self.channels.values()) if c.local == packet[4])
            target.wire.frames.put_nowait(packet)

    def expect_share(self):
        self.offered = asyncio.get_running_loop().create_future()
        return self.offered

    def device(self):
        feature = pb((1, b'miLyraShare'), (2, ch._ANDROID), (4, 1))
        group = pb((1, 1), (3, pb((1, 3), (4, self.account.device_credential()))))
        return pb((1, 'Redmi 测试'.encode()), (2, 1), (3, self.account.full_id.encode()),
                  (4, self.account.account_id.encode()), (14, feature), (15, group), (21, 384),
                  (23, self.account.short_id.encode()))

    def learn(self, record):
        """What MiShare keeps from a device record, and then shows in its list."""
        ch._check_device(record, self.account, self.peer)
        device = fields(record, repeated=(14,))
        # The device type alone selects the package that the phone then dials.
        # Macs (13 to 17) appear from HyperOS 2 on, other computers always.
        package = b'com.xiaomi.hyperConnect' if 11 <= device[2] <= 17 else b'pcmanager'
        services = {(row[2], row[1]): row for row in map(fields, device[14])}
        listed = device[2] in (1, 2, 4, 21, *range(11, 18)) and all(
            services.get((package, name), {}).get(4) == 1 for name in (b'miLyraShare', b'miLyraShareTransfer'))
        self.dials, self.services = package + b':miLyraShareTransfer', services
        self.records.put_nowait(device[1] if listed else None)

    async def serve(self):
        """Accept the Mac's connection and register it."""
        main = self.main
        await main.sync(self.account, b'Phone', ch._APP)
        self.peer = await main.pair(self.account, self.mac.full_id)
        await main.service()
        message = fields((await main.read_data(4))[1:])
        await main.write_data(4, b'\0' + pb((1, 2), (6, pb((2, 1), (3, self.device())))))
        self.learn(fields(message[5])[2])

    async def register(self):
        """Open the connection from the phone, to the address the Mac advertises."""
        main = self.main
        await main.sync(self.account, b'Phone', ch._APP)
        channel = await self.open(ch._NETWORK, trust=16, full_proof=True)
        await channel.write(1, pb((1, 1), (2, ch._NETWORK), (4, 16), (5, 10000), (7, 1)))
        assert (await channel.read(2))[3] == 1
        await channel.write(3, b'')
        # Both sides ask; the phone answers whatever arrives first.
        message = fields((await channel.read_data(4))[1:])
        await channel.write_data(4, b'\0' + pb((1, 2), (6, pb((2, 1), (3, self.device())))))
        self.learn(fields(message[5])[2])
        return channel

    async def open(self, name, **options):
        """Open a logical connection to the Mac, up to its proven state."""
        async with asyncio.timeout(5):
            return await self._open(name, **options)

    async def _open(self, name, *, trust=48, full_proof=False, cached=False, embed=False, proof=None):
        channel = self.session(server=False)
        channel.local = 2 + len(self.channels)
        channel.full = secrets.randbelow(2**32 - 1) + 1
        self.channels[channel.full] = channel
        sync = [(1, 15000), (2, trust)]
        hint = ch._feature(self.account, secrets.token_bytes(8))
        if not full_proof:
            group = pb((1, 1), (3, pb((1, 2), (3, proof or self.account.share_proof()))))
            sync += [(3, 1), (4, name), (5, hint), (6, self.main.session.encrypt(group))]
            await self.open_message(channel, 5, pb(*sync))
            reply = await channel.read(5)
            channel.session = self.main.session
            group = fields(channel.session.decrypt(reply[6]))
            assert reply[3] == 1 and reply[4] == name and group[1] == 1
            self.peer.verify_share_proof(fields(group[3])[3])
            return channel
        short, kind = self.mac.short_id, 14
        channel.session = self.account.client(kind, short, expected_full=self.mac.full_id,
                                              peer=self.peer if cached else None, cached=cached)
        first = pb((1, 1), (2, channel.session.client_notify()))
        sync += [(4, name), (5, hint)]
        if embed:
            sync += [(8, pb((1, 6), (7, first)))]
        await self.open_message(channel, 5, pb(*sync))
        reply = await channel.read(5)
        assert reply[4] == name and 6 not in reply
        if not embed:
            await channel.write(6, first)
        while not channel.session.complete:
            answer = channel.session.handle((await channel.read(6))[2])
            if answer is not None:
                await channel.write(6, pb((1, 1), (2, answer)))
        self.peer = channel.session.peer
        return channel

    async def open_message(self, channel, kind, body):
        channel.remote = 0
        await channel.write(kind, body)
        channel.remote = None

    async def request(self, channel, *, name=DIALED, quick=None):
        """The user tapped our Mac in the share sheet."""
        user = pb((1, 1), (2, ch._ANDROID), (4, base64.b64encode(b'\x08\x01\x12\x05Redmi')), (6, 1),
                  (10, quick))
        await channel.write(1, pb((1, 1), (2, name), (3, user), (4, 48), (5, 15000), (6, 128), (7, 1)))
        async with asyncio.timeout(3):
            reply = await channel.read(2)
        return reply.get(1, 0)

    async def close(self):
        self.reader.cancel()
        await asyncio.gather(self.reader, return_exceptions=True)


class SignedTransfer(PhoneTransfer):
    """Android writes its connection number as a signed value in the port request."""
    signed = numbered = False

    async def start(self):
        session = self.session
        write = session.write_sdk

        async def port(op, payload):
            info = fields(payload)
            full = info[3] - 2**32 if self.signed and info[3] >> 31 else info[3]
            payload = pb((1, info[1]), (2, 1), (3, full & 2**64 - 1), (4, info[4]))
            if not self.numbered:
                return await write(op, payload)
            header = ch._SDK.pack(16, 0, op, 16, ch._SDK.size + len(payload))
            await session.write_data(5, header[:6] + b'\0\0\7' + header[9:] + payload)
        session.write_sdk = port
        return await super().start()


class QuickTransfer(PhoneTransfer):
    """The port request travelled inside the service request; the answer comes unasked."""
    def __init__(self, session, key, request):
        super().__init__(session)
        self.key, self.request = key, request

    async def start(self):
        session = self.session

        async def skip(op, payload):
            pass
        session.write_sdk = skip
        read = session.read_sdk

        async def answer(op):
            info = await read(op)
            assert info[1] == self.request
            return {**info, 1: 41}
        session.read_sdk = answer
        return await super().start()


class LinkTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine, self.mac, self.ca = await bound_engine()
        e = self.engine
        self.states = []
        e.update = self.update
        e.read_state = lambda: None
        self.answer = True
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        e.destination = str(self.folder)
        self.events = []
        e.phone_links.emit = lambda event, **k: self.events.append(k)
        self.enterContext(patch('engine.emit', side_effect=self.emitted))
        self.peers = []
        self.enterContext(patch('lyra_account_link.lan_socket', side_effect=local))
        for module in ('lyra_receiver', 'lyra_account_sender'):
            self.enterContext(patch(module + '.lan_socket',
                                    side_effect=lambda a, k=socket.SOCK_STREAM: local(a, k)))
        self.phone = phone_account(self.mac, self.ca)
        self.addAsyncCleanup(self.finish)
        self.ends = []

    async def finish(self):
        for end in self.ends:
            await end.close()
        self.engine.scan_enabled = False
        for task in list(self.engine.jobs):
            task.cancel()
        await asyncio.gather(*self.engine.jobs, return_exceptions=True)

    def emitted(self, event, **values):
        if event == 'peers':
            self.peers = values['peers']

    def update(self, session, state, **values):
        self.states.append((state, values))
        if state == 'request':
            asyncio.get_running_loop().call_soon(
                lambda: self.engine.decisions[session['id']].set_result(self.answer))

    def codes(self):
        return [event['detail'] for event in self.events]

    def candidate(self, port, *, hidden=False, name='Redmi'):
        return Candidate(128, '127.0.0.1', port, 'lo0', 60, 'lyra:fixture', name, 'phone', 'group',
                         _instance=self.phone.short_id.lower().encode(), local_address='127.0.0.1',
                         account_only=hidden)

    async def until(self, condition, seconds=4):
        async with asyncio.timeout(seconds):
            while not condition():
                await asyncio.sleep(.01)

    async def connect(self, account=None, *, wait=True, **options):
        """The Mac finds the phone's advertisement and links to it."""
        sock = self.enterContext(local())
        candidate = self.candidate(sock.getsockname()[1], **options)
        self.engine.phone_links.observe(candidate)
        link, = self.engine.phone_links.links
        sock.connect(link.control.sock.getsockname())
        end = PhoneEnd(account or self.phone, self.mac, sock)
        self.ends.append(end)
        if wait:
            async with asyncio.timeout(4):
                await end.serve()
                self.assertEqual(await end.records.get(), b'Mac')
            await self.until(lambda: link.online)
        return end, link, candidate

    async def deliver(self, channel, contents, name=b'sample.bin', transfer=PhoneTransfer, app=None):
        sender = transfer(channel) if isinstance(transfer, type) else transfer
        sender.lane = Lane(self.enterContext(local()))
        async with asyncio.timeout(8):
            await sender.send(name, contents, app, quiet)

    def received(self):
        return {p.name: p.read_bytes() for p in self.folder.iterdir() if p.is_file()}

    # What the phone needs in order to list this Mac and to reach it

    async def test_every_introduction_names_the_same_kind_of_mac(self):
        self.assertEqual({xiaomi_link.DEVICE_TYPE, ch._MAC, MACBOOK_TYPE, self.mac.device_type}, {14})
        end, link, candidate = await self.connect(wait=False)
        read, first = end.main.wire._read, []

        async def record(kind):
            result = await read(kind)
            first.append(result[1])
            return result
        end.main.wire._read = record
        async with asyncio.timeout(4):
            await end.serve()
        # Mi Clip wire.rs: a Mac connects as type 14 over medium 256.
        sync = fields(first[0][3])
        self.assertEqual((sync.keys(), sync[3]), ({1, 2, 3}, 256))
        self.assertEqual(fields(sync[2]), {2: self.mac.short_id.encode(), 3: 1, 4: self.mac.account_id[:4].encode(),
                                           5: 14, 6: b'Mac', 9: 384})
        # Mi Clip networking.rs: both services carry the Mac package.
        self.assertEqual(end.dials, DIALED)
        self.assertEqual(end.services[b'com.xiaomi.hyperConnect', b'miLyraShare'][3], bytes(7) + b'\1')
        self.assertFalse([key for key in end.services if key[0] == b'pcmanager'])

    async def test_phone_lists_the_mac_and_sends_over_the_same_link(self):
        end, link, _ = await self.connect()
        contents = secrets.token_bytes(150000)
        channel = await end.open(end.dials)
        self.assertEqual(await end.request(channel), 0)
        await self.deliver(channel, contents)
        await self.until(lambda: not self.engine.busy)
        self.assertEqual(self.received(), {'sample.bin': contents})
        # The trusted account needs no confirmation, and the link stays up.
        self.assertNotIn('request', [s for s, _ in self.states])
        self.assertEqual(self.states[-1][0], 'complete')
        self.assertTrue(link.online)
        await self.until(lambda: list(link.routes.values()) == [link.main])
        # Repeatedly, without a new connection.
        channel = await end.open(DIALED)
        self.assertEqual(await end.request(channel), 0)
        # A tap share also names the app it came from. A normal share does not.
        await self.deliver(channel, b'again', b'second.txt', app='com.miui.gallery')
        await self.until(lambda: not self.engine.busy)
        self.assertEqual(self.received()['second.txt'], b'again')

    async def test_signed_connection_number_and_numbered_message(self):
        end, _, _ = await self.connect()
        while True:
            channel = await end.open(DIALED)
            if channel.full >> 31:
                break
            end.channels.pop(channel.full)
            await channel.write(4, b'')
        self.assertEqual(await end.request(channel), 0)
        SignedTransfer.signed = SignedTransfer.numbered = True
        await self.deliver(channel, b'signed', transfer=SignedTransfer)
        await self.until(lambda: self.received() == {'sample.bin': b'signed'})

    async def test_complete_proof_with_embedded_start_and_quick_port(self):
        end, _, _ = await self.connect()
        for number, cached in enumerate((False, True)):
            with self.subTest(cached=cached):
                key, request = secrets.token_bytes(32), 7 + number
                channel = await end.open(DIALED, full_proof=True, embed=True, cached=cached)
                quick = pb((1, request), (4, key), (5, secrets.token_bytes(32)))
                self.assertEqual(await end.request(channel, quick=quick), 0)
                name = f'quick{number}.txt'
                await self.deliver(channel, b'quick', name.encode(), QuickTransfer(channel, key, request))
                await self.until(lambda: not self.engine.busy)
                self.assertEqual(self.received()[name], b'quick')

    async def test_several_files(self):
        end, _, _ = await self.connect()
        source = Path(self.enterContext(tempfile.TemporaryDirectory()))
        contents = {f'{n}.bin': secrets.token_bytes(20000 + n) for n in range(5)}
        for name, data in contents.items():
            (source/name).write_bytes(data)
        channel = await end.open(DIALED)
        self.assertEqual(await end.request(channel), 0)
        sender = PhoneTransfer(channel)
        sender.lane = Lane(self.enterContext(local()))
        async with asyncio.timeout(8):
            await sender.send_batch(batch_sources(source/n for n in contents)[0], None, quiet, quiet)
        await self.until(lambda: not self.engine.busy)
        self.assertEqual(self.received(), contents)

    async def test_manual_confirmation_is_still_asked(self):
        self.engine.auto_accept_trusted = False
        end, _, _ = await self.connect()
        for answer in (False, True):
            self.answer, self.states[:] = answer, []
            channel = await end.open(DIALED)
            self.assertEqual(await end.request(channel), 0)
            if answer:
                await self.deliver(channel, b'data')
            else:
                with self.assertRaises(Exception):
                    await self.deliver(channel, b'data')
            await self.until(lambda: not self.engine.busy)
            self.assertIn('request', [s for s, _ in self.states])
            self.assertEqual(self.received(), {'sample.bin': b'data'} if answer else {})

    # Never without the account proof

    async def test_invalid_channel_proof_gets_no_session(self):
        end, link, _ = await self.connect()
        stranger = phone_account(self.mac, self.ca, '123')
        with self.assertRaises(TimeoutError):
            async with asyncio.timeout(.6):
                await end.open(DIALED, proof=stranger.share_proof())
        self.assertIn('xiaomi_share_failed', self.codes())
        self.assertEqual((self.states, self.received()), ([], {}))
        self.assertTrue(link.online)

    async def test_phone_of_another_account_is_never_linked(self):
        end, link, candidate = await self.connect(phone_account(self.mac, self.ca, '123'), wait=False)
        with suppress(Exception):
            async with asyncio.timeout(1):
                await end.serve()
        await self.until(lambda: not self.engine.phone_links.links)
        self.assertIsNone(self.engine.phone_links.shown(candidate))
        self.assertNotIn('xiaomi_link_ready', self.codes())
        self.assertIn('xiaomi_link_closed', self.codes())
        self.engine.phone_links.observe(candidate)  # It must not be asked at every advertisement.
        self.assertEqual(self.engine.phone_links.links, [])

    async def altered_sync(self, change, *, refused=False):
        """Alter the phone's first reply. Return what the diagnostics then show."""
        end, link, _ = await self.connect(wait=False)
        original = link.main.wire._read

        async def read(kind):
            _, physical = await original(kind)
            if kind != 1:
                return kind, physical
            body = fields(physical[4], repeated=(6,))
            device = fields(body[2])
            change(body, device)
            body[2] = pb(*device.items())
            infos = body.pop(6, ())
            physical[4] = pb(*body.items(), *((6, value) for value in infos))
            return kind, physical

        with patch.object(link.main.wire, '_read', read):
            with suppress(Exception):
                async with asyncio.timeout(1):
                    await end.serve()
            await self.until(lambda: link.online or not self.engine.phone_links.links)
        stages = [event for event in self.events if event['detail'] == 'xiaomi_link_mismatch']
        self.assertTrue(all(event.keys() <= {'detail', 'phase'} for event in stages), stages)
        stages = [event['phase'] for event in stages]
        closed = [event for event in self.events if event['detail'] == 'xiaomi_link_closed']
        self.assertEqual('xiaomi_link_ready' in self.codes(), not refused)
        if refused:
            self.assertEqual([(e['phase'], e['error_type'], e['reason']) for e in closed],
                             [(stages[0], 'ValueError', '')])
        else:
            self.assertEqual(closed, [])
            self.assertEqual(link.peer.full_id, self.phone.full_id)
        return stages

    async def test_an_unexpected_account_hint_is_reported_and_the_certificate_decides(self):
        def change(_, device):
            device[4] = b'bad!'
        self.assertEqual(await self.altered_sync(change), ['link_open_account_hint_form'])

    async def test_a_phone_that_names_another_account_is_left_alone(self):
        def change(_, device):
            device[4] = b'0BAD'
        with patch.object(ch, '_feature', side_effect=AssertionError('sent an account digest')):
            self.assertEqual(await self.altered_sync(change, refused=True), ['link_open_account_hint'])
        after, _ = self.engine.phone_links.retry[self.phone.short_id]
        self.assertGreater(after - time.monotonic(), 500)

    async def test_another_account_without_a_hint_is_not_tried_again_soon(self):
        end, link, _ = await self.connect(wait=False)
        digest, check, phone = ch._feature, ch._check_feature, self.phone
        other = SimpleNamespace(account_id='0BAD' + 60 * '0')
        with (patch.object(ch, '_feature', side_effect=lambda who, nonce: digest(other if who is phone else who, nonce)),
              patch.object(ch, '_check_feature', side_effect=lambda raw, who, nonce: who is phone or check(raw, who, nonce))):
            with suppress(Exception):
                async with asyncio.timeout(1):
                    await end.serve()
            await self.until(lambda: not self.engine.phone_links.links)
        [closed] = [e for e in self.events if e['detail'] == 'xiaomi_link_closed']
        self.assertEqual((closed['phase'], closed['reason']), ('proof_account', 'other_account'))
        after, _ = self.engine.phone_links.retry[self.phone.short_id]
        self.assertGreater(after - time.monotonic(), 500)

    async def test_missing_account_hint_has_its_own_phase(self):
        def change(_, device):
            del device[4]
        self.assertEqual(await self.altered_sync(change), ['link_open_account_hint_absent'])

    async def test_descriptive_differences_do_not_end_the_connection(self):
        def change(body, device):
            body[1] += 1
            body[3] = 64
            body[4] = b'auth'
            body[5] = 2
            body[6] = (b'\xff',)
            device[3] = 2
            device[4] = bytes.fromhex(self.phone.short_id)  # As Mi Clip fills it in.
        self.assertEqual(await self.altered_sync(change), [
            'link_open_sync_auth', 'link_open_sync_time', 'link_open_sync_medium', 'link_open_sync_medium_dup',
            'link_open_network_info', 'link_open_device_version', 'link_open_account_hint_device'])

    async def test_another_device_is_refused_and_every_difference_named(self):
        def change(body, device):
            body[3] = 64
            device[2] = b'0A0B0C0D'
            device[4] = bytes.fromhex('0A0B0C0D')
            device[5] = 2
        self.assertEqual(await self.altered_sync(change, refused=True), [
            'link_open_candidate_type', 'link_open_candidate_id', 'link_open_sync_medium',
            'link_open_account_hint_device'])

    async def test_a_matching_hint_never_replaces_the_certificate(self):
        stranger = phone_account(self.mac, self.ca, uid='932')
        end, link, _ = await self.connect(stranger, wait=False)
        with suppress(Exception):
            async with asyncio.timeout(1):
                await end.serve()
        await self.until(lambda: not self.engine.phone_links.links)
        self.assertNotIn('xiaomi_link_mismatch', self.codes())
        self.assertNotIn('xiaomi_link_ready', self.codes())

    async def test_link_failure_records_setup_stage_without_packet_values(self):
        for registry in (False, True):
            with self.subTest(registry=registry):
                end, link, candidate = await self.connect(wait=False)
                original = link.main.wire._read

                async def read(kind):
                    if kind == 2 and not registry:
                        return kind, b'\xff'
                    return await original(kind)

                with (patch.object(link.main.wire, '_read', read),
                      patch.object(link.main, 'service', side_effect=ValueError('private fixture'))):
                    phone = asyncio.create_task(end.serve())
                    try:
                        await self.until(lambda: not self.engine.phone_links.links)
                    finally:
                        phone.cancel()
                        await asyncio.gather(phone, return_exceptions=True)
                self.assertIsNone(self.engine.phone_links.shown(candidate))
                [closed] = [e for e in self.events if e['detail'] == 'xiaomi_link_closed']
                self.assertEqual(closed, dict(detail='xiaomi_link_closed', error_type='ValueError',
                                              phase='registry_open' if registry else 'proof_envelope',
                                              reason=''))
                self.assertNotIn('xiaomi_link_ready', self.codes())
                self.engine.phone_links.retry.clear()
                self.events.clear()

    def test_every_setup_phase_survives_the_diagnostics_filter(self):
        root = Path(__file__).parent.parent / 'Sources'
        used = set()
        for name in ('lyra_account_session.py', 'lyra_sender.py'):
            used.update(re.findall(r"'((?:proof_|registry_)[a-z_]+|xiaomi_guest_fallback)'",
                                   (root / name).read_text()))
        swift = (root / 'Diagnostics.swift').read_text()
        listed = swift[swift.index('linkSetupPhases: Set<String> = ['):]
        self.assertEqual(used, set(re.findall(r'"([a-z_]+)"', listed[:listed.index(']\n')])))

    def test_every_open_phase_survives_the_diagnostics_filter(self):
        root = Path(__file__).parent.parent / 'Sources'
        used = set()
        for name in ('lyra_account_link.py', 'lyra_account_session.py'):
            used |= set(re.findall(r"'(link_open_[a-z_]+)'", (root / name).read_text())) - {'link_open_'}
        swift = (root / 'Diagnostics.swift').read_text()
        listed = swift[swift.index('linkOpenPhases: Set<String> = ['):]
        self.assertEqual(used, set(re.findall(r'"(link_open_[a-z_]+)"', listed[:listed.index(']\n')])))

    async def test_plain_service_request_is_ignored(self):
        end, _, _ = await self.connect()
        channel = await end.open(DIALED)
        inner = pb((1, 1), (2, pb((1, 1), (2, DIALED), (4, 48), (5, 10000))))
        message = pb((1, channel.local), (2, channel.remote), (3, channel.full), (5, inner))
        await channel.wire._write(2, pb((2, pb((1, message)))))
        await self.until(lambda: 'xiaomi_share_failed' in self.codes())
        self.assertEqual((self.states, self.received()), ([], {}))

    async def test_unlinking_closes_everything(self):
        end, link, candidate = await self.connect()
        channel = await end.open(DIALED)
        self.assertEqual(await end.request(channel), 0)
        await self.engine.xiaomi_binding._change('off')
        self.assertEqual(self.engine.phone_links.links, [])
        await asyncio.wait_for(end.closed.wait(), 2)
        self.assertIsNone(self.engine.phone_links.shown(candidate))
        self.engine.phone_links.observe(candidate)
        self.assertEqual(self.engine.phone_links.links, [])
        self.assertEqual(self.received(), {})

    async def test_busy_mac_answers_busy(self):
        end, link, _ = await self.connect()
        self.engine.session = dict(id='other')
        channel = await end.open(DIALED)
        self.assertEqual(await end.request(channel), 1)
        self.engine.session = None
        self.assertTrue(link.online)
        self.assertEqual(self.states, [])

    # Connections that the phone opens to our advertised address

    async def listening(self):
        """Run the real listener on loopback, up to its open socket."""
        opened = []

        def lan(address, kind=socket.SOCK_STREAM):
            sock = local('127.0.0.1', kind)
            opened.append(sock)
            return sock
        network = SimpleNamespace(address='127.0.0.1', interface='en0')
        self.enterContext(patch.object(lyra_listen, 'LAN_RANGES', [__import__('ipaddress').ip_network('127.0.0.0/8')]))
        self.enterContext(patch.object(lyra_listen, 'interfaces', return_value=[network]))
        self.enterContext(patch.object(lyra_listen, 'lan_socket', side_effect=lan))
        self.enterContext(patch.object(lyra_listen, 'eligible', return_value=True))
        self.enterContext(patch.object(lyra_listen, 'announce', side_effect=lambda *a, **k: suppress()))
        engine = self.engine
        engine.lyra_listener = asyncio.create_task(lyra_listen.listen(engine, engine.phone_links.emit, engine.phone_links.t))
        await self.until(lambda: opened)
        return opened[0].getsockname()

    async def dial(self, account=None):
        address = await self.listening()
        sock = self.enterContext(local())
        sock.connect(address)
        end = PhoneEnd(account or self.phone, self.mac, sock, opened_by_phone=True)
        self.ends.append(end)
        return end

    async def test_phone_may_open_the_connection(self):
        end = await self.dial()
        async with asyncio.timeout(4):
            await end.register()
            self.assertEqual(await end.records.get(), b'Mac')
        await asyncio.wait_for(self.engine.lyra_listener, 2)  # It can advertise again.
        self.assertFalse(self.engine.busy)
        channel = await end.open(DIALED, full_proof=True)
        self.assertEqual(await end.request(channel), 0)
        await self.deliver(channel, b'from the phone')
        await self.until(lambda: self.received() == {'sample.bin': b'from the phone'})

    async def test_phone_may_share_without_registering(self):
        end = await self.dial()
        async with asyncio.timeout(4):
            await end.main.sync(self.phone, b'Phone', ch._APP)
            channel = await end.open(DIALED, full_proof=True)
            self.assertEqual(await end.request(channel), 0)
        await self.deliver(channel, b'direct')
        await self.until(lambda: self.received() == {'sample.bin': b'direct'})

    async def test_other_account_claiming_ours_never_becomes_a_guest(self):
        self.engine.trusted_only, self.engine.lyra_name = False, 'Mac'
        end = await self.dial(phone_account(self.mac, self.ca, '123'))
        await asyncio.wait_for(end.main.sync(end.account, b'Phone', ch._APP), 2)
        with self.assertRaises(TimeoutError):
            async with asyncio.timeout(.6):
                await end.open(DIALED, full_proof=True)
        self.assertIn('xiaomi_share_failed', self.codes())
        self.assertEqual((self.states, self.received()), ([], {}))

    # What the Mac shows and sends

    def discover(self):
        """Open the send panel and return its discovery callback."""
        self.enterContext(patch('lyra_discovery.observe', side_effect=self.observe))
        self.engine.discovering = True
        self.engine.sync_lyra_scan()

    async def observe(self, callback, **options):
        self.advertise = callback
        await asyncio.Event().wait()

    def hidden(self, candidate):
        event = Withdrawal(candidate._instance, candidate.host, candidate.interface, candidate.kind,
                           candidate.medium, candidate.port, candidate.local_address, None,
                           account_candidate=candidate)
        self.assertTrue(event.matches(candidate))
        return event

    async def test_hidden_phone_is_listed_only_while_proven(self):
        self.discover()
        await self.until(lambda: hasattr(self, 'advertise'))
        sock = self.enterContext(local())
        candidate = self.candidate(sock.getsockname()[1], hidden=True, name='')
        self.advertise(self.hidden(candidate))
        self.assertEqual(self.peers, [])
        link, = self.engine.phone_links.links
        sock.connect(link.control.sock.getsockname())
        end = PhoneEnd(self.phone, self.mac, sock)
        self.ends.append(end)
        await asyncio.wait_for(end.serve(), 4)
        await self.until(lambda: self.peers)
        # Its advertisement carries no name; the proven device record does.
        self.assertEqual([(p['name'], p['brand']) for p in self.peers], [('Redmi 测试', 'Xiaomi')])
        lifetime = self.engine.lyra_peers[candidate.peer_id].lifetime
        self.advertise(self.hidden(candidate))
        self.assertIs(self.engine.lyra_peers[candidate.peer_id].lifetime, lifetime)
        await link.stop()
        self.assertEqual(self.peers, [])
        self.assertEqual(self.engine.lyra_peers, {})

    async def test_hidden_stranger_stays_hidden(self):
        self.discover()
        await self.until(lambda: hasattr(self, 'advertise'))
        public = self.candidate(5000)
        self.advertise(public)
        self.engine.publish_peers()
        self.assertEqual(len(self.peers), 1)
        self.advertise(self.hidden(replace(public, account_only=True)))
        self.assertEqual(self.peers, [])

    async def test_mac_sends_over_the_link(self):
        for hidden in (False, True):
            with self.subTest(hidden=hidden):
                self.engine.phone_links.retry.clear()
                end, link, candidate = await self.connect(hidden=hidden)
                await self.send(end, candidate)
                self.assertEqual(self.sockets, [])  # No second connection.
                self.assertTrue(link.online)
                self.assertEqual(list(link.routes.values()), [link.main])
                self.assertTrue(link.main.session.complete)
                await link.stop()

    async def send(self, end, candidate, *, serve=True):
        from lyra_routes import Lifetime, Route
        engine = self.engine
        engine.discovering = True
        engine.lyra_task = asyncio.create_task(asyncio.Event().wait())
        now = time.monotonic()
        engine.lyra_peers = {candidate.peer_id: Route(candidate, now + 60, now, Lifetime())}
        self.sockets = []
        source = self.folder.parent/(secrets.token_hex(4)+'.bin')
        source.write_bytes(b'mac to phone' * 9000)
        self.addCleanup(source.unlink)
        self.states.clear()
        offered = end.expect_share()

        def fresh(address, kind=None):
            sock = local(address, kind)
            self.sockets.append(sock)
            return sock
        with (patch('lyra_sender.interfaces', return_value=[]),
              patch('lyra_sender.find_link', return_value=SimpleNamespace(address='127.0.0.1')),
              patch('lyra_routes.find_link', return_value=SimpleNamespace(address='127.0.0.1', network=None)),
              patch('lyra_sender.Session') as guest, patch('lyra_sender.lan_socket', side_effect=fresh)):
            guest.side_effect = AssertionError('guest mode')
            sending = asyncio.create_task(engine.send(candidate.peer_id, [str(source)], 'Redmi'))
            try:
                async with asyncio.timeout(20):
                    if serve:
                        serving = asyncio.create_task(self.accept(end, await offered))
                        self.addCleanup(serving.cancel)
                        await sending
                        self.assertEqual(self.states[-1][0], 'complete', self.states[-1])
                        saved = await serving
                        self.assertEqual(saved, source.read_bytes())
                    else:
                        await sending
            finally:
                sending.cancel()
                engine.lyra_task.cancel()
                await asyncio.gather(sending, engine.lyra_task, return_exceptions=True)
                engine.lyra_task = None
                engine.discovering = False

    async def accept(self, end, r):
        """MiShare's side of a share from the Mac, with its 888 check."""
        request = await r.read(5)
        self.assertEqual((request[3], request[4]), (1, SERVED))
        end.peer.verify_share_proof(fields(fields(r.session.decrypt(request[6]))[3])[3])
        group = pb((1, 1), (3, pb((1, 2), (3, end.account.share_proof()))))
        await r.write(5, pb((2, 48), (6, r.session.encrypt(group))))
        offer = await r.read(1)
        self.assertTrue(mishare_accepts(fields(offer[3])))
        await r.write(2, pb((3, 1)))
        await r.read(3)
        saved = bytearray()

        async def save(name, block, digest):
            if block is not None:
                saved.extend(block)

        async def idle(timeout=None):
            await asyncio.Event().wait()
        r.control = SimpleNamespace(sock=end.control.sock, read=idle)
        self.assertTrue(await Inbox(r).receive(AsyncMock(return_value=True), save, quiet, lambda *a: None))
        return bytes(saved)

    async def test_phone_that_forgot_the_link_gets_a_new_connection(self):
        """Mi Share restarted: same address, but it no longer knows the link."""
        end, link, candidate = await self.connect(hidden=True)
        old = link.control.sock.getsockname()
        await end.close()
        end.control.sock.close()
        sock = self.enterContext(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        sock.bind(('127.0.0.1', candidate.port))
        sock.setblocking(False)

        async def restart():
            loop = asyncio.get_running_loop()
            while True:
                packet, peer = await loop.sock_recvfrom(sock, 65535)
                if peer != old:
                    break
            sock.connect(peer)
            new = PhoneEnd(self.phone, self.mac, sock)
            self.ends.append(new)
            await new.control.input(packet)
            await new.serve()
            return await self.accept(new, await new.expect_share())

        restarted = asyncio.create_task(restart())
        self.addCleanup(restarted.cancel)
        with patch.object(link_module, 'SHARE_ANSWER', .3):
            await self.send(end, candidate, serve=False)
        self.assertEqual(self.states[-1][0], 'complete', self.states[-1])
        self.assertEqual(await restarted, b'mac to phone' * 9000)
        self.assertEqual(len(self.sockets), 1)
        await self.until(lambda: link not in self.engine.phone_links.links)

    async def test_hidden_phone_never_falls_back_to_guest(self):
        candidate = self.candidate(5000, hidden=True)
        end = SimpleNamespace(expect_share=lambda: None)
        with patch('lyra_account_sender.AccountSender.connect', side_effect=TimeoutError):
            await self.send(end, candidate, serve=False)
        self.assertEqual(self.states[-1][0], 'failed')
        await self.engine.xiaomi_binding._change('off')
        await self.send(end, candidate, serve=False)
        self.assertEqual(self.states[-1][0], 'failed')
        self.assertEqual(self.sockets, [])

    # How long a link lives

    async def test_heartbeat_keeps_a_quiet_link(self):
        with patch.object(link_module, 'HEARTBEAT', .05), patch.object(link_module, 'IDLE', .4):
            end, link, _ = await self.connect()
            await asyncio.sleep(.8)
            self.assertTrue(link.online)
            await end.close()  # The phone left the network without a word.
            await self.until(lambda: not self.engine.phone_links.links)
        self.assertIn('xiaomi_link_closed', self.codes())

    async def test_link_needs_no_send_panel(self):
        found = []
        sock = self.enterContext(local())

        async def observe(callback, *, seconds, every):
            found.append((seconds, every))
            callback(self.hidden(self.candidate(sock.getsockname()[1], hidden=True)))
            await asyncio.Event().wait()
        self.assertFalse(self.engine.discovering)
        with patch('lyra_discovery.observe', side_effect=observe):
            self.engine.launch(self.engine.phone_links.watch())
            await self.until(lambda: self.engine.phone_links.links)
            link, = self.engine.phone_links.links
            sock.connect(link.control.sock.getsockname())
            end = PhoneEnd(self.phone, self.mac, sock)
            self.ends.append(end)
            async with asyncio.timeout(4):
                await end.serve()
                self.assertEqual(await end.records.get(), b'Mac')
            await self.until(lambda: link.online)
        self.assertEqual(found, [(30, 30)])
        self.assertEqual(self.peers, [])  # Nothing is listed until a panel opens.

    async def test_no_search_without_a_registration(self):
        await self.engine.xiaomi_binding._change('off')
        with patch('lyra_discovery.observe') as observe:
            watching = self.engine.launch(self.engine.phone_links.watch())
            await asyncio.sleep(.1)
            watching.cancel()
        observe.assert_not_called()

    async def test_changed_name_or_disabled_receiving_ends_links(self):
        for name in ('Another Mac', None):
            self.engine.phone_links.retry.clear()
            self.engine.xiaomi_name = 'Mac'
            end, _, _ = await self.connect()
            options = dict(command='configure', destination=str(self.folder), trusted_only=True)
            if name:
                options['xiaomi_name'] = name
            await self.engine.command(options)
            await self.until(lambda: not self.engine.phone_links.links)
            await asyncio.wait_for(end.closed.wait(), 2)


if __name__ == '__main__':
    unittest.main()
