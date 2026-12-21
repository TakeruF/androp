# SPDX-License-Identifier: GPL-3.0-only
"""Xiaomi beta runtime isolation and ordinary picker/receiver lifecycle."""
import asyncio
import ipaddress
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

SOURCES = Path(__file__).resolve().parents[1] / 'Sources'
sys.path.insert(0, str(SOURCES))
import engine
import native_discovery
import vendor_lan
from lyra_discovery import LyraWLAN
from lyra_receive import LyraReceiver
from network_routes import LANAddress, single_private_link, unique_link_source
from lyra_test_clock import advancing_clock


class BuildIsolation(unittest.TestCase):
    def test_fresh_interpreter_without_other_vendor_transports(self):
        # The PyInstaller hook sets the flag before any module imports. Verify
        # that import order and omissions, independent of the test cache.
        subprocess.run([sys.executable, '-B', '-c', '''
import sys
sys._androp_xiaomi_beta = True
for mod in ("vivo_native", "vivo_request", "vivo_receive", "vivo_discovery",
            "vivo_apple", "vivo_connbase", "honor_native", "honor_contact",
            "transfer_trial", "union_sender", "union_probe", "direct_receive"):
    sys.modules[mod] = None
import engine, native_discovery, vendor_lan
import lyra_receive, lyra_transfer, lyra_advertise
assert set(vendor_lan.GROUPS) == {"lyra"}
model = engine.Engine()
assert model.vivo is model.vivo_requester is model.union_candidates is None
assert model.huawei is not None
'''], cwd=SOURCES, check=True, timeout=20)

    def test_shared_route_guard_rejects_self_addresses_and_ambiguous_paths(self):
        network = ipaddress.ip_network('192.168.10.0/24')
        link = LANAddress('en0', '192.168.10.2', network)
        vpn = LANAddress('utun9', '192.168.10.3', network)
        self.assertEqual(single_private_link([link]), link)
        self.assertIsNone(single_private_link([vpn]))
        self.assertIsNone(single_private_link([link, LANAddress('en1', '192.168.10.3', network)]))
        for address in (link.address, '192.168.10.0', '192.168.10.255', '192.168.11.2'):
            self.assertFalse(unique_link_source(address, link, [link]))
        self.assertFalse(unique_link_source('192.168.10.9', link, [link, vpn]))
        self.assertTrue(unique_link_source('192.168.10.9', link, [link]))


class XiaomiBeta(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.object(sys, '_androp_xiaomi_beta', True, create=True))
        self.enterContext(patch.object(sys, '_androp_vendor_beta', False, create=True))
        self.emit = self.enterContext(patch.object(engine, 'emit'))
        self.observe = self.enterContext(patch.object(native_discovery, 'observe', return_value=[]))
        self.honor = self.enterContext(patch.object(native_discovery, 'observe_honor_lan'))
        self.listen = self.enterContext(patch.object(LyraReceiver, '_listen'))
        self.model = engine.Engine()
        self.huawei_run = self.enterContext(patch.object(self.model.huawei, 'run', new_callable=AsyncMock))
        loop = asyncio.get_running_loop()
        with patch.object(loop, 'connect_read_pipe', new_callable=AsyncMock), \
                patch.object(loop, 'add_signal_handler'), patch.object(loop, 'remove_signal_handler'), \
                patch.object(asyncio.StreamReader, 'readline', return_value=b''), \
                patch.object(self.model, 'scanning', new_callable=AsyncMock):
            await self.model.run()
        self.assertIsInstance(self.model.native_discovery, native_discovery.NativeDiscovery)
        self.assertIsInstance(self.model.lyra_receiver, LyraReceiver)
        self.enterContext(patch.object(sys, 'platform', 'darwin'))

    async def asyncTearDown(self):
        await self.model.command({'command': 'enabled', 'value': False})
        await asyncio.gather(*self.model.jobs, return_exceptions=True)
        self.honor.assert_not_awaited()
        self.huawei_run.assert_not_called()

    async def command(self, name, **fields):
        await self.model.command(dict(command=name, **fields))
        await asyncio.sleep(0)

    def facts(self):
        return [c.kwargs['detail'] for c in self.emit.call_args_list if c.args == ('diagnostic',)]

    async def test_normal_receiver_respects_privacy_sleep_and_picker(self):
        await self.command('configure', trusted_only=True)
        await self.command('enabled', value=True)
        self.listen.assert_not_called()
        await self.command('configure', trusted_only=False, observer_sleep=True)
        self.listen.assert_not_called()
        await self.command('observer_sleep', value=False)
        self.listen.assert_awaited_once()
        await self.command('scan', value=True)
        self.assertIsNone(self.model.lyra_receiver._task)
        self.assertEqual(set(self.model.native_discovery._active), {'lyra'})
        self.assertEqual(self.observe.await_args.kwargs['families'], ('lyra',))
        await self.command('scan', value=False)
        self.assertEqual(self.listen.await_count, 2)
        await self.command('observer_sleep', value=True)
        self.assertIsNone(self.model.lyra_receiver._task)
        await self.command('observer_sleep', value=False)
        self.assertEqual(self.listen.await_count, 3)
        await self.command('configure', trusted_only=True)
        self.assertIsNone(self.model.lyra_receiver._task)
        await self.command('configure', huawei_enabled=False)
        self.assertIsNone(self.model.lyra_receiver._task)
        self.assertEqual(self.listen.await_count, 3)

    async def test_no_background_huawei_or_trial(self):
        await self.command('enabled', value=True)
        with patch.object(self.model, '_observe_huawei_receiver') as background, \
                patch.object(self.model._wake_scan, 'wait', side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                await self.model.scanning()
            background.assert_not_called()
        for name in ('trial', 'vivo_accept', 'honor_accept', 'direct_offer'):
            await self.command(name, action='scan')
        self.assertIsNone(self.model.trial)
        self.assertIsNone(self.model.union_candidates)
        self.assertIsNone(self.model.vivo)
        self.assertIsNone(self.model.direct)
        with patch.object(vendor_lan, 'observe', side_effect=OSError('no interface')) as observe:
            await self.model.check_vendor_lan()
            observe.assert_awaited_once_with(families=('lyra',))
            self.assertIn('lan_lyra_unavailable', self.facts())
            self.assertNotIn('lan_honor_unavailable', self.facts())

    async def test_empty_and_successful_picker_windows_record_only_fixed_events(self):
        routed = False
        async def discovery(*, on_result, on_lyra, **kwargs):
            on_result('lan_lyra_listening')
            on_result('lan_lyra_search')
            on_lyra(LyraWLAN(6600, 'test peer', 60, 1 if routed else 21), '192.168.0.44', 'en0', 0)
            return ['lan_lyra_listening', 'lan_lyra_search']
        self.observe.side_effect = discovery
        await self.command('enabled', value=True)
        await self.command('scan', value=True)
        self.assertIn('lan_lyra_no_peer', self.facts())
        self.assertIn('lan_lyra_type_excluded', self.facts())
        self.assertNotIn('lan_lyra_peer', self.facts())
        self.assertEqual(self.model.native_discovery.rows(), [])
        await self.command('scan', value=False)
        self.emit.reset_mock()
        routed = True
        await self.command('scan', value=True)
        self.assertIn('lan_lyra_peer', self.facts())
        self.assertNotIn('lan_lyra_no_peer', self.facts())
        peer, = self.model.native_discovery.rows()
        self.assertEqual(set(peer), {'id', 'name', 'brand', 'kind'})
        self.assertTrue(peer['id'].startswith('lyra:'))
        self.assertEqual(peer['brand'], 'Xiaomi')
        with patch('lyra_transfer.send_selected') as send:
            await self.model.send(peer['id'], ['fixture.txt'])
            self.assertEqual(send.await_args.args[2].port, 6600)
        await self.command('scan', value=False)
        self.assertIsNone(self.model.native_discovery.select(peer['id']))
        diagnostics = [c.kwargs for c in self.emit.call_args_list if c.args == ('diagnostic',)]
        for private in ('test peer', '192.168.0.44', peer['id']):
            self.assertNotIn(private, str(diagnostics))

    async def test_picker_retries_are_spaced_bounded_and_can_find_a_late_peer(self):
        async def discovery(*, on_result, on_lyra, duration, families, active_lyra):
            self.assertEqual((duration, families, active_lyra), (20, ('lyra',), True))
            on_result('lan_lyra_listening')
            on_result('lan_lyra_txt_mi')
            if self.observe.await_count == 2:
                on_lyra(LyraWLAN(6600, 'private', 60, 1), '192.168.0.44', 'en0', 0)
            return ['lan_lyra_listening']

        self.observe.side_effect = discovery
        await self.command('enabled', value=True)
        with patch.object(native_discovery, 'asyncio', wraps=asyncio) as clock:
            # Simulate an early return, then full windows. Never sleep in real time.
            clock.get_running_loop.return_value = MagicMock()
            clock.get_running_loop.return_value.time.side_effect = (
                0, 1, 20, 40, 40, 60, 60, 80, 80, 100, 100)
            clock.sleep = AsyncMock()
            await self.command('scan', value=True)
            await self.command('scan', value=True)
            self.assertEqual([call.args[0] for call in clock.sleep.await_args_list], [19, 0, 0, 0, 0])
        self.assertEqual(self.observe.await_count, 6)
        self.assertCountEqual(self.facts(), [
            'lan_lyra_listening', 'lan_lyra_txt_mi', 'lan_lyra_no_peer',
            'lan_lyra_search_retry', 'lan_lyra_peer'])
        peer, = self.model.native_discovery.rows()
        self.assertEqual(peer['name'], 'private')
        await self.command('scan', value=False)
        self.assertIsNone(self.model.native_discovery.select(peer['id']))
        await self.command('scan', value=True)
        self.assertEqual(self.observe.await_count, 7)

    async def test_no_peer_does_not_imply_a_successful_query(self):
        link = LANAddress('en0', '192.168.0.2', ipaddress.ip_network('192.168.0.0/24'))
        async def silent(*args):
            await asyncio.Future()
        with patch.object(vendor_lan, 'interfaces', return_value=[link]), \
                patch.object(vendor_lan, 'listener', return_value=MagicMock()), \
                patch.object(asyncio.get_running_loop(), 'sock_recvfrom', silent), \
                patch.object(vendor_lan, '_query_lyra', side_effect=PermissionError) as query, \
                advancing_clock():
            events = await asyncio.wait_for(vendor_lan.observe(.02, families=('lyra',), active_lyra=True), 1)
            self.assertIn('lan_lyra_listening', events)
            self.assertIn('lan_lyra_partial_denied', events)
            self.assertNotIn('lan_lyra_search', events)
            query.side_effect = None
            events = await asyncio.wait_for(vendor_lan.observe(.02, families=('lyra',), active_lyra=True), 1)
            self.assertEqual(events, ['lan_lyra_listening', 'lan_lyra_search'])

    async def test_transient_listener_error_retries_without_exposing_details(self):
        await self._assert_listener_recovers(OSError('private.local'))

    async def test_ifconfig_timeout_retries_without_exposing_details(self):
        await self._assert_listener_recovers(subprocess.TimeoutExpired('ifconfig private.local', 3))

    async def test_ifconfig_nonzero_exit_retries_without_exposing_details(self):
        await self._assert_listener_recovers(subprocess.CalledProcessError(1, 'ifconfig private.local'))

    async def _assert_listener_recovers(self, error):
        self.observe.side_effect = [error, ['lan_lyra_listening']]
        await self.command('enabled', value=True)
        with patch.object(native_discovery, '_XIAOMI_WINDOWS', 2), \
                patch.object(native_discovery, 'asyncio', wraps=asyncio) as clock:
            clock.sleep = AsyncMock()
            await self.command('scan', value=True)
            clock.sleep.assert_awaited_once()
            self.assertGreater(clock.sleep.await_args.args[0], 0)
        self.assertEqual(self.observe.await_count, 2)
        self.assertCountEqual(self.facts(), ['lan_lyra_unavailable', 'lan_lyra_search_retry',
                                            'lan_lyra_no_peer'])
        self.assertNotIn('private.local', str(self.emit.call_args_list))

    async def test_beta_failure_fields_exclude_peer_details(self):
        self.assertEqual(engine.transfer_failure_fields(PermissionError('private file'))['failure_kind'],
                         'permission')
        self.assertNotIn('private file', str(engine.transfer_failure_fields(PermissionError('private file'))))
