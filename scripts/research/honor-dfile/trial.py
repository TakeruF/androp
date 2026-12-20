# SPDX-License-Identifier: GPL-3.0-only
"""Local integration test with two isolated DFile peers and synthetic DTCP.

No command-line inputs, real accounts or files. The parent supplies a private
control channel and random test key. No device authentication is exercised.
"""
from contextlib import contextmanager
import hashlib
import io
from pathlib import Path
import plistlib
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from batch_fixture import batch
sys.path.insert(0, str(HERE.parents[2] / 'Sources'))
from honor_dtcp import DTCPError, Receiver
from honor_dtcp_files import receive_batch, send_batch
from received_files import quarantine_value

NAME = 'anDropFixture.txt'
SWEEP_MIB = (8, 16, 20, 24, 32)
APP = Path('/Applications/HonorConnect.app')
LIB = APP / 'Contents/OfficeCenter'
HASH = 'bbaf34313f443d9df686cca3288214df844ba1efc4dcdd800c9035e8c482c20c'


def require(ok, stage):
    if not ok:
        raise RuntimeError(stage)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def fixture(root, *, large=False, size_mib=100):
    require(type(size_mib) is int and (size_mib == 100 or (large and size_mib in SWEEP_MIB)),
            'unexpected synthetic fixture size')
    src = root / NAME
    if large:
        with src.open('wb') as f:
            block = bytearray(range(256)) * 256
            for base in range(0, size_mib << 20, len(block)):
                for i in range(0, len(block), 256):
                    block[i:i+4] = (base+i).to_bytes(4, 'big')
                f.write(block)
    else:
        src.write_bytes(b'anDropFixture')
    return src


def build(root, *, counters=False):
    info = plistlib.loads((APP/'Contents/Info.plist').read_bytes())
    binary = LIB / 'libnstackx_dfile.dylib'
    require(info['CFBundleIdentifier'] == 'com.hihonor.hihonornote'
            and info['CFBundleVersion'] == '1.0.1662' and digest(binary) == HASH, 'unexpected HONOR build')
    for target in (APP, binary):
        subprocess.run(['/usr/bin/codesign', '--verify', '--strict', '--deep', target], check=True)
        signed = subprocess.check_output(['/usr/bin/codesign', '-dvv', target], stderr=subprocess.STDOUT)
        require(b'TeamIdentifier=VHF25RY2YC' in signed.splitlines(), 'unexpected signing team')
    (root/'config').mkdir()
    (root/'config/logging.cfg').write_text('log4cplus.rootLogger=OFF\nlog4cplus.logger.DefConsoleLogger=OFF\n'
                                          'log4cplus.logger.peer=OFF\n')
    if counters:
        (root/'config/logging.cfg').write_text(
            'log4cplus.rootLogger=DEBUG, TIMING\n'
            'log4cplus.appender.TIMING=log4cplus::ConsoleAppender\n'
            'log4cplus.appender.TIMING.logToStdErr=true\n'
            'log4cplus.appender.TIMING.layout=log4cplus::PatternLayout\n'
            'log4cplus.appender.TIMING.layout.ConversionPattern=%m%n')
    flags = ['-DTRACE_TEST_SENDER', '-llog4cplus.3'] if counters else []
    subprocess.run(['/usr/bin/xcrun', 'clang', '-arch', 'arm64', '-Wall', '-Wextra', '-Werror', *flags,
                    HERE/'peer.c', '-o', root/'peer', '-L'+str(LIB), '-lnstackx_dfile',
                    '-Wl,-rpath,'+str(LIB)], check=True)


def timing_counters(stream):
    # Never save or replay raw SDK output. Only allow fixed labels and
    # bounded aggregate counts for the synthetic sender in its sandbox.
    lost = total = sent = rate_changes = 0
    first_rate = None
    reasons = set()
    pattern = re.compile(rb'Sender lost ACK count (\d{1,5})\b')
    blocks = re.compile(rb'totalSend (\d{1,8})\b')
    rate = re.compile(rb'\bsendrate is (?:set (?:to )?)?(\d{1,8})\b', re.IGNORECASE)
    for line in iter(lambda: stream.readline(4096), b''):
        if b'nStackX' in line:
            total += 1
        if found := pattern.search(line):
            lost = max(lost, int(found[1]))
        if found := blocks.search(line):
            sent = max(sent, int(found[1]))
        if first_rate is None and (found := rate.search(line)):
            first_rate = int(found[1])
        if b'lost ack' in line.lower() and b'sendrate is set' in line:
            rate_changes += 1
        if b'Sender lost too many ACK count' in line or b'heart beat (DATA ACK frame) timeout' in line:
            reasons.add('data_ack_timeout')
        if b'Sender wait for TRANSFER DONE frame timeout' in line:
            reasons.add('done_timeout')
    print('Mac sender counters', total, 'max missing ACK', lost, 'rate changes after missing ACK',
          rate_changes, 'max totalSend', sent, 'first reported rate', first_rate,
          'reason', sorted(reasons), flush=True)


@contextmanager
def worker(root, role, port, key, args, *, counters=False):
    home = root / role
    home.mkdir(exist_ok=True)
    env = {name: str(home) for name in ('HOME', 'CFFIXED_USER_HOME', 'TMPDIR')}
    if counters:
        require(role == 'send', 'counters require sender')
        env['DFILE_TIMING'] = '1'
    # The worker cannot write files outside this test or communicate off-host.
    cmd = ['/usr/bin/sandbox-exec', '-D', 'FIXTURE='+str(root), '-f', HERE/'loopback.sb',
           root/'peer', role, str(port), *args]
    with subprocess.Popen(cmd, cwd=root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE if counters else subprocess.DEVNULL) as process:
        if counters:
            collector = threading.Thread(target=timing_counters, args=(process.stderr,), daemon=True)
            collector.start()
        try:
            process.stdin.write(key)
            process.stdin.flush()
            yield process
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
            if counters:
                collector.join(timeout=2)
                require(not collector.is_alive(), 'sender diagnostic collector')


def expect(process, signal):
    # Each worker has an independent hard timeout. Protocol events are the only
    # stdout output consumed by the harness, never paths or file contents.
    line = process.stdout.readline(32)
    if line.startswith(b'events='):
        raise RuntimeError('missing ' + signal.decode('ascii') + ' ' + line.strip().decode('ascii'))
    if line != signal + b'\n':
        raise RuntimeError('missing DFile event ' + signal.decode('ascii'))


def nearby_binding(tx, rx, *, mac_sends):
    """Simulate authenticated module bodies on the Mac side of HwNearby 11.

    The addresses and control sockets here are fixtures only. Only the two
    sandboxed DFile workers below use actual networking, on localhost.
    """
    from huawei_nearby_p2p import NearbyP2P, NearbyDTCPSockets, TCPBinding
    from honor_ble import encode_number, encode_field

    link = NearbyP2P(authenticated=True)
    if mac_sends:
        link.request(common_media=True)
        link.handle_response(bytes.fromhex('82 89 8381 8385 01 0593 8381'))
    else:
        offer = bytes.fromhex('e56d1586 83 83 92 8181 8281 8381 8480 8680 8780 8980 8b80 8a80')
        link.handle_request(encode_field(1, offer))
    station = '02:01:02:03:04:05'
    link.handle_control(b'\x81\x80', station_mac=station)
    config = b'192.168.49.5##DIRECT-xy-test\n02:10:20:30:40:50\nfixture-only\n2437##version:3##45321'
    group = link.handle_control(encode_field(3, config), station_mac=station)
    channel = TCPBinding(group.client_ip, 51000, group.owner_ip, group.port)
    sockets = NearbyDTCPSockets(group, authenticated=True, channel=channel, session=tx if mac_sends else rx)

    def bind(label, port):
        body = b'\x83\x81' + encode_number(len(label)) + label + b'\x81'
        request = encode_field(3, body)
        response = encode_field(4, b'\x80' + encode_number(port) + body)
        if mac_sends:
            require(sockets.request(channel) == request, 'socket request')
            target = sockets.handle_response(channel, response)
            require((target.peer_ip, target.peer_port) == (group.owner_ip, port), 'socket target')
        else:
            reply = sockets.handle_request(channel, request, listen_ip=group.client_ip, listen_port=port)
            require(reply == response, 'socket reply')
        tag = sockets.confirm_connection(channel, local_ip=group.client_ip, peer_ip=group.owner_ip,
                                         local_port=port+1 if mac_sends else port,
                                         peer_port=port if mac_sends else port+1)
        require(tag.encode() == label, 'socket binding')

    bind(b'DTCP:Cmd', 51002)
    tx.command(rx.command(tx.command(rx.start())))
    bind(b'DTCP:Data', 51004)
    if mac_sends:
        return rx.bind_data(io.BytesIO(sockets.bind_data(channel)))
    return sockets.bind_data(channel, tx.bind_data())


def exchange(root, paths, destination, *, decline=False, interrupt=False, mismatch=False,
             nearby_version=None):
    hashes = {p.name: digest(p) for p in paths}
    with send_batch(paths, authenticated=True, user_approved=True, nearby_version=nearby_version) as outgoing:
        tx = outgoing.session
        if nearby_version is None:
            rx = Receiver(authenticated=True)
        else:
            import huawei_dtcp
            rx = huawei_dtcp.Receiver(authenticated=True, local_version=nearby_version)
        if nearby_version == 700:
            profile = nearby_binding(tx, rx, mac_sends=len(paths) == 1)
        else:
            tx.command(rx.command(tx.command(rx.start())))
            profile = rx.bind_data(io.BytesIO(tx.bind_data()))
        tx.command(rx.receive_preview(io.BytesIO(tx.send_preview(io.BytesIO(profile)))))
        require(rx.preview == tx.preview, 'unexpected DTCP preview')
        if decline:
            rx.command(tx.command(rx.reject()))
            require(tx.state == rx.state == 'rejected', 'rejection')
            return
        consent = rx.accept(user_approved=True, available_bytes=shutil.disk_usage(destination).free,
                            hmtp_available=True)
        rx.command(tx.command(consent))
        port = 63127 if nearby_version is not None else 49152 + secrets.randbelow(16384)
        key = secrets.token_bytes(16)
        with receive_batch(rx, destination) as incoming:
            with worker(root, 'receive', port, key, [incoming.root]) as server:
                expect(server, b'ready')
                tx.command(incoming.server_started())
                if nearby_version is not None:
                    require(tx.hmtp_port == port, 'wrong fixed HMTP port')
                local, names = outgoing.client_started()
                args = [s for pair in zip(local, names, strict=True) for s in pair]
                with worker(root, 'send', port, key, args) as client:
                    expect(server, b'list')
                    if nearby_version == 700:
                        tx.command(rx.progress(1))
                        require(tx.progress == 1 and tx.state == 'sending', 'unexpected progress state')
                    if interrupt:
                        client.kill()
                        client.wait(timeout=3)
                        require(client.returncode < 0, 'sender was already complete')
                        tx.abort()
                        rx.abort()
                        return
                    expect(client, b'sent')
                    expect(server, b'received')
                    require(client.wait(timeout=6) == 0, 'sender shutdown')
                    server.stdin.write(b'C')
                    server.stdin.flush()
                    require(server.wait(timeout=6) == 0, 'receiver shutdown')
            incoming.server_finished(success=True)
            rx.command(outgoing.client_finished(success=True))
            if mismatch:
                hashes[paths[0].name] = '0' * 64
                try:
                    incoming.publish(trusted_sha256=hashes)
                except DTCPError:
                    return
                raise RuntimeError('digest mismatch accepted')
            saved = incoming.publish(trusted_sha256=hashes)
            require(rx.state == 'complete' and tx.state == 'sent', 'completion')
            require(len(saved) == len(paths), 'missing files')
            for record, source in zip(saved, paths, strict=True):
                target = Path(record['path'])
                require(target == destination/source.name and digest(target) == hashes[source.name]
                        and int(quarantine_value(target).split(b';')[0], 16) & 3, 'stored file verification')


def run(root, *, nearby_version=None):
    build(root)
    group = []
    for name, data in batch():
        path = root / name
        path.write_bytes(data)
        group.append(path)
    small = root / 'anDropFixture.txt'
    small.write_bytes(b'anDropFixture')
    large = root / '転送.bin'
    with large.open('xb') as out:
        for _ in range(100):
            out.write(secrets.token_bytes(1 << 20))
    for label, paths, options in [
        ('rejected', [small], dict(decline=True)),
        ('small', [small], {}),
        ('multilingual-and-folder-zip', group, {}),
        ('bad-digest', [small], dict(mismatch=True)),
        ('interrupted', [large, small], dict(interrupt=True)),
        ('fresh-retry', [large, small], {}),
    ]:
        dest = root / ('out-' + label)
        dest.mkdir()
        exchange(root, paths, dest, nearby_version=nearby_version, **options)
        require(len(list(dest.iterdir())) == (0 if options else len(paths)), 'partial output')
        print(label, 'verified', sum(p.stat().st_size for p in paths) if not options else 0,
              'bytes published', flush=True)


if __name__ == '__main__':
    modes = {(): None, ('--nearby-500',): 500, ('--nearby-700',): 700}
    if tuple(sys.argv[1:]) not in modes or sys.platform != 'darwin':
        raise SystemExit('Requires a local Apple Silicon test Mac. Optional --nearby-500 or --nearby-700.')
    with tempfile.TemporaryDirectory(prefix='androp-dfile.', dir='/private/tmp') as folder:
        tempfile.tempdir = folder  # Include the sender snapshots in the disposable workspace.
        run(Path(folder), nearby_version=modes[tuple(sys.argv[1:])])
