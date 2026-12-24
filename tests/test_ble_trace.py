# SPDX-License-Identifier: GPL-3.0-only
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from engine import Engine, bu


class TraceTests(unittest.IsolatedAsyncioTestCase):
    async def test_recording_is_passive_and_redacts_by_default(self):
        engine = Engine()
        events = []
        engine.trace.emit = lambda event, **fields: events.append(fields)
        device = SimpleNamespace(address="456789ab-4321-4321-8abc-123456789abc", name="Secret")
        ad = SimpleNamespace(service_data={bu('3333'): b'112233445566-r--1-11-11', bu('3334'): b'Secret'}, rssi=-51)
        engine.trace.record('connected', device)
        self.assertEqual(events, [])
        await engine.command({'command':'ble_trace','session':'one'})
        self.assertFalse(engine.discovering)
        engine.discovering = True
        engine.discovered(device, ad)
        engine.discovered(device, ad)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[-1]['rssi'], -51)
        self.assertEqual(events[-1]['flags'], 11)
        self.assertEqual(events[-1]['kind'], 'tablet')
        engine.trace.record('notification', device, data=b'{"wlan":"Secret","Secret":"Secret","key":"Secret"}')
        self.assertEqual(events[-1]['keys'], ['wlan'])
        for secret in ('Secret', device.address, '112233445566'):
            self.assertNotIn(secret, json.dumps(events))
        await engine.command({'command':'ble_trace','session':'two','local':True})
        engine.discovered(device, ad)
        self.assertEqual(events[-1]['local_name'], 'Secret')
        self.assertEqual(events[-1]['local_uuid'], device.address)
        await engine.command({'command':'ble_trace'})
        n = len(events)
        engine.trace.record('connected', device)
        self.assertEqual(len(events), n)
        self.assertTrue(engine.discovering)

    async def test_deadline_and_unknown_formats(self):
        engine = Engine()
        events = []
        engine.trace.emit = lambda event, **fields: events.append(fields)
        await engine.command({'command':'ble_trace','session':'one'})
        with patch('ble_trace.time.monotonic', return_value=engine.trace.deadline + 1):
            engine.trace.record('scanning')
        self.assertIsNone(engine.trace.session)
        self.assertEqual(len(events), 1)
