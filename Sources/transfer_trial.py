# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in built-in samples for phone receivers and a fixed Transfer Lab round trip.

This does not use a manufacturer account or grant anDrop recipient trust.
The 12 digits bind the client to a new TLS certificate. On the Mac, a human
must compare the separate number from the phone before a task is issued.
"""
import asyncio
import datetime
import hashlib
import io
import ipaddress
import re
import secrets
import ssl
import sys
import tempfile
import zipfile
from pathlib import Path

from aiohttp import web, WSMsgType
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from android_files import receive_vivo_pc_archive
from engine import parse_wire, wire
from network_routes import interfaces, lan_socket
from peer_metadata import XIAOMI_BRANDS
from trial_samples import samples
from vivo_pc import manifest


NAME, DATA = samples('text')[0]
DIGEST = hashlib.sha256(DATA).hexdigest()


def certificate(folder, address):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'anDrop Transfer Lab')])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now-datetime.timedelta(minutes=2))
            .not_valid_after(now+datetime.timedelta(minutes=10))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.IPv4Address(address))]), False)
            .sign(key, hashes.SHA256()))
    bundle = folder / 'trial.pem'
    bundle.write_bytes(cert.public_bytes(serialization.Encoding.PEM) +
                       key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption()))
    bundle.chmod(0o600)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(bundle)
    code = int.from_bytes(cert.fingerprint(hashes.SHA256())[:5], 'big') % 10**12
    return context, f'{code:012d}'


def fixture_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_STORED) as archive:
        archive.writestr(NAME, DATA)
    return buf.getvalue()


async def validate_return(raw):
    async def chunks():
        yield raw

    saved = []
    with tempfile.TemporaryDirectory(prefix='anDrop-verify-') as tmp:
        root = Path(tmp)
        await receive_vivo_pc_archive(chunks(), root/'trial.zip', root, 1, len(DATA),
                                      lambda *_: None, saved, expected_files=[(NAME, len(DATA))])
        if len(saved) != 1 or saved[0]['sha256'] != DIGEST or (root/NAME).read_bytes() != DATA:
            raise ValueError('Incorrect fixture')


async def expect(ws, kind, index, action, timeout=30):
    msg = await asyncio.wait_for(ws.receive(), timeout)
    if msg.type != WSMsgType.TEXT:
        raise ValueError('Control message missing')
    frame = parse_wire(msg.data)
    if frame[:3] != (kind, index, action):
        raise ValueError('Invalid order')
    return frame[3]


def wifi_link():
    links = [x for x in interfaces() if not ipaddress.ip_address(x.address).is_link_local]
    return next((x for x in links if x.interface == 'en0'), links[0] if links else None)


class RoundTrip:
    def __init__(self, stage, decision):
        self.stage, self.decision = stage, decision
        self.address = None
        self.task = None
        self.downloaded = False
        self.channel = None
        self.done = asyncio.get_running_loop().create_future()

    async def download(self, request):
        if (not self.task or self.downloaded or request.remote != self.address
                or len(request.query) != 1 or request.query.get('taskId') != self.task):
            raise web.HTTPForbidden()
        self.downloaded = True
        self.stage('trial_download')
        return web.Response(body=fixture_zip(), content_type='application/zip',
                            headers={'Cache-Control':'no-store'})

    async def exchange(self, ws):
        self.stage('trial_tls')
        proof = (await expect(ws, 'action', 0, 'pair', 8)).get('check')
        if not isinstance(proof, str) or not re.fullmatch('[0-9]{6}', proof):
            return 'trial_invalid'
        approved = await self.decision('trial_compare', check=proof)
        await ws.send_str(wire('ack', 0, 'pair', {'accepted':approved}))
        if not approved:
            return 'trial_unpaired'
        self.stage('trial_version')
        await ws.send_str(wire('action', 0, 'versionNegotiation', {'versions':[1], 'version':1}))
        reply = await expect(ws, 'ack', 0, 'versionNegotiation')
        if type(reply.get('version')) is not int or reply['version'] != 1:
            return 'trial_invalid'
        self.task = secrets.token_hex(12)
        self.stage('trial_offer')
        await ws.send_str(wire('action', 1, 'sendRequest', {
            'id':self.task, 'taskId':self.task, 'fileName':NAME, 'totalSize':len(DATA),
            'fileCount':1, 'mimeType':'text/plain', 'senderName':'anDrop Lab'}))
        result = await expect(ws, 'action', 2, 'status', 70)
        if result.get('taskId') != self.task or type(result.get('type')) is not int:
            return 'trial_invalid'
        self.task = None
        if result['type'] == 3 and not self.downloaded:
            await ws.send_str(wire('ack', 2, 'status', {}))
            return 'trial_phone_declined'
        if result['type'] != 1 or not self.downloaded:
            return 'trial_invalid'
        await ws.send_str(wire('ack', 2, 'status', {}))
        self.stage('trial_phone_saved')
        version = await expect(ws, 'action', 0, 'versionNegotiation', 70)
        if version.get('versions') != [1] or type(version['versions'][0]) is not int:
            return 'trial_invalid'
        await ws.send_str(wire('ack', 0, 'versionNegotiation', {'version':1, 'threadLimit':5}))
        task, files, size = manifest(await expect(ws, 'action', 1, 'sendRequest'))
        if (not re.fullmatch('[0-9a-f]{24}', task) or files != ((NAME,len(DATA)),)
                or size != len(DATA)):
            return 'trial_invalid'
        if not await self.decision('trial_return_offer'):
            result = 'trial_mac_declined'
        else:
            self.stage('trial_verify')
            await ws.send_str(wire('ack', 1, 'sendRequest', {'versions':[1]}))
            data = await asyncio.wait_for(ws.receive(), 15)
            if data.type != WSMsgType.BINARY or not 0 < len(data.data) <= 4096:
                return 'trial_invalid'
            try:
                await validate_return(data.data)
            except (ValueError, zipfile.BadZipFile, OSError):
                result = 'trial_mismatch'
            else:
                result = 'trial_verified'
        status = {'trial_verified':'1','trial_mismatch':'2','trial_mac_declined':'3'}[result]
        await ws.send_str(wire('action', 2, 'status', {'taskId':task, 'type':status}))
        if result == 'trial_verified':
            await expect(ws, 'ack', 2, 'status', 5)
        return result

    async def control(self, request):
        if (self.address is not None or request.headers.get('Origin') or
                ipaddress.ip_address(request.remote) not in self.network):
            raise web.HTTPForbidden()
        ws = web.WebSocketResponse(max_msg_size=8192, compress=False, timeout=2)
        if not ws.can_prepare(request).ok:
            raise web.HTTPBadRequest()
        self.address = request.remote
        self.channel = asyncio.current_task()
        result = 'trial_failed'
        try:
            await ws.prepare(request)
            result = await self.exchange(ws)
        except TimeoutError:
            result = 'trial_timeout'
        except ValueError:
            result = 'trial_invalid' if not ws.closed else 'trial_disconnected'
        except (ConnectionError, OSError):
            result = 'trial_disconnected'
        except Exception:
            result = 'trial_failed'
        finally:
            self.task = None
            if not self.done.done():
                self.done.set_result(result)
        return ws

    async def run(self, link, alias=None):
        self.network = link.network
        app = web.Application(client_max_size=8192)
        app.router.add_get('/websocket', self.control, allow_head=False)
        app.router.add_get('/download', self.download, allow_head=False)
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=1, handler_cancellation=True)
        await runner.setup()
        sock = None
        try:
            with tempfile.TemporaryDirectory(prefix='anDrop-lab-') as tmp:
                context, code = certificate(Path(tmp), alias or link.address)
            sock = lan_socket(link.address)
            port = sock.getsockname()[1]
            await web.SockSite(runner, sock, ssl_context=context).start()
            self.stage('trial_listening', endpoint=f'{alias or link.address}:{port}', pin=code)
            try:
                return await asyncio.wait_for(self.done, 180)
            except TimeoutError:
                return 'trial_timeout'
        finally:
            if self.channel and not self.channel.done() and (not self.done.done() or self.done.cancelled()):
                self.channel.cancel()
            try:
                await runner.cleanup()
            finally:
                if sock is not None:
                    sock.close()


def sample_offer(task_id, brand, items):
    """Use the dialect of the selected discovery row, independently of the GATT card."""
    from photo_preview import jpeg_thumbnail, png_thumbnail
    vivo = brand in ('vivo', 'iQOO', 'JOVI')
    png = brand in XIAOMI_BRANDS
    if brand == 'HONOR':
        import honor_mta_formats as profile
    elif png:
        import xiaomi_mta_formats as profile
    elif vivo:
        import vivo_pc_formats as profile
    else:
        return {}
    fields = profile.offer_fields([(name, len(data)) for name, data in items])
    result = {'trial_offer_fields': fields}
    # Only VivoShare uses the first photo even for a mixed batch.
    # HONOR may classify the entire selection as media if given a thumbnail.
    media = fields['file'][0]['mimeType'] if vivo else fields['mimeType']
    if media.startswith('image/'):
        encoder = png_thumbnail if png else jpeg_thumbnail
        preview = encoder(items[0][1], max_side=200)
        descriptor = profile.thumbnail_fields(task_id, preview)
        if descriptor:
            fields.update(descriptor)
            result['trial_thumbnail'] = preview
            result['trial_thumbnail_type'] = 'image/png' if png else 'image/jpeg'
    return result


class TransferTrial:
    """Own one opt-in trial. Keep ephemeral values out of diagnostic events."""
    actions = ('scan', 'pair')

    def __init__(self, engine, emit):
        self.engine, self.emit = engine, emit
        self.job = self.probe = self.pending = self.session = None
        self.transfer_id = self.last_probe = None
        self.last = None

    def _observations(self, *, final=False):
        # The native host associates LAN diagnostics using the engine's local
        # task ID only. Never copy selection handles, names or pairing data.
        fields = {}
        if self.transfer_id is not None:
            fields['transfer_id'] = self.transfer_id
        details = getattr(self.probe, 'details', None)
        if details and (final or details != self.last_probe):
            self.last_probe = details.copy()
            fields['probe'] = self.last_probe
        return fields

    def stage(self, code, **fields):
        self.last = code
        self.emit('diagnostic', detail=code, phase='discovery')
        self.emit('trial', session=self.session, code=code, **self._observations(), **fields)

    async def decision(self, code, **fields):
        prompt = secrets.token_hex(12)
        future = asyncio.get_running_loop().create_future()
        self.pending = (prompt, future)
        self.stage(code, prompt=prompt, **fields)
        try:
            return await asyncio.wait_for(future, 55)
        finally:
            self.pending = None

    def command(self, obj):
        op = obj.get('action')
        session = obj.get('session')
        if not isinstance(session, str) or not re.fullmatch('[0-9a-f]{32}', session):
            return
        if op in self.actions or (op == 'nearby' and getattr(sys, '_androp_vendor_beta', False) is True):
            if self.job and not self.job.done():
                self.emit('trial', session=session, code='trial_busy', finished=True)
                return
            self.session = session
            self.job = self.engine.launch(self.run(op))
        elif session == self.session:
            if op == 'stop' and self.job:
                self.job.cancel()
            elif op == 'decision' and self.pending:
                prompt, future = self.pending
                if obj.get('prompt') == prompt and type(obj.get('accept')) is bool and not future.done():
                    future.set_result(obj['accept'])
            elif op == 'select' and self.probe and self.last == 'union_choose':
                if not self.choice.done() and type(obj.get('send')) is bool:
                    self.choice.set_result((obj.get('id'), obj['send'], obj.get('sample', 'text')))
            elif op == 'nearby_select' and self.probe and self.last == 'nearby_choose':
                if not self.choice.done() and type(obj.get('opening')) is bool:
                    self.choice.set_result((obj.get('id'), obj['opening']))

    async def native_send(self, device, *, sample='text', brand=None):
        # No input path, bytes, MIME override or remote endpoint from the UI.
        items = samples(sample)
        if self.engine.busy or self.engine.discovering or not self.engine.scan_enabled:
            self.stage('trial_busy')
            return
        key = secrets.token_hex(16)
        self.transfer_id = key
        def progress(state):
            code = 'union_lan_' + state
            if self.last != code:
                self.stage(code)
        session = {'id':key,'direction':'send','peer':'Android','trial_progress':progress}
        session.update(await asyncio.to_thread(sample_offer, key, brand, items))
        if self.engine.busy or self.engine.discovering or not self.engine.scan_enabled:
            self.stage('trial_busy')
            return
        with tempfile.TemporaryDirectory(prefix='anDrop-trial-') as folder:
            paths = []
            for name, data in items:
                path = Path(folder) / name
                path.write_bytes(data)
                paths.append(str(path))
            await self.engine.send_selected(session, device, 'trial:'+key, paths,
                                            preserve_originals=True, checked_profile=True)

    async def native(self):
        from union_probe import UnionProbe
        self.probe = UnionProbe()
        self.stage('union_scanning')
        try:
            choices = await self.probe.scan()
        except Exception:
            return 'union_scan_failed'
        if not choices:
            return self.probe.empty_reason
        self.choice = asyncio.get_running_loop().create_future()
        self.stage('union_choose', choices=choices)
        try:
            choice, attempt, sample = await asyncio.wait_for(self.choice, 30)
        except TimeoutError:
            return 'union_expired'
        if attempt:
            try:
                samples(sample)
            except ValueError:
                return 'trial_invalid'
        # Only the discovery row can select a vendor dialect. The probe also
        # validates expiry and consumes the choice before it opens Bluetooth.
        brand = next((row['brand'] for row in choices if row['id'] == choice), None)
        async def send(device):
            await self.native_send(device, sample=sample, brand=brand)
        if self.engine.busy or self.engine.discovering or not self.engine.scan_enabled:
            return 'trial_busy'
        await self.probe.check(choice, self.stage, send if attempt else None)
        return self.last

    async def nearby(self):
        from huawei_nearby_probe import NearbyProbe
        self.probe = NearbyProbe()
        self.stage('nearby_scanning')
        choices = await self.probe.scan()
        if not choices:
            return self.probe.empty_reason
        self.choice = asyncio.get_running_loop().create_future()
        self.stage('nearby_choose', choices=choices)
        try:
            token, opening = await asyncio.wait_for(self.choice, 30)
        except TimeoutError:
            return 'nearby_expired'
        if self.engine.busy or self.engine.discovering or not self.engine.scan_enabled:
            return 'trial_busy'
        return await self.probe.check(token, self.stage, opening=opening)

    async def execute(self, op):
        if op == 'nearby' and getattr(sys, '_androp_vendor_beta', False) is True:
            return await self.nearby()
        if op == 'scan':
            return await self.native()
        if op != 'pair':
            return 'trial_failed'
        self.stage('trial_starting')
        link = await asyncio.to_thread(wifi_link)
        if not link:
            return 'trial_no_lan'
        return await RoundTrip(self.stage, self.decision).run(link)

    async def run(self, op):
        outcome = 'trial_failed'
        self.last = None
        try:
            if self.engine.busy or self.engine.discovering or not self.engine.scan_enabled:
                outcome = 'trial_busy'
            else:
                outcome = await self.execute(op)
        except asyncio.CancelledError:
            outcome = 'trial_stopped'
        except TimeoutError:
            outcome = 'trial_timeout'
        except OSError:
            outcome = 'trial_network_error'
        except Exception:
            outcome = 'trial_failed'
        finally:
            observations = self._observations(final=True)
            if self.probe:
                self.probe.clear()
            self.pending = self.probe = self.choice = None
            self.transfer_id = self.last_probe = None
            if self.last != outcome:
                self.emit('diagnostic', detail=outcome, phase='discovery')
            self.emit('trial', session=self.session, code=outcome, finished=True, **observations)
            self.session = self.last = None
