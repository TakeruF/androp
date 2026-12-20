# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the normal engine's consent and cancellation boundaries."""
import asyncio
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import engine


class VivoLifecycle(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.events = self.enterContext(patch.object(engine, 'emit'))
        self.app = engine.Engine()
        self.app._observe_enabled = True
        self.app._sync_receive_observer()

    async def test_discovery_consent_only_with_literal_allow_offer(self):
        token = 'b' * 32
        with patch.object(self.app.vivo, 'accept', new_callable=AsyncMock) as accept:
            for field in (None, False, 1, 'true', True):
                await self.app.command(dict(command='vivo_accept', id=token, allow_offer=field))
                accept.assert_awaited_with(token, allow_offer=field is True)

    async def test_phone_cannot_inherit_persistent_trust_or_skip_second_prompt(self):
        metadata = dict(fileName='fixture.pdf', senderId='knownsender1', totalSize=13)
        self.app.trusted_ids = {engine.sender_identifier(metadata['senderId'])}
        self.app.session = session = dict(id='incoming', protocol='vivo_pc', central='', count=1,
                                          direction='receive')
        request = asyncio.create_task(self.app.approve_receive(session, metadata))
        await asyncio.sleep(0)
        self.assertIn('incoming', self.app.decisions)
        self.assertNotIn('device_identifier', session)
        await self.app.command(dict(command='decision', id='incoming', accept=True))
        self.assertTrue(await request)
        self.app.trusted_only = True
        self.assertFalse(await self.app.approve_receive(session, metadata))

    async def test_cancel_or_scope_change_also_stops_pending_decision(self):
        for reason in (dict(command='cancel', id='inbound'), dict(command='observer_sleep', value=True),
                       dict(command='configure', trusted_only=True), dict(command='enabled', value=False),
                       dict(command='configure', huawei_enabled=False)):
            with self.subTest(reason=reason):
                app = engine.Engine()
                app._observe_enabled = True
                app.session = session = dict(id='inbound', protocol='vivo_pc', central='', count=1,
                                             direction='receive')
                async def pending():
                    try:
                        await app.approve_receive(session, dict(fileName='one', totalSize=12))
                    finally:
                        await app.reset(session)
                task = session['task'] = asyncio.create_task(pending())
                await asyncio.sleep(0)
                app.read_state()
                self.assertIn('inbound', app.decisions)
                self.assertFalse(task.cancelling())
                await app.command(reason)
                self.assertTrue(task.cancelling())
                await asyncio.gather(task, return_exceptions=True)
                self.assertFalse(app.busy)
                self.assertFalse(app.decisions)
        self.assertFalse(any(c.args == ('ble_notify',) for c in self.events.call_args_list))

    async def test_unrelated_receiver_is_not_cancelled(self):
        task = asyncio.create_task(asyncio.sleep(1))
        try:
            self.app.session = dict(id='other', direction='receive', task=task)
            await self.app.command(dict(command='observer_sleep', value=True))
            self.assertFalse(task.cancelling())
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
