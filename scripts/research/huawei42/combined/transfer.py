# SPDX-License-Identifier: GPL-3.0-only
"""Drive the application DTCP endpoints through guest-only 4.2 DMsg and DFile."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
import hashlib
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
from threading import Event, Lock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from control_trial import LOCAL, Trial, peers, wire
import huawei_dtcp as dtcp


ADB = [str(Path(os.environ['ANDROID_HOME']) / 'platform-tools/adb'), '-s', 'emulator-5628']
HOME = '/data/local/tmp/androp-combined42'
CONTENT = b'anDropFixture'
FILES = (dtcp.OfferedFile('fixture.txt', len(CONTENT)),)


def check(condition, stage):
    if not condition:
        raise RuntimeError('failed ' + stage)


class Guest:
    def __init__(self, process):
        self.process = process
        self.lock = Lock()
        self.count = 0
        self.finished = Event()
        self.started = False

    def rpc(self, op, data=None, *, expected=b'OK'):
        with self.lock:
            if data is not None:
                check(0 < len(data) <= 512 and op in ('>', '<'), 'message shape')
            suffix = data.hex() if data is not None else ''
            self.process.stdin.write((op + suffix + '\n').encode())
            self.process.stdin.flush()
            check(select.select([self.process.stdout], [], [], 25)[0], 'guest timeout')
            reply = self.process.stdout.readline(1030).strip()
            if reply.startswith(b'FAIL '):
                raise RuntimeError(reply[:64].decode('ascii', errors='replace'))
            if data is not None:
                check(reply == suffix.encode(), 'guest bytes')
                self.count += 1
                return bytes.fromhex(reply.decode())
            if expected is not None:
                check(reply == expected, 'guest ' + op)
            return reply

    @contextmanager
    def listen(self, port, preview):
        check((port, preview.files) == (63127, FILES) and not self.started, 'listener')
        self.rpc('L')
        self.port = port
        self.started = True
        yield self

    def send(self, port, preview):
        check(self.started and (port, preview.files) == (self.port, FILES), 'sender')
        self.rpc('F')
        self.finished.set()
        return True

    def verified_files(self):
        check(self.finished.wait(26), 'file completion')
        raw = subprocess.check_output(ADB + ['exec-out', 'cat', HOME + '/received/fixture.txt'], timeout=5)
        check(raw == CONTENT, 'file read back')
        return (dtcp.OfferedFile('fixture.txt', len(raw)),)


class Stream:
    """The fixture maps two logical streams onto one native DMsg connection.

    Only bytes returned by the guest's receive callback enter the other end.
    The socket pair keeps track of the stream, separate from native DMsg.
    """
    def __init__(self, stack, sock, guest, direction):
        self.sock, self.guest, self.direction = sock, guest, direction
        sock.settimeout(32)
        stream = stack.enter_context(sock.makefile('rb'))
        self.read, self.readline = stream.read, stream.readline

    def write(self, data):
        self.sock.sendall(self.guest.rpc(self.direction, data))
        return len(data)

    def flush(self):
        pass  # Each write waits for both callbacks.


def offer(guest, auth, decision, space, expected):
    def review(preview):
        check(preview.files == FILES and preview.total_size == len(CONTENT), 'offer')
        return decision

    with ThreadPoolExecutor(1) as pool, ExitStack() as stack:
        def pair():
            a, b = [stack.enter_context(s) for s in socket.socketpair()]
            return Stream(stack, a, guest, '>'), Stream(stack, b, guest, '<')
        cmd, peer = pair()
        data, source = pair()
        result = pool.submit(dtcp.send_901, cmd, data, FILES, authenticated=auth[0],
                             user_approved=True, transfer=guest.send)
        preview = dtcp.receive_901(peer, source, authenticated=auth[1], approve=review,
                                   available_bytes=space, listen=guest.listen)
        check(result.result(5) is expected and guest.started is expected, 'approval gate')
        check((preview.files == FILES if preview else False) is expected, 'received metadata')
        print('PASS', 'verified' if expected else 'no space' if decision else 'rejected',
              'DMsg messages so far', guest.count, 'DFile started', guest.started, flush=True)


@contextmanager
def authenticated_pair(guest):
    class NativeTrial(Trial):
        def start_listening(self, local):
            check(local == LOCAL, 'bind address')
            guest.rpc('S')
            return 63300

        def connect_dmsg(self, remote, port):
            check((remote, port) == (LOCAL, 63300), 'peer')
            guest.rpc('C')

    with peers(NativeTrial) as (outgoing, incoming):
        sender, receiver = wire.Negotiation(outgoing), wire.Negotiation(incoming)
        sender.request()
        receiver.accept()
        sender.connect()
        print('PASS test TLS control, C frame parity and guest DMsg1 connection', flush=True)
        yield outgoing.authenticated, incoming.authenticated


def run(guest):
    with authenticated_pair(guest) as auth:
        offer(guest, auth, False, 13, False)
        offer(guest, auth, True, 12, False)
        offer(guest, auth, True, 13, True)
        guest.rpc('Q')
        check(guest.process.wait(10) == 0, 'shutdown')
        print('PASS', len(CONTENT), 'bytes', hashlib.sha256(CONTENT).hexdigest())


if __name__ == '__main__':
    check(sys.argv[1:] == ['--approve-combined-fixture'], 'approval')
    avd = subprocess.check_output(ADB + ['emu', 'avd', 'name'], timeout=5).splitlines()
    check(avd and avd[0] == b'AndropOemProbe', 'guest')
    cmd = 'cd ' + HOME + ' && LD_LIBRARY_PATH=$PWD ./probe --approve-fixture-roundtrip'
    with subprocess.Popen(ADB + ['shell', '-T', cmd], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            run(Guest(proc))
        finally:
            if proc.poll() is None:
                proc.kill()
