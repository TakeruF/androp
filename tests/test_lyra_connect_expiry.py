# SPDX-License-Identifier: GPL-3.0-only
"""Synthetic picker replies through Engine.send and LyraKCP.connect, without IP sockets."""
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import Mock, patch

if __package__:
    from . import test_xiaomi_picker_transfer as fixture
else:
    import test_xiaomi_picker_transfer as fixture
import engine
from lyra_discovery import lyra_wlan_update
import lyra_kcp as kcp
import lyra_transfer as tx
import native_discovery
import vendor_lan


class ConnectExpiry(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.source = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'synthetic.bin'
        self.source.write_bytes(b'fixture')
        self.clock = Mock()
        for module in (native_discovery, kcp):
            self.enterContext(patch.object(module, 'time', self.clock))

    async def attempt(self, medium, expire_at, ttl):
        model = engine.Engine()
        model.discovering = True
        picker = model.native_discovery = native_discovery.NativeDiscovery(model, engine.emit, lyra_only=True)
        events = []
        self.clock.monotonic.return_value = 100
        deadline = 100 + min(ttl, 60)
        sock = Mock()
        sock.connect.side_effect = OSError('stop at simulated connect')
        original = tx.prepare_send

        async def prepare(paths, work):
            result = await original(paths, work)
            if expire_at == 'prepare':
                self.clock.monotonic.return_value = deadline + .001
            return result

        def interfaces():
            if expire_at == 'route':
                self.clock.monotonic.return_value = deadline
            return [fixture.MAC]

        def bind(link, kind):
            if expire_at == 'bind':
                self.clock.monotonic.return_value = deadline
            return sock

        def record(event, **data):
            events.append((event, data))

        with (patch.object(engine, 'emit', record), patch.object(tx, 'emit', record),
              patch.object(tx, 'prepare_send', prepare), patch.object(vendor_lan, 'interfaces', interfaces),
              patch.object(kcp, '_bound', side_effect=bind) as bound,
              patch.object(tx.LyraChannel, 'open') as channel):
            # Put a different phone with the same display name first.
            for host, port, lifetime in ((fixture.OTHER, 42001, 120),
                                         (fixture.PHONE.address, fixture.UDP_PORT, ttl)):
                raw = fixture.announcement(port, medium=medium, ttl=lifetime)
                picker._found(lyra_wlan_update(raw), host, fixture.MAC.interface, 0)
            other, row = picker.rows()
            self.assertEqual(other['name'], row['name'])
            self.assertEqual(picker.select(row['id']).expires, deadline)
            self.clock.monotonic.return_value = deadline - .001
            await model.send(row['id'], [self.source], row['name'])

        channel.assert_not_called()
        self.assertFalse(model.outgoing)
        result = [data for event, data in events if event == 'transfer'][-1]
        self.assertEqual(result['state'], 'failed')
        outcomes = [data['lan_outcome'] for _, data in events if data.get('lan_step') == 'lyra_kcp']
        if expire_at is None:
            bound.assert_called_once_with(fixture.MAC, socket.SOCK_DGRAM)
            sock.connect.assert_called_once_with((fixture.PHONE.address, fixture.UDP_PORT))
            sock.close.assert_called_once_with()
            self.assertEqual(outcomes, ['start', 'failed'])
            return
        if expire_at == 'bind':
            sock.close.assert_called_once_with()
        else:
            bound.assert_not_called()
        sock.connect.assert_not_called()
        self.assertEqual(outcomes, ['start', 'missing'])
        self.assertEqual(result['detail'], engine.t('Choose Xiaomi Share again on this Wi-Fi.',
                                                    '请在同一 Wi-Fi 下重新选择小米互传设备。'))
        self.assertFalse(any(data.get('detail') == 'send_failed' for _, data in events))

    async def test_selected_deadline_at_initial_connect(self):
        for medium in (fixture.wlan.WLAN, fixture.wlan.MEDIUM_256):
            for phase, ttl in ((None, 3), ('prepare', 3), ('route', 3), ('route', 120), ('bind', 3)):
                with self.subTest(medium=medium, phase=phase, ttl=ttl):
                    await self.attempt(medium, phase, ttl)
