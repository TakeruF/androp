# SPDX-License-Identifier: GPL-3.0-only
import asyncio
import ipaddress
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import engine
from honor_contact import classify_opening
from honor_ble import Frame, encode_field
from test_honor_native import query
from vivo_discovery import SuiteIdentity, encode_pc_response
from test_vivo_connbase import fixture, SUITE, PC, PHONE
from network_routes import LANAddress
from wire_trace import describe

LINK = LANAddress('en0','192.168.4.2',ipaddress.ip_network('192.168.4.0/24'))
IP = '192.168.4.5'


class LabTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.events = []
        self.enterContext(patch.object(engine,'emit',lambda name,**fields:self.events.append((name,fields))))
        self.app = engine.Engine()
        self.lab = self.app.lab
        self.app.trace.start('test',True,True)
        self.enterContext(patch.object(self.lab,'run',new=AsyncMock()))
        self.addCleanup(self.lab.stop)

    async def start(self,mode):
        await self.app.command(dict(command='lab',session='test',mode=mode))

    async def test_opt_in_required(self):
        self.app.trace.start('test',True)
        await self.start('honor_rx')
        self.assertIsNone(self.lab.mode)
        self.app.trace.start('test',True,True)
        self.app.trusted_only=True
        await self.start('honor_rx')
        self.assertIsNone(self.lab.mode)
        self.app.trusted_only=False
        await self.start('honor_rx')
        self.assertEqual(self.lab.mode, 'honor_rx')
        await self.app.command(dict(command='ble_trace'))
        self.assertIsNone(self.lab.mode)

    async def test_vivo_only_uses_normal_picker(self):
        for mode in ('vivo_rx', 'vivo_tx'):
            await self.start(mode)
            self.assertIsNone(self.lab.mode)
        await self.app.command(dict(command='configure', destination='/tmp', trusted_only=False))
        self.assertTrue(self.app.vivo.enabled)
        await self.app.command(dict(command='scan',value=True))
        self.assertFalse(self.app.vivo.enabled)
        self.assertTrue(self.app.vivo._epoch)
        await self.app.command(dict(command='observer_sleep',value=True))
        self.assertIsNone(self.app.vivo._epoch)
        await self.app.command(dict(command='observer_sleep',value=False))
        self.assertTrue(self.app.vivo._epoch)
        await self.app.command(dict(command='scan',value=False))
        self.assertTrue(self.app.vivo.enabled)
        await self.app.command(dict(command='configure', destination='/tmp',trusted_only=True))
        self.assertFalse(self.app.vivo.enabled)
        self.assertIsNone(self.app.vivo._epoch)

    async def test_honor_user_selection_and_first_contact_only(self):
        await self.start('honor_rx')
        sock=Mock()
        sock.sendto.side_effect=lambda packet,origin:len(packet)
        contact=self.lab.honor
        contact.responder.observe(query(token=b'abcd', flags=bytes(1)),(IP,5700),LINK,[LINK],sock)
        sock.sendto.assert_not_called()
        rows=[fields['candidates'] for name,fields in self.events if fields.get('candidates')]
        self.assertTrue(rows,self.events)
        frame=Frame(0,encode_field(1,b'\x04')+encode_field(3,b'020000000042')+encode_field(5,b'\x02')).encode()
        code=classify_opening(frame)
        self.assertEqual(code,'hello')
        with patch('honor_native.interfaces',return_value=[LINK]), patch('honor_native.wifi_channel',return_value=None), patch('honor_contact._listen'), patch.object(contact,'_observe',return_value=code):
            await self.app.command(dict(command='lab',mode='honor_rx',session='test',id=rows[-1][0]['id'],confirmed=True))
        sock.sendto.assert_called_once()
        self.assertTrue(any(fields.get('code')=='hello' for _,fields in self.events))
        self.assertFalse(self.app.session or self.app.outgoing)

    def test_control_values_and_secrets(self):
        for protocol,packet in [
            ('UDP2200',encode_pc_response(dict(deviceName='Phone',account='secret',openId='secret'))),
            ('TCP10191',fixture(type=2,deviceName='Phone',extra_info='{"port":8080,"token":"secret"}')),
            ('WSS','action:1:sendRequest?{"file":[{"name":"Phone","password":"secret"}],"key":"secret"}'),
            ('GATT',b'{"deviceName":"Phone","psk":"secret","key":"secret"}')]:
            record=describe(packet,protocol)
            self.assertNotIn('secret',json.dumps(record))
            self.assertIn('Phone',json.dumps(record))
            if protocol=='TCP10191':
                self.assertEqual(record['unexpected'],['type'])
        self.assertNotIn('secret',str(describe(b'{"key":"secret"', 'GATT')))
