# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the HBN 901 TCP port exchange with a synthetic receiver."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import socket
import struct
import subprocess
import sys

from transfer import ADB, CONTENT, FILES, Guest, Stream, authenticated_pair, check, dtcp


HOME = '/data/local/tmp/androp-combined-tcp42'
APPROVAL = '--approve-combined-tcp-fixture'
VERSION = b'Huawei.DTCP.Version:901\n'
READY = b'DfileStartServerOk\n'


class TCPGuest(Guest):
    port = None
    ready = False

    def listen_tcp(self):
        prefix, _, port = self.rpc('L', expected=None).partition(b' ')
        check(prefix == b'TCP_LISTEN' and port.isdigit(), 'TCP listener observation')
        self.port = int(port)
        check(1024 <= self.port <= 65535 and self.port != dtcp.DEFAULT_HMTP_PORT,
              'non-default receiver port')
        return port

    def rpc(self, op, data=None, *, expected=b'OK'):
        reply = super().rpc(op, data, expected=expected)
        if op == '<' and data == READY:
            # Stream.write only delivers READY to the sender after this callback.
            self.ready = True
        return reply

    def send(self, port, preview):
        check(self.ready and not self.started, 'DFile started before ready or more than once')
        check((port, preview.files, preview.total_size) == (self.port, FILES, len(CONTENT)),
              'sender port and metadata')
        self.started = True
        self.rpc(f'F{port}', expected=f'TCP_ACCEPTED {port}'.encode('ascii'))
        received = subprocess.check_output(
            ADB + ['exec-out', 'cat', HOME + '/received/fixture.txt'], timeout=5)
        check(received == CONTENT, 'guest DFile readback')
        return True


def receive_offer(cmd, data, guest, *, authenticated, approved, available):
    check(authenticated is True, 'authenticated receiver')
    cmd.write(VERSION)
    check(cmd.readline() == VERSION, 'DTCP 901 version')
    cmd.write(b'-271\n')
    check(cmd.readline() == b'checkCapability#1#3\n', 'CoAP/TCP capability request')
    cmd.write(b'checkCapability#1#2#3#4\n')

    check(data.read(6) == b'\x00\x04-271', 'preview session binding')
    data.write(bytes(4))
    check(data.read(12) == struct.pack('>qi', len(CONTENT), 6), 'preview header')
    preview = dtcp.read_preview(data, local_version=901, peer_version=901, envelope=False)
    check(preview.files == FILES and preview.total_size == len(CONTENT), 'preview metadata')
    cmd.write(b'previewOK\n')
    if not approved or available < preview.total_size:
        reply, ack = ((b'notEnoughSpace\n', b'spaceOK\n') if approved
                      else (b'reject\n', b'rejectOK\n'))
        cmd.write(reply)
        check(cmd.readline() == ack, 'negative decision acknowledgement')
        return False

    cmd.write(b'confirm\n')
    check(cmd.readline() == b'dfileCreateSocketServerPortReq\n', 'negotiated port request')
    port = guest.listen_tcp()
    cmd.write(b'Negotiate#' + port + b'\n')
    guest.rpc('W')
    cmd.write(READY)
    check(cmd.readline() == b'DfileFinishOk\n', 'DFile finish after verified receipt')
    return True


def offer(guest, auth, *, approved, available, expected):
    with ThreadPoolExecutor(1) as pool, ExitStack() as stack:
        def pair():
            a, b = [stack.enter_context(s) for s in socket.socketpair()]
            return Stream(stack, a, guest, '>'), Stream(stack, b, guest, '<')

        cmd, peer_cmd = pair()
        data, peer_data = pair()

        def send():
            try:
                return dtcp.send_901(cmd, data, FILES, authenticated=auth[0], user_approved=True,
                                     transfer=guest.send, coap_dfile_tcp=True)
            finally:
                cmd.sock.shutdown(socket.SHUT_WR)
                data.sock.shutdown(socket.SHUT_WR)

        pending = pool.submit(send)
        decision = receive_offer(peer_cmd, peer_data, guest, authenticated=auth[1],
                                 approved=approved, available=available)
        check(pending.result(5) is decision is expected and guest.started is expected, 'approval gate')
        check(peer_cmd.readline() == b'', 'no command after terminal result')
    if not expected:
        guest.rpc('N')
        print('PASS', 'no space' if approved else 'rejected', 'DFile idle', flush=True)


def run(guest):
    with authenticated_pair(guest) as auth:
        offer(guest, auth, approved=False, available=13, expected=False)
        offer(guest, auth, approved=True, available=12, expected=False)
        offer(guest, auth, approved=True, available=13, expected=True)
        guest.rpc('Q')
        check(guest.process.wait(10) == 0, 'shutdown')
    print(f'PASS DMsg1 messages={guest.count} TCP_LISTEN TCP_ACCEPTED loopback port={guest.port} '
          f'{len(CONTENT)} bytes SHA-256 {hashlib.sha256(CONTENT).hexdigest()}', flush=True)


def main():
    check(sys.argv[1:] == [APPROVAL], 'approval')
    avd = subprocess.check_output(ADB + ['emu', 'avd', 'name'], timeout=5).splitlines()
    check(avd and avd[0] == b'AndropOemProbe', 'guest')
    cmd = 'cd ' + HOME + ' && LD_LIBRARY_PATH=$PWD ./probe --approve-fixture-roundtrip'
    with subprocess.Popen(ADB + ['shell', '-T', cmd], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            run(TCPGuest(proc))
        finally:
            if proc.poll() is None:
                proc.kill()


if __name__ == '__main__':
    main()
