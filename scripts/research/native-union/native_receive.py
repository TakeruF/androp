# SPDX-License-Identifier: GPL-3.0-only
"""One native MTA offer. Only the exact lab file may be received; no automatic joins."""
import asyncio
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import secrets
import ssl
import tempfile

import aiohttp
from cryptography.hazmat.primitives.asymmetric import ec

from android_files import receive_archive, receive_vivo_union_archive
from network_routes import client_socket_factory
from union_handoff import _b64, _public, _read, _exchange, _transform
from union_probe import _unique_object

NAME = 'anDropFixture.txt'
DATA = b'anDropFixture'
SHA = hashlib.sha256(DATA).hexdigest()
PROFILES = ('vivo', 'HONOR')


def check(ok):
    if not ok:
        raise ValueError('invalid native trial input')


@dataclass(frozen=True, repr=False)
class Group:
    ssid: str
    password: str
    port: int


class Exchange:
    """No lab envelope, no pre-shared secrets. The result is only a proposal."""
    def __init__(self):
        self._key = ec.generate_private_key(ec.SECP256R1())
        # A temporary locally administered identifier. Never disclose the Mac's hardware address.
        self.status = json.dumps(dict(state=0, mac='02:' + secrets.token_bytes(5).hex(':'),
                                     key=_b64(_public(self._key))), separators=(',', ':')).encode()

    def consume(self, packet):
        private, self._key = self._key, None
        check(private is not None and isinstance(packet, bytes) and 0 < len(packet) <= 512)
        body = json.loads(packet.decode('utf-8'), object_pairs_hook=_unique_object)
        check(type(body) is dict and {'ssid','psk','mac','key','port','id'} <= body.keys())
        check(type(body['port']) is int and 1024 <= body['port'] <= 65535)
        check(type(body['id']) is str and 0 < len(body['id']) <= 128)
        check(type(body.get('freq', 0)) is int and 0 <= body.get('freq', 0) <= 7125)
        secret = _exchange(private, body['key'])
        def decrypt(field):
            return _transform(secret, _read(body[field])).decode('utf-8')
        name, password, mac = map(decrypt, ('ssid', 'psk', 'mac'))
        check(re.fullmatch('[a-fA-F0-9]{2}(:[a-fA-F0-9]{2}){5}', mac))
        check(re.fullmatch(r'DIRECT-[a-zA-Z0-9]{2}[^\x00-\x1f]*', name)
              and name.isprintable() and len(name.encode()) <= 32 and name == name.strip())
        check(re.fullmatch(r'[ -~]{8,63}', password))
        # No sender-supplied IP, hostname, arbitrary path or interface is accepted.
        return Group(name, password, body['port'])


def _decode(message, kind, action):
    check(message.type in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY))
    raw = message.data
    if isinstance(raw, bytes):
        raw = raw.decode('utf-8')
    header, _, body = raw.partition('?')
    parts = header.split(':')
    check(len(parts) == 3 and parts[0] == kind and parts[2] == action and re.fullmatch('[0-9]{1,9}', parts[1]))
    payload = json.loads(body or '{}', object_pairs_hook=_unique_object)
    check(type(payload) is dict)
    return int(parts[1]), payload


def _task(p):
    task = p.get('id', p.get('taskId'))
    check(isinstance(task, str) and 0 < len(task) <= 256 and task.isprintable()
          and task == p.get('taskId', task))
    return task


async def _send(ws, kind, index, action, data=None):
    suffix = '' if data is None else '?' + json.dumps(data, separators=(',', ':'))
    await ws.send_str(f'{kind}:{index}:{action}{suffix}')


async def _bounded(response):
    total = 0
    async for block in response.content.iter_chunked(4096):
        total += len(block)
        check(total <= 65536)
        yield block


async def _store(response, profile):
    with tempfile.TemporaryDirectory(prefix='anDrop-native-') as folder:
        root = Path(folder).resolve()
        saved = []
        args = (_bounded(response), root/'archive.zip', root, 1, len(DATA), lambda *_: None, saved)
        if profile == 'vivo':
            await receive_vivo_union_archive(*args, expected_name=NAME)
        else:
            await receive_archive(*args)
        check(len(saved) == 1 and saved[0]['path'] == str(root/NAME)
              and saved[0]['sha256'] == SHA and (root/NAME).read_bytes() == DATA)


async def _reject_redirect(*_):
    raise ValueError('redirect denied')


async def receive(host, port, local, profile, progress, *, pin=None):
    """Use only the verified group route. TOFU for this session, not device authentication."""
    check(profile in PROFILES)
    base = f'https://{host}:{port}'
    trace = aiohttp.TraceConfig()
    trace.on_request_redirect.append(_reject_redirect)
    connector = aiohttp.TCPConnector(local_addr=(local, 0), socket_factory=client_socket_factory(local))
    limit = aiohttp.ClientTimeout(total=18, sock_connect=5, sock_read=10)
    async with aiohttp.ClientSession(connector=connector, timeout=limit, auto_decompress=False,
                                     cookie_jar=aiohttp.DummyCookieJar(), trust_env=False,
                                     trace_configs=[trace]) as client, asyncio.timeout(28):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        # Give the phone's share service time to bind after association.
        for attempt in range(5):
            try:
                ws = await client.ws_connect(base+'/websocket', ssl=aiohttp.Fingerprint(pin) if pin else context,
                                             max_msg_size=32768)
                break
            except aiohttp.ClientConnectorError:
                if attempt == 4:
                    raise
                await asyncio.sleep(0.35 * (attempt + 1))
        async with ws:
            transport = ws._response.connection.transport
            check(transport.get_extra_info('peername')[:2] == (host, port))
            cert = transport.get_extra_info('ssl_object').getpeercert(binary_form=True)
            fingerprint = aiohttp.Fingerprint(hashlib.sha256(cert).digest())
            progress('connected')
            version, body = _decode(await ws.receive(), 'action', 'versionNegotiation')
            versions = body.get('versions', [body.get('version')])
            check(isinstance(versions, list) and any(type(v) is int and v == 1 for v in versions))
            await _send(ws, 'ack', version, 'versionNegotiation', {'version': 1, 'threadLimit': 1})
            index, offer = _decode(await ws.receive(), 'action', 'sendRequest')
            task = _task(offer)
            progress('request')
            if (offer.get('fileName') != NAME or type(offer.get('fileCount')) is not int
                    or offer['fileCount'] != 1 or type(offer.get('totalSize')) is not int
                    or offer['totalSize'] != len(DATA)):
                await _send(ws, 'action', 101, 'status', {'taskId': task, 'type': 3, 'reason': 'user refuse'})
                raise ValueError('fixture required')
            await _send(ws, 'ack', index, 'sendRequest')
            async with client.get(base+'/download', params={'taskId': task}, ssl=fingerprint,
                                  allow_redirects=False) as response:
                check(response.status == 200 and not response.headers.get('Content-Encoding'))
                await _store(response, profile)
            progress('verified')
            await _send(ws, 'action', 100, 'status', {'taskId': task, 'id': task, 'type': 1, 'reason': 'ok'})
            index, _ = _decode(await asyncio.wait_for(ws.receive(), 3), 'ack', 'status')
            check(index == 100)
            progress('ack')
