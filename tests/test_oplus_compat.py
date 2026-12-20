# SPDX-License-Identifier: GPL-3.0-only
"""OShare selection policy. No scanner, phone, or wireless session."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from engine import Engine, bu


def advertisement(service, version, flags, *, conflict=None, identity='112233445566'):
    data = {bu(service): f'{identity}-sr--1-{version}-{flags}'.encode(),
            bu('3334'): b'OPPO'}  # A misleading display name must never choose the brand.
    if conflict == '8181':
        data[bu('8181')] = b'112233445566-sr--1-11-9'
    if conflict == '6667':
        data[bu('6666')] = bytes([17]) + bytes(22) + bytes([8])
        data[bu('6667')] = bytes(20)
    return SimpleNamespace(service_data=data, service_uuids=list(data), local_name=None)


class OplusCompatibility(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.events = self.enterContext(patch('engine.emit'))
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.model = Engine()
        self.model.discovering = True
        self.device = SimpleNamespace(address='test-endpoint')

    async def test_mixed_realme_hints_keep_service_check_when_logo_is_suppressed(self):
        for version in (8, 11):
            for conflict in ('8181', '6667'):
                with self.subTest(version=version, conflict=conflict):
                    self.model.clear_peers()
                    self.model.discovered(self.device, advertisement('3333', version, 17, conflict=conflict))
                    self.model.publish_peers()
                    row, = self.events.call_args.kwargs['peers']
                    self.assertEqual(set(row), {'id', 'name', 'kind'})
                    self.assertEqual(row['id'], f'mta{version}:112233445566')
                    with patch.object(self.model, 'send_selected', new_callable=AsyncMock) as send:
                        await self.model.send(row['id'], ['unused.pdf'])
                        send.assert_awaited_once()
                        self.assertTrue(send.await_args.kwargs['checked_profile'])
                        self.assertNotIn('brand', send.await_args.args[0])

    async def test_missing_9999_stops_before_read_on_mixed_and_fallback_realme(self):
        fixtures = [advertisement('3333', 11, 17, conflict='8181'),
                    advertisement('3333', 11, 17, identity='000000000000'),
                    advertisement('3333', 11, 17, identity='000000000000', conflict='6667')]
        with tempfile.TemporaryDirectory() as folder:
            sample = Path(folder) / 'fixture.txt'
            sample.write_bytes(b'anDropFixture')
            for ad in fixtures:
                self.model.clear_peers()
                self.model.discovered(self.device, ad)
                identifier, = self.model.devices
                with self.subTest(identifier=identifier, services=ad.service_uuids):
                    client = AsyncMock(services=[], is_connected=True)
                    client.read_gatt_char.return_value = b'{}'
                    self.events.reset_mock()
                    with patch('engine.BleakClient', return_value=client):
                        await self.model.send(identifier, [str(sample)], preserve_originals=True)
                    client.read_gatt_char.assert_not_awaited()
                    client.write_gatt_char.assert_not_awaited()
                    client.start_notify.assert_not_awaited()
                    client.disconnect.assert_awaited_once()
                    self.assertIn('oshare_gatt_mismatch', [c.kwargs.get('detail') for c in self.events.call_args_list])
                    self.assertNotIn('_strict_gatt', str(self.events.call_args_list))

    async def test_same_label_and_radio_identity_do_not_carry_profile_to_next_observation(self):
        for service, version, flags, brand, strict in [
                ('8181', 11, 9, 'OnePlus', True), ('3333', 8, 19, 'realme', True),
                ('3333', 11, 17, 'realme', True), ('3333', 11, 9, 'OPPO', False)]:
            self.model.discovered(self.device, advertisement(service, version, flags))
            self.model.publish_peers()
            row, = self.events.call_args.kwargs['peers']
            self.assertEqual(set(row), {'id', 'name', 'brand', 'kind'})
            self.assertEqual((row['name'], row['brand']), ('OPPO', brand))
            with patch.object(self.model, 'send_selected', new_callable=AsyncMock) as send:
                await self.model.send(row['id'], ['unused.pdf'])
                self.assertEqual(send.await_args.kwargs['checked_profile'], strict)
                self.assertEqual(send.await_args.args[0]['brand'], brand)

    async def test_generic_receiver_without_realme_flags_keeps_legacy_path(self):
        self.model.discovered(self.device, advertisement('3333', 11, 1))
        self.model.publish_peers()
        row, = self.events.call_args.kwargs['peers']
        self.assertEqual(set(row), {'id', 'name'})
        with patch.object(self.model, 'send_selected', new_callable=AsyncMock) as send:
            await self.model.send(row['id'], ['unused.pdf'])
            self.assertFalse(send.await_args.kwargs['checked_profile'])
