# SPDX-License-Identifier: GPL-3.0-only
"""The ordinary receiver and picker own their respective LAN observers."""
import asyncio
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import engine
import native_discovery as native
from lyra_discovery import LyraWLAN


class NativeDiscoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.emit = self.enterContext(patch.object(engine, 'emit'))
        self.enterContext(patch.object(sys, '_androp_vendor_beta', False, create=True))
        self.model = engine.Engine()
        self.model._observe_enabled = True
        self.model.native_discovery = native.NativeDiscovery(self.model, self.emit)
        self.sync = self.model._sync_receive_observer
        self.honor, self.lyra = [], []
        self.finish = asyncio.Event()

        self.searches = []
        self.visibility = []
        async def listen(record, *, searching, on_visibility, responder):
            self.responder = responder
            self.visibility.append(on_visibility)
            self.searches.append(searching)
            self.honor.append(record)
            await asyncio.Future()

        async def observe(*, duration, families, on_result, active_lyra, on_lyra):
            self.assertTrue(active_lyra)
            self.found = on_lyra
            self.lyra.append((duration, families, on_result))
            await self.finish.wait()
            return []

        self.enterContext(patch.object(native, 'observe_honor_lan', listen))
        self.enterContext(patch.object(native, 'observe', observe))

    async def asyncTearDown(self):
        self.model._observe_enabled = False
        self.sync()
        await asyncio.gather(*self.model.jobs, return_exceptions=True)

    async def test_single_window_deduplication_completion_and_reopening(self):
        self.sync()
        await asyncio.sleep(0)
        self.assertEqual((len(self.honor), self.lyra), (1, []))
        self.model.discovering = True
        self.sync()
        self.sync()
        await asyncio.sleep(0)
        self.assertEqual(len(self.lyra), 1)
        duration, families, callback = self.lyra[0]
        self.assertEqual((duration, families), (20, ('lyra',)))
        callback('lan_lyra_listening')
        callback('lan_lyra_listening')
        self.emit.assert_called_once_with('diagnostic', detail='lan_lyra_listening', phase='discovery')
        self.finish.set()
        await asyncio.sleep(0)
        self.sync()
        await asyncio.sleep(0)
        self.assertEqual(len(self.lyra), 1)
        self.model.discovering = False
        self.sync()
        self.model.reset_scan_session()
        self.model.discovering = True
        self.sync()
        await asyncio.sleep(0)
        self.assertEqual((len(self.lyra), len(self.honor)), (2, 1))
        self.emit.reset_mock()
        callback('lan_lyra_unavailable')
        self.emit.assert_not_called()
        self.lyra[-1][2]('lan_lyra_listening')
        self.emit.assert_called_once_with('diagnostic', detail='lan_lyra_listening', phase='discovery')

    async def test_public_search_ends_before_next_udp_receive_even_on_fast_reopen(self):
        self.sync()
        await asyncio.sleep(0)
        search, = self.searches
        self.assertIsNone(search())
        for value in (True, True):
            await self.model.command(dict(command='scan', value=value))
            self.assertEqual(search(), 1)
            self.assertEqual(self.model._picker_search(), search())
        await self.model.command(dict(command='scan', value=False))
        self.assertIsNone(search())
        await self.model.command(dict(command='scan', value=True))
        self.assertEqual(search(), 2)
        self.model.trusted_only = True
        self.sync()
        self.assertIsNone(self.model._picker_search())
        self.model.trusted_only = False
        self.sync()
        await asyncio.sleep(0)
        self.assertIsNone(search())
        self.assertEqual(self.searches[-1](), 3)

    async def test_xiaomi_retry_wait_is_cancelled_on_close_or_suspension(self):
        self.model.native_discovery = registry = native.NativeDiscovery(self.model, self.emit, lyra_only=True)
        self.finish.set()  # No links. The first window ends immediately.
        for key, value in (('discovering', False), ('_observer_sleep', True),
                           ('scan_enabled', False), ('outgoing', {'id': {}})):
            with self.subTest(key=key):
                self.model.discovering = True
                count = len(self.lyra)
                self.sync()
                await asyncio.sleep(0)
                task = registry._active['lyra']
                self.assertFalse(task.done())
                self.assertEqual(len(self.lyra), count + 1)
                _, _, previous = self.lyra[-1]
                stale_found = self.found
                with patch.object(self.model, key, value):
                    self.sync()
                    await asyncio.sleep(0)
                    self.assertTrue(task.cancelled())
                    self.assertNotIn('lyra', registry._active)
                self.emit.reset_mock()
                previous('lan_lyra_txt_mi')
                stale_found(LyraWLAN(6045, 'private', 30, 1), '192.168.1.9', 'en0', 0)
                self.assertFalse(registry.rows())
                self.emit.assert_not_called()
                self.assertEqual(len(self.lyra), count + 1)
        self.assertFalse(self.honor)

    async def test_lan_signals_explain_an_empty_picker_but_never_create_recipients(self):
        self.sync()
        await asyncio.sleep(0)
        signal = self.honor[0]
        signal('lan_honor_peer')
        self.assertFalse(self.model.native_discovery.signals())
        await self.model.command(dict(command='scan', value=True))
        for ignored in ('lan_honor_response', 'lan_honor_search', 'lan_honor_query', 'lan_vivo_search'):
            self.model.scan_diagnostic(ignored)
        self.assertFalse(self.model.native_discovery.signals())
        signal('lan_honor_limited')
        self.assertFalse(self.model.native_discovery.signals())
        self.visibility[0](1, frozenset(['honor_limited']))
        self.model.scan_diagnostic('lan_vivo_pad_pcsuite')
        self.model.scan_diagnostic('lan_vivo_mobile_share_only')
        self.model.publish_peers()
        last = self.emit.call_args.kwargs
        self.assertEqual(last['lan_signals'], ['honor_limited', 'vivo', 'vivo_suite'])
        self.assertEqual(last['peers'], [])
        self.assertFalse(self.model.devices)
        self.visibility[0](1, frozenset(['honor', 'honor_rechecked']))
        self.assertEqual(self.emit.call_args.kwargs['lan_signals'], ['honor', 'honor_rechecked', 'vivo', 'vivo_suite'])
        self.visibility[0](1, frozenset())
        with patch('native_discovery.time.monotonic', return_value=native.time.monotonic() + 21):
            self.model.publish_peers()
            self.assertNotIn('lan_signals', self.emit.call_args.kwargs)
        await self.model.command(dict(command='scan', value=False))
        await self.model.command(dict(command='scan', value=True))
        self.visibility[0](1, frozenset(['honor']))
        self.assertFalse(self.model.native_discovery.signals())

    async def test_vivo_listener_error_lasts_only_for_current_search_and_is_not_a_peer(self):
        for code, hint in [('lan_vivo_port_busy', 'vivo_port_busy'), ('lan_vivo_denied', 'vivo_denied')]:
            await self.model.command(dict(command='scan', value=True))
            self.assertEqual(self.model.native_discovery.signals(), [])
            self.model.scan_diagnostic(code)
            with patch('native_discovery.time.monotonic', return_value=native.time.monotonic() + 40):
                self.model.publish_peers()
                self.assertEqual(self.emit.call_args.kwargs['lan_signals'], [hint])
                self.assertEqual(self.emit.call_args.kwargs['peers'], [])
                self.assertNotIn('vivo_requests', self.emit.call_args.kwargs)
            await self.model.command(dict(command='scan', value=False))
            self.assertEqual(self.model.native_discovery.signals(), [])

    async def test_bluetooth_failure_does_not_hide_a_live_lan_target_during_retry(self):
        self.model.discovering = True
        self.sync()
        await asyncio.sleep(0)
        self.found(LyraWLAN(6045, 'Phone', 20, 1), '192.168.1.40', 'en0', 0)
        target, = self.model.native_discovery.rows()
        self.emit.reset_mock()
        with patch.object(sys, '_androp_vendor_beta', True), \
                patch.object(engine, 'BleakScanner', side_effect=PermissionError()), \
                patch.object(self.model, '_wait_picker', side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                await self.model.scanning()
        self.assertEqual(self.emit.call_args.kwargs['peers'], [target])
        self.assertFalse(self.model.devices)

    async def test_restricted_visibility_stops_honor_and_ignores_late_callbacks(self):
        self.model.discovering = True
        self.sync()
        await asyncio.sleep(0)
        previous = self.honor[0]
        self.model.trusted_only = True
        self.sync()
        self.model.trusted_only = False
        self.model.huawei_enabled = False
        self.sync()
        await asyncio.sleep(0)
        self.assertEqual(len([t for t in self.model.jobs if not t.done()]), 1)
        self.model.huawei_enabled = True
        self.sync()
        await asyncio.sleep(0)
        self.assertEqual((len(self.lyra), len(self.honor)), (1, 2))
        previous('lan_honor_listening')
        self.emit.assert_not_called()
        self.honor[-1]('lan_honor_listening')
        self.emit.assert_called_once_with('diagnostic', detail='lan_honor_listening', phase='discovery')

    async def test_exclusive_work_sleep_and_master_switch_stop_both(self):
        pending = Mock()
        pending.done.return_value = False
        self.model.discovering = True
        for key, value in (('_observe_enabled', False), ('scan_enabled', False),
                           ('_observer_sleep', True), ('_observer_handoffs', 1),
                           ('session', {'id': 'other'}), ('outgoing', {'id': {}}),
                           ('trial', SimpleNamespace(job=pending)), ('lan_check', pending)):
            with self.subTest(key=key):
                self.sync()
                await asyncio.sleep(0)
                tasks = [t for t in self.model.jobs if not t.done()]
                self.assertEqual(len(tasks), 2)
                with patch.object(self.model, key, value):
                    self.sync()
                    await asyncio.sleep(0)
                    self.assertTrue(all(t.cancelled() for t in tasks))
                    self.assertFalse(any(not t.done() for t in self.model.jobs))

    async def test_listener_failure_contains_only_fixed_codes(self):
        self.model.discovering = True
        with patch.object(native, 'observe', side_effect=OSError('secret.local')), \
                patch.object(native, 'observe_honor_lan', side_effect=ValueError('private packet')):
            self.sync()
            await asyncio.gather(*self.model.jobs)
        self.assertCountEqual([c.kwargs for c in self.emit.call_args_list], [
            dict(phase='discovery', detail='lan_lyra_unavailable'),
            dict(phase='discovery', detail='lan_honor_unavailable')])

    async def test_listener_interruption_clears_visibility_and_allows_restart(self):
        async def interrupted(record, *, searching, on_visibility, responder):
            on_visibility(searching(), frozenset(['honor']))
            raise ValueError('private packet')

        self.model.discovering = True
        with patch.object(native, 'observe_honor_lan', interrupted):
            self.sync()
            await asyncio.sleep(0)
        self.assertFalse(self.model.native_discovery.signals())
        self.assertNotIn('private', repr(self.emit.call_args_list))
        self.model.discovering = False
        self.sync()
        await asyncio.sleep(0)
        self.assertEqual(len(self.honor), 1)

    async def test_picker_scopes_handles_and_never_merges_ble_by_label(self):
        self.model.discovering = True
        self.model.union_candidates = Mock()
        self.model.union_candidates.rows.return_value = [dict(id='union:ignored', brand='REDMI', name='同名')]
        registry = self.model.native_discovery
        self.sync()
        await asyncio.sleep(0)
        found = self.found
        endpoint = ('192.168.1.40', 'en0', 0)
        found(LyraWLAN(6045, 'Mac', 20, 14), *endpoint)
        self.assertFalse(registry.rows())
        found(LyraWLAN(6045, '同名', 20, 1), *endpoint)
        row, = self.emit.call_args.kwargs['peers']
        self.assertEqual(set(row), {'name', 'id', 'brand', 'kind'})
        self.assertNotIn(endpoint[0], str(row))
        self.assertTrue(row['id'].startswith('lyra:'))
        found(LyraWLAN(6045, '同名', 25, 1), *endpoint)
        self.assertEqual(registry.rows(), [row])
        found(LyraWLAN(6046, '同名', 20, 1), *endpoint)
        self.assertIsNone(registry.select(row['id']))
        current, = registry.rows()
        self.assertEqual(registry.select(current['id']).port, 6046)
        with patch('native_discovery.time.monotonic', return_value=registry.select(current['id']).expires):
            self.assertIsNone(registry.select(current['id']))
        self.model.discovering = False
        self.sync()
        found(LyraWLAN(6046, '同名', 20, 1), *endpoint)
        self.assertFalse(registry.rows())
