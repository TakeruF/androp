# SPDX-License-Identifier: GPL-3.0-only
"""Offline sender cancellation and retry regressions with a fake BLE peer."""
import asyncio
import json
from itertools import product
import tempfile
from time import monotonic
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from engine import Engine, bu


class FakeKeys:
    public = 'fixture'

    def derive(self, value):
        pass

    def encrypt(self, value):
        return value

    def decrypt(self, value):
        return value


class OplusRetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_cleanup_stall_does_not_block_next_send(self):
        for stalled_operation, checked_profile in product(('cancel', 'disconnect'), (False, True)):
            with self.subTest(stalled_operation=stalled_operation, checked_profile=checked_profile):
                offered = asyncio.Event()
                cleanup_started = asyncio.Event()
                disconnect_ack = asyncio.Event()
                operations = []
                clients = []

                class BLE:
                    is_connected = False
                    services = [SimpleNamespace(uuid=bu('9999'), characteristics=[
                        SimpleNamespace(uuid=bu(short), properties=[prop]) for short, prop in
                        (('9897', 'read'), ('9896', 'write'), ('9898', 'notify'), ('9894', 'write'))])]

                    def __init__(self, *args, **kwargs):
                        self.number = len(clients)
                        clients.append(self)

                    async def connect(self):
                        self.is_connected = True

                    async def disconnect(self):
                        operations.append((self.number, 'disconnect'))
                        if self.number == 0 and stalled_operation == 'disconnect':
                            cleanup_started.set()
                            await disconnect_ack.wait()
                        self.is_connected = False

                    async def read_gatt_char(self, char):
                        return json.dumps({'state': 0, 'key': 'fixture'}).encode()

                    async def start_notify(self, char, callback):
                        self.callback = callback

                    async def write_gatt_char(self, char, data, **kwargs):
                        if data == b'cancel':
                            operations.append((self.number, 'cancel'))
                            if self.number == 0 and stalled_operation == 'cancel':
                                cleanup_started.set()
                                await asyncio.Event().wait()
                        elif self.number == 0:
                            offered.set()
                        else:
                            self.callback(None, b'3')

                with tempfile.TemporaryDirectory() as folder:
                    path = Path(folder) / 'fixture.txt'
                    path.write_bytes(b'fixture')
                    device = SimpleNamespace(address='fixture-radio')
                    engine = Engine()
                    first = {'id': 'first', 'direction': 'send', 'brand': 'OPPO'}
                    second = {'id': 'second', 'direction': 'send'}
                    with (patch('engine.Keys', FakeKeys), patch('engine.BleakClient', BLE),
                          patch('engine.emit'),
                          patch('engine.SEND_CLEANUP_TIMEOUT', .03, create=True)):
                        task = asyncio.create_task(engine.send_selected(
                            first, device, 'peer', [str(path)], preserve_originals=True, checked_profile=checked_profile))
                        await asyncio.wait_for(offered.wait(), 1)
                        cancel = asyncio.create_task(engine.command({'command': 'cancel', 'id': 'first'}))
                        await asyncio.wait_for(cleanup_started.wait(), 1)
                        try:
                            await asyncio.wait_for(cancel, .5)
                        finally:
                            if not task.done():
                                task.cancel()
                                await asyncio.gather(task, return_exceptions=True)
                        self.assertNotIn('first', engine.outgoing)
                        self.assertEqual(operations[:2], [(0, 'cancel'), (0, 'disconnect')])
                        disconnect_ack.set()
                        await asyncio.wait_for(engine.send_selected(
                            second, device, 'peer', [str(path)], preserve_originals=True, checked_profile=checked_profile), 1)
                        self.assertEqual(first['state'], 'cancelled')
                        self.assertEqual(second['state'], 'declined')
                        self.assertFalse(engine.outgoing)


class OplusCommandCleanupTests(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, *, repeat_cancel=False, close_error=False, expire_disconnect=False,
                       target_brand='OPPO'):
        listener_ready = asyncio.Event()

        offered = asyncio.Event()
        cancel_started = asyncio.Event()
        disconnect_started = asyncio.Event()
        disconnect_ack = asyncio.Event()
        disconnect_wait_abandoned = asyncio.Event()
        retry_connected = asyncio.Event()
        other_connected = asyncio.Event()
        first, retry, other, again = ('0' * 31 + digit for digit in '1234')
        devices = {key: SimpleNamespace(address=key) for key in ('target', 'other')}
        attempts = 0

        class BLE:
            is_connected = False

            def __init__(self, device, **kwargs):
                nonlocal attempts
                self.radio = device.address
                self.initial = self.radio == 'target' and attempts == 0
                if self.radio == 'target':
                    attempts += 1

            async def connect(self):
                if self.radio == 'other':
                    other_connected.set()
                elif not self.initial:
                    retry_connected.set()
                    if not disconnect_ack.is_set():
                        raise RuntimeError('previous disconnect is pending')
                self.is_connected = True

            async def disconnect(self):
                if self.initial:
                    disconnect_started.set()
                    try:
                        await disconnect_ack.wait()
                    except asyncio.CancelledError:
                        disconnect_wait_abandoned.set()
                        raise
                self.is_connected = False

            async def read_gatt_char(self, char):
                return b'{"state":0,"key":"fixture"}'

            async def start_notify(self, char, callback):
                self.callback = callback

            async def write_gatt_char(self, char, data, **kwargs):
                if data == b'cancel':
                    if self.initial and repeat_cancel:
                        cancel_started.set()
                        await asyncio.Event().wait()
                elif self.initial:
                    if close_error and not offered.is_set():
                        self.callback(None, b'{"wlan":"wlan","ip":"192.168.0.2"}')
                    elif close_error:
                        listener_ready.set()
                    offered.set()
                else:
                    self.callback(None, b'3')

        events = self.enterContext(patch('engine.emit'))
        self.enterContext(patch('engine.Keys', FakeKeys))
        self.enterContext(patch('engine.BleakClient', BLE))
        self.enterContext(patch('engine.SEND_CLEANUP_TIMEOUT', .025))
        if expire_disconnect:
            self.enterContext(patch('engine.BLE_START_TIMEOUT', .15))
        self.enterContext(patch('engine.BookmarkAccess'))
        if close_error:
            ws = SimpleNamespace(closed=False, prepare=AsyncMock(side_effect=ConnectionError),
                                 close=AsyncMock(side_effect=ConnectionError))
            runner = SimpleNamespace(setup=AsyncMock(), cleanup=AsyncMock(side_effect=OSError))

            async def start_site():
                route = next(route for route in runner.app.router.routes()
                             if route.method == 'GET' and route.resource.canonical == '/websocket')
                with self.assertRaises(ConnectionError):
                    await route.handler(SimpleNamespace(remote='192.168.0.2'))

            def make_runner(app, **kwargs):
                runner.app = app
                return runner

            self.enterContext(patch('engine.lan_addresses', return_value=['192.168.0.1']))
            self.enterContext(patch('engine.lan_socket', return_value=SimpleNamespace(
                getsockname=lambda: ('192.168.0.1', 12345))))
            self.enterContext(patch('engine.web.AppRunner', side_effect=make_runner))
            self.enterContext(patch('engine.web.SockSite', return_value=SimpleNamespace(start=start_site)))
            self.enterContext(patch('engine.web.WebSocketResponse', return_value=ws))
        folder = self.enterContext(tempfile.TemporaryDirectory())
        path = Path(folder) / 'fixture.txt'
        path.write_bytes(b'fixture')
        engine = Engine()
        engine.discovering = True
        engine.devices.update(devices)
        for key in devices:
            engine.peers[key] = {'name': 'fixture', 'brand': target_brand if key == 'target' else None,
                                 'last': monotonic()}

        def send(identifier, peer):
            return engine.launch(engine.command({
                'command': 'send', 'request_id': identifier, 'peer': peer,
                'paths': [str(path)], 'bookmarks': ['fixture'], 'preserve_originals': True,
            }))

        def cancel():
            return engine.launch(engine.command({'command': 'cancel', 'id': first}))

        tasks = [send(first, 'target')]
        try:
            await asyncio.wait_for((listener_ready if close_error else offered).wait(), 1)
            tasks.append(cancel())
            if repeat_cancel:
                await asyncio.wait_for(cancel_started.wait(), 1)
                tasks.append(cancel())
            await asyncio.wait_for(disconnect_started.wait(), .5)
            if target_brand is None:
                with self.assertRaises(TimeoutError):
                    await asyncio.wait_for(asyncio.shield(tasks[0]), .075)
                self.assertIn(first, engine.outgoing)
                disconnect_ack.set()
                await asyncio.wait_for(tasks[0], .5)
                self.assertFalse(engine.outgoing)
                return
            await asyncio.wait_for(asyncio.gather(tasks[0], return_exceptions=True), .5)
            self.assertNotIn(first, engine.outgoing)
            if close_error:
                ws.close.assert_awaited_once()
                runner.cleanup.assert_awaited_once()
            tasks.append(send(retry, 'target'))
            unrelated = send(other, 'other')
            tasks.append(unrelated)
            await asyncio.wait_for(unrelated, .5)
            self.assertTrue(other_connected.is_set())
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(retry_connected.wait(), .04)
            expected = {first: 'cancelled', retry: 'declined', other: 'declined'}
            if expire_disconnect:
                await asyncio.wait_for(disconnect_wait_abandoned.wait(), .5)
                await asyncio.wait_for(tasks[-2], .5)
                expected[retry] = 'failed'
                disconnect_ack.set()
                tasks.append(send(again, 'target'))
                await asyncio.wait_for(tasks[-1], .5)
                expected[again] = 'declined'
            else:
                disconnect_ack.set()
                await asyncio.wait_for(tasks[-2], .5)
            states = {call.kwargs['id']: call.kwargs['state'] for call in events.call_args_list
                      if call.args == ('transfer',)}
            self.assertEqual(states, expected)
            self.assertFalse(engine.outgoing)
        finally:
            disconnect_ack.set()
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await asyncio.gather(*engine.jobs, return_exceptions=True)

    async def test_same_radio_waits_for_disconnect_without_blocking_another_radio(self):
        await self.exercise()

    async def test_second_cancel_during_cancel_write_still_disconnects(self):
        await self.exercise(repeat_cancel=True)

    async def test_websocket_close_error_still_cleans_listener_and_releases_slot(self):
        await self.exercise(close_error=True)

    async def test_unclassified_peer_retains_original_disconnect_wait(self):
        await self.exercise(target_brand=None)

    async def test_missing_disconnect_ack_does_not_permanently_reserve_radio(self):
        await self.exercise(expire_disconnect=True)
