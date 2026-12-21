# SPDX-License-Identifier: GPL-3.0-only
"""File handoffs in the ordinary vendor picker. Virtual time, in-memory UDP only."""
import asyncio
from collections import Counter
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / 'Sources'), str(HERE)]
import engine
import honor_native as honor
import native_discovery as native
import vivo_native as vivo
import vivo_request
from test_honor_native import query
from test_lyra_final_query import MemoryLoop
from test_vivo_native import LINK, SOURCE, SUITE, mobile_reply


class Clock:
    now = 0

    def select(self, timeout):
        if timeout is None:
            raise AssertionError('unbounded wait')
        self.now += timeout
        return ()

    def close(self):
        pass


class Wire:
    def __init__(self, test, family):
        self.test, self.family = test, family
        self.inbox = asyncio.Queue()

    def setsockopt(self, *args):
        pass

    def close(self):
        pass

    def sendto(self, data, address):
        if self.family == 'vivo':
            kind = 'query' if data.startswith(b'M-SEARCH ') else 'probe'
            if self.test.online and kind == 'query':
                self.inbox.put_nowait((mobile_reply(services=SUITE), SOURCE))
        else:
            kind = 'broadcast' if address[0] == str(LINK.network.broadcast_address) else 'recheck'
            if self.test.online:
                reply = query(reply=True, flags=self.test.scope, token=data[4:12])
                self.inbox.put_nowait((reply, (SOURCE[0], honor.HONOR_DISCOVERY_PORT)))
        self.test.sent[kind] += 1
        return len(data)


async def receive(sock, size):
    return await sock.inbox.get()


class VendorPickerRefresh(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.loop = MemoryLoop(selector=self.clock)
        self.addCleanup(self.loop.close)
        self.loop.time = lambda: self.clock.now
        self.loop.sock_recvfrom = receive
        self.errors, self.status = [], []
        self.loop.set_exception_handler(lambda loop, context: self.errors.append(context))
        self.sent = Counter()
        self.online, self.scope, self.link_at = False, b'\0', 0
        self.rows, self.labels, self.row_snapshots = [], [], []
        self.lyra = AsyncMock(return_value=[])
        for obj, name, value in (
            (sys, '_androp_vendor_beta', True), (sys, '_androp_xiaomi_beta', False),
            (Path, 'home', lambda: HERE), (engine, 'Keys', object), (engine, 'emit', self.emit),
            (asyncio, 'to_thread', self.local_info), (native, 'observe', self.lyra),
            (vivo, '_listener', lambda link: Wire(self, 'vivo')),
            (honor, '_listener', lambda link: Wire(self, 'honor')),
        ):
            self.enterContext(patch.object(obj, name, value, create=True))
        for mod in (engine, native, vivo, honor):
            self.enterContext(patch.object(mod, 'time', SimpleNamespace(monotonic=self.loop.time)))
        self.app = engine.Engine()
        self.app._observe_enabled = True
        self.app.native_discovery = self.discovery = native.NativeDiscovery(self.app, self.emit)
        self.runner = self.loop.create_task(self.app.vivo.run())
        self.addCleanup(self.stop)

    async def local_info(self, fn, *args):
        if fn is vivo.interfaces or fn is honor.interfaces:
            return [LINK] if self.clock.now >= self.link_at else []
        if fn is honor.wifi_channel:
            return None
        raise AssertionError('unexpected system query')

    def emit(self, event, **values):
        if event == 'peers':
            self.rows = values.get('vivo_requests', [])
            self.row_snapshots.append(tuple(row['id'] for row in self.rows))
            self.labels = values.get('lan_signals', [])
            if values['peers']:
                self.errors.append('unexpected file recipient')
        elif event == 'vivo_request_status':
            self.status.append(values['code'])
        elif event in ('transfer', 'error'):
            self.errors.append(event)

    def stop(self):
        self.app._observe_enabled = False
        self.loop.call_soon(self.app._sync_receive_observer)
        self.loop.call_soon(self.runner.cancel)
        self.advance(0)
        self.assertTrue(self.runner.cancelled())
        self.assertFalse(asyncio.all_tasks(self.loop))
        self.assertFalse(self.errors)
        self.assertFalse(self.app.decisions or self.app.busy or self.app.trusted_ids)
        self.assertIsNone(self.app.vivo_requester.job)

    def advance(self, seconds):
        self.loop.run_until_complete(asyncio.sleep(seconds))

    def scan(self, value=True, *, repeat=1, **options):
        async def issue():
            for _ in range(repeat):
                await self.app.command(dict(command='scan', value=value, **options))
        self.loop.run_until_complete(issue())

    def test_late_phones_appear_once_only_after_new_selection(self):
        lyra_times = []

        async def observe_lyra(*args, **kwargs):
            lyra_times.append(self.clock.now)
            return []

        self.lyra.side_effect = observe_lyra
        self.scan()
        self.advance(3)
        self.assertEqual(lyra_times, [0])
        self.scan()
        self.advance(58)
        self.assertEqual(lyra_times, [0, 20, 40, 60])
        self.assertEqual(self.sent, Counter(query=1, probe=1, broadcast=3))
        self.sent.clear()
        self.online = True
        owners = self.discovery._active.copy()
        picker = self.app.picker_token
        self.app.scan_token = radio = object()
        self.app.huawei._nearby_scan = picker
        self.scan()
        for invalid in (None, False, 'true', 1):
            self.scan(file_handoff=invalid)
        self.scan(value=1, file_handoff=True)
        self.advance(2)
        self.assertEqual(self.app._picker_search(), 1)
        self.assertFalse(self.sent or self.rows or self.labels)
        self.assertEqual(lyra_times, [0, 20, 40, 60])
        self.scan(file_handoff=True, repeat=40)
        self.advance(2)
        self.assertEqual(lyra_times, [0, 20, 40, 60])
        self.assertEqual(self.sent, Counter(query=1, probe=1, broadcast=1, recheck=1))
        self.assertEqual(self.app._picker_search(), 2)
        self.assertEqual(len(self.rows), 1)
        self.assertIn('honor_rechecked', self.labels)
        self.assertFalse(self.status)
        self.assertIs(self.app.picker_token, picker)
        self.assertIs(self.app.scan_token, radio)
        self.assertIs(self.app.huawei._nearby_scan, picker)
        self.assertEqual(self.discovery._active, owners)
        self.advance(60)
        self.assertEqual(self.sent, Counter(query=1, probe=1, broadcast=3, recheck=1))
        self.assertFalse(self.rows or self.discovery.signals())
        self.assertEqual(lyra_times, [0, 20, 40, 60, 80, 100])
        self.assertEqual(self.lyra.await_count, 6)
        self.scan(file_handoff=True, repeat=40)
        self.advance(60)
        self.assertEqual(lyra_times, [0, 20, 40, 60, 80, 100])
        self.assertEqual(self.lyra.await_count, 6)
        self.assertTrue(any(self.row_snapshots))
        for rows in self.row_snapshots:
            self.assertEqual(len(rows), len(set(rows)))

    def test_no_reply_no_rows_and_no_queued_retry(self):
        self.scan(file_handoff=True)
        self.advance(3)
        self.scan(file_handoff=True, repeat=10)
        self.advance(58)
        self.assertEqual(self.app._picker_search(), 1)
        self.sent.clear()
        self.scan(file_handoff=True)
        self.advance(60)
        self.assertEqual(self.sent, Counter(query=1, probe=1, broadcast=3))
        self.assertFalse(self.rows or self.labels or self.status)

    def test_late_honor_start_keeps_all_five_limited_rounds(self):
        self.link_at, self.online, self.scope = 1, True, b'\x04'
        self.scan()
        self.advance(31)  # first usable link at 15, extended search until 40
        self.assertIn('honor_limited', self.labels)
        self.scan(file_handoff=True)
        self.advance(15)
        self.assertEqual(self.sent, Counter(broadcast=5))
        self.assertEqual(self.app._picker_search(), 1)
        self.scan(file_handoff=True)
        self.advance(2)
        self.assertEqual(self.sent, Counter(query=1, probe=1, broadcast=6))

    def test_slow_vivo_setup_does_not_cut_short_its_search(self):
        async def delayed(fn, *args):
            if fn is vivo.interfaces and self.clock.now == 0:
                await asyncio.sleep(12)
            return await self.local_info(fn, *args)

        with patch.object(vivo, 'interfaces', object()), patch.object(asyncio, 'to_thread', delayed):
            self.scan()
            self.advance(26)
            self.scan(file_handoff=True)
            self.advance(10)
            self.assertEqual(self.sent, Counter(query=1, probe=1, broadcast=3))
            self.assertEqual(self.app._picker_search(), 1)
            self.scan(file_handoff=True)
            self.advance(2)
            self.assertEqual(self.sent, Counter(query=2, probe=2, broadcast=4))

    def test_live_target_survives_then_old_selection_expires(self):
        self.online = True
        self.scan()
        self.advance(30)
        old = self.rows[0]['id']
        self.scan(file_handoff=True)
        self.assertIsNotNone(self.app.vivo.select(old))
        self.advance(10)
        self.assertFalse(self.rows)
        self.scan(file_handoff=True)
        self.advance(2)
        self.assertEqual(len(self.rows), 1)
        self.assertNotEqual(self.rows[0]['id'], old)
        self.assertIsNone(self.app.vivo.select(old))
        self.assertFalse(self.status)
        with patch.object(vivo_request, '_connect') as connect:
            self.loop.run_until_complete(self.app.command(dict(
                command='vivo_request', id=old, attempt='a'*32, confirmed=True)))
            connect.assert_not_called()
        self.assertEqual(self.status, ['expired'])

    def test_waiting_for_connection_reply_is_not_an_empty_picker(self):
        self.online = True
        self.scan()
        self.advance(30)
        writer = Mock(drain=AsyncMock())
        async def connect(target):
            return asyncio.StreamReader(), writer
        with patch.object(vivo_request, '_connect', connect):
            job = self.loop.create_task(self.app.command(dict(
                command='vivo_request', id=self.rows[0]['id'], attempt='a'*32, confirmed=True)))
            self.advance(10)
            self.assertFalse(self.rows)
            self.assertEqual(self.status, ['connecting', 'sent'])
            self.sent.clear()
            self.scan(file_handoff=True)
            self.advance(2)
            self.assertIs(self.app.vivo_requester.job, job)
            self.assertFalse(job.done())
            self.app.vivo_requester.cancel('a'*32)
            self.advance(40)
            self.assertTrue(job.cancelled())
            self.assertFalse(self.sent)
            self.assertEqual(self.status[-1], 'cancelled')

    def test_stop_and_reopen_still_start_only_one_new_search(self):
        self.scan()
        self.advance(61)
        self.sent.clear()
        first = self.app.picker_token
        self.scan(False, file_handoff=True)
        self.advance(2)
        self.assertIsNone(self.app._picker_search())
        self.assertFalse(self.sent)
        self.scan()
        self.advance(2)
        self.assertIsNot(self.app.picker_token, first)
        self.assertEqual(self.app._picker_search(), 2)
        self.assertEqual(self.sent, Counter(query=1, probe=1, broadcast=1))

    def test_suspend_before_the_new_queries_run(self):
        self.scan()
        self.advance(61)
        self.sent.clear()

        async def suspend():
            await self.app.command(dict(command='scan', value=True, file_handoff=True))
            self.assertEqual(self.app._picker_search(), 2)
            await self.app.command(dict(command='observer_sleep', value=True))

        self.loop.run_until_complete(suspend())
        self.advance(60)
        self.assertIsNone(self.app._picker_search())
        self.assertFalse(self.sent or self.rows or self.labels)

    def test_handoff_obeys_each_public_discovery_gate(self):
        pending = self.loop.create_future()
        for flag, value in (('_observe_enabled', False), ('scan_enabled', False),
                            ('huawei_enabled', False), ('trusted_only', True),
                            ('_observer_sleep', True), ('_observer_handoffs', 1),
                            ('session', {'id': 'busy'}), ('outgoing', {'id': {}}),
                            ('lan_check', pending), ('trial', SimpleNamespace(job=pending))):
            with self.subTest(flag=flag):
                self.scan()
                self.advance(61)
                self.sent.clear()
                with patch.object(self.app, flag, value):
                    self.scan(file_handoff=True)
                    self.advance(30)
                    self.assertIsNone(self.app._picker_search())
                    self.assertFalse(self.sent)

    def test_failed_listener_hint_is_cleared_on_refresh(self):
        with patch.object(vivo, '_listener', side_effect=PermissionError) as listener:
            self.scan()
            self.advance(3)
            self.scan(file_handoff=True, repeat=40)
            self.advance(58)
            listener.assert_called_once()
        self.assertIn('vivo_denied', self.labels)
        self.scan(file_handoff=True)
        self.advance(2)
        self.assertFalse(self.labels)
        self.assertEqual(self.sent['query'], 1)

    def test_only_vendor_beta_honors_handoff(self):
        self.scan()
        self.advance(61)
        self.sent.clear()
        with patch.object(sys, '_androp_vendor_beta', False):
            self.scan(file_handoff=True)
            self.advance(2)
        self.assertEqual(self.app._picker_search(), 1)
        self.assertFalse(self.sent)

    def test_xiaomi_scan_reopens_its_own_windows_with_or_without_flag(self):
        with patch.object(sys, '_androp_vendor_beta', False), patch.object(sys, '_androp_xiaomi_beta', True):
            app = engine.Engine()
            self.assertIsNone(app.vivo)
            app._observe_enabled = True
            app.native_discovery = native.NativeDiscovery(app, self.emit, lyra_only=True)
            try:
                for index, extra in enumerate(({}, {}, dict(file_handoff=True)), 1):
                    self.loop.run_until_complete(app.command(dict(command='scan', value=True, **extra)))
                    self.advance(121)
                    self.assertEqual(app._picker_search(), 1)
                    self.assertEqual(self.lyra.await_count, 6 * index)
                    self.assertFalse(self.sent)
            finally:
                self.loop.run_until_complete(app.command(dict(command='scan', value=False)))


class FileSelection(unittest.TestCase):
    def test_only_confirmed_selection_marks_a_vendor_picker(self):
        swift = (HERE.parent / 'Sources/main.swift').read_text()
        select = swift.split('private func selectFiles(', 1)[1].split('\n    }', 1)[0]
        self.assertIn('showRecipients(fileHandoff: true)', select)
        self.assertEqual(swift.count('showRecipients(fileHandoff: true)'), 1)
        pick = swift.split('func pickAndSend()', 1)[1].split('\n    }', 1)[0]
        self.assertLess(pick.index('guard panel.runModal() == .OK else { return }'), pick.index('selectFiles(urls)'))
        self.assertIn('func showSendProgress() { showRecipients() }', swift)
        picker = swift.split('func showRecipients(fileHandoff: Bool = false)', 1)[1].split('\n    }', 1)[0]
        self.assertIn('#if VENDOR_BETA', picker.split('"file_handoff"')[0].split('#endif')[-1])
        self.assertIn('fileHandoff && canUseVendorPicker && vivoAttempt == nil', picker)
        self.assertIn('if refresh { scan["file_handoff"] = true }', picker)
        self.assertIn('command(scan)', picker)
        self.assertEqual(swift.count('"file_handoff"'), 1)

    def test_only_connection_requests_require_prior_visibility(self):
        swift = (HERE.parent / 'Sources/main.swift').read_text()
        gate = swift.split('private var mayRequestVivo: Bool {', 1)[1].split('\n    }', 1)[0]
        self.assertIn('recipientPanel?.isVisible == true && canUseVendorPicker', gate)
        shared = swift.split('private var canUseVendorPicker: Bool {', 1)[1].split('\n    }', 1)[0]
        self.assertNotIn('isVisible', shared)
        for condition in ('engineReady', '!trustedOnly', '!busy', '!asleep', '!terminating',
                          '!checkingLAN', '!trial.running', '!vendorSession.running', '!radioStage.running',
                          '!selectedFiles.isEmpty', 'outgoing.isEmpty', 'betaRadioAvailable'):
            self.assertIn(condition, shared)
        for action in ('confirmVivoRequest', 'requestVivo'):
            body = swift.split('func ' + action + '(', 1)[1].split('\n    }', 1)[0]
            self.assertIn('guard mayRequestVivo, vivoAttempt == nil', body)

    def test_retire_only_a_finished_result_on_file_selection(self):
        swift = (HERE.parent / 'Sources/main.swift').read_text()
        select = swift.split('private func selectFiles(', 1)[1].split('\n    }', 1)[0]
        self.assertIn('if !selectedFiles.isEmpty && vivoAttempt == nil && vivoRequest != nil', select)
        self.assertLess(select.index('addFiles(urls'), select.index('vivoRequest = nil'))
        self.assertLess(select.index('vivoRequest = nil'), select.index('showRecipients('))
        self.assertNotIn('resetVivoRequest()', select)


if __name__ == '__main__':
    unittest.main()
