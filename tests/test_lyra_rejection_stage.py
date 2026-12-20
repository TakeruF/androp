# SPDX-License-Identifier: GPL-3.0-only
"""Sender diagnostics on in-memory Lyra channels. No positive file decisions."""
import asyncio
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

if __package__:
    from .test_lyra_night_order import LyraChannel, engine, packet, pair, tx
else:
    from test_lyra_night_order import LyraChannel, engine, packet, pair, tx

pb = tx.pb


class PeerStopped(Exception):
    """The synthetic peer ends the handshake after its service response."""


class RejectionStage(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.source = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'private.txt'
        self.source.write_bytes(b'synthetic')
        self.target = SimpleNamespace(name='private', host='memory', port=12345, interface='memory',
                                      scope=0, handle='private-handle')
        self.enterContext(patch.object(engine, '_lan_beta', return_value=True))

    async def attempt(self, step, outcome, state, *, service=None, reply=None, before_offer=False,
                      cancel_locally=False):
        left, right = pair()
        left.close = Mock()
        read = left.receive

        async def receive():
            item = await read()
            if isinstance(item, Exception):
                raise item
            return item

        left.receive = receive

        class Peer(LyraChannel):
            async def _write_logical(self, kind, body):
                if kind == 2 and service is not None:
                    if isinstance(service, Exception):
                        left.inbox.put_nowait(service)
                    else:
                        await super()._write_logical(kind, service)
                    raise PeerStopped
                await super()._write_logical(kind, body)

        async def respond():
            if service is not None:
                with self.assertRaises(PeerStopped):
                    await Peer.accept(right)
                return
            async with tx.control(await Peer.accept(right)) as peer:
                if step == 'lyra_express':
                    await peer.send(reply)
                    return
                await peer.send(tx.frame(1, tx.integer(3, 12345), tx.node(5, 4, AESGCM.generate_key(128)),
                                         tx.node(1, 5, b'\1')))
                if before_offer:
                    await peer.send(reply)
                    return
                offer = await peer.message(1)
                self.assertEqual(offer[1], 1)
                if cancel_locally:
                    await model.command(dict(command='cancel', id=session['id']))
                    return
                await peer.send(reply(offer) if callable(reply) else reply)

        events, diagnostics = [], []

        def record(event, **data):
            if event == 'transfer':
                events.append(data)
            if event == 'diagnostic':
                diagnostics.append(data)

        model = engine.Engine()
        session = dict(id='fixture', direction='send')
        lane = Mock()
        lane.write.side_effect = AssertionError('unexpected file data')
        connect = AsyncMock(return_value=left)
        stream = AsyncMock(return_value=lane)
        with (patch.object(engine, 'emit', record), patch.object(tx, 'emit', record),
              patch.object(tx.LyraKCP, 'connect', connect), patch.object(tx, 'open_stream', stream)):
            async with asyncio.timeout(3), asyncio.TaskGroup() as group:
                group.create_task(respond())
                group.create_task(tx.send_selected(model, session, self.target, [self.source], True))
        connect.assert_awaited_once()
        left.close.assert_called_once()
        self.assertTrue(right.inbox.empty())
        lane.write.assert_not_called()
        self.assertFalse(model.outgoing)
        self.assertEqual(events[-1]['state'], state)
        if state in ('declined', 'cancelled'):
            self.assertNotIn('detail', events[-1])
        failures = [d for d in diagnostics if d['detail'] == 'send_failed']
        self.assertEqual(len(failures), int(state == 'failed'))
        if failures:
            self.assertEqual(failures[0]['phase'], events[-2]['state'])
        traces = [d for d in diagnostics if d['detail'] == 'lan_trace']
        self.assertEqual([d['lan_outcome'] for d in traces if d['lan_step'] == step], ['start', outcome])
        self.assertEqual(traces[-1]['lan_step'], step)
        self.assertEqual([d['lan_step'] for d in diagnostics if d.get('failure_kind') == 'peer_declined'],
                         ['approval'] if outcome == 'declined' else [])
        for secret in ('private', 'memory', '43129', 'com.takeruf', 'Exception'):
            self.assertNotIn(secret, str(diagnostics))
        if service is not None or step == 'lyra_express':
            stream.assert_not_awaited()
            self.assertNotIn('file_declaration', [d['detail'] for d in diagnostics])
            if service is not None:
                self.assertEqual(len(left.sent), 4)  # No service ACK or proxy.
        else:
            stream.assert_awaited_once()
            lane.close.assert_called_once()
            self.assertEqual(events[-2]['state'], 'connecting' if before_offer else 'waiting')
        return events[-1].get('detail')

    async def test_explicit_service_negative(self):
        for body in (pb((1, 1)), pb((1, 43129), (2, b'private'), (3, 1)), pb((1, (1 << 64) - 1))):
            with self.subTest(body=body):
                await self.attempt('lyra_service', 'peer_error', 'failed', service=body)

    async def test_service_transport_and_invalid_responses(self):
        await self.attempt('lyra_service', 'timeout', 'failed', service=TimeoutError('private'))
        for body in (ConnectionResetError('private'), b'\x08', pb((1, b'1')), pb((1, 1), (1, 1)),
                     pb((1, 1), (2, 1)), pb((1, 1), (3, 2)), pb((1, 0), (3, 2)), pb((1, 1), (4, 0))):
            with self.subTest(body=body):
                await self.attempt('lyra_service', 'failed', 'failed', service=body)

    async def test_matching_file_rejection(self):
        for reply in (packet(1, bytes.fromhex('0802120408011801')), tx.business(1, 2, (1, 1), (3, 1)),
                      lambda offer: tx.business(1, 2, (1, offer[1]), (2, offer[3]), (3, 1))):
            with self.subTest():
                await self.attempt('approval', 'declined', 'declined', reply=reply)

    async def test_unknown_or_conflicting_replies_stop_without_claiming_refusal(self):
        body = pb((1, 1), (3, 1))
        for reply in (tx.business(1, 2, (1, 1), (3, 43129)), tx.business(1, 2, (1, 1), (3, b'1')),
                      tx.business(1, 2, (1, 1), (2, b'private'), (3, 1)),
                      tx.business(1, 2, (1, 1), (3, 1), (4, 0)),
                      packet(1, pb((1, 2), (2, body), (3, 2))), packet(1, pb((1, 2), (2, body), (4, 0))),
                      tx.frame(2, tx.length(0, 1), tx.node(5, 1, pb((1, 2), (2, body))), tx.node(1, 2, b'\0'))):
            with self.subTest():
                # A nonzero response stops the send, but its reason or job is unverified.
                detail = await self.attempt('approval', 'peer_error', 'failed', reply=reply)
                self.assertEqual(detail, tx.t('Could not verify the other device’s response. Choose “Show Logs”.',
                                              '无法确认对方设备的响应。请点按“查看日志”。'))

    async def test_invalid_or_unrelated_reply_remains_failed(self):
        for body in (pb((1, 2), (3, 1)), pb((3, 1)), pb((1, 1), (3, 1), (3, 1)), b'\x08'):
            with self.subTest(body=body):
                detail = await self.attempt('approval', 'failed', 'failed', reply=packet(1, pb((1, 2), (2, body))))
                self.assertEqual(detail, tx.t('Could not verify the other device’s response. Choose “Show Logs”.',
                                              '无法确认对方设备的响应。请点按“查看日志”。'))

    async def test_matching_negative_before_offer_is_not_a_decision(self):
        for lang, expected in (('en', 'Could not verify the other device’s response. Choose “Show Logs”.'),
                               ('zh', '无法确认对方设备的响应。请点按“查看日志”。')):
            with self.subTest(lang=lang), patch.object(engine, 'LANG', lang):
                detail = await self.attempt('file_offer', 'failed', 'failed',
                                            reply=tx.business(1, 2, (1, 1), (3, 1)), before_offer=True)
                self.assertEqual(detail, expected)

    async def test_control_stops_before_and_during_approval(self):
        # Control stops are not file decisions, even when the offer is outstanding.
        for lang, expected in (('en', 'The other device stopped the transfer.'), ('zh', '对方设备已停止传输。')):
            for tag in (3, 4, 5):
                for step in ('lyra_express', 'file_offer', 'approval'):
                    with self.subTest(lang=lang, tag=tag, step=step), patch.object(engine, 'LANG', lang):
                        detail = await self.attempt(step, 'peer_error', 'failed',
                                                    reply=tx.business(1, tag, (1, 1)), before_offer=step == 'file_offer')
                        self.assertEqual(detail, expected)

    async def test_local_cancel_during_approval_is_not_a_peer_stop(self):
        await self.attempt('approval', 'cancelled', 'cancelled', cancel_locally=True)
