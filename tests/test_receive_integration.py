# SPDX-License-Identifier: GPL-3.0-only
# Copyright (c) 2026 anDrop contributors
"""Actual TLS/WebSocket/HTTP transfers; only the BLE transport is substituted."""
import errno
import base64,asyncio,contextlib,datetime,hashlib,io,json,plistlib,socket,ssl,sys,tempfile,unittest,uuid,zipfile
from pathlib import Path
from unittest.mock import AsyncMock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'Sources'))
from aiohttp import web,ClientSession,ClientConnectorError
from cryptography import x509
from cryptography.x509.oid import NameOID
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import ec
from engine import Engine,wire,parse_wire,sender_identifier,Keys

class ReceiveIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def transfer(self,*,trusted=False,sender='test-sender-unique-device',allowed=True,decision=True,revoked=False,disabled=False,files=None,malformed_count=False,udp_probes=True,cancel_midstream=False,replace_route=False,udp_conflict=False,auto_accept=False,binary_control=False,unknown_connect_failure=False,delayed_close=False,incremental=False,udp_packets=None,udp_packet_size=4096,early_version=False,bandwidth_index=None,handshake_deadline=None,preview=None,honor=None,oppo=False,same_port=False):
        files=files or {'日本語.txt':b'synthetic file\n','empty.bin':b''}
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);destination=root/'received';destination.mkdir()
            key=ec.generate_private_key(ec.SECP256R1());subject=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'anDrop test')]);now=datetime.datetime.now(datetime.timezone.utc)
            cert=x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key()).serial_number(x509.random_serial_number()).not_valid_before(now-datetime.timedelta(minutes=1)).not_valid_after(now+datetime.timedelta(days=1)).sign(key,hashes.SHA256())
            (root/'cert').write_bytes(cert.public_bytes(serialization.Encoding.PEM));(root/'key').write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
            tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);tls.load_cert_chain(root/'cert',root/'key')
            zipped=io.BytesIO()
            with zipfile.ZipFile(zipped,'w') as z:
                for name,data in files.items():z.writestr(name,data)
            engine=Engine();engine.destination=str(destination);engine.trusted_only=trusted
            engine.auto_accept_trusted=auto_accept
            engine.trusted_ids={sender_identifier('test-sender-unique-device')} if allowed else {sender_identifier('another-device-id')}
            session={'id':uuid.uuid4().hex,'direction':'receive','central':str(uuid.uuid4()).upper(),'count':len(files),'peer':'Same account name'};engine.session=session
            if honor:session['brand']=honor
            if oppo:session['brand']='OPPO'
            downloads=[];events=[];udp=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);udp.bind(('127.0.0.1',0));udp.setblocking(False);udp_port=udp.getsockname()[1]
            completed=asyncio.Event();close_gate=asyncio.Event()
            async def websocket(request):
                ws=web.WebSocketResponse();await ws.prepare(request)
                async def control(value):
                    if binary_control:await ws.send_bytes(value.encode('utf-8'))
                    else:await ws.send_str(value)
                if early_version:await control(wire('action',1,'versionNegotiation',{}))
                elif bandwidth_index is not None:await control(wire('action',bandwidth_index,'wlanBandwidth',{}))
                with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as out:
                    for _ in range(udp_packets if udp_packets is not None else 64 if udp_probes else 0):
                        out.sendto(bytes(udp_packet_size),('127.0.0.1',udp_port));await asyncio.sleep(.001)
                reply=parse_wire(await ws.receive_str(timeout=handshake_deadline))
                if early_version:
                    self.assertEqual(reply[:3],('ack',1,'versionNegotiation'),'Do not delay an early version request or send a stale bandwidth ack')
                else:
                    self.assertEqual(reply[:3],('ack',bandwidth_index or 0,'wlanBandwidth'))
                    if udp_packets:self.assertGreater(float(reply[3]['speed']),0,'Keep the actual partial measurement instead of returning zero')
                    await control(wire('action',1,'versionNegotiation',{}));await ws.receive_str()
                await control(wire('action',2,'sendRequest',{('taskId' if honor else 'id'):'task-fixture','senderId':sender,'senderName':'Same account name','fileCount':len(files)+(1 if malformed_count else 0),'totalSize':sum(map(len,files.values())),'fileName':next(iter(files)),**({'thumbnail':preview} if preview else {})}))
                async for msg in ws:
                    if msg.type==web.WSMsgType.TEXT:
                        kind,index,name,p=parse_wire(msg.data)
                        if name=='status':
                            if honor and not decision:self.assertEqual(p['reason'],'user refuse')
                            await ws.send_str(wire('ack',index,name))
                            if delayed_close:await close_gate.wait()
                            break
                return ws
            async def download(request):
                downloads.append(request.query.get('taskId'))
                if incremental:
                    response=web.StreamResponse(headers={'Content-Type':'application/zip'})
                    await response.prepare(request)
                    raw=zipped.getvalue();split=raw.index(b'PK\x03\x04',4)+4
                    await response.write(raw[:split])
                    async with asyncio.timeout(3):
                        while not (destination/next(iter(files))).exists():await asyncio.sleep(.005)
                    self.assertEqual((destination/next(iter(files))).read_bytes(),next(iter(files.values())))
                    self.assertFalse((destination/list(files)[1]).exists())
                    await response.write(raw[split:]);await response.write_eof();return response
                return web.Response(body=zipped.getvalue(),content_type='application/zip')
            async def thumbnail(request):
                self.assertEqual(request.query['taskId'], 'task-fixture')
                self.assertFalse(downloads)
                return web.Response(body=b'sample',content_type='image/jpeg')
            app=web.Application();app.router.add_get('/thumbnail',thumbnail);app.router.add_get('/websocket',websocket);app.router.add_get('/download',download)
            runner=web.AppRunner(app);await runner.setup();site=web.TCPSite(runner,'127.0.0.1',0,ssl_context=tls);await site.start();port=site._server.sockets[0].getsockname()[1]
            async def accept():
                for _ in range(1000):
                    if engine.decisions:
                        if revoked:engine.trusted_ids.clear()
                        if disabled:engine.scan_enabled=False
                        next(iter(engine.decisions.values())).set_result(decision);return
                    await asyncio.sleep(.01)
            approval=asyncio.create_task(accept())
            original_connect=ClientSession.ws_connect;connect_attempts=0
            async def connect(client,*args,**kwargs):
                nonlocal connect_attempts
                connect_attempts+=1
                if oppo and connect_attempts==1:raise OSError(errno.ENETUNREACH,'synthetic network unavailable')
                if connect_attempts==1:raise ClientConnectorError(None,OSError('synthetic socket failure'))
                return await original_connect(client,*args,**kwargs)
            def observe(event,**values):
                events.append({'event':event,**values})
                if values.get('state')=='complete':completed.set()
                if cancel_midstream and values.get('state')=='transferring' and values.get('completed',0)>0:
                    asyncio.current_task().cancel()
            try:
                with patch('engine.emit',side_effect=observe),\
                     patch.object(ClientSession,'ws_connect',connect) if unknown_connect_failure or oppo else contextlib.nullcontext():
                    if replace_route or udp_conflict:
                        session['keys']=Keys();session['keys'].derive(Keys().public);session['lan_hint']='127.0.0.1'
                        udp.close();udp_port=port+1
                        with socket.socket() as stale, socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as occupied:
                            stale.bind(('127.0.0.1',0));stale_port=stale.getsockname()[1];stale.close()
                            if udp_conflict:occupied.bind(('127.0.0.1',port+1))
                            with patch('engine.local_endpoint',return_value='127.0.0.1'),patch('engine.direct_local_address',side_effect=lambda h:'127.0.0.1' if h=='127.0.0.1' else None),patch('engine.private_ipv4',return_value=True):
                                if replace_route:
                                    await engine.replace_receive_route(session,'127.0.0.1',port if same_port else stale_port,oppo)
                                    for _ in range(900):
                                        if any(e.get('detail')==('receive_route_wait' if oppo else 'receive_connect_interrupted') for e in events):break
                                        await asyncio.sleep(.01)
                                    else:self.fail('Old listener did not refuse the connection')
                                payload={'ssid':'synthetic','ip':session['keys'].encrypt('192.168.49.1'),'port':session['keys'].encrypt(str(port))}
                                await engine.receive_write({'uuid':'9896','central':session['central'],'data':base64.b64encode(json.dumps(payload).encode()).decode()})
                                await asyncio.wait_for(session['task'],8)
                        if replace_route:self.assertTrue(any(e.get('detail')=='receive_endpoint_replaced' for e in events))
                        if udp_conflict:self.assertTrue(any(e.get('detail')=='receive_udp_probe_unavailable' and e.get('phase')=='bind' for e in events))
                        terminals=[e['state'] for e in events if e.get('state') in ('failed','cancelled','complete','declined')]
                        self.assertEqual(len(terminals),1,'Superseded connect attempt must not end the transfer')
                    else:
                        if delayed_close:
                            receive=asyncio.create_task(engine.receive(session,'127.0.0.1',port,udp))
                            await asyncio.wait_for(completed.wait(),3)
                            self.assertFalse(receive.done(),'Fixture must hold the old close handshake open')
                            self.assertFalse(engine.busy,'Completed receive must publish idle before close finishes')
                            self.assertIsNone(engine.session)
                            self.assertEqual(next(e for e in reversed(events) if e['event']=='ble_read')['value']['state'],0)
                            next_session={'id':'new-offer','direction':'receive'}
                            engine.session=next_session;next_keys=engine.keys
                            close_gate.set();await asyncio.wait_for(receive,3)
                            self.assertIs(engine.session,next_session,'Old cleanup must preserve a newer offer')
                            self.assertIs(engine.keys,next_keys)
                            engine.session=None
                        else:await asyncio.wait_for(engine.receive(session,'127.0.0.1',port,udp),8)
                auto_approved=auto_accept and allowed and sender=='test-sender-unique-device'
                should_succeed=(not trusted or (allowed and sender=='test-sender-unique-device' and not revoked)) and (auto_approved or decision) and not disabled and not malformed_count
                if cancel_midstream:
                    self.assertEqual(session['state'],'cancelled')
                    # Fully verified files may already be visible when cancellation
                    # arrives; incomplete files and temporary names must be absent.
                    for path in destination.iterdir():
                        self.assertIn(path.name,files)
                        self.assertEqual(path.read_bytes(),files[path.name])
                    self.assertIsNone(engine.session)
                    self.assertFalse(engine.decisions)
                    self.assertEqual(len(downloads),1)
                    return events
                self.assertEqual(session['state'],'complete' if should_succeed else ('failed' if malformed_count else 'declined'))
                self.assertEqual(len(downloads),int(should_succeed),'Unauthorized or declined transfer must never fetch file bytes')
                self.assertIsNone(engine.session);self.assertFalse(engine.decisions)
                self.assertEqual(sorted(x.name for x in destination.iterdir()),sorted(files) if should_succeed else [])
                if should_succeed:
                    for name,data in files.items():
                        self.assertEqual(hashlib.sha256((destination/name).read_bytes()).digest(),hashlib.sha256(data).digest())
                    self.assertEqual(session.get('device_identifier'),sender_identifier(sender))
                return events
            finally:
                close_gate.set()
                approval.cancel();await asyncio.gather(approval,return_exceptions=True);await runner.cleanup()

    async def test_honor_task_id_and_refusal(self):
        for brand in ('HONOR','荣耀'):
            await self.transfer(honor=brand,binary_control=True)
            await self.transfer(honor=brand,decision=False)

    async def test_oppo_late_direct_offer(self):
        for same in (False,True):
            events=await self.transfer(replace_route=True,oppo=True,same_port=same)
            self.assertEqual([e['mode'] for e in events if e.get('detail')=='receive_network_offer'],['lan','direct'])
            self.assertEqual(sum(e.get('detail')=='receive_download_start' for e in events),1)
            self.assertFalse(any(e.get('detail')=='receive_route_expired' for e in events))

    async def test_preview_is_pinned_to_offer_and_never_downloads_declined_files(self):
        with patch('photo_preview.clean_thumbnail', new_callable=AsyncMock, return_value=b'clean') as clean:
            events=await self.transfer(decision=False,preview='/thumbnail?taskId=task-fixture')
            self.assertEqual([x['offerThumbnail'] for x in events if 'offerThumbnail' in x],
                             [base64.b64encode(b'clean').decode()])
            clean.assert_awaited_once_with(b'sample')
            clean.reset_mock()
            await self.transfer(trusted=True,allowed=False,preview='/thumbnail?taskId=task-fixture')
            await self.transfer(decision=False,preview='/thumbnail?taskId=other')
            await self.transfer(decision=False,preview='https://example.invalid/thumbnail')
            clean.assert_not_awaited()

    async def test_file_is_visible_before_http_download_finishes(self):
        await self.transfer(files={'first.txt':b'first verified content','second.txt':b'second content'},incremental=True)

    async def test_everyone_multiple_unicode_and_empty_files(self):await self.transfer()
    async def test_completed_receive_is_idle_while_old_peer_delays_close(self):
        events=await self.transfer(delayed_close=True)
        self.assertEqual(sum(e.get('state')=='complete' for e in events),1)
        self.assertFalse(any(e.get('state')=='failed' for e in events))
    async def test_unknown_connection_error_recovers_before_one_download(self):
        events=await self.transfer(unknown_connect_failure=True)
        self.assertEqual([e['attempt'] for e in events if e.get('detail')=='receive_connect_attempt'],[1,2])
        self.assertTrue(any(e.get('connection_issue')=='errno_unavailable' for e in events))
        self.assertEqual(sum(e.get('detail')=='receive_download_start' for e in events),1)
        self.assertFalse(any(e.get('state')=='failed' for e in events))
    async def test_trusted_sender_with_new_bluetooth_address(self):await self.transfer(trusted=True)
    async def test_same_name_untrusted_sender_never_downloads(self):await self.transfer(trusted=True,allowed=False)
    async def test_changed_protocol_id_does_not_inherit_trust(self):await self.transfer(trusted=True,sender='different-device-id')
    async def test_missing_protocol_id_does_not_inherit_trust(self):await self.transfer(trusted=True,sender=None)
    async def test_user_decline_never_downloads(self):await self.transfer(decision=False)
    async def test_auto_accept_trusted_receives_files_without_prompt_in_both_scopes(self):
        for trusted in (False,True):
            events=await self.transfer(trusted=trusted,auto_accept=True,decision=False)
            self.assertFalse(any(event.get('state')=='request' for event in events))
    async def test_auto_accept_unknown_sender_in_everyone_still_requires_approval(self):
        events=await self.transfer(allowed=False,auto_accept=True,decision=False)
        self.assertTrue(any(event.get('state')=='request' for event in events))
    async def test_revocation_while_prompt_is_open_never_downloads(self):await self.transfer(trusted=True,revoked=True)
    async def test_disable_while_prompt_is_open_never_downloads(self):await self.transfer(disabled=True)
    async def test_invalid_file_count_never_downloads(self):await self.transfer(malformed_count=True)
    async def test_large_binary_content_and_progress(self):
        events=await self.transfer(files={'large.bin':bytes(range(256))*32768})
        progress=[x for x in events if x.get('state')=='transferring']
        self.assertGreaterEqual(len(progress),2)
        self.assertTrue(all(0<=x.get('completed',0)<=x.get('total',0) for x in progress))
    async def test_repeated_connections_do_not_share_authorization(self):
        for allowed in [True,False,True,False]:await self.transfer(trusted=True,allowed=allowed)

    async def test_blocked_udp_does_not_break_working_tls_transfer(self):await self.transfer(udp_probes=False)

    async def test_version_negotiation_does_not_wait_for_missing_udp(self):
        events=await self.transfer(udp_probes=False,early_version=True,handshake_deadline=.5)
        self.assertEqual(sum(e.get('detail')=='receive_download_start' for e in events),1)

    async def test_partial_udp_burst_uses_measured_speed_before_peer_deadline(self):
        events=await self.transfer(udp_packets=8,bandwidth_index=37,handshake_deadline=.75)
        result=next(e for e in events if e.get('detail')=='receive_udp_probe_result')
        self.assertEqual(result['probe_result'],'partial')
        self.assertEqual(result['probe_bytes'],8*4096)
        self.assertEqual(result['probe_packets'],8)
        self.assertLess(result['probe_wait_ms'],750)

    async def test_large_probe_datagrams_are_not_truncated(self):
        events=await self.transfer(udp_packets=32,udp_packet_size=8192,handshake_deadline=.75)
        result=next(e for e in events if e.get('detail')=='receive_udp_probe_result')
        self.assertEqual(result['probe_result'],'complete')
        self.assertGreaterEqual(result['probe_bytes'],262144)

    async def test_missing_udp_answers_requested_bandwidth_without_two_second_pause(self):
        events=await self.transfer(udp_probes=False,bandwidth_index=37,handshake_deadline=.75)
        result=next(e for e in events if e.get('detail')=='receive_udp_probe_result')
        self.assertEqual(result['probe_result'],'unavailable')
        self.assertEqual(result['probe_bytes'],0)

    async def test_udp_socket_failure_does_not_fail_a_working_control_channel(self):
        with patch.object(asyncio.SelectorEventLoop,'sock_recvfrom',AsyncMock(side_effect=OSError(9,'synthetic UDP failure'))):
            events=await self.transfer(udp_probes=False,bandwidth_index=37,handshake_deadline=.75)
        result=next(e for e in events if e.get('detail')=='receive_udp_probe_result')
        self.assertEqual(result['probe_result'],'unavailable')
        self.assertEqual(result['errno'],9)

    async def test_utf8_binary_control_frames_preserve_contents_and_approval(self):
        events=await self.transfer(binary_control=True,udp_probes=False)
        self.assertTrue(any(e.get('detail')=='control_message' and e.get('message_type')=='binary' for e in events))
        self.assertTrue(any(e.get('state')=='request' for e in events))

    async def test_binary_control_does_not_bypass_trusted_sender_check(self):
        await self.transfer(binary_control=True,trusted=True,allowed=False)

    async def test_url_and_text_files_remain_ordinary_files(self):
        files={'Meeting.webloc':plistlib.dumps({'URL':'https://example.invalid/'}),
               'Meeting.url':b'[InternetShortcut]\nURL=https://example.invalid/\n',
               'Note.txt':b'https://example.invalid/'}
        events=await self.transfer(files=files)
        self.assertFalse(any(e.get('event')=='link_received' or e.get('content_kind')=='link' for e in events))
        complete=next(e for e in events if e.get('state')=='complete')
        self.assertEqual({Path(f['path']).name for f in complete['files']},set(files))

    async def test_cancel_mid_download_cleans_partial_files(self):
        await self.transfer(files={'cancel.bin':bytes(range(256))*32768},cancel_midstream=True)

    async def test_new_hotspot_port_replaces_refused_lan_listener(self):
        await self.transfer(replace_route=True,trusted=True)

    async def test_untrusted_sender_still_rejected_after_route_replacement(self):
        await self.transfer(replace_route=True,trusted=True,allowed=False)

    async def test_busy_udp_port_does_not_block_tls_download(self):
        await self.transfer(udp_conflict=True,udp_probes=False)
