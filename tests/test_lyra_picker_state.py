# SPDX-License-Identifier: GPL-3.0-only
"""Ordinary picker events with synthetic replies. Stop before any network I/O."""
import asyncio
import hashlib
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import engine
import lyra_transfer as tx
import native_discovery as native
from lyra_discovery import lyra_wlan_candidate
if __package__:
    from .test_xiaomi_picker_transfer import MAC, OTHER, PHONE, announcement, wlan
else:
    from test_xiaomi_picker_transfer import MAC, OTHER, PHONE, announcement, wlan


def picker_label(row):
    code = hashlib.sha256(row['id'].upper().encode()).hexdigest()[:6].upper()
    return row['name'] + ' · Xiaomi · ' + code


class PickerState(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.events = []
        self.listeners = asyncio.Queue()
        self.connecting = asyncio.Event()

        def capture(event, **data):
            if event in ('peers', 'transfer', 'diagnostic'):
                self.events.append((event, data))

        async def observe(*, on_lyra, **kwargs):
            self.listeners.put_nowait(on_lyra)
            await asyncio.Future()

        async def connect(*args, **kwargs):
            self.connecting.set()
            await asyncio.Future()

        for module in (engine, tx):
            self.enterContext(patch.object(module, 'emit', capture))
        self.enterContext(patch.object(native, 'observe', observe))
        self.dial = self.enterContext(patch.object(tx.LyraKCP, 'connect', side_effect=connect))
        self.model = model = engine.Engine()
        model._observe_enabled = True
        model.native_discovery = native.NativeDiscovery(model, capture, lyra_only=True)
        await model.command(dict(command='scan', value=True))
        self.found = await asyncio.wait_for(self.listeners.get(), 2)
        model.peers['other'] = dict(id='other', name='Nearby', brand='OPPO', kind='phone',
                                    last=time.monotonic())
        self.reply = lyra_wlan_candidate(announcement(41622, medium=wlan.MEDIUM_256))
        self.found(lyra_wlan_candidate(announcement(41620, device='05060708')), OTHER, MAC.interface, 0)
        self.found(self.reply, PHONE.address, MAC.interface, 0)
        self.other, self.first, self.chosen = self.snapshots()[-1]
        self.assertEqual(self.first['name'], self.chosen['name'])
        self.label = picker_label(self.chosen)
        self.request = uuid.uuid4().hex

    async def asyncTearDown(self):
        await self.model.command(dict(command='scan', value=False))
        jobs = list(self.model.jobs)
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)

    def snapshots(self):
        return [data['peers'] for event, data in self.events if event == 'peers']

    async def start(self, label=None):
        command = dict(command='send', peer=self.chosen['id'], request_id=self.request,
                       paths=[__file__], preserve_originals=True)
        if label is not None:
            command['peer_label'] = label
        self.model.launch(self.model.command(command))
        await asyncio.wait_for(self.connecting.wait(), 2)
        self.assertEqual(self.dial.call_args.args, (PHONE.address, 41622, MAC.interface, 0))

    async def test_busy_removes_only_lyra_and_cancel_requires_fresh_selection(self):
        await self.start(self.label)
        self.assertIsNone(self.model.native_discovery.select(self.first['id']))
        self.assertEqual(self.snapshots()[-1], [self.other])
        count = len(self.snapshots())
        await self.model.command(dict(command='lyra_refresh'))
        await self.model.send(self.first['id'], [__file__], picker_label(self.first))
        self.assertEqual(self.dial.await_count, 1)
        self.assertEqual([d['state'] for e, d in self.events if e == 'transfer'][-1], 'failed')
        self.assertIn(self.request, self.model.outgoing)
        self.assertEqual(len(self.snapshots()), count)
        await self.model.command(dict(command='cancel', id=self.request))
        found = await asyncio.wait_for(self.listeners.get(), 2)
        self.found(self.reply, PHONE.address, MAC.interface, 0)
        self.assertEqual(self.snapshots()[-1], [self.other])
        found(self.reply, PHONE.address, MAC.interface, 0)
        other, fresh = self.snapshots()[-1]
        self.assertEqual(other, self.other)
        self.assertNotEqual(fresh['id'], self.chosen['id'])
        self.assertIsNone(self.model.native_discovery.select(self.chosen['id']))
        self.assertIsNotNone(self.model.native_discovery.select(fresh['id']))

    async def check_progress(self, expected):
        await self.model.command(dict(command='cancel', id=self.request))
        transfers = [d for e, d in self.events if e == 'transfer']
        self.assertEqual([d['state'] for d in transfers], ['preparing', 'connecting', 'cancelled'])
        self.assertEqual({d['peer'] for d in transfers}, {expected})
        diagnostics = [d for e, d in self.events if e == 'diagnostic']
        self.assertTrue(any(d.get('transfer_id') == self.request for d in diagnostics))
        for value in (self.chosen['name'], self.chosen['id'], self.label):
            self.assertNotIn(value, str(diagnostics))

    async def test_progress_keeps_picker_label_out_of_diagnostics(self):
        await self.start(self.label)
        await self.check_progress(self.label)

    async def test_omitted_label_uses_selected_name(self):
        await self.start()
        await self.check_progress(self.chosen['name'])

    async def test_empty_label_uses_selected_name(self):
        await self.start('')
        await self.check_progress(self.chosen['name'])

    async def test_non_string_label_uses_selected_name(self):
        await self.start(123)
        await self.check_progress(self.chosen['name'])

    async def test_explicit_android_label_is_preserved(self):
        await self.start('Android')
        await self.check_progress('Android')

    async def test_missing_target_without_label_requires_reselection(self):
        await self.model.command(dict(command='scan', value=False))
        await self.model.send(self.chosen['id'], [__file__])
        result, = [d for e, d in self.events if e == 'transfer']
        self.assertEqual((result['state'], result['peer']), ('failed', 'Android'))
        self.assertEqual(result['detail'], engine.t('Choose Xiaomi Share again on this Wi-Fi.',
                                                    '请在同一 Wi-Fi 下重新选择小米互传设备。'))
        self.dial.assert_not_called()

    async def test_engine_label_limit_is_preserved(self):
        await self.start('A' * 200 + 'extra')
        self.assertEqual(self.model.outgoing[self.request]['peer'], 'A' * 200)

    async def test_receive_clears_routes_once_without_interrupting_receiver(self):
        receiver = dict(id='incoming', direction='receive', state='transferring')
        self.model.session = receiver
        count = len(self.snapshots())
        self.model.read_state()
        self.model.read_state()
        self.assertEqual(self.snapshots()[count:], [[self.other]])
        self.assertIs(self.model.session, receiver)
        self.assertEqual(receiver['state'], 'transferring')
        self.assertFalse(self.dial.called)


if __name__ == '__main__':
    unittest.main()
