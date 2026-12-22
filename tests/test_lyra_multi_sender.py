# SPDX-License-Identifier: GPL-3.0-only
import asyncio
from contextlib import nullcontext
import ipaddress
import os
from pathlib import Path
import socket
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, call, patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from lyra_control import ProtocolError, fields, message
from lyra_express import Express, business, choice, number, parse, value
from lyra_sender import batch_sources, send_selected


TASK = b'1000000000000'
APP_ID = 'local.test'


class FakePhone:
    def __init__(self, test, *, lanes=1, approval=0, receipt=None):
        self.test = test
        self.cipher = AESGCM(AESGCM.generate_key(128))
        self.frames = []
        self.steps = []
        self.parts = []
        self.blocks = []
        self.streams = []
        self.stream = 0
        self.approval = approval
        self.final = receipt if receipt is not None else message((1, 2), (2, TASK))
        self.control = SimpleNamespace(sock=Mock(), unacked={}, flush=AsyncMock(),
                                       input=AsyncMock(side_effect=self.ack), write=self.write)
        self.control.sock.getpeername.return_value = ('127.0.0.2', 5000)
        self.control.sock.getsockname.return_value = ('127.0.0.1', 5000)
        self.client = Express(SimpleNamespace(control=self.control, cipher=self.cipher, remote=1))
        self.client.channel = 1
        self.client.start = AsyncMock(return_value=(self.cipher, lanes, 5001))
        self.client.event = self.event
        self.stage = Mock()
        self.writers = [Mock(drain=AsyncMock()) for _ in range(lanes)]
        for index, writer in enumerate(self.writers):
            writer.write.side_effect = lambda data, lane=index: self.block(lane, data)
        self.connect = AsyncMock(side_effect=[(None, writer) for writer in self.writers])

    def ack(self, _packet):
        self.control.unacked.clear()

    async def write(self, wire):
        self.test.assertLessEqual(len(wire), 1100)
        self.test.assertEqual(int.from_bytes(wire[2:4], 'big'), len(wire))
        self.control.unacked[len(self.frames)] = wire
        self.frames.append(wire)
        plain = self.cipher.decrypt(wire[5:17], wire[17:], None)
        data = plain[28:]
        branch = int.from_bytes(data[8:10], 'big')
        row = parse(data, branch)
        if branch == 3:
            self.stream = value(row, 1, 3)
            self.streams.append(row)
            self.steps.append(('stream', self.stream))
        elif value(row, 0, 3) == 1:
            self.test.assertEqual(branch, 2)
            self.parts.append((value(row, 2, 1), value(row, 1, 5)))
        else:
            self.test.assertEqual(branch, 2)
            self.completion = fields(value(row, 1, 5))
            self.steps.append('completion')

    async def event(self, kind, _timeout=8):
        self.control.unacked.clear()
        if kind == 2 and not self.stream:
            self.test.assertEqual(self.parts[-1][0], b'\0')
            self.test.assertEqual(self.blocks, [])
            self.steps.append('approval')
            return parse(business(1, 2, message((1, 1), (3, self.approval))), 2)
        if kind == 2:
            self.steps.append('receipt')
            return parse(business(2, 8, self.final), 2)
        self.steps.append((kind, self.stream))
        mode = len(self.writers) if kind == 4 else 1
        return parse(choice(kind, number(1, self.stream), number(2, mode)), kind)

    def block(self, lane, wire):
        self.test.assertEqual(int.from_bytes(wire[6:10], 'big'), len(wire) - 10)
        plain = self.cipher.decrypt(wire[10:22], wire[38:] + wire[22:38], None)
        start = len(plain) - 2 - int.from_bytes(plain[-2:], 'big')
        row = parse(plain[start:-2], 256)
        self.test.assertEqual(value(row, 3, 3), start)
        self.blocks.append((value(row, 1, 3), int.from_bytes(value(row, 2, 4), 'big'),
                            plain[:start], lane))

    async def send(self, files, progress=None):
        with (patch('lyra_express.batch_task', return_value=TASK),
              patch('asyncio.open_connection', self.connect),
              patch.object(asyncio.get_running_loop(), 'sock_recv', AsyncMock(return_value=b'ack'))):
            await self.client.send_batch(files, APP_ID, self.stage, progress)


class MultiSenderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def file(self, name, data=b''):
        path = self.root / name
        path.write_bytes(data)
        return path

    def assert_offer(self, phone, expected):
        self.assertEqual([flag for flag, _ in phone.parts], [b'\1'] * (len(phone.parts) - 1) + [b'\0'])
        envelope = fields(b''.join(part for _, part in phone.parts), limit=1024**2)
        self.assertEqual(envelope, {1: 1, 2: message(
            (1, 1), (2, b'anDrop Mac'), (3, TASK),
            *((5, message((1, name), (2, size), (3, str(i).encode()), (5, mime)))
              for i, (name, size, mime) in enumerate(expected, 1)),
            (7, b'android.intent.action.SEND'), (10, APP_ID.encode()))})

    async def test_mixed_files_share_one_invitation_and_one_completion(self):
        photo = b'p' * 262145
        files, _ = batch_sources([self.file('document.pdf', b'pdf'),
                                  self.file('photo.JPG', photo), self.file('empty.txt')])
        phone = FakePhone(self, lanes=2)
        progress = Mock()
        await phone.send(files, progress)
        self.assert_offer(phone, [(b'document.pdf', 3, b'application/pdf'),
                                  (b'photo.JPG', len(photo), b'image/jpeg'),
                                  (b'empty.txt', 0, b'text/plain')])
        self.assertEqual(phone.steps, ['approval', ('stream', 1), (4, 1), (5, 1),
                                      ('stream', 2), (4, 2), (5, 2),
                                      ('stream', 3), (4, 3), (5, 3), 'completion', 'receipt'])
        self.assertEqual([value(row, 5, 5) for row in phone.streams], [b'1', b'2', b'3'])
        self.assertEqual([value(row, 4, 5) for row in phone.streams], [file.name for file in files])
        self.assertEqual([int.from_bytes(value(row, 2, 4), 'big') for row in phone.streams],
                         [3, len(photo), 0])
        self.assertEqual(phone.blocks, [(1, 0, b'pdf', 0), (1, 3, b'', 1),
                                       (2, 0, photo[:-1], 0), (2, 262144, b'p', 1),
                                       (2, len(photo), b'', 0), (3, 0, b'', 1)])
        self.assertEqual(phone.completion, {1: 7, 2: message((1, 2), (2, TASK))})
        self.assertEqual(progress.call_args_list, [call(0), call(3), call(262147), call(262148)])
        self.assertEqual(phone.connect.call_args_list,
                         [call('127.0.0.2', 5001, local_addr=('127.0.0.1', 0))] * 2)
        for writer in phone.writers:
            writer.close.assert_called_once()

    async def test_full_manifest_fragments_and_decline_sends_no_data(self):
        paths = [self.file(f'{i:03}-' + 'x' * 231 + '.docx') for i in range(256)]
        files, total = batch_sources(paths)
        self.assertEqual(total, 0)
        phone = FakePhone(self, approval=1)
        with self.assertRaisesRegex(ProtocolError, 'not_accepted'):
            await phone.send(files)
        self.assert_offer(phone, [(file.name, 0, file.mime) for file in files])
        self.assertGreater(sum(len(part) for _, part in phone.parts), 65535)
        self.assertGreater(len(phone.parts), 16)
        phone.control.input.assert_awaited()
        self.assertEqual(phone.steps, ['approval'])
        phone.writers[0].write.assert_not_called()
        phone.writers[0].close.assert_called_once()

    async def test_final_receipt_is_bound_to_request_and_task_when_supplied(self):
        files, _ = batch_sources([self.file('a'), self.file('b')])
        for reply, error in ((message((1, 2)), None), (message((1, 1)), 'not_accepted'),
                             (message((1, 2), (2, b'999')), 'task_id')):
            with self.subTest(reply=reply):
                phone = FakePhone(self, receipt=reply)
                with self.assertRaisesRegex(ProtocolError, error) if error else nullcontext():
                    await phone.send(files)
                self.assertEqual(phone.steps[-2:], ['completion', 'receipt'])
                phone.writers[0].close.assert_called_once()

    async def test_final_receipt_can_arrive_after_forty_seconds_but_is_required(self):
        files, total = batch_sources([self.file('a.pdf', b'pdf'), self.file('b.jpg', b'photo')])
        for receipt_after in (45, None):
            with self.subTest(receipt_after=receipt_after):
                phone = FakePhone(self)
                receipt_waits = []

                async def event(kind, timeout=8):
                    if kind == 2:
                        receipt_waits.append(timeout)
                        if phone.stream and (receipt_after is None or receipt_after > timeout):
                            raise TimeoutError
                    return await phone.event(kind, timeout)

                phone.client.event = event
                if receipt_after is None:
                    with self.assertRaises(TimeoutError):
                        await phone.send(files)
                    self.assertEqual(phone.steps[-1], 'completion')
                    self.assertEqual(phone.stage.call_args, call('confirming'))
                else:
                    await phone.send(files)
                    self.assertEqual(phone.steps[-2:], ['completion', 'receipt'])
                    self.assertEqual(phone.stage.call_args, call('complete'))
                self.assertEqual(receipt_waits, [40, 60 + total / (16 * 1024 * 1024)])
                phone.writers[0].close.assert_called_once()

    async def test_replaced_pending_file_prevents_completion(self):
        first = self.file('a', b'first')
        second = self.file('b', b'second')
        files, _ = batch_sources([first, second])
        phone = FakePhone(self)
        event = phone.client.event

        async def replace_pending(kind, *args):
            if kind == 5:
                self.file('replacement', b'second').replace(second)
            return await event(kind, *args)

        phone.client.event = replace_pending
        with self.assertRaisesRegex(ProtocolError, 'changed'):
            await phone.send(files)
        self.assertEqual(phone.steps, ['approval', ('stream', 1), (4, 1), (5, 1)])
        phone.writers[0].close.assert_called_once()

    async def test_changed_open_file_never_sends_its_terminator(self):
        first = self.file('a', b'data')
        files, _ = batch_sources([first, self.file('b')])
        phone = FakePhone(self)

        async def modify_file():
            first.write_bytes(b'changed')

        phone.writers[0].drain.side_effect = modify_file
        with self.assertRaisesRegex(ProtocolError, 'changed'):
            await phone.send(files)
        self.assertEqual(phone.blocks, [(1, 0, b'data', 0)])
        self.assertEqual(phone.steps, ['approval', ('stream', 1), (4, 1)])
        phone.writers[0].close.assert_called_once()

    async def test_cancel_and_io_failure_close_lanes_without_completion(self):
        files, _ = batch_sources([self.file('a', b'data'), self.file('b')])
        for error in (OSError, asyncio.CancelledError):
            with self.subTest(error=error):
                phone = FakePhone(self)
                phone.writers[0].drain.side_effect = error
                with self.assertRaises(error):
                    await phone.send(files)
                self.assertEqual(phone.steps, ['approval', ('stream', 1), (4, 1)])
                phone.writers[0].close.assert_called_once()

    def test_batch_rejects_nonregular_and_normalization_collisions(self):
        first = self.file('Readme')
        folder = self.root / 'subfolder'
        folder.mkdir()
        duplicate = folder / 'README'
        duplicate.touch()
        alias = self.root / 'alias'
        alias.symlink_to(first)
        for invalid in (self.root, duplicate, alias):
            with self.subTest(invalid=invalid.name), self.assertRaisesRegex(ProtocolError, 'file_limit'):
                batch_sources([first, invalid])

    async def test_selected_batch_uses_original_negotiation_and_single_dispatch(self):
        paths = [self.file('a.txt', b'aa'), self.file('b.txt', b'b')]
        target = SimpleNamespace(name='Fixture', peer_id='fixture', interface='lo0',
                                 host='127.0.0.2', port=6543, medium=128)
        link = SimpleNamespace(interface='lo0', address='127.0.0.1',
                               network=ipaddress.ip_network('127.0.0.0/8'))
        engine = Mock(lyra_peers={'fixture': target}, reset=AsyncMock())
        sock = Mock()
        channel = Mock(negotiate=AsyncMock(), open_service=AsyncMock())
        express = Mock(send=AsyncMock(), send_batch=AsyncMock())
        engine_events = Mock()
        for method in ('negotiate', 'open_service'):
            engine_events.attach_mock(getattr(channel, method), method)
        for method in ('send', 'send_batch'):
            engine_events.attach_mock(getattr(express, method), method)
        with (patch('lyra_sender.interfaces', return_value=[link]),
              patch('lyra_sender.lan_socket', return_value=nullcontext(sock)) as lan_socket,
              patch('lyra_sender.Control', return_value='control') as control,
              patch('lyra_sender.Session', return_value=channel) as session_type,
              patch('lyra_sender.Express', return_value=express),
              patch('lyra_sender.build_digest', return_value=b'digest')):
            for count, method in ((1, 'send'), (2, 'send_batch')):
                engine_events.reset_mock()
                session = {}
                await send_selected(engine, session, target, paths[:count], lambda text, _: text)
                self.assertEqual([entry[0] for entry in engine_events.mock_calls],
                                 ['negotiate', 'open_service', method])
                self.assertEqual(channel.negotiate.call_args.args[0], target.medium)
                app_id = os.environ.get('ANDROP_BUNDLE_ID') or 'local.androp.lyra'
                self.assertEqual(channel.open_service.call_args.args[:2], (app_id, b'digest'))
                lan_socket.assert_called_with(link.address, socket.SOCK_DGRAM)
                sock.connect.assert_called_with((target.host, target.port))
                control.assert_called_with(sock)
                session_type.assert_called_with('control')
                total = count + 1
                engine.update.assert_called_with(session, 'complete', count=count, total=total,
                                                 completed=total, files=[])
                engine.reset.assert_awaited_with(session)
