# SPDX-License-Identifier: GPL-3.0-only
import asyncio
import base64
import hashlib
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from lyra_control import ProtocolError, envelope, fields, message, unpack, HEADER, CONVERSATION, PUSH
from lyra_express import chunk
from lyra_listen import advertisement, allowed, eligible, publish
from lyra_receiver import Receiver, manifest, read_block
from lyra_session import Agreement, Session
from network_routes import parse_interfaces


class ReceiverTests(unittest.IsolatedAsyncioTestCase):
    def test_mac_advertisement_keeps_guest_wlan_fields(self):
        name = '测试 Mac'.encode()
        txt = advertisement(bytes.fromhex('1234abcd'), 5000, name)
        # Keep the NetBus type used by the working 1.4.0 guest layout.
        data = bytes.fromhex('0000 15 1234abcd 010180 02') + bytes([len(name)]) + name
        data += bytes.fromhex('0a03011388')
        row = b'AppData=' + base64.b64encode(data)
        self.assertEqual(txt, bytes([len(row)]) + row + b'\x0eMediumType=128\x04CH=0')

    async def test_mac_sync_and_incoming_service(self):
        # Exercise both the Apple service selected for Mac recipients and older peers.
        for service in (b'com.xiaomi.hyperConnect:miLyraShareTransfer',
                        b'com.miui.mishare.connectivity:miLyraShareTransfer',
                        b'pcmanager:miLyraShareTransfer'):
            with self.subTest(service=service):
                requests, replies = asyncio.Queue(), asyncio.Queue()
                receiver = Receiver(SimpleNamespace(read=requests.get, write=replies.put))
                stages = []
                sync_replies = []

                async def exchange(frame):
                    await requests.put(frame)
                    family, reply = unpack(await replies.get())
                    if family == 9:
                        sync_replies.append(fields(reply[4]))
                    return family, reply

                phone = Session(SimpleNamespace(exchange=exchange))
                info = message((2, message((5, 1))), (3, 128))
                first = envelope(9, message((2, 1), (3, info)))
                async with asyncio.timeout(3), asyncio.TaskGroup() as tasks:
                    tasks.create_task(receiver.accept_service(bytes.fromhex('1234abcd'), b'Lab', stages.append))
                    with patch('lyra_session.PHONE', service), patch('lyra_session.sync', return_value=first):
                        await phone.negotiate(128, lambda _: None)
                        await phone.open_service('local.test', bytes(32), lambda _: None)
                    await requests.put(phone.logical(3, 4, message((1, 0))))
                sync, = sync_replies
                self.assertEqual(fields(sync[2]), {2: b'1234ABCD', 5: 21, 6: b'Lab'})
                self.assertEqual(sync[3], 128)
                self.assertEqual(stages[-1], 'express')

    def test_scope(self):
        engine = SimpleNamespace(lyra_name='Mac', trusted_only=True, scan_enabled=True)
        self.assertFalse(allowed(engine))
        engine.trusted_only = False
        self.assertTrue(allowed(engine))
        engine.scan_enabled = False  # Bluetooth disabled
        self.assertTrue(allowed(engine))
        engine.scan_enabled = True
        engine.lyra_name = None
        self.assertFalse(allowed(engine))

    def test_connection_source(self):
        link, = parse_interfaces('en0: flags=1<UP>\n inet 192.168.0.3 netmask 0xffffff00')
        pkt = HEADER.pack(CONVERSATION, PUSH, 0, 128, 0, 0, 0, 4) + b'\x09\x04\0\x04'
        self.assertTrue(eligible(link, ('192.168.0.4', 5000), pkt))
        for ip in ('192.168.0.3', '192.168.0.0', '192.168.0.255', '192.168.1.4'):
            self.assertFalse(eligible(link, (ip, 5000), pkt))
        self.assertFalse(eligible(link, ('192.168.0.4', 5000), pkt[:-1]))

    def test_normal_session(self):
        a, b = Agreement(), Agreement()
        server = b.finish(a.offer(), responder=True)
        client = a.finish(b.offer(responder=True))
        iv = bytes(12)
        self.assertEqual(server.decrypt(iv, client.encrypt(iv, b'test', None), None), b'test')
        with self.assertRaises(ProtocolError):
            b.finish(a.offer(responder=True), responder=True)

    def test_metadata(self):
        def offer(name, size):
            return {5: message((1, name.encode()), (2, size), (3, b'1'))}
        self.assertEqual(manifest(offer('测试.txt', sys.maxsize))[:2], ('测试.txt', sys.maxsize))
        for name in ('', '.hidden', '../name', 'x/y', 'x\\y', 'x:y', 'a\u202eb', 'a ', 'a'*241):
            with self.assertRaises(ValueError):
                manifest(offer(name, 1))
        with self.assertRaises(ValueError):
            manifest(offer('file', sys.maxsize+1))

    async def test_blocks(self):
        cipher = AESGCM(bytes(16))
        data = bytes(range(256))*1024
        reader = asyncio.StreamReader()
        reader.feed_data(chunk(cipher, 0, data) + chunk(cipher, len(data), b''))
        self.assertEqual(await read_block(reader, cipher, 1, 0, len(data)), data)
        self.assertEqual(await read_block(reader, cipher, 1, len(data), 0), b'')

    async def test_bad_blocks(self):
        cipher = AESGCM(bytes(16))
        packet = chunk(cipher, 0, b'A')
        for pkt in (packet, chunk(cipher, 0, b''), packet[:-1]+bytes([packet[-1]^1])):
            reader = asyncio.StreamReader()
            reader.feed_data(pkt)
            with self.assertRaises((ProtocolError, InvalidTag)):
                await read_block(reader, cipher, 1, 1, 1)

    def test_publish_does_not_replace(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'sample.txt'
            path.write_bytes(b'original')
            with patch('android_files.mark_download') as quarantine:
                files = []
                with tempfile.NamedTemporaryFile(dir=tmp) as stream:
                    stream.write(b'new')
                    publish(stream, path.name, hashlib.sha256(b'new').hexdigest(), Path(tmp), files)
                saved, = files
                quarantine.assert_called_once()
            self.assertEqual(path.read_bytes(), b'original')
            self.assertEqual(Path(saved['path']).read_bytes(), b'new')
            self.assertEqual(saved['sha256'], hashlib.sha256(b'new').hexdigest())
            self.assertEqual(len(list(Path(tmp).iterdir())), 2)

    async def test_restricting_scope_stops_listener(self):
        from engine import Engine
        engine = Engine()
        engine.lyra_name = 'Mac'
        engine.lyra_listener = asyncio.create_task(asyncio.sleep(100))
        with patch('engine.emit'):
            await engine.command(dict(command='configure', trusted_only=True))
        with self.assertRaises(asyncio.CancelledError):
            await engine.lyra_listener
        self.assertFalse(allowed(engine))

    async def test_no_automatic_approval_even_for_known_sender_id(self):
        from engine import Engine, sender_identifier
        engine = Engine()
        engine.lyra_name = 'Mac'
        engine.scan_enabled = False
        engine.trusted_ids = {sender_identifier('known-device')}
        session = dict(protocol='lyra', id='rx', central='', count=1, direction='receive')
        engine.session = session
        with patch('engine.emit'):
            decision = asyncio.create_task(engine.approve_receive(session, dict(
                senderId='known-device', fileName='file', totalSize=1)))
            await asyncio.sleep(0)
            self.assertIn('rx', engine.decisions)
            self.assertNotIn('device_identifier', session)
            engine.trusted_only = True
            engine.decisions['rx'].set_result(True)
            self.assertFalse(await decision)

    async def test_listener_reuses_guest_id_only_within_one_engine(self):
        import ipaddress
        from unittest.mock import MagicMock, call
        from engine import Engine
        from lyra_listen import listen
        from network_routes import LANAddress

        link = LANAddress('en0', '192.168.0.3', ipaddress.ip_network('192.168.0.0/24'))
        with patch('engine.secrets') as random:
            random.token_bytes.side_effect = [b'abcd', b'efgh']
            first, second = Engine(), Engine()
            self.assertEqual(random.token_bytes.call_args_list, [call(4), call(4)])

        sock = MagicMock()
        sock.__enter__.return_value.getsockname.side_effect = [
            (link.address, port) for port in (5000, 6000, 7000)]
        with (tempfile.TemporaryDirectory() as folder,
              patch('lyra_listen.interfaces', return_value=[link]),
              patch('lyra_listen.lan_socket', return_value=sock),
              patch('lyra_listen.announce') as announce,
              patch.object(asyncio.get_running_loop(), 'sock_recvfrom',
                           side_effect=asyncio.CancelledError)):
            for engine in (first, first, second):
                engine.destination = folder
                engine.lyra_name = 'Mac'
                engine.lyra_listener = asyncio.current_task()
                with self.assertRaises(asyncio.CancelledError):
                    await listen(engine, lambda *a, **kw: None, None)
        self.assertEqual(announce.call_args_list, [
            call(link, b'abcd', 5000, b'Mac'),
            call(link, b'abcd', 6000, b'Mac'),
            call(link, b'efgh', 7000, b'Mac'),
        ])

    async def test_scope_change_withdraws_advertisement(self):
        from engine import Engine
        from lyra_listen import supervise
        from network_routes import LANAddress
        import ipaddress
        import socket
        engine = Engine()
        link = LANAddress('en0', '192.168.0.3', ipaddress.ip_network('192.168.0.0/24'))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(('127.0.0.1', 0))
            sock.setblocking(False)
            ready = asyncio.Event()
            with patch('engine.emit'), patch('lyra_listen.interfaces', return_value=[link]), \
                    patch('lyra_listen.lan_socket', return_value=sock), patch('lyra_listen.announce') as ad:
                await engine.command(dict(command='configure', lyra_name='Mac',
                                          destination=engine.destination, trusted_only=False))
                job = asyncio.create_task(supervise(engine, lambda *a, **kw: ready.set(), None))
                try:
                    await asyncio.wait_for(ready.wait(), 2)
                    ad.return_value.__enter__.assert_called_once()
                    child = engine.lyra_listener
                    await engine.command(dict(command='configure', trusted_only=True))
                    await asyncio.gather(child, return_exceptions=True)
                    ad.return_value.__exit__.assert_called_once()
                    self.assertEqual(sock.fileno(), -1)
                finally:
                    job.cancel()
                    await asyncio.gather(job, return_exceptions=True)

    async def test_photo_invitation_split_across_events(self):
        from lyra_receiver import Inbox
        from unittest.mock import AsyncMock
        inbox = Inbox(None)
        entry = message((1, b'photo.jpg'), (2, 9*1024**2), (3, b'1'))
        payload = message((1, 1), (2, message((5, entry), (6, bytes(90000)))))
        def event(serial, chunk, more):
            return {0: (3, serial.to_bytes(4, 'big')), 1: (5, chunk), 2: (1, bytes([more]))}
        first = event(8, payload[:60000], 1)
        inbox.lane = SimpleNamespace(event=AsyncMock(side_effect=[first, event(8, payload[60000:], 0)]))
        self.assertEqual(manifest(await inbox.request(1))[:2], ('photo.jpg', 9*1024**2))
        inbox.lane.event = AsyncMock(side_effect=[first, event(9, payload[60000:], 0)])
        with self.assertRaisesRegex(ProtocolError, 'multipart'):
            await inbox.request(1)

    async def test_fragmented_lane(self):
        from lyra_lane import Lane
        from lyra_express import choice, node, number, value
        from unittest.mock import AsyncMock
        import struct
        lane = Lane(None)
        lane.cipher = AESGCM(bytes(32))
        data = choice(1, node(5, 0, choice(2, number(0, 7))))
        def packet(index, part):
            iv = bytes([index])*12
            body = iv + lane.cipher.encrypt(iv, part, None)
            return struct.pack('!HHHH', 0x8258, len(body)+8, index, 2) + body
        second = packet(1, data[15:])
        lane.read = AsyncMock(side_effect=[packet(0, data[:15]), second])
        self.assertEqual(value(await lane.event(2), 0, 3), 7)
        lane.read = AsyncMock(return_value=second)
        with self.assertRaisesRegex(ProtocolError, 'lane_fragment'):
            await lane.event(2)

    def test_sdk_session_binding(self):
        from lyra_lane import port_parameters
        info = {1: 123, 2: 1, 3: 456, 4: bytes(32)}
        self.assertEqual(port_parameters(info, 456, None), (bytes(32), 123))
        with self.assertRaises(ProtocolError):
            port_parameters(info, 999, None)
        inline = message(*info.items())
        self.assertEqual(port_parameters(info, 999, inline), (bytes(32), 123))
        for change in ({1: 321}, {2: 2}, {3: 987}, {4: bytes([1])*32}):
            with self.assertRaises(ProtocolError):
                port_parameters(info | change, 999, inline)

    async def test_large_file_over_loopback(self):
        from lyra_express import Express, parse, value
        from lyra_receiver import Inbox
        from lyra_sender import open_source
        from unittest.mock import AsyncMock, Mock
        to_phone, to_mac = asyncio.Queue(), asyncio.Queue()

        async def mac_event(kind, timeout=8):
            return parse(await to_mac.get(), kind)

        async def phone_event(kind, timeout=8):
            return parse(await to_phone.get(), kind)

        async def start():
            hello = await phone_event(1)
            return AESGCM(value(hello, 4, 5)), 1, value(hello, 3, 3)

        sock = Mock()
        sock.getpeername.return_value = sock.getsockname.return_value = ('127.0.0.1', 5000)
        sender = Express(SimpleNamespace(control=SimpleNamespace(sock=sock)))
        sender.start, sender.event, sender.post = start, phone_event, to_mac.put
        inbox = Inbox(None)
        inbox.lane = SimpleNamespace(event=mac_event, post=to_phone.put)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'large.bin'
            # Optional full 64-bit offset exercise. The input is sparse, but
            # the temporary destination needs just over 4 GiB free.
            large = os.environ.get('ANDROP_TEST_LYRA_4G') == '1'
            length = 2**32 if large else 16*1024**2
            with path.open('wb') as output:
                output.write(bytes(range(256))*1024)
                output.seek(length)
                output.write(b'tail')
            with path.open('rb') as f:
                expected = hashlib.file_digest(f, 'sha256').hexdigest()
            with open_source(path) as source, tempfile.TemporaryFile() as target:
                async def save(name, data, digest):
                    if data is not None:
                        self.assertLessEqual(len(data), 262144)
                        target.write(data)
                    else:
                        self.assertEqual(digest, expected)
                async with asyncio.timeout(300 if large else 15):
                    await asyncio.gather(
                        sender.send(b'large.bin', source, 'local.test', Mock()),
                        inbox.transfer(sock, AsyncMock(return_value=True), save, Mock(), lambda *_: None))
                self.assertEqual(target.tell(), length+4)
                target.seek(0)
                self.assertEqual(hashlib.file_digest(target, 'sha256').hexdigest(), expected)
