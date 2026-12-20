# SPDX-License-Identifier: GPL-3.0-only
"""Try the pinned Mac DFile and the public Android T2 library across an isolated AVD.

Only fixed synthetic fixtures. The test pipe carries whole UDP datagrams
between two loopback sockets. No real network, protocol conversion or login.
"""
from collections import Counter, deque
import contextlib
import os
import re
from pathlib import Path
import secrets
import select
import shutil
import socket
import subprocess
import tempfile
import threading
import time

from trial import HERE, NAME, SWEEP_MIB, build, digest, expect, fixture, require, worker
from honor_dtcp import DTCPError, OfferedFile, Sender
from honor_dtcp_files import receive_batch, send_batch
from received_files import quarantine_value

REMOTE = '/data/local/tmp/androp-dfile'
LOOPBACK = '127.0.0.1'
SIZES = {f'receive-{size}m-large': size for size in SWEEP_MIB}
ROLES = ('send', 'receive', 'send-large', 'receive-large', *SIZES)


def progress_peer():
    enabled = os.environ.get('DFILE_PROGRESS', '0')
    require(enabled in ('0', '1'), 'invalid DFILE_PROGRESS')
    if enabled == '1':
        require(os.environ.get('DFILE_DTCP') == '1' and not os.environ.get('DFILE_COMPARE'),
                'progress requires isolated DTCP trials')
        return 'dfile-peer-progress'
    return 'dfile-peer-udp'


def validate_progress(data, seen):
    """The isolated receiver must never acknowledge before seeing data."""
    require(bool(seen) and len(data) == 14 and data[:2] == b'\x05\x00'
            and data[6:8] == b'\x00\x06' and data[8:10] != b'\x00\x00'
            and data[10:] == bytes(4), 'unexpected receiver progress')


def guest_folder(role, fault):
    require(role in ROLES, 'invalid role')
    prefix = {'cut': 'cut-', 'no_finish': 'held-'}.get(fault, '')
    return REMOTE + '/' + prefix + role


def delay_schedule(first_pause=350):
    mode = os.environ.get('DFILE_JITTER', '0')
    require(mode in ('0', '1', 'short'), 'invalid DFILE_JITTER')
    require(type(first_pause) is int and first_pause in (0, 350), 'invalid initial pause')
    stalls = {512: first_pause}
    if mode != '0':
        stalls.update({24576: 150, 49152: 150 if mode == 'short' else 500, 65536: 250})
    return stalls


@contextlib.contextmanager
def android(adb, guest, program, role, *, fault=None, controlled=False):
    require(guest('shell', 'getprop', 'ro.hardware') == 'ranchu'
            and guest('shell', 'cmd', 'connectivity', 'airplane-mode') == 'enabled', 'inactive test guest')
    require(program in (progress_peer(), 'guest-link')
            and role in ROLES and (role not in SIZES or controlled), 'invalid test')
    if program != 'guest-link':
        directory = guest_folder(role, fault)
        guest('shell', 'mkdir', directory)
        command = 'cd ' + directory + ' && exec ../' + program + ' ' + role
        if controlled:
            command += ' dtcp'
    else:
        command = 'cd ' + REMOTE + ' && exec ./guest-link ' + role
    with subprocess.Popen([*adb, 'shell', '-T', command], bufsize=0,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE if program == 'guest-link' else subprocess.DEVNULL) as p:
        try:
            yield p
        finally:
            if p.poll() is None:
                p.kill()
            p.wait(timeout=5)


def pipe(link, udp, peer, stop, counts, fault, injected, first_pause=350):
    # An ADB pipe can queue several datagrams per read. Never block the
    # opposite direction on a partial frame or on a full pipe.
    rx, tx = bytearray(), deque()
    downstream = deque()
    sender_is_android = peer is not None
    resume = 0.0
    pending = 0
    sequences = set()
    stalls = delay_schedule(first_pause) if fault == 'delay' else {512: 0}
    first_data = last_data = None
    peak = 0
    frames = {'Mac': Counter(), 'guest': Counter()}
    milestones = {}
    progress = not sender_is_android and progress_peer() == 'dfile-peer-progress'

    def observe(data, side):
        nonlocal resume, first_data, last_data
        frames[side][data[0]] += 1
        if progress and side == 'guest' and data[0] == 5:
            validate_progress(data, sequences)
            milestones.setdefault('progress', round((time.monotonic()-first_data)*1000))
        if progress and fault == 'delay' and data[0] == 6:
            require('progress' in milestones, 'missing progress before DONE')
        if fault == 'delay' and data[0] == 8 and frames[side][8] == 1:
            print(side, 'setting bytes', len(data), 'feedback bit in capability, capsCheck',
                  bool(data[23] & 4) if len(data) >= 24 else 'absent',
                  bool(data[31] & 4) if len(data) >= 32 else 'absent', flush=True)
        if len(data) >= 14 and data[0] == 4:
            last_data = time.monotonic()
            if first_data is None:
                first_data = last_data
            sequences.add(int.from_bytes(data[10:14], 'big'))
            if last_data - first_data >= 1:
                milestones.setdefault('blocks_at_one_second', len(sequences)-1)
            if data[1] & 3 == 3:
                milestones.setdefault('end', round((last_data-first_data)*1000))
            if fault and len(sequences) in stalls:
                duration = stalls.pop(len(sequences))
                if not stalls:
                    injected.set()
                if fault == 'cut':
                    return False
                # Keep draining the source socket. Sleeping in the relay also
                # caused packet loss when the kernel receive buffer filled.
                now = time.monotonic()
                resume = max(now, resume) + duration / 1000
                print('delay', duration, 'ms at block count', len(sequences),
                      'elapsed', round(now-first_data, 3), 's', flush=True)
        elif data[0] == 6 and first_data is not None:
            milestones.setdefault('done', round((time.monotonic()-first_data)*1000))
        return True

    os.set_blocking(link.stdin.fileno(), False)
    try:
        while not stop.is_set() and sum(counts[:2]) < 524288:
            readable = [link.stdout]
            if pending < 128 * 1024 * 1024:
                readable.append(udp)
            now = time.monotonic()
            writable = []
            if tx and (sender_is_android or now >= resume):
                writable.append(link.stdin)
            if downstream and now >= resume:
                writable.append(udp)
            reads, writes, _ = select.select(readable, writable, [], .005 if resume > now else .05)
            if udp in reads:
                batch = bytearray()
                for _ in range(32):
                    try:
                        payload, address = udp.recvfrom(4097, socket.MSG_DONTWAIT)
                    except BlockingIOError:
                        break
                    if address[0] != LOOPBACK or (peer and address != peer):
                        continue
                    peer = address
                    require(0 < len(payload) <= 4096, 'invalid Mac test datagram')
                    if not observe(payload, 'Mac'):
                        return
                    batch.extend(len(payload).to_bytes(2, 'big'))
                    batch.extend(payload)
                    counts[0] += 1
                if batch:
                    tx.append(memoryview(batch))
                    pending += len(batch)
                    peak = max(peak, pending)
            if udp in writes:
                # Limit bursts after the stall instead of flushing many MiB
                # into the Mac receiver's kernel queue in a single iteration.
                for _ in range(min(len(downstream), 16)):
                    udp.sendto(downstream.popleft(), peer)
            if link.stdin in writes:
                n = link.stdin.write(tx[0])
                if n:
                    pending -= n
                    if n == len(tx[0]):
                        tx.popleft()
                    else:
                        tx[0] = tx[0][n:]
            if link.stdout in reads:
                block = link.stdout.read(65536)
                require(block, 'closed datagram stream')
                rx.extend(block)
                while len(rx) >= 2:
                    size = int.from_bytes(rx[:2], 'big')
                    require(0 < size <= 4096 and peer, 'invalid Android test datagram')
                    if len(rx) < size + 2:
                        break
                    data = rx[2:2+size]
                    if not observe(data, 'guest'):
                        return
                    if sender_is_android and (downstream or time.monotonic() < resume):
                        require(len(downstream) < 81920, 'delay queue capacity')
                        downstream.append(data)
                    else:
                        udp.sendto(data, peer)
                    del rx[:2+size]
                    counts[1] += 1
    except (OSError, ValueError, RuntimeError) as error:
        counts[2] = 1
        print('relay exit', type(error).__name__, 'guest status', link.poll(),
              'pauses left', len(stalls), flush=True)
    finally:
        if sequences:
            if fault == 'delay':
                print('frames by type', frames, 'data span ms', round((last_data-first_data)*1000),
                      'peak pipe queue', peak, 'milestones (end/done in ms)', milestones, flush=True)
            print('data blocks', len(sequences), 'range', min(sequences), max(sequences),
                  'queued bytes', pending, 's since first data', round(time.monotonic()-first_data, 3),
                  flush=True)


def preflight():
    from dtcp_trial import LabControl
    for approved, available, state in ((False, 13, 'rejected'), (True, 12, 'no_space')):
        pair = LabControl()
        pair.offer(Sender([OfferedFile(NAME, 13)], authenticated=True, user_approved=True))
        pair.decide(user_approved=approved, available_bytes=available)
        require(pair.tx.state == pair.rx.state == state, 'unexpected consent result')
        try:
            pair.server_key
        except DTCPError:
            continue
        raise RuntimeError('refused offer released DFile parameters')
    print('DTCP refusal and insufficient space verified before DFile startup', flush=True)


def check_aborted(pair, incoming, dest, guest, directory):
    require(pair.rx.state == 'failed', 'receiver accepted incomplete transfer')
    if incoming:
        try:
            incoming.publish()
        except DTCPError:
            require(not (dest/NAME).exists(), 'unconfirmed Mac publication')
        else:
            raise RuntimeError('premature Mac publication')
    else:
        guest('shell', 'cd ' + directory + ' && test ! -e published && test ! -e out')


def stop_receiver(pair, incoming, server, dest, guest, directory, role, *, cut=False):
    pair.tx.abort()
    pair.rx.abort()
    if server.poll() is None:
        with contextlib.suppress(BrokenPipeError):
            server.stdin.write(b'X')
            server.stdin.flush()
    require(server.wait(timeout=6) == 8, 'receiver did not abort')
    status = server.stdout.readline(32)
    if status == b'received\n' and not cut:
        # A sender timeout may occur after receipt when DONE is delayed.
        # The test server still needs to discard the unconfirmed file.
        status = server.stdout.readline(32)
    require(status.startswith(b'events='), 'receiver unexpectedly succeeded')
    check_aborted(pair, incoming, dest, guest, directory)
    print(role, 'DTCP aborted without publication', flush=True)


def check_receipt(pair, incoming, outgoing, server, src, dest, guest, directory, role, fault):
    sending = role.split('-')[0] == 'send'
    controlled = pair is not None
    if controlled and not sending:
        expect(server, b'closed')
    else:
        require(server.wait(timeout=6) == 0, 'receiver exit')
    if controlled:
        if sending:
            incoming.server_finished(success=True)
            finish = pair.tx.files_sent()
        else:
            finish = outgoing.client_finished(success=True)
            guest('shell', 'cd ' + directory + ' && test ! -e published && test -f out/' + NAME)
        if fault == 'no_finish':
            # Lose the final command after *both* DFile callbacks.
            pair.rx.abort()
            try:
                pair.deliver(finish)
            except DTCPError:
                pass
            else:
                raise RuntimeError('late finish accepted')
        else:
            pair.deliver(finish)
        if not sending:
            publish = pair.rx.state == 'peer_finished'
            bad_stage = False
            if publish:
                staged = guest('shell', 'sha256sum', directory + '/out/' + NAME)
                if staged.split()[:1] != [digest(src)]:
                    pair.rx.abort()
                    bad_stage = True
                    publish = False
            server.stdin.write(b'P' if publish else b'D')
            server.stdin.flush()
            status = server.wait(timeout=6)
            require(status == 0, f'guest publication decision failed ({status})')
            if bad_stage:
                check_aborted(pair, incoming, dest, guest, directory)
                raise RuntimeError('Android staged digest mismatch')
        if fault == 'no_finish':
            check_aborted(pair, incoming, dest, guest, directory)
            print(role, 'DTCP late finish rejected without publication', flush=True)
            return
        if sending:
            saved = incoming.publish(trusted_sha256={NAME: digest(src)})
            require(len(saved) == 1, 'unexpected Mac file count')
            require(int(quarantine_value(dest/NAME).split(b';', 1)[0], 16) & 3, 'missing Mac quarantine')
    if sending:
        require(digest(dest/NAME) == digest(src), 'received bytes')
    else:
        target = directory + ('/published/' if controlled else '/out/') + NAME
        result = guest('shell', 'sha256sum', target)
        require(result.split()[:1] == [digest(src)], 'Android stored digest')
        if controlled:
            size = int(guest('shell', 'stat', '-c', '%s', target))
            pair.rx.files_verified([OfferedFile(NAME, size)])
    if controlled:
        require(pair.tx.state == 'sent' and pair.rx.state == 'complete', 'incomplete DTCP transfer')
        print(role, 'DTCP approved, DFile callbacks, finish, publication and SHA-256 verified', flush=True)


def test(root, adb, guest, role, fault=None, *, controlled=False, first_pause=350):
    require(fault is None or (fault in ('delay', 'cut') and role.endswith('-large'))
            or (controlled and fault == 'no_finish' and not role.endswith('-large')), 'fault mode')
    direction = role.split('-')[0]
    sending = direction == 'send'  # guest's role
    directory = guest_folder(role, fault)
    started = time.monotonic()
    counts = [0, 0, 0]
    port = 49152 + secrets.randbelow(16384)
    with contextlib.ExitStack() as stack:
        sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 2 * 1024 * 1024)
        sock.bind((LOOPBACK, 0))
        if port == sock.getsockname()[1]:
            port = 49152 if port != 49152 else 49153
        dest = root / ('out-' + directory.split('/')[-1])
        dest.mkdir(exist_ok=True)
        src = fixture(root, large=role.endswith('-large'), size_mib=SIZES.get(role, 100))
        pair = incoming = outgoing = None
        if controlled:
            from dtcp_trial import LabControl
            pair = LabControl()
            stack.callback(pair.rx.abort)
            if sending:
                # The guest generates its own matching bytes, independently
                # of the Mac reference used for the preview and final hash.
                sender = Sender([OfferedFile(NAME, src.stat().st_size)], authenticated=True, user_approved=True)
                stack.callback(sender.abort)
                available = shutil.disk_usage(dest).free // 2  # private copy plus HMTP output
            else:
                # Keep snapshots inside the existing worker's sandbox.
                stack.callback(setattr, tempfile, 'tempdir', tempfile.tempdir)
                tempfile.tempdir = str(root)
                outgoing = stack.enter_context(send_batch([src], authenticated=True, user_approved=True))
                sender = outgoing.session
                free = guest('shell', 'df -k ' + REMOTE).splitlines()[-1].split()[3]
                require(free.isdigit(), 'guest storage unknown')
                available = int(free) * 1024
            pair.offer(sender)
            pair.decide(user_approved=True, available_bytes=available)
            server_key = pair.server_key
            if sending:
                incoming = stack.enter_context(receive_batch(pair.rx, dest))
        else:
            server_key = secrets.token_bytes(16)
        link = stack.enter_context(android(adb, guest, 'guest-link', direction))
        if link.stdout.read(1) != b'R':
            code = link.wait(timeout=3)
            failure = link.stderr.read(500)
            reason = next((label for label in ('CANNOT LINK EXECUTABLE', 'Permission denied',
                           'No such file', 'not found', 'Invalid argument') if label.encode() in failure), 'other')
            raise RuntimeError(f'guest test link code {code} ({reason})')
        stop = threading.Event()
        injected = threading.Event()
        network_fault = fault if fault in ('cut', 'delay') else None
        pump = threading.Thread(target=pipe, daemon=True, args=(
            link, sock, (LOOPBACK, port) if sending else None, stop, counts, network_fault, injected, first_pause))
        pump.start()
        try:
            peer = android(adb, guest, progress_peer(), role, fault=fault, controlled=controlled)
            if sending:
                server = stack.enter_context(worker(root, 'receive', port, server_key,
                                                    [incoming.root if controlled else dest]))
                expect(server, b'ready')
                params = server_key
                if controlled:
                    # Advertise the peer-facing port on the guest loopback adapter.
                    selected, client_key = pair.client_params(incoming.server_started(port=53442))
                    pair.tx.hmtp_started()
                    params = client_key + selected.to_bytes(2, 'big')
                client = stack.enter_context(peer)
                client.stdin.write(params)
                client.stdin.flush()
            else:
                server = stack.enter_context(peer)
                server.stdin.write(server_key)
                server.stdin.flush()
                expect(server, b'ready')
                selected, client_key, args = sock.getsockname()[1], server_key, [src, NAME]
                if controlled:
                    selected, client_key = pair.client_params(pair.rx.hmtp_started(port=selected))
                    paths, names = outgoing.client_started()
                    args = [paths[0], names[0]]
                client = stack.enter_context(worker(root, 'send', selected, client_key, args,
                                                     counters=role.endswith('-large') and timing_enabled()))
            expect(server, b'list')
            if fault == 'cut':
                require(injected.wait(timeout=12), 'fault not exercised')
                require(not counts[2] and all(counts[:2]), 'unexpected link failure')
                # A relay stop alone is not a failure verdict. The sender must
                # explicitly report failure, with no receiver success event.
                require(select.select([client.stdout], [], [], 24)[0], 'sender did not notice cut')
                require(client.stdout.readline(32).startswith(b'events='), 'no sender failure event')
                require(client.wait(timeout=6) > 0, 'sender succeeded after cut')
                if controlled:
                    stop_receiver(pair, incoming, server, dest, guest, directory, role, cut=True)
                elif select.select([server.stdout], [], [], .3)[0]:
                    require(server.stdout.readline(32).startswith(b'events='), 'no receiver failure event')
                print(role, 'sender failure after relay cut verified', flush=True)
                return
            try:
                expect(client, b'sent')
            except RuntimeError:
                if controlled and client.wait(timeout=6) == 8:
                    stop_receiver(pair, incoming, server, dest, guest, directory, role)
                    raise
                if not sending and fault == 'delay':
                    # Give the isolated sender time to flush counters before
                    # collecting them. No protocol data is sent or retried.
                    client.wait(timeout=6)
                if select.select([server.stdout], [], [], .4)[0]:
                    value = server.stdout.readline(32).strip()
                    if value == b'received' or value.startswith(b'events='):
                        print('receiver status', value.decode('ascii'), flush=True)
                raise
            expect(server, b'received')
            if fault == 'delay':
                require(injected.is_set(), 'incomplete delay schedule')
            require(client.wait(timeout=6) == 0, 'sender exit')
            server.stdin.write(b'C')
            server.stdin.flush()
            require(all(counts[:2]) and not counts[2], 'no complete datagram exchange')
            check_receipt(pair, incoming, outgoing, server, src, dest, guest, directory, role, fault)
        finally:
            stop.set()
            pump.join(timeout=1)
            print('T2 guest', role, round(time.monotonic()-started, 2), 's, datagrams Mac/guest and pipe errors', *counts, flush=True)
            if fault == 'delay' and not sending:
                stats = guest('shell', 'cat', directory+'/received.stats', allow_error=True)
                if re.fullmatch(r'[0-9]{1,8}( [0-9]{1,8}){3}', stats):
                    print('guest recvfrom count, last sequence, discontinuities, data span ms', stats, flush=True)
                else:
                    print('guest counters unavailable, check the AVD peer build', flush=True)


def timing_enabled():
    return (bool(os.environ.get('DFILE_COMPARE')) or os.environ.get('DFILE_TIMING') == '1'
            or os.environ.get('DFILE_SIZES') == '1' or bool(paired_trials()))


def paired_trials():
    """Return tuples of (MiB, initial pause in ms, datagrams per relay burst)."""
    mode = os.environ.get('DFILE_PAIRS', '0')
    require(mode in ('0', '1', 'burst', 'burst-reversed', 'settled', 'progress'), 'invalid DFILE_PAIRS')
    if mode == '0':
        return ()
    require(os.environ.get('DFILE_DTCP') == '1' and not os.environ.get('DFILE_COMPARE')
            and all(os.environ.get(name, '0') == '0' for name in
                    ('DFILE_JITTER', 'DFILE_FAULTS', 'DFILE_SIZES', 'DFILE_LARGE')),
            'paired comparisons require isolated DTCP trials')
    if mode == 'progress':
        require(progress_peer() == 'dfile-peer-progress', 'select the progress peer explicitly')
        return tuple((n, 350, 32) for n in (16, 20, 100))
    if mode in ('burst', 'burst-reversed', 'settled'):
        require(os.environ.get('DFILE_BURST_US', '1400') == '1400', 'burst comparison requires 1400 us')
        if mode == 'settled':
            return ((16, 350, 32),) * 2
        pair = ((16, 350, 32), (16, 350, 8))
        return (pair if mode == 'burst' else pair[::-1]) * 3
    # Use the exact same instrumentation, including a zero-duration checkpoint.
    return ((20, 0, 32), (20, 350, 32)) * 3


def burst_interval(delay, burst):
    """Scale the configured wait per 32 packets to preserve nominal pacing."""
    require(type(burst) is int and burst in (8, 32), 'invalid relay burst')
    require(delay in ('700', '1400') and (burst == 32 or delay == '1400'), 'invalid relay interval')
    return str(int(delay) * burst // 32)


def before_large_trial(index):
    # Run after the same small loopback checks, before creating any new
    # sender, receiver, timer or queue. Never delay a live transfer.
    if index == 0 and os.environ.get('DFILE_PAIRS') == 'settled':
        started = time.monotonic()
        time.sleep(30)
        print('pre-transfer wait ms', round((time.monotonic() - started) * 1000), flush=True)


def run(adb, guest):
    require(adb[-2:] == ['-s', 'emulator-5628'], 'wrong test target')
    for family in (('route', 'get', '192.0.2.1'), ('-6', 'route', 'get', '2001:db8::1')):
        require('unreachable' in guest('shell', 'ip', *family, allow_error=True).lower(),
                'guest has an external route')
    with tempfile.TemporaryDirectory(prefix='androp-dfile.', dir='/private/tmp') as folder:
        root = Path(folder)
        compare = os.environ.get('DFILE_COMPARE', '')
        dtcp = os.environ.get('DFILE_DTCP', '0')
        require(dtcp in ('0', '1'), 'invalid DFILE_DTCP')
        controlled = dtcp == '1'
        if controlled:
            preflight()
        require(compare in ('', '1', 'slow', 'dtcp'), 'invalid DFILE_COMPARE')
        require(compare != 'dtcp' or controlled, 'DTCP comparison requires DFILE_DTCP=1')
        faults = os.environ.get('DFILE_FAULTS') == '1'
        require(not compare or faults, 'DFILE_COMPARE requires DFILE_FAULTS=1')
        sizes = os.environ.get('DFILE_SIZES', '0')
        pairs = paired_trials()
        require(sizes in ('0', '1'), 'invalid DFILE_SIZES')
        if sizes == '1':
            require(controlled and not compare and not faults and delay_schedule() == {512: 350},
                    'size sweep requires DTCP and a single 350 ms pause')
        build(root, counters=timing_enabled())
        ndk = Path(os.getenv('ANDROID_NDK_HOME', str(Path(os.environ['ANDROID_HOME'])/'ndk/28.2.13676358')))
        compiler = ndk/'toolchains/llvm/prebuilt/darwin-x86_64/bin/aarch64-linux-android33-clang'
        burst_delay = os.environ.get('DFILE_BURST_US', '1400')
        require(burst_delay in ('700', '1400'), 'invalid DFILE_BURST_US')

        def push(path):
            guest('push', str(path), REMOTE+'/')
            guest('shell', 'chmod', '700', REMOTE+'/'+path.name)

        def install_link(interval, burst=32):
            print('guest link burst interval', interval, 'us per', burst, 'datagrams', flush=True)
            options = ['-DGUEST_WINDOW'] if progress_peer() == 'dfile-peer-progress' else []
            subprocess.run([compiler, '-Wall', '-Wextra', '-Werror', '-DBURST_DELAY_US='+interval,
                            '-DBURST_COUNT='+str(burst), *options, HERE/'guest_link.c', '-o', root/'guest-link'], check=True)
            push(root/'guest-link')

        initial_burst = pairs[0][2] if pairs else 32
        install_link(burst_interval(burst_delay, initial_burst), initial_burst)
        print('guest DFile peer', progress_peer(), flush=True)
        push(HERE.parents[2]/'build/honor-android'/progress_peer())
        for name in ('dfile-loopback-udp', 'dfile-key-check'):
            push(HERE.parents[2]/'build/honor-android'/name)
            status = guest('shell', 'cd '+REMOTE+' && ./'+name, allow_error=True)
            summary = next((s for s in status.splitlines() if s.startswith('T2 DFile ')), 'no result')
            print(name, summary, flush=True)
            expected = 'verified=13' if name.endswith('udp') else 'rejected=1'
            require(' result=0 ' in summary and summary.endswith(expected), name + ' failed')
        failed = []
        roles = [] if pairs else ['send', 'receive']
        check_both = os.environ.get('DFILE_PAIRS') == 'progress'
        if check_both:
            roles = ['send-large']
        for index, (size, pause, burst) in enumerate(pairs):
            role = 'receive-large' if size == 100 else f'receive-{size}m-large'
            label = (f'settled-{index+1}' if os.environ.get('DFILE_PAIRS') == 'settled' else
                     f'progress-{size}m' if os.environ.get('DFILE_PAIRS') == 'progress' else
                     f'pair-{index//2+1}-{pause}ms-{burst}pkts')
            directory = guest_folder(role, 'delay')
            if index and burst != pairs[index-1][2]:
                install_link(burst_interval(burst_delay, burst), burst)
            before_large_trial(index)
            print(label, 'DTCP', size, 'MiB started', flush=True)
            try:
                test(root, adb, guest, role, 'delay', controlled=True, first_pause=pause)
            except (RuntimeError, subprocess.TimeoutExpired) as error:
                failed.append(label)
                print(label, str(error), flush=True)
            else:
                print(label, 'stored SHA-256 verified', flush=True)
            # The receiver only accepts fixed roles. Move each finished trial
            # aside in this disposable guest so the next role starts empty.
            guest('shell', f'if [ -d {directory} ]; then mv {directory} {directory}-{index}; fi')
            time.sleep(.5)
        if sizes == '1':
            roles = list(SIZES)
        elif os.environ.get('DFILE_LARGE') == '1' or faults:
            roles.extend(['send-large', 'receive-large'])
        for role in roles:
            try:
                if check_both:
                    test(root, adb, guest, role, 'delay', controlled=True)
                elif role in SIZES:
                    print('DTCP sweep', SIZES[role], 'MiB started', flush=True)
                    test(root, adb, guest, role, 'delay', controlled=True)
                elif faults and role.endswith('-large'):
                    test(root, adb, guest, role, 'cut', controlled=controlled)
                    time.sleep(1)
                    test(root, adb, guest, role, 'delay', controlled=controlled)
                    pauses = '/'.join(map(str, delay_schedule().values()))
                    print(role, 'new transfer with', pauses, 'ms stalls: stored SHA-256 verified', flush=True)
                else:
                    if controlled and not role.endswith('-large'):
                        test(root, adb, guest, role, 'no_finish', controlled=True)
                        time.sleep(.5)
                    test(root, adb, guest, role, controlled=controlled)
            except (RuntimeError, subprocess.TimeoutExpired) as error:
                failed.append(role)
                print('T2 guest', role, str(error), flush=True)
            else:
                print('T2 guest', role, (root/NAME).stat().st_size, 'bytes verified', flush=True)
            time.sleep(.5)
        if faults and compare and 'receive' not in failed:
            if compare == 'dtcp':
                # Repeat the same schedule with and without authenticated control,
                # separate from the original timing comparisons.
                controls = [(burst_delay, mode) for mode in (False, True, False)]
            else:
                delays = ('700', '1400', '700') if compare == '1' else ('2800', '700', '3500', '1400')
                controls = [(delay, controlled) for delay in delays]
            for index, (pace, use_dtcp) in enumerate(controls):
                # A failed link start can leave this disposable directory absent.
                guest('shell', 'if [ -d '+REMOTE+'/receive-large ]; then mv '+REMOTE
                      +'/receive-large '+REMOTE+'/receive-large-'+str(index)+'; fi')
                install_link(pace)
                label = pace + ('-dtcp' if use_dtcp else '-direct')
                print('control', label, 'started', flush=True)
                try:
                    test(root, adb, guest, 'receive-large', 'delay', controlled=use_dtcp)
                except (RuntimeError, subprocess.TimeoutExpired) as error:
                    failed.append('control-'+label)
                    print('control', label, str(error), flush=True)
                else:
                    print('control', label, 'stored SHA-256 verified', flush=True)
                time.sleep(.5)
        require(not failed, 'DFile cross-implementation failed: ' + ','.join(failed))
