# SPDX-License-Identifier: GPL-3.0-only
"""Exercise Huawei's discovery loop with synthetic LAN and listener state."""
import asyncio
import base64
import ipaddress
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import huawei_runtime as runtime
import network_routes as routes


def link(interface, address='192.168.30.2', prefix=24):
    return routes.LANAddress(interface, address, ipaddress.IPv4Network(f'{address}/{prefix}', strict=False))


class DiscoveryLinkTests(unittest.IsolatedAsyncioTestCase):
    async def run_polls(self, snapshots, *, beta=True, wifi=True, on_enabled=None):
        events, opened, closed = [], [], []
        engine = SimpleNamespace(huawei_enabled=True, busy=False, discovering=False, name='Synthetic Mac',
                                 brand_hints={}, huawei_sender_at=None, session=None, decisions={},
                                 scan_enabled=True, trusted_only=False, _observer_sleep=False,
                                 picker_token=None, scan_diagnostic=lambda _: None)
        polls = iter(snapshots)
        ticks = 0
        def emit(kind, **fields):
            events.append((kind, fields))
            if kind == 'huawei_discovery' and fields['enabled'] and on_enabled:
                on_enabled(share)
        share = runtime.HuaweiRuntime(engine, emit)

        async def listen():
            opened.append(share.local)
            share.children = SimpleNamespace(close=lambda: closed.append(opened[-1]))
            share.listener = SimpleNamespace(stdout=None)
            share.port, share.identity = 33651, 'A' * 64

        async def pause(_):
            nonlocal ticks
            ticks += 1
            if ticks == len(snapshots):
                raise asyncio.CancelledError

        with (patch.object(sys, '_androp_vendor_beta', beta, create=True),
              patch.object(runtime, 'interfaces', side_effect=lambda: next(polls)),
              patch.object(routes, 'wifi_channel', return_value=(36, 2) if wifi else None),
              patch.object(share, 'open_listener', side_effect=listen),
              patch.object(runtime.asyncio, 'sleep', side_effect=pause)):
            with self.assertRaises(asyncio.CancelledError):
                await share.run()
        return events, opened, closed

    async def test_en1_opens_the_normal_discovery_path_and_answers(self):
        local = link('en1')
        def incoming(share):
            host = '192.168.30.3'
            query = runtime.advertisement(host, 33652, 'B' * 64, 'Synthetic phone', True)
            share.datagram({'host': host, 'port': 5684, 'local': local.address,
                            'data': base64.b64encode(query).decode()})
        events, opened, closed = await self.run_polls([[local]], on_enabled=incoming)
        self.assertEqual(opened, [local])
        self.assertEqual(closed, [local])
        enable = next(fields for kind, fields in events if kind == 'huawei_discovery' and fields['enabled'])
        self.assertEqual((enable['interface'], enable['address'], enable['netmask']),
                         ('en1', '192.168.30.2', '255.255.255.0'))
        destinations = [fields['host'] for kind, fields in events if kind == 'huawei_datagram']
        self.assertIn('192.168.30.3', destinations)
        self.assertIn('broadcast', destinations)

    async def test_en0_keeps_priority_even_with_other_links_and_wifi_unavailable(self):
        preferred = link('en0')
        for beta in (True, False):
            _, opened, _ = await self.run_polls([[link('en1'), preferred]], beta=beta, wifi=False)
            self.assertEqual(opened, [preferred])

    async def test_fallback_requires_unambiguous_private_wifi(self):
        wifi = link('en1')
        for snapshot, beta, confirmed in (
            ([wifi], False, True), ([wifi], True, False),
            ([wifi, wifi], True, True), ([wifi, link('en2', '10.0.0.2')], True, True),
            ([wifi, link('bridge0')], True, True), ([link('utun2')], True, True),
            ([link('en1', '169.254.10.2')], True, True), ([link('en1', '8.8.8.8')], True, True),
            ([link('en1', '192.168.30.255')], True, True),
        ):
            with self.subTest(snapshot=snapshot, beta=beta, confirmed=confirmed):
                events, opened, _ = await self.run_polls([snapshot], beta=beta, wifi=confirmed)
                self.assertFalse(opened)
                self.assertFalse(any(kind == 'huawei_datagram' for kind, _ in events))

    async def test_interface_only_transition_closes_old_listener_and_discards_state(self):
        old, new = link('en1'), link('en2')
        decision = asyncio.get_running_loop().create_future()
        def on_enabled(share):
            if share.local == old:
                share.engine.session = {'protocol': 'huawei', 'id': 'old'}
                share.engine.decisions['old'] = decision
                share.peers['old'] = {}
                share._legacy_pending['old'] = (float('inf'), None, b'', False, False)
                share._legacy_refresh_at = 50
            else:
                self.assertFalse(share.peers)
                self.assertFalse(share._legacy_pending)
                self.assertEqual(share._legacy_refresh_at, float('-inf'))
                self.assertFalse(decision.result())
        events, opened, closed = await self.run_polls([[old], [new], [new]], on_enabled=on_enabled)
        self.assertEqual(opened, [old, new])
        self.assertEqual(closed, [old, new])
        self.assertEqual([fields.get('interface') for kind, fields in events if kind == 'huawei_discovery'],
                         ['en1', None, 'en2', None])
