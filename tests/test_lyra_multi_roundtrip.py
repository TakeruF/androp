# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the Lyra offer-to-completion exchange without network sockets.

This joins the production transfer logic after its differing session setup; it
is not an interoperability test with a phone.
"""
import asyncio
import hashlib
import ipaddress
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from lyra_control import fields
from lyra_express import Express, parse, value
from lyra_receiver import Inbox
from lyra_incoming_batch import IncomingBatch
from lyra_sender import send_selected


def protobuf_items(data):
    """Read wire fields while retaining repeated values, for assertions only."""
    pos = 0

    def integer():
        nonlocal pos
        result = 0
        for shift in range(0, 70, 7):
            octet = data[pos]
            pos += 1
            result |= (octet & 127) << shift
            if not octet & 128:
                return result
        raise AssertionError('invalid varint in outgoing message')

    result = []
    while pos < len(data):
        tag, wire = divmod(integer(), 8)
        if wire == 0:
            item = integer()
        elif wire == 2:
            size = integer()
            item = data[pos:pos + size]
            assert len(item) == size
            pos += size
        else:
            raise AssertionError('unexpected wire type')
        result.append((tag, item))
    return result


class MemoryWriter:
    def __init__(self, reader):
        self.reader = reader
        self.closed = False
        self.writes = 0

    def write(self, data):
        self.writes += 1
        self.reader.feed_data(data)

    async def drain(self):
        await asyncio.sleep(0)

    def close(self):
        if not self.closed:
            self.closed = True
            self.reader.feed_eof()


class MemoryServer:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def listen(self, *_):
        pass

    def getsockname(self):
        return ('192.168.10.1', 12345)

    def connect(self, *_):
        pass

    def getpeername(self):
        return ('192.168.10.2', 12345)


class TransferBridge:
    def __init__(self):
        self.to_sender = asyncio.Queue()
        self.to_receiver = asyncio.Queue()
        self.connections = asyncio.Queue()
        self.sent = []
        self.received = []
        self.timeline = []
        self.writers = []
        self.sock = MemoryServer()

    async def sender_event(self, kind, timeout=8):
        return parse(await self.to_sender.get(), kind)

    async def receiver_event(self, kind, timeout=8):
        return parse(await self.to_receiver.get(), kind)

    async def sender_post(self, data):
        self.sent.append(data)
        self.timeline.append(('sender', data))
        await self.to_receiver.put(data)

    async def receiver_post(self, data):
        self.received.append(data)
        self.timeline.append(('receiver', data))
        await self.to_sender.put(data)

    async def sender_start(self):
        hello = await self.sender_event(1)
        return AESGCM(value(hello, 4, 5)), value(hello, 5, 1)[0], value(hello, 3, 3)

    async def open_connection(self, *args, **kwargs):
        if 'sock' in kwargs:
            return kwargs['sock']
        reader = asyncio.StreamReader()
        writer = MemoryWriter(reader)
        self.writers.append(writer)
        # The receiver uses the accepted object only to obtain a reader/writer.
        await self.connections.put((reader, MemoryWriter(asyncio.StreamReader())))
        return asyncio.StreamReader(), writer

    async def accept(self, _server):
        return await self.connections.get(), self.sock.getpeername()

    @contextmanager
    def socket(self, *_args, **_kwargs):
        yield self.sock


class LyraMultiRoundtripTests(unittest.IsolatedAsyncioTestCase):
    async def run_transfer(self, fixtures, accepted=True):
        bridge = TransferBridge()
        inbox = Inbox(None)
        inbox.lane = SimpleNamespace(event=bridge.receiver_event, post=bridge.receiver_post)
        async def decide(*_args, **_kwargs):
            bridge.timeline.append(('approval', b''))
            return accepted

        approval = AsyncMock(side_effect=decide)
        saved = {}
        finished = []
        async def save(name, data, digest):
            saved.setdefault(name, bytearray())
            if data is None:
                self.assertEqual(digest, hashlib.sha256(saved[name]).hexdigest())
                finished.append(name)
            else:
                saved[name].extend(data)

        engine = Mock()
        engine.start_outgoing.return_value = True
        engine.reset = AsyncMock()
        target = SimpleNamespace(name='Test phone', peer_id='test-phone', interface='en0',
                                 host='192.168.10.2', port=12345, medium=128)
        engine.lyra_peers = {target.peer_id: (target,)}
        link = SimpleNamespace(interface='en0', address='192.168.10.1',
                               network=ipaddress.ip_network('192.168.10.0/24'))
        sender_session = {}
        channel = SimpleNamespace(control=SimpleNamespace(sock=bridge.sock, unacked={}),
                                  negotiate=AsyncMock(), open_service=AsyncMock())
        loop = asyncio.get_running_loop()

        async def send(paths):
            await send_selected(engine, sender_session, target, paths, lambda en, _zh: en)
            failures = [call.kwargs.get('detail') for call in engine.update.call_args_list
                        if call.args[1] == 'failed']
            if failures and accepted:
                self.fail(f'sender failed before transfer completed: {failures}')

        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / 'received'
            destination.mkdir()
            records = []
            batch = IncomingBatch(destination, approval, Mock(), Mock(), records)
            commit = batch.commit

            async def record_commit(files, digests):
                await commit(files, digests)
                bridge.timeline.append(('commit', b''))

            batch.commit = record_commit
            paths = []
            for name, data in fixtures.items():
                path = Path(folder) / name
                path.write_bytes(data)
                paths.append(path)
            with patch('lyra_sender.interfaces', return_value=[link]), \
                 patch('lyra_sender.lan_socket', bridge.socket), \
                 patch('lyra_sender.Session', return_value=channel), \
                 patch('lyra_receiver.lan_socket', bridge.socket), \
                 patch.object(Express, 'start', new=lambda _self: bridge.sender_start()), \
                 patch.object(Express, 'event', new=lambda _self, kind, timeout=8: bridge.sender_event(kind, timeout)), \
                 patch.object(Express, 'post', new=lambda _self, data: bridge.sender_post(data)), \
                 patch.object(loop, 'sock_accept', new=bridge.accept), \
                 patch('asyncio.open_connection', new=bridge.open_connection), \
                 patch('lyra_incoming_batch.mark_download'):
                async with asyncio.timeout(10):
                    sender_result, receiver_result = await asyncio.gather(
                        send(paths),
                        inbox.transfer(bridge.sock, approval, save, Mock(), Mock(), batch=batch))
                for record in records:
                    name = Path(record['path']).name
                    saved[name] = Path(record['path']).read_bytes()
                    self.assertEqual(record['bytes'], len(saved[name]))
                    self.assertEqual(record['sha256'], hashlib.sha256(saved[name]).hexdigest())
                    finished.append(name)
            batch.close()
        self.assertIsNone(sender_result)
        self.assertEqual(receiver_result, accepted)
        states = [call.args[1] for call in engine.update.call_args_list]
        approval.assert_awaited_once()
        if accepted:
            self.assertIn('complete', states)
            self.assertNotIn('failed', states)
            self.assertEqual({k: bytes(v) for k, v in saved.items()}, fixtures)
            self.assertCountEqual(finished, fixtures)
        else:
            self.assertIn('failed', states)
            self.assertNotIn('complete', states)
            self.assertFalse(saved)
            self.assertFalse(finished)
            self.assertTrue(all(writer.writes == 0 for writer in bridge.writers))
        engine.reset.assert_awaited_once()
        return bridge, approval

    async def test_single_file_baseline(self):
        await self.run_transfer({'one.txt': b'one'})

    async def assert_multiple_transfer(self, fixtures):
        bridge, approval = await self.run_transfer(fixtures)
        _name, total = approval.await_args.args
        self.assertEqual(approval.await_args.kwargs['count'], len(fixtures))
        self.assertEqual(total, sum(map(len, fixtures.values())))
        requests = []
        streams = []
        parts = bytearray()
        for raw in bridge.sent:
            branch = int.from_bytes(raw[8:10], 'big')
            row = parse(raw, branch)
            if branch == 2:
                parts.extend(value(row, 1, 5))
                if value(row, 2, 1) == b'\0':
                    env = fields(bytes(parts), limit=1024**2)
                    requests.append((env[1], env[2]))
                    parts.clear()
            elif branch == 3:
                streams.append((value(row, 1, 3), value(row, 5, 5)))
        self.assertFalse(parts)
        self.assertEqual([kind for kind, _ in requests], [1, 7])
        invitation = protobuf_items(requests[0][1])
        entries = [fields(item) for tag, item in invitation if tag == 5]
        self.assertEqual(len(entries), len(fixtures))
        self.assertEqual({entry[1].decode(): entry[2] for entry in entries},
                         {name: len(data) for name, data in fixtures.items()})
        ids = {entry[3] for entry in entries}
        self.assertEqual(len(ids), len(fixtures))
        self.assertEqual(len(streams), len(fixtures))
        self.assertEqual(len({stream for stream, _ in streams}), len(fixtures))
        self.assertEqual({identity for _, identity in streams}, ids)
        task = next(item for tag, item in invitation if tag == 3)
        self.assertEqual(fields(requests[1][1])[2], task)
        replies = []
        for raw in bridge.received:
            branch = int.from_bytes(raw[8:10], 'big')
            if branch == 2:
                replies.append(fields(value(parse(raw, 2), 1, 5))[1])
        self.assertEqual(replies, [2, 8])

        # The final request follows every per-stream completion, and the
        # final response follows the request. No second invitation is sent.
        timeline = []
        pending = bytearray()
        for side, raw in bridge.timeline:
            if side in ('approval', 'commit'):
                timeline.append((side, None, None))
                continue
            branch = int.from_bytes(raw[8:10], 'big')
            kind = None
            if branch == 2:
                row = parse(raw, 2)
                pending.extend(value(row, 1, 5))
                if value(row, 2, 1) == b'\0':
                    kind = fields(bytes(pending), limit=1024**2)[1]
                    pending.clear()
            timeline.append((side, branch, kind))
        finish_at = timeline.index(('sender', 2, 7))
        response_at = timeline.index(('receiver', 2, 8))
        completed = [index for index, item in enumerate(timeline)
                     if item[:2] == ('receiver', 5)]
        self.assertEqual(len(completed), len(fixtures))
        self.assertTrue(all(index < finish_at for index in completed))
        approval_at = timeline.index(('approval', None, None))
        accepted_at = timeline.index(('receiver', 2, 2))
        first_stream = timeline.index(('sender', 3, None))
        commit_at = timeline.index(('commit', None, None))
        self.assertLess(approval_at, accepted_at)
        self.assertLess(accepted_at, first_stream)
        self.assertLess(finish_at, commit_at)
        self.assertLess(commit_at, response_at)
        self.assertEqual(timeline.count(('commit', None, None)), 1)

    async def test_two_files(self):
        await self.assert_multiple_transfer({'one.txt': b'one', 'empty.bin': b''})

    async def test_multiple_files_share_offer_and_completion(self):
        await self.assert_multiple_transfer({'first.txt': b'hello', 'empty.bin': b'',
                                             '日本語.dat': bytes(range(256)) * 1100})

    async def test_maximum_256_files(self):
        await self.assert_multiple_transfer({f'file-{i:03}.bin': bytes([i]) for i in range(256)})

    async def test_declining_batch_transfers_no_content(self):
        bridge, _ = await self.run_transfer({'one.txt': b'one', 'two.txt': b'two'}, accepted=False)
        self.assertEqual([int.from_bytes(raw[8:10], 'big') for raw in bridge.sent], [2])
