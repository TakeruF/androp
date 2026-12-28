# SPDX-License-Identifier: GPL-3.0-only
"""Selected VivoShare offer and receipt. Synthetic peer on loopback only."""
import asyncio
import hashlib
import ipaddress
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from aiohttp import web, WSMsgType

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
import engine
from network_routes import LANAddress
import vivo_receive as receiver
import vivo_pc
import asyncio, datetime, hashlib, secrets, ssl, sys, tempfile, unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock
from aiohttp import ClientSession, Fingerprint, ServerFingerprintMismatch, web
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

def fixture_tls(root):
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, 'anDrop fixture')])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now-datetime.timedelta(minutes=1))
            .not_valid_after(now+datetime.timedelta(hours=1)).sign(key,hashes.SHA256()))
    (root/'cert').write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (root/'key').write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(root/'cert',root/'key')
    return tls, Fingerprint(cert.fingerprint(hashes.SHA256()))



from test_vivo_pc_archive import LARGE_SHA, LARGE_SIZE, large_fixture, pc_zip


class VivoReceive(unittest.IsolatedAsyncioTestCase):
    async def run_case(self, outcome, *, large=False, alternate=False, slow_save=False):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        destination = root / 'dest'
        destination.mkdir()
        events, downloads, statuses, redirects = [], [], [], []
        awaiting_decision = asyncio.Event()
        control_finished = asyncio.Event()
        get_finished = asyncio.Event()
        cancel_acks = []
        saved_before_ack = []
        data_connections = []
        open_at_status = []
        if outcome == 'approval_timeout':
            # Preserve the ordering of the two historical clocks. If the
            # engine starts its default 28 s timer here it wins the race.
            wait_for = asyncio.wait_for
            async def scaled_wait(awaitable, timeout):
                return await wait_for(awaitable, .01 if timeout == 28 else timeout)
            self.enterContext(patch.object(asyncio, 'wait_for', scaled_wait))
            self.enterContext(patch.object(vivo_pc, 'PC_APPROVAL_TIMEOUT', .05))
        if slow_save or outcome == 'closed_after_eof':
            # VivoShare starts a one-second disconnect timer when the last
            # HTTP channel goes inactive. Stall local validation past this point.
            receive = vivo_pc.receive_vivo_pc_archive

            async def slow_receive(chunks, *args, **kwargs):
                async def wait_after_eof():
                    async for chunk in chunks:
                        yield chunk
                    get_finished.set()
                    if slow_save:
                        await asyncio.sleep(1.1)
                    else:
                        await control_finished.wait()
                return await receive(wait_after_eof(), *args, **kwargs)

            self.enterContext(patch.object(vivo_pc, 'receive_vivo_pc_archive', slow_receive))
        cert = fixture_tls(root)[0]
        if outcome == 'cert_change':
            replacement = fixture_tls(root)[0]
            handshake = 0

            def choose(sock, *_):
                nonlocal handshake
                handshake += 1
                if handshake > 1:
                    sock.context = replacement
            cert.set_servername_callback(choose)

        name, body = '手元.txt', b'local synthetic data'
        size = LARGE_SIZE if large else len(body)
        offer = dict(id='synthetic-task', senderId='synthetic-peer-id', senderName='unknown phone',
                     fileCount=1, totalSize=size, mimeType='document/*',
                     file=[dict(name=name, size=size, mimeType='text/plain')])

        async def websocket(request):
            if outcome == 'redirect_control':
                raise web.HTTPFound('/redirected')
            ws = web.WebSocketResponse(protocols=('v1.vs.vivo.com.cn',))
            await ws.prepare(request)
            await ws.send_str(engine.wire('action', 0, 'versionNegotiation', dict(versions=[1])))
            await ws.receive()
            message = engine.wire('action', 1, 'sendRequest', offer)
            if outcome == 'duplicate':
                message = message.replace('"id":', '"id":"other","id":')
            if outcome == 'bad_mime':
                message = message.replace('"text/plain"', '["injected"]')
            await ws.send_str(message)
            async for response in ws:
                if response.type == WSMsgType.TEXT:
                    kind, _, action, data = engine.parse_wire(response.data)
                    if outcome == 'closed_after_eof' and (kind, action) == ('ack', 'sendRequest'):
                        await get_finished.wait()
                        await ws.close(code=1000)
                        break
                    if (kind, action) == ('ack', 'status'):
                        cancel_acks.append(response.data)
                    if outcome == 'sender_cancel' and (kind, action) == ('ack', 'sendRequest'):
                        await awaiting_decision.wait()
                        await ws.send_str(engine.wire('action', 2, 'status', {
                            'taskId': offer['id'], 'type': 3, 'reason': 'user interrupt'}))
                    if (kind, action) == ('action', 'status'):
                        if slow_save:
                            open_at_status.append(not data_connections[0].is_closing())
                        statuses.append(data)
                        if data.get('type') == '1':
                            path = destination / name
                            saved_before_ack.append(path.stat().st_size if path.is_file() else None)
                        if outcome in ('ok', 'media', 'named_media'):
                            await ws.send_str('ack:2:status')
                        elif outcome == 'silent':
                            continue  # Keep control open until the receiver closes it.
                        break
            control_finished.set()
            return ws

        async def download(request):
            data_connections.append(request.transport)
            downloads.append(dict(request.query))
            if outcome == 'redirect_download':
                raise web.HTTPFound('/redirected')
            label = 'another.txt' if outcome == 'rename' else name
            source = {'media': 'content://media/external/downloads/12345',
                      'named_media': 'content://media/external/downloads/12345/' + name,
                      'foreign': 'content://private-authority/downloads/12345'}.get(
                          outcome, '/storage/emulated/0/Download/' + label)
            if large:
                path = root / 'source.zip'
                def prepare():
                    with zipfile.ZipFile(path, 'w') as z, z.open(source, 'w') as out:
                        large_fixture(out)
                    # Native phone writers defer the CRC to the directory.
                    with path.open('r+b') as stream:
                        stream.seek(14)
                        stream.write(bytes(4))
                await asyncio.to_thread(prepare)
                return web.FileResponse(path)
            archive = pc_zip([(source, body)])
            return web.Response(body=bytes(archive))

        async def redirected(request):
            redirects.append(True)
            return web.Response(status=400)

        app = web.Application()
        app.router.add_get('/websocket', websocket)
        app.router.add_get('/download', download)
        app.router.add_get('/redirected', redirected)
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        host = '127.0.0.1'
        await web.TCPSite(runner, host, 0, ssl_context=cert).start()
        link = LANAddress('lo0', host, ipaddress.ip_network('127.0.0.0/8'))
        port = runner.addresses[0][1]
        if alternate:
            # Map one validated alternative to our isolated TLS listener. The
            # default must be unusable in this test, including on redirects.
            self.enterContext(patch('vivo_connbase.SHARE_PORTS', (port,)))
            self.enterContext(patch.object(receiver, 'DEFAULT_SHARE_PORT', 0))
        else:
            self.enterContext(patch.object(receiver, 'DEFAULT_SHARE_PORT', port))
        self.enterContext(patch.object(receiver, '_link', return_value=link))
        self.enterContext(patch.object(receiver, '_source', return_value=True))
        self.enterContext(patch.object(receiver, 'bind_interface'))
        self.enterContext(patch.object(receiver, 'interfaces', return_value=[link]))

        def emit(event, **fields):
            events.append((event, fields))
            if event == 'transfer' and fields['state'] == 'request':
                awaiting_decision.set()
                if outcome not in ('sender_cancel', 'approval_timeout'):
                    asyncio.create_task(model.command(dict(command='decision', id=fields['id'],
                                                           accept=outcome != 'decline')))

        self.enterContext(patch.object(engine, 'emit', new=emit))
        model = engine.Engine()
        model.trace.start("lab", True, True)
        model.destination = str(destination)
        model.scan_enabled = model.huawei_enabled = True
        model.trusted_ids = {engine.sender_identifier(offer['senderId'])}
        model.auto_accept_trusted = True
        async with asyncio.timeout(60 if large else 6):
            await receiver.receive_share(model, emit, link, host,
                                         request=receiver.ShareRequest(port if alternate else None))
            if outcome in ('decline', 'sender_cancel', 'approval_timeout'):
                # The peer may still be consuming the final control frame.
                await control_finished.wait()
        self.assertFalse(model.session or model.decisions)
        if slow_save:
            self.assertEqual(len(data_connections), 1)
            self.assertEqual(open_at_status, [True])
            async with asyncio.timeout(2):
                while not data_connections[0].is_closing():
                    await asyncio.sleep(0.01)
        self.assertFalse(redirects)
        self.assertEqual(cancel_acks, ['ack:2:status'] if outcome == 'sender_cancel' else [])
        transfers = [fields for event, fields in events if event == 'transfer']
        self.assertTrue(all(not entry.get('device_identifier') for entry in transfers))
        states = [entry['state'] for entry in transfers]
        self.assertEqual('request' in states, outcome not in ('bad_mime', 'duplicate', 'redirect_control'), events)
        diagnostics = json.dumps([fields for event, fields in events if event == 'diagnostic'], ensure_ascii=False)
        for sensitive in (name, offer['id'], offer['senderName'], offer['senderId'], host, str(root),
                          'content://', 'private-authority', 'downloads/12345'):
            self.assertNotIn(sensitive, diagnostics)
        steps = [f for event, f in events if event == 'diagnostic' and f['phase'].startswith('vivo_')]
        for f in steps:
            self.assertEqual(set(f), {'transfer_id', 'phase', 'direction', 'detail'})
            self.assertEqual(f['transfer_id'], transfers[-1]['id'])
            self.assertEqual(f['direction'], 'receive')
        stages = [(f['phase'], f['detail']) for f in steps]
        self.assertIn(('vivo_websocket', 'vivo_start'), stages)
        if states[-1] == 'complete':
            self.assertIn(('vivo_archive', 'vivo_ok'), stages)
            self.assertEqual(stages[-1], ('vivo_save', 'vivo_ok'))
        if outcome == 'missing_ack':
            self.assertIn(('vivo_receipt', 'vivo_closed'), stages)
        if outcome == 'approval_timeout':
            self.assertEqual(stages[-1], ('vivo_approval', 'vivo_timeout'))
        if outcome == 'decline':
            self.assertEqual(stages[-1], ('vivo_approval', 'vivo_declined'))
        wire = [json.loads(f['text']) for e,f in events if e == 'wire_trace']
        details = [f for f in wire if f['layer']=='vivo']
        if outcome == 'closed_after_eof':
            self.assertEqual(states[-1], 'complete', events)
            self.assertEqual((destination / name).read_bytes(), body)
            self.assertEqual(statuses, [])
            self.assertIn('closed', [f['outcome'] for f in details if f.get('step') == 'receipt'])
        elif outcome in ('ok', 'media', 'named_media', 'missing_ack', 'silent'):
            self.assertEqual(states[-1], 'complete', events)
            if large:
                self.assertEqual((destination / name).stat().st_size, LARGE_SIZE)
                with (destination / name).open('rb') as saved:
                    digest = await asyncio.to_thread(hashlib.file_digest, saved, 'sha256')
                self.assertEqual(digest.hexdigest(), LARGE_SHA)
            else:
                self.assertEqual((destination / name).read_bytes(), body)
            self.assertEqual(statuses, [{'taskId': offer['id'], 'type': '1'}])
            self.assertEqual(saved_before_ack, [size])
            self.assertTrue(any(r.get('mime') for r in details))
            self.assertTrue(any(r.get('action')=='action:1:sendRequest' for r in wire))
            self.assertIn({'ok': 'ok', 'media': 'ok', 'named_media': 'ok', 'missing_ack': 'closed', 'silent': 'timeout'}[outcome],
                          [f['outcome'] for f in details if f.get('step') == 'receipt'])
        else:
            expected_state = {'sender_cancel': 'cancelled', 'decline': 'declined'}.get(outcome, 'failed')
            self.assertEqual(states[-1], expected_state, events)
            approval = [fields.get('outcome') for fields in details
                        if fields.get('step') == 'approval']
            if outcome == 'sender_cancel':
                self.assertFalse(statuses)
                self.assertEqual(approval, ['start', 'cancelled'])
            if outcome == 'decline':
                self.assertEqual(statuses, [{'taskId': offer['id'], 'type': '3', 'reason': 'user refuse'}])
                self.assertEqual(approval, ['start', 'declined'])
            if outcome == 'approval_timeout':
                self.assertEqual(statuses, [{'taskId': offer['id'], 'type': '3', 'reason': 'timeout'}])
                self.assertEqual(approval, ['start', 'timeout'])
                self.assertEqual(states, ['verifying', 'request', 'failed'])
                self.assertTrue(transfers[-1]['detail'])
                self.assertEqual([(f['phase'], f['error_type']) for _, f in events
                                  if f.get('detail') == 'receive_failed'], [('request', 'ApprovalTimeout')])
                await model.command(dict(command='decision', id=transfers[-1]['id'], accept=True))
                self.assertFalse(model.decisions or model.session)
            self.assertFalse(list(destination.iterdir()))
            self.assertNotIn('1', [x['type'] for x in statuses])
        expected = [dict(taskId=offer['id'], name='pcsuit', vtime='true')]
        self.assertEqual(downloads, expected if outcome in ('ok', 'media', 'named_media', 'foreign', 'missing_ack', 'silent',
                                                          'rename', 'redirect_download', 'closed_after_eof') else [])
        if outcome in ('rename', 'foreign'):
            self.assertTrue(any(f.get('step')=='archive' and f.get('outcome')=='failed' for f in details))

    async def test_media_rows_and_unknown_content_providers(self):
        for mode in ('media', 'named_media', 'foreign'):
            with self.subTest(mode=mode):
                await self.run_case(mode)

    async def test_approval_and_verified_archive(self):
        await self.run_case('ok')

    async def test_http_stays_open_through_verified_status_then_closes(self):
        await self.run_case('named_media', alternate=True, slow_save=True)

    async def test_clean_websocket_close_during_local_save_with_real_tls(self):
        await self.run_case('closed_after_eof')

    async def test_approved_alternate_port_is_fixed_for_both_requests(self):
        for outcome in ('ok', 'cert_change', 'redirect_control', 'redirect_download'):
            with self.subTest(outcome=outcome):
                await self.run_case(outcome, alternate=True)

    async def test_100_mib_verified_readback_and_receipt(self):
        await self.run_case('ok', large=True)

    async def test_advisory_ack_missing_after_save(self):
        await self.run_case('missing_ack')

    async def test_silent_sender_cannot_hold_the_receiver_after_save(self):
        await self.run_case('silent')

    async def test_trusted_sender_field_never_skips_approval(self):
        await self.run_case('decline')

    async def test_sender_cancel_during_prompt_is_not_a_local_decline(self):
        await self.run_case('sender_cancel')

    async def test_unanswered_prompt_expires_without_refusal_or_download(self):
        await self.run_case('approval_timeout')

    async def test_no_get_if_the_certificate_changes(self):
        await self.run_case('cert_change')

    async def test_redirects_never_reach_another_route(self):
        for mode in ('redirect_control', 'redirect_download'):
            with self.subTest(mode=mode):
                await self.run_case(mode)

    async def test_invalid_or_changed_metadata(self):
        for mode in ('bad_mime', 'duplicate', 'rename'):
            with self.subTest(mode=mode):
                await self.run_case(mode)
