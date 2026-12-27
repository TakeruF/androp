# SPDX-License-Identifier: GPL-3.0-only
"""Exercise multi-file reception with in-memory lanes and a real staging folder."""
import asyncio
import hashlib
import ipaddress
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from lyra_control import ProtocolError, fields, message
from lyra_express import business, choice, chunk, node, number, offset, parse, value
from lyra_incoming_batch import IncomingBatch
from lyra_listen import listen
from lyra_receiver import MAX_BUSINESS, MAX_INVITATION, Inbox, batch_manifest, invitation_fields


TASK = b'fixture-task'
KEY = bytes(16)


def entry(name, size, identity, digest=None):
    metadata = [(1, name), (2, size), (3, identity)]
    if digest is not None:
        metadata.append((4, digest))
    return 5, message(*metadata)


def invitation(*entries):
    return message((1, 1), (3, TASK), *entries)


def start(identity, stream, name, size):
    return choice(3, number(1, stream), offset(2, size), node(5, 4, name), node(5, 5, identity))


class ReceiverTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.saved = []
        self.approve = AsyncMock(return_value=True)
        self.batch = IncomingBatch(self.folder, self.approve, Mock(), Mock(), self.saved)
        self.addCleanup(self.batch.close)
        self.reader = asyncio.StreamReader()
        self.written = []
        self.progress = Mock()
        self.first = entry(b'first.txt', 3, b'first', hashlib.sha256(b'abc').hexdigest().upper().encode())
        self.second = entry(b'empty.bin', 0, b'second', b'')
        self.finish = business(2, 7, message((1, 2), (2, TASK)))

    async def transfer(self, events, blocks=(), *, final_error=None, before_event=None):
        events = iter(events)
        for stream, position, data in blocks:
            self.reader.feed_data(chunk(AESGCM(KEY), position, data, stream))
        self.reader.feed_eof()

        async def receive(expected, timeout=8):
            if before_event:
                await before_event(expected)
            return parse(next(events), expected)

        async def post(raw):
            self.written.append(raw)
            if final_error and self.business_replies()[-1:] == [(8, {1: 2, 3: 0})]:
                raise final_error

        inbox = Inbox(None)
        inbox.lane = SimpleNamespace(event=receive, post=post)
        sock = MagicMock()
        sock.getsockname.return_value = ('127.0.0.1', 1234)
        sock.getpeername.return_value = ('127.0.0.1', 1235)
        server = MagicMock()
        server.__enter__.return_value = sock
        writer = Mock()
        legacy_approve, legacy_save = AsyncMock(), AsyncMock()
        with patch('lyra_receiver.lan_socket', return_value=server), \
             patch('lyra_receiver.secrets.token_bytes', return_value=KEY), \
             patch.object(asyncio.get_running_loop(), 'sock_accept',
                          AsyncMock(return_value=(sock, sock.getpeername()))), \
             patch('lyra_receiver.asyncio.open_connection',
                   AsyncMock(return_value=(self.reader, writer))), \
             patch('lyra_incoming_batch.mark_download'):
            try:
                return await inbox.transfer(sock, legacy_approve, legacy_save, Mock(), self.progress,
                                            batch=self.batch)
            finally:
                self.batch.close()
                legacy_approve.assert_not_awaited()
                legacy_save.assert_not_awaited()

    def business_replies(self):
        replies = []
        for raw in self.written:
            if int.from_bytes(raw[8:10], 'big') == 2:
                reply = fields(value(parse(raw, 2), 1, 5))
                replies.append((reply[1], fields(reply[2])))
        return replies

    def valid_events(self):
        return [business(1, 1, invitation(self.first, self.second)),
                start(b'second', 17, b'empty.bin', 0),
                start(b'first', 4, b'first.txt', 3), self.finish]

    async def request(self, kind, body, piece):
        payload = message((1, kind), (2, body))
        rows = [choice(2, number(0, 9), node(5, 1, payload[k:k + piece]), node(1, 2, bytes([k + piece < len(payload)])))
                for k in range(0, len(payload), piece)]
        inbox = Inbox(None)
        inbox.lane = SimpleNamespace(event=AsyncMock(side_effect=[parse(row, 2) for row in rows]))
        return await inbox.request(kind)

    async def test_previews_sent_to_a_mac_fit_but_stay_bounded(self):
        # MiShare T1/l.java: up to three previews (field 8) and the first one again.
        def offer(size):
            files = [message((1, b'photo%d.png' % n), (2, 5), (3, b'%d' % n), (8, bytes(size)), (9, 1)) for n in range(3)]
            return message((1, 1), (3, TASK), (4, bytes(size)), *((5, file) for file in files))
        for piece in (61440, 8000):
            with self.subTest(piece=piece):
                files, total = batch_manifest(await self.request(1, offer(1_500_000), piece))
                self.assertEqual((len(files), total), (3, 15))
                with self.assertRaisesRegex(ProtocolError, 'multipart'):
                    await self.request(1, offer(MAX_INVITATION // 4), piece)
        # No other message became larger.
        with self.assertRaisesRegex(ProtocolError, 'multipart'):
            await self.request(7, message((2, bytes(MAX_BUSINESS))), 61440)

    def test_repeated_file_entries_only_in_invitation(self):
        rows = [entry(b'a.txt', 0, str(n).encode()) for n in range(256)]
        data = invitation(*rows)
        files, total = batch_manifest(invitation_fields(data))
        self.assertEqual((len(files), total), (256, 0))
        with self.assertRaisesRegex(ProtocolError, 'bad_tag'):
            fields(data)
        for body in (invitation(*rows, self.first), data + message((3, TASK)),
                     data + message((5, 1)), data[:-1]):
            with self.assertRaises(ProtocolError):
                invitation_fields(body)
        for rows in ((self.first, self.first),
                     (entry(b'a', sys.maxsize, b'1'), entry(b'b', 1, b'2')),
                     (self.first, entry(b'b', 1, b'2', b'bad-digest')),
                     (self.first, entry(b'../b', 1, b'2'))):
            with self.assertRaises(ValueError):
                batch_manifest(invitation_fields(invitation(*rows)))

    async def test_out_of_order_with_empty_file_and_existing_name(self):
        existing = self.folder / 'first.txt'
        existing.write_bytes(b'keep')
        reads = 0

        async def before_event(expected):
            nonlocal reads
            reads += 1
            if reads == 4:
                self.assertEqual(expected, 2)
                self.assertEqual([p for p in self.folder.iterdir() if not p.name.startswith('.')],
                                 [existing])
                self.assertEqual(self.saved, [])

        self.assertTrue(await self.transfer(self.valid_events(),
                        [(17, 0, b''), (4, 0, b'a'), (4, 1, b'bc'), (4, 3, b'')],
                        before_event=before_event))
        self.approve.assert_awaited_once_with('first.txt', 3, count=2)
        self.assertEqual(self.progress.call_args.args, (3, 3))
        self.assertEqual(self.business_replies(), [(2, {1: 1, 3: 0}), (8, {1: 2, 3: 0})])
        self.assertEqual([record['bytes'] for record in self.saved], [3, 0])
        self.assertEqual({p.name: p.read_bytes() for p in self.folder.iterdir()},
                         {'first.txt': b'keep', 'first (1).txt': b'abc', 'empty.bin': b''})

    async def test_decline_once_without_staging(self):
        self.approve.return_value = False
        self.assertFalse(await self.transfer(self.valid_events()))
        self.approve.assert_awaited_once_with('first.txt', 3, count=2)
        self.assertEqual(self.business_replies(), [(2, {1: 1, 3: 1})])
        self.assertEqual(list(self.folder.iterdir()), [])

    async def test_bad_second_identity_stream_name_or_size(self):
        for row in (start(b'second', 4, b'empty.bin', 0), start(b'first', 17, b'first.txt', 3),
                    start(b'unknown', 17, b'empty.bin', 0), start(b'second', 17, b'wrong.bin', 0),
                    start(b'second', 17, b'empty.bin', 1)):
            with self.subTest(row=row):
                self.reader = asyncio.StreamReader()
                self.written.clear()
                self.batch.paths.clear()
                with self.assertRaisesRegex(ProtocolError, 'stream_manifest'):
                    await self.transfer([self.valid_events()[0], start(b'first', 4, b'first.txt', 3), row],
                                        [(4, 0, b'abc'), (4, 3, b'')])
                self.assertFalse(self.saved)
                self.assertEqual(list(self.folder.iterdir()), [])

    async def test_bad_digest_leaves_no_files(self):
        with self.assertRaisesRegex(ProtocolError, 'digest'):
            await self.transfer(self.valid_events(), [(17, 0, b''), (4, 0, b'xyz'), (4, 3, b'')])
        self.assertEqual(self.business_replies(), [(2, {1: 1, 3: 0})])
        self.assertEqual(list(self.folder.iterdir()), [])

    async def test_wrong_completion_task_leaves_no_files(self):
        events = self.valid_events()[:-1] + [business(2, 7, message((1, 2), (2, b'other')))]
        with self.assertRaisesRegex(ProtocolError, 'task_id'):
            await self.transfer(events, [(17, 0, b''), (4, 0, b'abc'), (4, 3, b'')])
        self.assertEqual(self.business_replies(), [(2, {1: 1, 3: 0})])
        self.assertEqual(list(self.folder.iterdir()), [])

    async def test_readback_validation_precedes_all_publication(self):
        async def before_event(expected):
            if len(self.batch.paths) == 2:
                self.assertEqual(expected, 2)
                self.batch.paths[b'first'].write_bytes(b'xyz')

        with self.assertRaisesRegex(ProtocolError, 'saved_digest'):
            await self.transfer(self.valid_events(), [(17, 0, b''), (4, 0, b'abc'), (4, 3, b'')],
                                before_event=before_event)
        self.assertEqual(list(self.folder.iterdir()), [])

    async def test_cancellation_before_receipt_cleans_all_staging(self):
        async def before_event(expected):
            if len(self.batch.paths) == 2:
                raise asyncio.CancelledError

        with self.assertRaises(asyncio.CancelledError):
            await self.transfer(self.valid_events(), [(17, 0, b''), (4, 0, b'abc'), (4, 3, b'')],
                                before_event=before_event)
        self.assertEqual(list(self.folder.iterdir()), [])

    async def test_publication_failure_rolls_back(self):
        import os

        link = os.link

        def fail_second(source, final):
            if final.name == 'empty.bin':
                raise OSError('simulated write failure')
            link(source, final)

        with patch('lyra_incoming_batch.os.link', side_effect=fail_second):
            with self.assertRaises(OSError):
                await self.transfer(self.valid_events(), [(17, 0, b''), (4, 0, b'abc'), (4, 3, b'')])
        self.assertEqual(self.saved, [])
        self.assertEqual(list(self.folder.iterdir()), [])

    async def test_lost_completion_reply_keeps_published_files(self):
        with self.assertRaises(ConnectionError):
            await self.transfer(self.valid_events(), [(17, 0, b''), (4, 0, b'abc'), (4, 3, b'')],
                                final_error=ConnectionError('receipt lost'))
        self.assertTrue(self.batch.committed)
        self.assertEqual({p.name: p.read_bytes() for p in self.folder.iterdir()},
                         {'first.txt': b'abc', 'empty.bin': b''})

    async def test_listener_reports_real_batch_after_lost_reply(self):
        engine = SimpleNamespace(lyra_name='Mac', lyra_ident=b'ABCD', trusted_only=False, destination=str(self.folder),
                                 busy=False, lyra_listener=asyncio.current_task(), session=None,
                                 read_state=Mock(), approve_receive=AsyncMock(return_value=True),
                                 update=Mock(), complete_received_files=Mock(), reset=AsyncMock())
        link = SimpleNamespace(interface='en0', address='192.168.0.3',
                               network=ipaddress.ip_network('192.168.0.0/24'))
        listener_socket = MagicMock()
        listener_socket.__enter__.return_value.getsockname.return_value = (link.address, 1234)

        async def receive(_approve, _save, _stage, _progress, *, batch):
            files, total = batch_manifest(invitation_fields(invitation(self.first, self.second)))
            self.assertTrue(await batch.approve(files, total))
            for identity, data in ((b'first', b'abc'), (b'second', b'')):
                with batch.open(identity) as output:
                    await batch.write(output, data)
            await batch.commit(files, {b'first': hashlib.sha256(b'abc').hexdigest(),
                                       b'second': hashlib.sha256(b'').hexdigest()})
            raise ConnectionError('receipt lost')

        with patch('lyra_listen.interfaces', return_value=[link]), patch('lyra_listen.announce'), \
             patch('lyra_listen.eligible', return_value=True), \
             patch('lyra_listen.lan_socket', return_value=listener_socket), \
             patch.object(asyncio.get_running_loop(), 'sock_recvfrom',
                          AsyncMock(return_value=(b'fixture', ('192.168.0.4', 1234)))), \
             patch('lyra_listen.Control', return_value=SimpleNamespace(input=AsyncMock())), \
             patch('lyra_listen.Receiver', return_value=SimpleNamespace(accept_service=AsyncMock())), \
             patch('lyra_listen.Inbox', return_value=SimpleNamespace(receive=receive)), \
             patch('lyra_incoming_batch.mark_download'):
            await listen(engine, Mock(), lambda en, _zh: en)
        engine.approve_receive.assert_awaited_once_with(engine.session,
            {'fileName': 'first.txt', 'totalSize': 3, 'fileCount': 2}, validated_files=(('first.txt', 3), ('empty.bin', 0)))
        self.assertEqual(engine.session['count'], 2)
        engine.complete_received_files.assert_called_once()
        session, files, count, total = engine.complete_received_files.call_args.args
        self.assertIs(session, engine.session)
        self.assertEqual((count, total), (2, 3))
        self.assertEqual({Path(item['path']).name: item['bytes'] for item in files},
                         {'first.txt': 3, 'empty.bin': 0})
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ['empty.bin', 'first.txt'])
        engine.reset.assert_awaited_once_with(engine.session)
