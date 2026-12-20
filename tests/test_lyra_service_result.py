# SPDX-License-Identifier: GPL-3.0-only
"""Mac send notifications from synthetic, in-memory Lyra service replies."""
import asyncio
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

if __package__:
    from .test_lyra_channel import TRACE, LyraChannel, LyraChannelError, pair, pb
else:
    from test_lyra_channel import TRACE, LyraChannel, LyraChannelError, pair, pb

import engine
import lyra_transfer as tx


class ServiceResult(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.source = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'sample.txt'
        self.source.write_bytes(b'synthetic')
        self.model = engine.Engine()
        self.model.discovering = True
        self.model.native_discovery = Mock()
        self.model.native_discovery.select.return_value = SimpleNamespace(
            name='fixture', host='memory', port=12345, interface='memory', scope=0, handle='fixture')
        self.enterContext(patch.object(engine, '_lan_beta', return_value=True))

    async def attempt(self, response, outcome, *, step='lyra_service', accepted=False):
        left, right = pair()
        left.close = Mock()
        read = left.receive

        async def receive():
            item = await read()
            if isinstance(item, Exception):
                raise item
            return item

        left.receive = receive

        class StopPeer(Exception):
            pass

        class Peer(LyraChannel):
            async def _write_logical(self, kind, payload):
                if self._stage != step:
                    return await super()._write_logical(kind, payload)
                if isinstance(response, Exception):
                    left.inbox.put_nowait(response)
                else:
                    await super()._write_logical(kind, response)
                if not accepted:
                    raise StopPeer

        async def respond():
            if accepted:
                # Service success is not file consent. Stop at Express.
                channel = await Peer.accept(right)
                await channel.send(tx.business(1, 3, (1, 1)))
            else:
                with self.assertRaises(StopPeer):
                    await Peer.accept(right)

        transfers, diagnostics = [], []

        def record(event, **data):
            if event == 'transfer':
                transfers.append(data)
            elif event == 'diagnostic':
                diagnostics.append(data)

        with (patch.object(engine, 'emit', record), patch.object(tx, 'emit', record),
              patch.object(tx.LyraKCP, 'connect', return_value=left) as connect,
              patch.object(tx, 'open_stream', side_effect=AssertionError) as stream):
            async with asyncio.timeout(3), asyncio.TaskGroup() as group:
                group.create_task(respond())
                group.create_task(self.model.send('lyra:fixture', [self.source], preserve_originals=True))
        connect.assert_called_once()
        connect.assert_awaited_once()
        left.close.assert_called_once()
        stream.assert_not_called()
        self.assertTrue(left.inbox.empty())
        self.assertTrue(right.inbox.empty())
        self.assertFalse(self.model.outgoing)
        self.assertEqual([e['state'] for e in transfers], ['preparing', 'connecting', 'failed'])
        self.assertNotIn('file_declaration', [d['detail'] for d in diagnostics])
        self.assertNotIn('peer_declined', [d.get('failure_kind') for d in diagnostics])
        self.assertEqual([d['phase'] for d in diagnostics if d['detail'] == 'send_failed'],
                         ['connecting'])
        steps = ['lyra_kcp', *TRACE, 'lyra_express']
        terminal = 'lyra_express' if accepted else step
        started = steps[:steps.index(terminal) + 1]
        self.assertEqual([(d['lan_step'], d['lan_outcome']) for d in diagnostics
                          if d['detail'] == 'lan_trace'],
                         [(s, 'start') for s in started] + [(terminal, outcome)])
        # Only service success permits the service ACK and proxy request.
        self.assertEqual(len(left.sent), 6 if accepted else TRACE.index(step) + 1)
        return transfers[-1]

    async def test_only_explicit_service_error_gets_log_guidance(self):
        for lang, expected in (
            ('en', 'Xiaomi Share on the other device did not accept the connection. '
                   'No files were offered. Choose “Show Logs”.'),
            ('zh', '对方的小米互传服务未接受连接。尚未发出文件传输请求。请点按“查看日志”。'),
        ):
            for body in (pb((1, 1)), pb((1, 43129), (2, b'private'), (3, 1)), pb((1, 2**64 - 1))):
                with self.subTest(lang=lang, body=body), patch.object(engine, 'LANG', lang):
                    event = await self.attempt(body, 'peer_error')
                    self.assertEqual(event['detail'], expected)

    async def test_ambiguous_or_invalid_response_keeps_generic_detail(self):
        expected = engine.transfer_error_detail(LyraChannelError('lyra_service'), receiving=False)
        for body in (b'\x08', pb((1, b'1')), pb((1, 1), (1, 1)), pb((1, 1), (2, 1)),
                     pb((1, 1), (3, 2)), pb((1, 0), (3, 2)), pb((1, 1), (4, 0))):
            with self.subTest(body=body):
                event = await self.attempt(body, 'failed')
                self.assertEqual(event['detail'], expected)

    async def test_transport_errors_keep_their_own_detail(self):
        for step, error, outcome in (('lyra_negotiate', TimeoutError(), 'timeout'),
                                     ('lyra_key_agree', TimeoutError(), 'timeout'),
                                     ('lyra_service', TimeoutError(), 'timeout'),
                                     ('lyra_service', ConnectionResetError(), 'failed')):
            with self.subTest(step=step, error=error):
                event = await self.attempt(error, outcome, step=step)
                self.assertEqual(event['detail'], engine.transfer_error_detail(error, receiving=False))

    async def test_zero_and_omitted_status_reach_express_without_service_warning(self):
        for lang, expected in (('en', 'The other device stopped the transfer.'),
                               ('zh', '对方设备已停止传输。')):
            for status, body in (('zero', pb((1, 0), (3, 1))), ('omitted', b'')):
                with self.subTest(lang=lang, status=status), patch.object(engine, 'LANG', lang):
                    event = await self.attempt(body, 'peer_error', accepted=True)
                    self.assertEqual(event['detail'], expected)
