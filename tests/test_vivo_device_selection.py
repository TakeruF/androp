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

    async def observe(self, services, marker, *, source=SOURCE, stamp=None, **fields):
        packet = mobile_reply(services=services, exposed=marker, **fields)
        if stamp is not None:
            packet = packet.replace(b'DATE:2026-12-19', b'DATE:' + stamp.encode('ascii'))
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

    async def test_older_probes_cannot_restore_a_withdrawn_row(self):
        first, = await self.observe(SUITE, 'probe', stamp='2026-12-19 23:59:58')
        self.assertEqual(await self.observe(SHARE, 'exposed', stamp='2026-12-19 23:59:59'), [])
        self.assertEqual(await self.observe(SHARE, 'exposed', stamp='2026-12-20 00:00:01'), [])
        for stamp in ('2026-12-19 23:59:58', '2026-12-20 00:00:00'):
            with self.subTest(stamp=stamp):
                self.assertEqual(await self.observe(SUITE, 'probe', stamp=stamp), [])
        fresh, = await self.observe(BOTH, 'probe', stamp='2026-12-20 00:00:02')
        self.assertNotEqual(first['id'], fresh['id'])
        self.assertEqual(await self.request(first), 'expired')
        self.assertEqual(await self.request(fresh, confirmed=False), 'invalid')
        self.connect.assert_not_called()

    async def test_late_share_notice_cannot_hide_a_new_selection(self):
        first, = await self.observe(BOTH, 'exposed', stamp='2026-12-19 10:00:01', kind='pad')
        self.assertEqual(await self.observe(SHARE, 'exposed', stamp='2026-12-19 10:00:03', kind='pad'), [])
        fresh, = await self.observe(SUITE, 'probe', stamp='2026-12-19 10:00:04', kind='pad')
        rows = await self.observe(SHARE, 'exposed', stamp='2026-12-19 10:00:03', kind='pad')
        self.assertEqual(rows, [fresh])
        self.assertNotEqual(first['id'], fresh['id'])
        self.assertEqual(await self.request(first), 'expired')
        self.assertNotIn('2026-12-19', repr(self.events))
        self.connect.assert_not_called()

    async def test_duplicate_or_older_suite_does_not_extend_the_lease(self):
        with patch.object(vivo_native, 'time') as clock:
            clock.monotonic.return_value = 100
            row, = await self.observe(SUITE, 'probe', stamp='2026-12-19 10:00:01')
            selected = self.app.vivo.select(row['id'])
            clock.monotonic.return_value = 102
            self.assertEqual(await self.observe(SUITE, 'probe', stamp='2026-12-19 10:00:03'), [row])
            renewed = self.app.vivo.select(row['id'])
            self.assertGreater(renewed.expires, selected.expires)
            self.assertTrue(self.app.vivo.is_current(selected))
            clock.monotonic.return_value = 105
            for stamp in ('2026-12-19 10:00:03', '2026-12-19 10:00:02'):
                self.assertEqual(await self.observe(SUITE, 'probe', stamp=stamp), [row])
                self.assertEqual(self.app.vivo.select(row['id']).expires, renewed.expires)
            clock.monotonic.return_value = renewed.expires
            self.assertIsNone(self.app.vivo.select(row['id']))
        self.connect.assert_not_called()

    async def test_same_second_switch_still_requires_a_new_handle(self):
        stamp = '2026-12-19 10:00:01'
        first, = await self.observe(SUITE, 'probe', stamp=stamp)
        self.assertEqual(await self.observe(SHARE, 'exposed', stamp=stamp), [])
        fresh, = await self.observe(BOTH, 'probe', stamp=stamp)
        self.assertNotEqual(first['id'], fresh['id'])
        self.assertEqual(await self.request(first), 'expired')
        self.connect.assert_not_called()

    async def test_only_connbase_dates_order_updates_while_hidden(self):
        first, = await self.observe(SUITE, 'probe', stamp='2026-12-19 10:00:01')
        self.assertEqual(await self.observe(SHARE, 'exposed', stamp='2026-12-19 10:00:02'), [])
        self.assertEqual(await self.observe(BOTH, 'exposed', stamp='2026-12-19 10:00:04'), [])
        for unsupported in ('2026-12-20', '2026-12-31 01:00:00+08:00', '2026-12-32 10:00:05'):
            self.assertEqual(await self.observe(SHARE, 'exposed', stamp=unsupported), [])
        self.assertEqual(await self.observe(SUITE, 'probe', stamp='2026-12-19 10:00:03'), [])
        fresh, = await self.observe(SUITE, 'probe', stamp='2026-12-19 10:00:05')
        self.assertNotEqual(first['id'], fresh['id'])
        self.connect.assert_not_called()

    async def test_crossed_share_notice_retires_only_its_own_source(self):
        other = ('192.168.88.33', SOURCE[1])
        first, = await self.observe(SUITE, 'probe', stamp='2030-01-01 10:00:01')
        second = dict(source=other, deviceName='Other', deviceId='def456')
        rows = await self.observe(BOTH, 'probe', stamp='2020-01-01 10:00:01', **second)
        self.assertEqual(len(rows), 2)
        crossed = await self.observe(SHARE, 'exposed', source=other, deviceName='Other',
                                     stamp='2020-01-01 10:00:02')
        self.assertEqual(crossed, [first])
        self.assertEqual(await self.observe(SUITE, 'probe', stamp='2030-01-01 10:00:02'), [first])
        self.assertEqual(await self.observe(BOTH, 'probe', stamp='2020-01-01 10:00:03', **second), [first])
        self.assertEqual(await self.request(rows[1]), 'expired')
        self.connect.assert_not_called()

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
