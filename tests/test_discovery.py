# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors

import asyncio, inspect, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from engine import Engine, PEER_TTL, bu
from peer_metadata import UNION_UUID

ID = 'mta11:112233445566'
DEVICE = SimpleNamespace(address='test-endpoint')
def advertisement(role='r'):
    return SimpleNamespace(service_data={bu('3333'): f'112233445566-{role}--1-11-9'.encode(), bu('3334'): b'Test device'}, local_name=None)

def union_advertisement(key='011e',partial=False):
    token=b'\x12\xab'
    data={bu(key):token+bytes(4)}
    if not partial:
        data[bu('ffff')]=bytes(8)+token+b'private name'.ljust(16,b'\0')+b'\x01'
    return SimpleNamespace(service_uuids=[UNION_UUID],service_data=data,local_name='private label')

class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine=Engine(); self.engine.discovering=True
        self.clock=Mock(return_value=100)
        patch('engine.time',SimpleNamespace(monotonic=self.clock)).start()
        self.events=patch('engine.emit').start()
        self.addCleanup(patch.stopall)
        self.engine.discovered(DEVICE,advertisement())

    def diagnostics(self):
        return [c.kwargs for c in self.events.call_args_list if c.args==('diagnostic',)]

    def test_xiaomi_apple_observations_never_become_send_targets(self):
        self.engine.clear_peers()
        self.events.reset_mock()
        for services, data in [([bu('fc66')], {}), ([bu('fc66')], {bu('fc66'): b'private'}),
                               ([bu('fc66'), '01020304-0506-0708-0900-000000000048'], advertisement().service_data)]:
            for _ in range(2):
                self.engine.discovered(DEVICE, SimpleNamespace(service_uuids=services, service_data=data,
                                                                local_name='Lab'))
        self.assertEqual([d['detail'] for d in self.diagnostics()],
                         ['ble_xiaomi_fc66','ble_xiaomi_fc66_data','ble_lyra_uuid_name'])
        self.assertFalse(self.engine.devices or self.engine.peers or self.engine.brand_hints)
        self.assertNotIn('Lab', str(self.events.call_args_list))
        self.assertNotIn('private', str(self.events.call_args_list))
        self.assertNotIn(DEVICE.address, str(self.events.call_args_list))

    def test_honor_apple_shape_is_not_a_peer_or_brand_hint(self):
        self.engine.clear_peers()
        self.events.reset_mock()
        for name in (None, 'private', '\x7f\x04\x12\x01ABprivate', '\x7f\x04\x17\x01ABprivate'):
            self.engine.discovered(DEVICE, SimpleNamespace(service_uuids=[bu('fcf8')],service_data={},local_name=name))
        self.assertEqual([d['detail'] for d in self.diagnostics()], ['ble_honor_fcf8','ble_honor_fcf8_name'])
        self.assertFalse(self.engine.peers or self.engine.devices or self.engine.brand_hints)
        self.assertNotIn('private', str(self.events.call_args_list))

    async def test_fe35_requires_both_fields_in_one_callback_and_is_anonymous(self):
        self.engine.reset_scan_session()
        self.events.reset_mock()
        service={bu('fe35'):b'private service'}
        company={0x027D:b'private manufacturer'}
        def observe(data, manufacturer):
            self.engine.discovered(DEVICE,SimpleNamespace(service_uuids=[bu('fe35')],service_data=data,
                                                         manufacturer_data=manufacturer,local_name='private label'))
        observe(service,None)
        observe({},company)
        observe(service,{0x027E:b'private manufacturer'})
        self.events.assert_not_called()
        observe(service,company)
        observe(service,company)
        self.engine.clear_peers()  # Retrying a scan keeps the same chooser session.
        observe(service,company)
        self.engine.publish_peers()
        fact={'detail':'ble_fe35_manufacturer','phase':'discovery'}
        self.assertEqual(self.diagnostics(),[fact])
        self.assertEqual(self.engine.scan_facts,{fact['detail']})
        self.assertEqual(self.events.call_args.kwargs,{'peers':[],'xiaomi_union_visible':False,'brand_hints':[]})
        self.assertFalse(self.engine.peers or self.engine.devices or self.engine.brand_hints or self.engine.huawei.peers)
        await self.engine.command({'command':'scan','value':False})
        observe(service,company)
        self.assertEqual(self.diagnostics(),[fact])
        await self.engine.command({'command':'scan','value':True})
        observe(service,company)
        self.assertEqual(self.diagnostics(),[fact,fact])
        self.assertNotIn('private',str(self.events.call_args_list))
        self.assertNotIn(DEVICE.address,str(self.events.call_args_list))

    def test_fe35_data_collision_neither_creates_nor_revokes_a_classic_route(self):
        self.engine.reset_scan_session()
        self.events.reset_mock()
        ad=advertisement()
        ad.manufacturer_data={0x027D:b'private manufacturer'}
        ad.service_data[bu('fe35')]=b'private service'
        for services in ([],[bu('fe35')]):
            ad.service_uuids=services
            self.engine.discovered(DEVICE,ad)
        self.assertEqual(self.diagnostics(),[{'detail':'ble_fe35_manufacturer','phase':'discovery'}])
        self.assertFalse(self.engine.peers or self.engine.devices or self.engine.brand_hints)
        ad.service_uuids.append(bu('3333'))  # Independent, explicitly advertised receiver.
        self.engine.discovered(DEVICE,ad)
        self.assertIn(ID,self.engine.devices)
        ad.service_uuids=[bu('fe35')]
        ad.service_data[bu('3333')]=b'not a receiver'
        self.engine.discovered(DEVICE,ad)
        self.assertIn(ID,self.engine.devices)

    def test_union_is_anonymous_and_never_a_send_route(self):
        self.engine.clear_peers()
        self.events.reset_mock()
        for ad, visible in [(union_advertisement(partial=True),False),
                            (union_advertisement('01ff'),False),
                            (union_advertisement(),True)]:
            for _ in range(3):
                self.engine.discovered(DEVICE,ad)
            self.engine.publish_peers()
            self.assertEqual(self.events.call_args.kwargs,{'peers':[],'xiaomi_union_visible':visible,
                                                          'brand_hints':['Xiaomi'] if visible else []})
        self.assertEqual(self.diagnostics(),[{'detail':code,'phase':'discovery'}
                         for code in ['ble_union_partial','ble_union_full','ble_union_xiaomi']])
        self.assertNotIn('private',str(self.events.call_args_list))
        self.assertNotIn(DEVICE.address,str(self.events.call_args_list))
        self.assertEqual(self.engine.peers,{})
        self.assertEqual(self.engine.devices,{})

    def test_split_union_is_anonymous_and_does_not_offer_a_transfer(self):
        self.engine.clear_peers()
        self.events.reset_mock()
        for code in ('0314','038c'):
            data = {bu(code):b'AB1298',bu('0000'):b'01234567CD'+b'private'.ljust(16,b'\0')+b'\x01'}
            self.engine.discovered(DEVICE,SimpleNamespace(service_uuids=[UNION_UUID],service_data=data))
        self.engine.publish_peers()
        self.assertEqual(self.events.call_args.kwargs,{'peers':[],'xiaomi_union_visible':False,'brand_hints':['HONOR','vivo']})
        self.assertEqual(self.diagnostics(),[{'detail':'ble_union_full','phase':'discovery'}])
        self.assertNotIn('private',str(self.events.call_args_list))
        self.assertNotIn('AB1298',str(self.events.call_args_list))

    def test_passive_brands_are_anonymous_expire_and_never_create_routes(self):
        self.engine.clear_peers()
        self.events.reset_mock()
        for flags, expected in [(4,'OPPO'),(8,'OnePlus'),(17,'realme'),(12,None)]:
            data={bu('6666'):bytes([17])+bytes(22)+bytes([flags]),bu('6667'):bytes(20)}
            for services in [[],[bu('6667')]]:
                self.engine.discovered(DEVICE,SimpleNamespace(service_uuids=services,service_data=data))
                self.engine.publish_peers()
                self.assertEqual(self.events.call_args.kwargs['brand_hints'],[expected] if services and expected else [])
                self.engine.clear_peers()
        for role in ['s','r','sr']:
            data={bu('8181'):advertisement(role).service_data[bu('3333')]}
            self.engine.discovered(DEVICE,SimpleNamespace(service_uuids=[bu('8181')],service_data=data))
            self.engine.publish_peers()
            self.assertEqual(self.events.call_args.kwargs['brand_hints'],[] if role=='s' else ['OnePlus'])
        for key in ['2210','0a0f']:
            ad=union_advertisement('011f')
            ad.service_data[bu(key)]=ad.service_data.pop(bu('ffff'))
            self.engine.discovered(DEVICE,ad)
        self.engine.publish_peers()
        self.assertEqual(self.events.call_args.kwargs,{'peers':[],'xiaomi_union_visible':True,'brand_hints':['OnePlus','POCO','REDMI']})
        self.assertEqual(self.engine.devices,{})
        self.assertNotIn(DEVICE.address,str(self.events.call_args_list))
        self.assertNotIn('private',str(self.events.call_args_list))
        self.clock.return_value+=PEER_TTL
        self.engine.publish_peers()
        self.assertEqual(self.events.call_args.kwargs['brand_hints'],[])

    def test_conflicting_brands_keep_classic_route_generic(self):
        ad=advertisement()
        ad.service_uuids=[bu('3333'),bu('8181')]
        ad.service_data[bu('8181')]=ad.service_data[bu('3333')]
        ad.service_data[bu('3334')]=b'OnePlus'
        self.engine.discovered(DEVICE,ad)
        self.assertNotIn('brand',self.engine.peers[ID])
        self.assertEqual(self.engine.brand_hints,{})

    def test_union_visibility_expires_without_fresh_complete_xiaomi_record(self):
        self.engine.discovered(DEVICE,union_advertisement())
        self.clock.return_value=108
        self.engine.discovered(DEVICE,union_advertisement())
        self.clock.return_value=117
        self.engine.discovered(DEVICE,union_advertisement(partial=True))
        self.engine.discovered(DEVICE,union_advertisement('01ff'))
        self.engine.publish_peers()
        self.assertTrue(self.events.call_args.kwargs['xiaomi_union_visible'])
        self.clock.return_value=118
        self.engine.publish_peers()
        self.assertFalse(self.events.call_args.kwargs['xiaomi_union_visible'])

    def test_union_data_key_collision_cannot_affect_real_receiver(self):
        self.engine.discovered(DEVICE,union_advertisement('3333'))
        self.assertIn(ID,self.engine.peers)
        self.engine.clear_peers()
        ad=advertisement()
        ad.service_uuids=[UNION_UUID]
        self.engine.discovered(DEVICE,ad)
        self.assertEqual(self.engine.devices,{})
        ad.service_uuids.append(bu('3333'))
        self.engine.discovered(DEVICE,ad)
        self.assertIn(ID,self.engine.devices)

    async def test_chooser_lifetime_scopes_diagnostics_and_invalidates_callbacks(self):
        self.engine.scan_token=object()
        callback=self.engine.discovery_callback(self.engine.scan_token)
        callback(DEVICE,union_advertisement())
        await self.engine.command({'command':'scan','value':True})
        callback(DEVICE,advertisement())
        callback(DEVICE,union_advertisement())
        await self.engine.command({'command':'scan','value':False})
        self.assertFalse(self.events.call_args.kwargs['xiaomi_union_visible'])
        await self.engine.command({'command':'scan','value':True})
        callback(DEVICE,union_advertisement())
        self.engine.publish_peers()
        self.assertFalse(self.events.call_args.kwargs['xiaomi_union_visible'])
        self.engine.discovered(DEVICE,union_advertisement())
        self.engine.discovered(DEVICE,advertisement())
        self.assertEqual([d['detail'] for d in self.diagnostics()],
                         ['ble_3333_receiver','ble_union_full','ble_union_xiaomi',
                          'ble_union_full','ble_union_xiaomi','ble_3333_receiver'])
        await self.engine.command({'command':'enabled','value':False})
        self.assertFalse(self.events.call_args.kwargs['xiaomi_union_visible'])

    async def test_dual_service_scan_retries_do_not_log_exceptions_or_duplicate_facts(self):
        scanner=AsyncMock()
        scanner.__aenter__.side_effect=[RuntimeError('private error'),RuntimeError('private retry'),scanner]
        waits=iter([5,5,1])
        async def sleep(seconds):
            self.assertEqual(seconds,next(waits))
            if seconds==1:raise asyncio.CancelledError()
        with patch('engine.BleakScanner',return_value=scanner) as create,patch('engine.asyncio.sleep',side_effect=sleep):
            with self.assertRaises(asyncio.CancelledError):await self.engine.scanning()
        self.assertEqual(create.call_args.kwargs['service_uuids'],[bu('3333'),UNION_UUID,bu('8181'),bu('6667'),bu('fc66'),bu('fcf8'),bu('fe35')])
        self.assertEqual([d['detail'] for d in self.diagnostics()],
                         ['ble_3333_receiver','ble_scan_failed','ble_scan_started'])
        self.assertNotIn('private',str(self.events.call_args_list))

    def test_callback_matches_bleak_contract_and_cannot_cross_scan_sessions(self):
        old=object();new=object()
        callback=self.engine.discovery_callback(old)
        self.assertEqual(len(inspect.signature(callback).parameters),2)
        self.engine.clear_peers();self.engine.scan_token=new
        callback(DEVICE,advertisement())
        self.assertEqual(self.engine.peers,{})
        self.engine.discovery_callback(new)(DEVICE,advertisement())
        self.assertIn(ID,self.engine.peers)

    def test_expiry_removes_display_and_connection_route_at_boundary(self):
        self.clock.return_value=100+PEER_TTL-0.01
        self.engine.publish_peers()
        self.assertEqual(len(self.events.call_args.kwargs['peers']),1)
        self.clock.return_value=100+PEER_TTL
        self.engine.publish_peers()
        self.assertEqual(self.events.call_args.kwargs['peers'],[])
        self.assertEqual(self.engine.devices,{})

    def test_publishing_does_not_extend_lifetime_but_new_advertisement_does(self):
        self.clock.return_value=109;self.engine.publish_peers()
        self.assertEqual(self.engine.peers[ID]['last'],100)
        self.engine.discovered(DEVICE,advertisement())
        self.clock.return_value=115;self.engine.publish_peers()
        self.assertIn(ID,self.engine.peers)
        self.clock.return_value=119;self.engine.publish_peers()
        self.assertEqual(self.engine.peers,{})

    def test_partial_packets_do_not_refresh_or_prematurely_revoke(self):
        self.clock.return_value=105
        self.engine.discovered(DEVICE,SimpleNamespace(service_data={},local_name=None))
        self.assertEqual(self.engine.peers[ID]['last'],100)

    def test_sender_only_advertisement_revokes_receiver_immediately(self):
        self.engine.discovered(DEVICE,advertisement('s'))
        self.assertEqual(self.engine.peers,{})
        self.assertEqual(self.events.call_args.kwargs['peers'],[])

    def test_old_endpoint_cannot_revoke_new_route(self):
        replacement=SimpleNamespace(address='rotated-endpoint')
        self.engine.discovered(replacement,advertisement())
        self.engine.discovered(DEVICE,advertisement('s'))
        self.assertIs(self.engine.devices[ID],replacement)

    async def test_closing_chooser_clears_and_ignores_late_callbacks(self):
        await self.engine.command({'command':'scan','value':False})
        self.engine.discovered(DEVICE,advertisement())
        self.assertEqual(self.engine.peers,{})
        self.assertEqual(self.engine.devices,{})
        await self.engine.command({'command':'scan','value':True})
        self.assertEqual(self.engine.peers,{})

    async def test_switching_off_clears_and_ignores_callbacks(self):
        await self.engine.command({'command':'enabled','value':False})
        self.engine.discovered(DEVICE,advertisement())
        self.assertEqual(self.engine.peers,{})

    async def test_stale_send_does_not_connect_or_prepare(self):
        self.clock.return_value=100+PEER_TTL
        with patch('engine.BleakClient') as client:
            await self.engine.send(ID,['unused-file'])
        client.assert_not_called()
        self.assertIsNone(self.engine.session)
        self.assertEqual(self.events.call_args.args,('transfer',))
        self.assertEqual(self.events.call_args.kwargs['state'],'failed')

    async def test_send_keeps_selected_route_when_chooser_closes_during_preparation(self):
        async def close_during_open(operation,*args):
            await self.engine.command({'command':'scan','value':False})
            return operation(*args)
        with tempfile.TemporaryDirectory() as folder:
            file=Path(folder)/'example.txt';file.write_text('test')
            with patch('engine.asyncio.to_thread',side_effect=close_during_open), patch('engine.BleakClient',side_effect=RuntimeError('stop before any real connection')) as client:
                await self.engine.send(ID,[str(file)])
        client.assert_called_once_with(DEVICE,timeout=15)
        self.assertIsNone(self.engine.session)
        self.assertEqual(self.engine.devices,{})

    async def test_scan_failure_clears_before_backoff_and_ignores_late_callbacks(self):
        engine=self.engine
        class Scanner:
            def __init__(self,**options): self.callback=options['detection_callback']
            async def __aenter__(self):
                self.callback(DEVICE,advertisement());return self
            async def __aexit__(self,*args): self.callback(DEVICE,advertisement())
        calls=0
        async def sleep(_):
            nonlocal calls
            calls+=1
            if calls==1:raise RuntimeError('scanner interrupted')
            self.assertEqual(engine.peers,{})
            self.assertEqual(engine.devices,{})
            raise asyncio.CancelledError()
        with patch('engine.BleakScanner',Scanner),patch('engine.asyncio.sleep',side_effect=sleep):
            with self.assertRaises(asyncio.CancelledError):await engine.scanning()
        self.assertIsNone(engine.scanner)

    async def test_scanner_start_failure_does_not_keep_old_results(self):
        scanner=AsyncMock();scanner.__aenter__.side_effect=RuntimeError('unavailable')
        async def sleep(_):
            self.assertEqual(self.engine.peers,{})
            raise asyncio.CancelledError()
        with patch('engine.BleakScanner',return_value=scanner),patch('engine.asyncio.sleep',side_effect=sleep):
            with self.assertRaises(asyncio.CancelledError):await self.engine.scanning()

if __name__=='__main__':unittest.main()
