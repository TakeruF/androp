# SPDX-License-Identifier: GPL-3.0-only
"""Phone withdrawals on the ordinary authenticated Lyra receive path, in memory."""
import asyncio
from dataclasses import replace
import unittest
from unittest.mock import patch

if __package__:
    from . import test_lyra_control_feedback as feedback, test_lyra_reoffer as ly
else:
    import test_lyra_control_feedback as feedback, test_lyra_reoffer as ly

import lyra_kcp
from xiaomi_fixture import SMALL

tx, rx = ly.tx, ly.rx


def cancel(reason=0, request=1):
    # MiFileSend.checkDirections and offline-transfer.md: no envelope version,
    # requestId in field 1, cancelReason in field 3 (proto3 omits zero).
    return ly.packet(2, replace(SMALL, request=request).cancel[reason])


class Withdrawal(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.case = ly.Receive()
        self.addCleanup(self.case.doCleanups)
        save = self.enterContext(patch.object(rx, '_save', wraps=rx._save))
        self.addCleanup(save.assert_not_awaited)

    async def asyncTearDown(self):
        self.assertFalse(asyncio.all_tasks() - {asyncio.current_task()})

    async def decision(self, accept):
        await self.case.model.command(dict(command='decision', id='fixture', accept=accept))

    async def stopped(self, state='cancelled', *, prompt=True):
        c = self.case
        done, _ = await asyncio.wait({c.task}, timeout=.25)
        self.assertTrue(done, (c.states, list(c.model.decisions)))
        await c.task
        self.assertFalse(c.model.decisions)
        self.assertIsNone(c.model.session)
        self.assertEqual(c.states, ['verifying'] + ['request'] * prompt + [state])
        self.assertEqual([e['lan_outcome'] for e in c.events if e.get('lan_step') == 'approval'],
                         ['start', state])
        self.assertTrue(c.inbox.empty(), 'unexpected decision or stream response')
        self.assertEqual(list(c.dest.iterdir()), [])

    async def test_already_queued_with_offer_never_prompts(self):
        c = self.case
        for joined in (False, True):
            with self.subTest(joined=joined):
                async with c.share(ly.offer()):
                    await c.peer.send(cancel())
                    if joined:
                        queue = c.receiver.inbox
                        queue.put_nowait(queue.get_nowait() + queue.get_nowait())
                    await self.stopped(prompt=False)

    async def test_native_cancellation_clears_prompt_and_ignores_late_decision(self):
        c = self.case
        for service in (ly.fixture.APPLE, ly.fixture.ANDROID):
            for reason in (0, 1):
                with self.subTest(service=service, reason=reason):
                    async with c.share(ly.offer(request=42), service=service):
                        await c.wait_request()
                        pending = c.model.decisions['fixture']
                        await c.peer.send(cancel(reason, 42))
                        await self.stopped()
                        self.assertTrue(pending.cancelled())
                        await self.decision(True)
                        self.assertTrue(c.inbox.empty())

    async def test_simultaneous_decision_does_not_answer_a_withdrawn_offer(self):
        c = self.case
        for before in (True, False):
            for accept in (True, False):
                with self.subTest(before=before, accept=accept):
                    async with c.share(ly.offer()):
                        await c.wait_request()
                        if before:
                            await c.peer.send(cancel())
                        await self.decision(accept)
                        if not before:
                            await c.peer.send(cancel())
                        await c.peer.send(ly.stream())
                        await self.stopped()

    async def test_disconnect_during_prompt_or_at_decision_is_failure(self):
        for decide in (False, True):
            with self.subTest(decide=decide):
                case = feedback.Approval()
                async with case.offering('failed') as (model, phone_link, mac, _, _, _):
                    task = model.session['task']
                    if decide:
                        await model.command(dict(command='decision', id='incoming', accept=True))
                    mac.close()
                    done, _ = await asyncio.wait({task}, timeout=.25)
                    self.assertTrue(done)
                    self.assertFalse(model.decisions)
                    self.assertIsNone(model.session)
                    self.assertEqual(len(phone_link._messages), 0)

    async def test_invalid_or_unrelated_input_is_not_a_cancellation(self):
        c = self.case
        sample = replace(SMALL, request=1)
        bad = [cancel(request=2), ly.stream(), ly.finish(), tx.business(2, 2, (1, 1), (3, 0)),
               ly.packet(2, ly.proto((1, 3))), ly.packet(2, sample.cancel[0] + tx.pb((3, 2))),
               ly.packet(2, sample.cancelled[0]),
               ly.packet(2, ly.proto((1, 5))), cancel()[:-1], cancel()[:-1] + b'\1']
        for body in (b'', tx.pb((1, 0)), tx.pb((1, 1), (1, 1)), tx.pb((1, 1), (3, 2)),
                     tx.pb((1, 1), (3, b'1')), tx.pb((1, 1), (2, b'other'))):
            bad.append(ly.packet(2, tx.pb((1, 3), (2, body))))
        for frame in bad:
            with self.subTest(frame=frame[-16:]):
                async with c.share(ly.offer()):
                    await c.wait_request()
                    await c.peer.send(frame)
                    await self.stopped('failed')

    async def test_withdraw_during_route_recheck(self):
        c = self.case
        verifying = asyncio.Event()

        async def paused(*args):
            verifying.set()
            await asyncio.Event().wait()

        async with c.share(ly.offer()):
            await c.wait_request()
            with patch.object(rx.asyncio, 'to_thread', paused):
                await self.decision(True)
                await verifying.wait()
                await c.peer.send(cancel())
                await self.stopped()

    async def test_dequeued_but_not_yet_authenticated_at_decision(self):
        c = self.case
        pair = ly.fixture.pair
        held, resume = asyncio.Event(), asyncio.Event()

        def links():
            phone, mac = pair()
            read = mac.receive

            async def receive():
                raw = await read()
                if c.model.decisions:
                    held.set()
                    await resume.wait()
                return raw

            mac.receive = receive
            return phone, mac

        with patch.object(ly.fixture, 'pair', links):
            async with c.share(ly.offer()):
                await c.wait_request()
                await c.peer.send(cancel())
                await held.wait()
                await self.decision(True)
                while c.model.decisions:
                    await asyncio.sleep(0)
                self.assertTrue(c.receiver.inbox.empty())
                self.assertTrue(c.inbox.empty())
                resume.set()
                await self.stopped()

    async def test_withdraw_at_approval_write(self):
        c = self.case
        async with c.share(ly.offer()):
            await c.wait_request()
            send = tx.LyraChannel.send

            async def immediately_before_write(channel, raw):
                if channel is not c.peer.channel:
                    await c.peer.send(cancel())
                await send(channel, raw)

            with patch.object(tx.LyraChannel, 'send', immediately_before_write):
                await self.decision(True)
                await self.stopped()

    async def test_early_repeat_cannot_hide_withdrawal(self):
        c = self.case
        async with c.share(ly.offer()):
            await c.wait_request()
            await c.peer.send(ly.packet(2, ly.offer()))
            await c.peer.send(cancel())
            await self.stopped()

    async def test_withdraw_after_approval_before_first_file(self):
        c = self.case
        for header in (False, True):
            with self.subTest(header=header):
                async with c.share(ly.offer()):
                    await c.decide(True)
                    if header:
                        await c.peer.send(ly.stream())
                    await c.peer.send(cancel(1))
                    done, _ = await asyncio.wait({c.task}, timeout=.25)
                    self.assertTrue(done, c.states)
                    self.assertEqual(c.states[-1], 'cancelled')
                    self.assertTrue(c.inbox.empty(), 'stream acknowledgement after withdrawal')
                    self.assertEqual(list(c.dest.iterdir()), [])

    async def test_stop_read_before_write_returns_prevents_next_step(self):
        c = self.case
        send, receive = tx.LyraChannel.send, tx.LyraChannel.receive
        for branch in (2, 4):
            with self.subTest(reply=branch):
                seen = asyncio.Event()

                async def read(channel):
                    raw = await receive(channel)
                    if raw == cancel():
                        seen.set()
                    return raw

                async def write(channel, raw):
                    await send(channel, raw)
                    if channel is not c.peer.channel and tx.parse_frame(raw)[0] == branch:
                        await c.peer.send(cancel())
                        await seen.wait()

                with patch.object(tx.LyraChannel, 'receive', read):
                    async with c.share(ly.offer()):
                        await c.wait_request()
                        with patch.object(tx.LyraChannel, 'send', write):
                            await c.decide(True)
                            if branch == 4:
                                await c.peer.send(ly.stream())
                                await c.response(4)
                            await seen.wait()
                            done, _ = await asyncio.wait({c.task}, timeout=.25)
                            self.assertTrue(done)
                            self.assertEqual(c.states[-1], 'cancelled')
                            if branch == 2:
                                self.assertNotIn('transferring', c.states)

    async def test_local_cancel_cleans_up_decision_and_reader(self):
        c = self.case
        async with c.share(ly.offer()):
            await c.wait_request()
            c.session['task'] = c.task
            await c.model.command(dict(command='cancel', id='fixture'))
            await self.stopped()

    async def test_local_decline_and_original_deadline_after_heartbeat(self):
        c = self.case
        for timeout in (False, True):
            with self.subTest(timeout=timeout):
                async with c.share(ly.offer(), timeout=40):
                    await c.wait_request()
                    if timeout:
                        await c.jump(26)
                        await c.peer.channel._physical(4, feedback.BEAT)
                        self.assertEqual((await c.peer.channel._frame())[0], 1)
                        self.assertTrue(c.model.decisions)
                        await c.jump(3)
                    else:
                        await self.decision(False)
                    await c.task
                    self.assertEqual(await c.peer.message(2), {1: 1, 3: 1})
                    self.assertEqual(c.states, ['verifying', 'request', 'declined'])
                    self.assertEqual(c.timed_out('approval'), timeout)

    async def test_cancel_reopening_kcp_window_precedes_approval(self):
        case = feedback.Approval()
        async with case.offering('cancelled') as (model, phone_link, mac, phone, _, _):
            mac._remote_window = 0
            entered = asyncio.Event()
            space = mac._space

            async def blocked():
                entered.set()
                await space()

            with patch.object(mac, '_space', blocked):
                await model.command(dict(command='decision', id='incoming', accept=True))
                await entered.wait()
                await phone.send(cancel())
                await model.session['task']
            self.assertEqual(len(phone_link._messages), 0)
            self.assertFalse(model.decisions)

    async def test_cancel_during_unsent_approval_prevents_retry(self):
        case = feedback.Approval()
        async with case.offering('cancelled') as (model, phone_link, mac, phone, _, _):
            blocked = asyncio.Event()
            write = mac._sock.send

            def stall(packet):
                if packet[4] == lyra_kcp._PUSH:
                    blocked.set()
                    raise BlockingIOError
                return write(packet)

            task = model.session['task']
            with patch.object(mac._sock, 'send', stall):
                await model.command(dict(command='decision', id='incoming', accept=True))
                await blocked.wait()
                await phone.send(cancel())
                done, _ = await asyncio.wait({task}, timeout=.25)
                self.assertTrue(done)
            self.assertEqual(len(phone_link._messages), 0)
            self.assertFalse(mac._pending)
            self.assertFalse(model.decisions)
