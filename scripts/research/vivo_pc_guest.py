# SPDX-License-Identifier: GPL-3.0-only
"""PD2224 and PD2502 private guest data → production PC receiver over pinned loopback."""
import asyncio
import base64
import hashlib
import ipaddress
import io
import json
from pathlib import Path
import re
import socket
import struct
import sys
import tempfile
import time
import uuid
import zipfile
from unittest.mock import patch
from contextlib import ExitStack
from urllib.parse import urlparse

from aiohttp import web

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'Sources'), str(ROOT / 'tests'), str(ROOT / 'scripts/research/vivo-lab')]
import engine
import vivo_native
import vivo_receive
from engine import parse_wire
from network_routes import LANAddress
from trial_samples import samples
from test_vivo_pc import fixture_tls, loopback
from vivo_connbase import ConnectionEvent, SenderMismatch, parse_connection_frame, read_opening, pc_connection_reply
from vivo_discovery import classify_vivo_ssdp, share_query_sender
from vivo_pc import _offer, manifest, receive_pc_offer
from vivo_stream import APP, SIZE, CUT, CHUNK, blocks

MEDIA_NAME, MEDIA_BODY = 'media.txt', b'anDropFixture'
FILES = (('送信.bin', SIZE), ('empty.txt', 0), (MEDIA_NAME, len(MEDIA_BODY)))


def require(ok, what):
    if not ok:
        raise ValueError('vivo PC fixture: ' + what)


def check_selection(report):
    """Correlate the guest's SSDP query and synthetic PAY_LOAD_1 through Mac parsers."""
    sender = share_query_sender(report['query'].encode('ascii'))
    require(sender == 'abc123', 'query sender')
    options = report['options']
    require(options['service_id'] == 'com.vivo.share.CONNECT_PC'
            and options['accept_timeout'] == 10000 and options['connect_channel'] == 1
            and json.loads(options['extra_info']) == {'ipAddress': '192.0.2.8'}, 'LAN options')
    frame = base64.b64decode(report['connection'], validate=True)
    event = parse_connection_frame(frame, expected_id=sender)
    require(event == ConnectionEvent('share', 'request', False)
            and 'extra_info' not in json.loads(frame[14:]), 'opening')
    # The exact same one-frame reader as the opt-in Lab, using a private
    # socket pair. No network listener, reply or real interface access.
    tx, rx = socket.socketpair()
    with tx, rx:
        tx.sendall(frame + frame)
        tx.shutdown(socket.SHUT_WR)
        deadline = time.monotonic() + 2
        require(read_opening(rx, expected_id=sender, deadline=deadline) == event, 'reader')
        try:
            read_opening(rx, expected_id='def456', deadline=deadline)
        except SenderMismatch:
            require(rx.recv(1) == b'', 'frame boundary')
        else:
            raise ValueError('vivo PC fixture: accepted unrelated sender')
    return len(frame)


def format_vectors():
    """Complete JPEG, PNG and PDF samples plus an extension-only control."""
    cases = [samples(kind) for kind in ('pdf', 'photo', 'images', 'mixed', 'text')]
    cases += [samples('mixed')[::-1],
              [(f'anDrop.{ext}', b'extension only') for ext in (
                  'heic', 'webp', 'mp3', 'mp4', 'zip', 'bmp', 'ts', 'm4a', 'wav', 'csv')]]
    vectors = []
    for fixtures in cases:
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as writer:
            for name, body in fixtures:
                writer.writestr(name, body)
        _, message, preview = _offer(archive, thumbnail=True)
        offer = parse_wire(message)[3]
        if fixtures[0][0] == 'anDrop.jpg':
            require(preview is not None, 'JPEG preview unavailable')
        else:
            require('thumbnail' not in offer, 'unexpected preview')
        vectors.append({'offer': offer, 'data': [base64.b64encode(body).decode('ascii')
                                                  for _, body in fixtures]})
    return vectors


def read_guest(guest, codec, path):
    require(guest('shell', 'getprop', 'ro.hardware') == 'ranchu'
            and guest('shell', 'cmd', 'connectivity', 'airplane-mode') == 'enabled', 'guest')
    response = vivo_native._response('Lab', '02aabbccddee')
    require(classify_vivo_ssdp(response, detailed=True) == 'pc_share', 'PC response')
    encoded = response.split(b'compatGsonStr:')[1].strip().decode('ascii')
    vectors = format_vectors()
    guest('shell', '-T', 'run-as', APP, 'dd', 'of=files/pc-formats.json',
          stdin=json.dumps(vectors, separators=(',', ':')))
    reply = base64.b64encode(pc_connection_reply('02aabbccddee', 'Lab')).decode('ascii')
    result = codec('VivoPc', '--es', 'response', encoded, '--es', 'pcReply', reply)
    require(result == 'vivo_pc_started', 'start ' + result)
    deadline = time.monotonic() + 50
    while time.monotonic() < deadline:
        raw = guest('exec-out', 'run-as', APP, 'cat', 'files/pc-result', allow_error=True)
        if raw.startswith('{') and len(raw) < 8192:
            report = json.loads(raw)
            break
        time.sleep(0.4)
    else:
        raise TimeoutError('vivo PC fixture')
    if 'error' in report:
        raise ValueError('vivo PC discovery: ' + report['error'] + ', sender: '
                         + report.get('senderError', 'completed'))
    require(report['found'] == 3 and report['matches'] == 1, 'candidate')
    require(report.get('replyDecoded') is True, 'PC decision payload')
    print('vivo ConnBase 1155: decoded the beta PC acceptance payload', flush=True)
    print('vivo ConnBase: account policy, onFound ×3, short ID ignored, one LAN candidate, '
          'repeat suppressed, wake-up unavailable =', report.get('wakeUpUnavailable', False), flush=True)
    size = check_selection(report)
    print(f'vivo PD2224: candidate → SDK LAN connect (10 s, IP only), ConnBase 1155 '
          f'fixture {size} B → request_no_port, mismatched sender rejected', flush=True)
    require('senderError' not in report, report.get('senderError', 'sender'))
    require(report.get('mediaUri') is True, 'missing MediaStore payload')
    require(report.get('formats') == len(vectors), report.get('formatError', 'format count'))
    print('vivo PD2224: 7 TaskInfo parcels, file MIME and category checks, '
          'photo thumbnail dimensions verified', flush=True)
    remote = '/data/local/tmp/androp-pc.zip'
    require(SIZE < report['bytes'] <= SIZE + 4096, 'archive bound')
    guest('shell', 'run-as', APP, 'cat', 'files/pc.zip', '>', remote)
    require(guest('shell', 'stat', '-c', '%s', remote) == str(report['bytes']), 'staged length')
    guest('pull', remote, str(path))
    with path.open('rb') as raw:
        digest = hashlib.file_digest(raw, 'sha256')
    require(path.stat().st_size == report['bytes']
            and digest.digest() == base64.b64decode(report['sha256'], validate=True), 'staged ZIP')
    return report


def validate(frames, path):
    first, second = map(parse_wire, frames)
    require(first == ('action', 0, 'versionNegotiation', {'versions': [1]})
            and second[:3] == ('action', 1, 'sendRequest'), 'control')
    task, offered, total = manifest(second[3])
    require(str(uuid.UUID(task)) == task and offered == FILES and total == sum(n for _, n in FILES)
            and second[3]['senderName'] == 'Lab' and second[3]['senderId'] == 'abcdef123456',
            'offer')
    with zipfile.ZipFile(path) as archive, path.open('rb') as raw:
        entries = archive.infolist()
        require(len(entries) == len(FILES), 'count')
        for entry, (name, length) in zip(entries, FILES):
            require(entry.file_size == length and entry.compress_type == zipfile.ZIP_STORED,
                    'entry size or compression')
            if name == MEDIA_NAME:
                require(re.fullmatch(r'content://media/external(?:_primary)?/downloads/[1-9][0-9]{0,18}',
                                     entry.filename) and archive.read(entry) == MEDIA_BODY, 'MediaStore payload')
            else:
                require(entry.filename == '/storage/emulated/0/Android/data/' + APP + '/files/' + name,
                        'Android external path')
            raw.seek(entry.header_offset + 14)
            require(struct.unpack('<I', raw.read(4))[0] == 0 and bool(entry.CRC) == bool(length),
                    'CRC placement')
    return task


def seed_originals(dest):
    originals = {dest / name: b'original-' + name.encode() for name, _ in FILES}
    for path, body in originals.items():
        with path.open('xb') as target:
            target.write(body)
    return originals


def check_destination(dest, originals, saved, *, accepted):
    """Compare the whole directory with the original files and the receiver's actual paths."""
    expected = set(originals)
    for path, body in originals.items():
        require(not path.is_symlink() and path.is_file() and path.stat().st_size == len(body)
                and path.read_bytes() == body, 'original changed')
    require(len(saved) == (len(FILES) if accepted else 0), 'saved count')
    for info, (name, length) in zip(saved, FILES):
        path = Path(info['path'])
        offered = dest / name
        if offered in originals:
            require(path.suffix == offered.suffix
                    and re.fullmatch(re.escape(offered.stem) + r' \([1-9][0-9]*\)', path.stem),
                    'collision name')
        else:
            require(path == offered, 'saved name')
        require(path.parent == dest and path not in expected and not path.is_symlink()
                and path.is_file(), 'saved path')
        expected.add(path)
        digest = hashlib.sha256()
        for block in ((MEDIA_BODY,) if name == MEDIA_NAME else blocks(length)):
            digest.update(block)
        with path.open('rb') as source:
            require(type(info['bytes']) is int and info['bytes'] == path.stat().st_size == length
                    and info['sha256'] == hashlib.file_digest(source, 'sha256').hexdigest() == digest.hexdigest(),
                    'stored SHA-256')
    require(set(dest.iterdir()) == expected, 'unexpected destination contents')


async def beta_receive(client, origin, report, dest, case, approved, saved, *, originals, alternate=False):
    """Run actual selection, TCP opening and file decision. Substitute only loopback routing and the test user's answers."""
    loop = asyncio.get_running_loop()
    local = '127.0.0.1'
    link = LANAddress('lo0', local, ipaddress.ip_network('127.0.0.0/8'))
    with socket.socket() as reserve:
        reserve.bind((local, 0))
        port = reserve.getsockname()[1]
    events, sends, jobs, diagnostics, receipts = [], [], [], [], []
    # The isolated TLS fixture requires a test-only capability, also for GET.
    original = vivo_receive._client
    def local_client(route, phone, selected):
        require(route == link and phone == local and selected == urlparse(origin).port, 'nonlocal client')
        session = original(route, phone, selected)
        session.headers['X-Lab-Session'] = client.headers['X-Lab-Session']
        return session

    async def opening(identity):
        reader, writer = await asyncio.open_connection(local, port)
        try:
            writer.write(base64.b64decode(report['connection'], validate=True))
            await writer.drain()
            reply = await reader.readexactly(14)
            length = int.from_bytes(reply[10:], 'big')
            require(length <= 4096, 'oversized opening reply')
            reply += await reader.readexactly(length)
            require(reply == pc_connection_reply(identity, 'Lab'), 'selected PC reply')
        finally:
            writer.close()
            await writer.wait_closed()

    class Discovery:
        def sendto(self, data, target):
            require(not sends and target == (local, vivo_native.VIVO_DISCOVERY_PORT), 'extra reply')
            identity = json.loads(base64.b64decode(data.split(b'compatGsonStr:')[1]))['deviceId']
            require(data.split(b'compatGsonStr:')[1] == vivo_native._response('Lab', identity).split(b'compatGsonStr:')[1],
                    'discovery response')
            sends.append(identity)
            jobs.append(loop.create_task(opening(identity)))
            return len(data)

    def observe(event, **fields):
        if event == 'transfer':
            events.append(fields['state'])
            require(not fields.get('device_identifier'), 'unexpected persistent identity')
            if fields['state'] == 'request':
                offered = tuple(map(tuple, fields.get('offeredFiles', ())))
                require(fields['count'] == len(FILES) and fields['total'] == sum(n for _, n in FILES)
                        and fields['name'] == FILES[0][0] and offered == FILES, 'file prompt')
                check_destination(dest, originals, saved, accepted=False)
                approved.append(offered)
                jobs.append(loop.create_task(app.command(dict(command='decision', id=fields['id'],
                                                              accept=case != 'decline'))))
            if fields['state'] == 'complete':
                require(fields['count'] == len(FILES) and fields['total'] == fields['completed']
                        == sum(n for _, n in FILES), 'completion totals')
                saved.extend(fields['files'])
            elif fields['state'] in ('declined', 'failed'):
                saved.extend(fields.get('files', []))
        elif event == 'vivo_candidates' and fields['candidates']:
            handles.extend(fields['candidates'])
        elif event == 'diagnostic':
            diagnostics.append(fields.get('detail'))
            if fields.get('lan_step') == 'receipt':
                receipts.append(fields['lan_outcome'])
            require(not any(marker in json.dumps(fields, ensure_ascii=False)
                            for marker in (local, 'abc123', '携帯', 'content://', MEDIA_NAME)), 'private diagnostic')

    handles = []
    with ExitStack() as scope:
        scope.enter_context(patch.object(sys, '_androp_vendor_beta', True, create=True))
        scope.enter_context(patch.object(engine, 'emit', observe))
        scope.enter_context(patch.object(vivo_native, '_CONTROL', port))
        scope.enter_context(patch.object(vivo_receive, '_client', local_client))
        if not alternate:
            scope.enter_context(patch.object(vivo_receive, 'DEFAULT_SHARE_PORT', urlparse(origin).port))
        for module in (vivo_native, vivo_receive):
            scope.enter_context(patch.object(module, 'interfaces', return_value=[link]))
            scope.enter_context(patch.object(module, '_link', return_value=link))
            scope.enter_context(patch.object(module, '_source', side_effect=lambda host, *_: host == local))
            scope.enter_context(patch.object(module, 'bind_interface'))
        app = engine.Engine()
        app.name, app.destination = 'Lab', str(dest)
        app._observe_enabled = True
        app._sync_receive_observer()
        app.vivo._udp = Discovery()
        app.vivo._observe(report['query'].encode('ascii'), (local, vivo_native.VIVO_DISCOVERY_PORT), link, [link])
        require(len(handles) == 1 and not sends, 'selection required')
        async with asyncio.timeout(60):
            await app.command(dict(command='vivo_accept', id=handles[0]['id'], allow_offer=True))
            await asyncio.gather(*jobs)
        require(not app.busy and app.vivo.enabled and len(sends) == 1 and events.count('request') == 1,
                'one offer and return to idle')
        require(events[-1] == {'accept':'complete', 'decline':'declined', 'cut':'failed'}[case],
                'unexpected beta result ' + events[-1])
        if originals:
            require(receipts == (['start', 'ok'] if case == 'accept' else []), 'beta status receipt')
        require(diagnostics.count('vivo_native_alternate_port') == int(alternate), 'port diagnostic')


async def replay(root, path, frames, task, case, *, report=None, alternate=False, collisions=False):
    """Replay guest payloads over local TLS. No external network or account."""
    require(not collisions or (report and not alternate), 'collision replay requires standard beta')
    prefix = 'alternate-' if alternate else 'beta-' if report else ''
    dest = root.resolve(strict=True) / (prefix + ('collision-' if collisions else '') + case)
    dest.mkdir()
    originals = seed_originals(dest) if collisions else {}
    approved, downloads, saved, history = [], [], [], []
    status = dict(taskId=task, type={'decline': '3', 'cut': '2', 'accept': '1'}[case])
    if case == 'decline':
        status['reason'] = 'user refuse'
    expected_status = ('action', 2, 'status', status)
    tls, pin = fixture_tls(root)

    async def websocket(request):
        ws = web.WebSocketResponse(protocols=('v1.vs.vivo.com.cn',) if report else ())
        await ws.prepare(request)
        for frame in frames:
            await ws.send_str(frame)
            history.append(parse_wire(await ws.receive_str()))
        history.append(parse_wire(await ws.receive_str()))
        if report and case == 'accept' and history[-1] == expected_status:
            await ws.send_str('ack:2:status')
        return ws

    async def approve(files):
        approved.append(files)
        return case != 'decline'

    async def download(request):
        downloads.append(0)
        if (case == 'decline' or len(downloads) != 1 or approved != [FILES] or len(request.query) != 3
                or dict(request.query) != dict(taskId=task, name='pcsuit', vtime='true')):
            raise web.HTTPForbidden()
        reply = web.StreamResponse(headers={'Content-Type': 'application/zip'})
        await reply.prepare(request)
        with path.open('rb') as source:
            while chunk := source.read(min(CHUNK, CUT - downloads[0]) if case == 'cut' else CHUNK):
                await reply.write(chunk)
                downloads[0] += len(chunk)
        await reply.write_eof()
        return reply

    async def direct(client, origin):
        async with client.ws_connect(origin + '/websocket', ssl=pin, max_msg_size=131072) as ws:
            def get(params):
                return client.get(origin + '/download', params=params, ssl=pin, allow_redirects=False)
            try:
                ok = await receive_pc_offer(ws, get, dest, approve, lambda *_: None, saved)
            except (ValueError, zipfile.BadZipFile):
                if case != 'cut':
                    raise
            else:
                require(case != 'cut' and ok == (case == 'accept'), 'receiver outcome')
    # Abort on bind failure. Never send the fixture to an existing listener.
    async with loopback(tls, websocket, download, port=8084 if alternate else 0) as (client, origin):
        if report:
            await beta_receive(client, origin, report, dest, case, approved, saved,
                               originals=originals, alternate=alternate)
        else:
            await direct(client, origin)
    expected = [] if case == 'decline' else [CUT if case == 'cut' else path.stat().st_size]
    require(approved == [FILES] and downloads == expected, 'approval and download')
    require(history == [('ack', 0, 'versionNegotiation', {'version': 1, 'threadLimit': 5}),
                        ('ack', 1, 'sendRequest', {'versions': [1]}), expected_status],
            'receiver status')
    check_destination(dest, originals, saved, accepted=case == 'accept')
    return history[-1][3]


def run_x300(guest, codec, work, openings):
    """Replay the CN ROM's search, opening, control frames and ZIP over loopback."""
    result = codec('X300Archive')
    require(result == 'x300_archive', 'X300 archive ' + result)
    report = json.loads(guest('exec-out', 'run-as', APP, 'cat', 'files/x300.json'))
    require(report.get('mediaUri') is True, report.get('mediaError', 'missing MediaStore entry'))
    frames = report['frames']
    hello, offer = map(parse_wire, frames)
    require(hello == ('action', 0, 'versionNegotiation', {'versions': [1]})
            and offer[:3] == ('action', 1, 'sendRequest'), 'X300 frames')
    task, files, total = manifest(offer[3])
    require(task == report['task'], 'X300 task')
    media_name = 'anDrop媒体.txt'
    require(files == (('送信.bin', 409613), (media_name, len(MEDIA_BODY))), 'X300 manifest')
    raw = guest('exec-out', 'run-as', APP, 'cat', 'files/x300-query')
    query = base64.b64decode(raw, validate=True)
    require(share_query_sender(query) == 'abc123', 'X300 phone search')
    connection = dict(query=query.decode('ascii'), connection=openings[8084])
    with tempfile.TemporaryDirectory(dir=work) as temporary:
        root = Path(temporary)
        path = root / 'x300.zip'
        remote = '/data/local/tmp/androp-x300.zip'
        require(total < report['bytes'] <= total + 4096, 'X300 archive bound')
        guest('shell', 'run-as', APP, 'cat', 'files/x300.zip', '>', remote)
        require(guest('shell', 'stat', '-c', '%s', remote) == str(report['bytes']), 'X300 stage')
        guest('pull', remote, str(path))
        require(hashlib.sha256(path.read_bytes()).digest() == base64.b64decode(report['sha256'], validate=True),
                'X300 archive digest')
        with zipfile.ZipFile(path) as archive:
            normal, media = archive.namelist()
            require(normal.startswith('storage/emulated/0/') and normal.endswith('/送信.bin')
                    and re.fullmatch(r'content://media/external(_primary)?/downloads/[1-9][0-9]*/anDrop媒体.txt', media),
                    'X300 entry names')
        print('X300 Pro: native M-SEARCH + versionNegotiation + sendRequest + PC ZIP, '
              'relative storage path + MediaStore with display name',
              flush=True)
        with patch.multiple(sys.modules[__name__], FILES=files, MEDIA_NAME=media_name, CUT=CHUNK,
                            blocks=lambda size: ((bytes(range(256)) * (size // 256 + 1))[:size],)):
            statuses = [asyncio.run(replay(root, path, frames, task, case, report=connection, alternate=True))
                        for case in ('decline', 'cut', 'accept')]
        encoded = base64.urlsafe_b64encode(json.dumps(statuses).encode()).decode('ascii')
        result = codec('X300Status', '--es', 'fixture', encoded)
        require(result == 'x300_status', 'X300 status ' + result)
        print('X300 Pro: beta loopback 8084, decline/cut clean, accept SHA-256 ×2, '
              'native status decode 3/2/1', flush=True)


def run(guest, codec, work, *, openings=None):
    with tempfile.TemporaryDirectory(dir=work) as temporary:
        root = Path(temporary)
        path = root / 'guest.zip'
        report = read_guest(guest, codec, path)
        frames = report['frames']
        task = validate(frames, path)
        print('vivo PD2224: native versionNegotiation + sendRequest, 3 STORED entries, '
              'Android absolute paths + MediaStore URI, local CRC 0, central CRC populated', flush=True)
        for case in ('decline', 'cut', 'accept'):
            asyncio.run(replay(root, path, frames, task, case))
            asyncio.run(replay(root, path, frames, task, case, report=report))
            asyncio.run(replay(root, path, frames, task, case, report=report, collisions=True))
            if openings is not None:
                mixed = dict(report, connection=openings[8084])
                asyncio.run(replay(root, path, frames, task, case, report=mixed, alternate=True))
            print('vivo PC receiver:', case, 'verified', flush=True)
        if openings is not None:
            print('vivo combined fixture: ConnBase 3080 opening, PD2224 archive, port 8084, '
                  'approval, transfer and diagnostic verified on loopback', flush=True)
        print('vivo beta collisions: 3 originals intact, decline/cut clean, 3 renamed files read back, '
              'status 3/2/1 and loopback receipt verified', flush=True)
        print('vivo beta: selected query, ConnBase reply, WSS, explicit decision, pinned HTTPS and engine state passed', flush=True)
        print('vivo PC: pinned loopback, 100 MiB + empty + 13 B MediaStore, readback SHA-256 and status 1', flush=True)
