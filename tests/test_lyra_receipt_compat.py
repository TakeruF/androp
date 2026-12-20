# SPDX-License-Identifier: GPL-3.0-only
"""File receipts on in-memory Lyra channels. All files and decisions are synthetic.

classes.dex sites in package_history.py's samples, in release order:
4.0.3/4.0.7/4.1.1 increment the direct sender's counter at 1ea982/49024e/148d4e.
The two builders call the same job getter before setJobId and setTaskId
(4.0.7: 490ba2, 4912ba). In 4.13.7/5.4.4/5.5.0 the same ID field feeds
both builders at 1f3dce+1f4484, 1c947e+1c9b74 and 1ce1e2+1ce8d8.
The envelope builder sets tag and body, then builds without setting version
at 47ad20/4705c4/49a638/4ae684/1b8364/1bcb20. See also receive.md and
HyperClix's mishare.rs and features/mishare/{express,receive}.rs.
"""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'Sources'), str(ROOT / 'scripts/research/xiaomi-lyra-route')]
try:
    import engine
    import lyra_receive as rx
    import lyra_transfer as tx
    from lyra_channel import LyraChannel, fields, pb
    from xiaomi_fixture import CONTENT, SMALL
finally:
    del sys.path[:2]

if __package__:
    from .test_lyra_channel import pair
else:
    from test_lyra_channel import pair


def packet(envelope):
    return tx.frame(2, tx.integer(0, 2), tx.node(5, 1, envelope), tx.node(1, 2, b'\0'))


def completion(request, job=None, version=None):
    return pb((1, 7), (2, pb((1, request), (2, job))), (3, version))


class Correlation(unittest.TestCase):
    def test_no_job_only_fallback_or_unrelated_id(self):
        job = SMALL.job.encode()
        offer = tx._Message(fields(SMALL.offer))
        for wire in (completion(43, job), completion(43), completion(41, job),
                     completion(99, job), completion(43, job, 1)):
            with self.subTest(wire=wire):
                self.assertIsNone(rx._completion_id(offer, tx._Message(fields(wire))))
        for wire in (completion(42, b'wrong'), completion(0, job), completion(1 << 31, job),
                     completion(None, job), completion(b'42', job), completion(42, 1),
                     bytes.fromhex('0807'), bytes.fromhex('08071204082a082a')):
            with self.subTest(wire=wire), self.assertRaises(ValueError):
                rx._completion_id(offer, tx._Message(fields(wire)))

    def test_max_request_id_and_no_wrap(self):
        sample = replace(SMALL, request=(1 << 31) - 1)
        offer = tx._Message(fields(sample.offer))
        self.assertEqual(rx._completion_id(offer, tx._Message(fields(sample.complete))), sample.request)
        self.assertIsNone(rx._completion_id(offer, tx._Message(fields(completion(1, sample.job.encode())))))


class Receipts(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.object(engine, 'emit'))
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.saved = []
        self.job = SMALL.job.encode()
        self.key = AESGCM.generate_key(128)
        self.cipher = AESGCM(self.key)
        self.reader = asyncio.StreamReader()
        self.model = engine.Engine()
        self.model.destination = str(self.folder)
        self.session = dict(id='fixture', direction='receive', protocol='lyra', central='')
        self.model.session = self.session
        self.stage = tx.Stages(self.session)
        self.checks = []

    async def verify(self):
        self.assertIs(self.model.session, self.session)
        self.checks.append(self.stage.step)
        if self.session.get('cancel_requested'):
            raise asyncio.CancelledError

    @asynccontextmanager
    async def channels(self):
        left, right = pair()
        async with asyncio.timeout(3):
            phone, mac = await asyncio.gather(LyraChannel.open(left), LyraChannel.accept(right))
            async with tx.control(mac) as incoming:
                task = asyncio.create_task(rx.receive_files(
                    self.model, self.session, incoming, self.reader, self.cipher,
                    self.stage, self.saved, self.verify))
                try:
                    yield phone, mac, task
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

    async def decide(self, task, accept):
        while not self.model.decisions:
            if task.done():
                await task
                self.fail('missing offer')
            await asyncio.sleep(0)
        self.assertEqual(self.session['state'], 'request')
        self.assertFalse(self.saved)
        self.assertFalse(list(self.folder.iterdir()))
        await self.model.command(dict(command='decision', id=self.session['id'], accept=accept))

    @asynccontextmanager
    async def offered(self, sample=SMALL, version=None, *, accept=True, second=False):
        offer = sample.offer + pb((3, version))
        if second:
            empty = pb((1, b'empty.txt'), (3, b'empty'))
            offer = pb((1, 1), (2, fields(sample.offer)[2] + pb((5, empty))))
        async with self.channels() as (sender, _, task), tx.control(sender) as phone:
            await phone.send(packet(offer))
            await self.decide(task, accept)
            self.assertEqual(await phone.message(2), {1: sample.request, 3: int(not accept)})
            yield phone, task

    async def file(self, phone, index=1, *, pending=None, content=CONTENT):
        tag = SMALL.file_id.encode() if index == 1 else b'empty'
        await phone.send(tx.frame(3, tx.integer(1, index), tx.length(2, len(content)), tx.node(5, 5, tag)))
        self.assertEqual(tx.number(await phone.receive(4), 1), index)
        if pending is not None:
            await phone.send(packet(pending))
            await asyncio.sleep(0)
            self.assertFalse(self.saved)
        if content:
            self.reader.feed_data(tx.encode_chunk(self.cipher, index, 0, content))
        self.reader.feed_data(tx.encode_chunk(self.cipher, index, len(content), b''))

    async def finish(self, phone, task, request=SMALL.request):
        self.assertEqual(await phone.message(8), {1: request})
        self.assertEqual((self.folder / SMALL.filename).read_bytes(), CONTENT)
        await task
        self.assertEqual(self.checks, ['approval', 'receipt'])
        self.assertEqual(len(self.saved), self.session['count'])

    async def test_stock_id_and_job_while_saving(self):
        async with self.offered() as (phone, task):
            await self.file(phone, pending=SMALL.complete)
            await phone.receive(5)
            await self.finish(phone, task)

    async def test_stale_onehop_completion_then_correct_request(self):
        # receive.md, OneHop sequence 0s1s2swc. Only the original ID gets a reply.
        async with self.offered(replace(SMALL, request=45)) as (phone, task):
            await self.file(phone)
            await phone.receive(5)
            await phone.send(packet(completion(46, self.job)))
            await phone.send(packet(completion(45, self.job)))
            await self.finish(phone, task, 45)

    async def test_complete_between_files_waits_for_last_verified_save(self):
        async with self.offered(second=True) as (phone, task):
            await self.file(phone)
            await phone.receive(5)
            await phone.send(packet(SMALL.complete))
            await self.file(phone, 2, content=b'')
            await phone.receive(5)
            await self.finish(phone, task)
            self.assertEqual((self.folder / 'empty.txt').read_bytes(), b'')

    async def test_legacy_task_id_uses_next_request(self):
        async with self.offered(replace(SMALL, request=1)) as (phone, task):
            await self.file(phone)
            await phone.receive(5)
            await phone.send(packet(completion(2, self.job)))
            await self.finish(phone, task, 2)

    async def test_version_one_sequential_request(self):
        async with self.offered(version=1) as (phone, task):
            await self.file(phone)
            await phone.receive(5)
            await phone.send(packet(completion(43, self.job, 1)))
            await self.finish(phone, task, 43)

    async def test_matching_id_only(self):
        async with self.offered() as (phone, task):
            await self.file(phone)
            await phone.receive(5)
            await phone.send(packet(SMALL.message(7)))
            await self.finish(phone, task)

    async def test_tag_only_after_last_stream(self):
        async with self.offered(version=1) as (phone, task):
            await self.file(phone)
            await phone.receive(5)
            await phone.send(packet(bytes.fromhex('0807')))
            await self.finish(phone, task)

    async def test_decline_never_reaches_stream_or_receipt(self):
        async with self.offered(accept=False) as (_, task):
            with self.assertRaises(tx.Declined):
                await task
        self.assertFalse(self.checks)
        self.assertFalse(list(self.folder.iterdir()))

    async def test_too_early_before_first_stream(self):
        async with self.offered() as (phone, task):
            await phone.send(packet(SMALL.complete))
            with self.assertRaises(ValueError):
                await task
        self.assertFalse(list(self.folder.iterdir()))

    async def test_digest_failure_despite_pending_completion(self):
        async with self.offered() as (phone, task):
            await self.file(phone, pending=SMALL.complete, content=bytes(len(CONTENT)))
            with self.assertRaises(ValueError):
                await task
        self.assertFalse(list(self.folder.iterdir()))

    async def test_wrong_job_or_missing_id_never_publishes(self):
        for wire in (completion(42, b'wrong'), completion(None, self.job), bytes.fromhex('0807')):
            with self.subTest(wire=wire):
                async with self.offered() as (phone, task):
                    await self.file(phone)
                    await phone.receive(5)
                    await phone.send(packet(wire))
                    with self.assertRaises(ValueError):
                        await task
                self.assertFalse(self.saved)
                self.assertFalse(list(self.folder.iterdir()))

    async def test_cancel_after_stale_or_queued_valid_completion(self):
        for wire in (completion(99, self.job), SMALL.complete):
            with self.subTest(wire=wire):
                async with self.offered() as (phone, task):
                    await self.file(phone)
                    await phone.receive(5)
                    await phone.send(packet(wire))
                    await phone.send(packet(SMALL.cancel[0]))
                    with self.assertRaises(tx.Declined):
                        await task
                self.assertFalse(self.saved)
                self.assertFalse(list(self.folder.iterdir()))

    async def test_duplicate_completion_has_only_one_publication_and_response(self):
        async with self.offered() as (phone, task):
            await self.file(phone)
            await phone.receive(5)
            await phone.send(packet(SMALL.complete))
            await phone.send(packet(SMALL.complete))
            await self.finish(phone, task)
            self.assertFalse(await phone.ready())
            self.assertEqual(len(list(self.folder.iterdir())), 1)

    async def test_cancel_while_final_verification_is_pending(self):
        verify = self.verify

        async def interrupted():
            await verify()
            if self.stage.step == 'receipt':
                await phone.send(packet(SMALL.cancel[0]))
                await asyncio.sleep(0)

        self.verify = interrupted
        async with self.offered() as (phone, task):
            await self.file(phone)
            await phone.receive(5)
            await phone.send(packet(SMALL.complete))
            with self.assertRaises(tx.Declined):
                await task
            self.assertFalse(await phone.ready())
        self.assertFalse(list(self.folder.iterdir()))

    async def test_truncated_file_cannot_be_completed_by_control_alone(self):
        async with self.offered() as (phone, task):
            await phone.send(tx.frame(3, tx.integer(1, 1), tx.length(2, len(CONTENT)),
                                      tx.node(5, 5, SMALL.file_id.encode())))
            await phone.receive(4)
            await phone.send(packet(SMALL.complete))
            self.reader.feed_data(tx.encode_chunk(self.cipher, 1, 0, CONTENT))
            self.reader.feed_eof()  # All bytes but no authenticated terminator.
            with self.assertRaises(asyncio.IncompleteReadError):
                await task
            self.assertFalse(await phone.ready())
        self.assertFalse(list(self.folder.iterdir()))

    async def test_revoked_before_publish(self):
        async with self.offered() as (phone, task):
            await self.file(phone)
            await phone.receive(5)
            self.session['cancel_requested'] = True
            await phone.send(packet(SMALL.complete))
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertFalse(list(self.folder.iterdir()))

    async def outgoing(self, *, action=None, version=None, native_approval=False,
                       early=False, reply_id=1, error=None, abort=False, order=None):
        # Both ends run the real transfer path. Re-encode receiver envelopes
        # to exercise the two wire dialects, leaving its decision untouched.
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / SMALL.filename
        path.write_bytes(CONTENT)
        source = tx.sources([path])
        session = dict(id='out', direction='send', protocol='lyra')
        target = SimpleNamespace(host='memory', interface='memory', scope=0)
        lane = SimpleNamespace(write=self.reader.feed_data, drain=AsyncMock(), close=Mock())
        async with self.channels() as (sender, receiver, receiving):
            send = receiver.send
            if order is not None:
                request = sender.send

                async def record(raw):
                    branch, data = tx.parse_frame(raw)
                    if branch == 2 and fields(tx.value(data, 1))[1] == 7:
                        order.append('request')
                    await request(raw)

                sender.send = record

            async def respond(raw):
                branch, data = tx.parse_frame(raw)
                if branch == 2:
                    envelope = fields(tx.value(data, 1))
                    tag, body = envelope[1], envelope[2]
                    if tag == 8:
                        self.assertEqual((self.folder / path.name).read_bytes(), CONTENT)
                        if early:
                            return
                        body = pb((1, reply_id), (3, action))
                    wire_version = None if tag == 2 and native_approval else version
                    raw = packet(pb((1, tag), (2, body), (3, wire_version)))
                await send(raw)
                if early and branch == 5:
                    if abort:
                        self.session['cancel_requested'] = True
                    if order is not None:
                        order.append('early receipt')
                    await send(packet(bytes.fromhex('080812020801')))

            receiver.send = respond
            await receiver.send(tx.frame(1, tx.integer(3, 12345), tx.node(5, 4, self.key),
                                         tx.node(1, 5, b'\1')))
            with patch.object(tx, 'open_stream', new=AsyncMock(return_value=lane)):
                sending = asyncio.create_task(tx.send_files(
                    engine.Engine(), session, target, sender, source, tx.Stages(session)))
                try:
                    await self.decide(receiving, True)
                    if error:
                        with self.assertRaises(error):
                            await sending
                        self.assertNotEqual(session['state'], 'complete')
                        if abort:
                            self.assertFalse(self.saved)
                            self.assertFalse((self.folder / path.name).exists())
                    else:
                        await asyncio.gather(sending, receiving)
                        self.assertEqual(session['state'], 'complete')
                finally:
                    sending.cancel()
                    await asyncio.gather(sending, return_exceptions=True)
            lane.close.assert_called_once()

    async def test_native_normal_file_ack(self):
        await self.outgoing()

    async def test_explicit_empty_action(self):
        await self.outgoing(action=b'')

    async def test_hyperclix_file_ack(self):
        await self.outgoing(version=1, action=b'wifi')

    async def test_stock_wifi_operation_does_not_acknowledge_files(self):
        await self.outgoing(action=b'wifi', error=ValueError)

    async def test_wifi_cannot_switch_to_version_one_at_the_receipt(self):
        await self.outgoing(native_approval=True, action=b'wifi', version=1, error=ValueError)

    async def test_wrong_receipt_id(self):
        await self.outgoing(reply_id=2, error=ValueError)

    async def test_no_id_in_file_ack(self):
        await self.outgoing(reply_id=None, error=ValueError)

    async def test_other_action(self):
        await self.outgoing(version=1, action=b'other', error=ValueError)

    async def test_receipt_already_queued_before_completion_request(self):
        await self.outgoing(early=True, error=ValueError)

    async def test_no_completion_on_delayed_read_after_receiver_aborts(self):
        make_pair = pair
        order = []

        def delayed_pair():
            sender, receiver = make_pair()
            read, write = sender.receive, receiver.send
            receipt = None

            async def enqueue(raw):
                nonlocal receipt
                if order == ['early receipt']:
                    receipt = raw
                await write(raw)

            async def dequeue():
                raw = await read()
                if raw is receipt:
                    order.append('dequeued')
                    if turns == 'event':
                        release = asyncio.Event()
                        asyncio.get_running_loop().call_soon(release.set)
                        await release.wait()
                    else:
                        for _ in range(turns):
                            await asyncio.sleep(0)
                    order.append('returned')
                return raw

            sender.receive, receiver.send = dequeue, enqueue
            return sender, receiver

        for turns in (0, 1, 17, 'event'):
            with self.subTest(turns=turns), patch.object(sys.modules[__name__], 'pair', delayed_pair):
                order.clear()
                self.session.pop('cancel_requested', None)
                await self.outgoing(early=True, abort=True, order=order, error=ValueError)
                self.assertEqual(order, ['early receipt', 'dequeued', 'returned'])

    async def test_ordinary_sender_reports_failure_without_publication(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / SMALL.filename
        path.write_bytes(CONTENT)
        model = engine.Engine()
        session = dict(id='out', direction='send')
        target = SimpleNamespace(name='Fixture', handle='memory', host='memory',
                                 port=12345, interface='memory', scope=0)
        lane = SimpleNamespace(write=self.reader.feed_data, drain=AsyncMock(), close=Mock())
        left, right = pair()
        left.close = Mock()
        with (patch.object(tx.LyraKCP, 'connect', new=AsyncMock(return_value=left)),
              patch.object(tx, 'open_stream', new=AsyncMock(return_value=lane)),
              patch.object(tx, 'emit') as diagnostic):
            async with asyncio.timeout(3):
                sending = asyncio.create_task(tx.send_selected(model, session, target, [path], True))
                try:
                    peer = await LyraChannel.accept(right)
                    send = peer.send

                    async def abort(raw):
                        await send(raw)
                        if tx.parse_frame(raw)[0] == 5:
                            self.session['cancel_requested'] = True
                            await send(packet(bytes.fromhex('080812020801')))

                    peer.send = abort
                    await peer.send(tx.frame(1, tx.integer(3, target.port), tx.node(5, 4, self.key),
                                             tx.node(1, 5, b'\1')))
                    async with tx.control(peer) as incoming:
                        receiving = asyncio.create_task(rx.receive_files(
                            self.model, self.session, incoming, self.reader, self.cipher,
                            self.stage, self.saved, self.verify))
                        try:
                            await self.decide(receiving, True)
                            await sending
                            self.assertEqual(session['state'], 'failed')
                            self.assertEqual(diagnostic.call_args.kwargs['phase'], 'confirming')
                            self.assertFalse(self.saved)
                            self.assertFalse((self.folder / path.name).exists())
                        finally:
                            receiving.cancel()
                            await asyncio.gather(receiving, return_exceptions=True)
                finally:
                    sending.cancel()
                    await asyncio.gather(sending, return_exceptions=True)
        self.assertFalse(model.busy)
        self.assertFalse(list(self.folder.iterdir()))
        lane.close.assert_called_once()
        left.close.assert_called_once()
