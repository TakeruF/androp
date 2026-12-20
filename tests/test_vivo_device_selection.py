# SPDX-License-Identifier: GPL-3.0-only
"""Changing ConnBase WLAN service sets in one beta picker, entirely in memory."""
import asyncio
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import engine
from native_discovery import NativeDiscovery
from test_vivo_connbase import PC, SHARE, SUITE, fixture
from test_vivo_native import LINK, SOURCE, mobile_reply
from vivo_connbase import pc_connection_request
import vivo_native
import vivo_request

BOTH = SUITE + '--' + SHARE


class DeviceSelection(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.events = []
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.enterContext(patch.object(engine, 'Keys', object))
        self.enterContext(patch.object(Path, 'home', return_value=Path(__file__).parent))
        self.enterContext(patch.object(engine, 'emit', lambda name, **data: self.events.append((name, data))))
        self.enterContext(patch.object(vivo_native, 'interfaces', return_value=[LINK]))
        self.connect = self.enterContext(patch.object(vivo_request, '_connect'))
        self.app = engine.Engine()
        self.app.native_discovery = NativeDiscovery(self.app, engine.emit)
        self.enterContext(patch.object(self.app.native_discovery, '_set'))
        self.app._observe_enabled = True
        self.addAsyncCleanup(self.app.command, dict(command='scan', value=False))
        await self.app.command(dict(command='scan', value=True))

    async def observe(self, services, marker, *, source=SOURCE, **fields):
        packet = mobile_reply(services=services, exposed=marker, **fields)
        with patch.object(asyncio.get_running_loop(), 'sock_recvfrom',
                          side_effect=[(packet, source), TimeoutError]):
            with self.assertRaises(TimeoutError):
                await self.app.vivo._collect(object(), self.app._picker_search(), LINK, [LINK], PC)
        rows = [data for name, data in self.events if name == 'peers'][-1]
        self.assertEqual(rows['peers'], [])
        self.assertEqual(rows.get('vivo_requests', []), self.app.vivo.rows())
        return rows.get('vivo_requests', [])

    async def request(self, row, confirmed=True):
        await self.app.command(dict(command='vivo_request', id=row['id'], attempt='a' * 32,
                                    confirmed=confirmed))
        return [data['code'] for name, data in self.events if name == 'vivo_request_status'][-1]

    async def test_suite_returns_after_share_announcement_requires_fresh_manual_selection(self):
        self.assertEqual(await self.observe(SHARE, 'exposed'), [])
        first, = await self.observe(SUITE, 'probe')
        self.assertEqual(await self.observe(SHARE, 'exposed'), [])
        self.assertIsNone(self.app.vivo.select(None))
        self.assertEqual(await self.observe(SUITE, 'exposed'), [])
        self.assertEqual(await self.request(first), 'expired')
        rows = await self.observe(BOTH, 'probe', ip='192.0.2.99')
        self.assertEqual(len(rows), 1)
        fresh, = rows
        self.assertNotEqual(first['id'], fresh['id'])
        self.assertEqual(await self.observe(SUITE, 'probe'), rows)
        self.assertEqual(await self.request(first), 'expired')
        self.assertEqual(await self.request(fresh, confirmed=False), 'invalid')
        self.connect.assert_not_called()

        reader = asyncio.StreamReader()
        decision = fixture(service_id=SUITE, bytes=[2])
        writer = Mock(drain=AsyncMock(side_effect=lambda: reader.feed_data(decision)))
        self.connect.return_value = reader, writer
        self.assertEqual(await self.request(fresh), 'declined')
        self.connect.assert_awaited_once()
        chosen, = self.connect.await_args.args
        self.assertEqual((chosen.phone, chosen.link, chosen.pc_id), (SOURCE[0], LINK, PC))
        writer.write.assert_called_once_with(pc_connection_request(PC))
        writer.close.assert_called_once()
        self.assertEqual(await self.observe(SHARE, 'exposed'), [])
        self.assertEqual(await self.observe(BOTH, 'probe'), [])
        self.assertFalse(self.app.busy or self.app.trusted_ids or self.app.decisions)
        self.assertFalse(any(name == 'transfer' for name, _ in self.events))

    async def test_conflicts_and_unsupported_share_profiles_stay_revoked(self):
        for change in (dict(deviceId='def456'), dict(deviceName='Other'), dict(kind='pad'),
                       dict(port=10191), dict(version=5)):
            with self.subTest(change=change):
                await self.app.command(dict(command='scan', value=False))
                await self.app.command(dict(command='scan', value=True))
                first, = await self.observe(BOTH, 'probe')
                self.assertEqual(await self.observe(SHARE, 'exposed', **change), [])
                self.assertEqual(await self.observe(SUITE, 'probe'), [])
                self.assertEqual(await self.request(first), 'expired')
        self.connect.assert_not_called()

    async def test_same_name_cannot_redirect_a_withdrawn_selection(self):
        other = ('192.168.88.33', SOURCE[1])
        first, = await self.observe(SUITE, 'probe')
        self.assertEqual(await self.observe(SHARE, 'exposed'), [])
        self.assertEqual(await self.observe(BOTH, 'probe', source=other), [])
        self.assertEqual(await self.observe(SUITE, 'probe'), [])
        self.assertEqual(await self.request(first), 'expired')
        self.connect.assert_not_called()

    async def test_hidden_source_still_loses_eligibility_on_route_change(self):
        with patch.object(vivo_native, '_TARGET_REFRESH', 0.01):
            first, = await self.observe(SUITE, 'probe')
            self.assertEqual(await self.observe(SHARE, 'exposed'), [])
            self.assertIsNotNone(self.app.vivo._target_monitor)
            with patch.object(vivo_native, 'interfaces', return_value=[]):
                await asyncio.wait_for(self.app.vivo._target_monitor, 1)
        self.assertEqual(await self.observe(BOTH, 'probe'), [])
        self.assertEqual(await self.request(first), 'expired')
        self.connect.assert_not_called()

    async def test_switch_during_connect_never_retargets_the_pending_request(self):
        first, = await self.observe(BOTH, 'probe')
        writer = Mock()

        async def change_services(target):
            self.assertEqual(await self.observe(SHARE, 'exposed'), [])
            await self.observe(SUITE, 'probe')
            return asyncio.StreamReader(), writer

        self.connect.side_effect = change_services
        self.assertEqual(await self.request(first), 'expired')
        writer.write.assert_not_called()
        writer.close.assert_called_once()
        self.assertEqual(len(self.app.vivo.rows()), 1)
        self.assertNotEqual(self.app.vivo.rows()[0]['id'], first['id'])
