# SPDX-License-Identifier: GPL-3.0-only
"""Ordinary recipient selection. All advertisements and GATT clients are synthetic."""
import asyncio
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch
from zipfile import ZipFile

from aiohttp import ClientSession, ClientTimeout, WSMsgType

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from engine import Engine, Keys, TransferError, bu, parse_wire, wire
from peer_metadata import UNION_UUID
from union_probe import _observation, _status
from union_sender import UnionCandidates, require_lan


def advert(code='011e', model='ffff', name='K90', token=b'\x12\xab'):
    if code[2:] in ('14', '15', '16', '8c'):
        primary, prefix = b'QTAxMD', b'ExQjJDM0Q0'
    else:
        primary, prefix = token + bytes(4), bytes(8) + token
    return NS(service_uuids=[UNION_UUID.upper()], local_name='private-name',
              service_data={bu(code): primary,
                            bu(model): prefix + name.encode().ljust(16, b'\0') + b'\1'})


def split_advert(code, token):
    frame = advert(code, '0000', 'Phone')
    frame.service_data[bu(code)] = token[:6]
    frame.service_data[bu('0000')] = token[6:] + frame.service_data[bu('0000')][10:]
    return frame


def service(short, *chars):
    return NS(uuid=bu(short), characteristics=list(chars))


def characteristic(short, prop):
    return NS(uuid=bu(short), properties=[prop])


READ = characteristic('9954', 'read')
WRITE = characteristic('9953', 'write')
UNION = service('9955', READ, WRITE)
LAN = service('9999', characteristic('9897', 'read'), characteristic('9896', 'write'),
              characteristic('9898', 'notify'))


class Picker(unittest.TestCase):
    def setUp(self):
        self.clock = self.enterContext(patch('union_sender.time'))
        self.clock.monotonic.return_value = 100
        self.pool = UnionCandidates(ttl=10)
        self.device = NS(address='private-address')

    def test_complete_candidate_selected_by_ephemeral_handle_only(self):
        for code, model, brand in [
            ('011e', 'ffff', 'Xiaomi'), ('011f', '2210', 'REDMI'), ('011f', '0a0f', 'POCO'),
            ('0214', '0000', 'vivo'), ('0315', '0000', 'iQOO'), ('0316', '0000', 'JOVI'),
            ('038c', '0400', 'HONOR'),
        ]:
            with self.subTest(brand=brand):
                self.pool.clear()
                frame = advert(code, model, '手机')
                self.pool.observe(self.device, frame)
                row, = self.pool.rows()
                self.assertEqual(row, dict(id=row['id'], name='手机', brand=brand, kind='unknown'))
                self.assertRegex(row['id'], r'^union:[a-f0-9]{32}$')
                for key in ['private-address', '手机', 'union:', 42, None, []]:
                    self.assertIsNone(self.pool.select(key))
                current = NS(address='PRIVATE-ADDRESS')
                self.pool.observe(current, frame)
                self.assertEqual([row], self.pool.rows())
                device, detected, name = self.pool.select(row['id'])
                self.assertIs(device, current)
                self.assertEqual((detected, name), (brand, '手机'))
                self.pool.clear()
                self.pool.observe(current, frame)
                self.assertIsNone(self.pool.select(row['id']))

    def test_tablet_hints_come_from_vendor_fields_only_and_expire(self):
        for code, model, expected in (
            ('0214', '0000', 'unknown'), ('0714', '0000', 'tablet'),
            ('0615', '0000', 'tablet'), ('0716', '0000', 'tablet'),
            ('038c', '0500', 'tablet'), ('028c', '0400', 'unknown'),
            ('1f1e', 'ffff', 'unknown'), ('0421', '0040', 'tablet'),
            ('0121', '0340', 'tablet'), ('011e', '0340', 'unknown'),
            ('011e', '0840', 'tablet'), ('011e', '0940', 'unknown'),
            ('011e', '4000', 'unknown'),
        ):
            with self.subTest(code=code, model=model):
                self.pool.clear()
                self.pool.observe(self.device, advert(code, model, 'Pad'))
                row, = self.pool.rows()
                self.assertEqual(row['kind'], expected)
                self.assertEqual(self.pool.kind(row['id']), expected)
                self.clock.monotonic.return_value += 10
                self.assertEqual(self.pool.kind(row['id']), 'unknown')

    def test_mi_phone_pairs_require_matching_manufacturer_and_model_bytes(self):
        for code, model, expected in (
            ('011f', '1d10', 'REDMI'), ('011f', '070f', 'POCO'),
            ('011f', '1e10', 'REDMI'), ('011f', '080f', 'POCO'),
            ('011f', '2010', 'REDMI'), ('011f', '090f', 'POCO'),
            ('011e', '010f', 'POCO'), ('011e', '040f', 'POCO'),
            ('011e', '050f', 'POCO'), ('011e', '060f', 'POCO'),
            ('011e', '020f', 'Xiaomi'), ('011e', '030f', 'Xiaomi'),
            ('011f', '010f', 'Xiaomi'), ('011e', '1d10', 'Xiaomi'),
            ('011e', '2410', 'Xiaomi'), ('011f', 'ffff', 'Xiaomi'),
        ):
            with self.subTest(code=code, model=model):
                self.pool.clear()
                self.pool.observe(self.device, advert(code, model, 'POCO REDMI'))
                row, = self.pool.rows()
                self.assertEqual(row['brand'], expected)

    def test_vivo_split_ids_can_contain_any_printable_nonspace_ascii(self):
        for code in ('0014', '0114', '0214', '0314', '0315', '0316'):
            for char in range(33, 127):
                self.pool.clear()
                token = b'priv' + bytes([char]) * 12
                frame = split_advert(code, token)
                self.pool.observe(self.device, frame)
                row, = self.pool.rows()
                self.assertEqual(row['name'], 'Phone')
                self.assertNotIn('priv', repr(row))
                self.assertEqual(self.pool.select(row['id'])[0], self.device)
                if code in ('0014', '0114'):
                    self.assertIsNone(_observation(frame)[0])

    def test_vivo_id_rule_does_not_allow_control_bytes_or_apply_to_honor(self):
        token = b'!@#$%^&*()[]{};:'
        for code in ('0015', '0116', '0414', '028c', '038c'):
            self.pool.observe(self.device, split_advert(code, token))
            self.assertEqual(self.pool.rows(), [])
        for invalid in (0, 9, 10, 32, 127, 255):
            frame = split_advert('0314', token[:-1] + bytes([invalid]))
            self.pool.observe(self.device, frame)
            self.assertEqual(self.pool.rows(), [])
        self.pool.observe(self.device, split_advert('0314', token))
        row, = self.pool.rows()
        self.pool.observe(self.device, split_advert('0314', token[:-1] + b'!'))
        self.assertIsNone(self.pool.select(row['id']))

    def test_partial_callbacks_cannot_create_a_route_or_refresh_a_deadline(self):
        primary, response = advert(), advert()
        primary.service_data.pop(bu('ffff'))
        response.service_data.pop(bu('011e'))
        self.pool.observe(self.device, primary)
        self.pool.observe(self.device, response)
        self.assertEqual(self.pool.rows(), [])
        self.pool.observe(self.device, advert())
        row, = self.pool.rows()
        self.clock.monotonic.return_value = 109
        self.pool.observe(self.device, primary)
        self.pool.observe(self.device, response)
        self.clock.monotonic.return_value = 110
        self.assertIsNone(self.pool.select(row['id']))
        self.assertEqual(self.pool.rows(), [])
        self.pool.observe(self.device, advert())
        self.assertNotEqual(row['id'], self.pool.rows()[0]['id'])

    def test_label_or_session_collision_revokes_even_a_previously_displayed_row(self):
        for twin in (advert(name='Ｋ９０', token=b'ab'), advert(name='Another')):
            self.pool.clear()
            self.pool.observe(self.device, advert())
            row, = self.pool.rows()
            self.pool.observe(NS(address='other'), twin)
            self.assertIsNone(self.pool.select(row['id']))
            self.assertEqual(self.pool.rows(), [])
            self.clock.monotonic.return_value += 9
            self.pool.observe(self.device, advert())
            self.clock.monotonic.return_value += 1
            self.assertIsNone(self.pool.select(row['id']))
            self.assertNotEqual(row['id'], self.pool.rows()[0]['id'])

    def test_replacement_or_different_radio_cannot_reuse_selection(self):
        broken = advert()
        broken.service_data[bu('011e')] = b'broken'
        partial = advert(token=b'AB')
        partial.service_data.pop(bu('ffff'))
        for frame in [broken, partial, advert(model='fefe'), advert(token=b'AB'), advert(name='Changed'),
                      NS(service_uuids=[bu('3333')], service_data={})]:
            self.pool.clear()
            self.pool.observe(self.device, advert())
            row, = self.pool.rows()
            self.pool.observe(self.device, frame)
            self.pool.observe(self.device, advert())
            self.assertIsNone(self.pool.select(row['id']))
            self.assertEqual(self.pool.rows(), [])
        self.pool.clear()
        self.pool.observe(self.device, advert())
        row, = self.pool.rows()
        self.device.address = 'different'
        self.assertIsNone(self.pool.select(row['id']))

    def test_incomplete_labs_ambiguous_and_unsupported_frames_never_listed(self):
        mixed = advert()
        mixed.service_uuids.append(bu('3333'))
        missing = advert()
        missing.service_data = {}
        for frame in [mixed, missing, advert(name='Transfer Lab'), advert(name='anDropLab'),
                      advert('01ff'), advert('ff1e'), advert(name='\n'), advert(token=b'\0\0')]:
            self.pool.observe(self.device, frame)
            self.assertEqual(self.pool.rows(), [])
        for i in range(130):
            self.pool.observe(NS(address=str(i)), advert(name=str(i), token=(i + 1).to_bytes(2, 'big')))
        self.assertEqual(self.pool.rows(), [])
        self.clock.monotonic.return_value += 10
        self.pool.observe(self.device, advert())
        self.assertEqual(len(self.pool.rows()), 1)


class GATT(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.status = dict(state=0, mac='12:34:56:78:90:ab', key=Keys().public)
        self.client = NS(services=[UNION], read_gatt_char=AsyncMock(), write_gatt_char=AsyncMock())
        self.trace = Mock()

    def tearDown(self):
        self.client.write_gatt_char.assert_not_called()

    async def test_compatible_lan_does_not_prime_direct_timer(self):
        for brand in ('Xiaomi', 'REDMI', 'POCO', 'HONOR', 'vivo'):
            for services in [[UNION, LAN], [LAN]]:
                self.client.services = services
                await require_lan(self.client, brand, self.trace)
                self.trace.assert_called_with('service_9999', 'ok')
        self.client.read_gatt_char.assert_not_called()

    async def test_incomplete_or_ambiguous_services_fail_before_read(self):
        for services in [[], [LAN, LAN], [UNION, UNION, LAN], [service('9955', READ)],
                         [service('9955', READ, READ, WRITE)], [service('9955', WRITE)],
                         [service('9999', *LAN.characteristics[:2]), UNION],
                         [service('9999', *LAN.characteristics, LAN.characteristics[0])],
                         [service('9999'), service('1122', *LAN.characteristics)]]:
            self.client.services = services
            with self.assertRaises(TransferError):
                await require_lan(self.client, 'vivo', self.trace)
        self.client.read_gatt_char.assert_not_called()

    async def test_honor_direct_only_stops_before_the_phone_starts_its_join_timer(self):
        with self.assertRaises(TransferError) as result:
            await require_lan(self.client, 'HONOR', self.trace)
        self.assertEqual(result.exception.failure_kind, 'protocol')
        self.trace.assert_called_once_with('service_9955', 'direct_only')
        self.client.read_gatt_char.assert_not_called()

    async def test_direct_only_is_never_treated_as_a_lan_transfer(self):
        for brand, fields in [('iQOO', {}), ('vivo', {'band': 1, 'dName': 'private'})]:
            self.client.read_gatt_char.return_value = json.dumps(self.status | fields).encode()
            with self.assertRaisesRegex(TransferError, 'Wi-Fi Direct') as outcome:
                await require_lan(self.client, brand, self.trace)
            self.trace.assert_called_with('read_9954', 'direct_only')
            self.client.read_gatt_char.assert_awaited_once_with(READ)
            self.client.read_gatt_char.reset_mock()
            self.assertEqual(outcome.exception.failure_kind, 'protocol')
            for value in ['private', self.status['mac'], self.status['key']]:
                self.assertNotIn(value, str(outcome.exception) + str(self.trace.mock_calls))

    async def test_9954_rejections_report_only_fixed_categories(self):
        for payload, reason in [
            (dict(state=1), 'busy'), (dict(state=True), 'invalid'),
            (self.status | {'key': 'private'}, 'bad_key'),
            (self.status | {'catShare': 'private'}, 'catshare'),
            (self.status | {'private': 1}, 'unsupported'),
        ]:
            self.client.read_gatt_char.return_value = json.dumps(payload).encode()
            with self.assertRaises(TransferError) as result:
                await require_lan(self.client, 'vivo', self.trace)
            self.assertEqual(result.exception.failure_kind, 'busy' if reason == 'busy' else 'protocol')
            self.trace.assert_called_with('read_9954', reason)
            self.assertNotIn('private', str(self.trace.mock_calls))

    async def test_only_vivo_sender_recognizes_exact_keyless_direct_profile(self):
        status = dict(state=0, mac=self.status['mac'], band=1, v_apf=0, v_str=1)
        raw = json.dumps(status).encode()
        self.assertEqual(_status(raw, 'vivo'), 'union_unsupported')
        self.assertEqual(_status(raw, 'vivo', sender=True), 'union_legacy')
        for brand, fields in [('Xiaomi', {}), ('HONOR', {}), ('iQOO', {}),
                              ('vivo', {'v_apf': True}), ('vivo', {'v_str': '1'}),
                              ('vivo', {'mac': '00:00:00:00:00:00'}),
                              ('vivo', {'key': self.status['key']})]:
            result = _status(json.dumps(status | fields).encode(), brand, sender=True)
            self.assertIn(result, ('union_status_invalid', 'union_unsupported'))

    async def test_timeout_and_cancellation_never_retry_a_9954_read(self):
        self.client.read_gatt_char.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            await require_lan(self.client, 'vivo', self.trace)
        self.trace.assert_called_with('read_9954', 'timeout')
        self.client.read_gatt_char.side_effect = asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            await require_lan(self.client, 'vivo', self.trace)
        self.assertEqual(self.client.read_gatt_char.await_count, 2)

    async def test_vivo_can_reply_after_its_five_second_radio_startup(self):
        self.client.read_gatt_char.return_value = json.dumps(self.status).encode()
        for brand in ('vivo', 'iQOO', 'JOVI'):
            with self.subTest(brand=brand), patch('union_sender.asyncio.wait_for',
                                                  wraps=asyncio.wait_for) as wait:
                with self.assertRaisesRegex(TransferError, 'Wi-Fi Direct'):
                    await require_lan(self.client, brand, self.trace)
                wait.assert_awaited_once()
                self.assertEqual(wait.await_args.kwargs['timeout'], 8)


class OrdinarySender(unittest.IsolatedAsyncioTestCase):
    """Drive Engine.send through a synthetic selected BLE device and real loopback TLS."""

    def setUp(self):
        self.enterContext(patch.object(sys, '_androp_vendor_beta', True, create=True))
        self.events = []
        self.enterContext(patch('engine.emit', side_effect=lambda event, **data:
                                self.events.append(dict(event=event, **data))))
        self.ble = self.enterContext(patch('engine.BleakClient'))
        self.client = self.ble.return_value
        self.client.services = [UNION]
        self.client.is_connected = True
        for method in ('connect', 'disconnect', 'read_gatt_char', 'write_gatt_char', 'start_notify'):
            setattr(self.client, method, AsyncMock())
        self.device = NS(address='private-radio')
        self.engine = Engine()
        self.engine.discovering = True
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file = folder / '你好.txt'
        self.body = b'normal picker fixture'
        self.file.write_bytes(self.body)

    def discover(self, frame):
        self.engine.discovered(self.device, frame)
        self.engine.publish_peers()
        return self.events[-1]['peers']

    async def send(self, row):
        await asyncio.wait_for(self.engine.send(row['id'], [str(self.file)],
                                                preserve_originals=True), timeout=7)
        self.assertFalse(self.engine.outgoing)
        self.assertFalse(any(e['event'] == 'trial' for e in self.events))
        diagnostics = [e for e in self.events if e['event'] == 'diagnostic']
        for private in (self.file.name, 'private-radio', '127.0.0.1', row['id'], row['name']):
            self.assertNotIn(private, str(diagnostics))
        return [e for e in self.events if e['event'] == 'transfer']

    async def test_stale_or_replaced_endpoint_does_not_open_bluetooth(self):
        for replacement in (None, advert(name='Different')):
            self.engine.clear_peers()
            row, = self.discover(advert())
            if replacement:
                self.discover(replacement)
            else:
                self.engine.reset_scan_session()
            updates = await self.send(row)
            self.assertEqual(updates[-1]['state'], 'failed')
        self.ble.assert_not_called()

    async def test_no_beta_no_candidate_and_no_radio(self):
        with patch.object(sys, '_androp_vendor_beta', False):
            self.engine = Engine()
            self.engine.discovering = True
            self.assertEqual(self.discover(advert()), [])
        self.ble.assert_not_called()

    async def test_packaged_engine_never_registers_a_direct_receiver(self):
        loop = asyncio.get_running_loop()
        reader = asyncio.StreamReader()
        reader.feed_eof()
        self.engine._observe_enabled = True
        self.engine.discovering = False
        with patch.object(loop, 'connect_read_pipe', new_callable=AsyncMock), \
             patch.object(loop, 'add_signal_handler'), patch.object(loop, 'remove_signal_handler'), \
             patch('engine.asyncio.StreamReader', return_value=reader), \
             patch('native_discovery.NativeDiscovery') as discovery, \
             patch.object(self.engine, 'scanning', new_callable=AsyncMock), \
             patch.object(self.engine, 'huawei', NS(run=AsyncMock(), cancel=Mock(), sync_nearby_visibility=Mock())), \
             patch.object(self.engine, 'vivo', NS(run=AsyncMock(), sync=Mock())):
            await self.engine.run()
            discovery.assert_called_once()
            self.engine.huawei.sync_nearby_visibility.assert_called()
            self.assertIsNone(self.engine.direct)
            for command in ('direct_offer', 'direct_prepare', 'direct_link', 'direct_finished'):
                await self.engine.command(dict(command=command, token='private', approved=True))
            self.assertFalse(any(event['event'].startswith('direct_') for event in self.events))
            self.assertFalse(self.engine.busy)

    async def test_xiaomi_family_never_primes_direct_or_reuses_lyra_on_mta_selection(self):
        for code, model, brand in [('011e', 'ffff', 'Xiaomi'), ('011f', '2210', 'REDMI'),
                                   ('011f', '0a0f', 'POCO')]:
            with self.subTest(brand=brand):
                self.engine.clear_peers()
                self.events.clear()
                self.client.disconnect.reset_mock()
                # A WLAN observation cannot authorize a different BLE identity.
                self.engine.scan_diagnostic('lan_lyra_share_wlan')
                row, = self.discover(advert(code, model, 'Private'))
                self.assertTrue(row['id'].startswith('union:'))
                self.assertEqual(row['brand'], brand)
                with patch('engine.lan_socket') as listener, patch('engine.create_archive') as archive:
                    updates = await self.send(row)
                    listener.assert_not_called()
                    archive.assert_not_called()
                self.client.read_gatt_char.assert_not_called()
                self.client.write_gatt_char.assert_not_called()
                self.client.start_notify.assert_not_called()
                self.client.disconnect.assert_awaited_once()
                self.assertEqual(updates[-1]['state'], 'failed')
                self.assertEqual(updates[-1]['device_brand'], brand)
                outcomes = [(e.get('lan_step'), e.get('lan_outcome')) for e in self.events]
                self.assertIn(('service_9955', 'direct_only'), outcomes)
                self.assertNotIn('read_9954', [step for step, _ in outcomes])

    async def test_honor_9955_only_never_primes_direct_or_offers_files(self):
        self.engine.scan_diagnostic('lan_honor_peer')
        row, = self.discover(advert('038c', '0000', 'Honor'))
        with patch('engine.lan_socket') as listener, patch('engine.create_archive') as archive:
            updates = await self.send(row)
            listener.assert_not_called()
            archive.assert_not_called()
        self.client.read_gatt_char.assert_not_called()
        self.client.write_gatt_char.assert_not_called()
        self.client.start_notify.assert_not_called()
        self.client.disconnect.assert_awaited_once()
        self.assertEqual(updates[-1]['state'], 'failed')
        self.assertEqual(updates[-1]['device_brand'], 'HONOR')
        self.assertTrue(all(e['device_identifier'] is None for e in updates))
        outcomes = [(e.get('lan_step'), e.get('lan_outcome')) for e in self.events]
        self.assertIn(('service_9955', 'direct_only'), outcomes)
        self.assertNotIn('read_9954', [step for step, _ in outcomes])

    async def test_vivo_legacy_flags_never_allow_a_plaintext_direct_write(self):
        row, = self.discover(split_advert('0114', b'priv!@#$%^&*[?]:'))
        self.assertEqual(row['brand'], 'vivo')
        self.client.read_gatt_char.return_value = json.dumps(
            dict(state=0, mac='12:34:56:78:90:ab', band=1, v_apf=0, v_str=1)).encode()
        with patch('engine.lan_socket') as listener, patch('engine.create_archive') as archive:
            updates = await self.send(row)
            listener.assert_not_called()
            archive.assert_not_called()
        self.assertEqual(updates[-1]['state'], 'failed')
        self.client.read_gatt_char.assert_awaited_once_with(READ)
        self.client.write_gatt_char.assert_not_called()
        self.assertNotIn('priv!', repr(self.events))
        self.assertNotIn('12:34:56', repr(self.events))
        outcomes = [e['lan_outcome'] for e in self.events if e.get('lan_step') == 'read_9954']
        self.assertEqual(outcomes[-2:], ['missing', 'direct_only'])

    async def rejected_lan_status(self, raw, expected):
        row, = self.discover(advert())
        self.client.services = [UNION, LAN]
        self.client.read_gatt_char.return_value = raw
        with patch('engine.lan_socket') as listener:
            updates = await self.send(row)
            listener.assert_not_called()
        self.client.read_gatt_char.assert_awaited_once_with(LAN.characteristics[0])
        self.client.write_gatt_char.assert_not_called()
        self.client.start_notify.assert_not_called()
        self.client.disconnect.assert_awaited_once()
        self.assertEqual(updates[-1]['state'], 'failed')
        self.assertTrue(all(e['device_identifier'] is None for e in updates))
        self.assertIn(('read_9897', expected),
                      [(e.get('lan_step'), e.get('lan_outcome')) for e in self.events])

    async def test_incompatible_lan_status_cannot_trigger_an_offer_or_fallback(self):
        await self.rejected_lan_status(b'{"state":0,"key":"invalid"}', 'bad_key')

    async def test_duplicate_9897_status_key_is_an_ambiguous_reply(self):
        raw = '{"state":1,"state":0,"key":"' + Keys().public + '"}'
        await self.rejected_lan_status(raw.encode(), 'invalid')

    async def exercise_lan(self, peer, *, duplicate_accept=False, frame=None):
        row, = self.discover(frame or advert('0214', '0000', 'V2219'))
        self.ble.assert_not_called()
        self.client.services = [UNION, LAN]
        keys = Keys()
        self.client.read_gatt_char.return_value = json.dumps(dict(state=0, key=keys.public)).encode()
        jobs = []

        async def receive(port):
            origin = f'https://127.0.0.1:{port}'
            # This loopback server generates a fresh, self-signed test certificate.
            async with ClientSession(timeout=ClientTimeout(total=4)) as client:
                async with client.ws_connect(origin + '/websocket', ssl=False) as ws:
                    frame = parse_wire(await ws.receive_str(timeout=2))
                    self.assertEqual(frame[:3], ('action', 0, 'wlanBandwidth'))
                    await peer(ws, client, origin)

        async def write(char, payload, *, response):
            self.assertIs(char, LAN.characteristics[1])
            self.assertTrue(response)
            notify = self.client.start_notify.await_args.args[1]
            message = json.loads(payload)
            if 'key' in message:
                keys.derive(message['key'])
                notify(None, json.dumps(dict(wlan='wlan', ip=keys.encrypt('127.0.0.1'))).encode())
            else:
                self.assertEqual(keys.decrypt(message['ip']), '127.0.0.1')
                reply = json.dumps(dict(wlan='wlan', wlan_accept=True, ip=keys.encrypt('127.0.0.1')))
                if duplicate_accept:
                    reply = '{"wlan_accept":false,' + reply[1:]
                notify(None, reply.encode())
                if peer is not None:
                    jobs.append(asyncio.create_task(receive(int(keys.decrypt(message['port'])))))

        self.client.write_gatt_char.side_effect = write
        with patch('engine.lan_addresses', return_value=['127.0.0.1']), \
             patch('engine.private_ipv4', side_effect=lambda value: value == '127.0.0.1'), \
             patch('network_routes.interfaces', return_value=[]):
            try:
                updates = await self.send(row)
            finally:
                await asyncio.gather(*jobs)
        self.assertEqual(updates[-1]['device_brand'], row['brand'])
        self.ble.assert_called_once()
        self.assertIs(self.ble.call_args.args[0], self.device)
        self.client.read_gatt_char.assert_awaited_once_with(LAN.characteristics[0])
        self.client.disconnect.assert_awaited_once()
        return updates[-1]['state']

    async def assert_bandwidth_accepted(self, ws):
        await ws.send_str(wire('ack', 0, 'wlanBandwidth', {}))
        frame = parse_wire(await ws.receive_str(timeout=2))
        self.assertEqual(frame[:3], ('action', 1, 'versionNegotiation'))

    async def assert_no_offer(self, peer, expected, *, duplicate_accept=False):
        self.assertEqual(await self.exercise_lan(peer, duplicate_accept=duplicate_accept), 'failed')
        trace = [(e.get('lan_step'), e.get('lan_outcome')) for e in self.events]
        self.assertIn(expected, trace)
        self.assertNotIn(('file_offer', 'start'), trace)
        self.assertFalse(any(e.get('detail') == 'send_idle_timeout' for e in self.events))

    async def test_duplicate_wlan_accept_cannot_authorize_a_connection(self):
        await self.assert_no_offer(None, ('wlan_reply', 'invalid'), duplicate_accept=True)
        self.assertFalse(any(e.get('lan_step') == 'websocket' for e in self.events))

    async def test_duplicate_control_version_closes_channel_without_idle_timeout(self):
        async def peer(ws, client, origin):
            await self.assert_bandwidth_accepted(ws)
            await ws.send_str('ack:1:versionNegotiation?{"version":2,"version":1}')
            self.assertIn((await ws.receive(timeout=2)).type, (WSMsgType.CLOSE, WSMsgType.CLOSED))
        await self.assert_no_offer(peer, ('control', 'invalid'))

    async def test_version_before_bandwidth_reply_does_not_offer_files(self):
        async def peer(ws, client, origin):
            await ws.send_str(wire('ack', 1, 'versionNegotiation', {'version': 1}))
            self.assertNotEqual((await ws.receive(timeout=2)).type, WSMsgType.TEXT)
        await self.assert_no_offer(peer, ('version', 'out_of_order'))

    async def test_duplicate_bandwidth_reply_does_not_offer_files(self):
        async def peer(ws, client, origin):
            await self.assert_bandwidth_accepted(ws)
            await ws.send_str(wire('ack', 0, 'wlanBandwidth', {}))
            self.assertNotEqual((await ws.receive(timeout=2)).type, WSMsgType.TEXT)
        await self.assert_no_offer(peer, ('bandwidth', 'duplicate'))

    async def test_3331_plus_compatible_9999_download_and_receipt(self):
        received = []

        async def peer(ws, client, origin):
            await self.assert_bandwidth_accepted(ws)
            await ws.send_str(wire('ack', 1, 'versionNegotiation', {'version': 1}))
            kind, index, step, offer = parse_wire(await ws.receive_str(timeout=2))
            self.assertEqual((kind, index, step), ('action', 2, 'sendRequest'))
            self.assertEqual(offer['fileName'], self.file.name)
            task = offer['id']
            for params in [{'taskId': 'wrong'}, [('taskId', task), ('taskId', task)]]:
                async with client.get(origin + '/download', ssl=False, params=params) as response:
                    self.assertEqual(response.status, 403)
            async with client.get(origin + '/download', ssl=False, params={'taskId': task}) as response:
                self.assertEqual(response.status, 200)
                with ZipFile(BytesIO(await response.read())) as archive:
                    self.assertEqual(archive.namelist(), [self.file.name])
                    received.append(archive.read(self.file.name))
            await ws.send_str(wire('action', 10, 'status', {'taskId': task, 'type': 1}))
            await ws.receive_str(timeout=2)

        frames = (advert('0214', '0000', 'V2219'), advert(), advert('038c', '0000', 'Honor'))
        for frame in frames:
            self.engine.clear_peers()
            self.events.clear()
            self.ble.reset_mock()
            self.assertEqual(await self.exercise_lan(peer, frame=frame), 'complete')
        self.assertEqual(received, [self.body] * len(frames))
