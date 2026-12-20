# SPDX-License-Identifier: GPL-3.0-only
import asyncio
import hashlib
import io
import ipaddress
import re
import ssl
import sys
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch, AsyncMock
from aiohttp import ClientSession, Fingerprint
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'Sources'))
from engine import Engine, wire, parse_wire
from network_routes import LANAddress
from transfer_trial import RoundTrip, NAME, DIGEST, DATA, fixture_zip, validate_return, TransferTrial

LOOP = LANAddress('lo0','127.0.0.1',ipaddress.IPv4Network('127.0.0.0/8'))


class TrialTests(unittest.IsolatedAsyncioTestCase):
    async def test_samples_are_allowlisted_and_use_discovered_brand(self):
        seen = []
        class Probe:
            async def scan(self):
                return [{'id': 'chosen', 'name': 'Sample', 'brand': 'vivo'}]
            async def check(self, choice, stage, send):
                seen.append(choice)
                await send('device')
                stage('union_lan_complete')
            def clear(self):
                pass
        trial=TransferTrial(Engine(),lambda *a, **kw: None)
        trial.native_send=AsyncMock()
        with patch('union_probe.UnionProbe',Probe):
            for sample in ('/private/secret.pdf', ['photo'], '', None, 'mixed'):
                session={'session':'c'*32}
                trial.command(dict(session,action='scan'))
                await asyncio.sleep(0)
                trial.command(dict(session,action='select',id='chosen',send=True,sample=sample,
                                   brand='HONOR',path='ignored',mimeType='invalid'))
                await asyncio.wait_for(trial.job,1)
        self.assertEqual(seen,['chosen'])
        trial.native_send.assert_awaited_once_with('device',sample='mixed',brand='vivo')

    async def test_local_protocol(self):
        for outcome in ('success','decline','bad_zip','premature','bad_task','cancel'):
            with self.subTest(outcome=outcome):
                await self.exercise(outcome)

    async def exercise(self, outcome):
        ready=asyncio.get_running_loop().create_future()
        stages=[]
        async def decide(code, **values):
            stages.append(code)
            if code=='trial_compare':self.assertEqual(values,{'check':'012345'})
            return outcome!='decline' or code!='trial_return_offer'
        def stage(code, **values):
            stages.append(code)
            if code=='trial_listening':ready.set_result(values)
        trial=RoundTrip(stage,decide)
        server=asyncio.create_task(trial.run(LOOP))
        try:
            done,_=await asyncio.wait([ready,server],timeout=4,return_when=asyncio.FIRST_COMPLETED)
            if server in done:self.fail(server.result())
            url='https://'+ready.result()['endpoint']
            context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.check_hostname=False;context.verify_mode=ssl.CERT_NONE
            async with ClientSession() as client:
                async with client.ws_connect(url+'/websocket',ssl=context) as ws:
                    cert=ws._response.connection.transport.get_extra_info('ssl_object').getpeercert(binary_form=True)
                    pin=hashlib.sha256(cert).digest()
                    self.assertEqual(ready.result()['pin'], f"{int.from_bytes(pin[:5],'big')%10**12:012d}")
                    async def download(task):
                        async with client.get(url+'/download',params={'taskId':task},ssl=Fingerprint(pin)) as r:
                            return r.status,await r.read()
                    self.assertEqual((await download(''))[0],403)
                    if outcome=='cancel':
                        server.cancel()
                        with self.assertRaises(asyncio.CancelledError):await server
                        self.assertTrue(trial.channel.done())
                        return
                    await ws.send_str(wire('action',0,'pair',{'check':'012345'}))
                    self.assertEqual(parse_wire(await ws.receive_str())[3],{'accepted':True})
                    self.assertEqual(parse_wire(await ws.receive_str())[:3],('action',0,'versionNegotiation'))
                    await ws.send_str(wire('ack',0,'versionNegotiation',{'version':1}))
                    meta=parse_wire(await ws.receive_str())[3]
                    self.assertEqual(meta['fileName'],NAME)
                    task=meta['taskId']
                    self.assertEqual((await download('wrong'))[0],403)
                    if outcome!='premature':
                        status,raw=await download(task)
                        self.assertEqual(status,200)
                        self.assertEqual(zipfile.ZipFile(io.BytesIO(raw)).read(NAME),DATA)
                        self.assertEqual((await download(task))[0],403)
                    await ws.send_str(wire('action',2,'status',{'taskId':task,'type':1}))
                    if outcome=='premature':
                        self.assertEqual(await server,'trial_invalid')
                        return
                    await ws.receive_str()
                    await ws.send_str(wire('action',0,'versionNegotiation',{'versions':[1]}))
                    await ws.receive_str()
                    offer={'id':'a'*24,'fileCount':1,'file':[{'name':NAME,'size':13}],'totalSize':13}
                    if outcome=='bad_task':offer['file'][0]['name']='other.txt'
                    await ws.send_str(wire('action',1,'sendRequest',offer))
                    if outcome=='bad_task':
                        self.assertEqual(await server,'trial_invalid')
                        self.assertNotIn('trial_return_offer',stages)
                        return
                    if outcome!='decline':
                        self.assertEqual(parse_wire(await ws.receive_str())[:3],('ack',1,'sendRequest'))
                        await ws.send_bytes(b'invalid' if outcome=='bad_zip' else fixture_zip())
                    result=parse_wire(await ws.receive_str())
                    self.assertEqual(result[:3],('action',2,'status'))
                    expected={'success':('1','trial_verified'),'bad_zip':('2','trial_mismatch'),
                              'decline':('3','trial_mac_declined')}[outcome]
                    self.assertEqual(result[3],{'taskId':'a'*24,'type':expected[0]})
                    if outcome=='success':await ws.send_str(wire('ack',2,'status'))
            self.assertEqual(await server,expected[1])
        finally:
            server.cancel()
            await asyncio.gather(server,return_exceptions=True)

    async def test_same_length_wrong_contents(self):
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w') as z:z.writestr(NAME,b'X'*13)
        with self.assertRaises(ValueError):await validate_return(buf.getvalue())

    async def test_trial_ipc(self):
        events=[]
        engine=Engine()
        def emit(event, **kw):events.append((event,kw))
        class Radio:
            async def scan(self):
                return [{'id':'opaque','name':'Test name','brand':'HONOR'}]
            def clear(self):self.cleared=True
            async def check(self, selected, stage, attempt):
                if selected=='opaque' and attempt is None:
                    stage('union_connecting')
                    stage('union_ready')

        with patch('engine.emit',side_effect=emit),patch('union_probe.UnionProbe',Radio):
            command={'command':'trial','session':'d'*32,'action':'scan'}
            await engine.command(command)
            await asyncio.sleep(0)
            probe=engine.trial.probe
            await engine.command({**command,'action':'select','session':'e'*32,'id':'opaque','send':True})
            self.assertFalse(engine.trial.choice.done())
            await engine.command({**command,'action':'select','id':'opaque','send':False})
            await asyncio.wait_for(engine.trial.job,1)
            self.assertTrue(probe.cleared)
            self.assertEqual(events[-1][1]['code'],'union_ready')
            self.assertTrue(events[-1][1]['finished'])
            self.assertFalse(engine.peers or engine.devices or engine.outgoing)
            self.assertNotIn('Test name',str([v for event,v in events if event=='diagnostic']))

    async def test_no_reusable_approval(self):
        events=[]
        t=TransferTrial(Engine(),lambda event,**kw:events.append(kw))
        t.session='a'*32
        task=asyncio.create_task(t.decision('trial_compare',check='012345'))
        await asyncio.sleep(0)
        cmd={'session':t.session,'action':'decision','accept':True,'prompt':events[-1]['prompt']}
        t.command({**cmd,'session':'b'*32})
        t.command({**cmd,'accept':'yes'})
        self.assertFalse(t.pending[1].done())
        t.command(cmd)
        self.assertTrue(await task)
        task=asyncio.create_task(t.decision('trial_return_offer'))
        await asyncio.sleep(0)
        t.command(cmd)
        self.assertFalse(t.pending[1].done())
        t.command({**cmd,'prompt':events[-1]['prompt'],'accept':False})
        self.assertFalse(await task)

    def test_apple_host_has_no_missing_trial_codes(self):
        root=Path(__file__).resolve().parents[1]/'Sources'
        fixed=set(re.findall('"((?:trial|union)_[a-z_]+)"',(root/'Diagnostics.swift').read_text()))
        # Session data is private to the engine, never a Swift status code.
        private={'trial_progress','trial_offer_fields','trial_thumbnail','trial_thumbnail_type'}
        # The keyless Direct classification ends at read_9954 / direct_only.
        # It must never become a selectable trial status or a ready receiver.
        private.add('union_legacy')
        self.assertTrue(fixed.isdisjoint(private))
        for source in ('transfer_trial.py','union_probe.py'):
            codes=set(re.findall("'((?:trial|union)_[a-z_]+)'",(root/source).read_text()))
            self.assertFalse(codes-fixed-private-{'union_lan_'})
        # Include progress events constructed from stage names by native_send.
        stages=re.findall(r"""\['trial_progress'\]\('([a-z_]+)'\)""",(root/'engine.py').read_text())
        self.assertIn('thumbnail',stages)
        self.assertFalse({'union_lan_'+stage for stage in stages}-fixed)
