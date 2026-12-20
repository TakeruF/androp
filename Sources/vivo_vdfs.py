# SPDX-License-Identifier: GPL-3.0-only
"""VivoShare's Apple LAN send leg, after authenticated VDFS establishment.

The channel must be a fresh, encrypted business-18 session to the selected
device, *not* an advertisement or a LAN discovery packet. Its local_id and
peer_id come from that authenticated channel. send(bytes) and receive() carry
only that session's VDFS messages. The caller owns and closes the channel.
This module never initiates VDFS, connects to a peer URL or changes networks.
"""
import asyncio
import base64
import datetime
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import secrets
import ssl
import tempfile
import unicodedata
import zipfile

from aiohttp import web
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from android_files import create_archive, safe_name
from engine import SEND_IDLE_TIMEOUT, stream_archive
from network_routes import interfaces, lan_socket
from vivo_native import _link, _source
from vivo_pc_formats import offer_fields

# Only a deliberate user action may withdraw a remote offer. Ordinary task
# cancellation also happens on shutdown, caller timeouts and lost sessions.
USER_CANCEL = object()


def _tls(address):
    # VivoShare k0.p hashes the DER-encoded public key, not the certificate.
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    spki = key.public_key().public_bytes(serialization.Encoding.DER,
                                         serialization.PublicFormat.SubjectPublicKeyInfo)
    pin = base64.b64encode(hashlib.sha256(spki).digest()).decode('ascii')
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'anDrop')])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=1))
            .not_valid_after(now + datetime.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.IPv4Address(address))]), False)
            .sign(key, hashes.SHA256()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with tempfile.NamedTemporaryFile() as pem:
        pem.write(cert.public_bytes(serialization.Encoding.PEM))
        pem.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()))
        pem.flush()
        context.load_cert_chain(pem.name)
    return context, pin


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('Duplicate VivoShare field')
    return obj


def _decode(raw):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= 16384:
        raise ValueError('Invalid VivoShare message length')
    try:
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique)
    except (RecursionError, ValueError):
        raise ValueError('Invalid VivoShare message') from None
    if not isinstance(value, dict):
        raise ValueError('Invalid VivoShare message')
    return value


def _reply(raw, peer, kind):
    data = _decode(raw)
    if (type(data.get('mType')) is not int or data['mType'] != kind or data.get('id') != peer
            or type(data.get('sType', 0)) is not int or data.get('sType', 0) != 0
            or type(data.get('cType', 0)) is not int or data.get('cType', 0) != 0):
        raise ValueError('Unexpected VivoShare reply')
    return data


def _approved(raw, peer):
    reply = _reply(raw, peer, 1)
    if type(reply.get('rStatus')) is not int or reply['rStatus'] != 0:
        raise PermissionError('VivoShare offer not accepted')
    port = reply.get('port')
    if (type(reply.get('pVer')) is not int or reply['pVer'] != 2
            or type(reply.get('c_type')) is not int or reply['c_type'] != 2
            or not (reply.get('isHttps') is True or reply.get('isHttps') == 'true')
            or type(port) is not int or not 1 <= port <= 65535):
        raise ValueError('Incompatible VivoShare response')
    return port


def _lan(raw, peer, phone, link, port):
    reply = _reply(raw, peer, 6)
    token = reply.get('lan_tk')
    if (type(reply.get('port')) is not int or reply['port'] != port
            or reply.get('ip') != [{'ip': phone, 'm': str(link.network.netmask)}]
            or not isinstance(token, str) or not re.fullmatch('[0-9a-f]{6}', token)):
        raise ValueError('Invalid VivoShare LAN confirmation')
    # This is the phone's capability for the opposite direction. Do not
    # accept it on our own server, follow the peer port or persist it.


def _route(link, phone):
    links = interfaces()
    if _link(links) != link or not _source(phone, link, links):
        raise ConnectionError('Unavailable VivoShare LAN route')


def _summary(archive):
    with zipfile.ZipFile(archive) as z:
        return offer_fields((e.filename, e.file_size) for e in z.infolist())['mimeType']


async def send_vdfs_offer(files, channel, progress, *, name, link, phone):
    """Return after a complete download. Use task.cancel(USER_CANCEL) for user withdrawal."""
    if channel.authenticated is not True:
        raise PermissionError('Authenticated VDFS session required')
    peer, local = channel.peer_id, channel.local_id
    if (peer == local or not all(isinstance(s, str) and re.fullmatch(r'[!-~]{1,128}', s)
                                 for s in (peer, local))
            or not isinstance(name, str) or not name.strip() or len(name.encode()) > 128
            or any(unicodedata.category(c) in ('Cc', 'Cf') for c in name)):
        raise ValueError('Invalid VivoShare device')
    paths = tuple(Path(p) for p in files)
    if (not 1 <= len(paths) <= 10000 or any(safe_name(p.name) != p.name for p in paths)
            or len({unicodedata.normalize('NFC', p.name).casefold() for p in paths}) != len(paths)):
        raise ValueError('Invalid VivoShare files')
    with tempfile.TemporaryDirectory(prefix='.anDrop-VivoShare-') as folder:
        root = Path(folder)
        archive = root / 'send.zip'
        size = await create_archive(paths, archive)
        mime = await asyncio.to_thread(_summary, archive)
        tls, pin = await asyncio.to_thread(_tls, link.address)
        await asyncio.to_thread(_route, link, phone)
        token = secrets.token_hex(32)
        approved, checked, ready = asyncio.Event(), asyncio.Event(), asyncio.Event()
        finished = asyncio.get_running_loop().create_future()
        offered = started = complete = False
        streaming = None

        def same_session():
            return (channel.authenticated is True
                    and channel.peer_id == peer and channel.local_id == local)

        def active():
            return not finished.done() and same_session()

        def allowed(request):
            if not active() or request.remote != phone or not request.secure:
                raise web.HTTPForbidden()

        def credential(request):
            allowed(request)
            if (request.headers.getall('X-Share-DeviceId', []) != [peer]
                    or len(request.headers.getall('X-Share-Token', [])) != 1
                    or not secrets.compare_digest(request.headers['X-Share-Token'].encode(), token.encode())):
                raise web.HTTPForbidden()

        async def check(request):
            allowed(request)
            if checked.is_set() or request.query_string or request.content_type != 'application/json':
                raise web.HTTPForbidden()
            try:
                data = _decode(await request.read())
                # The HTTPS request can overtake the BLE approval.
                await asyncio.wait_for(approved.wait(), 4)
            except (ValueError, TimeoutError):
                raise web.HTTPForbidden() from None
            allowed(request)
            if checked.is_set() or data != {'deviceId': peer}:
                raise web.HTTPForbidden()
            checked.set()
            return web.json_response({'deviceID': local})

        async def download(request):
            nonlocal started, complete, streaming
            credential(request)
            if started or request.query_string or not checked.is_set():
                raise web.HTTPForbidden()
            try:
                await asyncio.wait_for(ready.wait(), 5)
            except TimeoutError:
                raise web.HTTPForbidden() from None
            credential(request)
            if started:
                raise web.HTTPForbidden()
            started = True
            response = web.StreamResponse(headers={'Content-Type': 'application/zip',
                                                    'Cache-Control': 'no-store'})
            response.content_length = archive.stat().st_size
            streaming = asyncio.current_task()
            try:
                await response.prepare(request)
                await stream_archive(response, archive, advance)
                complete = True
            except BaseException:
                if not finished.done():
                    finished.set_result(False)
                raise
            finally:
                streaming = None
            return response

        async def status(request):
            credential(request)
            if (not ready.is_set() or len(request.query.getall('status', [])) != 1
                    or len(request.query.getall('identifier', [])) != 1 or await request.read()):
                raise web.HTTPBadRequest()
            credential(request)
            value = request.query['status']
            if value == '8' and not complete:
                raise web.HTTPConflict()
            if value not in ('7', '8', '9', '10', '11', '12'):
                raise web.HTTPBadRequest()
            response = web.Response(text='OK')
            finished.set_result(value == '8')
            return response

        def advance(sent, total):
            if not active():
                raise ConnectionError('VDFS channel closed')
            timeout.reschedule(asyncio.get_running_loop().time() + SEND_IDLE_TIMEOUT)
            progress(sent, total)

        app = web.Application(client_max_size=4096)
        app.router.add_post('/checkLan', check)
        app.router.add_get('/share', download, allow_head=False)
        app.router.add_post('/share_task_status', status)
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=1, auto_decompress=False)
        with lan_socket(link.address) as sock:
            await runner.setup()
            try:
                offer = dict(mType=0, pVer=2, sType=0, c_type=1, id=local, name=name, deviceID=local,
                             size=size, count=len(paths), mime=mime, port=sock.getsockname()[1],
                             isHttps='true', sKey=pin, lan_tk=token,
                             ip=[dict(ip=link.address, m=str(link.network.netmask))])
                site = web.SockSite(runner, sock, ssl_context=tls)
                await site.start()
                async with asyncio.timeout(45) as timeout:
                    if not active():
                        raise PermissionError('VDFS session changed')
                    await channel.send(json.dumps(offer, separators=(',', ':'), ensure_ascii=False).encode())
                    offered = True
                    port = _approved(await channel.receive(), peer)
                    approved.set()
                    await asyncio.wait_for(checked.wait(), 8)
                    _lan(await asyncio.wait_for(channel.receive(), 8), peer, phone, link, port)
                    await asyncio.to_thread(_route, link, phone)
                    if not active():
                        raise PermissionError('VDFS session changed')
                    ready.set()
                    timeout.reschedule(asyncio.get_running_loop().time() + SEND_IDLE_TIMEOUT)
                    if not await asyncio.shield(finished) or not complete:
                        raise ConnectionError('VivoShare transfer interrupted')
                    return True
            except asyncio.CancelledError as exc:
                if (offered and exc.args and exc.args[0] is USER_CANCEL
                        and not complete and not finished.done() and not timeout.expired()):
                    # Revoke HTTP access before waiting for the transport. X300 Pro
                    # e7.j.q0 and s6.e.N send type 2 with the local DDS id. Type 3
                    # is the receiver's acknowledgement, not another sender action.
                    finished.cancel()
                    if streaming is not None:
                        streaming.cancel()
                    try:
                        async with asyncio.timeout(0.5):
                            if same_session():
                                await asyncio.to_thread(_route, link, phone)
                                if same_session() and asyncio.get_running_loop().time() < timeout.when():
                                    cancel = dict(id=local, name=name, mType=2, status=1)
                                    await channel.send(json.dumps(cancel, separators=(',', ':'),
                                                                  ensure_ascii=False).encode())
                    except Exception:
                        pass  # Withdrawal is best effort. Preserve the caller's cancellation.
                raise
            finally:
                finished.cancel()
                await runner.cleanup()
