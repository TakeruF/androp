# SPDX-License-Identifier: GPL-3.0-only
"""One synthetic PC Suite attempt across a private AVD and pinned loopback TLS.

The guest never opens a socket. The fixture's connection request and
approved synthetic value enter the APK codecs via a separate test channel.
"""
import asyncio
import base64
import hashlib
import hmac
import io
import json
import os
from pathlib import Path
import re
import secrets
import sys
import tarfile
import tempfile
import time

from aiohttp import ClientSession, web
from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'Sources'), str(ROOT / 'tests')]
from test_vivo_pc import fixture_tls
from vivo_connbase import ConnectionEvent, parse_connection_frame
from vivo_pc_upload import send_pc_upload
from vivo_srp import exchange_paired_session
import vivo_stream

_ID = '02aabbccddee'
_APP = 'local.androp.codec'
_DATA = b'anDropFixture'
_SINGLE = {'test.txt': _DATA}
_MULTI = {**_SINGLE, '日本語.txt': '日本語の試験\n'.encode(), '中文.txt': '你好，世界\n'.encode(),
          '空.txt': b'', 'block.bin': bytes(range(256)) * 2 + b'\xff'}
_INFO = '/pc_file_manager/drop_files_info'
_UPLOAD = '/upload/drop_file_to_phone'
_AUTH = '/srp/auth'
_VERIFY = '/srp/verify'


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def fixture_request(approval):
    """Lab binding only. No account, vendor signature, seed or real token."""
    if not re.fullmatch('androp-fixture-[0-9a-f]{32}', approval):
        raise ValueError('Expected synthetic approval')
    extra = {'businessName': 'pcsuiteTransfer', 'labApprovalDigest': _digest(approval.encode())}
    body = {'id': 87654321, 'type': '1', 'service_id': 'com.vivo.pcsuite.SERVICE',
            'target_id': _ID, 'deviceName': 'anDrop Lab', 'bytes': [0],
            'extra_info': json.dumps(extra, separators=(',', ':'))}
    data = json.dumps(body, separators=(',', ':')).encode('ascii')
    return b'PAY_LOAD_1' + len(data).to_bytes(4, 'big') + data


class GuestPhone:
    """Bridge an already verified disposable guest, keeping all SRP state there."""
    def __init__(self, guest, codec):
        self.guest, self.codec = guest, codec

    async def begin(self, frame, approval, certificate):
        payload = json.dumps({'frame': base64.b64encode(frame).decode(), 'approval': approval,
                              'certificate': base64.b64encode(certificate).decode()})
        fixture = base64.urlsafe_b64encode(payload.encode('ascii')).decode().rstrip('=')
        outcome = await asyncio.to_thread(self.codec, 'VivoLink', '--es', 'fixture', fixture)
        if outcome != 'vivo_link_paired':
            if re.fullmatch('[A-Za-z0-9_]{1,64}', outcome):
                print('vivo guest pairing:', outcome, flush=True)
            raise RuntimeError('vivo pairing fixture failed')

    def _roundtrip(self, name, data, result):
        path = 'files/vivo-link-'
        self.guest('shell', '-T', 'run-as', _APP, 'tee', path + name,
                   stdin=data.decode('ascii') + '\n')
        end = time.monotonic() + 4
        while time.monotonic() < end:
            reply = self.guest('exec-out', 'run-as', _APP, 'cat', path + result, allow_error=True)
            if reply.startswith('ok:') and len(reply) <= 65536:
                return reply[3:].encode('ascii')
            if reply.startswith('failed_') or reply == 'rejected':
                if re.fullmatch('[A-Za-z0-9_]{1,64}', reply):
                    print('vivo guest', name, reply, flush=True)
                raise ValueError('vivo guest refused ' + name)
            time.sleep(0.02)
        raise TimeoutError('vivo guest did not answer ' + name)

    async def auth(self, hello):
        return await asyncio.to_thread(self._roundtrip, 'hello', hello, 'challenge')

    async def verify(self, proof):
        response = await asyncio.to_thread(self._roundtrip, 'proof', proof, 'result')
        digest, reply = response.split(b':', 1)
        return digest.decode('ascii'), reply

    def _receive(self, offer, body, files):
        payload = json.dumps({'offer': offer, 'body': base64.b64encode(body).decode('ascii')})
        self.guest('shell', '-T', 'run-as', _APP, 'dd', 'of=files/vivo-tar.json', stdin=payload)
        result = self.codec('VivoTar')
        if result != 'vivo_tar_http200_' + str(len(files)):
            if re.fullmatch('[A-Za-z0-9_]{1,64}', result):
                print('vivo Android TAR:', result, flush=True)
            raise RuntimeError('PC Suite TAR receiver failed')
        data = self.guest('exec-out', 'run-as', _APP, 'cat', 'files/vivo-receipt.json')
        if len(data) > 16384:
            raise ValueError('Unexpected PC Suite fixture receipt')
        report = json.loads(data)
        expected = {name: base64.b64encode(hashlib.sha256(content).digest()).decode('ascii')
                    for name, content in files.items()}
        if report.get('hashes') != expected:
            raise ValueError('PC Suite saved file mismatch')
        return report['receipt']

    async def receive(self, offer, body, files):
        return await asyncio.to_thread(self._receive, offer, body, files)


async def trial(phone, events, *, version=3080, delay=0, disconnect=False, multiple=False,
                large=None):
    """One attempt. Each call generates a fresh PC value, channel and certificate."""
    approval = 'androp-fixture-' + secrets.token_hex(16)
    frame = fixture_request(approval)
    if parse_connection_frame(frame, expected_id=_ID) != ConnectionEvent('suite', 'request', False):
        raise ValueError('Invalid lab request')
    events.append('request')
    if large is not None and (multiple or disconnect):
        raise ValueError('Conflicting PC Suite test profiles')
    files = _MULTI if multiple else _SINGLE
    total_size = vivo_stream.SIZE if large is not None else sum(map(len, files.values()))
    with tempfile.TemporaryDirectory(prefix='androp-linked-') as folder:
        root = Path(folder)
        tls, pin = fixture_tls(root)
        cert = x509.load_pem_x509_certificate((root / 'cert').read_bytes()).public_bytes(Encoding.DER)
        channel = secrets.token_hex(32)
        state = '/test'
        token_hash = None
        offer = None
        failure = None

        async def handle(request):
            nonlocal state, token_hash, offer, failure
            if (request.headers.get('X-Lab-Session') != channel or state != request.path
                    or request.remote != '127.0.0.1'):
                raise web.HTTPForbidden()
            state = None
            events.append(request.path)
            if delay:
                await asyncio.sleep(delay)
            if request.path == '/test':
                state = _AUTH
                return web.json_response({'connBaseVersionCode': version, 'pcSuiteVersionCode': 72000,
                                          'srpSupported': version >= 2501})
            if request.path in (_AUTH, _VERIFY):
                body = await request.read()
                if 'newToken' in request.headers or approval.encode() in body:
                    raise web.HTTPForbidden()
                try:
                    if request.path == _AUTH:
                        response = await phone.auth(body)
                        state = _VERIFY
                    else:
                        token_hash, response = await phone.verify(body)
                        state = _INFO
                except (ValueError, RuntimeError, TimeoutError) as error:
                    failure = error
                    raise web.HTTPUnauthorized() from None
                return web.Response(body=response)
            supplied = request.headers.get('newToken', '')
            if (not token_hash or not re.fullmatch('[0-9a-f]{64}', supplied)
                    or not hmac.compare_digest(_digest(supplied.encode()), token_hash)):
                raise web.HTTPUnauthorized()
            if request.path == _INFO:
                offer = json.loads(await request.read())
                if (offer.get('id') != request.query.get('id') or offer.get('totalCount') != len(files)
                        or offer.get('totalSize') != total_size):
                    raise web.HTTPBadRequest()
                if large is not None:
                    large.task = offer['id']
                state = _UPLOAD
                return web.json_response('')
            if disconnect:
                await request.content.readexactly(tarfile.BLOCKSIZE)
                events.append('header_only')
                request.transport.abort()
                return web.Response()
            if request.query.get('id') != offer['id'] or request.query.get('type') != 'tar':
                raise web.HTTPBadRequest()
            if large is not None:
                stream = root / 'sent.tar'
                await large.capture(request.content, stream)
                events.append('prefix' if large.cut else 'verified')
                receipt = await asyncio.to_thread(large.receive, phone, offer, stream)
                if large.cut:
                    events.append('android_incomplete')
                    request.transport.abort()
                    return web.Response()
                events.extend(('android_saved', 'android_http200'))
                return web.json_response(receipt)
            body = await request.read()
            with tarfile.open(fileobj=io.BytesIO(body), mode='r:') as archive:
                members = archive.getmembers()
                if ([m.name for m in members] != list(files)
                        or any(not m.isfile() or m.size != len(files[m.name])
                               or archive.extractfile(m).read() != files[m.name] for m in members)):
                    raise web.HTTPBadRequest()
            events.append('verified')
            if hasattr(phone, 'receive'):
                try:
                    receipt = await phone.receive(offer, body, files)
                except (ValueError, RuntimeError, TimeoutError, KeyError):
                    raise web.HTTPInternalServerError() from None
                events.extend(('android_saved', 'android_http200'))
                return web.json_response(receipt)
            return web.json_response({'status': 0, 'data': offer})

        app = web.Application(client_max_size=8192)
        app.router.add_get('/test', handle, allow_head=False)
        for route in (_AUTH, _VERIFY, _INFO, _UPLOAD):
            app.router.add_post(route, handle)
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)
        await runner.setup()
        try:
            await web.TCPSite(runner, '127.0.0.1', 0, ssl_context=tls).start()
            origin = f'https://127.0.0.1:{runner.addresses[0][1]}'
            if version >= 2501:
                await phone.begin(frame, approval, cert)
                events.append('scan_info')
            async with ClientSession(base_url=origin, trust_env=False,
                                     headers={'X-Lab-Session': channel}) as client:
                async def exchange(path, body):
                    method = 'GET' if body is None else 'POST'
                    async with client.request(method, path, ssl=pin, data=body,
                                              allow_redirects=False) as response:
                        if failure is not None:
                            raise failure
                        if response.status != 200:
                            raise ValueError('Test phone refused SRP')
                        return await response.read()

                grant = await exchange_paired_session(approval, exchange)
                if grant.certificate_sha256 != pin.fingerprint:
                    raise ValueError('Changed TLS peer')
                if large is not None:
                    sources = [root / vivo_stream.NAME]
                    await asyncio.to_thread(large.generate, sources[0])
                else:
                    sources = []
                    for name, contents in files.items():
                        source = root / name
                        source.write_bytes(contents)
                        sources.append(source)
                sent = await send_pc_upload(sources, client.post, lambda *_: None,
                                            certificate_sha256=grant.certificate_sha256,
                                            session_token=grant.session_token)
                last = 'android_http200' if large is not None or hasattr(phone, 'receive') else 'verified'
                if not sent or events[-1] != last:
                    raise RuntimeError('Incomplete vivo upload')
                events.append('receipt')
                return offer['id']
        finally:
            await runner.cleanup()


def run(guest, codec):
    for multiple, files in ((False, _SINGLE), (True, _MULTI)):
        events = []
        try:
            asyncio.run(trial(GuestPhone(guest, codec), events, multiple=multiple))
        except Exception as error:
            print('vivo linked fixture stopped after', events[-1:] or ['start'],
                  type(error).__name__, flush=True)
            raise RuntimeError('vivo linked fixture failed') from None
        print(f'vivo 3080 → 72000 → pinned HTTPS ({len(files)} files, {sum(map(len, files.values()))} B):',
              ' → '.join(events), flush=True)
    if os.environ.get('VIVO_LARGE') == '1':
        asyncio.run(vivo_stream.retry(GuestPhone(guest, codec), trial))
