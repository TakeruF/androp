# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors
"""Exercise the sender against a real TLS client and a deterministic BLE peer."""
import asyncio,io,json,os,ssl,sys,tempfile,time,unittest,zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'Sources'))
from aiohttp import ClientSession,ClientTimeout
from engine import Engine,Keys,wire,parse_wire,bu,stream_archive,peer_platform_hint
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts/research/virtual-union'))
from selection import choose_sample

class SendIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def transfer(self,ack_first=False,reject=False,wrong_peer=False,multiple=False,declined=False,fixtures=None,expected_mime='file/*',binary_control=False,preserve_originals=False,
                       download_headers=None,profile=None,trial=False,offer_status=None,idle_phase=None,
                       read_body=None,deadline=5,sample='text',trial_brand=None,wire_mime=None,preview=False,
                       receipt_hook=None,expected_issue=None,from_scan=False,check_headers=False,
                       bad_request=False,version_reply=None):
        steps=[];control_frames=[]
        jobs=[];downloads=[];events=[];keys=Keys();callback=None;attempts=[];offers=[];content_types=[];initial_offers=[]
        if fixtures is None:fixtures=[('日本語.txt',b'fixture'),('empty.bin',b'')]
        async def peer(host,port):
            context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT);context.check_hostname=False;context.verify_mode=ssl.CERT_NONE
            confirmed='192.168.99.2' if wrong_peer else '127.0.0.1'
            def ack():callback(None,json.dumps({'wlan':'wlan','wlan_accept':True,'ip':keys.encrypt(confirmed)}).encode())
            async with ClientSession(timeout=ClientTimeout(total=deadline)) as client:
                if ack_first:ack();await asyncio.sleep(.02)
                async with client.ws_connect(f'https://{host}:{port}/websocket',ssl=context) as ws:
                    async def control(value):
                        if binary_control:await ws.send_bytes(value.encode('utf-8'))
                        else:await ws.send_str(value)
                    if not ack_first:ack()
                    async for m in ws:
                        if m.type.name!='TEXT':continue
                        kind,index,name,p=parse_wire(m.data)
                        control_frames.append((index,name))
                        if name in ('wlanBandwidth','versionNegotiation'):
                            response={'version':1} if trial else {}
                            if name=='versionNegotiation' and version_reply is not None:response=version_reply
                            await control(wire('ack',index,name,response))
                        elif name=='sendRequest':
                            offers.append(p)
                            if bad_request:
                                for _ in range(3):
                                    await control(wire('action',55,'private-first-name',{'wifi':'private-network'}))
                                    self.assertEqual(parse_wire(await ws.receive_str(timeout=1))[:3],('ack',55,'private-first-name'))
                                    fake={'User-Agent':'Dalvik/2.1.0 (Linux; U; Android 19; V2219 Build/private-build)'}
                                    async with client.get(f'https://{host}:{port}/download?taskId=private-id',ssl=context,headers=fake) as response:
                                        self.assertEqual(response.status,403)
                                async with client.get(f'https://{host}:{port}/private-route',ssl=context) as response:
                                    self.assertEqual(response.status,404)
                            if trial_brand:
                                origin=f'https://{host}:{port}'
                                endpoint=origin+'/thumbnail'
                                if preview:
                                    from photo_preview import jpeg_size,png_size
                                    from peer_metadata import XIAOMI_BRANDS
                                    png=trial_brand in XIAOMI_BRANDS
                                    self.assertEqual(p['thumbnail'],'/thumbnail?taskId='+p['id'])
                                    for params in ({}, {'taskId':'unknown'}, [('taskId',p['id'])]*2):
                                        async with client.get(endpoint,params=params,ssl=context) as response:
                                            self.assertEqual(response.status,403)
                                    async with client.get(origin+p['thumbnail'],ssl=context) as response:
                                        self.assertEqual(response.status,200)
                                        self.assertEqual(response.content_type,'image/png' if png else 'image/jpeg')
                                        self.assertEqual(response.headers['Cache-Control'],'no-store')
                                        self.assertEqual((png_size if png else jpeg_size)(await response.read()),
                                                         (p['thumbnail_width'],p['thumbnail_height']))
                                else:
                                    self.assertNotIn('thumbnail',p)
                                    async with client.get(endpoint,params={'taskId':p['id']},ssl=context) as response:
                                        self.assertEqual(response.status,404)
                            if idle_phase=='connecting':
                                await ws.receive()
                                return
                            if offer_status is not None:
                                await control(wire('action',10,'status',{'taskId':p['id'],'type':offer_status}))
                                continue
                            async def receipt(value,task=None,index=10):
                                payload={'taskId':p['id'] if task is None else task,'type':value}
                                await control(wire('action',index,'status',payload))
                                # Wait for the control ACK before allowing the download to
                                # advance. A frame sent early must be processed early too.
                                reply=parse_wire(await ws.receive_str(timeout=1))
                                self.assertEqual(reply[:3],('ack',index,'status'))
                            if check_headers:
                                async with client.head(f'https://{host}:{port}/download',
                                                       params={'taskId':p['id']},ssl=context) as headers:
                                    self.assertEqual(headers.status,405 if trial else 200)
                                    if not trial:self.assertGreater(headers.content_length,0)
                                    self.assertEqual(await headers.read(),b'')
                                self.assertFalse(any(e.get('state') in ('transferring','confirming') for e in events))
                            if receipt_hook:await receipt_hook('before',receipt)
                            async with client.get(f'https://{host}:{port}/download',params={'taskId':p['id']},headers=download_headers,ssl=context) as response:
                                content_types.append(response.headers['Content-Type'])
                                if receipt_hook:await receipt_hook('during',receipt)
                                downloads.append(await (read_body(response) if read_body else response.read()))
                            if preview:
                                async with client.get(origin+p['thumbnail'],ssl=context) as response:
                                    self.assertEqual(response.status,403)
                            if receipt_hook:
                                await receipt_hook('after',receipt)
                                break
                            if idle_phase=='confirming':
                                await ws.receive()
                                return
                            await control(wire('action',10,'status',{'taskId':p['id'],'type':1}));break
        chars={key:SimpleNamespace(uuid=bu(key),properties=[prop]) for key,prop in
               [('9896','write'),('9897','read'),('9898','notify')]}
        def check_char(actual,short):
            if profile or trial:self.assertIs(actual,chars[short])
        connected=[]
        class BLE:
            services=[SimpleNamespace(uuid=bu('9999'),characteristics=list(chars.values()))]
            is_connected=False
            def __init__(self,device,*a,**k):connected.append(device)
            async def connect(self):self.is_connected=True
            async def disconnect(self):self.is_connected=False
            async def read_gatt_char(self,u):check_char(u,"9897");return json.dumps({'state':0,'key':keys.public}).encode()
            async def start_notify(self,u,cb):
                nonlocal callback;check_char(u,"9898");callback=cb
            async def write_gatt_char(self,u,data,**kw):
                if data==b'cancel':return
                check_char(u,"9896")
                p=json.loads(data)
                if 'key' in p:
                    keys.derive(p['key'])
                    initial_offers.append({'type':keys.decrypt(p['type']),'number':keys.decrypt(p['number'])})
                    if declined:
                        callback(None,b'3');return
                    callback(None,json.dumps({'wlan':'wlan','ip':keys.encrypt('192.168.49.1')}).encode())
                else:
                    host=keys.decrypt(p['ip']);port=int(keys.decrypt(p['port']));attempts.append(host)
                    if reject or (multiple and len(attempts)==1):callback(None,json.dumps({'wlan':'wlan','wlan_accept':False}).encode())
                    else:jobs.append(asyncio.create_task(peer(host,port)))
        with tempfile.TemporaryDirectory() as folder:
            paths=[]
            for name,data in fixtures:
                path=Path(folder)/name;path.write_bytes(data);paths.append(str(path))
            engine=Engine();engine.discovering=True;engine.devices['peer']=SimpleNamespace(address='00000000-0000-0000-0000-000000000001');engine.peers['peer']={'name':'Fixture','last':time.monotonic()}
            addresses=['127.0.0.1','127.0.0.1'] if multiple else ['127.0.0.1']
            try:
                with patch('engine.BleakClient',BLE),patch('engine.lan_addresses',return_value=addresses),patch('engine.private_ipv4',side_effect=lambda x:x=='127.0.0.1' or x=='192.168.99.2'),patch('engine.emit',side_effect=lambda event,**kw:events.append({'event':event,**kw})):
                    selected='peer'
                    if profile:
                        dev=engine.devices['peer']
                        engine.clear_peers()
                        short,identity,brand=profile
                        engine.discovered(dev,SimpleNamespace(service_uuids=[bu(short)],
                            service_data={bu(short):identity,bu('3334'):b'Fixture'}))
                        selected,=engine.devices
                        self.assertEqual(engine.peers[selected]['brand'],brand)
                    if trial:
                        from transfer_trial import TransferTrial
                        engine.discovering=False
                        if from_scan:
                            chosen=engine.devices['peer']
                            engine.clear_peers()
                            steps.extend(await choose_sample(engine,chosen,trial_brand,sample,BLE.services))
                            self.assertEqual(connected,[chosen])
                            self.assertFalse(engine.devices or engine.peers)
                            self.assertIn('union_lan_offered',steps)
                            self.assertIn('union_lan_confirming',steps)
                        else:
                            session=TransferTrial(engine,lambda event,**kw:steps.append(kw.get('code')) if event=='trial' else None)
                            await asyncio.wait_for(session.native_send(engine.devices['peer'],sample=sample,brand=trial_brand),8)
                        self.assertFalse(engine.outgoing)
                        self.assertFalse(any(e['event']=='transfer' for e in events))
                    else:await asyncio.wait_for(engine.send(selected,paths,preserve_originals=preserve_originals),deadline)
                terminals=[e for e in events if e.get('state') in ['complete','failed','declined']]
                if profile:
                    self.assertEqual(terminals[-1]['device_brand'],brand)
                    self.assertEqual(terminals[-1]['device_kind'],'phone')
                    self.assertTrue(any(e.get('detail')=='oshare_gatt_ready' for e in events))
                if receipt_hook or from_scan:
                    self.assertEqual(len(jobs),1)
                    await asyncio.wait_for(jobs[0],2)
                    ignored=[e for e in events if e.get('detail','').startswith('send_status_')]
                    self.assertEqual([e['detail'] for e in ignored],[expected_issue] if expected_issue else [])
                    for event in ignored:
                        self.assertEqual(set(event),{'event','detail','transfer_id','phase'})
                if trial:
                    terminals=[{'state':code.removeprefix('union_lan_')} for code in steps if code in ('union_lan_complete','union_lan_declined','union_lan_failed')]
                    if downloads:
                        self.assertEqual(control_frames[:2],[(0,'versionNegotiation'),(1,'sendRequest')])
                        self.assertEqual(offers[0]['taskId'],offers[0]['id'])
                if idle_phase is not None:
                    self.assertEqual(len(offers),1)
                    self.assertEqual(len(downloads),int(idle_phase=='confirming'))
                    self.assertEqual([row['state'] for row in terminals],['failed'])
                    self.assertEqual([e['phase'] for e in events if e.get('detail')=='send_idle_timeout'],[idle_phase])
                    timeout,=[e for e in events if e.get('lan_outcome')=='timeout']
                    self.assertEqual(timeout['lan_step'],'receipt' if idle_phase=='confirming' else 'http_download')
                    self.assertEqual(timeout.get('progress_pct'),{'connecting':None,'transferring':0,'confirming':100}[idle_phase])
                    self.assertGreater(timeout['idle_ms'],0)
                    if trial:self.assertEqual(steps[-1],'union_lan_failed')
                    else:self.assertEqual([e['state'] for e in events if e.get('event')=='transfer'][-1],'failed')
                    self.assertFalse(engine.outgoing)
                elif version_reply is not None and trial:
                    self.assertEqual([row['state'] for row in terminals],['failed'])
                    self.assertFalse(offers or downloads)
                elif offer_status is not None:
                    self.assertEqual(len(offers),1)
                    self.assertEqual([row['state'] for row in terminals],['declined' if offer_status==3 else 'failed'])
                    self.assertFalse(downloads)
                else:
                    self.assertEqual(terminals[-1]['state'],'declined' if declined else 'failed' if reject or wrong_peer else 'complete')
                    self.assertEqual(len(downloads),0 if declined or reject or wrong_peer else 1)
                if declined:
                    self.assertEqual(len(terminals),1)
                    self.assertEqual(attempts,[])
                self.assertIsNone(engine.session)
                self.assertEqual(initial_offers,[{'type':expected_mime,'number':str(len(fixtures))}])
                if downloads:
                    self.assertEqual(offers[0]['mimeType'],wire_mime or expected_mime)
                    if trial_brand:
                        self.assertEqual('union_lan_thumbnail' in steps,preview)
                        self.assertNotIn('fileUrl',offers[0])
                        if trial_brand in ('vivo','iQOO','JOVI','HONOR'):
                            from file_types import file_mime_type
                            self.assertEqual(offers[0]['file'], [
                                {'name':name,'mimeType':file_mime_type(name),'size':len(data)}
                                for name,data in fixtures])
                        else:
                            self.assertNotIn('file',offers[0])
                    self.assertEqual(offers[0]['fileName'],fixtures[0][0])
                    self.assertEqual(offers[0]['fileCount'],len(fixtures))
                    self.assertEqual(offers[0]['totalSize'],sum(len(data) for _,data in fixtures))
                    self.assertEqual(content_types,['application/zip'])
                    with zipfile.ZipFile(io.BytesIO(downloads[0])) as z:
                        self.assertEqual(z.namelist(),[name for name,_ in fixtures])
                        for name,data in fixtures:self.assertEqual(z.read(name),data)
                if multiple:self.assertEqual(len(attempts),2)
                return events
            finally:
                for job in jobs:job.cancel()
                await asyncio.gather(*jobs,return_exceptions=True)

    async def test_slow_progress_can_exceed_the_idle_window(self):
        async def slow(response,archive,progress):
            class SlowWriter:
                async def write(self,data):
                    await asyncio.sleep(.08)
                    await response.write(data)
                async def write_eof(self):
                    await response.write_eof()
            return await stream_archive(SlowWriter(),archive,progress)
        with patch('engine.SEND_IDLE_TIMEOUT',.35),patch('engine.stream_archive',slow):
            await self.transfer(fixtures=[('test.apk',b'x'*(512*1024))],
                                expected_mime='application/vnd.android.package-archive')

    async def test_trace_distinguishes_route_retry_peer_mismatch_and_control_receipt(self):
        events=await self.transfer(multiple=True,ack_first=True)
        rows=[e for e in events if e.get('detail')=='lan_trace']
        self.assertEqual(len({e['transfer_id'] for e in rows}),1)
        self.assertEqual([e['attempt'] for e in rows if e['lan_step']=='listener'],[1,2])
        self.assertEqual([e['attempt'] for e in rows if e['lan_outcome']=='declined'],[1])
        self.assertEqual([e['attempt'] for e in rows if e['lan_step']=='receipt' and e['lan_outcome']=='ok'],[2])
        errors=await self.transfer(wrong_peer=True)
        self.assertTrue(any(e.get('lan_step')=='websocket' and e.get('lan_outcome')=='peer_mismatch' for e in errors))
        self.assertFalse(any(e.get('lan_step')=='http_download' for e in errors))

    async def test_trace_limits_repeated_bad_requests_and_excludes_private_input(self):
        from transfer_trial import NAME,DATA
        for trial in (False,True):
            with self.subTest(trial=trial):
                events=await self.transfer(trial=trial,fixtures=[(NAME,DATA)],expected_mime='text/plain',
                                           bad_request=True,check_headers=True)
                rows=[e for e in events if e.get('event')=='diagnostic']
                self.assertNotIn('private-',str(rows))
                self.assertNotIn('127.0.0.1',str(rows))
                self.assertNotIn(NAME,str(rows))
                self.assertFalse(any(e.get('detail')=='peer_platform' for e in rows))
                self.assertEqual(sum(e.get('protocol_action')=='other' for e in rows),1)
                self.assertEqual([e['http_status'] for e in rows if e.get('lan_outcome')=='task_mismatch'],[403])
                self.assertIn(404,[e.get('http_status') for e in rows if e.get('lan_step')=='control'])
                self.assertIn(405 if trial else 200,[e.get('http_status') for e in rows
                              if e.get('lan_step')=='http_download' and e['lan_outcome'] in ('unsupported','headers_only')])
                self.assertTrue(any(e.get('lan_step')=='receipt' and e.get('lan_outcome')=='ok' for e in rows))

    def test_platform_hint_accepts_only_a_single_whole_dalvik_header(self):
        example='Dalvik/2.1.0 (Linux; U; Android 17; PLG110 Build/TP1A.240101.123)'
        for code in ('PLG110','PD2224','V2219','I2501i','REDMI K90','Redmi K90'):
            self.assertEqual(peer_platform_hint([example.replace('PLG110',code)]),{'android_major':17,'peer_model':code})
        for name in ('Private Name','PLG110-extra','PLG110-123','plg110','REDMI K90 Pro'):
            self.assertEqual(peer_platform_hint([example.replace('PLG110',name)]),{'android_major':17})
        for raw in ('8','8.1.0','12.0','20'):
            self.assertEqual(peer_platform_hint([example.replace('17;',raw+';')])['android_major'],int(raw.split('.')[0]))
        for raw in ('7','21','07','00017','17a','17.0.1.2','Android 17','１７','17; Android 19'):
            self.assertIsNone(peer_platform_hint([example.replace('17;',raw+';')]))
        for agents in ([],[None],[''],[example,example],['okhttp/4.12'],['prefix '+example],[example+' suffix'],
                       [example+', '+example],[example+'\n'],[example.replace('PLG110','a'*200)],
                       [example.replace('PLG110','PLG110; fake')],[example.replace('PLG110','Android 12')]):
            self.assertIsNone(peer_platform_hint(agents))

    async def test_platform_hint_is_sanitized_and_bound_to_authorized_download(self):
        from transfer_trial import NAME,DATA
        for trial in (False,True):
            with self.subTest(trial=trial):
                header={'User-Agent':'Dalvik/2.1.0 (Linux; U; Android 17; REDMI K90 Build/private-token)'}
                events=await self.transfer(trial=trial,fixtures=[(NAME,DATA)],expected_mime='text/plain',
                                           bad_request=True,check_headers=True,download_headers=header)
                rows=[e for e in events if e.get('event')=='diagnostic']
                self.assertNotIn('private-',str(rows))
                self.assertNotIn('Dalvik',str(rows))
                row,=[e for e in rows if e.get('detail')=='peer_platform']
                local=next(e['transfer_id'] for e in rows if e.get('lan_step')=='http_download')
                self.assertEqual(row,{'event':'diagnostic','detail':'peer_platform','transfer_id':local,
                                      'android_major':17,'peer_model':'REDMI K90'})

    async def test_trial_trace_explains_bad_version_without_exporting_reply(self):
        from transfer_trial import NAME,DATA
        for payload,result in (({},'missing'),({'version':True},'wrong_type'),({'version':9},'unsupported')):
            with self.subTest(result=result):
                events=await self.transfer(trial=True,fixtures=[(NAME,DATA)],expected_mime='text/plain',
                                           version_reply={**payload,'info':'private-reply'})
                self.assertEqual([e['lan_outcome'] for e in events if e.get('lan_step')=='version'],[result])
                self.assertNotIn('private-reply',str(events))

    async def test_multilingual_and_folder_zip(self):
        from scripts.research.batch_fixture import batch
        await self.transfer(fixtures=batch())

    async def test_stalled_writer_does_not_renew_on_duplicate_progress(self):
        cancelled=asyncio.Event()
        async def stall(response,archive,progress):
            try:
                while True:
                    progress(0,archive.stat().st_size)
                    await asyncio.sleep(.04)
            finally:
                cancelled.set()
        with patch('engine.SEND_IDLE_TIMEOUT',.35),patch('engine.stream_archive',stall):
            await self.transfer(idle_phase='transferring')
        self.assertTrue(cancelled.is_set())

    async def test_no_download_and_no_final_receipt_time_out_separately(self):
        for phase in ('connecting','confirming'):
            with self.subTest(phase=phase),patch('engine.SEND_IDLE_TIMEOUT',.35):
                await self.transfer(idle_phase=phase)

    async def test_only_a_final_integer_receipt_for_this_task_can_finish(self):
        from trial_samples import samples
        for trial in (False,True):
            for mode,issue in (('before','send_status_early'),('during','send_status_early'),
                               ('bool','send_status_invalid_type'),('float','send_status_invalid_type'),
                               ('wrong_task','send_status_wrong_task'),('retry','send_status_early'),
                               ('finishing',None),('drain',None),('head','send_status_early')):
                with self.subTest(trial=trial,mode=mode):
                    release=asyncio.Event()
                    async def controlled_stream(response,archive,progress):
                        if mode=='drain':
                            # Content-Length lets a fast client finish and reply
                            # while the final write still awaits flow control.
                            class PendingWrite:
                                async def write(self,chunk):
                                    await response.write(chunk)
                                    await asyncio.wait_for(release.wait(),1)
                                async def write_eof(self):
                                    await response.write_eof()
                            return await stream_archive(PendingWrite(),archive,progress)
                        if mode=='during':
                            body=archive.read_bytes()
                            await response.write(body[:1])
                            progress(1,len(body))
                            await asyncio.wait_for(release.wait(),1)
                            await response.write(body[1:])
                            progress(len(body),len(body))
                            await response.write_eof()
                            return len(body)
                        size=await stream_archive(response,archive,progress)
                        if mode=='finishing':
                            # The phone already has the complete response but
                            # the Mac's download coroutine has not yet returned.
                            await asyncio.wait_for(release.wait(),1)
                        return size
                    async def receipts(phase,send):
                        if phase=='before' and mode in ('before','retry','head'):
                            await send(1)
                            await send(1,index=11)
                        if phase=='during' and mode=='during':
                            await send(1)
                            release.set()
                        if phase=='after':
                            if mode=='bool':await send(True)
                            if mode=='float':await send(1.0)
                            if mode=='wrong_task':await send(1,task='old-task')
                            if mode in ('retry','finishing','drain'):
                                await send(1,index=12)
                                release.set()
                    with patch('engine.SEND_IDLE_TIMEOUT',.5),patch('engine.stream_archive',controlled_stream):
                        await self.transfer(trial=trial,trial_brand='HONOR' if trial else None,
                                            sample='pdf',fixtures=samples('pdf'),expected_mime='application/pdf',
                                            receipt_hook=receipts,expected_issue=issue,binary_control=trial,
                                            check_headers=mode=='head',
                                            idle_phase=None if mode in ('retry','finishing','drain') else 'confirming')

    async def test_union_lan_probe_can_only_offer_the_fixture(self):
        from transfer_trial import NAME, DATA
        for options in [{},{'declined':True},{'wrong_peer':True},{'reject':True}]:
            with self.subTest(options=options):
                await self.transfer(trial=True,fixtures=[(NAME,DATA)],expected_mime='text/plain',**options)

    async def test_union_lan_decline_after_offer_is_distinct_from_transfer_failure(self):
        from transfer_trial import NAME, DATA
        for status in (2,3):
            with self.subTest(status=status):
                events=await self.transfer(trial=True,fixtures=[(NAME,DATA)],expected_mime='text/plain',offer_status=status)
                self.assertEqual([e['lan_outcome'] for e in events if e.get('lan_step')=='approval'],
                                 ['declined' if status==3 else 'peer_error'])

    async def test_oneplus_and_realme_discovery_through_download(self):
        fixtures = None
        if os.environ.get('ANDROP_OSHARE_100_MIB') == '1':
            fixtures = [('実験.apk', bytes(range(256)) * (100 * 4096)), ('empty.bin', b'')]
        for profile in [('8181',b'112233445566-sr--1-11-9','OnePlus'),
                        ('3333',b'112233445566-r--0-11-17','realme'),
                        ('3333',b'112233445566-r--0-8-17','realme')]:
            with self.subTest(profile=profile):
                await self.transfer(profile=profile,binary_control=True,fixtures=fixtures,deadline=30)
                await self.transfer(profile=profile,declined=True)

    async def test_gatt_ack_before_tls_connection(self):await self.transfer(ack_first=True)
    async def test_tls_connection_before_gatt_ack(self):await self.transfer()
    async def test_peer_address_mismatch_cannot_download(self):await self.transfer(wrong_peer=True)
    async def test_wlan_rejection_does_not_offer_files(self):await self.transfer(reject=True)
    async def test_recipient_decline_is_distinct_from_transfer_failure(self):await self.transfer(declined=True)
    async def test_second_interface_after_explicit_rejection(self):await self.transfer(multiple=True)
    async def test_utf8_binary_control_frames_complete_over_tls(self):await self.transfer(binary_control=True)
    async def test_typed_offers_preserve_zip_transport_and_contents(self):
        for fixtures,mime in [
            ([('書類.PDF',b'%PDF-1.4\nfixture')],'application/pdf'),
            ([('photo.jpg',b'jpeg fixture')],'image/jpeg'),
            ([('a.jpg',b'jpeg fixture'),('b.png',b'png fixture')],'image/*'),
            ([('a.jpg',b'jpeg fixture'),('b.pdf',b'%PDF fixture')],'file/*'),
        ]:
            with self.subTest(mime=mime):
                await self.transfer(fixtures=fixtures,expected_mime=mime)

    async def test_union_only_candidates_stop_before_lan_or_preview(self):
        read=SimpleNamespace(uuid=bu('9954'),properties=['read'])
        write=SimpleNamespace(uuid=bu('9953'),properties=['write'])
        union=SimpleNamespace(uuid=bu('9955'),characteristics=[read,write])
        for brand in ('Xiaomi','vivo','HONOR'):
            with self.subTest(brand=brand),patch('engine.emit'),patch('engine.BleakClient') as lan, \
                 patch('transfer_trial.sample_offer') as preview:
                engine=Engine()
                codes=await choose_sample(engine,SimpleNamespace(address='selected'),brand,
                                                 'photo',[union],status_read=read)
                self.assertEqual(codes[3:],['union_reading','union_ready'])
                self.assertFalse(engine.busy)
                preview.assert_not_called()
                lan.assert_not_called()

    async def test_beta_samples_preserve_ble_and_per_receiver_declarations(self):
        from trial_samples import samples
        from photo_preview import jpeg_thumbnail, png_thumbnail
        from peer_metadata import XIAOMI_BRANDS
        jpg = jpeg_thumbnail(samples('photo')[0][1], max_side=200)
        png = png_thumbnail(samples('photo')[0][1], max_side=200)
        for brand,sample,ble,aggregate,thumbnail in (
            ('vivo','pdf','application/pdf','document/*',False),
            ('vivo','photo','image/jpeg','image/*',True),
            ('iQOO','photo','image/jpeg','image/*',True),
            ('JOVI','mixed','file/*','application/octet-stream',True),
            ('vivo','images','image/*','image/*',True),
            ('vivo','mixed','file/*','application/octet-stream',True),
            ('vivo','pdf_first','file/*','application/octet-stream',False),
            ('HONOR','pdf','application/pdf','application/pdf',False),
            ('HONOR','photo','image/jpeg','image/jpeg',True),
            ('HONOR','images','image/*','image/*',True),
            ('HONOR','mixed','file/*','*',False),
            ('HONOR','pdf_first','file/*','*',False),
            ('Xiaomi','pdf','application/pdf','application/pdf',False),
            ('Xiaomi','photo','image/jpeg','image/jpeg',True),
            ('REDMI','photo','image/jpeg','image/jpeg',True),
            ('POCO','images','image/*','image/jpeg',True),
            ('Xiaomi','images','image/*','image/jpeg',True),
            ('Xiaomi','mixed','file/*','*/*',False),
            ('Xiaomi','pdf_first','file/*','*/*',False),
        ):
            with self.subTest(brand=brand, sample=sample):
                generated = png if brand in XIAOMI_BRANDS else jpg
                events=await self.transfer(trial=True,fixtures=samples(sample),expected_mime=ble,sample=sample,
                                           trial_brand=brand,wire_mime=aggregate,preview=thumbnail and generated is not None,
                                           from_scan=True)
                declarations=[e for e in events if e.get('detail')=='file_declaration']
                self.assertEqual([(e['channel'],e['mime']) for e in declarations],[('bluetooth',ble),('offer',aggregate)])
                expected='image/png' if brand in XIAOMI_BRANDS else 'image/jpeg'
                self.assertEqual(declarations[-1]['preview'], expected if thumbnail and generated is not None else 'none')

    async def test_no_generated_preview_does_not_block_image_trial(self):
        from trial_samples import samples
        with patch('photo_preview.jpeg_thumbnail',return_value=None):
            await self.transfer(trial=True,fixtures=samples('photo'),expected_mime='image/jpeg',
                                sample='photo',trial_brand='vivo',wire_mime='image/*')

    async def test_pdf_type_reaches_approval_even_when_recipient_declines(self):
        await self.transfer(fixtures=[('document.pdf',b'%PDF fixture')],expected_mime='application/pdf',declined=True)

    async def test_original_batch_bypasses_live_photo_conversion_and_preserves_every_byte(self):
        from unittest.mock import AsyncMock
        fixtures=[('photo.heic',b'HEIC original with Exif and GPS'),
                  ('photo.mov',b'paired movie original'),('other.jpg',b'JPEG original metadata')]
        with patch('engine.prepare_send',new=AsyncMock(side_effect=AssertionError('Originals must not be converted'))) as convert:
            await self.transfer(fixtures=fixtures,preserve_originals=True)
            convert.assert_not_awaited()

    async def test_original_mode_reaches_command_and_huawei_dispatch(self):
        from unittest.mock import AsyncMock
        engine=Engine()
        with patch.object(engine,'send',new_callable=AsyncMock) as send:
            await engine.command({'command':'send','peer':'peer','paths':['photo.heic'],'preserve_originals':True})
            send.assert_awaited_once_with('peer',['photo.heic'],None,None,preserve_originals=True)
        with patch.object(engine.huawei,'send',new_callable=AsyncMock) as send:
            await engine.send('huawei:peer',['photo.heic'],preserve_originals=True)
            send.assert_awaited_once_with('huawei:peer',['photo.heic'],None,None,preserve_originals=True)

    async def test_udp_failure_does_not_abort_working_control_channel(self):
        from unittest.mock import AsyncMock
        with patch('engine.retry_local_route',new=AsyncMock(side_effect=OSError('UDP unavailable'))):
            await self.transfer()

    async def test_url_and_text_commands_are_rejected_without_starting_transfer(self):
        from unittest.mock import AsyncMock
        engine=Engine()
        for field in ('link','text'):
            with patch.object(engine,'send',new_callable=AsyncMock) as send, patch('engine.emit') as emit:
                await engine.command({'command':'send','peer':'peer','paths':['fixture.txt'],field:'https://example.invalid/'})
                send.assert_not_awaited()
                self.assertEqual(emit.call_args.args,('error',))
                self.assertNotIn('example.invalid',emit.call_args.kwargs['detail'])
