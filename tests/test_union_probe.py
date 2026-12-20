# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors

import asyncio
import base64
import json
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from bleak.exc import BleakBluetoothNotAvailableError, BleakBluetoothNotAvailableReason
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from union_probe import UnionProbe, UNION_UUID, _uuid, _status


def key(curve=ec.SECP256R1()):
    public = ec.generate_private_key(curve).public_key()
    return base64.b64encode(public.public_bytes(
        Encoding.DER, PublicFormat.SubjectPublicKeyInfo)).decode()


IDLE = dict(state=0, mac='12:34:56:78:90:ab', key=key())


def advert(code='011e', model='ffff', name=b'K90'):
    token = b'\x12\xab'
    if code[2:] in ('14', '15', '16', '8c'):
        primary, more = b'QTAxMD', b'ExQjJDM0Q0'
    else:
        primary, more = token + bytes(4), bytes(8) + token
    return NS(service_uuids=[UNION_UUID.upper()], local_name='Private Name',
              service_data={_uuid(code): primary,
                            _uuid(model): more + name.ljust(16, b'\0') + b'\1'})


def service(*chars, uuid='9955'):
    return NS(uuid=_uuid(uuid), characteristics=list(chars))


READ = NS(uuid=_uuid('9954'), properties=['read'])
WRITE = NS(uuid=_uuid('9953'), properties=['write'])
UNION = service(READ, WRITE)
LAN = service(uuid='9999')


class ProbeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.probe = UnionProbe()
        self.events = []
        self.device = NS(address='private-address')
        self.radio = [(self.device, advert())]
        self.scanner = self.enterContext(patch('union_probe.BleakScanner'))
        self.clients = self.enterContext(patch('union_probe.BleakClient'))

        async def scan():
            callback = self.scanner.call_args.kwargs['detection_callback']
            for device, ad in self.radio:
                callback(device, ad)

        self.scanner.return_value.__aenter__.side_effect = scan
        self.client = MagicMock(services=[UNION], read_gatt_char=AsyncMock(
            return_value=bytearray(json.dumps(IDLE).encode())))
        self.clients.return_value.__aenter__.return_value = self.client

    async def select(self):
        return (await self.probe.scan(seconds=0))[0]['id']

    async def test_scan_exclusions_are_order_independent_and_reset_per_scan(self):
        primary, response = advert(), advert()
        primary.service_data.pop(_uuid('ffff'))
        response.service_data.pop(_uuid('011e'))
        for reason, frames in (
            ('union_incomplete', [primary, response]),
            ('union_format', [primary, advert('ff1e')]),
            ('union_no_name', [primary, advert(name=b'\xff')]),
            ('union_changed', [advert(), advert(name=b'changed')]),
            ('union_lab_seen', [primary, advert(name=b'AnDrop Lab')]),
            ('union_none', []),
        ):
            for values in (frames, frames[::-1]):
                with self.subTest(reason=reason):
                    self.radio = [(self.device, ad) for ad in values]
                    self.assertEqual(await self.probe.scan(0), [])
                    self.assertEqual(self.probe.empty_reason, reason)
        self.radio = [(self.device, advert()), (NS(address='other'), advert(name='Ｋ９０'.encode()))]
        self.assertEqual(await self.probe.scan(0), [])
        self.assertEqual(self.probe.empty_reason, 'union_duplicate')
        self.radio.append((NS(address='third'), advert('0214', '0000')))
        self.assertEqual([row['brand'] for row in await self.probe.scan(0)], ['vivo'])
        self.radio = [(NS(address=str(i)), advert()) for i in range(129)]
        self.assertEqual(await self.probe.scan(0), [])
        self.assertEqual(self.probe.empty_reason, 'union_overflow')
        self.clients.assert_not_called()

    async def test_bluetooth_errors_reach_trial_without_private_details(self):
        from transfer_trial import TransferTrial
        reason = BleakBluetoothNotAvailableReason
        for error, code in (
            (reason.POWERED_OFF, 'union_bluetooth_off'),
            (reason.DENIED_BY_USER, 'union_bluetooth_denied'),
            (reason.DENIED_BY_SYSTEM, 'union_bluetooth_denied'),
            (reason.DENIED_BY_UNKNOWN, 'union_bluetooth_denied'),
            (reason.UNKNOWN, 'union_scan_failed'),
        ):
            events = []
            self.scanner.side_effect = BleakBluetoothNotAvailableError('private-address', error)
            trial = TransferTrial(NS(busy=False, discovering=False, scan_enabled=True),
                                  lambda kind, **data: events.append((kind, data)))
            trial.session = 'b' * 32
            await trial.run('scan')
            self.assertEqual(events[-2], ('diagnostic', dict(detail=code, phase='discovery')))
            fault = {'union_bluetooth_off': 'off', 'union_bluetooth_denied': 'denied'}.get(code, 'bluetooth')
            probe = dict(callbacks=0, uuid3331=0, primary6=0, response27=0,
                         paired=0, valid=0, candidates=0, fault=fault)
            self.assertEqual(events[-1], ('trial', dict(code=code, session='b' * 32, finished=True, probe=probe)))
            self.assertNotIn('private-address', str(events))
        self.clients.assert_not_called()

    async def test_probe_reports_aggregate_counts_not_devices_or_split_pairs(self):
        other, primary, response = advert(), advert(), advert()
        other.service_uuids = []
        primary.service_data.pop(_uuid('ffff'))
        response.service_data.pop(_uuid('011e'))
        self.radio = [(self.device, ad) for ad in (other, primary, response)]
        self.assertEqual(await self.probe.scan(0), [])
        self.assertEqual(self.probe.details, dict(callbacks=3, uuid3331=2, primary6=1,
                                                response27=1, paired=0, valid=0, candidates=0))
        old_callback = self.scanner.call_args.kwargs['detection_callback']
        self.radio = [(NS(address='separate'), advert('ff1e')), (self.device, advert())]
        self.radio.append(self.radio[-1])
        await self.select()
        old_callback(self.device, advert())
        self.assertEqual(self.probe.details, dict(callbacks=3, uuid3331=3, primary6=3,
                                                response27=3, paired=3, valid=2, candidates=1))
        self.probe.details['callbacks'] = 65535
        self.scanner.call_args.kwargs['detection_callback'](self.device, advert())
        self.assertEqual(self.probe.details['callbacks'], 65535)
        self.probe.clear()
        self.assertEqual(self.probe.details, {})

    async def test_probe_distinguishes_layout_and_io_failures_without_identifiers(self):
        unsupported = NS(uuid=WRITE.uuid, properties=['write-without-response'])
        for services, expected in [
            ([UNION, UNION], dict(service9955='multiple', service9999='none')),
            ([service(READ, unsupported)], dict(service9955='one', service9999='none',
                                               char9954='supported', char9953='unsupported')),
            ([service(WRITE, WRITE)], dict(service9955='one', service9999='none',
                                           char9954='none', char9953='multiple')),
        ]:
            self.client.services = services
            await self.probe.check(await self.select(), self.events.append)
            self.assertEqual({k: v for k, v in self.probe.details.items()
                              if k.startswith(('service','char'))}, expected)
        self.client.services = [UNION, LAN]
        for exc, fault in [(TimeoutError, 'timeout'), (PermissionError, 'permission'),
                           (ConnectionResetError, 'disconnected'), (OSError, 'io'),
                           (ValueError, 'invalid'), (RuntimeError, 'other')]:
            self.client.read_gatt_char.side_effect = exc('private-address')
            await self.probe.check(await self.select(), self.events.append)
            self.assertEqual(self.probe.details['fault'], fault)
            self.assertEqual(self.probe.details['mode'], 'check')
            self.assertEqual(self.probe.details['brand'], 'Xiaomi')
            self.assertNotIn('private', str(self.probe.details))
            self.assertNotIn('status', self.probe.details)
        self.client.read_gatt_char.side_effect = None
        await self.probe.check(await self.select(), self.events.append)
        self.assertNotIn('fault', self.probe.details)
        self.assertEqual(self.probe.details['status'], 'ready')

    def test_status_diagnostics_only_include_known_names_and_validation_stage(self):
        for raw, status in [
            (b'', 'length'), (b'{}' * 257, 'length'), (b'{"state":0,"state":1}', 'json'),
            (b'[]', 'object'), (dict(state=False), 'state'), (dict(state=1, reason=2), 'busy'),
            (dict(state=0, reason=0), 'reason'), (dict(state=0, frequency=False), 'optional'),
            (dict(state=0), 'missing_key'), (IDLE | {'mac': 'private'}, 'mac'),
            (IDLE | {'key': 'private'}, 'key'), (IDLE, 'ready'),
            (IDLE | {'private':'private', 'more': 123, 'catShare': True, 'pv': 4}, 'extra'),
        ]:
            details = {}
            value = raw if isinstance(raw, bytes) else json.dumps(raw).encode()
            self.assertEqual(_status(value, 'Xiaomi', details), _status(value, 'Xiaomi'))
            self.assertEqual(details['status'], status)
            if status == 'extra':
                self.assertEqual(details['fields'], ['catShare', 'key', 'mac', 'other', 'pv', 'state'])
            for secret in ('private', 'more', IDLE['mac'], IDLE['key']):
                self.assertNotIn(secret, str(details))

    async def test_trial_snapshots_survive_teardown_and_link_the_correct_lan_attempt(self):
        from engine import Engine
        from transfer_trial import TransferTrial
        engine, events, ready = Engine(), [], asyncio.Event()
        def emit(kind, **data):
            events.append((kind, data))
            if kind == 'trial' and data['code'] == 'union_choose':
                ready.set()
        trial = TransferTrial(engine, emit)
        self.client.services = [LAN, UNION]
        scan = UnionProbe.scan
        self.enterContext(patch.object(UnionProbe, 'scan', lambda probe: scan(probe, 0)))
        task_ids = []
        async def send(session, *_args, **_kwargs):
            task_ids.append(session['id'])
            session['trial_progress']('preparing')
            session['trial_progress']('failed')
        engine.send_selected = send
        with patch('transfer_trial.sample_offer', side_effect=[{}, PermissionError('private')]):
            for i in range(3):
                events.clear()
                ready.clear()
                command = dict(session=str(i)*32)
                trial.command(dict(command, action='scan'))
                await asyncio.wait_for(ready.wait(), 1)
                selection = events[-1][1]
                selected = selection['choices'][0]['id']
                trial.command(dict(command, action='select', id=selected, send=i != 2, brand='private'))
                await asyncio.wait_for(trial.job, 1)
                terminal = events[-1][1]
                self.assertTrue(terminal['finished'])
                self.assertIsNone(trial.transfer_id)
                self.assertIsNone(trial.last_probe)
                self.assertNotIn('brand', selection['probe'])
                self.assertEqual(terminal['probe']['brand'], 'Xiaomi')
                self.assertEqual(terminal['probe']['service9999'], 'one')
                self.assertEqual(terminal['probe']['service9955'], 'one')
                public = [data if kind == 'diagnostic' else data.get('probe') for kind, data in events]
                for secret in (selected, 'private', 'K90', IDLE['key'], IDLE['mac']):
                    self.assertNotIn(secret, str(public))
                if i == 0:
                    first = next(data for kind, data in events if data.get('code') == 'union_lan_preparing')
                    self.assertEqual(first['transfer_id'], task_ids[0])
                    self.assertEqual(terminal['transfer_id'], task_ids[0])
                    self.assertEqual(terminal['probe']['mode'], 'send')
                    self.assertNotIn(task_ids[0], str(public))
                elif i == 1:
                    self.assertEqual(terminal['code'], 'union_connect_failed')
                    self.assertEqual(terminal['probe']['fault'], 'permission')
                    self.assertRegex(terminal['transfer_id'], '^[0-9a-f]{32}$')
                    self.assertNotEqual(terminal['transfer_id'], task_ids[0])
                else:
                    self.assertEqual(terminal['code'], 'union_ready')
                    self.assertEqual(terminal['probe']['mode'], 'check')
                    self.assertNotIn('fault', terminal['probe'])
                    self.assertNotIn('transfer_id', terminal)
        self.assertEqual(len(task_ids), 1)

    async def test_explicit_check_only_once_then_no_selection_left(self):
        choices = await self.probe.scan(seconds=0)
        self.scanner.assert_called_once()
        self.assertEqual(self.scanner.call_args.kwargs['service_uuids'], [UNION_UUID])
        self.clients.assert_not_called()
        choice = choices[0]['id']
        self.assertRegex(choice, '^[0-9a-f]{32}$')
        self.assertEqual(choices, [dict(id=choice, name='K90', brand='Xiaomi')])
        await asyncio.gather(*(self.probe.check(choice, self.events.append) for _ in range(2)))
        self.clients.assert_called_once_with(self.device, timeout=10)
        self.client.read_gatt_char.assert_awaited_once_with(READ)
        self.client.write_gatt_char.assert_not_called()
        self.assertCountEqual(self.events, ['union_connecting', 'union_reading',
                                            'union_ready', 'union_expired'])
        self.assertNotEqual(choice, await self.select())

    async def test_explicit_honor_probe_can_still_read_once_without_writing(self):
        self.radio = [(self.device, advert('038c', '0000', b'Honor'))]
        await self.probe.check(await self.select(), self.events.append)
        self.assertEqual(self.events, ['union_connecting', 'union_reading', 'union_ready'])
        self.client.read_gatt_char.assert_awaited_once_with(READ)
        self.client.write_gatt_char.assert_not_called()

    async def test_supported_layouts_and_name_field(self):
        for code, model, brand in [('011f', '2210', 'REDMI'), ('011f', '0a0f', 'POCO'),
                                   ('0214', '0000', 'vivo'), ('0715', '0000', 'iQOO'),
                                   ('0316', '0000', 'JOVI'), ('038c', '0000', 'HONOR'),
                                   ('028c', '0400', 'HONOR'), ('038c', '0500', 'HONOR')]:
            self.radio = [(self.device, advert(code, model, '我的手机\t'.encode()))]
            row, = await self.probe.scan(0)
            self.assertEqual((row['name'], row['brand']), ('我的手机…', brand))

    async def test_oshare_17255_fixtures_in_corebluetooth_representation(self):
        # The same three inputs as virtual-union/oshare/Probe.java. Android
        # sees 62 raw bytes. The Mac gets UUIDs plus two service-data values.
        for vendor, flags, model, brand in ((30, 1, 0xffff, 'Xiaomi'),
                                             (20, 3, 0, 'vivo'),
                                             (140, 3, 0x0400, 'HONOR')):
            with self.subTest(brand=brand):
                token = b'AB' + bytes(12) + b'AB' if vendor == 30 else b'QTAxMDExQjJDM0Q0'
                parts = {_uuid(f'{flags:02x}{vendor:02x}'): token[:6],
                         _uuid(f'{model:04x}'): token[6:] + b'Virtual Fixture\0\1'}
                def observation(data):
                    return self.device, NS(service_uuids=[UNION_UUID], service_data=data)
                self.radio = [observation(parts)]
                rows = await self.probe.scan(seconds=0)
                self.assertEqual([(r['brand'], r['name']) for r in rows], [(brand, 'Virtual Fixture')])
                self.radio = [observation({k: v}) for k, v in parts.items()]
                self.assertEqual(await self.probe.scan(seconds=0), [])
        self.clients.assert_not_called()

    async def test_reject_anonymous_lab_other_modes_invalid_and_partial(self):
        invalid = [advert(name=x) for x in (b'', b' ', b'a\0hidden', b'\n', b'\xff',
                   b'anDropLab', b'AnDrop-Lab', b'Transfer Lab', 'a\u202eb'.encode())]
        invalid += [advert(code) for code in ('010a', '0120', '01ff', '038c', '0314', 'ff1e')]
        extra = advert()
        extra.service_uuids.append(_uuid('3333'))
        invalid.append(extra)
        for change in (lambda d: d.pop(_uuid('ffff')), lambda d: d.pop(_uuid('011e')),
                       lambda d: d.update({_uuid('8181'): bytes(6)}),
                       lambda d: d.update({_uuid('011e'): bytes(6)}),
                       lambda d: d.update({_uuid('ffff'): d[_uuid('ffff')][:-1] + b'\2'})):
            ad = advert()
            change(ad.service_data)
            invalid.append(ad)
        for i, ad in enumerate(invalid):
            self.radio = [(self.device, ad)]
            self.assertEqual(await self.probe.scan(0), [], i)
        self.clients.assert_not_called()

    async def test_conflicting_names_addresses_and_limit(self):
        self.radio *= 2
        self.assertEqual(len(await self.probe.scan(0)), 1)
        self.radio.append((NS(address='other'), advert(name=b'k90')))
        self.assertEqual(await self.probe.scan(0), [])
        self.radio = [(self.device, advert(name=n)) for n in (b'a', b'b')]
        self.assertEqual(await self.probe.scan(0), [])
        self.radio = [(NS(address=str(i)), advert(name=str(i).encode())) for i in range(24)]
        rows = await self.probe.scan(0)
        self.assertEqual(len({row['id'] for row in rows}), 20)
        await self.probe.check('invalid', self.events.append)
        await self.probe.check(rows[1]['id'], self.events.append)
        self.assertEqual(self.events, ['union_expired'] * 2)
        self.clients.assert_not_called()

    async def test_conflicting_complete_profiles_override_prior_candidates(self):
        old = advert()
        old.service_data.pop(_uuid('ffff'))
        self.radio = [(self.device, old), (self.device, advert())]
        self.assertEqual(len(await self.probe.scan(0)), 1)
        self.radio.append((self.device, advert(name=b'anDropLab')))
        self.assertEqual(await self.probe.scan(0), [])
        self.radio = [(self.device, advert()), (NS(address='other'), advert(name='Ｋ９０'.encode()))]
        self.assertEqual(await self.probe.scan(0), [])
        self.radio = [(NS(address=str(i)), advert(name=str(i).encode())) for i in range(129)]
        self.assertEqual(await self.probe.scan(0), [])
        self.clients.assert_not_called()

    async def test_lab_split_token_is_excluded_even_if_renamed(self):
        ad = advert('0314', '0000')
        ad.service_data[_uuid('0314')] = b'AB1122'
        ad.service_data[_uuid('0000')] = b'01234567CD' + ad.service_data[_uuid('0000')][10:]
        self.radio = [(self.device, ad)]
        self.assertEqual(await self.probe.scan(0), [])

    async def test_clear_deadline_and_scan_error_invalidate_selection(self):
        choice = await self.select()
        self.probe.clear()
        await self.probe.check(choice, self.events.append)
        choice = await self.select()
        self.probe._expires = 0
        await self.probe.check(choice, self.events.append)
        choice = await self.select()
        self.scanner.side_effect = RuntimeError('private-address')
        with self.assertRaisesRegex(RuntimeError, '^union_scan_failed$'):
            await self.probe.scan(0)
        await self.probe.check(choice, self.events.append)
        self.assertEqual(self.events, ['union_expired'] * 3)
        self.clients.assert_not_called()

    async def test_service_and_characteristic_resolution(self):
        for services, error in [([], 'union_service_missing'),
                                ([UNION, UNION], 'union_ambiguous'),
                                ([service(READ, READ, WRITE)], 'union_ambiguous'),
                                ([service(READ, WRITE, WRITE)], 'union_ambiguous'),
                                ([service(WRITE)], 'union_status_missing'),
                                ([service(READ), service(WRITE, uuid='8888')], 'union_handoff_missing'),
                                ([service(READ, NS(uuid=WRITE.uuid, properties=['write-without-response']))],
                                 'union_handoff_missing')]:
            self.client.services = services
            await self.probe.check(await self.select(), self.events.append)
            self.assertEqual(self.events[-1], error)
        self.client.read_gatt_char.assert_not_called()
        self.client.write_gatt_char.assert_not_called()

    async def test_lan_requires_explicit_opt_in_and_disconnect_before_callback(self):
        self.client.services = [UNION, LAN]
        await self.probe.check(await self.select(), self.events.append)
        self.assertEqual(self.events[-1], 'union_ready')
        self.client.read_gatt_char.reset_mock()
        self.clients.return_value.__aexit__.reset_mock()
        self.events.clear()

        async def trial(device):
            self.clients.return_value.__aexit__.assert_awaited_once()
            self.assertIs(device, self.device)
            self.events.append('lan')

        await self.probe.check(await self.select(), self.events.append, trial)
        self.assertEqual(self.events, ['union_connecting', 'lan'])
        failed = AsyncMock(side_effect=RuntimeError('private'))
        await self.probe.check(await self.select(), self.events.append, failed)
        self.assertEqual(self.events[-1], 'union_connect_failed')
        self.client.services = [LAN, LAN]
        await self.probe.check(await self.select(), self.events.append, failed)
        self.assertEqual(self.events[-1], 'union_ambiguous')
        failed.assert_awaited_once()
        self.client.read_gatt_char.assert_not_called()
        self.client.write_gatt_char.assert_not_called()

    async def test_no_lan_or_invalidated_while_connected(self):
        trial = AsyncMock()
        await self.probe.check(await self.select(), self.events.append, trial)
        self.assertEqual(self.events[-1], 'union_ready')
        self.client.services = [LAN]
        self.clients.return_value.__aexit__.side_effect = lambda *_: self.probe.clear()
        await self.probe.check(await self.select(), self.events.append, trial)
        self.assertEqual(self.events[-1], 'union_expired')
        trial.assert_not_called()

    async def test_errors_timeout_and_cancellation(self):
        self.client.read_gatt_char.side_effect = RuntimeError('private')
        await self.probe.check(await self.select(), self.events.append)
        self.assertEqual(self.events, ['union_connecting', 'union_reading', 'union_read_failed'])
        self.clients.side_effect = TimeoutError('private')
        await self.probe.check(await self.select(), self.events.append)
        self.assertEqual(self.events[-1], 'union_timeout')
        self.clients.side_effect = ValueError('private')
        await self.probe.check(await self.select(), self.events.append)
        self.assertEqual(self.events[-1], 'union_connect_failed')
        self.clients.side_effect = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await self.probe.check(await self.select(), self.events.append)

    async def test_read_errors_never_leak_data_or_retry(self):
        self.client.read_gatt_char.return_value = json.dumps(
            IDLE | {'transferLab': 1, 'name': 'private'}).encode()
        trial = AsyncMock()
        await self.probe.check(await self.select(), self.events.append, trial)
        self.assertEqual(self.events, ['union_connecting', 'union_reading', 'union_unsupported'])
        trial.assert_not_called()
        self.client.read_gatt_char.assert_awaited_once_with(READ)
        self.client.write_gatt_char.assert_not_called()

    def test_status_accepts_only_idle_stock_payloads(self):
        for brand, extra in [('Xiaomi', dict(frequency=2412)), ('HONOR', {}),
                             ('iQOO', dict(band=1, dName='private'))]:
            self.assertEqual(_status(json.dumps(IDLE | extra).encode(), brand), 'union_ready')
        for fields, expected in [
            (dict(state=1, reason=3), 'union_busy'), (dict(state=0), 'union_unsupported'),
            *[(IDLE | {k: 1}, 'union_unsupported') for k in (
                'catShare', 'transferLab', 'id', 'version', 'd_port', 'https', 'v_str')],
            *[(IDLE | {k: v}, 'union_status_invalid') for k, v in (
                ('state', False), ('state', 2), ('state', '0'), ('reason', 0), ('key', 'private'),
                ('mac', '02:00:00:00:00:00'), ('mac', '00:00:00:00:00:00'), ('mac', ''),
                ('mac', '11:22:33:44:55:66'), ('key', key(ec.SECP384R1())), ('key', IDLE['key'] + '\n'))],
        ]:
            self.assertEqual(_status(json.dumps(fields).encode(), 'Xiaomi'), expected)
        for raw in (b'', b'[]', b'\xff', b'{' + bytes(512), b'{"state":1,"state":0}'):
            self.assertEqual(_status(raw, 'Xiaomi'), 'union_status_invalid')
