# SPDX-License-Identifier: GPL-3.0-only
"""Offline adapters use anDrop IPC but never become production actions."""
import asyncio
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/research'))
from vendor_trial import Engine, LocalTrial, Receipt, DATA, exercise, xiaomi, vivo


class VendorLifecycle(unittest.IsolatedAsyncioTestCase):
    async def test_normal_engine_does_not_accept_an_offline_route(self):
        engine = Engine()
        await engine.command(dict(command='trial', action='offline', session='c' * 32))
        self.assertIsNone(engine.trial.job)
        self.assertIsNone(engine.trial.session)
        self.assertFalse(engine.jobs)

    async def test_accept_and_reject(self):
        for adapter in (vivo, xiaomi):
            wrapped = AsyncMock(wraps=adapter)
            refused = await exercise(wrapped, approve=False)
            self.assertEqual([m['code'] for m in refused], ['trial_local_offer', 'trial_local_declined'])
            wrapped.assert_not_awaited()
            received = await exercise(wrapped)
            wrapped.assert_awaited_once_with()
            self.assertEqual([m['code'] for m in received],
                             ['trial_local_offer', 'trial_local_transferring', 'trial_local_verified'])
            self.assertNotEqual(received[0]['session'], refused[0]['session'])
            for messages in (received, refused):
                for msg in messages:
                    self.assertFalse(msg.keys() - {'code', 'session', 'prompt', 'finished'})
                self.assertTrue(messages[-1]['finished'])

    async def test_bad_receipt_never_completes(self):
        for receipt in (None, Receipt(DATA, False), Receipt(DATA, 1), Receipt(bytes(13), True)):
            messages = await exercise(AsyncMock(return_value=receipt))
            self.assertEqual(messages[-1]['code'], 'trial_local_incomplete')
        messages = await exercise(AsyncMock(side_effect=ValueError('private-path')))
        self.assertEqual(messages[-1]['code'], 'trial_failed')
        self.assertNotIn('private-path', str(messages))

    async def test_cancellation_and_busy_during_confirmation(self):
        for busy in (True, False):
            engine, events = Engine(), []
            started = asyncio.Event()
            async def transfer():
                started.set()
                await asyncio.Future()
            engine.trial = LocalTrial(engine, lambda event, **kw: events.append((event, kw)), transfer)
            base = dict(command='trial', session='a' * 32)
            await engine.command(dict(base, action='offline'))
            await asyncio.sleep(0)
            prompt = events[-1][1]['prompt']
            await engine.command(dict(base, action='decision', prompt='stale', accept=True))
            self.assertFalse(engine.trial.pending[1].done())
            engine.discovering = busy
            await engine.command(dict(base, action='decision', prompt=prompt, accept=True))
            if not busy:
                await asyncio.wait_for(started.wait(), 2)
                await engine.command(dict(base, action='stop'))
            await asyncio.wait_for(engine.trial.job, 2)
            self.assertEqual(started.is_set(), not busy)
            self.assertEqual(events[-1][1]['code'], 'trial_busy' if busy else 'trial_stopped')
            self.assertTrue(events[-1][1]['finished'])
            self.assertIsNone(engine.trial.pending)
            self.assertNotIn(prompt, str([data for kind, data in events if kind == 'diagnostic']))
