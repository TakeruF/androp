"""Local encrypted DFile exchanges for Huawei's offer-size review."""
import asyncio
import errno
import json
from pathlib import Path
import select
import socket
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from test_huawei_probes import load, transfer
from test_huawei_runtime import Engine, huawei_runtime


batch = transfer.batch_files
framing = load('huawei-receive-channels')
KEY = b'k' * 32
MISMATCH = '^batch metadata total differs from accepted offer$'


class HuaweiSizeDecisionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.events = []
        self.engine = Engine()
        self.enterContext(patch('engine.emit', side_effect=self.capture))
        self.runtime = self.engine.huawei
        self.runtime.emit = self.capture
        self.children = self.runtime.active = huawei_runtime.Processes()
        self.identity = 'huawei-key:' + 'b' * 64
        await self.engine.command({'command': 'configure', 'huawei_size_review': True,
                                   'trusted_only': True, 'trusted_ids': [self.identity], 'huawei_enabled': True})
        self.session = {'id': 'test-receipt', 'direction': 'receive', 'protocol': 'huawei',
                        'central': '', 'device_identifier': self.identity}
        self.assertTrue(await self.runtime.approval(self.session, {'accepted_file_count': 24,
                                                                  'accepted_total_bytes': 120}))
        self.review = {'size_relation': 'larger', 'metadata_complete': True, 'metadata_count': 24,
                       'size_delta_bucket': 'under_1k', 'review_outcome': 'unavailable'}

    def capture(self, event, **payload):
        self.events.append(dict(payload, event=event))

    async def begin(self):
        task = asyncio.create_task(self.runtime.review_size(self.session, self.children, self.review, 120, 121))
        await asyncio.sleep(0)
        request = self.events[-1]
        self.assertEqual(request['event'], 'huawei_size_request')
        self.assertEqual((request['original'], request['revised'], request['count']), (120, 121, 24))
        return task, dict(command='huawei_size_decision', id=request['id'], prompt=request['prompt'], accept=True)

    async def test_trusted_auto_accept_still_requires_distinct_explicit_size_consent(self):
        task, answer = await self.begin()
        for wrong in (dict(answer, command='decision'), dict(answer, id='other'),
                      dict(answer, prompt='stale'), dict(answer, accept=1), dict(answer, accept='true')):
            await self.engine.command(wrong)
            self.assertFalse(self.runtime.pending_size[-1].done())
        await self.engine.command(answer)
        self.assertEqual(await task, 'accepted')
        self.assertIsNone(self.runtime.pending_size)
        self.assertEqual(self.events[-1]['event'], 'huawei_size_closed')
        self.assertEqual(self.events[-1]['prompt'], answer['prompt'])
        diagnostics = [e for e in self.events if e.get('detail') == 'huawei_size_review']
        self.assertEqual([e['review_outcome'] for e in diagnostics], ['requested', 'accepted'])
        for item in diagnostics:
            self.assertFalse({'original', 'revised', 'prompt', 'device_identifier'} & item.keys())
        next_task, next_answer = await self.begin()
        await self.engine.command(answer)
        await self.engine.command(dict(next_answer, accept=False))
        self.assertEqual(await next_task, 'declined')

    async def test_disable_revoke_or_cancel_during_review_prevents_accept(self):
        task, answer = await self.begin()
        self.engine.huawei_enabled = False
        await self.engine.command(answer)
        self.assertEqual(await task, 'cancelled')
        self.engine.huawei_enabled = True
        task, answer = await self.begin()
        self.engine.trusted_ids.clear()
        await self.engine.command(answer)
        self.assertEqual(await task, 'cancelled')
        self.engine.trusted_ids.add(self.identity)
        task, answer = await self.begin()
        self.runtime.cancel_receive()
        await self.engine.command(answer)
        self.assertEqual(await task, 'cancelled')
        self.assertIsNone(self.runtime.pending_size)

    async def test_no_supported_host_or_timeout_leaves_no_prompt(self):
        self.runtime.can_review_size = False
        self.assertEqual(await self.runtime.review_size(self.session, self.children, self.review, 120, 121),
                         'unavailable')
        self.runtime.can_review_size = True
        with patch('huawei_runtime.asyncio.wait_for', side_effect=TimeoutError):
            self.assertEqual(await self.runtime.review_size(self.session, self.children, self.review, 120, 121),
                             'timeout')
        self.assertEqual(self.events[-1]['event'], 'huawei_size_closed')
        self.assertIsNone(self.runtime.pending_size)


class HuaweiSizeReviewTests(unittest.TestCase):
    def setUp(self):
        # Include an empty file that would otherwise be published on HEADER.
        self.source = batch.Batch([
            batch.File(f'androp-fixture-{i:05d}.jpg'.encode(), bytes([i]) * i)
            for i in range(24)
        ])

    def start(self, offered, outcome='accepted'):
        self.offered = offered
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.destination = self.root / 'received'
        sender, receiver = socket.socketpair()
        self.sender = self.enterContext(sender)
        self.enterContext(receiver)
        writer = self.enterContext(receiver.makefile('wb', buffering=0))
        process = SimpleNamespace(stdin=writer, stdout=receiver, buffer_dfile_reads=True)
        self.result = {'accepted_total_bytes': offered}

        def review(old, new):
            self.assert_no_ack_or_publication()
            return outcome

        self.review = Mock(side_effect=review)
        self.incoming = batch.IncomingBatch(24, offered, review_size=self.review if outcome else None)
        # Reproduce the reported field lengths using entirely synthetic data.
        dates = json.dumps({'date_added': [1700000000000] * 24, 'date_taken': [1700000000000] * 24,
                            'detail_time': ['2023:11:14 22:13:20'] * 24}, separators=(',', ':')).encode()
        names = b'|'.join(e.name for e in self.source.entries)
        self.assertEqual((len(names), len(dates)), (599, 1247))
        tlv = transfer.auth.tlv
        preview = tlv(8, tlv(11, names) + tlv(12, bytes(343429)) + tlv(13, dates))
        framing.fixture_preview(transfer, preview, self.incoming)
        self.result['preview_ack_sent'] = True
        self.receive = batch.receive(transfer, framing, process, KEY, self.incoming,
                                     self.destination, self.result, lambda: None)
        self.addCleanup(self.receive.close)
        self.sender.sendall(transfer.dfile_settings())
        next(self.receive)
        self.assertEqual(self.read_reply()[0][0], 8)

    def read_reply(self):
        return transfer.read_dfile_frame(SimpleNamespace(stdout=self.sender), 1)

    def assert_no_ack_or_publication(self):
        self.assertFalse(select.select([self.sender], [], [], 0)[0])
        self.assertFalse(self.destination.exists())
        self.assertNotIn('received_files', self.result)
        self.assertEqual(self.result['accepted_total_bytes'], self.offered)
        self.assertEqual(self.incoming.size, self.offered)

    def assert_review(self, outcome, relation='larger', bucket='under_1k', count=24):
        # Exact key set keeps sensitive names, exact sizes and metadata out.
        self.assertEqual(self.result['size_review'], {
            'size_relation': relation, 'metadata_count': count, 'metadata_complete': count == 24,
            'size_delta_bucket': bucket, 'review_outcome': outcome,
        })
        if outcome != 'accepted':
            self.assert_no_ack_or_publication()
            self.assertEqual(list(self.root.iterdir()), [])

    def control(self, kind, payload):
        packet = transfer.dfile_packet(kind, 0, 1, payload)
        self.sender.sendall(transfer.dfile_encrypt_control(KEY, packet))
        next(self.receive)

    def header(self, ids=range(1, 25)):
        data = struct.pack('!H', 24)
        for i in ids:
            entry = self.source.entries[i - 1]
            data += struct.pack('!HQH', i, entry.size, len(entry.name)) + entry.name
        self.control(1, data)
        self.assert_ids(2, ids)

    def assert_ids(self, kind, ids):
        header, payload = self.read_reply()
        self.assertEqual(header, (kind, 0, 0, 1))
        self.assertEqual(batch.id_list(transfer.dfile_decrypt_control(KEY, header, payload), 24), list(ids))

    def finish(self):
        for i, entry in enumerate(self.source.entries, 1):
            if entry.size:
                self.sender.sendall(transfer.dfile_data_chunk(KEY, entry.content, 0, 3, file_id=i))
                next(self.receive)
        self.assert_ids(6, range(1, 25))
        with self.assertRaises(StopIteration):
            self.control(7, b'')
        self.assertTrue(self.result['dfile_done_ack_verified'])
        self.assertTrue(self.result['saved_content_verified'])
        self.assertEqual(self.result['accepted_total_bytes'], self.source.size)
        self.assertEqual(self.incoming.size, self.source.size)
        self.assertEqual(list(self.root.iterdir()), [self.destination])
        self.assertEqual({p.name: p.read_bytes() for p in self.destination.iterdir()},
                         {entry.name.decode(): entry.content for entry in self.source.entries})

    def test_24_files_exact_total_or_explicitly_accepted_change(self):
        for offset, relation in ((0, None), (-1, 'larger'), (1, 'smaller')):
            with self.subTest(offset=offset):
                self.start(self.source.size + offset)
                self.header()
                self.finish()
                if relation:
                    self.review.assert_called_once_with(self.offered, self.source.size)
                    self.assert_review('accepted', relation)
                else:
                    self.review.assert_not_called()
                    self.assertNotIn('size_review', self.result)

    def test_split_header_and_retransmission_ask_only_once_after_all_ids(self):
        self.start(self.source.size - 1)
        self.header(range(1, 24))
        self.review.assert_not_called()
        self.assert_no_ack_or_publication()
        self.header([24])
        self.header([24])
        self.finish()
        self.review.assert_called_once_with(self.offered, self.source.size)
        self.assert_review('accepted')

    def test_incomplete_overshoot_does_not_offer_review(self):
        self.start(1)
        with self.assertRaisesRegex(ValueError, MISMATCH):
            self.header(range(1, 24))
        self.review.assert_not_called()
        self.assert_review('incomplete', count=23)

    def test_non_acceptance_keeps_original_limit_without_ack(self):
        for decision, delta, bucket in (('declined', -1, 'under_1k'), ('timeout', 1024, 'under_1m'),
                                        ('cancelled', 1024**2, 'under_10m'), (None, 10 * 1024**2, 'at_least_10m')):
            with self.subTest(decision=decision):
                self.start(self.source.size + delta, decision)
                with self.assertRaisesRegex(ValueError, MISMATCH):
                    self.header()
                if decision:
                    self.review.assert_called_once_with(self.offered, self.source.size)
                else:
                    self.review.assert_not_called()
                self.assert_review(decision or 'unavailable', 'larger' if delta < 0 else 'smaller', bucket)

    def test_aggregate_wire_limit_cannot_be_overridden(self):
        with patch.object(batch, 'MAX_RECEIVE_TOTAL', self.source.size - 1):
            self.start(self.source.size - 1)
            with self.assertRaisesRegex(ValueError, MISMATCH):
                self.header()
        self.review.assert_not_called()
        self.assert_review('limit')

    def test_space_for_revised_total_checked_before_and_after_review(self):
        required = self.source.size * 2 + 16 * 1024**2
        for after in (False, True):
            with self.subTest(after=after):
                self.start(self.source.size - 1)
                free = [required, required - 1] if after else [required - 1]
                with patch.object(batch.shutil, 'disk_usage', side_effect=[SimpleNamespace(free=n) for n in free]):
                    with self.assertRaises(OSError) as error:
                        self.header()
                self.assertEqual(error.exception.errno, errno.ENOSPC)
                self.assertEqual(self.review.call_count, int(after))
                self.assert_review('disk')
