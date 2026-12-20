# SPDX-License-Identifier: GPL-3.0-only
import json,sys,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'Sources'))
from engine import Engine,bu,receiver_characteristics,LANTrace
from peer_metadata import UNION_UUID,parse_peer_metadata,peer_identifier

def profile(raw=b'112233445566-r--1-11-9',extra=()):
    return Obj(service_uuids=[bu('8181'),*extra],
               service_data={bu('8181'):raw,bu('3334'):b'Fixture'})

class Profiles(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patcher=patch('engine.emit')
        self.events=patcher.start()
        self.addCleanup(patcher.stop)
        self.engine=Engine()
        self.engine.discovering=True

    def test_oneplus_only_complete_receivers(self):
        for raw in [b'000000000000-r--1-11-9',b'112233445566-r--2-11-9',b'112233445566-r--1-8-9',
                    b'112233445566-s--1-11-9',b'112233445566-r--1-11-25',b'112233445566-sr--1-11-17',
                    b'112233445566-r--1-11-9\xff']:
            self.engine.discovered(Obj(address='a'),profile(raw))
        for extra in [UNION_UUID,bu('8182'),bu('6667'),bu('3333')]:
            self.engine.discovered(Obj(address='a'),profile(extra=[extra]))
        self.assertFalse(self.engine.devices)
        for endpoint in ('a','b'):
            self.engine.discovered(Obj(address=endpoint),profile())
        self.assertEqual(len(self.engine.devices),1)
        for endpoint in ('a','b'):
            self.assertEqual(next(iter(self.engine.devices.values())).address,'b')
            self.engine.discovered(Obj(address=endpoint),profile(b'112233445566-s--1-11-9'))
        self.assertFalse(self.engine.devices)

    def test_realme_version_guard(self):
        for raw in ['112233445566-r--0-8-9','112233445566-r--0-8-25','112233445566-s--0-8-17',
                    '112233445566-r--0-12-17','112233445566-r--0-8-145','000000000000-r--0-8-17']:
            self.assertEqual(parse_peer_metadata(raw),{})
            self.assertEqual(peer_identifier(raw,'fallback'),'fallback')
        self.assertEqual(parse_peer_metadata('112233445566-sr--0-8-51'),{'brand':'realme','kind':'tablet'})

    async def test_no_write_before_service_validation_and_valid_status(self):
        self.engine.discovered(Obj(address='test'),profile())
        key,=self.engine.devices
        read,write,notify=[Obj(uuid=bu(k),properties=[v]) for k,v in
                           [('9897','read'),('9896','write'),('9898','notify')]]
        def service(*items):return Obj(uuid=bu('9999'),characteristics=items)
        complete=service(read,write,notify)
        for services in [[complete,complete],[service(read,write),service(notify)],
                         [service(read,write,notify,notify)],[service(read,notify,Obj(uuid=bu('9896'),properties=['write-without-response']))]]:
            trace=LANTrace({'id':'trial','direction':'send'})
            self.assertIsNone(receiver_characteristics(services,trace))
            event=self.events.call_args.kwargs
            self.assertEqual((event['lan_step'],event['lan_outcome']),
                             ('service_9999','ambiguous') if len(services)>1 else
                             ('subscribe_9898','ambiguous') if len(services[0].characteristics)==4 else ('write_9896','unsupported'))
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'file.txt'
            path.write_bytes(b'test')
            for services,status in [([],{}),([complete],{'state':False,'key':'invalid'}),
                                    ([complete],{'state':0,'key':'invalid'}),([complete],{'state':1,'key':'busy'})]:
                client=AsyncMock(services=services,is_connected=True)
                client.read_gatt_char.return_value=json.dumps(status).encode()
                with patch('engine.BleakClient',return_value=client):
                    self.events.reset_mock()
                    await self.engine.send(key,[str(path)],preserve_originals=True)
                rows=[call.kwargs for call in self.events.call_args_list if call.kwargs.get('detail')=='lan_trace']
                self.assertIn('missing' if not services else 'wrong_type' if type(status['state']) is bool else
                              'busy' if status['state'] else 'bad_key',[row['lan_outcome'] for row in rows])
                client.write_gatt_char.assert_not_awaited()
                client.start_notify.assert_not_awaited()
                client.disconnect.assert_awaited_once()
                if not services:client.read_gatt_char.assert_not_awaited()
