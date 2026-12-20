# SPDX-License-Identifier: GPL-3.0-only
"""Repeated file handoffs in one Xiaomi picker, on a virtual clock."""
import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

if __package__:
    from .test_lyra_final_query import Replay
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_lyra_final_query import Replay
import native_discovery as native
from lyra_discovery import LyraWLAN


def phone(port=4660, ttl=60):
    return LyraWLAN(port, 'Phone', ttl, 1, record_tag=b'txt', owners=frozenset({b'phone'}))


ROUTE = ('10.2.0.8', 'en2', 0)


class ReopenTests(unittest.TestCase):
    def setUp(self):
        self.replay = replay = Replay()
        self.picker = replay.picker
        self.windows = []
        self.enterContext(patch.object(native, 'time', SimpleNamespace(monotonic=replay.loop.time)))
        self.enterContext(patch.object(native, 'observe', self.observe))
        self.addCleanup(replay.loop.close)
        self.addCleanup(self.stop)

    async def observe(self, *, duration, on_lyra, on_result, **kwargs):
        self.windows.append((self.replay.now, on_lyra, on_result))
        await asyncio.sleep(duration)
        return ['lan_lyra_listening']

    def advance(self, seconds=0):
        self.replay.loop.run_until_complete(asyncio.sleep(seconds))

    def stop(self):
        self.picker.engine._observe_enabled = False
        self.picker.sync()
        self.advance()
        self.assertIsNone(self.picker._withdraw_timer)
        self.assertFalse(asyncio.all_tasks(self.replay.loop))
        self.assertFalse(self.replay.errors)

    def test_expired_handle_requires_fresh_reply_from_new_listener(self):
        self.picker.sync()
        self.advance(114)
        _, previous, report = self.windows[-1]
        previous(phone(), *ROUTE)
        old, = self.picker.rows()
        self.advance(60)
        self.assertIsNone(self.picker.select(old['id']))
        self.assertEqual(self.picker.rows(), [])
        codes = list(self.replay.codes)
        # The completed task still occupies the slot until a new handoff.
        previous(phone(), *ROUTE)
        report('lan_lyra_search')
        self.assertEqual(self.picker.rows(), [])
        self.assertEqual(self.replay.codes, codes)
        self.picker.sync(rescan=True)
        self.advance()
        previous(phone(), *ROUTE)
        report('lan_lyra_search')
        self.assertEqual(self.replay.codes, codes)
        self.assertEqual(self.picker.rows(), [])
        self.assertEqual(self.windows[-1][0], 174)
        self.windows[-1][1](phone(), *ROUTE)
        new, = self.picker.rows()
        self.assertNotEqual(old['id'], new['id'])
        self.assertIsNone(self.picker.select(old['id']))
        self.assertEqual(self.picker.select(new['id']).port, 4660)

    def test_only_done_task_can_restart_and_no_duplicate_is_queued(self):
        self.picker.sync()
        first = self.picker._active['lyra']
        session = self.picker.searching()
        for t in (0, 19.99, 20, 100, 119.99):
            self.advance(t - self.replay.now)
            self.picker.sync(rescan=True)
            self.assertIs(self.picker._active['lyra'], first)
        self.advance(120 - self.replay.now)
        self.assertTrue(first.done())
        self.picker.sync()
        self.assertIs(self.picker._active['lyra'], first)
        for _ in range(40):
            self.picker.sync(rescan=True)
        second = self.picker._active['lyra']
        self.assertIsNot(second, first)
        self.picker.refresh_lyra()
        self.advance(300)
        self.assertTrue(second.done())
        self.assertEqual(self.picker.searching(), session)
        self.assertEqual([t for t, *_ in self.windows], list(range(0, 240, 20)))

    def test_outgoing_rescan_without_a_public_search(self):
        engine = self.picker.engine
        for trusted, huawei in ((True, True), (False, False), (True, False)):
            with self.subTest(trusted=trusted, huawei=huawei):
                engine.trusted_only, engine.huawei_enabled = trusted, huawei
                engine.discovering = True
                self.picker.sync()
                self.advance(120)
                first = self.picker._active['lyra']
                self.assertTrue(first.done())
                self.assertIsNone(self.picker.searching())
                self.picker.sync()
                self.assertIs(self.picker._active['lyra'], first)
                with patch.object(native, 'observe', wraps=self.observe) as observe:
                    self.picker.sync(rescan=True)
                    self.advance(100)
                    self.assertEqual(observe.await_count, 6)
                    self.assertTrue(all('final_lyra' not in call.kwargs for call in observe.await_args_list))
                self.assertIsNone(self.picker.searching())
                self.assertEqual(self.picker.rows(), [])
                self.windows[-1][1](phone(), *ROUTE)
                row, = self.picker.rows()
                self.assertEqual(self.picker.select(row['id']).port, 4660)
                self.assertEqual((engine.trusted_only, engine.huawei_enabled), (trusted, huawei))
                engine.discovering = False
                self.picker.sync()
                self.advance()

    def test_receive_filter_does_not_override_busy_or_sleep(self):
        engine = self.picker.engine
        engine.trusted_only = True
        for flag in ('busy', '_observer_sleep'):
            with self.subTest(flag=flag):
                self.picker.sync()
                self.advance(120)
                count = len(self.windows)
                with patch.object(engine, flag, True):
                    self.picker.sync(rescan=True)
                    self.advance(20)
                    self.assertNotIn('lyra', self.picker._active)
                    self.assertEqual(len(self.windows), count)
                    self.assertIsNone(self.picker.searching())

    def test_live_route_survives_but_old_callback_cannot_retarget_or_withdraw_it(self):
        self.picker.sync()
        self.advance(119)
        previous = self.windows[-1][1]
        previous(phone(), *ROUTE)
        row, = self.picker.rows()
        handle = row['id']
        selected = self.picker.select(handle)
        self.advance(1)
        self.picker.sync(rescan=True)
        previous(phone(ttl=0), *ROUTE)
        self.advance()
        previous(phone(4999), *ROUTE)
        self.assertIs(self.picker.select(handle), selected)
        self.assertEqual(selected.expires, 179)
        self.assertEqual(self.replay.changes, [119])
        current = self.windows[-1][1]
        current(phone(), *ROUTE)
        self.assertEqual(self.picker.select(handle).expires, 180)
        current(phone(4999), *ROUTE)
        self.assertIsNone(self.picker.select(handle))
        replacement, = self.picker.rows()
        self.assertEqual(self.picker.select(replacement['id']).port, 4999)
        self.assertEqual((selected.port, selected.expires), (4660, 179))

    def test_pending_goodbye_expires_during_next_search(self):
        self.picker.sync()
        self.advance(119.5)
        previous = self.windows[-1][1]
        previous(phone(), *ROUTE)
        self.replay.loop.call_soon(previous, phone(ttl=0), *ROUTE)
        self.advance()
        row, = self.picker.rows()
        self.advance(.5)
        self.picker.sync(rescan=True)
        self.advance()
        previous(phone(), *ROUTE)
        self.assertEqual(self.picker.rows(), [row])
        self.assertIsNone(self.picker.select(row['id']))
        self.advance(.5)
        self.assertEqual(self.replay.changes, [119.5, 120.5])
        self.assertEqual(self.picker.rows(), [])

    def test_immediate_failure_cannot_amplify_duplicate_commands(self):
        with patch.object(native, 'observe', side_effect=RuntimeError('fixture')) as failing:
            self.picker.sync()
            self.advance()
            for _ in range(40):
                self.picker.sync(rescan=True)
                self.advance()
            self.advance(19.99)
            self.picker.sync(rescan=True)
            self.advance(.01)
            self.assertEqual(failing.await_count, 1)
            self.picker.sync(rescan=True)
            self.advance(120)
            self.assertEqual(failing.await_count, 2)

    def test_multi_vendor_picker_keeps_its_single_window_and_honor_listener(self):
        self.picker = native.NativeDiscovery(self.replay.engine, None)
        listen = self.picker._listen

        async def isolated(family):
            if family == 'honor':
                await asyncio.Future()
            else:
                await listen(family)

        with patch.object(self.picker, '_listen', isolated):
            self.picker.sync()
            self.advance(120)
            owners = self.picker._active.copy()
            self.assertTrue(owners['lyra'].done())
            self.assertFalse(owners['honor'].done())
            self.picker.sync(rescan=True)
            self.advance(120)
            self.assertEqual(self.picker._active, owners)
            self.assertEqual(len(self.windows), 1)
            self.picker.refresh_lyra()
            self.advance()
            self.assertEqual(len(self.windows), 2)
            self.assertIs(self.picker._active['honor'], owners['honor'])

    def test_cancel_between_windows_and_close_before_new_listener_starts(self):
        self.picker.sync()
        self.advance(120)
        self.picker.sync(rescan=True)
        owner = self.picker._active['lyra']
        self.picker.engine.discovering = False
        self.picker.sync()
        self.advance()
        self.assertTrue(owner.cancelled())
        self.assertEqual(len(self.windows), 6)
        self.picker.engine.discovering = True
        with patch.object(native, 'observe', side_effect=OSError('fixture')) as failing:
            self.picker.sync()
            self.advance(1)
            owner = self.picker._active['lyra']
            self.picker.sync(rescan=True)
            self.picker.engine._observer_sleep = True
            self.picker.sync()
            self.advance(125)
            self.assertTrue(owner.cancelled())
            self.assertEqual(failing.await_count, 1)


if __name__ == '__main__':
    unittest.main()
