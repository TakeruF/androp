# SPDX-License-Identifier: GPL-3.0-only
"""Optional offline differential tests using the original PR #4 f964409 source.

Set ANDROP_PR4_SOURCES to an existing, reviewed f964409 Sources directory.
The fixture tests run without that directory. This module never locates,
fetches, or modifies a checkout. Only the transport boundary is in memory.
"""

import asyncio
from contextlib import nullcontext
import hashlib
import importlib.util
import ipaddress
import os
from pathlib import Path
import secrets
import socket
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import engine
import lyra_receive as rx
import lyra_transfer as tx
from network_routes import LANAddress
from test_lyra_channel import pair
from test_lyra_pr4_interop import APP, DATA, NAME


REFERENCE = os.environ.get('ANDROP_PR4_SOURCES')
LOCAL = '192.168.70.1'
PEER = '192.168.70.2'
DEVICE = '010203AB'


def load_reference(directory):
    # Keep same-named production modules out of the PR's protocol imports.
    # References to the modules stay bound after this temporary import scope.
    modules = {}
    with patch.dict(sys.modules):
        for short in ('control', 'session', 'express', 'lane', 'receiver'):
            name = 'lyra_' + short
            alias = '_pr4_' + name
            spec = importlib.util.spec_from_file_location(alias, Path(directory) / (name + '.py'))
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = sys.modules[alias] = module
            spec.loader.exec_module(module)
            modules[short] = module
    return SimpleNamespace(**modules)


class ReferenceControl:
    """KCP message boundary for PR's real logical/Express code."""

    def __init__(self, link, codec):
        self.link = link
        self.codec = codec
        self.sock = SimpleNamespace(getsockname=lambda: (PEER, 5000),
                                    getpeername=lambda: (LOCAL, 5001))

    async def write(self, frame):
        await self.link.send(frame)

    async def read(self, timeout=5):
        async with asyncio.timeout(timeout):
            return await self.link.receive()

    async def exchange(self, frame):
        await self.write(frame)
        return self.codec.unpack(await self.read())


@unittest.skipUnless(REFERENCE, 'set ANDROP_PR4_SOURCES for the original PR #4 peer')
class OriginalPR4(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.pr = load_reference(REFERENCE)

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.model = engine.Engine()
        self.model.name = 'anDrop'
        self.model.destination = str(self.folder)
        self.model.trusted_only = False
        self.model.discovering = True
        # Capture state in memory. No session, packet, key, or address is logged.
        self.enterContext(patch.object(engine, 'emit'))
        self.enterContext(patch.object(tx, 'emit'))
        self.link = LANAddress('en0', LOCAL, ipaddress.ip_network('192.168.70.0/24'))

    async def outgoing(self, medium):
        mac, peer = pair()
        mac.close = Mock()
        path = self.folder / NAME.decode()
        path.write_bytes(DATA)
        target = SimpleNamespace(name='Synthetic peer', handle='lyra:fixture',
                                 host=PEER, port=5000, interface='en0', scope=0,
                                 medium=medium)
        state = dict(id='fixture', direction='send', protocol='lyra')
        pr = self.pr
        control = ReferenceControl(peer, pr.control)
        seen = {}
        original_read = control.read

        async def physical_read(timeout=5):
            raw = await original_read(timeout)
            if 'medium' not in seen:
                _, fields = pr.control.unpack(raw)
                seen['medium'] = pr.control.fields(fields[3])[3]
            return raw

        control.read = physical_read
        receiver = pr.receiver.Receiver(control)
        events = []
        received = bytearray()
        reader = asyncio.StreamReader()
        writer = Mock(write=Mock(side_effect=reader.feed_data), drain=AsyncMock())
        sock = SimpleNamespace(listen=Mock(), getsockname=lambda: (PEER, 5002))
        server = nullcontext(sock)
        started = asyncio.Event()

        async def open_file_lane(*args, **kwargs):
            started.set()
            return writer

        async def accept_file_lane(_server):
            await started.wait()
            return Mock(), (LOCAL, 5003)

        async def approve(name, byte_count):
            self.assertTrue(name.encode() == NAME, 'offered filename')
            self.assertEqual(byte_count, len(DATA))
            self.assertFalse(writer.write.called, 'bytes before approval')
            events.append('approved')
            return True

        async def save(_name, block, digest):
            if block is not None:
                received.extend(block)
            else:
                self.assertTrue(received == DATA, 'received contents')
                self.assertTrue(digest == hashlib.sha256(DATA).hexdigest(), 'received digest')
                events.append('saved')

        async def phone():
            await receiver.accept_service(bytes.fromhex(DEVICE), b'PR4 endpoint', events.append)
            # PR4's sender uses the main proxy. Give the PR4 Inbox the
            # corresponding peer-side proxy so its transfer code stays real.
            express = pr.express.Express(receiver)
            request = pr.control.fields(await express.read(5, timeout=2))
            self.assertEqual((request.get(1), request.get(3)), (1, 128))
            express.channel = request[2]
            await express.write(6, pr.control.message((1, 1), (2, 1701), (3, 0)))
            inbox = pr.receiver.Inbox(receiver)
            inbox.lane = express
            self.assertTrue(await inbox.transfer(control.sock, approve, save, events.append, lambda *_: None))

        loop = asyncio.get_running_loop()
        with (patch.object(socket, 'socket', side_effect=AssertionError('unexpected OS socket')),
              patch.object(tx.LyraKCP, 'connect', new=AsyncMock(return_value=mac)),
              patch.object(tx, 'open_stream', side_effect=open_file_lane),
              patch.object(pr.receiver, 'lan_socket', return_value=server),
              patch.object(loop, 'sock_accept', side_effect=accept_file_lane),
              patch.object(asyncio, 'open_connection', new=AsyncMock(return_value=(reader, writer)))):
            async with asyncio.timeout(4), asyncio.TaskGroup() as tasks:
                tasks.create_task(phone())
                tasks.create_task(tx.send_selected(self.model, state, target, [str(path)], True))
        self.assertIn('service', events)
        self.assertIn('saved', events)
        with self.subTest(check='selected medium'):
            self.assertEqual(seen.get('medium'), medium)
        with self.subTest(check='verified receipt'):
            self.assertEqual(state.get('state'), 'complete')

    async def test_sender_uses_128_from_selected_target(self):
        await self.outgoing(128)

    async def test_sender_uses_256_from_selected_target_and_completes_after_pr4_receipt(self):
        await self.outgoing(256)

    async def test_receiver_completes_original_pr4_main_proxy_after_manual_approval(self):
        pr = self.pr
        mac, peer = pair()
        mac.close = Mock()
        mac.drain = AsyncMock()
        session = dict(id='fixture', direction='receive', protocol='lyra', central='')
        self.model.session = session
        reference = pr.session.Session(ReferenceControl(peer, pr.control))
        offered = asyncio.Event()
        connected = asyncio.Event()
        stages = []
        reader = asyncio.StreamReader()
        writer = Mock(write=Mock(side_effect=reader.feed_data), drain=AsyncMock(),
                      close=Mock(side_effect=reader.feed_eof))
        server = Mock(spec=socket.socket)
        server.getsockname.return_value = (LOCAL, 5002)
        connection = Mock(spec=socket.socket)
        connection.getsockname.return_value = (LOCAL, 5002)

        def observe(event, **payload):
            if event == 'transfer' and payload['state'] == 'request':
                offered.set()

        async def open_connection(*args, **kwargs):
            if kwargs.get('sock') is connection:
                return reader, Mock()
            self.assertTrue(args == (LOCAL, 5002) and kwargs == {'local_addr': (PEER, 0)},
                            'PR4 opened the advertised file lane from its selected interface')
            connected.set()
            return Mock(), writer

        async def accept_file_lane(_server):
            await connected.wait()
            return connection, (PEER, 5003)

        async def phone():
            await reference.negotiate(128, stages.append)
            await reference.open_service(APP, hashlib.sha256(DATA).digest(), stages.append)
            await pr.express.Express(reference).send(NAME, DATA, APP, stages.append)

        loop = asyncio.get_running_loop()
        with (patch.object(engine, 'emit', side_effect=observe),
              patch.object(rx, 'interfaces', return_value=[self.link]),
              patch.object(rx, 'mark_download'),
              patch.object(socket, 'socket', return_value=server),
              patch.object(socket, 'if_nametoindex', return_value=1),
              patch.object(loop, 'sock_accept', side_effect=accept_file_lane),
              patch.object(asyncio, 'open_connection', side_effect=open_connection)):
            async with asyncio.timeout(4), asyncio.TaskGroup() as tasks:
                tasks.create_task(phone())
                tasks.create_task(rx.receive(self.model, Mock(), self.link, PEER, DEVICE, mac, session))
                await offered.wait()
                self.assertFalse(writer.write.called, 'bytes before manual approval')
                self.assertFalse(any(self.folder.iterdir()), 'files before manual approval')
                await self.model.command(dict(command='decision', id=session['id'], accept=True))

        self.assertEqual(stages[-1], 'complete', 'original PR4 sender accepted the receipt')
        self.assertEqual(session['state'], 'complete')
        self.assertTrue((self.folder / NAME.decode()).read_bytes() == DATA, 'saved file contents')

    async def test_receiver_accepts_pr4_service_and_separate_express_port(self):
        pr = self.pr
        mac, peer = pair()
        mac.close = Mock()
        mac.drain = AsyncMock()
        mac._sock = SimpleNamespace(getsockname=lambda: (LOCAL, 5000),
                                    getpeername=lambda: (PEER, 5001))
        mac._check = Mock()
        mac._peer = (PEER, 5001)
        session = dict(id='fixture', direction='receive', protocol='lyra', central='')
        self.model.session = session
        reference = pr.session.Session(ReferenceControl(peer, pr.control))
        stages = []

        async def phone():
            await reference.negotiate(128, stages.append)
            await reference.open_service(APP, hashlib.sha256(DATA).digest(), stages.append)
            await reference.control.write(reference.logical(3, 4, pr.control.message((1, 0))))
            # Family 41 / SDK request 2, as consumed by PR4 Lane.associate.
            # KCP association itself is outside this message-boundary test.
            request = pr.control.message((1, 31), (2, 1), (3, pr.session.LOCAL),
                                         (4, secrets.token_bytes(32)))
            sdk = struct.pack('!BBBBH10x', 16, 0, 2, 16, 16 + len(request)) + request
            nonce = secrets.token_bytes(12)
            protected = nonce + reference.cipher.encrypt(nonce, sdk, None)
            wire = struct.pack('!BBHBB', 41, 4, 6 + len(protected), 1, 1) + protected
            await reference.control.write(wire)
            reply = await reference.control.read(1)
            self.assertTrue(reply.startswith(b'\x29\x04'), 'separate Express port response family')
            self.assertEqual(len(reply), int.from_bytes(reply[2:4], 'big'))
            self.assertTrue(reply[4:6] == b'\1\1', 'separate Express response slot and version')
            plain = reference.cipher.decrypt(reply[6:18], reply[18:], None)
            self.assertTrue(plain.startswith(b'\x10\x00\x03\x10'), 'protected port response')
            self.assertEqual(len(plain), int.from_bytes(plain[4:6], 'big'))
            registered = pr.control.fields(plain[16:])
            self.assertEqual(registered.get(1), 31)
            self.assertGreater(registered.get(2, 0), 0, 'association token present')
            self.assertEqual(registered.get(3), 5002, 'separate association port')
            self.assertEqual(registered.get(5), 1, 'association version')

        # Supply a local endpoint without calling an OS socket or waiting
        # for a real association datagram after the response is captured.
        fake_port = Mock(spec=socket.socket)
        fake_port.getsockname.return_value = (LOCAL, 5002)
        loop = asyncio.get_running_loop()
        with (patch.object(rx, 'interfaces', return_value=[self.link]),
              patch('network_routes.interfaces', return_value=[self.link]),
              patch.object(socket, 'socket', return_value=fake_port),
              patch.object(socket, 'if_nametoindex', return_value=1),
              patch.object(loop, 'sock_recvfrom', side_effect=lambda *_: asyncio.Future())):
            receiver = asyncio.create_task(rx.receive(
                self.model, Mock(), self.link, PEER, DEVICE, mac, session))
            try:
                async with asyncio.timeout(3):
                    try:
                        await phone()
                    except TimeoutError:
                        self.fail(f'PR4 peer stopped after {stages[-1] if stages else "start"}')
                self.assertFalse(self.model.decisions, 'port association cannot approve a file')
            finally:
                receiver.cancel()
                await asyncio.gather(receiver, return_exceptions=True)
        self.assertTrue(mac._check.called, 'existing control connection checked before association')
