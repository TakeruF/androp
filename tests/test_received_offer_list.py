# SPDX-License-Identifier: GPL-3.0-only
"""Real receive decisions on synthetic in-memory links. Never accept or download."""
import asyncio
from contextlib import nullcontext, redirect_stderr, redirect_stdout
import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

if __package__:
    from . import test_lyra_approval_withdraw as withdrawal, test_lyra_reoffer as ly
    from . import test_vivo_pc_offer_limit as limits, test_vivo_pc_withdraw as vi
else:
    import test_lyra_approval_withdraw as withdrawal, test_lyra_reoffer as ly
    import test_vivo_pc_offer_limit as limits, test_vivo_pc_withdraw as vi

import engine
import vivo_pc


def pc_offer(rows):
    return dict(id='one', fileCount=len(rows), totalSize=sum(size for _, size in rows),
                file=[dict(name=name, size=size) for name, size in rows])


class OfferList(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.errors = self.enterContext(redirect_stderr(io.StringIO()))

    def tearDown(self):
        self.assertFalse(self.output.getvalue() or self.errors.getvalue())

    def check_events(self, events, rows, outcome, *, prompted=True):
        states = [e['state'] for e in events if 'state' in e]
        self.assertEqual(states, ['verifying'] + ['request'] * prompted + [outcome])
        self.assertFalse(any('__private__' in repr(e) or '/storage/' in repr(e) for e in events))
        other = [e for e in events if e.get('state') != 'request']
        self.assertFalse(any('offeredFiles' in e for e in other))
        other_text = repr(other)
        self.assertFalse(any(name in other_text for name, _ in rows if len(name) >= 8))
        if not prompted:
            return
        event, = [e for e in events if e.get('state') == 'request']
        self.assertEqual(event['direction'], 'receive')
        self.assertEqual((event['name'], event['count'], event['total']),
                         (rows[0][0], len(rows), sum(size for _, size in rows)))
        self.assertFalse({'files', 'paths', 'detail', 'senderId', 'file'} & event.keys())
        if len(rows) == 1:
            self.assertNotIn('offeredFiles', event)
        else:
            self.assertIn('offeredFiles', event.keys())
            self.assertTrue(event['offeredFiles'] == [[name, size] for name, size in rows])
            self.assertTrue(all(type(size) is int for _, size in event['offeredFiles']))
        return event

    async def xiaomi(self, rows, *, service=ly.fixture.APPLE, outcome='declined'):
        case = ly.Receive()
        self.addCleanup(case.doCleanups)
        items = [ly.tx.pb((1, name.encode()), (2, size), (3, str(i).encode()), (8, b'__private__'))
                 for i, (name, size) in enumerate(rows)]
        async with case.share(ly.manifest(*items), service=service):
            if outcome == 'declined':
                await case.decide(False)
            elif outcome == 'cancelled':
                await case.wait_request()
                await case.peer.send(withdrawal.cancel())
                done, _ = await asyncio.wait({case.task}, timeout=.25)
                self.assertTrue(done)
            await case.task
            self.assertNotIn('offeredFiles', case.session)
        # The shared Lyra fixture captures Engine.emit kwargs. Use the actual
        # JSON-lines encoder for transfer events, including escaped names.
        with redirect_stdout(io.StringIO()) as output:
            for event in case.events:
                engine.emit('transfer' if 'state' in event else 'diagnostic', **event)
        events = self.decode(output)
        return self.check_events(events, rows, outcome, prompted=outcome != 'failed')

    def decode(self, output):
        *lines, tail = output.getvalue().split('\n')
        self.assertEqual(tail, '')
        self.assertTrue(all(len(line.encode()) < 4 * 1024**2 for line in lines))
        return [json.loads(line) for line in lines]

    async def vivo(self, rows, *, offer=None, outcome='declined'):
        case = vi.LocalDecision()
        case.setUp()
        self.addCleanup(case.doCleanups)
        app, receiver = case.app, vi.vivo_receive
        obj = dict(offer if offer is not None else pc_offer(rows), id='one',
                   senderId='__private__', fileName='__private__', offeredFiles=[['__private__', 1]])
        inbox = asyncio.Queue()
        inbox.put_nowait(await limits.read(limits.VERSION))
        inbox.put_nowait(await limits.read(limits.text(obj)))
        info = dict(peername=(case.phone, receiver.DEFAULT_SHARE_PORT), sockname=(case.link.address, 12345),
                    ssl_object=SimpleNamespace(getpeercert=Mock(return_value=b'synthetic')))
        ws = SimpleNamespace(receive=inbox.get, send_str=AsyncMock(), get_extra_info=info.get)
        client = SimpleNamespace(ws_connect=AsyncMock(return_value=nullcontext(ws)), get=Mock())
        with (patch.object(receiver, '_client', return_value=nullcontext(client)),
              redirect_stdout(io.StringIO()) as output):
            async with asyncio.timeout(3), asyncio.TaskGroup() as group:
                task = group.create_task(receiver.receive_share(
                    app, engine.emit, case.link, case.phone, request=receiver.ShareRequest(None)))
                while not app.decisions and not task.done():
                    await asyncio.sleep(0)
                if app.decisions:
                    session = app.session
                    self.assertNotIn('offeredFiles', session)
                    if outcome == 'cancelled':
                        inbox.put_nowait(vi.CANCEL)
                    else:
                        await app.command(dict(command='decision', id=session['id'], accept=False))
                    await task
                    self.assertNotIn('offeredFiles', session)
        self.assertFalse(app.busy or app.decisions)
        client.get.assert_not_called()
        replies = [engine.parse_wire(call.args[0]) for call in ws.send_str.await_args_list]
        expected = [('ack', 0, 'versionNegotiation', dict(version=1, threadLimit=5))]
        if outcome != 'failed':
            expected.append(('ack', 1, 'sendRequest', dict(versions=[1])))
        if outcome == 'cancelled':
            expected.append(vi.ACK)
        elif outcome == 'declined':
            expected.append(('action', 2, 'status', dict(taskId='one', type='3', reason='user refuse')))
        self.assertEqual(replies, expected)
        return self.check_events(self.decode(output), rows, outcome, prompted=outcome != 'failed')

    async def test_lyra_256_includes_the_last_file_on_both_routes(self):
        rows = [(f'{i:03}' + '"' * 190 + '.pdf', i) for i in reversed(range(256))]
        await self.xiaomi(rows)
        await self.xiaomi(rows[:-1] + [('other.pdf', 0)], service=ly.fixture.ANDROID)

    async def test_vivo_large_500_includes_the_last_file(self):
        obj = limits.offer(500)
        self.assertGreater(len(limits.text(obj).encode()), 128 * 1024)
        for tail in ('last.pdf', 'next.pdf'):
            obj['file'][-1]['name'] = obj['vivoOptionalParams']['fileList'][-1]['name'] = tail
            await self.vivo([(f['name'], f['size']) for f in obj['file']], offer=obj)

    async def test_compact_vivo_is_not_limited_to_500(self):
        rows = [(str(i), 0) for i in range(4096)]
        self.assertLess(len(limits.text(pc_offer(rows)).encode()), 128 * 1024)
        await self.vivo(rows)

    def test_vivo_manifest_count_limit_is_separate_from_wire_limits(self):
        rows = [('repeated', 0)] * 10000
        self.assertEqual(len(vivo_pc.manifest(pc_offer(rows))[1]), 10000)
        with self.assertRaises(ValueError):
            vivo_pc.manifest(pc_offer(rows + [('last', 0)]))

    async def test_same_summary_different_distribution_and_withdrawal(self):
        for receive in (self.xiaomi, self.vivo):
            with self.subTest(route=receive.__name__):
                rows = [('共通.pdf', 1), ('middle.pdf', 0), ('hidden-tail.pdf', 2)]
                await receive(rows)
                await receive([rows[0], ('middle.pdf', 1), ('hidden-tail.pdf', 1)])
                await receive(rows, outcome='cancelled')

    async def test_single_empty_duplicates_and_escaped_names(self):
        for receive in (self.xiaomi, self.vivo):
            await receive([('single.pdf', 0)])
            await receive([('見積"書".pdf', 0), ('界' * 80, 0)])
        await self.vivo([('same.pdf', 0), ('same.pdf', 1), ('same.pdf', 1)])
        await self.vivo([('huge.pdf', 2**63 - 1), ('zero.pdf', 0)])

    async def test_rejected_before_request(self):
        for receive in (self.xiaomi, self.vivo):
            await receive([], outcome='failed')
            for name in ('dir/file', 'a\\b', 'a\nb', 'a\u202eb', '界' * 80 + 'a'):
                await receive([('first.pdf', 0), (name, 1)], outcome='failed')
        await self.xiaomi([('A.pdf', 0), ('a.pdf', 1)], outcome='failed')
        await self.xiaomi([(str(i), 0) for i in range(257)], outcome='failed')
        await self.xiaomi([('a', 16 * 1024**3), ('b', 1)], outcome='failed')
        await self.vivo([('a', 2**63 - 1), ('b', 1)], outcome='failed')
        rows = [('a', 0), ('b', 1)]
        obj = pc_offer(rows)
        await self.vivo(rows, offer=dict(obj, vivoOptionalParams={'fileList': obj['file'][::-1]}),
                        outcome='failed')
        obj['file'][1]['size'] = True
        await self.vivo(rows, offer=obj, outcome='failed')

    async def test_raw_metadata_never_supplies_a_list(self):
        for protocol in ('direct', 'union', 'huawei', 'lyra', 'vivo_pc'):
            app = engine.Engine()
            app.session = session = dict(protocol=protocol, id='local', direction='receive',
                                         brand='Xiaomi', central='', count=2)
            metadata = dict(fileName='one', totalSize=1, offeredFiles=[['one', 0], ['__private__', 1]],
                            validated_files=[['one', 0], ['__private__', 1]])
            with redirect_stdout(io.StringIO()) as output:
                self.assertFalse(await app.approve_receive(session, metadata, timeout=0))
            events = self.decode(output)
            self.assertEqual(sum(e.get('state') == 'request' for e in events), 1)
            self.assertFalse(app.decisions or any('offeredFiles' in e for e in events))
            self.assertNotIn('__private__', output.getvalue())

    async def test_only_matching_receive_summaries_can_show_a_list(self):
        files = vivo_pc.manifest(pc_offer([('first', 1), ('hidden-tail.pdf', 2)]))[1]
        for protocol, direction, count, name, total in (
                ('direct', 'receive', 2, 'first', 3), ('union', 'receive', 2, 'first', 3),
                ('huawei', 'receive', 2, 'first', 3), ('lyra', 'send', 2, 'first', 3),
                ('vivo_pc', 'receive', 3, 'first', 3), ('lyra', 'receive', 2, 'other', 3),
                ('vivo_pc', 'receive', 2, 'first', 4)):
            app = engine.Engine()
            app.session = session = dict(protocol=protocol, id='local', direction=direction,
                                         central='', count=count)
            with redirect_stdout(io.StringIO()) as output:
                self.assertFalse(await app.approve_receive(session, dict(fileName=name, totalSize=total),
                                                           timeout=0, validated_files=files))
            self.assertEqual(sum(e.get('state') == 'request' for e in self.decode(output)), 1)
            self.assertNotIn('offeredFiles', output.getvalue())
            self.assertNotIn('hidden-tail.pdf', output.getvalue())

    async def test_no_request_if_receiving_is_restricted(self):
        for protocol in ('lyra', 'vivo_pc'):
            app = engine.Engine()
            app.trusted_only = True
            app.session = session = dict(protocol=protocol, id='local', direction='receive',
                                         central='', count=2)
            with redirect_stdout(io.StringIO()) as output:
                self.assertFalse(await app.approve_receive(
                    session, dict(fileName='first', totalSize=3), timeout=0,
                    validated_files=(('first', 1), ('hidden-tail.pdf', 2))))
            self.assertFalse(app.decisions)
            self.assertEqual(self.decode(output), [
                dict(event='diagnostic', detail='receive_untrusted_sender', transfer_id='local')])


if __name__ == '__main__':
    unittest.main()
