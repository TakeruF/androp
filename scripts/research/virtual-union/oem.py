# SPDX-License-Identifier: GPL-3.0-only
"""Package and public UI smoke test inside the disposable guest from oem.sh."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

MANIFEST = Path(__file__).resolve().parents[1] / 'union-apk-evidence.json'
SDK = Path(os.environ['ANDROID_HOME'])
ADB = [SDK/'platform-tools/adb', '-s', 'emulator-5628']
MI = 'MiShare.apk'
EASY = 'cn.apk'
VIVO = ('iqoo_canoe_dump.apk', 'vivo_pd2224_dump.apk', 'vivo_v2219_dump.apk')
HONOR = (('BKQ16-HnNearby.apk', 'BKQ16-HonorShare.apk'),
         ('BKQ-HnNearby.apk', 'BKQ-HnCrossDeviceServiceShare.apk', 'BKQ-HonorShare.apk'))
CODECS = {MI: ('Xiaomi', 'six_fields_defaults_1_1_2'),
          VIVO[1]: ('vivo', 'offer_seven_fields'),
          HONOR[1][0]: ('HONOR', 'six_fields')}


def guest(*args, allow_error=False, stdin=None):
    name = subprocess.check_output([*ADB, 'emu', 'avd', 'name'], timeout=5, text=True)
    if name.splitlines()[0] != 'AndropOemProbe':
        raise RuntimeError('wrong guest')
    command = subprocess.run([*ADB, *args], text=True, errors='replace', input=stdin,
                             stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE if args[0]=='exec-out' else subprocess.STDOUT, timeout=60)
    if not allow_error:
        command.check_returncode()
    return command.stdout.strip()


def activity(package, component, share=False):
    args = ['-n', package + '/' + component]
    if share:
        args.extend(['-a', 'android.intent.action.SEND', '-t', 'text/plain',
                     '--es', 'android.intent.extra.TEXT', 'anDropFixture'])
    result = guest('shell', 'am', 'start', '-W', *args, allow_error=True)
    time.sleep(4)
    resumed = guest('shell', 'dumpsys', 'activity', 'activities')
    ui = guest('exec-out', 'uiautomator', 'dump', '/dev/tty', allow_error=True)
    log = guest('logcat', '-d', '-b', 'crash', '-v', 'brief')
    # Discard raw logs and UI text. Only report categorical status and exceptions.
    causes = re.findall(r'Caused by: ([A-Za-z0-9.$_]+)', log)
    missing = re.findall(r'(?:Failed resolution of: L|ClassNotFoundException: (?:Didn.t find class ")?)([a-zA-Z0-9_.$/]+)', log)
    return dict(component=component, launchReported='Status: ok' in result,
                denied='Permission Denial' in result, resumed=any(
                    'ResumedActivity' in line and package+'/' in line for line in resumed.splitlines()),
                uiNodes=ui.count('package="' + package + '"'),
                consentPrompt=bool(re.search('隐私政策|隐私声明|Privacy Policy|Privacy Statement', ui, re.I)),
                crashed=('Process: '+package) in log, exceptions=sorted(set(causes)),
                missingClasses=sorted({c.replace('/', '.') for c in missing})[:5])


def codec(profile, *extras):
    package = 'local.androp.codec'
    guest('shell', 'am', 'force-stop', package)
    guest('shell', 'run-as', package, 'rm', '-f', 'files/state')
    guest('shell', 'am', 'start', '-W', '-n', package+'/.Probe', '--es', 'profile', profile, *extras)
    for _ in range(8):
        state = guest('exec-out', 'run-as', package, 'cat', 'files/state', allow_error=True)
        if re.fullmatch(r'[A-Za-z0-9_]{1,64}', state):
            return state
        time.sleep(0.5)
    return 'no_result'


def direct_offer(profile):
    """DIRECT_RECEIVE=1 with the app venv: production 9954 -> OEM -> production 9953.
    vivo uses its native field cipher and the lab's seven-field JSON envelope.
    Never call DirectReceiver, inspect interfaces or attempt a Wi-Fi change.
    """
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]/'Sources'))
    from direct_receive import Exchange, Group
    cases = ('Xiaomi', 'XiaomiNoFreq', 'XiaomiMirror') if profile == 'Xiaomi' else (profile,)
    for case in cases:
        exchange = Exchange()
        status = base64.b64encode(exchange.status).decode('ascii')
        result = codec('DirectOffer', '--es', 'brand', case, '--es', 'status', status)
        if result != 'direct_offer':
            raise RuntimeError(case + ' direct producer: ' + result)
        encoded = guest('exec-out', 'run-as', 'local.androp.codec', 'cat', 'files/direct.b64')
        packet = base64.b64decode(encoded, validate=True)
        fields = json.loads(packet)
        expected_id = 'af01' if profile == 'Xiaomi' else 'abcdef1234567890'
        if fields.get('id') != expected_id or fields.get('port') != 34567:
            raise RuntimeError(case + ' ID or port mismatch')
        if profile == 'Xiaomi':
            if [fields.get(k) for k in ('G', 'M', 'P', 'transfer_mode')] != [1, 1, 2, 0]:
                raise RuntimeError(case + ' transport option mismatch')
            if ('freq' not in fields) != (case == 'XiaomiNoFreq'):
                raise RuntimeError(case + ' frequency omission mismatch')
        if case != 'XiaomiNoFreq' and fields.get('freq') != 5180:
            raise RuntimeError(case + ' frequency mismatch')
        try:
            decoded = exchange.consume(packet)
        except ValueError:
            if case != 'XiaomiMirror':
                raise RuntimeError(case + ' original handoff rejected') from None
        else:
            if case == 'XiaomiMirror' or decoded != Group('DIRECT-AB-fixture', 'fixture-only', 34567):
                raise RuntimeError(case + ' unexpected group')
        try:
            exchange.consume(packet)
        except ValueError:
            pass
        else:
            raise RuntimeError(case + ' reused exchange accepted')
        print(case, '9953:', 'placeholder rejected' if case == 'XiaomiMirror' else 'group matched',
              'replay rejected', flush=True)
    if profile == 'Xiaomi':
        import asyncio
        asyncio.run(direct_zip())


async def direct_zip():
    """Pass original MiShare writer bytes through the app's streaming ZIP receiver."""
    import tempfile
    import zipfile
    from android_files import receive_archive

    result = codec('MiDirectZip')
    if result != 'direct_mi_zip':
        raise RuntimeError('MiShare ZIP writer: ' + result)
    note = '確認\n'.encode()
    samples = [('受信確認 中文.pdf', 344, '70a1d89401df160ac5b5447fe480ac9aaa27ca41a91097f88dc1287074217ab0'),
               ('補足.txt', len(note), hashlib.sha256(note).hexdigest())]
    for count in (1, 2):
        entries = samples[:count]
        encoded = guest('exec-out', 'run-as', 'local.androp.codec', 'cat', f'files/direct-{count}.b64')
        data = base64.b64decode(encoded, validate=True)
        with zipfile.ZipFile(io.BytesIO(data)) as source:
            if source.namelist() != [f'{i}/{name}' for i, (name, _, _) in enumerate(entries)]:
                raise RuntimeError('MiShare numbered ZIP mismatch')

        async def chunks():
            for offset in range(0, len(data), 17):
                yield data[offset:offset+17]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            destination = root / 'inbox'
            destination.mkdir()
            saved = []
            expected = entries[0][0] if count == 1 else None
            await receive_archive(chunks(), root/'incoming.zip', destination, count,
                                  sum(size for _, size, _ in entries), lambda *_: None, saved,
                                  expected_name=expected)
            if len(saved) != count or set(destination.iterdir()) != {destination/name for name, _, _ in entries}:
                raise RuntimeError('MiShare saved names mismatch')
            for item, (name, size, digest) in zip(saved, entries):
                path = destination/name
                if (item != dict(path=str(path), bytes=size, sha256=digest)
                        or hashlib.sha256(path.read_bytes()).hexdigest() != digest):
                    raise RuntimeError('MiShare saved payload mismatch')
        print('Xiaomi ZIP:', count, 'numbered Unicode files saved and rehashed', flush=True)


def honor_lan(suffix=""):
    route = codec("HonorLan" + suffix)
    print('HONOR PC LAN route:', route, flush=True)
    if route != 'honor_lan_pc_wlan_route':
        raise RuntimeError('HONOR PC candidate or WLAN route mismatch')
    from honor_discovery import discovery_request, discovery_response, mac_advertisement
    for wlan in (0, 1):
        request, _ = discovery_request(mac_advertisement(wlan=wlan))
        route = codec("HonorLan" + suffix, '--es', 'fixture', base64.b64encode(request).decode('ascii'))
        print('HONOR anDrop LAN request, WLAN', wlan, route, flush=True)
        if route != 'honor_lan_androp_wlan_route':
            raise RuntimeError('HONOR anDrop advertisement or WLAN route mismatch')
        reply = discovery_response(b'anDtest1', wlan=wlan)
        route = codec("HonorLan" + suffix, '--es', 'fixture', base64.b64encode(reply).decode('ascii'))
        print('HONOR anDrop LAN reply, WLAN', wlan, route, flush=True)
        if route != 'honor_lan_reply_wlan_route':
            raise RuntimeError('HONOR anDrop reply advertisement or WLAN route mismatch')
    honor_discovery_replies("HonorDiscovery" + suffix)


def honor_discovery_replies(profile="HonorDiscovery"):
    """Feed OEM-generated attributes to the normal picker. The CoAP wrapper is synthetic."""
    from ipaddress import IPv4Network
    from unittest.mock import Mock
    from honor_native import _Search, signals
    from network_routes import LANAddress
    result = codec(profile)
    # The Android 16 reader does not have the optional USER_ID field.
    cases = 8 if profile == 'HonorDiscoveryBKQ16' else 16
    if result != f'honor_lan_fields_{cases}':
        raise RuntimeError('HONOR LAN fields: ' + result)
    records = json.loads(guest('exec-out', 'run-as', 'local.androp.codec',
                               'cat', 'files/honor-fields.json'))
    if len(records) != cases or len(set(records)) != cases:
        raise RuntimeError('unexpected HONOR LAN cases')
    link = LANAddress('en0', '192.168.88.7', IPv4Network('192.168.88.0/24'))
    phone = '192.168.88.32'
    confirmed = 0
    token = b'fixture1'
    # Synthetic business, name and hash records. Only the last record comes
    # from BleAdvertiser.b / w and the native enum values.
    prefix = bytes.fromhex('05 0e 01010101 04 0f 4c6162 05 1e 00000000')
    for index, record in enumerate(records):
        wlan = index // (cases // 4)
        optional, limited = cases == 16 and bool(index & 2), bool(index & 1)
        fields = bytes.fromhex(record)
        if (fields[2:5] != bytes((0x71, 1, wlan)) or
                fields[15:-3] != (b'\x75\x08' + bytes(8) if optional else b'')):
            raise RuntimeError('unexpected HONOR LAN attributes')
        payload = b'\xff' + prefix.hex().encode('ascii') + record.encode('ascii')
        packet = b'\x58\x45\xfa\xcc' + token + payload
        primary = ('lan_honor_response',)
        expected = primary + ('lan_honor_limited' if limited else 'lan_honor_peer',)
        if (signals(packet, token) != expected or signals(packet + b'\0', token) != expected or
                signals(packet, b'fixture2') != primary or signals(packet[:-2], token)):
            raise RuntimeError('HONOR LAN reply or correlation mismatch')
        request = b'\x58\x01\xfa\xcc' + token + b'\xbd\x01share_discover' + payload
        query_codes = ['lan_honor_query']
        if limited:
            query_codes.append('lan_honor_only_shared')
        if wlan in (0, 1):
            query_codes.append('lan_honor_phone_search')
        if signals(request, token) != tuple(query_codes):
            raise RuntimeError('HONOR LAN request mismatch')

        # One fresh picker per case. Echo the tokens from its actual outgoing
        # packets, never the fixture token or a value read from internal state.
        search = _Search(lambda: 1)
        events = []
        note = events.append
        sock = Mock(spec=['sendto', 'setsockopt'])
        sock.sendto.side_effect = lambda wire, dest: len(wire)
        if not search.sync(link, 0, note):
            raise RuntimeError('HONOR picker did not start')
        search.send(sock, 0, note, [link])
        broadcast, dest = sock.sendto.call_args.args
        if dest != ('192.168.88.255', 5700) or events != ['lan_honor_search']:
            raise RuntimeError('HONOR picker broadcast mismatch')
        reply = packet[:4] + broadcast[4:12] + payload
        search.receive(reply, phone, 0.1, note)
        if tuple(events[1:]) != expected:
            raise RuntimeError('HONOR picker response mismatch')
        if search.sync(link, 1, note):
            search.send(sock, 1, note, [link])
        if wlan not in (0, 1) or limited:
            if sock.sendto.call_count != 1 or tuple(events[1:]) != expected:
                raise RuntimeError('unexpected HONOR directed query')
            continue
        direct, dest = sock.sendto.call_args.args
        if (sock.sendto.call_count != 2 or dest != (phone, 5700)
                or direct[4:12] == broadcast[4:12] or direct[12:] != broadcast[12:]
                or events[-1] != 'lan_honor_recheck'):
            raise RuntimeError('HONOR directed query mismatch')
        echo = packet[:4] + direct[4:12] + payload
        search.receive(reply, phone, 1.1, note)
        search.receive(echo, '192.168.88.33', 1.2, note)
        if 'lan_honor_rechecked' in events:
            raise RuntimeError('HONOR confirmed stale token or wrong source')
        search.receive(echo, phone, 1.3, note)
        if events.count('lan_honor_rechecked') != 1 or search.sync(link, 2, note):
            raise RuntimeError('HONOR directed reply mismatch')
        confirmed += 1
    if confirmed != cases // 4:
        raise RuntimeError('unexpected HONOR confirmation count')
    print(f'HONOR LAN: {cases} OEM field sets, query, reply, NUL, stale token and truncation verified, '
          f'{confirmed} simulated directed checks confirmed and {cases - confirmed} suppressed', flush=True)


def honor_channel():
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]/'Sources'))
    from honor_ble import Frame, FrameStream, decode_fields, encode_field
    from honor_dtcp import OfferedFile, read_preview, encode_preview
    outcome = codec('HonorChannel')
    if outcome != 'honor_channel_fixture':
        raise RuntimeError(outcome)
    data = json.loads(guest('exec-out', 'run-as', 'local.androp.codec', 'cat', 'files/honor.json'))
    frames = [base64.b64decode(s, validate=True) for s in data['frames']]
    preview = base64.b64decode(data['preview'], validate=True)
    cases = [(0, 5, 1), (1, 127, 127), (128, 128, 128), (16384, 241, 257), (2097152, 1, 16384)]
    if len(frames) != len(cases):
        raise RuntimeError('missing HONOR channel frames')
    for (module, tag, length), wire in zip(cases, frames):
        value = bytes((i + 2) % 256 for i in range(length))
        frame = Frame(module, encode_field(tag, value))
        decoder = FrameStream()
        received = [f for i in range(0, len(wire), 20) for f in decoder.feed(wire[i:i+20])]
        decoder.finish()
        if (frame.encode() != wire or received != [frame]
                or decode_fields(received[0].data) != ((tag, value),)):
            raise RuntimeError('HONOR BLE frame mismatch')
    stream = io.BytesIO(preview)
    if (hashlib.sha256(preview).hexdigest() != 'a6700a6e62d29783311b016493b5dcb14c7dfab028aba0ee54732319b81dab7b'
            or read_preview(stream).files != (OfferedFile('anDropFixture.txt', 13),)
            or stream.read()):
        raise RuntimeError('HONOR DTCP preview mismatch')
    print('HONOR BLE: 5 clear frames, 20-byte fragments. DTCP 700: 115-byte preview verified', flush=True)
    wire = encode_preview((OfferedFile('anDropFixture.txt', 13),))
    result = codec('HonorPreview', '--es', 'fixture', base64.b64encode(wire).decode('ascii'))
    if result != 'honor_156_roundtrip':
        raise RuntimeError('HONOR send preview: ' + result)
    print('HONOR DTCP 700: 156-byte anDrop offer parsed and re-encoded by HnNearby', flush=True)
    from honor_dtcp_samples import verify_formats
    verify_formats(data['formats'])
    port = codec('HonorPort')
    print('HONOR HMTP port:', port, flush=True)
    if port != 'honor_share_1000_single_63127_53442':
        raise RuntimeError('unexpected HMTP port handling')
    status = codec('HonorSupport')
    print('HONOR HMTP SDK in unprivileged emulator:', status, flush=True)
    if status not in ('native_loaded', 'native_unavailable'):
        raise RuntimeError('unknown HMTP SDK result')


def vivo_lan():
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]/'Sources'))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'vivo-lab'))
    from vivo_lab import pc_response
    from vivo_discovery import classify_vivo_ssdp
    outcome = codec('VivoLan')
    if outcome != 'vivo_lan_frames':
        raise RuntimeError(outcome)
    frames = json.loads(guest('exec-out', 'run-as', 'local.androp.codec', 'cat', 'files/synthetic.json'))
    share, suite = 'com.vivo.share.CONNECT_PC', 'com.vivo.pcsuite.SERVICE'
    cases = [(account, services) for account in ('', 'synthetic')
             for services in (share, share+'--'+suite, suite+'--'+share, suite)]
    if len(frames) != len(cases) + 2:
        raise RuntimeError('unexpected packet count')
    for (account, services), wire in zip(cases, frames):
        packet = wire.encode('ascii')
        if (wire != f'M-SEARCH * HTTP/1.1\r\nopenId:{account}\r\ndeviceId:abc123\r\nService:{services}\r\n\r\n'
                or classify_vivo_ssdp(packet, detailed=True) != (None if services == suite else 'pc_share_query')):
            raise RuntimeError('query mismatch')
    fixture = b'RESPONSE * HTTP/1.1\r\nDATE:2026-12-15 12:00:00\r\ncompatGsonStr:' + frames[-2].encode('ascii') + b'\r\n'
    if len(fixture) != 259 or fixture != pc_response('02aabbccddee', '2026-12-15 12:00:00'):
        raise RuntimeError('Lab response differs from input to the ConnBase JSON reader')
    if any(classify_vivo_ssdp(packet, detailed=True) != 'pc_share'
           for packet in (fixture, frames[-1].encode('ascii'))):
        raise RuntimeError('response mismatch')
    print('vivo ConnBase: 6 sharing queries, 2 controls, PC JSON reader and response round trip')


def vivo_discovery(*, x300=False):
    """Synthetic inputs to a disconnected Android guest. No radio or account."""
    import asyncio
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]/'Sources'))
    from vivo_connbase import (ConnectionEvent, SenderMismatch, UnexpectedPort, parse_connection_frame,
                               pc_connection_reply, read_share_request)
    from vivo_discovery import pc_probe_packet, pc_search_packet, classify_picker_reply
    from vivo_native import _response
    pc_id = '02aabbccddee'
    short = pc_search_packet(pc_id)
    long = (b'M-SEARCH * HTTP/1.1\nHost:239.255.255.250:2200\nMan:"ssdp:discover"\n'
            b'MX:5\nST:vivo_connect\ndeviceId:' + pc_id.encode() + b'\nopenId:\nService:'
            + short.partition(b'Service:')[2].rstrip() + b'\r\n')
    pc = _response('anDrop', pc_id)
    scan = pc_probe_packet(pc_id)
    cases = (short, long, pc, scan)
    if any(classify_picker_reply(case) is not None for case in cases):
        raise RuntimeError('PC frame classified as a phone')
    reply = pc_connection_reply(pc_id, 'anDrop')
    frames = [case.decode('ascii') for case in cases]
    frames.append(base64.b64encode(reply).decode('ascii'))
    encoded = json.dumps(frames).encode()
    version = 3111 if x300 else 3080
    result = codec('VivoDiscoveryCN' if x300 else 'VivoDiscovery', '--es', 'fixture', base64.urlsafe_b64encode(encoded).decode())
    prefix = 'vivo_cn_notice_cache_' if x300 else 'vivo_queries_pc_scan_'
    if result not in (prefix + 'syntax', prefix + 'unmatched'):
        raise RuntimeError('unexpected discovery result: ' + result)
    if x300:
        print('X300 ConnBase 3111 → PcSuite 60011: 6 synthetic ScanInfo notices, '
              '2 SSDP controls without a service ID or device ID (no session)', flush=True)
        print('X300 VivoShare: synthetic onFound, short ID rejected, duplicate LAN PC '
              'reported once in features 0 and 3 (no UI)', flush=True)
    print(f'ConnBase {version}: short search round trip, LF control ' + result.split('_')[-1]
          + ', PC response and scan-only marker decoded', flush=True)

    openings = json.loads(guest('exec-out', 'run-as', 'local.androp.codec',
                                'cat', 'files/vivo-openings.json'))
    ports = (None, 8080, 8081, 8084, 8085)
    if not isinstance(openings, list) or len(openings) != len(ports):
        raise RuntimeError('unexpected ConnBase opening count')

    async def check_openings():
        for data, port in zip(openings, ports):
            frame = base64.b64decode(data, validate=True)
            event = parse_connection_frame(frame, expected_id='abc123')
            body = json.loads(frame[14:].decode('utf-8'))
            extra = json.loads(body['extra_info'])
            if (event != ConnectionEvent('share', 'request', port is not None)
                    or body['deviceName'] != '送信テスト' or 'channel' in body
                    or (x300 and extra.get('ipAddress') != '192.0.2.8')
                    or ('port' in extra) != (port is not None)
                    or extra.get('port') != (str(port) if port is not None else None)):
                raise RuntimeError('unexpected ConnBase opening fields')
            try:
                parse_connection_frame(frame, expected_id=pc_id)
            except SenderMismatch:
                pass
            else:
                raise RuntimeError('PC identifier mistaken for phone sender')
            stream = asyncio.StreamReader()
            stream.feed_data(frame)
            stream.feed_eof()
            try:
                request = await read_share_request(stream, expected_id='abc123')
            except UnexpectedPort:
                if port != 8085:
                    raise
            else:
                if port == 8085 or request.port != port:
                    raise RuntimeError('unexpected ConnBase port selection')
            if not stream.at_eof():
                raise RuntimeError('unconsumed ConnBase opening bytes')

    asyncio.run(check_openings())
    print(f'ConnBase {version}: decoded PC acceptance, matched synthetic phone openings '
          '(port omitted, 8080, 8081, 8084), rejected 8085 and mismatched sender', flush=True)
    vivo_discovery_replies(version)
    return dict(zip(ports, openings, strict=True))


def vivo_pair():
    result = codec('VivoPair')
    print('vivo ScanInfo:', result, flush=True)
    if result != 'vivo_pair_fixture':
        raise RuntimeError('unexpected vivo ScanInfo result')
    vivo_discovery_replies()


def vivo_discovery_replies(version=3080):
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]/'Sources'))
    from vivo_discovery import classify_vivo_ssdp, classify_picker_reply
    frames = json.loads(guest('exec-out', 'run-as', 'local.androp.codec',
                              'cat', 'files/vivo-discovery.json'))
    if not isinstance(frames, list) or len(frames) != 6:
        raise RuntimeError('unexpected vivo discovery count')
    for kind, offset in (('mobile', 0), ('pad', 3)):
        expected = (kind + '_pcsuite', kind + '_pc_share', 'pc_share')
        for wire, result in zip(frames[offset:offset+3], expected):
            if classify_vivo_ssdp(wire.encode('ascii'), detailed=True) != result:
                raise RuntimeError('unexpected vivo discovery classification')
            picker = kind + '_share_only' if result == 'pc_share' else result
            if classify_picker_reply(wire.encode('ascii')) != picker:
                raise RuntimeError('unexpected vivo picker classification')
            raw = wire.partition('compatGsonStr:')[2].strip()
            values = json.loads(base64.b64decode(raw, validate=True))
            if (values.get('deviceType') != kind or values.get('port') != 10179
                    or values.get('version') != 4 or values.get('deviceId') != 'abc123'):
                raise RuntimeError('unexpected vivo discovery fields')
    print(f'vivo ConnBase {version}: 4 PC Suite responses and 2 sharing controls verified', flush=True)


def vivo_srp():
    outcome = codec('VivoSrp')
    print('vivo SRP:', outcome, flush=True)
    if outcome != 'vivo_srp_fixture':
        raise RuntimeError('vivo SRP: ' + outcome)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import vivo_srp_replay
    vivo_srp_replay.check(guest('exec-out', 'run-as', 'local.androp.codec',
                                'cat', 'files/vivo-srp.json'))
    print('vivo PC Suite: both proofs, rejection and 13-byte AES-GCM fixture verified', flush=True)


def honor_wlan():
    import asyncio
    import socket
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]/'Sources'))
    from honor_discovery import discovery_response
    from honor_contact import classify_opening, read_opening
    from honor_native import DiscoveryOrigin

    async def stream_check(frame, advertised):
        reader, writer = socket.socketpair()
        with reader, writer:
            reader.setblocking(False)
            writer.setblocking(False)
            await asyncio.get_running_loop().sock_sendall(writer, frame)
            return await read_opening(reader, advertised=advertised)

    for band in (0, 1):
        packet = discovery_response(b'anDtest1', wlan=band)
        result = codec('HonorWlan', '--es', 'fixture', base64.b64encode(packet).decode('ascii'))
        print('HONOR channel 8, WLAN', band, result, flush=True)
        if os.environ.get('HONOR_PICKER_APK'):
            if not result.startswith('picker_'):
                raise RuntimeError('HonorShare picker helpers did not complete')
            result = result[len('picker_'):]
            print('HonorShare display helpers: anDrop, empty account name, PC brand resource. No UI or authentication.')
        if not re.fullmatch(r'honor_pc_wlan_mode1_(protected|missing_[a-zA-Z0-9_]{1,19})', result):
            raise RuntimeError('WLAN opening did not complete')
        print('HONOR discovery callback: one PC, repeated response deduplicated, same account false')
        if '_missing_' in result:
            print('HONOR receiver requested mode 1. OEM write blocked by a missing dependency. No authentication.')
        raw = guest('exec-out', 'run-as', 'local.androp.codec', 'cat', 'files/wlan-openings')
        if len(raw) > 12000 or len(raw.splitlines()) != 3:
            raise RuntimeError('unexpected WLAN fixture count')
        record, *openings = raw.splitlines()
        # The APK emits the compact identifier and both clear greetings.
        # The radio class flags and service mask around that field are synthetic.
        first = b'\x10\x0e\x80\x01' + bytes(6) + base64.b64decode(record, validate=True)
        advertised = DiscoveryOrigin.from_record(first)
        changed = DiscoveryOrigin.from_record(first[:-1] + bytes([first[-1] ^ 1]))
        if not advertised or not changed:
            raise RuntimeError('unknown HONOR discovery record')
        for line, expected in zip(openings, ('hello', 'hello_extended'), strict=True):
            frame = base64.b64decode(line, validate=True)
            if (asyncio.run(stream_check(frame, advertised)) != expected
                    or asyncio.run(stream_check(frame, changed)) != 'origin_changed'
                    or classify_opening(frame[:-1]) != 'unrecognized'
                    or classify_opening(frame + frame) != 'unrecognized'):
                raise RuntimeError('unexpected WLAN opening shape: ' + expected)
            print('HONOR control via memory socket:', expected,
                  'ID consistent, changed ID, truncation and duplicate rejected')


def honor_hello(work):
    result = codec('HonorHello')
    print('HONOR BLE opening:', result, flush=True)
    if result != 'hello_basic_reply_versions_airlink_fixture':
        raise RuntimeError('unexpected HONOR opening')
    frames = guest('exec-out', 'run-as', 'local.androp.codec', 'cat', 'files/openings')
    if len(frames) > 12000 or len(frames.splitlines()) != 2:
        raise RuntimeError('invalid guest opening frames')
    subprocess.run([work/'link-check', '--guest'], input=frames.encode('ascii'), timeout=10, check=True)


def honor_route():
    result = codec('HonorRoute')
    print('HONOR channel negotiation:', result, flush=True)
    if result != 'honor_ccmp_6_4_3_none_subnet_1011000':
        raise RuntimeError('unexpected HONOR channel negotiation')
    result = codec('HonorAuth')
    print('HONOR test responder:', result, flush=True)
    if result != 'honor_ccmp6_oem_responder_nonce_route_76':
        raise RuntimeError('unexpected HONOR test responder')


def xiaomi_candidate():
    result = codec('MiCandidate')
    print('Xiaomi candidate:', result, flush=True)
    if result != 'mac_models_ble_mdns_change_aidl_1_2_account_wlan_p2p_both':
        raise RuntimeError('unexpected Xiaomi candidate result')
    if os.environ.get('MI_VERSIONS') == '1':
        result = codec('MiVersions')
        print('MiShare version comparison:', result, flush=True)
        if result != 'mac_407g_411_550_no_uid_ble_mdns_retained':
            raise RuntimeError('unexpected MiShare version comparison')
    if os.environ.get('MI_PACKET') == '1':
        import mi_packet
        mi_packet.verify(guest, codec)
    if os.environ.get('MI_RECEIVE') == '1':
        import mi_receive
        mi_receive.verify(guest, codec)


def vivo_wlan(folder):
    """Two separate tests. AOSP app startup and the isolated control-model fixture."""
    apk = folder / 'vivo/PcSuite.apk'
    if hashlib.sha256(apk.read_bytes()).hexdigest() != '45e6e7116f83e5f8ded1fa9105922defe69557fd389e6c2b8f0f9f4b2a0ad81a':
        raise ValueError('X300 Pro PC Suite 60011 required')
    stock = 'com.vivo.pcsuite'
    if guest('shell', 'pm', 'path', stock, allow_error=True).startswith('package:'):
        raise RuntimeError('expected fresh guest')
    installed = guest('install', '--no-incremental', str(apk), allow_error=True)
    if 'Success' in installed:
        print('Stock PC Suite, public splash, no grants:', activity(stock, '.activity.SplashActivity'), flush=True)
        guest('shell', 'am', 'force-stop', stock)
    else:
        print('Stock PC Suite installation:', re.findall(r'INSTALL_[A-Z_]+', installed), flush=True)
    package = 'local.androp.wlan'
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'Sources'))
    import vivo_request_check
    from vivo_connbase import pc_connection_request
    vivo_request_check.verify(guest, pc_connection_request('02aabbccddee'))
    for choice, expected in [('reject', 'reject_no_service'), ('accept', 'accept_type3_immediate'),
                             ('offline', 'accept_type3_deferred'), ('expire', 'dismissed_no_sdk_call')]:
        if guest('shell', 'pm', 'clear', package) != 'Success':
            raise RuntimeError('cannot create a fresh fixture')
        guest('shell', 'logcat', '-c')
        guest('shell', 'am', 'start', '-W', '-n', package + '/local.androp.codec.WlanProbe',
              '--es', 'choice', choice)
        if choice == 'expire':
            time.sleep(30)
        for _ in range(12):
            value = guest('exec-out', 'run-as', package, 'cat', 'files/state', allow_error=True)
            if re.fullmatch('[a-zA-Z0-9_]{1,64}', value):
                break
            time.sleep(.4)
        if value != expected:
            log = guest('shell', 'logcat', '-d', '-s', 'AndropWlanTest:E', 'AndroidRuntime:E')
            for line in log.splitlines()[:16]:
                print(line[:240])
            raise RuntimeError('unexpected fixture result for ' + choice)
        print('X300 control model, simulated notice, UI and SDK sinks:', choice, value, flush=True)
    if guest('shell', 'cmd', 'connectivity', 'airplane-mode') != 'enabled':
        raise RuntimeError('lost guest isolation')


def main(folder, work, mode):
    if (not re.fullmatch(r'/private/tmp/androp-oem\.[a-zA-Z0-9]{8}', str(work)) or
            os.environ.get('ANDROID_AVD_HOME') != str(work/'avd') or
            not (work/'avd/AndropOemProbe.avd').is_dir() or
            guest('shell', 'getprop', 'ro.hardware') != 'ranchu' or
            guest('shell', 'cmd', 'connectivity', 'airplane-mode') != 'enabled'):
        raise RuntimeError('require disposable offline guest')
    if mode == 'vivo-wlan':
        return vivo_wlan(folder)
    if os.environ.get('DFILE_PEERS') == '1':
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'honor-dfile'))
        import guest_trial
        guest_trial.run(ADB, guest)
        if mode == 'dfile':
            return
    if mode == 'vivo-srp':
        return vivo_srp()
    combined = mode == 'first-link'
    if combined:
        mode = 'apple'
    if mode == 'vivo-lan':
        return vivo_lan()
    if mode == 'cn-rom':
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import vivo_pc_guest
        openings = vivo_discovery(x300=True)
        vivo_pc_guest.run_x300(guest, codec, work, openings)
        print('HONOR BKQ-AN10 HnNearby 15.0.0.001', flush=True)
        honor_lan('BKQ16')
        print('HONOR FAP-AN00 HnNearby 16.0.0.27', flush=True)
        return honor_lan('FAP')
    if mode == 'vivo-discovery':
        return vivo_discovery()
    facts = json.loads(MANIFEST.read_text())
    groups = [(key,) for key in CODECS] if mode == 'codec' else [
        (EASY,), (MI,), *((v,) for v in VIVO), *HONOR]
    if mode in ('wire', 'handoff', 'reverse', 'both'):
        groups = [tuple(CODECS)]
    if mode == 'apple':
        groups = [(MI, HONOR[1][0])]
    if mode in ('xiaomi-proto', 'xiaomi-candidate'):
        groups = [(MI,)]
    if mode == 'vivo-pc':
        groups = [(VIVO[1],)]
    if mode == 'honor-wlan':
        groups = [(HONOR[1][0],)]
    passed = set()
    for group in groups:
        installed = []
        for name in group:
            path = folder/name
            if not path.is_file():
                print(name, 'skipped (absent)', flush=True)
                continue
            item = facts[name]
            if hashlib.sha256(path.read_bytes()).hexdigest() != item['sha256']:
                raise RuntimeError('unexpected hash: ' + name)
            cert = subprocess.check_output([SDK/'build-tools/36.0.0/apksigner',
                                            'verify', '--print-certs', path], text=True)
            if item['signerSHA256'].lower() not in cert.lower():
                raise RuntimeError('unexpected signer: ' + name)
            package = item['package']
            if guest('shell', 'pm', 'path', package, allow_error=True).startswith('package:'):
                raise RuntimeError('package already present')
            result = guest('install', '--no-incremental', str(path), allow_error=True)
            if 'Success' not in result.splitlines():
                codes = re.findall(r'INSTALL_[A-Z_]+', result)
                print(name, codes or 'install_failed', 'nearbysdk' if 'nearbysdk' in result else '', flush=True)
                continue
            installed.append(package)
            print(name, 'installed', flush=True)
            if name in CODECS:
                profile, expected = CODECS[name]
                observed = codec(profile)
                print(profile, 'isolated codec:', observed, flush=True)
                if mode == 'codec' and observed == expected and os.environ.get('DIRECT_RECEIVE') == '1':
                    direct_offer(profile)
                if profile == 'HONOR' and mode == 'codec' and observed == expected:
                    honor_channel()
                    honor_lan()
                if profile == 'Xiaomi' and mode == 'codec' and observed == expected:
                    found = codec('MiMacScan')
                    print('MiShare UUID and local name:', found, flush=True)
                    if found != 'mi_uuid_name_short_rejected_padded_empty_or_named':
                        raise RuntimeError('MiShare BLE scanner layout mismatch')
                if profile == 'vivo' and mode in ('codec', 'reverse', 'both'):
                    flags = codec('VivoBle')
                    print('vivo BLE:', flags, flush=True)
                    if flags != 'ff01_plain_5g_ff02_enc_2g_ff03_enc_5g_id_name':
                        raise RuntimeError('vivo BLE flag or text mismatch')
                if observed == expected:
                    passed.add(name)
            if mode != 'ui':
                continue
            guest('logcat', '-b', 'crash', '-c')
            if name == EASY:
                data = activity(package, 'com.vivo.easyshare.activity.SplashScreenActivity')
            elif name == MI:
                data = activity(package, 'com.miui.mishare.activity.MiShareNearShareActivity')
            elif name in VIVO:
                settings = 'settings.VOSSettingsActivity' if name == VIVO[2] else 'SettingsActivity'
                data = activity(package, 'com.vivo.share.view.activity.' + settings)
            elif name.endswith('HonorShare.apk'):
                data = activity(package, 'com.hihonor.android.hwshare.ui.ThirdShareActivity', True)
            else:
                continue
            print(json.dumps(data, sort_keys=True), flush=True)
        if mode == 'honor-wlan':
            if passed != {HONOR[1][0]}:
                raise RuntimeError('missing or failed HONOR codec')
            honor_wlan()
        if mode in ('wire', 'handoff', 'reverse', 'both'):
            if passed != set(CODECS):
                raise RuntimeError('missing or failed codec')
            if mode == 'wire':
                import wire_trial
                wire_trial.run(guest, work)
            else:
                import handoff_trial
                handoff_trial.run(guest, work, mode=mode, samples=folder)
        if mode == 'vivo-pc':
            if passed != {VIVO[1]}:
                raise RuntimeError('missing or failed vivo codec')
            sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
            import vivo_pc_guest
            # Keep the two ConnBase builds in separate guest class loaders.
            # Only synthetic bytes cross from the 3080 test to the PC receiver.
            openings = vivo_discovery() if os.environ.get('VIVO_COMBINED') == '1' else None
            vivo_pc_guest.run(guest, codec, work, openings=openings)
        if mode == 'xiaomi-candidate':
            if passed != {MI}:
                raise RuntimeError('missing or failed Xiaomi codec')
            xiaomi_candidate()
        if mode == 'xiaomi-proto':
            if passed != {MI}:
                raise RuntimeError('missing or failed Xiaomi codec')
            result = codec('MiFileSend')
            print('Xiaomi FileSendProtocol:', result, flush=True)
            if result != 'request13_reject1_accept0_tag7_done_wifi_truncated':
                raise RuntimeError('unexpected Xiaomi FileSendProtocol result')
        if mode == 'apple':
            if passed != {MI, HONOR[1][0]}:
                raise RuntimeError('missing or failed Xiaomi or HONOR codec')
            result = codec('MiApple')
            print('Xiaomi isolated discovery:', result, flush=True)
            if result != 'media_20006_bits_0_9':
                raise RuntimeError('unexpected Xiaomi discovery result')
            import apple_trial
            if combined:
                sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
                import vivo_link
                import mi_exchange
                failures = []
                for verify, args in ((vivo_pair, ()), (vivo_srp, ()), (xiaomi_candidate, ()),
                                     (mi_exchange.exchange, (guest, codec)),
                                     (vivo_link.run, (guest, codec)), (honor_channel, ()),
                                     (honor_hello, (work,)), (honor_route, ())):
                    try:
                        verify(*args)
                    except (RuntimeError, ValueError, AssertionError, subprocess.SubprocessError) as exc:
                        failures.append(verify.__name__)
                        print(verify.__name__, type(exc).__name__, flush=True)
                        if verify is mi_exchange.exchange and str(exc).startswith('MiExchange '):
                            print(str(exc), flush=True)
                apple_trial.run(guest, work)
                if failures:
                    raise RuntimeError('Failed offline checks: ' + ', '.join(failures))
            else:
                apple_trial.run(guest, work)
            if os.environ.get('RADIO_SMOKE') in ('1', 'native'):
                import radio_smoke
                radio_smoke.run(guest, work)
        for package in reversed(installed):
            if guest('uninstall', package) != 'Success':
                raise RuntimeError('could not clean test package')
    if mode == 'codec' and passed != set(CODECS):
        raise SystemExit('Missing or failed codec check: ' + ', '.join(sorted(set(CODECS) - passed)))


if __name__ == '__main__':
    main(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
